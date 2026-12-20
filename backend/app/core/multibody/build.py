"""다물체의 모델링 · 솔브 단계(ADR 0017) — 추출은 `extract.py`.

단계는 구조 해석과 같은 넷이다(상태 기계 · 화면 · 취소 · 재시도를 그대로 쓴다). 하는
일이 가볍다:

- 모델링 — 점 파일(`topology.json`, 사슬 하나의 보기) → 기구(`read`) → 기구 덱
  (`mechanism.json`), 그리고 Exudyn 으로 **한 번 조립해** 자유도 · 중복 구속 수를
  요약에 적는다. 메시가 없다 — 수 초.
- 솔브 — 덱을 Exudyn 으로 지어 풀고 이력(`histories.npz`)을 남긴다.

Exudyn 은 둘 다 **자식 프로세스**에서 부른다(`exudyn_adapter.run_child` — 네이티브가
죽어도 단계는 까닭을 적는다). 솔버 `ansys`(Mechanical 대조, M-5)의 모델링 · 솔브는
`ansys_adapter.py` 다 — 같은 덱(`make_deck`)에서 출발한다(`run._multibody` 가 가른다).
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from app.core import units
from app.core.multibody import deck as deck_io
from app.core.multibody import exudyn_adapter
from app.core.multibody import histories as history_io
from app.core.multibody.read import beyond, read
from app.core.numbers import significant
from app.core.spec import MultibodySpec
from app.core.stages import ArtifactSpec, StageFailure, StageResult

#: 작업 폴더의 점 파일 — 서비스가 두는 이름(`services.TOPOLOGY_NAME`)과 같다.
TOPOLOGY_NAME = "topology.json"


def _payload(workdir: Path) -> dict[str, Any]:
    path = workdir / TOPOLOGY_NAME
    if not path.is_file():
        raise StageFailure(
            "mechanism_invalid",
            "다물체 동역학은 CompCore 가 보낸 점 파일(조인트 · 구동 · 질량)이 있어야 합니다.",
        )
    try:
        loaded = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as failure:
        raise StageFailure(
            "internal", f"{TOPOLOGY_NAME} 을 읽지 못했습니다: {failure}"
        ) from None
    if not isinstance(loaded, dict):
        raise StageFailure("mechanism_invalid", f"{TOPOLOGY_NAME} 이 객체가 아닙니다.")
    return loaded


def make_deck(workdir: Path, *, solver: str = "exudyn") -> dict[str, Any]:
    """점 파일 → 기구 덱(쓰기까지). 가짜 실행기도 이것을 쓴다 — 덱은 진짜와 같다.

    그 솔버가 아직 받지 않는 종류(`read.beyond` — Mechanical 대조의 원통 조인트 · 힘 요소 …)
    가 있으면 덱을 쓰기 전에 멈춘다. 작업 만들기 · DOE 가져오기가 먼저 막으니 뒤 받침이다."""
    payload = _payload(workdir)
    mechanism = read(payload)
    flags = beyond(mechanism, solver)
    if flags:
        raise StageFailure(
            "mechanism_invalid",
            "이 솔버로는 걸 수 없는 조건이 있습니다: "
            + "; ".join(f"{one.what} — {one.why}" for one in flags),
            details={"solver": solver, "kinds": sorted({one.kind for one in flags})},
        )
    try:
        system = units.declared_in(payload)
    except units.UnknownUnitSystem as failure:
        raise StageFailure("mechanism_invalid", str(failure)) from None
    made = deck_io.build(mechanism, export_units=system.key)
    deck_io.write(made, workdir)
    return made


def model_summary(deck: dict[str, Any]) -> dict[str, Any]:
    """모델링 요약의 덱 쪽 — 파트 · 조인트 · 질량 · 시간 간격(조립 값은 부르는 쪽이 더한다)."""
    masses = {one["name"]: float(one["mass"]) for one in deck["bodies"]}
    summary: dict[str, Any] = {
        "bodies": len(deck["bodies"]),
        "joints": len(deck["joints"]),
        "drivers": len(deck["drivers"]),
        "mass_kg": significant(sum(masses.values())),
        "unit_system": deck["export_units"],
        "time_step_s": significant(float(deck["time"]["step"])),
        "time_steps": int(deck["time"]["steps"]),
    }
    # 힘 요소 · 바디 외력 · 처음 속도는 있을 때만 적는다(M-2 · M-3 의 요약은 그대로).
    for key in ("force_elements", "body_loads"):
        if deck.get(key):
            summary[key] = len(deck[key])
    if (deck.get("initial") or {}).get("project"):
        summary["initial_velocity"] = True
    if len(masses) > 1:
        summary["mass_by_body"] = {name: significant(kg) for name, kg in masses.items()}
    if deck.get("warnings"):
        summary["mechanism_warnings"] = list(deck["warnings"])
    return summary


def build(spec: MultibodySpec, workdir: Path, *, timeout_seconds: int = 600) -> StageResult:
    """점 파일 → `mechanism.json` + 조립(자유도 · 중복 구속)."""
    made = make_deck(workdir)
    found = exudyn_adapter.run_child("assemble", workdir, timeout_seconds=timeout_seconds)
    summary = {
        **model_summary(made),
        "dof": found.get("dof"),
        "redundant": found.get("redundant"),
        "constraints": found.get("constraints"),
        "solver_version": found.get("solver_version"),
    }
    redundant = int(found.get("redundant") or 0)
    tail = f" · 중복 구속 {redundant}" if redundant else ""
    return StageResult(
        artifacts=[ArtifactSpec("mechanism", workdir / deck_io.DECK_NAME)],
        summary=summary,
        detail=(
            f"파트 {summary['bodies']} · 조인트 {summary['joints']} · 자유도 "
            f"{found.get('dof')}{tail}"
        ),
    )


def solve(spec: MultibodySpec, workdir: Path, *, timeout_seconds: int = 3600) -> StageResult:
    """덱 → Exudyn → `histories.npz`."""
    deck_io.load(workdir)  # 없으면 여기서 까닭을 말한다
    found = exudyn_adapter.run_child("solve", workdir, timeout_seconds=timeout_seconds)
    path = workdir / history_io.HISTORIES_NAME
    if not path.is_file():  # pragma: no cover - 자식이 ok 면 썼다
        raise StageFailure("internal", f"{history_io.HISTORIES_NAME} 이 없습니다.")
    seconds = found.get("seconds")
    return StageResult(
        artifacts=[ArtifactSpec("histories", path)],
        summary={
            "solver_version": found.get("solver_version"),
            "steps": found.get("steps"),
            "spectral_radius": found.get("spectral_radius"),
        },
        detail=(
            f"Exudyn {found.get('solver_version')} · 걸음 {found.get('steps')}"
            + (f" · {seconds:.1f} s" if isinstance(seconds, int | float) else "")
        ),
    )
