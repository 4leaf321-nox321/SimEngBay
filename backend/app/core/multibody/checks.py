"""다물체 결과를 **스스로 보는 셈** — 솔버와 상관없이 덱과 이력만으로(ADR 0017, 설계 초안 5.4).

정답을 모르는 운영 점에서도 설정 · 질량 · 기구 실수를 잡으려는 것이다(구조 쪽 `mass_warning`
과 같은 자리). 셋이다.

- **일률 점검**(`power_balance`) — Σ 들어온 일률 = d(운동 에너지)/dt. 들어온 일률은 중력 ·
  구동(힘 · 토크 x 구동 빠르기) · 스프링 · 부싱 · 바디 외력 · 외부 토크다(`supplied`, M-4 설계
  2.2 - 2.4). 운동 에너지는 속도에서, 미분은 출력 시각의 중앙 차분으로 셈한다 — 가속도로 셈하면
  항등식이라 ρ∞ 실수를 못 잡는다(크랭크에서 ρ∞ = 1 이면 102 % 어긋난다, 0.8 이면 0.02 %
  아래). 구동 · 외력 시간 표의 꺾인 점 옆은 뺀다(가속도가 뛰어 차분이 틀린다).
- **구속 잔차**(`residual`) — 풀이 뒤 조인트의 두 틀이 정말 붙어 있나(자리 · 축 · 구동 각 ·
  구동 거리). 과구속이면 Exudyn 이 특이 야코비안을 무시하고 푸는데(`ignoreSingularJacobian`),
  진짜로 모순된 조인트(축이 어긋난 둘)도 그렇게 「풀린」 것처럼 지나간다 — 여기서 잡는다.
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
#: 조인트 종류 → 묶는 성분(번호는 `COMPONENTS`). 구동이 걸리면 그 축도 묶는다(`held`).
HELD = {
    "fixed": (0, 1, 2, 3, 4, 5),
    "revolute": (0, 1, 2, 3, 4),
    "translational": (0, 1, 3, 4, 5),
    "cylindrical": (0, 1, 3, 4),
    "spherical": (0, 1, 2),
}
#: 영공간을 가를 때의 특이값 문턱(가장 큰 값의 비율).
RANK_TOLERANCE = 1e-9
#: 일률 점검이 이 비율(%)을 넘으면 알린다.
POWER_WARNING_PCT = 1.0
#: 구동 · 외력 시간 표의 꺾인 점(가속도가 뛰는 곳 — 0 s 포함) 뒤 일률 점검에서 빼는 걸음
#: 수. generalized-α(ρ∞ 0.8)는 그 뒤 몇십 걸음 동안 라그랑주 승수(반력 · 구동 토크)를 흔든다 —
#: 실측(회전체 · 크랭크): 꺾인 점 뒤 30 걸음 2 %, 50 걸음 0.07 %, 60 걸음 0.01 % 아래.
SETTLE_STEPS = 60
#: 자리 구동의 꺾인 점 뒤 빼는 걸음 수 — 빠르기가 튀어 충격이 0.1 s(1 ms 걸음 100) 남짓
#: 간다(M-4 설계 2.2, 진자 90°/1 s 실측).
POSITION_SETTLE_STEPS = 100
#: 구속 잔차의 문턱 — 자리 1 µm, 각 1 µrad. 풀이가 맞으면 1e-10 언저리다(세 픽스처 실측).
RESIDUAL_POSITION_M = 1e-6
RESIDUAL_ANGLE_RAD = 1e-6


def held(deck: dict[str, Any], joint: dict[str, Any]) -> tuple[int, ...]:
    """조인트가 묶는 반력 성분(번호는 `COMPONENTS`) — 종류의 것에 구동 축(회전 구동의 Z
    모멘트, 미끄럼 구동의 Z 힘)을 더한다."""
    found = set(HELD[joint["kind"]])
    found.update(deck_io.component(one) for one in deck_io.drivers_of(deck, joint))
    return tuple(sorted(found))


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
        for component in held(deck, joint):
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
    """(중복 구속 수, 조인트 → 하나로 정해지지 않는 성분). 구동이 정하는 성분(회전 구동의
    `moment.z`, 미끄럼 구동의 `force.z`)은 반력이 아니라 구동 토크 · 힘이라 목록에 그대로
    남는다 — 추출이 그 성분을 구동 이력으로 가른다(`extract`)."""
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
    constraints = sum(len(held(deck, one)) for one in deck["joints"])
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


def supplied(deck: dict[str, Any], arrays: dict[str, Any]) -> list[np.ndarray]:
    """들어온 일률(W)의 항들 — 중력 · 구동 · 스프링 · 부싱 · 바디 외력 · 외부 토크(M-4 설계
    2.2 - 2.4). 힘 요소 · 외력 항은 어댑터가 남긴 `element.*` · `load.*` 을 읽는다
    (`histories`)."""
    time = np.asarray(arrays["time"], dtype=float)
    gravity = np.asarray((deck.get("gravity") or {}).get("vector") or [0.0, 0.0, 0.0])
    parts: list[np.ndarray] = []
    for index, body in enumerate(deck["bodies"]):
        parts.append(float(body["mass"]) * arrays[f"body.{index}.velocity"] @ gravity)
    for index, driver in enumerate(deck["drivers"]):
        # 구동 빠르기 — 회전은 rad/s, 미끄럼은 m/s(배율 표의 닫힌 꼴, `deck.drive`).
        speed = np.array([deck_io.drive(driver, float(one))[1] for one in time])
        parts.append(arrays[f"driver.{index}.effort"] * speed)
    for index, element in enumerate(deck.get("force_elements") or []):
        key = f"element.{index}"
        if element["kind"] == "spring_damper":
            length = np.asarray(arrays[f"{key}.length"], dtype=float)
            stretch = np.einsum(
                "ij,ij->i", arrays[f"{key}.displacement"], arrays[f"{key}.velocity"]
            )
            rate = np.divide(stretch, length, out=np.zeros_like(length), where=length > 0)
            # 당김(+) x 늘어나는 빠르기 만큼 바디가 일을 잃는다.
            parts.append(-np.asarray(arrays[f"{key}.force"], dtype=float) * rate)
        else:
            parts.append(
                -(
                    np.einsum("ij,ij->i", arrays[f"{key}.force"], arrays[f"{key}.velocity"])
                    + np.einsum(
                        "ij,ij->i", arrays[f"{key}.moment"], arrays[f"{key}.angular_velocity"]
                    )
                )
            )
    bodies = {one["name"]: index for index, one in enumerate(deck["bodies"])}
    for index, load in enumerate(deck.get("body_loads") or []):
        body = bodies[load["body"]]
        vector = arrays[f"load.{index}.vector"]
        spin = arrays[f"body.{body}.angular_velocity"]
        if load["kind"] == "force":
            turn = arrays[f"body.{body}.rotation"].reshape(-1, 3, 3)
            arm = turn @ (
                np.asarray(load["origin"], dtype=float)
                - np.asarray(deck["bodies"][body]["center"], dtype=float)
            )
            moving = arrays[f"body.{body}.velocity"] + np.cross(spin, arm)
            parts.append(np.einsum("ij,ij->i", vector, moving))
        else:
            parts.append(np.einsum("ij,ij->i", vector, spin))
    return parts


def power_balance(deck: dict[str, Any], arrays: dict[str, Any]) -> float | None:
    """일률 어긋남(%) — max |dKE/dt - 들어온 일률| / 그 크기의 최대. 아무것도 움직이지
    않으면(일률이 다 0, 또는 처음 자리에서 구속 잔차 문턱만큼도 움직이지 않았으면 — `_still`)
    `None`."""
    time = np.asarray(arrays["time"], dtype=float)
    if time.size < 3 or _still(deck, arrays):
        return None
    energy = kinetic_energy(deck, arrays)
    parts = supplied(deck, arrays)
    total = np.sum(parts, axis=0) if parts else np.zeros_like(time)
    change = (energy[2:] - energy[:-2]) / (time[2:] - time[:-2])
    inner = np.arange(1, time.size - 1)
    # 꺾인 점을 걸친 차분과, 그 뒤 승수가 가라앉는 동안(`SETTLE_STEPS` — 자리 구동이면
    # `POSITION_SETTLE_STEPS`)은 뺀다. 모르는 값(NaN — Mechanical 대조의 0 s 구동 토크,
    # `ansys_map`)이 낀 줄도 뺀다.
    step = float(deck["time"]["step"])
    cuts: list[tuple[float, float]] = [(0.0, SETTLE_STEPS * step)]
    for driver in deck["drivers"]:
        steps = POSITION_SETTLE_STEPS if deck_io.positional(driver) else SETTLE_STEPS
        cuts += [(one, steps * step) for one in deck_io.breaks(driver)]
    for load in deck.get("body_loads") or []:
        cuts += [(one, SETTLE_STEPS * step) for one in deck_io.breaks(load)]
    keep = np.array(
        [not any(time[i] - settle <= at <= time[i + 1] for at, settle in cuts) for i in inner]
    )
    keep &= np.isfinite(change) & np.isfinite(total[inner])
    if not keep.any():
        return None
    size = np.abs(np.asarray(parts)).sum(axis=0)[inner] if parts else np.zeros(inner.size)
    scale = float(np.max(np.maximum(size, np.abs(change))[keep]))
    if scale <= 0 or not math.isfinite(scale):
        return None
    mismatch = np.abs(change - total[inner])[keep]
    return float(np.max(mismatch) / scale * 100.0)


def _still(deck: dict[str, Any], arrays: dict[str, Any]) -> bool:
    """바디가 모두 처음 자리 · 자세에서 구속 잔차 문턱(`RESIDUAL_POSITION_M` ·
    `RESIDUAL_ANGLE_RAD`)보다 덜 움직였나 — 그러면 일률은 셈 찌꺼기끼리의 비다. Mechanical
    대조의 고정 외팔(M-4b 실측)은 속도가 1e-31 m/s 언저리라 「100 % 어긋남」 이 나왔다."""
    for index in range(len(deck["bodies"])):
        place = np.asarray(arrays[f"body.{index}.position"], dtype=float)
        turn = np.asarray(arrays[f"body.{index}.rotation"], dtype=float)
        if float(np.max(np.abs(place - place[0]))) >= RESIDUAL_POSITION_M:
            return False
        if float(np.max(np.abs(turn - turn[0]))) >= RESIDUAL_ANGLE_RAD:
            return False
    return True


def pose(
    deck: dict[str, Any], arrays: dict[str, Any], name: str
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """(무게중심 (M,3), 회전 (M,3,3), 처음 무게중심 (3,)) — 바닥이면 제자리 · 단위 행렬.
    Exudyn 반력을 계약의 틀 · 점으로 옮길 때도 쓴다(`exudyn_adapter._to_contract`)."""
    count = len(arrays["time"])
    if deck_io.is_ground(name):
        return np.zeros((count, 3)), np.broadcast_to(np.eye(3), (count, 3, 3)), np.zeros(3)
    index = next(i for i, one in enumerate(deck["bodies"]) if one["name"] == name)
    return (
        arrays[f"body.{index}.position"],
        arrays[f"body.{index}.rotation"].reshape(-1, 3, 3),
        np.asarray(deck["bodies"][index]["center"], dtype=float),
    )


def _rotation(axes: Any) -> np.ndarray:
    """조인트 틀(행이 x · y · z, 전역) → 가장 가까운 회전 행렬(열이 x · y · z). 점 파일의
    좌표계 축은 여섯 자리라(30° 면 0.866025 · 0.5) 정규 직교에서 1e-6 쯤 어긋나고, 두 틀의 상대
    회전을 arccos((tr R - 1)/2) 로 재면 그 어긋남 ε 이 √(2ε) 로 커진다 — 30° 틀의 고정 ·
    미끄럼은 붙어 있어도 0 s 부터 0.00118 rad 였다(M-4c 의 파트끼리 조인트 실측). 극분해(SVD 의
    U Vᵀ)로 고친다."""
    left, _scale, right = np.linalg.svd(np.asarray(axes, dtype=float).T)
    rotation: np.ndarray = left @ right
    return rotation


def residual(deck: dict[str, Any], arrays: dict[str, Any]) -> dict[str, Any]:
    """조인트마다 두 틀의 어긋남 최대 — `{"joints": {이름: (자리 m, 각 rad)}, "worst": 이름}`.

    자리: 원점이 붙었나(미끄럼 · 원통은 base 의 Z 축 밖으로 벗어났나). 각: 회전 · 원통은 Z 축이
    나란한가, 미끄럼 · 고정은 돌지 않았나, 구면은 보지 않는다. 구동이 걸렸으면 그 축의 자리도
    본다 — 회전 구동은 Z 둘레 각, 미끄럼 구동은 Z 거리가 구동의 것인가(`deck.drive`). 틀은
    가장 가까운 회전으로 고쳐 잰다(`_rotation`)."""
    time = np.asarray(arrays["time"], dtype=float)
    found: dict[str, tuple[float, float]] = {}
    for joint in deck["joints"]:
        frame = _rotation(joint["axes"])  # 열이 x · y · z(전역)
        origin = np.asarray(joint["origin"], dtype=float)
        base_at, base_turn, base_center = pose(deck, arrays, joint["base"])
        act_at, act_turn, act_center = pose(deck, arrays, joint["action"])
        base_point = base_at + base_turn @ (origin - base_center)
        act_point = act_at + act_turn @ (origin - act_center)
        base_frame = base_turn @ frame
        act_frame = act_turn @ frame
        relative = np.transpose(base_frame, (0, 2, 1)) @ act_frame
        gap = act_point - base_point
        axis = base_frame[:, :, 2]
        along = np.einsum("ij,ij->i", gap, axis)
        kind = joint["kind"]
        if kind in ("translational", "cylindrical"):
            position = np.linalg.norm(gap - along[:, None] * axis, axis=1)
        else:
            position = np.linalg.norm(gap, axis=1)
        if kind in ("translational", "fixed"):
            trace = np.clip((np.trace(relative, axis1=1, axis2=2) - 1.0) / 2.0, -1.0, 1.0)
            angle = np.arccos(trace)
        elif kind == "spherical":
            angle = np.zeros(time.size)
        else:
            tilt = np.cross(axis, act_frame[:, :, 2])
            angle = np.arctan2(
                np.linalg.norm(tilt, axis=1), np.einsum("ij,ij->i", axis, act_frame[:, :, 2])
            )
        for driver in deck_io.drivers_of(deck, joint):
            wanted = np.array([deck_io.drive(driver, float(t))[0] for t in time])
            if deck_io.turns(driver):
                turned = np.arctan2(relative[:, 1, 0], relative[:, 0, 0])
                off = np.abs((turned - wanted + math.pi) % (2 * math.pi) - math.pi)
                angle = np.maximum(angle, off)
            else:
                position = np.maximum(position, np.abs(along - wanted))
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
