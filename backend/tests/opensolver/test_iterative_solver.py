"""**메모리가 모자랄 때의 반복 솔버가 직접 솔버와 같은 답을 내나**(CalculiX, 2026-12-25).

ccx 의 켤레 기울기는 큰 힘에 견준 잔차로 멈춘다 — 길이 방향으로 당기며 옆으로도 밀면 무른 옆
방향이 통째로 틀린 채 「수렴」 으로 끝났다. 옆 처짐 0.0575 mm 가 -0.0025 mm 였고 바닥의 옆
반력 -5 N 이 -3.17 N 이었다. 본딩의 구속식과 상관없이 한 덩어리 막대도 같았다. 이제 잔차를
다시 풀어 좁힌다(`solve.REFINED`).
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from tests.opensolver.test_rigid_constraints import FIXED, _face, _held, _solve, _stack, ready

pytestmark = pytest.mark.opensolver

__all__ = ["ready"]
BOND = [{"name": "붙임", "type": "bonded", "source": "막대 위", "target": "윗막대 아래"}]
WHOLE: dict[str, Any] = {"parts": {"막대": (0.0, 60.0)}, "top": "막대 위", "contacts": []}
BONDED: dict[str, Any] = {
    "parts": {"막대": (0.0, 31.0), "윗막대": (31.0, 60.0)},
    "top": "윗막대 위",
    "contacts": BOND,
}


@pytest.mark.parametrize("model", [WHOLE, BONDED], ids=["한덩어리", "본딩"])
def test_당기며_옆으로_민_막대를_직접_솔버와_같게_푼다(
    ready: None, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, model: dict[str, Any]
) -> None:
    top = model["top"]
    found = {}
    for solver in ("spooles", "iterative"):
        monkeypatch.setenv("CALCULIX_LINEAR_SOLVER", solver)
        work = tmp_path / solver
        _stack(
            work,
            model["parts"],
            constraints=[FIXED, _held("당김", top, z=0.3)],
            loads=[
                {
                    "name": "옆힘",
                    "type": "force",
                    "on": top,
                    "magnitude": 5.0,
                    "unit": "N",
                    "direction": [1, 0, 0],
                }
            ],
            contacts=model["contacts"],
        )
        summary, result = _solve(work)
        assert summary["linear_solver"] == solver
        assert result["reactions"]["막대 아래"] == pytest.approx([-5.0, 0, -1000.0], abs=0.01)
        found[solver] = (_face(work, 60)[0], result["max_von_mises"])
    assert found["spooles"][0] == pytest.approx(0.0575, rel=0.01)
    assert found["iterative"] == pytest.approx(found["spooles"], rel=1e-4)
