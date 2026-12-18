"""Mechanical 대조(ADR 0017 M-5)의 **대응** — 기구 덱(`mechanism.json`) ↔ Mechanical · MAPDL 의
말. **Ansys 없이 셈한다** — 시험이 Ansys 없이 본다.

`ansys_adapter` 가 이것으로 Mechanical 모델을 짓고(조인트 종류 · 좌표계 · 푼 성분),
Mechanical 이 쓴 입력 파일(`model.dat`)을 고치고(질량 · 관성 · 시간 이력 내보내기), 풀이 뒤
MAPDL 이 남긴 시간 이력(POST26 CSV)을 Exudyn 과 **같은 꼴의 이력**(`histories.npz`)으로
옮긴다. 그 뒤(`extract`)는 두 솔버가 같다.

## 실측으로 정한 것(M-5a 탐색 · M-5b · M-4b, 2026-12-18, 2025 R2 Student · Windows)

- **질량 · 관성은 점 파일 값으로 덮는다.** Mechanical 은 강체를 MASS21 한 점으로 보내고 그 값을
  형상 x Engineering Data 밀도(기본 구조용 강)로 잰다 — 알루미늄 파트면 2.9 배 무겁다. 입력
  파일의 강체 덩이(`r,` · `local,11` · 질량 절점 자리)를 점 파일의 질량 · 주관성 · 주축 ·
  무게중심으로 바꾼다(`patch`). MASS21 은 곱관성을 못 받아(`keyo,…,2,1` — 절점 좌표계의 대각
  셋) **주축으로 돌린 절점 좌표계**에 주관성을 준다. Mechanical 이 쓰는 꼴 그대로다(회전체:
  Mechanical 도 우리도 θzx = 19.6447°).
- **`local` 의 각은 θxy · θyz · θzx** — R = Rz(θxy) · Rx(θyz) · Ry(θzx)(움직이는 축 Z → X → Y).
  Mechanical 이 세운 좌표계의 `local` 줄로 확인했다(`local_angles`).
- **Mechanical 좌표계의 회전 변환은 움직이는 축으로 쌓인다** — 고정축 X → Y → Z 각
  (`euler_xyz`)은 Z → Y → X 차례로 넣어야 같은 축이 된다(`transformations`, 실측: X → Y → Z
  차례로 넣으면 다른 축이 나왔다).
- **미끄럼 조인트는 Mechanical 의 X 로 미끄러진다** — 좌표계를 (x', y', z') = (z, x, y) 로
  세우고 반력 성분을 되돌린다(`SLIDE_ORDER`).
- **반력 = -SMISC 1..6** — MPC184 의 구속력은 조인트가 base 쪽에 거는 힘의 base 틀(I 절점)
  성분이라, 조인트가 action 에 거는 힘(CompCore ADR 0014 의 12)으로 부호를 바꾼다. 구동 토크 =
  -SMISC 6, 구동이 걸린 회전 조인트의 Z 모멘트는 0 으로 둔다(Exudyn 과 같다). 모멘트는 MPC184
  가 잰 **action 쪽 조인트 점** 둘레 그대로다(실측: 바닥 미끄럼의 Z 모멘트가 0) — 계약의 점과
  같다(M-4a, CompCore 에 청한 Q1). Exudyn 쪽이 base 쪽 점에서 옮겨 온다
  (`exudyn_adapter._to_contract`).
- **원통(KEYOPT(1) 11 · KEYOPT(4) 1)도 같다** — 반력은 base 틀 성분, 모멘트는 action 쪽 점
  둘레라 미끄러진 거리와 상관없다(M-4b: 0.5 rad 돌며 1224 mm 떨어진 몸통의 평면 안 모멘트
  1e-13 N·mm, base 쪽 점이면 37.5 N·mm). 구면(15)은 모멘트 SMISC 4..6 이 0 이다.
- **고정은 모두 묶은 General(16)로 짓는다** — Mechanical 의 Fixed 조인트는 MPC184 가 아니다
  (바닥이면 원격 점의 `d,…,all`, 파트끼리면 접촉 요소의 강체 고리, M-4b).
- **회전 구동은 Joint Load 하나** — `dj,all,rotz|omgz|dmgz,%표%`(그 조인트 type 만 고른
  `esel` 사이). 풀린 자유도가 둘인 원통은 DOF 를 RotationZ 로 골라야 줄이 적힌다 — 고르지
  않으면 줄 없이 풀린다(`DriverPlan.pick_dof`, 입력 파일 확인 `_check_drives`).
- **바디 외력 · 외부 토크는 Remote Force · Moment** — 질량 절점에 MPC 로 이은 원격 점(돌리지
  않은 절점)에 전역 성분 `f`. 따라 돌지 않는다(M-4b 풀이: 바디외력의 가장 큰 각 180°, 기울인
  외부 토크의 반력 모멘트가 -X 그대로). Follower Load 를 켜도 성분 정의에서는 입력 파일이
  같았다.
- **수치 감쇠는 HHT-α**(α_m = 0)를 Exudyn 과 같은 ρ∞ 로(`integration`). generalized-α
  (α_m ≠ 0)는 MAPDL 에서 진폭 감쇠가 α_f · Δt 에 비례해 커서(탐색 9장) α_f 가 가장 작은
  HHT-α 를 쓴다. 풀이 로그가 되읽은 값으로 확인한다(`integration_echo`).
- **중복 구속은 풀어 준다** — 과구속 크랭크를 그대로 지으면 1.64 s 에 발산했다(탐색). 처음
  자세의 평형 행렬(`checks.equilibrium`)에서 빼도 계수가 그대로인 성분을 골라 General 조인트로
  푼다(`releases`). 빼도 되는 성분은 곧 하나로 정해지지 않는 성분이라, 결과는 Exudyn 처럼 그
  성분을 `undetermined` 로 적는다.
- **0 s 는 풀이에 없다**(`OUTRES,…,-N` 은 첫 걸음 뒤 N 점) — 자리 · 회전은 처음 자리, 속도는 0
  (정지에서 시작)으로 채우고, 반력 · 구동 토크 · 가속도는 모른다(NaN → `result.json` 의 null).
- **시간 이력은 POST26 이 CSV 로 쓴다**(같은 MAPDL 실행 안, `post26`) — DPF 0.16(서버 10.0)은
  강체 절점의 회전 속도 · 회전 가속도(OMG · DMG)를 못 읽는다(연산자가 없다, 실측). 값은 절점
  좌표계(주축) 성분이라 전역으로 돌린다.
"""

from __future__ import annotations

import itertools
import json
import math
import re
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

import numpy as np

from app.core.multibody import checks as mechanism_checks
from app.core.multibody import deck as deck_io
from app.core.multibody.exudyn_adapter import SPECTRAL_RADIUS
from app.core.stages import StageFailure

#: 모델링이 남기고 솔브가 읽는 대응 — 조인트 요소 · 질량 절점 번호, 푼 성분, 경고.
MAP_NAME = "ansys_map.json"
MAP_FORMAT = "simengbay.ansys-map/1"
#: Mechanical 세션의 단위계는 mm · N · t 로 못 박는다(`units.MM_N_TONNE`) — 형상이 mm 다.
MM = 1000.0
"""m → mm."""
TONNE = 1e-3
"""kg → t."""
T_MM2 = 1e3
"""kg·m² → t·mm²."""
#: 표준 중력(m/s²) — Mechanical 의 Earth Gravity 크기.
STANDARD_GRAVITY = 9.80665
#: 덮어쓴 값과 Mechanical 이 형상에서 잰 값이 이보다(%) 다르면 결과에 적는다(ADR 0017 M-5).
MASS_WARNING_PCT = 1.0
#: 조인트 종류 → 원래 풀어 둔 성분(우리 조인트 좌표계, `checks.COMPONENTS`).
NATURAL_FREE: dict[str, tuple[int, ...]] = {
    "fixed": (),
    "revolute": (5,),
    "translational": (2,),
    "cylindrical": (2, 5),
    "spherical": (3, 4, 5),
}
#: 덱의 조인트 종류 → Mechanical `JointType`(푼 성분이 없을 때). **고정은 모두 묶은
#: General** 로 짓는다 — Mechanical 의 Fixed 는 MPC184 가 아니라(바닥이면 `d,…,all`, 파트끼리면
#: 접촉 요소의 강체 고리, 실측 M-4b) 반력을 SMISC 로 읽을 요소가 없다.
MECHANICAL_TYPES = {
    "fixed": "General",
    "revolute": "Revolute",
    "translational": "Translational",
    "cylindrical": "Cylindrical",
    "spherical": "Spherical",
}
#: 한 조인트 안에서 풀어 볼 차례 — 모멘트(회전)를 힘(이동)보다 먼저.
RELEASE_ORDER = (3, 4, 5, 0, 1, 2)
#: 우리 성분 k ← SMISC 번호 `order[k]`(0 부터). 미끄럼은 Mechanical 좌표계가 (z, x, y) 다.
IDENTITY_ORDER = (0, 1, 2, 3, 4, 5)
SLIDE_ORDER = (1, 2, 0, 4, 5, 3)
#: MPC184 의 KEYOPT(1) — 입력 파일에서 조인트 종류를 확인한다(실측).
KEYOPT = {
    "Revolute": 6,
    "Translational": 10,
    "Cylindrical": 11,
    "Spherical": 15,
    "General": 16,
}
#: 회전축이 우리 Z 인 종류 — MPC184 의 KEYOPT(4) = 1(「Z Axis is revolute axis」, 실측)을
#: 견준다(0 이면 X 축이 회전축이라 반력 성분이 딴 축으로 나온다).
Z_AXIS_TYPES = ("Revolute", "Cylindrical")
#: 회전 구동 → (Mechanical `JointConditionType`, 표 값의 단위, MAPDL `DJ` 이름표) — 실측
#: (`dj,all,rotz|omgz|dmgz,%표%`, 그 조인트의 요소 종류만 골라 건다).
DRIVE_CONDITIONS: dict[str, tuple[str, str, str]] = {
    "angle": ("Rotation", "rad", "rotz"),
    "angular_velocity": ("RotationalVelocity", "rad sec^-1", "omgz"),
    "angular_acceleration": ("RotationalAcceleration", "rad sec^-2", "dmgz"),
}
#: 바디 하중 → MAPDL `F` 이름표(전역 성분 셋) · Mechanical 표 값의 단위(세션 mm · N).
LOAD_LABELS: dict[str, tuple[str, str, str]] = {
    "force": ("fx", "fy", "fz"),
    "torque": ("mx", "my", "mz"),
}
LOAD_UNITS = {"force": "N", "torque": "N mm"}
#: General 조인트의 회전 자유 → Mechanical `JointRotationDOFType` 이름.
ROTATION_TYPES: dict[frozenset[int], str] = {
    frozenset(): "FixAll",
    frozenset({3}): "FreeX",
    frozenset({4}): "FreeY",
    frozenset({5}): "FreeZ",
    frozenset({3, 4}): "FreeXFreeY",
    frozenset({4, 5}): "FreeYFreeZ",
    frozenset({3, 5}): "FreeXFreeZ",
    frozenset({3, 4, 5}): "FreeAll",
}
_AXES = ("X", "Y", "Z")

Vec = tuple[float, float, float]


# --- 수치 감쇠 ------------------------------------------------------------------------


@dataclass(frozen=True)
class Integration:
    """HHT-α 의 매개변수 — MAPDL `TINTP` 의 ALPHA(= beta) · DELTA(= gamma) · ALPHAF ·
    ALPHAM."""

    rho: float
    alpha_f: float
    alpha_m: float
    gamma: float
    beta: float


def integration(rho: float = SPECTRAL_RADIUS) -> Integration:
    """같은 ρ∞ 의 HHT-α — α_m = 0, α_f = (1 - ρ)/(1 + ρ), gamma = ½ + α_f,
    beta = ¼(1 + α_f)²."""
    alpha_f = (1.0 - rho) / (1.0 + rho)
    return Integration(
        rho=rho,
        alpha_f=alpha_f,
        alpha_m=0.0,
        gamma=0.5 + alpha_f,
        beta=0.25 * (1.0 + alpha_f) ** 2,
    )


def gravity_axis(vector: list[float] | None) -> str | None:
    """중력이 표준 크기이고 전역 축 하나를 따르면 Mechanical `GravityOrientationType` 이름
    (Earth Gravity 로 건다), 아니면 `None`(`ACEL` 명령으로 건다)."""
    if not vector:
        return None
    values = [float(one) for one in vector]
    size = math.sqrt(sum(one * one for one in values))
    if abs(size - STANDARD_GRAVITY) > 1e-9 * STANDARD_GRAVITY:
        return None
    for axis, value in enumerate(values):
        if abs(abs(value) - size) <= 1e-12 * size:
            sign = "Positive" if value > 0 else "Negative"
            return f"{sign}{_AXES[axis]}Axis"
    return None


def solution_commands(deck: dict[str, Any]) -> str:
    """해석에 붙이는 명령 조각 — 솔브 직전(Mechanical 의 `TINTP` 뒤)에 들어가 덮어쓴다.
    **ASCII 만** 쓴다(입력 파일의 글자 판이 OS 마다 다르다)."""
    plan = integration()
    lines = [
        f"! SimEngBay multibody: HHT-alpha (alpha_m = 0), rho_inf = {plan.rho:g}",
        "trnopt,full,,,,,hht",
        f"tintp,,{plan.beta:.9f},{plan.gamma:.9f},,,,,,,{plan.alpha_f:.9f},{plan.alpha_m:.9f}",
    ]
    vector = (deck.get("gravity") or {}).get("vector")
    if vector and gravity_axis(vector) is None:
        # Earth Gravity 는 축 여섯 방향 · 표준 크기만 받는다 — 그 밖은 ACEL(틀의 가속도 =
        # 중력의 반대, Mechanical 의 Earth Gravity 가 쓰는 꼴 그대로).
        acel = ",".join(f"{-float(one) * MM + 0.0:.15g}" for one in vector)
        lines += ["! SimEngBay multibody: gravity", f"acel,{acel}"]
    return "\n".join(lines) + "\n"


# --- 좌표계 · 주축 --------------------------------------------------------------------


def euler_xyz(axes: list[list[float]] | tuple[Vec, Vec, Vec]) -> Vec:
    """축 셋(전역 성분, x · y · z) → **고정축 X → Y → Z 회전각**(도) — R = Rz(c) Ry(b) Rx(a).
    `conditions.euler_xyz` 와 같은 셈이다(축 셋을 바로 받는다)."""
    x, y, z = ([float(one) for one in row] for row in axes)
    b = math.asin(max(-1.0, min(1.0, -x[2])))
    if abs(math.cos(b)) > 1e-9:
        a = math.atan2(y[2], z[2])
        c = math.atan2(x[1], x[0])
    else:  # pragma: no cover - 짐벌락(90도)에서는 한 쌍으로만 적을 수 있다
        a = math.atan2(-z[1], y[1])
        c = 0.0
    return (math.degrees(a), math.degrees(b), math.degrees(c))


def transformations(axes: list[list[float]] | tuple[Vec, Vec, Vec]) -> list[tuple[str, float]]:
    """Mechanical 좌표계에 넣을 회전 변환 — (축 이름, 도). 움직이는 축으로 쌓이므로 고정축
    X → Y → Z 를 Z → Y → X 차례로 넣는다(머리말). 0 인 회전은 뺀다."""
    a, b, c = euler_xyz(axes)
    return [
        (axis, angle) for axis, angle in (("Z", c), ("Y", b), ("X", a)) if abs(angle) > 1e-9
    ]


def principal(inertia: list[float] | tuple[float, ...]) -> tuple[np.ndarray, np.ndarray]:
    """[Ixx, Iyy, Izz, Ixy, Iyz, Ixz](텐서 성분, 부호 그대로) → (주관성 셋, R). R 의 열이
    주축(전역 성분)이고 R = 절점 → 전역이다.

    주축의 차례 · 부호는 **전역 축에 가장 가까운 것**으로 고른다 — 대각 텐서면 단위
    행렬(돌리지 않는다). 가장 큰 성분의 1e-12 보다 작은 곱관성은 0 으로 본다: 축대칭
    파트(Ixx = Iyy)에 셈 찌꺼기 곱관성(1e-20)이 붙으면 고유벡터가 45° 로 돌아 나온다 — 틀린
    값은 아니지만 입력 파일이 판마다 달라진다."""
    ixx, iyy, izz, ixy, iyz, ixz = (float(one) for one in inertia)
    tensor = np.array([[ixx, ixy, ixz], [ixy, iyy, iyz], [ixz, iyz, izz]])
    scale = float(np.max(np.abs(tensor))) or 1.0
    tensor[np.abs(tensor) < 1e-12 * scale] = 0.0
    if not np.any(tensor - np.diag(np.diag(tensor))):
        return np.diag(tensor).copy(), np.eye(3)
    values, vectors = np.linalg.eigh(tensor)
    best = max(
        itertools.permutations(range(3)),
        key=lambda order: sum(vectors[k, order[k]] ** 2 for k in range(3)),
    )
    turn = vectors[:, list(best)].copy()
    moments = values[list(best)].copy()
    for k in range(3):
        if turn[k, k] < 0:
            turn[:, k] = -turn[:, k]
    if np.linalg.det(turn) < 0:
        weakest = int(np.argmin(np.abs(np.diag(turn))))
        turn[:, weakest] = -turn[:, weakest]
    return moments, turn


def local_angles(turn: np.ndarray) -> Vec:
    """R(열이 축) → MAPDL `LOCAL` 의 (θxy, θyz, θzx)(도) — R = Rz(θxy) · Rx(θyz) · Ry(θzx)."""
    r = np.asarray(turn, dtype=float)
    b = math.asin(max(-1.0, min(1.0, float(r[2, 1]))))
    if abs(math.cos(b)) > 1e-9:
        a = math.atan2(-float(r[0, 1]), float(r[1, 1]))
        c = math.atan2(-float(r[2, 0]), float(r[2, 2]))
    else:  # pragma: no cover - 짐벌락 — θzx 를 0 으로 둔다
        a = math.atan2(float(r[1, 0]), float(r[0, 0]))
        c = 0.0
    # `+ 0.0` 은 -0.0 을 0.0 으로 편다(대응 파일에 「-0.0」 이 남지 않게).
    return (math.degrees(a) + 0.0, math.degrees(b) + 0.0, math.degrees(c) + 0.0)


def from_local_angles(angles: list[float] | tuple[float, ...]) -> np.ndarray:
    """`local_angles` 의 거꾸로 — (θxy, θyz, θzx)(도) → R."""
    a, b, c = (math.radians(float(one)) for one in angles)
    rz = np.array(
        [[math.cos(a), -math.sin(a), 0.0], [math.sin(a), math.cos(a), 0.0], [0, 0, 1]]
    )
    rx = np.array(
        [[1, 0, 0], [0.0, math.cos(b), -math.sin(b)], [0.0, math.sin(b), math.cos(b)]]
    )
    ry = np.array(
        [[math.cos(c), 0.0, math.sin(c)], [0, 1, 0], [-math.sin(c), 0.0, math.cos(c)]]
    )
    out: np.ndarray = rz @ rx @ ry
    return out


# --- 중복 구속 풀기 -------------------------------------------------------------------


def releases(deck: dict[str, Any]) -> dict[str, tuple[int, ...]]:
    """중복 구속을 없애려고 **풀 성분** — 조인트 이름 → 성분 번호(`checks.COMPONENTS`).

    규칙(결정적): 조인트를 덱(점 파일) 차례로, 한 조인트 안에서는 모멘트를 힘보다 먼저 보며,
    그 성분을 빼도 남은 평형 행렬의 계수가 그대로면 푼다 — 푼 수가 중복 구속 수가 되면 멈춘다.
    구동이 걸린 조인트는 풀지 않는다(구동 토크가 그 구속력이다). 계수가 그대로이니 남은 성분은
    서로 독립이고 자유도도 같다. 다 못 고르면 Mechanical 대조를 까닭과 함께 막는다(Exudyn 은
    중복 구속을 그대로 푼다)."""
    matrix, owners = mechanism_checks.equilibrium(deck)
    if not owners:
        return {}
    largest = float(np.linalg.svd(matrix, compute_uv=False)[0])
    rank = mechanism_checks.rank_of(matrix, largest)
    redundant = matrix.shape[1] - rank
    if redundant == 0:
        return {}
    column_of = {owner: index for index, owner in enumerate(owners)}
    keep = list(range(len(owners)))
    chosen: dict[str, list[int]] = {}
    count = 0
    for joint in deck["joints"]:
        if joint.get("drivers"):
            continue
        for component in RELEASE_ORDER:
            column = column_of.get((joint["name"], component))
            if column is None:
                continue
            trial = [one for one in keep if one != column]
            if mechanism_checks.rank_of(matrix[:, trial], largest) != rank:
                continue
            keep = trial
            chosen.setdefault(joint["name"], []).append(component)
            count += 1
            if count == redundant:
                return {name: tuple(sorted(found)) for name, found in chosen.items()}
    raise StageFailure(
        "mechanism_invalid",
        f"중복 구속 {redundant}개를 풀 성분을 고르지 못했습니다(구동이 걸린 조인트끼리"
        " 겹칩니다). Mechanical 대조는 이 기구를 풀지 않습니다. 솔버 \u2018exudyn\u2019 으로"
        " 푸십시오.",
        details={"redundant": redundant, "chosen": {k: list(v) for k, v in chosen.items()}},
    )


def released_names(released: dict[str, tuple[int, ...]]) -> dict[str, list[str]]:
    """푼 성분을 이름으로 — `{"크랭크 핀": ["force.z", "moment.x"]}`."""
    return {
        name: [mechanism_checks.COMPONENTS[one] for one in found]
        for name, found in released.items()
    }


# --- 짓는 계획 ------------------------------------------------------------------------


@dataclass(frozen=True)
class JointPlan:
    """조인트 하나를 Mechanical 에 어떻게 짓나 — 덱 차례 `index`."""

    index: int
    name: str
    kind: str
    base: str
    action: str
    mechanical: str
    """Mechanical `JointType` 이름 — Revolute · Translational · Cylindrical · Spherical ·
    General(고정 · 푼 조인트)."""
    tag: str
    """`JointElementAPDLName` — 입력 파일에 「SEB_J1 = 요소 번호」 로 적힌다(실측)."""
    axes: tuple[Vec, Vec, Vec]
    """Mechanical 좌표계의 축 x · y · z(전역 성분)."""
    origin_mm: Vec
    order: tuple[int, ...]
    """우리 성분 k(힘 x y z · 모멘트 x y z) ← SMISC `order[k]`(0 부터)."""
    released: tuple[int, ...]
    free_translations: tuple[bool, bool, bool]
    """General 의 X · Y · Z 이동이 풀렸나(그 밖의 종류는 쓰지 않는다)."""
    rotations: str
    """General 의 `JointRotationDOFType` 이름."""
    held_dofs: tuple[int, ...]
    """General 이 묶는 MAPDL 자유도(1 UX … 6 ROTZ) — 입력 파일의 `secjoint,rdof` 와 견준다."""
    driven: bool
    csv: str


@dataclass(frozen=True)
class BodyPlan:
    """파트 하나 — 질량 · 주관성 · 주축 · 무게중심(Mechanical 세션 단위 mm · t)."""

    index: int
    name: str
    tag: str
    """Mechanical 바디에 붙이는 이름 — 입력 파일의 「Elements for Body n 'SEB_B1'」 로 찾는다
    (한글 이름은 입력 파일에 「___」 로 깨져 적힌다, 실측)."""
    mass_t: float
    center_mm: Vec
    moments_t_mm2: Vec
    rotation: tuple[float, ...]
    """주축 R(절점 → 전역), 행 우선 아홉."""
    angles_deg: Vec
    csv: str


@dataclass(frozen=True)
class DriverPlan:
    """회전 구동 하나 — 조인트의 Z 회전에 거는 Mechanical Joint Load(시간 표)."""

    index: int
    name: str
    joint: str
    kind: str
    condition: str
    """Mechanical `JointConditionType` 이름 — Rotation · RotationalVelocity ·
    RotationalAcceleration."""
    unit: str
    """표 값의 단위(Mechanical `Quantity` 꼴) — rad · rad sec^-1 · rad sec^-2."""
    label: str
    """입력 파일의 `dj,all,<이름표>,…` — rotz · omgz · dmgz."""
    pick_dof: bool
    """조인트에 풀린 자유도가 둘 이상(원통)이면 DOF 를 RotationZ 로 골라야 한다 — 고르지 않으면
    Mechanical 이 `dj` 줄을 아예 쓰지 않는다(실측)."""
    table: tuple[tuple[float, float], ...]
    """(s, 값) — 덱의 배율 표 x 크기, 양 끝을 이었다(`driver_table`)."""


@dataclass(frozen=True)
class LoadPlan:
    """바디 하중 하나 — 바디 외력은 Remote Force, 외부 토크는 Moment(전역 성분 표)."""

    index: int
    name: str
    kind: str
    body: str
    tag: str
    """Mechanical 하중 이름 — 입력 파일에 「Remote Point Used by "SEB_L1"」 로 적힌다."""
    origin_mm: Vec
    """거는 점(처음 자리) — Remote Force 의 자리. 토크는 자리와 상관없다(짝힘)."""
    times: tuple[float, ...]
    values: tuple[Vec, ...]
    """시각마다 전역 성분 — 힘 N, 토크 N·mm(세션 단위)."""
    labels: tuple[str, str, str]
    """입력 파일의 `f,<절점>,<이름표>,…` — fx fy fz · mx my mz."""


@dataclass(frozen=True)
class Plan:
    bodies: tuple[BodyPlan, ...]
    joints: tuple[JointPlan, ...]
    released: dict[str, tuple[int, ...]]
    integration: Integration
    drivers: tuple[DriverPlan, ...] = ()
    loads: tuple[LoadPlan, ...] = ()


def plan(deck: dict[str, Any]) -> Plan:
    """덱 → 짓는 계획. 중복 구속이 있으면 풀 성분을 고른다(`releases`)."""
    free_of = releases(deck)
    bodies: list[BodyPlan] = []
    for index, body in enumerate(deck["bodies"]):
        moments, turn = principal(body["inertia"])
        center = tuple(float(one) * MM for one in body["center"])
        bodies.append(
            BodyPlan(
                index=index,
                name=body["name"],
                tag=f"SEB_B{index + 1}",
                mass_t=float(body["mass"]) * TONNE,
                center_mm=(center[0], center[1], center[2]),
                moments_t_mm2=(
                    float(moments[0]) * T_MM2,
                    float(moments[1]) * T_MM2,
                    float(moments[2]) * T_MM2,
                ),
                rotation=tuple(float(one) for one in turn.reshape(9)),
                angles_deg=local_angles(turn),
                csv=f"seb_b{index + 1}",
            )
        )
    joints: list[JointPlan] = []
    for index, joint in enumerate(deck["joints"]):
        rows = [tuple(float(one) for one in row) for row in joint["axes"]]
        axes: tuple[Vec, Vec, Vec] = (
            (rows[0][0], rows[0][1], rows[0][2]),
            (rows[1][0], rows[1][1], rows[1][2]),
            (rows[2][0], rows[2][1], rows[2][2]),
        )
        released = free_of.get(joint["name"], ())
        free = set(NATURAL_FREE[joint["kind"]]) | set(released)
        mechanical = "General" if released else MECHANICAL_TYPES[joint["kind"]]
        frame, order = axes, IDENTITY_ORDER
        if mechanical == "Translational":
            frame, order = (axes[2], axes[0], axes[1]), SLIDE_ORDER
        origin = tuple(float(one) * MM for one in joint["origin"])
        joints.append(
            JointPlan(
                index=index,
                name=joint["name"],
                kind=joint["kind"],
                base=joint["base"],
                action=joint["action"],
                mechanical=mechanical,
                tag=f"seb_j{index + 1}",
                axes=frame,
                origin_mm=(origin[0], origin[1], origin[2]),
                order=order,
                released=released,
                free_translations=(0 in free, 1 in free, 2 in free),
                rotations=ROTATION_TYPES[frozenset(free & {3, 4, 5})],
                held_dofs=tuple(k + 1 for k in range(6) if k not in free),
                driven=bool(joint.get("drivers")),
                csv=f"seb_j{index + 1}",
            )
        )
    end = float(deck["time"]["end"])
    kinds = {one["name"]: one["kind"] for one in deck["joints"]}
    drivers = []
    for index, driver in enumerate(deck["drivers"]):
        condition, unit, label = DRIVE_CONDITIONS[str(driver["kind"])]
        drivers.append(
            DriverPlan(
                index=index,
                name=driver["name"],
                joint=driver["joint"],
                kind=str(driver["kind"]),
                condition=condition,
                unit=unit,
                label=label,
                pick_dof=len(NATURAL_FREE[kinds[driver["joint"]]]) > 1,
                table=tuple(driver_table(driver, end)),
            )
        )
    loads = []
    for index, load in enumerate(deck.get("body_loads") or []):
        stamps = load_table(load, end)
        origin = tuple(float(one) * MM for one in load["origin"])
        loads.append(
            LoadPlan(
                index=index,
                name=load["name"],
                kind=load["kind"],
                body=load["body"],
                tag=f"SEB_L{index + 1}",
                origin_mm=(origin[0], origin[1], origin[2]),
                times=tuple(time_s for time_s, _ in stamps),
                values=tuple(vector for _, vector in stamps),
                labels=LOAD_LABELS[load["kind"]],
            )
        )
    return Plan(
        bodies=tuple(bodies),
        joints=tuple(joints),
        released=free_of,
        integration=integration(),
        drivers=tuple(drivers),
        loads=tuple(loads),
    )


def _padded(table: list[list[float]] | None, end: float) -> list[tuple[float, float]]:
    """배율 표 → MAPDL 표의 (s, 배율). 0 s 앞 · 끝 시각 뒤는 그 배율 그대로라(`deck.factor`)
    양 끝에 점을 더한다(MAPDL 이 표 밖을 늘이지 않게). 표가 비면 늘 1 이다."""
    pairs = [(float(t), float(f)) for t, f in table or []]
    if not pairs:
        return [(0.0, 1.0), (end, 1.0)]
    if pairs[0][0] > 0.0:
        pairs.insert(0, (0.0, pairs[0][1]))
    if pairs[-1][0] < end:
        pairs.append((end, pairs[-1][1]))
    return pairs


def driver_table(driver: dict[str, Any], end: float) -> list[tuple[float, float]]:
    """회전 구동의 표(s, rad · rad/s · rad/s²) — 덱의 배율 표 x 크기. 회전각은 처음 자세에서
    잰 각이고(읽기가 f(0) = 0 을 지킨다) 각속도 · 각가속도는 MAPDL 이 정지에서 적분한다 —
    덱의 `drive` 와 같은 뜻이다(CompCore 에 청한 Q3)."""
    value = float(driver["value"])
    return [(t, value * f) for t, f in _padded(driver.get("table"), end)]


def load_table(load: dict[str, Any], end: float) -> list[tuple[float, Vec]]:
    """바디 하중의 표(s, 전역 성분) — 덱의 벡터 x 배율, 세션 단위(힘 N, 토크 N·mm). 방향은
    공간에 고정이다(계약 — 따라 돌지 않는 힘)."""
    scale = MM if load["kind"] == "torque" else 1.0
    vector = [float(one) * scale for one in load["vector"]]
    out: list[tuple[float, Vec]] = []
    for time_s, size in _padded(load.get("table"), end):
        x, y, z = (one * size + 0.0 for one in vector)
        out.append((time_s, (x, y, z)))
    return out


# --- 입력 파일 읽기 · 고치기 ------------------------------------------------------------

_BODY_HEAD = re.compile(r"^/com,\*+\s*Elements for Body\s+(\d+)\s+'([^']*)'", re.I)
_RIGID = "send body as a rigid body"
_JOINT_HEAD = re.compile(r'^/com,\*+\s*Create Joint "', re.I)
_JOINT_TAG = re.compile(r"^\s*(?:\*set,\s*)?(seb_j\d+)\s*[=,]\s*([0-9.]+)", re.I)
_KEYOPT1 = re.compile(r"^\s*keyo,\s*_jid,\s*1,\s*(\d+)", re.I)
_KEYOPT4 = re.compile(r"^\s*keyo,\s*_jid,\s*4,\s*(\d+)", re.I)
_JOINT_TYPE = re.compile(r"^\s*\*set,\s*_jid\s*,\s*(\d+)", re.I)
_RDOF = re.compile(r"^\s*secjoint,\s*rdof\s*,([0-9 ,]+)", re.I)
_ELEMENT = re.compile(r"^\s*en,\s*(\d+)\s*,", re.I)
_REMOTE_HEAD = re.compile(r'^!\s*-+\s*Remote Point Used by\s+"([^"]*)"', re.I)
_PILOT = re.compile(r"^\s*\*set,\s*_npilot\s*,\s*(\d+)", re.I)
_ROTATED = re.compile(r"^\s*nrot,\s*(\d+)", re.I)
_PICK_TYPE = re.compile(r"^\s*esel,\s*s,\s*type,\s*,\s*(\d+)\s*$", re.I)
_DRIVE = re.compile(r"^\s*dj,\s*all,\s*([a-z]+)\s*,", re.I)
_NODAL_LOAD = re.compile(r"^\s*f,\s*(\d+)\s*,\s*([a-z]+)\s*,", re.I)
_FORMAT = re.compile(r"^\(\s*(\d+)i(\d+)\s*,\s*(\d+)e(\d+)\.(\d+)", re.I)
END_MARK = "/wb,file,end"


def _code(line: str) -> str:
    """명령 줄의 앞쪽(`!` 주석 뺌) — 소문자 · 앞뒤 칸 없이."""
    return line.split("!", 1)[0].strip().lower()


def _numbers(text: str) -> list[float]:
    out: list[float] = []
    for token in text.split(","):
        token = token.strip()
        out.append(float(token.replace("D", "E").replace("d", "e")) if token else 0.0)
    return out


@dataclass
class NodeLine:
    line: int
    int_width: int
    ints: int
    float_width: int
    xyz: Vec


@dataclass
class RigidBlock:
    tag: str
    type_id: int
    """요소 종류 번호(`et,<번호>,21`) — 풀이 로그의 「MASS SUMMARY BY ELEMENT TYPE」 가 이
    번호로 질량을 적는다."""
    real_id: int
    """실상수 번호(`r,<번호>,…`)."""
    node: int
    element: int
    real_line: int
    local_line: int
    real: tuple[float, ...]
    local: tuple[float, ...]
    """(x, y, z, θxy, θyz, θzx) — 좌표계 번호 · 종류는 `local_head`."""
    local_head: str
    """`local,11,0` 처럼 값 앞 칸."""


@dataclass
class JointBlock:
    element: int
    keyopt: int | None
    rdof: tuple[int, ...] | None
    type_id: int | None = None
    """요소 종류 번호(`*set,_jid,<번호>`) — 구동의 `esel,s,type,,<번호>` 가 이것을 고른다."""
    keyopt4: int | None = None


@dataclass
class RemoteBlock:
    """하중이 쓰는 원격 점 — 파일럿 절점과 그것을 잇는 강체의 질량 절점(`en,<요소>,<질량>,
    <파일럿>`)."""

    pilot: int
    mass_node: int | None
    rotated: bool
    """파일럿 절점을 돌렸나(`nrot`) — 돌렸으면 `f` 의 성분이 전역이 아니다."""


@dataclass
class InputDeck:
    """Mechanical 이 쓴 입력 파일 — 줄(끝 글자 그대로)과 우리가 찾는 자리."""

    lines: list[str]
    nodes: dict[int, NodeLine]
    rigid: dict[str, RigidBlock]
    joints: dict[str, JointBlock]
    end_line: int
    remote: dict[str, RemoteBlock] = field(default_factory=dict)
    """하중 이름(「Remote Point Used by "…"」) → 원격 점."""
    drives: list[tuple[int | None, str]] = field(default_factory=list)
    """`dj,all,<이름표>` 마다 (그 앞 `esel,s,type,,<번호>` 의 번호, 이름표)."""
    nodal: list[tuple[int, str]] = field(default_factory=list)
    """`f,<절점>,<이름표>,…` 마다 (절점, 이름표)."""


def read_input(raw: bytes) -> InputDeck:
    """입력 파일(바이트) → 줄 · 질량 절점 · 강체 덩이 · 조인트 요소. **latin-1 로 읽는다**
    — Mechanical 이 한글 이름을 OS 글자 판(cp949 등)으로 주석에 적어도 바이트가 그대로
    돌아간다."""
    lines = raw.decode("latin-1").splitlines(keepends=True)
    nodes: dict[int, NodeLine] = {}
    rigid: dict[str, RigidBlock] = {}
    elements: dict[int, JointBlock] = {}
    tags: dict[str, int] = {}
    remote: dict[str, RemoteBlock] = {}
    drives: list[tuple[int | None, str]] = []
    nodal: list[tuple[int, str]] = []
    picked: int | None = None
    end_line = -1
    index = 0
    while index < len(lines):
        text = lines[index].rstrip("\r\n")
        code = _code(text)
        if code.startswith("nblock"):
            index = _read_nblock(lines, index, nodes)
            continue
        head = _BODY_HEAD.match(text)
        if head:
            index = _read_body(lines, index, head.group(2).strip(), rigid)
            continue
        if _JOINT_HEAD.match(text):
            index = _read_joint(lines, index, elements, tags)
            continue
        used = _REMOTE_HEAD.match(text)
        if used:
            index = _read_remote(lines, index, used.group(1), remote)
            continue
        tag = _JOINT_TAG.match(text)
        if tag:
            tags[tag.group(1).lower()] = int(float(tag.group(2)))
        found = _PICK_TYPE.match(code)
        if found:
            picked = int(found.group(1))
        elif code.startswith("esel,all"):
            picked = None
        found = _DRIVE.match(code)
        if found:
            drives.append((picked, found.group(1).lower()))
        found = _NODAL_LOAD.match(code)
        if found:
            nodal.append((int(found.group(1)), found.group(2).lower()))
        if code.startswith(END_MARK):
            end_line = index
        index += 1
    joints = {
        name: elements.get(number, JointBlock(element=number, keyopt=None, rdof=None))
        for name, number in tags.items()
    }
    return InputDeck(
        lines=lines,
        nodes=nodes,
        rigid=rigid,
        joints=joints,
        end_line=end_line,
        remote=remote,
        drives=drives,
        nodal=nodal,
    )


def _read_nblock(lines: list[str], index: int, nodes: dict[int, NodeLine]) -> int:
    form = _FORMAT.match(lines[index + 1].strip()) if index + 1 < len(lines) else None
    if form is None:
        return index + 1
    ints, int_width = int(form.group(1)), int(form.group(2))
    float_width = int(form.group(4))
    at = index + 2
    while at < len(lines):
        text = lines[at].rstrip("\r\n")
        if text.strip().startswith("-1") or not text.strip():
            return at + 1
        number = int(text[:int_width])
        start = ints * int_width
        xyz = tuple(
            float(text[start + k * float_width : start + (k + 1) * float_width])
            for k in range(3)
        )
        nodes[number] = NodeLine(
            line=at,
            int_width=int_width,
            ints=ints,
            float_width=float_width,
            xyz=(xyz[0], xyz[1], xyz[2]),
        )
        at += 1
    return at


def _read_body(lines: list[str], index: int, tag: str, rigid: dict[str, RigidBlock]) -> int:
    found: dict[str, Any] = {}
    at = index + 1
    while at < len(lines):
        text = lines[at].rstrip("\r\n")
        code = _code(text)
        if _BODY_HEAD.match(text) or code.startswith("/wb,elem,end"):
            break
        if _RIGID in text.lower():
            found["rigid"] = True
        elif code.startswith("et,") and "type_id" not in found:
            found["type_id"] = int(float(code.split(",")[1]))
        elif code.startswith("r,") and "real_line" not in found:
            parts = code.split(",", 2)
            found["real_id"] = int(float(parts[1]))
            found["real_line"] = at
            found["real"] = tuple(_numbers(parts[2]))
        elif code.startswith("local,") and "local_line" not in found:
            parts = code.split(",", 3)
            found["local_line"] = at
            found["local_head"] = ",".join(parts[:3])
            found["local"] = tuple(_numbers(parts[3]))
        elif code.startswith("en,") and "element" not in found:
            parts = code.split(",")
            found["element"] = int(float(parts[1]))
            found["node"] = int(float(parts[2]))
        at += 1
    needed = ("rigid", "type_id", "real_line", "local_line", "element")
    if all(key in found for key in needed):
        rigid[tag] = RigidBlock(
            tag=tag,
            type_id=found["type_id"],
            real_id=found["real_id"],
            node=found["node"],
            element=found["element"],
            real_line=found["real_line"],
            local_line=found["local_line"],
            real=found["real"],
            local=found["local"],
            local_head=found["local_head"],
        )
    return at


def _read_joint(
    lines: list[str], index: int, elements: dict[int, JointBlock], tags: dict[str, int]
) -> int:
    keyopt: int | None = None
    keyopt4: int | None = None
    type_id: int | None = None
    rdof: tuple[int, ...] | None = None
    element: int | None = None
    at = index + 1
    while at < len(lines):
        text = lines[at].rstrip("\r\n")
        if text.lower().startswith("/com,***"):
            break
        found = _KEYOPT1.match(text)
        if found:
            keyopt = int(found.group(1))
        found = _KEYOPT4.match(text)
        if found:
            keyopt4 = int(found.group(1))
        found = _JOINT_TYPE.match(text)
        if found:
            type_id = int(found.group(1))
        found = _RDOF.match(text)
        if found:
            rdof = tuple(int(one) for one in found.group(1).replace(" ", "").split(",") if one)
        found = _ELEMENT.match(text)
        if found and element is None:
            element = int(found.group(1))
        found = _JOINT_TAG.match(text)
        if found:
            tags[found.group(1).lower()] = int(float(found.group(2)))
        at += 1
    if element is not None:
        elements[element] = JointBlock(
            element=element, keyopt=keyopt, rdof=rdof, type_id=type_id, keyopt4=keyopt4
        )
    return at


def _read_remote(
    lines: list[str], index: int, name: str, remote: dict[str, RemoteBlock]
) -> int:
    """「Remote Point Used by "<이름>"」 덩이 — 파일럿 절점(`*set,_npilot,<번호>`), 그것을 잇는
    질량 절점(`en,<요소>,<질량>,<파일럿>`), 돌렸나(`nrot,<파일럿>`)."""
    pilot: int | None = None
    mass_node: int | None = None
    rotated = False
    at = index + 1
    while at < len(lines):
        text = lines[at].rstrip("\r\n")
        if text.lower().startswith("/com,***") or _REMOTE_HEAD.match(text):
            break
        code = _code(text)
        found = _PILOT.match(code)
        if found:
            pilot = int(found.group(1))
        elif code.startswith("en,"):
            fields = [one.strip() for one in code.split(",")[1:]]
            if pilot is not None and len(fields) >= 3 and fields[-1] == str(pilot):
                mass_node = int(fields[-2]) if fields[-2] else None
        else:
            found = _ROTATED.match(code)
            if found and pilot is not None and int(found.group(1)) == pilot:
                rotated = True
        at += 1
    if pilot is not None:
        remote[name] = RemoteBlock(pilot=pilot, mass_node=mass_node, rotated=rotated)
    return at


def _float_field(value: float, width: int) -> str:
    digits = max(1, width - 8)
    return f"{value + 0.0:{width}.{digits}E}"


def _command(numbers: list[float] | tuple[float, ...]) -> str:
    # `+ 0.0` 은 -0.0 을 0.0 으로 편다(입력 파일에 「-0」 이 남지 않게).
    return ",".join(f"{float(one) + 0.0:.15g}" for one in numbers)


def check_input(found: InputDeck, drawn: Plan, deck: dict[str, Any]) -> None:
    """Mechanical 이 **우리가 지은 대로** 썼나 — 강체 덩이 · 조인트 요소 · 종류(KEYOPT) ·
    General 의 묶은 자유도 · 시간 설정 · 출력. 어긋나면 풀기 전에 멈춘다(엉뚱한 모델이 그럴듯한
    시간 이력을 낸다)."""
    problems: list[str] = []
    if found.end_line < 0:
        problems.append(f"입력 파일 끝 표지({END_MARK})가 없습니다")
    for body in drawn.bodies:
        block = found.rigid.get(body.tag)
        if block is None:
            problems.append(f"파트 「{body.name}」({body.tag})의 강체 덩이가 없습니다")
        elif block.node not in found.nodes:
            problems.append(f"파트 「{body.name}」 의 질량 절점 {block.node} 이 없습니다")
    for joint in drawn.joints:
        found_joint = found.joints.get(joint.tag)
        if found_joint is None:
            problems.append(f"조인트 「{joint.name}」({joint.tag})의 요소가 없습니다")
            continue
        wanted = KEYOPT[joint.mechanical]
        if found_joint.keyopt != wanted:
            problems.append(
                f"조인트 「{joint.name}」 의 종류가 다릅니다(KEYOPT(1) {found_joint.keyopt},"
                f" 지은 것 {joint.mechanical} = {wanted})"
            )
        if joint.mechanical == "General" and tuple(sorted(found_joint.rdof or ())) != tuple(
            joint.held_dofs
        ):
            problems.append(
                f"조인트 「{joint.name}」 가 묶은 자유도가 다릅니다(입력 파일"
                f" {found_joint.rdof}, 지은 것 {joint.held_dofs})"
            )
        if joint.mechanical in Z_AXIS_TYPES and found_joint.keyopt4 != 1:
            problems.append(
                f"조인트 「{joint.name}」 의 회전축이 Z 가 아닙니다(KEYOPT(4)"
                f" {found_joint.keyopt4})"
            )
    problems += _check_drives(found, drawn)
    problems += _check_loads(found, drawn)
    plan_time = deck["time"]
    codes = [_code(line) for line in found.lines]
    steps = [one for one in codes if one.startswith("deltim,")]
    if len(steps) != 1:
        problems.append(f"시간 간격(deltim) 줄이 {len(steps)}개입니다")
    ends = [one for one in codes if one.startswith("time,")]
    if len(ends) != 1 or abs(
        _numbers(ends[0].split(",", 1)[1])[0] - float(plan_time["end"])
    ) > (1e-9 * float(plan_time["end"])):
        problems.append(f"끝 시각(time) 줄이 덱과 다릅니다: {ends}")
    if not any(one.startswith("autots,off") for one in codes):
        problems.append("자동 시간 간격이 꺼지지 않았습니다(autots,off 없음)")
    count = int(plan_time["output_count"])
    for item in ("nsol", "v", "a", "misc"):
        if not any(
            one.replace(" ", "").startswith(f"outres,{item},-{count}") for one in codes
        ):
            problems.append(f"결과 저장(outres,{item},-{count})이 없습니다")
    # 중력 — 마지막 `acel` 이 풀 때의 값이다(Earth Gravity 든 명령 조각이든). 틀의 가속도라
    # 중력의 반대다(실측: 중력 -Y → `acel,0.,9806.65,0.`).
    vector = (deck.get("gravity") or {}).get("vector")
    frame = [-float(one) * MM for one in vector] if vector else [0.0, 0.0, 0.0]
    acels = [one for one in codes if one.startswith("acel,")]
    written = (
        [*_numbers(acels[-1].split(",", 1)[1]), 0.0, 0.0, 0.0][:3] if acels else [0.0] * 3
    )
    size = max(1.0, math.sqrt(sum(one * one for one in frame)))
    if any(abs(a - b) > 1e-6 * size for a, b in zip(written, frame, strict=True)):
        problems.append(f"중력 가속도(acel)가 덱과 다릅니다(입력 파일 {written}, 덱 {frame})")
    if problems:
        raise StageFailure(
            "internal",
            "Mechanical 이 쓴 입력 파일이 지은 기구와 다릅니다: " + " · ".join(problems),
            details={"problems": problems},
        )


def _check_drives(found: InputDeck, drawn: Plan) -> list[str]:
    """구동마다 그 조인트의 요소 종류를 고른 `dj,all,<rotz|omgz|dmgz>` 줄이 하나씩 — 원통에
    DOF 를 고르지 않으면 Mechanical 이 줄을 쓰지 않아 구동 없이 풀린다(실측)."""
    problems: list[str] = []
    tags = {joint.name: joint.tag for joint in drawn.joints}
    for driver in drawn.drivers:
        block = found.joints.get(tags[driver.joint])
        wanted = (block.type_id if block else None, driver.label)
        if wanted[0] is None or found.drives.count(wanted) != 1:
            problems.append(
                f"구동 「{driver.name}」 이 조인트 「{driver.joint}」 에 걸리지 않았습니다"
                f"(dj,all,{driver.label} 이 요소 종류 {wanted[0]} 에 하나여야 합니다)"
            )
    if len(found.drives) != len(drawn.drivers):
        problems.append(
            f"구동(dj) 줄이 {len(found.drives)}개입니다(지은 구동 {len(drawn.drivers)}개)"
        )
    return problems


def _check_loads(found: InputDeck, drawn: Plan) -> list[str]:
    """바디 하중마다 원격 점 하나 — 그 파트의 질량 절점에 이어졌고, 돌리지 않았고(성분이
    전역), 바디 외력이면 자리가 거는 점이고, `f` 줄이 성분 셋에 다 있다."""
    problems: list[str] = []
    bodies = {body.name: body.tag for body in drawn.bodies}
    for load in drawn.loads:
        block = found.remote.get(load.tag)
        if block is None:
            problems.append(f"하중 「{load.name}」({load.tag})의 원격 점이 없습니다")
            continue
        rigid = found.rigid.get(bodies[load.body])
        if rigid is None or block.mass_node != rigid.node:
            problems.append(
                f"하중 「{load.name}」 이 파트 「{load.body}」 의 질량 절점에 이어지지"
                f" 않았습니다(원격 점 {block.pilot} → {block.mass_node})"
            )
        if block.rotated:
            problems.append(f"하중 「{load.name}」 의 원격 점이 돌려져 성분이 전역이 아닙니다")
        node = found.nodes.get(block.pilot)
        size = max(1.0, math.sqrt(sum(one * one for one in load.origin_mm)))
        if load.kind == "force" and (
            node is None or math.dist(node.xyz, load.origin_mm) > 1e-6 * size
        ):
            problems.append(
                f"하중 「{load.name}」 의 거는 점이 다릅니다(입력 파일"
                f" {node.xyz if node else None}, 지은 것 {load.origin_mm})"
            )
        missing = [one for one in load.labels if (block.pilot, one) not in found.nodal]
        if missing:
            problems.append(f"하중 「{load.name}」 의 성분 {', '.join(missing)} 이 없습니다")
    return problems


def patch(found: InputDeck, drawn: Plan, deck: dict[str, Any]) -> bytes:
    """질량 · 관성 · 무게중심을 점 파일 값으로, 시간 간격을 덱 값 그대로, 끝에 시간 이력
    내보내기(POST26)를 붙인 입력 파일(바이트)."""
    lines = list(found.lines)

    def put(at: int, text: str) -> None:
        old = lines[at]
        ending = old[len(old.rstrip("\r\n")) :] or "\n"
        lines[at] = text + ending

    for body in drawn.bodies:
        block = found.rigid[body.tag]
        node = found.nodes[block.node]
        m = body.mass_t
        put(
            block.real_line,
            f"r,{block.real_id},{_command((m, m, m, *body.moments_t_mm2))}",
        )
        put(
            block.local_line,
            f"{block.local_head},{_command((*body.center_mm, *body.angles_deg))}",
        )
        old = lines[node.line].rstrip("\r\n")
        head = old[: node.ints * node.int_width]
        tail = old[node.ints * node.int_width + 3 * node.float_width :]
        put(
            node.line,
            head
            + "".join(_float_field(one, node.float_width) for one in body.center_mm)
            + tail,
        )
    step = float(deck["time"]["step"])
    for at, line in enumerate(lines):
        code = _code(line)
        if code.startswith("deltim,"):
            given = _numbers(code.split(",", 1)[1])
            if any(abs(one - step) > 1e-12 * step for one in given[:3]):
                put(at, f"deltim,{step:.17g},{step:.17g},{step:.17g}")
    exports = post26(drawn, found)
    ending = lines[found.end_line][len(lines[found.end_line].rstrip("\r\n")) :] or "\n"
    lines.insert(found.end_line + 1, "".join(one + ending for one in exports.splitlines()))
    return "".join(lines).encode("latin-1")


def post26(drawn: Plan, found: InputDeck) -> str:
    """풀이 끝에 붙이는 **시간 이력 내보내기** — 조인트마다 SMISC 1..6, 파트마다 질량 절점의
    U · ROT / V · OMG / A · DMG(절점 좌표계). 묶음마다 변수 2..7 을 다시 정의하고 `STORE,NEW`
    로 새로 읽어 `*VWRITE` 로 CSV 를 쓴다(묶음 수에 끝이 없다). ASCII 만 쓴다."""
    out = [
        "! ===== SimEngBay multibody: time histories to CSV (POST26) =====",
        "/post1",
        "*get,_seb_nset,active,0,set,nset",
        "fini",
        "/post26",
        "numvar,20",
    ]
    groups: list[tuple[str, list[str]]] = []
    for joint in drawn.joints:
        element = found.joints[joint.tag].element
        groups.append(
            (
                joint.csv,
                [
                    f"esol,{k + 2},{element},,smisc,{k + 1},J{joint.index + 1}S{k + 1}"
                    for k in range(6)
                ],
            )
        )
    for body in drawn.bodies:
        node = found.rigid[body.tag].node
        for suffix, items in (
            (
                "u",
                (("U", "X"), ("U", "Y"), ("U", "Z"), ("ROT", "X"), ("ROT", "Y"), ("ROT", "Z")),
            ),
            (
                "v",
                (("V", "X"), ("V", "Y"), ("V", "Z"), ("OMG", "X"), ("OMG", "Y"), ("OMG", "Z")),
            ),
            (
                "a",
                (("A", "X"), ("A", "Y"), ("A", "Z"), ("DMG", "X"), ("DMG", "Y"), ("DMG", "Z")),
            ),
        ):
            groups.append(
                (
                    f"{body.csv}{suffix}",
                    [
                        f"nsol,{k + 2},{node},{item},{axis},B{body.index + 1}{item}{axis}"
                        for k, (item, axis) in enumerate(items)
                    ],
                )
            )
    form = "(E24.16E3" + ",',',E24.16E3" * 6 + ")"
    for name, defines in groups:
        out += defines
        out += [
            "store,new",
            "*del,_seb_a,,nopr",
            "*dim,_seb_a,array,_seb_nset,7",
            *(f"vget,_seb_a(1,{k}),{k}" for k in range(1, 8)),
            f"*cfopen,{name},csv",
            "*vwrite," + ",".join(f"_seb_a(1,{k})" for k in range(1, 8)),
            form,
            "*cfclos",
        ]
    out += ["fini", "! ===== end SimEngBay multibody ====="]
    return "\n".join(out) + "\n"


# --- 질량 · 관성 견주기(모델링) --------------------------------------------------------


def mass_check(
    drawn: Plan, found: InputDeck, volumes: dict[str, tuple[float, float | None]]
) -> tuple[list[dict[str, Any]], list[str]]:
    """Mechanical 이 **형상에서 잰 값**과 점 파일 값 — (파트마다 견준 것, 경고 문장).

    밀도와 상관없는 것만 본다(Mechanical 의 재료는 기본 구조용 강이라 질량 자체는 다르다 —
    그래서 덮어쓴다): 부피(`volumes` — 이름 → (Mechanical mm³, 점 파일 mm³)), 무게중심의
    거리(관성 반지름 sqrt(ΣI / 2m) 에 견준 %), 주관성 반지름 sqrt(I / m)(가장 큰 것에 견준
    %). Mechanical 값은 **덮어쓰기 전** 입력 파일의 강체 덩이(`r,` · `local,11`)에서 읽는다."""
    rows: list[dict[str, Any]] = []
    warnings: list[str] = []
    for body in drawn.bodies:
        block = found.rigid[body.tag]
        mass = body.mass_t
        theirs_mass = float(block.real[0]) if block.real else 0.0
        ours = sorted(body.moments_t_mm2)
        theirs = sorted(float(one) for one in block.real[3:6]) if len(block.real) >= 6 else []
        scale = math.sqrt(max(sum(ours), 0.0) / (2.0 * mass)) if mass > 0 else 0.0
        center = block.local[:3] if len(block.local) >= 3 else found.nodes[block.node].xyz
        gap = math.dist(center, body.center_mm)
        row: dict[str, Any] = {
            "body": body.name,
            "center_gap_mm": gap,
            "center_pct": gap / scale * 100.0 if scale > 0 else None,
            "gyration_pct": None,
            "volume_pct": None,
        }
        if theirs and theirs_mass > 0 and mass > 0:
            radii = [math.sqrt(max(one, 0.0) / mass) for one in ours]
            their_radii = [math.sqrt(max(one, 0.0) / theirs_mass) for one in theirs]
            top = max(radii) or 1.0
            row["gyration_pct"] = (
                max(abs(a - b) for a, b in zip(radii, their_radii, strict=True)) / top * 100.0
            )
        measured, given = volumes.get(body.name, (0.0, None))
        if given:
            row["volume_pct"] = abs(measured - given) / given * 100.0
        rows.append(row)
        off = [
            f"{label}({row[key]:.3g} %)"
            for key, label in (
                ("volume_pct", "부피"),
                ("center_pct", "무게중심"),
                ("gyration_pct", "관성 반지름"),
            )
            if row[key] is not None and row[key] > MASS_WARNING_PCT
        ]
        if off:
            warnings.append(
                f"파트 「{body.name}」: Mechanical 이 형상에서 잰 {' · '.join(off)}이"
                f" 점 파일과 {MASS_WARNING_PCT:g} % 넘게 다릅니다. 질량 · 관성 · 무게중심은"
                " 점 파일 값으로 풀었습니다."
            )
    return rows, warnings


# --- 대응 파일(모델링 → 솔브) -----------------------------------------------------------


def map_record(
    drawn: Plan,
    found: InputDeck,
    *,
    freedom: dict[str, int],
    mass_rows: list[dict[str, Any]],
    warnings: list[str],
) -> dict[str, Any]:
    """`ansys_map.json` — 솔브가 이력을 옮길 때 읽는 것(절점 · 요소 번호, 주축, 성분 차례)."""
    return {
        "format": MAP_FORMAT,
        "bodies": [
            {
                "name": body.name,
                "tag": body.tag,
                "node": found.rigid[body.tag].node,
                "element": found.rigid[body.tag].element,
                "type": found.rigid[body.tag].type_id,
                "mass_t": body.mass_t,
                "rotation": list(body.rotation),
                "angles_deg": list(body.angles_deg),
                "csv": body.csv,
            }
            for body in drawn.bodies
        ],
        "joints": [
            {
                "name": joint.name,
                "tag": joint.tag,
                "element": found.joints[joint.tag].element,
                "mechanical": joint.mechanical,
                "order": list(joint.order),
                "released": [mechanism_checks.COMPONENTS[one] for one in joint.released],
                "driven": joint.driven,
                "csv": joint.csv,
            }
            for joint in drawn.joints
        ],
        "released": released_names(drawn.released),
        "integration": asdict(drawn.integration),
        "mass_check": mass_rows,
        "warnings": list(warnings),
        **freedom,
    }


def write_map(workdir: Path, record: dict[str, Any]) -> Path:
    path = workdir / MAP_NAME
    path.write_text(
        json.dumps(record, ensure_ascii=False, indent=1), encoding="utf-8", newline="\n"
    )
    return path


def load_map(workdir: Path) -> dict[str, Any]:
    path = workdir / MAP_NAME
    if not path.is_file():
        raise StageFailure(
            "internal", f"{MAP_NAME} 이 없습니다. 모델링 단계가 남긴 것이 없습니다."
        )
    record: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
    if record.get("format") != MAP_FORMAT:
        raise StageFailure(
            "internal",
            f"{MAP_NAME} 의 판({record.get('format')!r})을 모릅니다. 다시 실행하세요.",
        )
    return record


# --- 풀이 로그(`solve.out`) --------------------------------------------------------------

_SUBSTEP = re.compile(r"\*\*\*\s*LOAD STEP\s+(\d+)\s+SUBSTEP\s+(\d+)\s+COMPLETED", re.I)
_VERSION = re.compile(r"Ansys MAPDL\s+(\d{4}\s+R\d+(?:\.\d+)?)", re.I)
_ECHO_LABELS = ("GAMMA", "ALPHA", "DELTA", "ALPHAF", "ALPHAM")


def integration_echo(log: str) -> dict[str, Any] | None:
    """풀이 로그의 마지막 「TRANSIENT INTEGRATION PARAMETERS」 — MAPDL 이 **받은** 값
    (`{"hht": True, "ALPHA": 0.30864, …}`). 없으면 `None`."""
    lines = log.splitlines()
    heads = [
        index for index, line in enumerate(lines) if "TRANSIENT INTEGRATION PARAMETERS" in line
    ]
    if not heads:
        return None
    found: dict[str, Any] = {"hht": False}
    for line in lines[heads[-1] + 1 : heads[-1] + 12]:
        text = line.strip()
        if text.upper().startswith("USING "):
            found["hht"] = found["hht"] or "HHT" in text.upper()
            continue
        parts = text.split()
        label = parts[0].rstrip(".").upper() if parts else ""
        if label not in _ECHO_LABELS:
            break
        try:
            found[label] = float(parts[-1])
        except ValueError:
            break
    return found


def check_integration(log: str, wanted: Integration) -> dict[str, Any]:
    """MAPDL 이 HHT-α 를 **우리 값으로** 받았나 — 로그가 되읽은 값(다섯 자리)을 견준다. 다르면
    수치 감쇠가 다른 풀이라 Exudyn 과 견줄 수 없다(멈춘다)."""
    echo = integration_echo(log)
    pairs = {
        "ALPHA": wanted.beta,
        "DELTA": wanted.gamma,
        "ALPHAF": wanted.alpha_f,
        "ALPHAM": wanted.alpha_m,
    }
    problems: list[str] = []
    if echo is None:
        problems.append("풀이 로그에 시간 적분 매개변수가 없습니다")
    else:
        if not echo.get("hht"):
            problems.append("HHT 시간 적분이 아닙니다")
        for label, value in pairs.items():
            got = echo.get(label)
            if not isinstance(got, float) or abs(got - value) > 1e-4:
                problems.append(f"{label} {got}(우리 값 {value:.5f})")
    if problems:
        raise StageFailure(
            "solver_failed",
            "MAPDL 이 받은 수치 감쇠(HHT-α)가 우리 값과 다릅니다: " + " · ".join(problems),
            details={"echo": echo, "wanted": pairs},
        )
    assert echo is not None
    return {label: echo[label] for label in pairs}


def substeps(log: str) -> int:
    """마친 걸음 수 — 「LOAD STEP n SUBSTEP m COMPLETED」 의 (n, m) 가짓수."""
    return len({(int(a), int(b)) for a, b in _SUBSTEP.findall(log)})


def mapdl_version(log: str) -> str | None:
    found = _VERSION.search(log)
    return f"MAPDL {' '.join(found.group(1).split())}" if found else None


def type_masses(log: str) -> dict[int, float]:
    """풀이 로그의 「MASS SUMMARY BY ELEMENT TYPE」 — 요소 종류 번호 → 질량(세션 단위, t)."""
    lines = log.splitlines()
    heads = [
        index for index, line in enumerate(lines) if "MASS SUMMARY BY ELEMENT TYPE" in line
    ]
    if not heads:
        return {}
    out: dict[int, float] = {}
    for line in lines[heads[0] + 1 :]:
        parts = line.split()
        if not parts:
            if out:
                break
            continue
        if parts[0].upper() == "TYPE":
            continue
        try:
            out[int(parts[0])] = float(parts[1])
        except (ValueError, IndexError):
            break
    return out


def check_masses(log: str, saved: dict[str, Any]) -> bool:
    """MAPDL 이 셈한 파트 질량이 **덮어쓴 값**인가(점 파일). 로그에 표가 없으면 `False`(못
    봄), 다르면 멈춘다 — 덮어쓰기가 빠진 모델은 그럴듯한 시간 이력을 낸다."""
    found = type_masses(log)
    if not found:
        return False
    wrong: list[str] = []
    for body in saved["bodies"]:
        got = found.get(int(body["type"]))
        wanted = float(body["mass_t"])
        if got is None or abs(got - wanted) > 1e-4 * wanted:
            wrong.append(f"「{body['name']}」 {got} t(점 파일 {wanted:.6g} t)")
    if wrong:
        raise StageFailure(
            "internal",
            "MAPDL 이 셈한 파트 질량이 점 파일 값이 아닙니다: " + " · ".join(wrong),
            details={"masses": found},
        )
    return True


# --- 시간 이력(POST26 CSV) → `histories.npz` ---------------------------------------------

#: CSV 한 줄 — 시각 + 값 여섯.
CSV_COLUMNS = 7


def rodrigues(vectors: np.ndarray) -> np.ndarray:
    """회전 벡터(축 x 각, rad) (M, 3) → 회전 행렬 (M, 3, 3). 각이 2π 를 넘어도 된다."""
    turn = np.asarray(vectors, dtype=float).reshape(-1, 3)
    angle = np.linalg.norm(turn, axis=1)
    axis = np.zeros_like(turn)
    moving = angle > 0.0
    axis[moving] = turn[moving] / angle[moving, None]
    cross = np.zeros((turn.shape[0], 3, 3))
    cross[:, 0, 1], cross[:, 0, 2] = -axis[:, 2], axis[:, 1]
    cross[:, 1, 0], cross[:, 1, 2] = axis[:, 2], -axis[:, 0]
    cross[:, 2, 0], cross[:, 2, 1] = -axis[:, 1], axis[:, 0]
    sine = np.sin(angle)[:, None, None]
    versine = (1.0 - np.cos(angle))[:, None, None]
    out: np.ndarray = np.eye(3) + sine * cross + versine * (cross @ cross)
    return out


def read_csv(path: Path) -> np.ndarray:
    """POST26 이 쓴 CSV(머리줄 없음, 시각 + 값 여섯)."""
    try:
        data = np.loadtxt(path, delimiter=",", ndmin=2, dtype=float)
    except (OSError, ValueError) as failure:
        raise StageFailure(
            "solver_failed", f"MAPDL 이 쓴 시간 이력 {path.name} 을 읽지 못했습니다: {failure}"
        ) from None
    if data.shape[1] != CSV_COLUMNS:
        raise StageFailure(
            "solver_failed",
            f"MAPDL 이 쓴 시간 이력 {path.name} 의 열이 {data.shape[1]}개입니다"
            f"({CSV_COLUMNS}개여야 합니다).",
        )
    return data


def to_histories(deck: dict[str, Any], saved: dict[str, Any], folder: Path) -> dict[str, Any]:
    """POST26 CSV → Exudyn 과 같은 꼴의 이력(`histories` 머리말, SI · 우리 부호 · 전역).

    - 0 s 줄은 풀이에 없다(`OUTRES,…,-N` 은 첫 걸음 뒤 N 점): 자리 · 회전은 처음 자리, 속도 ·
      각속도는 0(정지에서 시작), 가속도 · 각가속도 · 반력 · 구동 토크는 모른다(NaN).
    - 바디: 절점 좌표계(주축 R) 성분 → 전역(R @ 값), mm → m. 회전 = Rodrigues(R @ ROT).
    - 조인트: 우리 성분 k = -SMISC[`order[k]`], 모멘트 N·mm → N·m. 모멘트는 MPC184 가 잰
      **action 쪽 점**(조인트 원점이 action 에 붙어 움직인 자리) 둘레 그대로다 — 계약의 점이다
      (M-4a, Q1). M-5 는 base 쪽 점으로 옮겼다(그때 Exudyn 이 그 점이었다).
      구동이 걸린 회전 · 원통 조인트는 Z 모멘트가 구동 토크다 — 구동 이력으로 옮기고
      반력에서는 0 으로 둔다(Exudyn 과 같다).
    - 바디 하중(`load.<i>.vector`)은 건 값 그대로 — 전역에 고정한 벡터 x 배율(0 s 도 안다).
    - 바디 운동 이력의 자리(좌표계 원점 r): p = c + R r0, v = v_c + ω x r,
      a = a_c + α x r + ω x (ω x r)."""
    every = np.asarray(deck_io.times(deck), dtype=float)
    count = every.size
    step = float(deck["time"]["step"])

    def table(name: str) -> np.ndarray:
        data = read_csv(folder / f"{name}.csv")
        if data.shape[0] != count - 1 or (
            float(np.max(np.abs(data[:, 0] - every[1:]))) > 1e-6 * step
        ):
            raise StageFailure(
                "solver_failed",
                f"MAPDL 이 쓴 시간 이력 {name}.csv 의 시각이 출력 시각과 맞지 않습니다"
                f"(줄 {data.shape[0]}, 출력 {count - 1}).",
            )
        return data[:, 1:]

    unknown = np.full((1, 3), np.nan)
    still = np.zeros((1, 3))
    out: dict[str, Any] = {"time": every}
    for index, body in enumerate(deck["bodies"]):
        record = saved["bodies"][index]
        turn = np.asarray(record["rotation"], dtype=float).reshape(3, 3)
        center = np.asarray(body["center"], dtype=float)
        moved, speed, push = (table(f"{record['csv']}{one}") for one in ("u", "v", "a"))
        out[f"body.{index}.position"] = np.vstack(
            [center, center + moved[:, 0:3] @ turn.T / MM]
        )
        out[f"body.{index}.rotation"] = np.vstack(
            [np.eye(3).reshape(1, 9), rodrigues(moved[:, 3:6] @ turn.T).reshape(-1, 9)]
        )
        out[f"body.{index}.velocity"] = np.vstack([still, speed[:, 0:3] @ turn.T / MM])
        out[f"body.{index}.angular_velocity"] = np.vstack([still, speed[:, 3:6] @ turn.T])
        out[f"body.{index}.acceleration"] = np.vstack([unknown, push[:, 0:3] @ turn.T / MM])
        out[f"body.{index}.angular_acceleration"] = np.vstack([unknown, push[:, 3:6] @ turn.T])
    for index, joint in enumerate(deck["joints"]):
        record = saved["joints"][index]
        smisc = table(record["csv"])
        ours = -smisc[:, list(record["order"])]
        force = np.vstack([unknown, ours[:, 0:3]])
        moment = np.vstack([unknown, ours[:, 3:6] / MM])
        # Mechanical 대조는 회전 구동(회전각 · 각속도 · 각가속도)만 받는다(`read.ANSYS_GROUPS`)
        # — 구동 토크는 그 조인트의 Z 모멘트다.
        for driver in deck_io.drivers_of(deck, joint):
            number = deck_io.driver_index(deck, driver["name"])
            out[f"driver.{number}.effort"] = moment[:, 2].copy()
            moment[:, 2] = 0.0
        out[f"joint.{index}.force"] = force
        out[f"joint.{index}.moment"] = moment
    # 바디 하중은 우리가 건 그대로다(전역에 고정한 벡터 x 배율 — 일률 점검이 읽는다).
    for index, load in enumerate(deck.get("body_loads") or []):
        vector = np.asarray(load["vector"], dtype=float)
        scale = load.get("table") or []
        out[f"load.{index}.vector"] = np.array(
            [vector * deck_io.factor(scale, float(one)) for one in every]
        )
    bodies = {one["name"]: number for number, one in enumerate(deck["bodies"])}
    for number, history in enumerate(deck["histories"]):
        place = history.get("at") if history["kind"] == "body_motion" else None
        if not place:
            continue
        index = bodies[history["target"]]
        lever0 = np.asarray(place["origin"], dtype=float) - np.asarray(
            deck["bodies"][index]["center"], dtype=float
        )
        turns = out[f"body.{index}.rotation"].reshape(-1, 3, 3)
        lever = turns @ lever0
        spin = out[f"body.{index}.angular_velocity"]
        whirl = out[f"body.{index}.angular_acceleration"]
        out[f"point.{number}.position"] = out[f"body.{index}.position"] + lever
        out[f"point.{number}.velocity"] = out[f"body.{index}.velocity"] + np.cross(spin, lever)
        out[f"point.{number}.acceleration"] = (
            out[f"body.{index}.acceleration"]
            + np.cross(whirl, lever)
            + np.cross(spin, np.cross(spin, lever))
        )
    return out
