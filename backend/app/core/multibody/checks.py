"""다물체 결과를 **스스로 보는 셈** — 솔버와 상관없이 덱과 이력만으로(ADR 0017, 설계 초안 5.4).

정답을 모르는 운영 점에서도 설정 · 질량 · 기구 실수를 잡으려는 것이다(구조 쪽 `mass_warning`
과 같은 자리). 셋이다.

- **일률 점검**(`power_balance`) — Σ 구동 일률 + 중력 일률 = d(운동 에너지)/dt. 운동 에너지는
  속도에서, 미분은 출력 시각의 중앙 차분으로 셈한다 — 가속도로 셈하면 항등식이라 ρ∞ 실수를 못
  잡는다(크랭크에서 ρ∞ = 1 이면 102 % 어긋난다, 0.8 이면 0.02 % 아래). 구동 시간 표의 꺾인 점
  옆은 뺀다(가속도가 뛰어 차분이 틀린다).
- **구속 잔차**(`residual`) — 풀이 뒤 조인트의 두 틀이 정말 붙어 있나(자리 · 축 · 구동 각).
  과구속이면 Exudyn 이 특이 야코비안을 무시하고 푸는데(`ignoreSingularJacobian`), 진짜로 모순된
  조인트(축이 어긋난 둘)도 그렇게 「풀린」 것처럼 지나간다 — 여기서 잡는다.
- **정해지지 않는 성분**(`undetermined`) — 중복 구속이 있으면 그 고리를 도는 힘은
  하나로 정해지지 않는다. 처음 자세에서 반력 성분 → 바디 무게중심의 힘 · 모멘트 사상의
  영공간으로 가린다(그 성분들을 어떻게 나눠도 바디는 같은 힘을 받는다). 그 차원이 중복
  구속 수다.
"""

from __future__ import annotations

import math
from typing import Any

import numpy as np

from app.core.multibody import deck as deck_io

#: 반력 성분의 이름 — 조인트 좌표계 [x y z] 의 힘 · 모멘트.
COMPONENTS = ("force.x", "force.y", "force.z", "moment.x", "moment.y", "moment.z")
#: 조인트 종류 → 묶는 성분(번호는 `COMPONENTS`). 구동이 걸린 회전 조인트는 Z 모멘트도 묶는다.
HELD = {"revolute": (0, 1, 2, 3, 4), "translational": (0, 1, 3, 4, 5)}
DRIVEN_HELD = (0, 1, 2, 3, 4, 5)
#: 영공간을 가를 때의 특이값 문턱(가장 큰 값의 비율).
RANK_TOLERANCE = 1e-9
#: 일률 점검이 이 비율(%)을 넘으면 알린다.
POWER_WARNING_PCT = 1.0
#: 구동 시간 표의 꺾인 점(가속도가 뛰는 곳 — 0 s 포함) 뒤 일률 점검에서 빼는 걸음 수.
#: generalized-α(ρ∞ 0.8)는 그 뒤 몇십 걸음 동안 라그랑주 승수(반력 · 구동 토크)를 흔든다 —
#: 실측(회전체 · 크랭크): 꺾인 점 뒤 30 걸음 2 %, 50 걸음 0.07 %, 60 걸음 0.01 % 아래.
SETTLE_STEPS = 60
#: 구속 잔차의 문턱 — 자리 1 µm, 각 1 µrad. 풀이가 맞으면 1e-10 언저리다(세 픽스처 실측).
RESIDUAL_POSITION_M = 1e-6
RESIDUAL_ANGLE_RAD = 1e-6


def held(joint: dict[str, Any]) -> tuple[int, ...]:
    """조인트가 묶는 반력 성분(번호는 `COMPONENTS`)."""
    return DRIVEN_HELD if joint.get("driver") else HELD[joint["kind"]]


def equilibrium(deck: dict[str, Any]) -> tuple[np.ndarray, list[tuple[str, int]]]:
    """처음 자세의 **평형 행렬**과 열의 주인 — 열이 조인트가 묶는 반력 성분 하나(조인트 이름,
    성분 번호), 행이 바디마다 무게중심의 힘 3 · 모멘트 3 이다. 중복 구속 수는 열 수 - 계수,
    영공간이 하나로 정해지지 않는 성분이다(`undetermined`). Mechanical 대조가 풀 성분을 고를
    때도 이 행렬을 본다(`ansys_map.releases`)."""
    bodies = {one["name"]: index for index, one in enumerate(deck["bodies"])}
    centers = [np.asarray(one["center"], dtype=float) for one in deck["bodies"]]
    columns: list[np.ndarray] = []
    owners: list[tuple[str, int]] = []
    for joint in deck["joints"]:
        axes = np.asarray(joint["axes"], dtype=float)  # 행이 x · y · z
        origin = np.asarray(joint["origin"], dtype=float)
        for component in held(joint):
            column = np.zeros(6 * len(bodies))
            direction = axes[component % 3]
            for side, sign in ((joint["action"], 1.0), (joint["base"], -1.0)):
                if deck_io.is_ground(side):
                    continue
                at = 6 * bodies[side]
                if component < 3:
                    column[at : at + 3] += sign * direction
                    lever = origin - centers[bodies[side]]
                    column[at + 3 : at + 6] += sign * np.cross(lever, direction)
                else:
                    column[at + 3 : at + 6] += sign * direction
            columns.append(column)
            owners.append((joint["name"], component))
    if not columns:
        return np.zeros((6 * len(bodies), 0)), owners
    return np.column_stack(columns), owners


def rank_of(matrix: np.ndarray, largest: float | None = None) -> int:
    """행렬의 계수 — 특이값이 `largest`(비우면 이 행렬의 가장 큰 특이값) x `RANK_TOLERANCE`
    를 넘는 수. 열 몇 개를 뺀 행렬을 견줄 때는 원래 행렬의 값을 준다(문턱이 같게)."""
    if matrix.size == 0:
        return 0
    values = np.linalg.svd(matrix, compute_uv=False)
    top = float(values[0]) if largest is None else largest
    if top <= 0:
        return 0
    return int(np.sum(values > RANK_TOLERANCE * top))


def undetermined(deck: dict[str, Any]) -> tuple[int, dict[str, list[str]]]:
    """(중복 구속 수, 조인트 → 하나로 정해지지 않는 성분). 구동이 걸린 회전 조인트의 Z 모멘트는
    반력이 아니라 구동 토크라 목록에 `moment.z` 로 남는다(구동 이력이 그것을 본다)."""
    matrix, owners = equilibrium(deck)
    if not owners:
        return 0, {}
    _, values, right = np.linalg.svd(matrix)
    largest = values[0] if values.size else 0.0
    rank = int(np.sum(values > RANK_TOLERANCE * largest)) if largest > 0 else 0
    null = right[rank:].T  # 열이 영공간의 바탕
    out: dict[str, list[str]] = {}
    for row, (name, component) in enumerate(owners):
        if null.size and float(np.linalg.norm(null[row])) > 1e-6:
            out.setdefault(name, []).append(COMPONENTS[component])
    return matrix.shape[1] - rank, out


def freedom(deck: dict[str, Any]) -> dict[str, int]:
    """그뤼블러 셈 — 자유도(6 x 파트 - 묶은 성분 + 중복 구속) · 중복 구속 · 묶은 성분 수.
    Exudyn 은 조립해서 같은 값을 낸다(`exudyn_adapter._freedom`). Mechanical 대조 · 가짜
    실행기는 이것을 적는다."""
    redundant, _ = undetermined(deck)
    constraints = sum(len(held(one)) for one in deck["joints"])
    return {
        "dof": 6 * len(deck["bodies"]) - constraints + redundant,
        "redundant": redundant,
        "constraints": constraints,
    }


def kinetic_energy(deck: dict[str, Any], arrays: dict[str, Any]) -> np.ndarray:
    """바디 운동 에너지의 합(J) — 무게중심 속도와 각속도(전역), 관성은 그 시각 자세로
    돌린다."""
    total = np.zeros(len(arrays["time"]))
    for index, body in enumerate(deck["bodies"]):
        mass = float(body["mass"])
        ixx, iyy, izz, ixy, iyz, ixz = (float(one) for one in body["inertia"])
        inertia = np.array([[ixx, ixy, ixz], [ixy, iyy, iyz], [ixz, iyz, izz]])
        velocity = arrays[f"body.{index}.velocity"]
        spin = arrays[f"body.{index}.angular_velocity"]
        turn = arrays[f"body.{index}.rotation"].reshape(-1, 3, 3)
        rotated = turn @ inertia @ np.transpose(turn, (0, 2, 1))
        total += 0.5 * mass * np.einsum("ij,ij->i", velocity, velocity)
        total += 0.5 * np.einsum("ij,ijk,ik->i", spin, rotated, spin)
    return total


def power_balance(deck: dict[str, Any], arrays: dict[str, Any]) -> float | None:
    """일률 어긋남(%) — max |dKE/dt - (구동 + 중력 일률)| / 그 크기의 최대. 아무것도 움직이지
    않으면(일률이 다 0) `None`."""
    time = np.asarray(arrays["time"], dtype=float)
    if time.size < 3:
        return None
    energy = kinetic_energy(deck, arrays)
    gravity = np.asarray((deck.get("gravity") or {}).get("vector") or [0.0, 0.0, 0.0])
    parts: list[np.ndarray] = []
    for index, body in enumerate(deck["bodies"]):
        parts.append(float(body["mass"]) * arrays[f"body.{index}.velocity"] @ gravity)
    breaks: list[float] = []
    for index, driver in enumerate(deck["drivers"]):
        speed = np.array([deck_io.angular_speed(driver, float(one)) for one in time])
        parts.append(arrays[f"driver.{index}.effort"] * speed)
        breaks += [0.0, *(float(pair[0]) for pair in driver.get("table") or [])]
    supplied = np.sum(parts, axis=0) if parts else np.zeros_like(time)
    change = (energy[2:] - energy[:-2]) / (time[2:] - time[:-2])
    inner = np.arange(1, time.size - 1)
    # 꺾인 점을 걸친 차분과, 그 뒤 승수가 가라앉는 동안(`SETTLE_STEPS`)은 뺀다. 모르는 값(NaN —
    # Mechanical 대조의 0 s 구동 토크, `ansys_map`)이 낀 줄도 뺀다.
    settle = SETTLE_STEPS * float(deck["time"]["step"])
    keep = np.array(
        [not any(time[i] - settle <= one <= time[i + 1] for one in breaks) for i in inner]
    )
    keep &= np.isfinite(change) & np.isfinite(supplied[inner])
    if not keep.any():
        return None
    size = np.abs(np.asarray(parts)).sum(axis=0)[inner] if parts else np.zeros(inner.size)
    scale = float(np.max(np.maximum(size, np.abs(change))[keep]))
    if scale <= 0 or not math.isfinite(scale):
        return None
    mismatch = np.abs(change - supplied[inner])[keep]
    return float(np.max(mismatch) / scale * 100.0)


def pose(
    deck: dict[str, Any], arrays: dict[str, Any], name: str
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """(무게중심 (M,3), 회전 (M,3,3), 처음 무게중심 (3,)) — 바닥이면 제자리 · 단위 행렬.
    Mechanical 대조가 조인트 모멘트를 base 쪽 점으로 옮길 때도 쓴다(`ansys_map`)."""
    count = len(arrays["time"])
    if deck_io.is_ground(name):
        return np.zeros((count, 3)), np.broadcast_to(np.eye(3), (count, 3, 3)), np.zeros(3)
    index = next(i for i, one in enumerate(deck["bodies"]) if one["name"] == name)
    return (
        arrays[f"body.{index}.position"],
        arrays[f"body.{index}.rotation"].reshape(-1, 3, 3),
        np.asarray(deck["bodies"][index]["center"], dtype=float),
    )


def residual(deck: dict[str, Any], arrays: dict[str, Any]) -> dict[str, Any]:
    """조인트마다 두 틀의 어긋남 최대 — `{"joints": {이름: (자리 m, 각 rad)}, "worst": 이름}`.

    회전: 원점이 붙고 Z 축이 나란한가(구동이 걸렸으면 Z 둘레 각이 구동 각인가). 미끄럼: base 의
    Z 축 밖으로 벗어나지 않고 돌지 않았나."""
    time = np.asarray(arrays["time"], dtype=float)
    drivers = {one["name"]: one for one in deck["drivers"]}
    found: dict[str, tuple[float, float]] = {}
    for joint in deck["joints"]:
        frame = np.asarray(joint["axes"], dtype=float).T  # 열이 x · y · z(전역)
        origin = np.asarray(joint["origin"], dtype=float)
        base_at, base_turn, base_center = pose(deck, arrays, joint["base"])
        act_at, act_turn, act_center = pose(deck, arrays, joint["action"])
        base_point = base_at + base_turn @ (origin - base_center)
        act_point = act_at + act_turn @ (origin - act_center)
        base_frame = base_turn @ frame
        act_frame = act_turn @ frame
        relative = np.transpose(base_frame, (0, 2, 1)) @ act_frame
        gap = act_point - base_point
        if joint["kind"] == "translational":
            axis = base_frame[:, :, 2]
            along = np.einsum("ij,ij->i", gap, axis)[:, None] * axis
            position = np.linalg.norm(gap - along, axis=1)
            trace = np.clip((np.trace(relative, axis1=1, axis2=2) - 1.0) / 2.0, -1.0, 1.0)
            angle = np.arccos(trace)
        else:
            position = np.linalg.norm(gap, axis=1)
            tilt = np.cross(base_frame[:, :, 2], act_frame[:, :, 2])
            angle = np.arctan2(
                np.linalg.norm(tilt, axis=1),
                np.einsum("ij,ij->i", base_frame[:, :, 2], act_frame[:, :, 2]),
            )
            if joint.get("driver") in drivers:
                driver = drivers[joint["driver"]]
                turned = np.arctan2(relative[:, 1, 0], relative[:, 0, 0])
                wanted = np.array([deck_io.angle_integral(driver, float(t)) for t in time])
                off = np.abs((turned - wanted + math.pi) % (2 * math.pi) - math.pi)
                angle = np.maximum(angle, off)
        found[joint["name"]] = (float(np.max(position)), float(np.max(angle)))
    worst = max(
        found,
        key=lambda name: max(
            found[name][0] / RESIDUAL_POSITION_M, found[name][1] / RESIDUAL_ANGLE_RAD
        ),
        default=None,
    )
    return {"joints": found, "worst": worst}


def too_loose(found: dict[str, Any]) -> tuple[str, float, float] | None:
    """문턱을 넘은 조인트 — (이름, 자리 m, 각 rad), 없으면 `None`."""
    worst = found.get("worst")
    if worst is None:
        return None
    position, angle = found["joints"][worst]
    if position > RESIDUAL_POSITION_M or angle > RESIDUAL_ANGLE_RAD:
        return worst, position, angle
    return None
