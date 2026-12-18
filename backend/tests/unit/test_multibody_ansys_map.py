"""Mechanical 대조(ADR 0017 의 M-5 · M-4b)의 **대응을 Ansys 없이** 본다 —
`multibody/ansys_map.py`.

HHT-α 값 · 명령 조각, 좌표계(회전 변환 차례 · `LOCAL` 각) · 주축, 중복 구속을 풀 성분 고르기,
짓는 계획(조인트 종류 — 고정은 모두 묶은 General · 미끄럼의 축 바꿈, 회전 구동 셋, 바디
하중), Mechanical 이 쓴 입력 파일 읽기 · 확인 · 고치기(구동의 `dj` · 하중의 원격 점),
풀이 로그(HHT-α 되읽기 · 걸음 · 질량), POST26 CSV → 이력(부호 · 축 · 0 s 모름 · 모멘트는 MPC184
가 잰 action 쪽 점 그대로 — M-4a, CompCore ADR 0014 의 12).

실제로 Mechanical 로 풀어 손셈 · Exudyn 과 견주는 것은 `tests/ansys/test_multibody_ansys.py`
(`-m ansys`)다. 입력 파일 · 풀이 로그는 Mechanical · MAPDL 2025 R2 가 쓴 줄을 줄여 흉내 낸다
(줄의 꼴은 실측 그대로 — CRLF, 한글 조인트 이름은 OS 글자 판).
"""

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any

import numpy as np
import pytest

from app.core import cases
from app.core.multibody import ansys_map
from app.core.multibody import checks as mechanism_checks
from app.core.multibody import deck as deck_io
from app.core.multibody import extract as mechanism_extract
from app.core.multibody.read import read
from app.core.solve import mapdl
from app.core.stages import StageFailure

DOE = Path(__file__).resolve().parents[1] / "fixtures" / "doe"
PENDULUM = "동역학_진자"
CRANK = "동역학_슬라이더크랭크"
ROTOR = "동역학_비대칭회전체"
#: M-4b 의 대상 — 나머지 칸 열(README ④ ⑤ ⑥ ⑦ ⑪ ⑫).
FIXED = "동역학_고정외팔"
SPHERE = "동역학_구면진자"
CYLINDER = "동역학_원통구동둘"
DROP = "돌리며 떨어뜨리기"
ANGLE = "동역학_회전각진자"
PUSH = "동역학_바디외력"
TWIST = "동역학_외부토크"


def _view(folder: str, point: int = 1, case: str | None = None) -> dict[str, Any]:
    raw = json.loads((DOE / folder / "points" / f"p{point:04d}.json").read_text("utf-8"))
    found, broken = cases.chains(raw)
    assert not broken and (case is not None or len(found) == 1)
    for chain in found:
        viewed = cases.view(raw, chain)
        assert viewed is not None
        if case is None or viewed["conditions"]["case"]["name"] == case:
            return viewed
    raise AssertionError(f"{folder} 에 케이스 「{case}」 가 없다")


def _deck(folder: str, point: int = 1, case: str | None = None) -> dict[str, Any]:
    return deck_io.build(read(_view(folder, point, case)), export_units="mm_n_tonne")


def _turn(axis: str, degrees: float) -> np.ndarray:
    c, s = math.cos(math.radians(degrees)), math.sin(math.radians(degrees))
    if axis == "X":
        return np.array([[1.0, 0.0, 0.0], [0.0, c, -s], [0.0, s, c]])
    if axis == "Y":
        return np.array([[c, 0.0, s], [0.0, 1.0, 0.0], [-s, 0.0, c]])
    return np.array([[c, -s, 0.0], [s, c, 0.0], [0.0, 0.0, 1.0]])


# --- 수치 감쇠 · 명령 조각 ------------------------------------------------------------------


def test_HHT_α_는_Exudyn_과_같은_스펙트럼_반경에서_α_m_을_0_으로_둔다() -> None:
    plan = ansys_map.integration()
    assert plan.rho == 0.8
    assert plan.alpha_m == 0.0
    assert plan.alpha_f == pytest.approx(1 / 9)
    assert plan.gamma == pytest.approx(0.5 + 1 / 9)
    assert plan.beta == pytest.approx(0.25 * (10 / 9) ** 2)
    said = ansys_map.solution_commands(_deck(PENDULUM))
    assert said.splitlines()[1:] == [
        "trnopt,full,,,,,hht",
        "tintp,,0.308641975,0.611111111,,,,,,,0.111111111,0.000000000",
    ]
    # 입력 파일의 글자 판이 OS 마다 다르다 — 명령 조각은 ASCII 만.
    said.encode("ascii")


def test_중력은_축_하나면_Earth_Gravity_그_밖은_ACEL_이다() -> None:
    g = ansys_map.STANDARD_GRAVITY
    assert ansys_map.gravity_axis([0.0, -g, 0.0]) == "NegativeYAxis"
    assert ansys_map.gravity_axis([g, 0.0, 0.0]) == "PositiveXAxis"
    assert ansys_map.gravity_axis([0.0, 0.0, -g]) == "NegativeZAxis"
    assert ansys_map.gravity_axis([0.0, -9.81, 0.0]) is None  # 표준 크기가 아니다
    assert ansys_map.gravity_axis(None) is None
    oblique = [0.0, -g / math.sqrt(2), -g / math.sqrt(2)]
    assert ansys_map.gravity_axis(oblique) is None
    deck = _deck(PENDULUM)
    assert "acel" not in ansys_map.solution_commands(deck)
    deck["gravity"] = {"name": "중력", "vector": oblique}
    # 틀의 가속도 = 중력의 반대, mm/s² (Mechanical 의 Earth Gravity 가 쓰는 꼴).
    last = ansys_map.solution_commands(deck).splitlines()[-1]
    assert last == f"acel,0,{g / math.sqrt(2) * 1000:.15g},{g / math.sqrt(2) * 1000:.15g}"


# --- 좌표계 · 주축 --------------------------------------------------------------------------


def test_좌표계는_Z_Y_X_차례로_돌리고_LOCAL_각은_Mechanical_이_쓴_값이다() -> None:
    """고정축 X → Y → Z (30°, 20°, 10°) — Mechanical 좌표계는 움직이는 축으로 쌓이므로 Z → Y →
    X 로 넣는다. 그 좌표계를 Mechanical 이 입력 파일에
    `local,13,0,…,-1.17022943307879,28.0243206736047,22.7958772588585` 로 썼다(실측)."""
    turn = _turn("Z", 10) @ _turn("Y", 20) @ _turn("X", 30)
    axes = turn.T.tolist()  # 행이 x · y · z 축(전역 성분)
    steps = ansys_map.transformations(axes)
    assert [axis for axis, _ in steps] == ["Z", "Y", "X"]
    assert [angle for _, angle in steps] == pytest.approx([10.0, 20.0, 30.0])
    # 움직이는 축으로 쌓으면(오른쪽 곱) 처음 축이 나온다.
    built = np.eye(3)
    for axis, angle in steps:
        built = built @ _turn(axis, angle)
    assert np.allclose(built, turn, atol=1e-12)
    angles = ansys_map.local_angles(turn)
    assert angles == pytest.approx(
        (-1.17022943307879, 28.0243206736047, 22.7958772588585), abs=1e-10
    )
    assert np.allclose(ansys_map.from_local_angles(angles), turn, atol=1e-12)
    # 돌리지 않은 축은 변환이 없다.
    assert ansys_map.transformations([[1, 0, 0], [0, 1, 0], [0, 0, 1]]) == []


def test_주축은_전역에_가장_가까운_차례로_고르고_Mechanical_과_같은_각을_낸다() -> None:
    # 회전체 — Mechanical 도 θzx = 19.6447034312523° 로 썼다(실측).
    rotor = _deck(ROTOR)["bodies"][0]["inertia"]
    moments, turn = ansys_map.principal(rotor)
    assert ansys_map.local_angles(turn) == pytest.approx(
        (0.0, 0.0, 19.6447034312523), abs=1e-8
    )
    # 진자 — Mechanical 은 θxy = 2.9999999999985°(형상에서 잰 값), 우리는 점 파일 텐서에서.
    pendulum = _deck(PENDULUM)["bodies"][0]["inertia"]
    _, turn = ansys_map.principal(pendulum)
    assert ansys_map.local_angles(turn) == pytest.approx((3.0, 0.0, 0.0), abs=1e-6)
    for inertia in (rotor, pendulum):
        moments, turn = ansys_map.principal(inertia)
        ixx, iyy, izz, ixy, iyz, ixz = inertia
        tensor = np.array([[ixx, ixy, ixz], [ixy, iyy, iyz], [ixz, iyz, izz]])
        assert np.allclose(turn @ np.diag(moments) @ turn.T, tensor, atol=1e-15)
        assert np.linalg.det(turn) == pytest.approx(1.0)
        assert all(turn[k, k] > 0 for k in range(3))
    # 대각이면 돌리지 않는다 — 셈 찌꺼기 곱관성(1e-20)이 붙은 축대칭 파트도.
    moments, turn = ansys_map.principal([2.0, 2.0, 1.0, 1e-20, 0.0, 0.0])
    assert np.array_equal(turn, np.eye(3))
    assert moments.tolist() == [2.0, 2.0, 1.0]


# --- 중복 구속 풀기 · 짓는 계획 --------------------------------------------------------------


def test_크랭크의_중복_구속_셋은_크랭크_핀의_힘_Z_모멘트_X_Y_를_푼다() -> None:
    """규칙: 덱 차례로, 한 조인트 안에서는 모멘트를 힘보다 먼저, 빼도 평형 행렬의 계수가
    그대로인 성분 — 구동이 걸린 「크랭크 축」 은 건너뛴다."""
    deck = _deck(CRANK)
    released = ansys_map.releases(deck)
    assert released == {"크랭크 핀": (2, 3, 4)}
    assert ansys_map.released_names(released) == {
        "크랭크 핀": ["force.z", "moment.x", "moment.y"]
    }
    # 푼 수 = 중복 구속 수, 남은 성분은 독립(계수 그대로).
    matrix, owners = mechanism_checks.equilibrium(deck)
    rank = mechanism_checks.rank_of(matrix)
    keep = [
        index
        for index, (name, component) in enumerate(owners)
        if component not in released.get(name, ())
    ]
    assert matrix.shape[1] - rank == 3
    assert mechanism_checks.rank_of(matrix[:, keep]) == rank == len(keep)
    # 푼 성분은 Exudyn 이 「하나로 정해지지 않는다」 고 적는 성분이다.
    _, loose = mechanism_checks.undetermined(deck)
    assert set(loose["크랭크 핀"]) >= {"force.z", "moment.x", "moment.y"}
    assert ansys_map.releases(_deck(PENDULUM)) == {}
    assert ansys_map.releases(_deck(ROTOR)) == {}


def test_구동이_걸린_조인트끼리_겹친_중복_구속은_까닭으로_막는다() -> None:
    deck = _deck(ROTOR)
    twin = {**deck["joints"][0], "name": "회전 둘", "drivers": ["모터 둘"]}
    deck["joints"].append(twin)
    deck["drivers"].append({**deck["drivers"][0], "name": "모터 둘", "joint": "회전 둘"})
    with pytest.raises(StageFailure) as caught:
        ansys_map.releases(deck)
    assert caught.value.code == "mechanism_invalid"
    # CompCore · MCP 에 보이는 문장 — 줄표가 없고, 칸 이름표는 작은 꺾쇠 따옴표.
    assert "\u2018exudyn\u2019" in caught.value.message
    assert "—" not in caught.value.message


def test_짓는_계획은_푼_조인트를_General_로_미끄럼은_Mechanical_의_X_로_짓는다() -> None:
    drawn = ansys_map.plan(_deck(CRANK))
    by_name = {one.name: one for one in drawn.joints}
    axis = by_name["크랭크 축"]
    assert (axis.mechanical, axis.driven, axis.order) == ("Revolute", True, (0, 1, 2, 3, 4, 5))
    pin = by_name["크랭크 핀"]
    assert (pin.mechanical, pin.released) == ("General", (2, 3, 4))
    # 회전 조인트(Z 회전) + 푼 셋(Z 이동 · X · Y 회전) → X · Y 이동만 묶는다.
    assert (pin.free_translations, pin.rotations, pin.held_dofs) == (
        (False, False, True),
        "FreeAll",
        (1, 2),
    )
    slide = by_name["미끄럼"]
    assert (slide.mechanical, slide.order) == ("Translational", ansys_map.SLIDE_ORDER)
    # 덱의 미끄럼 축(z)이 Mechanical 좌표계의 X — (x', y', z') = (z, x, y).
    joint = next(one for one in _deck(CRANK)["joints"] if one["name"] == "미끄럼")
    assert slide.axes == (
        tuple(joint["axes"][2]),
        tuple(joint["axes"][0]),
        tuple(joint["axes"][1]),
    )
    assert [one.tag for one in drawn.joints] == ["seb_j1", "seb_j2", "seb_j3", "seb_j4"]
    assert [one.tag for one in drawn.bodies] == ["SEB_B1", "SEB_B2", "SEB_B3"]
    # 세션 단위 mm · t: 크랭크 핀 (0.04, 0, 0.016) m → mm, 질량 kg → t.
    assert pin.origin_mm == pytest.approx((40.0, 0.0, 16.0))
    assert drawn.bodies[0].mass_t == pytest.approx(0.0863083193e-3)


def test_구동_표는_덱의_배율_x_크기에_양_끝을_잇는다() -> None:
    deck = _deck(CRANK)
    driver = deck["drivers"][0]
    assert ansys_map.driver_table(driver, 2.2) == pytest.approx(
        [(0.0, 0.0), (0.2, 2 * math.pi), (2.2, 2 * math.pi)]
    )
    flat = {**driver, "table": None}
    assert ansys_map.driver_table(flat, 2.2) == pytest.approx(
        [(0.0, 2 * math.pi), (2.2, 2 * math.pi)]
    )
    late = {**driver, "table": [[0.1, 0.5], [0.3, 1.0]]}
    assert ansys_map.driver_table(late, 2.2) == pytest.approx(
        [(0.0, math.pi), (0.1, math.pi), (0.3, 2 * math.pi), (2.2, 2 * math.pi)]
    )


# --- M-4b: 고정 · 구면 · 원통, 회전각 · 각가속도, 바디 하중 ---------------------------------


def test_고정은_모두_묶은_General_구면_원통은_Mechanical_종류_그대로_짓는다() -> None:
    """Mechanical 의 Fixed 는 MPC184 가 아니다(바닥: `d,…,all`, 파트끼리: 접촉 요소의 강체
    고리 — 실측) — 반력을 SMISC 로 읽으려고 여섯을 다 묶은 General 로 짓는다. 원통의 Z 는
    회전 · 미끄럼 축 그대로(KEYOPT(4) = 1, 실측)라 축을 바꾸지 않는다."""
    deck = _deck(FIXED)
    fixed = ansys_map.plan(deck).joints[0]
    assert (fixed.mechanical, fixed.released, fixed.order) == (
        "General",
        (),
        ansys_map.IDENTITY_ORDER,
    )
    assert (fixed.free_translations, fixed.rotations, fixed.held_dofs) == (
        (False, False, False),
        "FixAll",
        (1, 2, 3, 4, 5, 6),
    )
    # 조인트 좌표계는 덱 그대로 — x' = Y · y' = Z · z' = X.
    assert fixed.axes == ((0.0, 1.0, 0.0), (0.0, 0.0, 1.0), (1.0, 0.0, 0.0))
    sphere = ansys_map.plan(_deck(SPHERE)).joints[0]
    assert (sphere.mechanical, sphere.order, sphere.driven) == (
        "Spherical",
        ansys_map.IDENTITY_ORDER,
        False,
    )
    deck = _deck(CYLINDER, case=DROP)
    cylinder = ansys_map.plan(deck).joints[0]
    assert (cylinder.mechanical, cylinder.order, cylinder.driven) == (
        "Cylindrical",
        ansys_map.IDENTITY_ORDER,
        True,
    )
    assert cylinder.axes == tuple(tuple(row) for row in deck["joints"][0]["axes"])
    assert {name: ansys_map.KEYOPT[name] for name in ("Cylindrical", "Spherical")} == {
        "Cylindrical": 11,
        "Spherical": 15,
    }


def test_회전_구동은_종류마다_Joint_Load_와_dj_이름표가_있고_원통은_DOF_를_고른다() -> None:
    """회전각 → Rotation(`rotz`, rad — 처음 자세에서 잰 각), 각속도 → RotationalVelocity
    (`omgz`), 각가속도 → RotationalAcceleration(`dmgz`, rad/s²). 원통은 풀린 자유도가 둘이라
    DOF(RotationZ)를 골라야 Mechanical 이 `dj` 를 쓴다(실측)."""
    (angle,) = ansys_map.plan(_deck(ANGLE)).drivers
    assert (angle.condition, angle.unit, angle.label, angle.pick_dof) == (
        "Rotation",
        "rad",
        "rotz",
        False,
    )
    assert np.allclose(angle.table, [(0.0, 0.0), (1.0, math.pi / 2), (1.5, math.pi / 2)])
    (spin,) = ansys_map.plan(_deck(CYLINDER, case=DROP)).drivers
    assert (spin.condition, spin.unit, spin.label, spin.pick_dof, spin.joint) == (
        "RotationalAcceleration",
        "rad sec^-2",
        "dmgz",
        True,
        "원통",
    )
    assert np.allclose(spin.table, [(0.0, 4.0), (0.5, 4.0)])
    motor = ansys_map.plan(_deck(CRANK)).drivers[0]
    assert (motor.condition, motor.label, motor.pick_dof) == (
        "RotationalVelocity",
        "omgz",
        False,
    )


def test_바디_하중은_전역_성분_표로_힘은_N_토크는_N_mm_로_건다() -> None:
    """거는 점 = 좌표계 원점(mm), 방향은 처음 자세로 공간에 고정(덱의 전역 벡터 x 배율)."""
    deck = _deck(PUSH)
    (push,) = ansys_map.plan(deck).loads
    assert (push.kind, push.tag, push.labels) == ("force", "SEB_L1", ("fx", "fy", "fz"))
    assert push.origin_mm == pytest.approx((180.0, 0.0, 5.0))
    assert push.times == (0.0, 1.5)
    assert np.allclose(push.values, [(0.0, 2.0, 0.0), (0.0, 2.0, 0.0)])
    (twist,) = ansys_map.plan(_deck(TWIST)).loads
    assert (twist.kind, twist.labels) == ("torque", ("mx", "my", "mz"))
    # 2 N·mm(점 파일) = 0.002 N·m(덱) → 세션 단위 N·mm.
    assert np.allclose(twist.values, [(0.0, 0.0, 2.0), (0.0, 0.0, 2.0)])
    ramp = {**deck["body_loads"][0], "table": [[0.0, 0.0], [0.5, 1.0]]}
    rows = ansys_map.load_table(ramp, 1.5)
    assert [time_s for time_s, _ in rows] == [0.0, 0.5, 1.5]
    assert np.allclose([vector for _, vector in rows], [(0, 0, 0), (0, 2, 0), (0, 2, 0)])


def test_고리_속_고정은_덱_차례로_앞_조인트를_푼다() -> None:
    """중복 구속 규칙(`releases`)은 종류를 가리지 않는다 — 진자에 피벗과 같은 자리의 고정을
    더하면 중복 5 를 덱 차례로 피벗에서 다 푼다(General, 묶는 자유도 없음). 고정이 앞이면
    고정의 다섯을 풀어 Z 회전만 묶는다."""
    deck = _deck(PENDULUM)
    weld = {**deck["joints"][0], "name": "용접", "kind": "fixed"}
    deck["joints"].append(weld)
    assert mechanism_checks.freedom(deck)["redundant"] == 5
    assert ansys_map.releases(deck) == {"피벗": (0, 1, 2, 3, 4)}
    pivot, welded = ansys_map.plan(deck).joints
    assert (pivot.mechanical, pivot.held_dofs, pivot.rotations) == ("General", (), "FreeAll")
    assert pivot.free_translations == (True, True, True)
    assert (welded.mechanical, welded.held_dofs) == ("General", (1, 2, 3, 4, 5, 6))
    deck["joints"].reverse()
    assert ansys_map.releases(deck) == {"용접": (0, 1, 2, 3, 4)}
    welded, pivot = ansys_map.plan(deck).joints
    assert (welded.mechanical, welded.held_dofs, welded.rotations) == (
        "General",
        (6,),
        "FreeXFreeY",
    )
    assert pivot.mechanical == "Revolute"


# --- Mechanical 이 쓴 입력 파일 -------------------------------------------------------------

#: Mechanical 의 기본 재료(구조용 강)로 잰 질량은 점 파일(알루미늄)의 약 2.9 배다(실측).
STEEL = 2.9
#: 흉내 낸 입력 파일에서 바디 하중의 원격 점(파일럿) 절점 번호의 시작.
PILOT = 50


def _written(
    deck: dict[str, Any],
    drawn: ansys_map.Plan,
    *,
    keyopts: dict[str, int] | None = None,
    rdofs: dict[str, str] | None = None,
    shift_mm: float = 0.0,
    deltim: str | None = None,
    without: tuple[str, ...] = (),
    replace: dict[str, str] | None = None,
    masses: dict[str, int] | None = None,
) -> bytes:
    """Mechanical 2025 R2 가 쓰는 입력 파일을 줄여 흉내 낸다 — 줄의 꼴은 실측 그대로(CRLF,
    한글 조인트 이름은 cp949). 강체 덩이는 Mechanical 이 형상 x 구조용 강 밀도로 잰 값이다
    — 질량은 `STEEL` 배, 관성 반지름 · 주축은 같고 무게중심은 `shift_mm` 만큼 X 로 어긋난다.
    구동은 그 조인트의 요소 종류를 골라 `dj,all,<이름표>`, 바디 하중은 질량 절점에 이은 원격
    점(파일럿 절점 `PILOT` + 차례)의 `f` 다(M-4b 실측)."""
    count = len(drawn.bodies)
    lines = [
        "/batch",
        "! ANSYS input file written by Workbench version 2025 R2",
        "/wb,file,start              !  signify a WB generated input file",
        "/prep7",
        "/com,*********** Nodes for the whole assembly ***********",
        f"nblock,3,,{count}",
        "(1i9,3e20.9e3)",
    ]
    for body in drawn.bodies:
        x, y, z = body.center_mm
        lines.append(f"{body.index + 1:9d}" + "".join(f"{one:20.9E}" for one in (x, y, z)))
    lines.append("-1")
    if drawn.loads:
        lines += [
            "/com,*********** Nodes for all Remote Points ***********",
            f"nblock,3,,{len(drawn.loads)}",
            "(1i9,3e20.9e3)",
        ]
        for load in drawn.loads:
            spot = load.origin_mm if load.kind == "force" else (0.0, 0.0, 0.0)
            lines.append(f"{PILOT + load.index:9d}" + "".join(f"{one:20.9E}" for one in spot))
        lines.append("-1")
    lines.append("/wb,elem,start            !  set before creation of elements")
    for body in drawn.bodies:
        number = body.index + 1
        mass = body.mass_t * STEEL
        moments = ",".join(f"{one * STEEL:.15g}" for one in body.moments_t_mm2)
        x, y, z = body.center_mm
        angles = ",".join(f"{one:.15g}" for one in body.angles_deg)
        lines += [
            f"/com,*********** Elements for Body {number} '{body.tag}' ***********",
            "/com,*********** Send Body as a Rigid Body ***********",
            f"et,{number},21",
            f"keyo,{number},2,1          ! Moments of inertia in nodal coordinates",
            f"keyo,{number},3,0          ! 3D Mass With Rotary Intertia",
            f"r,{number},{mass:.11g},{mass:.11g},{mass:.11g},{moments}",
            f"local,11,0,{x + shift_mm:.9g},{y:.9g},{z:.9g},{angles}",
            f"nrot,{number}",
            "csys,0",
            f"mat,{number}",
            f"real,{number}",
            f"type,{number}",
            f"en,{number},{number}",
        ]
    lines.append("/wb,elem,end               !  done creating elements")
    lines.append("/wb,load,start             !  starting to send loads")
    nodes = {body.name: body.index + 1 for body in drawn.bodies}
    for load in drawn.loads:
        pilot = PILOT + load.index
        lines += [
            f'/com,*********** Create Remote Point "Internal Remote Point {load.index}" ****',
            f'! -------- Remote Point Used by "{load.tag}" --------',
            f"*set,_npilot,{pilot}",
            f"_npilot{70 + load.index}=_npilot",
            f"type,{count + 1}",
            f"en,{200 + load.index},{(masses or {}).get(load.tag, nodes[load.body])},{pilot}",
        ]
    for joint in drawn.joints:
        element = count + joint.index + 1
        keyopt = (keyopts or {}).get(joint.tag, ansys_map.KEYOPT[joint.mechanical])
        lines += [
            f'/com,*********** Create Joint "{joint.name}" ***********',
            f"/com,            Real Constant Set For Above Joint Is {element}",
            "! Joint Element Type Declaration and Definition using MPC184",
            f"*set,_jid,{element}",
            "et,_jid,184",
            f"keyo,_jid,1,{keyopt}           ! {joint.mechanical} Joint",
        ]
        if joint.mechanical in ansys_map.Z_AXIS_TYPES:
            lines.append("keyo,_jid,4,1           ! Z Axis is revolute axis")
        if joint.mechanical == "General":
            held = (rdofs or {}).get(joint.tag, ",".join(str(one) for one in joint.held_dofs))
            if held:
                lines.append(f"secjoint,rdof,{held}")
        lines += [
            "secjoint,,13,13",
            f"en,{element},,{100 + element}        ! body to ground joint",
            f"{joint.tag.upper()} = {element}",
        ]
    plan = deck["time"]
    count_out = int(plan["output_count"])
    end = float(plan["end"])
    step = deltim or f"{float(plan['step']):g}"
    gravity = (deck.get("gravity") or {}).get("vector")
    lines += [
        "/gst,on,on",
        "fini",
        "/wb,load,end               !  done creating loads",
        "/solu",
        "antype,4                   ! transient analysis",
        "nlgeom,on                  ! Turn on Large Deformation Effects",
        "trnopt,full,,,,,hht        ! HHT time integration method",
        "tintp, mosp\t\t\t! Choose transient integration settings"
        " for moderate speed application",
        "/com,******************* SOLVE FOR LS 1 OF 1 ****************",
    ]
    for load in drawn.loads:
        for label in load.labels:
            lines.append(f"f,{PILOT + load.index},{label},%_loadvari{load.index}{label}%")
    elements = {joint.name: count + joint.index + 1 for joint in drawn.joints}
    for driver in drawn.drivers:
        lines += [
            "/nopr",
            "/gopr",
            f"esel,s,type,,{elements[driver.joint]}",
            f"dj,all,{driver.label},%_loadvari{70 + driver.index}%",
            "esel,all",
        ]
    if gravity:
        lines.append("acel," + ",".join(f"{-one * 1000 + 0.0:.6g}" for one in gravity))
    lines += [
        "autots,off                 ! User turned off automatic time stepping",
        f"deltim,{step},{step},{step}",
        f"time,{end:g}" + ("." if end.is_integer() else ""),
        "timint,on                  ! Turn on time integration effects",
        "outres,erase",
        "outres,all,none",
        f"outres,nsol,-{count_out},",
        f"outres,rsol,-{count_out}",
        f"outres,v,-{count_out},",
        f"outres,a,-{count_out},",
        f"outres,misc,-{count_out},",
        "! ****** Begin Command Snippet ******",
        *ansys_map.solution_commands(deck).splitlines(),
        "! ****** End   Command Snippet ******",
        "solve",
        "/com,*************** FINISHED SOLVE FOR LS 1 *************",
        "fini",
        "/wb,file,end               ! done with WB generated input",
    ]
    kept = [one for one in lines if not any(one.startswith(gone) for gone in without)]
    text = "\r\n".join(kept) + "\r\n"
    for old, new in (replace or {}).items():
        text = text.replace(old, new)
    return text.encode("cp949")


def test_입력_파일에서_강체_덩이와_조인트_요소를_찾는다() -> None:
    deck = _deck(PENDULUM)
    drawn = ansys_map.plan(deck)
    found = ansys_map.read_input(_written(deck, drawn))
    block = found.rigid["SEB_B1"]
    assert (block.type_id, block.real_id, block.node, block.element) == (1, 1, 1, 1)
    assert block.real[0] == pytest.approx(drawn.bodies[0].mass_t * STEEL)
    assert block.local[:3] == pytest.approx(drawn.bodies[0].center_mm)
    assert block.local_head == "local,11,0"
    assert found.nodes[1].xyz == pytest.approx(drawn.bodies[0].center_mm)
    assert (found.nodes[1].int_width, found.nodes[1].float_width) == (9, 20)
    assert found.joints == {
        "seb_j1": ansys_map.JointBlock(element=2, keyopt=6, rdof=None, type_id=2, keyopt4=1)
    }
    assert found.lines[found.end_line].startswith("/wb,file,end")
    ansys_map.check_input(found, drawn, deck)


def test_고친_입력_파일은_점_파일의_질량_관성_무게중심과_POST26_을_싣는다() -> None:
    deck = _deck(PENDULUM)
    drawn = ansys_map.plan(deck)
    raw = _written(deck, drawn, shift_mm=0.5, deltim="1.e-003")
    found = ansys_map.read_input(raw)
    patched = ansys_map.patch(found, drawn, deck)
    again = ansys_map.read_input(patched)
    body = drawn.bodies[0]
    block = again.rigid["SEB_B1"]
    assert block.real == pytest.approx((body.mass_t,) * 3 + body.moments_t_mm2, rel=1e-14)
    assert block.local == pytest.approx(body.center_mm + body.angles_deg, rel=1e-14)
    assert again.nodes[1].xyz == pytest.approx(body.center_mm, rel=1e-12)
    ansys_map.check_input(again, drawn, deck)
    # 줄 끝 · 그 밖의 바이트(한글 조인트 이름)는 그대로다.
    text = patched.decode("latin-1")
    assert all(one.endswith("\r\n") for one in text.splitlines(keepends=True))
    assert "피벗".encode("cp949") in patched
    assert text.count("deltim,1.e-003,1.e-003,1.e-003") == 1  # 맞는 간격은 건드리지 않는다
    # 끝 표지 뒤의 POST26 — 조인트 요소 2 의 SMISC, 질량 절점 1 의 운동, CSV 넷.
    tail = text[text.index("/wb,file,end") :]
    tail.encode("ascii")
    assert "esol,2,2,,smisc,1,J1S1" in tail
    assert "nsol,7,1,ROT,Z,B1ROTZ" in tail
    assert "nsol,7,1,DMG,Z,B1DMGZ" in tail
    assert [line for line in tail.splitlines() if line.startswith("*cfopen")] == [
        "*cfopen,seb_j1,csv",
        "*cfopen,seb_b1u,csv",
        "*cfopen,seb_b1v,csv",
        "*cfopen,seb_b1a,csv",
    ]


def test_어긋난_시간_간격은_덱_값으로_고친다() -> None:
    deck = _deck(PENDULUM)
    drawn = ansys_map.plan(deck)
    found = ansys_map.read_input(_written(deck, drawn, deltim="9.99999e-004"))
    text = ansys_map.patch(found, drawn, deck).decode("latin-1")
    assert "deltim,0.001,0.001,0.001\r\n" in text
    assert "9.99999e-004" not in text


@pytest.mark.parametrize(
    ("change", "said"),
    [
        ({"without": ("SEB_J1 =",)}, "조인트 「피벗」(seb_j1)의 요소가 없습니다"),
        ({"keyopts": {"seb_j1": 10}}, "종류가 다릅니다(KEYOPT(1) 10, 지은 것 Revolute = 6)"),
        ({"replace": {"acel,0,9806.65,0": "acel,0,-9806.65,0"}}, "중력 가속도(acel)"),
        ({"without": ("outres,misc",)}, "결과 저장(outres,misc,-600)이 없습니다"),
        ({"without": ("autots,off",)}, "autots,off 없음"),
        ({"without": ("/wb,file,end",)}, "끝 표지(/wb,file,end)가 없습니다"),
        (
            {"replace": {"'SEB_B1'": "'Part 1'"}},
            "파트 「막대」(SEB_B1)의 강체 덩이가 없습니다",
        ),
        ({"replace": {"time,3.": "time,2."}}, "끝 시각(time) 줄이 덱과 다릅니다"),
    ],
)
def test_지은_기구와_다른_입력_파일은_풀기_전에_멈춘다(
    change: dict[str, Any], said: str
) -> None:
    deck = _deck(PENDULUM)
    drawn = ansys_map.plan(deck)
    found = ansys_map.read_input(_written(deck, drawn, **change))
    with pytest.raises(StageFailure) as caught:
        ansys_map.check_input(found, drawn, deck)
    assert caught.value.code == "internal"
    assert said in caught.value.message


def test_General_조인트는_묶은_자유도까지_견준다() -> None:
    deck = _deck(CRANK)
    drawn = ansys_map.plan(deck)
    found = ansys_map.read_input(_written(deck, drawn))
    assert {tag: one.keyopt for tag, one in found.joints.items()} == {
        "seb_j1": 6,
        "seb_j2": 16,
        "seb_j3": 6,
        "seb_j4": 10,
    }
    assert found.joints["seb_j2"].rdof == (1, 2)
    ansys_map.check_input(found, drawn, deck)
    wrong = ansys_map.read_input(_written(deck, drawn, rdofs={"seb_j2": "1,2,3"}))
    with pytest.raises(StageFailure) as caught:
        ansys_map.check_input(wrong, drawn, deck)
    assert "조인트 「크랭크 핀」 가 묶은 자유도가 다릅니다" in caught.value.message


def test_구동의_dj_와_하중의_원격_점을_입력_파일에서_찾는다() -> None:
    """구동은 그 조인트의 요소 종류(`*set,_jid,<번호>`)를 고른 `dj,all,<이름표>`, 하중은
    「Remote Point Used by "SEB_L1"」 덩이의 파일럿 절점 · 질량 절점과 그 절점의 `f` 다."""
    deck = _deck(CYLINDER, case=DROP)
    drawn = ansys_map.plan(deck)
    found = ansys_map.read_input(_written(deck, drawn))
    assert found.joints["seb_j1"].type_id == 2
    assert found.joints["seb_j1"].keyopt4 == 1
    assert found.drives == [(2, "dmgz")]
    ansys_map.check_input(found, drawn, deck)
    for folder in (PUSH, TWIST):
        deck = _deck(folder)
        drawn = ansys_map.plan(deck)
        found = ansys_map.read_input(_written(deck, drawn))
        assert found.remote == {
            "SEB_L1": ansys_map.RemoteBlock(pilot=PILOT, mass_node=1, rotated=False)
        }
        labels = drawn.loads[0].labels
        assert [one for one in found.nodal if one[0] == PILOT] == [
            (PILOT, label) for label in labels
        ]
        ansys_map.check_input(found, drawn, deck)


@pytest.mark.parametrize(
    ("folder", "case", "change", "said"),
    [
        # 원통에 DOF 를 고르지 않으면 Mechanical 이 `dj` 줄을 쓰지 않는다(실측).
        (
            CYLINDER,
            DROP,
            {"without": ("dj,all",)},
            "구동 「돌림」 이 조인트 「원통」 에 걸리지 않았습니다",
        ),
        (CYLINDER, DROP, {"replace": {"dj,all,dmgz": "dj,all,omgz"}}, "dj,all,dmgz 이"),
        (
            CYLINDER,
            DROP,
            {"without": ("keyo,_jid,4",)},
            "회전축이 Z 가 아닙니다(KEYOPT(4) None)",
        ),
        (ANGLE, None, {"replace": {"esel,s,type,,2": "esel,s,type,,7"}}, "요소 종류 2 에"),
        (
            PUSH,
            None,
            {"without": ("! -------- Remote Point Used by",)},
            "하중 「끝 힘」(SEB_L1)의 원격 점이 없습니다",
        ),
        (
            PUSH,
            None,
            {"masses": {"SEB_L1": 7}},
            "질량 절점에 이어지지 않았습니다(원격 점 50 → 7)",
        ),
        (
            PUSH,
            None,
            {"replace": {"en,200,1,50": "en,200,1,50\r\ncsys,12\r\nnrot,50"}},
            "성분이 전역이 아닙니다",
        ),
        (
            PUSH,
            None,
            {"replace": {"1.800000000E+02": "1.700000000E+02"}},
            "하중 「끝 힘」 의 거는 점이 다릅니다",
        ),
        (PUSH, None, {"without": ("f,50,fz",)}, "하중 「끝 힘」 의 성분 fz 이 없습니다"),
        (TWIST, None, {"without": ("f,50,mz",)}, "하중 「비틀기」 의 성분 mz 이 없습니다"),
    ],
)
def test_구동이나_하중이_지은_것과_다르게_적히면_풀기_전에_멈춘다(
    folder: str, case: str | None, change: dict[str, Any], said: str
) -> None:
    deck = _deck(folder, case=case)
    drawn = ansys_map.plan(deck)
    found = ansys_map.read_input(_written(deck, drawn, **change))
    with pytest.raises(StageFailure) as caught:
        ansys_map.check_input(found, drawn, deck)
    assert caught.value.code == "internal"
    assert said in caught.value.message
    assert "—" not in caught.value.message


def test_형상에서_잰_값이_1퍼센트_넘게_다르면_경고한다() -> None:
    deck = _deck(PENDULUM)
    drawn = ansys_map.plan(deck)
    # 밀도만 다르면(질량 2.9 배) 경고하지 않는다 — 관성 반지름 · 무게중심 · 부피가 같다.
    found = ansys_map.read_input(_written(deck, drawn))
    rows, warnings = ansys_map.mass_check(drawn, found, {"막대": (1000.0, 1000.0)})
    assert warnings == []
    assert rows[0]["volume_pct"] == 0.0
    assert rows[0]["gyration_pct"] == pytest.approx(0.0, abs=1e-9)
    assert rows[0]["center_pct"] == pytest.approx(0.0, abs=1e-6)
    # 무게중심이 2 mm, 부피가 3 % 어긋났다.
    found = ansys_map.read_input(_written(deck, drawn, shift_mm=2.0))
    rows, warnings = ansys_map.mass_check(drawn, found, {"막대": (1030.0, 1000.0)})
    assert rows[0]["center_gap_mm"] == pytest.approx(2.0)
    assert len(warnings) == 1
    assert warnings[0].startswith(
        "파트 「막대」: Mechanical 이 형상에서 잰 부피(3 %) · 무게중심("
    )
    assert warnings[0].endswith(
        "점 파일과 1 % 넘게 다릅니다. 질량 · 관성 · 무게중심은 점 파일 값으로 풀었습니다."
    )
    assert "—" not in warnings[0]


def test_대응_파일은_솔브가_읽는_번호와_차례를_싣는다(tmp_path: Path) -> None:
    deck = _deck(CRANK)
    drawn = ansys_map.plan(deck)
    found = ansys_map.read_input(_written(deck, drawn))
    record = ansys_map.map_record(
        drawn, found, freedom=mechanism_checks.freedom(deck), mass_rows=[], warnings=["경고"]
    )
    assert (record["dof"], record["redundant"], record["constraints"]) == (0, 3, 21)
    assert record["released"] == {"크랭크 핀": ["force.z", "moment.x", "moment.y"]}
    assert [one["element"] for one in record["joints"]] == [4, 5, 6, 7]
    assert record["joints"][3]["order"] == list(ansys_map.SLIDE_ORDER)
    assert [one["node"] for one in record["bodies"]] == [1, 2, 3]
    ansys_map.write_map(tmp_path, record)
    assert ansys_map.load_map(tmp_path) == record
    (tmp_path / ansys_map.MAP_NAME).write_text('{"format": "옛것"}', encoding="utf-8")
    with pytest.raises(StageFailure, match="판"):
        ansys_map.load_map(tmp_path)
    (tmp_path / ansys_map.MAP_NAME).unlink()
    with pytest.raises(StageFailure, match="모델링 단계가 남긴 것이 없습니다"):
        ansys_map.load_map(tmp_path)


# --- 풀이 로그 ------------------------------------------------------------------------------

#: MAPDL 2025 R2 의 `solve.out` 에서 줄인 것(실측 꼴 — Mechanical 의 `tintp,mosp` 를 명령
#: 조각이 덮어쓴 뒤의 값).
LOG = """\
 |  Ansys MAPDL 2025 R2.04      Build 25.2         UP20250519    WINDOWS x64   |

 USE SECOND ORDER TRANSIENT INTEGRATION PARAMETERS ALPHA= 0.3086      DELTA= 0.6111

 USE HHT COEFFICIENTS FOR STRUCTURAL TRANSIENT DYNAMICS
  (ALPHAF= 0.1111      ALPHAM=  0.000    )

   TRANSIENT INTEGRATION PARAMETERS
      GAMMA. . . . . . . . . . . . . . . . . . . .  0.0000
      ALPHA. . . . . . . . . . . . . . . . . . . . 0.30864
      DELTA. . . . . . . . . . . . . . . . . . . . 0.61111
      USING HHT TIME INTEGRATION
      ALPHAF . . . . . . . . . . . . . . . . . . . 0.11111
      ALPHAM . . . . . . . . . . . . . . . . . . .  0.0000
   TERMINATE ANALYSIS IF NOT CONVERGED . . . . . .YES (EXIT)

  *** MASS SUMMARY BY ELEMENT TYPE ***

  TYPE      MASS
     1  0.310054E-03

 *** LOAD STEP     1   SUBSTEP     1  COMPLETED.    CUM ITER =      2
 *** LOAD STEP     1   SUBSTEP     2  COMPLETED.    CUM ITER =      4
 *** LOAD STEP     1   SUBSTEP     2  COMPLETED.    CUM ITER =      4
"""


def test_풀이_로그로_HHT_α_걸음_질량을_되읽는다() -> None:
    wanted = ansys_map.integration()
    echo = ansys_map.check_integration(LOG, wanted)
    assert echo == {"ALPHA": 0.30864, "DELTA": 0.61111, "ALPHAF": 0.11111, "ALPHAM": 0.0}
    assert ansys_map.integration_echo(LOG) == {"hht": True, "GAMMA": 0.0, **echo}
    assert ansys_map.substeps(LOG) == 2
    assert ansys_map.mapdl_version(LOG) == "MAPDL 2025 R2.04"
    assert ansys_map.type_masses(LOG) == {1: 0.310054e-3}
    saved = {"bodies": [{"name": "막대", "type": 1, "mass_t": 0.31005416e-3}]}
    assert ansys_map.check_masses(LOG, saved) is True
    assert ansys_map.check_masses("", saved) is False  # 표가 없으면 못 봄
    with pytest.raises(StageFailure, match="점 파일 값이 아닙니다"):
        ansys_map.check_masses(LOG, {"bodies": [{"name": "막대", "type": 1, "mass_t": 9e-4}]})


def test_솔버_시간은_끝_머리의_경과_시간이다_라이선스_받는_시간이_아니다() -> None:
    """2025 R2 의 `solve.out` 끝(실측 — 다물체 진자). 구조 해석의 「솔버 시간」 도 같은
    셈이다."""
    tail = """\
Elapsed time spent obtaining a license            :        1.6 seconds
Elapsed time spent computing solution             :       79.4 seconds
Elapsed time spent post-processing model (/POST26):        0.0 seconds

 |        CP Time      (sec) =         48.531       Time  =  08:11:30          |
 |        Elapsed Time (sec) =         98.000       Date  =  12/18/2026        |
"""
    assert mapdl._elapsed(LOG + tail) == 98.0
    # 끝 머리가 없는 로그(멈춘 풀이)는 나눔 줄을 솔버 시간으로 적지 않는다.
    assert mapdl._elapsed(tail.split("\n\n")[0]) is None
    assert mapdl._elapsed(" *** ELAPSED TIME =   12.5") == 12.5


@pytest.mark.parametrize(
    ("log", "said"),
    [
        (LOG.replace("0.11111", "0.20000"), "ALPHAF 0.2(우리 값 0.11111)"),
        (LOG.replace("USING HHT", "USING NEWMARK"), "HHT 시간 적분이 아닙니다"),
        ("", "시간 적분 매개변수가 없습니다"),
    ],
)
def test_MAPDL_이_받은_HHT_α_가_다르면_멈춘다(log: str, said: str) -> None:
    with pytest.raises(StageFailure) as caught:
        ansys_map.check_integration(log, ansys_map.integration())
    assert caught.value.code == "solver_failed"
    assert said in caught.value.message


# --- POST26 CSV → 이력 ----------------------------------------------------------------------


def _csv(path: Path, time: np.ndarray, values: np.ndarray) -> None:
    rows = np.column_stack([time, values])
    path.write_text(
        "\n".join(",".join(f"{one:24.16E}" for one in row) for row in rows) + "\n",
        encoding="ascii",
    )


def _saved(deck: dict[str, Any]) -> tuple[ansys_map.Plan, dict[str, Any]]:
    drawn = ansys_map.plan(deck)
    found = ansys_map.read_input(_written(deck, drawn))
    record = ansys_map.map_record(
        drawn, found, freedom=mechanism_checks.freedom(deck), mass_rows=[], warnings=[]
    )
    return drawn, record


def test_진자의_CSV_는_전역_SI_우리_부호로_옮기고_0_s_는_처음_상태와_모름이다(
    tmp_path: Path,
) -> None:
    """피벗을 도는 강체 회전 θ(t) = 0.2 sin 2t 를 MAPDL 이 쓰는 꼴(절점 좌표계 = 주축, mm)로
    지어 되옮긴다. 반력은 -SMISC, 모멘트는 N·mm → N·m."""
    deck = _deck(PENDULUM)
    drawn, saved = _saved(deck)
    deck["histories"][0]["at"] = {"frame": "끝", "origin": [0.0, -0.2, 0.005]}
    every = np.asarray(deck_io.times(deck))
    t = every[1:]
    theta, spin, whirl = 0.2 * np.sin(2 * t), 0.4 * np.cos(2 * t), -0.8 * np.sin(2 * t)
    pivot = np.asarray(deck["joints"][0]["origin"])
    start = np.asarray(deck["bodies"][0]["center"])
    turns = np.stack([_turn("Z", math.degrees(one)) for one in theta])
    lever = turns @ (start - pivot)
    center = pivot + lever
    z = np.array([0.0, 0.0, 1.0])
    speed = np.cross(spin[:, None] * z, lever)
    push = np.cross(whirl[:, None] * z, lever) + np.cross(
        spin[:, None] * z, np.cross(spin[:, None] * z, lever)
    )
    nodal = np.asarray(drawn.bodies[0].rotation).reshape(3, 3)  # 절점 → 전역

    def local(values: np.ndarray) -> np.ndarray:
        out: np.ndarray = values @ nodal  # 전역 → 절점 좌표계(Rᵀ v 를 줄마다)
        return out

    _csv(
        tmp_path / "seb_b1u.csv",
        t,
        np.hstack([local((center - start) * 1000), local(theta[:, None] * z)]),
    )
    _csv(
        tmp_path / "seb_b1v.csv", t, np.hstack([local(speed * 1000), local(spin[:, None] * z)])
    )
    _csv(
        tmp_path / "seb_b1a.csv", t, np.hstack([local(push * 1000), local(whirl[:, None] * z)])
    )
    smisc = np.column_stack(
        [
            10 * np.sin(t),
            np.full_like(t, 20.0),
            np.full_like(t, 30.0),
            np.full_like(t, 4000.0),
            np.full_like(t, 5000.0),
            6000 * np.cos(t),
        ]
    )
    _csv(tmp_path / "seb_j1.csv", t, smisc)

    arrays = ansys_map.to_histories(deck, saved, tmp_path)
    assert np.array_equal(arrays["time"], every)
    assert np.allclose(arrays["body.0.position"][1:], center, atol=1e-12)
    assert np.allclose(arrays["body.0.rotation"][1:], turns.reshape(-1, 9), atol=1e-12)
    assert np.allclose(arrays["body.0.velocity"][1:], speed, atol=1e-12)
    assert np.allclose(arrays["body.0.angular_velocity"][1:], spin[:, None] * z, atol=1e-12)
    assert np.allclose(arrays["body.0.acceleration"][1:], push, atol=1e-12)
    # 0 s: 자리 · 회전은 처음, 속도는 0, 가속도 · 반력은 모름.
    assert np.array_equal(arrays["body.0.position"][0], start)
    assert np.array_equal(arrays["body.0.rotation"][0], np.eye(3).reshape(9))
    assert not np.any(arrays["body.0.velocity"][0])
    assert np.isnan(arrays["body.0.acceleration"][0]).all()
    assert np.isnan(arrays["joint.0.force"][0]).all()
    assert np.isnan(arrays["joint.0.moment"][0]).all()
    # 반력 = -SMISC(조인트가 action 에 거는 힘), 피벗은 제자리라 모멘트를 옮기지 않는다.
    assert np.allclose(arrays["joint.0.force"][1:], -smisc[:, :3], atol=1e-12)
    assert np.allclose(arrays["joint.0.moment"][1:], -smisc[:, 3:] / 1000, atol=1e-9)
    # 바디 운동 이력의 자리(좌표계 원점) — p = c + R r0, v = v_c + ω x r.
    arm = turns @ (np.array([0.0, -0.2, 0.005]) - start)
    assert np.allclose(arrays["point.0.position"][1:], center + arm, atol=1e-12)
    assert np.allclose(
        arrays["point.0.velocity"][1:], speed + np.cross(spin[:, None] * z, arm), atol=1e-12
    )

    # 추출: 모르는 값은 null — 표준 JSON 이다(NaN 을 쓰지 않는다).
    meta = {
        "solver": "ansys",
        "solver_version": "MAPDL 2025 R2.04",
        "spectral_radius": 0.8,
        **mechanism_checks.freedom(deck),
        "released": {},
        "warnings": ["파트 「막대」: 경고"],
    }
    result = mechanism_extract.build_result(deck, arrays, meta)
    json.dumps(result, allow_nan=False)
    reaction = next(one for one in result["histories"] if one["type"] == "joint_reaction")
    assert [reaction["force"][axis][0] for axis in "xyz"] == [None, None, None]
    assert reaction["force"]["y"][1] == pytest.approx(-20.0)
    motion = result["histories"][0]
    assert [motion["acceleration"][axis][0] for axis in "xyz"] == [None, None, None]
    assert result["checks"]["released"] == []
    # 풀이가 남긴 경고가 덱의 경고 뒤에 붙는다(지어낸 운동이라 일률 경고가 뒤따를 수 있다).
    assert result["warnings"][0] == "파트 「막대」: 경고"
    assert result["solver"] == "ansys"


def test_크랭크의_CSV_는_미끄럼의_축을_되돌리고_모멘트는_action_쪽_점_그대로다(
    tmp_path: Path,
) -> None:
    """피스톤만 미끄럼 축(전역 X)으로 s(t) 움직인다. MPC184 는 action 쪽 점에서 모멘트를 잰다
    — 계약의 점(CompCore ADR 0014 의 12, Q1)이라 옮기지 않는다. M-5 는 그때 Exudyn 의 점(base
    쪽)에 맞춰 (0, 0, s) x 힘을 더했다. 구동이 걸린 크랭크 축의 Z 모멘트는 구동 토크다."""
    deck = _deck(CRANK)
    _, saved = _saved(deck)
    t = np.asarray(deck_io.times(deck))[1:]
    slide = 0.005 * np.sin(3 * t)
    zero = np.zeros((t.size, 6))
    for number, body in enumerate(saved["bodies"]):
        values = zero.copy()
        if body["name"] == "피스톤":
            nodal = np.asarray(body["rotation"]).reshape(3, 3)
            values[:, 0:3] = (slide[:, None] * np.array([1000.0, 0.0, 0.0])) @ nodal
        for suffix in "uva":
            _csv(tmp_path / f"seb_b{number + 1}{suffix}.csv", t, values)
    smisc = np.column_stack([np.full_like(t, float(k)) for k in (1, 2, 3, 4000, 5000, 6000)])
    for joint in saved["joints"]:
        _csv(tmp_path / f"{joint['csv']}.csv", t, smisc)

    arrays = ansys_map.to_histories(deck, saved, tmp_path)
    # 미끄럼(덱 차례 3): Mechanical 좌표계 (z, x, y) → 우리 (x, y, z) = -(S2, S3, S1).
    force = arrays["joint.3.force"][1:]
    assert np.allclose(force, np.tile([-2.0, -3.0, -1.0], (t.size, 1)))
    raw = np.array([-5.0, -6.0, -4.0])
    assert np.allclose(arrays["joint.3.moment"][1:], np.tile(raw, (t.size, 1)), atol=1e-12)
    # 구동이 걸린 크랭크 축: 구동 토크 = -S6, 반력의 Z 모멘트는 0.
    assert np.allclose(arrays["driver.0.effort"][1:], -6.0)
    assert np.isnan(arrays["driver.0.effort"][0])
    assert not np.any(arrays["joint.0.moment"][1:, 2])
    # 푼 크랭크 핀(General): 차례 그대로.
    assert np.allclose(arrays["joint.1.force"][1:], [-1.0, -2.0, -3.0])
    assert np.allclose(arrays["body.2.position"][1:, 0], 0.16 + slide)


def _still_csvs(folder: Path, saved: dict[str, Any], t: np.ndarray, smisc: np.ndarray) -> None:
    """바디는 제자리, 조인트마다 같은 SMISC."""
    for number in range(len(saved["bodies"])):
        for suffix in "uva":
            _csv(folder / f"seb_b{number + 1}{suffix}.csv", t, np.zeros((t.size, 6)))
    for joint in saved["joints"]:
        _csv(folder / f"{joint['csv']}.csv", t, smisc)


def test_원통의_각가속도_구동_토크는_Z_모멘트이고_반력은_차례_그대로다(tmp_path: Path) -> None:
    """원통은 Mechanical 좌표계가 우리 축 그대로(KEYOPT(4) = 1 — Z 가 회전 · 미끄럼 축)라
    차례를 바꾸지 않는다. 구동이 정한 Z 모멘트는 구동 토크로 옮기고 반력에서는 0 이다."""
    deck = _deck(CYLINDER, case=DROP)
    _, saved = _saved(deck)
    t = np.asarray(deck_io.times(deck))[1:]
    smisc = np.column_stack([np.full_like(t, float(k)) for k in (1, 2, 3, 4000, 5000, 6000)])
    _still_csvs(tmp_path, saved, t, smisc)
    arrays = ansys_map.to_histories(deck, saved, tmp_path)
    assert np.allclose(arrays["joint.0.force"][1:], [-1.0, -2.0, -3.0])
    assert np.allclose(arrays["joint.0.moment"][1:], [-4.0, -5.0, 0.0])
    assert np.allclose(arrays["driver.0.effort"][1:], -6.0)
    assert np.isnan(arrays["driver.0.effort"][0])


def test_바디_하중은_건_벡터_그대로_이력에_싣는다(tmp_path: Path) -> None:
    """일률 점검이 읽는 `load.<i>.vector` — 전역에 고정한 벡터 x 배율, 0 s 도 안다(우리가 건
    값이다)."""
    deck = _deck(PUSH)
    deck["body_loads"][0]["table"] = [[0.0, 0.0], [0.5, 1.0]]
    _, saved = _saved(deck)
    every = np.asarray(deck_io.times(deck))
    _still_csvs(tmp_path, saved, every[1:], np.zeros((every.size - 1, 6)))
    arrays = ansys_map.to_histories(deck, saved, tmp_path)
    hand = np.outer(np.minimum(every / 0.5, 1.0), [0.0, 2.0, 0.0])
    assert np.allclose(arrays["load.0.vector"], hand, atol=1e-15)
    # 추출 · 일률 점검이 그대로 읽는다(제자리 이력이라 일률은 0 이다).
    meta = {"solver": "ansys", **mechanism_checks.freedom(deck), "released": {}}
    result = mechanism_extract.build_result(deck, arrays, meta)
    json.dumps(result, allow_nan=False)


def test_움직이지_않는_기구는_셈_찌꺼기_속도로_일률을_재지_않는다(tmp_path: Path) -> None:
    """고정 외팔을 Mechanical 로 풀면 속도가 1e-31 m/s 언저리의 셈 찌꺼기라 일률 균형이
    「100 % 어긋남」 으로 나왔다(M-4b 실측). 바디가 모두 처음 자리 · 자세(구속 잔차 문턱
    안)에 있으면 재지 않는다(`checks._still`) — 문턱을 넘게 움직이면 잰다."""
    deck = _deck(FIXED)
    _, saved = _saved(deck)
    every = np.asarray(deck_io.times(deck))
    _still_csvs(tmp_path, saved, every[1:], np.zeros((every.size - 1, 6)))
    arrays = ansys_map.to_histories(deck, saved, tmp_path)
    arrays["body.0.velocity"][1:] = 1e-31 * np.sin(np.arange(1, every.size))[:, None]
    assert mechanism_checks.power_balance(deck, arrays) is None
    arrays["body.0.position"][every.size // 2 :, 0] += 2 * mechanism_checks.RESIDUAL_POSITION_M
    assert mechanism_checks.power_balance(deck, arrays) is not None


def test_CSV_의_시각이나_열이_어긋나면_멈춘다(tmp_path: Path) -> None:
    deck = _deck(ROTOR)
    _, saved = _saved(deck)
    t = np.asarray(deck_io.times(deck))[1:]
    for suffix in "uva":
        _csv(tmp_path / f"seb_b1{suffix}.csv", t, np.zeros((t.size, 6)))
    _csv(tmp_path / "seb_j1.csv", t[:-1], np.zeros((t.size - 1, 6)))
    with pytest.raises(StageFailure, match="출력 시각과 맞지 않습니다"):
        ansys_map.to_histories(deck, saved, tmp_path)
    _csv(tmp_path / "seb_j1.csv", t, np.zeros((t.size, 5)))
    with pytest.raises(StageFailure, match="열이 6개입니다"):
        ansys_map.to_histories(deck, saved, tmp_path)


def test_회전_벡터는_2π_를_넘어도_회전_행렬이다() -> None:
    angles = np.array([0.0, 1.0, 2 * math.pi + 0.5, 17.5])
    turns = ansys_map.rodrigues(angles[:, None] * np.array([0.0, 0.0, 1.0]))
    for angle, turn in zip(angles, turns, strict=True):
        assert np.allclose(turn, _turn("Z", math.degrees(angle)), atol=1e-12)
