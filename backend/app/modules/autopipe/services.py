"""자동 파이프라인(ADR 0018) — 엔진(HWAX 포털)이 부르는 다섯과 profile 관리.

**부르는 방향은 `autopipe → simulations` 하나다.** 폴더 읽기 · 걸 점 고르기 · 가져오기 ·
스터디 표 · 분석은 사람이 쓰는 것과 **같은 함수**를 부른다(`plan_doe` · `import_doe` ·
`study_of_jobs` · `analyze`). 두 벌로 두면 「확인에서는 된다던 점이 걸 때 빠지는」 일과
「화면과 자동 결과가 다른」 일이 생긴다(규격 SB-AP2 · SB-AP5).

**읽기 셋(`check` · `status` · `result`)은 아무것도 쓰지 않는다**(계약 4절 시험 2 — DB · 큐 ·
파일, 감사 · 접근 로그 포함). 실행이 끝난 뒤의 게시(사용자 결정 D3)는 데이터 워커의 차례
(`finish_runs`)와 가져오기 작업의 끝에서만 한다.

바뀔 수 있는 결정(판정 규칙 · 범위 · 낱말 · 칸 이름)은 `policy.py`, 설치마다 다른 값(서비스
계정 이메일 · 전용 부서)은 설정(`AUTOPIPE_*`)에 있다.
"""

from __future__ import annotations

import hashlib
import json
import logging
import math
import re
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import quote

from sqlalchemy import ColumnElement, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app import version as app_version
from app.config import Settings, get_settings
from app.core.doe.folder import MANIFEST, STUDY
from app.modules.accounts.models import User
from app.modules.auth import delegation
from app.modules.autopipe import policy
from app.modules.autopipe.models import AutoProfile, AutoProfileVersion, AutoRun
from app.modules.autopipe.policy import Verdict
from app.modules.autopipe.schemas import (
    ArtifactRefOut,
    AutoAdminCheckIn,
    AutoAdminCheckOut,
    AutoAdminSkipOut,
    AutoCatalogOut,
    AutoCheckIn,
    AutoCheckOut,
    AutoMetricOut,
    AutoProfileChangeOut,
    AutoProfileEntryOut,
    AutoProfileHistoryOut,
    AutoProfileIn,
    AutoProfileOut,
    AutoProfilePatch,
    AutoProfileVersionOut,
    AutoResultOut,
    AutoRunRowOut,
    AutoSetupOut,
    AutoStatusOut,
    AutoSubmitIn,
    AutoSubmitOut,
    Criterion,
    InputOut,
    MissingOut,
    Objective,
)
from app.modules.jobs import services as jobs_services
from app.modules.jobs.models import Job
from app.modules.simulations import analysis as study_analysis
from app.modules.simulations import services as simulations_services
from app.modules.simulations.models import (
    FINAL_STATUSES,
    Simulation,
    StudyFrequencyRequirement,
)
from app.modules.simulations.schemas import AnalysisColumnOut, StudyAnalysisOut, StudyOut
from app.modules.workspaces.models import Workspace
from app.shared import audit
from app.shared.errors import AppError, Conflict, Forbidden, NotFound, code
from app.shared.permissions import membership_of
from app.shared.public_url import screen_base

log = logging.getLogger(__name__)

# --- 감사(과거형) ------------------------------------------------------------------------

PROFILE_CHANGED = "autopipe.profile_changed"
"""시스템 관리자가 자동 profile 을 만들었거나 고쳤다(새 판) — changes 에 판 · 내용 해시. 「이
기준은 누가 언제 바꿨나」 를 답하는 줄이다(판정이 그 기준으로 난다)."""
PROFILE_TOGGLED = "autopipe.profile_toggled"
"""시스템 관리자가 자동 profile 을 켰거나 껐다(사용자 결정 D5) — 켜면 엔진이 그 profile 로
서비스 계정 명의의 해석을 낼 수 있다."""

#: 폴더 · 설정 문제(박스의 일)로 읽는 가져오기 오류 — 그 밖의 가져오기 오류는 profile 의
#: 스펙 문제다(`input`).
_INFRA_CODES = frozenset(code("SIMULATIONS", n) for n in (14, 19, 20, 21))
#: STE 로 풀 수 없는 까닭(`simulations_services.ste_refusal`) — 설정 없음은 박스의 일(`infra`),
#: 사용 허용 없음은 시스템 관리자의 일(`permission`). 둘 다 이름은 `solve_on`.
_STE_CODES = frozenset(
    {simulations_services.STE_UNCONFIGURED, simulations_services.STE_FORBIDDEN}
)
#: 스터디 id 의 꼴 — 16진수(사이에 `-` 가 있어도 된다). 경로 · 이름은 받지 않는다(이름으로
#: 찾으면 엉뚱한 스터디를 건다, `simulations_services.doe_folders`).
_STUDY_ID = re.compile(r"[0-9A-Fa-f][0-9A-Fa-f-]{5,119}")
_FACTOR = "factor:"


def _now() -> datetime:
    return datetime.now(UTC)


def _iso(moment: datetime) -> str:
    """계약의 시각 — ISO 8601 UTC 초 단위(`2026-11-27T01:02:03Z`)."""
    return moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _clip(text: str, limit: int = policy.NOTE_CHARS) -> str:
    return text if len(text) <= limit else text[: limit - 1] + "…"


def _point_label(number: int, case: str | None = None) -> str:
    return f"p{number:04d}" + (f"[{case}]" if case else "")


def _reason(word: str, **extra: Any) -> dict[str, Any]:
    """오류의 `details` — MCP 가 `reason` 을 계약의 낱말(`error`)로 싣는다."""
    return {"reason": word, **extra}


# --- 서비스 계정(규격 3.5) ----------------------------------------------------------------


@dataclass(frozen=True)
class ServiceAccount:
    """설정이 가리키는 서비스 계정과 전용 부서 — 무엇이 빠졌는지까지."""

    email: str
    slug: str
    user: User | None
    workspace: Workspace | None
    problems: tuple[str, ...]

    @property
    def usable(self) -> bool:
        """작업을 걸 수 있나 — 승인된 활성 계정 · 관리자 아님 · 전용 부서의 구성원."""
        return self.user is not None and self.workspace is not None and not self.problems


def service_account(db: Session, settings: Settings | None = None) -> ServiceAccount:
    """서비스 계정을 찾고 **빠진 것을 말한다.** 앱은 계정도 부서도 만들지 않는다 — 운영자가
    미리 만들어 승인하고 부서에 넣는다(ADR 0018 의 운영 절차). 자동 가입이 없는 것은 위임
    (ADR 0009)과 같다."""
    settings = settings or get_settings()
    email = policy.service_email(settings)
    slug = policy.workspace_slug(settings)
    problems: list[str] = []
    user: User | None = None
    if not email:
        problems.append("서비스 계정 이메일이 설정되지 않았습니다(AUTOPIPE_SERVICE_EMAIL).")
    else:
        user = db.scalar(select(User).where(User.email == email))
        if user is None:
            problems.append(
                f"서비스 계정({email})이 없습니다 — 운영자가 계정을 만들어 승인해야 합니다."
            )
        elif user.deleted_at is not None:
            problems.append(f"서비스 계정({email})이 삭제됐습니다.")
        elif user.status != "active":
            problems.append(f"서비스 계정({email})이 활성 상태가 아닙니다({user.status}).")
        elif user.is_system_admin:
            # 규격 3.5 — 이 일 때문에 시스템 관리자 권한을 주지 않는다. 관리자면 남의 게시 전
            # 작업까지 보고 고칠 수 있어, 자동 실행의 「자기 작업만」 이 무너진다.
            problems.append(
                f"서비스 계정({email})이 시스템 관리자입니다 — 관리자 권한을 해제해야 합니다."
            )
    workspace = db.scalar(select(Workspace).where(Workspace.slug == slug)) if slug else None
    if workspace is None:
        problems.append(
            f"전용 부서({slug or '빈 값'})가 없습니다 — 운영자가 부서를 만들어야 합니다."
        )
    elif not workspace.is_active:
        problems.append(f"전용 부서({slug})가 보관돼 있습니다.")
    elif user is not None and (
        membership_of(db, workspace_id=workspace.id, user_id=user.id) is None
    ):
        problems.append(f"서비스 계정이 전용 부서({slug})의 구성원이 아닙니다.")
    return ServiceAccount(email, slug, user, workspace, tuple(problems))


def setup(db: Session) -> AutoSetupOut:
    """시스템 관리자의 진단 — `service_identity` 가 왜 거짓인지."""
    settings = get_settings()
    account = service_account(db, settings)
    problems = list(account.problems)
    if not delegation.enabled(settings):
        problems.append(
            "게이트웨이 위임이 꺼져 있습니다(HEAX_SSO_SECRET) — 서비스 신원이 닿을 길이 "
            "없습니다."
        )
    return AutoSetupOut(
        service_email=account.email,
        workspace_slug=account.slug,
        service_identity=not problems,
        problems=problems,
    )


def _is_service(user: User, settings: Settings) -> bool:
    return policy.is_service_email(user.email, settings)


def _require_reader(user: User, settings: Settings) -> None:
    """실행을 읽는 것(`status` · `result`) — 서비스 계정과 시스템 관리자."""
    if _is_service(user, settings) or user.is_system_admin:
        return
    raise Forbidden(
        code("AUTOPIPE", 2),
        "자동 실행은 자동 파이프라인의 서비스 계정과 시스템 관리자만 봅니다.",
        details=_reason("permission"),
    )


# --- profile(SB-AP1) — 시스템 관리자 -------------------------------------------------------


def content_hash(
    spec: dict[str, Any], criteria: list[dict[str, Any]], objective: dict[str, Any] | None
) -> str:
    """profile 내용 해시 — 스펙 · 기준 · 목표의 **정규 JSON**(열쇠 차례 · 공백 없음 · 글자
    그대로) 의 sha256. 제목 · 비용은 넣지 않는다(결과를 바꾸지 않는다)."""
    canonical = json.dumps(
        {"spec": spec, "criteria": criteria, "objective": objective},
        sort_keys=True,
        ensure_ascii=False,
        separators=(",", ":"),
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _unit_key(unit: str) -> str:
    """단위 견주기 — 앞뒤 공백을 떼고, 무차원은 빈 글자로."""
    found = unit.strip()
    return "" if found == policy.DIMENSIONLESS_UNIT else found


def _possible_units(column: str) -> set[str]:
    """어느 레시피에서든 이 열이 날 때의 단위들 — 스펙의 레시피는 CAD 가 덮어쓸 수 있어(다물체
    케이스) 저장할 때는 꼴만 본다. 실제 레시피와 맞는지는 `auto_check` 가 본다."""
    found: set[str] = set()
    for recipe in study_analysis.RESULT_SHAPES:
        unit = study_analysis.result_unit(recipe, column)
        if unit is not None:
            found.add(unit)
    return found


def _bad(message: str) -> AppError:
    return AppError(code("AUTOPIPE", 8), message, status=400, details=_reason("bad_request"))


def _validated(
    spec: dict[str, Any], criteria: list[Criterion], objective: Objective | None
) -> tuple[list[dict[str, Any]], dict[str, Any] | None]:
    """저장해도 되나 — 스펙은 작업을 걸 때와 같은 검사, 기준 · 목표의 열은 `study_analyze` 의
    열쇠 꼴과 단위. **출처 없는 기준은 스키마가 이미 막았다**(`Criterion.source`)."""
    simulations_services.validate_spec(spec)
    for one in criteria:
        if one.column.startswith(_FACTOR):
            if not one.column[len(_FACTOR) :].strip():
                raise _bad(f"설계 변수 열의 이름이 비었습니다: {one.column!r}")
        else:
            units = _possible_units(one.column)
            if not units:
                raise _bad(
                    f"「{one.column}」 은 study_analyze 의 열이 아닙니다 — 결과 열(mode:1 · "
                    "first_elastic_hz · max_mm · max_mpa · probe:<이름> …)이나 "
                    "factor:<변수>를 씁니다."
                )
            if _unit_key(one.unit) not in {_unit_key(unit) for unit in units}:
                shown = ", ".join(sorted(unit or policy.DIMENSIONLESS_UNIT for unit in units))
                raise _bad(
                    f"「{one.column}」 의 단위는 {shown} 입니다(받은 값: {one.unit!r})."
                )
        if isinstance(one.value, str) and one.op != "=":
            raise _bad(f"「{one.column}」 — 크기를 견주는 비교의 값은 숫자여야 합니다.")
    if (
        objective is not None
        and not objective.column.startswith(_FACTOR)
        and not _possible_units(objective.column)
    ):
        raise _bad(f"목표 「{objective.column}」 은 study_analyze 의 열이 아닙니다.")
    return (
        [one.model_dump(mode="json") for one in criteria],
        objective.model_dump(mode="json") if objective is not None else None,
    )


def _profile(db: Session, slug: str, *, lock: bool = False) -> AutoProfile:
    query = select(AutoProfile).where(AutoProfile.slug == slug)
    found = db.scalar(query.with_for_update() if lock else query)
    if found is None:
        raise NotFound(
            code("AUTOPIPE", 6),
            f"자동 profile 을 찾을 수 없습니다: {slug}",
            details=_reason("not_found"),
        )
    return found


def _current(db: Session, profile: AutoProfile) -> AutoProfileVersion:
    found = db.scalar(
        select(AutoProfileVersion).where(
            AutoProfileVersion.profile_id == profile.id,
            AutoProfileVersion.version == profile.current_version,
        )
    )
    if found is None:  # pragma: no cover - 만들 때 · 고칠 때 판을 함께 넣는다
        raise NotFound(code("AUTOPIPE", 6), f"profile {profile.slug} 의 판이 없습니다.")
    return found


def _version_out(version: AutoProfileVersion) -> AutoProfileVersionOut:
    return AutoProfileVersionOut(
        version=version.version,
        spec=version.spec,
        criteria=list(version.criteria or []),
        objective=version.objective,
        content_sha256=version.content_sha256,
        created_at=version.created_at,
    )


def _profile_out(db: Session, profile: AutoProfile) -> AutoProfileOut:
    return AutoProfileOut(
        id=profile.id,
        slug=profile.slug,
        title=profile.title,
        enabled=profile.enabled,
        version=profile.current_version,
        cost=profile.cost,
        current=_version_out(_current(db, profile)),
        created_at=profile.created_at,
        updated_at=profile.updated_at,
    )


def list_profiles(db: Session) -> list[AutoProfileOut]:
    rows = db.scalars(select(AutoProfile).order_by(AutoProfile.slug))
    return [_profile_out(db, one) for one in rows]


def create_profile(db: Session, *, actor: User, body: AutoProfileIn) -> AutoProfileOut:
    """새 profile — **꺼진 채로**(사용자 결정 D5, 켜는 것은 따로)."""
    if db.scalar(select(AutoProfile.id).where(AutoProfile.slug == body.slug)) is not None:
        raise Conflict(
            code("AUTOPIPE", 7),
            f"같은 이름의 자동 profile 이 이미 있습니다: {body.slug}",
            details=_reason("conflict"),
        )
    criteria, objective = _validated(body.spec, body.criteria, body.objective)
    digest = content_hash(body.spec, criteria, objective)
    profile = AutoProfile(
        slug=body.slug,
        title=body.title,
        enabled=False,
        current_version=1,
        cost=body.cost,
        created_by_id=actor.id,
    )
    db.add(profile)
    try:
        db.flush()
    except IntegrityError as clash:  # 같은 때 같은 이름을 둘이 만들었다
        db.rollback()
        raise Conflict(
            code("AUTOPIPE", 7),
            f"같은 이름의 자동 profile 이 이미 있습니다: {body.slug}",
            details=_reason("conflict"),
        ) from clash
    db.add(
        AutoProfileVersion(
            profile_id=profile.id,
            version=1,
            spec=body.spec,
            criteria=criteria,
            objective=objective,
            content_sha256=digest,
            created_by_id=actor.id,
        )
    )
    audit.record(
        db,
        action=PROFILE_CHANGED,
        actor=actor,
        target_table="autopipe_profiles",
        target_id=profile.id,
        target_label=profile.slug,
        changes={"version": 1, "content_sha256": digest, "made": True},
    )
    db.commit()
    db.refresh(profile)
    return _profile_out(db, profile)


def update_profile(
    db: Session, *, actor: User, slug: str, body: AutoProfilePatch
) -> AutoProfileOut:
    """고친다 — 스펙 · 기준 · 목표가 바뀌면 **새 판**(이미 낸 실행은 옛 판을 가리킨다).

    제목 · 비용만 바뀌면 판을 올리지 않는다 — 판이 오르면 엔진의 입력 지문(`<slug>@<판>`)이
    바뀌어, 결과가 같을 것을 다시 돌린다. 무엇을 바꿨든 감사에 남긴다."""
    profile = _profile(db, slug, lock=True)
    current = _current(db, profile)
    given = body.model_dump(exclude_unset=True)
    spec = body.spec if body.spec is not None else current.spec
    if "criteria" in given and body.criteria is not None:
        criteria_in = body.criteria
    else:
        criteria_in = [Criterion.model_validate(one) for one in current.criteria or []]
    if "objective" in given:
        objective_in = body.objective
    else:
        objective_in = (
            Objective.model_validate(current.objective) if current.objective else None
        )
    criteria, objective = _validated(spec, criteria_in, objective_in)
    digest = content_hash(spec, criteria, objective)
    changes: dict[str, Any] = {}
    if body.title is not None and body.title != profile.title:
        profile.title = body.title
        changes["title"] = body.title
    if "cost" in given and body.cost != profile.cost:
        profile.cost = body.cost
        changes["cost"] = body.cost
    if digest != current.content_sha256:
        profile.current_version = current.version + 1
        db.add(
            AutoProfileVersion(
                profile_id=profile.id,
                version=profile.current_version,
                spec=spec,
                criteria=criteria,
                objective=objective,
                content_sha256=digest,
                created_by_id=actor.id,
            )
        )
        changes.update(
            version=profile.current_version, content_sha256=digest, previous=current.version
        )
    if changes:
        audit.record(
            db,
            action=PROFILE_CHANGED,
            actor=actor,
            target_table="autopipe_profiles",
            target_id=profile.id,
            target_label=profile.slug,
            changes=changes,
        )
    db.commit()
    db.refresh(profile)
    return _profile_out(db, profile)


def set_enabled(db: Session, *, actor: User, slug: str, enabled: bool) -> AutoProfileOut:
    """켜기 · 끄기 — 켠 것만 `auto_profiles` 에 나온다(D5). 끄면 새 제출은 막히고(`auto_check`
    가 `input`), 이미 낸 실행은 그대로 돈다."""
    profile = _profile(db, slug, lock=True)
    if profile.enabled != enabled:
        profile.enabled = enabled
        audit.record(
            db,
            action=PROFILE_TOGGLED,
            actor=actor,
            target_table="autopipe_profiles",
            target_id=profile.id,
            target_label=profile.slug,
            changes={"enabled": enabled, "version": profile.current_version},
        )
    db.commit()
    db.refresh(profile)
    return _profile_out(db, profile)


#: 판의 내용 — 판 기록이 이 차례로 견준다(내용 해시가 덮는 셋과 같다 — `content_hash`).
_VERSIONED = ("spec", "criteria", "objective")


def _same(before: Any, after: Any) -> bool:
    """값이 **글자까지** 같은가 — `5` 와 `5.0` 도 다르다(내용 해시도 그렇게 센다)."""
    return json.dumps(before, sort_keys=True, ensure_ascii=False) == json.dumps(
        after, sort_keys=True, ensure_ascii=False
    )


def _changes(before: Any, after: Any, path: str) -> list[AutoProfileChangeOut]:
    """앞 판 → 이 판에서 바뀐 칸. 사전은 열쇠마다(이름 차례), 목록은 자리마다 내려가고, 그
    밖의 값은 글자 그대로 견준다(`_same`). 없던 것이 생기면 「추가」, 있던 것이 없어지면
    「삭제」."""
    if isinstance(before, dict) and isinstance(after, dict):
        found: list[AutoProfileChangeOut] = []
        for key in sorted({*before, *after}, key=str):
            where = f"{path}.{key}"
            if key not in after:
                found.append(
                    AutoProfileChangeOut(path=where, change="removed", before=before[key])
                )
            elif key not in before:
                found.append(
                    AutoProfileChangeOut(path=where, change="added", after=after[key])
                )
            else:
                found.extend(_changes(before[key], after[key], where))
        return found
    if isinstance(before, list) and isinstance(after, list):
        found = []
        for index in range(max(len(before), len(after))):
            where = f"{path}[{index}]"
            if index >= len(after):
                found.append(
                    AutoProfileChangeOut(path=where, change="removed", before=before[index])
                )
            elif index >= len(before):
                found.append(
                    AutoProfileChangeOut(path=where, change="added", after=after[index])
                )
            else:
                found.extend(_changes(before[index], after[index], where))
        return found
    if _same(before, after):
        return []
    if before is None:
        return [AutoProfileChangeOut(path=path, change="added", after=after)]
    if after is None:
        return [AutoProfileChangeOut(path=path, change="removed", before=before)]
    return [AutoProfileChangeOut(path=path, change="changed", before=before, after=after)]


def profile_versions(db: Session, slug: str) -> list[AutoProfileHistoryOut]:
    """판 기록 — 판마다 내용 · 만든 때 · 만든 사람과 **앞 판에서 바뀐 칸**(새 판부터).

    판은 스펙 · 기준 · 목표가 바뀔 때만 선다 — 제목 · 비용의 수정은 여기 없고 감사
    (`autopipe.profile_changed`)에 남는다. 바뀐 칸은 서버가 셈한다(화면에 같은 셈을 한 벌
    더 두지 않는다)."""
    profile = _profile(db, slug)
    rows = db.execute(
        select(AutoProfileVersion, User.display_name)
        .outerjoin(User, User.id == AutoProfileVersion.created_by_id)
        .where(AutoProfileVersion.profile_id == profile.id)
        .order_by(AutoProfileVersion.version)
    ).all()
    out: list[AutoProfileHistoryOut] = []
    previous: AutoProfileVersion | None = None
    for version, name in rows:
        changes: list[AutoProfileChangeOut] = []
        if previous is not None:
            for key in _VERSIONED:
                changes.extend(_changes(getattr(previous, key), getattr(version, key), key))
        out.append(
            AutoProfileHistoryOut(
                **_version_out(version).model_dump(), created_by_name=name, changes=changes
            )
        )
        previous = version
    out.reverse()
    return out


# --- auto_profiles ----------------------------------------------------------------------


def _criteria_source(criteria: list[dict[str, Any]]) -> str | None:
    sources = [str(one.get("source") or "") for one in criteria]
    unique = [one for one in dict.fromkeys(sources) if one]
    return " · ".join(unique) if unique else None


def catalog(db: Session) -> AutoCatalogOut:
    """`auto_profiles` — 켠 profile 과, 서비스 신원을 받을 수 있나.

    `service_identity` 는 **서비스 계정이 실제로 일을 낼 수 있을 때만** 참이다: 설정에 이메일이
    있고, 그 계정이 승인된 활성 계정이고, 시스템 관리자가 아니고, 전용 부서의 구성원이고,
    게이트웨이 위임이 켜져 있다(ADR 0018). 하나라도 빠지면 거짓 — 엔진이 이 단계를 `blocked` 로
    세운다(계약 0.2)."""
    settings = get_settings()
    account = service_account(db, settings)
    rows = db.scalars(
        select(AutoProfile).where(AutoProfile.enabled.is_(True)).order_by(AutoProfile.slug)
    )
    entries: list[AutoProfileEntryOut] = []
    for profile in rows:
        current = _current(db, profile)
        entries.append(
            AutoProfileEntryOut(
                id=profile.slug,
                title=profile.title,
                version=profile.current_version,
                inputs=[{"kind": policy.INPUT_STUDY_KIND, "required": True}],
                sync=False,
                criteria_source=_criteria_source(list(current.criteria or [])),
                outputs=["verdict", "metrics"],
                cost=profile.cost,
            )
        )
    return AutoCatalogOut(
        app_version=app_version.current() or app_version.UNKNOWN,
        service_identity=account.usable and delegation.enabled(settings),
        profiles=entries,
    )


# --- auto_check(SB-AP2) -----------------------------------------------------------------


@dataclass
class _Examined:
    """확인 한 번의 결과 — `check` 가 답으로, `submit` 이 실행 줄로, 관리 화면의 「이 과제로
    확인」(`admin_check`)이 걸릴 설계점까지 쓴다."""

    missing: list[MissingOut] = field(default_factory=list)
    inputs: list[InputOut] = field(default_factory=list)
    profile: AutoProfile | None = None
    version: AutoProfileVersion | None = None
    account: ServiceAccount | None = None
    study_id: str | None = None
    folder: Path | None = None
    folder_sha256: str | None = None
    plan: simulations_services.DoePlan | None = None
    """걸 점을 셈한 것(`plan_doe`) — 폴더를 읽었을 때만."""

    def lack(self, kind: str, name: str, why: str) -> None:
        self.missing.append(
            MissingOut.model_validate({"kind": kind, "name": name, "why": why})
        )


def folder_hash(folder: Path) -> str:
    """스터디 폴더의 내용 해시 — `study.json` 과 `manifest.csv` 의 바이트(110초 안에 싸게).

    CompCore 는 `manifest.csv` 를 **맨 나중에** 쓰고 거기 점마다 상태 · 파일 이름 · 오류가 든다
    — 다시 내보내면 바뀐다. 점 파일(STEP · JSON)까지 읽으면 200점에 수백 MB 다(ADR 0018)."""
    digest = hashlib.sha256()
    for name in (STUDY, MANIFEST):
        digest.update(name.encode("utf-8") + b"\0")
        digest.update((folder / name).read_bytes())
        digest.update(b"\0")
    return digest.hexdigest()


def _ste_lack(refused: AppError) -> tuple[str, str, str]:
    """STE 를 못 쓰는 까닭 → 빠진 것 한 줄(종류 · 이름 · 까닭)."""
    if refused.code == simulations_services.STE_FORBIDDEN:
        return (
            "permission",
            "solve_on",
            "STE 로 푸는 profile 인데 서비스 계정에 STE 사용이 허용되지 않았습니다 — 시스템 "
            "관리자가 관리 › 계정에서 그 계정의 STE 사용을 허용해야 합니다.",
        )
    return "infra", "solve_on", refused.message


def _upstream_study(upstream: dict[str, Any] | None) -> tuple[str | None, str]:
    """앞 단계 봉투들의 `artifacts` 에서 `compcore_study` 하나 → (스터디 id, 못 찾은 까닭)."""
    found: list[str] = []
    for envelope in (upstream or {}).values():
        artifacts = envelope.get("artifacts") if isinstance(envelope, dict) else None
        for artifact in artifacts if isinstance(artifacts, list) else []:
            if not isinstance(artifact, dict):
                continue
            if artifact.get("kind") != policy.UPSTREAM_STUDY_KIND:
                continue
            location = artifact.get("location")
            if isinstance(location, str) and location.strip():
                found.append(location.strip())
    unique = list(dict.fromkeys(found))
    if not unique:
        return None, (
            f"앞 단계(CompCore)의 결과 봉투에 {policy.UPSTREAM_STUDY_KIND} 가 없습니다 — "
            "규칙에서 이 단계가 형상 DOE 단계를 needs 로 가리켜야 합니다."
        )
    if len(unique) > 1:
        return None, (
            f"{policy.UPSTREAM_STUDY_KIND} 가 둘 이상입니다({', '.join(unique[:3])}) — 어느 "
            "스터디를 풀지 정할 수 없습니다."
        )
    if not _STUDY_ID.fullmatch(unique[0]):
        return None, f"{policy.UPSTREAM_STUDY_KIND} 의 location 이 스터디 id 가 아닙니다."
    return unique[0], ""


def _study_project(study_bytes: bytes) -> str | None:
    """CompCore 가 `study.json` 에 적은 자동 실행의 과제(`auto.subject.project`, 칸 이름은
    `policy`) — 칸이 없거나 못 읽으면 None(확인을 건너뛴다)."""
    try:
        data = json.loads(study_bytes.decode("utf-8-sig"))
    except (UnicodeDecodeError, ValueError):
        return None
    block = data.get(policy.COMPCORE_AUTO_BLOCK) if isinstance(data, dict) else None
    subject = block.get(policy.COMPCORE_AUTO_SUBJECT) if isinstance(block, dict) else None
    project = subject.get(policy.COMPCORE_AUTO_PROJECT) if isinstance(subject, dict) else None
    return project if isinstance(project, str) else None


def _taken_text(taken: list[simulations_services.TakenPoint]) -> str:
    shown: list[str] = []
    for one in taken[:5]:
        who = f"자동 실행 {one.auto_run}" if one.auto_run else (one.owner_name or "다른 사람")
        shown.append(f"{_point_label(one.number, one.case)}({who})")
    more = f" 외 {len(taken) - 5}개" if len(taken) > 5 else ""
    return ", ".join(shown) + more


def _skip_text(skipped: list[dict[str, Any]], limit: int = 3) -> str:
    shown = [
        f"{_point_label(int(one.get('number') or 0), one.get('case'))}: "
        f"{_clip(str(one.get('reason') or ''), 120)}"
        for one in skipped[:limit]
    ]
    more = f" 외 {len(skipped) - limit}개" if len(skipped) > limit else ""
    return "; ".join(shown) + more


def _skipped_rows(
    plan_skipped: list[Any], cad_failed: dict[int, str] | None = None
) -> list[dict[str, Any]]:
    """걸지 못한 점의 줄 — CompCore 가 형상을 못 만든 점(`cad_failed`)이면 표시를 남긴다. 결과
    셈이 그 점을 해석 대상에서 뺀다(`_unsolved`)."""
    rows: list[dict[str, Any]] = []
    for one in plan_skipped:
        row: dict[str, Any] = {
            "number": one.number,
            "case": one.case,
            "reason": one.skip_reason or "걸 수 없는 점",
        }
        if cad_failed is not None and one.number in cad_failed:
            row[policy.SKIPPED_CAD_FAILED] = True
        rows.append(row)
    return rows


def _examine(
    db: Session,
    caller: User,
    subject: dict[str, Any],
    profile_slug: str,
    upstream: dict[str, Any] | None,
    *,
    trial: bool = False,
) -> _Examined:
    """`auto_check` 의 몸 — **아무것도 쓰지 않는다**(폴더 · 점 파일 · DB 를 읽기만).

    `trial` 은 관리 화면의 「이 과제로 확인」 이다 — 비활성 profile 에서 멈추지 않고
    활성화했다고 보고 끝까지 판단한다(엔진의 길은 그 자리에서 「켜진 profile 이 아닙니다」 로
    멈춘다). 없는 profile 은 「없습니다」 로 말한다. 그 밖의 판단은 한 글자도 다르지 않다."""
    settings = get_settings()
    seen = _Examined()
    if not (_is_service(caller, settings) or caller.is_system_admin):
        seen.lack(
            "permission",
            "service_account",
            "자동 파이프라인의 서비스 계정과 시스템 관리자만 확인할 수 있습니다.",
        )
        return seen
    # **모르면 null 이다 — 짐작해 채우지 않는다**(계약 0.1). 엔진도 막지만 여기서도 말한다.
    # 과제 key 는 허브 `plm_task` 의 key(과제코드)다 — 받은 글자를 그대로 쓴다(사용자 확인
    # 2026-12-19, 규격 3.1 의 「과제명」 은 틀렸다).
    project = subject.get("project")
    if not isinstance(project, str) or not project.strip():
        seen.lack("project_key", "project", "과제 key(subject.project)가 없습니다.")
    # 개발 단계(`revision`)는 쓰지 않아 막지 않는다 — 받은 글자(null 도)를 결과에 그대로 돌려줄
    # 뿐이다. PLM 에는 개발 단계 칸이 없고(2026-12-19 확인), null 이면 엔진이 막는다(규격
    # 3.1). CompCore 도 막지 않는다.

    profile = db.scalar(select(AutoProfile).where(AutoProfile.slug == profile_slug))
    if profile is None and trial:
        seen.lack("input", "profile", f"자동 profile 이 없습니다: {profile_slug}")
        return seen
    if profile is None or not (profile.enabled or trial):
        seen.lack("input", "profile", f"켜진 자동 profile 이 아닙니다: {profile_slug}")
        return seen
    version = _current(db, profile)
    seen.profile, seen.version = profile, version
    profile_ref = InputOut(
        kind=policy.INPUT_PROFILE_KIND,
        ref=f"{profile.slug}@{version.version}",
        sha256=version.content_sha256,
    )
    seen.inputs.append(profile_ref)

    account = service_account(db, settings)
    seen.account = account
    if not account.usable:
        for problem in account.problems:
            seen.lack("permission", "service_account", problem)
        return seen
    assert account.user is not None
    if str(version.spec.get("solve_on") or "") == "ste":
        # **STE 는 서비스 계정에도 시스템 관리자가 허용했을 때만**(2026-12-20 사용자 결정 —
        # 관리 › 계정). 가져오기와 같은 판정(`ste_refusal`)이라 「확인에서는 된다던 것이 걸 때
        # 막히는」 일이 없다. 폴더를 보기 전에 말한다 — 폴더가 없어도 이 까닭은 보인다.
        refused = simulations_services.ste_refusal(db, account.user)
        if refused is not None:
            seen.lack(*_ste_lack(refused))

    study_id, why = _upstream_study(upstream)
    if study_id is None:
        seen.lack("input", policy.INPUT_STUDY_KIND, why)
        return seen
    seen.study_id = study_id
    try:
        folders = simulations_services.doe_folders(study_id)
    except AppError as failure:
        word = "infra" if failure.code in _INFRA_CODES else "input"
        seen.lack(word, "doe_folder", failure.message)
        return seen
    if not folders:
        seen.lack(
            "infra",
            "doe_folder",
            f"공유 폴더에서 스터디 {study_id} 의 폴더를 찾지 못했습니다 — CompCore 의 "
            "내보내기 · 공유 폴더 연결을 확인하세요.",
        )
        return seen
    if len(folders) > 1:
        seen.lack(
            "infra",
            "doe_folder",
            f"스터디 {study_id} 와 같은 id 의 폴더가 둘 이상입니다: "
            + ", ".join(one.name for one in folders[:3]),
        )
        return seen
    folder = folders[0]
    try:
        study_bytes = (folder / STUDY).read_bytes()
        digest = folder_hash(folder)
    except OSError as failure:
        seen.lack("infra", "doe_folder", f"스터디 폴더를 읽지 못했습니다: {failure}")
        return seen
    seen.folder, seen.folder_sha256 = folder, digest
    seen.inputs.insert(0, InputOut(kind=policy.INPUT_STUDY_KIND, ref=study_id, sha256=digest))

    try:
        plan = simulations_services.plan_doe(
            db, user=account.user, path_text=str(folder), spec_raw=version.spec
        )
    except AppError as failure:
        if failure.code in _STE_CODES:
            # 위에서 이미 말했으면 두 번 적지 않는다(같은 판정이다).
            if not any(one.name == "solve_on" for one in seen.missing):
                seen.lack(*_ste_lack(failure))
        elif failure.code in _INFRA_CODES:
            seen.lack("infra", "doe_folder", failure.message)
        else:
            seen.lack(
                "input", "profile", f"profile 의 스펙으로 걸 수 없습니다: {failure.message}"
            )
        return seen
    except OSError as failure:
        seen.lack("infra", "doe_folder", f"스터디 폴더를 읽지 못했습니다: {failure}")
        return seen
    seen.plan = plan

    stamped = _study_project(study_bytes)
    if stamped is not None and isinstance(project, str) and stamped != project:
        seen.lack(
            "input",
            policy.INPUT_STUDY_KIND,
            f"이 스터디는 과제 「{stamped}」 의 것입니다 — 받은 과제는 「{project}」 입니다.",
        )
    if plan.taken:
        # **남의 작업을 가져다 쓰지 않는다**(규격 SB-AP2) — 사람이든 다른 자동 실행이든 이미
        # 건 점이 있으면 이 스터디는 받지 않는다(한 스터디에 해석 단계 하나, 규격 SB-AP3).
        seen.lack(
            "input",
            policy.INPUT_STUDY_KIND,
            "이미 해석을 건 스터디입니다 — " + _taken_text(plan.taken),
        )
    if not plan.planned:
        rows = _skipped_rows(plan.skipped)
        seen.lack(
            "input",
            policy.INPUT_STUDY_KIND,
            "걸 수 있는 설계점이 없습니다" + (f" — {_skip_text(rows)}" if rows else ""),
        )
    criteria = [Criterion.model_validate(one) for one in version.criteria or []]
    objective = Objective.model_validate(version.objective) if version.objective else None
    cases = list(dict.fromkeys(one.case for one in plan.planned))
    if len(cases) > 1 and (criteria or objective):
        seen.lack(
            "input",
            policy.INPUT_STUDY_KIND,
            f"해석 케이스가 여럿({', '.join(cases)})인 스터디는 기준으로 판정하지 "
            "않습니다(1차) — 기준 없는 profile 을 쓰거나 CompCore 스터디의 케이스를 하나로 "
            "하세요.",
        )
    recipes = sorted({one.recipe for one in plan.planned})
    wanted: list[tuple[str, str | None]] = [(one.column, one.unit) for one in criteria]
    if objective is not None:
        wanted.append((objective.column, None))
    for column, unit in wanted:
        trouble = _column_problem(column, unit, recipes, plan.factors)
        if trouble:
            seen.lack("input", "criteria", trouble)
    return seen


def _column_problem(
    column: str, unit: str | None, recipes: list[str], factors: list[str]
) -> str | None:
    """기준 · 목표의 열이 **이 스터디에서 실제로 날 수 있나** — 다물체 케이스는 CAD 가 스펙의
    레시피 · 솔버를 덮어쓰므로 걸 작업의 레시피로 본다."""
    if column.startswith(_FACTOR):
        name = column[len(_FACTOR) :]
        if name not in factors:
            return f"스터디에 설계 변수 「{name}」 이 없습니다 — 있는 것: {', '.join(factors)}"
        return None
    for recipe in recipes:
        found = study_analysis.result_unit(recipe, column)
        if found is None:
            return f"이 스터디의 해석({recipe})에서는 「{column}」 열이 나지 않습니다."
        if unit is not None and _unit_key(unit) != _unit_key(found):
            return (
                f"「{column}」 의 단위는 {found or policy.DIMENSIONLESS_UNIT} 입니다(기준의 "
                f"단위: {unit!r})."
            )
    return None


def check(db: Session, *, caller: User, body: AutoCheckIn) -> AutoCheckOut:
    """`auto_check` — 내지 않고, 낸다면 무엇이 걸리고 무엇이 빠지나. **아무것도 쓰지
    않는다.**"""
    seen = _examine(db, caller, body.subject, body.profile, body.upstream)
    return AutoCheckOut(ready=not seen.missing, missing=seen.missing, inputs=seen.inputs)


# --- auto_submit(SB-AP3) ----------------------------------------------------------------


def _find_run(db: Session, idem_key: str) -> AutoRun | None:
    """같은 멱등 키의 실행 — 시험이 동시 호출을 흉내 내려고 바꿔 끼운다."""
    return db.scalar(select(AutoRun).where(AutoRun.idem_key == idem_key))


def submit(db: Session, *, caller: User, body: AutoSubmitIn) -> AutoSubmitOut:
    """`auto_submit` — 실행 줄을 **먼저** 만들고, 가져오기는 데이터 워커에 걸고 곧장 `queued`.

    점이 많으면 STEP 복사만으로 엔진의 110초를 넘는다(규격 SB-AP3). 같은 `idem_key` 면 그 줄을
    `created: false` 로 — 동시에 두 번 와도 `idem_key` 의 유일 색인이 하나만 남긴다(진 쪽은
    충돌을 잡아 이긴 줄을 돌려준다)."""
    settings = get_settings()
    if not _is_service(caller, settings):
        raise Forbidden(
            code("AUTOPIPE", 2),
            "자동 실행은 자동 파이프라인의 서비스 계정만 낼 수 있습니다.",
            details=_reason("permission"),
        )
    if not policy.IDEM_KEY.fullmatch(body.idem_key):
        raise AppError(
            code("AUTOPIPE", 1),
            "idem_key 는 64자 소문자 16진수여야 합니다.",
            status=400,
            details=_reason("bad_request"),
        )
    found = _find_run(db, body.idem_key)
    if found is not None:
        _resume(db, found, caller)
        return AutoSubmitOut(
            run_ref=str(found.id), state=_state(db, found).state, created=False
        )

    seen = _examine(db, caller, body.subject, body.profile, body.upstream)
    if seen.missing:
        raise AppError(
            code("AUTOPIPE", 3),
            "입력이 갖춰지지 않아 내지 않았습니다 — "
            + " ".join(_clip(one.why, 160) for one in seen.missing[:5]),
            status=409,
            details=_reason(
                "not_ready", missing=[one.model_dump(mode="json") for one in seen.missing]
            ),
        )
    assert seen.profile is not None and seen.version is not None
    assert seen.account is not None and seen.account.workspace is not None
    assert seen.study_id is not None and seen.folder_sha256 is not None
    run = AutoRun(
        idem_key=body.idem_key,
        subject=body.subject,
        profile_id=seen.profile.id,
        profile_slug=seen.profile.slug,
        profile_version_id=seen.version.id,
        study_id=seen.study_id,
        study_sha256=seen.folder_sha256,
        upstream=body.upstream,
        requested_by_id=caller.id,
        skipped=[],
    )
    db.add(run)
    try:
        db.flush()
    except IntegrityError:
        # **같은 키가 동시에 왔다** — 진 쪽이다. 이긴 줄이 커밋된 뒤에야 여기 닿는다(유일
        # 색인이 이긴 트랜잭션을 기다린다).
        db.rollback()
        winner = _find_run(db, body.idem_key)
        if winner is None:  # pragma: no cover - 이긴 쪽이 롤백했다
            raise
        return AutoSubmitOut(
            run_ref=str(winner.id), state=_state(db, winner).state, created=False
        )
    job = jobs_services.enqueue(
        db,
        kind=policy.IMPORT_JOB_KIND,
        params={"run_id": str(run.id)},
        user=caller,
        workspace_id=seen.account.workspace.id,
    )
    run.import_job_id = job.id
    db.commit()
    log.info(
        "자동 실행 접수: %s (profile %s 판 %d, 스터디 %s)",
        run.id,
        run.profile_slug,
        seen.version.version,
        run.study_id,
    )
    return AutoSubmitOut(run_ref=str(run.id), state="queued", created=True)


def _resume(db: Session, run: AutoRun, caller: User) -> None:
    """같은 키로 다시 왔는데 **가져오기가 끊겼으면 다시 건다**(실패 · 취소 · 기록이 정리됨).
    도는 중이거나 마쳤으면 그대로 둔다. 다시 도는 가져오기는 이 실행이 이미 건 점을 건너뛴다
    (`run_import`)."""
    if run.imported_at is not None:
        return
    job = db.get(Job, run.import_job_id) if run.import_job_id else None
    if job is not None and job.status not in ("failed", "cancelled"):
        return
    account = service_account(db)
    workspace_id = account.workspace.id if account.workspace is not None else None
    again = jobs_services.enqueue(
        db,
        kind=policy.IMPORT_JOB_KIND,
        params={"run_id": str(run.id)},
        user=caller,
        workspace_id=workspace_id,
    )
    run.import_job_id = again.id
    db.commit()
    log.info("자동 실행 %s 의 가져오기를 다시 걸었습니다", run.id)


def _key_of(simulation: Simulation) -> tuple[int, str]:
    meta = simulation.source_meta or {}
    return int(meta.get("point") or 0), str(meta.get("case") or "")


def run_import(
    db: Session,
    user: User,
    params: dict[str, Any],
    progress: Callable[[str, int, int], None],
) -> dict[str, Any]:
    """가져오기 작업의 몸(`jobs/kinds.py` 의 `autopipe_import`) — 서비스 계정 명의 · 전용 부서
    꼬리표 · 자동 실행 표시로 점마다 작업을 만든다(`import_doe` 그대로).

    **끊겼다 다시 돌면 이 실행이 이미 건 점은 건너뛴다**(`exclude`) — 「이미 가져온 점」 거절을
    성공으로 보는 것은 그 점이 **이 실행의 것일 때만**이다. 남이 그 사이 건 점은 걸지 않고
    까닭과 함께 적는다(결과의 notes)."""
    run = db.get(AutoRun, uuid.UUID(str(params.get("run_id"))))
    if run is None:
        raise NotFound(
            code("AUTOPIPE", 4), "자동 실행을 찾을 수 없습니다.", details=_reason("not_found")
        )
    if run.imported_at is not None:
        return {"run_ref": str(run.id), "created": 0, "skipped": len(run.skipped or [])}
    version = db.get(AutoProfileVersion, run.profile_version_id)
    assert version is not None  # 판은 지우지 않는다(RESTRICT)
    progress("스터디 폴더 찾기", 0, 0)
    folders = simulations_services.doe_folders(run.study_id)
    if len(folders) != 1:
        raise Conflict(
            code("AUTOPIPE", 10),
            f"스터디 {run.study_id} 의 폴더를 하나로 찾지 못했습니다({len(folders)}개).",
            details=_reason("infra"),
        )
    folder = folders[0]
    try:
        digest = folder_hash(folder)
    except OSError as failure:
        raise Conflict(
            code("AUTOPIPE", 10),
            f"스터디 폴더를 읽지 못했습니다: {failure}",
            details=_reason("infra"),
        ) from failure
    if digest != run.study_sha256:
        # 엔진은 제출 때의 입력(폴더 해시)으로 지문을 떴다 — 바뀐 폴더를 풀면 지문과 다른 것을
        # 푼 결과가 그 지문에 붙는다.
        raise Conflict(
            code("AUTOPIPE", 9),
            "제출한 뒤 스터디 폴더가 바뀌었습니다 — 엔진이 다시 확인하고 내야 합니다.",
            details=_reason("conflict"),
        )
    # 형상을 못 만든 점은 해석 대상이 아니다(D2 의 풀이 2026-12-19) — 해시를 잰 그 폴더에서
    # 가린다.
    cad_failed = simulations_services.cad_failed_points(str(folder))
    mine = simulations_services.run_jobs(db, run.id)
    progress("설계점 가져오기", len(mine), 0)
    out = simulations_services.import_doe(
        db,
        user=user,
        path_text=str(folder),
        spec_raw=version.spec,
        workspace_slug=policy.workspace_slug(get_settings()),
        extra_meta={simulations_services.AUTO_RUN_KEY: str(run.id)},
        exclude=frozenset(_key_of(one) for one in mine),
    )
    run.skipped = _skipped_rows(out.skipped, cad_failed)
    run.imported_at = _now()
    _finish_if_over(db, run, user)
    return {"run_ref": str(run.id), "created": len(out.created), "skipped": len(out.skipped)}


# --- 끝남 · 게시(사용자 결정 D3) -----------------------------------------------------------


def _finish_if_over(db: Session, run: AutoRun, actor: User | None) -> bool:
    """작업이 **모두 끝 상태면** 그 실행의 끝난 작업을 게시하고 「끝남」 으로 적는다. 커밋은
    부르는 쪽이 한다(가져오기 작업 · 데이터 워커)."""
    jobs = simulations_services.latest_per_point(simulations_services.run_jobs(db, run.id))
    if any(one.status not in FINAL_STATUSES for one in jobs):
        return False
    owner = actor or (db.get(User, run.requested_by_id) if run.requested_by_id else None)
    published = simulations_services.publish_auto_run(
        db,
        actor=owner,
        run_id=run.id,
        label=f"자동 실행 {run.profile_slug} · {run.study_id}",
    )
    run.finished_at = _now()
    log.info("자동 실행 %s 끝 — 작업 %d개 게시", run.id, published)
    return True


def finish_runs(db: Session) -> int:
    """데이터 워커의 차례(1분) — 가져오기를 마쳤고 아직 「끝남」 이 아닌 실행 중 작업이 다 끝난
    것을 게시한다. 서버가 둘이어도 한 실행은 하나가 맡는다(`SKIP LOCKED`).

    **개수로 자르지 않는다** — 오래 안 끝나는 실행(워커가 없는 솔버의 작업)이 앞자리를 차지하면
    뒤의 끝난 실행이 영영 게시되지 않는다. 도는 실행은 엔진이 낸 단계 수만큼이라 적다."""
    rows = list(
        db.scalars(
            select(AutoRun)
            .where(AutoRun.imported_at.is_not(None), AutoRun.finished_at.is_(None))
            .order_by(AutoRun.created_at)
            .with_for_update(skip_locked=True)
        )
    )
    finished = sum(1 for run in rows if _finish_if_over(db, run, None))
    db.commit()
    return finished


# --- auto_status(SB-AP4) ----------------------------------------------------------------


def _run(db: Session, run_ref: str) -> AutoRun:
    try:
        run_id = uuid.UUID(run_ref)
    except ValueError:
        run_id = None
    run = db.get(AutoRun, run_id) if run_id is not None else None
    if run is None:
        raise NotFound(
            code("AUTOPIPE", 4),
            f"자동 실행을 찾을 수 없습니다: {run_ref}",
            details=_reason("not_found"),
        )
    return run


def _failure_text(simulation: Simulation) -> str:
    why = " ".join(
        one for one in (simulation.error_code, simulation.error_message) if one
    ).strip()
    return _clip(why or "까닭이 남지 않았습니다")


def _state(db: Session, run: AutoRun) -> AutoStatusOut:
    """실행의 상태 — **이 실행이 건 작업만**, 같은 점을 다시 걸었으면 마지막 작업만 센다(사람이
    실패한 점을 다시 가져와도 섞이지 않는다 — `run_jobs`). 저장하지 않고 셀 때마다 읽는다."""
    jobs = simulations_services.latest_per_point(simulations_services.run_jobs(db, run.id))
    waiting = run.imported_at is None and run.import_job_id is not None
    return _state_of(run, jobs, db.get(Job, run.import_job_id) if waiting else None)


def _state_of(run: AutoRun, jobs: list[Simulation], import_job: Job | None) -> AutoStatusOut:
    """상태의 셈 — `jobs` 는 이 실행의 점마다 마지막 작업, `import_job` 은 가져오기를 아직 못
    마쳤을 때의 가져오기 작업. 엔진의 `auto_status` 와 관리 화면의 「자동 실행」 목록이 **이
    하나를 지난다**(목록은 쪽마다 작업을 한 번에 읽어 넘긴다 — `list_runs`)."""
    stamps = [run.updated_at, run.imported_at]
    stamps.extend(one.finished_at or one.started_at or one.created_at for one in jobs)
    updated = _iso(max(one for one in stamps if one is not None))
    if run.imported_at is None:
        job = import_job
        if job is None or job.status in ("failed", "cancelled"):
            why = (job.error if job is not None else None) or "가져오기 작업이 없습니다"
            return AutoStatusOut(
                state="failed", detail=_clip(f"가져오기 실패: {why}"), updated_at=updated
            )
        return AutoStatusOut(
            state="queued",
            progress=0.0,
            detail="스터디 폴더에서 설계점을 가져오는 중",
            updated_at=updated,
        )
    if not jobs:
        # **빈 스터디를 done 으로 답하지 않는다**(규격 SB-AP4).
        rows = list(run.skipped or [])
        return AutoStatusOut(
            state="failed",
            detail=_clip(
                "걸 수 있는 설계점이 없었습니다" + (f" — {_skip_text(rows)}" if rows else "")
            ),
            updated_at=updated,
        )
    total = len(jobs)
    over = [one for one in jobs if one.status in FINAL_STATUSES]
    progress = round(len(over) / total, 4)
    detail = f"설계점 작업 {total}개 중 {len(over)}개 끝"
    if len(over) < total:
        started = any(one.status != "queued" for one in jobs)
        return AutoStatusOut(
            state="running" if started else "queued",
            progress=progress,
            detail=detail,
            updated_at=updated,
        )
    statuses = {one.status for one in jobs}
    if "done" in statuses:
        return AutoStatusOut(state="done", progress=1.0, detail=detail, updated_at=updated)
    if "failed" in statuses:
        first = next(one for one in jobs if one.status == "failed")
        return AutoStatusOut(
            state="failed",
            progress=1.0,
            detail=_clip(f"{detail} — 모두 실패했습니다. 첫 까닭: {_failure_text(first)}"),
            updated_at=updated,
        )
    # 해석 작업의 `canceled` 는 계약의 철자(`cancelled`)로 싣는다(계약 0.3).
    return AutoStatusOut(
        state="cancelled",
        progress=1.0,
        detail=f"{detail} — 모두 취소됐습니다",
        updated_at=updated,
    )


def status(db: Session, *, caller: User, run_ref: str) -> AutoStatusOut:
    """`auto_status` — 스터디 단위. **읽기만 한다.**"""
    _require_reader(caller, get_settings())
    return _state(db, _run(db, run_ref))


# --- auto_result(SB-AP5) ----------------------------------------------------------------


def _number(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    number = float(value)
    return number if math.isfinite(number) else None


def _metric_unit(shown: AnalysisColumnOut | None, limits: list[Criterion]) -> str | None:
    """metric 의 단위 — **늘 채운다**(계약). 결과 열은 분석 표의 단위(무차원이면 「무차원」),
    설계 변수는 기준에 적힌 단위 — 그것도 없으면 None(싣지 않는다, 지어내지 않는다)."""
    if shown is None:
        return None
    if shown.kind == "result":
        return shown.unit or policy.DIMENSIONLESS_UNIT
    given = next((one.unit.strip() for one in limits if one.unit.strip()), "")
    return given or None


@dataclass
class _Judged:
    verdict: Verdict
    metrics: list[AutoMetricOut]
    notes: list[str]


def _unsolved(
    latest: list[Simulation],
    skipped: list[dict[str, Any]],
    study: StudyOut,
    criteria: list[Criterion],
) -> tuple[int, set[int], set[int]]:
    """(해석 대상 설계점 수, 푼 점, 못 푼 점) — 점 번호로.

    **CompCore 가 형상을 못 만든 점은 대상이 아니다**(D2 의 풀이 2026-12-19 — 만들 수 없는
    형상은 채택할 수 없다). 설계점 수에도 못 푼 점에도 들지 않고 notes 에만 남는다. **못 푼
    점**은 대상 가운데 이 실행에서 done 이 아닌 점(해석 실패 · 취소, 형상은 있는데 걸지 못한 점
    — 물성 빠짐 · 중간면 · 남이 이미 건 점)과, 끝났지만 기준 열의 값이 없는 점이다. 이것이
    하나라도 있으면 「만족하는 점이 없다」 를 fail 로 정하지 않는다(사용자 결정 D2)."""
    by_point: dict[int, list[Simulation]] = {}
    for one in latest:
        by_point.setdefault(_key_of(one)[0], []).append(one)
    no_shape = {
        int(one.get("number") or 0) for one in skipped if one.get(policy.SKIPPED_CAD_FAILED)
    } - set(by_point)
    every = (set(by_point) | {int(one.get("number") or 0) for one in skipped}) - no_shape
    solved = {
        number
        for number, jobs in by_point.items()
        if all(one.status == "done" for one in jobs)
    }
    unsolved = every - solved
    if criteria:
        columns = {one.key: one for one in study_analysis.columns_of(study)}
        for row in study_analysis.rows_of(study):
            if any(
                columns.get(one.column) is None or columns[one.column].value(row) is None
                for one in criteria
            ):
                unsolved.add(row.number)
    return len(every), solved, unsolved


def _judge(
    run: AutoRun,
    latest: list[Simulation],
    study: StudyOut,
    analysis: StudyAnalysisOut | None,
    failure: str | None,
    criteria: list[Criterion],
    objective: Objective | None,
) -> _Judged:
    """판정(사용자 결정 D2 — `policy.verdict`)과 metrics. 숫자는 `study_analyze` 와 **같은 셈**
    (`simulations_services.analyze`)에서만 읽는다 — 화면과 자동 결과가 갈리지 않게(시험 6)."""
    notes: list[str] = []
    total, solved, unsolved = _unsolved(latest, list(run.skipped or []), study, criteria)
    metrics = [
        AutoMetricOut(
            name="points_total", label="설계점", unit=policy.COUNT_UNIT, value=total
        ),
        AutoMetricOut(
            name="points_done", label="푼 점", unit=policy.COUNT_UNIT, value=len(solved)
        ),
    ]
    choice = analysis.choice if analysis is not None else None
    verdict: Verdict
    if not criteria:
        verdict = policy.verdict(has_criteria=False, feasible=0, unsolved=len(unsolved))
        notes.append("profile 에 판정 기준이 없어 판정은 unknown 입니다.")
    elif failure is not None or choice is None:
        verdict = "unknown"
        notes.append(
            f"기준으로 셈하지 못해 판정은 unknown 입니다 — {failure or '분석이 없습니다'}"
        )
    else:
        verdict = policy.verdict(
            has_criteria=True, feasible=choice.feasible, unsolved=len(unsolved)
        )
        metrics.append(
            AutoMetricOut(
                name="points_feasible",
                label="기준을 만족한 점",
                unit=policy.COUNT_UNIT,
                value=choice.feasible,
            )
        )
        if choice.feasible == 0:
            notes.append(
                "기준을 모두 만족한 점이 없습니다."
                + (
                    f" 못 푼 점이 {len(unsolved)}개 있어 fail 로 정하지 않았습니다."
                    if unsolved
                    else ""
                )
            )
    best = choice.best if choice is not None else None
    if best is None:
        # **추천점이 없으면 best_* 를 빼고 까닭을 적는다** — 0 이나 null 로 채우지 않는다.
        if criteria and objective is None:
            notes.append("profile 에 목표가 없어 추천점을 고르지 않았습니다.")
        elif objective is not None and failure is None and choice is not None:
            notes.append("기준을 만족하는 점이 없어 추천점이 없습니다.")
        return _Judged(verdict, metrics, notes)

    notes.insert(0, policy.NOTE_RECOMMENDATION)
    metrics.append(
        AutoMetricOut(
            name="best_point",
            label="추천 설계점 번호",
            unit=policy.POINT_UNIT,
            value=best.number,
        )
    )
    columns = {one.key: one for one in analysis.columns} if analysis is not None else {}
    grouped: dict[str, list[Criterion]] = {}
    for one in criteria:
        grouped.setdefault(one.column, []).append(one)
    wanted = list(grouped)
    if objective is not None and objective.column not in grouped:
        wanted.append(objective.column)
    for column in wanted:
        limits = grouped.get(column, [])
        shown = columns.get(column)
        value = _number(best.values.get(column))
        unit = _metric_unit(shown, limits)
        if value is None or unit is None:
            notes.append(
                f"추천점의 「{column}」 은 숫자 · 단위가 없어 metrics 에 싣지 않았습니다."
            )
            continue
        label = f"추천점의 {shown.label if shown is not None else column}"
        metrics.append(
            AutoMetricOut(
                name=policy.metric_name("best", column),
                label=label + (f"(기준 {len(limits)}개)" if len(limits) > 1 else ""),
                unit=unit,
                value=value,
                limit=_number(limits[0].value) if limits else None,
                limit_source=(
                    " · ".join(dict.fromkeys(one.source for one in limits)) if limits else None
                ),
                # 추천점은 기준을 **모두** 만족한 점 중에서 고른다 — 기준 열은 늘 만족이다.
                verdict="pass" if limits else None,
            )
        )
    params = ", ".join(f"{name}={value}" for name, value in best.params.items())
    notes.append(f"추천점 {_point_label(best.number)}" + (f" — {params}" if params else ""))
    return _Judged(verdict, metrics, notes)


def _point_notes(run: AutoRun, latest: list[Simulation]) -> list[str]:
    """실패 · 취소 · 걸지 못한 점과 그 까닭 — **너무 길지 않게**(봉투는 100만 자를 넘으면
    버려진다, 계약 3.3). 넘치는 것은 셈만 적고 스터디 화면으로 보낸다. CompCore 가 형상을 못
    만든 점은 「형상 생성 실패(CompCore)」 로 따로 적는다 — 해석 대상에서 빠진 점이다."""
    lines: list[str] = []
    for one in latest:
        number, case = _key_of(one)
        if one.status == "failed":
            lines.append(f"{_point_label(number, case)} 해석 실패: {_failure_text(one)}")
        elif one.status == "canceled":
            lines.append(f"{_point_label(number, case)} 해석 취소")
    for row in run.skipped or []:
        label = _point_label(int(row.get("number") or 0), row.get("case"))
        why = _clip(str(row.get("reason") or ""))
        if row.get(policy.SKIPPED_CAD_FAILED):
            lines.append(f"{label} {policy.NOTE_CAD_FAILED}: {why}")
        else:
            lines.append(f"{label} 걸지 못함: {why}")
    if len(lines) > policy.MAX_POINT_NOTES:
        rest = len(lines) - policy.MAX_POINT_NOTES
        lines = lines[: policy.MAX_POINT_NOTES]
        lines.append(f"그 밖에 {rest}줄이 더 있습니다 — 스터디 화면에서 봅니다.")
    return lines


def _finished_at(run: AutoRun, latest: list[Simulation]) -> str:
    stamps = [one.finished_at for one in latest if one.finished_at is not None]
    moment = max(stamps) if stamps else (run.finished_at or run.imported_at or _now())
    return _iso(moment)


def result(db: Session, *, caller: User, run_ref: str) -> AutoResultOut:
    """`auto_result` — 결과 봉투. `done` 이 아니면 `not_done`. **읽기만 한다.**

    설계점 전체 표는 싣지 않는다(100만 자) — 스터디를 id(`simengbay_study`)와 화면
    주소(`url`)로 가리킨다."""
    settings = get_settings()
    _require_reader(caller, settings)
    run = _run(db, run_ref)
    state = _state(db, run)
    if state.state != "done":
        raise Conflict(
            code("AUTOPIPE", 5),
            f"자동 실행이 아직 done 이 아닙니다({state.state}).",
            details=_reason("not_done", state=state.state),
        )
    version = db.get(AutoProfileVersion, run.profile_version_id)
    assert version is not None  # 판은 지우지 않는다(RESTRICT)
    criteria = [Criterion.model_validate(one) for one in version.criteria or []]
    objective = Objective.model_validate(version.objective) if version.objective else None
    every = simulations_services.run_jobs(db, run.id)
    latest = simulations_services.latest_per_point(every)
    study = simulations_services.study_of_jobs(db, run.study_id, every)
    analysis: StudyAnalysisOut | None = None
    failure: str | None = None
    if criteria or objective is not None:
        try:
            analysis = simulations_services.analyze(
                study,
                objective=objective.column if objective is not None else None,
                goal=objective.goal if objective is not None else "min",
                where=[f"{one.column}{one.op}{one.value}" for one in criteria] or None,
            )
        except ValueError as caught:
            failure = str(caught)
    judged = _judge(run, latest, study, analysis, failure, criteria, objective)
    notes = [*judged.notes, *_point_notes(run, latest)]
    if len(study.cases) > 1:
        notes.append(
            f"해석 케이스가 여럿이라 첫 케이스({study.case or study.cases[0]})의 표로 "
            "셈했습니다."
        )
    requirement = db.scalar(
        select(StudyFrequencyRequirement).where(
            StudyFrequencyRequirement.study_id == run.study_id
        )
    )
    if requirement is not None and requirement.rows:
        notes.append(policy.NOTE_FREQUENCY)
    notes.append(
        f"판정 기준: profile {run.profile_slug} 판 {version.version}"
        f"(내용 해시 {version.content_sha256[:12]})"
    )
    artifacts = [ArtifactRefOut(kind=policy.RESULT_STUDY_KIND, location=run.study_id)]
    base = screen_base(settings)
    if base:
        artifacts.append(
            ArtifactRefOut(
                kind=policy.RESULT_URL_KIND,
                location=f"{base}/simulations/studies/{quote(run.study_id, safe='')}",
            )
        )
    return AutoResultOut(
        run_ref=str(run.id),
        subject=run.subject,
        profile=run.profile_slug,
        app_version=app_version.current() or app_version.UNKNOWN,
        verdict=judged.verdict,
        metrics=judged.metrics,
        artifacts=artifacts,
        inputs=[
            InputOut(kind=policy.INPUT_STUDY_KIND, ref=run.study_id, sha256=run.study_sha256)
        ],
        notes=notes,
        finished_at=_finished_at(run, latest),
    )


# --- 관리 화면(시스템 관리자) — 엔진은 부르지 않는다 ------------------------------------


def _text_of(subject: Any, key: str) -> str | None:
    """받은 subject 의 글자 칸 — 글자가 아니거나 비었으면 None(화면은 「—」)."""
    value = subject.get(key) if isinstance(subject, dict) else None
    return value if isinstance(value, str) and value.strip() else None


def _run_rows(db: Session, rows: list[tuple[AutoRun, int]]) -> list[AutoRunRowOut]:
    """「자동 실행」 의 줄 — 상태는 엔진의 `auto_status` 와 같은 `_state_of` 로 센다.
    **쪽마다 질의 둘**(작업 · 가져오는 중인 실행의 가져오기 작업)이다 — 실행마다 묻지
    않는다."""
    runs = [run for run, _version in rows]
    jobs = simulations_services.jobs_of_runs(db, [run.id for run in runs])
    waiting = [
        run.import_job_id for run in runs if run.imported_at is None and run.import_job_id
    ]
    imports = (
        {one.id: one for one in db.scalars(select(Job).where(Job.id.in_(waiting)))}
        if waiting
        else {}
    )
    out: list[AutoRunRowOut] = []
    for run, version in rows:
        latest = simulations_services.latest_per_point(jobs.get(str(run.id), []))
        state = _state_of(
            run, latest, imports.get(run.import_job_id) if run.import_job_id else None
        )
        over = [one for one in latest if one.status in FINAL_STATUSES]
        ended = [one.finished_at for one in over if one.finished_at is not None]
        out.append(
            AutoRunRowOut(
                run_ref=str(run.id),
                project=_text_of(run.subject, "project"),
                revision=_text_of(run.subject, "revision"),
                profile=run.profile_slug,
                profile_version=version,
                study_id=run.study_id,
                state=state.state,
                detail=state.detail,
                points_total=len(latest),
                points_finished=len(over),
                points_done=sum(1 for one in latest if one.status == "done"),
                points_failed=sum(1 for one in latest if one.status == "failed"),
                points_skipped=len(run.skipped or []),
                points_published=sum(1 for one in latest if one.published_at is not None),
                created_at=run.created_at,
                finished_at=max(ended)
                if latest and len(over) == len(latest) and ended
                else None,
                published_at=run.finished_at,
            )
        )
    return out


def list_runs(
    db: Session,
    *,
    state: policy.State | None = None,
    profile: str | None = None,
    project: str | None = None,
    limit: int,
    offset: int,
) -> tuple[list[AutoRunRowOut], int]:
    """관리 화면의 「자동 실행」 — 새것부터. 거르기는 profile 식별자(같은 글자) · 과제코드(글자
    포함, 대소문자 무시) · 상태.

    **상태는 저장하지 않는다**(ADR 0018 의 8 — 사람이 작업을 다시 돌리면 저장한 값과
    갈린다). 그래서 상태로 거르면 다른 거르기를 지난 실행을 **모두** 셈한 뒤에 자른다 — 질의
    수는 늘지 않지만(실행 · 작업 · 가져오기) 실행 수만큼 무거워진다. 거르지 않으면 한 쪽만
    센다."""
    where: list[ColumnElement[bool]] = []
    if profile:
        where.append(AutoRun.profile_slug == profile)
    if project and project.strip():
        where.append(
            AutoRun.subject["project"].astext.icontains(project.strip(), autoescape=True)
        )
    query = (
        select(AutoRun, AutoProfileVersion.version)
        .join(AutoProfileVersion, AutoProfileVersion.id == AutoRun.profile_version_id)
        .where(*where)
        .order_by(AutoRun.created_at.desc(), AutoRun.id)
    )
    if state is None:
        total = int(db.scalar(select(func.count()).select_from(AutoRun).where(*where)) or 0)
        page = [
            (run, version) for run, version in db.execute(query.offset(offset).limit(limit))
        ]
        return _run_rows(db, page), total
    every = [(run, version) for run, version in db.execute(query)]
    kept = [one for one in _run_rows(db, every) if one.state == state]
    return kept[offset : offset + limit], len(kept)


def admin_check(db: Session, *, caller: User, body: AutoAdminCheckIn) -> AutoAdminCheckOut:
    """「이 과제로 확인」 — 엔진의 `auto_check` 와 **같은 판단**(`_examine`)을 서비스 계정
    명의로 해 본다. 스터디 id 는 앞 단계 봉투의 `compcore_study` 자리에 넣는다(엔진이 받는
    모양 그대로). **DB · 큐 · 파일을 바꾸지 않는다** — `auto_check` 와 같은 시험(SQL 문장 ·
    표의 줄 수 · 파일)이 본다. 접근 로그 · 요청 시간 기록에는 다른 읽기 POST 처럼 한 줄씩
    남는다(엔진의 확인과 달리 폴링이 아니다).

    다른 것은 둘 — 비활성 profile 도 끝까지 판단하고 `profile_enabled: false` 로 엔진에는
    보이지 않는다는 것을 표시한다. 폴더를 읽었으면 걸릴 설계점 수와 걸지 못할 점(형상 생성
    실패 표시 포함)을 함께 준다."""
    settings = get_settings()
    upstream = {
        "admin": {
            "artifacts": [
                {"kind": policy.UPSTREAM_STUDY_KIND, "location": body.study_id.strip()}
            ]
        }
    }
    seen = _examine(db, caller, {"project": body.project}, body.profile, upstream, trial=True)
    account = seen.account or service_account(db, settings)
    plan = seen.plan
    skipped: list[AutoAdminSkipOut] = []
    if plan is not None and seen.folder is not None:
        try:
            cad_failed = simulations_services.cad_failed_points(str(seen.folder))
        except (AppError, OSError):  # 판단은 이미 났다 — 표시만 못 단다
            cad_failed = {}
        skipped = [
            AutoAdminSkipOut(
                number=int(one["number"]),
                case=one.get("case") or None,
                reason=str(one["reason"]),
                cad_failed=bool(one.get(policy.SKIPPED_CAD_FAILED)),
            )
            for one in _skipped_rows(plan.skipped, cad_failed)
        ]
    return AutoAdminCheckOut(
        ready=not seen.missing,
        missing=seen.missing,
        inputs=seen.inputs,
        profile_enabled=seen.profile.enabled if seen.profile is not None else None,
        service_email=policy.service_email(settings),
        service_ready=account.usable,
        folder=seen.folder.name if seen.folder is not None else None,
        planned=len(plan.planned) if plan is not None else None,
        planned_points=len({one.number for one in plan.planned}) if plan is not None else None,
        skipped=skipped,
    )
