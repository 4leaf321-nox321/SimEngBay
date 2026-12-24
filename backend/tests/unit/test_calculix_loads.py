"""CalculiX 덱의 하중 · 구속 — **시험 규격이 쓰는 것들**(CompCore 시험 규격 20개, 2026-10-07).

CalculiX 를 기본 솔버로 쓰려면(2026-10-08) 시편 시험 · 제품 시험이 쓰는 조건을 다 걸 수 있어야
한다: 변위로만 당기는 시험, 가속도 · 중력, 면에 거는 모멘트, 변형체 면의 원격 변위(회전
포함), 강체 파트 여럿에 걸친 그룹. 끝까지 푸는 것은 `tests/opensolver` 가 본다 — 여기서는 덱의
글을 본다.
"""

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any

import pytest

from app.core import conditions as condition_model
from app.core.calculix import deck
from app.core.calculix.build import _split
from app.core.harmonic import HarmonicPlan
from app.core.materials import Material

#: 사면체 둘이 면 2-3-4 를 나눠 쓴다. 바닥 면 1-2-3, 끝 면 2-3-5 · 3-4-5 …
NODES = {
    1: (0.0, 0.0, 0.0),
    2: (10.0, 0.0, 0.0),
    3: (0.0, 10.0, 0.0),
    4: (0.0, 0.0, 10.0),
    5: (10.0, 10.0, 10.0),
}
SOLIDS = {1: [(1, [1, 2, 3, 4])], 2: [(2, [2, 3, 4, 5])]}


def _material(*bodies: str) -> Material:
    return Material(
        name="SS400",
        bodies=bodies,
        youngs_modulus_pa=200e9,
        poisson_ratio=0.3,
        density_kg_m3=7850,
        source="spec",
    )


def _static(
    given: condition_model.Conditions,
    *,
    held: dict[str, set[int]] | None = None,
    loads: dict[str, set[int]] | None = None,
    rigid: list[deck.RigidBody] | None = None,
    **more: Any,
) -> deck.Plan:
    return deck.write_static(
        **{
            "nodes": NODES,
            "solids": SOLIDS,
            "body_of": {"부품": 1, "지그": 2},
            "materials": [_material("부품", "지그")],
            "held_nodes": held or {"바닥": {1, 2, 3}},
            "load_nodes": loads or {},
            "load_faces": {},
            "load_areas": {},
            "given": given,
            "second_order": False,
            "rigid": rigid or [],
            **more,
        }
    )


FIXED = condition_model.Constraint(name="바닥 고정", kind="fixed_support", region="바닥")


def test_변위로만_당기는_정적_해석은_하중이_없어도_푼다() -> None:
    """시편 시험은 그립을 변위로 당긴다 — 「하중이 하나도 없다」 로 막으면 안 된다."""
    pull = condition_model.Constraint(
        name="그립 당김", kind="displacement", region="끝", components=(1.0, None, None)
    )
    plan = _static(
        condition_model.Conditions(constraints=[FIXED, pull]),
        held={"바닥": {1, 2, 3}, "끝": {5}},
    )
    assert plan.refused == []
    # 0 만 적힌 변위(고정)는 당기는 것이 아니다 — 하중도 없으면 막는다.
    still = condition_model.Constraint(
        name="그립", kind="displacement", region="끝", components=(0.0, 0.0, 0.0)
    )
    plan = _static(
        condition_model.Conditions(constraints=[FIXED, still]),
        held={"바닥": {1, 2, 3}, "끝": {5}},
    )
    assert any("하중도 강제 변위도 없습니다" in one.why for one in plan.refused)


def test_가속도는_관성으로_받고_중력은_그_방향으로_당긴다() -> None:
    """+Z 가속도 4g(「손잡이」 의 무게 4배)는 몸을 -Z 로 누른다 — GRAV 방향을 뒤집는다."""
    lift = condition_model.Load(
        name="무게 4배",
        kind="acceleration",
        magnitude=39226.6,
        unit="mm/s^2",
        direction=(0.0, 0.0, 1.0),
    )
    plan = _static(condition_model.Conditions(constraints=[FIXED], loads=[lift]))
    assert plan.refused == []
    assert "E1, GRAV, 39226.6, -0, -0, -1" in plan.text
    assert "E2, GRAV, 39226.6, -0, -0, -1" in plan.text
    # SI 로 적힌 가속도(m/s^2)는 mm/s^2 로, 중력은 표준 중력으로 그 방향을 당긴다.
    si = condition_model.Load(
        name="가속", kind="acceleration", magnitude=9.80665, unit="m/s^2", direction=(1, 0, 0)
    )
    earth = condition_model.Load(name="중력", kind="standard_earth_gravity")
    plan = _static(condition_model.Conditions(constraints=[FIXED], loads=[si, earth]))
    assert "E1, GRAV, 9806.65, -1, 0, 0" in plan.text
    assert "E1, GRAV, 9806.65, 0, 0, -1" in plan.text


def test_모멘트는_면_절점에_합력_없이_나눈다() -> None:
    """절점마다 F = Ω x r — 힘의 합은 0, 절점 중심에 대한 모멘트의 합은 준 값이다."""
    face = {2, 3, 5}
    twist = condition_model.Load(
        name="모멘트",
        kind="moment",
        region="끝",
        magnitude=0.1,
        unit="N*m",
        direction=(0.0, 0.0, 2.0),
    )
    plan = _static(
        condition_model.Conditions(constraints=[FIXED], loads=[twist]), loads={"끝": face}
    )
    assert plan.refused == []
    forces: dict[int, list[float]] = {node: [0.0, 0.0, 0.0] for node in face}
    rows = plan.text.split("*CLOAD\n", 1)[1].split("*NODE")[0].strip().splitlines()
    for row in rows:
        number, axis, value = row.split(", ")
        forces[int(number)][int(axis) - 1] += float(value)
    center = [sum(NODES[node][axis] for node in face) / 3 for axis in range(3)]
    total = [sum(force[axis] for force in forces.values()) for axis in range(3)]
    moment = [0.0, 0.0, 0.0]
    for node, force in forces.items():
        r = [NODES[node][axis] - center[axis] for axis in range(3)]
        moment[0] += r[1] * force[2] - r[2] * force[1]
        moment[1] += r[2] * force[0] - r[0] * force[2]
        moment[2] += r[0] * force[1] - r[1] * force[0]
    assert total == pytest.approx([0, 0, 0], abs=1e-9)
    # 0.1 N·m = 100 N·mm, 회전축 +Z(크기는 방향 벡터의 길이와 무관).
    assert moment == pytest.approx([0, 0, 100.0], abs=1e-6)


def test_변형체_면의_원격_변위는_면을_원격점에_묶고_회전을_라디안으로_준다() -> None:
    """비틀림 시험 — 끝면을 X 축으로 6도 돌린다. 면적 중심(지문)이 없으면 원격점은 그 면
    절점의 중심이다."""
    twist = condition_model.Constraint(
        name="끝 비틀기",
        kind="remote_displacement",
        region="끝",
        components=(None, 0.0, 0.0),
        rotations=(6.0, 0.0, 0.0),
        behavior="rigid",
    )
    plan = _static(
        condition_model.Conditions(constraints=[FIXED, twist]),
        held={"바닥": {1, 2, 3}, "끝": {4, 5}},
    )
    assert plan.refused == []
    # 기준점 · 회전 절점은 메시 절점 다음 번호이고 결과에서 뺀다.
    assert "*RIGID BODY, NSET=REMOTE1, REF NODE=6, ROT NODE=7" in plan.text
    assert "6, 5.000000, 5.000000, 10.000000" in plan.text
    assert f"7, 1, 1, {math.radians(6.0):.8g}" in plan.text
    assert "6, 2, 2, 0" in plan.text and "6, 1, 1" not in plan.text
    assert "*NODE FILE, NSET=NALL" in plan.text
    assert plan.reaction_sets["끝"] == "REMOTE1"
    # 강제로 돌리므로 하중이 없어도 답이 있다.
    assert not any("하중도 강제 변위도" in one.why for one in plan.refused)


def test_변형체로_적힌_원격_변위는_강체로_묶었다고_말한다() -> None:
    push = condition_model.Constraint(
        name="누름",
        kind="remote_displacement",
        region="끝",
        components=(0.0, 0.0, -0.2),
        behavior="deformable",
    )
    plan = _static(
        condition_model.Conditions(constraints=[FIXED, push]),
        held={"바닥": {1, 2, 3}, "끝": {4, 5}},
    )
    assert plan.refused == []
    assert any("강체로" in one.why for one in plan.skipped)


def test_강체_파트_여럿에_걸친_그룹은_파트마다_기준점을_묶는다() -> None:
    """굽힘 시험의 「로딩 노즈」 는 노즈 둘의 면이다 — 한 파트에 다 들지 않아도 강체 면이다."""
    nodes = {**NODES, 6: (20.0, 0.0, 0.0), 7: (20.0, 10.0, 0.0), 8: (20.0, 0.0, 10.0)}
    solids = {**SOLIDS, 3: [(3, [6, 7, 8, 5])]}
    rigid = deck.rigid_bodies(nodes, solids, {"노즈1": 2, "노즈2": 3}, {})
    press = condition_model.Constraint(
        name="노즈 가압",
        kind="remote_displacement",
        region="노즈",
        components=(0.0, 0.0, -5.0),
        rotations=(0.0, 0.0, 0.0),
        behavior="rigid",
    )
    plan = deck.write_static(
        nodes=nodes,
        solids=solids,
        body_of={"부품": 1, "노즈1": 2, "노즈2": 3},
        materials=[_material("부품", "노즈1", "노즈2")],
        held_nodes={"바닥": {1}, "노즈": {4, 5, 8}},
        load_nodes={},
        load_faces={},
        load_areas={},
        given=condition_model.Conditions(constraints=[FIXED, press]),
        second_order=False,
        rigid=rigid,
    )
    assert plan.refused == []
    refs = {one.part: one.ref for one in rigid}
    assert f"{refs['노즈1']}, 3, 3, -5" in plan.text
    assert f"{refs['노즈2']}, 3, 3, -5" in plan.text
    # 반력은 두 강체 절점 전부의 합으로 읽는다.
    assert plan.reaction_sets["노즈"] == "HOLD1A"


def test_원격점은_CAD_가_잰_면적_중심에_선다() -> None:
    """절점 평균은 메시가 고르지 않은 만큼 비켜난다 — 비틀림 시험에서 축이 0.05 mm 비켜나
    옆 반력이 408 N 나왔다(순수 비틀림이라 0 언저리여야 한다 — 면적 중심에 두면 4 N). 지문의
    면적 중심이 있으면 그 자리다."""
    twist = condition_model.Constraint(
        name="끝 비틀기",
        kind="remote_displacement",
        region="끝",
        components=(None, 0.0, 0.0),
        rotations=(6.0, 0.0, 0.0),
        behavior="rigid",
    )
    plan = deck.write_static(
        nodes=NODES,
        solids=SOLIDS,
        body_of={"부품": 1, "지그": 2},
        materials=[_material("부품", "지그")],
        held_nodes={"바닥": {1, 2, 3}, "끝": {4, 5}},
        load_nodes={},
        load_faces={},
        load_areas={},
        given=condition_model.Conditions(constraints=[FIXED, twist]),
        second_order=False,
        centers={"끝": (4.0, 6.0, 9.0)},
    )
    assert plan.refused == []
    assert "6, 4.000000, 6.000000, 9.000000" in plan.text


def test_영역의_면적_중심은_면적으로_무게를_준다() -> None:
    from app.core.calculix.build import _region_centers

    topology = {
        "regions": {
            "두 면": [
                {"centroid": [0, 0, 0], "area": 1.0},
                {"centroid": [4, 0, 0], "area": 3.0},
            ],
            # 면적이 없는 지문이 섞이면 절점 평균으로 미룬다.
            "모름": [{"centroid": [1, 1, 1]}],
        }
    }
    assert _region_centers(topology) == {"두 면": (3.0, 0.0, 0.0)}


def test_강제_변위는_선언된_단위계의_길이로_온다() -> None:
    """SI 폴더의 0.001 은 1 mm 다 — 덱은 mm 라 옮겨 적는다(Ansys 는 `[m]` 을 붙여 준다).
    원격 변위의 회전(도)은 단위계와 상관없다."""
    pull = condition_model.Constraint(
        name="그립 당김", kind="displacement", region="끝", components=(0.001, None, 0.0)
    )
    plan = deck.write_static(
        nodes=NODES,
        solids=SOLIDS,
        body_of={"부품": 1, "지그": 2},
        materials=[_material("부품", "지그")],
        held_nodes={"바닥": {1, 2, 3}, "끝": {5}},
        load_nodes={},
        load_faces={},
        load_areas={},
        given=condition_model.Conditions(constraints=[FIXED, pull]),
        second_order=False,
        length_mm=1000.0,
    )
    assert plan.refused == []
    assert "HOLD1, 1, 1, 1\n" in plan.text
    assert "HOLD1, 3, 3, 0\n" in plan.text

    turn = condition_model.Constraint(
        name="끝 비틀기",
        kind="remote_displacement",
        region="끝",
        components=(0.002, 0.0, 0.0),
        rotations=(6.0, 0.0, 0.0),
        behavior="rigid",
    )
    plan = deck.write_static(
        nodes=NODES,
        solids=SOLIDS,
        body_of={"부품": 1, "지그": 2},
        materials=[_material("부품", "지그")],
        held_nodes={"바닥": {1, 2, 3}, "끝": {4, 5}},
        load_nodes={},
        load_faces={},
        load_areas={},
        given=condition_model.Conditions(constraints=[FIXED, turn]),
        second_order=False,
        length_mm=1000.0,
    )
    assert "6, 1, 1, 2\n" in plan.text
    assert f"7, 1, 1, {math.radians(6.0):.8g}\n" in plan.text


def test_붙은_것으로_풀었다는_말은_절점을_공유했을_때만_한_번() -> None:
    """접촉 쌍으로 마찰을 걸었으면 「붙은 것으로」 는 거짓말이다 — 전에는 정적 덱이 끝에서
    접촉마다 그 말을 한 번 더 붙였다(쌍을 쓴 때도)."""
    rub = condition_model.Contact(
        name="머리-판", kind="frictional", source="머리", target="판", friction=0.2
    )
    pull = condition_model.Constraint(
        name="그립 당김", kind="displacement", region="끝", components=(1.0, None, None)
    )
    given = condition_model.Conditions(constraints=[FIXED, pull], contacts=[rub])
    shared = _static(given, held={"바닥": {1, 2, 3}, "끝": {5}})
    notes = [one for one in shared.skipped if "머리-판" in one.what]
    assert len(notes) == 1 and "붙은 것으로" in notes[0].why

    paired = deck.write_static(
        nodes=NODES,
        solids=SOLIDS,
        body_of={"부품": 1, "지그": 2},
        materials=[_material("부품", "지그")],
        held_nodes={"바닥": {1, 2, 3}, "끝": {5}},
        load_nodes={},
        load_faces={},
        load_areas={},
        given=given,
        contact_faces={"머리": [(1, "P4")], "판": [(2, "P1")]},
        second_order=False,
    )
    assert paired.refused == []
    assert not any("붙은 것으로" in one.why for one in paired.skipped)
    assert "*FRICTION" in paired.text

    odd = condition_model.Contact(name="모름", kind="glue", source="머리", target="판")
    plan = _static(
        condition_model.Conditions(constraints=[FIXED, pull], contacts=[odd]),
        held={"바닥": {1, 2, 3}, "끝": {5}},
    )
    assert [one.why for one in plan.refused] == ["모르는 접촉입니다."]


def test_선응력_모달에서는_하중이_답을_바꾼다고_본다() -> None:
    """앞 정적 단계에 하중을 걸었으면 「모달에서는 하중이 답을 바꾸지 않습니다」 는
    거짓이다."""
    push = condition_model.Load(
        name="누름", kind="force", region="끝", magnitude=10.0, direction=(0, 0, -1)
    )
    given = condition_model.Conditions(constraints=[FIXED], loads=[push])
    common: dict[str, object] = {
        "nodes": NODES,
        "solids": SOLIDS,
        "body_of": {"부품": 1, "지그": 2},
        "materials": [_material("부품", "지그")],
        "held_nodes": {"바닥": {1, 2, 3}},
        "given": given,
        "modes": 6,
        "second_order": False,
    }
    plain = deck.write_modal(**common)  # type: ignore[arg-type]
    assert any("바꾸지 않습니다" in one.why for one in plain.skipped)
    tight = deck.write_modal(**common, preload=["*CLOAD", "5, 3, -10"])  # type: ignore[arg-type]
    assert not any("바꾸지 않습니다" in one.why for one in tight.skipped)
    assert "*STEP, PERTURBATION" in tight.text


def test_강체를_고정하고_중력을_걸면_그_무게를_반력에_되돌린다() -> None:
    """ccx 의 RF 는 그 절점에 직접 걸린 외력을 빼고 낸다 — 강체를 고정하고 중력을 걸면 그
    무게가 전부 자기 절점에 얹혀 반력이 0 으로 나온다(실측 2026-10-08: 0.238 N, 참값 5.3 N).
    덱이 그 몫을 셈해 둔다: 지그(사면체 2, 333.3 mm³) 전부 + 부품(사면체 1, 166.7 mm³)이
    지그와 나눈 꼭짓점 셋의 몫(3/4)."""
    rigid = deck.rigid_bodies(NODES, SOLIDS, {"지그": 2}, {})
    hold = condition_model.Constraint(name="지그 고정", kind="fixed_support", region="지그 면")
    pull_down = condition_model.Load(name="중력", kind="standard_earth_gravity")
    push = condition_model.Load(
        name="누름", kind="force", region="끝", magnitude=1.0, direction=(1, 0, 0)
    )
    plan = deck.write_static(
        nodes=NODES,
        solids=SOLIDS,
        body_of={"부품": 1, "지그": 2},
        materials=[_material("부품", "지그")],
        held_nodes={"지그 면": {2, 3, 4}},
        load_nodes={"끝": {1}},
        load_faces={},
        load_areas={"끝": {1: 1.0}},
        given=condition_model.Conditions(constraints=[hold], loads=[pull_down, push]),
        second_order=False,
        rigid=rigid,
    )
    assert plan.refused == []
    mass = 7850 / 1e12 * (1000 / 3 + 0.75 * 1000 / 6)
    assert plan.reaction_offsets["지그 면"] == pytest.approx([0, 0, mass * 9806.65])
    # 이차 사면체는 꼭짓점 -1/20 · 중간점 1/5 로 나눈다 — 요소 전부가 집합에 들면 합은
    # 질량이다.
    offsets = deck._inertia_offsets(
        {"전부": frozenset(range(1, 11))},
        [0.0, 0.0, -1.0],
        {**NODES, **{n: (0.0, 0.0, 0.0) for n in range(6, 11)}},
        {1: [(1, [1, 2, 3, 4, 6, 7, 8, 9, 10, 5])]},
        {"부품": 1},
        [_material("부품")],
    )
    assert offsets["전부"] == pytest.approx([0, 0, 7850 / 1e12 * 1000 / 6])


def test_반력을_읽을_때_관성_몫을_더한다(tmp_path: Path) -> None:
    from app.core.calculix.static_read import _reactions

    (tmp_path / "boundary.json").write_text(
        json.dumps(
            {
                "reaction_sets": {"지그 면": "RIGID1"},
                "reaction_offsets": {"지그 면": [0.0, 0.0, 5.0]},
            }
        ),
        encoding="utf-8",
    )
    (tmp_path / "model.dat").write_text(
        " total force (fx,fy,fz) for set RIGID1 and time  0.1000000E+01\n\n"
        "  1.000000E+00  0.000000E+00  2.500000E-01\n",
        encoding="utf-8",
    )
    assert _reactions(tmp_path) == {"지그 면": [1.0, 0.0, 5.25]}


def test_큰_변형이면_기하_비선형으로_증분을_밟는다() -> None:
    push = condition_model.Load(
        name="누름", kind="force", region="끝", magnitude=10.0, direction=(0, 0, -1)
    )
    given = condition_model.Conditions(constraints=[FIXED], loads=[push])
    small = _static(given, loads={"끝": {5}})
    assert "*STEP\n*STATIC\n" in small.text
    big = deck.write_static(
        nodes=NODES,
        solids=SOLIDS,
        body_of={"부품": 1, "지그": 2},
        materials=[_material("부품", "지그")],
        held_nodes={"바닥": {1, 2, 3}},
        load_nodes={"끝": {5}},
        load_faces={},
        load_areas={"끝": {5: 1.0}},
        given=given,
        second_order=False,
        large_deflection=True,
    )
    assert "*STEP, NLGEOM\n*STATIC\n0.1, 1.0\n" in big.text


def test_강체_면은_접촉_쌍의_독립_쪽에_선다() -> None:
    """`*CONTACT PAIR` 둘째 줄은 종속 · 독립 차례다. 강체 파트의 면은 늘 독립(master) 쪽 —
    강체 절점은 `*RIGID BODY` 가 이미 쥐어, 종속 면이 되면 같은 자유도를 두 번 묶는다."""
    rub = condition_model.Contact(
        name="판-롤러", kind="frictional", source="판", target="롤러", friction=0.1
    )
    faces = {"판": [(1, "P4")], "롤러": [(2, "P1")]}

    def pair_line(masters: set[str]) -> str:
        lines = deck.contact_block(
            [rub], faces, deck.Plan(), nonlinear=True, stiffness=1000.0, masters=masters
        )
        return lines[lines.index(next(one for one in lines if one.startswith("*CONTACT"))) + 1]

    # 지금까지의 차례(대상면이 종속) — 강체가 없으면 그대로다.
    assert pair_line(set()) == "C0T, C0S"
    # 대상면이 강체면 뒤집어 강체 면을 독립 쪽에 둔다.
    assert pair_line({"롤러"}) == "C0S, C0T"
    # 원천면이 강체면 지금 차례가 이미 그렇다.
    assert pair_line({"판"}) == "C0T, C0S"


def test_고정_지지도_반력을_읽고_그_절점에_직접_걸린_하중을_되돌린다() -> None:
    """ccx 의 RF 는 그 절점에 직접 걸린 외력을 빼고 낸다 — 관성만이 아니다. 하중면이 구속면과
    모서리를 나누면 그 모서리 절점의 압력이 반력에서 빠졌다(실측 2026-10-16: CompCore 시트
    외팔보 1.7945 N — 손셈 1.8 N). 덱이 그 몫을 셈해 둔다."""
    push = condition_model.Load(
        name="누름", kind="force", region="끝", magnitude=5.0, direction=(0, 0, -1)
    )
    plan = deck.write_static(
        nodes=NODES,
        solids=SOLIDS,
        body_of={"부품": 1, "지그": 2},
        materials=[_material("부품", "지그")],
        held_nodes={"바닥": {1, 2, 3}},
        load_nodes={"끝": {2}},
        load_faces={},
        load_areas={"끝": {2: 1.0}},
        given=condition_model.Conditions(constraints=[FIXED], loads=[push]),
        second_order=False,
    )
    assert plan.reaction_sets == {"바닥": "HOLD0"}
    assert "*NODE PRINT, NSET=HOLD0, TOTALS=ONLY, GLOBAL=YES" in plan.text
    # 절점 2 에 걸린 -5 N 은 받침이 바로 받는다 — 반력에 +5 N 을 더한다.
    assert plan.reaction_offsets["바닥"] == pytest.approx([0, 0, 5.0])

    # 압력은 ccx 가 나누는 대로 — 바닥 면(1-2-3, 넓이 50)에 0.1 MPa 면 몸을 +Z 로 5 N 민다
    # (바깥 법선 -Z 의 반대). 일차 면은 꼭짓점마다 1/3, 셋 다 받침 절점이다.
    pressure = condition_model.Load(
        name="밑 압력", kind="pressure", region="밑면", magnitude=0.1, unit="MPa"
    )
    pressed = deck.write_static(
        nodes=NODES,
        solids=SOLIDS,
        body_of={"부품": 1, "지그": 2},
        materials=[_material("부품", "지그")],
        held_nodes={"바닥": {1, 2, 3}},
        load_nodes={"밑면": {1, 2, 3}},
        load_faces={"밑면": [(1, "P1")]},
        load_areas={},
        given=condition_model.Conditions(constraints=[FIXED], loads=[pressure]),
        second_order=False,
    )
    assert pressed.reaction_offsets["바닥"] == pytest.approx([0, 0, -5.0])


def test_이차_면의_압력은_중간_절점에만_나눈다() -> None:
    """평평한 이차 삼각형에 고른 압력을 걸면 꼭짓점 몫은 0, 중간 절점마다 넓이의 1/3 이다."""
    nodes = {
        **NODES,
        6: (5.0, 0.0, 0.0),
        7: (5.0, 5.0, 0.0),
        8: (0.0, 5.0, 0.0),
        9: (0.0, 0.0, 5.0),
        10: (5.0, 0.0, 5.0),
        11: (0.0, 5.0, 5.0),
    }
    tet = {1: [(1, [1, 2, 3, 4, 6, 7, 8, 9, 10, 11])]}
    rows = ["*DLOAD", "1, P1, 0.1"]
    corners = deck._load_offsets({"꼭짓점": frozenset({1, 2, 3})}, rows, nodes, tet)
    middles = deck._load_offsets({"중간": frozenset({6, 7, 8})}, rows, nodes, tet)
    assert corners == {}
    assert middles["중간"] == pytest.approx([0, 0, -5.0])


def test_모서리를_나눈_구속의_절점은_축마다_그_축을_막는_쪽만_반력에_센다() -> None:
    """고정단과 바닥처럼 모서리를 나누는 구속은 그 절점을 둘 다 가진다 — 두 영역에 다 더하면
    두 번 센다(실측 2026-10-16: CompCore 전단 이음, 마찰 없는 바닥이 X 로 -259 N). 그 절점의
    각 축은 그 축을 막는 구속 중 더 많이 막는 쪽의 몫이다. 경계 조건의 집합은 그대로다 — 읽는
    집합만 따로 세우고, 반력은 전역 성분으로 찍는다(원통 지지의 국부 성분이 섞이지 않게)."""
    side = condition_model.Constraint(
        name="옆 밀기",
        kind="displacement",
        region="옆",
        components=(0.01, None, None),
    )
    plan = deck.write_static(
        nodes=NODES,
        solids=SOLIDS,
        body_of={"부품": 1, "지그": 2},
        materials=[_material("부품", "지그")],
        held_nodes={"바닥": {1, 2, 3}, "옆": {1, 2, 4}},
        load_nodes={},
        load_faces={},
        load_areas={},
        given=condition_model.Conditions(constraints=[side, FIXED]),
        second_order=False,
    )
    assert plan.reaction_sets == {"옆": "HOLD0R1", "바닥": "HOLD1"}
    assert plan.printed_sets == {
        "HOLD0R1": frozenset({4}),
        "HOLD1": frozenset({1, 2, 3}),
    }
    lines = plan.text.splitlines()
    # 변위는 원래 집합(1 · 2 · 4)에 그대로 걸린다.
    assert lines[lines.index("*NSET, NSET=HOLD0") + 1] == "1, 2, 4"
    assert lines[lines.index("*NSET, NSET=HOLD0R1") + 1] == "4"
    assert "*NODE PRINT, NSET=HOLD0R1, TOTALS=ONLY, GLOBAL=YES" in plan.text
    # 읽지 않는 원래 집합은 찍지 않는다.
    assert "*NODE PRINT, NSET=HOLD0," not in plan.text


def test_대칭면_둘이_나눈_모서리는_축마다_제_면이_갖는다() -> None:
    """X 대칭면과 Y 대칭면이 모서리(절점 1 · 4)를 나누면 그 모서리의 X 반력은 X 면, Y 반력은
    Y 면의 것이다. 막는 자유도 수로만 가르면 앞의 면이 모서리를 통째로 가져가 뒤의 면이
    모자랐다(2026-10-16 검토)."""
    x_plane = condition_model.Constraint(
        name="X 대칭", kind="displacement", region="X 면", components=(0.0, None, None)
    )
    y_plane = condition_model.Constraint(
        name="Y 대칭", kind="displacement", region="Y 면", components=(None, 0.0, None)
    )
    plan = deck.write_static(
        nodes=NODES,
        solids=SOLIDS,
        body_of={"부품": 1, "지그": 2},
        materials=[_material("부품", "지그")],
        held_nodes={"X 면": {1, 3, 4}, "Y 면": {1, 2, 4}},
        load_nodes={},
        load_faces={},
        load_areas={},
        given=condition_model.Conditions(constraints=[x_plane, y_plane]),
        second_order=False,
    )
    x_names, y_names = plan.reaction_sets["X 면"], plan.reaction_sets["Y 면"]
    assert isinstance(x_names, list) and isinstance(y_names, list)
    nodes_of = [
        [plan.printed_sets[name] if name else frozenset() for name in names]
        for names in (x_names, y_names)
    ]
    # X 면: X 는 모서리까지, Y 는 모서리 빼고(그 Y 는 Y 면 몫), Z 는 아무도 막지 않아 그대로.
    assert nodes_of[0] == [frozenset({1, 3, 4}), frozenset({3}), frozenset({1, 3, 4})]
    assert nodes_of[1] == [frozenset({2}), frozenset({1, 2, 4}), frozenset({1, 2, 4})]


def test_축마다_가른_반력은_제_집합의_성분만_읽는다(tmp_path: Path) -> None:
    from app.core.calculix.static_read import _reactions

    (tmp_path / "boundary.json").write_text(
        json.dumps({"reaction_sets": {"X 면": ["HOLD0", "HOLD0R1", None]}}),
        encoding="utf-8",
    )
    (tmp_path / "model.dat").write_text(
        " total force (fx,fy,fz) for set HOLD0 and time  0.1000000E+01\n\n"
        "  3.000000E+00  7.000000E+00  9.000000E+00\n"
        " total force (fx,fy,fz) for set HOLD0R1 and time  0.1000000E+01\n\n"
        "  1.000000E+00  2.000000E+00  4.000000E+00\n",
        encoding="utf-8",
    )
    assert _reactions(tmp_path) == {"X 면": [3.0, 2.0, 0.0]}


PUSH = condition_model.Load(
    name="누름", kind="force", region="끝", magnitude=1.0, direction=(0, 0, -1)
)


def test_탄성_지지는_면_절점마다_법선_스프링을_땅에_잇는다() -> None:
    """기초 강성 x 그 절점이 맡은 넓이가 스프링 하나의 강성이다(mm 계: MPa/mm = N/mm³). 땅
    절점은 법선 쪽 1 mm 에 두고 묶고, 반력은 땅 절점에서 읽는다 — Ansys 의 탄성 지지와 같은
    뜻이다(실측 2026-10-26: 측면가진 1차 1278.9 Hz vs Ansys 1282.0 Hz)."""
    soft = condition_model.Constraint(
        name="바닥 탄성", kind="elastic_support", region="바닥", stiffness=2.0
    )
    down = (0.0, 0.0, -1.0)
    plan = _static(
        condition_model.Conditions(constraints=[soft], loads=[PUSH]),
        loads={"끝": {5}},
        load_areas={"끝": {5: 1.0}},
        springs={"바닥": {1: (10.0, down), 2: (10.0, down), 3: (30.0, down)}},
    )
    assert plan.refused == []
    text = plan.text
    # 땅 절점은 메시 끝(5) 다음 번호부터, 법선 쪽 1 mm.
    assert "*NODE, NSET=GROUND0\n6, 0.000000, 0.000000, -1.000000" in text
    # 강성이 같은 것끼리 묶는다 — 20 N/mm 둘 · 60 N/mm 하나. **둘째 줄은 칸 하나**(ccx 는 빈
    # 줄을 건너뛴다)이고, 강성은 지수 꼴(「70」 처럼 적으면 자유도 번호로 읽는다 — 실측).
    assert "*ELEMENT, TYPE=SPRINGA, ELSET=SPRING0G1\n3, 1, 6\n4, 2, 7" in text
    assert "*SPRING, ELSET=SPRING0G1\n \n2.000000e+01" in text
    assert "*SPRING, ELSET=SPRING0G2\n \n6.000000e+01" in text
    assert "*BOUNDARY\nGROUND0, 1, 3, 0.0" in text
    assert plan.reaction_sets == {"바닥": "GROUND0"}
    # 기초 강성이 없으면 막는다 — 조용히 고정으로 바꾸지 않는다.
    bare = condition_model.Constraint(name="바닥 탄성", kind="elastic_support", region="바닥")
    plan = _static(
        condition_model.Conditions(constraints=[bare], loads=[PUSH]),
        loads={"끝": {5}},
        load_areas={"끝": {5: 1.0}},
        springs={"바닥": {1: (10.0, down)}},
    )
    assert [one.why for one in plan.refused] == ["기초 강성이 없습니다."]


def test_압축_전용_지지는_정적에서_바깥_법선으로_밀_때만_닫히는_간극이다() -> None:
    """면 절점마다 간극(GAPUNI)을 **같은 자리**의 땅 절점에 잇고 방향은 바깥 법선이다 —
    떨어뜨려 두고 방향을 비우면 ccx 가 수렴하지 못한다(실측 2.21). 강성은 접촉 벌칙 강성(10 x
    E / 요소 크기 = 1e6 N/mm³) x 넓이이고, 간극은 비선형이라 증분으로 푼다. 모달은 닿은 채인
    스프링이고 그렇다고 적는다 — Ansys 도 선형 해석은 처음 닿은 상태로 푼다."""
    lifted = condition_model.Constraint(
        name="바닥 받침", kind="compression_only", region="바닥"
    )
    down = (0.0, 0.0, -1.0)
    springs = {"바닥": {1: (10.0, down), 2: (10.0, down), 3: (30.0, down)}}
    plan = _static(
        condition_model.Conditions(constraints=[lifted], loads=[PUSH]),
        loads={"끝": {5}},
        load_areas={"끝": {5: 1.0}},
        springs=springs,
        element_size_mm=2.0,
    )
    assert plan.refused == []
    text = plan.text
    assert "*NODE, NSET=GROUND0\n6, 0.000000, 0.000000, 0.000000" in text
    assert "*ELEMENT, TYPE=GAPUNI, ELSET=GAP0G1\n3, 1, 6\n4, 2, 7" in text
    assert "*GAP, ELSET=GAP0G1\n0., 0.000000, 0.000000, -1.000000, , 1.000000e+07" in text
    assert "*GAP, ELSET=GAP0G2\n0., 0.000000, 0.000000, -1.000000, , 3.000000e+07" in text
    assert "*STEP, NLGEOM\n*STATIC\n0.1, 1.0" in text
    assert plan.reaction_sets == {"바닥": "GROUND0"}

    modal = deck.write_modal(
        nodes=NODES,
        solids=SOLIDS,
        body_of={"부품": 1, "지그": 2},
        materials=[_material("부품", "지그")],
        held_nodes={"바닥": {1, 2, 3}},
        given=condition_model.Conditions(constraints=[lifted]),
        modes=6,
        second_order=False,
        springs=springs,
        element_size_mm=2.0,
    )
    assert modal.refused == []
    assert "*ELEMENT, TYPE=SPRINGA, ELSET=SPRING0G1" in modal.text
    assert "GAPUNI" not in modal.text
    assert any("닿은 채로" in one.why for one in modal.skipped)


def test_능력표에_없는_구속은_고정으로_바꾸지_않고_까닭을_달아_거절한다(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """조용히 완전 고정으로 바꿔 풀면 떨어지거나 미끄러져야 할 면이 붙은 모델이 되는데, 결과만
    보면 알 수 없다. 지금은 모든 종류를 걸어 능력표에서 하나를 빼 본다."""
    without = tuple(one for one in deck.SUPPORTED_CONSTRAINTS if one != "frictionless")
    monkeypatch.setattr(deck, "SUPPORTED_CONSTRAINTS", without)
    slide = condition_model.Constraint(name="바닥 미끄럼", kind="frictionless", region="바닥")
    plan = _static(
        condition_model.Conditions(constraints=[slide], loads=[PUSH]),
        loads={"끝": {5}},
        load_areas={"끝": {5: 1.0}},
    )
    assert [one.why for one in plan.refused] == [
        "CalculiX 경로가 아직 못 거는 구속입니다 — Ansys 로 돌리세요."
    ]


def test_회전_속도는_좌표계_원점을_지나는_축으로_원심력을_건다() -> None:
    """축은 좌표계 원점을 지나고 방향은 그 좌표계의 성분이다(CompCore 계약). ccx 는 ω² 를
    받는다 — 60 rpm 은 2π rad/s 다. SI 폴더의 좌표계 원점은 m 로 온다(`length_mm`)."""
    frame = condition_model.Frame(
        name="축",
        origin=(0.01, 0.0, 0.0),
        x_axis=(0.0, 1.0, 0.0),
        y_axis=(-1.0, 0.0, 0.0),
        z_axis=(0.0, 0.0, 1.0),
    )
    spin = condition_model.Load(
        name="회전",
        kind="rotational_velocity",
        cs="축",
        magnitude=60.0,
        unit="rpm",
        direction=(1.0, 0.0, 0.0),
    )
    plan = _static(
        condition_model.Conditions(constraints=[FIXED], loads=[spin], frames=[frame]),
        length_mm=1000.0,
    )
    assert plan.refused == []
    assert "E1, CENTRIF, 39.478418, 10.000000, 0.000000, 0.000000, 0, 1, 0" in plan.text
    assert "E2, CENTRIF, 39.478418, 10.000000, 0.000000, 0.000000, 0, 1, 0" in plan.text
    # **원심력이 반력 절점에 얹은 몫을 되돌린다**(ccx 의 RF 는 그것을 빼고 낸다). 바닥 절점
    # 1 · 3 은 축(x=10 을 지나는 y 축)에서 10 mm, 2 는 축 위다.
    rho = 7850 / 1e12
    carried = rho * (1000 / 6) / 4 * 2 + rho * (2000 / 6) / 4
    assert plan.reaction_offsets["바닥"] == pytest.approx(
        [carried * (2 * math.pi) ** 2 * 10, 0.0, 0.0]
    )
    # 좌표계가 없으면 그렇다고 말한다.
    plan = _static(condition_model.Conditions(constraints=[FIXED], loads=[spin]))
    assert plan.refused[0].why == "좌표계 「축」 가 없습니다."


def test_볼트_예압은_갈라진_절점을_조임량으로_묶고_다음_단계에_잠근다() -> None:
    """앞 - 뒤 = -조임량 x 축(`*EQUATION`) — 기준점 1번 자유도가 조임량이고 양수가 인장이다.
    첫 단계에서 조이고, 다음 단계에서 그 길이를 잠근 채 조인 힘을 거두고 다른 하중을 건다."""
    bolt = condition_model.Load(
        name="예압", kind="bolt_pretension", region="몸통", preload=2.0, unit="kN"
    )
    cut = deck.BoltSection(pairs=((4, 6),), point=(0.0, 0.0, 5.0), axis=(0.0, 0.0, 1.0))
    plan = _static(
        condition_model.Conditions(constraints=[FIXED], loads=[bolt, PUSH]),
        loads={"끝": {5}},
        load_areas={"끝": {5: 1.0}},
        nodes={**NODES, 6: NODES[4]},
        bolts={"예압": cut},
    )
    assert plan.refused == []
    text = plan.text
    assert (
        "*NODE\n7, 0.000000, 0.000000, 5.000000\n"
        "*NSET, NSET=BOLT1A\n7\n*NSET, NSET=BOLT1\n7\n"
        "*NSET, NSET=BOLT1CUTA\n6\n*NSET, NSET=BOLT1CUT\n6\n*EQUATION\n"
        "2\n6, 1, 1., 4, 1, -1.\n2\n6, 2, 1., 4, 2, -1.\n3\n6, 3, 1., 4, 3, -1., 7, 1, 1\n"
    ) in text
    # 단면 앞쪽 절점(6)의 내력 합이 볼트 힘, 기준점의 변위가 조임량 — ① 끝은 `…A` 로 찍는다.
    assert (
        "*STEP\n*STATIC\n*CLOAD\n7, 1, 2000\n"
        "*NODE PRINT, NSET=BOLT1CUTA, TOTALS=ONLY\nRF\n*NODE PRINT, NSET=BOLT1A\nU\n"
        # 첫 단계는 솔버가 셈한 질량도 찍는다(`deck._finish` — 단위 점검).
        "*EL PRINT, ELSET=EMASS, TOTALS=ONLY\nEMAS\n*END STEP"
    ) in text
    assert "*BOUNDARY, FIXED\n7, 1, 1\n*CLOAD, OP=NEW\n*CLOAD\n5, 3, -1" in text
    assert "*NODE PRINT, NSET=BOLT1CUT, TOTALS=ONLY\nRF\n*NODE PRINT, NSET=BOLT1\nU" in text
    assert plan.bolt_report == {
        "예압": {"set": "BOLT1", "kind": "force", "preload": 2000.0, "axis": [0.0, 0.0, 1.0]}
    }
    # 조임량(길이)이면 기준점을 그만큼 옮기고, 거둘 힘이 없다.
    bolt = condition_model.Load(
        name="예압", kind="bolt_pretension", region="몸통", preload=0.01, unit="mm"
    )
    plan = _static(
        condition_model.Conditions(constraints=[FIXED], loads=[bolt, PUSH]),
        loads={"끝": {5}},
        load_areas={"끝": {5: 1.0}},
        nodes={**NODES, 6: NODES[4]},
        bolts={"예압": cut},
    )
    assert "*STEP\n*STATIC\n*BOUNDARY\n7, 1, 1, 0.01\n*NODE PRINT, NSET=BOLT1CUTA" in plan.text
    assert "OP=NEW" not in plan.text
    # 단면을 못 세웠으면 그 까닭으로 막는다.
    plan = _static(
        condition_model.Conditions(constraints=[FIXED], loads=[bolt]),
        bolts={"예압": "볼트 예압은 볼트 몸통의 원통면에 겁니다"},
    )
    assert plan.refused[0].why == "볼트 예압은 볼트 몸통의 원통면에 겁니다"


def test_볼트가_있으면_중력은_조일_때부터_다른_하중은_잠근_뒤에() -> None:
    """중력은 조일 때도 있다 — ① 에 볼트와 함께 걸고 ② 로 넘긴다(Ansys 도 중력은 단계마다
    끄지 못한다). 힘 · 압력 같은 다른 하중은 ② 에만 — Ansys 는 그 하중을 ① 에서 끈다."""
    bolt = condition_model.Load(
        name="예압", kind="bolt_pretension", region="몸통", preload=1000.0, unit="N"
    )
    earth = condition_model.Load(name="중력", kind="standard_earth_gravity")
    cut = deck.BoltSection(pairs=((4, 6),), point=(0.0, 0.0, 5.0), axis=(0.0, 0.0, 1.0))
    plan = _static(
        condition_model.Conditions(constraints=[FIXED], loads=[bolt, PUSH, earth]),
        loads={"끝": {5}},
        load_areas={"끝": {5: 1.0}},
        nodes={**NODES, 6: NODES[4]},
        bolts={"예압": cut},
    )
    assert plan.refused == []
    first, second = plan.text.split("*END STEP")[:2]
    assert "GRAV" in first and "5, 3, -1" not in first
    assert "GRAV" not in second and "5, 3, -1" in second
    # 선응력 모달이 다시 쓰는 하중 줄에는 중력이 없다 — 조이는 줄에 들었다.
    assert not any("GRAV" in one for one in plan.load_rows)
    assert any("GRAV" in one for one in plan.bolt_rows)


def test_볼트를_가를_때_꼭짓점으로만_닿는_요소도_뗀다() -> None:
    """앞쪽 요소가 쓰는 경계 절점은 **면으로 맞닿든 꼭짓점으로만 닿든** 모두 새 번호로 바꾼다.
    하나라도 남기면 예압이 그 길로 샌다 — ccx 의 `*PRE-TENSION SECTION` 이 그랬다(실측
    2026-10-26: 예압 1000 N 에 고정 끝 반력이 요소 1.5 mm 에서 46 N)."""
    nodes = {
        **NODES,
        6: (-10.0, -10.0, 20.0),
        7: (-10.0, 0.0, 20.0),
        8: (0.0, -10.0, 20.0),
    }
    # 1 은 평면(z=4) 뒤, 2 는 앞에서 면 2-3-4 로, 3 은 앞에서 꼭짓점 4 로만 1 에 닿는다.
    rows = [(1, [1, 2, 3, 4]), (2, [2, 3, 4, 5]), (3, [4, 6, 7, 8])]
    out, pairs = _split(nodes, rows, [0.0, 0.0, 4.0], [0.0, 0.0, 1.0])
    assert pairs == [(2, 9), (3, 10), (4, 11)]
    assert out == [(1, [1, 2, 3, 4]), (2, [9, 10, 11, 5]), (3, [11, 6, 7, 8])]
    # 평면이 몸 밖이면 가를 것이 없다.
    assert _split(nodes, rows, [0.0, 0.0, 50.0], [0.0, 0.0, 1.0]) == (rows, [])


def test_방향_성분은_그_좌표계의_것이다() -> None:
    """힘 · 가속도 · 모멘트의 방향은 `cs` 의 성분이다(CompCore 계약) — 전역으로 옮겨 건다.
    전에는 힘을 전역 성분으로 잘못 읽고, 가속도 · 모멘트는 거절했다(Ansys 도 같은 도우미)."""
    turned = condition_model.Frame(
        name="돌린 계",
        origin=(5.0, 0.0, 0.0),
        x_axis=(0.0, 1.0, 0.0),
        y_axis=(-1.0, 0.0, 0.0),
        z_axis=(0.0, 0.0, 1.0),
    )
    push = condition_model.Load(
        name="누름",
        kind="force",
        region="끝",
        cs="돌린 계",
        magnitude=2.0,
        direction=(1, 0, 0),
    )
    lift = condition_model.Load(
        name="가속",
        kind="acceleration",
        cs="돌린 계",
        magnitude=1000.0,
        unit="mm/s^2",
        direction=(1, 0, 0),
    )
    plan = _static(
        condition_model.Conditions(constraints=[FIXED], loads=[push, lift], frames=[turned]),
        loads={"끝": {5}},
        load_areas={"끝": {5: 1.0}},
    )
    assert plan.refused == []
    # 돌린 계의 x 는 전역 y — 힘은 +Y 로, 가속도는 관성으로 -Y 로 당긴다. 원점은 상관없다.
    assert "*CLOAD\n5, 2, 2" in plan.text
    assert "E1, GRAV, 1000, -0, -1, -0" in plan.text
    assert condition_model.in_global(push, []) == "좌표계 「돌린 계」 가 없습니다."


def test_볼트_힘은_단면_앞쪽_내력의_합이고_조임량은_기준점의_변위다(tmp_path: Path) -> None:
    """① 끝은 `…A`, 끝은 이름 그대로의 집합에서 마지막 증분을 읽는다. 기준점은 요소가 없어
    ccx 가 반력을 0 으로 찍는다 — 볼트 힘은 단면 앞쪽 절점의 내력 합을 축에 내려 뒤집은 것이다.

    값은 「조건_볼트예압_판본딩」 을 ccx 2.21 로 푼 .dat 그대로다(2026-10-29) — 점 1 은
    1000 N 으로 조이고 잠근 뒤 끌어올리면 1012.48 N, 기준점 반력은 두 단계 다 1e-13 쯤이다."""
    from app.core.calculix.static_read import _bolts
    from app.core.values import read as read_values

    (tmp_path / "boundary.json").write_text(
        json.dumps(
            {
                "bolts": {
                    "힘": {
                        "set": "BOLT1",
                        "kind": "force",
                        "preload": 1000.0,
                        "axis": [0, 0, 1],
                    },
                    # 축이 뒤집혀도(앞쪽이 -Z) 인장은 양수다.
                    "조임": {
                        "set": "BOLT2",
                        "kind": "length",
                        "preload": 0.0025,
                        "axis": [0, 0, -1],
                    },
                }
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    (tmp_path / "model.dat").write_text(
        "\n".join(
            [
                " total force (fx,fy,fz) for set BOLT1A and time  0.1000000E+01",
                "",
                "       -4.733991E-13  0.000000E+00  0.000000E+00",
                " total force (fx,fy,fz) for set BOLT1CUTA and time  0.1000000E+01",
                "",
                "       -1.148656E-01  1.331854E-03 -1.000000E+03",
                " total force (fx,fy,fz) for set BOLT2CUTA and time  0.1000000E+01",
                "",
                "        0.000000E+00  0.000000E+00  1.011700E+03",
                " total force (fx,fy,fz) for set BOLT1CUT and time  0.5000000E+00",
                "",
                "        0.000000E+00  0.000000E+00 -1.006000E+03",
                " total force (fx,fy,fz) for set BOLT1CUT and time  0.2000000E+01",
                "",
                "       -1.158074E-01  4.540751E-03 -1.012480E+03",
                " total force (fx,fy,fz) for set BOLT1 and time  0.2000000E+01",
                "",
                "       -2.904343E-13  0.000000E+00  0.000000E+00",
                " displacements (vx,vy,vz) for set BOLT1 and time  0.2000000E+01",
                "",
                "     47989  2.310033E-03  0.000000E+00  0.000000E+00",
                " total force (fx,fy,fz) for set BOLT2CUT and time  0.2000000E+01",
                "",
                "        0.000000E+00  0.000000E+00  1.024000E+03",
                " displacements (vx,vy,vz) for set BOLT2 and time  0.2000000E+01",
                "",
                "     47990  2.500000E-03  0.000000E+00  0.000000E+00",
            ]
        ),
        encoding="utf-8",
    )
    bolts = _bolts(tmp_path)
    assert bolts == {
        "힘": {"tightened_n": 1000.0, "force_n": 1012.48, "adjustment_mm": 0.00231003},
        "조임": {"tightened_n": 1011.7, "force_n": 1024.0, "adjustment_mm": 0.0025},
    }
    # DOE 비교는 끝의 힘으로 견준다.
    found = read_values({"recipe": "static", "units": {}, "bolts": bolts})
    assert found.bolts_n == {"힘": 1012.48, "조임": 1024.0}


#: 반쪽 원통면(r=5, 축 z, y ≥ 0) 하나의 지문 — 경계상자 중심은 축에서 r/2 비켜 있다. 닫힌
#: 원통면이 반쪽 둘로 갈린 STEP 이면 첫 항목이 이 모양이다(CompCore 5ed967f 가 `axis_at` 을
#: 더했다).
HALF_HOLE = {"centroid": [0.0, 2.5, 0.0], "radius": 5.0, "axis": [0.0, 0.0, 1.0]}


def test_반쪽_원통면의_원통_지지는_축_위의_점으로_좌표계를_세운다() -> None:
    """`*TRANSFORM, TYPE=C` 는 축 위의 두 점이다. 경계상자 중심을 쓰면 축이 2.5 mm 비켜 서고,
    거기서 잰 반경 · 접선이 틀어진다. `axis_at` 이 없는 옛 지문은 중심으로 물러선다."""
    rule = condition_model.Constraint(
        name="핀", kind="cylindrical", region="구멍", tangential="free"
    )
    rows, why, frame = deck._cylindrical(
        "HOLD0", rule, {1, 2}, {**HALF_HOLE, "axis_at": [0.0, 0.0, 0.0]}
    )
    assert why is None
    assert "0.000000, 0.000000, 0.000000, 0.000000, 0.000000, 1.000000" in rows
    assert frame == ([0.0, 0.0, 0.0], [0.0, 0.0, 1.0])
    rows, _, _ = deck._cylindrical("HOLD0", rule, {1, 2}, HALF_HOLE)
    assert "0.000000, 2.500000, 0.000000, 0.000000, 2.500000, 1.000000" in rows


def test_반쪽_원통면의_베어링_하중은_축에서_잰_방향으로_나눈다() -> None:
    """30 · 90 · 150 도의 절점에 +y 로 민다 — 축에서 재면 겹침이 0.5 · 1 · 0.5 다. 비켜 선
    중심(y=2.5)에서 재면 30 · 150 도 절점이 하중에 수직으로 읽혀 빠진다."""
    nodes = {
        1: (5 * math.cos(math.radians(30)), 2.5, 0.0),
        2: (0.0, 5.0, 0.0),
        3: (-5 * math.cos(math.radians(30)), 2.5, 0.0),
    }
    pin = condition_model.Load(name="핀", kind="bearing", region="구멍", magnitude=100.0)
    areas = {1: 1.0, 2: 1.0, 3: 1.0}
    shares, why = deck._bearing_shares(
        pin, areas, (0.0, 1.0, 0.0), nodes, {"구멍": {**HALF_HOLE, "axis_at": [0, 0, 0]}}
    )
    assert why is None
    assert shares == pytest.approx({1: 0.5, 2: 1.0, 3: 0.5})
    shares, _ = deck._bearing_shares(pin, areas, (0.0, 1.0, 0.0), nodes, {"구멍": HALF_HOLE})
    assert set(shares) == {2}


def test_원격점은_좌표계_원점에_세울_수_있고_같은_면의_원통_지지는_기준점에_옮긴다() -> None:
    """`location: cs_origin` — 원격점이 좌표계 원점(선언된 계의 길이)에 선다. 축이 전역과
    나란한 계는 성분이 전역 성분과 같아 받는다. 원격 변위가 강체로 묶은 면의 원통 지지는 빈
    집합으로 빠지지 않고 기준점에 걸린다: 반경 · 축 고정이 이동 셋과 기울기 둘, 접선 자유라 축
    둘레 회전만 남는다(「조건_반쪽구멍」 — 빠지면 판이 축 방향으로 떴다)."""
    frame = condition_model.Frame(
        name="구멍 축",
        origin=(0.005, 0.005, 0.0),
        x_axis=(1.0, 0.0, 0.0),
        y_axis=(0.0, 1.0, 0.0),
        z_axis=(0.0, 0.0, 1.0),
    )
    pin = condition_model.Constraint(
        name="핀", kind="cylindrical", region="끝", tangential="free"
    )
    turn = condition_model.Constraint(
        name="축 돌림",
        kind="remote_displacement",
        region="끝",
        cs="구멍 축",
        components=(0.0, 0.0, None),
        rotations=(None, None, 0.5),
        location="cs_origin",
    )
    shape = {"centroid": [5.0, 8.0, 5.0], "radius": 3.0, "axis": [0.0, 0.0, 1.0]}
    plan = _static(
        condition_model.Conditions(constraints=[pin, turn], frames=[frame]),
        held={"끝": {4, 5}},
        shapes={"끝": {**shape, "axis_at": [5.0, 5.0, 5.0]}},
        length_mm=1000.0,
    )
    assert plan.refused == []
    assert "6, 5.000000, 5.000000, 0.000000" in plan.text
    # 첫 단계 앞의 질량 묶음(`*ELSET, ELSET=EMASS`, 단위 점검)은 구속 줄이 아니다.
    pinned = (
        plan.text.split("*BOUNDARY")[-1].split("*ELSET, ELSET=EMASS")[0].strip().splitlines()
    )
    assert pinned == [
        "6, 1, 1, 0.0",
        "6, 2, 2, 0.0",
        "6, 3, 3, 0.0",
        "7, 1, 1, 0.0",
        "7, 2, 2, 0.0",
    ]
    assert {"cylindrical:끝", "remote_displacement:끝"} <= set(plan.applied)

    # 원격점이 축 밖이면(원점이 축에서 3 mm) 같은 구속이 아니라 까닭을 달아 거절한다.
    plan = _static(
        condition_model.Conditions(constraints=[pin, turn], frames=[frame]),
        held={"끝": {4, 5}},
        shapes={"끝": {**shape, "axis_at": [5.0, 8.0, 5.0]}},
        length_mm=1000.0,
    )
    assert "원통 축에서 3.000 mm 비켜" in plan.refused[0].why
    # 축이 돌아가도 정한 방향이 전역 축 위면 전역 성분으로 옮긴다(이 계의 x = 전역 Y).
    tilted = condition_model.Frame(
        name="구멍 축",
        origin=(0.005, 0.005, 0.0),
        x_axis=(0.0, 1.0, 0.0),
        y_axis=(-1.0, 0.0, 0.0),
        z_axis=(0.0, 0.0, 1.0),
    )
    plan = _static(
        condition_model.Conditions(constraints=[turn], frames=[tilted]),
        held={"끝": {4, 5}},
        length_mm=1000.0,
    )
    assert plan.refused == []
    assert "*EQUATION" not in plan.text
    assert "7, 3, 3, 0.0087266463" in plan.text


@pytest.mark.parametrize("kind", ["standard_earth_gravity", "rotational_velocity"])
def test_조화_덱은_조화가_받지_않는_하중을_막는다(kind: str) -> None:
    """조건 층이 작업을 만들 때 먼저 막는다(`conditions.HARMONIC_REFUSED`) — 덱은 그 길을
    안 탄 조건의 마지막 둑이다. 전에는 중력을 1 g 가진으로 흔들었다(사용자 결정 2026-11-27 로
    막음)."""
    odd = condition_model.Load(
        name="걸면 안 되는 것", kind=kind, magnitude=10.0, unit="rad/s", direction=(0, 0, 1)
    )
    plan = deck.write_harmonic(
        nodes=NODES,
        solids=SOLIDS,
        body_of={"부품": 1, "지그": 2},
        materials=[_material("부품", "지그")],
        held_nodes={"바닥": {1, 2, 3}},
        load_nodes={},
        load_faces={},
        load_areas={},
        given=condition_model.Conditions(constraints=[FIXED], loads=[odd]),
        plan_of=HarmonicPlan(
            low=10.0, high=100.0, intervals=2, damping_ratio=0.02, source="spec"
        ),
        modes=2,
        second_order=False,
    )
    assert [one.what for one in plan.refused][:1] == [f"하중 「걸면 안 되는 것」({kind})"]
    assert plan.refused[0].why == condition_model.HARMONIC_REFUSED[kind]
    assert "GRAV" not in plan.text and "CENTRIF" not in plan.text
