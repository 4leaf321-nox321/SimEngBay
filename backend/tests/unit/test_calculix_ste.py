"""STE 에서 ccx 를 푼다 — 요청서 2026-11-24 E-1(ccx 한 번 = STE 잡 한 번) · E-3(건 사람
명의로만).

가짜 STE(`tests/fake_ste.py`)를 `httpx.MockTransport` 로 꽂고 `solve()` 를 그대로 부른다 —
판정 · 재시도 · 모드 찾기가 로컬과 같은 코드를 지나는지 본다. 진짜 ccx 로 로컬과 STE 를 견주는
것은 `tests/opensolver/test_ste_solve.py` 다. 가짜는 2026-12-19 에 STE 소스(SmartTwinExplorer
5ec328e · KooSolverContainer a6a1536)에 맞췄다 — 인자는 `ncpu` 하나, 취소는 `DELETE`, ccx
로그는 `ccx.log`, 끝 모양은 `run.sh` · `ste-run.sh` · 폴러 그대로.
"""

from __future__ import annotations

import dataclasses
import importlib
import json
import stat
import subprocess
import time
from pathlib import Path
from typing import Any

import httpx
import pytest
from pydantic import ValidationError

from app.core.calculix import ste, tables, tools
from app.core.executors.subprocess_executor import SubprocessExecutor, SubprocessOptions
from app.core.modes import search
from app.core.spec import parse_spec
from app.core.stages import StageContext, StageFailure
from tests.fake_ste import CLIENT, POST_FAILED, FakeSte, Outcome, cluster_info, nodes

solve_module = importlib.import_module("app.core.calculix.solve")

ME = "kim.cae@corp.example"
SECRET = "ste-secret"
SHA = "6adaabf5bf0382fc2bfd692b984320ed375dba777f7dc8297562f818043faa1b"
STATIC_DECK = (
    "*NODE\n1, 0, 0, 0\n2, 1, 0, 0\n*ELEMENT, TYPE=T3D2, ELSET=E\n1, 1, 2\n"
    "*STEP\n*STATIC\n*END STEP\n"
)
DAT = Path(__file__).resolve().parents[1] / "fixtures" / "calculix" / "cantilever_modal.dat"
#: ccx 가 `.frd` 끝에 적는 줄.
FRD = "    1C\n 9999\n"


def finished(folder: Path, params: dict[str, Any]) -> Outcome:
    """ccx 대신 — 결과 셋과 로그(`ccx.log`, KooCalculiX `run.sh` 의 이름)를 쓰고 끝난다."""
    (folder / "model.dat").write_text("", encoding="utf-8")
    (folder / "model.frd").write_text(FRD, encoding="utf-8")
    (folder / "ccx.log").write_text(" Job finished\n", encoding="utf-8")
    return Outcome()


@pytest.fixture
def work(tmp_path: Path) -> Path:
    folder = tmp_path / "work"
    folder.mkdir()
    (folder / "model.inp").write_text(STATIC_DECK, encoding="utf-8")
    return folder


@pytest.fixture
def fake(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> FakeSte:
    made = FakeSte(secret=SECRET, runner=finished, ccx_sha256=SHA)
    monkeypatch.setattr(ste, "TRANSPORT", httpx.MockTransport(made.handle))
    monkeypatch.setattr(ste, "RESULT_RETRY_SECONDS", 0.0)
    monkeypatch.setenv(ste.BASE_URL_ENV, "http://ste.test/ste")
    monkeypatch.setenv(ste.SECRET_ENV, SECRET)
    monkeypatch.setenv(ste.POLL_ENV, "0")
    monkeypatch.setenv(ste.TOKEN_DIR_ENV, str(tmp_path / "tokens"))
    monkeypatch.setenv(ste.CLIENT_ENV, CLIENT)
    monkeypatch.delenv(solve_module.LINEAR_SOLVER_ENV, raising=False)
    monkeypatch.delenv("OMP_NUM_THREADS", raising=False)

    def no_local(*_: object, **__: object) -> None:
        raise AssertionError("STE 로 건 작업이 로컬 ccx 를 불렀다")

    monkeypatch.setattr(tools, "run", no_local)
    return made


def _solve(work: Path, **kwargs: Any) -> Any:
    return solve_module.solve(work, solve_on="ste", requester_email=ME, **kwargs)


def _failure(work: Path, **kwargs: Any) -> StageFailure:
    with pytest.raises(StageFailure) as caught:
        _solve(work, **kwargs)
    return caught.value


def test_ccx_한_번이_STE_잡_한_번이고_결과를_같은_이름으로_받는다(
    fake: FakeSte, work: Path
) -> None:
    done = _solve(work, timeout_seconds=3600)

    assert len(fake.jobs) == 1
    job = next(iter(fake.jobs.values()))
    assert job.owner == ME, "건 사람 명의로 냈다"
    assert fake.submitted_params == [{"ncpu": 2}], "calculix 앱의 인자는 ncpu 하나뿐이다"
    assert fake.submit_types == ["application/x-www-form-urlencoded"]
    for name in ("model.dat", "model.frd", "ccx.out", "ste-slurm.out", "ste-slurm.err"):
        assert (work / name).is_file(), name
    assert (work / "ccx.out").read_text(encoding="utf-8") == " Job finished\n", (
        "STE 의 ccx.log 를 이쪽 이름으로 받았다"
    )
    assert done.summary["solved_on"] == "ste"
    assert done.summary["ste_jobs"] == 1
    assert done.summary["ste_ncpu"] == 2
    assert done.summary["ste_ccx_version"] == "CalculiX ccx 2.21"
    assert "STE 잡 1개" in done.detail
    [record] = ste.read_ledger(work)
    assert record["ste_job_id"] == job.id and record["ste_state"] == "COMPLETED"
    assert record["ncpu"] == 2 and record["ste_params"] == {"ncpu": 2}
    assert record["exit_code"] == 0
    assert record["ccx_sha256"] is None, "실제 STE 는 ccx 지문을 싣지 않는다"
    assert "result_problem" not in record
    assert fake.mints == [(ME, CLIENT)]
    # 장부 · 작업 폴더에 토큰이 없다.
    for path in work.iterdir():
        text = path.read_text(encoding="utf-8", errors="replace")
        assert not any(token in text for token in fake.issued), path.name
    # 잡 행의 낸 사람 메일 · 주소는 장부로 옮기지 않는다.
    assert "source_ip" not in record and "submitted_by" not in record
    assert fake.put_types == ["application/octet-stream"]
    # 상태는 로그 꼬리를 한 줄만 받는다 — 기본(100줄)을 15초마다 받지 않는다.
    polls = [query for method, path, query in fake.queries if path.endswith(f"/jobs/{job.id}")]
    assert polls and all(query == "log_lines=1" for query in polls)
    assert fake.patches == [], "자동 동기화가 꺼진 사람의 잡은 건드리지 않는다"


def test_파일_이름은_통째로_인코딩해_올린다(fake: FakeSte, work: Path) -> None:
    """`quote(…, safe="")` — 이름의 `#` · `?` 가 주소의 조각 · 질의로 잘리지 않는다."""
    ccx = ste.SteCcx.start(work, email=ME)
    upload = ccx.session.accepted(
        ccx.session.call("POST", ste.ENDPOINTS["uploads"], what="u"), "u"
    )
    answer = ccx.session.accepted(ccx._put(upload["id"], "모델 #1?.inp", b"*NODE\n"), "p")
    assert answer["files"] == ["모델 #1?.inp"]
    assert list(fake.uploads[upload["id"]]["files"]) == ["모델 #1?.inp"]


def test_STE_가_받은_덱의_sha256_이_다르면_잡을_내지_않고_ste_transfer(
    fake: FakeSte, work: Path
) -> None:
    fake.mangle_put = True
    failure = _failure(work)
    assert failure.code == "ste_transfer"
    assert "전송 중에 손상" in failure.message
    assert not fake.jobs, "잡을 내지 않았다"


def test_PUT_답에_sha256_이_없는_옛_판이면_앱_요약의_덱_지문이_잡는다(
    fake: FakeSte, work: Path
) -> None:
    fake.put_sha256 = False
    fake.mangle_put = True  # 올릴 때는 알 길이 없다
    failure = _failure(work)
    # 잡을 낸 뒤 앱 요약의 덱 지문(`case_digest.inp_sha256`)이 손상을 잡는다.
    assert failure.code == "ste_transfer"
    assert "STE 가 푼 덱의 sha256" in failure.message
    assert len(fake.jobs) == 1


# --- 인자 · 스레드(R2) --------------------------------------------------------------------


def test_스레드는_STE_의_ncpu_상한에_맞춰_줄인다(
    fake: FakeSte, work: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """calculix 앱의 `ncpu` 상한은 `node_cpus`(가장 큰 노드의 CPU 수, `/api/cluster` 의
    `max_ncpu`) — 넘겨 내면 STE 가 400 으로 거절한다."""
    monkeypatch.setenv("OMP_NUM_THREADS", "8")
    fake.cluster = cluster_info(nodes(4, cpus=4))
    done = _solve(work)
    assert fake.submitted_params == [{"ncpu": 4}]
    assert done.summary["ste_ncpu"] == 4
    fake.app_ncpu_max = 6  # 앱이 수로 적은 상한
    _solve(work)
    assert fake.submitted_params[-1] == {"ncpu": 6}


def test_상한을_모르면_그대로_내고_STE_의_범위_거절은_그_문장대로(
    fake: FakeSte, work: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("OMP_NUM_THREADS", "8")
    fake.app_ncpu_max = 4
    fake.app_extra = {"schema": {"inputs": [], "params": []}}  # 상한을 안 알려 주는 앱
    failure = _failure(work)
    assert failure.code == "ste_rejected"
    assert "ncpu: 최대 4 (받은 값 8)" in failure.message
    assert fake.submitted_params == [{"ncpu": 8}]


def test_STE_는_모르는_인자를_조용히_버린다(fake: FakeSte, work: Path) -> None:
    """옛 클라이언트가 보내던 인자(deck · threads · mem_gb · time_limit_min)는 STE 가 버린다 —
    그래서 `ncpu` 만 보내고, STE 가 실제로 쓴 인자(잡 행의 `params`)를 남긴다."""
    ccx = ste.SteCcx.start(work, email=ME)
    upload = ccx.session.accepted(
        ccx.session.call("POST", ste.ENDPOINTS["uploads"], what="u"), "u"
    )
    ccx.session.accepted(ccx._put(upload["id"], "model.inp", STATIC_DECK.encode()), "p")
    given = {"deck": "model", "threads": 4, "mem_gb": 8, "time_limit_min": 60}
    row = ccx.session.accepted(
        ccx.session.call(
            "POST",
            ste.ENDPOINTS["jobs"],
            what="잡 내기",
            data=ste._submit_form("calculix", upload["id"], given),
        ),
        "잡 내기",
    )
    assert row["params"] == {"ncpu": 2}, "모르는 키는 버리고 기본 ncpu 로 냈다"
    assert row["state"] == "PENDING" and row["exit_code"] is None


# --- 끝 모양(R5) ---------------------------------------------------------------------------


def _oom_once(folder: Path, params: dict[str, Any]) -> Outcome:
    if solve_module.ITERATIVE_LINE not in (folder / "model.inp").read_text():
        return Outcome("oom", 137, max_rss_mb=2100.0)
    return finished(folder, params)


def test_메모리_초과면_반복_솔버로_새_업로드_새_잡을_낸다(fake: FakeSte, work: Path) -> None:
    """STE 는 메모리 초과를 따로 적지 않는다 — `run.sh` 가 FAILED · 1 · `solver_failed` 에 메모
    「종료 코드 137」 을, Slurm 이 slurm.err 에 oom_kill 을 남긴다. 그 흔적으로 가른다."""
    fake.runner = _oom_once
    done = _solve(work)
    assert len(fake.jobs) == 2 and len(fake.uploads) == 2, "업로드는 한 번만 쓴다"
    assert done.summary["linear_solver"] == "iterative"
    assert "반복 솔버로 다시" in str(done.summary["solver_retry"])
    first, second = ste.read_ledger(work)
    assert (first["ste_state"], second["ste_state"]) == ("FAILED", "COMPLETED")
    assert first["exit_code"] == 1 and first["reason_code"] == "solver_failed"
    assert "종료 코드 137" in first["ste_note"]
    assert first["max_rss_mb"] is None, "STE 는 최대 메모리를 싣지 않는다"


def test_최대_메모리를_주는_판이면_잡_기록에_싣는다(fake: FakeSte, work: Path) -> None:
    fake.report_max_rss = True
    fake.runner = _oom_once
    _solve(work)
    first, _ = ste.read_ledger(work)
    assert first["max_rss_mb"] == 2100.0


def test_잡_셸까지_메모리로_죽으면_slurm_err_의_흔적으로_가른다(
    fake: FakeSte, work: Path
) -> None:
    """잡 스크립트까지 죽으면 끝(종료 코드 · 단계 기록)이 없다 — FAILED · 종료 코드 없음."""

    def oom_batch(folder: Path, params: dict[str, Any]) -> Outcome:
        if solve_module.ITERATIVE_LINE not in (folder / "model.inp").read_text():
            return Outcome("oom_batch")
        return finished(folder, params)

    fake.runner = oom_batch
    done = _solve(work)
    assert done.summary["linear_solver"] == "iterative"
    first, second = ste.read_ledger(work)
    assert first["ste_state"] == "FAILED" and first["exit_code"] is None
    assert second["ste_state"] == "COMPLETED"


def test_끝을_못_적은_FAILED_는_STE_사정이라고_말한다(fake: FakeSte, work: Path) -> None:
    fake.runner = lambda folder, params: Outcome("node_fail")
    failure = _failure(work)
    assert failure.code == "ste_unavailable"
    assert "끝(종료 코드)을 적지 못했습니다" in failure.message
    assert len(fake.jobs) == 1, "다시 내지 않았다"


def test_시간_한도에_닿아_끊기면_timeout(fake: FakeSte, work: Path) -> None:
    """calculix 앱의 시간 한도는 8시간 고정 — Slurm 이 TERM 으로 끊으면 STE 는 CANCELLED · 143
    으로 적는다(취소와 같은 모양). 8시간 가까이 돌았으면 시간 한도로 본다."""
    start = time.time()
    shift = [0.0]
    fake.clock = lambda: start + shift[0]

    def limit(folder: Path, params: dict[str, Any]) -> Outcome:
        shift[0] = ste.STE_TIME_LIMIT_SECONDS
        return Outcome("timeout")

    fake.runner = limit
    failure = _failure(work)
    assert failure.code == "timeout"
    assert "시간 한도(8시간)" in failure.message
    assert len(fake.jobs) == 1, "시간 초과는 다시 내지 않는다"
    [record] = ste.read_ledger(work)
    assert (record["ste_state"], record["exit_code"]) == ("CANCELLED", 143)
    assert record["run_s"] >= ste.STE_TIME_LIMIT_SECONDS - ste.TIME_LIMIT_MARGIN_SECONDS


def test_시간_한도에서_끝을_못_적어도_8시간_가까이_돌았으면_timeout(
    fake: FakeSte, work: Path
) -> None:
    """Slurm 의 TERM 뒤 KillWait 안에 잡 셸이 끝을 못 적으면 STE 는 FAILED · 종료 코드 없음으로
    적는다(노드 장애와 같은 모양) — 8시간 가까이 돌았으면 노드 장애가 아니라 시간 초과다."""
    start = time.time()
    shift = [0.0]
    fake.clock = lambda: start + shift[0]

    def killed(folder: Path, params: dict[str, Any]) -> Outcome:
        shift[0] = ste.STE_TIME_LIMIT_SECONDS
        return Outcome("node_fail")

    fake.runner = killed
    failure = _failure(work)
    assert failure.code == "timeout"
    assert "시간 한도(8시간)" in failure.message
    [record] = ste.read_ledger(work)
    assert (record["ste_state"], record["exit_code"]) == ("FAILED", None)


def test_STE_쪽에서_멈춘_잡은_이_서버가_멈춘_것이_아니라고_말한다(
    fake: FakeSte, work: Path
) -> None:
    def stopped(folder: Path, params: dict[str, Any]) -> Outcome:
        [job] = fake.jobs.values()
        job.state = "CANCELLING"  # STE 화면 · 관리자가 취소를 눌렀다
        return finished(folder, params)

    fake.runner = stopped
    failure = _failure(work)
    assert failure.code == "solver_failed"
    assert "STE 에서 잡" in failure.message and "취소됐습니다" in failure.message
    assert "이 서버가 멈춘 것이 아닙니다" in failure.message
    assert "신호로 중단" in failure.message, "STE 의 메모를 싣는다"


def test_ERROR_덱은_로컬과_같은_실패_문장으로_끝난다(
    fake: FakeSte, work: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    log = " *ERROR in material: no elastic constants\n"

    def broken(folder: Path, params: dict[str, Any]) -> Outcome:
        (folder / "ccx.log").write_text(log, encoding="utf-8")
        return Outcome("solver_failed", 0)

    fake.runner = broken
    with pytest.raises(StageFailure) as on_ste:
        _solve(work)
    [record] = ste.read_ledger(work)
    assert (record["ste_state"], record["exit_code"]) == ("FAILED", 1)
    assert record["ste_note"] == "*ERROR in material: no elastic constants"

    def local(_binary: Path, args: list[str], **_: object) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess(args, 0, stdout=log, stderr="")

    monkeypatch.setattr(tools, "run", local)
    monkeypatch.setattr(tools, "ccx_bin", lambda: Path("/usr/bin/ccx"))
    with pytest.raises(StageFailure) as on_local:
        solve_module.solve(work)
    assert (on_ste.value.code, on_ste.value.message) == (
        on_local.value.code,
        on_local.value.message,
    )


def test_오류를_안_적은_FAILED_는_STE_의_메모와_함께_말한다(fake: FakeSte, work: Path) -> None:
    def short(folder: Path, params: dict[str, Any]) -> Outcome:
        (folder / "ccx.log").write_text(" reading input\n", encoding="utf-8")
        return Outcome("solver_failed", 1)

    fake.runner = short
    failure = _failure(work)
    assert failure.code == "solver_failed"
    assert "FAILED(종료 코드 1 · solver_failed" in failure.message
    assert "ccx 가 끝까지 가지 못했다(종료 코드 1)" in failure.message, "STE 의 메모"
    assert "ccx 는 오류를 적지 않았습니다" in failure.message


@pytest.mark.parametrize("kind", ["bad_input", "solution_missing", "sif_missing"])
def test_STE_실행_환경이_잡을_못_돌리면_덱_탓이_아니라고_말한다(
    fake: FakeSte, work: Path, kind: str
) -> None:
    fake.runner = lambda folder, params: Outcome(kind)
    failure = _failure(work)
    assert failure.code == "ste_rejected"
    assert "덱 탓이 아니라 STE 쪽 실행 환경" in failure.message
    assert kind in failure.message
    [record] = ste.read_ledger(work)
    assert record["exit_code"] in (2, 3) and record["failed_stage"] == "calculix"


def test_단계_기록을_못_읽은_STE_는_끝을_믿지_않는다(fake: FakeSte, work: Path) -> None:
    def unreadable(folder: Path, params: dict[str, Any]) -> Outcome:
        finished(folder, params)
        return Outcome("unreadable")

    fake.runner = unreadable
    failure = _failure(work)
    assert failure.code == "ste_unavailable"
    assert "stage_record_unreadable" in failure.message


def test_후처리만_실패한_완료는_풀린_것이고_메모를_남긴다(fake: FakeSte, work: Path) -> None:
    def post_failed(folder: Path, params: dict[str, Any]) -> Outcome:
        finished(folder, params)
        return Outcome("post_failed")

    fake.runner = post_failed
    assert _solve(work).summary["ste_jobs"] == 1
    [record] = ste.read_ledger(work)
    assert record["ste_state"] == "COMPLETED" and record["ste_note"] == POST_FAILED


def test_ccx_로그가_없으면_slurm_out_으로_대신한다(fake: FakeSte, work: Path) -> None:
    def no_log(folder: Path, params: dict[str, Any]) -> Outcome:
        (folder / "model.dat").write_text("", encoding="utf-8")
        (folder / "model.frd").write_text(FRD, encoding="utf-8")
        return Outcome()

    fake.runner = no_log
    _solve(work)
    assert "[ste-run]" in (work / "ccx.out").read_text(encoding="utf-8")


# --- 결과가 온전한가(R7) --------------------------------------------------------------------


def test_덜_보인_결과는_잠시_뒤_다시_받는다(fake: FakeSte, work: Path) -> None:
    """STE 헤드의 NFS 가 방금 쓴 파일을 덜 보이면 — 결과 목록의 크기와 견줘 다시 받는다."""
    fake.short_reads = {"model.frd": 1}
    _solve(work)
    assert (work / "model.frd").read_text(encoding="utf-8") == FRD
    [record] = ste.read_ledger(work)
    assert "result_problem" not in record


def test_끝내_덜_받은_결과는_ste_transfer(fake: FakeSte, work: Path) -> None:
    fake.short_reads = {"model.frd": ste.RESULT_TRIES}
    failure = _failure(work)
    assert failure.code == "ste_transfer"
    assert "결과를 온전히 받지 못했습니다" in failure.message
    assert "STE 목록" in failure.message
    [record] = ste.read_ledger(work)
    assert record["result_problem"]


def test_끝_표시가_없는_frd_는_ste_transfer(fake: FakeSte, work: Path) -> None:
    def cut(folder: Path, params: dict[str, Any]) -> Outcome:
        finished(folder, params)
        (folder / "model.frd").write_text("    1C\n", encoding="utf-8")
        return Outcome()

    fake.runner = cut
    failure = _failure(work)
    assert failure.code == "ste_transfer"
    assert "끝 표시(9999)" in failure.message


def test_STE_가_다른_덱을_풀었으면_ste_transfer(fake: FakeSte, work: Path) -> None:
    fake.inp_digest = "0" * 64
    failure = _failure(work)
    assert failure.code == "ste_transfer"
    assert "STE 가 푼 덱의 sha256(000000000000…)" in failure.message


def test_결과_목록이_없는_판이면_끝_표시만_본다(fake: FakeSte, work: Path) -> None:
    fake.fault("result", 404)
    assert _solve(work).summary["ste_jobs"] == 1


# --- 시각 · 자동 동기화(R13 · R14) -----------------------------------------------------------


def test_잡_길이는_STE_의_시각으로_잰다(fake: FakeSte, work: Path) -> None:
    start = time.time()
    shift = [0.0]
    fake.clock = lambda: start + shift[0]

    def slow(folder: Path, params: dict[str, Any]) -> Outcome:
        shift[0] = 100.0
        return finished(folder, params)

    fake.runner = slow
    _solve(work)
    [record] = ste.read_ledger(work)
    assert record["queued_s"] + record["run_s"] == pytest.approx(100.0, abs=1.0)
    assert record["run_s"] > 90, "RUNNING 을 본 뒤가 실행이다"


def test_자동_동기화를_켠_사람의_잡은_동기화에서_뺀다(fake: FakeSte, work: Path) -> None:
    fake.sync_wanted = True
    _solve(work)
    [job] = fake.jobs
    assert fake.patches == [(job, {"sync_wanted": False})]
    assert fake.jobs[job].sync_wanted == 0


def test_동기화에서_못_빼도_해석은_이어_간다(
    fake: FakeSte, work: Path, caplog: pytest.LogCaptureFixture
) -> None:
    fake.sync_wanted = True
    fake.fault("patch", 500)
    with caplog.at_level("WARNING", logger=ste.logger.name):
        assert _solve(work).summary["ste_jobs"] == 1
    assert any("자동 동기화에서 빼지 못했습니다" in one for one in caplog_records(caplog))


# --- 고유치 · 메모리 -----------------------------------------------------------------------


def test_모드_찾기는_다시_풀_때마다_STE_잡을_내고_고유치는_한_스레드다(
    fake: FakeSte, work: Path
) -> None:
    """여러 스레드의 SPOOLES 는 같은 덱에도 다른 고유치를 냈다(`solve.eigen_env`). STE 는 ncpu
    하나를 모든 단계에 주므로 고유치 덱은 잡 전체를 한 스레드로 낸다."""
    spectrum = tables.frequencies(DAT.read_text(encoding="utf-8"))
    deck = (
        "*NODE\n1, 0, 0, 0\n*STEP\n*FREQUENCY, SOLVER=SPOOLES\n3\n*NODE FILE\nU\n*END STEP\n"
    )
    (work / "model.inp").write_text(deck, encoding="utf-8")
    wanted = search.ModeSearch(800, 3000, 3, "spec")
    (work / "boundary.json").write_text(
        json.dumps({search.KEY: wanted.as_boundary()}), encoding="utf-8"
    )

    def modal(folder: Path, params: dict[str, Any]) -> Outcome:
        count = solve_module.asked_modes((folder / "model.inp").read_text(encoding="utf-8"))
        assert count is not None
        (folder / "model.dat").write_text(_eigen_table(spectrum[:count]), encoding="utf-8")
        (folder / "ccx.log").write_text("Job finished\n", encoding="utf-8")
        return Outcome()

    fake.runner = modal
    done = _solve(work)
    assert fake.submitted_params == [{"ncpu": 1}, {"ncpu": 1}]
    assert len(fake.jobs) == 2
    assert done.summary["mode_search"] == "800~3000 Hz · 2번 풀어 모드 6개까지"


def _eigen_table(values: list[float]) -> str:
    """`.dat` 의 고유치 표(`test_mode_search` 와 같은 꼴)."""
    rows = "\n".join(
        f"{at:7d}   0.1000000E+07   0.1000000E+04   {value:.7E}   0.0000000E+00"
        for at, value in enumerate(values, start=1)
    )
    return f"     E I G E N V A L U E   O U T P U T\n\n{rows}\n\n"


def test_메모리는_청하지_않고_가정한_값으로_솔버를_고른다(
    fake: FakeSte,
    work: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """STE 는 잡 메모리를 청할 수 없다 — `STE_MEM_GB_MAX` 를 잡이 쓸 수 있는 메모리로 본다."""
    # 자유도 16.5만 → SPOOLES 2,370 MB.
    nodes_text = "".join(f"{n}, 0, 0, 0\n" for n in range(2, 55_001))
    (work / "model.inp").write_text(
        STATIC_DECK.replace("2, 1, 0, 0\n", nodes_text), encoding="utf-8"
    )
    with caplog.at_level("INFO", logger=solve_module.logger.name):
        done = _solve(work)
    assert fake.submitted_params[-1] == {"ncpu": 2}, "메모리 인자는 보내지 않는다"
    assert done.summary["linear_solver"] == "spooles"
    assert any(
        "STE 잡이 쓸 수 있다고 본 메모리 65536 MB" in one.getMessage()
        for one in caplog.records
    )
    monkeypatch.setenv(ste.MEM_MAX_ENV, "2")
    (work / "model.inp").write_text(
        STATIC_DECK.replace("2, 1, 0, 0\n", nodes_text), encoding="utf-8"
    )
    done = _solve(work)
    assert fake.submitted_params[-1] == {"ncpu": 2}
    assert done.summary["linear_solver"] == "iterative", "가정한 메모리의 70 % 를 넘었다"


# --- 앱(R4) --------------------------------------------------------------------------------


def test_STE_에_calculix_앱이_없으면_올리기_전에_ste_rejected(
    fake: FakeSte, work: Path
) -> None:
    fake.app_missing = True
    failure = _failure(work)
    assert failure.code == "ste_rejected"
    assert "「calculix」 앱이 없습니다(404" in failure.message
    assert not fake.uploads and not fake.jobs


def test_STE_가_앱을_못_쓴다고_하면_그_까닭을_보인다(fake: FakeSte, work: Path) -> None:
    fake.app_unavailable = "solution_missing"
    failure = _failure(work)
    assert failure.code == "ste_rejected"
    assert "솔루션 폴더 또는 해석기 이미지" in failure.message
    assert not fake.uploads


# --- 명의(E-3) -------------------------------------------------------------------------------


def test_STE_설정이_없으면_로컬로_풀지_않고_ste_auth(
    fake: FakeSte, work: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv(ste.SECRET_ENV)
    failure = _failure(work)
    assert failure.code == "ste_auth"
    assert not fake.jobs and not fake.mints


def test_건_사람이_없는_작업은_STE_를_못_쓴다(fake: FakeSte, work: Path) -> None:
    with pytest.raises(StageFailure) as caught:
        solve_module.solve(work, solve_on="ste", requester_email=None)
    assert caught.value.code == "ste_auth"
    assert not fake.mints


def test_STE_가_그_사람을_거절하면_그_문장을_그대로_보인다(fake: FakeSte, work: Path) -> None:
    fake.denied[ME] = "비활성화된 계정이다"
    failure = _failure(work)
    assert failure.code == "ste_auth"
    assert "비활성화된 계정이다" in failure.message and "403" in failure.message
    assert not fake.jobs


def test_비밀이_틀리면_ste_auth(
    fake: FakeSte, work: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(ste.SECRET_ENV, "wrong-secret")
    failure = _failure(work)
    assert failure.code == "ste_auth"
    assert "401" in failure.message
    assert not fake.mints


@pytest.mark.parametrize("client", ["CaeBridge", "cae bridge", "x" * 33, "web", "hwax-portal"])
def test_STE_규칙에_어긋나거나_다른_통로의_client_이름이면_토큰을_받지_않는다(
    fake: FakeSte, work: Path, monkeypatch: pytest.MonkeyPatch, client: str
) -> None:
    """STE 는 client 이름을 접어(소문자 · 글자 · 숫자 · `-` · `_`, 32자) 받는다 — 접힌 이름이
    다른 통로의 것이면 그 사람의 그쪽 토큰이 끊긴다."""
    monkeypatch.setenv(ste.CLIENT_ENV, client)
    failure = _failure(work)
    assert failure.code == "ste_auth"
    assert ste.CLIENT_ENV in failure.message
    assert not fake.mints


def test_client_이름_규칙() -> None:
    assert ste.client_problem(CLIENT) is None
    assert ste.client_problem("cae-bridge_2") is None
    for bad in ("", "CaeBridge", "x" * 33, "a.b"):
        assert "소문자" in str(ste.client_problem(bad)), bad
    for taken in ("web", "gateway", "hwax-portal"):
        assert "다른 통로" in str(ste.client_problem(taken)), taken


def test_STE_위임이_꺼져_있으면_ste_auth(fake: FakeSte, work: Path) -> None:
    fake.secret = ""
    failure = _failure(work)
    assert failure.code == "ste_auth"
    assert "404" in failure.message


def test_401_이면_한_번만_다시_받는다(fake: FakeSte, work: Path) -> None:
    """잡이 도는 사이 같은 client 로 누가 새로 받아 내 토큰이 죽었다 — 상태 묻기가 401 을 받고
    한 번 다시 받아 이어 간다."""

    def revoked(folder: Path, params: dict[str, Any]) -> Outcome:
        fake.revoke(ME)
        return finished(folder, params)

    fake.runner = revoked
    _solve(work)
    assert fake.mints == [(ME, CLIENT)] * 2
    assert (work / "model.frd").is_file()


def test_다시_받아도_401_이면_ste_auth(
    fake: FakeSte, work: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(fake, "_owner", lambda request: None)
    failure = _failure(work)
    assert failure.code == "ste_auth"
    assert len(fake.mints) == 2, "다시 받기는 한 번뿐"


def test_워커끼리_토큰을_나눠_쓰고_서로_죽이지_않는다(fake: FakeSte, tmp_path: Path) -> None:
    """STE 는 같은 (사람, client)의 직전 토큰을 지운다 — 워커 둘이 저마다 받으면 서로를
    죽인다."""
    config = ste.SteConfig.from_env()
    http = ste.http_client()
    first = ste.SteSession(config, ME, http=http, tokens=ste.Tokens(config, http))
    second = ste.SteSession(config, ME, http=http, tokens=ste.Tokens(config, http))

    assert first.call("POST", "/api/uploads", what="t").status_code == 201
    assert second.call("POST", "/api/uploads", what="t").status_code == 201
    assert len(fake.mints) == 1, "두 번째 워커는 나눠 둔 토큰을 썼다"

    fake.revoke(ME)  # 포털 · 다른 기계가 같은 client 로 받았다
    assert first.call("POST", "/api/uploads", what="t").status_code == 201
    assert second.call("POST", "/api/uploads", what="t").status_code == 201
    assert len(fake.mints) == 2, "두 번째 워커는 첫 워커가 새로 받은 것을 이어 썼다"

    folder = tmp_path / "tokens"
    assert stat.S_IMODE(folder.stat().st_mode) == 0o700
    for saved in folder.glob("*.json"):
        assert stat.S_IMODE(saved.stat().st_mode) == 0o600
        assert ME not in saved.name, "파일 이름에 이메일을 싣지 않는다"


def test_남이_읽을_수_있는_토큰_폴더는_쓰지_않는다(
    fake: FakeSte, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    loose = tmp_path / "loose"
    loose.mkdir(mode=0o755)
    loose.chmod(0o755)
    monkeypatch.setenv(ste.TOKEN_DIR_ENV, str(loose))
    config = ste.SteConfig.from_env()
    assert ste.Tokens(config, ste.http_client()).directory is None


# --- 토큰 회수(R9, 2026-12-20) ----------------------------------------------------------


def _shared_token(config: ste.SteConfig) -> None:
    http = ste.http_client()
    session = ste.SteSession(config, ME, http=http, tokens=ste.Tokens(config, http))
    assert session.call("GET", ste.ENDPOINTS["me"], what="me").status_code == 200


def test_회수는_머리_셋으로_이_client_의_토큰만_거두고_나눠_둔_것을_지운다(
    fake: FakeSte, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """STE `sso_revoke` — `X-Heax-Revoke-All` 을 보내면 그 사람의 포털 · STE 웹 토큰까지
    끊긴다. 이 서버는 자기 client 의 것만 거둔다. 없는 사람 · 이미 거둔 것은 0(멱등)."""
    heads: list[httpx.Headers] = []

    def recording(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith(ste.ENDPOINTS["sso_revoke"]):
            heads.append(request.headers)
        return fake.handle(request)

    monkeypatch.setattr(ste, "TRANSPORT", httpx.MockTransport(recording))
    config = ste.SteConfig.from_env()
    _shared_token(config)
    fake.active[(ME, "hwax-portal")] = "portal-token"
    fake.tokens["portal-token"] = (ME, "hwax-portal")
    assert list((tmp_path / "tokens").glob("*.json"))

    assert ste.revoke(config, ME) == 1
    assert fake.revokes == [(ME, CLIENT, False)]
    assert (ME, "hwax-portal") in fake.active, "포털 토큰은 그대로"
    assert not list((tmp_path / "tokens").glob("*.json")), "이 기계에 나눠 둔 것도"
    assert list((tmp_path / "tokens").glob("*.lock")), (
        "잠금 파일은 남긴다(지우면 잠금이 갈린다)"
    )
    [sent] = heads
    assert {key for key in sent if key.startswith("x-heax-")} == {
        "x-heax-gateway-secret",
        "x-heax-user-email",
        "x-heax-client",
    }, "통로 전부를 끊는 머리(x-heax-revoke-all)는 보내지 않는다"

    assert ste.revoke(config, ME) == 0, "멱등"
    assert ste.revoke(config, "nobody@example.local") == 0, "없는 사람도 성공"


def test_회수가_거절되거나_STE_가_아프면_까닭을_말하고_나눠_둔_것은_먼저_지운다(
    fake: FakeSte, tmp_path: Path
) -> None:
    config = ste.SteConfig.from_env()
    _shared_token(config)
    fake.fault("revoke", 503)
    with pytest.raises(StageFailure) as down:
        ste.revoke(config, ME)
    assert down.value.code == "ste_unavailable"
    assert not list((tmp_path / "tokens").glob("*.json")), "STE 가 안 닿아도 이 기계는 안 쓴다"

    wrong = dataclasses.replace(config, secret="wrong-secret")
    with pytest.raises(StageFailure) as refused:
        ste.revoke(wrong, ME)
    assert refused.value.code == "ste_auth" and "401" in refused.value.message

    fake.secret = ""
    with pytest.raises(StageFailure) as off:
        ste.revoke(config, ME)
    assert off.value.code == "ste_auth" and "404" in off.value.message
    assert not fake.revokes, "문을 지난 회수는 없다"


def test_다른_통로의_client_이름이면_회수를_묻지도_않는다(fake: FakeSte) -> None:
    """client 가 `hwax-portal` 이면 회수가 포털의 토큰을 끊는다 — 부르지 않는다."""
    config = dataclasses.replace(ste.SteConfig.from_env(), client="hwax-portal")
    with pytest.raises(StageFailure) as caught:
        ste.revoke(config, ME)
    assert caught.value.code == "ste_auth"
    assert not fake.revokes and not fake.requests


def test_나눠_둔_토큰이_없거나_폴더가_없으면_지울_것이_없다(
    fake: FakeSte, tmp_path: Path
) -> None:
    config = ste.SteConfig.from_env()
    assert ste.forget_token(config, ME) is False, "폴더가 없다 — 만들지 않는다"
    assert not (tmp_path / "tokens").exists()
    _shared_token(config)
    assert ste.forget_token(config, ME) is True
    assert ste.forget_token(config, ME) is False


# --- STE 가 아프면 ----------------------------------------------------------------------


def test_제출이_5xx_면_ste_unavailable_4xx_면_ste_rejected(fake: FakeSte, work: Path) -> None:
    fake.fault("submit", 503)
    down = _failure(work)
    assert down.code == "ste_unavailable"
    fake.fault("submit", 400)
    refused = _failure(work)
    assert refused.code == "ste_rejected"
    assert "가짜 STE 고장" in refused.message, "STE 의 사유를 그대로 싣는다"


def test_상태를_잠깐_못_읽어도_기다리고_오래가면_ste_unavailable(
    fake: FakeSte, work: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake.fault("status", 502, 502)
    assert _solve(work).summary["ste_jobs"] == 1
    monkeypatch.setenv(ste.POLL_GRACE_ENV, "0")
    fake.fault("status", 502, 502)
    assert _failure(work).code == "ste_unavailable"


# --- 취소(R1) ------------------------------------------------------------------------------


def test_시간_안에_안_끝나면_STE_에서_DELETE_로_취소하고_timeout(
    fake: FakeSte, work: Path
) -> None:
    fake.lazy = False  # 뒤에서 돈다 — 이 시험의 러너는 안 끝난다
    fake._run = lambda job: None  # type: ignore[method-assign]
    failure = _failure(work, timeout_seconds=0)
    assert failure.code == "timeout"
    assert "STE 에서 취소했습니다" in failure.message
    [job] = fake.jobs
    assert ("DELETE", f"/ste/api/jobs/{job}", ME) in fake.requests
    assert fake.jobs[job].state == "CANCELLING", "STE 가 scancel 을 받았다 — 큐에서 빠지는 중"
    assert ste.open_jobs(work)[0]["ste_job_id"] == job, "끝은 워커가 닫으며 적는다"
    # 워커가 닫는다 — 다시 묻고 CANCELLED · 143 을 본다(다시 청하지 않는다).
    [closed] = ste.close_open(
        ste.SteConfig.from_env(), work, email=ME, sleep=lambda seconds: None
    )
    assert closed["ste_state"] == "CANCELLED" and "cancel_error" not in closed
    assert [one for one in fake.requests if one[0] == "DELETE"] == [
        ("DELETE", f"/ste/api/jobs/{job}", ME)
    ]
    assert (fake.jobs[job].state, fake.jobs[job].exit_code) == ("CANCELLED", 143)


@pytest.mark.parametrize(
    ("status", "why"),
    [
        (405, "이 서버의 취소 경로가 STE 와 맞지 않습니다"),
        (404, "STE 에 그 잡이 없거나 이 사람의 잡이 아닙니다"),
    ],
)
def test_시간_초과에_STE_가_취소를_거절하면_못_했다고_말하고_크게_남긴다(
    fake: FakeSte, work: Path, status: int, why: str, caplog: pytest.LogCaptureFixture
) -> None:
    fake.lazy = False
    fake._run = lambda job: None  # type: ignore[method-assign]
    fake.cancel_status = status
    with caplog.at_level("WARNING", logger=ste.logger.name):
        failure = _failure(work, timeout_seconds=0)
    [job] = fake.jobs
    assert failure.code == "timeout"
    assert "STE 에서 취소하지 못했습니다" in failure.message
    assert why in failure.message
    assert f"DELETE /api/jobs/{job}" in failure.message
    assert fake.jobs[job].state == "PENDING", "STE 에서는 멈추지 않았다"
    [warned] = [one for one in caplog_records(caplog) if job in one]
    assert f"DELETE http://ste.test/ste/api/jobs/{job}" in warned and str(status) in warned
    assert ste.open_jobs(work)[0]["ste_job_id"] == job, "끝은 워커가 닫으며 적는다"


def test_끝난_잡에는_취소를_청하지_않는다(fake: FakeSte, work: Path) -> None:
    """STE 는 끝난 잡에 `DELETE` 를 받으면 CANCELLED 로 덮어쓴다 — STE 의 기록이 바뀐다."""
    config = ste.SteConfig.from_env()
    http = ste.http_client(config)
    session = ste.SteSession(config, ME, http=http, tokens=ste.Tokens(config, http))
    ccx = ste.SteCcx(session=session, workdir=work)
    ccx.run(work / "model.inp", timeout_seconds=60, env_extra=None)
    [job] = fake.jobs
    assert ste.request_cancel(session, job) == "COMPLETED"
    assert fake.jobs[job].state == "COMPLETED"
    assert not any(one[0] == "DELETE" for one in fake.requests)


# --- 스펙 · 실행기 ----------------------------------------------------------------------


def test_풀_곳은_기본이_이_서버이고_STE_는_CalculiX_만() -> None:
    assert parse_spec({"recipe": "modal"}).solve_on == "local"
    assert parse_spec({"recipe": "static", "solve_on": "ste"}).solve_on == "ste"
    with pytest.raises(ValidationError):
        parse_spec({"recipe": "modal", "solver": "ansys", "solve_on": "ste"})
    with pytest.raises(ValidationError):
        parse_spec({"recipe": "modal", "solve_on": "cluster"})


def test_실행기는_건_사람을_명령줄로_비밀을_환경으로_준다(tmp_path: Path) -> None:
    options = SubprocessOptions(ste_env=((ste.SECRET_ENV, SECRET), (ste.BASE_URL_ENV, "u")))
    runner = SubprocessExecutor("local", options)
    ctx = StageContext(
        stage="solving",
        spec={"recipe": "static", "solver": "calculix", "solve_on": "ste"},
        workdir=tmp_path,
        requester_email=ME,
        requester_name="김해석",
    )
    command = runner.command(ctx)
    assert command[command.index("--requester-email") + 1] == ME
    assert command[command.index("--requester-name") + 1] == "김해석"
    assert SECRET not in " ".join(command), "비밀은 명령줄(ps)에 싣지 않는다"
    assert runner.child_env(ctx)[ste.SECRET_ENV] == SECRET
    plain = StageContext(stage="solving", spec={"recipe": "static"}, workdir=tmp_path)
    assert "--requester-email" not in runner.command(plain)
    assert ste.SECRET_ENV not in runner.child_env(plain), (
        "로컬로 푸는 단계에는 비밀을 싣지 않는다"
    )
    modeling = StageContext(stage="modeling", spec=ctx.spec, workdir=tmp_path)
    assert ste.SECRET_ENV not in runner.child_env(modeling), "솔브 밖 단계에도"


def caplog_records(caplog: pytest.LogCaptureFixture) -> list[str]:
    return [record.getMessage() for record in caplog.records if record.levelname == "WARNING"]


# --- 대기열(R11) --------------------------------------------------------------------------


def test_대기열_요약은_STE_의_칸_이름으로_읽고_남은_코어를_셈한다() -> None:
    body = cluster_info(nodes(2, cpus=64, allocated=16))
    assert ste._queue(body) == {
        "nodes_total": 2,
        "nodes_idle": 0,
        "cpus_total": 128,
        "cpus_allocated": 32,
        "cpus_idle": 96,
        "max_ncpu": 64,
        "slurm_version": "23.11.4",
    }, "노드 목록 · 컨트롤러(헤드 호스트 이름)는 싣지 않는다"
    assert ste._queue({"nodes_total": 24, "controller": "ste-head-01"}) == {"nodes_total": 24}
    assert ste._queue({"nodes": []}) is None
    assert ste._queue(["alpha"]) is None


def test_내_잡_수는_목록의_counts_에서_취소_중도_실행으로_센다() -> None:
    counts = {"PENDING": 2, "RUNNING": 1, "CANCELLING": 1, "COMPLETED": 7, "all": 11}
    assert ste._mine({"counts": counts}) == {"mine_pending": 2, "mine_running": 2}
    assert ste._mine({"counts": {"COMPLETED": 3}}) == {"mine_pending": 0, "mine_running": 0}
    assert ste._mine({"items": []}) == {}


# --- 가짜 STE 가 실제 STE 처럼 ------------------------------------------------------------


def _session(fake: FakeSte) -> ste.SteSession:
    config = ste.SteConfig.from_env()
    http = ste.http_client(config)
    return ste.SteSession(config, ME, http=http, tokens=ste.Tokens(config, http))


def test_가짜_STE_는_맞는_길이_없는_POST_를_405_로_답한다(fake: FakeSte) -> None:
    """웹 화면을 함께 내는 STE 는 모든 길을 SPA 의 GET 으로 받는다 — 옛 취소 길(`POST
    …/cancel`)은 404 가 아니라 405 다."""
    session = _session(fake)
    assert session.call("POST", "/api/jobs/abc/cancel", what="t").status_code == 405
    assert session.call("GET", "/api/nowhere", what="t").status_code == 404


def test_가짜_STE_는_끝난_잡의_취소를_CANCELLED_로_덮어쓴다(fake: FakeSte, work: Path) -> None:
    session = _session(fake)
    ccx = ste.SteCcx(session=session, workdir=work)
    ccx.run(work / "model.inp", timeout_seconds=60, env_extra=None)
    [job] = fake.jobs
    response = session.call("DELETE", f"/api/jobs/{job}", what="t")
    assert response.json()["state"] == "CANCELLED", "실제 STE(`jobs.cancel`)가 그렇다"
    fake.fault("cancel", 503)
    with pytest.raises(StageFailure) as caught:
        session.call("DELETE", f"/api/jobs/{job}", what="t")
    assert caught.value.code == "ste_unavailable"


def test_가짜_STE_는_multipart_제출도_받는다(fake: FakeSte) -> None:
    session = _session(fake)
    response = session.call(
        "POST",
        "/api/jobs",
        what="t",
        data={"app": "calculix", "params": json.dumps({"ncpu": 3, "deck": "x"})},
        files={"files": ("model.inp", STATIC_DECK.encode())},
    )
    row = response.json()
    assert response.status_code == 200 and row["params"] == {"ncpu": 3}
    assert fake.submit_types == ["multipart/form-data"]
    json_body = session.call("POST", "/api/jobs", what="t", json={"app": "calculix"})
    assert json_body.status_code == 422, "JSON 본문은 받지 않는다(폼만)"
