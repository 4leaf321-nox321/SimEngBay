"""강체 파트의 면에 건 하중 · 강체끼리의 본딩 — Ansys 없이 보는 셈(`mechanical.build`). 풀이는
`tests/ansys/test_rigid_prestress_ansys.py` 가 본다."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from app.core.conditions import Constraint, Contact, Frame, Load
from app.core.mechanical.build import (
    LEAD_NAME,
    UPSTREAM_NAME,
    _rigid_pair_problem,
    _Ties,
    group_center,
    moves_together,
    rigid_load_problem,
    rigid_resultant,
)
from app.core.regions import FaceRecord
from app.core.solve import mapdl
from app.core.stages import StageFailure

DOWN = (0.0, 0.0, -1.0)


def _face(number: int, x: float, area: float, **change: Any) -> FaceRecord:
    values: dict[str, Any] = {"surface": "GeoSurfaceTypePlane", "normal": DOWN, **change}
    return FaceRecord(id=number, centroid=(x, 0.0, 5.0), area=area, **values)


def _problem(load: Load, faces: list[FaceRecord], **change: Any) -> str:
    given: dict[str, Any] = {"recipe_static": True, "large_deflection": False, **change}
    return rigid_load_problem(load, faces, **given)


def test_힘은_넓이_중심에_압력은_합력으로_선다() -> None:
    faces = [_face(1, 0.0, 100.0), _face(2, 40.0, 300.0)]
    force = Load(name="힘", kind="force", magnitude=10.0, unit="N", direction=(1, 0, 0))
    assert rigid_resultant(force, faces) == (force, (30.0, 0.0, 5.0))
    pressure = Load(name="압력", kind="pressure", magnitude=0.5, unit="MPa")
    got, spot = rigid_resultant(pressure, faces)
    assert (got.kind, got.unit) == ("force", "N")
    assert got.magnitude == pytest.approx(200.0)
    assert got.direction == (0.0, 0.0, 1.0) and spot == (30.0, 0.0, 5.0)
    pascal = Load(name="압력", kind="pressure", magnitude=0.5e6, unit="Pa")
    assert rigid_resultant(pascal, faces)[0].magnitude == pytest.approx(200.0)


def test_합력으로_못_옮기는_것은_까닭과_막는다() -> None:
    flat = [_face(1, 0.0, 100.0)]
    pressure = Load(name="압력", kind="pressure", magnitude=1.0, unit="MPa")
    force = Load(name="힘", kind="force", magnitude=1.0, unit="N", direction=(1, 0, 0))
    assert _problem(pressure, flat) == "" and _problem(force, flat) == ""
    round_face = [_face(1, 0.0, 100.0, radius=4.0, surface="GeoSurfaceTypeCylinder")]
    assert "평면에만" in _problem(pressure, round_face)
    assert _problem(force, round_face) == ""
    corner = [*flat, _face(2, 0.0, 50.0, normal=(1.0, 0.0, 0.0))]
    assert "평면에만" in _problem(pressure, corner)
    assert "큰 변형" in _problem(pressure, flat, large_deflection=True)
    assert "흔드는" in _problem(force, flat, recipe_static=False)
    bearing = Load(name="핀", kind="bearing", magnitude=1.0, unit="N", direction=(1, 0, 0))
    assert "힘 · 압력 · 모멘트만" in _problem(bearing, flat)


def test_강체끼리는_본딩만_하나씩_묶는다() -> None:
    bonded = Contact(name="가", kind="bonded", source="가", target="나")
    sliding = Contact(name="나", kind="frictional", source="가", target="나", friction=0.2)
    assert _rigid_pair_problem(bonded, {1}, {2}) == ""
    assert "본딩만" in _rigid_pair_problem(sliding, {1}, {2})
    assert "나눠" in _rigid_pair_problem(bonded, {1, 3}, {2})
    ties = _Ties()
    assert ties.join(1, 2) and ties.join(2, 3)
    assert not ties.join(3, 1), "이미 한 덩이다 — 또 묶으면 중복 구속이다"


def test_랜덤의_선응력은_덱_셋을_정적_모달_랜덤_차례로_푼다(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ran: list[tuple[str, str]] = []

    def deck(_work: Path, dat: Path, *, output_name: str, **_rest: Any) -> str:
        ran.append((dat.name, output_name))
        return ""

    monkeypatch.setattr(mapdl, "_run_deck", deck)
    monkeypatch.setattr(mapdl, "executable", lambda *_: tmp_path / "없는-솔버")
    for name in (LEAD_NAME, UPSTREAM_NAME, "model.dat"):
        (tmp_path / name).write_text("", encoding="utf-8")
    with pytest.raises(StageFailure, match="솔버 실행 파일이 없습니다"):
        mapdl.solve(tmp_path)
    assert ran == [("lead.dat", "lead.out"), ("upstream.dat", "upstream.out")]


def test_강체_여럿에_걸친_원격_변위는_따로_걸어도_같을_때만_따로_건다() -> None:
    def hold(moves: Any, turns: Any, location: str = "centroid") -> bool:
        return moves_together(
            Constraint(
                "가", "remote_displacement", "면", "축", moves, turns, location=location
            )
        )

    fixed = (0.0, 0.0, 0.0)
    # 굽힘 시험의 노즈 · 롤러 — 다 정해졌고 회전이 0 이면 전처럼 따로 건다.
    assert not hold((0.0, 0.0, -3.0), fixed)
    assert hold(fixed, (0.0, 0.0, 5.0))
    assert not hold(fixed, (0.0, 0.0, 5.0), "cs_origin")
    assert hold(fixed, (0.0, 0.0, None), "cs_origin")
    assert hold((None, 0.0, 0.0), fixed)
    assert not moves_together(Constraint("가", "fixed_support", "면"))


def test_그룹의_중심은_고른_좌표계의_좌표로_적는다() -> None:
    faces = [_face(1, -50.0, 100.0), _face(2, 50.0, 300.0)]
    assert group_center(faces, None, 1.0) == (25.0, 0.0, 5.0)
    turned = Frame("축", (0.02, 0.0, 0.0), (0.0, 1.0, 0.0), (-1.0, 0.0, 0.0), (0.0, 0.0, 1.0))
    assert group_center(faces, turned, 1e3) == pytest.approx((0.0, -5.0, 5.0))
