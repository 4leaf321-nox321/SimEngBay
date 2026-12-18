"""다물체 동역학 조건 읽기(`app/core/multibody/read.py`, ADR 0017 의 M-1 · M-4a).

픽스처는 CompCore 가 내보낸 그대로다(`tests/fixtures/doe/README-조건픽스처.md` 의
「동역학_*」 — 처음 셋은 v0.37.0, 나머지 칸 열은 CompCore bbe5ee2 · 25a96b4 · 4b5392a
(push 전)). 풀지는 않는다(풀이는 `tests/multibody`) — README 의 손셈을 **읽은 기구의
값으로** 다시 셈해 견준다. 단위(t · mm → kg · m)나 곱관성의 부호를 읽기에서 틀리면 여기서
드러난다. 막음 · 알림의 경계(같은 쪽 구동 둘, 자리 구동의 처음 값, 같은 파트의 처음 속도
두 줄 …)는 픽스처를 손으로 고쳐 본다.
"""

from __future__ import annotations

import copy
import json
import math
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from app.core import cases
from app.core import conditions as condition_model
from app.core.multibody import read as multibody

DOE = Path(__file__).resolve().parents[1] / "fixtures" / "doe"
G = 9.80665


def _raw(folder: str, point: int = 1) -> dict[str, Any]:
    loaded: dict[str, Any] = json.loads(
        (DOE / folder / "points" / f"p{point:04d}.json").read_text(encoding="utf-8")
    )
    return loaded


def _view(payload: dict[str, Any], case: str | None = None) -> dict[str, Any]:
    """사슬 하나의 보기 — 작업을 만드는 길 · 미리 보기가 읽는 것. 케이스가 여럿인 점은
    이름으로 고른다."""
    found, broken = cases.chains(payload)
    assert not broken
    assert len(found) == 1 or case is not None
    for chain in found:
        viewed = cases.view(payload, chain)
        assert viewed is not None
        if case is None or viewed["conditions"]["case"]["name"] == case:
            return viewed
    raise AssertionError(f"케이스 「{case}」 가 없다")


def _read(folder: str, point: int = 1, case: str | None = None) -> multibody.Mechanism:
    return multibody.read(_view(_raw(folder, point), case))


def _changed(
    change: Callable[[dict[str, Any]], None],
    folder: str = "동역학_진자",
    case: str | None = None,
) -> multibody.Mechanism:
    """픽스처를 고쳐 읽는다 — `change` 는 날것(판 2)의 점 파일을 고친다."""
    payload = copy.deepcopy(_raw(folder))
    change(payload)
    return multibody.read(_view(payload, case))


def _case(payload: dict[str, Any], name: str | None = None) -> dict[str, Any]:
    rows: list[dict[str, Any]] = payload["conditions"]["cases"]
    return next(one for one in rows if name is None or one["name"] == name)


def _whys(made: multibody.Mechanism) -> list[str]:
    return [f"{one.what} {one.why}" for one in made.refused]


# --- 픽스처 셋: 막음 · 넘김 · 주의 없이 읽힌다 --------------------------------------------


@pytest.mark.parametrize(
    ("folder", "point"),
    [
        ("동역학_진자", 1),
        ("동역학_진자", 2),
        ("동역학_슬라이더크랭크", 1),
        ("동역학_슬라이더크랭크", 2),
        ("동역학_비대칭회전체", 1),
    ],
)
def test_픽스처는_막음_없이_읽힌다(folder: str, point: int) -> None:
    made = _read(folder, point)
    assert made.refused == []
    assert made.skipped == []
    assert made.warnings == []
    assert made.settings is not None


def test_진자의_기구() -> None:
    made = _read("동역학_진자")
    assert made.case == "흔들기"
    assert made.settings == multibody.Settings(3.0, 600, 0.001)
    assert [one.name for one in made.bodies] == ["막대"]
    assert made.joints == [multibody.Joint("피벗", "revolute", "ground", "막대", "피벗")]
    assert made.drivers == []
    assert made.gravity is not None
    assert made.gravity.direction == (0.0, -1.0, 0.0)
    assert made.gravity.acceleration_m_s2 == G
    assert made.histories == [
        multibody.History("body_motion", "막대"),
        multibody.History("joint_reaction", "피벗"),
    ]


@pytest.mark.parametrize(("point", "period"), [(1, 0.716168), (2, 0.61632)])
def test_진자의_주기를_읽은_값으로_셈하면_README_손셈이다(point: int, period: float) -> None:
    """① T = 2π √(I_O / (m g d)), I_O = I_G,zz + m d² — d 는 피벗 원점에서 무게중심까지 XY
    거리."""
    made = _read("동역학_진자", point)
    body = made.bodies[0]
    pivot = made.frame("피벗")
    assert pivot is not None
    assert pivot.z_axis == (0.0, 0.0, 1.0)
    d = math.hypot(body.center_m[0] - pivot.origin_m[0], body.center_m[1] - pivot.origin_m[1])
    i_o = body.inertia_kg_m2[2] + body.mass_kg * d * d
    got = 2 * math.pi * math.sqrt(i_o / (body.mass_kg * G * d))
    assert got == pytest.approx(period, rel=2e-5)
    if point == 1:
        # t · mm → kg · m: 3.10054e-4 t = 0.310054 kg, 3.60050 t·mm² = 3.60050e-3 kg·m².
        assert body.mass_kg == pytest.approx(0.310054, rel=1e-5)
        assert d == pytest.approx(91.1454e-3, rel=1e-5)
        assert i_o == pytest.approx(3.60050e-3, rel=1e-5)


@pytest.mark.parametrize(
    ("point", "radius", "places"),
    [(1, 40.0, (160.0, 113.1371, 80.0)), (2, 30.0, (150.0, 116.1895, 90.0))],
)
def test_크랭크의_피스톤_자리를_좌표계로_셈하면_README_손셈이다(
    point: int, radius: float, places: tuple[float, float, float]
) -> None:
    """② X = r cos θ + √(l² - r² sin² θ) — r · l 을 읽은 좌표계 원점에서 잰다."""
    made = _read("동역학_슬라이더크랭크", point)
    a, b, c = (made.frame(name) for name in ("축A", "핀B", "핀C"))
    assert a is not None and b is not None and c is not None
    r = math.hypot(b.origin_m[0] - a.origin_m[0], b.origin_m[1] - a.origin_m[1]) * 1e3
    length = math.hypot(c.origin_m[0] - b.origin_m[0], c.origin_m[1] - b.origin_m[1]) * 1e3
    assert r == pytest.approx(radius)
    assert length == pytest.approx(120.0)
    for theta, want in zip((0.0, math.pi / 2, math.pi), places, strict=True):
        got = r * math.cos(theta) + math.sqrt(length**2 - (r * math.sin(theta)) ** 2)
        assert got == pytest.approx(want, rel=1e-6)
    assert [(one.name, one.kind) for one in made.joints] == [
        ("크랭크 축", "revolute"),
        ("크랭크 핀", "revolute"),
        ("피스톤 핀", "revolute"),
        ("미끄럼", "translational"),
    ]
    slide = made.frame("미끄럼축")
    assert slide is not None and slide.z_axis == (1.0, 0.0, 0.0)
    assert made.gravity is None


def test_크랭크의_구동은_rpm_을_rad_s_로_읽고_시간_배율을_잇는다() -> None:
    """θ(t) = ω₀ t² / 0.4(t ≤ 0.2 s), ω₀ (t - 0.1)(그 뒤) — 구동 값 x 배율을 적분한 것."""
    (motor,) = _read("동역학_슬라이더크랭크").drivers
    assert (motor.joint, motor.kind, motor.value, motor.unit) == (
        "크랭크 축",
        "angular_velocity",
        60.0,
        "rpm",
    )
    omega = 2 * math.pi
    assert motor.value_si == pytest.approx(omega)
    assert motor.table == ((0.0, 0.0), (0.2, 1.0))
    assert motor.factor(0.1) == pytest.approx(0.5)
    assert motor.factor(5.0) == 1.0
    steps = 2000
    dt = 1.0 / steps
    theta = sum(
        motor.value_si * (motor.factor(k * dt) + motor.factor((k + 1) * dt)) / 2 * dt
        for k in range(steps)
    )
    assert theta == pytest.approx(omega * (1.0 - 0.1), rel=1e-6)


def test_비대칭_회전체의_곱관성은_부호를_바꾸지_않고_SI_로_읽는다() -> None:
    """③ Ixz = -0.035325 t·mm² 그대로. 조인트 원점 기준 T_O,xz = T_G,xz - m x̄ z̄ =
    -0.1118625 t·mm² — 정속 10 rad/s 의 조인트 모멘트 T_O,xz ω² = -11.186 N·mm."""
    made = _read("동역학_비대칭회전체")
    (body,) = made.bodies
    axis = made.frame("회전축")
    assert axis is not None
    assert body.inertia_kg_m2[5] == pytest.approx(-3.5325e-5, rel=1e-6)
    x = body.center_m[0] - axis.origin_m[0]
    z = body.center_m[2] - axis.origin_m[2]
    t_o_xz = body.inertia_kg_m2[5] - body.mass_kg * x * z
    assert t_o_xz == pytest.approx(-1.118625e-4, rel=1e-6)
    (motor,) = made.drivers
    assert motor.value_si == 10.0
    assert motor.table == ((0.0, 0.0), (0.5, 1.0))
    # 정속에서 조인트가 회전체에 거는 모멘트의 Y 성분(N·mm)과 구심력(N).
    assert t_o_xz * motor.value_si**2 * 1e3 == pytest.approx(-11.18625, rel=1e-6)
    assert body.mass_kg * motor.value_si**2 * x == pytest.approx(0.11775, rel=1e-6)
    assert made.histories == [multibody.History("joint_reaction", "회전")]


# --- 나머지 칸 열(M-4a): 조인트 셋 · 구동 넷 · 힘 요소 둘 · 바디 외력 · 처음 속도 ----------

#: 공식 픽스처의 사슬 — (폴더, 케이스). 케이스가 하나인 폴더는 이름을 비운다.
REMAINING = [
    ("동역학_고정외팔", None),
    ("동역학_구면진자", None),
    ("동역학_원통구동둘", "구동 둘"),
    ("동역학_원통구동둘", "돌리며 떨어뜨리기"),
    ("동역학_회전각진자", None),
    ("동역학_연직피스톤", "가속도"),
    ("동역학_연직피스톤", "속도"),
    ("동역학_연직피스톤", "변위"),
    ("동역학_스프링예하중", None),
    ("동역학_부싱", None),
    ("동역학_바디외력", None),
    ("동역학_외부토크", None),
    ("동역학_처음속도진자", None),
]


@pytest.mark.parametrize(("folder", "case"), REMAINING)
def test_나머지_칸_픽스처는_막음_없이_읽힌다(folder: str, case: str | None) -> None:
    """자리 구동(회전각 · 변위)은 배율이 꺾이는 곳마다 충격이 난다고 알린다 — 막지 않는다."""
    made = _read(folder, case=case)
    assert made.refused == []
    assert made.skipped == []
    position = any(one.kind in multibody.POSITION_DRIVERS for one in made.drivers)
    assert [one.why for one in made.warnings] == (
        [multibody.POSITION_KINKS] if position else []
    )
    # 두 솔버 다 받는다(M-4c — Mechanical 대조도 계약 전부, `beyond`).
    assert multibody.beyond(made, "exudyn") == []
    assert multibody.beyond(made, "ansys") == []


def test_원통에는_쪽마다_구동_하나씩_둘까지_건다() -> None:
    made = _read("동역학_원통구동둘", case="구동 둘")
    assert [(one.name, one.kind, one.joint) for one in made.drivers] == [
        ("돌림", "angular_velocity", "원통"),
        ("올림", "velocity", "원통"),
    ]
    assert made.drivers[1].value_si == pytest.approx(0.2)  # 200 mm/s
    assert made.drivers[1].turning is False

    def third(payload: dict[str, Any]) -> None:
        _case(payload, "구동 둘")["drivers"].append(
            {"name": "더 돌림", "joint": "원통", "kind": "angle", "value": 0, "unit": "deg"}
        )

    made = _changed(third, "동역학_원통구동둘", "구동 둘")
    assert _whys(made) == [
        "구동 「더 돌림」 조인트 「원통」 의 회전은 이미 구동 「돌림」 가 정합니다."
        " 한 방향에는 구동을 하나만 겁니다."
    ]


def test_미끄럼_구동의_값은_내보내기_계의_단위를_SI_로_읽는다() -> None:
    expected = {"가속도": (2.0, "mm/s^2"), "속도": (0.5, "mm/s"), "변위": (0.1, "mm")}
    for case, (si, unit) in expected.items():
        (driver,) = _read("동역학_연직피스톤", case=case).drivers
        assert (driver.joint, driver.unit) == ("미끄럼", unit)
        assert driver.value_si == pytest.approx(si)
    (angle,) = _read("동역학_회전각진자").drivers
    assert angle.value_si == pytest.approx(math.pi / 2)
    assert angle.table == ((0.0, 0.0), (1.0, 1.0))


def test_속도_구동이_0_이_아닌_값에서_시작하면_막지_않고_알린다() -> None:
    """CompCore 의 답(Q3 덧붙임) — 속도 · 각속도 구동의 f(0) ≠ 0 은 막지 않는다. 구동은
    정지에서 출발하므로 첫 걸음에 큰 힘 · 토크가 난다 — 그 알림이 결과의 경고에도 실린다(덱
    경고)."""

    def sudden(payload: dict[str, Any]) -> None:
        _case(payload, "속도")["drivers"][0]["time_table"] = []

    made = _changed(sudden, "동역학_연직피스톤", "속도")
    assert made.refused == []
    assert [(one.what, one.why) for one in made.warnings] == [
        (
            "구동 「구동」",
            "0 이 아닌 속도에서 시작합니다. 구동은 정지에서 출발하므로 첫 순간에 큰 힘이"
            " 생깁니다(시간 곡선을 0 에서 올리기를 권합니다).",
        )
    ]


def test_스프링은_자유_길이를_비우면_처음_거리이고_값은_SI_다() -> None:
    made = _read("동역학_스프링예하중")
    (spring,) = made.force_elements
    assert (spring.kind, spring.base, spring.action) == ("spring_damper", "ground", "블록")
    assert (spring.base_at, spring.action_at) == ("바닥끝", "블록끝")
    # 0.4 N/mm · 0.005 N·s/mm · 2 N → SI. 자유 길이는 비었다(덱이 처음 거리로 채운다).
    assert spring.stiffness == pytest.approx((400.0,))
    assert spring.damping == pytest.approx((5.0,))
    assert spring.preload_n == 2.0
    assert spring.free_length_m is None
    assert spring.written == "강성 0.4 N/mm · 감쇠 0.005 N.s/mm · 예하중 2 N"
    start, end = made.frame("바닥끝"), made.frame("블록끝")
    assert start is not None and end is not None
    assert math.dist(start.origin_m, end.origin_m) == pytest.approx(0.04)


def test_부싱은_좌표계의_축마다_강성_감쇠를_SI_로_읽는다() -> None:
    (bushing,) = _read("동역학_부싱").force_elements
    assert (bushing.kind, bushing.base, bushing.action, bushing.frame) == (
        "bushing",
        "팔",
        "추",
        "부싱",
    )
    assert bushing.stiffness == pytest.approx((4000.0, 1000.0, 4000.0))
    assert bushing.damping == pytest.approx((22.0, 11.0, 22.0))
    assert bushing.rotational_stiffness == pytest.approx((2.0, 2.0, 2.0))
    assert bushing.rotational_damping == pytest.approx((0.004, 0.004, 0.004))


def test_조인트_없이_힘_요소로만_붙은_기구도_받는다() -> None:
    """스프링 하나로 바닥에 붙은 블록 — 조인트가 없어도 풀 것이 있다(`NO_JOINTS` 아님)."""

    def no_rail(payload: dict[str, Any]) -> None:
        payload["conditions"]["joints"] = []

    made = _changed(no_rail, "동역학_스프링예하중")
    assert made.refused == [] and made.joints == []
    assert [one.name for one in made.force_elements] == ["누름 스프링"]
    assert made.warnings == []  # 스프링이 바닥과 잇는다


@pytest.mark.parametrize(
    ("change", "said"),
    [
        (lambda row: row.update(stiffness=None), "\u2018강성\u2019이(가) 없습니다"),
        (lambda row: row.update(damping=-1), "\u2018감쇠\u2019은(는) 0 이상의 값 하나입니다"),
        (lambda row: row.update(free_length=0), "\u2018자유 길이\u2019는 비우거나"),
        (lambda row: row.update(action_at="바닥끝"), "두 끝이 처음에 같은 자리라"),
        (
            lambda row: row.update(action_at=""),
            "스프링의 움직이는 쪽 끝은 좌표계의 원점입니다",
        ),
        (lambda row: row.update(type="gear"), "모르는 종류입니다('gear')"),
        (lambda row: row.update(rotational_stiffness=3), "\u2018rotational_stiffness\u2019"),
    ],
)
def test_스프링의_틀린_줄은_까닭과_함께_막는다(
    change: Callable[[dict[str, Any]], None], said: str
) -> None:
    def apply(payload: dict[str, Any]) -> None:
        change(payload["conditions"]["force_elements"][0])

    made = _changed(apply, "동역학_스프링예하중")
    assert any(said in one for one in _whys(made)), _whys(made)
    assert made.force_elements == []


def test_부싱의_예하중은_0_이면_넘기고_아니면_막는다() -> None:
    def preload(value: float) -> Callable[[dict[str, Any]], None]:
        def apply(payload: dict[str, Any]) -> None:
            payload["conditions"]["force_elements"][0]["preload"] = value

        return apply

    assert _changed(preload(0.0), "동역학_부싱").refused == []
    made = _changed(preload(5.0), "동역학_부싱")
    assert any("\u2018preload\u2019" in one for one in _whys(made)), _whys(made)


def test_바디_외력의_방향은_그_좌표계의_처음_축_성분을_전역에_고정한_것이다() -> None:
    (force,) = _read("동역학_바디외력").body_loads
    assert (force.kind, force.body, force.frame, force.unit) == ("force", "막대", "끝", "N")
    assert force.vector_si == pytest.approx((0.0, 2.0, 0.0))
    # 토크 좌표계는 x' = Z — 방향 (1, 0, 0) 은 전역 Z 둘레, 2 N·mm = 0.002 N·m.
    made = _read("동역학_외부토크")
    (torque,) = made.body_loads
    assert (torque.kind, torque.unit, torque.magnitude) == ("torque", "N*mm", 2.0)
    frame = made.frame("토크축")
    assert frame is not None and frame.x_axis == pytest.approx((0.0, 0.0, 1.0))
    assert torque.vector_si == pytest.approx((0.0, 0.0, 0.002))

    def longer(payload: dict[str, Any]) -> None:
        # 방향은 정규화한다 — 크기는 `magnitude` 하나다.
        _case(payload)["body_loads"][0]["direction"] = [0, 10, 0]

    (scaled,) = _changed(longer, "동역학_바디외력").body_loads
    assert scaled.vector_si == pytest.approx((0.0, 2.0, 0.0))


def test_처음_속도는_그룹의_파트_모두에_같은_병진_속도다() -> None:
    made = _read("동역학_처음속도진자")
    assert made.initial == [
        multibody.InitialVelocity(
            on="전체",
            bodies=("막대",),
            vector=(500.0, 0.0, 0.0),
            unit="mm/s",
            vector_m_s=(0.5, 0.0, 0.0),
        )
    ]
    assert made.velocity_of("막대") == pytest.approx((0.5, 0.0, 0.0))


def test_같은_파트가_처음_속도_두_줄에_들면_막는다() -> None:
    """CompCore 의 답(Q4) — 같은 바디가 처음 속도 두 줄에 들면 받는 쪽이 읽을 때 막는다."""

    def twice(payload: dict[str, Any]) -> None:
        payload.setdefault("regions", {})["막대만"] = [{"name": "막대", "volume": 1.0}]
        _case(payload)["initial"].append(
            {"type": "velocity", "on": "막대만", "vector": [0, 0, 100], "unit": "mm/s"}
        )

    made = _changed(twice, "동역학_처음속도진자")
    assert _whys(made) == [
        "처음 속도 「막대만」 파트 「막대」 의 처음 속도가 이미 「전체」 에 있습니다."
        " 한 파트에는 처음 속도를 한 줄만 적습니다."
    ]
    # 앞 줄은 남는다 — 막힌 줄만 빠진다.
    assert [one.on for one in made.initial] == ["전체"]


def test_Mechanical_대조는_계약_전부를_받는다() -> None:
    """M-4c — Mechanical 대조도 미끄럼 구동 · 스프링-댐퍼 · 부싱 · 처음 속도까지 받는다(사용자
    결정 U2 의 단계 넓히기가 끝났다). 받는 표 두 벌이 같다."""
    assert multibody.ANSYS_GROUPS == multibody.GROUPS
    assert multibody.ANSYS_INITIAL == multibody.INITIAL
    for folder, case in [
        ("동역학_진자", None),
        ("동역학_슬라이더크랭크", None),
        ("동역학_비대칭회전체", None),
        *REMAINING,
    ]:
        assert multibody.beyond(_read(folder, case=case), "ansys") == [], (folder, case)


def test_솔버가_받지_않는_종류는_까닭과_함께_막는다(monkeypatch: pytest.MonkeyPatch) -> None:
    """솔버의 받는 표가 좁으면(`SOLVERS`) `beyond` 가 그 줄을 까닭과 함께 막는다 — 까닭은
    무엇을 고르면 되는지 말한다. M-4b 까지의 Mechanical 대조(조인트 다섯, 회전 구동 셋, 바디
    외력 · 외부 토크 — 미끄럼 구동 · 힘 요소 · 처음 속도 없음)로 좁혀 본다."""
    narrow = {
        **multibody.ANSYS_GROUPS,
        "drivers": multibody.ROTATION_DRIVERS,
        "force_elements": (),
    }
    monkeypatch.setitem(multibody.SOLVERS, "ansys", (narrow, ()))
    tail = (
        "은(는) Mechanical 대조가 아직 받지 않습니다. 솔버 \u2018exudyn\u2019 으로 푸십시오."
    )
    expected = {
        ("동역학_원통구동둘", "구동 둘"): [("driver", "구동 「올림」", "속도 구동")],
        ("동역학_연직피스톤", "변위"): [("driver", "구동 「구동」", "변위 구동")],
        ("동역학_스프링예하중", None): [
            ("force_element", "스프링-댐퍼 「누름 스프링」", "스프링-댐퍼")
        ],
        ("동역학_부싱", None): [("force_element", "부싱 「고무」", "부싱")],
        ("동역학_처음속도진자", None): [("initial", "처음 속도 「전체」", "처음 속도")],
    }
    for (folder, case), flags in expected.items():
        found = multibody.beyond(_read(folder, case=case), "ansys")
        assert [(one.kind, one.what, one.why) for one in found] == [
            (kind, what, f"{label}{tail}") for kind, what, label in flags
        ], folder
    for folder, case in (
        ("동역학_진자", None),
        ("동역학_슬라이더크랭크", None),
        ("동역학_비대칭회전체", None),
        ("동역학_고정외팔", None),
        ("동역학_구면진자", None),
        ("동역학_원통구동둘", "돌리며 떨어뜨리기"),
        ("동역학_회전각진자", None),
        ("동역학_바디외력", None),
        ("동역학_외부토크", None),
    ):
        assert multibody.beyond(_read(folder, case=case), "ansys") == [], folder


def test_Mechanical_대조는_움직이는_파트가_바닥인_조인트와_부싱을_막는다() -> None:
    """Mechanical 은 바닥을 Reference 쪽에만 둔다 — 두 끝을 바꿔 짓는 것(반력의 부호 · 틀)은
    아직 실측하지 않아 작업을 만들기 전에 까닭과 함께 막는다(`GROUND_BASE_ONLY`). Exudyn 은
    그대로 받는다. 스프링-댐퍼는 두 끝이 대칭이라 막지 않는다(짓기가 바꾼다)."""
    tail = (
        "은(는) Mechanical 대조가 아직 받지 않습니다. 바닥을 기준 파트로 적거나 솔버"
        " \u2018exudyn\u2019 으로 푸십시오."
    )
    swapped = _changed(_joint(base="막대", action="ground"))
    assert _whys(swapped) == []
    assert [(one.kind, one.what, one.why) for one in multibody.beyond(swapped, "ansys")] == [
        ("joint", "조인트 「피벗」", f"움직이는 파트가 바닥(ground)인 회전 조인트{tail}")
    ]
    assert multibody.beyond(swapped, "exudyn") == []

    def bushing_to_ground(payload: dict[str, Any]) -> None:
        payload["conditions"]["force_elements"][0].update(base="추", action="ground")

    rubber = _changed(bushing_to_ground, "동역학_부싱")
    assert _whys(rubber) == []
    assert [(one.kind, one.what, one.why) for one in multibody.beyond(rubber, "ansys")] == [
        ("force_element", "부싱 「고무」", f"움직이는 파트가 바닥(ground)인 부싱{tail}")
    ]
    assert multibody.beyond(rubber, "exudyn") == []

    def spring_to_ground(payload: dict[str, Any]) -> None:
        row = payload["conditions"]["force_elements"][0]
        row.update(
            base=row["action"],
            action=row["base"],
            base_at=row["action_at"],
            action_at=row["base_at"],
        )

    spring = _changed(spring_to_ground, "동역학_스프링예하중")
    assert _whys(spring) == []
    assert [one.action for one in spring.force_elements] == ["ground"]
    assert multibody.beyond(spring, "ansys") == []


# --- 받지 않는 것은 까닭과 함께 막는다 ---------------------------------------------------


def _joint(**change: Any) -> Callable[[dict[str, Any]], None]:
    def apply(payload: dict[str, Any]) -> None:
        payload["conditions"]["joints"][0].update(change)

    return apply


def _in_case(key: str, rows: list[dict[str, Any]]) -> Callable[[dict[str, Any]], None]:
    def apply(payload: dict[str, Any]) -> None:
        _case(payload)[key] = rows

    return apply


def _drop_mass_units(payload: dict[str, Any]) -> None:
    del payload["mass_units"]


def _deformable(payload: dict[str, Any]) -> None:
    payload["conditions"]["body_settings"][0]["behavior"] = "deformable"


def _no_mass(payload: dict[str, Any]) -> None:
    del payload["bodies"][0]["inertia"]


def _two_gravities(payload: dict[str, Any]) -> None:
    loads = _case(payload)["loads"]
    loads.append({**loads[0], "name": "중력 2"})


def _odd_analysis(payload: dict[str, Any]) -> None:
    _case(payload)["analysis"]["modes"] = 6


def _no_end(payload: dict[str, Any]) -> None:
    _case(payload)["analysis"]["end_time"] = 0


def _force_load(payload: dict[str, Any]) -> None:
    _case(payload)["loads"].append({"name": "누름", "type": "force", "magnitude": 10})


@pytest.mark.parametrize(
    ("change", "said"),
    [
        (_joint(type="hinge"), "모르는 종류입니다('hinge')"),
        (_joint(limit=5), "읽지 않는 칸이 있습니다(\u2018limit\u2019)"),
        (_joint(cs="없는 좌표계"), "없는 좌표계"),
        (_joint(cs="global"), "조인트 「피벗」"),
        (_joint(action="ground"), "기준 파트와 움직이는 파트가 같습니다"),
        (_joint(action="없는 파트"), "파트 「없는 파트」 가 점 파일에 없습니다"),
        (_drop_mass_units, "\u2018mass_units\u2019가 없습니다"),
        (_deformable, multibody.FLEXIBLE_LATER),
        (_no_mass, multibody.NO_MASS),
        (_two_gravities, "중력이 두 번 있습니다"),
        (_force_load, "받는 하중은 표준 중력 하나입니다"),
        (_odd_analysis, "읽지 않는 칸이 있습니다(\u2018modes\u2019)"),
        (_no_end, "\u2018종료 시간\u2019이 없거나 0 이하입니다"),
        (
            _in_case("constraints", [{"name": "고정", "type": "fixed_support", "on": "바닥"}]),
            "면 구속을 사용하지 않습니다",
        ),
        (
            _in_case("initial", [{"type": "velocity", "on": "전체"}]),
            "속도(X, Y, Z)가 없습니다",
        ),
        (
            _in_case("initial", [{"type": "environment_temperature", "value": 22}]),
            "받는 초기조건은 처음 속도 하나입니다",
        ),
        (
            _in_case(
                "initial", [{"type": "velocity", "on": "없는 그룹", "vector": [1, 0, 0]}]
            ),
            "바디 선택 그룹 「없는 그룹」 이 점 파일에 없습니다",
        ),
        (
            _in_case(
                "body_loads",
                [
                    {
                        "name": "밀기",
                        "type": "force",
                        "body": "막대",
                        "cs": "피벗",
                        "magnitude": 1,
                        "direction": [0, 0, 0],
                    }
                ],
            ),
            "방향이 없거나 0 입니다",
        ),
        (
            _in_case(
                "body_loads",
                [
                    {
                        "name": "밀기",
                        "type": "force",
                        "body": "ground",
                        "cs": "피벗",
                        "magnitude": 1,
                        "direction": [1, 0, 0],
                    }
                ],
            ),
            "바닥(ground)이 아니라 파트를 적어야 합니다",
        ),
        (
            _in_case(
                "drivers",
                [
                    {
                        "name": "모터",
                        "joint": "피벗",
                        "kind": "angle",
                        "value": 10,
                        "unit": "deg",
                    }
                ],
            ),
            multibody.POSITION_START,
        ),
        (
            _in_case(
                "drivers", [{"name": "모터", "joint": "피벗", "kind": "velocity", "value": 1}]
            ),
            "회전 조인트 「피벗」 는 속도 구동을 받지 않습니다",
        ),
        (
            _in_case(
                "drivers",
                [{"name": "모터", "joint": "피벗", "kind": "angular_velocity", "unit": "rps"}],
            ),
            "모르는 각속도 단위입니다('rps'",
        ),
        (
            _in_case(
                "drivers",
                [
                    {
                        "name": "모터",
                        "joint": "피벗",
                        "kind": "angular_velocity",
                        "value": 1,
                        "time_table": [[0.1, 0], [0.2, 1]],
                    }
                ],
            ),
            "구동 「모터」",
        ),
        (
            _in_case("histories", [{"type": "joint_reaction", "joint": "없는 조인트"}]),
            "조인트 「없는 조인트」 가 없습니다",
        ),
        (_in_case("histories", [{"type": "flex_stress", "body": "막대"}]), "모르는 종류"),
    ],
)
def test_받지_않는_것은_까닭과_함께_막는다(
    change: Callable[[dict[str, Any]], None], said: str
) -> None:
    made = _changed(change)
    assert any(said in one for one in _whys(made)), _whys(made)


def test_해석에서_뺀_파트는_넘기고_그_파트를_가리킨_조인트는_막는다() -> None:
    def off(payload: dict[str, Any]) -> None:
        payload["conditions"]["body_settings"][0]["suppressed"] = True

    made = _changed(off)
    assert made.bodies == []
    assert [one.what for one in made.skipped] == ["파트 「막대」"]
    assert any("해석에서 제외한 파트" in one for one in _whys(made))


def test_판_1_다물체와_고르지_않은_판_2_는_읽지_않는다() -> None:
    raw = _raw("동역학_진자")
    unpicked = multibody.read(raw)
    assert [one.why for one in unpicked.refused] == [condition_model.CASES_UNPICKED]
    # 판 1 꼴 — 케이스 이름(`case`)이 없는 보기.
    flat = _view(raw)
    flat.pop("case", None)
    flat.get("conditions", {}).pop("case", None)
    assert [one.why for one in multibody.read(flat).refused] == [multibody.V1_MULTIBODY]


def test_구조_해석의_점은_다물체로_읽지_않는다() -> None:
    made = multibody.read(_raw("조건_두바디_두재료"))
    assert len(made.refused) == 1
    assert "다물체 동역학으로 읽지 않습니다" in made.refused[0].why


# --- 막지 않고 알린다 ----------------------------------------------------------------------


def test_바닥과_안_이어진_파트와_출발_충격을_알린다() -> None:
    def loose(payload: dict[str, Any]) -> None:
        # 바닥에 닿는 조인트(크랭크 축 · 미끄럼)만 뺀다 — 셋은 서로 이어졌지만 떠 있다.
        # 조인트가 아예 없는 기구는 막는다(`NO_JOINTS`).
        payload["conditions"]["joints"] = [
            one
            for one in payload["conditions"]["joints"]
            if one["name"] in ("크랭크 핀", "피스톤 핀")
        ]
        _case(payload)["drivers"] = []
        _case(payload)["histories"] = []

    made = _changed(loose, "동역학_슬라이더크랭크")
    assert made.refused == []
    assert [one.what for one in made.warnings] == [
        "파트 「크랭크」",
        "파트 「링크」",
        "파트 「피스톤」",
    ]

    def sudden(payload: dict[str, Any]) -> None:
        _case(payload)["drivers"][0]["time_table"] = []

    made = _changed(sudden, "동역학_슬라이더크랭크")
    assert made.refused == []
    assert [one.what for one in made.warnings] == ["구동 「모터」"]
    assert "0 이 아닌 각속도에서 시작합니다" in made.warnings[0].why


# --- 케이스의 자리(CompCore ADR 0014 의 3) --------------------------------------------------


def test_다물체_케이스는_다른_종류와_섞이지_않고_사슬에_들지_않는다() -> None:
    mixed = copy.deepcopy(_raw("동역학_진자"))
    modal = copy.deepcopy(_case(mixed))
    modal.update(name="모드", analysis={"type": "modal", "modes": 6}, histories=[])
    mixed["conditions"]["cases"].append(modal)
    found, _ = cases.chains(mixed)
    assert all(cases.MULTIBODY_MIXED in cases.problem(one, mixed) for one in found)

    chained = copy.deepcopy(_raw("동역학_진자"))
    lead = copy.deepcopy(_case(chained))
    lead.update(name="누르기", analysis={"type": "static"}, histories=[])
    _case(chained)["depends_on"] = "누르기"
    chained["conditions"]["cases"].insert(0, lead)
    found, _ = cases.chains(chained)
    end = next(one for one in found if one.name == "흔들기")
    assert cases.MULTIBODY_CHAINED in cases.problem(end)


def test_다물체_보기에만_구동_이력이_올라온다() -> None:
    viewed = _view(_raw("동역학_진자"))
    block = viewed["conditions"]
    assert set(cases.MULTIBODY_KEYS) <= set(block)
    assert block["histories"][1]["joint"] == "피벗"


def test_구조_해석으로_읽으면_다물체를_막는다() -> None:
    """미리 보기가 모달로 펴던 길(2026-12-18 이전) — 넘김이 아니라 막음이다."""
    flat = _view(_raw("동역학_진자"))
    flat.pop("case", None)
    flat.get("conditions", {}).pop("case", None)
    given = condition_model.read(flat, recipe="modal")
    assert any("다물체 동역학으로 적은 조건입니다" in one.why for one in given.refused)
    assert not any("로 돕니다" in one.why for one in given.skipped)


def test_구조_해석의_점에_조인트가_차_있으면_막는다() -> None:
    payload = copy.deepcopy(_raw("조건_두바디_두재료"))
    payload["conditions"]["joints"] = [{"name": "피벗", "type": "revolute"}]
    given = condition_model.read(payload, recipe="modal")
    assert any(
        one.what == "「joints」 1개" and one.why == condition_model.MULTIBODY_ONLY_WHY
        for one in given.refused
    )


# --- 구조 해석의 길은 다물체를 까닭으로 멈춘다(다물체는 제 길 — Exudyn · Mechanical 대조) --


def test_구조_해석의_모델링은_다물체_스펙을_까닭으로_멈춘다(tmp_path: Path) -> None:
    """서비스가 만들기 전에 막고(CalculiX, SIMULATIONS-47) 실행이 다물체의 길로 먼저
    가르지만(`run._multibody` — Mechanical 대조는 `ansys_adapter`), 손으로 구조 해석의 단계를
    불러도 까닭을 말한다 — 속성 오류(`spec.mesh`)로 죽지 않는다."""
    from app.core.calculix import build as calculix_build
    from app.core.mechanical import build as mechanical_build
    from app.core.spec import MultibodySpec, parse_spec
    from app.core.stages import StageFailure

    spec = parse_spec({"recipe": "multibody", "case": "흔들기"})
    assert isinstance(spec, MultibodySpec)
    assert spec.solver == "exudyn"
    (tmp_path / "input.step").write_text("ISO-10303-21;", encoding="utf-8")
    calls: list[tuple[Callable[[], object], str]] = [
        (lambda: calculix_build(spec, tmp_path), multibody.NOT_CALCULIX),
        (lambda: mechanical_build(spec, tmp_path), multibody.NOT_STRUCTURAL),
    ]
    for call, said in calls:
        with pytest.raises(StageFailure) as caught:
            call()
        assert caught.value.code == "internal"
        assert caught.value.message == said


def test_파트나_조인트가_하나도_없으면_막는다() -> None:
    """빈 기구는 풀 것이 없다 — 적힌 줄이 다 막혔으면 그 줄이 까닭이고, 아예 없으면 이
    줄이다."""
    payload = _view(_raw("동역학_진자"))
    payload["conditions"]["joints"] = []
    payload["conditions"]["histories"] = []
    found = multibody.read(payload)
    assert [(one.kind, one.why) for one in found.refused] == [("joint", multibody.NO_JOINTS)]

    payload["bodies"] = []
    payload["conditions"]["body_settings"] = []
    found = multibody.read(payload)
    assert [(one.kind, one.why) for one in found.refused] == [
        ("body", multibody.NO_BODIES),
        ("joint", multibody.NO_JOINTS),
    ]
