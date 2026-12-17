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

## 무엇을 받나 — 1차는 세 픽스처가 쓰는 것만(사용자 결정 2026-12-18)

회전 · 미끄럼 조인트, 각속도 구동, 표준 중력, 이력 셋(조인트 반력 · 구동 힘·토크 · 바디
운동). 계약에 있는 나머지(고정 · 원통 · 구면 조인트, 회전각 · 각가속도 · 미끄럼 구동,
스프링-댐퍼 · 부싱, 바디 외력 · 외부 토크, 처음 속도)는 **까닭과 함께 막는다**(M-4). 조용히
버리면 사람이 건 조건이 빠진 채 그럴듯한 시간 이력이 나온다. 받는 목록은 아래 상수이고,
능력표(M-3)도 여기서 끌어간다.

모르는 칸도 막는다 — 칸이 차 있는데 우리가 읽지 않으면 그것은 받지 않은 조건이다. 빈 값
(`None` · 빈 글자 · 빈 목록)은 「안 적음」 이다(CompCore 는 모든 칸을 기본값으로 채워 보낸다).

## 단위 — 읽으면서 SI 로

질량 · 관성은 `mass_units`, 무게중심 · 좌표계 원점의 길이는 `length_units` 가 말한다. 모르는
이름이면 막는다 — 짐작하면 10³ 배 틀린 질량이 오류 없이 돈다. 기구는 SI(kg · m · s · rad)로
담는다(Exudyn 의 허용오차 기본값이 SI 에 맞춰져 있다 — 설계 초안 2.4). 관성은 **무게중심 기준 ·
전역 축의 텐서** `[Ixx, Iyy, Izz, Ixy, Iyz, Ixz]`(비대각 -∫xy dm, OCC 그대로)이고 **부호를
바꾸지 않는다** — 뒤집으면 비대칭 회전체의 조인트 모멘트가 63 % 어긋난다(설계 초안 5.1).

## 결과의 틀과 시각 — CompCore ADR 0014 의 12(2026-12-18, 우리 물음 a ~ d 의 답)

읽기는 쓰지 않지만 풀이(`exudyn_adapter` · `extract`)가 따르는 약속이라 여기 적어 둔다.
조인트 반력은 조인트가 `action` 에 거는 힘 · 모멘트를 `base` 에 붙어 함께 도는 조인트
좌표계 성분으로(`base` 가 `ground` 면 전역에 선 틀), 바디 운동은 전역 성분(점의 처음
자리에서의 변위 · 속도 · 가속도, 바디의 각속도 · 각가속도)으로, 바디 외력 · 외부 토크는 따라
돌지 않는 힘(방향은 좌표계의 처음 자세로 고정, 거는 점은 바디와 함께)으로 다룬다. 출력은
`output_count` = N 이면 0 s 를 넣어 N + 1 점(t = k · `end_time` / N), `max_time_step` 이 비면
min(`end_time` / N, 1 ms) — 기구 덱(`deck.time_plan`)이 정한다.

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

# --- 받는 것(1차) — 능력표 · 시험이 이 상수를 본다 ------------------------------------

JOINTS: tuple[str, ...] = ("revolute", "translational")
DRIVERS: tuple[str, ...] = ("angular_velocity",)
LOADS: tuple[str, ...] = ("standard_earth_gravity",)
HISTORIES: tuple[str, ...] = ("joint_reaction", "driver_effort", "body_motion")
INITIAL: tuple[str, ...] = ()
FORCE_ELEMENTS: tuple[str, ...] = ()
BODY_LOADS: tuple[str, ...] = ()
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

# --- 계약(CompCore ADR 0014)에는 있지만 아직 받지 않는 것 — M-4 -------------------------

CONTRACT_JOINTS = ("fixed", "revolute", "translational", "cylindrical", "spherical")
ROTATION_DRIVERS = ("angle", "angular_velocity", "angular_acceleration")
SLIDE_DRIVERS = ("displacement", "velocity", "acceleration")
CONTRACT_DRIVERS = (*ROTATION_DRIVERS, *SLIDE_DRIVERS)
CONTRACT_FORCE_ELEMENTS = ("spring_damper", "bushing")
CONTRACT_BODY_LOADS = ("force", "torque")
CONTRACT_INITIAL = ("velocity",)
CONTRACT_HISTORIES = HISTORIES
#: 조인트가 허락하는 구동(CompCore `DRIVERS_OF` 와 같다) — 원통은 회전 · 미끄럼 둘 다.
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
HISTORY_KEYS: dict[str, tuple[str, ...]] = {
    "joint_reaction": ("type", "joint"),
    "driver_effort": ("type", "driver"),
    "body_motion": ("type", "body", "at"),
}
GRAVITY_KEYS = ("name", "type", "cs", "direction")
#: 묶음마다 읽는 칸 — 능력표의 `fields.<묶음>`. 이력은 종류마다 읽는 칸을 합친다(CompCore 는
#: 묶음 단위로 거른다). 받는 종류가 없는 묶음(힘 요소 · 바디 외력)은 읽는 칸도 없다.
FIELDS: dict[str, tuple[str, ...]] = {
    "joints": JOINT_KEYS,
    "drivers": DRIVER_KEYS,
    "histories": tuple(dict.fromkeys(key for keys in HISTORY_KEYS.values() for key in keys)),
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

#: 축이 단위 벡터 · 서로 직교인지 볼 때의 허용오차.
AXIS_TOLERANCE = 1e-6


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
    "조인트가 하나도 없습니다. 파트는 조인트로 바닥이나 다른 파트에 잇습니다(조인트 없이"
    " 떨어지기만 하는 기구는 받지 않습니다)."
)
LATER = (
    "1차로 받는 것은 회전 · 미끄럼 조인트, 각속도 구동, 표준 중력, 이력 셋입니다(ADR 0017)."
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


@dataclass(frozen=True)
class Driver:
    name: str
    joint: str
    kind: str
    value: float
    """적힌 크기(적힌 단위)."""
    unit: str
    """적힌 단위 — 비면 그 종류의 기본(각속도 rad/s)."""
    value_si: float
    """SI 크기(각속도 rad/s)."""
    table: tuple[tuple[float, float], ...] = ()
    """시간별 배율 `(t s, 배율)` — 비면 처음부터 끝까지 1. 선형 보간, 마지막 점 뒤는 그
    배율."""

    def factor(self, time_s: float) -> float:
        """그 시각의 배율."""
        if not self.table:
            return 1.0
        if time_s <= self.table[0][0]:
            return self.table[0][1]
        for (t0, f0), (t1, f1) in pairwise(self.table):
            if time_s <= t1:
                return f0 + (f1 - f0) * (time_s - t0) / (t1 - t0)
        return self.table[-1][1]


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
    gravity: Gravity | None = None
    histories: list[History] = field(default_factory=list)
    suppressed: list[str] = field(default_factory=list)
    """해석에서 제외한 파트 — 기구에 넣지 않는다."""
    refused: list[Flag] = field(default_factory=list)
    """받지 않는 것 — 하나라도 있으면 작업을 만들지 않는다."""
    skipped: list[Flag] = field(default_factory=list)
    """답을 바꾸지 않아 넘긴 것(강체의 파트 메시 …)."""
    warnings: list[Flag] = field(default_factory=list)
    """막지 않고 알리는 것 — 바닥과 이어지지 않은 파트, 출발 충격."""

    def refuse(self, kind: str, what: str, why: str) -> None:
        self.refused.append(Flag(kind, what, why))

    def frame(self, name: str) -> Frame | None:
        return next((one for one in self.frames if one.name == name), None)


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
    _loads(block, made)
    for row in _rows(block, "initial"):
        what = f"초기조건 「{row.get('name') or row.get('type') or '이름 없음'}」"
        made.refuse(
            "initial",
            what,
            _later(str(row.get("type") or ""), CONTRACT_INITIAL, INITIAL_LABELS),
        )
    for row in _rows(block, "force_elements"):
        kind_of = str(row.get("type") or "")
        label = FORCE_ELEMENT_LABELS.get(kind_of, kind_of or "힘 요소")
        made.refuse(
            "force_element",
            f"{label} 「{row.get('name') or '이름 없음'}」",
            _later(kind_of, CONTRACT_FORCE_ELEMENTS, FORCE_ELEMENT_LABELS),
        )
    for row in _rows(block, "body_loads"):
        kind_of = str(row.get("type") or "")
        label = BODY_LOAD_LABELS.get(kind_of, kind_of or "바디 외력")
        made.refuse(
            "body_load",
            f"{label} 「{row.get('name') or '이름 없음'}」",
            _later(kind_of, CONTRACT_BODY_LOADS, BODY_LOAD_LABELS),
        )
    _histories(block, made, named)
    _warn(block, made)
    # **빈 기구는 받지 않는다** — 파트 · 조인트가 하나도 없으면 풀 것이 없다. 적힌 줄이 있는데
    # 다 막혔으면 그 줄들이 까닭을 말한다.
    if not made.bodies and not any(one.kind == "body" for one in made.refused):
        made.refuse("body", "파트", NO_BODIES)
    if not made.joints and not any(one.kind == "joint" for one in made.refused):
        made.refuse("joint", "조인트", NO_JOINTS)
    return made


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


def _needs_frame(name: str, made: Mechanism, kind: str, what: str) -> bool:
    """이름으로 가리킨 좌표계가 있고 쓸 수 있나 — 아니면 막고 거짓."""
    if not name.strip() or name.strip().lower() in condition_model.GLOBAL_FRAMES:
        made.refuse(
            kind,
            what,
            "이름 있는 좌표계가 있어야 합니다(원점이 자리, Z축이 회전축 · 미끄럼 방향입니다).",
        )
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


# --- 조인트 · 구동 · 하중 · 이력 ------------------------------------------------------------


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
            made.refuse("joint", what, _later(kind, CONTRACT_JOINTS, JOINT_LABELS))
            continue
        base, action = str(row.get("base") or GROUND), str(row.get("action") or "")
        if base == action:
            made.refuse("joint", what, "기준 파트와 움직이는 파트가 같습니다.")
            continue
        ok = _part(base, made, named, "joint", what, ground=True)
        ok = _part(action, made, named, "joint", what, ground=True) and ok
        frame = str(row.get("cs") or "")
        ok = _needs_frame(frame, made, "joint", what) and ok
        if ok:
            made.joints.append(
                Joint(name=name, kind=kind, base=base, action=action, frame=frame)
            )


def _drivers(block: dict[str, Any], made: Mechanism) -> None:
    joints = {one.name: one for one in made.joints}
    every = {
        str(row.get("name") or ""): str(row.get("type") or "")
        for row in _rows(block, "joints")
    }
    seen: set[str] = set()
    driven: dict[str, str] = {}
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
            made.refuse("driver", what, _later(kind, CONTRACT_DRIVERS, DRIVER_LABELS))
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
        if target in driven:
            made.refuse(
                "driver",
                what,
                f"조인트 「{target}」 는 이미 구동 「{driven[target]}」 가 정합니다. 한"
                " 방향에는 구동을 하나만 겁니다.",
            )
            continue
        driven[target] = name
        unit = str(row.get("unit") or "")
        scale = ANGULAR_VELOCITY_UNITS.get(unit or "rad/s")
        if scale is None:
            made.refuse(
                "driver",
                what,
                f"모르는 각속도 단위입니다({unit!r}, 아는 것: "
                f"{' · '.join(ANGULAR_VELOCITY_UNITS)}).",
            )
            continue
        value = _number(row.get("value"))
        if value is None:
            made.refuse("driver", what, f"{_tag('크기')}가 숫자가 아닙니다.")
            continue
        table, broken = _time_table(row.get("time_table"))
        if not broken and not table and str(row.get("curve") or "").strip():
            broken = (
                f"{_tag('시간 곡선')}을 {_tag('시간별 배율')} 표로 풀지 않은 채 보냈습니다."
                " CompCore 에서 다시 내보내십시오."
            )
        if broken:
            made.refuse("driver", what, broken)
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


def _histories(block: dict[str, Any], made: Mechanism, named: set[str]) -> None:
    joints = {str(row.get("name") or "") for row in _rows(block, "joints")}
    drivers = {str(row.get("name") or "") for row in _rows(block, "drivers")}
    for row in _rows(block, "histories"):
        kind = str(row.get("type") or "")
        if kind not in HISTORIES:
            made.refuse(
                "history",
                f"이력 「{kind or '종류 없음'}」",
                _later(kind, CONTRACT_HISTORIES, HISTORY_LABELS),
            )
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
    """막지 않고 알린다(CompCore 동역학 설계 6장) — 바닥과 이어지지 않은 파트, 출발 충격."""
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
        start = driver.value_si * driver.factor(0.0)
        if driver.kind == "angular_velocity" and start != 0:
            made.warnings.append(
                Flag(
                    "driver",
                    f"구동 「{driver.name}」",
                    "0 이 아닌 각속도에서 시작합니다. 처음 속도가 없으면 첫 순간에 큰 토크가"
                    " 생깁니다(시간 곡선을 0 에서 올리기를 권합니다).",
                )
            )


# --- 작은 도구 -------------------------------------------------------------------------


def _later(
    kind: str, contract_kinds: tuple[str, ...], labels: dict[str, str] | None = None
) -> str:
    """받지 않는 종류의 까닭 — 계약에 있으면 「아직」, 없으면 「모르는」."""
    label = (labels or {}).get(kind, kind)
    if kind in contract_kinds:
        return f"{label}은(는) 아직 받지 않습니다. {LATER}"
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


def _time_table(value: Any) -> tuple[tuple[tuple[float, float], ...], str]:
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
