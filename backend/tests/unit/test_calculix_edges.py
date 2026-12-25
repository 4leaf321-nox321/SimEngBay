"""모서리의 메시 쪽 셈 — 중점 · 길이 · 일관 하중 · 고정 지지의 회전. 솔버 없이 본다."""

from __future__ import annotations

from pathlib import Path

import pytest

from app.core import conditions
from app.core.calculix import deck
from app.core.calculix.mesh import Mesh, _edges, _geo, demote, line_shares

NODES = {
    1: (0.0, 0.0, 0.0),
    2: (4.0, 0.0, 0.0),
    3: (10.0, 0.0, 0.0),
    4: (2.0, 0.0, 0.0),
    5: (7.0, 0.0, 0.0),
    6: (0.0, 5.0, 0.0),
    7: (2.0, 2.5, 0.0),
    8: (0.0, 2.5, 0.0),
}
#: 선 1 을 두 요소로 — 둘째는 거꾸로 적혔다(차례 · 방향에 기대지 않는다).
SECOND = [(8, 1, [3, 2, 5]), (8, 1, [1, 2, 4])]


def _mesh(elements: list[tuple[int, int, list[int]]]) -> Mesh:
    edges, rings = _edges(NODES, elements)
    return Mesh(
        nodes=NODES,
        solids={},
        faces=[],
        bodies=[],
        face_nodes={1: {1, 2, 6, 4, 7, 8}},
        triangles=[],
        face_triangles={},
        face_rings={},
        second_order=True,
        shells={1: [(1, [1, 2, 6, 4, 7, 8])]},
        edges=edges,
        edge_rings=rings,
    )


def test_모서리의_길이와_중점을_요소_차례와_상관없이_잰다() -> None:
    (edge,) = _mesh(SECOND).edges
    assert edge.length == pytest.approx(10) and edge.midpoint == pytest.approx((5, 0, 0))
    assert edge.straight and len(edge.points) == 5


def test_모서리_힘은_일관_하중으로_나눈다() -> None:
    """2차 요소는 1/6 · 4/6 · 1/6, 1차는 1/2 씩 — 요소 길이 4 · 6 mm."""
    shares = line_shares(_mesh(SECOND), [1])
    assert shares == pytest.approx({1: 4 / 6, 4: 16 / 6, 2: 10 / 6, 5: 24 / 6, 3: 6 / 6})
    linear = line_shares(_mesh([(1, 1, [1, 2]), (1, 1, [2, 3])]), [1])
    assert linear == pytest.approx({1: 2, 2: 5, 3: 3})


def test_쉘을_1차로_낮추면_모서리의_가운데_절점도_빠진다() -> None:
    """빠지지 않으면 덱에 없는 절점에 하중 · 구속을 건다."""
    lowered = demote(_mesh([(8, 1, [1, 2, 4])]), set(), {1})
    assert lowered.edge_rings == {1: [[1, 2]]}
    assert line_shares(lowered, [1]) == pytest.approx({1: 2, 2: 2})


def test_쉘_모서리의_고정_지지만_회전을_묶는다() -> None:
    """이동만 묶으면 경첩이라 판이 돈다(외팔보가 1.3e8 mm 로 끝까지 풀렸다). 면의 고정 지지는
    전과 같은 줄이다."""
    rule = conditions.Constraint(name="고정", kind="fixed_support", region="끝")
    for edged, rows in ((frozenset({"끝"}), 2), (frozenset(), 1)):
        given = conditions.Conditions(constraints=[rule], shell_edges=edged)
        lines = deck._holds({"끝": {1, 2}}, given, deck.Plan(), nodes=NODES)
        assert [one for one in lines if one.startswith("HOLD0, ")] == [
            "HOLD0, 1, 3, 0.0",
            "HOLD0, 4, 6, 0.0",
        ][:rows]


def test_모서리_크기는_면_크기_뒤에_준다() -> None:
    text = _geo(Path("/x.step"), 4.0, True, {7: 2.0}, edge_sizes={3: 0.5})
    assert text.index("Surface{7}") < text.index("MeshSize{ PointsOf{ Curve{3}; } } = 0.5;")
    # 전역의 1/4(1 mm) 아래로도 내려간다.
    assert "Mesh.MeshSizeMin = 0.125;" in text
    # 모서리 힌트가 없으면 전과 같다.
    assert "Mesh.MeshSizeMin = 1;" in _geo(Path("/x.step"), 4.0, True, {7: 2.0})
