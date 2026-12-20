"""다물체의 추출 — 덱 + 이력(`histories.npz`) → `result.json`(ADR 0017, 설계 초안 2.5).

**`result.json` 이 정본이다**(AGENTS). 시간 이력을 그대로 싣고(출력 시각 N + 1 점), 숫자는
유효숫자 여섯 자리(`numbers.significant`)다. 단위는 **점 파일이 선언한 내보내기 계**로 되돌린다
(덱의 `export_units` — mm · N · t 면 길이 mm · 모멘트 N·mm · 질량 t). 이력이 길어 한
줄로 적는다.

틀은 CompCore ADR 0014 의 12 그대로다 — 조인트 반력은 조인트가 `action` 에 거는 힘 · 모멘트를
`base` 에 붙어 도는 조인트 좌표계 성분으로(`frame` · `base`), 바디 운동은 전역 성분으로(처음
자리 `start` 에서의 변위 · 속도 · 가속도, 바디의 각속도 · 각가속도).

점검(`checks`)도 여기서 셈한다 — 자유도 · 중복 구속 · 일률 어긋남(1 % 넘으면 경고) · 구속 잔차
(문턱을 넘으면 `mechanism_invalid` 로 멈춘다) · 걸음 수 · 처음 속도 투영. 중복 구속으로 하나로
정해지지 않는 반력 성분은 그 이력의 `undetermined` 에 적는다(화면이 흐리게 그린다).

구동이 정하는 성분(회전 구동의 `moment.z`, 미끄럼 구동의 `force.z`)은 반력에서 0 이고 구동
이력(`driver_effort`)에 있다 — 반력 이력의 `driven_by` 가 성분 → 구동 이름을 적는다(M-4a 부터
사전, M-2 · M-3 의 결과는 구동 이름 글자 하나 = `{"moment.z": 이름}`). 구동 이력의 `quantity`
는 회전 구동이면 `torque`(내보내기 moment 단위), 미끄럼 구동이면 `force`(force 단위)다.

알림(M-4 설계 2.3 · 2.5): 처음 속도를 조인트에 맞춰 바꿨으면(0 s 의 바디 속도가 준 값과
`INITIAL_TOLERANCE_M_S` 넘게 다름), 부싱의 상대 회전이 `BUSHING_ROTATION_RAD` 를 넘으면,
스프링 길이가 자유 길이의 `SPRING_SHORT_RATIO` 아래로 줄면.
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
#: 처음 속도가 바뀌었다고 볼 문턱(m/s) — 0 s 의 바디 속도 대 준 값.
INITIAL_TOLERANCE_M_S = 1e-6
#: 부싱의 상대 회전 알림 문턱(rad, 약 5.7°) — 부싱은 작은 회전(Tait-Bryan 각)만 맞다(Q5).
BUSHING_ROTATION_RAD = 0.1
#: 스프링 길이가 자유 길이의 이 비율 아래로 줄면 알린다 — 두 끝이 겹치면 방향이 뒤집힌다.
SPRING_SHORT_RATIO = 0.01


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
            driven = _driven(deck, joint)
            row: dict[str, Any] = {
                "type": kind,
                "joint": target,
                "frame": joint["frame"],
                "base": joint["base"],
                "on": joint["action"],
                "force": _vector(arrays[f"joint.{index}.force"], scale.force),
                "moment": _vector(arrays[f"joint.{index}.moment"], scale.moment),
                # 구동이 정하는 성분은 반력이 아니다 — 그 구동의 이력에 있다.
                "undetermined": (
                    [one for one in loose.get(target, []) if one not in driven]
                    if trusted
                    else None
                ),
            }
            if driven:
                row["driven_by"] = driven
            out.append(row)
        elif kind == "driver_effort":
            index = drivers[target]
            driver = deck["drivers"][index]
            turning = deck_io.turns(driver)
            component = mechanism_checks.COMPONENTS[deck_io.component(driver)]
            out.append(
                {
                    "type": kind,
                    "driver": target,
                    "joint": driver["joint"],
                    "quantity": "torque" if turning else "force",
                    "unit": names["moment"] if turning else names["force"],
                    "value": _series(
                        arrays[f"driver.{index}.effort"],
                        scale.moment if turning else scale.force,
                    ),
                    "undetermined": (
                        component in loose.get(driver["joint"], []) if trusted else None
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
    initial = _initial(deck, arrays, meta)
    if initial is not None and initial["changed"]:
        shown = " · ".join(f"「{one}」" for one in initial["changed"])
        warnings.append(
            "처음 속도가 조인트와 맞지 않아 맞는 성분만 남겼습니다(운동 에너지가 가장 작은 쪽)"
            f" — 파트 {shown}. 0 s 의 속도는 바디 운동 이력에 있습니다."
        )
    warnings += _element_warnings(deck, arrays, scale, names)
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
            **({} if initial is None else {"initial_velocity": initial}),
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


def _driven(deck: dict[str, Any], joint: dict[str, Any]) -> dict[str, str]:
    """구동이 정하는 반력 성분 → 구동 이름(회전 구동 `moment.z`, 미끄럼 구동 `force.z`)."""
    return {
        mechanism_checks.COMPONENTS[deck_io.component(one)]: one["name"]
        for one in deck_io.drivers_of(deck, joint)
    }


def _initial(
    deck: dict[str, Any], arrays: dict[str, Any], meta: dict[str, Any]
) -> dict[str, Any] | None:
    """처음 속도 투영의 결과 — 처음 속도 줄이 있을 때만(`initial.project`). `changed` 는 0 s 의
    바디 속도가 준 값과 다른 파트(투영이 바꿨다), `projected` 는 솔버가 투영을 했나다."""
    if not (deck.get("initial") or {}).get("project"):
        return None
    changed: list[str] = []
    for index, body in enumerate(deck["bodies"]):
        given = np.asarray(body.get("velocity") or [0.0, 0.0, 0.0], dtype=float)
        start = np.asarray(arrays[f"body.{index}.velocity"], dtype=float)[0]
        if np.all(np.isfinite(start)) and float(np.max(np.abs(start - given))) > (
            INITIAL_TOLERANCE_M_S
        ):
            changed.append(str(body["name"]))
    found = meta.get("initial_velocities_projected")
    return {"projected": None if found is None else bool(found), "changed": changed}


def _element_warnings(
    deck: dict[str, Any], arrays: dict[str, Any], scale: _Scale, names: dict[str, str]
) -> list[str]:
    """힘 요소의 알림 — 부싱의 큰 상대 회전(작은 회전 전제를 넘음), 스프링이 너무 줄어듦."""
    out: list[str] = []
    for index, element in enumerate(deck.get("force_elements") or []):
        name = element["name"]
        if element["kind"] == "bushing":
            turned = np.asarray(arrays.get(f"element.{index}.rotation", []), dtype=float)
            largest = float(np.nanmax(np.abs(turned))) if turned.size else 0.0
            if largest > BUSHING_ROTATION_RAD:
                out.append(
                    f"부싱 「{name}」 의 상대 회전이 {largest:.3g} rad"
                    f"({math.degrees(largest):.3g}°)까지 커졌습니다. 부싱은 작은 회전"
                    f"({BUSHING_ROTATION_RAD:g} rad 아래)만 맞습니다 — 강성 · 하중을"
                    " 확인하세요."
                )
            continue
        length = np.asarray(arrays.get(f"element.{index}.length", []), dtype=float)
        free = float(element["free_length"])
        if length.size and float(np.nanmin(length)) < SPRING_SHORT_RATIO * free:
            least = float(np.nanmin(length)) / scale.length
            out.append(
                f"스프링 「{name}」 의 길이가 자유 길이의 {SPRING_SHORT_RATIO:.0%} 아래로"
                f" 줄었습니다(최소 {least:.3g} {names['length']}). 두 끝이 겹치면 힘의 방향이"
                " 뒤집힙니다 — 강성 · 자유 길이를 확인하세요."
            )
    return out


def _energy_warning(power: float) -> str:
    return (
        f"일률이 {power:.3g} % 어긋납니다(들어온 일률 ≠ 운동 에너지 변화). 질량 · 관성의"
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
