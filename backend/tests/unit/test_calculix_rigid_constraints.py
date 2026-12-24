"""기운 좌표계의 구속 · 강체 여럿의 회전 · 강체 면의 하중 · 강체 합치기의 **덱**(ccx 없이).

답이 맞는지는 `tests/opensolver/test_rigid_constraints.py` 의 손셈이 본다.
"""

from __future__ import annotations

import math
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from app.core import conditions as condition_model
from app.core.calculix import bonding, deck, lever
from app.core.calculix.solve import _moment_hint
from tests.unit.test_calculix_lever import _deck, _master
from tests.unit.test_calculix_loads import FIXED, NODES, SOLIDS, _static

HALF = math.sqrt(0.5)
#: 전역 Y 둘레로 45° 기운 계 — x' = (1,0,-1)/√2 · z' = (1,0,1)/√2.
SLOPED = condition_model.Frame(
    name="기운 계",
    origin=(0.005, 0.0, 0.0),
    x_axis=(HALF, 0.0, -HALF),
    y_axis=(0.0, 1.0, 0.0),
    z_axis=(HALF, 0.0, HALF),
)
#: 답을 볼 것이 아니라 「하중이 없다」 를 피하려고 거는 힘.
PUSH = condition_model.Load(
    name="누름", kind="force", region="누를 데", magnitude=1.0, direction=(1, 0, 0)
)
PUSHED: dict[str, Any] = {
    "loads": {"누를 데": {1, 2, 3}},
    "load_faces": {"누를 데": [(1, "P1")]},
    "load_areas": {"누를 데": {1: 20.0, 2: 15.0, 3: 15.0}},
}


def _pull(name: str, region: str, *parts: float | None) -> condition_model.Constraint:
    return condition_model.Constraint(
        name=name,
        kind="displacement",
        region=region,
        cs="기운 계",
        components=(parts[0], parts[1], parts[2]),
    )


def _turn(region: str, **more: Any) -> condition_model.Constraint:
    return condition_model.Constraint(
        **{
            "name": "돌림",
            "kind": "remote_displacement",
            "region": region,
            "cs": "기운 계",
            **more,
        }
    )


def _block(text: str, keyword: str) -> list[str]:
    """그 키워드 아래 줄들(여러 번이면 이어서)."""
    out: list[str] = []
    inside = False
    for line in text.splitlines():
        if line.startswith("*"):
            inside = line == keyword
        elif inside:
            out.append(line)
    return out


def _rigid(*parts: str) -> list[deck.RigidBody]:
    return deck.rigid_bodies(
        NODES,
        SOLIDS,
        {one: {"부품": 1, "지그": 2}[one] for one in parts},
        {1: (2.0, 2.0, 2.0), 2: (5.0, 5.0, 5.0)},
    )


# --- 기운 좌표계의 변위 제어 -------------------------------------------------------


def test_기운_성분은_절점마다_구속식이고_값은_새_절점이_나른다() -> None:
    plan = _static(
        condition_model.Conditions(
            constraints=[FIXED, _pull("당김", "끝", None, None, 0.3)], frames=[SLOPED]
        ),
        held={"바닥": {1, 2, 3}, "끝": {4, 5}},
    )
    assert plan.refused == []
    # (ux + uz)/√2 = 0.3 → ux + uz - u6 = 0, u6 = 0.3·√2.
    assert _block(plan.text, "*EQUATION") == [
        "3",
        "4, 3, 1, 4, 1, 1, 6, 1, -1",
        "3",
        "5, 3, 1, 5, 1, 1, 6, 1, -1",
    ]
    assert f"6, 1, 1, {0.3 * math.sqrt(2):.10g}" in plan.text
    assert "*TRANSFORM" not in plan.text
    # 새 절점은 메시가 아니다 — 결과에서 뺀다.
    assert 6 in plan.extra_nodes
    assert plan.reaction_sets["끝"] == "HOLD1"


def test_세_성분을_다_정하면_전역_성분으로_옮긴다() -> None:
    plan = _static(
        condition_model.Conditions(
            constraints=[FIXED, _pull("당김", "끝", 0.0, 0.0, 0.3)], frames=[SLOPED]
        ),
        held={"바닥": {1, 2, 3}, "끝": {5}},
    )
    assert plan.refused == []
    assert "*EQUATION" not in plan.text
    rows = _block(plan.text, "*BOUNDARY")
    assert "HOLD1, 1, 1, 0.21213203" in rows and "HOLD1, 3, 3, 0.21213203" in rows


def test_이미_고정된_자유도는_종속으로_쓰지_않고_맞서면_막는다() -> None:
    """절점 3 은 바닥 고정과 나눈다 — 0 이면 이미 걸린 것이라 식을 안 쓰고, 0.3 이면 맞선다."""
    held = {"바닥": {1, 2, 3}, "끝": {3, 5}}
    same = _static(
        condition_model.Conditions(
            constraints=[FIXED, _pull("막음", "끝", None, None, 0.0)],
            frames=[SLOPED],
            loads=[PUSH],
        ),
        held=held,
        **PUSHED,
    )
    assert same.refused == []
    assert _block(same.text, "*EQUATION") == ["2", "5, 3, 1, 5, 1, 1"]
    clash = _static(
        condition_model.Conditions(
            constraints=[FIXED, _pull("당김", "끝", None, None, 0.3)], frames=[SLOPED]
        ),
        held=held,
    )
    assert "맞섭니다" in clash.refused[0].why


def test_없는_좌표계의_변위는_막는다() -> None:
    plan = _static(
        condition_model.Conditions(constraints=[FIXED, _pull("당김", "끝", None, None, 0.3)]),
        held={"바닥": {1, 2, 3}, "끝": {5}},
    )
    assert "좌표계 「기운 계」 가 없습니다" in plan.refused[0].why


# --- 강체의 원격 변위 --------------------------------------------------------------


def test_기운_원격_변위는_기준점과_회전_절점에_식으로_건다() -> None:
    plan = _static(
        condition_model.Conditions(
            constraints=[
                FIXED,
                _turn("끝", components=(None, None, 0.0), rotations=(None, None, 2.0)),
            ],
            frames=[SLOPED],
        ),
        held={"바닥": {1}, "끝": {4, 5}},
        rigid=_rigid("지그"),
    )
    assert plan.refused == []
    assert _block(plan.text, "*EQUATION") == [
        "2",
        "6, 3, 1, 6, 1, 1",
        "3",
        "7, 3, 1, 7, 1, 1, 8, 1, -1",
    ]
    assert f"8, 1, 1, {math.radians(2) * math.sqrt(2):.10g}" in plan.text


def test_회전이_열리면_기준점은_원격점에_선다() -> None:
    """무게중심에 두면 엉뚱한 축으로 돈다. 회전이 다 막혔으면 어디든 같아 그대로 둔다(전에
    풀리던 덱이 안 바뀐다)."""

    def at(rotations: tuple[float | None, ...]) -> str:
        turn = _turn(
            "끝", components=(0.0, 0.0, 0.0), rotations=rotations, location="cs_origin"
        )
        plan = _static(
            condition_model.Conditions(constraints=[FIXED, turn], frames=[SLOPED]),
            held={"바닥": {1}, "끝": {4, 5}},
            rigid=_rigid("지그"),
            length_mm=1000.0,
        )
        return plan.text

    assert "6, 5.000000, 0.000000, 0.000000" in at((None, None, None))
    assert "6, 5.000000, 5.000000, 5.000000" in at((0.0, 0.0, 0.0))


def test_원격점이_다른_둘은_회전이_열려_있으면_막는다() -> None:
    far = replace(SLOPED, name="먼 계", origin=(0.02, 0.0, 0.0))
    both = [
        _turn("끝", components=(0.0, 0.0, 0.0), location="cs_origin"),
        _turn("옆", name="둘째", cs="먼 계", components=(0.0, 0.0, 0.0), location="cs_origin"),
    ]
    plan = _static(
        condition_model.Conditions(constraints=[FIXED, *both], frames=[SLOPED, far]),
        held={"바닥": {1}, "끝": {4}, "옆": {5}},
        rigid=_rigid("지그"),
        length_mm=1000.0,
    )
    assert "원격점이 서로 다른" in " ".join(one.why for one in plan.refused)


def _apart() -> dict[str, Any]:
    """떨어진 사면체 둘 — 강체 둘."""
    nodes = {
        **{node: NODES[node] for node in (1, 2, 3, 4)},
        **{node + 4: (x, y, z + 30.0) for node, (x, y, z) in NODES.items() if node < 5},
    }
    solids = {1: [(1, [1, 2, 3, 4])], 2: [(2, [5, 6, 7, 8])]}
    rigid = deck.rigid_bodies(nodes, solids, {"부품": 1, "지그": 2}, {})
    return {"nodes": nodes, "solids": solids, "rigid": rigid}


def test_강체_여럿의_회전은_한_강체로_합쳐_건다() -> None:
    model = _apart()
    held = {"둘 다": set(model["nodes"])}
    turn = _turn("둘 다", cs="global", components=(0.0,) * 3, rotations=(0.0, 0.0, 5.0))
    plan = _static(condition_model.Conditions(constraints=[turn]), held=held, **model)
    assert plan.refused == []
    assert plan.text.count("*RIGID BODY") == 1
    assert "0.087266463" in plan.text
    # 회전이 모두 0 이면 함께 돌 것이 없다 — 전처럼 파트마다 따로.
    slide = _turn("둘 다", cs="global", components=(0.0, 0.0, 1.0), rotations=(0.0,) * 3)
    plan = _static(condition_model.Conditions(constraints=[slide]), held=held, **model)
    assert plan.text.count("*RIGID BODY") == 2
    # 자유로운 성분이 있으면 원격점 하나를 따라 함께 간다(Ansys 와 같은 규칙).
    loose = _turn("둘 다", cs="global", components=(0.0, 0.0, None), rotations=(0.0,) * 3)
    plan = _static(condition_model.Conditions(constraints=[loose]), held=held, **model)
    assert plan.text.count("*RIGID BODY") == 1


def test_합친_강체의_두_구속은_반력을_가르지_않는다() -> None:
    model = _apart()
    model["rigid"] = [deck.join_rigid(*model["rigid"])]
    fixed = [
        condition_model.Constraint(name=one, kind="fixed_support", region=one)
        for one in ("아래", "위")
    ]
    plan = _static(
        condition_model.Conditions(
            constraints=fixed,
            loads=[PUSH],
        ),
        held={"아래": {1, 2, 3}, "위": {5, 6, 7}},
        **PUSHED,
        **model,
    )
    assert plan.refused == []
    assert plan.reaction_sets == {}
    assert "가를 수 없어" in " ".join(one.why for one in plan.skipped)


# --- 강체 면의 하중 ----------------------------------------------------------------


@pytest.mark.parametrize("large", [False, True])
def test_강체_면의_큰_변형_모멘트는_그_강체의_회전_절점에_건다(
    large: bool, tmp_path: Path
) -> None:
    """면을 다시 강체로 묶으면 절점이 두 번 묶인다."""
    rigid = _rigid("지그")
    plan = _static(
        condition_model.Conditions(
            constraints=[FIXED],
            loads=[
                condition_model.Load(
                    name="비틂", kind="moment", region="끝", magnitude=0.1, direction=(0, 0, 1)
                )
            ],
        ),
        held={"바닥": {1}},
        loads={"끝": {2, 4, 5}},
        load_areas={"끝": {2: 20.0, 4: 15.0, 5: 15.0}},
        rigid=rigid,
        large_deflection=large,
    )
    assert plan.refused == []
    assert plan.text.count("*RIGID BODY") == 1
    assert ("\n7, 3, 0.1\n" in plan.text) is large
    if large:
        assert deck.RIGID_PART_NOTE in [one.why for one in plan.skipped]
    # 풀다 실패하면 40° 한계를 까닭으로 붙인다 — 그 덱일 때만.
    (tmp_path / "model.inp").write_text(plan.text, encoding="utf-8")
    assert ("약 40°" in _moment_hint(tmp_path)) is large


# --- 강체끼리의 본딩 --------------------------------------------------------------


def _sheet(offset: int, z: float) -> tuple[dict[int, tuple[float, float, float]], Any]:
    nodes = {
        offset + 1: (0.0, 0.0, z),
        offset + 2: (10.0, 0.0, z),
        offset + 3: (0.0, 10.0, z),
    }
    return nodes, [(offset + 1, offset + 2, offset + 3)]


@pytest.mark.parametrize(("gap", "joined"), [(0.1, True), (5.0, False)])
def test_본딩한_강체는_맞닿았을_때만_합친다(gap: float, joined: bool) -> None:
    low, under = _sheet(0, 0.0)
    high, over = _sheet(10, gap)
    mesh = SimpleNamespace(
        nodes={**low, **high},
        face_nodes={1: set(low), 2: set(high)},
        face_triangles={1: under, 2: over},
    )
    made = bonding.Bonding(
        rigid=[
            deck.RigidBody("가", "RIGID1", frozenset(low), 21, 22, (0.0, 0.0, 0.0)),
            deck.RigidBody("나", "RIGID2", frozenset(high), 23, 24, (0.0, 0.0, 2.0)),
        ]
    )
    pair = condition_model.Contact(name="붙임", kind="bonded", source="위", target="아래")
    bonding._join_bonded([pair], {"위": [1], "아래": [2]}, mesh, made, 2.0, 1.0, 0.1)
    assert (made.handled == {"붙임"}) is joined
    if joined:
        (one,) = made.rigid
        assert (one.part, one.name, one.ref, one.joined) == ("가 · 나", "RIGID1", 21, True)
        assert one.nodes == set(low) | set(high)
    else:
        assert len(made.rigid) == 2


# --- 본딩과 겹친 기운 구속 ----------------------------------------------------------


@pytest.mark.parametrize("both", [False, True])
def test_본딩의_종_절점을_기운_축으로_쥐어도_묶음을_잃지_않는다(both: bool) -> None:
    """종 절점 하나의 식 셋 중 하나는 자리가 없다 — 주 면의 자유도로 돌려 쓴다. 주 면도 같은
    구속을 받으면(두 파트에 걸친 옆면) 저절로 맞아 돌릴 것이 없다."""
    nodes, elements = _master()
    nodes[201] = (1.0, 1.0, -0.06)
    held = [201, *(elements[101] if both else [])]
    rows = "".join(f"2\n{one}, 3, 1.0, {one}, 1, 1.0\n" for one in held)
    pair = deck.Lever("붙임", "BOND1", frozenset({201}), [(101, "P1")], 0.1)
    made = lever.apply(_deck(nodes, "*EQUATION\n" + rows), nodes, elements, [pair])
    assert made.lost == set() and made.overlaps == 0
    assert made.turned == (0 if both else 1)
