"""다물체 동역학(`multibody`) 조건 읽기 · 검사 — CompCore ③ 의 점 파일 → 기구(ADR 0017).

CompCore 는 다물체를 판 2 의 케이스 하나로 보낸다(CompCore ADR 0014). 공유 칸에 조인트
(`joints`) · 힘 요소(`force_elements`) · 좌표계 정의, 케이스에 구동(`drivers`) · 바디 외력
(`body_loads`) · 이력 요청(`histories`) · 중력 · 처음 속도 · 해석 설정이 있다. 질량 · 관성은 점
파일 `bodies[]` 에, 풀린 좌표계는 점 파일 `coordinate_systems[]` 에 온다.

작업을 만드는 길과 미리 보기는 사슬 하나의 보기(`cases.view` — 다물체 케이스의 칸도 위로
올라온다)를 이 모듈로 읽는다. **구조 조건 읽기(`conditions.py`)와 따로 둔다** — 다물체에는
선택 그룹 · 면 짝짓기 · 메시가 없고(좌표계 이름과 파트 이름만 쓴다), 한 읽기에 섞으면 해석
종류마다의 갈래만 는다. 함께 쓰는 것은 판 검사(`contract`) · 케이스 보기(`cases`) · 단위계
선언(`units`) · 파트 이름 규칙(앞뒤 공백도 이름 — 받은 글자 그대로 견준다)이다.

## 무엇을 받나 — 계약 전부(M-4a), Mechanical 대조는 그 일부(사용자 결정 2026-12-18)

조인트 다섯(고정 · 회전 · 미끄럼 · 원통 · 구면), 구동 여섯(회전각 · 각속도 · 각가속도 ·
변위 · 속도 · 가속도), 힘 요소 둘(스프링-댐퍼 · 부싱), 바디 외력 · 외부 토크, 처음 속도, 표준
중력, 이력 셋(조인트 반력 · 구동 힘·토크 · 바디 운동). 읽기는 솔버를 모른다 — 솔버마다 받는
종류는 `SOLVERS` 이고, Mechanical 대조(`ansys`)도 M-4c 부터 계약 전부를 받는다(종류마다
실측으로 같은 뜻을 지었다 — ADR 0017 의 M-4b · M-4c). 솔버가 받지 않는 종류를 걸면 `beyond`
가 까닭을 말하고 작업을 만들기 전에 막는다(`services.conditions_gap`). 능력표(M-3)도 이
상수에서 끌어간다.

모르는 종류 · 모르는 칸은 막는다 — 칸이 차 있는데 우리가 읽지 않으면 그것은 받지 않은
조건이다. 빈 값(`None` · 빈 글자 · 빈 목록)은 「안 적음」 이다(CompCore 는 모든 칸을 기본값으로
채워 보낸다 — 부싱 줄의 `preload: 0` 도 기본값이라 안 적은 것으로 본다).

## 단위 — 읽으면서 SI 로

질량 · 관성은 `mass_units`, 무게중심 · 좌표계 원점의 길이는 `length_units` 가 말한다. 힘
요소 · 바디 외력 · 처음 속도 · 미끄럼 구동의 값은 내보내기 계이고 이름은 단위계 선언
(`conditions.units` — `force_per_length` · `damping` · `moment` …)에 있다. 회전 구동은 적힌
단위(비면 CompCore `ROTATION_UNITS` 의 첫 값 — deg · rad/s · rad/s^2)다. 모르는 이름이면
막는다 — 짐작하면 10³ 배 틀린 값이 오류 없이 돈다. 기구는 SI(kg · m · s · rad · N)로
담는다(Exudyn 의 허용오차 기본값이 SI 에 맞춰져 있다 — 설계 초안 2.4). 관성은 **무게중심
기준 · 전역 축의 텐서** `[Ixx, Iyy, Izz, Ixy, Iyz, Ixz]`(비대각 -∫xy dm, OCC 그대로)이고
**부호를 바꾸지 않는다** — 뒤집으면 비대칭 회전체의 조인트 모멘트가 63 % 어긋난다(설계 초안
5.1).

## 값의 뜻 — CompCore ADR 0014 의 12 와 M-4 설계(우리 제안 Q1 ~ Q8)

- 구동 값 = 크기 x 시간 배율 f(t)이고 자리는 **처음 자세에서 잰다**. 자리 구동(회전각 · 변위)은
  값 x f(0) 이 0 이 아니면 막는다(처음 자세를 다시 맞출 수 없다 — 표가 비면 f = 1 이라 막힌다).
  속도 · 가속도 구동은 처음 자세 · 정지에서 적분한다. 원통 조인트는 회전 하나 · 미끄럼 하나까지
  건다(종류가 쪽을 정한다).
- 스프링 두 끝은 `base_at` · `action_at` 좌표계의 원점(각 파트를 따라 움직인다), 힘(당김 +) =
  k(L - L0) + c L̇ - P(예하중 P 는 양수가 밀어냄), 자유 길이를 비우면 처음 거리다. 부싱은 `cs`
  자리 · 축(base 에 붙는다)의 X · Y · Z 성분 강성 · 감쇠이고 작은 상대 회전을 전제한다.
- 바디 외력 · 외부 토크는 따라 돌지 않는 힘이다(방향은 좌표계의 처음 자세로 공간에 고정, 거는
  점은 좌표계 원점으로 파트와 함께 움직인다). 방향은 정규화해 크기 = `magnitude` 다.
- 처음 속도는 바디 선택 그룹의 파트 모두에 같은 병진 속도(전역 성분)다. 조인트와 맞지 않는
  성분은 풀이가 최소 운동 에너지로 투영하고 알린다(`extract`).

## 결과의 틀과 시각 — CompCore ADR 0014 의 12(2026-12-18, 우리 물음 a ~ d 의 답)

읽기는 쓰지 않지만 풀이(`exudyn_adapter` · `extract`)가 따르는 약속이라 여기 적어 둔다.
조인트 반력은 조인트가 `action` 에 거는 힘 · 모멘트를 `base` 에 붙어 함께 도는 조인트
좌표계 성분으로(`base` 가 `ground` 면 전역에 선 틀), 모멘트는 action 쪽 조인트 점(조인트
원점이 action 에 붙어 움직인 자리) 둘레로(Q1), 바디 운동은 전역 성분(점의 처음 자리에서의
변위 · 속도 · 가속도, 바디의 각속도 · 각가속도)으로 낸다. 출력은 `output_count` = N 이면
0 s 를 넣어 N + 1 점(t = k · `end_time` / N), `max_time_step` 이 비면 min(`end_time` / N,
1 ms) — 기구 덱(`deck.time_plan`)이 정한다.

이 모듈의 문장은 작업을 만들 때의 오류로 CompCore · MCP 에도 보이므로 그쪽 문구 규칙(줄표
없음 · 칸 이름표는 작은 꺾쇠 따옴표)을 따른다.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from itertools import pairwise
from typing import Any

from app.core import cases, contract, units
from app.core import conditions as condition_model

MULTIBODY = cases.MULTIBODY
#: 바닥 — 조인트의 `base` · `action` 에 파트 대신 쓴다(CompCore 와 같은 이름).
GROUND = "ground"
#: 「모든 파트」 — 처음 속도의 바디 선택 그룹 자리에 쓸 수 있다(CompCore `ALL_BODIES`).
ALL_BODIES = condition_model.ALL_BODIES

# --- 계약(CompCore ADR 0014)의 종류 ---------------------------------------------------------

CONTRACT_JOINTS = ("fixed", "revolute", "translational", "cylindrical", "spherical")
ROTATION_DRIVERS = ("angle", "angular_velocity", "angular_acceleration")
SLIDE_DRIVERS = ("displacement", "velocity", "acceleration")
CONTRACT_DRIVERS = (*ROTATION_DRIVERS, *SLIDE_DRIVERS)
#: 자리 구동 — 값 x 배율이 곧 자리다(처음 값이 0 이어야 한다).
POSITION_DRIVERS = ("angle", "displacement")
#: 속도 구동 — 값 x 배율이 빠르기다(처음 값이 0 이 아니면 출발 충격).
SPEED_DRIVERS = ("angular_velocity", "velocity")
CONTRACT_FORCE_ELEMENTS = ("spring_damper", "bushing")
CONTRACT_BODY_LOADS = ("force", "torque")
CONTRACT_INITIAL = ("velocity",)
CONTRACT_HISTORIES = ("joint_reaction", "driver_effort", "body_motion")

# --- 받는 것 — 능력표 · 시험 · Mechanical 대조의 막기가 이 상수를 본다 ---------------------

#: Exudyn(기본)은 계약 전부를 받는다(M-4a).
JOINTS: tuple[str, ...] = CONTRACT_JOINTS
DRIVERS: tuple[str, ...] = CONTRACT_DRIVERS
LOADS: tuple[str, ...] = ("standard_earth_gravity",)
HISTORIES: tuple[str, ...] = CONTRACT_HISTORIES
INITIAL: tuple[str, ...] = CONTRACT_INITIAL
FORCE_ELEMENTS: tuple[str, ...] = CONTRACT_FORCE_ELEMENTS
BODY_LOADS: tuple[str, ...] = CONTRACT_BODY_LOADS
#: 해석 설정에서 읽는 칸(`type` 밖).
ANALYSIS_FIELDS: tuple[str, ...] = ("end_time", "output_count", "max_time_step")
#: 기구 다섯 묶음(CompCore 능력표의 묶음 이름) → 받는 종류. 능력표(`capabilities`)가 이 표를
#: 그대로 싣는다 — 받는 목록의 정본은 위 상수 하나다. 종류는 구동만 `kind`, 나머지는 `type`
#: 칸이다(CompCore `_GROUPS`).
GROUPS: dict[str, tuple[str, ...]] = {
    "joints": JOINTS,
    "force_elements": FORCE_ELEMENTS,
    "drivers": DRIVERS,
    "body_loads": BODY_LOADS,
    "histories": HISTORIES,
}
#: Mechanical 대조(`ansys`)가 받는 종류 — 계약 전부: 조인트 다섯, 구동 여섯(원통의 회전 ·
#: 미끄럼 쪽, 한 원통에 둘도), 바디 외력 · 외부 토크(M-4b, 사용자 결정 U2 2026-12-18), 힘 요소
#: 둘 · 처음 속도(M-4c — 투영해 `ic` 로 넣는다). 실측 · 판정은 ADR 0017 의 「M-4b」 ·
#: 「M-4c」. 솔버가 다시 좁아지면 여기서 뺀다 — `beyond` · 능력표가 따라간다.
ANSYS_GROUPS: dict[str, tuple[str, ...]] = {
    "joints": CONTRACT_JOINTS,
    "force_elements": CONTRACT_FORCE_ELEMENTS,
    "drivers": CONTRACT_DRIVERS,
    "body_loads": CONTRACT_BODY_LOADS,
    "histories": HISTORIES,
}
ANSYS_INITIAL: tuple[str, ...] = CONTRACT_INITIAL
#: 솔버 → (기구 다섯 묶음의 받는 종류, 받는 처음 조건). 능력표의 다물체 장과 Mechanical 대조의
#: 막기(`beyond`)가 이 표 하나를 본다 — 작업 스펙의 솔버(`spec.MultibodySpec`)와 같다.
SOLVERS: dict[str, tuple[dict[str, tuple[str, ...]], tuple[str, ...]]] = {
    "exudyn": (GROUPS, INITIAL),
    "ansys": (ANSYS_GROUPS, ANSYS_INITIAL),
}
#: 막는 까닭에 쓰는 솔버의 이름.
SOLVER_WORDS = {"exudyn": "Exudyn", "ansys": "Mechanical 대조"}
#: 바닥을 기준 쪽(base)에만 받는 솔버 — 움직이는 쪽(action)이 바닥인 조인트 · 부싱은 막는다.
#: Mechanical 은 바닥을 Reference 쪽(BodyToGround)으로만 짓는데, 두 끝을 바꿔 지으면 계약의
#: 반력(base 에 붙은 틀의 성분, 모멘트는 action 쪽 점 p1 둘레 — Q1)의 부호 · 틀이 달라지고 그
#: 바꿈은 아직 실측하지 않았다(ADR 0017 의 M-4c 「열린 것」). 막지 않으면 짓기에서 internal 로
#: 멈춘다. 스프링-댐퍼는 두 끝이 대칭이라 바꿔 짓는다(`ansys_map.spring_plan`).
GROUND_BASE_ONLY = frozenset({"ansys"})

#: 조인트가 허락하는 구동(CompCore `DRIVERS_OF` 와 같다) — 원통은 회전 · 미끄럼 둘 다(쪽마다
#: 하나).
DRIVEN_BY: dict[str, tuple[str, ...]] = {
    "fixed": (),
    "revolute": ROTATION_DRIVERS,
    "translational": SLIDE_DRIVERS,
    "cylindrical": CONTRACT_DRIVERS,
    "spherical": (),
}

#: 화면 · 문장의 이름 — CompCore 화면과 같은 말이다(`conditions/mechanism.py` 의 표).
JOINT_LABELS = {
    "fixed": "고정",
    "revolute": "회전",
    "translational": "미끄럼",
    "cylindrical": "원통",
    "spherical": "구면",
}
DRIVER_LABELS = {
    "angle": "회전각",
    "angular_velocity": "각속도",
    "angular_acceleration": "각가속도",
    "displacement": "변위",
    "velocity": "속도",
    "acceleration": "가속도",
}
HISTORY_LABELS = {
    "joint_reaction": "조인트 반력",
    "driver_effort": "구동 힘·토크",
    "body_motion": "바디 운동",
}
FORCE_ELEMENT_LABELS = {"spring_damper": "스프링-댐퍼", "bushing": "부싱"}
BODY_LOAD_LABELS = {"force": "바디 외력", "torque": "외부 토크"}
INITIAL_LABELS = {"velocity": "처음 속도"}

#: 칸마다 읽는 열쇠 — 이 밖의 열쇠가 차 있으면 막는다(머리말 「모르는 칸도 막는다」).
JOINT_KEYS = ("name", "type", "base", "action", "cs")
DRIVER_KEYS = ("name", "joint", "kind", "value", "unit", "time_table", "curve")
#: 힘 요소의 칸 — CompCore `ForceElement` 의 열셋 그대로(능력표의 `fields.force_elements`).
#: 종류마다 읽는 칸은 아래 둘이다(다른 종류의 칸이 차 있으면 막는다).
FORCE_ELEMENT_KEYS = (
    "name",
    "type",
    "base",
    "action",
    "base_at",
    "action_at",
    "free_length",
    "preload",
    "cs",
    "stiffness",
    "damping",
    "rotational_stiffness",
    "rotational_damping",
)
SPRING_KEYS = (
    "name",
    "type",
    "base",
    "action",
    "base_at",
    "action_at",
    "free_length",
    "preload",
    "stiffness",
    "damping",
)
BUSHING_KEYS = (
    "name",
    "type",
    "base",
    "action",
    "cs",
    "stiffness",
    "damping",
    "rotational_stiffness",
    "rotational_damping",
)
BODY_LOAD_KEYS = (
    "name",
    "type",
    "body",
    "cs",
    "magnitude",
    "direction",
    "time_table",
    "curve",
)
INITIAL_KEYS = ("type", "on", "vector", "unit")
HISTORY_KEYS: dict[str, tuple[str, ...]] = {
    "joint_reaction": ("type", "joint"),
    "driver_effort": ("type", "driver"),
    "body_motion": ("type", "body", "at"),
}
GRAVITY_KEYS = ("name", "type", "cs", "direction")
#: 묶음마다 읽는 칸 — 능력표의 `fields.<묶음>`. 이력은 종류마다 읽는 칸을 합친다(CompCore 는
#: 묶음 단위로 거른다). 처음 조건(`initial`)은 기구 묶음이 아니지만 다물체가 읽는 칸이 정해져
#: 있어 함께 둔다(받는 솔버의 장에만 싣는다).
FIELDS: dict[str, tuple[str, ...]] = {
    "joints": JOINT_KEYS,
    "force_elements": FORCE_ELEMENT_KEYS,
    "drivers": DRIVER_KEYS,
    "body_loads": BODY_LOAD_KEYS,
    "histories": tuple(dict.fromkeys(key for keys in HISTORY_KEYS.values() for key in keys)),
    "initial": INITIAL_KEYS,
}

#: 표준 중력(m/s²) — CompCore · Mechanical 의 「Standard Earth Gravity」(9.80665).
STANDARD_GRAVITY = 9.80665

#: 단위 이름 → SI 곱수. **정의된 것만** 둔다(`units` 의 밀도 · 응력 표와 같은 규칙).
MASS_UNITS: dict[str, float] = {"tonne": 1e3, "t": 1e3, "kg": 1.0, "g": 1e-3}
LENGTH_UNITS: dict[str, float] = {"mm": 1e-3, "m": 1.0}
INERTIA_UNITS: dict[str, float] = {
    "tonne*mm^2": 1e-3,
    "t*mm^2": 1e-3,
    "kg*mm^2": 1e-6,
    "kg*m^2": 1.0,
}
#: 각속도 단위 → rad/s. 비우면 rad/s 다(CompCore ADR 0014 의 6).
ANGULAR_VELOCITY_UNITS = condition_model.ANGULAR_UNITS
ANGLE_UNITS: dict[str, float] = {"deg": math.pi / 180.0, "rad": 1.0}
ANGULAR_ACCELERATION_UNITS: dict[str, float] = {"rad/s^2": 1.0, "deg/s^2": math.pi / 180.0}
VELOCITY_UNITS: dict[str, float] = {"mm/s": 1e-3, "m/s": 1.0}
ACCELERATION_UNITS: dict[str, float] = {"mm/s^2": 1e-3, "m/s^2": 1.0}
FORCE_UNITS: dict[str, float] = {"N": 1.0}
MOMENT_UNITS: dict[str, float] = {"N*mm": 1e-3, "N*m": 1.0}
FORCE_PER_LENGTH_UNITS: dict[str, float] = {"N/mm": 1e3, "N/m": 1.0}
DAMPING_UNITS: dict[str, float] = {"N.s/mm": 1e3, "N.s/m": 1.0}
ROTATIONAL_STIFFNESS_UNITS: dict[str, float] = {"N*mm/rad": 1e-3, "N*m/rad": 1.0}
ROTATIONAL_DAMPING_UNITS: dict[str, float] = {"N*mm*s/rad": 1e-3, "N*m*s/rad": 1.0}
#: 구동 종류 → (단위 표, 비웠을 때의 단위 — 회전은 CompCore `ROTATION_UNITS` 의 첫 값, 미끄럼은
#: 단위계 선언의 그 차원 이름).
DRIVER_UNITS: dict[str, tuple[dict[str, float], str]] = {
    "angle": (ANGLE_UNITS, "deg"),
    "angular_velocity": (ANGULAR_VELOCITY_UNITS, "rad/s"),
    "angular_acceleration": (ANGULAR_ACCELERATION_UNITS, "rad/s^2"),
    "displacement": (LENGTH_UNITS, "length"),
    "velocity": (VELOCITY_UNITS, "velocity"),
    "acceleration": (ACCELERATION_UNITS, "acceleration"),
}

#: 축이 단위 벡터 · 서로 직교인지 볼 때의 허용오차.
AXIS_TOLERANCE = 1e-6
#: 스프링 두 끝의 처음 거리가 이보다(m) 짧으면 방향이 없다.
SPRING_GAP_M = 1e-9


def _tag(name: str) -> str:
    """CompCore 화면의 칸 이름표 — 작은 꺾쇠 따옴표(U+2018 · U+2019)."""
    return f"\u2018{name}\u2019"


#: 구조 해석의 모델링(CalculiX)이 다물체 스펙을 받았을 때 — 서비스가 만들기 전에 막는다
#: (`spec.solver_problem`), 손으로 단계를 불러도 같은 까닭으로 멈춘다.
NOT_CALCULIX = (
    "다물체 동역학은 CalculiX 로 풀지 않습니다. 솔버 \u2018exudyn\u2019 으로 겁니다(ADR 0017)."
)
#: 구조 해석의 Mechanical 짓기가 다물체 스펙을 받았을 때 — 다물체의 Ansys 길(Mechanical
#: 대조, M-5)은 따로다(`multibody/ansys_adapter.py`, `run._multibody` 가 먼저 가른다). 손으로
#: 단계를 불러도 속성 오류 대신 까닭으로 멈춘다.
NOT_STRUCTURAL = (
    "다물체 동역학은 구조 해석의 Mechanical 모델로 짓지 않습니다."
    " 기구 덱으로 짓습니다(ADR 0017)."
)
NO_BODIES = (
    "강체 파트가 하나도 없습니다. 다물체 동역학은 질량이 있는 파트를 조인트로 이어 풉니다."
)
NO_JOINTS = (
    "조인트도 힘 요소도 하나도 없습니다. 파트는 조인트나 힘 요소로 바닥이나 다른 파트에"
    " 잇습니다(떨어지기만 하는 기구는 받지 않습니다)."
)
V1_MULTIBODY = (
    "다물체 동역학은 해석 케이스(판 2)로만 받습니다. CompCore 에서 다시 내보내십시오."
)
FLEXIBLE_LATER = (
    "변형체(유연체) 파트는 아직 받지 않습니다. 다물체 동역학의 파트는 강체로 적습니다."
)
SHEET_PART = "시트 · 쉘 파트는 강체 기구로 받지 않습니다(강체 쉘이 없습니다)."
NO_MASS = (
    "질량 · 무게중심 · 관성이 없습니다. CompCore 가 다물체 점 파일의 {bodies}에 싣는 값입니다"
    "(재료의 밀도로 계산합니다)."
).format(bodies=_tag("bodies"))
#: 자리 구동의 0 s 값이 0 이 아닐 때(우리 제안 Q2 — CompCore 저장 점검에도 청했다).
POSITION_START = (
    "자리 구동은 처음 자세에서 잽니다. 0 초의 값(크기 x 시간 배율)이 0 이어야 합니다."
    f" {_tag('시간별 배율')}을 0 에서 시작하십시오."
)
#: 자리 구동의 배율이 꺾이는 곳(0 s 포함) — 막지 않고 알린다(M-4 설계 2.2).
POSITION_KINKS = (
    "자리 구동의 시간 배율이 꺾이는 곳마다 속도가 튀어 큰 충격 힘이 납니다. 매끄럽게 올리려면"
    " 속도 구동을 쓰십시오."
)
STRUCTURAL_REFUSED: dict[str, tuple[str, str]] = {
    # 칸 → (줄 갈래, 까닭). 문장은 CompCore 등록부(`multibody.refused_why`)와 같은 뜻이다.
    "constraints": (
        "constraint",
        "다물체 동역학에서는 면 구속을 사용하지 않습니다. 파트는 조인트로 바닥이나 다른 파트에"
        " 잇습니다.",
    ),
    "contacts": (
        "contact",
        "다물체 동역학의 접촉은 아직 받지 않습니다. 구조 해석의 접촉과 뜻이 달라 따로"
        " 설계합니다.",
    ),
    "mesh_hints": ("mesh", "다물체 동역학의 강체에는 메시가 없습니다."),
}


Vec3 = tuple[float, float, float]
Table = tuple[tuple[float, float], ...]


@dataclass(frozen=True)
class Flag:
    """받지 않은 · 넘긴 · 알린 것 하나 — `kind` 는 화면 조건 줄의 갈래와 같은 말이다."""

    kind: str
    what: str
    why: str


@dataclass(frozen=True)
class Settings:
    """해석 설정 — 종료 시간 · 결과 저장 횟수 · 최대 시간 간격.

    결과 시각은 0 s 를 넣은 N + 1 점(t = k · 종료 시간 / N), 최대 시간 간격이 비면 받는 쪽이
    min(종료 시간 / N, 1 ms) 로 정한다(CompCore ADR 0014 의 12 — 풀이는 M-2)."""

    end_time_s: float
    output_count: int
    max_time_step_s: float | None = None


@dataclass(frozen=True)
class Frame:
    """풀린 좌표계 — 원점은 m, 축은 단위 벡터(전역 성분)."""

    name: str
    origin_m: Vec3
    x_axis: Vec3
    y_axis: Vec3
    z_axis: Vec3


@dataclass(frozen=True)
class Body:
    """강체 파트 하나 — SI. 관성은 **무게중심 기준 · 전역 축 텐서**(비대각 -∫, 부호 그대로)."""

    name: str
    mass_kg: float
    center_m: Vec3
    inertia_kg_m2: tuple[float, float, float, float, float, float]


@dataclass(frozen=True)
class Joint:
    name: str
    kind: str
    base: str
    """기준 파트 — 파트 이름 또는 `ground`."""
    action: str
    """움직이는 파트 — 반력은 조인트가 이 파트에 거는 힘 · 모멘트다. 성분은 `base` 에 붙어
    함께 도는 조인트 좌표계 기준(`base` 가 바닥이면 전역 틀, CompCore ADR 0014 의 12)."""
    frame: str
    """좌표계 이름 — 원점이 조인트 자리, Z 가 회전축 · 미끄럼 방향."""


def factor_at(table: Table, time_s: float) -> float:
    """시간별 배율 표의 그 시각 값 — 선형 보간, 마지막 점 뒤는 그 배율, 표가 비면 1."""
    if not table:
        return 1.0
    if time_s <= table[0][0]:
        return table[0][1]
    for (t0, f0), (t1, f1) in pairwise(table):
        if time_s <= t1:
            return f0 + (f1 - f0) * (time_s - t0) / (t1 - t0)
    return table[-1][1]


@dataclass(frozen=True)
class Driver:
    name: str
    joint: str
    kind: str
    value: float
    """적힌 크기(적힌 단위)."""
    unit: str
    """단위 — 적힌 것, 비었으면 그 종류의 기본(회전은 deg · rad/s · rad/s^2, 미끄럼은 단위계
    선언의 길이 · 속도 · 가속도)."""
    value_si: float
    """SI 크기 — 회전 rad · rad/s · rad/s², 미끄럼 m · m/s · m/s²."""
    table: Table = ()
    """시간별 배율 `(t s, 배율)` — 비면 처음부터 끝까지 1. 선형 보간, 마지막 점 뒤는 그
    배율."""

    @property
    def turning(self) -> bool:
        """회전 구동인가(아니면 미끄럼) — 원통 조인트에서 어느 쪽을 정하나."""
        return self.kind in ROTATION_DRIVERS

    def factor(self, time_s: float) -> float:
        """그 시각의 배율."""
        return factor_at(self.table, time_s)


@dataclass(frozen=True)
class ForceElement:
    """힘 요소 하나 — SI. 스프링은 값 하나씩, 부싱은 좌표계 X · Y · Z 성분 셋씩이다."""

    name: str
    kind: str
    base: str
    action: str
    base_at: str = ""
    """스프링 — 기준 쪽 끝(이 좌표계의 원점, base 를 따라 움직인다)."""
    action_at: str = ""
    """스프링 — 움직이는 쪽 끝(이 좌표계의 원점, action 을 따라 움직인다)."""
    frame: str = ""
    """부싱 — 자리 · 축(base 에 붙는다)."""
    free_length_m: float | None = None
    """스프링 — 힘이 0 인 길이. 비우면 처음 자세의 두 끝 거리(덱이 채운다)."""
    preload_n: float = 0.0
    """스프링 — 예하중(N), 양수는 두 끝을 밀어낸다."""
    stiffness: tuple[float, ...] = ()
    """N/m — 스프링 하나, 부싱 셋."""
    damping: tuple[float, ...] = ()
    """N·s/m — 스프링 하나, 부싱 셋(비우면 0)."""
    rotational_stiffness: tuple[float, ...] = ()
    """부싱 — N·m/rad 셋(비우면 0)."""
    rotational_damping: tuple[float, ...] = ()
    """부싱 — N·m·s/rad 셋(비우면 0)."""
    written: str = ""
    """적힌 값의 요약(적힌 단위) — 조건 줄이 보인다."""


@dataclass(frozen=True)
class BodyLoad:
    """바디 외력 · 외부 토크 하나 — 따라 돌지 않는다(방향은 처음 자세로 공간에 고정)."""

    name: str
    kind: str
    body: str
    frame: str
    """거는 자리 = 이 좌표계의 원점(파트와 함께 움직인다), 방향은 이 좌표계의 처음 축 성분."""
    magnitude: float
    """적힌 크기(적힌 단위)."""
    unit: str
    vector_si: Vec3
    """전역 성분 벡터 — 힘 N, 토크 N·m(크기 x 정규화한 방향)."""
    table: Table = ()

    def factor(self, time_s: float) -> float:
        return factor_at(self.table, time_s)


@dataclass(frozen=True)
class InitialVelocity:
    """처음 속도 한 줄 — 바디 선택 그룹(`on`)의 파트 모두에 같은 병진 속도(전역)."""

    on: str
    bodies: tuple[str, ...]
    vector: Vec3
    """적힌 값(적힌 단위)."""
    unit: str
    vector_m_s: Vec3


@dataclass(frozen=True)
class Gravity:
    name: str
    direction: Vec3
    """전역 단위 벡터."""
    acceleration_m_s2: float = STANDARD_GRAVITY


@dataclass(frozen=True)
class History:
    """시간 이력 요청 하나 — `target` 은 조인트 · 구동 · 파트 이름."""

    kind: str
    target: str
    at: str = ""
    """바디 운동의 자리 — 좌표계 이름(그 원점), 비면 무게중심. 결과는 전역 성분이다(처음
    자리에서의 변위 · 속도 · 가속도와 바디의 각속도 · 각가속도, CompCore ADR 0014 의 12)."""


@dataclass
class Mechanism:
    """점 파일 한 장(사슬 하나의 보기)에서 읽은 기구 — **받는 것 · 넘길 것 · 막을 것**."""

    case: str = ""
    settings: Settings | None = None
    bodies: list[Body] = field(default_factory=list)
    frames: list[Frame] = field(default_factory=list)
    joints: list[Joint] = field(default_factory=list)
    drivers: list[Driver] = field(default_factory=list)
    force_elements: list[ForceElement] = field(default_factory=list)
    body_loads: list[BodyLoad] = field(default_factory=list)
    initial: list[InitialVelocity] = field(default_factory=list)
    gravity: Gravity | None = None
    histories: list[History] = field(default_factory=list)
    suppressed: list[str] = field(default_factory=list)
    """해석에서 제외한 파트 — 기구에 넣지 않는다."""
    refused: list[Flag] = field(default_factory=list)
    """받지 않는 것 — 하나라도 있으면 작업을 만들지 않는다."""
    skipped: list[Flag] = field(default_factory=list)
    """답을 바꾸지 않아 넘긴 것(강체의 파트 메시 …)."""
    warnings: list[Flag] = field(default_factory=list)
    """막지 않고 알리는 것 — 바닥과 이어지지 않은 파트, 출발 충격, 자리 구동의 꺾임."""

    def refuse(self, kind: str, what: str, why: str) -> None:
        self.refused.append(Flag(kind, what, why))

    def frame(self, name: str) -> Frame | None:
        return next((one for one in self.frames if one.name == name), None)

    def velocity_of(self, body: str) -> Vec3 | None:
        """그 파트의 처음 속도(m/s) — 없으면 `None`."""
        for row in self.initial:
            if body in row.bodies:
                return row.vector_m_s
        return None


def read(payload: Any) -> Mechanism:
    """점 파일(사슬 하나의 보기) → 기구. 모르는 판 · 고르지 않은 케이스 · 다물체가 아닌 점은
    그 까닭 하나만 적고 더 읽지 않는다."""
    made = Mechanism()
    root = _dict(payload)
    block = _dict(root.get("conditions"))
    if not block:
        made.refuse(
            "analysis",
            "조건",
            "다물체 동역학은 CompCore 가 보낸 조건(조인트 · 구동 · 질량)이 있어야 합니다.",
        )
        return made
    unknown = contract.problem(payload)
    if unknown:
        made.refuse("analysis", "조건의 판", unknown)
        return made
    if cases.is_cases(payload):
        made.refuse("analysis", "해석 케이스", condition_model.CASES_UNPICKED)
        return made
    analysis = _dict(block.get("analysis"))
    kind = str(analysis.get("type") or "modal")
    if kind != MULTIBODY:
        made.refuse(
            "analysis",
            "해석 종류",
            f"이 조건의 해석 종류는 {kind} 입니다. 다물체 동역학으로 읽지 않습니다.",
        )
        return made
    picked = cases.picked(payload)
    if picked is None:
        made.refuse("analysis", "해석 종류", V1_MULTIBODY)
        return made
    made.case = picked
    made.settings = _settings(analysis, made)
    for key, (line, why) in STRUCTURAL_REFUSED.items():
        rows = block.get(key)
        if rows:
            count = f" {len(rows)}개" if isinstance(rows, list) else ""
            made.refuse(line, f"{_tag(key)}{count}", why)
    length = _frame_length(root, block, made)
    if length is not None:
        made.frames = _frames(root, length)
    named = _bodies(root, block, made)
    _joints(block, made, named)
    _drivers(block, made)
    _force_elements(block, made, named)
    _loads(block, made)
    _body_loads(block, made, named)
    _initial(root, block, made, named)
    _histories(block, made, named)
    _warn(block, made)
    # **빈 기구는 받지 않는다** — 파트가 없거나, 조인트도 힘 요소도 없으면 풀 것이 없다(힘
    # 요소로만 붙은 기구는 받는다). 적힌 줄이 있는데 다 막혔으면 그 줄들이 까닭을 말한다.
    if not made.bodies and not any(one.kind == "body" for one in made.refused):
        made.refuse("body", "파트", NO_BODIES)
    if (
        not made.joints
        and not made.force_elements
        and not any(one.kind in ("joint", "force_element") for one in made.refused)
    ):
        made.refuse("joint", "조인트", NO_JOINTS)
    return made


def beyond(made: Mechanism, solver: str) -> list[Flag]:
    """읽은 기구 중 그 솔버가 **아직 받지 않는 종류** — 까닭은 무엇을 고르면 되는지 말한다.

    읽기는 솔버를 모른다(받는 것은 Exudyn 기준이다). Mechanical 대조로 건 작업은 작업을 만들기
    전에(`services.conditions_gap` — 작업 만들기 · DOE 가져오기) 이것으로 막고, 그 모델링도 뒤
    받침으로 다시 본다(`ansys_adapter.build`). 종류 말고도 움직이는 쪽이 바닥인 조인트 · 부싱을
    막는 솔버가 있다(`GROUND_BASE_ONLY`)."""
    found = SOLVERS.get(solver)
    if found is None:
        return []
    groups, initial = found
    word = SOLVER_WORDS.get(solver, solver)
    base_only = solver in GROUND_BASE_ONLY
    out: list[Flag] = []

    def flag(kind: str, what: str, label: str) -> None:
        out.append(
            Flag(
                kind,
                what,
                f"{label}은(는) {word}가 아직 받지 않습니다. 솔버 {_tag('exudyn')} 으로"
                " 푸십시오.",
            )
        )

    def grounded(kind: str, what: str, label: str) -> None:
        out.append(
            Flag(
                kind,
                what,
                f"움직이는 파트가 바닥(ground)인 {label}은(는) {word}가 아직 받지 않습니다."
                f" 바닥을 기준 파트로 적거나 솔버 {_tag('exudyn')} 으로 푸십시오.",
            )
        )

    for joint in made.joints:
        if joint.kind not in groups["joints"]:
            flag("joint", f"조인트 「{joint.name}」", f"{JOINT_LABELS[joint.kind]} 조인트")
        elif base_only and joint.action == GROUND:
            grounded("joint", f"조인트 「{joint.name}」", f"{JOINT_LABELS[joint.kind]} 조인트")
    for driver in made.drivers:
        if driver.kind not in groups["drivers"]:
            flag("driver", f"구동 「{driver.name}」", f"{DRIVER_LABELS[driver.kind]} 구동")
    for element in made.force_elements:
        label = FORCE_ELEMENT_LABELS[element.kind]
        if element.kind not in groups["force_elements"]:
            flag("force_element", f"{label} 「{element.name}」", label)
        elif base_only and element.kind == "bushing" and element.action == GROUND:
            grounded("force_element", f"{label} 「{element.name}」", label)
    for load in made.body_loads:
        if load.kind not in groups["body_loads"]:
            label = BODY_LOAD_LABELS[load.kind]
            flag("body_load", f"{label} 「{load.name}」", label)
    for row in made.initial:
        if "velocity" not in initial:
            flag("initial", f"처음 속도 「{row.on}」", INITIAL_LABELS["velocity"])
    for history in made.histories:
        if history.kind not in groups["histories"]:
            label = HISTORY_LABELS[history.kind]
            flag("history", f"{label} 「{history.target}」", label)
    return out


# --- 해석 설정 ------------------------------------------------------------------------


def _settings(block: dict[str, Any], made: Mechanism) -> Settings | None:
    extra = sorted(
        key
        for key, value in block.items()
        if key not in ("type", *ANALYSIS_FIELDS) and _filled(value)
    )
    if extra:
        made.refuse(
            "analysis",
            "해석 설정",
            f"다물체 동역학에서 읽지 않는 칸이 있습니다({_tags(extra)}).",
        )
    end = _number(block.get("end_time"))
    count = block.get("output_count")
    step = block.get("max_time_step")
    broken = ""
    if end is None or end <= 0:
        broken = f"{_tag('종료 시간')}이 없거나 0 이하입니다."
    elif not isinstance(count, int) or isinstance(count, bool) or count < 1:
        broken = f"{_tag('결과 저장 횟수')}는 1 이상의 정수여야 합니다."
    elif step is not None and ((size := _number(step)) is None or size <= 0):
        broken = f"{_tag('최대 시간 간격')}은 비우거나 0 보다 커야 합니다."
    if broken:
        made.refuse("analysis", "해석 설정", broken)
        return None
    assert end is not None and isinstance(count, int)
    return Settings(
        end_time_s=end,
        output_count=count,
        max_time_step_s=_number(step) if step is not None else None,
    )


# --- 좌표계 --------------------------------------------------------------------------


def _frame_length(
    root: dict[str, Any], block: dict[str, Any], made: Mechanism
) -> float | None:
    """좌표계 원점의 길이 단위(m 곱수) — `length_units.coordinate_systems`, 없으면 선언된
    단위계의 길이."""
    declared = _dict(root.get("length_units")).get("coordinate_systems")
    if declared:
        found = LENGTH_UNITS.get(str(declared))
        if found is None:
            made.refuse(
                "frame",
                "좌표계 길이 단위",
                f"모르는 길이 단위입니다({declared!r}, 아는 것: {' · '.join(LENGTH_UNITS)}).",
            )
        return found
    try:
        return units.declared_in(root).length_m
    except units.UnknownUnitSystem as failure:
        made.refuse("frame", "단위계", str(failure))
        return None


def _frames(root: dict[str, Any], length_m: float) -> list[Frame]:
    """점 파일의 풀린 좌표계 — 이름은 받은 글자 그대로다. 원점 · 축이 없는 줄은 없는 것이다
    (가리키는 자리가 「없는 좌표계」 로 막힌다)."""
    out: list[Frame] = []
    for row in root.get("coordinate_systems") or []:
        if not isinstance(row, dict):
            continue
        name = str(row.get("name") or "")
        origin = _triple(row.get("origin"))
        axes = [_triple(row.get(key)) for key in ("x", "y", "z")]
        if not name.strip() or origin is None or any(one is None for one in axes):
            continue
        x_axis, y_axis, z_axis = (one for one in axes if one is not None)
        out.append(
            Frame(
                name=name,
                origin_m=(origin[0] * length_m, origin[1] * length_m, origin[2] * length_m),
                x_axis=x_axis,
                y_axis=y_axis,
                z_axis=z_axis,
            )
        )
    return out


def _frame_problem(frame: Frame) -> str:
    """축이 직교 단위 벡터이고 오른손 계인가 — 아니면 까닭."""
    x, y, z = frame.x_axis, frame.y_axis, frame.z_axis
    if any(abs(_dot(one, one) - 1) > AXIS_TOLERANCE for one in (x, y, z)):
        return f"좌표계 「{frame.name}」 의 축이 단위 벡터가 아닙니다."
    if any(abs(_dot(a, b)) > AXIS_TOLERANCE for a, b in ((x, y), (y, z), (z, x))):
        return f"좌표계 「{frame.name}」 의 축이 서로 직교하지 않습니다."
    if _dot(_cross(x, y), z) < 0:
        return f"좌표계 「{frame.name}」 가 왼손 좌표계입니다."
    return ""


#: 좌표계가 무엇을 말하나 — 이름 없는 좌표계를 막을 때의 말.
JOINT_FRAME_NEED = "원점이 자리, Z축이 회전축 · 미끄럼 방향입니다"


def _needs_frame(
    name: str, made: Mechanism, kind: str, what: str, need: str = JOINT_FRAME_NEED
) -> bool:
    """이름으로 가리킨 좌표계가 있고 쓸 수 있나 — 아니면 막고 거짓."""
    if not name.strip() or name.strip().lower() in condition_model.GLOBAL_FRAMES:
        made.refuse(kind, what, f"이름 있는 좌표계가 있어야 합니다({need}).")
        return False
    frame = made.frame(name)
    if frame is None:
        made.refuse(kind, what, f"좌표계 「{name}」 가 점 파일에 없습니다.")
        return False
    broken = _frame_problem(frame)
    if broken:
        made.refuse(kind, what, broken)
        return False
    return True


# --- 파트 ---------------------------------------------------------------------------


def _bodies(root: dict[str, Any], block: dict[str, Any], made: Mechanism) -> set[str]:
    """점 파일 `bodies[]` → 강체, 그리고 점 파일의 파트 이름 전부(받지 않은 파트까지 — 그
    파트를 가리킨 조인트 · 이력은 「없는 파트」 가 아니다. 까닭은 파트 줄이 말한다). 파트 설정
    (`body_settings`)이 없는 파트는 강체다(CompCore ADR 0014 의 4)."""
    rows = [one for one in root.get("bodies") or [] if isinstance(one, dict)]
    names = [str(one.get("name") or "") for one in rows]
    settings = {str(one.get("name") or ""): one for one in _rows(block, "body_settings")}
    for name in settings:
        if name not in names:
            made.refuse("body", f"파트 설정 「{name}」", "점 파일에 그 파트가 없습니다.")
    scale = _mass_scale(root, made)
    for row, name in zip(rows, names, strict=True):
        if not name.strip():
            continue
        what = f"파트 「{name}」"
        setting = settings.get(name, {})
        if setting.get("suppressed"):
            made.suppressed.append(name)
            made.skipped.append(
                Flag("body", what, "해석에서 제외한 파트라 기구에 넣지 않습니다.")
            )
            continue
        behavior = str(setting.get("behavior") or "rigid")
        if behavior == "deformable":
            made.refuse("body", what, FLEXIBLE_LATER)
            continue
        if behavior != "rigid":
            made.refuse("body", what, f"모르는 파트 거동입니다({behavior!r}).")
            continue
        if (
            str(setting.get("representation") or "solid") != "solid"
            or row.get("kind") == "sheet"
        ):
            made.refuse("body", what, SHEET_PART)
            continue
        mesh = _dict(setting.get("mesh"))
        if (
            mesh.get("element_size") is not None
            or str(mesh.get("method") or "automatic") != "automatic"
            or str(mesh.get("order") or "program_controlled") != "program_controlled"
        ):
            made.skipped.append(
                Flag(
                    "mesh",
                    f"메시 {name}",
                    "강체에는 메시가 없어 파트 메시 설정을 쓰지 않습니다.",
                )
            )
        mass = _number(row.get("mass"))
        center = _triple(row.get("center_of_mass"))
        tensor = _numbers(row.get("inertia"), 6)
        if mass is None or center is None or tensor is None:
            made.refuse("body", what, NO_MASS)
            continue
        if mass <= 0 or any(one <= 0 for one in tensor[:3]):
            made.refuse(
                "body", what, "질량과 관성의 대각 성분(Ixx · Iyy · Izz)은 0 보다 커야 합니다."
            )
            continue
        if scale is None:
            continue  # 단위를 몰라 이미 막았다.
        to_kg, to_m, to_kg_m2 = scale
        made.bodies.append(
            Body(
                name=name,
                mass_kg=mass * to_kg,
                center_m=(center[0] * to_m, center[1] * to_m, center[2] * to_m),
                inertia_kg_m2=(
                    tensor[0] * to_kg_m2,
                    tensor[1] * to_kg_m2,
                    tensor[2] * to_kg_m2,
                    tensor[3] * to_kg_m2,
                    tensor[4] * to_kg_m2,
                    tensor[5] * to_kg_m2,
                ),
            )
        )
    return {one for one in names if one.strip()}


def _mass_scale(root: dict[str, Any], made: Mechanism) -> tuple[float, float, float] | None:
    """`mass_units` · `length_units.mass_properties` → (kg, m, kg·m²) 곱수. 모르면 막고
    `None`."""
    declared = root.get("mass_units")
    if not isinstance(declared, dict):
        made.refuse(
            "body",
            "질량 단위",
            f"점 파일에 {_tag('mass_units')}가 없습니다. CompCore 에서 다시 내보내십시오.",
        )
        return None
    length_name = _dict(root.get("length_units")).get("mass_properties") or declared.get(
        "length"
    )
    found = (
        MASS_UNITS.get(str(declared.get("mass") or "")),
        LENGTH_UNITS.get(str(length_name or "")),
        INERTIA_UNITS.get(str(declared.get("inertia") or "")),
    )
    if any(one is None for one in found):
        made.refuse(
            "body",
            "질량 단위",
            "모르는 질량 · 길이 · 관성 단위입니다"
            f"(질량 {declared.get('mass')!r} · 길이 {length_name!r} · 관성"
            f" {declared.get('inertia')!r}).",
        )
        return None
    to_kg, to_m, to_kg_m2 = found
    assert to_kg is not None and to_m is not None and to_kg_m2 is not None
    return to_kg, to_m, to_kg_m2


def _part(
    name: str, made: Mechanism, named: set[str], kind: str, what: str, *, ground: bool
) -> bool:
    """이름으로 가리킨 파트가 기구에 있나 — 아니면 막고 거짓."""
    if name == GROUND:
        if ground:
            return True
        made.refuse(kind, what, "바닥(ground)이 아니라 파트를 적어야 합니다.")
        return False
    if name in made.suppressed:
        made.refuse(kind, what, f"파트 「{name}」 는 해석에서 제외한 파트입니다.")
        return False
    if name not in named:
        made.refuse(kind, what, f"파트 「{name}」 가 점 파일에 없습니다.")
        return False
    # 받지 않은 파트(유연체 · 질량 없음 …)면 그 줄이 이미 막았다 — 기구에는 넣지 않는다.
    return name in {one.name for one in made.bodies}


def _pair(
    row: dict[str, Any], made: Mechanism, named: set[str], kind: str, what: str
) -> tuple[str, str] | None:
    """기준 · 움직이는 파트 — 같거나 없으면 막고 `None`."""
    base, action = str(row.get("base") or GROUND), str(row.get("action") or "")
    if base == action:
        made.refuse(kind, what, "기준 파트와 움직이는 파트가 같습니다.")
        return None
    ok = _part(base, made, named, kind, what, ground=True)
    ok = _part(action, made, named, kind, what, ground=True) and ok
    return (base, action) if ok else None


# --- 조인트 · 구동 ------------------------------------------------------------------------


def _joints(block: dict[str, Any], made: Mechanism, named: set[str]) -> None:
    seen: set[str] = set()
    for row in _rows(block, "joints"):
        name = str(row.get("name") or "")
        kind = str(row.get("type") or "")
        what = f"조인트 「{name or '이름 없음'}」"
        if not name.strip():
            made.refuse("joint", what, "조인트 이름이 없습니다.")
            continue
        if name in seen:
            made.refuse("joint", what, "같은 이름의 조인트가 두 번 있습니다.")
            continue
        seen.add(name)
        if _extra_keys(row, JOINT_KEYS, made, "joint", what):
            continue
        if kind not in JOINTS:
            made.refuse("joint", what, _unknown(kind))
            continue
        pair = _pair(row, made, named, "joint", what)
        frame = str(row.get("cs") or "")
        ok = _needs_frame(frame, made, "joint", what)
        if pair is not None and ok:
            made.joints.append(
                Joint(name=name, kind=kind, base=pair[0], action=pair[1], frame=frame)
            )


def _drivers(block: dict[str, Any], made: Mechanism) -> None:
    joints = {one.name: one for one in made.joints}
    every = {
        str(row.get("name") or ""): str(row.get("type") or "")
        for row in _rows(block, "joints")
    }
    declared = _dict(block.get("units"))
    seen: set[str] = set()
    driven: dict[tuple[str, bool], str] = {}
    for row in _rows(block, "drivers"):
        name = str(row.get("name") or "")
        kind = str(row.get("kind") or "")
        what = f"구동 「{name or '이름 없음'}」"
        if not name.strip():
            made.refuse("driver", what, "구동 이름이 없습니다.")
            continue
        if name in seen:
            made.refuse("driver", what, "같은 이름의 구동이 두 번 있습니다.")
            continue
        seen.add(name)
        if _extra_keys(row, DRIVER_KEYS, made, "driver", what):
            continue
        if kind not in DRIVERS:
            made.refuse("driver", what, _unknown(kind))
            continue
        target = str(row.get("joint") or "")
        if target not in every:
            made.refuse("driver", what, f"조인트 「{target}」 가 없습니다.")
            continue
        joint_kind = every[target]
        if kind not in DRIVEN_BY.get(joint_kind, ()):
            made.refuse(
                "driver",
                what,
                f"{JOINT_LABELS.get(joint_kind, joint_kind)} 조인트 「{target}」 는"
                f" {DRIVER_LABELS[kind]} 구동을 받지 않습니다.",
            )
            continue
        turning = kind in ROTATION_DRIVERS
        if (target, turning) in driven:
            side = "회전" if turning else "미끄럼"
            made.refuse(
                "driver",
                what,
                f"조인트 「{target}」 의 {side}은 이미 구동 「{driven[(target, turning)]}」 가"
                " 정합니다. 한 방향에는 구동을 하나만 겁니다.",
            )
            continue
        driven[(target, turning)] = name
        table_units, fallback = DRIVER_UNITS[kind]
        unit = str(row.get("unit") or "") or (
            fallback if turning else str(declared.get(fallback) or "")
        )
        scale = table_units.get(unit)
        if scale is None:
            made.refuse(
                "driver",
                what,
                f"모르는 {DRIVER_LABELS[kind]} 단위입니다({unit!r}, 아는 것: "
                f"{' · '.join(table_units)}).",
            )
            continue
        value = _number(row.get("value"))
        if value is None:
            made.refuse("driver", what, f"{_tag('크기')}가 숫자가 아닙니다.")
            continue
        table, broken = _table_of(row)
        if broken:
            made.refuse("driver", what, broken)
            continue
        if kind in POSITION_DRIVERS and value * factor_at(table, 0.0) != 0:
            made.refuse("driver", what, POSITION_START)
            continue
        if target not in joints:
            continue  # 조인트가 이미 막혔다(까닭은 조인트 줄이 말한다).
        made.drivers.append(
            Driver(
                name=name,
                joint=target,
                kind=kind,
                value=value,
                unit=unit,
                value_si=value * scale,
                table=table,
            )
        )


# --- 힘 요소 ---------------------------------------------------------------------------


def _force_elements(block: dict[str, Any], made: Mechanism, named: set[str]) -> None:
    """스프링-댐퍼 · 부싱. 값은 내보내기 계 → SI(이름은 단위계 선언). 종류마다 읽는 칸이
    다르다 — 다른 종류의 칸이 차 있으면 막는다(부싱의 `preload: 0` 은 기본값이라 넘긴다)."""
    declared = _dict(block.get("units"))
    seen: set[str] = set()
    for row in _rows(block, "force_elements"):
        name = str(row.get("name") or "")
        kind = str(row.get("type") or "")
        label = FORCE_ELEMENT_LABELS.get(kind, "힘 요소")
        what = f"{label} 「{name or '이름 없음'}」"
        if not name.strip():
            made.refuse("force_element", what, "힘 요소 이름이 없습니다.")
            continue
        if name in seen:
            made.refuse("force_element", what, "같은 이름의 힘 요소가 두 번 있습니다.")
            continue
        seen.add(name)
        if kind not in FORCE_ELEMENTS:
            made.refuse("force_element", what, _unknown(kind))
            continue
        if kind == "bushing":
            shown = {key: value for key, value in row.items() if key != "preload"}
            if _number(row.get("preload")) not in (None, 0.0):
                shown["preload"] = row.get("preload")
            if _extra_keys(shown, BUSHING_KEYS, made, "force_element", what):
                continue
        elif _extra_keys(row, SPRING_KEYS, made, "force_element", what):
            continue
        pair = _pair(row, made, named, "force_element", what)
        found = (
            _spring(row, made, what, declared)
            if kind == "spring_damper"
            else _bushing(row, made, what, declared)
        )
        if pair is None or found is None:
            continue
        made.force_elements.append(
            ForceElement(name=name, kind=kind, base=pair[0], action=pair[1], **found)
        )


def _spring(
    row: dict[str, Any], made: Mechanism, what: str, declared: dict[str, Any]
) -> dict[str, Any] | None:
    """스프링 칸 → `ForceElement` 의 칸(SI). 끝 · 값이 틀리면 막고 `None`."""
    base_at, action_at = str(row.get("base_at") or ""), str(row.get("action_at") or "")
    ok = _needs_frame(
        base_at, made, "force_element", what, "스프링의 기준 쪽 끝은 좌표계의 원점입니다"
    )
    ok = (
        _needs_frame(
            action_at,
            made,
            "force_element",
            what,
            "스프링의 움직이는 쪽 끝은 좌표계의 원점입니다",
        )
        and ok
    )
    stiffness = _scalar(row, "stiffness", "강성", made, what, required=True)
    damping = _scalar(row, "damping", "감쇠", made, what)
    free = row.get("free_length")
    length = _number(free)
    if free is not None and (length is None or length <= 0):
        made.refuse(
            "force_element", what, f"{_tag('자유 길이')}는 비우거나 0 보다 커야 합니다."
        )
        return None
    preload = _number(row.get("preload")) if row.get("preload") is not None else 0.0
    if preload is None:
        made.refuse("force_element", what, f"{_tag('예하중')}이 숫자가 아닙니다.")
        return None
    scales = _scales(
        declared,
        (
            ("force_per_length", FORCE_PER_LENGTH_UNITS),
            ("damping", DAMPING_UNITS),
            ("length", LENGTH_UNITS),
            ("force", FORCE_UNITS),
        ),
        made,
        what,
    )
    if not ok or stiffness is None or damping is None or scales is None:
        return None
    start, end = made.frame(base_at), made.frame(action_at)
    assert start is not None and end is not None
    gap = math.dist(start.origin_m, end.origin_m)
    if gap < SPRING_GAP_M:
        made.refuse(
            "force_element",
            what,
            "두 끝이 처음에 같은 자리라 스프링의 방향이 없습니다. 두 좌표계의 원점을 떼어"
            " 놓으십시오.",
        )
        return None
    k_scale, c_scale, l_scale, f_scale = scales
    names = [declared[one] for one in ("force_per_length", "damping", "length", "force")]
    written = [f"강성 {stiffness:g} {names[0]}"]
    if damping:
        written.append(f"감쇠 {damping:g} {names[1]}")
    if length is not None:
        written.append(f"자유 길이 {length:g} {names[2]}")
    if preload:
        written.append(f"예하중 {preload:g} {names[3]}")
    return {
        "base_at": base_at,
        "action_at": action_at,
        "free_length_m": length * l_scale if length is not None else None,
        "preload_n": preload * f_scale,
        "stiffness": (stiffness * k_scale,),
        "damping": (damping * c_scale,),
        "written": " · ".join(written),
    }


def _bushing(
    row: dict[str, Any], made: Mechanism, what: str, declared: dict[str, Any]
) -> dict[str, Any] | None:
    """부싱 칸 → `ForceElement` 의 칸(SI). 강성은 셋이 꼭 있고, 나머지는 비우면 0 이다."""
    frame = str(row.get("cs") or "")
    ok = _needs_frame(
        frame, made, "force_element", what, "원점이 자리, 축이 강성 · 감쇠의 X · Y · Z 입니다"
    )
    values = {
        key: _vector(row, key, title, made, what, required=key == "stiffness")
        for key, title in (
            ("stiffness", "강성"),
            ("damping", "감쇠"),
            ("rotational_stiffness", "회전 강성"),
            ("rotational_damping", "회전 감쇠"),
        )
    }
    scales = _scales(
        declared,
        (
            ("force_per_length", FORCE_PER_LENGTH_UNITS),
            ("damping", DAMPING_UNITS),
            ("rotational_stiffness", ROTATIONAL_STIFFNESS_UNITS),
            ("rotational_damping", ROTATIONAL_DAMPING_UNITS),
        ),
        made,
        what,
    )
    if not ok or any(one is None for one in values.values()) or scales is None:
        return None
    k, c, kr, cr = (values[key] for key in values)
    assert k is not None and c is not None and kr is not None and cr is not None
    names = [
        declared[one]
        for one in (
            "force_per_length",
            "damping",
            "rotational_stiffness",
            "rotational_damping",
        )
    ]
    written = [f"강성 {_shown(k)} {names[0]}"]
    for title, found, unit in (
        ("감쇠", c, names[1]),
        ("회전 강성", kr, names[2]),
        ("회전 감쇠", cr, names[3]),
    ):
        if any(found):
            written.append(f"{title} {_shown(found)} {unit}")
    k_scale, c_scale, kr_scale, cr_scale = scales
    return {
        "frame": frame,
        "stiffness": tuple(one * k_scale for one in k),
        "damping": tuple(one * c_scale for one in c),
        "rotational_stiffness": tuple(one * kr_scale for one in kr),
        "rotational_damping": tuple(one * cr_scale for one in cr),
        "written": " · ".join(written),
    }


def _scales(
    declared: dict[str, Any],
    wanted: tuple[tuple[str, dict[str, float]], ...],
    made: Mechanism,
    what: str,
    kind: str = "force_element",
) -> tuple[float, ...] | None:
    """단위계 선언의 이름 → SI 곱수. 이름이 없거나 모르면 막고 `None`."""
    out: list[float] = []
    for dimension, table in wanted:
        name = str(declared.get(dimension) or "")
        scale = table.get(name)
        if scale is None:
            made.refuse(
                kind,
                what,
                f"단위계 선언의 {_tag(dimension)} 단위를 모릅니다({name!r}, 아는 것:"
                f" {' · '.join(table)}). CompCore 에서 다시 내보내십시오.",
            )
            return None
        out.append(scale)
    return tuple(out)


def _scalar(
    row: dict[str, Any],
    key: str,
    title: str,
    made: Mechanism,
    what: str,
    *,
    required: bool = False,
) -> float | None:
    """값 하나(0 이상). 비었으면 필수가 아니면 0, 틀리면 막고 `None`."""
    value = row.get(key)
    if value is None:
        if required:
            made.refuse("force_element", what, f"{_tag(title)}이(가) 없습니다.")
            return None
        return 0.0
    found = _number(value)
    if found is None or found < 0:
        made.refuse("force_element", what, f"{_tag(title)}은(는) 0 이상의 값 하나입니다.")
        return None
    return found


def _vector(
    row: dict[str, Any],
    key: str,
    title: str,
    made: Mechanism,
    what: str,
    *,
    required: bool = False,
) -> Vec3 | None:
    """X · Y · Z 셋(0 이상). 비었으면 필수가 아니면 0 셋, 틀리면 막고 `None`."""
    value = row.get(key)
    if value is None:
        if required:
            made.refuse("force_element", what, f"{_tag(title)}이(가) 없습니다.")
            return None
        return (0.0, 0.0, 0.0)
    found = _triple(value)
    if found is None or any(one < 0 for one in found):
        made.refuse(
            "force_element",
            what,
            f"{_tag(title)}은(는) 0 이상의 X · Y · Z 성분 셋입니다(좌표계의 축).",
        )
        return None
    return found


def _shown(values: tuple[float, ...]) -> str:
    return "(" + ", ".join(f"{one:g}" for one in values) + ")"


# --- 하중 · 바디 외력 · 처음 속도 ------------------------------------------------------------


def _loads(block: dict[str, Any], made: Mechanism) -> None:
    for row in _rows(block, "loads"):
        kind = str(row.get("type") or "")
        what = f"하중 「{row.get('name') or kind or '이름 없음'}」"
        if kind not in LOADS:
            made.refuse(
                "load",
                what,
                "다물체 동역학에서 받는 하중은 표준 중력 하나입니다. 바디에 거는 힘 · 토크는"
                f" {_tag('바디 외력')}으로 적습니다.",
            )
            continue
        if made.gravity is not None:
            made.refuse("load", what, "중력이 두 번 있습니다.")
            continue
        if _extra_keys(row, GRAVITY_KEYS, made, "load", what):
            continue
        direction = _triple(row.get("direction"))
        size = math.sqrt(_dot(direction, direction)) if direction is not None else 0.0
        if direction is None or size == 0:
            made.refuse("load", what, "중력의 방향이 없거나 0 입니다.")
            continue
        frame_name = str(row.get("cs") or "")
        unit_vector = (direction[0] / size, direction[1] / size, direction[2] / size)
        if frame_name.strip().lower() not in condition_model.GLOBAL_FRAMES:
            if not _needs_frame(frame_name, made, "load", what):
                continue
            frame = made.frame(frame_name)
            assert frame is not None
            unit_vector = _in_global(unit_vector, frame)
        made.gravity = Gravity(name=str(row.get("name") or "중력"), direction=unit_vector)


def _body_loads(block: dict[str, Any], made: Mechanism, named: set[str]) -> None:
    """바디 외력 · 외부 토크 — 파트 하나의 좌표계 원점에 건다. 방향은 그 좌표계의 **처음 축**
    성분이라 전역으로 옮겨 고정한다(따라 돌지 않는다), 크기는 정규화한 방향 x `magnitude`."""
    declared = _dict(block.get("units"))
    seen: set[str] = set()
    for row in _rows(block, "body_loads"):
        name = str(row.get("name") or "")
        kind = str(row.get("type") or "")
        label = BODY_LOAD_LABELS.get(kind, "바디 외력")
        what = f"{label} 「{name or '이름 없음'}」"
        if not name.strip():
            made.refuse("body_load", what, "바디 외력 이름이 없습니다.")
            continue
        if name in seen:
            made.refuse("body_load", what, "같은 이름의 바디 외력이 두 번 있습니다.")
            continue
        seen.add(name)
        if _extra_keys(row, BODY_LOAD_KEYS, made, "body_load", what):
            continue
        if kind not in BODY_LOADS:
            made.refuse("body_load", what, _unknown(kind))
            continue
        body = str(row.get("body") or "")
        ok = _part(body, made, named, "body_load", what, ground=False)
        frame_name = str(row.get("cs") or "")
        ok = (
            _needs_frame(
                frame_name,
                made,
                "body_load",
                what,
                "원점이 거는 자리, 방향은 그 좌표계의 처음 자세 성분입니다",
            )
            and ok
        )
        magnitude = _number(row.get("magnitude"))
        direction = _triple(row.get("direction"))
        size = math.sqrt(_dot(direction, direction)) if direction is not None else 0.0
        if magnitude is None:
            made.refuse("body_load", what, f"{_tag('크기')}가 숫자가 아닙니다.")
            continue
        if direction is None or size == 0:
            made.refuse("body_load", what, "방향이 없거나 0 입니다.")
            continue
        table, broken = _table_of(row)
        if broken:
            made.refuse("body_load", what, broken)
            continue
        dimension, units_of = (
            ("force", FORCE_UNITS) if kind == "force" else ("moment", MOMENT_UNITS)
        )
        scales = _scales(declared, ((dimension, units_of),), made, what, "body_load")
        if not ok or scales is None:
            continue
        frame = made.frame(frame_name)
        assert frame is not None
        unit_vector = _in_global(
            (direction[0] / size, direction[1] / size, direction[2] / size), frame
        )
        si = magnitude * scales[0]
        made.body_loads.append(
            BodyLoad(
                name=name,
                kind=kind,
                body=body,
                frame=frame_name,
                magnitude=magnitude,
                unit=str(declared.get(dimension) or ""),
                vector_si=(si * unit_vector[0], si * unit_vector[1], si * unit_vector[2]),
                table=table,
            )
        )


def _initial(
    root: dict[str, Any], block: dict[str, Any], made: Mechanism, named: set[str]
) -> None:
    """처음 속도 — 바디 선택 그룹(점 파일 `regions[on]` 이 그 파트의 `bodies[]` 줄) 또는
    「전체」 의 파트 모두에 같은 병진 속도(전역 성분). 같은 파트가 두 줄에 들면 막는다."""
    regions = _dict(root.get("regions"))
    declared = _dict(block.get("units"))
    given: dict[str, str] = {}
    for row in _rows(block, "initial"):
        kind = str(row.get("type") or "")
        on = str(row.get("on") or "")
        label = INITIAL_LABELS.get(kind, "초기조건")
        what = f"{label} 「{on or kind or '이름 없음'}」"
        if kind not in INITIAL:
            made.refuse(
                "initial", what, "다물체 동역학에서 받는 초기조건은 처음 속도 하나입니다."
            )
            continue
        if _extra_keys(row, INITIAL_KEYS, made, "initial", what):
            continue
        vector = _triple(row.get("vector"))
        if vector is None:
            made.refuse("initial", what, "속도(X, Y, Z)가 없습니다.")
            continue
        unit = str(row.get("unit") or "") or str(declared.get("velocity") or "")
        scale = VELOCITY_UNITS.get(unit)
        if scale is None:
            made.refuse(
                "initial",
                what,
                f"모르는 속도 단위입니다({unit!r}, 아는 것: {' · '.join(VELOCITY_UNITS)}).",
            )
            continue
        group = regions.get(on)
        if group is None and on in (ALL_BODIES, ""):
            members = [one.name for one in made.bodies]
        elif not isinstance(group, list) or not group:
            made.refuse("initial", what, f"바디 선택 그룹 「{on}」 이 점 파일에 없습니다.")
            continue
        elif not all(isinstance(one, dict) and "volume" in one for one in group):
            made.refuse(
                "initial",
                what,
                f"처음 속도는 바디 선택 그룹에 겁니다(「{on}」 은 면 · 엣지 그룹입니다).",
            )
            continue
        else:
            members = [str(one.get("name") or "") for one in group]
        # 해석에서 뺀 파트는 기구에 없다 — 그룹에 들어 있어도 넘긴다(「전체」 가 흔히 그렇다).
        members = [one for one in dict.fromkeys(members) if one not in made.suppressed]
        if not all(_part(one, made, named, "initial", what, ground=False) for one in members):
            continue
        twice = [one for one in members if one in given]
        if twice:
            made.refuse(
                "initial",
                what,
                f"파트 「{twice[0]}」 의 처음 속도가 이미 「{given[twice[0]]}」 에 있습니다."
                " 한 파트에는 처음 속도를 한 줄만 적습니다.",
            )
            continue
        if not members:
            made.refuse("initial", what, "그 그룹에 기구의 파트가 없습니다.")
            continue
        for one in members:
            given[one] = on
        made.initial.append(
            InitialVelocity(
                on=on,
                bodies=tuple(members),
                vector=vector,
                unit=unit,
                vector_m_s=(vector[0] * scale, vector[1] * scale, vector[2] * scale),
            )
        )


# --- 이력 · 알림 ---------------------------------------------------------------------------


def _histories(block: dict[str, Any], made: Mechanism, named: set[str]) -> None:
    joints = {str(row.get("name") or "") for row in _rows(block, "joints")}
    drivers = {str(row.get("name") or "") for row in _rows(block, "drivers")}
    for row in _rows(block, "histories"):
        kind = str(row.get("type") or "")
        if kind not in HISTORIES:
            made.refuse("history", f"이력 「{kind or '종류 없음'}」", _unknown(kind))
            continue
        label = HISTORY_LABELS[kind]
        target = str(
            row.get({"joint_reaction": "joint", "driver_effort": "driver"}.get(kind, "body"))
            or ""
        )
        what = f"{label} 「{target or '이름 없음'}」"
        if _extra_keys(row, HISTORY_KEYS[kind], made, "history", what):
            continue
        if kind == "joint_reaction" and target not in joints:
            made.refuse("history", what, f"조인트 「{target}」 가 없습니다.")
            continue
        if kind == "driver_effort" and target not in drivers:
            made.refuse("history", what, f"구동 「{target}」 가 없습니다.")
            continue
        at = str(row.get("at") or "") if kind == "body_motion" else ""
        if kind == "body_motion":
            if not _part(target, made, named, "history", what, ground=False):
                continue
            if at and not _needs_frame(at, made, "history", what):
                continue
        made.histories.append(History(kind=kind, target=target, at=at))


def _warn(block: dict[str, Any], made: Mechanism) -> None:
    """막지 않고 알린다(CompCore 동역학 설계 6장) — 바닥과 이어지지 않은 파트, 출발 충격, 자리
    구동의 꺾임(M-4 설계 2.2)."""
    links: dict[str, set[str]] = {}
    for row in [*_rows(block, "joints"), *_rows(block, "force_elements")]:
        base, action = str(row.get("base") or GROUND), str(row.get("action") or "")
        links.setdefault(base, set()).add(action)
        links.setdefault(action, set()).add(base)
    reached, todo = {GROUND}, [GROUND]
    while todo:
        for one in links.get(todo.pop(), set()) - reached:
            reached.add(one)
            todo.append(one)
    for body in made.bodies:
        if body.name not in reached:
            made.warnings.append(
                Flag(
                    "body",
                    f"파트 「{body.name}」",
                    "바닥과 조인트로 이어지지 않아 자유롭게 움직입니다(중력이 있으면"
                    " 떨어집니다).",
                )
            )
    for driver in made.drivers:
        what = f"구동 「{driver.name}」"
        if driver.kind in SPEED_DRIVERS and driver.value_si * driver.factor(0.0) != 0:
            effort = "토크" if driver.turning else "힘"
            made.warnings.append(
                Flag(
                    "driver",
                    what,
                    f"0 이 아닌 {DRIVER_LABELS[driver.kind]}에서 시작합니다. 구동은 정지에서"
                    f" 출발하므로 첫 순간에 큰 {effort}이 생깁니다(시간 곡선을 0 에서 올리기를"
                    " 권합니다).",
                )
            )
        elif driver.kind in POSITION_DRIVERS and driver.value_si and _kinked(driver.table):
            made.warnings.append(Flag("driver", what, POSITION_KINKS))


def _kinked(table: Table) -> bool:
    """배율의 기울기가 바뀌는 곳이 있나 — 출발 전(정지) · 표의 구간들 · 마지막 점 뒤(상수)."""
    slopes = [0.0, *((f1 - f0) / (t1 - t0) for (t0, f0), (t1, f1) in pairwise(table)), 0.0]
    return any(a != b for a, b in pairwise(slopes))


# --- 작은 도구 -------------------------------------------------------------------------


def _unknown(kind: str) -> str:
    """받지 않는 종류의 까닭 — 계약에 없는 종류다(계약의 종류는 다 받는다)."""
    return f"모르는 종류입니다({kind!r})."


def _extra_keys(
    row: dict[str, Any], known: tuple[str, ...], made: Mechanism, kind: str, what: str
) -> bool:
    """읽지 않는 칸이 차 있으면 막고 참."""
    extra = sorted(key for key, value in row.items() if key not in known and _filled(value))
    if extra:
        made.refuse(
            kind,
            what,
            f"다물체 동역학에서 읽지 않는 칸이 있습니다({_tags(extra)}).",
        )
    return bool(extra)


def _tags(names: list[str]) -> str:
    return ", ".join(_tag(one) for one in names)


def _filled(value: Any) -> bool:
    """칸이 찼나 — `None` · 빈 글자 · 빈 목록 · 빈 dict 는 안 적은 것이다."""
    if value is None:
        return False
    if isinstance(value, str):
        return bool(value.strip())
    if isinstance(value, list | tuple | dict):
        return bool(value)
    return True


def _table_of(row: dict[str, Any]) -> tuple[Table, str]:
    """구동 · 바디 외력의 시간별 배율 — 표, 또는 까닭. 곡선을 표로 풀지 않은 채 오면 막는다."""
    table, broken = _time_table(row.get("time_table"))
    if not broken and not table and str(row.get("curve") or "").strip():
        broken = (
            f"{_tag('시간 곡선')}을 {_tag('시간별 배율')} 표로 풀지 않은 채 보냈습니다."
            " CompCore 에서 다시 내보내십시오."
        )
    return table, broken


def _time_table(value: Any) -> tuple[Table, str]:
    """시간별 배율 `[[t, 배율], …]` — 0 초에서 시작, 시간이 늘어나는 차례. 비면 상수다."""
    if value is None or value == []:
        return (), ""
    broken = (
        f"{_tag('시간별 배율')}은 0 초에서 시작해 시간이 늘어나는 [시간, 배율] 쌍이어야"
        " 합니다."
    )
    if not isinstance(value, list):
        return (), broken
    out: list[tuple[float, float]] = []
    for pair in value:
        numbers = _numbers(pair, 2)
        if numbers is None:
            return (), broken
        out.append((numbers[0], numbers[1]))
    if out[0][0] != 0 or any(b[0] <= a[0] for a, b in pairwise(out)):
        return (), broken
    return tuple(out), ""


def _in_global(vector: Vec3, frame: Frame) -> Vec3:
    """좌표계 성분 → 전역 성분."""
    return (
        vector[0] * frame.x_axis[0]
        + vector[1] * frame.y_axis[0]
        + vector[2] * frame.z_axis[0],
        vector[0] * frame.x_axis[1]
        + vector[1] * frame.y_axis[1]
        + vector[2] * frame.z_axis[1],
        vector[0] * frame.x_axis[2]
        + vector[1] * frame.y_axis[2]
        + vector[2] * frame.z_axis[2],
    )


def _dot(a: Vec3 | None, b: Vec3 | None) -> float:
    if a is None or b is None:
        return 0.0
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def _cross(a: Vec3, b: Vec3) -> Vec3:
    return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])


def _number(value: Any) -> float | None:
    """유한한 수 — 참 · 거짓과 글자는 수가 아니다(CompCore 는 식을 풀어 보낸다)."""
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    return float(value) if math.isfinite(value) else None


def _numbers(value: Any, count: int) -> list[float] | None:
    if not isinstance(value, list | tuple) or len(value) != count:
        return None
    found = [_number(one) for one in value]
    if any(one is None for one in found):
        return None
    return [one for one in found if one is not None]


def _triple(value: Any) -> Vec3 | None:
    found = _numbers(value, 3)
    return (found[0], found[1], found[2]) if found is not None else None


def _dict(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _rows(block: dict[str, Any], key: str) -> list[dict[str, Any]]:
    value = block.get(key)
    return [one for one in value if isinstance(one, dict)] if isinstance(value, list) else []
