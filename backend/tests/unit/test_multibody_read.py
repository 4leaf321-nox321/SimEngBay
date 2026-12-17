"""다물체 동역학 조건 읽기(`app/core/multibody/read.py`, ADR 0017 의 M-1).

픽스처 셋은 CompCore v0.37.0 이 내보낸 그대로다(`tests/fixtures/doe/README-조건픽스처.md`
의 「동역학_*」). 풀지는 않는다(M-2) — README 의 손셈을 **읽은 기구의 값으로** 다시 셈해
견준다. 단위(t · mm → kg · m)나 곱관성의 부호를 읽기에서 틀리면 여기서 드러난다.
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


def _view(payload: dict[str, Any]) -> dict[str, Any]:
    """사슬 하나의 보기 — 작업을 만드는 길 · 미리 보기가 읽는 것."""
    found, broken = cases.chains(payload)
    assert not broken
    assert len(found) == 1
    viewed = cases.view(payload, found[0])
    assert viewed is not None
    return viewed


def _read(folder: str, point: int = 1) -> multibody.Mechanism:
    return multibody.read(_view(_raw(folder, point)))


def _changed(
    change: Callable[[dict[str, Any]], None], folder: str = "동역학_진자"
) -> multibody.Mechanism:
    """픽스처를 고쳐 읽는다 — `change` 는 날것(판 2)의 점 파일을 고친다."""
    payload = copy.deepcopy(_raw(folder))
    change(payload)
    return multibody.read(_view(payload))


def _case(payload: dict[str, Any]) -> dict[str, Any]:
    one: dict[str, Any] = payload["conditions"]["cases"][0]
    return one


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
        (_joint(type="spherical"), "구면은(는) 아직 받지 않습니다"),
        (_joint(type="fixed"), multibody.LATER),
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
            _in_case("initial", [{"name": "처음 속도", "type": "velocity"}]),
            "처음 속도은(는) 아직 받지 않습니다",
        ),
        (
            _in_case("body_loads", [{"name": "밀기", "type": "force", "on": "막대"}]),
            "바디 외력은(는) 아직 받지 않습니다",
        ),
        (
            _in_case("drivers", [{"name": "모터", "joint": "피벗", "kind": "angle"}]),
            "회전각은(는) 아직 받지 않습니다",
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


def test_힘_요소는_아직_받지_않는다() -> None:
    def spring(payload: dict[str, Any]) -> None:
        payload["conditions"]["force_elements"] = [
            {"name": "받침", "type": "spring_damper", "base": "ground", "action": "막대"}
        ]

    made = _changed(spring)
    assert any("스프링-댐퍼 「받침」" in one for one in _whys(made))
    assert any(multibody.LATER in one for one in _whys(made))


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
