"""해석 작업 로직 — 걸기 · 집기 · 돌리기 · 조회 · 권한.

`execute` 는 워커가 부르지만 **요청 안에서도 부를 수 있다**(`JOBS_INLINE`). 시험과 워커 없는
작은 설치가 그 길을 쓴다. 두 길이 같은 함수를 지나므로 「워커에서는 되는데 인라인에서는 안
되는」 차이가 안 생긴다.

## 권한

- **작업은 건 사람의 것이다**(2026-10-20 — CompCore 의 「내 작업 · 등록」 과 같은 꼴). 보는
  것은 건 사람 · 시스템 관리자, 그리고 **게시한 것은 누구나**(`published_at`). 해석은
  시행착오가 많다 — 실패 · 메시만 바꿔 본 작업까지 모두에게 보이면 남이 어느 것을 믿을지
  모른다. 「우리 조직에 이 형상의 모달 해석이 있나」 는 게시된 결과로 답한다.
- **거는 것**은 그 부서의 멤버면 된다(부서는 목록 · 통계의 꼬리표다).
- **바꾸는 것**(재시도 · 취소 · 정리 · 게시 · 실측 · 수렴 점검)은 건 사람이나 시스템 관리자
  (`_require_owner`). 남의 게시 결과는 읽기만 한다.
"""

from __future__ import annotations

import csv
import hashlib
import io
import json
import logging
import math
import os
import shutil
import tempfile
import time
import uuid
import zipfile
from collections import Counter
from collections.abc import Callable, Collection, Iterable, Iterator
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from functools import lru_cache
from pathlib import Path
from typing import Any, BinaryIO, Literal, cast, get_args

from pydantic import ValidationError
from sqlalchemy import (
    ColumnElement,
    Select,
    and_,
    delete,
    func,
    or_,
    select,
    text,
    true,
    update,
)
from sqlalchemy.orm import Session, load_only

from app import version as app_version
from app.config import Settings, get_settings
from app.core import capabilities as core_capabilities
from app.core import cases as core_cases
from app.core import cleanup, contract, executors, materials, random_vibration, units
from app.core import conditions as condition_model
from app.core import convergence as core_convergence
from app.core import measured as core_measured
from app.core import values as core_values
from app.core.calculix import ste, tools
from app.core.doe import DoeFolder, DoePoint, listing, read_folder, resolve_inside
from app.core.doe.browse import OutsideRoots
from app.core.doe.browse import find as find_studies
from app.core.doe.folder import FolderProblem
from app.core.modes import search as mode_search
from app.core.modes import track_modes
from app.core.multibody import read as multibody
from app.core.spec import (
    RUNNABLE_RECIPES,
    SPEC_MODELS,
    AnySpec,
    ModalSpec,
    MultibodySpec,
    Need,
    SolveOn,
    StaticSpec,
    choices_of,
    parse_spec,
    solver_problem,
)
from app.core.stages import (
    MIDSURFACE_NAME,
    STAGES,
    ArtifactSpec,
    StageCanceled,
    StageContext,
    StageFailure,
)
from app.modules.accounts.models import User
from app.modules.objects.models import ObjectInstance
from app.modules.ontology.models import ObjectType
from app.modules.server import runtime
from app.modules.simulations import analysis as study_analysis
from app.modules.simulations import frequency as study_frequency
from app.modules.simulations.models import (
    FINAL_STATUSES,
    RUNNING_STATUSES,
    Simulation,
    SimulationArtifact,
    SimulationMeasurement,
    SimulationWorker,
    StudyFrequencyRequirement,
)
from app.modules.simulations.schemas import (
    AnalysisCapabilitiesOut,
    ArtifactOut,
    CadBodyOut,
    CadMaterialOut,
    CapabilitiesOut,
    CaseOut,
    ComparisonOut,
    ConditionLine,
    ConditionsOut,
    ConditionsPreviewOut,
    ConvergenceLevelOut,
    ConvergenceLocalSizeOut,
    ConvergenceMetricOut,
    ConvergenceOut,
    DoeEntryOut,
    DoeFindOut,
    DoeFoundOut,
    DoeImportOut,
    DoeListingOut,
    DoePointPreview,
    DoePreviewOut,
    FrequencyCheckOut,
    FrequencyRequirement,
    FrequencyRequirementsIn,
    HeldBy,
    ItemOut,
    LicenseHolderOut,
    MeasurementOut,
    ModeTrackOut,
    OntologyLinkOut,
    OntologyRefOut,
    PlaceGapOut,
    QueueOut,
    RecipeOut,
    RegionOut,
    SimulationOut,
    SimulationSummaryOut,
    SimulationWorkerOut,
    SolvePlaceOut,
    SolverAvailabilityOut,
    SolverQueueOut,
    StageOut,
    SteQueueOut,
    StudyAnalysisOut,
    StudyMatchOut,
    StudyMeasurementOut,
    StudyOntologyOut,
    StudyOut,
    StudyPointOut,
    StudySummaryOut,
    ValuesOut,
    WorkerJobOut,
    WorkersOut,
    WorkerState,
)
from app.modules.workspaces.models import Workspace
from app.shared import audit, extensions, folders
from app.shared.errors import AppError, Forbidden, NotFound, code, describe_validation
from app.shared.permissions import require_member, workspace_by_slug
from app.shared.tabular import TabularError, parse_rows
from app.shared.text import clean

logger = logging.getLogger(__name__)

#: 입력 형상 상한. STEP 은 조립체면 수백 MB 다 — 첨부(50MB)보다 크게 둔다. 서버가 강제한다.
MAX_INPUT_BYTES = 500 * 1024 * 1024
INPUT_NAME = "input.step"
#: CAD 가 보낸 영역 지문. 구속이 있는 스펙은 이것이 있어야 돈다(`core/regions`).
TOPOLOGY_NAME = "topology.json"
#: 지문 파일의 상한. 면 수천 장이어도 몇 MB 다 — 이보다 크면 다른 것을 올린 것이다.
MAX_TOPOLOGY_BYTES = 20 * 1024 * 1024
CHUNK = 1024 * 1024

#: 워커의 마지막 손길이 이보다 오래됐으면 죽은 것으로 보고 다시 건다. 솔브가 몇 시간이라 해도
#: 단계가 바뀔 때마다 heartbeat 를 찍으므로 이 값은 「한 단계」 의 상한이다.
STALE_AFTER = timedelta(hours=3)
MAX_ATTEMPTS = 2
#: 워커가 신호를 적는 간격과, 끊겼다고 보는 때. 솔브 하나가 몇 시간이어도 신호는 따로 돈다.
BEAT_EVERY = 15.0
WORKER_LOST_AFTER = timedelta(minutes=2)
#: 서버 화면에 보이는 워커 — 이보다 오래 소식이 없고 멈춘 워커는 목록에서 뺀다.
SHOWN_FOR = timedelta(days=1)
#: 이보다 오래 소식이 없는 워커 줄은 지운다(CompCore 와 같은 7일).
FORGET_AFTER = timedelta(days=7)
#: Ansys 라이선스를 쥐는 단계 — 모델링(Mechanical)과 솔버. 형상 준비 · 추출(DPF)은 안 쥔다.
LICENSED_STATUSES = ("modeling", "solving")
#: 워커가 집는 솔버 이름 — `exudyn` 은 다물체 동역학(ADR 0017)만 푼다.
SOLVERS = ("ansys", "calculix", "exudyn")
#: 워커가 집는 풀 곳(`SIMULATION_PLACES`, ADR 0020) — 스펙의 `solve_on` 과 같은 글자다.
PLACES: tuple[str, ...] = get_args(SolveOn)
#: 워커 줄에서 집는 풀 곳을 싣는 자리 — 칸을 따로 두지 않고(마이그레이션 없이) 기동 때 적는
#: `tools` 에 함께 싣는다. 서버 화면에는 `tools` 에서 빼고 따로 보인다(`places_of`).
PLACES_KEY = "places"


def _now() -> datetime:
    return datetime.now(UTC)


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value else None


# --- 작업 폴더 -----------------------------------------------------------------


def work_root() -> Path:
    root = get_settings().work_dir
    assert root is not None  # config 가 filestore_dir/simulations 로 채운다
    return root


def _new_work_dir(simulation_id: uuid.UUID) -> Path:
    """`<root>/<앞 두 글자>/<id>` — 한 폴더에 수만 개를 두지 않는다(filestore 와 같은 이유)."""
    hex_id = simulation_id.hex
    path = work_root() / hex_id[:2] / hex_id
    path.mkdir(parents=True, exist_ok=True)
    return path


def relative_to_root(path: Path) -> str:
    return str(path.resolve().relative_to(work_root().resolve())).replace("\\", "/")


def resolve_work_path(relative_path: str) -> Path | None:
    """상대 경로 → 실제 파일. 없거나 **뿌리 밖을 가리키면** None(filestore.resolve 와 같은
    이유)."""
    base = work_root().resolve()
    target = (base / relative_path).resolve()
    if not target.is_file() or base not in target.parents:
        return None
    return target


# --- 출력 ------------------------------------------------------------------------


def _artifacts_of(db: Session, simulation_id: uuid.UUID) -> list[SimulationArtifact]:
    return list(
        db.scalars(
            select(SimulationArtifact)
            .where(SimulationArtifact.simulation_id == simulation_id)
            .order_by(SimulationArtifact.created_at, SimulationArtifact.kind)
        )
    )


def _names(db: Session, simulation: Simulation) -> tuple[str | None, str | None]:
    workspace = (
        db.get(Workspace, simulation.owner_workspace_id)
        if simulation.owner_workspace_id
        else None
    )
    requester = (
        db.get(User, simulation.requested_by_id) if simulation.requested_by_id else None
    )
    return (
        workspace.name if workspace else None,
        requester.display_name if requester else None,
    )


def _user_name(db: Session, user_id: uuid.UUID | None) -> str | None:
    found = db.get(User, user_id) if user_id else None
    return found.display_name if found else None


def to_summary(db: Session, simulation: Simulation) -> SimulationSummaryOut:
    workspace_name, requester_name = _names(db, simulation)
    return SimulationSummaryOut(
        id=simulation.id,
        name=simulation.name,
        recipe=simulation.recipe,
        status=simulation.status,
        source_kind=simulation.source_kind,
        source_ref=simulation.source_ref,
        source_meta=simulation.source_meta,
        auto_run_id=auto_run_of(simulation),
        solver=solver_of(simulation),
        solve_on=solve_on_of(simulation),
        owner_workspace_id=simulation.owner_workspace_id,
        owner_workspace_name=workspace_name,
        requested_by_id=simulation.requested_by_id,
        requested_by_name=requester_name,
        published_at=simulation.published_at,
        published_by_name=(
            _user_name(db, simulation.published_by_id) if simulation.published_at else None
        ),
        folder=simulation.folder,
        error_code=simulation.error_code,
        summary=simulation.summary,
        created_at=simulation.created_at,
        started_at=simulation.started_at,
        finished_at=simulation.finished_at,
    )


def to_out(db: Session, simulation: Simulation) -> SimulationOut:
    base = to_summary(db, simulation).model_dump()
    return SimulationOut(
        **base,
        spec=simulation.spec,
        stages=[StageOut(**one) for one in simulation.stages],
        error_message=simulation.error_message,
        artifacts=[
            ArtifactOut.model_validate(one) for one in _artifacts_of(db, simulation.id)
        ],
        attempts=simulation.attempts,
        worker_id=simulation.worker_id,
        conditions=_conditions_of(simulation),
        queue=_queue_of(db, simulation),
    )


def _queue_of(db: Session, simulation: Simulation) -> QueueOut | None:
    """대기 중인 작업의 줄(ADR 0011) — 같은 솔버의 대기 · 내 앞 · 사람 수 · 도는 것 · 워커."""
    if simulation.status != "queued":
        return None
    solver = solver_of(simulation)
    solver_of_row = func.coalesce(Simulation.spec["solver"].astext, "ansys")
    same = (Simulation.deleted_at.is_(None), solver_of_row == solver)
    mine = Simulation.requested_by_id.is_not_distinct_from(simulation.requested_by_id)
    queued, ahead, people = db.execute(
        select(
            func.count(),
            func.count().filter(mine, Simulation.created_at < simulation.created_at),
            func.count(func.distinct(Simulation.requested_by_id)),
        ).where(*same, Simulation.status == "queued")
    ).one()
    running = db.scalar(
        select(func.count()).where(*same, Simulation.status.in_(RUNNING_STATUSES))
    )
    living = _living_workers(db)
    held, held_by = _hold_of(db, simulation, living)
    alive = -1 if living is None else sum(1 for row in living if _takes(row, solver))
    return QueueOut(
        solver=solver,
        queued=int(queued),
        mine_ahead=int(ahead),
        people=max(1, int(people)),
        running=int(running or 0),
        workers_alive=alive,
        held=held,
        held_by=held_by,
    )


def _living_workers(db: Session) -> list[SimulationWorker] | None:
    """살아 있는 워커 — 서버 화면(`workers_overview`)과 같은 판정(`_alive`)이다. 신호를 적는
    워커가 하나도 없거나 요청 안에서 돌리는 설치면 **모른다**(None — `solver_availability` 와
    같은 규칙, 「모른다」 를 「없다」 로 말하지 않는다). 워커 줄은 몇 개뿐이라 한 번에
    읽는다."""
    if get_settings().jobs_inline:
        return None
    rows = list(db.scalars(select(SimulationWorker)))
    if not rows:
        return None
    now = _now()
    return [row for row in rows if _alive(row, now)]


def _hold_of(
    db: Session, simulation: Simulation, living: list[SimulationWorker] | None
) -> tuple[str | None, HeldBy | None]:
    """대기 중인 작업이 **워커가 비어도 안 집히는 까닭**(`QueueOut.held`) — 그 풀 곳을 집는
    워커가 없거나(ADR 0020 — 운영자가 할 일이다), STE 동시 한도가 찼다(E-6 — 기다리면 된다).
    앞의 것이 먼저다: 집을 워커가 없으면 한도는 따질 까닭이 없다."""
    place = solve_on_of(simulation)
    if living is not None and _place_stranded(living, solver_of(simulation), place):
        return PLACE_HELD[place], "places"
    reason = _ste_hold(db, simulation)
    return (reason, "ste_limit") if reason else (None, None)


def _conditions_of(simulation: Simulation) -> ConditionsOut:
    """작업 폴더의 점 파일을 찾아 조건 줄로 편다. **못 읽으면 비워 둔다.**"""
    hex_id = simulation.id.hex
    path = work_root() / hex_id[:2] / hex_id / TOPOLOGY_NAME
    if not path.is_file():
        return ConditionsOut()
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
        recipe = parse_spec(simulation.spec).recipe
    except (OSError, ValueError, ValidationError):
        logger.warning("조건을 읽지 못했습니다 — 화면에는 비워 둡니다", exc_info=True)
        return ConditionsOut()
    return conditions_out(payload, recipe=recipe)


def conditions_out(payload: dict[str, Any], *, recipe: str) -> ConditionsOut:
    """CAD 가 보낸 조건을 화면이 읽을 줄로 편다.

    **반영한 것 · 넘긴 것 · 막은 것**을 그대로 보여 준다 — 조건을 넣었는데 결과가 같을 때,
    그것이 무시된 것인지 원래 그런 것인지 사람이 알 수 있어야 한다.

    **다물체 동역학은 기구 줄로 편다**(`_mechanism_lines`) — 구조 조건 읽기로 펴면 조인트 ·
    구동 · 이력이 사라지고 「구속 없는 강체」 만 남는다(ADR 0017).
    """
    if recipe == multibody.MULTIBODY:
        return _mechanism_lines(payload)
    try:
        found = condition_model.read(payload, recipe=recipe)
        system = units.declared_in(payload)
    except (ValueError, ValidationError):
        logger.warning("조건을 읽지 못했습니다 — 화면에는 비워 둡니다", exc_info=True)
        return ConditionsOut()

    def faces(region: str) -> str:
        """그 영역이 **면 몇 개**로 풀렸나 — 없으면 빈 글자.

        **면 수가 안 보이면 줄어든 것을 모른다.** CAD 의 선택 규칙 `near` 가 2026-10-02
        (CompCore v0.4.0)부터 「가장 가까운 **하나**」 로 바뀌었다 — 볼트 구멍 넷을 잡던 규칙이
        하나만 잡아도 이름(`fixed_support · bolt_holes`)은 똑같다. 그러면 주파수만 달라지고
        화면은 아무 말도 안 한다.
        """
        group = (payload.get("regions") or {}).get(region)
        if not isinstance(group, list) or not group:
            return ""
        # 선택 그룹은 면 · 엣지 · 점을 담는다 — 지문의 모양이 종류를 말한다(점은 `point`).
        # 쉘 파트의 두께 쪽 면은 면으로 센다 — 사람이 CAD 에서 고른 것이 면이다.
        first = group[0] if isinstance(group[0], dict) else {}
        unit = next(
            (
                word
                for key, word in (("centroid", "면"), ("point", "점"), ("midpoint", "모서리"))
                if key in first
            ),
            "자리",
        )
        return f" · {unit} {len(group)}"

    lines: list[ConditionLine] = []
    for frame in found.frames:
        lines.append(
            ConditionLine(
                kind="frame",
                label=f"좌표계 {frame.name}",
                detail=f"원점 {tuple(round(one, 3) for one in frame.origin)}",
            )
        )
    for rule in found.constraints:
        lines.append(
            ConditionLine(
                kind="constraint",
                label=rule.name,
                detail=f"{rule.kind} · {rule.region}{faces(rule.region)}",
            )
        )
    for pair in found.contacts:
        lines.append(
            ConditionLine(
                kind="contact",
                label=pair.name,
                detail=f"{pair.kind} · {pair.source} ↔ {pair.target}",
            )
        )
    for load in found.loads:
        size = f"{load.magnitude:g} {load.unit}" if load.magnitude is not None else ""
        lines.append(
            ConditionLine(
                kind="load",
                label=load.name,
                detail=f"{load.kind} {size}".strip() + faces(load.region),
            )
        )
    for psd in found.psd:
        # 랜덤 진동의 가진 — 표의 Grms 와 범위를 보인다(모든 고정 지지를 흔든다).
        table = psd.table
        lines.append(
            ConditionLine(
                kind="load",
                label=psd.name,
                detail=(
                    f"가속도 PSD {random_vibration.grms(table):.3g} Grms · "
                    f"{table[0][0]:g}~{table[-1][0]:g} Hz · 방향 "
                    f"{tuple(round(one, 3) for one in psd.direction)}"
                ),
            )
        )
    for hint in found.mesh_hints:
        parts = [f"요소 {hint.element_size:g}"] if hint.element_size is not None else []
        parts += [
            one
            for one in (_METHOD_WORDS.get(hint.method), _ORDER_WORDS.get(hint.order))
            if one
        ]
        lines.append(
            ConditionLine(kind="mesh", label=f"메시 {hint.region}", detail=" · ".join(parts))
        )
    for one in found.body_settings:
        lines.append(
            ConditionLine(kind="body", label=f"파트 {one.name}", detail=one.describe())
        )
    for note in found.skipped:
        lines.append(
            ConditionLine(kind="load", label=note.what, status="skipped", why=note.why)
        )
    for note in found.refused:
        lines.append(
            ConditionLine(kind="constraint", label=note.what, status="refused", why=note.why)
        )
    return ConditionsOut(
        lines=lines, unit_system=system.key, prestressed=found.prestressed, drives=found.drives
    )


def _mechanism_lines(payload: dict[str, Any]) -> ConditionsOut:
    """다물체 점 파일(사슬 하나의 보기) → 기구 줄: 해석 설정 · 파트(강체 질량 · 무게중심) ·
    좌표계 · 조인트 · 구동 · 중력 · 이력, 그리고 넘긴 것 · 막은 것.

    **알릴 것(바닥과 안 이어진 파트 · 출발 충격)은 그 줄의 까닭 칸에 「주의」 로 싣는다** —
    막지 않는다. 막은 줄(`refused`)이 있으면 화면의 실행 단추가 그 줄로 막힌다(작업을 만드는
    길도 같은 까닭으로 막는다 — `conditions_gap`).
    """
    found = multibody.read(payload)
    try:
        system = units.declared_in(payload).key
    except ValueError:
        system = ""
    lines: list[ConditionLine] = []
    if found.settings is not None:
        made = found.settings
        parts = [f"종료 시간 {made.end_time_s:g} s", f"결과 저장 {made.output_count}회"]
        if made.max_time_step_s is not None:
            parts.append(f"최대 시간 간격 {made.max_time_step_s:g} s")
        lines.append(
            ConditionLine(
                kind="analysis",
                label=f"다물체 동역학 「{found.case}」",
                detail=" · ".join(parts),
            )
        )
    for body in found.bodies:
        lines.append(
            ConditionLine(
                kind="body",
                label=f"파트 「{body.name}」",
                detail=(
                    f"강체 · 질량 {body.mass_kg:.4g} kg · 무게중심 {_mm(body.center_m)} mm"
                ),
            )
        )
    for frame in found.frames:
        lines.append(
            ConditionLine(
                kind="frame",
                label=f"좌표계 「{frame.name}」",
                detail=f"원점 {_mm(frame.origin_m)} mm · Z 축 {_axis(frame.z_axis)}",
            )
        )
    for joint in found.joints:
        lines.append(
            ConditionLine(
                kind="joint",
                label=f"조인트 「{joint.name}」",
                detail=(
                    f"{multibody.JOINT_LABELS[joint.kind]} · {_part_word(joint.base)} → "
                    f"{_part_word(joint.action)} · 좌표계 「{joint.frame}」"
                ),
            )
        )
    for driver in found.drivers:
        size = f"{driver.value:g} {driver.unit}"
        si = _DRIVER_SI[driver.kind]
        if driver.unit != si:
            size += f" ({driver.value_si:.6g} {si})"
        ramp = f" · 시간별 배율 {len(driver.table)}점" if driver.table else ""
        lines.append(
            ConditionLine(
                kind="driver",
                label=f"구동 「{driver.name}」",
                detail=(
                    f"{multibody.DRIVER_LABELS[driver.kind]} {size} · 조인트 "
                    f"「{driver.joint}」{ramp}"
                ),
            )
        )
    for element in found.force_elements:
        ends = (
            f"좌표계 「{element.base_at}」 → 「{element.action_at}」"
            if element.kind == "spring_damper"
            else f"좌표계 「{element.frame}」"
        )
        lines.append(
            ConditionLine(
                kind="force_element",
                label=f"{multibody.FORCE_ELEMENT_LABELS[element.kind]} 「{element.name}」",
                detail=(
                    f"{_part_word(element.base)} → {_part_word(element.action)} · {ends} · "
                    f"{element.written}"
                ),
            )
        )
    for load in found.body_loads:
        ramp = f" · 시간별 배율 {len(load.table)}점" if load.table else ""
        x, y, z = load.vector_si
        norm = math.sqrt(x * x + y * y + z * z) or 1.0
        direction = (x / norm, y / norm, z / norm)
        lines.append(
            ConditionLine(
                kind="body_load",
                label=f"{multibody.BODY_LOAD_LABELS[load.kind]} 「{load.name}」",
                detail=(
                    f"{load.magnitude:g} {load.unit} · 파트 「{load.body}」 · 좌표계"
                    f" 「{load.frame}」 원점 · 방향 {_axis(direction)}(공간에 고정){ramp}"
                ),
            )
        )
    for row in found.initial:
        lines.append(
            ConditionLine(
                kind="initial",
                label=f"{multibody.INITIAL_LABELS['velocity']} 「{row.on}」",
                detail=(
                    f"{_axis(row.vector)} {row.unit} · 파트 "
                    + ", ".join(f"「{one}」" for one in row.bodies)
                    + " · 조인트와 맞지 않는 성분은 덜어 냅니다"
                ),
            )
        )
    if found.gravity is not None:
        lines.append(
            ConditionLine(
                kind="load",
                label=f"하중 「{found.gravity.name}」",
                detail=(
                    f"표준 중력 {found.gravity.acceleration_m_s2:g} m/s² · 방향 "
                    f"{_axis(found.gravity.direction)}"
                ),
            )
        )
    for history in found.histories:
        # 틀(성분의 축)은 CompCore ADR 0014 의 12 를 따른다 — 결과에 적을 일이라(M-2) 여기는
        # 무엇을 남기나만.
        detail = _HISTORY_WORDS[history.kind]
        if history.kind == "body_motion":
            place = f"좌표계 「{history.at}」 원점" if history.at else "무게중심"
            detail = f"{place}의 {detail}"
        lines.append(
            ConditionLine(
                kind="history",
                label=f"{multibody.HISTORY_LABELS[history.kind]} 「{history.target}」",
                detail=detail,
            )
        )
    for flag in found.warnings:
        # 그 조건의 줄에 단다(둘이면 잇는다) — 없으면(받지 않아 줄이 없는 것) 따로 한 줄.
        note = f"주의 — {flag.why}"
        index = next(
            (number for number, line in enumerate(lines) if line.label == flag.what), None
        )
        if index is None:
            lines.append(ConditionLine(kind=flag.kind, label=flag.what, why=note))
        else:
            before = lines[index].why
            lines[index] = lines[index].model_copy(
                update={"why": f"{before} {note}" if before else note}
            )
    for flag in found.skipped:
        lines.append(
            ConditionLine(kind=flag.kind, label=flag.what, status="skipped", why=flag.why)
        )
    for flag in found.refused:
        lines.append(
            ConditionLine(kind=flag.kind, label=flag.what, status="refused", why=flag.why)
        )
    return ConditionsOut(lines=lines, unit_system=system)


#: 구동 종류 → SI 단위(조건 줄이 적힌 단위와 다르면 함께 보인다).
_DRIVER_SI = {
    "angle": "rad",
    "angular_velocity": "rad/s",
    "angular_acceleration": "rad/s^2",
    "displacement": "m",
    "velocity": "m/s",
    "acceleration": "m/s^2",
}
#: 이력 요청 → 무엇을 시간별로 남기나(조건 줄).
_HISTORY_WORDS = {
    "joint_reaction": "힘 · 모멘트",
    "driver_effort": "토크 · 힘",
    "body_motion": "변위 · 속도 · 가속도 · 각속도 · 각가속도",
}


def _mm(point_m: tuple[float, float, float]) -> str:
    """m 의 점 → mm 글자. 0.0001 mm 아래는 버린다 — 질량 특성의 셈 찌꺼기(-6.7e-17 mm)를
    값처럼 보이지 않는다."""
    return "(" + ", ".join(f"{round(one * 1e3, 4) + 0.0:g}" for one in point_m) + ")"


def _axis(vector: tuple[float, float, float]) -> str:
    """단위 벡터 → 글자. -0 은 0 으로 적는다."""
    return "(" + ", ".join(f"{round(one, 4) + 0.0:g}" for one in vector) + ")"


def _part_word(name: str) -> str:
    return "바닥" if name == multibody.GROUND else f"「{name}」"


#: 메시 칸의 값 → 사람의 말(조건 줄).
_METHOD_WORDS = {
    "tetrahedrons": "사면체",
    "hex_dominant": "육면체 우세",
    "sweep": "스윕",
    "multizone": "멀티존",
}
_ORDER_WORDS = {"linear": "1차", "quadratic": "2차"}


def recipes() -> list[RecipeOut]:
    """레시피와 그 스펙의 JSON 스키마 — 화면 · API 를 부르는 쪽이 무엇을 걸 수 있는지 읽는다.
    목록도 스키마도 스펙 모델에서 나온다(`SPEC_MODELS`) — 손으로 적지 않는다."""
    return [
        RecipeOut(
            name=name,
            runnable=name in RUNNABLE_RECIPES,
            schema=model.model_json_schema(),
        )
        for name, model in SPEC_MODELS.items()
    ]


# --- 조회 ------------------------------------------------------------------------


def _visible(user: User) -> Select[tuple[Simulation]]:
    query = select(Simulation).where(Simulation.deleted_at.is_(None))
    if user.is_system_admin:
        return query
    return query.where(_seen_by(user))


def _seen_by(user: User) -> ColumnElement[bool]:
    """**내 것이거나 게시된 것.** 시스템 관리자는 이 조건 없이 다 본다(`_visible`)."""
    return or_(Simulation.requested_by_id == user.id, Simulation.published_at.is_not(None))


def _require_owner(user: User, simulation: Simulation) -> None:
    """작업을 바꾸는 일은 **건 사람이나 시스템 관리자만** — 남의 작업은 게시돼도 읽기만
    한다."""
    if user.is_system_admin or simulation.requested_by_id == user.id:
        return
    raise Forbidden(
        code("SIMULATIONS", 8),
        "건 사람이나 시스템 관리자만 할 수 있습니다 — 게시된 결과는 읽기만 합니다.",
    )


def get_visible(db: Session, *, user: User, simulation_id: uuid.UUID) -> Simulation:
    """**없는 것과 못 보는 것을 같게 답한다** — 403 으로 가르면 id 가 존재한다는 사실이
    샌다."""
    found = db.scalar(_visible(user).where(Simulation.id == simulation_id))
    if found is None:
        raise NotFound(code("SIMULATIONS", 5), "해석 작업을 찾을 수 없습니다.")
    return found


def list_visible(
    db: Session,
    *,
    user: User,
    status: str | None,
    workspace_slug: str | None,
    limit: int,
    offset: int,
    scope: str | None = None,
    folder: str | None = None,
) -> tuple[list[Simulation], int]:
    """`scope` — `mine`(내가 건 것) · `published`(게시된 것). 비우면 볼 수 있는 것 전부.
    `folder` — None 이면 전부, 빈 것이면 폴더에 넣지 않은 것만, 아니면 그 폴더와 그 아래."""
    query = _scoped(user, scope)
    if folder is not None:
        query = folders.narrowed(query, Simulation.folder, folder, bool(folder), _BAD_FOLDER)
    if status:
        query = query.where(Simulation.status == status)
    if workspace_slug:
        query = query.where(
            Simulation.owner_workspace_id == workspace_by_slug(db, workspace_slug).id
        )
    total = int(db.scalar(select(func.count()).select_from(query.subquery())) or 0)
    rows = list(
        db.scalars(query.order_by(Simulation.created_at.desc()).limit(limit).offset(offset))
    )
    return rows, total


def _scoped(user: User, scope: str | None) -> Select[tuple[Simulation]]:
    query = _visible(user)
    if scope == "mine":
        return query.where(Simulation.requested_by_id == user.id)
    if scope == "published":
        return query.where(Simulation.published_at.is_not(None))
    return query


# --- 폴더 — 해석 작업 · DOE 가 한 폴더 공간을 나눠 쓴다(ADR 0013) -------------------------

#: 폴더 경로가 틀렸을 때 · 폴더째 옮길 수 없을 때.
_BAD_FOLDER = code("SIMULATIONS", 37)
_BAD_RENAME = code("SIMULATIONS", 38)


def job_folders(db: Session, *, user: User, scope: str | None) -> list[folders.FolderOut]:
    """보이는 작업(`scope`)이 놓인 폴더와 **바로 그 폴더에** 있는 작업 수 — 위 폴더도
    빠짐없이(나무를 그린다)."""
    visible = _scoped(user, scope).subquery()
    return folders.tree(db, visible.c.folder)


def move_jobs(db: Session, *, user: User, ids: list[uuid.UUID], folder: str) -> int:
    """작업 여럿을 한 폴더로(메시 수렴 수준도 따라간다). **하나라도 못 옮기면(안 보이거나 남의
    것) 아무것도 안 옮긴다** — 반만 옮기면 사람은 무엇이 남았는지 모른다."""
    path = folders.normalize(folder, _BAD_FOLDER)
    for one in _jobs_to_move(db, user, ids):
        one.folder = path
    db.commit()
    return len(set(ids))


def _jobs_to_move(db: Session, user: User, ids: list[uuid.UUID]) -> list[Simulation]:
    rows = list(db.scalars(_visible(user).where(Simulation.id.in_(ids))))
    if len(rows) != len(set(ids)):
        raise NotFound(code("SIMULATIONS", 5), "해석 작업을 찾을 수 없습니다.")
    for one in rows:
        _require_owner(user, one)
    # 수준은 목록에 따로 안 선다 — 원래 작업을 따라가야 같은 폴더에서 찾는다.
    return _with_levels(db, user, rows)


def rename_folder(db: Session, *, user: User, path: str, to: str) -> int:
    """폴더를 옮긴다 · 이름을 바꾼다 — 하위 폴더까지 함께, `to` 가 있으면 합친다. **내 작업만**
    옮긴다(폴더는 사람이 제 것을 나누는 자리다 — 남의 게시 작업이 같은 이름의 폴더에 있어도
    그대로 둔다). 지운 작업도 따라간다. 옮긴 작업 수를 돌려준다."""
    old, new = folders.checked_rename(path, to, _BAD_RENAME)
    if new == old:
        return 0
    rows = list(
        db.scalars(
            select(Simulation).where(
                Simulation.requested_by_id == user.id, folders.under(Simulation.folder, old)
            )
        )
    )
    for one in rows:
        one.folder = folders.renamed(one.folder, old, new, _BAD_RENAME)
    db.commit()
    return len(rows)


def study_folders(db: Session, *, user: User, scope: str | None) -> list[folders.FolderOut]:
    """DOE 목록의 폴더 나무 — 폴더마다 **바로 그 폴더에** 있는 DOE 수."""
    counts: dict[str, int] = {}
    for one in list_studies(db, user=user, scope=scope):
        counts[one.folder] = counts.get(one.folder, 0) + 1
    return _tree_of(counts)


def _tree_of(counts: dict[str, int]) -> list[folders.FolderOut]:
    """폴더마다의 수 → 나무의 줄들 — 위 폴더도 빠짐없이(0 개로), 맨 위는 늘 있다."""
    every = dict(counts)
    for path in counts:
        parts = path.split("/") if path else []
        for depth in range(1, len(parts)):
            every.setdefault("/".join(parts[:depth]), 0)
    every.setdefault("", 0)
    return [folders.FolderOut(path=path, count=every[path]) for path in sorted(every)]


def move_studies(db: Session, *, user: User, ids: list[str], folder: str) -> int:
    """DOE 여럿을 한 폴더로 — **그 설계점 작업들을** 옮긴다(앞선 시도 · 메시 수렴 수준까지,
    내가 건 점만 — 시스템 관리자는 모두). 하나라도 못 옮기면 아무것도 안 옮긴다."""
    path = folders.normalize(folder, _BAD_FOLDER)
    for one in _studies_to_move(db, user, ids):
        one.folder = path
    db.commit()
    return len(dict.fromkeys(ids))


def _studies_to_move(db: Session, user: User, ids: list[str]) -> list[Simulation]:
    picked: list[Simulation] = []
    for study_id in dict.fromkeys(ids):
        points = _study_points(db, user, study_id, every=True)
        if not points:
            raise NotFound(code("SIMULATIONS", 16), "그 DOE 를 찾을 수 없습니다.")
        _require_study_owner(user, points)
        picked.extend(_with_levels(db, user, _my_points(user, points)))
    return picked


# --- 「해석」 목록 — 항목은 단일 해석 하나이거나 DOE 한 벌이다(ADR 0014) --------------------

#: 목록에 따로 서지 않는 작업 — DOE 설계점은 그 DOE 줄을 펼쳐 보고, 메시 수렴 수준은 원래
#: 작업의 검증 탭에서 본다.
FOLDED_KINDS = ("doe_point", "mesh_check")
JOB_KEY = "job:"
DOE_KEY = "doe:"


def _singles(user: User, scope: str | None) -> Select[tuple[Simulation]]:
    return _scoped(user, scope).where(Simulation.source_kind.notin_(FOLDED_KINDS))


def list_items(
    db: Session,
    *,
    user: User,
    scope: str | None = None,
    kind: Literal["job", "doe"] | None = None,
    status: str | None = None,
    folder: str | None = None,
    workspace_slug: str | None = None,
    limit: int,
    offset: int,
) -> tuple[list[ItemOut], int]:
    """「해석」 목록 — **단일 해석과 DOE 한 벌이 한 줄씩**, 만든 차례로(새것이 위).

    DOE 설계점 · 메시 수렴 수준은 줄로 서지 않는다 — 설계점은 DOE 줄을 펼쳐 보고, 수준은 원래
    작업의 검증 탭에서 본다. 같은 것이 두 줄(낱개 설계점 200줄 + DOE 한 줄)로 보이면 사람은
    무엇이 「한 건」 인지 잃는다.

    **`status` 를 주면 낱개로 편다** — 「지금 대기 · 실패 중인 작업 전부」 는 설계점 하나하나가
    답이다(줄 보기). 그때는 설계점까지 작업 줄로 낸다.
    """
    workspace = workspace_by_slug(db, workspace_slug).id if workspace_slug else None
    if status:
        rows, total = list_visible(
            db,
            user=user,
            status=status,
            workspace_slug=workspace_slug,
            limit=limit,
            offset=offset,
            scope=scope,
            folder=folder,
        )
        return [_job_item(db, one) for one in rows], total

    singles: list[Simulation] = []
    single_total = 0
    if kind != "doe":
        query = _singles(user, scope)
        if folder is not None:
            query = folders.narrowed(
                query, Simulation.folder, folder, bool(folder), _BAD_FOLDER
            )
        if workspace is not None:
            query = query.where(Simulation.owner_workspace_id == workspace)
        single_total = int(db.scalar(select(func.count()).select_from(query.subquery())) or 0)
        # 앞쪽 몇 줄만 — DOE 와 섞어 자르므로 이 쪽의 `offset + limit` 줄이면 충분하다.
        singles = list(
            db.scalars(query.order_by(Simulation.created_at.desc()).limit(offset + limit))
        )
    studies: list[StudySummaryOut] = []
    if kind != "job":
        studies = list_studies(
            db, user=user, scope=scope, folder=folder, workspace_id=workspace
        )
    merged: list[tuple[datetime, Simulation | StudySummaryOut]] = [
        *((one.created_at, one) for one in singles),
        *((one.created_at, one) for one in studies),
    ]
    merged.sort(key=lambda pair: pair[0], reverse=True)
    page = [
        _job_item(db, one) if isinstance(one, Simulation) else _doe_item(one)
        for _, one in merged[offset : offset + limit]
    ]
    return page, single_total + len(studies)


def _job_item(db: Session, simulation: Simulation) -> ItemOut:
    return ItemOut(kind="job", key=f"{JOB_KEY}{simulation.id}", job=to_summary(db, simulation))


def _doe_item(study: StudySummaryOut) -> ItemOut:
    return ItemOut(kind="doe", key=f"{DOE_KEY}{study.study_id}", study=study)


def item_folders(db: Session, *, user: User, scope: str | None) -> list[folders.FolderOut]:
    """「해석」 목록의 폴더 나무 — 폴더마다 **바로 그 폴더에** 있는 항목 수(단일 해석 +
    DOE)."""
    counts: dict[str, int] = {}
    singles = _singles(user, scope).subquery()
    for path, count in db.execute(
        select(singles.c.folder, func.count()).group_by(singles.c.folder)
    ).all():
        counts[path] = counts.get(path, 0) + int(count)
    for one in list_studies(db, user=user, scope=scope):
        counts[one.folder] = counts.get(one.folder, 0) + 1
    return _tree_of(counts)


def move_items(db: Session, *, user: User, keys: list[str], folder: str) -> int:
    """항목 여럿(`job:<id>` · `doe:<스터디 id>`)을 한 폴더로 — DOE 는 그 설계점 작업들이, 단일
    해석은 그 메시 수렴 수준까지 옮겨 간다. **하나라도 못 옮기면 아무것도 안 옮긴다.**"""
    path = folders.normalize(folder, _BAD_FOLDER)
    jobs: list[uuid.UUID] = []
    studies: list[str] = []
    for key in dict.fromkeys(keys):
        if key.startswith(JOB_KEY):
            try:
                jobs.append(uuid.UUID(key.removeprefix(JOB_KEY)))
            except ValueError:
                raise NotFound(
                    code("SIMULATIONS", 5), "해석 작업을 찾을 수 없습니다."
                ) from None
        elif key.startswith(DOE_KEY):
            studies.append(key.removeprefix(DOE_KEY))
        else:
            raise AppError(
                _BAD_FOLDER,
                f"「{key}」 — 항목은 `job:<작업 id>` 나 `doe:<스터디 id>` 로 가리킵니다.",
                status=400,
            )
    picked = [
        *(_jobs_to_move(db, user, jobs) if jobs else []),
        *(_studies_to_move(db, user, studies) if studies else []),
    ]
    for one in picked:
        one.folder = path
    db.commit()
    return len(jobs) + len(studies)


def result_json(db: Session, *, user: User, simulation_id: uuid.UUID) -> dict[str, Any]:
    """결과 요약(`result.json`)을 그대로 돌려준다.

    **DB 에 옮겨 담지 않는다.** 모드 목록 · 참여계수는 해석이 낸 파일이 정본이고, 그것을 표로
    복사하면 두 벌이 갈린다 — 그리고 갈린 쪽을 화면이 그린다. 파일이 없으면(아직 안 끝났거나
    옛 작업) 404 가 아니라 **왜 없는지** 를 말한다.
    """
    return _result_of(db, get_visible(db, user=user, simulation_id=simulation_id))


def _result_of(db: Session, simulation: Simulation) -> dict[str, Any]:
    artifact = db.scalar(
        select(SimulationArtifact).where(
            SimulationArtifact.simulation_id == simulation.id,
            SimulationArtifact.kind == "result_json",
        )
    )
    if artifact is None:
        raise NotFound(
            code("SIMULATIONS", 10),
            "결과 요약이 아직 없습니다."
            if simulation.status != "done"
            else "이 작업에는 결과 요약이 없습니다(결과 추출 전에 만들어진 작업입니다).",
            details={"status": simulation.status},
        )
    path = resolve_work_path(artifact.relative_path)
    if path is None:
        raise Forbidden(
            code("SIMULATIONS", 7),
            "결과 요약 파일이 작업 폴더에 없습니다. "
            "작업 폴더(WORK_DIR)가 함께 복구됐는지 확인하세요.",
        )
    loaded: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
    return loaded


def _mass_of(summary: dict[str, Any]) -> float | None:
    """요약의 질량. **0 은 없는 값이다** — 질량이 0 인 형상은 없고, 2026-10-23 전의 작업은
    kg 을 소수 넷째 자리로 잘라 작은 부품(0.029 g)이 0 으로 남았다. 0 으로 내면 비교 · AI 가
    그것을 값으로 믿는다(다시 실행하면 유효숫자로 남는다 — `core/numbers.py`)."""
    found = summary.get("mass_kg")
    return float(found) if isinstance(found, int | float) and found > 0 else None


def _masses_of(summary: dict[str, Any]) -> dict[str, float]:
    """요약의 바디별 질량 — 숫자만(옛 작업은 칸이 없다)."""
    found = summary.get("mass_by_body")
    if not isinstance(found, dict):
        return {}
    return {
        str(name): float(kg)
        for name, kg in found.items()
        if isinstance(kg, int | float) and not isinstance(kg, bool)
    }


def values_of(db: Session, *, user: User, simulation_id: uuid.UUID) -> ValuesOut:
    """견줄 값(mm · MPa · N · Hz) — 스터디 비교와 같은 `core_values.read` 로 꺼낸다. 결과가
    아직 없으면 `result_json` 과 같은 말(왜 없는지)로 거절한다."""
    simulation = get_visible(db, user=user, simulation_id=simulation_id)
    found = core_values.read(_result_of(db, simulation))
    summary = simulation.summary or {}
    return ValuesOut(
        simulation_id=simulation.id,
        recipe=simulation.recipe,
        solver=solver_of(simulation),
        mass_kg=_mass_of(summary),
        mass_by_body=_masses_of(summary),
        nodes=found.nodes,
        first_elastic_hz=found.first_elastic_hz,
        frequencies=found.frequencies,
        max_displacement_mm=found.max_displacement_mm,
        max_von_mises_mpa=found.max_von_mises_mpa,
        max_equivalent_plastic_strain=found.max_equivalent_plastic_strain,
        reactions_n=found.reactions_n,
        bolts_n=found.bolts_n,
        probe_vectors_mm=found.probe_vectors_mm,
        probe_strains=found.probe_strains,
        relative_mm=found.relative_mm,
        peak_hz=found.peak_hz,
        peak_displacement_mm=found.peak_displacement_mm,
        probe_peaks_hz=found.probe_peaks_hz,
        probe_grms=found.probe_grms,
        probes_mm=found.probes_mm,
        joint_force_n=found.joint_force_n,
        joint_moment_nmm=found.joint_moment_nmm,
        driver_torque_nmm=found.driver_torque_nmm,
        driver_torque_rms_nmm=found.driver_torque_rms_nmm,
        driver_force_n=found.driver_force_n,
        driver_force_rms_n=found.driver_force_rms_n,
        motion_displacement_mm=found.motion_displacement_mm,
        motion_velocity_mm_s=found.motion_velocity_mm_s,
        motion_acceleration_mm_s2=found.motion_acceleration_mm_s2,
    )


#: 전체 다운로드에 함께 넣는 메모 — 묶음에 못 넣은 산출물과 그 까닭.
ARCHIVE_MISSING_NOTE = "빠진_파일.txt"


def artifacts_archive(
    db: Session, *, user: User, simulation_id: uuid.UUID
) -> tuple[Path, str]:
    """그 작업의 **산출물 전부를 ZIP 하나로** — (임시 파일, 내려받을 이름). 부른 쪽이 보낸 뒤
    지운다.

    낱개 다운로드와 같은 사람이 받는다(`get_visible` — 남의 게시 결과도). 솔버 결과(`.rst`)는
    수백 MB 라 메모리에 담지 않고 **작업 폴더 디스크에** 쓴다(`/tmp` 는 작을 수 있다). 압축은
    가볍게 한다 — 그림 · 결과 파일은 이미 압축돼 있어 세게 눌러도 시간만 든다.

    정리했거나 복구되지 않아 파일이 없는 산출물은 **조용히 빼지 않는다** — 묶음 안의
    `빠진_파일.txt` 에 무엇이 왜 없는지 적는다. 하나도 없으면 낱개 다운로드처럼 멈춘다.
    """
    simulation = get_visible(db, user=user, simulation_id=simulation_id)
    present: list[tuple[SimulationArtifact, Path]] = []
    missing: list[SimulationArtifact] = []
    for artifact in _artifacts_of(db, simulation.id):
        path = resolve_work_path(artifact.relative_path)
        if path is None or not path.is_file():
            missing.append(artifact)
        else:
            present.append((artifact, path))
    if not present:
        raise Forbidden(
            code("SIMULATIONS", 7),
            "내려받을 산출물 파일이 작업 폴더에 없습니다. 정리했거나, 작업 폴더(WORK_DIR)가 "
            "함께 복구되지 않았습니다.",
        )
    folder = work_root() / ".archives"
    folder.mkdir(parents=True, exist_ok=True)
    handle, raw = tempfile.mkstemp(suffix=".zip", dir=folder)
    os.close(handle)
    target = Path(raw)
    used: set[str] = set()
    try:
        with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED, compresslevel=1) as bundle:
            for artifact, path in present:
                # 같은 이름이 두 단계에서 나오면 단계 폴더로 가른다 — 덮어쓰면 하나가 사라진다.
                name = artifact.filename
                if name in used:
                    name = f"{artifact.stage}/{artifact.filename}"
                used.add(name)
                bundle.write(path, arcname=name)
            if missing:
                bundle.writestr(
                    ARCHIVE_MISSING_NOTE,
                    "작업 폴더에 없어 넣지 못한 산출물입니다 — 중간 파일을 정리했거나, "
                    "작업 폴더가 함께 복구되지 않았습니다. 다시 필요하면 작업을 다시 "
                    "실행하세요.\n\n"
                    + "".join(f"{one.filename}\t{one.stage}\t{one.kind}\n" for one in missing),
                )
    except Exception:
        target.unlink(missing_ok=True)
        raise
    stem = clean(simulation.name).replace("/", "_").strip() or "해석작업"
    return target, f"{stem}_파일.zip"


def artifact_for_download(
    db: Session, *, user: User, simulation_id: uuid.UUID, artifact_id: uuid.UUID
) -> tuple[SimulationArtifact, Path]:
    get_visible(db, user=user, simulation_id=simulation_id)
    artifact = db.scalar(
        select(SimulationArtifact).where(
            SimulationArtifact.id == artifact_id,
            SimulationArtifact.simulation_id == simulation_id,
        )
    )
    if artifact is None:
        raise NotFound(code("SIMULATIONS", 6), "산출물을 찾을 수 없습니다.")
    path = resolve_work_path(artifact.relative_path)
    if path is None:
        # **조용히 빈 파일을 주지 않는다.** 백업을 DB 만 되돌리면 이 상태가 된다.
        raise Forbidden(
            code("SIMULATIONS", 7),
            "산출물 파일이 작업 폴더에 없습니다. "
            "작업 폴더(WORK_DIR)가 함께 복구됐는지 확인하세요.",
        )
    return artifact, path


# --- 걸기 ------------------------------------------------------------------------


def _initial_stages() -> list[dict[str, Any]]:
    return [{"name": stage, "status": "pending", "detail": ""} for stage in STAGES]


def _save_input(target: Path, stream: BinaryIO) -> tuple[str, int]:
    digest = hashlib.sha256()
    size = 0
    with target.open("wb") as sink:
        while chunk := stream.read(CHUNK):
            digest.update(chunk)
            size += len(chunk)
            if size > MAX_INPUT_BYTES:
                break
            sink.write(chunk)
    return digest.hexdigest(), size


def _register_artifact(
    db: Session, simulation: Simulation, *, stage: str, spec: ArtifactSpec
) -> None:
    """같은 경로가 이미 있으면 그 행을 갱신한다 — 재시도가 같은 이름으로 다시 쓰기 때문이다."""
    relative = relative_to_root(spec.path)
    existing = db.scalar(
        select(SimulationArtifact).where(
            SimulationArtifact.simulation_id == simulation.id,
            SimulationArtifact.relative_path == relative,
        )
    )
    size = spec.path.stat().st_size
    if existing is not None:
        existing.stage = stage
        existing.kind = spec.kind
        existing.size_bytes = size
        existing.created_at = _now()
        return
    db.add(
        SimulationArtifact(
            simulation_id=simulation.id,
            stage=stage,
            kind=spec.kind,
            filename=spec.path.name,
            relative_path=relative,
            content_type=spec.content_type,
            size_bytes=size,
        )
    )


def parse_topology(raw: bytes) -> dict[str, Any]:
    """CAD 점 파일(영역 지문) 한 장을 읽는다 — **작업을 거는 길과 미리보는 길이 같은
    검사**를 한다."""
    if len(raw) > MAX_TOPOLOGY_BYTES:
        raise AppError(
            code("SIMULATIONS", 12),
            f"영역 지문 파일이 너무 큽니다 (최대 {MAX_TOPOLOGY_BYTES // 1024 // 1024}MB).",
            status=413,
        )
    try:
        parsed = json.loads(raw.decode("utf-8-sig"))
    except (UnicodeDecodeError, json.JSONDecodeError) as failure:
        raise AppError(
            code("SIMULATIONS", 13),
            f"영역 지문이 JSON 이 아닙니다: {failure}",
            status=400,
        ) from failure
    if not isinstance(parsed, dict) or "regions" not in parsed:
        raise AppError(
            code("SIMULATIONS", 13),
            "영역 지문에 regions 가 없습니다 — "
            f"CAD 가 낸 점 파일({TOPOLOGY_NAME})인지 확인하세요.",
            status=400,
        )
    return parsed


def _parsed_spec(spec_raw: dict[str, Any]) -> AnySpec:
    try:
        return parse_spec(spec_raw)
    except ValidationError as failure:
        raise AppError(
            code("SIMULATIONS", 1),
            f"스펙이 올바르지 않습니다: {describe_validation(failure.errors())}",
            status=400,
            # `json()` 을 거친다 — 검증기가 던진 예외(`ctx.error`)가 글자로 바뀐다.
            details={"errors": json.loads(failure.json(include_url=False))},
        ) from failure


def case_view(
    spec: AnySpec, payload: dict[str, Any] | None
) -> tuple[dict[str, Any] | None, core_cases.Chain | None]:
    """**해석 케이스로 나뉜 점(판 2)** 이면 스펙이 고른 사슬의 v1 보기와 그 사슬 — 아니면
    그대로.

    사슬은 스펙의 `case`(끝 케이스의 이름)로 고른다. 사슬이 하나면 비워도 된다. 레시피는 끝
    케이스의 해석 종류여야 하고, 사슬에 대상 솔버가 적혀 있으면 작업의 솔버와 같아야
    한다(CompCore
    와 정함 — 다르면 받는 쪽이 막는다)."""
    if not payload or not core_cases.is_cases(payload):
        if spec.case and core_cases.picked(payload) != spec.case:
            raise AppError(
                code("SIMULATIONS", 46),
                f"CAD 조건이 해석 케이스로 나뉘지 않았는데 케이스 「{spec.case}」 를 "
                "골랐습니다.",
                status=400,
            )
        return payload, None
    found, broken = core_cases.chains(payload)
    if broken:
        raise AppError(code("SIMULATIONS", 43), broken, status=400)
    names = [one.name for one in found]
    if spec.case is None and len(found) > 1:
        raise AppError(
            code("SIMULATIONS", 46),
            f"해석 케이스(사슬)가 {len(found)}개입니다 — 하나를 고르세요(case: "
            f"{' · '.join(names)}).",
            status=400,
            details={"cases": names},
        )
    chain = next((one for one in found if spec.case in (None, one.name)), None)
    if chain is None:
        raise AppError(
            code("SIMULATIONS", 46),
            f"케이스 「{spec.case}」 가 없습니다 — 고를 수 있는 것: {' · '.join(names)}",
            status=400,
            details={"cases": names},
        )
    why = core_cases.problem(chain, payload) or _chain_mismatch(
        spec.recipe, spec.solver, chain
    )
    if why:
        raise AppError(code("SIMULATIONS", 46), why, status=400, details={"case": chain.name})
    return core_cases.view(payload, chain), chain


def _chain_mismatch(recipe: str, solver: str, chain: core_cases.Chain) -> str:
    """작업의 레시피 · 솔버가 사슬과 맞나 — 안 맞으면 까닭."""
    if recipe != chain.kind:
        return (
            f"케이스 「{chain.name}」 은 {chain.kind} 입니다 — 작업의 해석 종류({recipe})를 "
            "맞추세요"
        )
    if chain.solver and chain.solver != solver:
        return (
            f"케이스 「{chain.name}」 의 대상 솔버는 {chain.solver} 입니다 — 작업의 "
            f"솔버({solver})와 다릅니다"
        )
    return ""


def not_runnable(recipe: str) -> str:
    """그 레시피로 작업을 만들 수 없는 까닭 — 만들 수 있으면 빈 글자."""
    if recipe in RUNNABLE_RECIPES:
        return ""
    return f"「{recipe}」 해석은 아직 풀 수 없습니다"


def _refuse_solver(spec_raw: dict[str, Any]) -> None:
    """**레시피 · 솔버 짝이 안 맞으면 만들기 전에 까닭으로 막는다**(SIMULATIONS-47) — 다물체를
    `calculix` 로, 구조 해석을 `exudyn` 으로. 다물체를 `ansys` 로 거는 것은 Mechanical 대조다
    (ADR 0017 의 M-5 — 막지 않는다, Ansys 워커가 집는다).

    스펙 검증(SIMULATIONS-1)도 막지만 그 말은 칸 이름과 허용 값의 나열이다. 모르는 솔버
    이름은 거기에 맡긴다(무엇이 되는지 그 말이 나열한다)."""
    recipe = spec_raw.get("recipe")
    solver = spec_raw.get("solver")
    if not isinstance(recipe, str) or solver not in SOLVERS:
        return
    why = solver_problem(recipe, solver)
    if why:
        raise AppError(
            code("SIMULATIONS", 47),
            why,
            status=400,
            details={
                "recipe": recipe,
                "solver": solver,
                "solvers": list(choices_of(recipe, "solver")),
            },
        )


def _doe_cases(
    spec_raw: dict[str, Any], payload: dict[str, Any] | None
) -> list[tuple[str, dict[str, Any], dict[str, Any] | None, str]]:
    """점 하나에서 걸 작업들 — (케이스, 스펙, 점 파일, 못 거는 까닭). 판 1 이면 하나(케이스는
    빈 글자).

    판 2 면 **사슬마다 하나**다. 레시피는 끝 케이스의 해석 종류로 정하고(다른 레시피의 칸은
    뺀다),
    대상 솔버가 적힌 사슬은 그 솔버로, 빈 사슬은 고른 솔버로 건다 — 한 번 가져오기에 솔버가
    섞여도 된다(CompCore 와 정함). **고른 솔버는 고른 레시피 갈래(구조 해석 · 다물체)의
    것이다** — 구조 해석으로 `ansys` 를 고른 가져오기의 다물체 사슬은 Mechanical 대조가 아니라
    그 레시피의 기본(Exudyn)으로 건다(대조는 다물체로 고르거나 사슬이 적을 때만, ADR 0017 의
    M-5). 모드 수를 안 줬으면 끝 케이스가 적은 값이다. 스펙에 `case` 가 있으면 그 사슬만
    건다."""
    if payload is None or not core_cases.is_cases(payload):
        return [("", spec_raw, payload, "")]
    found, broken = core_cases.chains(payload)
    if broken:
        return [("", spec_raw, None, broken)]
    wanted = spec_raw.get("case")
    out: list[tuple[str, dict[str, Any], dict[str, Any] | None, str]] = []
    for chain in found:
        if wanted and chain.name != wanted:
            continue
        model = SPEC_MODELS.get(chain.kind)
        if model is None or chain.kind not in RUNNABLE_RECIPES:
            # 스펙은 있어도 풀 길이 없으면 스펙을 짓지 않고 까닭만 — 사슬의 대상 솔버가
            # 우리가 모르는 이름이어도 가져오기 전체가 멈추지 않는다.
            out.append((chain.name, spec_raw, None, not_runnable(chain.kind)))
            continue
        aimed = solver_problem(chain.kind, chain.solver)
        if aimed:
            # **사슬이 적은 대상 솔버로는 못 푼다**(다물체를 calculix 로 · 모르는 이름) — 그
            # 사슬만 까닭으로 건너뛴다. 스펙을 지으면 검증 오류가 가져오기 전체를 멈춘다(앞
            # 점들은 이미 만들어졌다). 다물체를 ansys 로 적은 사슬은 Mechanical 대조로 건다.
            out.append((chain.name, spec_raw, None, f"케이스 「{chain.name}」: {aimed}"))
            continue
        raw = {key: value for key, value in spec_raw.items() if key in model.model_fields}
        raw["recipe"] = chain.kind
        raw["case"] = chain.name
        if chain.solver:
            raw["solver"] = chain.solver
        elif (chain.kind == core_cases.MULTIBODY) != (
            spec_raw.get("recipe") == core_cases.MULTIBODY
        ) or solver_problem(chain.kind, raw.get("solver")):
            # **고른 솔버가 다른 갈래의 것이거나 이 레시피가 못 받으면 그 레시피의 기본으로**
            # — 구조 해석을 CalculiX · Ansys 로 고른 가져오기의 다물체 사슬은 Exudyn 으로
            # 푼다(Ansys 로 고른 것을 Mechanical 대조로 바꾸지 않는다 — 대조는 라이선스 하나를
            # 점마다 몇 분씩 쥔다). 한 번 가져오기에 솔버가 섞여도 된다(CompCore 와 정함).
            raw.pop("solver", None)
        if "solve_on" in raw and raw["solve_on"] not in choices_of(chain.kind, "solve_on"):
            # 풀 곳도 같다 — STE 는 CalculiX 솔브 하나라 다물체는 이 서버에서 푼다.
            raw.pop("solve_on", None)
        modes = chain.end.analysis.get("modes")
        if (
            "modes" in model.model_fields
            and "modes" not in spec_raw
            and isinstance(modes, int)
        ):
            raw["modes"] = modes
        why = core_cases.problem(chain, payload)
        out.append((chain.name, raw, None if why else core_cases.view(payload, chain), why))
    if wanted and not out:
        return [(str(wanted), spec_raw, None, f"케이스 「{wanted}」 가 이 점에 없습니다")]
    return out


def create(
    db: Session,
    *,
    user: User,
    spec_raw: dict[str, Any],
    workspace_slug: str | None,
    name: str | None,
    filename: str,
    stream: BinaryIO,
    topology: bytes | None = None,
    midsurface: bytes | None = None,
    source_kind: str = "upload",
    source_ref: str | None = None,
    source_meta: dict[str, Any] | None = None,
    run_settings: dict[str, str] | None = None,
) -> Simulation:
    """작업을 건다.

    **서버 설정 중 결과를 바꾸는 값을 이 작업에 고정한다**(`run_settings` —
    `server/runtime.py`). 주지 않으면 지금 값이다. DOE 가져오기는 한 번 잰 것을 점마다, 메시
    점검 · 모드 바꿔 다시 돌리기는 원래 작업의 것을 준다.

    **스펙 검증은 여기서** — 워커가 집어 들고 나서 실패하면 사람은 「왜」 를 목록에서 찾아야
    한다. 구속이 있는데 영역 지문이 없는 것도 같은 부류라 여기서 막는다: 그대로 보내면
    1분 뒤 모델링 단계에서 같은 말을 듣는다.
    """
    _refuse_solver(spec_raw)
    spec = _parsed_spec(spec_raw)
    if spec.recipe not in RUNNABLE_RECIPES:
        raise AppError(
            code("SIMULATIONS", 2),
            f"「{spec.recipe}」 레시피는 아직 실행할 수 없습니다. "
            f"지금은 {', '.join(RUNNABLE_RECIPES)} 만 됩니다.",
            status=400,
            details={"recipe": spec.recipe, "runnable": list(RUNNABLE_RECIPES)},
        )

    if spec.solve_on == "ste":
        # 설정 · 사용 허용(2026-12-20 사용자 결정) · ccx 지문 — 모든 길이 지나는 한 곳.
        require_ste(db, user)

    # **레시피부터 본다.** `static` 은 구속을 필수로 받는 스펙이라 순서가 거꾸로면 「실행기가
    # 없다」 대신 「지문이 없다」 고 답하고, 사람은 지문을 만들어 다시 왔다가 또 거절당한다.
    held = [] if isinstance(spec, MultibodySpec) else spec.constraints
    if held and topology is None:
        raise AppError(
            code("SIMULATIONS", 11),
            f"구속 조건이 있는 해석은 CAD 가 보낸 {TOPOLOGY_NAME} 이 함께 필요합니다.",
            status=400,
            details={"regions": [one.region for one in held]},
        )
    payload = parse_topology(topology) if topology is not None else None
    # **판부터 본다** — 모르는 판이면 물성 · 조건 점검의 말(「물성이 없다」)이 틀린 까닭이
    # 된다.
    unknown = contract.problem(payload)
    if unknown:
        raise AppError(code("SIMULATIONS", 43), unknown, status=400)
    payload, chain = case_view(spec, payload)
    spec = _with_needs(spec, payload)
    if chain is not None:
        # **작업에는 사슬 하나의 v1 보기를 담는다** — 모델링 · 추출은 v1 을 읽던 그대로다.
        topology = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        source_meta = {**(source_meta or {}), "case": chain.name}
    gap = material_gap(spec, payload)
    if gap:
        raise AppError(code("SIMULATIONS", 28), gap, status=400)
    blocked = conditions_gap(spec, payload)
    if blocked:
        raise AppError(code("SIMULATIONS", 30), blocked, status=400)
    sizeless = size_gap(spec, payload)
    if sizeless:
        raise AppError(code("SIMULATIONS", 32), sizeless, status=400)
    loose = sheet_gap(spec, payload)
    if loose:
        raise AppError(code("SIMULATIONS", 33), loose, status=400)
    missing_mid = midsurface_gap(payload, has_midsurface=bool(midsurface))
    if missing_mid:
        # 만들 때 말한다 — 걸어 두면 모델링에서 멈춘다.
        raise AppError(code("SIMULATIONS", 29), missing_mid, status=400)
    if workspace_slug is None:
        if not user.is_system_admin:
            raise Forbidden(
                code("SIMULATIONS", 3),
                "전역 해석 작업은 시스템 관리자만 만들 수 있습니다. 부서를 선택하세요.",
            )
        owner_workspace_id = None
    else:
        workspace = workspace_by_slug(db, workspace_slug)
        require_member(db, workspace=workspace, user=user)
        owner_workspace_id = workspace.id

    simulation = Simulation(
        name=clean(name or filename)[:120] or "이름없음",
        recipe=spec.recipe,
        status="queued",
        spec=_stored_spec(spec),
        source_kind=source_kind,
        source_ref=clean(source_ref or filename)[:300],
        source_meta=source_meta or {},
        input_sha256="",
        owner_workspace_id=owner_workspace_id,
        requested_by_id=user.id,
        stages=_initial_stages(),
        run_settings=dict(run_settings) if run_settings else runtime.snapshot(db),
    )
    db.add(simulation)
    db.flush()

    workdir = _new_work_dir(simulation.id)
    input_path = workdir / INPUT_NAME
    sha256, size = _save_input(input_path, stream)
    if size == 0:
        input_path.unlink(missing_ok=True)
        db.rollback()
        raise AppError(code("SIMULATIONS", 4), "입력 형상이 빈 파일입니다.", status=400)
    if size > MAX_INPUT_BYTES:
        input_path.unlink(missing_ok=True)
        db.rollback()
        raise AppError(
            code("SIMULATIONS", 4),
            f"입력 형상이 너무 큽니다 (최대 {MAX_INPUT_BYTES // 1024 // 1024}MB).",
            status=413,
        )
    spec_path = workdir / "spec.json"
    spec_path.write_text(
        json.dumps(_stored_spec(spec), ensure_ascii=False, indent=2), encoding="utf-8"
    )
    topology_path = workdir / TOPOLOGY_NAME
    if topology is not None:
        topology_path.write_bytes(topology)
    mid_path = workdir / MIDSURFACE_NAME
    if midsurface:
        mid_path.write_bytes(midsurface)

    simulation.input_sha256 = sha256
    simulation.work_dir = relative_to_root(workdir)
    _register_artifact(
        db, simulation, stage="input", spec=ArtifactSpec("input_step", input_path)
    )
    _register_artifact(db, simulation, stage="input", spec=ArtifactSpec("spec", spec_path))
    if topology is not None:
        _register_artifact(
            db, simulation, stage="input", spec=ArtifactSpec("topology", topology_path)
        )
    if midsurface:
        _register_artifact(
            db, simulation, stage="input", spec=ArtifactSpec("input_mid_step", mid_path)
        )
    db.commit()
    db.refresh(simulation)

    if get_settings().jobs_inline:
        execute(db, simulation, worker_id="inline")
    return simulation


# --- DOE 폴더 --------------------------------------------------------------------


def _preview_point(point: DoePoint) -> DoePointPreview:
    return DoePointPreview(
        number=point.number,
        params=point.params,
        usable=point.usable,
        skip_reason=point.skip_reason,
    )


def doe_roots() -> list[Path]:
    """공용 폴더 뿌리 — **푼 경로로** 준다. 탐색은 고른 경로를 늘 풀어(`resolve`) 돌려주는데
    뿌리만 적힌 그대로(심볼릭 링크 · 상대 경로)면 화면이 경로를 뿌리로 못 알아봐 경로 마디가
    통째로 한 덩어리가 됐다(2026-10-05 리뷰)."""
    return [one.resolve() for one in get_settings().doe_root_paths]


def _inside_roots(path_text: str | None) -> Path:
    """공용 폴더 안의 경로로 푼다.

    **아무 경로나 받지 않는다** — 그 칸이 서버의 모든 폴더를 여는 문이 된다(`datasource_dir`
    와 같은 규칙). 설정이 비어 있는 것과 밖을 가리킨 것을 **다른 말로** 답한다: 앞은 관리자가
    `.env` 를 고칠 일이고, 뒤는 사람이 다른 폴더를 고를 일이다.
    """
    roots = doe_roots()
    if not roots:
        raise AppError(
            code("SIMULATIONS", 19),
            "DOE 공용 폴더가 설정돼 있지 않습니다. "
            "관리자가 .env 의 DOE_ROOTS 를 정해야 합니다.",
            status=409,
        )
    try:
        return resolve_inside(roots, path_text)
    except OutsideRoots as failure:
        raise AppError(
            code("SIMULATIONS", 20),
            str(failure),
            status=400,
            details={"roots": [str(one) for one in roots]},
        ) from failure


def browse_doe(path_text: str | None) -> DoeListingOut:
    """공용 폴더를 훑는다 — **탐색기처럼.** 경로를 외워서 치게 하지 않는다."""
    target = _inside_roots(path_text)
    try:
        found = listing(doe_roots(), str(target))
    except FileNotFoundError as failure:
        raise AppError(code("SIMULATIONS", 21), str(failure), status=404) from failure
    return DoeListingOut(
        path=found.path,
        parent=found.parent,
        entries=[
            DoeEntryOut(
                name=one.name,
                path=one.path,
                is_study=one.is_study,
                modified_at=one.modified_at,
            )
            for one in found.entries
        ],
        truncated=found.truncated,
        is_study=found.is_study,
        roots=[str(one) for one in doe_roots()],
    )


def find_doe(query: str) -> DoeFindOut:
    """공용 폴더 전체에서 스터디를 **CompCore 스터디 id(전체 · 앞 6자리 이상)나 이름으로**
    찾는다 — 경로를 외우게 하지 않는다. CompCore 가 주는 경로는 Windows 모양이라 이 서버의
    경로와 글자로 맞지 않고, 두 플랫폼을 잇는 열쇠는 스터디 id 다."""
    _inside_roots(None)  # 설정이 비었으면 그 말로 거절한다
    roots = doe_roots()
    try:
        found, truncated = find_studies(roots, query)
    except ValueError as failure:
        raise AppError(code("SIMULATIONS", 1), str(failure), status=400) from failure
    return DoeFindOut(
        query=query.strip(),
        found=[
            DoeFoundOut(
                name=one.name,
                path=one.path,
                study_id=one.study_id,
                study_name=one.study_name,
                matched_by=one.matched_by,
                modified_at=one.modified_at,
            )
            for one in found
        ],
        truncated=truncated,
        roots=[str(one) for one in roots],
    )


def _read_doe(path_text: str) -> DoeFolder:
    """폴더를 읽는다. **경로가 틀린 것과 폴더가 DOE 가 아닌 것을 같은 말로 답하지 않는다.**"""
    target = _inside_roots(path_text)
    try:
        return read_folder(target)
    except FolderProblem as failure:
        raise AppError(code("SIMULATIONS", 14), str(failure), status=400) from failure


def preview_doe_point(
    path_text: str, number: int, *, recipe: str | None = None, case: str | None = None
) -> ConditionsPreviewOut:
    """폴더의 **설계점 하나**를 새 작업 창이 올린 점 파일처럼 읽어 준다 — 파트 · 재료 · 조건.
    같은 코드(`preview_conditions`)를 지나므로 두 창이 같은 것을 보인다."""
    doe = _read_doe(path_text)
    point = next((one for one in doe.points if one.number == number), None)
    if point is None:
        raise AppError(code("SIMULATIONS", 15), "고른 설계점이 폴더에 없습니다.", status=400)
    if point.point_file is None:
        raise AppError(
            code("SIMULATIONS", 15),
            f"설계점 p{number:04d} 에 점 파일이 없습니다 — "
            f"{point.skip_reason or 'CAD 폴더를 보세요'}",
            status=400,
        )
    return preview_conditions(point.point_file.read_bytes(), recipe=recipe, case=case)


def preview_doe(
    path_text: str,
    *,
    recipe: str | None = None,
    db: Session | None = None,
    case: str | None = None,
) -> DoePreviewOut:
    """걸기 전에 보여 준다 — 점 몇 개, 변수 무엇, 건너뛸 것 몇 개와 그 이유, 그리고 **첫 점의
    조건이 그 해석 종류에서 어떻게 다뤄지나**(반영 · 넘김 · 막음)."""
    doe = _read_doe(path_text)
    analysis = _doe_analysis(doe, case)
    raw = _first_payload(doe)
    chains = cases_out(raw)
    payload, picked = picked_view(raw, case)
    if picked is not None and payload is not raw:
        recipe = next(one.kind for one in chains if one.name == picked)
    wanted = _preview_recipe(recipe, analysis)
    return DoePreviewOut(
        cases=chains,
        case=picked,
        conditions=conditions_out(payload, recipe=wanted) if payload is not None else None,
        path=str(doe.path),
        study_id=doe.study_id,
        name=doe.name,
        factors=doe.factors,
        single=doe.single,
        method=doe.method,
        seed=doe.seed,
        points=[_preview_point(one) for one in doe.points],
        usable=len(doe.usable),
        skipped=len(doe.skipped),
        materials=_doe_materials(doe),
        suggested_modes=analysis.modes,
        suggested_recipe=analysis.recipe,
        suggested_element_size_mm=analysis.element_size_mm,
        suggested_element_size_from=analysis.element_size_from,
        suggested_element_size_basis=analysis.element_size_basis,
        suggested_order=analysis.order,
        suggested_large_deflection=analysis.large_deflection,
        suggested_frequency_range_hz=(
            list(analysis.frequency_range_hz) if analysis.frequency_range_hz else None
        ),
        ontology=study_ontology(db, doe.ontology),
    )


def study_ontology(db: Session | None, raw: Any) -> StudyOntologyOut:
    """`study.json` 의 `ontology`(가져올 때 점마다 실은 사본) → 화면 · MCP 가 읽는 모양.

    줄마다 **우리 온톨로지 사본에 같은 객체가 있나**(`known`)를 단다 — CompCore 의 기준정보도
    Standard Platform 의 객체를 이식한 것이라 타입 · 식별자가 같으면 같은 객체다. 있으면 화면이
    그 객체(온톨로지 화면)로 잇는다. `db` 가 없으면 잇지 않는다.
    """
    block = raw if isinstance(raw, dict) else {}
    tags = [OntologyRefOut.model_validate(one) for one in block.get("tags") or []]
    links = [OntologyLinkOut.model_validate(one) for one in block.get("links") or []]
    every: list[OntologyRefOut] = [*tags, *links]
    if db is not None:
        pairs = {(one.type_slug, one.key) for one in every if one.type_slug and one.key}
        found = _local_objects(db, pairs)
        for one in every:
            local = found.get((one.type_slug, one.key))
            one.known = local is not None
            one.local_id = str(local) if local is not None else ""
    return StudyOntologyOut(tags=tags, links=links)


def _local_objects(
    db: Session, pairs: set[tuple[str, str]]
) -> dict[tuple[str, str], uuid.UUID]:
    """(타입 slug, 식별자) → 우리 온톨로지의 객체 id. 지운 것은 없는 것이다.

    SP 코어 구독으로 받은 객체는 허브의 식별자를 그대로 갖는다(형제 코어 소스, ADR
    0015) — CompCore 의 기준정보도 SP 의 객체를 옮긴 것이라 타입 · 식별자가 같으면 같은
    객체다."""
    if not pairs:
        return {}
    rows = db.execute(
        select(ObjectType.slug, ObjectInstance.key, ObjectInstance.id)
        .join(ObjectType, ObjectType.id == ObjectInstance.type_id)
        .where(
            ObjectInstance.key.in_(sorted({key for _, key in pairs})),
            ObjectInstance.deleted_at.is_(None),
        )
    )
    return {(slug, key): object_id for slug, key, object_id in rows if (slug, key) in pairs}


def _points_ontology(db: Session, points: list[Simulation]) -> StudyOntologyOut:
    """스터디의 기준정보 — **가장 늦게 가져온 점**의 사본(다시 내보내 가져오면 새것이다)."""
    carried = [one for one in points if one.source_meta.get("ontology")]
    if not carried:
        return StudyOntologyOut()
    newest = max(carried, key=lambda one: one.created_at)
    return study_ontology(db, newest.source_meta.get("ontology"))


@dataclass(frozen=True)
class _DoeAnalysis:
    """CAD 가 적어 보낸 해석 설정 — **미리 채우고 사람이 고친다.**"""

    recipe: str | None = None
    """걸 수 있는 해석 종류일 때만 — 화면이 레시피 칸에 미리 채운다."""
    kind: str | None = None
    """CAD 가 적은 해석 종류 그대로(아직 못 거는 다물체도) — 미리 보기가 조건을 펼 종류."""
    modes: int | None = None
    element_size_mm: float | None = None
    element_size_from: Literal["cad", "compcore"] | None = None
    """그 크기가 어디서 왔나 — 사람이 적은 「전체」 힌트인가, CompCore 가 형상으로 셈한
    제안인가."""
    element_size_basis: str | None = None
    order: str | None = None
    """「전체」 요소 차수(`linear` · `quadratic`) — 적혀 있을 때만."""
    large_deflection: bool | None = None
    """정적의 큰 변형 — CompCore 는 정적이면 늘 적는다(`statics.static_plan`)."""
    frequency_range_hz: tuple[float, float] | None = None
    """모달의 찾을 주파수 범위 — CAD 가 적었으면 그것이 먼저다(`modes.search`)."""


def _analysis_of(payload: dict[str, Any]) -> _DoeAnalysis:
    """점 파일 한 장에서 CAD 가 적은 해석 설정을 읽는다.

    **해석 종류는 `conditions.analysis.type` 이다** — `study.json` 의 `recipe` 는 형상
    레시피(상자 · 구멍 노드)라 해석과 상관이 없다. 적혀 있지 않으면 비워 둔다: 조건 읽기는 없을
    때 모달로 채우는데, 그것을 「CAD 가 모달이라 했다」 로 보여 주면 거짓이다.

    요소 크기는 「전체」 힌트를 **mm 로 옮겨** 내고, 없으면 CompCore 의 제안값이다 — 모델링이
    같은 셈을 한다(`Conditions.global_size`).
    """
    try:
        system = units.declared_in(payload)
        given = condition_model.read(payload)
    except ValueError:
        return _DoeAnalysis()
    block = payload.get("conditions")
    declared = block.get("analysis") if isinstance(block, dict) else None
    kind = declared.get("type") if isinstance(declared, dict) else None
    hint = given.whole_mesh
    size = given.global_size(system.length_mm)
    return _DoeAnalysis(
        recipe=kind if kind in RUNNABLE_RECIPES else None,
        kind=kind if isinstance(kind, str) and kind else None,
        modes=given.analysis.modes,
        frequency_range_hz=mode_search.cad_range(given),
        element_size_mm=round(size[0], 6) if size is not None else None,
        element_size_from=size[1] if size is not None else None,
        element_size_basis=(
            given.suggested_basis or None
            if size is not None and size[1] == "compcore"
            else None
        ),
        order=hint.order if hint is not None and hint.order else None,
        large_deflection=given.analysis.large_deflection,
    )


def _preview_recipe(recipe: str | None, analysis: _DoeAnalysis) -> str:
    """미리 보기가 조건을 펼 해석 종류 — 물은 것(사슬이면 끝 케이스의 종류), 없으면 CAD 가 적은
    것, 그것도 없으면 모달.

    **못 거는 레시피도 그 종류로 편다.** 전에는 `RUNNABLE_RECIPES` 밖이면 모달로 폈다 —
    다물체 진자(M-1 에는 못 걸었다)가 조인트 · 구동 · 이력이 다 사라진 「구속 없는 강체
    모달」 로 보였다(2026-12-18, ADR 0017). 거는 길은 따로 막는다(`create` · `_doe_cases`).
    """
    if recipe in SPEC_MODELS:
        return recipe
    if analysis.recipe:
        return analysis.recipe
    return analysis.kind if analysis.kind in SPEC_MODELS else "modal"


def _first_payload(doe: DoeFolder) -> dict[str, Any] | None:
    """조건이 든 첫 점의 파일 — 스터디 전체에 같은 것(해석 설정 · 조건 모양)을 여기서
    읽는다."""
    for point in doe.usable:
        if point.point_file is None or not point.has_conditions:
            continue
        try:
            loaded = json.loads(point.point_file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        return loaded if isinstance(loaded, dict) else None
    return None


def _doe_analysis(doe: DoeFolder, case: str | None = None) -> _DoeAnalysis:
    """첫 점에서 읽는다(스터디 전체에 같다). 판 2 면 고른 사슬(없으면 걸 수 있는 첫 사슬)."""
    payload, _picked = picked_view(_first_payload(doe), case)
    return _analysis_of(payload) if payload is not None else _DoeAnalysis()


def cases_out(payload: dict[str, Any] | None) -> list[CaseOut]:
    """판 2 점의 사슬들 — 이름 · 해석 종류 · 대상 솔버 · 작업으로 걸 수 없는 까닭."""
    if not payload or not core_cases.is_cases(payload):
        return []
    found, _broken = core_cases.chains(payload)
    return [
        CaseOut(
            name=one.name,
            kind=one.kind,
            solver=one.solver,
            chain=[case.name for case in one.cases],
            problem=core_cases.problem(one, payload),
        )
        for one in found
    ]


def picked_view(
    payload: dict[str, Any] | None, case: str | None
) -> tuple[dict[str, Any] | None, str | None]:
    """판 2 면 고른 사슬(없으면 걸 수 있는 첫 사슬)의 v1 보기와 그 이름 — 판 1 이면 그대로.
    걸 수 있는 사슬이 없으면 날것을 그대로 준다(조건 읽기가 「케이스를 골라 읽는다」 로
    막는다)."""
    if not payload or not core_cases.is_cases(payload):
        return payload, None
    found, _broken = core_cases.chains(payload)
    for one in found:
        if case not in (None, one.name) or core_cases.problem(one, payload):
            continue
        return core_cases.view(payload, one), one.name
    return payload, case


def preview_conditions(
    raw: bytes, *, recipe: str | None, case: str | None = None
) -> ConditionsPreviewOut:
    """CAD 점 파일 한 장을 **작업을 만들기 전에** 읽어 준다 — 영역 · 바디 · 물성 · 해석 설정과,
    그 해석 종류에서 조건이 어떻게 다뤄지나. 화면이 파일을 따로 해석하지 않는다(두 벌이 되면
    언젠가 갈린다 — 작업을 거는 길과 같은 코드를 지난다). 해석 케이스로 나뉜 점(판 2)이면 사슬
    목록을 싣고, 고른 사슬(`case`)의 보기로 읽는다."""
    payload = parse_topology(raw)
    chains = cases_out(payload)
    viewed, picked = picked_view(payload, case)
    if picked is not None and viewed is not None and viewed is not payload:
        payload = viewed
        # 사슬의 레시피는 끝 케이스의 해석 종류다 — 물은 것이 달라도 그것으로 편다.
        recipe = next(one.kind for one in chains if one.name == picked)
    analysis = _analysis_of(payload)
    wanted = _preview_recipe(recipe, analysis)
    regions: list[RegionOut] = []
    for name, group in (payload.get("regions") or {}).items():
        rows = group if isinstance(group, list) else []
        first = rows[0] if rows and isinstance(rows[0], dict) else {}
        kind: Literal["face", "point", "other"] = (
            "point" if "point" in first else "face" if "centroid" in first else "other"
        )
        regions.append(RegionOut(name=str(name), count=len(rows), kind=kind))
    found: list[materials.Material] = []
    problem = ""
    try:
        found = materials.read(payload, units.declared_in(payload))
    except ValueError as failure:
        problem = str(failure)
    names = materials.body_names(payload)
    settings = {one.name: one for one in condition_model.read(payload).body_settings}
    off = {name for name, one in settings.items() if one.suppressed}
    on_body = (
        materials.assigned(found, [one for one in names if one not in off]) if found else {}
    )
    unresolved = payload.get("unresolved")
    return ConditionsPreviewOut(
        recipe=wanted,
        cases=chains,
        case=picked,
        regions=regions,
        unresolved=[str(one) for one in unresolved] if isinstance(unresolved, list) else [],
        bodies=[
            CadBodyOut(
                name=name,
                volume_mm3=_volume_of(payload, name),
                material=chosen.name if (chosen := on_body.get(name)) else None,
                suppressed=name in off,
                shell=name in settings and settings[name].shell and name not in off,
                setting=settings[name].describe() if name in settings else "",
            )
            for name in names
        ],
        materials=[
            CadMaterialOut(
                name=one.name,
                bodies=list(one.bodies),
                youngs_modulus_gpa=round(one.youngs_modulus_pa / 1e9, 6),
                poisson_ratio=one.poisson_ratio,
                density_kg_m3=round(one.density_kg_m3, 6),
            )
            for one in found
        ],
        material_error=problem,
        suggested_recipe=analysis.recipe,
        suggested_modes=analysis.modes,
        suggested_element_size_mm=analysis.element_size_mm,
        suggested_element_size_from=analysis.element_size_from,
        suggested_element_size_basis=analysis.element_size_basis,
        suggested_order=analysis.order,
        suggested_large_deflection=analysis.large_deflection,
        suggested_frequency_range_hz=(
            list(analysis.frequency_range_hz) if analysis.frequency_range_hz else None
        ),
        conditions=conditions_out(payload, recipe=wanted),
    )


def _volume_of(payload: dict[str, Any], name: str) -> float | None:
    for one in payload.get("bodies") or []:
        if isinstance(one, dict) and str(one.get("name") or "") == name:
            volume = one.get("volume")
            return float(volume) if isinstance(volume, int | float) else None
    return None


def _with_needs(spec: AnySpec, payload: dict[str, Any] | None) -> AnySpec:
    """정적 작업의 `needs` 를 점 파일(사슬이면 그 보기)에서 채운다 — 소성 재료가 붙었으면
    `plastic`, 하중 이력 칸(하중 단계 · 시간별 배율 · 적용 단계 · 볼트 단계)이 있으면
    `load_history`. 사람이 적은 값은 쓰지 않는다(서버가 본 것이 정본이다). 옛 워커를 크게
    실패시키는 칸이다(`StaticSpec.needs`)."""
    if not isinstance(spec, StaticSpec):
        return spec
    found: list[Need] = []
    if spec.conditions_from == "cad" or spec.material_from == "cad":
        raw = payload.get("conditions") if isinstance(payload, dict) else None
        block: dict[str, Any] = raw if isinstance(raw, dict) else {}
        if spec.material_from == "cad" and core_cases._plastic(payload):
            found.append("plastic")
        given = block.get("analysis")
        analysis: dict[str, Any] = given if isinstance(given, dict) else {}
        loads = [one for one in block.get("loads") or [] if isinstance(one, dict)]
        timed = bool(analysis.get("load_steps")) or any(
            one.get(key) is not None for one in loads for key in core_cases.HISTORY_LOADS
        )
        if spec.conditions_from == "cad" and timed:
            found.append("load_history")
    return spec.model_copy(update={"needs": found})


def _stored_spec(spec: AnySpec) -> dict[str, Any]:
    """저장할 스펙 — **새 칸이 기본값이면 적지 않는다.** 스펙은 모르는 칸을 거절하므로
    (`extra="forbid"`), 무중단 갱신(B 먼저 그다음 A — README_OPERATOR) 중 새 서버가 만든 작업을
    옛 워커가 집으면 칸 하나 때문에 실패한다. 기본값이면 칸이 없어도 뜻이 같다."""
    stored: dict[str, Any] = spec.model_dump()
    mesh = stored.get("mesh")
    if isinstance(mesh, dict) and mesh.get("local_scale") == 1.0:
        del mesh["local_scale"]
    # 「큰 변형」 을 비웠으면(CAD 를 따른다) 적지 않는다 — 옛 워커는 `null` 을 참 · 거짓으로
    # 못 읽고, 칸이 없으면 끈 것으로 읽는다(그때까지의 뜻 그대로).
    if "large_deflection" in stored and stored["large_deflection"] is None:
        del stored["large_deflection"]
    if stored.get("solve_on") == "local":
        del stored["solve_on"]
    # 해석 케이스(판 2)의 사슬 — 판 1 작업에는 없다. 옛 워커(v0.36.0)는 이 칸을 모른다.
    if stored.get("case") is None:
        stored.pop("case", None)
    # 워커가 알아야 할 것(CompCore ②) — 비면 적지 않는다(옛 워커가 판 1 · 일반 작업을 읽는다).
    if not stored.get("needs"):
        stored.pop("needs", None)
    return stored


def midsurface_gap(payload: dict[str, Any] | None, *, has_midsurface: bool) -> str:
    """쉘 파트가 있는데 중간면 형상이 없으면 그 까닭 한 줄. **쉘 파트는 중간면으로 푼다** —
    없으면 모델링이 멈춘다."""
    shells = condition_model.read(payload).shells if payload else {}
    if not shells or has_midsurface:
        return ""
    return (
        f"쉘 파트({' · '.join(sorted(shells))})가 있습니다 — CAD 가 낸 중간면 형상"
        "(pNNNN_mid.step)을 함께 올려야 합니다."
    )


def material_gap(spec: AnySpec, payload: dict[str, Any] | None) -> str | None:
    """물성이 빠지는 자리가 있나 — 있으면 까닭, 없으면 `None`.

    **작업을 만들 때 막는다.** 그대로 두면 워커가 집어 들고 모델링에서야 같은 말을 한다 —
    DOE 200점이면 200번. 규칙은 모델링과 같다(`materials.assigned`).

    다물체는 물성을 쓰지 않는다 — 질량 · 관성은 점 파일 `bodies[]` 에서 오고, 없으면 조건
    점검(`conditions_gap`)이 막는다.
    """
    if isinstance(spec, MultibodySpec):
        return None
    if spec.material_from == "spec":
        return None  # 스펙 검증이 `material` 이 있는지 봤다.
    found: list[materials.Material] = []
    if payload:
        try:
            found = materials.read(payload, units.declared_in(payload))
        except ValueError as failure:
            return f"CAD 가 보낸 물성을 읽지 못했습니다: {failure}"
    if not found:
        if spec.material is not None:
            return None
        return (
            "CAD 점 파일에 물성이 없습니다 — CompCore 에서 재료를 지정한 뒤 다시 내보내세요."
            if payload
            else "물성이 없습니다 — CompCore 가 내보낸 CAD 점 파일이 함께 있어야 합니다."
        )
    # **해석에서 뺀 파트는 물성이 없어도 된다** — 메시에도 안 나온다.
    off = condition_model.read(payload).suppressed
    missing = materials.uncovered(
        found, [one for one in materials.body_names(payload) if one not in off]
    )
    if missing:
        return (
            f"CAD 가 재료를 지정하지 않은 파트가 있습니다: {', '.join(missing)} — "
            "CompCore 에서 재료를 지정하세요."
        )
    return None


def conditions_gap(spec: AnySpec, payload: dict[str, Any] | None) -> str | None:
    """CAD 가 보낸 조건 중 못 거는 것이 있나 — 있으면 까닭, 없으면 `None`.

    **작업을 만들 때 막는다.** 모델링은 「막음」 이 하나라도 있으면 멈춘다
    (`_declared_conditions`) — 구속이 빠지면 모드가 통째로 달라지는데 그 사실은 고유진동수를
    보고도 모른다. 그대로 두면 워커가 집어 들고 모델링에서야 같은 말을 한다(DOE 200점이면
    200번). 규칙은 모델링과 같다: 사람이 「내 스펙으로」 를 골랐으면(`conditions_from="spec"`)
    CAD 조건을 안 읽는다.

    다물체는 CAD 조건이 곧 기구라 늘 읽는다(`multibody.read` — 미리 보기의 「막음」 과 같은
    줄). 읽기가 받은 것 중 **그 솔버가 아직 받지 않는 종류**(Mechanical 대조의 원통 조인트 ·
    힘 요소 · 처음 속도 …, `multibody.beyond`)도 여기서 막는다 — 작업 만들기 · DOE 가져오기가
    같은 까닭을 낸다(M-4a, 사용자 결정 U2).
    """
    if isinstance(spec, MultibodySpec):
        made = multibody.read(payload)
        flags = made.refused
        if flags:
            return "CAD 가 보낸 조건 중 걸 수 없는 것이 있습니다: " + " · ".join(
                f"{one.what} — {one.why}" for one in flags
            )
        beyond = multibody.beyond(made, spec.solver)
        if beyond:
            word = multibody.SOLVER_WORDS.get(spec.solver, spec.solver)
            return f"{word}로는 걸 수 없는 조건이 있습니다: " + " · ".join(
                f"{one.what} — {one.why}" for one in beyond
            )
        return None
    if spec.conditions_from == "spec" or not payload:
        return None
    given = condition_model.read(payload, recipe=spec.recipe)
    refused = given.refused
    if refused:
        return (
            "CAD 가 보낸 조건 중 걸 수 없는 것이 있습니다: "
            + " · ".join(f"{one.what} — {one.why}" for one in refused)
            # 시트가 있으면 CAD 조건을 꺼도 못 푼다 — 쉘 두께가 그 조건으로 온다.
            + (
                ""
                if condition_model.sheet_parts(payload)
                else " (CAD 조건 없이 돌리려면 「CAD 가 보낸 조건 사용」 을 끄고 고정할 면을 "
                "고릅니다)"
            )
        )
    if spec.solver == "calculix":
        from app.core.calculix import deck as calculix_deck

        # **솔버가 못 거는 종류도 만들 때 막는다** — 조건 층은 솔버를 모르고(두 솔버가
        # 같은 것을 읽는다), CalculiX 의 능력표는 덱 쪽에 있다.
        cannot = calculix_deck.unsupported(given)
        if cannot:
            return (
                "CalculiX 로는 아직 못 거는 조건이 있습니다: "
                + " · ".join(cannot)
                + " — 솔버를 ansys 로 바꾸세요."
            )
    if spec.solver == "ansys":
        from app.core.mechanical.build import unsupported as ansys_unsupported

        cannot = ansys_unsupported(given, spec.recipe)
        if cannot:
            return "Ansys 로는 아직 못 거는 조건이 있습니다: " + " · ".join(cannot)
    return None


def sheet_gap(spec: AnySpec, payload: dict[str, Any] | None) -> str | None:
    """두께 없는 시트(셸 모델)를 **쉘로도 안 풀고 빼지도 않았나** — 있으면 까닭, 없으면 `None`.

    규칙은 모델링과 같다(`conditions.sheet_gap`). 「CAD 가 보낸 조건 사용」 을 켰으면 조건 점검
    (`conditions_gap`)이 같은 말을 먼저 한다 — 이것은 그 점검이 못 보는 길(CAD 조건을 껐거나
    조건 블록이 없는 점)을 막는다. 다물체의 시트 파트는 조건 점검(`multibody.read`)이 막는다.
    """
    if not payload or isinstance(spec, MultibodySpec):
        return None
    from_cad = spec.conditions_from == "cad"
    given = (
        condition_model.read(payload, recipe=spec.recipe)
        if from_cad
        else condition_model.Conditions()
    )
    return condition_model.sheet_gap(payload, given, from_cad=from_cad) or None


def size_gap(spec: AnySpec, payload: dict[str, Any] | None) -> str | None:
    """CalculiX 작업인데 **요소 크기를 어디서도 못 얻나** — 있으면 까닭, 없으면 `None`.

    CalculiX 모델링은 크기를 스펙에서, 비면 CAD 의 「전체」 메시 힌트 · CompCore 의 제안값에서
    얻고, 다 없으면 멈춘다(`calculix/build._global_size` — gmsh 가 제 나름으로 잡으면 같은
    형상이 실행마다 다른 메시로 풀린다). 화면은 미리 막지만 API 는 받았다 — 기본 솔버가
    CalculiX 가 된 뒤로는 솔버도 크기도 안 적은 요청이 워커에서야 「요소 크기가 없습니다」 로
    멈췄다. 규칙은 모델링과 같다: 「내 스펙으로」(`conditions_from="spec"`)면 CAD 힌트를 안
    읽는다.
    """
    if (
        isinstance(spec, MultibodySpec)
        or spec.solver != "calculix"
        or spec.mesh.element_size_mm is not None
    ):
        return None
    if spec.conditions_from == "cad" and payload:
        try:
            # 있는가만 본다 — 단위(SI 면 m)는 여기서 상관없다.
            found = condition_model.read(payload, recipe=spec.recipe).global_size(1.0)
        except ValueError:
            found = None
        if found is not None:
            return None
    return (
        "CalculiX 는 요소 크기가 필요합니다 — 스펙의 mesh.element_size_mm 에 넣거나, CAD 가 "
        "「전체」 메시 힌트(또는 CompCore 의 제안값)로 크기를 보내야 합니다(CAD 조건을 끄면 "
        "그것도 안 읽습니다)."
    )


def _doe_materials(doe: DoeFolder) -> list[str]:
    """폴더가 함께 보낸 재료 이름 — 훑어볼 때 보여 준다.

    **못 읽는 물성은 여기서 조용히 뺀다.** 미리보기는 「이 폴더에 무엇이 있나」 를 말하는
    자리고, 값을 읽어 세우는 일은 모델링 단계가 한다(그때는 실패한다). 훑어보기가 오류로
    죽으면 사람은 폴더를 고를 수조차 없다.
    """
    names: list[str] = []
    for point in doe.usable:
        if point.point_file is None or not point.has_conditions:
            continue
        try:
            payload = json.loads(point.point_file.read_text(encoding="utf-8"))
            system = units.declared_in(payload)
            found = materials.read(payload, system)
        except (OSError, ValueError):
            continue
        names.extend(one.name for one in found)
    # 설계점마다 같은 재료가 되풀이된다 — 순서를 지키며 한 번씩만.
    return list(dict.fromkeys(names))


def _with_checks(topology: bytes, checks: dict[str, Any]) -> bytes:
    """점 파일에 스터디의 형상 점검 기준(`checks`)을 덧붙인다 — 점 파일에 이미 있으면 그대로.

    모델링은 작업 폴더만 본다. CalculiX 경로가 `checks.contact_gap`(바디 사이 틈 — CompCore 가
    「CAD 가 남긴 틈」 으로 보는 상한)을 형상 맞춤 허용오차로 쓰는데, 그 값은 `study.json` 에만
    있다. 핸드폰 부품의 설계 틈새(0.05 ~ 0.2 mm)를 닫지 않으려면 두 쪽이 같은 값을 봐야 한다
    (2026-11-13). 못 읽는 점 파일은 그대로 둔다 — 뒤의 점검이 그 까닭을 말한다.
    """
    try:
        payload = json.loads(topology)
    except ValueError:
        return topology
    if not isinstance(payload, dict) or "checks" in payload:
        return topology
    payload["checks"] = checks
    return json.dumps(payload, ensure_ascii=False).encode("utf-8")


#: 자동 파이프라인(`autopipe`, ADR 0018)의 실행이 건 작업의 표시 — `source_meta` 의 이 칸에
#: 실행 id(글자). 「자동」 배지(`SimulationSummaryOut.auto_run_id`)와, 실행이 자기 작업만 세는
#: 자리(`run_jobs`)가 이것을 본다. 부르는 방향은 `autopipe → simulations` 하나다 — 이 모듈은
#: 실행 표를 모른다.
AUTO_RUN_KEY = "auto_run"


def _imported_keys(
    db: Session, study_id: str
) -> tuple[dict[tuple[int, str], Simulation], dict[tuple[int, str], list[Simulation]]]:
    """그 스터디에서 이미 가져온 점 — (살아 있는 작업, 실패 · 취소로 다시 가져올 수 있는 작업).

    **이미 가져온 점은 다시 걸지 않는다.** 폴더를 두 번 가리키는 일은 흔하고(경로를 다시
    붙여넣기), 그때 조용히 두 벌이 돌면 Mechanical 라이선스를 두 번 태운다. 다시 돌리려면
    그 작업에서 재시도한다.

    **단, 앞선 작업이 실패 · 취소면 다시 가져온다.** 재시도는 가져올 때 복사한 옛 점 파일을
    그대로 쓰므로, CompCore 가 고쳐 다시 내보낸 폴더(2026-10-05 「솔버 덱 함께」 — 엣지
    지문을 면으로)를 쓸 길이 이것뿐이다. 옛 작업은 지우지 않고 기록으로 남기고, 새 작업이
    그것을 가리킨다(`source_meta.previous`). 스터디는 점마다 마지막 작업으로 견준다
    (`_latest_per_point`).

    **누가 걸었든 센다** — 보이는 범위(`_visible`)로 거르지 않는다. 남의 게시 전 작업과
    겹치면 누구 것인지 말하고 막는다(ADR 0008)."""
    already: dict[tuple[int, str], Simulation] = {}
    earlier: dict[tuple[int, str], list[Simulation]] = {}
    for one in db.scalars(
        select(Simulation)
        .where(
            Simulation.deleted_at.is_(None),
            Simulation.source_kind.in_(("doe_point", "design")),
            Simulation.source_meta["study_id"].astext == study_id,
        )
        .order_by(Simulation.created_at)
    ):
        # **열쇠는 (점, 케이스)** — 판 2 의 점은 사슬마다 작업이 하나다. 판 1 의 작업은
        # 케이스가 비어 있다.
        key = (int(one.source_meta.get("point") or 0), str(one.source_meta.get("case") or ""))
        if one.status in RETRYABLE_BY_IMPORT:
            earlier.setdefault(key, []).append(one)
        else:
            already[key] = one
    return already, earlier


@dataclass(frozen=True)
class _DoeTarget:
    """가져오기가 걸 작업 하나 — 점 하나의 사슬 하나(판 1 이면 케이스가 빈 글자)."""

    point: DoePoint
    case: str
    case_raw: dict[str, Any]
    case_spec: AnySpec
    topology: bytes | None
    key: tuple[int, str]
    chains: int
    """그 점의 사슬 수 — 둘 이상이면 작업 이름 끝에 케이스를 붙인다."""


def _doe_targets(
    db: Session,
    user: User,
    doe: DoeFolder,
    spec_raw: dict[str, Any],
    spec: AnySpec,
    chosen: list[DoePoint],
    already: dict[tuple[int, str], Simulation],
    skipped: list[DoePointPreview],
    exclude: frozenset[tuple[int, str]] = frozenset(),
) -> Iterator[_DoeTarget]:
    """**걸 수 있는 것만** 하나씩 내고, 걸 수 없는 것은 까닭과 함께 `skipped` 에 모은다.

    가져오기(`import_doe`)와 미리 셈(`plan_doe` — 자동 파이프라인의 `auto_check`)이 **이 하나를
    지난다** — 둘이 다른 점을 고르면 「확인에서는 된다던 점이 걸 때 빠지는」 일이 생긴다.
    `exclude` 의 (점, 케이스)는 말없이 건너뛴다 — 끊겼다 이어 가는 자동 실행이 자기가 이미 건
    작업을 다시 세지 않게."""
    for point in chosen:
        if not point.usable:
            skipped.append(_preview_point(point))
            continue
        assert point.step is not None  # usable 이 보장한다
        raw_point = point.point_file.read_bytes() if point.point_file else None
        targets = _doe_cases(spec_raw, parse_topology(raw_point) if raw_point else None)
        for case, case_raw, viewed, why in targets:
            if (point.number, case) in exclude:
                continue
            key = (point.number, case)
            if (
                key not in already
                and case
                and len(targets) == 1
                and (point.number, "") in already
            ):
                # 사슬이 하나뿐인 점 — 케이스가 비어 있는 옛 작업(판 1 로 가져온 것)이 그
                # 사슬이다.
                key = (point.number, "")
            if key in already:
                skipped.append(
                    DoePointPreview(
                        number=point.number,
                        params=point.params,
                        usable=False,
                        skip_reason=_already_imported(db, user, already[key]),
                        case=case or None,
                    )
                )
                continue
            case_spec = _parsed_spec(case_raw) if case else spec
            topology: bytes | None
            if case:
                topology = (
                    json.dumps(viewed, ensure_ascii=False).encode("utf-8") if viewed else None
                )
            else:
                topology = raw_point
            if topology is not None and doe.checks:
                topology = _with_checks(topology, doe.checks)
            # **물성이 빠지거나 못 거는 조건이 있는 점은 걸지 않는다** — 재료를 훑는 DOE 는
            # 점마다 붙는 재료가 다르고, 걸어 봐야 모델링에서 멈춘다.
            payload = parse_topology(topology) if topology is not None else None
            # **중간면도 여기서 본다** — `create` 가 점마다 커밋하므로, 여기서 안 거르면 앞
            # 점들은 만들어지고 이 점에서 400 이 나 요약도 못 받는다(다시 가져오면 「이미
            # 가져온 점」 이다).
            gap = (
                why
                or not_runnable(case_spec.recipe)
                or contract.problem(payload)
                or material_gap(case_spec, payload)
                or conditions_gap(case_spec, payload)
                or size_gap(case_spec, payload)
                or sheet_gap(case_spec, payload)
                or midsurface_gap(payload, has_midsurface=point.mid_step is not None)
            )
            if gap:
                skipped.append(
                    DoePointPreview(
                        number=point.number,
                        params=point.params,
                        usable=False,
                        skip_reason=gap,
                        case=case or None,
                    )
                )
                continue
            yield _DoeTarget(
                point=point,
                case=case,
                case_raw=case_raw,
                case_spec=case_spec,
                topology=topology,
                key=key,
                chains=len(targets),
            )


@dataclass(frozen=True)
class PlannedJob:
    """미리 셈한 작업 하나 — 무엇으로 풀리나까지(다물체 사슬은 CAD 가 레시피 · 솔버를
    정한다)."""

    number: int
    case: str
    recipe: str
    solver: str
    solve_on: str


@dataclass(frozen=True)
class TakenPoint:
    """이미 누가 건 (점, 케이스) — 살아 있는 작업(대기 · 도는 중 · 끝남)."""

    number: int
    case: str
    requested_by_id: uuid.UUID | None
    owner_name: str | None
    auto_run: str | None


@dataclass(frozen=True)
class DoePlan:
    """가져오기를 **하지 않고** 셈한 것(`plan_doe`)."""

    study_id: str
    name: str
    path: Path
    factors: list[str]
    points: list[int]
    """폴더의 설계점 번호 전부(manifest 의 줄) — CAD 가 못 만든 점도 든다."""
    planned: list[PlannedJob]
    skipped: list[DoePointPreview]
    taken: list[TakenPoint]


def plan_doe(db: Session, *, user: User, path_text: str, spec_raw: dict[str, Any]) -> DoePlan:
    """가져오면 **무엇이 걸리고 무엇이 왜 빠지나** — 아무것도 쓰지 않는다.

    `import_doe` 와 같은 길(`_read_doe` · `_with_cad_modes` · `_doe_targets`)을 지난다. 자동
    파이프라인의 `auto_check` 가 「읽기만 한다」(계약 — DB · 큐 · 파일을 안 바꾼다)를 지키며
    걸 수 있는 점을 미리 세는 자리다(ADR 0018). 스펙이 틀리면 가져오기와 같은 오류로 막는다.
    STE 사용 허용은 여기서 막지 않는다 — `auto_check` 가 같은 판정(`ste_refusal`)으로 따로
    말하고 나머지도 다 본다(막으면 빠진 것 하나만 보인다)."""
    doe = _read_doe(path_text)
    _refuse_solver(spec_raw)
    spec_raw, spec = _with_cad_modes(doe, spec_raw)
    already, _earlier = _imported_keys(db, doe.study_id)
    skipped: list[DoePointPreview] = []
    planned = [
        PlannedJob(
            number=one.point.number,
            case=one.case,
            recipe=one.case_spec.recipe,
            solver=one.case_spec.solver,
            solve_on=one.case_spec.solve_on,
        )
        for one in _doe_targets(
            db, user, doe, spec_raw, spec, list(doe.points), already, skipped
        )
    ]
    taken = [
        TakenPoint(
            number=key[0],
            case=key[1],
            requested_by_id=one.requested_by_id,
            owner_name=_user_name(db, one.requested_by_id),
            auto_run=_auto_run_text(one),
        )
        for key, one in already.items()
    ]
    return DoePlan(
        study_id=doe.study_id,
        name=doe.name,
        path=doe.path,
        factors=list(doe.factors),
        points=[one.number for one in doe.points],
        planned=planned,
        skipped=skipped,
        taken=taken,
    )


def cad_failed_points(path_text: str) -> dict[int, str]:
    """**CompCore 가 형상을 못 만든 점**(번호 → 까닭) — 읽기만 한다. `folder_preview` ·
    가져오기와 같은 폴더 읽기(`_read_doe`)이고, 판정은 `DoePoint.cad_failed` 하나다. 자동
    파이프라인이 이 점을 해석 대상에서 뺀다(ADR 0018) — 걸지 못한 다른 점(물성 빠짐 · 중간면 ·
    남이 이미 건 점)과 가르려고 공개 스키마(`DoePointPreview`)를 늘리지 않고 따로 묻는다."""
    doe = _read_doe(path_text)
    return {one.number: one.skip_reason for one in doe.points if one.cad_failed}


def validate_spec(spec_raw: dict[str, Any]) -> AnySpec:
    """작업을 걸 때와 같은 스펙 검사(SIMULATIONS-1 · 47) — 자동 profile 을 저장할 때 쓴다."""
    _refuse_solver(spec_raw)
    return _parsed_spec(spec_raw)


def doe_folders(study_id: str) -> list[Path]:
    """그 스터디 id(**전체**)와 똑같은 id 의 폴더들 — 이름 맞음 · 앞자리 맞음은 쓰지 않는다
    (id 가 아니면 엉뚱한 스터디를 건다, MCP 의 `_find_folder` 와 같은 규칙). 공용 폴더 설정이
    비었으면 가져오기와 같은 말(SIMULATIONS-19)로 막는다."""
    _inside_roots(None)
    wanted = study_id.strip().lower().replace("-", "")
    try:
        found, _truncated = find_studies(list(doe_roots()), study_id)
    except ValueError as failure:
        raise AppError(code("SIMULATIONS", 1), str(failure), status=400) from failure
    return [
        Path(one.path)
        for one in found
        if one.matched_by == "id" and one.study_id.lower().replace("-", "") == wanted
    ]


def import_doe(
    db: Session,
    *,
    user: User,
    path_text: str,
    spec_raw: dict[str, Any],
    workspace_slug: str | None,
    numbers: list[int] | None = None,
    name: str | None = None,
    extra_meta: dict[str, Any] | None = None,
    exclude: frozenset[tuple[int, str]] = frozenset(),
) -> DoeImportOut:
    """폴더 한 벌 → 해석 작업 N 개.

    **모든 점에 같은 스펙을 쓴다.** 점마다 다른 것은 형상과 영역 지문이고, 물성 · 모드 수 ·
    구속 영역 이름은 스터디 전체에 같다 — 그래야 결과를 견줄 수 있다(그러려고 DOE 를 돌린다).

    걸 수 없는 점은 **걸지 않고 이유를 돌려준다.** 200개를 보내 놓고 「왜 절반이 실패했지」 를
    로그에서 찾게 하지 않는다.

    `extra_meta` 는 만든 작업마다 `source_meta` 에 더한다(자동 실행의 표시 `AUTO_RUN_KEY`).
    `exclude` 의 (점, 케이스)는 건너뛴다(`_doe_targets`).
    """
    doe = _read_doe(path_text)
    _refuse_solver(spec_raw)
    spec_raw, spec = _with_cad_modes(doe, spec_raw)
    wanted = set(numbers) if numbers else None
    chosen = [one for one in doe.points if wanted is None or one.number in wanted]
    if not chosen:
        raise AppError(code("SIMULATIONS", 15), "고른 설계점이 폴더에 없습니다.", status=400)

    already, earlier = _imported_keys(db, doe.study_id)
    created: list[uuid.UUID] = []
    # **한 번 재서 모든 점에** — 가져오는 사이 서버 설정이 바뀌어도 한 DOE 의 점들은 같은
    # 값으로 푼다.
    fixed = runtime.snapshot(db)
    skipped: list[DoePointPreview] = []
    targets: Iterable[_DoeTarget] = _doe_targets(
        db, user, doe, spec_raw, spec, chosen, already, skipped, exclude
    )
    if spec.solve_on == "ste":
        # 점마다 `create` 가 다시 보지만 **하나도 만들기 전에 한 번** — 점마다 커밋하므로 앞
        # 점이 만들어진 뒤에 막히면 반만 가져온 DOE 가 남는다. 사슬마다 풀 곳이 갈릴 수
        # 있어(다물체 사슬은 이 서버로, `_doe_cases`) 걸 것을 먼저 다 보고 STE 로 풀 것이
        # 있을 때만.
        targets = list(targets)
        if any(one.case_spec.solve_on == "ste" for one in targets):
            require_ste(db, user)
    for target in targets:
        point, case, key = target.point, target.case, target.key
        assert point.step is not None  # usable 이 보장한다
        meta = {
            "study_id": doe.study_id,
            "study_name": doe.name,
            "point": point.number,
            "params": point.params,
            # **같은 STEP 을 가리키는 점들은 같은 형상이다**(CompCore 2026-09-24 계약).
            # 조건만 훑는 DOE 는 형상 한 벌을 나눠 쓰므로, 이 값이 같으면 모델링 · 메시를
            # 다시 할 이유가 없다.
            "shape_key": point.shape_key,
            "has_conditions": point.has_conditions,
            # **CAD 가 선언한 계**. 모델링이 이 계로 세션을 세운다(2026-09-24 결정) — 비어
            # 있으면 선언이 없었고, 그때는 SI 다.
            "unit_system": point.unit_system,
            "folder": str(doe.path),
        }
        if case:
            meta["case"] = case
        if doe.ontology.get("tags") or doe.ontology.get("links"):
            # **대상 작업에 이은 기준정보** — 스터디는 행이 없으므로 점마다
            # 싣는다(이름처럼).
            meta["ontology"] = doe.ontology
        if key in earlier:
            # 앞선 시도(실패 · 취소) — 왜 다시 가져왔는지 그 작업에서 읽는다.
            meta["previous"] = [str(one.id) for one in earlier[key]]
        if extra_meta:
            # 자동 실행의 표시 — 그 실행이 자기 작업만 센다(`run_jobs`).
            meta.update(extra_meta)
        label = " · ".join(
            f"{name} {value:g}" if isinstance(value, float) else f"{name} {value}"
            for name, value in point.params.items()
        )
        # **사슬이 여럿이면 이름 끝에 끝 케이스** — CompCore 화면의 케이스 이름 그대로다.
        suffix = f" · {case}" if case and target.chains > 1 else ""
        with point.step.open("rb") as stream:
            simulation = create(
                db,
                user=user,
                spec_raw=target.case_raw if case else spec_raw,
                workspace_slug=workspace_slug,
                # 이름을 줬으면 그것(설계점 하나를 고른 새 작업 창), 설계 하나면 폴더 이름.
                name=((name or "").strip() + suffix if (name or "").strip() else "")
                or (
                    doe.name + suffix
                    if doe.single
                    else f"{doe.name} p{point.number:04d}"
                    + (f" ({label})" if label else "")
                    + suffix
                ),
                filename=point.step.name,
                stream=stream,
                # 점 파일 하나에 영역 · 바디 · 조건이 다 있다(판 2 면 그 사슬의 보기). 작업
                # 폴더에는 지금 이름(`topology.json`)으로 둔다 — 모델링이 `regions` 를 읽는
                # 자리라 그대로 맞는다.
                topology=target.topology,
                midsurface=point.mid_step.read_bytes() if point.mid_step else None,
                # **설계 하나는 스터디가 아니다** — 비교 · 스터디 목록에 섞이지 않게
                # 가른다.
                source_kind="design" if doe.single else "doe_point",
                source_ref=f"{doe.name}/p{point.number:04d}" + (f"/{case}" if case else ""),
                source_meta=meta,
                run_settings=fixed,
            )
        created.append(simulation.id)
        if key in earlier:
            # **옛 시도에는 대신한 작업을 적는다** — 안 적으면 홈의 「실패한 해석 작업」 에
            # 영영 남고, 누가 옛 시도를 재시도하면 옛 점 파일로 다시 돌아 새 작업을 가린다.
            for old in earlier[key]:
                old.source_meta = {
                    **(old.source_meta or {}),
                    "superseded_by": str(simulation.id),
                }
            db.commit()
    return DoeImportOut(
        study_id=doe.study_id,
        name=doe.name,
        created=created,
        skipped=skipped,
        notes=_mode_notes(spec, single=doe.single),
    )


def _with_cad_modes(
    doe: DoeFolder, spec_raw: dict[str, Any]
) -> tuple[dict[str, Any], AnySpec]:
    """**모드 수를 안 줬으면 CAD 가 적은 값**(없으면 스펙 기본 10) — 요소 크기 · 큰 변형처럼.

    화면은 그 값을 칸에 미리 채워 늘 보낸다. MCP 처럼 비워 보내는 쪽이 이 길을 탄다 — 전에는
    비우면 10 이 들어가 CAD 의 6 과 갈렸다(2026-10-24 E2E). **줬는지는 받은 글자에서 본다**
    (`model_fields_set`) — 10 을 일부러 준 것과 안 준 것은 다르다.
    """
    spec = _parsed_spec(spec_raw)
    if "modes" in type(spec).model_fields and "modes" not in spec.model_fields_set:
        suggested = _doe_analysis(doe).modes
        if suggested:
            spec_raw = {**spec_raw, "modes": suggested}
            spec = _parsed_spec(spec_raw)
    return spec_raw, spec


def _mode_notes(spec: AnySpec, *, single: bool) -> list[str]:
    """DOE 를 걸면서(가져오기 · 다시 걸기) **사람이 알아야 할 것** — 막지는 않는다.

    DOE 비교는 기준점의 앞 `MAX_TRACKS` 개 모드를 점마다 모양으로 이어 견준다. 구한 모드가 그
    수뿐이면 치수에 따라 모드가 위로 밀려나 선이 끊긴다(실측 2026-10-25: 외팔보 두께 x 폭 20점,
    6개만 구해 폭 방향 2차 굽힘이 14점에서 끊겼다).
    """
    compared = study_analysis.MAX_TRACKS
    if isinstance(spec, ModalSpec) and not single and spec.modes <= compared:
        return [
            f"모드를 {spec.modes}개만 구합니다 — DOE 비교는 기준점의 앞 {compared}개 모드를 "
            f"점마다 모양으로 이어 견주는데, 구한 수가 그만큼뿐이면 치수에 따라 모드가 위로 "
            f"밀려나 끊길 수 있습니다. {COMPARE_MODES}개를 권합니다."
        ]
    return []


# --- 설계점 비교 -----------------------------------------------------------------

#: 비교에 실어 보낼 탄성 모드 수. 전부 실으면 점 200개 x 모드 40개가 한 응답에 들어간다.
COMPARE_MODES = 10


#: 이 상태의 작업이 있는 점은 다시 가져올 수 있다 — 재시도는 옛 점 파일을 그대로 쓴다.
RETRYABLE_BY_IMPORT = ("failed", "canceled")


def _latest_per_point(rows: list[Simulation]) -> list[Simulation]:
    """점마다 **마지막 작업** — 실패 · 취소한 점을 다시 가져오면 한 점에 작업이 둘이 된다.

    둘을 다 세면 표에 같은 점이 두 줄 나오고, 결과를 점 번호로 모으는 자리에서는 옛 실패 줄에
    새 결과가 붙는다. `rows` 는 만든 순서여야 한다 — 점의 자리는 처음 나온 순서 그대로 둔다.
    """
    latest: dict[tuple[int, str], Simulation] = {}
    for one in rows:
        # 판 2 의 점은 사슬마다 작업이 하나다 — (점, 케이스)마다 마지막 것.
        key = (int(one.source_meta.get("point") or 0), str(one.source_meta.get("case") or ""))
        latest[key] = one
    return list(latest.values())


def _study_points(
    db: Session,
    user: User,
    study_id: str,
    *,
    every: bool = False,
    case: str | None = None,
) -> list[Simulation]:
    """그 스터디의 점들. **목록과 같은 열쇠로 모은다** — `study_id` 가 없는 옛 가져오기는
    목록이 `study_name` 으로 묶으므로 여기서도 그렇게 찾는다. 안 그러면 목록에는 있는데 상세는
    404 다.

    점마다 마지막 작업만 준다(`_latest_per_point`). `every` 면 다시 가져오기 전의 시도까지 —
    정리(중간 파일 지우기)는 그것들도 대상이다."""
    rows = list(
        db.scalars(_visible(user).where(_in_study(study_id)).order_by(Simulation.created_at))
    )
    if every:
        return rows
    latest = _latest_per_point(rows)
    # **해석 케이스로 나뉜 DOE(판 2)는 한 케이스씩** — 사슬마다 레시피가 다를 수 있고(모달 ·
    # 정적), 견주는 것은 같은 케이스의 점끼리다. 고른 것이 없으면 첫 사슬.
    names = study_cases(latest)
    if len(names) <= 1:
        return latest
    chosen = case if case in names else names[0]
    return [one for one in latest if _case_of(one) == chosen]


def study_cases(rows: list[Simulation]) -> list[str]:
    """그 점들의 사슬 이름(가져온 차례) — 판 1 의 작업은 빈 글자다."""
    return list(dict.fromkeys(_case_of(one) for one in rows))


def _case_of(simulation: Simulation) -> str:
    return str((simulation.source_meta or {}).get("case") or "")


def _in_study(study_id: str) -> ColumnElement[bool]:
    return and_(
        Simulation.source_kind == "doe_point",
        or_(
            Simulation.source_meta["study_id"].astext == study_id,
            and_(
                Simulation.source_meta["study_id"].astext.is_(None),
                Simulation.source_meta["study_name"].astext == study_id,
            ),
        ),
    )


def solve_on_of(simulation: Simulation) -> str:
    """어디서 풀었나 — 스펙에 칸이 없으면(기본값이라 안 적었거나 옛 작업) 이 서버."""
    return "ste" if (simulation.spec or {}).get("solve_on") == "ste" else "local"


def solver_of(simulation: Simulation) -> str:
    """그 작업의 솔버. 칸이 없는 옛 작업은 Ansys 다(`claim_next` 의 `COALESCE` 와 같다)."""
    return str((simulation.spec or {}).get("solver") or "ansys")


def _most(values: list[str], default: str) -> str:
    return Counter(values).most_common(1)[0][0] if values else default


def list_studies(
    db: Session,
    *,
    user: User,
    scope: str | None = None,
    folder: str | None = None,
    workspace_id: uuid.UUID | None = None,
) -> list[StudySummaryOut]:
    """가져온 DOE 목록. **작업 표에서 모은다** — 스터디를 따로 저장하지 않는다.

    `scope` — `mine`(내가 건 점이 있는 것) · `published`(게시된 점이 있는 것). 비우면 볼 수
    있는 것 전부(작업 목록과 같은 말이다).

    스터디 표를 따로 두면 작업을 지웠을 때 둘이 어긋나고, 그때 어느 쪽이 맞는지 알 수 없다.

    `folder` — None 이면 전부, 빈 것이면 폴더에 넣지 않은 것만, 아니면 그 폴더와 그 아래. DOE
    의 폴더는 그 설계점 작업들의 폴더(가장 많은 것)다.
    """
    wanted = folders.normalize(folder, _BAD_FOLDER) if folder is not None else None
    rows = list(
        db.scalars(
            _visible(user)
            .where(Simulation.source_kind == "doe_point")
            .order_by(Simulation.created_at)
        )
    )
    grouped: dict[str, list[Simulation]] = {}
    for one in rows:
        key = str(one.source_meta.get("study_id") or one.source_meta.get("study_name") or "")
        if key:
            grouped.setdefault(key, []).append(one)

    out: list[StudySummaryOut] = []
    for study_id, every in grouped.items():
        points = _latest_per_point(every)
        if scope == "mine" and not any(one.requested_by_id == user.id for one in points):
            continue
        if scope == "published" and not any(one.published_at for one in points):
            continue
        first = points[0]
        if workspace_id is not None and first.owner_workspace_id != workspace_id:
            continue
        factors: list[str] = []
        for point in points:
            for name in point.source_meta.get("params") or {}:
                if name not in factors:
                    factors.append(name)
        finished = [one.finished_at for one in points if one.finished_at]
        workspace = (
            db.get(Workspace, first.owner_workspace_id) if first.owner_workspace_id else None
        )
        # 주인의 점이 놓인 폴더 — 남이 다시 가져온 점의 폴더가 섞여도 주인의 정리를 따른다.
        owner = _study_owner(points)
        place = _most([one.folder for one in points if one.requested_by_id == owner], "")
        if wanted is not None and not _inside(place, wanted):
            continue
        out.append(
            StudySummaryOut(
                study_id=study_id,
                name=str(first.source_meta.get("study_name") or study_id),
                factors=factors,
                recipe=_most([one.recipe for one in points], "modal"),
                solvers=list(dict.fromkeys(solver_of(one) for one in points)),
                points=len(points),
                done=sum(1 for one in points if one.status == "done"),
                failed=sum(1 for one in points if one.status == "failed"),
                running=sum(1 for one in points if one.status in RUNNING_STATUSES),
                workspace_name=workspace.name if workspace else None,
                owner_id=_study_owner(points),
                owner_name=_user_name(db, _study_owner(points)),
                published=sum(1 for one in points if one.published_at is not None),
                auto_run_id=_study_auto_run(points),
                folder=place,
                created_at=first.created_at,
                finished_at=max(finished) if len(finished) == len(points) else None,
                ontology=_points_ontology(db, points),
            )
        )
    out.sort(key=lambda one: one.created_at, reverse=True)
    return out


def _inside(place: str, wanted: str) -> bool:
    """`place` 가 고른 폴더(빈 것이면 맨 위만, 아니면 그 폴더와 그 아래)에 드나."""
    return place == wanted or (bool(wanted) and place.startswith(wanted + "/"))


def result_of(simulation: Simulation) -> dict[str, Any]:
    """그 작업의 결과 파일. **결과 파일이 정본이다**(요약에는 몇 칸만 있다). 끝나지 않았거나
    못 읽으면 빈 것 — 비교 화면은 그 점을 빈칸으로 둔다."""
    if simulation.status != "done" or simulation.work_dir is None:
        return {}
    artifact = db_result_path(simulation)
    if artifact is None:
        return {}
    try:
        loaded = json.loads(artifact.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return loaded if isinstance(loaded, dict) else {}


def _tracks(
    points: list[Simulation], modes_by_point: dict[int, list[dict[str, Any]]]
) -> tuple[int | None, list[ModeTrackOut]]:
    """설계점 사이에서 **같은 모드를 잇는다.**

    기준은 지문이 있는 첫 점이다. 기준이 없으면(옛 작업 · fake 실행기) 잇지 않는다 — 억지로
    순번으로 이으면 그 선이 거짓말을 한다.
    """

    def signatures(number: int) -> list[list[float]]:
        return [one.get("signature") or [] for one in modes_by_point.get(number, [])]

    numbers = [int(one.source_meta.get("point") or 0) for one in points]
    reference = next((number for number in numbers if any(signatures(number))), None)
    if reference is None:
        return None, []

    base = signatures(reference)
    tracks = [
        ModeTrackOut(reference=index + 1, numbers={reference: index + 1}, confidence={})
        for index in range(len(base))
    ]
    for number in numbers:
        if number == reference:
            continue
        links = track_modes(base, signatures(number))
        for track, link in zip(tracks, links, strict=True):
            track.confidence[number] = link.confidence
            if link.number is not None:
                track.numbers[number] = link.number
    return reference, tracks


def db_result_path(simulation: Simulation) -> Path | None:
    if simulation.work_dir is None:
        return None
    return resolve_work_path(f"{simulation.work_dir}/result.json")


def get_study(db: Session, *, user: User, study_id: str, case: str | None = None) -> StudyOut:
    points = _study_points(db, user, study_id, case=case)
    if not points:
        raise NotFound(code("SIMULATIONS", 16), "그 DOE 를 찾을 수 없습니다.")
    every = _latest_per_point(_study_points(db, user, study_id, every=True))
    return _study_out(db, study_id, points, every)


def _auto_run_text(simulation: Simulation) -> str | None:
    found = (simulation.source_meta or {}).get(AUTO_RUN_KEY)
    return str(found) if found else None


def auto_run_of(simulation: Simulation) -> uuid.UUID | None:
    """그 작업을 건 자동 실행(ADR 0018) — 사람이 건 작업이면 None. 「자동」 배지가 읽는다."""
    found = _auto_run_text(simulation)
    if found is None:
        return None
    try:
        return uuid.UUID(found)
    except ValueError:
        return None


def _study_auto_run(points: list[Simulation]) -> uuid.UUID | None:
    """DOE 목록 줄의 「자동」 — 점에 붙은 실행 표시가 **모두 한 실행**이면 그 id. 표시가 없는
    점(사람이 실패한 점을 다시 가져온 작업)은 보지 않고, 두 실행이 섞였으면 None(어느 실행의
    DOE 라고 말할 수 없다). 이미 읽은 줄에서 셈한다 — 목록 한 쪽에 질의를 더하지 않는다."""
    runs = {auto_run_of(one) for one in points} - {None}
    return runs.pop() if len(runs) == 1 else None


def run_jobs(db: Session, run_id: uuid.UUID) -> list[Simulation]:
    """자동 실행 하나가 건 작업 전부(만든 차례) — **그 실행의 표시가 있는 것만.** 사람이 그
    실행의 실패한 점을 다시 가져온 작업은 섞이지 않는다(`RETRYABLE_BY_IMPORT` 로 누구나 다시
    가져올 수 있다). 보이는 범위로 거르지 않는다 — 부르는 쪽(`autopipe`)이 실행의 주인을
    본다."""
    return list(
        db.scalars(
            select(Simulation)
            .where(
                Simulation.deleted_at.is_(None),
                Simulation.source_meta[AUTO_RUN_KEY].astext == str(run_id),
            )
            .order_by(Simulation.created_at)
        )
    )


def jobs_of_runs(db: Session, run_ids: Collection[uuid.UUID]) -> dict[str, list[Simulation]]:
    """자동 실행 여럿이 건 작업 — **질의 한 번**(실행 id 글자 → 만든 차례의 작업). 관리 화면의
    「자동 실행」 목록이 한 쪽의 상태를 셀 때 쓴다 — 실행마다 `run_jobs` 를 부르면 쪽 하나에
    작업 표를 줄 수만큼 훑는다(`source_meta->>'auto_run'` 에는 색인이 없다, ADR 0018).
    거르기 · 차례는 `run_jobs` 와 같다.

    상태 · 시각 · 점 · 게시 · 실패 까닭만 싣는다(200점 실행이 쪽에 여럿이면 스펙 · 요약까지는
    무겁다) — 다른 칸을 읽으면 조용히 줄마다 묻지 않고 바로 오류가 난다(`raiseload`)."""
    if not run_ids:
        return {}
    found: dict[str, list[Simulation]] = {}
    for one in db.scalars(
        select(Simulation)
        .options(
            load_only(
                Simulation.id,
                Simulation.status,
                Simulation.source_meta,
                Simulation.created_at,
                Simulation.started_at,
                Simulation.finished_at,
                Simulation.published_at,
                Simulation.error_code,
                Simulation.error_message,
                raiseload=True,
            )
        )
        .where(
            Simulation.deleted_at.is_(None),
            Simulation.source_meta[AUTO_RUN_KEY].astext.in_(
                sorted({str(one) for one in run_ids})
            ),
        )
        .order_by(Simulation.created_at)
    ):
        found.setdefault(str(one.source_meta.get(AUTO_RUN_KEY)), []).append(one)
    return found


def latest_per_point(rows: list[Simulation]) -> list[Simulation]:
    """`_latest_per_point` 그대로 — 자동 실행이 「같은 점을 다시 걸었으면 마지막 작업만」
    센다."""
    return _latest_per_point(rows)


def study_of_jobs(
    db: Session, study_id: str, jobs: list[Simulation], case: str | None = None
) -> StudyOut:
    """**주어진 작업들로** 스터디 표를 짓는다 — `get_study` 와 같은 길(`_study_out`)이다.

    자동 실행의 판정(`autopipe`)이 그 실행이 건 작업만으로 `study_analyze` 와 같은 셈을 하는
    자리다 — 화면과 자동 결과가 같은 표에서 나와야 둘이 갈리지 않는다(규격 SB-AP5 시험 6).
    점마다 마지막 작업, 케이스로 나뉘었으면 한 케이스씩(`case`, 없으면 첫 사슬)."""
    latest = _latest_per_point(jobs)
    if not latest:
        raise NotFound(code("SIMULATIONS", 16), "그 DOE 를 찾을 수 없습니다.")
    names = study_cases(latest)
    points = latest
    if len(names) > 1:
        chosen = case if case in names else names[0]
        points = [one for one in latest if _case_of(one) == chosen]
    return _study_out(db, study_id, points, latest)


def analyze(
    study: StudyOut,
    *,
    objective: str | None = None,
    goal: Literal["min", "max"] = "min",
    where: list[str] | None = None,
) -> StudyAnalysisOut:
    """`analyze_study` 의 셈 그대로(`analysis.analyze`) — 이미 지은 표로. 모르는 열 · 못 읽는
    조건은 `ValueError`(부르는 쪽이 제 말로 바꾼다)."""
    return study_analysis.analyze(study, objective=objective, goal=goal, where=where)


def _study_out(
    db: Session, study_id: str, points: list[Simulation], every: list[Simulation]
) -> StudyOut:
    cases = [one for one in study_cases(every) if one]
    factors: list[str] = []
    for point in points:
        for name in point.source_meta.get("params") or {}:
            if name not in factors:
                factors.append(name)

    # **결과 파일은 점마다 한 번만 연다** — 모드 잇기와 정적 · 조화 값이 같은 파일에서 나온다.
    results = {int(one.source_meta.get("point") or 0): result_of(one) for one in points}
    modes_by_point = {
        number: core_values.elastic_modes(loaded)[:COMPARE_MODES]
        for number, loaded in results.items()
    }
    reference, tracks = _tracks(points, modes_by_point)
    return StudyOut(
        study_id=study_id,
        name=str(points[0].source_meta.get("study_name") or study_id),
        factors=factors,
        recipe=_most([one.recipe for one in points], "modal"),
        solvers=list(dict.fromkeys(solver_of(one) for one in points)),
        reference_point=reference,
        tracks=tracks,
        owner_id=_study_owner(points),
        owner_name=_user_name(db, _study_owner(points)),
        published=sum(1 for one in points if one.published_at is not None),
        points=[
            _study_point(one, results[int(one.source_meta.get("point") or 0)])
            for one in points
        ],
        ontology=_points_ontology(db, points),
        cases=cases,
        case=_case_of(points[0]) or None,
    )


def analyze_study(
    db: Session,
    *,
    user: User,
    study_id: str,
    result: str | None = None,
    objective: str | None = None,
    goal: Literal["min", "max"] = "min",
    where: list[str] | None = None,
    x: str | None = None,
    y: str | None = None,
    case: str | None = None,
) -> StudyAnalysisOut:
    """DOE 분석(`analysis.py`) — 비교 화면과 같은 표에서 셈한다. 모르는 열 · 못 읽는 조건은
    400 으로, **쓸 수 있는 열을 함께** 말한다(AI 가 다시 고를 수 있게). 해석 케이스로 나뉜
    DOE 는 한 케이스씩(`case`, 없으면 첫 사슬)."""
    study = get_study(db, user=user, study_id=study_id, case=case)
    try:
        return study_analysis.analyze(
            study, result=result, objective=objective, goal=goal, where=where, x=x, y=y
        )
    except ValueError as problem:
        raise AppError(code("SIMULATIONS", 36), str(problem), status=400) from None


def _study_owner(points: list[Simulation]) -> uuid.UUID | None:
    """스터디의 주인 — 점들을 가장 많이 건 사람. 실패한 점을 다른 사람이 다시 가져오면
    섞인다."""
    found = Counter(one.requested_by_id for one in points if one.requested_by_id)
    return found.most_common(1)[0][0] if found else None


def _study_point(simulation: Simulation, loaded: dict[str, Any]) -> StudyPointOut:
    number = int(simulation.source_meta.get("point") or 0)
    case = _case_of(simulation) or None
    summary = simulation.summary or {}
    found = core_values.read(loaded) if loaded else None
    return StudyPointOut(
        simulation_id=simulation.id,
        number=number,
        case=case,
        # **숫자로 못 읽는 값도 그대로 낸다**(재료 이름 같은 것). 버리면 두 설계점이 화면에서
        # 똑같아 보이고, 사람은 왜 결과가 다른지 알 수 없다.
        params=dict(simulation.source_meta.get("params") or {}),
        status=simulation.status,
        error_code=simulation.error_code,
        published=simulation.published_at is not None,
        auto_run_id=auto_run_of(simulation),
        recipe=simulation.recipe,
        solver=solver_of(simulation),
        solve_on=solve_on_of(simulation),
        first_elastic_hz=summary.get("first_elastic_hz"),
        mass_kg=_mass_of(summary),
        mass_by_body=_masses_of(summary),
        nodes=summary.get("nodes"),
        frequencies=[
            float(mode["frequency_hz"])
            for mode in core_values.elastic_modes(loaded)[:COMPARE_MODES]
        ],
        **_mode_participation(loaded),
        max_displacement_mm=found.max_displacement_mm if found else None,
        max_von_mises_mpa=found.max_von_mises_mpa if found else None,
        max_equivalent_plastic_strain=found.max_equivalent_plastic_strain if found else None,
        peak_hz=found.peak_hz if found else None,
        peak_displacement_mm=found.peak_displacement_mm if found else None,
        reactions_n=found.reactions_n if found else {},
        bolts_n=found.bolts_n if found else {},
        probes_mm=found.probes_mm if found else {},
        probe_vectors_mm=found.probe_vectors_mm if found else {},
        probe_peaks_hz=found.probe_peaks_hz if found else {},
        probe_grms=found.probe_grms if found else {},
        relative_mm=found.relative_mm if found else {},
        joint_force_n=found.joint_force_n if found else {},
        joint_moment_nmm=found.joint_moment_nmm if found else {},
        driver_torque_nmm=found.driver_torque_nmm if found else {},
        driver_torque_rms_nmm=found.driver_torque_rms_nmm if found else {},
        driver_force_n=found.driver_force_n if found else {},
        driver_force_rms_n=found.driver_force_rms_n if found else {},
        motion_displacement_mm=found.motion_displacement_mm if found else {},
        motion_velocity_mm_s=found.motion_velocity_mm_s if found else {},
        motion_acceleration_mm_s2=found.motion_acceleration_mm_s2 if found else {},
    )


#: 회피 대역의 유효질량 기준이 보는 방향.
_MASS_DIRECTIONS = ("X", "Y", "Z")


def _mode_participation(loaded: dict[str, Any]) -> dict[str, list[dict[str, float]]]:
    """탄성 모드마다 **유효질량비**(방향 → 0~1)와 **측정점 움직임**(측정점 → 0~1) —
    `frequencies` 와 같은 차례. 표가 없는 결과면 빈 칸이다."""
    if not loaded or (loaded.get("recipe") or "modal") != "modal":
        return {}
    modes = core_values.elastic_modes(loaded)[:COMPARE_MODES]
    table = loaded.get("participation") or {}
    shares = core_measured.visibility(loaded)
    masses: list[dict[str, float]] = []
    probes: list[dict[str, float]] = []
    for mode in modes:
        number = mode.get("number")
        row: dict[str, float] = {}
        for direction in _MASS_DIRECTIONS:
            values = table.get(direction) if isinstance(table, dict) else None
            if not isinstance(values, dict):
                continue
            value = values.get(str(number), values.get(number))
            if isinstance(value, int | float):
                row[direction] = round(float(value), 6)
        masses.append(row)
        probes.append(
            {
                name: round(found[number], 4)
                for name, found in shares.items()
                if isinstance(number, int) and number in found
            }
        )
    return {
        "mode_mass": masses if any(masses) else [],
        "mode_probes": probes if any(probes) else [],
    }


# --- 주파수 요구 조건 — 목표 주파수 · 회피 대역(`frequency.py`) ---------------------------


def _frequency_row(db: Session, study_id: str) -> StudyFrequencyRequirement | None:
    return db.scalar(
        select(StudyFrequencyRequirement).where(StudyFrequencyRequirement.study_id == study_id)
    )


def _modal_study(db: Session, user: User, study_id: str, case: str | None = None) -> StudyOut:
    study = get_study(db, user=user, study_id=study_id, case=case)
    if case is None and study.recipe != "modal" and len(study.cases) > 1:
        # 케이스로 나뉜 DOE — 고른 것이 없으면 모달 사슬을 찾아 그것으로 판정한다.
        for one in study.cases:
            candidate = get_study(db, user=user, study_id=study_id, case=one)
            if candidate.recipe == "modal":
                return candidate
    if study.recipe != "modal":
        raise AppError(
            code("SIMULATIONS", 40),
            f"주파수 요구 조건은 모달 DOE 에만 겁니다 — 이 스터디는 {study.recipe} 입니다.",
            status=400,
        )
    return study


def frequency_check(
    db: Session,
    *,
    user: User,
    study_id: str,
    draft: FrequencyRequirementsIn | None = None,
    case: str | None = None,
) -> FrequencyCheckOut:
    """스터디의 주파수 요구 판정. `draft` 를 주면 **저장하지 않고** 그 요구로 셈한다(화면이
    입력을 고칠 때마다 부르는 미리보기 — 같은 셈을 두 벌로 두지 않는다)."""
    study = _modal_study(db, user, study_id, case)
    row = _frequency_row(db, study_id)
    if draft is not None:
        requirements: list[FrequencyRequirement] = list(draft.requirements)
    else:
        stored = FrequencyRequirementsIn.model_validate(
            {"requirements": row.rows if row else []}
        )
        requirements = list(stored.requirements)
    out = study_frequency.evaluate(study, requirements)
    out.saved = draft is None and row is not None
    if row is not None:
        out.updated_at = row.updated_at
        out.updated_by_name = _user_name(db, row.updated_by_id)
    return out


def save_frequency(
    db: Session, *, user: User, study_id: str, body: FrequencyRequirementsIn
) -> FrequencyCheckOut:
    """요구 조건을 스터디에 저장한다 — **그 점들을 건 사람이나 시스템 관리자만**(실측과
    같다)."""
    points = _study_points(db, user, study_id)
    if not points:
        raise NotFound(code("SIMULATIONS", 16), "그 DOE 를 찾을 수 없습니다.")
    _require_study_owner(user, points)
    _modal_study(db, user, study_id)
    row = _frequency_row(db, study_id)
    rows = [one.model_dump(mode="json") for one in body.requirements]
    if row is None:
        row = StudyFrequencyRequirement(study_id=study_id, rows=rows, updated_by_id=user.id)
        db.add(row)
    else:
        row.rows = rows
        row.updated_by_id = user.id
        row.updated_at = datetime.now(UTC)
    db.commit()
    return frequency_check(db, user=user, study_id=study_id)


# --- CSV ---------------------------------------------------------------------


def _number(value: float | None, digits: int = 6) -> str:
    """CSV 칸 하나. **없는 값은 빈칸** — 0 으로 적으면 「0 이었다」 로 읽힌다."""
    if value is None:
        return ""
    return f"{value:.{digits}g}"


def _keys_in(points: list[StudyPointOut], pick: Any) -> list[str]:
    """점들에 나온 이름(영역 · 측정점)을 **처음 나온 순서**로."""
    seen: dict[str, None] = {}
    for one in points:
        for name in pick(one):
            seen.setdefault(str(name), None)
    return list(seen)


def study_table(study: StudyOut) -> tuple[list[str], list[list[str]]]:
    """스터디 → CSV 머리와 줄. **화면과 같은 값**(`StudyOut`)에서 만든다 — 두 길이 따로
    계산하면 언젠가 갈리고, 그때 화면과 엑셀이 다른 말을 한다.

    단위는 머리에 붙인다(늘 mm · MPa · N · Hz). 모드는 **형상으로 이은 열**만 낸다 — 이은 것이
    없으면(지문 없는 작업) 그 점의 k 번째 탄성 모드를 「순번」 이라고 밝혀 적는다.
    """
    points = study.points
    head = ["설계점", *study.factors, "상태", "해석 종류", "솔버"]
    picks: list[Any] = []

    if study.recipe == "static":
        head += ["최대 변형 (mm)", "최대 상당응력 (MPa)"]
        picks += [lambda one: one.max_displacement_mm, lambda one: one.max_von_mises_mpa]
        # 소성 재료로 푼 점이 하나라도 있을 때만 — 탄성 스터디에 빈 열을 두지 않는다.
        if any(one.max_equivalent_plastic_strain is not None for one in points):
            head.append("최대 등가 소성 변형률")
            picks.append(lambda one: one.max_equivalent_plastic_strain)
        for region in _keys_in(points, lambda one: one.reactions_n):
            for axis, label in enumerate(("Fx", "Fy", "Fz")):
                head.append(f"반력 {region} {label} (N)")
                picks.append(
                    lambda one, r=region, a=axis: (one.reactions_n.get(r) or [None] * 3)[a]
                )
            head.append(f"반력 {region} 크기 (N)")
            picks.append(
                lambda one, r=region: (
                    sum(value**2 for value in one.reactions_n[r]) ** 0.5
                    if r in one.reactions_n
                    else None
                )
            )
        for name in _keys_in(points, lambda one: one.bolts_n):
            head.append(f"볼트 {name} 힘 (N)")
            picks.append(lambda one, n=name: one.bolts_n.get(n))
        for name in _keys_in(points, lambda one: one.probes_mm):
            head.append(f"측정점 {name} 변위 (mm)")
            picks.append(lambda one, n=name: one.probes_mm.get(n))
            for axis, label in enumerate(("X", "Y", "Z")):
                head.append(f"측정점 {name} {label} (mm)")
                picks.append(
                    lambda one, n=name, a=axis: (one.probe_vectors_mm.get(n) or [None] * 3)[a]
                )
        for pair in _keys_in(points, lambda one: one.relative_mm):
            for axis, label in enumerate(("X", "Y", "Z")):
                head.append(f"상대 변위 {pair} {label} (mm)")
                picks.append(
                    lambda one, n=pair, a=axis: (one.relative_mm.get(n) or [None] * 3)[a]
                )
    elif study.recipe == "random":
        head += ["최대 1σ 변위 (mm)", "최대 상당응력 1σ (MPa)"]
        picks += [lambda one: one.max_displacement_mm, lambda one: one.max_von_mises_mpa]
        for name in _keys_in(points, lambda one: one.probe_grms):
            head += [f"측정점 {name} 가속도 1σ (g)", f"측정점 {name} 1σ 변위 (mm)"]
            picks += [
                lambda one, n=name: one.probe_grms.get(n),
                lambda one, n=name: one.probes_mm.get(n),
            ]
    elif study.recipe == "multibody":
        # 이력마다 크기의 시간 최대(구동 토크는 RMS 도) — 비교 탭 · `analysis` 의 열과 같다.
        for _, label, unit, pick in study_analysis.MULTIBODY_RESULTS:
            for name in _keys_in(points, pick):
                head.append(f"{label.format(name=name)} ({unit})")
                picks.append(lambda one, n=name, p=pick: p(one).get(n))
    elif study.recipe == "harmonic":
        head += ["봉우리 주파수 (Hz)", "봉우리 변위 (mm)", "봉우리 상당응력 (MPa)"]
        picks += [
            lambda one: one.peak_hz,
            lambda one: one.peak_displacement_mm,
            lambda one: one.max_von_mises_mpa,
        ]
        for name in _keys_in(points, lambda one: one.probes_mm):
            head += [f"측정점 {name} 봉우리 주파수 (Hz)", f"측정점 {name} 봉우리 진폭 (mm)"]
            picks += [
                lambda one, n=name: one.probe_peaks_hz.get(n),
                lambda one, n=name: one.probes_mm.get(n),
            ]
    else:
        head.append("1차 고유진동수 (Hz)")
        picks.append(lambda one: one.first_elastic_hz)
        if study.tracks:
            base = f"p{(study.reference_point or 0):04d}"
            for track in study.tracks:
                head.append(f"모드 {track.reference}차 (Hz · 기준 {base} 에서 형상으로 이음)")
                picks.append(
                    lambda one, t=track: (
                        one.frequencies[t.numbers[one.number] - 1]
                        if one.number in t.numbers
                        and t.numbers[one.number] - 1 < len(one.frequencies)
                        else None
                    )
                )
        else:
            for index in range(max((len(one.frequencies) for one in points), default=0)):
                head.append(f"탄성 {index + 1}번째 (Hz · 순번 — 같은 모드라는 보장이 없다)")
                picks.append(
                    lambda one, i=index: (
                        one.frequencies[i] if i < len(one.frequencies) else None
                    )
                )
    # 끝의 세 칸은 레시피와 무관하다 — 아래 줄도 같은 순서로 채운다.
    head += ["질량 (kg)", "절점", "작업 ID"]

    rows: list[list[str]] = []
    for one in points:
        line = [f"p{one.number:04d}"]
        line += [str(one.params.get(factor, "")) for factor in study.factors]
        line += [
            one.status,
            study.recipe if one.recipe == study.recipe else one.recipe,
            one.solver,
        ]
        line += [_number(pick(one)) for pick in picks]
        line += [
            _number(one.mass_kg),
            "" if one.nodes is None else str(one.nodes),
            str(one.simulation_id),
        ]
        rows.append(line)
    return head, rows


def study_csv(
    db: Session, *, user: User, study_id: str, case: str | None = None
) -> tuple[str, str]:
    """스터디를 CSV 로 — `(파일 이름, 본문)`. 화면과 같은 권한 · 같은 값이다. 해석 케이스로
    나뉜 DOE 는 한 케이스씩이고 파일 이름에 케이스가 붙는다."""
    study = get_study(db, user=user, study_id=study_id, case=case)
    head, rows = study_table(study)
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(head)
    writer.writerows(rows)
    suffix = f" · {study.case}" if study.case and len(study.cases) > 1 else ""
    return f"{study.name}{suffix}.csv", buffer.getvalue()


def retry(
    db: Session, *, user: User, simulation_id: uuid.UUID, solve_on: str | None = None
) -> Simulation:
    """실패한 작업을 처음부터 다시 건다. 단계별 재시도(솔버만 다시)는 5단계.

    `solve_on` 을 주면 **풀 곳을 바꿔** 다시 건다 — STE 가 안 돼 실패한 작업을 「이 서버에서
    다시」(요청서 E-2: STE 가 안 되면 몰래 바꾸지 않고, 사람이 고르게 한다). 다른 설정(작업을
    만들 때 고정한 값)은 그대로다.

    자동 파이프라인이 실행한 작업은 다시 걸지 않는다(SIMULATIONS-0049, ADR 0018) — 엔진에 답한
    실행의 셈이 바뀐다."""
    simulation = get_visible(db, user=user, simulation_id=simulation_id)
    _require_owner(user, simulation)
    if simulation.status not in ("failed", "canceled"):
        raise AppError(
            code("SIMULATIONS", 9),
            "실패했거나 취소한 작업만 다시 걸 수 있습니다.",
            status=409,
            details={"status": simulation.status},
        )
    replaced = (simulation.source_meta or {}).get("superseded_by")
    if replaced:
        # **다시 가져온 점의 옛 시도는 다시 걸지 않는다** — 옛 점 파일로 돌아 새 작업을 가린다
        # (스터디는 점마다 마지막 작업을 본다).
        raise AppError(
            code("SIMULATIONS", 31),
            "이 점은 다시 가져왔습니다 — 새로 만든 작업에서 다시 실행하세요.",
            status=409,
            details={"superseded_by": replaced},
        )
    run = auto_run_of(simulation)
    if run is not None:
        # **엔진에 답한 자동 실행의 셈을 바꾸지 않는다**(ADR 0018) — 같은 줄을 다시 돌리면 그
        # 실행의 표시(`auto_run`)가 남아 끝난 실행이 다시 「진행 중」 이 되고 결과도 바뀐다.
        # 엔진은 끝 상태를 받은 run_ref 를 다시 묻지 않는다(다시 돌릴 때는 새 실행). 사람의
        # 「DOE 다시 가져오기」 는 표시 없는 새 작업이라 그대로 된다. 「이 서버에서 다시」 도
        # 이 길이다.
        raise AppError(
            code("SIMULATIONS", 49),
            "자동 파이프라인이 실행한 작업은 그 자리에서 다시 실행하지 않습니다 — 엔진에 "
            "답한 결과가 바뀝니다. DOE 를 다시 가져오면 실패한 점을 새 작업으로 실행합니다.",
            status=409,
            details={"auto_run": str(run)},
        )
    if solve_on is not None and solve_on != solve_on_of(simulation):
        _move_solve_place(db, user, simulation, solve_on)
    elif solve_on_of(simulation) == "ste":
        # **그대로 STE 로 다시 걸어도 같은 검사** — STE 잡은 건 사람 명의로 나간다(다시 거는
        # 시스템 관리자가 아니라). 그 사이 허용이 해제됐으면 「이 서버에서 다시」 를 고른다.
        require_ste(db, _requester(db, simulation))
    simulation.status = "queued"
    simulation.stages = _initial_stages()
    simulation.summary = None
    simulation.error_code = None
    simulation.error_message = None
    simulation.worker_id = None
    simulation.started_at = None
    simulation.finished_at = None
    simulation.heartbeat_at = None
    # **취소 표시를 지운다.** 안 지우면 다시 건 작업이 첫 확인에서 곧바로 멈춘다.
    simulation.cancel_requested_at = None
    # 지난 시도의 산출물 행은 뺀다 — 같은 이름으로 다시 쓰이므로 남기면 목록에 두 벌이 선다.
    # 파일은 그대로다(덮어써진다). 입력(형상 · 스펙)은 남긴다.
    for artifact in _artifacts_of(db, simulation.id):
        if artifact.stage != "input":
            db.delete(artifact)
    db.commit()
    db.refresh(simulation)
    if get_settings().jobs_inline:
        execute(db, simulation, worker_id="inline")
    return simulation


def _move_solve_place(db: Session, user: User, simulation: Simulation, solve_on: str) -> None:
    """작업의 풀 곳을 바꾼다 — 스펙과 작업 폴더의 `spec.json`(자식이 읽는다)을 함께. 바뀐 것은
    `source_meta.solve_on_changes` 에 남긴다(결과 목록의 「어디서 풀었나」 가 사람을 속이지
    않게)."""
    before = str((simulation.spec or {}).get("solve_on") or "local")
    if solve_on == before:
        return
    spec = dict(simulation.spec or {})
    if solve_on == "ste":
        if solver_of(simulation) != "calculix":
            raise AppError(
                code("SIMULATIONS", 42),
                "STE 에서 풀 수 있는 것은 CalculiX 작업뿐입니다.",
                status=400,
            )
        # 허용은 **건 사람**의 것을 본다 — STE 잡은 그 사람 명의로 나간다.
        require_ste(db, _requester(db, simulation))
        spec["solve_on"] = "ste"
    else:
        spec.pop("solve_on", None)
    simulation.spec = spec
    meta = dict(simulation.source_meta or {})
    meta["solve_on_changes"] = [
        *(meta.get("solve_on_changes") or []),
        {
            "from": before,
            "to": solve_on,
            "at": _iso(_now()),
            "by": user.display_name or user.email,
        },
    ]
    simulation.source_meta = meta
    workdir = _work_dir_of(simulation)
    if workdir is not None:
        (workdir / "spec.json").write_text(
            json.dumps(spec, ensure_ascii=False, indent=2), encoding="utf-8"
        )


# --- 집기 ------------------------------------------------------------------------


def _cancel_requested(db: Session, simulation_id: uuid.UUID) -> bool:
    """**다른 프로세스가 누른 것을 본다.** 워커는 사람의 화면을 모르고, DB 가 유일한 통로다.

    돌고 있는 행만 다시 읽는다 — 한 단계에 몇 초마다 한 번이라 값싸다.
    """
    db.expire_all()
    found = db.get(Simulation, simulation_id)
    return found is not None and found.cancel_requested_at is not None


def _still_mine(db: Session, simulation_id: uuid.UUID, worker_id: str) -> bool:
    """**아직 내 작업인가.** 신호가 끊긴 사이(DB 가 몇 분 끊겼다 돌아온 때) 다른 워커가 이
    작업을 되살려 집어 갔으면 손을 뗀다 — 안 그러면 두 워커가 같은 작업에 결과를 덮어쓴다."""
    owner = db.scalar(select(Simulation.worker_id).where(Simulation.id == simulation_id))
    return owner == worker_id


def cancel(db: Session, *, user: User, simulation_id: uuid.UUID) -> Simulation:
    """작업을 멈춘다.

    **대기 중이면 곧바로, 돌고 있으면 곧 멈춘다** — 워커가 다음 확인 지점(몇 초)에서 보고
    자식 프로세스를 내린다. 끝난 작업은 되돌릴 것이 없다.
    """
    simulation = get_visible(db, user=user, simulation_id=simulation_id)
    _require_owner(user, simulation)
    if is_final(simulation.status):
        raise AppError(
            code("SIMULATIONS", 17),
            "이미 끝난 작업입니다.",
            status=409,
            details={"status": simulation.status},
        )

    simulation.cancel_requested_at = _now()
    if simulation.status == "queued":
        # 아직 아무도 안 집었다 — 여기서 끝낸다. 워커를 기다릴 이유가 없다.
        _close_queued(simulation)
    db.commit()
    db.refresh(simulation)
    return simulation


def _close_queued(simulation: Simulation) -> None:
    simulation.status = "canceled"
    simulation.cancel_requested_at = simulation.cancel_requested_at or _now()
    simulation.finished_at = _now()
    simulation.stages = [
        {**one, "status": "canceled" if one["status"] == "pending" else one["status"]}
        for one in simulation.stages
    ]


#: STE 로 풀 작업인가(SQL) — `solve_on` 이 없으면 이 서버다.
STE_ROW = "COALESCE({row}.spec->>'solve_on', 'local') = 'ste'"
#: STE 동시 한도의 셈과 집기를 한 줄로 세우는 잠금 번호(`pg_advisory_xact_lock`) — 「STE」.
STE_CLAIM_LOCK = 0x535445
#: 그 풀 곳을 집는 워커가 없을 때의 대기 까닭(`QueueOut.held`, ADR 0020) — 작업을 건 사람이
#: 읽고 운영자에게 전할 문장이라 할 일을 말한다. 그 솔버를 집는 워커는 있다(`_place_stranded`).
PLACE_HELD = {
    "ste": (
        "STE 작업을 집는 워커가 없습니다 — 운영자가 STE 작업을 집는 워커를 실행해야 합니다"
        "(지금 워커는 모두 이 서버 작업만 집습니다)."
    ),
    "local": (
        "이 서버에서 푸는 작업을 집는 워커가 없습니다 — 운영자가 이 서버 작업을 집는 워커를 "
        "실행해야 합니다(지금 워커는 모두 STE 작업만 집습니다)."
    ),
}


def ste_limits(db: Session) -> tuple[int, int]:
    """STE 동시 작업 한도(전체, 사람별) — 서버 설정 → `.env` → 기본(전체 4 · 사람당 2,
    2026-12-20 사용자 결정). 0 이면 한도 없음. 요청서 E-6."""
    now = runtime.effective(db)
    return (
        int(now["ste_solve_max_inflight"].value or 0),
        int(now["ste_solve_max_inflight_per_user"].value or 0),
    )


def _ste_hold(db: Session, simulation: Simulation) -> str | None:
    """대기 중인 STE 작업이 **한도에 걸려 서 있나** — 그 까닭 한 줄(`QueueOut.held`)."""
    if solve_on_of(simulation) != "ste":
        return None
    total, per_user = ste_limits(db)
    if not total and not per_user:
        return None
    on_ste = (
        func.coalesce(Simulation.spec["solve_on"].astext, "local") == "ste",
        Simulation.deleted_at.is_(None),
        Simulation.status.in_(RUNNING_STATUSES),
    )
    if total:
        running = db.scalar(select(func.count()).where(*on_ste)) or 0
        if running >= total:
            return (
                f"STE 동시 작업 한도(이 서버 전체 {total}개)가 찼습니다 — 도는 STE 작업이 "
                "끝나면 집힙니다."
            )
    if per_user:
        mine = Simulation.requested_by_id.is_not_distinct_from(simulation.requested_by_id)
        running = db.scalar(select(func.count()).where(*on_ste, mine)) or 0
        if running >= per_user:
            return (
                f"이 사람의 STE 동시 작업 한도({per_user}개)가 찼습니다 — 그 사람의 도는 STE "
                "작업이 끝나면 집힙니다."
            )
    return None


def claim_next(
    db: Session,
    worker_id: str,
    *,
    solvers: tuple[str, ...] | None = None,
    places: tuple[str, ...] | None = None,
) -> Simulation | None:
    """queued 하나를 가져온다. `SKIP LOCKED` — 다른 워커가 잠근 행은 건너뛴다. 이것이 없으면 두
    번째 워커는 첫 워커가 커밋할 때까지 서고, 워커를 늘린 뜻이 없어진다.

    `solvers` 를 주면 **그 솔버의 작업만** 집는다. 쓰는 곳은 하나다: **Ansys 는 노드락
    라이선스가 하나라 워커도 하나여야 하고, CalculiX 는 라이선스가 없어 코어 수만큼 띄울 수
    있다.** 그래서 운영은 「Ansys 워커 하나 + CalculiX 워커 N개」 로 띄운다. 구분이 없으면
    CalculiX 를 늘리려고 워커를 늘렸다가 **Ansys 작업이 라이선스 오류로 실패한다.**

    솔버 칸이 없는 옛 작업은 `ansys` 로 본다 — 칸이 생기기 전에는 Ansys 로 풀었다(기본값이
    CalculiX 로 바뀐 뒤에도 같다 — `spec.parse_stored_spec`).

    `places` 를 주면 **그 풀 곳의 작업만** 집는다(ADR 0020, `SIMULATION_PLACES`) — `ste` 는
    STE 로 푸는 작업(`STE_ROW`), `local` 은 이 서버에서 푸는 작업. 비우면 둘 다. STE 작업은
    솔브 동안 워커 자리를 쥔 채 STE 잡을 기다리므로 운영은 STE 만 집는 가벼운 워커를 따로
    띄운다 — 그래야 이 서버의 해석 워커가 STE 에 묶이지 않는다. 모르는 이름은 어느 작업과도
    맞지 않는다. **STE 동시 한도의 잠금은 STE 를 집는 워커만 잡는다** — 이 서버 작업만 집는
    워커의 집기는 도는 STE 작업 수를 바꾸지 않아 셈과 한 줄로 설 까닭이 없고, 잡으면 STE
    워커들의 집기 뒤에 매번 줄을 선다.

    **사람마다 번갈아 집는다**(ADR 0011). 먼저 건 순서로만 집으면 DOE 200점을 먼저 건 사람
    뒤에서 한 건을 건 사람이 200건을 기다린다(MCP 로 AI 가 DOE 를 통째로 걸기 쉬워졌다).
    그래서 같은 솔버 안에서 ① 지금 도는 작업이 적은 사람 ② 그중 마지막으로 집힌 때가 오래된
    사람(한 번도 안 집힌 사람이 먼저) ③ 먼저 건 것 — 순서로 집는다. 워커가 하나여도 ②가
    번갈아 준다(①만이면 워커가 비는 순간 모두 0 이라 먼저 건 사람만 계속 집힌다). 한 사람의
    작업끼리는 지금처럼 먼저 건 순서다.
    """
    takes_local = places is None or "local" in places
    takes_ste = places is None or "ste" in places
    if not (takes_local or takes_ste):
        return None  # 아는 풀 곳이 없다 — 워커는 이런 설정으로 뜨지 않는다(`check_places`)
    where = "s.status = 'queued' AND s.deleted_at IS NULL"
    params: dict[str, Any] = {}
    if solvers is not None:
        where += " AND COALESCE(s.spec->>'solver', 'ansys') = ANY(:solvers)"
        params["solvers"] = list(solvers)
    if not takes_local:
        where += f" AND {STE_ROW.format(row='s')}"
    elif not takes_ste:
        where += f" AND NOT ({STE_ROW.format(row='s')})"
    running = ", ".join(f"'{one}'" for one in RUNNING_STATUSES)
    same_owner = (
        "r.requested_by_id IS NOT DISTINCT FROM s.requested_by_id AND r.deleted_at IS NULL "
        "AND COALESCE(r.spec->>'solver', 'ansys') = COALESCE(s.spec->>'solver', 'ansys')"
    )
    total, per_user = ste_limits(db) if takes_ste else (0, 0)
    if total or per_user:
        # **STE 동시 한도**(요청서 E-6) — 찬 STE 작업은 건너뛰고 다른 작업을 집는다. 셈과
        # 집기를 한 줄로 세운다: 워커 둘이 같은 빈자리를 함께 보면 한도를 넘는다(SKIP LOCKED
        # 는 서로의 집기를 못 본다). 잠금은 커밋에서 풀린다.
        db.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": STE_CLAIM_LOCK})
        on_ste = (
            f"{STE_ROW.format(row='r')} AND r.deleted_at IS NULL AND r.status IN ({running})"
        )
        full = []
        if total:
            full.append(f"(SELECT count(*) FROM simulations r WHERE {on_ste}) >= :ste_total")
            params["ste_total"] = total
        if per_user:
            full.append(
                f"(SELECT count(*) FROM simulations r WHERE {on_ste} "
                "AND r.requested_by_id IS NOT DISTINCT FROM s.requested_by_id) >= :ste_user"
            )
            params["ste_user"] = per_user
        where += f" AND NOT ({STE_ROW.format(row='s')} AND ({' OR '.join(full)}))"
    picked = db.execute(
        text(
            f"SELECT s.id FROM simulations s WHERE {where} "
            "ORDER BY "
            f"(SELECT count(*) FROM simulations r WHERE {same_owner} "
            f"AND r.status IN ({running})), "
            f"(SELECT max(r.started_at) FROM simulations r WHERE {same_owner}) NULLS FIRST, "
            "s.created_at "
            "LIMIT 1 FOR UPDATE OF s SKIP LOCKED"
        ),
        params,
    ).scalar()
    if picked is None:
        db.commit()
        return None
    now = _now()
    db.execute(
        update(Simulation)
        .where(Simulation.id == picked)
        .values(
            status="fetching",
            worker_id=worker_id,
            started_at=now,
            heartbeat_at=now,
            attempts=Simulation.attempts + 1,
        )
    )
    db.commit()
    simulation = db.get(Simulation, picked)
    assert simulation is not None
    return simulation


def requeue_stale(db: Session) -> int:
    """워커가 죽어 도는 상태에 갇힌 작업을 되살린다. 시도 한도를 넘긴 것은 `worker_lost` 로
    적는다.

    죽은 것을 아는 길은 둘이다 — 그 워커의 **신호가 끊겼거나**(`simulation_workers`, 2분),
    신호를 안 적는 워커(옛 워커 · 인라인)면 **단계가 너무 오래 멈췄거나**(3시간). 앞의 길이
    없으면 죽은 워커의 작업이 3시간 동안 「도는 중」 으로 보인다. 취소를 요청받은 채 죽었으면
    되살리지 않고 취소로 끝낸다 — 되살리면 사람이 멈춘 작업이 다시 돈다.
    """
    now = _now()
    lost = set(
        db.scalars(
            select(SimulationWorker.id).where(
                SimulationWorker.last_seen_at < now - WORKER_LOST_AFTER,
                SimulationWorker.state != "stopped",
            )
        )
    )
    seen = set(db.scalars(select(SimulationWorker.id)))
    # **세션이 들고 있던 사본을 믿지 않는다** — 취소는 다른 요청이 적는다. 묵은 사본으로
    # 판정하면 사람이 멈춘 작업을 되살린다.
    running = db.scalars(
        select(Simulation)
        .where(Simulation.status.in_(RUNNING_STATUSES))
        .execution_options(populate_existing=True)
    )
    stale = [
        one
        for one in running
        if one.worker_id in lost
        or (
            one.worker_id not in seen
            and one.heartbeat_at is not None
            and one.heartbeat_at < now - STALE_AFTER
        )
    ]
    for simulation in stale:
        _close_stale_ste_jobs(db, simulation)
        if simulation.cancel_requested_at is not None:
            simulation.status = "canceled"
            simulation.error_message = "취소를 요청받은 채 워커가 멈췄습니다."
            simulation.finished_at = now
        elif simulation.attempts >= MAX_ATTEMPTS:
            simulation.status = "failed"
            simulation.error_code = "worker_lost"
            simulation.error_message = "워커가 응답하지 않아 중단됐습니다(재시도 한도)."
            simulation.finished_at = _now()
        else:
            simulation.status = "queued"
            simulation.stages = _initial_stages()
            simulation.worker_id = None
            simulation.started_at = None
            simulation.heartbeat_at = None
    db.commit()
    # 죽은 워커의 STE 작업은 이제 도는 STE 잡이 아니다 — 그 사람의 STE 사용이 해제됐으면 미뤄
    # 둔 회수를 한다(되살린 작업은 다시 집힐 때 솔브 직전에 거절된다).
    for requester_id in {one.requested_by_id for one in stale if solve_on_of(one) == "ste"}:
        _settle_quietly(db, requester_id)
    return len(stale)


def _close_stale_ste_jobs(db: Session, simulation: Simulation) -> None:
    """**죽은 워커가 STE 에 남긴 잡을 멈춘다**(요청서 E-4) — 되살리면 처음부터 다시 풀고,
    취소 · 실패로 끝내면 아무도 그 결과를 안 읽는다. 어느 쪽이든 옛 잡은 클러스터에서 그
    사람의 몫을 쓴다. **기다리지 않는다** — 취소만 청한다(워커의 집기 줄을 붙들지 않는다).
    못 닿으면 다음에 다시 해 보지 않는다(장부에 「취소를 청함」 으로 남는다)."""
    if (simulation.spec or {}).get("solve_on") != "ste" or simulation.work_dir is None:
        return
    workdir = work_root() / simulation.work_dir
    if not ste.open_jobs(workdir):
        return
    requester = (
        db.get(User, simulation.requested_by_id) if simulation.requested_by_id else None
    )
    try:
        _close_ste_jobs(db, simulation, workdir, 0, requester, wait_seconds=0)
    except Exception:  # 되살리기는 막지 않는다
        logger.warning(
            "해석 작업 %s 의 STE 잡을 닫지 못했습니다", simulation.id, exc_info=True
        )


# --- 메시 수렴 ---------------------------------------------------------------------

#: 수준(작업) 수 상한 — 원래 작업 + 새 크기 넷. 그 너머는 정련보다 다른 원인을 볼 때다.
MAX_LEVELS = 5
#: 원래 대비 크기 비율의 범위 — `ConvergenceRequest` 의 비율 검사와 같다. 아래 한도는 열 배
#: 촘촘하게(요소 수로 천 배)다 — 그 너머는 정련이 아니라 다른 해석이고, 배율이 반올림에서
#: 0 이 된다.
MIN_RATIO = 0.1
MAX_RATIO = 2.0
#: 판정 문턱(상대). 주파수는 좁게, 크기는 조금 넓게 — 실측과 견주는 자릿수에 맞춘다.
FREQUENCY_TOLERANCE = 0.01
SIZE_TOLERANCE = 0.02


def _original_of(db: Session, user: User, simulation: Simulation) -> Simulation:
    """수렴 묶음의 **원래 작업** — 수준 작업을 가리켜도 원래 것으로 간다."""
    parent = (simulation.source_meta or {}).get("convergence_of")
    if simulation.source_kind == "mesh_check" and parent:
        return get_visible(db, user=user, simulation_id=uuid.UUID(str(parent)))
    return simulation


def _levels_of(db: Session, user: User, original: Simulation) -> list[Simulation]:
    """원래 작업과 그 수준 작업들. **원래 작업을 볼 수 있으면 수준도 본다** — 수렴 판정은 원래
    작업의 것이고, 수준을 거는 것은 그 주인뿐이다(`request_convergence`). 게시 뒤에 건 수준이
    아직 게시 전이어도 판정은 함께 보인다."""
    rows = list(
        db.scalars(
            select(Simulation).where(
                Simulation.deleted_at.is_(None),
                Simulation.source_kind == "mesh_check",
                Simulation.source_meta["convergence_of"].astext == str(original.id),
            )
        )
    )
    return [original, *rows]


def _size_of(simulation: Simulation) -> float | None:
    """그 작업이 쓴 전역 요소 크기(mm) — 모델링 요약이 정본, 없으면 스펙."""
    found = (simulation.summary or {}).get("element_size_mm")
    if isinstance(found, int | float):
        return float(found)
    asked = ((simulation.spec or {}).get("mesh") or {}).get("element_size_mm")
    return float(asked) if isinstance(asked, int | float) else None


def request_convergence(
    db: Session,
    *,
    user: User,
    simulation_id: uuid.UUID,
    solver: str | None,
    ratios: list[float] | None = None,
    sizes_mm: list[float] | None = None,
) -> ConvergenceOut:
    """끝난 작업을 **요소 크기만 바꿔** 다시 건다 — 수준마다 작업 하나.

    **비율이 기본이다**(`ratios` — 원래 대비 0.7 · 0.5). 전체 크기와 CAD 가 크기를 적은 파트
    · 면이 모두 그 비율로 줄어든다. 원래 작업의 전체 크기를 모르면(Ansys 를 크기 없이 —
    Mechanical 기본값으로 — 풀었다) 곱할 기준이 없어 거절한다: 짐작한 크기로 풀면 원래보다
    성기게 풀릴 수도 있다(박스는 육면체로 메시돼 사면체 기준 짐작이 두 배 어긋난다).

    작업 셋으로 두는 까닭: 상태 기계 · 단계 파일 · 재시도 · 취소 · 정리가 작업 단위로 이미
    되고, CalculiX 워커 여럿이 크기들을 **동시에** 푼다. 한 작업 안에서 크기를 돌리면 그 전부를
    새로 뚫어야 하고 한 워커가 직렬로 푼다.
    """
    original = _original_of(db, user, get_visible(db, user=user, simulation_id=simulation_id))
    _require_owner(user, original)
    if (original.spec or {}).get("recipe") == multibody.MULTIBODY:
        # 다물체는 강체라 메시가 없다(ADR 0017) — 크기를 바꿔 다시 걸 것이 없다.
        raise AppError(
            code("SIMULATIONS", 23),
            "다물체 동역학은 메시가 없어 메시 수렴을 점검하지 않습니다 — 시간 간격을 줄여 "
            "견주려면 CAD 의 「최대 시간 간격」 을 줄여 다시 내보내세요.",
            status=400,
        )
    if original.status != "done":
        raise AppError(
            code("SIMULATIONS", 22),
            "끝난 작업에서만 메시 수렴을 점검할 수 있습니다 — 기준이 될 결과가 있어야 합니다.",
            status=409,
            details={"status": original.status},
        )
    existing = _levels_of(db, user, original)
    base = _size_of(original)
    if ratios is not None:
        if base is None:
            raise AppError(
                code("SIMULATIONS", 23),
                "원래 작업의 전체 요소 크기를 모릅니다 — Ansys 기본 크기로 풀린 작업이라 "
                "비율을 곱할 기준이 없습니다. 전체 요소 크기를 정해 다시 실행한 뒤 "
                "점검하세요.",
                status=400,
            )
        sizes_mm = [base * one for one in ratios]
    asked = {round(float(one), 6) for one in sizes_mm or [] if one > 0}
    if not asked:
        raise AppError(code("SIMULATIONS", 23), "요소 크기는 0 보다 커야 합니다.", status=400)
    # 크기는 6자리로 반올림했다 — 원래 크기가 더 긴 소수면 비율 2 가 2.0000001 로 읽힌다.
    if base and any(one / base > MAX_RATIO + 1e-6 for one in asked):
        # **옛 방식(`sizes_mm`)도 비율과 같은 한도다** — 크기에서 나온 배율이 스펙 칸의 한도를
        # 넘으면 만들 때 속 칸(`mesh.local_scale`) 이름으로 거절돼 사람이 까닭을 못 읽었다
        # (2026-10-05 리뷰). 원래보다 두 배 넘게 성긴 수준은 수렴 판정에 보탬이 안 된다.
        raise AppError(
            code("SIMULATIONS", 23),
            f"원래 크기({base:g} mm)의 {MAX_RATIO:g}배보다 큰 크기는 점검하지 않습니다 — "
            "수렴은 촘촘하게 줄여 가며 봅니다.",
            status=400,
            details={"base_size_mm": base, "max_ratio": MAX_RATIO},
        )
    if base and any(one / base < MIN_RATIO - 1e-6 for one in asked):
        raise AppError(
            code("SIMULATIONS", 23),
            f"원래 크기({base:g} mm)의 {MIN_RATIO:g}배보다 작은 크기는 점검하지 않습니다 — "
            "요소 수가 천 배를 넘습니다.",
            status=400,
            details={"base_size_mm": base, "min_ratio": MIN_RATIO},
        )
    if solver and solver != solver_of(original) and base is not None:
        # **솔버를 바꾸면 원래 크기도 그 솔버로 다시 푼다** — 원래 작업은 다른 솔버라 판정에서
        # 빠지므로, 안 그러면 그 솔버의 수준이 하나 모자라 차수를 못 잰다.
        asked.add(round(base, 6))
    # **비례 정련 전에 만든 수준은 「푼 크기」 로 치지 않는다** — CAD 파트 · 면 크기를 그대로
    # 둔 수준이라, 같은 크기를 비례로 다시 풀 수 있어야 판정이 고르게 된다(새 수준이 옛 것을
    # 대신한다 — `convergence`). 줄일 CAD 크기가 없으면 둘은 같은 수준이다.
    uneven_matters = base is not None and bool(_cad_local_sizes(original))
    taken = {
        (round(size, 6), solver_of(one))
        for one in existing
        if (size := _size_of(one)) is not None
        and (not uneven_matters or _proportional(one, base))
    }
    wanted = sorted(
        (size for size in asked if (size, solver or solver_of(original)) not in taken),
        reverse=True,
    )
    if not wanted:
        raise AppError(
            code("SIMULATIONS", 23),
            "그 크기들은 이미 풀었습니다 — 다른 크기를 주세요.",
            status=400,
        )
    if len(existing) + len(wanted) > MAX_LEVELS:
        raise AppError(
            code("SIMULATIONS", 23),
            f"수준은 원래 작업을 포함해 {MAX_LEVELS}개까지입니다 — 지금 {len(existing)}개가 "
            "있습니다.",
            status=400,
        )
    source = (
        resolve_work_path(f"{original.work_dir}/{INPUT_NAME}") if original.work_dir else None
    )
    if source is None or not source.is_file():
        raise Forbidden(
            code("SIMULATIONS", 24),
            "원래 작업의 입력 형상 파일이 없습니다 — 다시 걸 수 없습니다.",
        )
    topology_path = resolve_work_path(f"{original.work_dir}/{TOPOLOGY_NAME}")
    topology = (
        topology_path.read_bytes()
        if topology_path is not None and topology_path.is_file()
        else None
    )
    # **쉘 파트가 있으면 중간면도 함께 옮긴다** — 빠뜨리면 만들 때 SIMULATIONS-0029 로 막힌다
    # (2026-10-05, 조건_강체지그_쉘브래킷: 형상 · 점 파일만 옮겨서 점검 자체가 안 걸렸다).
    mid_path = resolve_work_path(f"{original.work_dir}/{MIDSURFACE_NAME}")
    midsurface = mid_path.read_bytes() if mid_path is not None and mid_path.is_file() else None
    workspace = (
        db.get(Workspace, original.owner_workspace_id) if original.owner_workspace_id else None
    )
    for size in wanted:
        spec = dict(original.spec or {})
        # 칸이 없는 옛 작업이면 원래 솔버(Ansys)를 적어 둔다 — 안 그러면 새 기본값
        # (CalculiX)으로 만들어져 「원래 작업의 솔버로」 가 깨진다.
        spec.setdefault("solver", solver_of(original))
        spec["mesh"] = {**(spec.get("mesh") or {}), "element_size_mm": size}
        if base:
            # **비례 정련** — CAD 가 크기를 적은 파트 · 면도 전체 크기와 같은 비율로 줄인다.
            # 안 그러면 그 자리는 그대로라 정련이 고르지 않다. 원래 크기를 모르면(옛 방식
            # `sizes_mm` 에서만 온다) 비율을 못 정하므로 CAD 값 그대로 둔다.
            spec["mesh"]["local_scale"] = round(size / base, 6)
        if solver:
            spec["solver"] = solver
        with source.open("rb") as stream:
            create(
                db,
                user=user,
                spec_raw=spec,
                workspace_slug=workspace.slug if workspace else None,
                name=f"{original.name} · 메시 {size:g} mm",
                filename=INPUT_NAME,
                stream=stream,
                topology=topology,
                midsurface=midsurface,
                source_kind="mesh_check",
                source_ref=f"{original.id}",
                # 수준끼리 견주려면 원래 작업과 같은 설정으로 푼다.
                run_settings=original.run_settings or None,
                source_meta={
                    "convergence_of": str(original.id),
                    "element_size_mm": size,
                    # 원래 작업이 DOE 점이면 그 자리를 함께 적어 둔다 — 「어느 설계점의
                    # 점검인가」.
                    **{
                        key: original.source_meta[key]
                        for key in ("study_id", "study_name", "point", "params")
                        if key in (original.source_meta or {})
                    },
                },
            )
    return convergence(db, user=user, simulation_id=original.id)


def _convergence_metrics(
    recipe: str, found: list[core_values.Values | None]
) -> list[tuple[str, str, str, float, list[float | None], bool]]:
    """`(열쇠, 이름, 단위, 문턱, 수준별 값, 특이점일 수 있나)` — 레시피마다 견줄 값."""

    def take(pick: Any) -> list[float | None]:
        return [pick(one) if one is not None else None for one in found]

    def names(pick: Any) -> list[str]:
        seen: dict[str, None] = {}
        for one in found:
            if one is not None:
                for name in pick(one):
                    seen.setdefault(str(name), None)
        return list(seen)

    if recipe == "modal":
        return [
            (
                "first_elastic_hz",
                "1차 고유진동수",
                "Hz",
                FREQUENCY_TOLERANCE,
                take(lambda one: one.first_elastic_hz),
                False,
            )
        ]
    if recipe == "random":
        made = [
            (
                "max_mm",
                "최대 1σ 변위",
                "mm",
                SIZE_TOLERANCE,
                take(lambda one: one.max_displacement_mm),
                False,
            ),
            (
                "max_mpa",
                "최대 상당응력 1σ",
                "MPa",
                SIZE_TOLERANCE,
                take(lambda one: one.max_von_mises_mpa),
                True,
            ),
        ]
        for name in names(lambda one: one.probe_grms):
            made.append(
                (
                    f"probe-grms:{name}",
                    f"측정점 {name} 가속도 1σ",
                    "g",
                    SIZE_TOLERANCE,
                    take(lambda one, n=name: one.probe_grms.get(n)),
                    False,
                )
            )
        return made
    if recipe == "harmonic":
        made = [
            (
                "peak_hz",
                "봉우리 주파수",
                "Hz",
                FREQUENCY_TOLERANCE,
                take(lambda one: one.peak_hz),
                False,
            ),
            (
                "peak_mm",
                "봉우리 변위",
                "mm",
                SIZE_TOLERANCE,
                take(lambda one: one.peak_displacement_mm),
                False,
            ),
            (
                "max_mpa",
                "봉우리 상당응력",
                "MPa",
                SIZE_TOLERANCE,
                take(lambda one: one.max_von_mises_mpa),
                True,
            ),
        ]
        for name in names(lambda one: one.probes_mm):
            made.append(
                (
                    f"probe:{name}",
                    f"측정점 {name} 봉우리 진폭",
                    "mm",
                    SIZE_TOLERANCE,
                    take(lambda one, n=name: one.probes_mm.get(n)),
                    False,
                )
            )
        return made
    made = [
        (
            "max_mm",
            "최대 변형",
            "mm",
            SIZE_TOLERANCE,
            take(lambda one: one.max_displacement_mm),
            False,
        ),
        (
            "max_mpa",
            "최대 상당응력",
            "MPa",
            SIZE_TOLERANCE,
            take(lambda one: one.max_von_mises_mpa),
            True,
        ),
    ]
    plastic = take(lambda one: one.max_equivalent_plastic_strain)
    if any(value is not None for value in plastic):
        # 응력처럼 모서리 · 하중점에 몰리면 메시를 줄일수록 커진다(특이점일 수 있음).
        made.append(("max_peeq", "최대 등가 소성 변형률", "", SIZE_TOLERANCE, plastic, True))
    for region in names(lambda one: one.reactions_n):
        made.append(
            (
                f"reaction:{region}",
                f"반력 {region}",
                "N",
                SIZE_TOLERANCE,
                take(
                    lambda one, r=region: (
                        sum(value**2 for value in one.reactions_n[r]) ** 0.5
                        if r in one.reactions_n
                        else None
                    )
                ),
                False,
            )
        )
    for name in names(lambda one: one.probes_mm):
        made.append(
            (
                f"probe:{name}",
                f"측정점 {name} 변위",
                "mm",
                SIZE_TOLERANCE,
                take(lambda one, n=name: one.probes_mm.get(n)),
                False,
            )
        )
    return made


#: 최대 등가 소성 변형률이 모든 수준에서 이 아래면(0.01 %) 수렴으로 본다 — 항복 문턱 언저리.
PLASTIC_FLOOR = 1e-4
PLASTIC_FLOOR_NOTE = (
    "최대 등가 소성 변형률이 모든 수준에서 0.01 % 아래라(항복 문턱 언저리) 수렴으로 봅니다 — "
    "이만큼 작은 값끼리의 상대 변화는 셈하지 않습니다."
)


def _singular_note(key: str) -> str:
    """특이점일 수 있는 값(응력 · 소성 변형률)이 수렴하지 않을 때의 말."""
    subject = "최대 소성 변형률은" if key == "max_peeq" else "첨두응력은"
    return (
        f"{subject} 구속 모서리 · 날카로운 모서리의 특이점에 있으면 메시를 줄일수록 "
        "커집니다 — 이 값으로 판단하지 말고 측정점 · 변형을 봅니다."
    )


def _judged(
    key: str, pairs: list[tuple[int, float]], *, tolerance: float, singular: bool
) -> tuple[core_convergence.Verdict, str]:
    """값 하나의 판정과 알림. 최대 등가 소성 변형률이 모든 수준(둘 이상)에서 0.01 % 아래면
    수렴으로 본다 — 0 과 1e-6 의 상대 변화는 무한대라 「발산」 으로 읽힌다."""
    if (
        key == "max_peeq"
        and len(pairs) >= 2
        and max(value for _nodes, value in pairs) < PLASTIC_FLOOR
    ):
        return core_convergence.Verdict("converged"), PLASTIC_FLOOR_NOTE
    verdict = core_convergence.judge(pairs, tolerance=tolerance)
    if singular and verdict.status in ("diverging", "not_converged", "oscillating"):
        return verdict, _singular_note(key)
    return verdict, ""


def convergence(db: Session, *, user: User, simulation_id: uuid.UUID) -> ConvergenceOut:
    """수렴 묶음 — 수준(크기)마다 값과, 값마다 판정. 원래 작업이나 수준 작업 어느 쪽으로 물어도
    같은 답이다."""
    original = _original_of(db, user, get_visible(db, user=user, simulation_id=simulation_id))
    rows = _levels_of(db, user, original)
    notes: list[str] = []
    # **솔버가 섞이면 한 솔버의 수준끼리만 판정한다** — 두 솔버의 차이(몇 %)가 메시 차이로
    # 읽힌다. 수준이 많은 솔버를 고르고, 같으면 원래 작업의 솔버다.
    counts = Counter(solver_of(one) for one in rows)
    solver = max(counts, key=lambda name: (counts[name], name == solver_of(original)))
    if len(counts) > 1:
        notes.append(
            f"솔버가 섞여 있습니다 — {solver} 로 푼 수준끼리만 판정합니다"
            "(두 솔버의 값은 몇 % 갈립니다)."
        )
    rows = [one for one in rows if solver_of(one) == solver]
    base_size = _size_of(original)
    local = _cad_local_sizes(original)
    if local and base_size is not None:
        # 같은 크기를 비례로 다시 풀었으면 그 크기의 옛 수준(CAD 크기를 그대로 둔)은
        # 판정에서 뺀다.
        redone = {
            round(size, 6)
            for one in rows
            if one.source_kind == "mesh_check"
            and _proportional(one, base_size)
            and (size := _size_of(one)) is not None
        }
        rows = [
            one
            for one in rows
            if not (
                one.source_kind == "mesh_check"
                and not _proportional(one, base_size)
                and (size := _size_of(one)) is not None
                and round(size, 6) in redone
            )
        ]

    loaded = [result_of(one) for one in rows]
    found = [core_values.read(one) if one else None for one in loaded]
    levels = [
        ConvergenceLevelOut(
            simulation_id=one.id,
            element_size_mm=_size_of(one),
            nodes=(values.nodes if values is not None and values.nodes else None)
            or (one.summary or {}).get("nodes"),
            status=one.status,
            solver=solver_of(one),
            is_original=one is original,
            local_scale=float(((one.spec or {}).get("mesh") or {}).get("local_scale") or 1.0),
            ratio=(
                1.0
                if one is original
                else round(size / base_size, 6)
                if (size := _size_of(one)) is not None and base_size
                else None
            ),
        )
        for one, values in zip(rows, found, strict=True)
    ]
    order = sorted(range(len(levels)), key=lambda index: levels[index].nodes or 0)
    levels = [levels[index] for index in order]
    found = [found[index] for index in order]

    metrics: list[ConvergenceMetricOut] = []
    for key, label, unit, tolerance, values, singular in _convergence_metrics(
        original.recipe, found
    ):
        pairs = [
            (level.nodes, value)
            for level, value in zip(levels, values, strict=True)
            if level.nodes and value is not None
        ]
        verdict, note = _judged(key, pairs, tolerance=tolerance, singular=singular)
        metrics.append(
            ConvergenceMetricOut(
                key=key,
                label=label,
                unit=unit,
                values=values,
                status=verdict.status,
                tolerance_pct=round(tolerance * 100, 3),
                change_pct=round(verdict.change * 100, 4)
                if verdict.change is not None
                else None,
                order=round(verdict.order, 3) if verdict.order is not None else None,
                gci_pct=round(verdict.gci * 100, 4) if verdict.gci is not None else None,
                extrapolated=verdict.extrapolated,
                note=note,
            )
        )
    if solver == "calculix" and any((one.summary or {}).get("contact_pairs") for one in rows):
        notes.append(
            "CalculiX 의 비선형 접촉은 접촉 강성이 요소 크기를 따라갑니다 — 크기를 바꾸면 "
            "메시와 접촉 모델이 함께 바뀐 결과입니다."
        )
    checks = [one for one in rows if one.source_kind == "mesh_check"]
    if local and checks:
        even = all(_proportional(one, base_size) for one in checks)
        if even:
            notes.append(
                f"CAD 가 요소 크기를 적은 자리({' · '.join(one.name for one in local)})도 "
                "전체 크기와 같은 비율로 "
                "줄였습니다(비례 정련)."
            )
        else:
            # 비례 정련 전에 만든 수준이 섞였다 — 그 수준은 CAD 크기를 그대로 두었다.
            notes.append(
                f"CAD 가 요소 크기를 적은 자리({' · '.join(one.name for one in local)})를 "
                "그대로 둔 수준이 "
                "있습니다(비례 정련 전에 만든 수준) — 정련이 고르지 않습니다. 새로 점검하는 "
                "크기부터는 같은 비율로 줄입니다."
            )
    return ConvergenceOut(
        original_id=original.id,
        recipe=original.recipe,
        base_size_mm=_size_of(original),
        levels=levels,
        metrics=metrics,
        notes=notes,
        local_sizes=local,
    )


def _proportional(simulation: Simulation, base: float | None) -> bool:
    """그 수준의 CAD 파트 · 면 배율이 정말 「이 수준의 크기 / 원래 크기」 인가 — 비례 정련으로
    푼 수준인가. 칸이 없으면 1 이다(기본값은 저장하지 않는다 — `_stored_spec`). 비례 정련 전에
    만든 수준은 칸이 없어 원래 크기가 아니면 어긋난다."""
    scale = ((simulation.spec or {}).get("mesh") or {}).get("local_scale", 1.0)
    size = _size_of(simulation)
    return (
        base is not None
        and size is not None
        and isinstance(scale, int | float)
        and abs(float(scale) - size / base) < 1e-5
    )


def _cad_local_sizes(original: Simulation) -> list[ConvergenceLocalSizeOut]:
    """원래 작업에서 CAD 가 크기를 적은 파트 · 면. **CAD 조건을 끄고 푼 작업에는 없다** —
    빌더가 점 파일을 아예 안 읽는다(`conditions_from="spec"`). 보이면 쓰지도 않은 크기를
    줄였다고 읽힌다."""
    if (original.spec or {}).get("conditions_from", "cad") != "cad":
        return []
    return _local_sizes(_topology_payload(original))


def _local_sizes(payload: dict[str, Any]) -> list[ConvergenceLocalSizeOut]:
    """CAD 가 요소 크기를 적은 자리 — 파트(파트별 설정)와 면(국부 메시). 「전체」 는 아니다.

    크기는 mm 로 바꿔 준다 — CAD 는 선언한 계의 길이로 적는다(SI 폴더면 m).
    """
    if not payload:
        return []
    declared = condition_model.read(payload)
    try:
        mm = units.declared_in(payload).length_mm
    except ValueError:
        mm = 1.0
    found: dict[str, ConvergenceLocalSizeOut] = {}
    for one in declared.body_settings:
        if one.element_size is not None and not one.suppressed:
            found[one.name] = ConvergenceLocalSizeOut(
                name=one.name, kind="part", size_mm=round(one.element_size * mm, 6)
            )
    for hint in declared.mesh_hints:
        if hint.element_size is not None and not hint.whole and hint.region not in found:
            found[hint.region] = ConvergenceLocalSizeOut(
                name=hint.region, kind="face", size_mm=round(hint.element_size * mm, 6)
            )
    return sorted(found.values(), key=lambda one: (one.kind != "part", one.name))


def _topology_payload(simulation: Simulation) -> dict[str, Any]:
    path = (
        resolve_work_path(f"{simulation.work_dir}/{TOPOLOGY_NAME}")
        if simulation.work_dir
        else None
    )
    if path is None or not path.is_file():
        return {}
    try:
        loaded = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return loaded if isinstance(loaded, dict) else {}


# --- 실측 -------------------------------------------------------------------------

#: 실측 파일 상한 — FRF 수천 점 x 측정점 몇 개면 수백 KB 다.
MAX_MEASUREMENT_BYTES = 5 * 1024 * 1024


def _youngs_of(simulation: Simulation) -> float | None:
    """그 작업이 **실제로 쓴** 영률(GPa) — 모델링 요약(CAD 물성)이 먼저, 없으면 스펙.

    바디마다 재료가 다르면 하나로 줄일 수 없다 — 그때는 영률을 제안하지 않는다."""
    summary = simulation.summary or {}
    if isinstance(summary.get("youngs_modulus_gpa"), int | float):
        return float(summary["youngs_modulus_gpa"])
    if summary.get("material_bodies"):
        return None
    material = (simulation.spec or {}).get("material") or {}
    value = material.get("youngs_modulus_gpa")
    return float(value) if isinstance(value, int | float) else None


def _force_driven(simulation: Simulation) -> bool:
    """힘으로 건 모델인가 — **변위로 당긴 구속이 있으면 아니다**(그때 변위는 1/E 를 안
    따른다)."""
    given = condition_model.read(_topology_payload(simulation), recipe=simulation.recipe)
    return not any(rule.kind == "displacement" for rule in given.constraints)


def _compare(simulation: Simulation, rows: list[dict[str, Any]]) -> ComparisonOut | None:
    loaded = result_of(simulation)
    if not loaded:
        return None
    return ComparisonOut.model_validate(
        core_measured.compare(
            loaded,
            rows,
            youngs_gpa=_youngs_of(simulation),
            force_driven=_force_driven(simulation),
        )
    )


def _measurement_out(
    db: Session, row: SimulationMeasurement, comparison: ComparisonOut | None = None
) -> MeasurementOut:
    author = db.get(User, row.created_by_id) if row.created_by_id else None
    return MeasurementOut(
        id=row.id,
        label=row.label,
        original_name=row.original_name,
        simulation_id=row.simulation_id,
        study_id=row.study_id,
        kinds=list(dict.fromkeys(str(one["kind"]) for one in row.rows)),
        probes=list(dict.fromkeys(str(one["probe"]) for one in row.rows if one.get("probe"))),
        rows=len(row.rows),
        created_at=row.created_at,
        created_by_id=row.created_by_id,
        created_by_name=author.display_name if author else None,
        comparison=comparison,
    )


def _read_measurement(name: str, raw: bytes) -> list[dict[str, Any]]:
    if not raw.strip():
        raise AppError(code("SIMULATIONS", 25), "실측 파일이 비었습니다.", status=400)
    if len(raw) > MAX_MEASUREMENT_BYTES:
        raise AppError(
            code("SIMULATIONS", 25),
            f"실측 파일이 너무 큽니다 (최대 {MAX_MEASUREMENT_BYTES // 1024 // 1024}MB).",
            status=413,
        )
    try:
        table = parse_rows(name, raw)
    except (TabularError, UnicodeDecodeError) as failure:
        raise AppError(
            code("SIMULATIONS", 25), f"실측 표를 읽지 못했습니다: {failure}", status=400
        ) from failure
    rows, errors = core_measured.parse(table)
    if errors:
        # **줄 번호와 함께 전부** 돌려준다 — 하나 고치고 또 올려 다음 것을 알게 하지 않는다.
        raise AppError(
            code("SIMULATIONS", 25),
            f"실측 표에 고칠 곳이 {len(errors)}개 있습니다: {errors[0]}",
            status=400,
            details={"errors": errors[:50]},
        )
    return rows


def _save_measurement(
    db: Session,
    *,
    user: User,
    workspace_id: uuid.UUID | None,
    rows: list[dict[str, Any]],
    label: str | None,
    original_name: str,
    simulation_id: uuid.UUID | None = None,
    study_id: str | None = None,
) -> SimulationMeasurement:
    """실측 한 벌을 남긴다. **누가 올릴 수 있나는 부른 쪽이 본다** — 그 작업 · 스터디의
    주인이나 시스템 관리자(`_require_owner`)."""
    row = SimulationMeasurement(
        simulation_id=simulation_id,
        study_id=study_id,
        owner_workspace_id=workspace_id,
        label=clean(label or original_name)[:120] or "실측",
        original_name=clean(original_name)[:255],
        rows=rows,
        created_by_id=user.id,
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


def add_measurement(
    db: Session,
    *,
    user: User,
    simulation_id: uuid.UUID,
    name: str,
    raw: bytes,
    label: str | None,
) -> MeasurementOut:
    """작업 하나에 실측을 붙인다 — 올린 즉시 그 결과와 견준 것을 돌려준다."""
    simulation = get_visible(db, user=user, simulation_id=simulation_id)
    _require_owner(user, simulation)
    rows = _read_measurement(name, raw)
    row = _save_measurement(
        db,
        user=user,
        workspace_id=simulation.owner_workspace_id,
        rows=rows,
        label=label,
        original_name=name,
        simulation_id=simulation.id,
    )
    return _measurement_out(db, row, _compare(simulation, rows))


def _study_key(simulation: Simulation) -> str | None:
    meta = simulation.source_meta or {}
    if simulation.source_kind != "doe_point":
        return None
    key = meta.get("study_id") or meta.get("study_name")
    return str(key) if key else None


def measurements_of(
    db: Session, *, user: User, simulation_id: uuid.UUID
) -> list[MeasurementOut]:
    """그 작업에 붙은 실측과 **그 작업의 스터디에 붙은 실측** — 둘 다 이 결과와 견준다."""
    simulation = get_visible(db, user=user, simulation_id=simulation_id)
    key = _study_key(simulation)
    scope = [SimulationMeasurement.simulation_id == simulation.id]
    if key is not None:
        scope.append(SimulationMeasurement.study_id == key)
    rows = db.scalars(
        select(SimulationMeasurement)
        .where(SimulationMeasurement.deleted_at.is_(None), or_(*scope))
        .order_by(SimulationMeasurement.created_at.desc())
        .limit(50)
    )
    return [_measurement_out(db, row, _compare(simulation, row.rows)) for row in rows]


def _study_measurement_out(
    db: Session, row: SimulationMeasurement, points: list[Simulation]
) -> StudyMeasurementOut:
    """설계점마다 견주고 **가장 가까운 점**을 고른다 — 물성 · 감쇠를 훑은 DOE 면 그 값이
    실측과의 차이를 설명한다."""
    scored: list[StudyMatchOut] = []
    for point in points:
        comparison = _compare(point, row.rows) if point.status == "done" else None
        scored.append(
            StudyMatchOut(
                simulation_id=point.id,
                number=int(point.source_meta.get("point") or 0),
                params=dict(point.source_meta.get("params") or {}),
                status=point.status,
                score_pct=comparison.score_pct if comparison is not None else None,
            )
        )
    ranked = [one for one in scored if one.score_pct is not None]
    best = min(ranked, key=lambda one: one.score_pct or 0.0) if ranked else None
    if best is None:
        explanation = (
            "견줄 수 있는 설계점이 없습니다 — 끝난 점이 없거나 종류가 레시피와 다릅니다."
        )
    else:
        values = " · ".join(f"{name} {value}" for name, value in best.params.items())
        explanation = (
            f"실측에 가장 가까운 설계점은 p{best.number:04d}({values}) — 평균 차이 "
            f"{best.score_pct:.2f}% 입니다."
        )
    base = _measurement_out(db, row)
    return StudyMeasurementOut(
        **base.model_dump(),
        points=scored,
        best_point=best.number if best is not None else None,
        explanation=explanation,
    )


def add_study_measurement(
    db: Session, *, user: User, study_id: str, name: str, raw: bytes, label: str | None
) -> StudyMeasurementOut:
    """스터디에 실측을 붙인다 — 설계점마다 견준 점수를 돌려준다."""
    points = _study_points(db, user, study_id)
    if not points:
        raise NotFound(code("SIMULATIONS", 16), "그 DOE 를 찾을 수 없습니다.")
    _require_study_owner(user, points)
    rows = _read_measurement(name, raw)
    row = _save_measurement(
        db,
        user=user,
        workspace_id=points[0].owner_workspace_id,
        rows=rows,
        label=label,
        original_name=name,
        study_id=study_id,
    )
    return _study_measurement_out(db, row, points)


def study_measurements(db: Session, *, user: User, study_id: str) -> list[StudyMeasurementOut]:
    points = _study_points(db, user, study_id)
    if not points:
        raise NotFound(code("SIMULATIONS", 16), "그 DOE 를 찾을 수 없습니다.")
    rows = db.scalars(
        select(SimulationMeasurement)
        .where(
            SimulationMeasurement.deleted_at.is_(None),
            SimulationMeasurement.study_id == study_id,
        )
        .order_by(SimulationMeasurement.created_at.desc())
        .limit(20)
    )
    return [_study_measurement_out(db, row, points) for row in rows]


def remove_measurement(db: Session, *, user: User, measurement_id: uuid.UUID) -> None:
    """실측을 내린다 — **지우지 않고 `deleted_at` 만 채운다.** 올린 사람이나 시스템 관리자."""
    row = db.get(SimulationMeasurement, measurement_id)
    if row is None or row.deleted_at is not None:
        raise NotFound(code("SIMULATIONS", 27), "그 실측을 찾을 수 없습니다.")
    if row.created_by_id != user.id and not user.is_system_admin:
        raise Forbidden(
            code("SIMULATIONS", 27), "올린 사람이나 시스템 관리자만 실측을 내릴 수 있습니다."
        )
    row.deleted_at = _now()
    db.commit()


# --- 워커 신호 -----------------------------------------------------------------------


def beat(
    db: Session,
    worker_id: str,
    *,
    state: str,
    current_simulation_id: uuid.UUID | None = None,
    hostname: str = "",
    pid: int = 0,
    version: str = "",
    executor: str = "",
    solvers: list[str] | None = None,
    tools: dict[str, Any] | None = None,
    places: list[str] | None = None,
) -> None:
    """워커가 살아 있다고 적는다 — 없으면 줄을 만든다. 기동 때 정한 것(실행기 · 솔버 · 풀 곳 ·
    도구)은 처음 한 번 적고, 뒤의 신호는 상태 · 지금 작업 · 시각만 바꾼다. 풀 곳은 칸을 따로
    두지 않고 `tools` 에 싣는다(`PLACES_KEY` — 비면 둘 다, ADR 0020)."""
    row = db.get(SimulationWorker, worker_id)
    if row is None:
        # **새 워커가 뜰 때 오래된 줄을 치운다.** 워커 id 가 호스트:PID 라 뜰 때마다 줄이 새로
        # 생기는데 지우는 곳이 없어 4일에 119줄이 쌓였다(CompCore 가 알려 줬다, 2026-10-07).
        db.execute(
            delete(SimulationWorker).where(
                SimulationWorker.last_seen_at < _now() - FORGET_AFTER
            )
        )
        row = SimulationWorker(
            id=worker_id,
            hostname=hostname,
            pid=pid,
            version=version,
            executor=executor,
            solvers=list(solvers or []),
            tools={**dict(tools or {}), PLACES_KEY: list(places or [])},
        )
        db.add(row)
    row.state = state
    row.current_simulation_id = current_simulation_id
    row.last_seen_at = _now()
    db.commit()


def _alive(row: SimulationWorker, now: datetime) -> bool:
    return row.state != "stopped" and now - row.last_seen_at <= WORKER_LOST_AFTER


def _takes(row: SimulationWorker, solver: str) -> bool:
    """이 워커가 그 솔버를 집나 — **비어 있으면 전부.**"""
    return not row.solvers or solver in row.solvers


def places_of(row: SimulationWorker) -> list[str]:
    """그 워커가 집는 풀 곳(`SIMULATION_PLACES` — 워커가 적은 값) — **비면 둘 다.** 풀 곳을
    모르던 옛 워커의 줄에는 자리가 없다(둘 다 — 그때는 그렇게 집었다)."""
    found = (row.tools or {}).get(PLACES_KEY)
    return [str(one) for one in found] if isinstance(found, list) else []


def _takes_place(row: SimulationWorker, place: str) -> bool:
    """이 워커가 그 풀 곳의 작업을 집나 — **비어 있으면 둘 다**(`claim_next` 의 `places` 와
    같다)."""
    places = places_of(row)
    return not places or place in places


def _by_place(living: list[SimulationWorker], solver: str) -> dict[str, int]:
    """풀 곳마다 그 솔버를 집는 살아 있는 워커 수 — 둘 다 집는 워커는 양쪽에 센다. 솔버별
    줄(`workers_alive`)과 같은 워커 줄을 한 번 더 셀 뿐이라 질의가 늘지 않는다."""
    able = [row for row in living if _takes(row, solver)]
    return {place: sum(1 for row in able if _takes_place(row, place)) for place in PLACES}


def _place_stranded(living: list[SimulationWorker], solver: str, place: str) -> bool:
    """그 솔버를 집는 살아 있는 워커는 있는데 **그 풀 곳은 아무도 안 집나**(ADR 0020) — 작업
    상세의 대기 까닭(`_hold_of`)과 서버 화면(`workers_overview` 의 `place_gaps`)이 이 한 판정을
    쓴다. 그 솔버를 집는 워커가 아예 없으면 거짓이다 — 그때는 솔버의 「집을 워커가 없다」
    (`workers_alive == 0`)가 먼저고, 같은 일을 두 번 말하지 않는다."""
    able = [row for row in living if _takes(row, solver)]
    return bool(able) and not any(_takes_place(row, place) for row in able)


def _queue_counts(db: Session) -> dict[tuple[str, str], int]:
    """(솔버, 상태) → 건수. 솔버 칸이 없는 옛 작업은 Ansys 다(`claim_next` 와 같다)."""
    solver = func.coalesce(Simulation.spec["solver"].astext, "ansys")
    rows = db.execute(
        select(solver, Simulation.status, func.count())
        .where(
            Simulation.deleted_at.is_(None),
            Simulation.status.in_(("queued", *RUNNING_STATUSES)),
        )
        .group_by(solver, Simulation.status)
    ).all()
    counts: dict[tuple[str, str], int] = {}
    for name, status, many in rows:
        group = "queued" if status == "queued" else "running"
        counts[(str(name), group)] = counts.get((str(name), group), 0) + int(many)
    return counts


def _oldest_queued(db: Session) -> dict[str, datetime]:
    solver = func.coalesce(Simulation.spec["solver"].astext, "ansys")
    return {
        str(name): oldest
        for name, oldest in db.execute(
            select(solver, func.min(Simulation.created_at))
            .where(Simulation.deleted_at.is_(None), Simulation.status == "queued")
            .group_by(solver)
        ).all()
    }


def _queued_by_place(db: Session) -> dict[tuple[str, str], int]:
    """(솔버, 풀 곳) → 대기 건수 — `claim_next` 와 같이 칸이 없으면 Ansys · 이 서버다."""
    solver = func.coalesce(Simulation.spec["solver"].astext, "ansys")
    place = func.coalesce(Simulation.spec["solve_on"].astext, "local")
    return {
        (str(name), str(where)): int(many)
        for name, where, many in db.execute(
            select(solver, place, func.count())
            .where(Simulation.deleted_at.is_(None), Simulation.status == "queued")
            .group_by(solver, place)
        ).all()
    }


def workers_overview(db: Session) -> WorkersOut:
    """서버 화면의 「워커 · 솔버」 — 워커마다 상태 · 집는 솔버 · 집는 풀 곳 · 깔린 도구 · 하는
    일, 솔버마다 줄(대기 · 도는 것 · 집을 워커), **풀 곳이 맞는 워커가 없어 기다리는 작업**(ADR
    0020), 그리고 **지금 Ansys 라이선스를 쥐었을 작업**."""
    now = _now()
    rows = list(
        db.scalars(
            select(SimulationWorker)
            .where(
                (SimulationWorker.last_seen_at > now - SHOWN_FOR)
                | (SimulationWorker.state != "stopped")
            )
            .order_by(SimulationWorker.started_at.desc())
        )
    )
    workers: list[SimulationWorkerOut] = []
    for row in rows:
        silent = (now - row.last_seen_at).total_seconds()
        # **끊긴 것은 서버가 판정한다** — 죽은 워커는 「죽었다」 고 적을 수 없다.
        state = cast(
            WorkerState,
            "lost"
            if row.state != "stopped" and silent > WORKER_LOST_AFTER.total_seconds()
            else row.state,
        )
        job = (
            db.get(Simulation, row.current_simulation_id)
            if row.current_simulation_id and state in ("busy", "stopping")
            else None
        )
        workers.append(
            SimulationWorkerOut(
                id=row.id,
                hostname=row.hostname,
                pid=row.pid,
                version=row.version,
                executor=row.executor,
                solvers=list(row.solvers or []),
                places=places_of(row),
                tools={
                    key: value for key, value in (row.tools or {}).items() if key != PLACES_KEY
                },
                state=state,
                started_at=row.started_at,
                last_seen_at=row.last_seen_at,
                silent_seconds=round(silent, 1),
                job=(
                    WorkerJobOut(
                        id=job.id,
                        name=job.name,
                        status=job.status,
                        recipe=job.recipe,
                        solver=solver_of(job),
                        started_at=job.started_at,
                        cancelling=job.cancel_requested_at is not None,
                    )
                    if job is not None
                    else None
                ),
            )
        )

    counts = _queue_counts(db)
    oldest = _oldest_queued(db)
    living = [row for row in rows if _alive(row, now)]
    names = list(dict.fromkeys([*SOLVERS, *(name for name, _ in counts)]))
    queues = [
        SolverQueueOut(
            solver=name,
            queued=counts.get((name, "queued"), 0),
            running=counts.get((name, "running"), 0),
            oldest_queued_seconds=(
                round((now - oldest[name]).total_seconds(), 1) if name in oldest else None
            ),
            workers_alive=sum(1 for row in living if _takes(row, name)),
            workers_by_place=_by_place(living, name),
        )
        for name in names
    ]
    gaps = [
        PlaceGapOut(solver=solver, place=cast(SolveOn, place), queued=many)
        for (solver, place), many in sorted(_queued_by_place(db).items())
        if place in PLACES and _place_stranded(living, solver, place)
    ]
    holders = [
        LicenseHolderOut(
            simulation_id=one.id,
            name=one.name,
            status=one.status,
            worker_id=one.worker_id,
            started_at=one.started_at,
        )
        for one in db.scalars(
            select(Simulation)
            .where(
                Simulation.deleted_at.is_(None),
                Simulation.status.in_(LICENSED_STATUSES),
                func.coalesce(Simulation.spec["solver"].astext, "ansys") == "ansys",
            )
            .order_by(Simulation.started_at)
        )
    ]
    return WorkersOut(
        workers=workers,
        queues=queues,
        place_gaps=gaps,
        license_holders=holders,
        alive=len(living),
    )


def solver_availability(db: Session) -> list[SolverAvailabilityOut]:
    """솔버마다 **집을 워커가 살아 있나** — 작업을 거는 화면이 경고에 쓴다. 풀 곳마다의 수
    (`workers_by_place`)도 함께 — 솔버를 집는 워커는 있어도 고른 풀 곳(이 서버 · STE)을 집는
    워커가 없으면 작업은 대기에 남는다(ADR 0020). 거는 화면이 그것도 미리 말한다.

    신호를 적는 워커가 하나도 없으면(옛 워커 · 인라인 설치) 알 수 없다 — 그때는 화면이
    경고하지 않게 `workers_alive` 와 풀 곳마다의 수를 -1 로 둔다. 「모른다」 를 「없다」 로
    말하면 멀쩡한 설치에서 사람을 놀라게 한다.
    """
    now = _now()
    rows = list(db.scalars(select(SimulationWorker)))
    counts = _queue_counts(db)
    known = bool(rows) and not get_settings().jobs_inline
    living = [row for row in rows if _alive(row, now)]
    return [
        SolverAvailabilityOut(
            solver=name,
            workers_alive=sum(1 for row in living if _takes(row, name)) if known else -1,
            queued=counts.get((name, "queued"), 0),
            workers_by_place=(_by_place(living, name) if known else dict.fromkeys(PLACES, -1)),
        )
        for name in SOLVERS
    ]


def capabilities(db: Session, solver: str | None = None) -> list[CapabilitiesOut]:
    """**능력표** — 솔버마다 CompCore 조건에서 무엇을 받나(CompCore 해석-확장-설계 5장).
    `solver` 를 주면 그 한 장만 — **꼴은 늘 배열**이다(모르는 솔버면 빈 배열, CompCore 와
    정함: 질의에 따라 응답의 꼴이 바뀌지 않게). 표는 받는 코드에서 만든다
    (`app/core/capabilities.py`)."""
    settings = get_settings()
    return [
        CapabilitiesOut(
            receiver=settings.app_slug,
            solver=one,
            version=_solver_version(db, one, settings),
            receiver_version=app_version.current(),
            contract=list(contract.VERSIONS),
            analyses={
                recipe: AnalysisCapabilitiesOut.model_validate(table)
                for recipe, table in core_capabilities.analyses(one).items()
            },
        )
        for one in core_capabilities.SOLVERS
        if solver is None or one == solver
    ]


#: 워커가 기동 때 잰 솔버 판의 자리(`toolcheck.tools` 의 열쇠).
_MEASURED_VERSION = {"calculix": "ccx_version", "exudyn": "exudyn"}


def _solver_version(db: Session, solver: str, settings: Settings) -> str | None:
    """솔버 판 — Ansys 는 설정의 판(252 → 「2025 R2」). CalculiX · Exudyn 은 **실제로 푸는
    판** — 살아 있는 그 솔버의 워커가 기동 때 잰 것(`toolcheck.ccx_version` ·
    `toolcheck.exudyn_version`)이 하나로 모이면 그 판, 갈리거나 모르면 비운다(이 서버 · STE
    처럼 워커가 여럿일 수 있다). 요청마다 솔버를 부르지 않는다."""
    if solver == "ansys":
        return f"20{settings.ansys_version // 10} R{settings.ansys_version % 10}"
    key = _MEASURED_VERSION.get(solver)
    if key is None:
        return None
    now = _now()
    found = {
        str((row.tools or {}).get(key) or "")
        for row in db.scalars(select(SimulationWorker))
        if _alive(row, now) and _takes(row, solver)
    }
    return found.pop() if len(found) == 1 and "" not in found else None


# --- 돌리기 ----------------------------------------------------------------------


@lru_cache
def default_executor() -> executors.Executor:
    """이 설치가 쓰는 실행기. **워커가 기동할 때 한 번 고른다**(`app/worker.py`)."""
    settings = get_settings()
    return executors.resolve(
        settings.simulation_executor,
        fake_stage_seconds=settings.fake_stage_seconds,
        python=settings.windows_python,
        ansys_version=settings.ansys_version,
        ansys_root=settings.ansys_root,
        solver_processes=settings.solver_processes,
        wrapper=tuple(settings.mechanical_env.split()),
        visual_modes=settings.visual_modes,
        # **형상 캐시는 작업 폴더들과 나란히 둔다** — 설계점마다 폴더가 다르므로 같은 형상을
        # 나눠 쓰려면 한 자리여야 한다. 지우면 다음 작업이 다시 만든다(덤이다).
        shape_cache=work_root() / ".shape-cache",
        extra_env=machine_env(settings),
        ste_env=ste_env(settings),
    )


def machine_env(settings: Settings) -> tuple[tuple[str, str], ...]:
    """**기계마다 다른 자리**(`GMSH_BIN` · `CCX_BIN` · `OPENSOLVER_LD_PATH`)를 코어가 읽는
    이름으로 — 실행기가 자식 환경에, 워커가 도구 점검에 쓴다. 워커마다 이미지 · 경로가 달라
    서버 설정(모든 워커가 같이 본다)이 아니라 그 워커의 환경 · `.env` 에서 온다. 해석을
    조정하는 값은 `stage_env` 다."""
    pairs = {
        tools.GMSH_ENV: settings.gmsh_bin,
        tools.CCX_ENV: settings.ccx_bin,
        tools.LD_ENV: settings.opensolver_ld_path,
    }
    return tuple((key, value.strip()) for key, value in pairs.items() if value.strip())


def ste_env(settings: Settings) -> tuple[tuple[str, str], ...]:
    """STE 의 **`.env` 쪽**(위임 비밀 · client · 토큰 폴더 · CA 파일) — 서버 화면에 두지 않는
    것(비밀이거나 기계의 사실). 실행기가 STE 로 푸는 솔브 단계의 자식에만 싣는다. 주소 · 앱 ·
    폴링은 서버 설정이다(`stage_env`). **비밀이 비면 아무것도 안 싣는다** — 그때 STE 로 건
    작업은 자식이 `ste_auth` 로 끝낸다."""
    if not settings.ste_sso_secret.strip():
        return ()
    pairs = {
        ste.SECRET_ENV: settings.ste_sso_secret.strip(),
        ste.CLIENT_ENV: settings.ste_sso_client.strip(),
        ste.TOKEN_DIR_ENV: settings.ste_token_dir.strip(),
        ste.CA_BUNDLE_ENV: settings.ste_ca_bundle.strip(),
    }
    return tuple((key, value) for key, value in pairs.items() if value)


def ste_ready(db: Session) -> bool:
    """STE 를 고를 수 있나 — 주소(서버 설정 · 환경)와 비밀(환경)이 다 있을 때."""
    return bool(
        runtime.effective(db)["ste_base_url"].value and get_settings().ste_sso_secret.strip()
    )


def ste_config(db: Session) -> ste.SteConfig | None:
    """API 쪽에서 STE 를 부를 설정 — 서버 설정(주소 · 앱 · 폴링 · 잡 메모리 가정) +
    `.env`(비밀 · client · 토큰 폴더 · CA 파일). 자식은 같은 값을 환경으로 받는다
    (`stage_env` · `ste_env`). 주소나 비밀이 비면 `None`."""
    settings = get_settings()
    now = runtime.effective(db)
    base = now["ste_base_url"].value.strip().rstrip("/")
    secret = settings.ste_sso_secret.strip()
    if not base or not secret:
        return None
    client = settings.ste_sso_client.strip()
    given = settings.ste_token_dir.strip()
    return ste.SteConfig(
        base_url=base,
        secret=secret,
        client=client,
        app=now["ste_calculix_app"].value,
        poll_seconds=float(now["ste_poll_seconds"].value),
        poll_grace_seconds=float(now["ste_poll_grace_seconds"].value),
        mem_gb_max=int(now["ste_mem_gb_max"].value),
        token_dir=Path(given) if given else ste.default_token_dir(client),
        ca_bundle=settings.ste_ca_bundle.strip(),
    )


#: STE 를 못 쓰는 까닭의 코드 — 설정이 없다(박스의 일) · 그 사람에게 사용 허용이 없다(시스템
#: 관리자의 일, 2026-12-20 사용자 결정). 자동 파이프라인의 확인이 둘을 가른다.
STE_UNCONFIGURED = code("SIMULATIONS", 41)
STE_FORBIDDEN = code("SIMULATIONS", 48)
STE_NOT_ALLOWED = (
    "시스템 관리자가 STE 사용을 허용한 사람만 STE 에서 풀 수 있습니다 — 관리 › 계정에서 "
    "정합니다."
)


def ste_allowed(user: User | None) -> bool:
    """그 사람이 STE 로 풀어도 되나 — 시스템 관리자가 켰고(`users.ste_allowed`) 계정이 살아
    있을 때(2026-12-20 사용자 결정). **시스템 관리자라고 저절로 되지 않는다.**"""
    return user is not None and user.ste_allowed and user.can_sign_in


def ste_refusal(db: Session, user: User | None) -> AppError | None:
    """**STE 로 풀 수 없는 까닭**(설정 · 사용 허용) — 풀 수 있으면 `None`. STE 를 부르지
    않는다(토큰도 받지 않는다) — 자동 파이프라인의 확인(읽기만)도 이것을 쓴다."""
    if not ste_ready(db):
        # 걸어 두면 솔브 단계에서 `ste_auth` 로 끝난다 — 만들 때 말한다.
        return AppError(
            STE_UNCONFIGURED,
            "이 서버에 STE 가 설정돼 있지 않아 STE 에서 풀 수 없습니다 — 풀 곳을 "
            "「이 서버」 로 고르세요(관리자: 서버 화면의 STE 주소 · .env 의 STE_SSO_SECRET).",
            status=400,
        )
    if not ste_allowed(user):
        who = f" 허용되지 않은 계정: {user.display_name or user.email}." if user else ""
        return Forbidden(STE_FORBIDDEN, STE_NOT_ALLOWED + who)
    return None


def require_ste(db: Session, user: User | None) -> None:
    """**STE 로 풀어도 되나 — 모든 길이 지나는 한 곳.** 작업 만들기(`create` — 화면 · MCP · DOE
    가져오기 · 메시 수렴 · 모드 바꿔 다시 · 자동 파이프라인)와 다시 걸기(`retry` · 풀 곳
    바꾸기 · 스터디 다시 돌리기)가 부른다. 자동 파이프라인의 `auto_check` 는 같은 판정
    (`ste_refusal`)을 읽기만 한다. 차례: ① 설정(SIMULATIONS-0041) ② 사용 허용
    (SIMULATIONS-0048, 2026-12-20 사용자 결정) ③ ccx 지문(SIMULATIONS-0044). 워커는 솔브
    직전에 ②를 다시 본다(`execute` — 대기 중에 해제될 수 있다).

    **허용을 지문보다 먼저 본다** — 지문은 그 사람 명의로 STE 앱 정보를 묻는다(토큰을 받는다).
    허용이 없는 사람 명의로는 토큰을 받지 않는다. `user` 는 **작업을 건 사람**이다 — STE 잡은
    그 사람 명의로 나간다(남의 작업을 다시 거는 시스템 관리자가 아니라)."""
    refused = ste_refusal(db, user)
    if refused is not None:
        raise refused
    if user is not None:
        _refuse_ste_build(db, user)


def _requester(db: Session, simulation: Simulation) -> User | None:
    return db.get(User, simulation.requested_by_id) if simulation.requested_by_id else None


SOLVE_PLACE_LABELS = {"local": "이 서버", "ste": "STE 클러스터"}
#: 고를 수 있나를 다시 묻는 간격(초) — 창을 열 때마다 STE 를 부르지 않는다.
PROBE_SECONDS = 30.0
_probes: dict[tuple[str, str, str], tuple[float, ste.Probe]] = {}


def solve_places(db: Session, *, user: User) -> list[SolvePlaceOut]:
    """**풀 곳마다 지금 이 사람이 고를 수 있나**(요청서 E-2). STE 는 닿나(`/api/health`) · 그
    사람 명의의 토큰이 사나(`/api/auth/me`) · CalculiX 앱이 있고 쓸 수 있나(`/api/apps/{앱}`)로
    판정하고, 대기열(`/api/cluster`)과 그 사람의 잡 수(`/api/jobs?mine=1`)는 덤으로 묻는다
    (`ste.probe` — 대기열이 5xx 여도 고를 수 있다). 설정이 없거나 · 그 사람에게 STE 사용이
    허용되지 않았거나(2026-12-20 사용자 결정 — 이때는 STE 를 묻지 않는다) · 닿지 않거나 · STE
    가 그 사람을 거절하거나 · 앱이 없으면(STE 의 문장을 그대로) 까닭을 단다. 30초 동안은 같은
    답을 쓴다."""
    local = SolvePlaceOut(
        place="local",
        label=SOLVE_PLACE_LABELS["local"],
        available=True,
        note="메시 · 솔브 · 추출을 모두 이 서버에서 합니다.",
    )
    note = "메시 · 추출은 이 서버, 솔브(ccx)만 STE 에서 — 건 사람 명의로 잡을 냅니다."
    config = ste_config(db)
    if config is None:
        return [
            local,
            SolvePlaceOut(
                place="ste",
                label=SOLVE_PLACE_LABELS["ste"],
                available=False,
                reason="이 서버에 STE 가 설정돼 있지 않습니다 — 관리자가 서버 화면의 STE "
                "주소와 .env 의 STE_SSO_SECRET 을 정해야 합니다.",
                note=note,
            ),
        ]
    if not ste_allowed(user):
        # **묻지 않는다** — 묻는 것이 그 사람 명의로 토큰을 받는 일이다(허용을 해제해 회수한
        # 토큰을 창 하나 열었다고 다시 받으면 안 된다).
        return [
            local,
            SolvePlaceOut(
                place="ste",
                label=SOLVE_PLACE_LABELS["ste"],
                available=False,
                allowed=False,
                reason=STE_NOT_ALLOWED,
                note=note,
            ),
        ]
    key = (user.email, config.base_url, config.client)
    cached = _probes.get(key)
    if cached is not None and time.monotonic() - cached[0] < PROBE_SECONDS:
        found = cached[1]
    else:
        found = ste.probe(config, user.email, user.display_name or "")
        _probes[key] = (time.monotonic(), found)
    queue: SteQueueOut | None = None
    if found.queue:
        try:
            queue = SteQueueOut(**found.queue)
        except ValidationError:
            queue = None
    available, reason = found.available, found.reason
    if available:
        fingerprint = ste_fingerprint(db, config, user)
        note = f"{note} {fingerprint.note}"
        if fingerprint.problem:
            available, reason = False, fingerprint.problem
    return [
        local,
        SolvePlaceOut(
            place="ste",
            label=SOLVE_PLACE_LABELS["ste"],
            available=available,
            reason=reason,
            queue=queue,
            note=note,
        ),
    ]


# --- ccx 지문(요청서 E-5) --------------------------------------------------------------

#: STE 앱 정보를 다시 묻는 간격 — 요청서 「기동할 때와 하루 한 번」. 프로세스가 처음 고를 때
#: 묻고(기동 때는 물을 사람이 없다 — 앱 정보도 그 사람 명의로 묻는다) 하루 동안 쓴다.
FINGERPRINT_SECONDS = 86400.0
_fingerprints: dict[tuple[str, str], tuple[float, str | None]] = {}


@dataclass(frozen=True)
class CcxFingerprint:
    """STE 의 ccx 와 이 서버 워커의 ccx 가 같은 빌드인가."""

    remote: str | None
    """STE 앱의 지문 — 앱 정보(`app`)나 마지막 STE 잡(`job`)에서. 모르면 `None`."""
    source: str
    local: tuple[str, ...]
    """CalculiX 를 집는 살아 있는 워커들의 지문(`toolcheck.report`)."""
    problem: str | None
    """다르면 STE 를 못 고르는 까닭."""
    note: str


def ste_fingerprint(db: Session, config: ste.SteConfig, user: User) -> CcxFingerprint:
    """**STE 의 ccx 가 이 서버의 ccx 와 같은 빌드인가**(요청서 E-5 · 받아들임 1). 다르면 같은
    덱도 결과 끝자리가 갈린다 — 그때 STE 를 못 고른다. 어느 한쪽을 모르면 막지 않고 그렇다고
    적는다(STE 가 앱 정보에 지문을 안 실으면 첫 STE 잡이 끝난 뒤에야 안다)."""
    key = (config.base_url, config.app)
    cached = _fingerprints.get(key)
    if cached is None or time.monotonic() - cached[0] > FINGERPRINT_SECONDS:
        cached = (
            time.monotonic(),
            ste.app_fingerprint(config, user.email, user.display_name or ""),
        )
        _fingerprints[key] = cached
    remote, source = cached[1], "app"
    if remote is None:
        remote, source = _last_ste_job_fingerprint(db), "job"
    local = _local_ccx_fingerprints(db)
    if remote is None:
        return CcxFingerprint(
            None,
            "",
            local,
            None,
            "ccx 지문: STE 쪽을 아직 모릅니다(앱 정보에 없고 끝난 STE 잡이 없습니다) — 첫 "
            "STE 잡이 끝나면 견줍니다.",
        )
    if not local:
        return CcxFingerprint(
            remote,
            source,
            local,
            None,
            f"ccx 지문: 이 서버 워커 쪽을 모릅니다(STE {remote[:12]}…).",
        )
    if remote not in local:
        return CcxFingerprint(
            remote,
            source,
            local,
            f"STE 의 ccx(지문 {remote[:12]}…)가 이 서버 워커의 ccx"
            f"({' · '.join(one[:12] + '…' for one in local)})와 다른 빌드입니다 — 같은 덱도 "
            "결과 끝자리가 갈릴 수 있어 STE 를 막았습니다. STE 앱 관리자에게 같은 빌드(요청서 "
            "A-1)를 청하세요.",
            f"ccx 지문이 다릅니다(STE {remote[:12]}…).",
        )
    return CcxFingerprint(
        remote, source, local, None, f"ccx 지문이 이 서버와 같습니다({remote[:12]}…)."
    )


def _local_ccx_fingerprints(db: Session) -> tuple[str, ...]:
    now = _now()
    found = {
        str(row.tools.get("ccx_sha256"))
        for row in db.scalars(select(SimulationWorker))
        if _alive(row, now) and _takes(row, "calculix") and (row.tools or {}).get("ccx_sha256")
    }
    return tuple(sorted(found))


def _last_ste_job_fingerprint(db: Session) -> str | None:
    """마지막으로 끝난 STE 잡이 알려 준 지문(잡 출력 첫 줄 · 상태 — 요청서 A-2)."""
    found = db.execute(
        text(
            "SELECT job->>'ccx_sha256' FROM simulations s "
            "CROSS JOIN LATERAL jsonb_array_elements(s.stages) AS stage "
            "CROSS JOIN LATERAL jsonb_array_elements("
            "  CASE WHEN jsonb_typeof(stage->'ste_jobs') = 'array' "
            "  THEN stage->'ste_jobs' ELSE '[]'::jsonb END) AS job "
            f"WHERE {STE_ROW.format(row='s')} AND job->>'ccx_sha256' IS NOT NULL "
            "ORDER BY s.finished_at DESC NULLS LAST LIMIT 1"
        )
    ).scalar()
    return str(found).lower() if found else None


def _refuse_ste_build(db: Session, user: User) -> None:
    """작업을 STE 로 걸 때 — **지문이 다르면 거절한다**(설정이 없는 것은 앞에서 거절했다)."""
    config = ste_config(db)
    if config is None:
        return
    problem = ste_fingerprint(db, config, user).problem
    if problem:
        raise AppError(code("SIMULATIONS", 44), problem, status=400)


def stage_env(db: Session, simulation: Simulation, stage: str) -> tuple[tuple[str, str], ...]:
    """**이 작업의 단계 설정**을 코어가 읽는 환경 이름으로(`StageContext.env` — 프로세스 환경을
    이긴다). 결과를 바꾸는 값은 작업을 만들 때 고정한 것(`run_settings`, 비면 지금 값), STE
    연결은 STE 로 푸는 솔브 단계에만 지금 값."""
    now = runtime.effective(db)
    fixed = simulation.run_settings or {}
    values = {key: str(fixed.get(key, now[key].value)) for key in runtime.FROZEN}
    if stage == "solving" and (simulation.spec or {}).get("solve_on") == "ste":
        values.update(
            {knob.key: now[knob.key].value for knob in runtime.KNOBS if not knob.frozen}
        )
    return runtime.env_pairs(values)


def _set_stage(simulation: Simulation, name: str, **changes: Any) -> None:
    # 새 리스트로 갈아 끼운다 — JSONB 는 제자리 변경을 못 알아챈다.
    simulation.stages = [
        {**one, **changes} if one["name"] == name else one for one in simulation.stages
    ]


def _poll_stop(bind: Any, simulation_id: uuid.UUID, worker_id: str) -> bool:
    """취소를 눌렀나 · 아직 내 작업인가 — **짧게 따로 연 세션으로** 묻는다.

    작업 세션으로 물으면 그 트랜잭션이 단계 내내(솔브면 몇 시간) 열린 채 `simulations` 의
    읽기 잠금을 쥔다(`idle in transaction`, 2026-11-29 실측) — 그 표를 바꾸는 마이그레이션이
    잠금 상한에서 멈추고, VACUUM 기준선도 몇 시간 붙잡힌다. 따로 열면 묻고 곧바로 닫는다."""
    with Session(bind, expire_on_commit=False) as poll:
        return _cancel_requested(poll, simulation_id) or not _still_mine(
            poll, simulation_id, worker_id
        )


def _requeue_interrupted(
    db: Session, simulation: Simulation, stage: str, closed: list[dict[str, Any]] | None = None
) -> Simulation:
    """**워커가 멈추라는 신호를 받았다**(갱신 · `systemctl restart`) — 도는 작업을 실패로 두지
    않고 다시 대기로 돌린다. 사람이 고칠 것이 없으니 「남은 일」 에 안 올리고, **이번 시도는
    세지 않는다**(`claim_next` 가 올린 것을 되돌린다 — 갱신 두 번에 시도 한도로 끝나면 안
    된다). 다음 워커가 처음부터 다시 푼다. 전에는 systemd 가 솔버까지 TERM 을 보내 단계가
    「도중에 죽었다」 로 실패했다(유닛의 KillMode 가 기본값이었다)."""
    simulation.status = "queued"
    simulation.stages = _initial_stages()
    note = "워커가 멈춰(갱신 · 다시 띄움) 이 단계에서 내렸습니다 — 다시 대기합니다."
    detail = f"{note} {_closed_detail(closed)}" if closed else note
    _set_stage(simulation, stage, detail=detail)
    simulation.worker_id = None
    simulation.started_at = None
    simulation.heartbeat_at = None
    simulation.attempts = max(0, (simulation.attempts or 0) - 1)
    db.commit()
    logger.info(
        "해석 작업 %s 를 %s 단계에서 내리고 다시 대기로 돌렸습니다", simulation.id, stage
    )
    db.refresh(simulation)
    return simulation


def execute(
    db: Session,
    simulation: Simulation,
    *,
    worker_id: str,
    executor: executors.Executor | None = None,
    interrupted: Callable[[], bool] | None = None,
) -> Simulation:
    """네 단계를 차례로. **실패도 기록이다** — 어느 단계가 왜 멈췄는지 남기고 뒤는
    `skipped`.

    `interrupted` 가 참이면(워커가 TERM 을 받았다) 도는 단계를 멈추고 작업을 **다시 대기**로
    돌린다(`_requeue_interrupted`) — 실패도 취소도 아니다."""
    runner = executor or default_executor()
    simulation_id = simulation.id
    bind = db.get_bind()

    def stopping() -> bool:
        return interrupted is not None and interrupted()

    if simulation.status not in RUNNING_STATUSES:
        simulation.worker_id = worker_id
        simulation.started_at = _now()
        simulation.attempts += 1
    if simulation.work_dir is None:
        simulation.work_dir = relative_to_root(_new_work_dir(simulation.id))
    workdir = work_root() / simulation.work_dir
    simulation.stages = _initial_stages()
    simulation.summary = {}
    simulation.error_code = None
    simulation.error_message = None
    db.commit()

    failed_at: str | None = None
    for stage in STAGES:
        if failed_at is not None:
            _set_stage(simulation, stage, status="skipped")
            continue
        if stopping():
            # 단계 사이에 멈추라는 신호가 왔다 — 다음 단계를 시작하지 않는다.
            return _requeue_interrupted(db, simulation, stage)
        simulation.status = stage
        simulation.heartbeat_at = _now()
        _set_stage(simulation, stage, status="running", started_at=_iso(_now()))
        db.commit()

        on_ste = stage == "solving" and (simulation.spec or {}).get("solve_on") == "ste"
        requester = (
            db.get(User, simulation.requested_by_id)
            if on_ste and simulation.requested_by_id
            else None
        )
        # **솔브 직전에 사용 허용을 다시 본다**(2026-12-20 사용자 결정) — 대기 중에 해제 ·
        # 정지될 수 있다. 상태(`solving`)를 적고 커밋한 **뒤에** 본다: 해제가 이 뒤에 오면
        # 회수가 이 작업을 「도는 STE 잡」 으로 세어 끝날 때까지 미룬다(`settle_ste_access`).
        # 거절한 작업도 단계가 끝나면 다시 셈한다 — 그사이 해제가 이 작업을 세어 미뤘을 수
        # 있다.
        refused = _ste_refused_now(db, simulation) if on_ste else None
        ctx = StageContext(
            stage=stage,
            spec=simulation.spec,
            workdir=workdir,
            input_name=INPUT_NAME,
            requester_email=requester.email if requester else None,
            requester_name=(requester.display_name or "") if requester else "",
            env=stage_env(db, simulation, stage),
        )
        ledger_at = ste.ledger_size(workdir) if on_ste else None
        # **단계 동안 트랜잭션을 쥐지 않는다** — 위는 읽기뿐이다(설정 · 건 사람). 쥔 채 솔브에
        # 들어가면 몇 시간 `idle in transaction` 이다(`_poll_stop`). expire_on_commit=False 라
        # 작업 객체는 그대로다.
        db.commit()
        try:
            if refused:
                # 자식을 띄우지 않는다 — 토큰도 받지 않고 STE 에 아무것도 내지 않는다. **이
                # 서버로 몰래 풀지도 않는다**(사람은 그것을 STE 결과로 읽는다).
                raise StageFailure("ste_not_allowed", refused)
            result = runner.run(
                ctx,
                should_cancel=lambda: stopping() or _poll_stop(bind, simulation_id, worker_id),
            )
        except StageCanceled:
            # STE 잡을 먼저 멈춘다 — `CANCELLED` 를 본 뒤에 단계를 「취소」 로 둔다(E-4).
            closed = _note_ste_jobs(db, simulation, stage, workdir, ledger_at, requester)
            if not _still_mine(db, simulation.id, worker_id):
                # **다른 워커가 되살려 집어 갔다** — 아무것도 쓰지 않고 손을 뗀다.
                db.rollback()
                logger.warning(
                    "해석 작업 %s 를 다른 워커가 되살렸습니다 — 손을 뗍니다", simulation.id
                )
                return simulation
            # 사람의 취소가 먼저다 — 둘이 겹치면 다시 대기로 돌리지 않는다(돌리면 멈춘 작업이
            # 다시 돈다).
            if stopping() and not _poll_stop(bind, simulation_id, worker_id):
                requeued = _requeue_interrupted(db, simulation, stage, closed)
                if on_ste:
                    # 다시 대기로 돌아간 작업은 도는 STE 잡이 아니다 — 미뤄 둔 회수를 한다.
                    _settle_quietly(db, simulation.requested_by_id)
                return requeued
            # **실패가 아니다.** 사람이 멈춘 것이라 「남은 일」 에 안 올리고 실패로
            # 세지도 않는다.
            _set_stage(
                simulation,
                stage,
                status="canceled",
                finished_at=_iso(_now()),
                **({"detail": _closed_detail(closed)} if closed else {}),
            )
            simulation.status = "canceled"
            simulation.finished_at = _now()
            db.commit()
            logger.info("해석 작업 %s 를 %s 단계에서 취소했습니다", simulation.id, stage)
            if on_ste:
                _settle_quietly(db, simulation.requested_by_id)
            db.refresh(simulation)
            return simulation
        except StageFailure as failure:
            _note_ste_jobs(db, simulation, stage, workdir, ledger_at, requester)
            failed_at = stage
            simulation.error_code = failure.code
            simulation.error_message = failure.message
            _set_stage(
                simulation,
                stage,
                status="failed",
                finished_at=_iso(_now()),
                error_code=failure.code,
                error_message=failure.message,
            )
            logger.warning(
                "해석 작업 %s 의 %s 실패 [%s]: %s",
                simulation.id,
                stage,
                failure.code,
                failure.message,
            )
        except Exception as failure:
            _note_ste_jobs(db, simulation, stage, workdir, ledger_at, requester)
            failed_at = stage
            simulation.error_code = "internal"
            simulation.error_message = f"{type(failure).__name__}: {failure}"
            _set_stage(
                simulation,
                stage,
                status="failed",
                finished_at=_iso(_now()),
                error_code="internal",
                error_message=simulation.error_message,
            )
            logger.exception("해석 작업 %s 의 %s 에서 예외", simulation.id, stage)
        else:
            _note_ste_jobs(db, simulation, stage, workdir, ledger_at, requester)
            for spec in result.artifacts:
                _register_artifact(db, simulation, stage=stage, spec=spec)
            simulation.summary = {**(simulation.summary or {}), **result.summary}
            _set_stage(
                simulation,
                stage,
                status="done",
                finished_at=_iso(_now()),
                detail=result.detail,
            )
        if not _still_mine(db, simulation.id, worker_id):
            # 단계가 끝나는 사이 다른 워커가 집어 갔다 — 그 워커의 기록을 덮지 않는다.
            db.rollback()
            logger.warning(
                "해석 작업 %s 를 다른 워커가 되살렸습니다 — 손을 뗍니다", simulation.id
            )
            return simulation
        db.commit()
        if on_ste:
            # STE 솔브가 끝났다(성공 · 실패 · 솔브 직전 거절 모두) — 그 사람의 STE 사용이
            # 해제됐고 이것이 마지막 도는 STE 잡이면 이제 토큰을 거둔다.
            _settle_quietly(db, simulation.requested_by_id)

    simulation.status = "failed" if failed_at else "done"
    simulation.finished_at = _now()
    simulation.heartbeat_at = _now()
    if simulation.status == "done":
        _follow_published_original(db, simulation)
    db.commit()
    db.refresh(simulation)
    return simulation


#: 감사 기록의 일 — STE 에 잡을 낸 것(요청서 E-3: 사람 · 작업 id · STE 잡 id).
STE_SUBMIT = "ste.submit"
#: 이쪽이 STE 잡을 취소한 것(요청서 E-4) — 낸 사람 명의로 취소하므로 그 사람으로 남긴다.
STE_CANCEL = "ste.cancel"
#: 이 서버(client)가 받은 그 사람의 STE 토큰을 STE 에서 회수한 것(또는 못 한 것 — `error`).
#: STE 사용 해제 · 계정 정지 · 삭제 뒤, 그 사람의 도는 STE 잡이 없어졌을 때(R9).
STE_REVOKE = "ste.revoke"


def _ste_refused_now(db: Session, simulation: Simulation) -> str | None:
    """STE 로 풀 작업을 **솔브 직전에** — 건 사람의 STE 사용이 지금도 허용돼 있나. 아니면
    단계에 남길 한 줄. **DB 의 지금 값으로 본다** — 워커 세션의 사본은 커밋해도 낡은 채다
    (`expire_on_commit=False`), 해제는 다른 요청이 적는다. 건 사람이 없으면 거절하지 않는다 —
    자식이 그 사람 명의를 못 세워 `ste_auth` 로 끝낸다(지금 그대로)."""
    if simulation.requested_by_id is None:
        return None
    row = db.execute(
        select(
            User.ste_allowed, User.status, User.deleted_at, User.email, User.display_name
        ).where(User.id == simulation.requested_by_id)
    ).one_or_none()
    if row is None or (row.ste_allowed and row.status == "active" and row.deleted_at is None):
        return None
    why = (
        "계정이 정지 · 삭제됐습니다"
        if row.status != "active" or row.deleted_at is not None
        else "시스템 관리자가 STE 사용을 허용하지 않았습니다"
    )
    return (
        f"건 사람({row.display_name or row.email})의 STE 사용이 허용돼 있지 않아 STE 에 잡을 "
        f"내지 않았습니다({why} — 관리 › 계정). 이 서버로 몰래 풀지 않습니다 — 「이 서버에서 "
        "다시 풀기」 로 다시 걸거나, 허용받은 뒤 다시 거세요."
    )


def _running_on_ste(db: Session, user_id: uuid.UUID) -> int:
    """그 사람의 **STE 에서 도는** 작업 수 — 솔브 단계가 돌고 있는 STE 작업. 메시 · 추출 중인
    것은 토큰을 안 쓴다(솔브 직전에 워커가 허용을 다시 본다). 솔브가 막 끝나 상태가 아직
    `solving` 인 작업은 세지 않는다(단계 기록이 `running` 이 아니다) — 둘이 함께 끝나도 나중에
    커밋한 쪽이 상대가 끝난 것을 보고 거둔다."""
    return (
        db.scalar(
            select(func.count()).where(
                Simulation.requested_by_id == user_id,
                Simulation.deleted_at.is_(None),
                Simulation.status == "solving",
                func.coalesce(Simulation.spec["solve_on"].astext, "local") == "ste",
                Simulation.stages.contains([{"name": "solving", "status": "running"}]),
            )
        )
        or 0
    )


def settle_ste_access(
    db: Session, user_id: uuid.UUID | None, *, actor: User | None = None
) -> str:
    """**STE 사용이 해제된 사람의 STE 토큰을 거둔다**(R9 — STE 의 포털 토큰은 만료가 없다).

    아직 허용돼 있으면(다시 켰다) 아무것도 안 한다(`kept`). 그 사람의 **도는 STE 잡이 있으면
    끝까지 두고**(`waiting` — STE 솔브 단계가 끝날 때마다 `execute` 가 다시 부른다), 없으면
    이 서버의 client 로 받은 토큰을 STE 에서 회수하고 이 기계에 나눠 둔 것을 지운다
    (`ste.revoke` — `revoked`). STE 가 안 닿으면 로그와 감사(`error`)만 남긴다(`failed`) —
    관리자의 해제 · 정지는 이미 커밋됐고 막지 않는다. STE 설정이 없으면 거둘 길이 없다
    (`off`). 몇 번 불러도 같다 — 워커의 길에서 거둘 것이 없으면(0개) 감사를 쌓지 않는다.

    **트랜잭션을 쥔 채 STE 를 부르지 않는다** — 셈한 뒤 커밋하고 부른다."""
    if user_id is None:
        return "kept"
    user = db.execute(
        select(User).where(User.id == user_id).execution_options(populate_existing=True)
    ).scalar_one_or_none()
    if user is None or ste_allowed(user):
        db.commit()
        return "kept"
    config = ste_config(db)
    if config is None:
        db.commit()
        return "off"
    if _running_on_ste(db, user.id):
        db.commit()
        logger.info(
            "STE 사용이 해제된 %s 의 STE 잡이 돌고 있어 토큰 회수를 미룹니다", user.email
        )
        return "waiting"
    email = user.email
    db.commit()
    for key in [one for one in _probes if one[0] == email]:
        _probes.pop(key, None)
    try:
        revoked = ste.revoke(config, email)
    except StageFailure as failure:
        logger.warning("%s 의 STE 토큰을 회수하지 못했습니다: %s", email, failure.message)
        changes: dict[str, Any] = {"client": config.client, "error": failure.message}
        outcome = "failed"
    else:
        logger.info(
            "%s 의 STE 토큰을 회수했습니다(client %s, %d개)", email, config.client, revoked
        )
        changes = {"client": config.client, "revoked": revoked}
        outcome = "revoked"
        if actor is None and not revoked:
            # 워커의 길에서 거둘 것이 없었다(이미 거뒀다 — 솔브 직전에 거절한 DOE 의 점마다
            # 온다) — 감사에 같은 줄을 쌓지 않는다. 관리자가 한 일 · 거둔 것 · 실패는 남긴다.
            db.commit()
            return outcome
    audit.record(
        db,
        action=STE_REVOKE,
        actor=actor,
        target_table="users",
        target_id=user.id,
        target_label=email,
        changes=changes,
    )
    db.commit()
    return outcome


def _settle_quietly(db: Session, user_id: uuid.UUID | None) -> None:
    """워커의 길에서 — 회수가 실패해도 작업 기록을 망치지 않는다."""
    try:
        settle_ste_access(db, user_id)
    except Exception:
        db.rollback()
        logger.warning("STE 토큰 회수를 확인하지 못했습니다(%s)", user_id, exc_info=True)


def on_access_reduced(db: Session, user: User, actor: User | None) -> None:
    """계정의 접근이 줄었다 — STE 사용 해제 · 정지 · 삭제
    (`extensions.register_access_reduced`). 새 STE 사용은 이미 막혔다(`require_ste` · 워커가
    계정을 본다). 이 서버가 받은 그 사람의 STE 토큰을 거둔다 — 도는 STE 잡이 없으면 지금,
    있으면 마지막 잡이 끝날 때."""
    settle_ste_access(db, user.id, actor=actor)


def _close_ste_jobs(
    db: Session,
    simulation: Simulation,
    workdir: Path,
    offset: int,
    requester: User | None,
    *,
    wait_seconds: float,
) -> list[dict[str, Any]]:
    """**끝을 못 적은 STE 잡을 STE 에서 취소한다**(요청서 E-4) — 자식이 취소 · 단계 시간 초과 ·
    죽음으로 멈추면 그 잡은 클러스터에서 계속 돈다(그 사람의 몫을 쓰며). 낸 사람 명의로
    취소하고 장부에 끝을 적는다(`ste.close_open`). 감사 `ste.cancel` 은 잡마다. 커밋은
    부르는 쪽이 한다."""
    pending = ste.open_jobs(workdir, offset)
    if not pending:
        return []
    config = ste_config(db)
    if config is None or requester is None:
        # 낸 뒤에 STE 설정이나 건 사람이 지워졌다 — 이 서버로는 닫을 길이 없다.
        why = (
            "STE 설정이 없어 취소하지 못했습니다"
            if config is None
            else "건 사람이 없어 그 명의로 취소하지 못했습니다"
        )
        closed = [
            ste.mark_unclosed(
                workdir, str(job["ste_job_id"]), f"{why} — STE 화면에서 멈추세요."
            )
            for job in pending
        ]
        logger.warning("해석 작업 %s 의 STE 잡을 닫지 못했습니다: %s", simulation.id, why)
        return closed
    closed = ste.close_open(
        config,
        workdir,
        offset,
        email=requester.email,
        name=requester.display_name or "",
        wait_seconds=wait_seconds,
    )
    for entry in closed:
        audit.record(
            db,
            action=STE_CANCEL,
            actor=requester,
            target_table="simulations",
            target_id=simulation.id,
            target_label=simulation.name,
            workspace_id=simulation.owner_workspace_id,
            changes={
                key: entry[key]
                for key in ("ste_job_id", "ste_state", "discarded", "cancel_error")
                if key in entry
            },
        )
    return closed


def _closed_detail(closed: list[dict[str, Any]]) -> str:
    """취소한 단계에 붙일 한 줄 — STE 잡이 정말 멈췄나."""
    stopped = [one["ste_job_id"] for one in closed if one.get("ste_state") == "CANCELLED"]
    done = [one["ste_job_id"] for one in closed if one.get("discarded")]
    unsure = [
        one["ste_job_id"]
        for one in closed
        if one.get("ste_state") == ste.CANCEL_REQUESTED and not one.get("cancel_error")
    ]
    parts = []
    if stopped:
        parts.append(f"STE 잡 {' · '.join(stopped)} 을 STE 에서 취소했습니다(CANCELLED 확인)")
    if done:
        parts.append(f"STE 잡 {' · '.join(done)} 은 이미 끝나 있어 결과를 버렸습니다")
    if unsure:
        parts.append(
            f"STE 잡 {' · '.join(unsure)} 은 취소를 청했지만 멈춘 것을 못 봤습니다 — STE "
            "화면에서 확인하세요"
        )
    # **못 닫은 잡은 까닭과 함께**(STE 가 취소를 거절 · 못 닿음 · 설정 없음) — 그 잡은 STE
    # 에서 계속 돌 수 있다.
    parts.extend(
        f"STE 잡 {one['ste_job_id']} 은 취소하지 못해 멈춘 것을 못 봤습니다: "
        f"{str(one['cancel_error']).rstrip('.')}"
        for one in closed
        if one.get("ste_state") == ste.CANCEL_REQUESTED and one.get("cancel_error")
    )
    return ". ".join(parts) + "." if parts else ""


def _note_ste_jobs(
    db: Session,
    simulation: Simulation,
    stage: str,
    workdir: Path,
    offset: int | None,
    requester: User | None,
) -> list[dict[str, Any]]:
    """**이 단계가 STE 에 낸 잡**을 단계 기록(`stages[].ste_jobs`)과 감사(`ste.submit`)로
    옮긴다 — 그 전에 **끝을 못 적은 잡은 STE 에서 취소한다**(`_close_ste_jobs`, 요청서 E-4).
    돌려주는 것은 그렇게 닫은 잡들이다.

    자식이 작업 폴더의 장부(`.ste-jobs.jsonl`)에 적은 것을 읽는다 — 자식이 실패 · 취소 · 도중에
    죽어도 낸 잡은 거기 남는다. 커밋은 부르는 쪽(`execute`)이 한다."""
    if offset is None:
        return []
    closed = _close_ste_jobs(
        db, simulation, workdir, offset, requester, wait_seconds=ste.CANCEL_CONFIRM_SECONDS
    )
    jobs = ste.read_ledger(workdir, offset)
    if not jobs:
        return closed
    _set_stage(simulation, stage, ste_jobs=jobs)
    for job in jobs:
        audit.record(
            db,
            action=STE_SUBMIT,
            actor=requester,
            target_table="simulations",
            target_id=simulation.id,
            target_label=simulation.name,
            workspace_id=simulation.owner_workspace_id,
            changes={
                "ste_job_id": job.get("ste_job_id"),
                "ste_state": job.get("ste_state"),
                "stage": stage,
            },
        )
    return closed


def _follow_published_original(db: Session, simulation: Simulation) -> None:
    """게시된 작업의 **메시 수렴 수준**이 끝나면 함께 게시한다 — 판정은 원래 작업의 것이고,
    수준 하나를 눌러 열었을 때 남에게 404 가 나면 안 된다."""
    parent = (simulation.source_meta or {}).get("convergence_of")
    if simulation.source_kind != "mesh_check" or not parent:
        return
    try:
        original = db.get(Simulation, uuid.UUID(str(parent)))
    except ValueError:
        return
    if original is not None and original.published_at is not None:
        simulation.published_at = _now()
        simulation.published_by_id = original.published_by_id


# --- 정리 -----------------------------------------------------------------------


def _work_dir_of(simulation: Simulation) -> Path | None:
    if simulation.work_dir is None:
        return None
    path = (work_root() / simulation.work_dir).resolve()
    return path if path.is_dir() and work_root().resolve() in path.parents else None


def tidy(db: Session, *, user: User, simulation_id: uuid.UUID) -> dict[str, Any]:
    """중간 파일을 지운다 — **결과는 남는다**(`core/cleanup.py` 의 표).

    **끝난 작업만.** 도는 중에 지우면 그 단계가 읽으려던 파일이 사라진다.
    """
    simulation = get_visible(db, user=user, simulation_id=simulation_id)
    _require_owner(user, simulation)
    if not is_final(simulation.status):
        raise AppError(
            code("SIMULATIONS", 18),
            "끝난 작업만 정리할 수 있습니다.",
            status=409,
            details={"status": simulation.status},
        )

    workdir = _work_dir_of(simulation)
    if workdir is None:
        return {"bytes_freed": 0, "files": 0}

    done = cleanup.run(workdir)
    removed = {path.name for path in done.files}
    # **사라진 파일의 행을 남기지 않는다.** 「DB 에는 있는데 파일이 없는」 상태는 내려받기에서
    # 403 으로 나타나고, 그것은 백업이 잘못된 것과 구별되지 않는다.
    for artifact in _artifacts_of(db, simulation.id):
        if artifact.filename in removed:
            db.delete(artifact)
    simulation.summary = {
        **(simulation.summary or {}),
        "tidied_bytes": int((simulation.summary or {}).get("tidied_bytes") or 0)
        + done.bytes_freed,
    }
    db.commit()
    return {"bytes_freed": done.bytes_freed, "files": len(done.files)}


def tidy_study(db: Session, *, user: User, study_id: str) -> dict[str, Any]:
    """스터디 하나를 통째로 정리한다. **설계점 200개면 이것이 유일하게 할 만한 길이다.**"""
    points = _study_points(db, user, study_id, every=True)
    if points:
        _require_study_owner(user, points)
    freed = 0
    files = 0
    # 남의 점(게시돼 보이는 것)은 건드리지 않는다 — 내가 건 점만 정리한다.
    for point in _my_points(user, points):
        if not is_final(point.status):
            continue
        done = tidy(db, user=user, simulation_id=point.id)
        freed += int(done["bytes_freed"])
        files += int(done["files"])
    # 정리는 다시 가져오기 전의 시도까지 하지만, 세는 것은 설계점이다 — 한 점의 두 시도를
    # 두 점으로 말하면 화면의 「설계점 N개」 가 스터디 표와 어긋난다.
    return {"bytes_freed": freed, "files": files, "points": len(_latest_per_point(points))}


# --- 지우기 -----------------------------------------------------------------------

#: 감사 기록의 일. 지우기는 게시된 결과까지 남에게서 거둔다 — 누가 언제 지웠는지 남긴다.
SIMULATION_DELETED = "simulation.deleted"
STUDY_DELETED = "study.deleted"
STUDY_CANCELED = "study.canceled"
STUDY_RERUN = "study.rerun"


def remove(db: Session, *, user: User, simulation_id: uuid.UUID) -> dict[str, int]:
    """작업을 지운다 — 목록 · DOE 비교에서 사라지고 **작업 폴더(결과 파일)도 지운다.** 메시
    수렴 수준 · 붙은 실측도 함께. 게시돼 있었으면 남에게서도 사라진다.

    **행은 남긴다**(`deleted_at`) — 감사 기록과 밖의 보고서가 그 id 를 가리킨다. 파일은
    남기지 않는다 — 지우는 까닭이 대개 디스크다.

    **도는 작업은 지우지 않는다** — 먼저 멈춘다(SIMULATIONS-0035). 대기 중이면 그대로 지운다.
    DOE 설계점이면 **그 점의 앞선 시도도 함께** — 실패해 다시 가져오기 전의 작업이 남으면, 지운
    점 자리에 옛 실패가 다시 올라온다(`_latest_per_point`).
    """
    simulation = get_visible(db, user=user, simulation_id=simulation_id)
    _require_owner(user, simulation)
    jobs = _locked(db, _with_levels(db, user, _attempts_of(db, user, simulation)))
    _refuse_running(jobs)
    folders = _bury(db, jobs)
    audit.record(
        db,
        action=SIMULATION_DELETED,
        actor=user,
        target_table="simulations",
        target_id=simulation.id,
        target_label=simulation.name,
        workspace_id=simulation.owner_workspace_id,
        changes={"jobs": len(jobs), "published": simulation.published_at is not None},
    )
    db.commit()
    return {"jobs": len(jobs), "bytes_freed": _sweep(folders)}


def remove_study(db: Session, *, user: User, study_id: str) -> dict[str, int]:
    """DOE 한 벌을 지운다 — **내가 건 점 전부**(앞선 시도 · 메시 수렴 수준까지, 시스템 관리자는
    모두). 남의 점이 남으면 스터디는 그 점들로 남는다.

    점이 하나도 안 남으면 스터디에 붙은 실측도 내린다 — 같은 DOE 를 다시 가져올 때 옛 실측이
    새 결과에 붙지 않게.
    """
    points = _study_points(db, user, study_id, every=True)
    if not points:
        raise NotFound(code("SIMULATIONS", 16), "그 DOE 를 찾을 수 없습니다.")
    _require_study_owner(user, points)
    mine = _my_points(user, points)
    jobs = _locked(db, _with_levels(db, user, mine))
    _refuse_running(jobs)
    folders = _bury(db, jobs)
    db.flush()
    # **안 보이는 점까지 센다** — 남의 게시 전 점이 남았는데 실측을 내리면 그 사람의 비교가
    # 빈다.
    left = db.scalar(
        select(func.count())
        .select_from(Simulation)
        .where(Simulation.deleted_at.is_(None), _in_study(study_id))
    )
    if not left:
        db.execute(
            update(SimulationMeasurement)
            .where(
                SimulationMeasurement.study_id == study_id,
                SimulationMeasurement.deleted_at.is_(None),
            )
            .values(deleted_at=_now())
        )
    removed = len(_latest_per_point(mine))
    audit.record(
        db,
        action=STUDY_DELETED,
        actor=user,
        target_table="simulations",
        target_id=None,
        target_label=str(points[0].source_meta.get("study_name") or study_id),
        workspace_id=points[0].owner_workspace_id,
        changes={"study_id": study_id, "points": removed, "jobs": len(jobs)},
    )
    db.commit()
    return {"points": removed, "jobs": len(jobs), "bytes_freed": _sweep(folders)}


def cancel_study(db: Session, *, user: User, study_id: str) -> dict[str, int]:
    """DOE 한 벌을 **멈춘다** — 내가 건 점 중 끝나지 않은 것 전부(대기는 곧바로, 도는 것은
    워커가 몇 초 안에). 설계점 200개를 하나씩 멈출 수는 없다 — 지우기 전에도 이것이 먼저다."""
    points = _study_points(db, user, study_id)
    if not points:
        raise NotFound(code("SIMULATIONS", 16), "그 DOE 를 찾을 수 없습니다.")
    _require_study_owner(user, points)
    open_points = [one for one in _my_points(user, points) if not is_final(one.status)]
    for point in open_points:
        cancel(db, user=user, simulation_id=point.id)
    if open_points:
        audit.record(
            db,
            action=STUDY_CANCELED,
            actor=user,
            target_table="simulations",
            target_id=None,
            target_label=str(points[0].source_meta.get("study_name") or study_id),
            workspace_id=points[0].owner_workspace_id,
            changes={"study_id": study_id, "points": len(open_points)},
        )
        db.commit()
    return {"points": len(open_points)}


def rerun_study(db: Session, *, user: User, study_id: str, modes: int) -> DoeImportOut:
    """끝난 DOE 를 **모드 수만 바꿔** 다시 건다 — 점마다 작업 하나, 옛 작업은 기록으로 남는다.

    왜: 6개만 구한 DOE 에서 치수에 따라 모드가 위로 밀려나 비교가 끊겼다(2026-10-25 외팔보
    두께 x 폭). 같은 폴더는 한 번만 가져오므로(`import_doe`) 전에는 DOE 를 지우고 다시
    가져와야 했다 — 결과를 지워야 고칠 수 있었다. 이제 **점마다 마지막 작업의 입력**(STEP · 점
    파일 · 중간면)을 그대로 옮겨 모드 수만 바꾼 새 작업을 만들고, 옛 작업에는 대신한 작업을
    적는다(`superseded_by` — 실패 점을 다시 가져올 때와 같은 표시). 스터디는 점마다 마지막
    작업으로 견주므로(`_latest_per_point`) 비교는 새 결과로 바뀐다.

    - 도는 점이 있으면 거절한다 — 끝나고 다시 건다(옛 것과 새 것이 함께 돌면 비교가 섞인다).
    - 바꾸는 것은 **내가 건 점**뿐이다(시스템 관리자는 전부). 게시는 옮기지 않는다 — 새 결과를
      확인한 뒤 다시 게시한다.
    - 입력 파일이 정리돼 없는 점은 걸지 않고 까닭을 돌려준다.
    """
    points = _study_points(db, user, study_id)
    if not points:
        raise NotFound(code("SIMULATIONS", 16), "그 DOE 를 찾을 수 없습니다.")
    _require_study_owner(user, points)
    mine = _my_points(user, points)
    if any(not is_final(one.status) for one in mine):
        raise AppError(
            code("SIMULATIONS", 39),
            "도는 설계점이 있습니다 — 모두 끝난 뒤에 다시 거세요"
            "(옛 결과와 새 결과가 섞입니다).",
            status=409,
        )
    recipes = {str((one.spec or {}).get("recipe")) for one in mine}
    if not recipes <= {"modal", "harmonic", "random"}:
        raise AppError(
            code("SIMULATIONS", 39),
            "모드 수는 모달 · 조화 · 랜덤 진동 해석에만 있습니다.",
            status=400,
        )
    if all(int((one.spec or {}).get("modes") or 0) == modes for one in mine):
        raise AppError(
            code("SIMULATIONS", 39),
            f"이미 모드 {modes}개로 풀었습니다 — 다른 수를 주세요.",
            status=400,
        )
    if any(solve_on_of(one) == "ste" for one in mine):
        # 점마다 커밋하므로 먼저 한 번 — 반만 다시 건 DOE 가 남지 않게(`import_doe` 와 같다).
        require_ste(db, user)

    created: list[uuid.UUID] = []
    skipped: list[DoePointPreview] = []
    for old in mine:
        number = int(old.source_meta.get("point") or 0)
        params = dict(old.source_meta.get("params") or {})
        source = resolve_work_path(f"{old.work_dir}/{INPUT_NAME}") if old.work_dir else None
        if source is None or not source.is_file():
            skipped.append(
                DoePointPreview(
                    number=number,
                    params=params,
                    usable=False,
                    skip_reason=(
                        "입력 형상 파일이 없습니다(정리됐거나 옛 작업) — 다시 걸 수 없습니다."
                    ),
                )
            )
            continue
        topology_path = resolve_work_path(f"{old.work_dir}/{TOPOLOGY_NAME}")
        mid_path = resolve_work_path(f"{old.work_dir}/{MIDSURFACE_NAME}")
        workspace = (
            db.get(Workspace, old.owner_workspace_id) if old.owner_workspace_id else None
        )
        spec = dict(old.spec or {})
        # 칸이 없는 옛 작업이면 원래 솔버(Ansys)를 적어 둔다 — 새 기본값으로 바뀌지 않게.
        spec.setdefault("solver", solver_of(old))
        spec["modes"] = modes
        # 자동 실행의 표시(`auto_run`)는 옮기지 않는다(ADR 0018) — 새 작업은 다시 건 사람의
        # 것이다. 옮기면 그 실행이 새 작업을 제 것으로 세어(`run_jobs`) 엔진에 답한 끝 상태 ·
        # 결과가 바뀐다. 옛 작업은 실행에 그대로 남는다.
        meta = {
            key: value
            for key, value in (old.source_meta or {}).items()
            if key not in ("superseded_by", "previous", AUTO_RUN_KEY)
        }
        meta["previous"] = [str(old.id)]
        meta["rerun"] = {"modes": modes, "from_modes": (old.spec or {}).get("modes")}
        with source.open("rb") as stream:
            simulation = create(
                db,
                user=user,
                spec_raw=spec,
                workspace_slug=workspace.slug if workspace else None,
                name=old.name,
                filename=INPUT_NAME,
                stream=stream,
                topology=(
                    topology_path.read_bytes()
                    if topology_path is not None and topology_path.is_file()
                    else None
                ),
                midsurface=(
                    mid_path.read_bytes()
                    if mid_path is not None and mid_path.is_file()
                    else None
                ),
                source_kind=old.source_kind,
                source_ref=old.source_ref,
                source_meta=meta,
                # 모드 수만 바꿔 다시 — 나머지 설정은 원래 점의 것.
                run_settings=old.run_settings or None,
            )
        # 사람이 나눠 둔 정리 폴더는 그대로 — 안 그러면 새 점들이 「폴더 없음」 으로 흩어진다.
        simulation.folder = old.folder
        # 「다시 가져옴」 과 가른다 — 화면이 「모드 10개로 다시 걸음」 이라고 말한다.
        old.source_meta = {
            **(old.source_meta or {}),
            "superseded_by": str(simulation.id),
            "rerun_to": modes,
        }
        created.append(simulation.id)
        db.commit()

    name = str(points[0].source_meta.get("study_name") or study_id)
    audit.record(
        db,
        action=STUDY_RERUN,
        actor=user,
        target_table="simulations",
        target_id=None,
        target_label=name,
        workspace_id=points[0].owner_workspace_id,
        changes={"study_id": study_id, "points": len(created), "modes": modes},
    )
    db.commit()
    spec_now = _parsed_spec({**dict(mine[0].spec or {}), "modes": modes})
    single = all(one.source_kind == "design" for one in mine)
    return DoeImportOut(
        study_id=study_id,
        name=name,
        created=created,
        skipped=skipped,
        notes=_mode_notes(spec_now, single=single),
    )


def _attempts_of(db: Session, user: User, simulation: Simulation) -> list[Simulation]:
    """그 작업과, DOE 설계점이면 **같은 점의 앞선 시도**(내가 건 것). 뒤의 시도는 두지 않는다 —
    옛 실패를 지운다고 새 결과까지 사라지면 안 된다."""
    key = _study_key(simulation)
    if key is None:
        return [simulation]
    number = int(simulation.source_meta.get("point") or 0)
    return [
        one
        for one in _my_points(user, _study_points(db, user, key, every=True))
        if int(one.source_meta.get("point") or 0) == number
        and one.created_at <= simulation.created_at
    ] or [simulation]


def _with_levels(db: Session, user: User, jobs: list[Simulation]) -> list[Simulation]:
    """작업들과 그 메시 수렴 수준들 — 수준은 원래 작업의 판정이라 혼자 남으면 뜻이 없다."""
    found: dict[uuid.UUID, Simulation] = {}
    for job in jobs:
        for one in _levels_of(db, user, job):
            found[one.id] = one
    return list(found.values())


def _locked(db: Session, jobs: list[Simulation]) -> list[Simulation]:
    """**잠그고 다시 읽는다.** 대기 중인 작업을 워커가 막 집었을 수 있다 — 묵은 사본으로 「대기
    중」 이라 보고 지우면 도는 작업의 폴더를 지운다. `claim_next` 는 잠긴 행을 건너뛴다."""
    return list(
        db.scalars(
            select(Simulation)
            .where(Simulation.id.in_([one.id for one in jobs]))
            .order_by(Simulation.created_at)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    )


def _refuse_running(jobs: list[Simulation]) -> None:
    running = [one for one in jobs if one.status in RUNNING_STATUSES]
    if running:
        raise AppError(
            code("SIMULATIONS", 35),
            f"도는 작업 {len(running)}개가 있어 지울 수 없습니다 — 먼저 멈추세요(몇 초 안에 "
            "멈춥니다).",
            status=409,
            details={"running": [str(one.id) for one in running]},
        )


def _bury(db: Session, jobs: list[Simulation]) -> list[Path]:
    """작업들을 내린다 — `deleted_at` 을 채우고 붙은 실측도 내린다. 대기 중이면 취소로 닫는다.

    지울 작업 폴더를 돌려준다 — **커밋한 뒤에 지운다**(`_sweep`). 먼저 지우고 커밋이 실패하면
    행은 살아 있는데 파일이 없다.
    """
    now = _now()
    folders: list[Path] = []
    for one in jobs:
        if one.status == "queued":
            _close_queued(one)
        one.deleted_at = now
        folder = _work_dir_of(one)
        if folder is not None:
            folders.append(folder)
    db.execute(
        update(SimulationMeasurement)
        .where(
            SimulationMeasurement.simulation_id.in_([one.id for one in jobs]),
            SimulationMeasurement.deleted_at.is_(None),
        )
        .values(deleted_at=now)
    )
    return folders


def _sweep(folders: list[Path]) -> int:
    """작업 폴더를 지운다 — 비운 바이트. 못 지운 것은 로그에 남기고 넘어간다(행은 이미
    내렸다 — 남은 폴더는 운영자가 치운다)."""
    freed = 0
    for folder in folders:
        size = cleanup.folder_bytes(folder)
        try:
            shutil.rmtree(folder)
        except OSError:
            logger.warning("작업 폴더를 지우지 못했습니다: %s", folder, exc_info=True)
            continue
        freed += size
    return freed


# --- 게시 -----------------------------------------------------------------------

#: 감사 기록의 일 — 과거형으로 적는다(공통 틀의 규칙). 게시는 남이 보는 범위를 바꾸는 일이다.
SIMULATION_PUBLISHED = "simulation.published"
SIMULATION_UNPUBLISHED = "simulation.unpublished"
STUDY_PUBLISHED = "study.published"
STUDY_UNPUBLISHED = "study.unpublished"


def _require_study_owner(user: User, points: list[Simulation]) -> None:
    """스터디를 바꾸는 일은 **그 점들을 건 사람이나 시스템 관리자만.** 실패한 점을 다른 사람이
    다시 가져오면 주인이 섞인다 — 한 점이라도 내 것이면 된다(바꾸는 것은 내 점뿐이다)."""
    if user.is_system_admin or any(one.requested_by_id == user.id for one in points):
        return
    raise Forbidden(
        code("SIMULATIONS", 8),
        "건 사람이나 시스템 관리자만 할 수 있습니다 — 게시된 결과는 읽기만 합니다.",
    )


def _already_imported(db: Session, user: User, existing: Simulation) -> str:
    """「이미 가져온 점」 — **남의 게시 전 작업이면 누구 것인지 말한다.** 안 그러면 보이지도
    않는 작업 때문에 막히고, 사람은 그것을 찾을 길이 없다."""
    if (
        user.is_system_admin
        or existing.requested_by_id == user.id
        or existing.published_at is not None
    ):
        return "이미 가져온 점입니다. 다시 돌리려면 그 작업에서 재시도하세요."
    owner = _user_name(db, existing.requested_by_id) or "다른 사람"
    return (
        f"{owner} 님이 이미 가져온 점입니다 — 게시하면 보입니다. 같은 해석을 두 번 돌리지 "
        "않습니다."
    )


def _publish_group(db: Session, user: User, original: Simulation) -> list[Simulation]:
    """작업과 그 메시 수렴 수준들 — 함께 게시 · 해제한다(판정이 원래 작업의 것이다)."""
    return _levels_of(db, user, original)


def publish(db: Session, *, user: User, simulation_id: uuid.UUID) -> Simulation:
    """끝난 작업을 **게시한다** — 누구나 본다(읽기만). 메시 수렴 수준도 함께. 이미 게시돼
    있으면 그대로 둔다."""
    simulation = get_visible(db, user=user, simulation_id=simulation_id)
    original = _original_of(db, user, simulation)
    _require_owner(user, original)
    if original.status != "done":
        raise AppError(
            code("SIMULATIONS", 34),
            "끝난 작업만 게시할 수 있습니다 — 실패하거나 도는 중인 결과는 남이 믿고 쓸 수 "
            "없습니다.",
            status=409,
            details={"status": original.status},
        )
    now = _now()
    changed = [
        one
        for one in _publish_group(db, user, original)
        if one.status == "done" and one.published_at is None
    ]
    for one in changed:
        one.published_at = now
        one.published_by_id = user.id
    if changed:
        audit.record(
            db,
            action=SIMULATION_PUBLISHED,
            actor=user,
            target_table="simulations",
            target_id=original.id,
            target_label=original.name,
            workspace_id=original.owner_workspace_id,
            changes={"jobs": len(changed)},
        )
    db.commit()
    db.refresh(simulation)
    return simulation


def unpublish(db: Session, *, user: User, simulation_id: uuid.UUID) -> Simulation:
    """게시를 **해제한다** — 다시 건 사람과 시스템 관리자만 본다. 메시 수렴 수준도 함께."""
    simulation = get_visible(db, user=user, simulation_id=simulation_id)
    original = _original_of(db, user, simulation)
    _require_owner(user, original)
    changed = [one for one in _publish_group(db, user, original) if one.published_at]
    for one in changed:
        one.published_at = None
        one.published_by_id = None
    if changed:
        audit.record(
            db,
            action=SIMULATION_UNPUBLISHED,
            actor=user,
            target_table="simulations",
            target_id=original.id,
            target_label=original.name,
            workspace_id=original.owner_workspace_id,
            changes={"jobs": len(changed)},
        )
    db.commit()
    db.refresh(simulation)
    return simulation


def _my_points(user: User, points: list[Simulation]) -> list[Simulation]:
    return [one for one in points if user.is_system_admin or one.requested_by_id == user.id]


def publish_study(db: Session, *, user: User, study_id: str) -> dict[str, int]:
    """스터디의 **끝난 설계점을 모두 게시한다**(내가 건 점만 — 시스템 관리자는 전부). 메시
    수렴 수준도 함께. 아직 도는 점은 끝난 뒤 다시 게시한다."""
    points = _study_points(db, user, study_id)
    if not points:
        raise NotFound(code("SIMULATIONS", 16), "그 DOE 를 찾을 수 없습니다.")
    _require_study_owner(user, points)
    done = [one for one in _my_points(user, points) if one.status == "done"]
    if not done:
        raise AppError(
            code("SIMULATIONS", 34),
            "끝난 설계점이 없어 게시할 것이 없습니다.",
            status=409,
        )
    now = _now()
    changed = [
        one
        for point in done
        for one in _publish_group(db, user, point)
        if one.status == "done" and one.published_at is None
    ]
    for one in changed:
        one.published_at = now
        one.published_by_id = user.id
    if changed:
        audit.record(
            db,
            action=STUDY_PUBLISHED,
            actor=user,
            target_table="simulations",
            target_id=None,
            target_label=str(points[0].source_meta.get("study_name") or study_id),
            workspace_id=points[0].owner_workspace_id,
            changes={"study_id": study_id, "jobs": len(changed)},
        )
    db.commit()
    return {"points": len(done), "jobs": len(changed)}


def publish_auto_run(db: Session, *, actor: User | None, run_id: uuid.UUID, label: str) -> int:
    """**자동 실행이 끝나면 그 실행의 끝난 작업을 게시한다**(ADR 0008 의 예외 · ADR 0018,
    사용자 결정 D3 — 2026-12-19). 자동 실행은 서비스 계정이 걸므로 게시하지 않으면 담당자가
    결과를 못 연다. 새 열람 규칙을 두지 않고 지금의 공개 규칙(`published_at`)을 그대로 탄다 —
    **끝난 작업만**(실패 · 취소는 남이 믿고 쓸 결과가 아니다), 메시 수렴 수준도 함께. 이미
    게시된 것은 그대로 둔다. 커밋은 부르는 쪽이 한다(실행의 「끝남」 표시와 한 번에)."""
    jobs = run_jobs(db, run_id)
    if not jobs:
        return 0
    owner = actor
    now = _now()
    changed: list[Simulation] = []
    for job in jobs:
        if job.status != "done":
            continue
        group = _publish_group(db, owner, job) if owner is not None else [job]
        changed.extend(
            one for one in group if one.status == "done" and one.published_at is None
        )
    for one in changed:
        one.published_at = now
        one.published_by_id = actor.id if actor is not None else None
    if changed:
        audit.record(
            db,
            action=STUDY_PUBLISHED,
            actor=actor,
            target_table="simulations",
            target_id=None,
            target_label=label,
            workspace_id=jobs[0].owner_workspace_id,
            changes={
                "study_id": str(jobs[0].source_meta.get("study_id") or ""),
                "jobs": len(changed),
                AUTO_RUN_KEY: str(run_id),
            },
        )
    return len(changed)


def unpublish_study(db: Session, *, user: User, study_id: str) -> dict[str, int]:
    """스터디의 게시를 **해제한다**(내가 건 점만 — 시스템 관리자는 전부)."""
    points = _study_points(db, user, study_id)
    if not points:
        raise NotFound(code("SIMULATIONS", 16), "그 DOE 를 찾을 수 없습니다.")
    _require_study_owner(user, points)
    mine = _my_points(user, points)
    changed = [
        one for point in mine for one in _publish_group(db, user, point) if one.published_at
    ]
    for one in changed:
        one.published_at = None
        one.published_by_id = None
    if changed:
        audit.record(
            db,
            action=STUDY_UNPUBLISHED,
            actor=user,
            target_table="simulations",
            target_id=None,
            target_label=str(points[0].source_meta.get("study_name") or study_id),
            workspace_id=points[0].owner_workspace_id,
            changes={"study_id": study_id, "jobs": len(changed)},
        )
    db.commit()
    return {"points": len(mine), "jobs": len(changed)}


# --- 공통 화면에 등록하는 것 ----------------------------------------------------


def stats(db: Session) -> list[extensions.StatItem]:
    total = db.scalar(
        select(func.count()).select_from(Simulation).where(Simulation.deleted_at.is_(None))
    )
    # **작업 폴더가 얼마나 찼는지 보이게 한다.** 한 건이 수십 MB 라 DOE 몇 벌이면 GB 가 된다 —
    # 디스크가 차면 앱만이 아니라 DB 도 함께 멈춘다.
    megabytes = cleanup.folder_bytes(work_root()) // (1024 * 1024)
    return [
        extensions.StatItem(label="해석 작업", count=int(total or 0)),
        extensions.StatItem(label="작업 폴더(MB)", count=int(megabytes)),
    ]


def maintenance(db: Session, viewer: User) -> list[extensions.MaintenanceItem]:
    """홈의 「남은 일」 — 실패한 작업. 사람이 봐야 하는 것은 그것뿐이다(도는 것은 기다리면
    된다)."""
    failed = db.scalar(
        select(func.count())
        .select_from(Simulation)
        .where(
            Simulation.deleted_at.is_(None),
            Simulation.status == "failed",
            # 다시 가져와 대신한 작업이 있는 옛 시도는 「남은 일」 이 아니다.
            Simulation.source_meta["superseded_by"].astext.is_(None),
            # 남의 실패는 내 「남은 일」 이 아니다 — 시스템 관리자는 전부.
            true() if viewer.is_system_admin else Simulation.requested_by_id == viewer.id,
        )
    )
    count = int(failed or 0)
    if count == 0:
        return []
    return [
        extensions.MaintenanceItem(
            key="simulations_failed",
            label="실패한 해석 작업",
            count=count,
            # 목록은 「내 작업」 이 기본이다 — 시스템 관리자의 수는 모두의 실패라 「전체」 로
            # 연다.
            link="/simulations?status=failed"
            + ("&scope=all" if viewer.is_system_admin else ""),
            severity="warning",
        )
    ]


def _move(db: Session, source: uuid.UUID, target: uuid.UUID) -> int:
    done = db.execute(
        update(Simulation)
        .where(Simulation.owner_workspace_id == source)
        .values(owner_workspace_id=target)
    )
    return extensions.rows_changed(done)


def _count_of(db: Session, workspace_id: uuid.UUID) -> int:
    return int(
        db.scalar(
            select(func.count())
            .select_from(Simulation)
            .where(Simulation.owner_workspace_id == workspace_id)
        )
        or 0
    )


def _measurements_of(db: Session, workspace_id: uuid.UUID) -> int:
    """그 부서 꼬리표의 실측 — **지운 것(`deleted_at`)도 센다.** 행이 남아 있으면 외래키는
    그대로 붙든다(사람 눈에 안 보이는 것과 DB 가 놓아 주는 것은 다른 일이다)."""
    return int(
        db.scalar(
            select(func.count())
            .select_from(SimulationMeasurement)
            .where(SimulationMeasurement.owner_workspace_id == workspace_id)
        )
        or 0
    )


def _move_measurements(db: Session, source: uuid.UUID, target: uuid.UUID) -> int:
    done = db.execute(
        update(SimulationMeasurement)
        .where(SimulationMeasurement.owner_workspace_id == source)
        .values(owner_workspace_id=target)
    )
    return extensions.rows_changed(done)


def workspace_content(
    db: Session, workspace_id: uuid.UUID
) -> list[extensions.WorkspaceContent]:
    """통폐합 때 옮길 것 — 해석 작업과 **실측**. 실측의 소유 부서는 올릴 때 작업 · 스터디의
    것을 베낀 꼬리표라 작업을 옮겨도 따라가지 않는다 — 따로 옮기지 않으면 그 부서는 실측에
    붙들려 지울 수 없다(`workspace_reference`)."""
    return [
        extensions.WorkspaceContent(
            kind="simulations",
            label="해석 작업",
            count=_count_of(db, workspace_id),
            move=_move,
        ),
        extensions.WorkspaceContent(
            kind="simulation_measurements",
            label="실측",
            count=_measurements_of(db, workspace_id),
            move=_move_measurements,
        ),
    ]


def workspace_reference(
    db: Session, workspace_id: uuid.UUID
) -> list[extensions.WorkspaceReference]:
    """FK 가 RESTRICT 라 DB 가 거부한다 — blocks_delete 를 False 로 두면 화면은 지울 수 있다고
    말하고 서버가 500 을 낸다.

    **실측(`simulation_measurements`)도 RESTRICT 다** — 빠져 있던 동안 실측이 남은 부서(작업만
    자료 이동으로 넘긴 부서)를 지우면 확인 창은 막는 것이 없다고 하고 삭제는 500 이었다(SP ADR
    0123 F11 과 같은 결함 — SimEngBay 몫)."""
    return [
        extensions.WorkspaceReference(
            table="simulations",
            label="해석 작업",
            count=_count_of(db, workspace_id),
            blocks_delete=True,
        ),
        extensions.WorkspaceReference(
            table="simulation_measurements",
            label="실측",
            count=_measurements_of(db, workspace_id),
            blocks_delete=True,
        ),
    ]


def is_final(status: str) -> bool:
    return status in FINAL_STATUSES
