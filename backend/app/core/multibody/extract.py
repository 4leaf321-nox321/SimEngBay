"""다물체의 추출 — 덱 + 이력(`histories.npz`) → `result.json`(ADR 0017, 설계 초안 2.5).

**`result.json` 이 정본이다**(AGENTS). 시간 이력을 그대로 싣고(출력 시각 N + 1 점), 숫자는
유효숫자 여섯 자리(`numbers.significant`)다. 단위는 **점 파일이 선언한 내보내기 계**로 되돌린다
(덱의 `export_units` — mm · N · t 면 길이 mm · 모멘트 N·mm · 질량 t). 이력이 길어 한
줄로 적는다.

틀은 CompCore ADR 0014 의 12 그대로다 — 조인트 반력은 조인트가 `action` 에 거는 힘 · 모멘트를
`base` 에 붙어 도는 조인트 좌표계 성분으로(`frame` · `base`), 바디 운동은 전역 성분으로(처음
자리 `start` 에서의 변위 · 속도 · 가속도, 바디의 각속도 · 각가속도).

점검(`checks`)도 여기서 셈한다 — 자유도 · 중복 구속 · 일률 어긋남(1 % 넘으면 경고) · 구속 잔차
(문턱을 넘으면 `mechanism_invalid` 로 멈춘다) · 걸음 수. 중복 구속으로 하나로 정해지지 않는
반력 성분은 그 이력의 `undetermined` 에 적는다(화면이 흐리게 그린다).
"""

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any

import numpy as np

from app.core import units
from app.core.multibody import checks as mechanism_checks
from app.core.multibody import deck as deck_io
from app.core.multibody import histories as history_io
from app.core.numbers import significant
from app.core.spec import MultibodySpec
from app.core.stages import ArtifactSpec, StageFailure, StageResult

RESULT_NAME = "result.json"
#: 내보내기 계 → 결과 단위 이름. 질량 · 길이의 곱수는 계(`units.UnitSystem`)에서 셈한다.
UNIT_NAMES: dict[str, dict[str, str]] = {
    "mm_n_tonne": {
        "length": "mm",
        "velocity": "mm/s",
        "acceleration": "mm/s^2",
        "force": "N",
        "moment": "N*mm",
        "mass": "tonne",
        "inertia": "tonne*mm^2",
    },
    "si": {
        "length": "m",
        "velocity": "m/s",
        "acceleration": "m/s^2",
        "force": "N",
        "moment": "N*m",
        "mass": "kg",
        "inertia": "kg*m^2",
    },
}
_AXES = ("x", "y", "z")


class _Scale:
    """SI → 내보내기 계의 나눗수."""

    def __init__(self, system: units.UnitSystem) -> None:
        mass = system.mass_kg(1.0)
        self.length = system.length_m
        self.mass = mass
        self.force = mass * system.length_m
        self.moment = mass * system.length_m**2
        self.inertia = mass * system.length_m**2


def _series(values: Any, scale: float) -> list[float | None]:
    # `+ 0.0` 은 -0.0 을 0.0 으로 편다 — 부호만 있는 0 이 `result.json` · CSV 에 「-0」 으로
    # 남는다. **모르는 값(NaN)은 null** 이다 — Mechanical 대조의 0 s 반력 · 구동 토크 ·
    # 가속도(MAPDL 은 0 s 를 풀지 않는다, `ansys_map.to_histories`). JSON 에 NaN 을 쓰면 표준
    # JSON 이 아니다.
    return [
        significant(float(one) / scale) + 0.0 if math.isfinite(one) else None
        for one in np.asarray(values, dtype=float)
    ]


def _vector(values: Any, scale: float) -> dict[str, list[float | None]]:
    block = np.asarray(values, dtype=float)
    return {axis: _series(block[:, k], scale) for k, axis in enumerate(_AXES)}


def build_result(
    deck: dict[str, Any], arrays: dict[str, Any], meta: dict[str, Any]
) -> dict[str, Any]:
    """`result.json` 의 내용 — 덱 · 이력 · meta 만 읽는다(솔버를 모른다)."""
    system = units.resolve(deck.get("export_units"))
    names = UNIT_NAMES.get(system.key)
    if names is None:  # pragma: no cover - 단위계를 더할 때 여기도 더한다
        raise StageFailure("internal", f"다물체 결과 단위가 없는 계입니다: {system.key}")
    scale = _Scale(system)
    redundant, loose = mechanism_checks.undetermined(deck)
    trusted = redundant == int(meta.get("redundant", redundant))
    joints = {one["name"]: index for index, one in enumerate(deck["joints"])}
    drivers = {one["name"]: index for index, one in enumerate(deck["drivers"])}
    bodies = {one["name"]: index for index, one in enumerate(deck["bodies"])}
    # 덱의 경고(기구) 뒤에 풀이가 남긴 경고(Mechanical 대조의 질량 · 관성 견주기)를 잇는다.
    warnings = [*(deck.get("warnings") or []), *(meta.get("warnings") or [])]

    out: list[dict[str, Any]] = []
    for number, history in enumerate(deck["histories"]):
        kind, target = history["kind"], history["target"]
        if kind == "joint_reaction":
            joint = deck["joints"][joints[target]]
            index = joints[target]
            row: dict[str, Any] = {
                "type": kind,
                "joint": target,
                "frame": joint["frame"],
                "base": joint["base"],
                "on": joint["action"],
                "force": _vector(arrays[f"joint.{index}.force"], scale.force),
                "moment": _vector(arrays[f"joint.{index}.moment"], scale.moment),
                "undetermined": (
                    [one for one in loose.get(target, []) if not _drive_torque(joint, one)]
                    if trusted
                    else None
                ),
            }
            if joint.get("driver"):
                # Z 모멘트는 구동 토크다 — 그 구동의 이력에 있다.
                row["driven_by"] = joint["driver"]
            out.append(row)
        elif kind == "driver_effort":
            index = drivers[target]
            driver = deck["drivers"][index]
            joint = deck["joints"][joints[driver["joint"]]]
            out.append(
                {
                    "type": kind,
                    "driver": target,
                    "joint": driver["joint"],
                    "quantity": "torque",
                    "unit": names["moment"],
                    "value": _series(arrays[f"driver.{index}.effort"], scale.moment),
                    "undetermined": (
                        "moment.z" in loose.get(joint["name"], []) if trusted else None
                    ),
                }
            )
        else:
            index = bodies[target]
            place = history.get("at")
            key = f"point.{number}" if place else f"body.{index}"
            position = np.asarray(arrays[f"{key}.position"], dtype=float)
            out.append(
                {
                    "type": kind,
                    "body": target,
                    "at": place["frame"] if place else None,
                    "frame": "global",
                    "start": [significant(float(one) / scale.length) for one in position[0]],
                    "displacement": _vector(position - position[0], scale.length),
                    "velocity": _vector(arrays[f"{key}.velocity"], scale.length),
                    "acceleration": _vector(arrays[f"{key}.acceleration"], scale.length),
                    "angular_velocity": _vector(arrays[f"body.{index}.angular_velocity"], 1.0),
                    "angular_acceleration": _vector(
                        arrays[f"body.{index}.angular_acceleration"], 1.0
                    ),
                }
            )

    power = mechanism_checks.power_balance(deck, arrays)
    found = mechanism_checks.residual(deck, arrays)
    worst = found.get("worst")
    gap, tilt = found["joints"].get(worst, (0.0, 0.0)) if worst else (0.0, 0.0)
    if power is not None and power > mechanism_checks.POWER_WARNING_PCT:
        warnings.append(_energy_warning(power))
    if not trusted:
        warnings.append(
            f"중복 구속 {meta.get('redundant')}개 — 하나로 정해지지 않는 반력 성분을 가리지 "
            f"못했습니다(우리 셈 {redundant}개)."
        )
    return {
        "recipe": "multibody",
        "solver": meta.get("solver", "exudyn"),
        "solver_version": meta.get("solver_version"),
        "case": deck.get("case") or None,
        "units": {
            "system": system.key,
            "time": "s",
            "angle": "rad",
            "angular_velocity": "rad/s",
            "angular_acceleration": "rad/s^2",
            **names,
        },
        "time": [significant(float(one)) for one in deck_io.times(deck)],
        "histories": out,
        "bodies": [
            {
                "name": body["name"],
                "mass": significant(float(body["mass"]) / scale.mass),
                "center": [significant(float(one) / scale.length) for one in body["center"]],
                "inertia": [
                    significant(float(one) / scale.inertia) for one in body["inertia"]
                ],
            }
            for body in deck["bodies"]
        ],
        "checks": {
            "dof": meta.get("dof"),
            "redundant": meta.get("redundant"),
            "constraints": meta.get("constraints"),
            "steps": meta.get("steps"),
            "step_s": meta.get("step_s"),
            "spectral_radius": meta.get("spectral_radius"),
            "power_balance_pct": None if power is None else significant(power, 3),
            "constraint_residual": {
                "joint": worst,
                "position": significant(gap / scale.length, 3),
                "angle_rad": significant(tilt, 3),
            },
            **_released(meta),
        },
        "warnings": warnings,
    }


def _released(meta: dict[str, Any]) -> dict[str, Any]:
    """Mechanical 대조가 **풀어 준 구속 성분**(중복 구속, `ansys_map.releases`) —
    `{"released": [{"joint": 이름, "components": ["moment.x", …]}]}`. Exudyn 은 풀지 않는다
    (칸이 없다). 푼 성분은 하나로 정해지지 않는 성분이라 그 이력의 `undetermined` 에도 있다."""
    released = meta.get("released")
    if released is None:
        return {}
    return {
        "released": [
            {"joint": name, "components": list(found)} for name, found in released.items()
        ]
    }


def _drive_torque(joint: dict[str, Any], component: str) -> bool:
    """구동이 걸린 회전 조인트의 Z 모멘트 — 반력이 아니라 구동 토크다."""
    return bool(joint.get("driver")) and component == "moment.z"


def _energy_warning(power: float) -> str:
    return (
        f"일률이 {power:.3g} % 어긋납니다(구동 · 중력 일률 ≠ 운동 에너지 변화). 질량 · 관성의"
        " 단위나 최대 시간 간격을 확인하세요."
    )


def extract(spec: MultibodySpec, workdir: Path) -> StageResult:
    """덱 · 이력 → `result.json`. 조인트가 풀이 중 떨어졌으면(구속 잔차) 기구가 틀린 것이다
    — 결과를 쓰지 않고 `mechanism_invalid` 로 멈춘다."""
    deck = deck_io.load(workdir)
    source = workdir / history_io.HISTORIES_NAME
    if not source.is_file():
        raise StageFailure(
            "internal",
            f"{history_io.HISTORIES_NAME} 이 없습니다 — 솔브 단계가 남긴 것이 없습니다.",
        )
    arrays, meta = history_io.read(source)
    found = mechanism_checks.too_loose(mechanism_checks.residual(deck, arrays))
    if found is not None:
        name, position, angle = found
        system = units.resolve(deck.get("export_units"))
        length = UNIT_NAMES.get(system.key, {}).get("length", "m")
        raise StageFailure(
            "mechanism_invalid",
            f"조인트 「{name}」 의 두 틀이 풀이 중 떨어졌습니다(자리"
            f" {position / system.length_m:.3g} {length} · 각 {angle:.3g} rad). 조인트"
            " 축 · 자리가 서로 모순인지(과구속) 확인하세요.",
            details={"joint": name, "position_m": position, "angle_rad": angle},
        )
    return finish(workdir, build_result(deck, arrays, meta))


def finish(workdir: Path, result: dict[str, Any]) -> StageResult:
    """`result.json` 을 쓰고 단계 요약을 낸다 — 가짜 실행기도 이것을 쓴다(모양이 같게)."""
    path = workdir / RESULT_NAME
    path.write_text(
        json.dumps(result, ensure_ascii=False, separators=(",", ":")), encoding="utf-8"
    )
    checks = result["checks"]
    summary: dict[str, Any] = {
        "dof": checks["dof"],
        "redundant": checks["redundant"],
        "steps": checks["steps"],
        "power_balance_pct": checks["power_balance_pct"],
        "histories": len(result["histories"]),
    }
    power = checks["power_balance_pct"]
    if power is not None and power > mechanism_checks.POWER_WARNING_PCT:
        summary["energy_warning"] = _energy_warning(power)
    shown = "모름" if power is None else f"{power:.2g} %"
    return StageResult(
        artifacts=[ArtifactSpec("result_json", path)],
        summary=summary,
        detail=(
            f"이력 {len(result['histories'])}개 · 시각 {len(result['time'])}점 · 일률 {shown}"
        ),
    )
