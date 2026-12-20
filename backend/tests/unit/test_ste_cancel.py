"""취소를 STE 까지(요청서 2026-11-24 E-4) — **끝을 못 적은 STE 잡을 낸 사람 명의로 멈추고,
멈춘 것을 본다**(`ste.close_open`).

자식(단계 실행기)은 잡을 내자마자 작업 폴더의 장부에 적는다. 자식이 취소 · 단계 시간 초과 ·
죽음으로 멈추면 그 잡의 「끝」 줄이 없다 — 워커가 그것을 보고 STE 에서 취소한다. 여기서는 그
닫기만 본다(가짜 STE — `httpx.MockTransport`). 워커가 언제 부르는지는
`tests/api/test_ste_cancel.py`, 진짜 자식 프로세스를 멈추는 것은
`tests/opensolver/test_ste_solve.py` 다.

취소는 STE 소스(SmartTwinExplorer 5ec328e)대로 `DELETE /api/jobs/{id}` — 도는 잡은 CANCELLING
을 거쳐 CANCELLED · 143, **끝난 잡에 부르면 CANCELLED 로 덮어쓴다**(그래서 먼저 묻는다).
"""

from __future__ import annotations

import dataclasses
from pathlib import Path

import httpx
import pytest

from app.core.calculix import ste
from tests.fake_ste import CLIENT, FakeSte, Outcome

ME = "kim.cae@corp.example"
SECRET = "ste-secret"


def _done(folder: Path, params: object) -> Outcome:
    (folder / "ccx.log").write_text(" Job finished\n", encoding="utf-8")
    return Outcome()


@pytest.fixture
def fake(monkeypatch: pytest.MonkeyPatch) -> FakeSte:
    made = FakeSte(secret=SECRET, runner=_done, hold=True)
    monkeypatch.setattr(ste, "TRANSPORT", httpx.MockTransport(made.handle))
    return made


@pytest.fixture
def config(tmp_path: Path) -> ste.SteConfig:
    return ste.SteConfig(
        base_url="http://ste.test/ste",
        secret=SECRET,
        client=CLIENT,
        poll_seconds=0,
        token_dir=tmp_path / "tokens",
    )


def _submitted(config: ste.SteConfig, work: Path, *, run: bool = True) -> str:
    """자식이 하는 일 — 그 사람 명의로 올리고 내고, 장부에 「냄」 만 적은 채 멈췄다."""
    http = ste.http_client()
    session = ste.SteSession(config, ME, http=http, tokens=ste.Tokens(config, http))
    upload = session.accepted(session.call("POST", ste.ENDPOINTS["uploads"], what="u"), "u")
    path = ste.ENDPOINTS["upload_file"].format(upload=upload["id"], name="model.inp")
    session.accepted(session.call("PUT", path, what="p", content=b"*NODE\n"), "p")
    form = ste._submit_form("calculix", upload["id"], {"ncpu": 2})
    made = session.call("POST", ste.ENDPOINTS["jobs"], what="j", data=form)
    job = str(session.accepted(made, "j")["id"])
    if run:
        session.call("GET", ste.ENDPOINTS["job"].format(job=job), what="s")  # → RUNNING
    ste.append_ledger(work, {"event": "submit", "ste_job_id": job, "ncpu": 2, "at": 0})
    http.close()
    return job


def test_끝을_못_적은_잡을_낸_사람_명의로_취소하고_CANCELLED_를_본다(
    fake: FakeSte, config: ste.SteConfig, tmp_path: Path
) -> None:
    job = _submitted(config, tmp_path)
    assert fake.jobs[job].state == "RUNNING"

    [closed] = ste.close_open(config, tmp_path, email=ME)

    assert (fake.jobs[job].state, fake.jobs[job].exit_code) == ("CANCELLED", 143)
    assert closed["ste_state"] == "CANCELLED" and "discarded" not in closed
    assert ("DELETE", f"/ste/api/jobs/{job}", ME) in fake.requests, "낸 사람 명의로"
    assert fake.mints == [(ME, CLIENT)], "자식이 받아 둔 토큰을 나눠 쓴다 — 새로 받지 않는다"
    [record] = ste.read_ledger(tmp_path)
    assert record["ste_state"] == "CANCELLED" and record["canceled_by"] == ste.CANCELED_HERE
    assert record["ncpu"] == 2, "낸 때의 기록과 합쳐진다"
    assert ste.open_jobs(tmp_path) == []
    assert ste.close_open(config, tmp_path, email=ME) == [], "두 번 닫지 않는다"


def test_이미_끝난_잡은_그_상태를_적고_결과를_버린다(
    fake: FakeSte, config: ste.SteConfig, tmp_path: Path
) -> None:
    fake.hold = False
    job = _submitted(config, tmp_path)
    fake._finish(fake.jobs[job])  # 자식이 멈춘 사이 STE 에서는 끝났다

    [closed] = ste.close_open(config, tmp_path, email=ME)

    assert closed["ste_state"] == "COMPLETED" and closed["discarded"] is True
    assert not any("/result/file/" in path for _, path, _ in fake.requests), "받아 오지 않는다"
    assert not any(method == "DELETE" for method, _, _ in fake.requests), (
        "끝난 잡에는 취소를 청하지 않는다 — STE 가 CANCELLED 로 덮어쓴다"
    )
    assert fake.jobs[job].state == "COMPLETED"


def test_멈춘_것을_못_보면_취소를_청함으로_남기고_사람을_붙들지_않는다(
    fake: FakeSte, config: ste.SteConfig, tmp_path: Path
) -> None:
    fake.ignore_cancel = True
    _submitted(config, tmp_path)
    naps: list[float] = []

    [closed] = ste.close_open(config, tmp_path, email=ME, wait_seconds=0, sleep=naps.append)

    assert closed["ste_state"] == ste.CANCEL_REQUESTED and "cancel_error" not in closed
    assert naps == [], "기다리는 시간이 0 이면 묻기만 하고 끝낸다"
    assert ste.open_jobs(tmp_path) == [], "끝을 적었다 — 다음에 다시 해 보지 않는다"


def test_취소는_기다리는_동안_짧게_다시_묻는다(
    fake: FakeSte, config: ste.SteConfig, tmp_path: Path
) -> None:
    fake.ignore_cancel = True
    job = _submitted(config, tmp_path)
    naps: list[float] = []

    def nap(seconds: float) -> None:
        naps.append(seconds)
        if len(naps) == 2:  # 두 번 기다린 뒤 STE 가 멈춘다
            fake.jobs[job].state = "CANCELLED"

    slow = dataclasses.replace(config, poll_seconds=15.0)
    [closed] = ste.close_open(slow, tmp_path, email=ME, wait_seconds=60, sleep=nap)

    assert closed["ste_state"] == "CANCELLED"
    assert naps == [ste.CANCEL_POLL_SECONDS] * 2, "폴링 간격(15초)보다 짧게"


def test_취소_중이면_다시_청하지_않고_CANCELLED_를_기다린다(
    fake: FakeSte, config: ste.SteConfig, tmp_path: Path
) -> None:
    """STE 는 scancel 뒤 CANCELLING 으로 두고 폴러가 큐에서 빠진 것을 볼 때(10초마다) CANCELLED
    로 적는다."""
    fake.cancelling_polls = 2
    job = _submitted(config, tmp_path)
    naps: list[float] = []

    [closed] = ste.close_open(config, tmp_path, email=ME, sleep=naps.append)

    assert closed["ste_state"] == "CANCELLED"
    assert len(naps) == 2
    assert [one for one in fake.requests if one[0] == "DELETE"] == [
        ("DELETE", f"/ste/api/jobs/{job}", ME)
    ], "한 번만 청했다"


def test_scancel_이_실패하면_다시_묻고_다시_청한다(
    fake: FakeSte, config: ste.SteConfig, tmp_path: Path
) -> None:
    job = _submitted(config, tmp_path)
    fake.fault("cancel", 503)  # STE 의 「취소 실패: …」
    naps: list[float] = []

    [closed] = ste.close_open(config, tmp_path, email=ME, sleep=naps.append)

    assert closed["ste_state"] == "CANCELLED" and "cancel_error" not in closed
    assert [method for method, path, _ in fake.requests if path.endswith(job)][-4:] == [
        "GET",
        "GET",
        "DELETE",
        "GET",
    ]
    assert len(naps) == 1


def test_scancel_이_끝내_실패하면_그_까닭을_남긴다(
    fake: FakeSte, config: ste.SteConfig, tmp_path: Path
) -> None:
    _submitted(config, tmp_path)
    fake.fault("cancel", 503)

    [closed] = ste.close_open(config, tmp_path, email=ME, wait_seconds=0)

    assert closed["ste_state"] == ste.CANCEL_REQUESTED
    assert "잡 취소" in closed["cancel_error"] and "503" in closed["cancel_error"]


def test_STE_에_못_닿아도_던지지_않고_까닭을_남긴다(
    fake: FakeSte, config: ste.SteConfig, tmp_path: Path
) -> None:
    _submitted(config, tmp_path)
    fake.fault("cancel", 503)
    fake.fault("status", 503)

    [closed] = ste.close_open(config, tmp_path, email=ME, wait_seconds=0)

    assert closed["ste_state"] == ste.CANCEL_REQUESTED
    assert "503" in closed["cancel_error"]


@pytest.mark.parametrize(
    ("status", "why"),
    [
        (405, "이 서버의 취소 경로가 STE 와 맞지 않습니다"),
        (404, "STE 에 그 잡이 없거나 이 사람의 잡이 아닙니다"),
    ],
)
def test_STE_가_취소를_거절하면_기다리지_않고_크게_남긴다(
    fake: FakeSte,
    config: ste.SteConfig,
    tmp_path: Path,
    status: int,
    why: str,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """405 는 이 서버의 취소 경로가 STE 와 다르다는 뜻(이 서버의 버그 — 웹 화면을 함께 내는
    STE 는 맞는 길이 없는 POST 를 405 로 답한다), 404 는 그 잡이 없거나 남의 잡이다. 어느
    쪽이든 잡은 끝까지 돈다 — 60초 동안 상태만 묻다가 조용히 끝내지 않는다."""
    job = _submitted(config, tmp_path)
    fake.cancel_status = status
    naps: list[float] = []
    asked = len(fake.requests)

    with caplog.at_level("WARNING", logger=ste.logger.name):
        [closed] = ste.close_open(config, tmp_path, email=ME, sleep=naps.append)

    assert fake.jobs[job].state == "RUNNING", "STE 에서는 멈추지 않았다"
    assert closed["ste_state"] == ste.CANCEL_REQUESTED
    assert why in closed["cancel_error"]
    assert f"DELETE /api/jobs/{job}" in closed["cancel_error"]
    assert str(status) in closed["cancel_error"]
    assert naps == [], "기다리지 않는다"
    assert [(method, path) for method, path, _ in fake.requests[asked:]] == [
        ("GET", f"/ste/api/jobs/{job}"),
        ("DELETE", f"/ste/api/jobs/{job}"),
    ], "먼저 묻고 한 번 청했다 — 다시 묻지 않는다"
    warned = " ".join(one.getMessage() for one in caplog.records if one.levelname == "WARNING")
    assert job in warned and str(status) in warned
    assert f"DELETE http://ste.test/ste/api/jobs/{job}" in warned
    [record] = ste.read_ledger(tmp_path)
    assert record["cancel_error"] == closed["cancel_error"], "장부에 남는다"
    assert ste.open_jobs(tmp_path) == []


def test_STE_에_잡이_없으면_청하지_않고_까닭을_남긴다(
    fake: FakeSte, config: ste.SteConfig, tmp_path: Path
) -> None:
    job = _submitted(config, tmp_path)
    del fake.jobs[job]  # STE 의 잡 기록이 지워졌다(또는 남의 잡)

    [closed] = ste.close_open(config, tmp_path, email=ME)

    assert closed["ste_state"] == ste.CANCEL_REQUESTED
    assert "이 사람의 잡이 아닙니다(404" in closed["cancel_error"]
    assert not any(method == "DELETE" for method, _, _ in fake.requests)


def test_CA_파일을_못_읽으면_던지지_않고_까닭을_남긴다(
    fake: FakeSte, config: ste.SteConfig, tmp_path: Path
) -> None:
    job = _submitted(config, tmp_path)
    broken = dataclasses.replace(config, ca_bundle=str(tmp_path / "없는-ca.pem"))

    [closed] = ste.close_open(broken, tmp_path, email=ME)

    assert fake.jobs[job].state == "RUNNING"
    assert closed["ste_state"] == ste.CANCEL_REQUESTED
    assert ste.CA_BUNDLE_ENV in closed["cancel_error"]


def test_끝을_적은_잡은_건드리지_않는다(
    fake: FakeSte, config: ste.SteConfig, tmp_path: Path
) -> None:
    job = _submitted(config, tmp_path)
    ste.append_ledger(tmp_path, {"event": "end", "ste_job_id": job, "ste_state": "COMPLETED"})
    asked = len(fake.requests)

    assert ste.close_open(config, tmp_path, email=ME) == []
    assert len(fake.requests) == asked, "STE 를 부르지도 않는다"


def test_앞_단계가_낸_잡은_offset_뒤만_본다(
    fake: FakeSte, config: ste.SteConfig, tmp_path: Path
) -> None:
    first = _submitted(config, tmp_path)
    offset = ste.ledger_size(tmp_path)
    second = _submitted(config, tmp_path)

    [closed] = ste.close_open(config, tmp_path, offset, email=ME)

    assert closed["ste_job_id"] == second
    assert fake.jobs[first].state == "RUNNING"
