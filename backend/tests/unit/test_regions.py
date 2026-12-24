"""영역 매칭 — **진짜 형상과 진짜 Mechanical 면 데이터로.**

`tests/fixtures/topology/*.json` 은 CompCore 가 제 코드로 쓴 것이고,
`tests/fixtures/mechanical/*.faces.json` 은 임베디드 Mechanical 이 그 STEP 에서 낸 값이다.
손으로 지어낸 값으로 시험하면 **우리가 상상한 CAD 와 우리가 상상한 Mechanical** 만 맞춰 보게
된다 — 정작 둘이 어긋나는 자리는 그런 값에 없다.
"""

from __future__ import annotations

import json
import math
from dataclasses import replace
from pathlib import Path
from typing import Any

from app.core.regions import EdgeRecord, FaceRecord, match_regions

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"


def _topology(name: str) -> dict[str, Any]:
    loaded: dict[str, Any] = json.loads(
        (FIXTURES / "topology" / f"{name}.topology.json").read_text(encoding="utf-8")
    )
    return loaded


def _faces(name: str) -> list[FaceRecord]:
    rows = json.loads(
        (FIXTURES / "mechanical" / f"{name}.faces.json").read_text(encoding="utf-8")
    )
    return [
        FaceRecord(
            id=row["id"],
            centroid=tuple(row["centroid"]),
            area=row["area"],
            surface=row.get("surface", ""),
            normal=tuple(row["normal"]) if row.get("normal") else None,
            radius=row.get("radius"),
        )
        for row in rows
    ]


def test_바닥면과_볼트_구멍_넷을_찾는다() -> None:
    found = match_regions(_topology("plate_holes"), _faces("plate_holes"))
    assert found.ok, [f.reason for f in found.failures]
    assert len(found.faces["fixed_base"]) == 1
    assert len(found.faces["bolt_holes"]) == 4
    # 같은 면을 두 영역이 나눠 갖지 않는다.
    assert len(set(found.faces["fixed_base"]) & set(found.faces["bolt_holes"])) == 0


def test_모서리에_걸친_반쪽_구멍도_찾는다() -> None:
    """**이것이 이 모듈의 어려운 부분이다.** 잘린 원통면에서 CAD 는 경계상자 중심을,
    Mechanical 은 넓이 무게중심을 내므로 두 점이 0.8mm 어긋난다(실측) — 평면에 쓰는 좁은
    허용오차로 재면 구멍이 통째로 안 잡힌다."""
    topology = _topology("plate_halfholes")
    found = match_regions(topology, _faces("plate_halfholes"))
    assert found.ok, [f.reason for f in found.failures]
    assert len(found.faces["bolt_holes"]) == 2

    # 반쪽 구멍(r=6)이 가운데 구멍(r=4.25)으로 잘못 붙지 않았는가 — 반지름이 가른다.
    half = next(one for one in topology["regions"]["bolt_holes"] if one["radius"] == 6.0)
    matched = {face.id: face for face in _faces("plate_halfholes")}
    picked = [matched[i] for i in found.faces["bolt_holes"]]
    assert any(abs((one.radius or 0) - half["radius"]) < 0.01 for one in picked)


def test_두께를_훑어도_같은_개수가_풀린다() -> None:
    """**이 모듈이 있는 이유.** DOE 는 치수를 바꿔 형상을 여러 벌 만든다 — 면 번호로 적었으면
    두께 하나 바꾸는 순간 다른 면을 가리켰을 것이다."""
    for thickness in (6, 12, 20):
        name = f"plate_t{thickness}"
        found = match_regions(_topology(name), _faces(name))
        assert found.ok, (name, [f.reason for f in found.failures])
        assert len(found.faces["fixed_base"]) == 1, name
        assert len(found.faces["bolt_holes"]) == 4, name


def test_필요한_영역만_푼다() -> None:
    """스펙이 쓰지도 않는 영역이 안 풀렸다고 해석을 막을 이유는 없다."""
    found = match_regions(
        _topology("plate_holes"), _faces("plate_holes"), wanted_regions=["fixed_base"]
    )
    assert found.ok
    assert set(found.faces) == {"fixed_base"}


def test_못_찾으면_가장_가까웠던_후보를_적는다() -> None:
    """허용오차를 늘릴지 형상을 볼지는 **얼마나 떨어졌나**로 갈린다.

    「못 찾음」 만 적으면 다음 사람이 할 수 있는 일이 없다.
    """
    topology = _topology("plate_holes")
    topology["regions"]["fixed_base"][0]["centroid"] = [0.0, 0.0, -500.0]
    found = match_regions(topology, _faces("plate_holes"))
    assert not found.ok
    failure = found.failures[0]
    assert failure.region == "fixed_base"
    assert failure.nearest is not None
    assert failure.nearest["distance"] > 100
    assert "떨어져" in failure.reason


def test_CAD_가_못_푼_이름은_그대로_실패한다() -> None:
    """**조용히 빼지 않는다.** 구속 없는 해석이 끝까지 돌면 0 Hz 여섯 개를 달고 나오고,
    사람은 그것을 「해석이 됐다」 로 읽는다."""
    topology = _topology("plate_holes")
    topology["unresolved"] = ["fixed_base"]
    found = match_regions(topology, _faces("plate_holes"), wanted_regions=["fixed_base"])
    assert not found.ok
    assert "unresolved" in found.failures[0].reason


def test_없는_영역을_달라고_하면_실패한다() -> None:
    found = match_regions(
        _topology("plate_holes"), _faces("plate_holes"), wanted_regions=["load_face"]
    )
    assert not found.ok
    assert "없는 영역" in found.failures[0].reason


def test_면이_아닌_선택_그룹은_그렇다고_말한다() -> None:
    """CAD 의 선택 그룹은 **면 · 엣지 · 점 · 바디**를 담을 수 있다(CompCore 3장). 지문의 모양이
    종류마다 달라서, 엣지 그룹은 `midpoint` · `length` 로 온다.

    그대로 면 매칭에 넣으면 「중심 좌표가 없습니다」 가 나가고 **사람은 CAD 가 면을 잘못 냈다고
    읽는다.** 무엇이 왔는지를 말해야 다음에 할 일을 안다(그쪽에서 면 그룹으로 다시 고르는 것).
    """
    topology = _topology("plate_holes")
    topology["regions"]["윗면_모서리"] = [{"midpoint": [0, 0, 5], "length": 60.0}]
    found = match_regions(topology, _faces("plate_holes"), wanted_regions=["윗면_모서리"])
    assert not found.ok
    assert "엣지" in found.failures[0].reason and "면 그룹만" in found.failures[0].reason

    topology["regions"]["측정점"] = [{"point": [60, 0, 12], "edges": 3}]
    found = match_regions(topology, _faces("plate_holes"), wanted_regions=["측정점"])
    assert not found.ok
    assert "점(vertex)" in found.failures[0].reason


def test_점_그룹은_면으로_짝짓지_않고_그_이유를_말한다() -> None:
    """CAD 의 선택 그룹은 면 · 엣지 · **점**을 담는다 — 점 지문에는 `centroid` 가 없다.

    `조건_측면가진`(CompCore 4e2f39a)의 `측정점` 은 기둥 끝 꼭짓점 하나이고 지문이
    `{"point": [5, 5, 90]}` 뿐이다. 매처가 그것을 면으로 다루면 **`centroid` 로 KeyError** 가
    나고, 그 사고는 「CAD 가 면을 잘못 냈다」 처럼 보인다. 종류를 말하고 넘어가야 한다.
    """
    payload = json.loads(
        (FIXTURES / "doe" / "조건_측면가진" / "points" / "p0001.json").read_text(
            encoding="utf-8"
        )
    )

    found = match_regions(payload, _faces("plate_holes"), wanted_regions=["측정점"])

    assert found.faces == {}
    assert len(found.failures) == 1
    assert "점(vertex)" in found.failures[0].reason


def test_조립의_지문은_그_파트의_면만_집는다() -> None:
    """구멍에 같은 지름의 핀이 끼면 구멍면과 핀 옆면이 중심 · 반지름 · 축까지 같다 — 파트를 안
    보면 「구멍면」 자리에 핀 옆면을 집는다(2026-10-08, CompCore 핀 베어링 D5961: 접촉의 양쪽이
    다 강체 핀이 되어 「강체끼리의 접촉」 으로 막혔다)."""
    pin = FaceRecord(
        id=1, centroid=(0.0, 0.0, 5.0), area=200.0, surface="cylinder", radius=3.0, body="핀"
    )
    hole = FaceRecord(
        id=2, centroid=(0.0, 0.0, 5.0), area=200.0, surface="cylinder", radius=3.0, body="시편"
    )
    topology = {
        "regions": {
            "구멍면": [{"centroid": [0, 0, 5], "radius": 3.0, "area": 200.0, "body": "시편"}],
            "핀 옆면": [{"centroid": [0, 0, 5], "radius": 3.0, "area": 200.0, "body": "핀"}],
        }
    }
    found = match_regions(topology, [pin, hole])
    assert found.ok
    assert found.faces == {"구멍면": [2], "핀 옆면": [1]}
    # 파트를 모르는 면(메시에서 되찾은 CalculiX 의 면)은 자리로만 고른다 — 전과 같다.
    unknown = [FaceRecord(id=3, centroid=(0.0, 0.0, 5.0), area=200.0, radius=3.0)]
    assert match_regions(topology, unknown, wanted_regions=["구멍면"]).faces == {"구멍면": [3]}
    # 파트 이름은 앞뒤 공백까지 받은 그대로다(CompCore v0.30.0) — 지문의 `body` 만 지우면
    # 「다른 파트의 면」 으로 막힌다.
    spaced = replace(hole, body=" 시편 (A'급).")
    topology["regions"]["구멍면"][0]["body"] = " 시편 (A'급)."
    found = match_regions(topology, [pin, spaced])
    assert found.ok and found.faces == {"구멍면": [2], "핀 옆면": [1]}


def test_반지름_없는_곡면은_축으로_곡면인_줄_알고_중심으로_좁게_본다() -> None:
    """원뿔 · 토러스 지문에는 반지름이 없다. CompCore faeede1 부터 `axis` 가 실리고 중심이 넓이
    무게중심이라(원뿔대 R10 → 5, 높이 20 은 z -1.111), Mechanical 의 곡면 중심과 그대로 맞는다.
    축이 없는 옛 지문은 전처럼 평면으로만 짝짓는다."""
    cone = FaceRecord(
        id=1, centroid=(0.0, 0.0, -1.111), area=530.0, surface="GeoSurfaceTypeCone"
    )
    side = FaceRecord(id=2, centroid=(0.0, 0.0, 5.0), area=530.0, surface="GeoSurfaceTypeCone")
    wanted = {"centroid": [0.0, 0.0, -1.111], "area": 530.0, "axis": [0.0, 0.0, 1.0]}
    found = match_regions({"regions": {"원뿔": [wanted]}}, [side, cone])
    assert found.faces == {"원뿔": [1]}
    old = {"centroid": [0.0, 0.0, -1.111], "area": 530.0}
    found = match_regions({"regions": {"원뿔": [old]}}, [cone])
    assert found.failures[0].reason == "평면이 아닙니다"
    # 메시에서 되맞춘 축이 있으면 축도 본다.
    tilted = FaceRecord(
        id=3, centroid=(0.0, 0.0, -1.111), area=530.0, surface="cone", axis=(1, 0, 0)
    )
    found = match_regions({"regions": {"원뿔": [wanted]}}, [tilted])
    assert found.failures[0].reason == "축이 90도 틀어져 있습니다"


# --- 모서리(쉘의 두께 쪽 면 · 엣지 그룹) -------------------------------------------


def _line(
    number: int, a: tuple[float, ...], b: tuple[float, ...], body: str = ""
) -> EdgeRecord:
    middle = tuple((p + q) / 2 for p, q in zip(a, b, strict=True))
    return EdgeRecord(number, middle, math.dist(a, b), (a, b), body=body)  # type: ignore[arg-type]


#: 100 x 20 판의 네 모서리 — 긴 옆이 둘로 갈렸다(물림 띠의 경계).
PLATE = [
    _line(1, (0, 0, 0), (0, 20, 0)),
    _line(2, (100, 0, 0), (100, 20, 0)),
    _line(3, (0, 0, 0), (10, 0, 0)),
    _line(4, (10, 0, 0), (100, 0, 0)),
]


def _edge_region(*rows: dict[str, Any]) -> dict[str, Any]:
    return {
        "bodies": [{"name": "판", "bbox": [[0, 0, 0], [100, 20, 0]]}],
        "regions": {"옆": list(rows)},
    }


def test_모서리를_중점과_길이로_짝짓는다() -> None:
    """한 면이 모서리 여럿으로 나뉘면 지문도 그만큼 온다. 같은 지문이 두 번 오면(판의 윗면
    모서리와 아랫면 모서리 — 중간면에서는 하나다) 한 번만 센다."""
    rows = [{"midpoint": [5, 0, 0], "length": 10}, {"midpoint": [55, 0, 0], "length": 90}]
    found = match_regions(_edge_region(*rows, dict(rows[0])), [], edges=PLATE)
    assert found.ok and found.edges == {"옆": [3, 4]} and found.faces == {}
    # 모서리를 안 준 자리(접촉 · 볼트)는 전처럼 막는다.
    assert "면 그룹만" in match_regions(_edge_region(*rows), []).failures[0].reason


def test_못_찾은_모서리는_까닭을_말한다() -> None:
    def why(row: dict[str, Any], edges: list[EdgeRecord] = PLATE) -> str:
        found = match_regions(_edge_region(row), [], edges=edges)
        assert found.edges == {}
        return found.failures[0].reason

    # 갈리기 전의 모서리 — 중점은 이웃과 45 mm 떨어지고 길이도 다르다.
    assert "떨어져 있습니다" in why({"midpoint": [50, 0, 0], "length": 100})
    assert "길이가" in why({"midpoint": [0, 10, 0], "length": 30})
    # 짧은 모서리는 길이의 1/4 안에서만 — 0.4 mm 옆의 이웃으로 새지 않는다.
    tiny = [_line(9, (0, 0.4, 0), (1, 0.4, 0))]
    assert "한계 0.25" in why({"midpoint": [0.5, 0, 0], "length": 1}, tiny)
    # 모서리와 면이 섞인 그룹.
    mixed = _edge_region({"midpoint": [0, 10, 0], "length": 20}, {"centroid": [0, 0, 0]})
    assert "섞여" in match_regions(mixed, [], edges=PLATE).failures[0].reason


def test_자리가_같은_모서리_둘은_파트로_가르고_못_가르면_멈춘다() -> None:
    """맞닿은 두 판의 모서리는 중점 · 길이가 같다 — 아무거나 고르면 다른 판을 잡는다."""
    row = {"midpoint": [0, 10, 0], "length": 20}
    named = [
        _line(1, (0, 0, 0), (0, 20, 0), "윗판"),
        _line(2, (0, 0, 0), (0, 20, 0), "아랫판"),
    ]
    found = match_regions(_edge_region({**row, "body": "아랫판"}), [], edges=named)
    assert found.edges == {"옆": [2]}
    unnamed = [replace(one, body="") for one in named]
    stuck = match_regions(_edge_region(row), [], edges=unnamed)
    assert not stuck.ok and "2개라 가를 수 없습니다" in stuck.failures[0].reason
    # 요소 크기는 둘 다 받아도 된다.
    both = match_regions(_edge_region(row), [], edges=unnamed, coincident_edges=True)
    assert both.edges == {"옆": [1, 2]}


def test_구멍_둘레는_이음매가_달라도_찾는다() -> None:
    """닫힌 모서리의 중점은 이음매의 맞은편이라 읽는 쪽마다 다를 수 있다 — 선 위에 있으면 된다.
    반지름이 다른 동심원은 다른 모서리다."""

    def circle(number: int, r: float, count: int) -> EdgeRecord:
        points = tuple(
            (
                10 + r * math.cos(k * math.tau / count),
                10 + r * math.sin(k * math.tau / count),
                0.0,
            )
            for k in range(count + 1)
        )
        return EdgeRecord(number, points[count // 2], math.tau * r, points)

    row = {"midpoint": [10, 14, 0], "length": 25.133, "radius": 4.0}
    # 여섯 칸으로 성기게 나눈 원 — 현이 호에서 0.54 mm 안으로 들어온다.
    for count in (6, 64):
        found = match_regions(
            _edge_region(row), [], edges=[circle(1, 4.0, count), circle(2, 4.6, count)]
        )
        assert found.edges == {"옆": [1]}, count
