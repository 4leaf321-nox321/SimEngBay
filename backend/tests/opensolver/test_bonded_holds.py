"""**본딩한 면에 걸린 구속**(CalculiX, 2026-12-25) — 전에는 셋이 말없이 틀렸다.

- 접합면을 당기거나 고정하면 그 방향의 본딩이 빠져 상대 파트가 떨어졌다(반력 322 N 자리에서
  0, 힘이 걸리면 1e13 mm).
- 접합선을 가로지르는 옆면(대칭면)을 막으면 그 자리의 주 면을 빼서 이음이 물러졌다(반력
  1000 → 944 N, 응력 10 → 19.5 MPa).
- 접합면에 닿은 구속의 반력에 상대 파트가 준 힘이 없거나 엉뚱한 축의 힘이 섞였다.

두 토막 막대(10 x 10, E 2000 MPa, 포아송비 0)라 답은 손셈이다. 요소 면은 접합면에서 맞지
않는다.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from tests.opensolver.test_rigid_constraints import (
    AREA,
    FIXED,
    E,
    _face,
    _held,
    _solve,
    _stack,
    ready,
)

pytestmark = pytest.mark.opensolver

__all__ = ["ready"]
PARTS = {"막대": (0.0, 31.0), "윗막대": (31.0, 60.0)}
BOND = [{"name": "붙임", "type": "bonded", "source": "막대 위", "target": "윗막대 아래"}]


def _force(on: str, newton: float, direction: list[float]) -> dict[str, Any]:
    return {
        "name": f"힘 {on}",
        "type": "force",
        "on": on,
        "magnitude": newton,
        "unit": "N",
        "direction": direction,
    }


@pytest.fixture(params=["lever", "tie"])
def mode(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> str:
    monkeypatch.setenv("CALCULIX_BONDING", request.param)
    return str(request.param)


@pytest.mark.parametrize("on", ["막대 위", "윗막대 아래"])
def test_접합면을_당기면_두_파트가_함께_간다(
    ready: None, tmp_path: Path, mode: str, on: str
) -> None:
    """바닥을 잡고 접합면을 0.05 mm 당긴다 — 아래 토막이 EA δ/L 로 버티고 위는 따라간다."""
    _stack(tmp_path, PARTS, constraints=[FIXED, _held("당김", on, z=0.05)], contacts=BOND)
    _, result = _solve(tmp_path)
    pull = E * AREA * 0.05 / 31
    assert result["reactions"][on] == pytest.approx([0, 0, pull], abs=0.1)
    assert result["reactions"]["막대 아래"] == pytest.approx([0, 0, -pull], abs=0.1)
    assert _face(tmp_path, 60)[2] == pytest.approx(0.05, rel=1e-4)


@pytest.mark.parametrize("kind", ["fixed_support", "remote_displacement"])
@pytest.mark.parametrize("on", ["막대 위", "윗막대 아래"])
def test_접합면을_고정하면_두_토막이_다_매달린다(
    ready: None, tmp_path: Path, on: str, kind: str
) -> None:
    """접합면을 고정하고 위를 1000 N · 아래를 500 N 으로 당긴다 — 위 토막은 FL/EA 늘어나고
    반력은 둘의 합(-500 N)이다. 전에는 상대 토막이 날아갔다."""
    still = dict.fromkeys(("x", "y", "z", "rx", "ry", "rz"), 0)
    parts = {} if kind == "fixed_support" else {"behavior": "rigid", **still}
    _stack(
        tmp_path,
        PARTS,
        constraints=[_held("잡음", on, kind, **parts)],
        loads=[_force("윗막대 위", 1000, [0, 0, 1]), _force("막대 아래", 500, [0, 0, -1])],
        contacts=BOND,
    )
    _, result = _solve(tmp_path)
    assert result["reactions"][on] == pytest.approx([0, 0, -500], abs=0.5)
    assert _face(tmp_path, 60)[2] == pytest.approx(1000 * 29 / (E * AREA), rel=0.01)
    assert _face(tmp_path, 0)[2] == pytest.approx(-500 * 31 / (E * AREA), rel=0.01)


def test_대칭면이_접합선을_가로질러도_이음이_무르지_않다(
    ready: None, tmp_path: Path, mode: str
) -> None:
    """두 토막의 옆면을 막고 위를 0.3 mm 당긴다 — 어디나 σ = 10 MPa, 반력 1000 N."""
    _stack(
        tmp_path,
        PARTS,
        constraints=[
            _held("바닥", "막대 아래", y=0, z=0),
            _held("옆1", "막대 옆", x=0),
            _held("옆2", "윗막대 옆", x=0),
            _held("당김", "윗막대 위", z=0.3),
        ],
        contacts=BOND,
    )
    _, result = _solve(tmp_path)
    assert result["max_von_mises"] == pytest.approx(10.0, rel=1e-3)
    forces = result["reactions"]
    assert forces["막대 아래"] == pytest.approx([0, 0, -1000], abs=0.1)
    assert forces["윗막대 위"] == pytest.approx([0, 0, 1000], abs=0.1)
    for side in ("막대 옆", "윗막대 옆"):
        assert forces[side] == pytest.approx([0, 0, 0], abs=0.1)


def test_접합선을_가로지른_고정면의_반력은_건_힘과_평형이다(
    ready: None, tmp_path: Path
) -> None:
    """옆면을 두 토막 다 고정하고 비스듬히 민다 — 접합선의 절점은 상대 토막의 힘도 받친다."""
    _stack(
        tmp_path,
        PARTS,
        constraints=[
            _held("옆1", "막대 옆", "fixed_support"),
            _held("옆2", "윗막대 옆", "fixed_support"),
        ],
        # 접합면에도 건다 — 식의 종속 절점에 직접 걸린 힘의 몫이다.
        loads=[
            _force("윗막대 위", 100, [0, 0.6, 0.8]),
            _force("윗막대 아래", 50, [1, 0, 0]),
            _force("막대 위", 30, [0, 0, -1]),
        ],
        contacts=BOND,
    )
    _, result = _solve(tmp_path)
    both = [sum(one) for one in zip(*result["reactions"].values(), strict=True)]
    assert both == pytest.approx([-50, -60, 30 - 80], abs=0.05)
