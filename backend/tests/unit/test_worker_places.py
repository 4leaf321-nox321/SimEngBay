"""워커가 집을 풀 곳 — **`SIMULATION_PLACES` 를 어떻게 읽고, 기동 때 무엇을 말하나**(ADR 0020).

비우면 둘 다(설정을 안 건드린 설치는 그대로 돈다). 적힌 값은 `SIMULATION_SOLVERS` 처럼 그대로
두고, 모르는 이름은 경고, 아는 이름이 하나도 없으면 뜨지 않는다. STE 만 집는데 CalculiX 를 안
집으면 그 워커는 아무것도 못 집으니 경고한다. 워커는 기동 때 남기는 자기 정보에 풀 곳을 싣고,
작업을 집을 때 그 풀 곳을 넘긴다.
"""

from __future__ import annotations

import logging
import signal
import threading
from types import SimpleNamespace
from typing import Any

import pytest

from app import worker as worker_module
from app.config import get_settings
from app.core import toolcheck
from app.modules.simulations import services
from app.worker import Worker, check_places, places_for


def _warnings(caplog: pytest.LogCaptureFixture) -> list[str]:
    return [one.getMessage() for one in caplog.records if one.levelno == logging.WARNING]


def test_비우면_둘_다다() -> None:
    assert places_for("") is None
    assert places_for("  ") is None
    assert places_for(" , ") == ()


def test_적힌_것은_그대로_읽는다() -> None:
    assert places_for("ste") == ("ste",)
    assert places_for(" local , ste ") == ("local", "ste")
    # 고치지 않는다 — `solve_on` 과 글자가 같아야 맞는다(대문자는 모르는 이름이다).
    assert places_for("STE") == ("STE",)


def test_아는_풀_곳은_스펙의_solve_on_과_같다() -> None:
    assert services.PLACES == ("local", "ste")


def test_아는_풀_곳이_하나도_없으면_워커가_뜨지_않는다() -> None:
    with pytest.raises(SystemExit) as stopped:
        check_places(("STE", "cluster"), ("calculix",))
    assert "SIMULATION_PLACES=STE,cluster" in str(stopped.value)
    assert "local · ste" in str(stopped.value)
    with pytest.raises(SystemExit):
        check_places((), None)


def test_모르는_이름이_섞이면_그것만_경고한다(caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.WARNING, logger=worker_module.logger.name):
        check_places(("ste", "stee"), ("calculix",))
    said = _warnings(caplog)
    assert len(said) == 1
    assert "모르는 풀 곳 stee" in said[0]


def test_STE_만_집는데_CalculiX_를_안_집으면_경고한다(
    caplog: pytest.LogCaptureFixture,
) -> None:
    with caplog.at_level(logging.WARNING, logger=worker_module.logger.name):
        check_places(("ste",), ("ansys",))
    said = _warnings(caplog)
    assert len(said) == 1
    assert "calculix 가 없습니다" in said[0]
    assert "아무것도 집지 않습니다" in said[0]


def test_말할_것이_없으면_조용하다(caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.WARNING, logger=worker_module.logger.name):
        check_places(None, ("ansys",))  # 둘 다 — 설정을 안 건드린 워커
        check_places(("ste",), ("calculix",))
        check_places(("ste",), None)  # 솔버 전부(모의 실행기)
        check_places(("local",), ("ansys",))  # 이 서버의 Ansys 워커
    assert _warnings(caplog) == []


class _NoSession:
    def close(self) -> None:
        pass


def _run_once(monkeypatch: pytest.MonkeyPatch, *, solvers: str, places: str) -> dict[str, Any]:
    """`Worker.run` 을 한 바퀴 — 첫 집기에서 멈추고, 집기에 넘긴 것과 멈춤 신호를
    돌려준다."""
    settings = get_settings()
    monkeypatch.setattr(settings, "simulation_solvers", solvers)
    monkeypatch.setattr(settings, "simulation_places", places)
    monkeypatch.setattr(
        services, "default_executor", lambda *a, **k: SimpleNamespace(name="fake")
    )
    monkeypatch.setattr(toolcheck, "report", lambda **_: {"ccx": "/usr/bin/ccx", "gmsh": None})
    monkeypatch.setattr(signal, "signal", lambda *_: None)
    monkeypatch.setattr(worker_module, "SessionLocal", _NoSession)
    monkeypatch.setattr(worker_module, "POLL_SECONDS", 0.0)
    monkeypatch.setattr(services, "requeue_stale", lambda _db: 0)
    beats: list[dict[str, Any]] = []
    monkeypatch.setattr(
        services, "beat", lambda _db, worker_id, **fields: beats.append(dict(fields))
    )
    seen: dict[str, Any] = {}
    worker = Worker()

    def claim(_db: Any, _worker_id: str, **kwargs: Any) -> None:
        seen.update(kwargs)
        worker.stopping = True

    monkeypatch.setattr(services, "claim_next", claim)
    worker.run()
    # 신호 줄이 끝나기를 기다린다 — 바꿔 둔 것을 되돌리기 전에(멈춤 신호 뒤에는 곧바로 끝난다).
    for thread in threading.enumerate():
        if thread.name == "worker-beat":
            thread.join(timeout=5)
    stopped = [one for one in beats if one.get("state") == "stopped"]
    assert len(stopped) == 1, beats
    return {"claim": seen, "last_beat": stopped[0], "identity": worker.identity}


def test_워커는_풀_곳을_자기_정보에_싣고_집기에_넘긴다(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    got = _run_once(monkeypatch, solvers="calculix", places="ste")
    assert got["claim"] == {"solvers": ("calculix",), "places": ("ste",)}
    assert got["identity"]["places"] == ["ste"]
    # 멈출 때의 마지막 신호에도 같은 자기 정보가 실린다 — 줄이 처음 생길 때 적히는 값이다.
    assert got["last_beat"]["state"] == "stopped"
    assert got["last_beat"]["places"] == ["ste"]


def test_풀_곳을_안_적은_워커는_둘_다_집는다(monkeypatch: pytest.MonkeyPatch) -> None:
    got = _run_once(monkeypatch, solvers="", places="")
    assert got["claim"] == {"solvers": None, "places": None}
    assert got["identity"]["places"] == [], "비면 둘 다 — 서버 화면도 「둘 다」 로 읽는다"


def test_아는_풀_곳이_없는_설정이면_기동에서_멈춘다(monkeypatch: pytest.MonkeyPatch) -> None:
    with pytest.raises(SystemExit):
        _run_once(monkeypatch, solvers="calculix", places="cluster")
