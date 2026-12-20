"""가짜 STE — SimEngBay 가 부르는 STE(SmartTwinExplorer) REST 를 흉내 낸다(요청서
2026-11-24 E-1 · E-3 시험용, 2026-12-19 STE 소스에 맞춤).

    # 개발 서버를 여기에 붙일 때
    python -m tests.fake_ste --port 8097 --secret dev-ste-secret

그다음 개발 `.env` 에 `STE_BASE_URL=http://127.0.0.1:8097` · `STE_SSO_SECRET=dev-ste-secret`
을 적으면 `solve_on: ste` 작업이 이 가짜로 간다. 잡은 **이 기계의 ccx 로 진짜
푼다**(`ccx_runner`).

**STE 소스(SmartTwinExplorer main 5ec328e · KooSolverContainer master a6a1536)와 같게 하는
것** — 같은 조직의 SmartTwinCluster(stcx 대시보드)는 다른 서버라 본뜨지 않는다:

- 위임 `POST /api/auth/sso`: 비밀은 **하나**(`STE_SSO_SECRET` — 포털 · 게이트웨이와 같은 값),
  없으면 404 · 틀리면 401 · 이메일에 `@` 가 없으면 401 · 정지된 사람 403. client 이름은 STE
  처럼 접는다(소문자 · 글자 · 숫자 · `-` · `_` 만, 32자, 비면 `web`) — 허용 목록은 없다. 처음
  보는 이메일은 계정을 만들고(JIT) **같은 (사람, client)의 직전 토큰은 죽인다**. 답은
  `{access_token, token_type, expires_in, user}`. `POST /api/auth/sso/verify`(204 · 401 · 404)
  · `POST /api/auth/sso/revoke`(`{ok, revoked}`) · `GET /api/auth/me`(공개 사용자 꼴). 인증
  없이 `GET /api/health` · `GET /openapi.json`.
- 업로드: 만들기 **201** `{id(12자리 16진), owner_id, expires_at, used_at, files, bytes,
  sha256, ticket, put_path}`. PUT 은 `{id, file, bytes(업로드 합계), files, sha256: {이름:
  hex}}`(`put_sha256` 로 끈다), 합계 상한(`max_upload_bytes`). 주인 = 제출자(다르면 404), 한
  번만(제출 뒤 409).
- 제출 `POST /api/jobs`: 폼(urlencoded · multipart) `app` · `params`(JSON 글자) ·
  `upload_id` · `files`. 모르는 앱 404, 업로드 없음 404 · 이미 씀 409, 앱을 못 씀 400, **인자는
  앱 schema(`ncpu` 하나, 1 ~ `max_ncpu`)대로만 — 모르는 키는 조용히 버리고** 범위 밖은 400
  「ncpu: 최대 N (받은 값 M)」, 예약 이름 · 주 입력(`*.inp`) 없음 400. 답은 **잡 행 전체**.
- 잡 행: `id` · `slurm_id` · `app` · `state` · `exit_code` · `params` · `submitted_by` ·
  `owner_id` · `source_ip` · `created_at` · `updated_at`(ISO, 초) · `sync_wanted` ·
  `failed_stage` · `reason_code` · `stages` · `workdir` · `has_result`, 상세는 `log`(slurm.out
  꼬리 — `log_lines`, 0 이면 전부). 최대 메모리 · ccx 지문 칸은 없다(`report_max_rss` ·
  `report_ccx_sha256` 로만 싣는다 — STE 에 없는 칸을 보는 시험). 주인만 본다(남의 잡 404).
- 상태 PENDING → RUNNING → COMPLETED · FAILED · CANCELLED, 취소 중 CANCELLING. 끝 모양은
  KooCalculiX `run.sh` · STE `ste-run.sh` · STE 폴러(`jobs.reconcile`) 그대로다(`Outcome`).
- 취소 `DELETE /api/jobs/{id}`: 도는 잡은 CANCELLING(다음 상태 묻기에서 CANCELLED · 143 —
  `cancelling_polls`), **끝난 잡은 CANCELLED 로 덮어쓴다**(`overwrite_finished`). 없거나 남의
  잡 404, scancel 실패 503(`fault("cancel", 503)`).
- 결과 `GET …/result`(목록 — name · size · mtime) · `…/result/file/{경로}` · `…/summary`(앱
  요약 위에 STE 판정). ccx 로그는 `ccx.log`, Slurm 로그는 `slurm.out`(`[ccx] … · This is
  Version …` 줄 + ccx 로그) · `slurm.err`(실패 문장 · OOM), 단계 기록 `stage.json`, 요약
  `summary.json`(`solver` · `case_digest.inp_sha256`). 잡 폴더는 잡의 `result/` 다(공유 모드 —
  ccx 가 거기서 돈다).
- 앱 정보 `GET /api/apps/{id}` — `{id, name, runtime, mpi_mode, license, schema: {inputs,
  params}, available, unavailable_reason, workdir, solution}`. 모르는 앱 404(`app_missing`), 쓸
  수 없음(`app_unavailable`). 지문 칸은 없다(`app_extra` 로 시험이 싣는다).
- 대기열 `GET /api/cluster` — `{cluster, controller, version, nodes, nodes_total, max_ncpu,
  nodes_idle, cpus_total, cpus_alloc}`. `cluster=None` 이면 slurm 조회 실패(503). 내 잡 수는
  `GET /api/jobs?mine=1` 의 `counts`.
- `PATCH /api/jobs/{id}` `{"sync_wanted": bool}`.
- 맞는 길이 없으면 GET 은 404, 나머지는 405(웹 화면을 함께 내는 STE — SPA 길이 GET 만 받는다).
"""

from __future__ import annotations

import argparse
import fnmatch
import hashlib
import json
import os
import re
import secrets
import subprocess
import tempfile
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from email import message_from_bytes
from email.message import Message
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, unquote

import httpx

from app.branding import DEFAULT_APP_SLUG

#: 이 설치가 STE 에 내미는 이름(`X-Heax-Client`) — 설정이 비면 `app_slug` 다.
CLIENT = DEFAULT_APP_SLUG
APP = "calculix"
#: 잡 폴더에서 STE · Slurm 이 쓰는 이름 — 입력으로 받지 않는다
#: (STE `jobs.RESERVED_INPUT_NAMES`).
RESERVED = frozenset(
    {
        "slurm.out",
        "slurm.err",
        "status",
        "job.sh",
        "scenario.ste.json",
        "stage.json",
        "summary.json",
    }
)
FINISHED = frozenset({"COMPLETED", "FAILED", "CANCELLED"})
ACTIVE = frozenset({"PENDING", "RUNNING", "CANCELLING"})
#: STE 업로드 합계 상한의 기본(`STE_MAX_UPLOAD_MB` 10240).
MAX_UPLOAD_BYTES = 10240 * 1024 * 1024
#: calculix 앱의 잡 시간 한도(`app.yaml` 의 `slurm.time`).
TIME_LIMIT_SECONDS = 8 * 3600
SOLUTION = "/data/SmartTwinSolutions/KooCalculiX"
#: `ste-run.sh` 가 신호로 멈춘 잡에 적는 메모.
INTERRUPTED = "끝나기 전에 신호로 중단됐다(취소 · 시간 초과)"
#: `ste-run.sh` 가 후처리만 실패한 완료에 적는 메모.
POST_FAILED = (
    "후처리(vtu · 요약)가 실패했다 — 해석 결과(.frd · .dat)는 남았다. "
    "slurm.out 의 [post] 줄을 볼 것"
)
#: 앱을 못 쓰는 STE 가 일반 사용자에게 보이는 까닭(`routes/apps.py`).
UNAVAILABLE = (
    "이 클러스터에는 이 솔버를 실행할 환경(솔루션 폴더 또는 해석기 이미지)이 갖춰져 있지 "
    "않습니다 — 관리자에게 문의하세요"
)
#: 입력 · 환경 거절의 메모(`ste-run.sh` · `run.sh`) — 종료 코드 2 · 3.
ENVIRONMENT = {
    "bad_input": (2, "주 입력(.inp)이 작업 폴더에 없다"),
    "solution_missing": (
        3,
        "KooCalculiX 솔루션 폴더에 run.sh 가 없다 — 솔루션을 반입할 것",
    ),
    "sif_missing": (
        3,
        "KooCalculiX 솔루션 폴더에 koo_calculix.sif 가 없다 — SIF 를 함께 반입할 것",
    ),
}
#: STE 가 공개하는 API 목록(`/openapi.json`)의 길 — 이 가짜가 받는 것.
OPENAPI_PATHS: dict[str, dict[str, Any]] = {
    "/api/health": {"get": {}},
    "/api/auth/sso": {"post": {}},
    "/api/auth/sso/verify": {"post": {}},
    "/api/auth/sso/revoke": {"post": {}},
    "/api/auth/me": {"get": {}},
    "/api/uploads": {"post": {}},
    "/api/uploads/{upload_id}/{filename}": {"put": {}},
    "/api/jobs": {"get": {}, "post": {}},
    "/api/jobs/{job_id}": {"get": {}, "delete": {}, "patch": {}},
    "/api/jobs/{job_id}/result": {"get": {}},
    "/api/jobs/{job_id}/summary": {"get": {}},
    "/api/jobs/{job_id}/result/file/{path}": {"get": {}},
    "/api/apps/{app_id}": {"get": {}},
    "/api/cluster": {"get": {}},
}


@dataclass
class Outcome:
    """잡 하나의 끝 — 러너가 돌려준다(결과 파일 · `ccx.log` 는 러너가 잡 폴더에 쓴다).
    `kind` 가 STE 의 어느 끝 모양인지 고른다 — `FakeSte._publish` 가 `run.sh` ·
    `ste-run.sh` · 폴러의 규칙대로 상태 · 종료 코드 · 단계 기록 · Slurm 로그로 바꾼다.

    - `ok` 정상 · `post_failed` 후처리만 실패 — COMPLETED · 0
    - `solver_failed` ccx 가 `*ERROR` 를 내거나 덜 끝남 — FAILED · 1 · `solver_failed`, 메모는
      첫 `*ERROR` 줄 또는 「종료 코드 N」(`rc`)
    - `oom` 메모리 초과로 ccx 만 죽음 — 위와 같고 메모 「종료 코드 137」 + slurm.err 의
      oom_kill
    - `oom_batch` 메모리 초과로 잡 셸까지 · `node_fail` 노드 장애 — 끝을 못 적음(FAILED · 없음)
    - `timeout` 시간 한도(Slurm 의 TERM) — CANCELLED · 143
    - `bad_input`(FAILED · 2) · `solution_missing` · `sif_missing`(FAILED · 3)
    - `unreadable` 단계 기록을 못 읽음 — FAILED · 0 · `stage_record_unreadable`
    """

    kind: str = "ok"
    rc: int = 0
    """ccx 의 종료 코드(`run.sh` 가 본 것) — 메모 「종료 코드 N」 에 쓴다."""
    note: str | None = None
    max_rss_mb: float | None = None


#: (잡 폴더 — 올린 덱이 들어 있고 ccx 가 거기서 돈다, STE 가 받은 인자) → 끝.
Runner = Callable[[Path, dict[str, Any]], Outcome]


def ccx_runner(folder: Path, params: dict[str, Any]) -> Outcome:
    """**진짜 ccx 로 푼다** — KooCalculiX `run.sh` 처럼: 잡 폴더에서 `ccx -i <주 입력>`,
    스레드는 `ncpu` 하나를 OMP · `CCX_NPROC_*` 모두에, 출력은 `ccx.log`. 실패 판정도 run.sh
    그대로(종료 코드 · `*ERROR` · `Job finished` 없음)."""
    from app.core.calculix import tools

    binary = tools.ccx_bin()
    deck = sorted(folder.glob("*.inp"))[0]
    threads = str(params.get("ncpu", 2))
    env = {
        "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
        "HOME": str(folder),
        "OMP_NUM_THREADS": threads,
        "CCX_NPROC_EQUATION_SOLVER": threads,
        "CCX_NPROC_RESULTS": threads,
        "CCX_NPROC_STIFFNESS": threads,
    }
    if os.environ.get(tools.LD_ENV):
        env["LD_LIBRARY_PATH"] = os.environ[tools.LD_ENV]
    try:
        done = subprocess.run(
            [str(binary), "-i", deck.stem],
            cwd=folder,
            env=env,
            capture_output=True,
            text=True,
            timeout=TIME_LIMIT_SECONDS,
        )
    except subprocess.TimeoutExpired:
        return Outcome("timeout")
    log = (done.stdout or "") + (done.stderr or "")
    (folder / "ccx.log").write_text(log, encoding="utf-8")
    if done.returncode == -9:
        return Outcome("oom", 137)
    if done.returncode != 0 or "*ERROR" in log or "Job finished" not in log:
        return Outcome("solver_failed", done.returncode)
    return Outcome()


def nodes(count: int = 24, cpus: int = 64, *, allocated: int = 0) -> list[dict[str, Any]]:
    """`slurm.nodes()` 꼴의 노드 목록."""
    return [
        {
            "name": f"node{at:02d}",
            "state": "idle" if not allocated else "mixed",
            "responding": True,
            "cpus": cpus,
            "cores": cpus,
            "threads_per_core": 1,
            "cpus_alloc": allocated,
            "cpus_idle": cpus - allocated,
            "cpus_other": 0,
            "memory_mb": 257000,
            "partition": "normal",
        }
        for at in range(1, count + 1)
    ]


def cluster_info(
    listed: list[dict[str, Any]] | None = None,
    *,
    controller: str = "ste-head-01",
    version: str = "23.11.4",
) -> dict[str, Any]:
    """`slurm.cluster_info()` 꼴 — 노드 목록에서 센다."""
    found = nodes() if listed is None else listed
    return {
        "cluster": "ste",
        "controller": controller,
        "version": version,
        "nodes": found,
        "nodes_total": len(found),
        "max_ncpu": max((one["cpus"] for one in found), default=1),
        "nodes_idle": sum(1 for one in found if one["state"] == "idle" and one["responding"]),
        "cpus_total": sum(one["cpus"] for one in found),
        "cpus_alloc": sum(one["cpus_alloc"] for one in found),
    }


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _iso(moment: datetime) -> str:
    return moment.isoformat().replace("+00:00", "Z")


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8", errors="replace") if path.is_file() else ""


@dataclass
class Job:
    id: str
    slurm_id: int
    owner: str
    owner_id: int
    app: str
    params: dict[str, Any]
    folder: Path
    """잡의 `result/` — 입력이 놓이고 ccx 가 돈다(STE 공유 모드)."""
    main: str
    created_at: str
    updated_at: str
    sync_wanted: int = 0
    source_ip: str = "127.0.0.1"
    state: str = "PENDING"
    exit_code: int | None = None
    failed_stage: str | None = None
    reason_code: str | None = None
    stages: list[dict[str, str]] | None = None
    max_rss_mb: float | None = None
    cancelling_left: int = 0


class FakeSte:
    """`handle(httpx.Request) → httpx.Response` — `httpx.MockTransport` 에 꽂거나 `serve` 로
    띄운다.

    `lazy=True`(시험 기본)면 상태를 물을 때마다 한 걸음씩 간다(PENDING → RUNNING → 러너를 돌려
    끝) — 스레드 없이 순서가 정해진다. `lazy=False` 면 제출하자마자 뒤에서 돈다(`serve` 용)."""

    def __init__(
        self,
        *,
        secret: str = "ste-secret",
        runner: Runner | None = None,
        lazy: bool = True,
        ccx_sha256: str | None = None,
        token_seconds: int = 43200,
        hold: bool = False,
    ) -> None:
        #: 위임 비밀 — STE 에 하나(`STE_SSO_SECRET`). 비우면 위임이 꺼진 STE(404).
        self.secret = secret
        #: 잡을 끝내지 않고 RUNNING 에 둔다 — 취소(E-4)를 보는 시험.
        self.hold = hold
        #: scancel 은 받았는데 잡이 큐에서 안 빠진다 — CANCELLING 에 머문다(「멈춘 것을 못
        #: 봤다」 를 보는 시험).
        self.ignore_cancel = False
        #: 취소(`DELETE`)를 받은 뒤 CANCELLING 으로 답할 상태 묻기 횟수 — 0 이면 다음 묻기에서
        #: CANCELLED · 143(STE 폴러가 10초마다 큐를 본다).
        self.cancelling_polls = 0
        #: 끝난 잡을 취소하면 CANCELLED 로 덮어쓴다 — 실제 STE(`jobs.cancel`)가 그렇다.
        self.overwrite_finished = True
        #: 취소 길의 답을 늘 이 코드로(405 = 경로가 틀린 클라이언트를 흉내 낸다).
        self.cancel_status: int | None = None
        #: 앱 — 없는 STE(404) · 쓸 수 없는 STE(관리자에게 보이는 까닭) · 앱 정보에 더 싣는 칸.
        self.app_missing = False
        self.app_unavailable: str | None = None
        self.app_extra: dict[str, Any] = {}
        #: 앱 schema 의 ncpu 상한 — `node_cpus` 면 대기열의 `max_ncpu`.
        self.app_ncpu_max: int | str | None = "node_cpus"
        #: STE 의 ccx 판 — slurm.out 의 `[ccx]` 줄 · 요약의 `solver`. 이 가짜는 이 기계의
        #: ccx 로 푼다.
        self.ccx_version = "2.21"
        #: 요약의 `case_digest.inp_sha256` 을 이것으로 — STE 가 다른 덱을 푼 것을 보는 시험.
        self.inp_digest: str | None = None
        #: 결과 파일을 몇 번 반만 보낸다({이름: 횟수}) — 헤드 NFS 가 덜 보인 것을 흉내 낸다.
        self.short_reads: dict[str, int] = {}
        #: 그 사람이 STE 에서 켜 둔 자동 동기화 — 제출 때 잡에 복사된다(`sync_wanted`).
        self.sync_wanted = False
        #: 공개 API 목록(`/openapi.json`) — `None` 이면 없는 판(404).
        self.openapi: dict[str, Any] | None = {
            "openapi": "3.1.0",
            "info": {"title": "Smart Twin Explorer", "version": "0.1.0"},
            "paths": {path: dict(ops) for path, ops in OPENAPI_PATHS.items()},
        }
        self.runner = runner or ccx_runner
        self.lazy = lazy
        self.ccx_sha256 = ccx_sha256
        self.token_seconds = token_seconds
        #: PUT 답에 `sha256` 맵을 싣나 — 끄면 옛 판(STE 4e2bf0b 전).
        self.put_sha256 = True
        #: 전송 중 손상 — 받은 바이트의 끝 한 바이트를 바꿔 둔다(PUT 답의 sha256 이 달라진다).
        self.mangle_put = False
        self.max_upload_bytes = MAX_UPLOAD_BYTES
        #: STE 에 없는 칸 — 켜면 잡 행에 싣는다(그런 판이 오면 읽는지 보는 시험).
        self.report_max_rss = False
        self.report_ccx_sha256 = False
        #: 대기열 요약(`slurm.cluster_info()` 꼴) — `None` 이면 slurm 조회가 실패하는 STE(503).
        self.cluster: dict[str, Any] | None = cluster_info()
        #: 시각 — 시험이 잡 길이(시간 한도)를 흉내 낼 때 바꾼다.
        self.clock: Callable[[], float] = time.time
        self.root = Path(tempfile.mkdtemp(prefix="fake-ste-"))
        self.lock = threading.RLock()
        self.tokens: dict[str, tuple[str, str]] = {}
        self.active: dict[tuple[str, str], str] = {}
        #: 이메일 → STE 계정 번호(JIT 로 만든다).
        self.accounts: dict[str, int] = {}
        self.names: dict[str, str] = {}
        #: 정지된 사람 → 403 의 문장.
        self.denied: dict[str, str] = {}
        self.uploads: dict[str, dict[str, Any]] = {}
        self.jobs: dict[str, Job] = {}
        self.slurm_ids = iter(range(4101, 10**6))
        #: 기록 — 시험이 본다.
        self.mints: list[tuple[str, str]] = []
        #: 회수 요청(`/api/auth/sso/revoke`, 문을 지난 것) — (이메일, client, 통로 전부였나).
        self.revokes: list[tuple[str, str, bool]] = []
        #: 낸 토큰 전부(죽인 것까지) — 작업 폴더 · 장부에 새지 않았나 보는 시험.
        self.issued: list[str] = []
        self.requests: list[tuple[str, str, str | None]] = []
        #: 모든 요청의 (메서드, 경로, 질의).
        self.queries: list[tuple[str, str, str]] = []
        #: 제출에 실려 온 인자(STE 가 버리기 전 그대로).
        self.submitted_params: list[dict[str, Any]] = []
        #: 제출 본문의 `content-type`.
        self.submit_types: list[str] = []
        #: PUT 의 `content-type` 머리.
        self.put_types: list[str] = []
        #: (잡, PATCH 본문).
        self.patches: list[tuple[str, dict[str, Any]]] = []
        #: 길 이름(`sso` · `submit` · `status` …) → 다음에 낼 상태 코드들 — 5xx 를 흉내 낸다.
        self.faults: dict[str, list[int]] = {}

    # --- 바깥에서 부르는 것 ---

    def revoke(self, email: str, client: str = CLIENT) -> None:
        """그 사람의 토큰을 죽인다 — 포털 · 다른 기계가 같은 client 로 새로 받은 것과 같다."""
        with self.lock:
            token = self.active.pop((email, client), None)
            if token:
                self.tokens.pop(token, None)

    def fault(self, route: str, *codes: int) -> None:
        """다음 `route` 요청 몇 번을 이 코드로 답한다(`sso` · `verify` · `revoke` · `me` ·
        `health` · `openapi` · `new_upload` · `put` · `submit` · `listing` · `status` ·
        `cancel` · `patch` · `result` · `summary` · `file` · `cluster` · `app`)."""
        self.faults.setdefault(route, []).extend(codes)

    def now(self) -> str:
        """STE 의 시각 꼴 — ISO, 초까지(`jobs._now`)."""
        return datetime.fromtimestamp(self.clock(), UTC).isoformat(timespec="seconds")

    # --- 길 ---

    def handle(self, request: httpx.Request) -> httpx.Response:
        path = unquote(request.url.path)
        at = path.find("/api/")
        if at >= 0:
            path = path[at:]
        elif path.endswith("/openapi.json"):
            path = "/openapi.json"
        method = request.method
        self.queries.append((method, request.url.path, unquote(request.url.query.decode())))
        routes: list[tuple[str, str, Callable[..., httpx.Response]]] = [
            ("GET", r"/api/health", self._health),
            ("GET", r"/openapi\.json", self._openapi),
            ("POST", r"/api/auth/sso", self._sso),
            ("POST", r"/api/auth/sso/verify", self._verify),
            ("POST", r"/api/auth/sso/revoke", self._revoke),
            ("GET", r"/api/auth/me", self._me),
            ("POST", r"/api/uploads", self._new_upload),
            ("PUT", r"/api/uploads/(?P<upload>[^/]+)/(?P<name>.+)", self._put),
            ("GET", r"/api/uploads/(?P<upload>[^/]+)", self._upload_view),
            ("GET", r"/api/jobs", self._listing),
            ("POST", r"/api/jobs", self._submit),
            ("GET", r"/api/jobs/(?P<job>[^/]+)", self._status),
            ("DELETE", r"/api/jobs/(?P<job>[^/]+)", self._cancel),
            ("PATCH", r"/api/jobs/(?P<job>[^/]+)", self._patch),
            ("GET", r"/api/jobs/(?P<job>[^/]+)/result", self._result),
            ("GET", r"/api/jobs/(?P<job>[^/]+)/summary", self._summary),
            ("GET", r"/api/jobs/(?P<job>[^/]+)/result/file/(?P<name>.+)", self._file),
            ("GET", r"/api/cluster", self._cluster),
            ("GET", r"/api/apps/(?P<app>[^/]+)", self._app),
        ]
        for want, pattern, route in routes:
            matched = re.fullmatch(pattern, path)
            if want != method or not matched:
                continue
            queued = self.faults.get(route.__name__.lstrip("_"))
            if queued:
                return _json({"detail": "가짜 STE 고장"}, queued.pop(0))
            with self.lock:
                return route(request, **matched.groupdict())
        self.requests.append((method, request.url.path, None))
        if method == "GET":
            return _json({"detail": "Not Found"}, 404)
        # 웹 화면을 함께 내는 STE 는 모든 길을 SPA 의 GET 으로 받는다 — 다른 메서드는 405.
        return _json({"detail": "Method Not Allowed"}, 405)

    def _owner(self, request: httpx.Request) -> str | None:
        head = request.headers.get("authorization", "")
        token = head.removeprefix("Bearer ").strip()
        found = self.tokens.get(token)
        owner = found[0] if found else None
        self.requests.append((request.method, request.url.path, owner))
        return owner

    # --- 위임 ---

    def _health(self, request: httpx.Request) -> httpx.Response:
        self.requests.append((request.method, request.url.path, None))
        return _json({"status": "ok"})

    def _openapi(self, request: httpx.Request) -> httpx.Response:
        self.requests.append((request.method, request.url.path, None))
        if self.openapi is None:
            return _json({"detail": "Not Found"}, 404)
        return _json(self.openapi)

    def _delegation(self, request: httpx.Request) -> tuple[str, httpx.Response | None]:
        """위임 창구 셋의 공통 문 — 꺼짐 404 · 비밀 401. (client, 거절 답)."""
        self.requests.append((request.method, request.url.path, None))
        client = _client_of(request.headers.get("x-heax-client", ""))
        if not self.secret:
            return client, _json({"detail": "Not Found"}, 404)
        given = request.headers.get("x-heax-gateway-secret", "")
        if not secrets.compare_digest(given, self.secret):
            return client, _json({"detail": "시크릿이 맞지 않는다"}, 401)
        return client, None

    def _email(self, request: httpx.Request) -> tuple[str, httpx.Response | None]:
        email = request.headers.get("x-heax-user-email", "").strip().lower()
        if "@" not in email:
            return email, _json({"detail": "X-Heax-User-Email 이 이메일 형식이 아니다"}, 401)
        return email, None

    def _public_user(self, email: str) -> dict[str, Any]:
        return {
            "id": self.accounts.get(email),
            "email": email,
            "name": self.names.get(email, ""),
            "role": "user",
            "status": "active",
            "created_at": "2026-12-01T00:00:00+00:00",
        }

    def _sso(self, request: httpx.Request) -> httpx.Response:
        client, refused = self._delegation(request)
        if refused is not None:
            return refused
        email, refused = self._email(request)
        if refused is not None:
            return refused
        if email in self.denied:
            return _json({"detail": self.denied[email]}, 403)
        self.accounts.setdefault(email, len(self.accounts) + 1)
        self.names[email] = unquote(request.headers.get("x-heax-user-name", "")).strip()
        previous = self.active.pop((email, client), None)
        if previous:
            self.tokens.pop(previous, None)
        token = secrets.token_urlsafe(24)
        self.tokens[token] = (email, client)
        self.active[(email, client)] = token
        self.issued.append(token)
        self.mints.append((email, client))
        return _json(
            {
                "access_token": token,
                "token_type": "bearer",
                "expires_in": self.token_seconds,
                "user": self._public_user(email),
            }
        )

    def _verify(self, request: httpx.Request) -> httpx.Response:
        """비밀이 맞나만 — 사람 · 토큰을 안 건드린다."""
        _, refused = self._delegation(request)
        if refused is not None:
            return refused
        return httpx.Response(204)

    def _revoke(self, request: httpx.Request) -> httpx.Response:
        """STE `sso_revoke` — 꺼짐 404 · 비밀 401 · 이메일 꼴 401, 없는 사람은 `revoked: 0`
        (멱등). 기본은 부른 client 의 토큰만, `X-Heax-Revoke-All: 1` 이면 통로와 상관없이
        전부."""
        client, refused = self._delegation(request)
        if refused is not None:
            return refused
        email, refused = self._email(request)
        if refused is not None:
            return refused
        every = request.headers.get("x-heax-revoke-all") == "1"
        self.revokes.append((email, client, every))
        gone = [key for key in self.active if key[0] == email and (every or key[1] == client)]
        for key in gone:
            self.tokens.pop(self.active.pop(key), None)
        return _json({"ok": True, "revoked": len(gone)})

    def _me(self, request: httpx.Request) -> httpx.Response:
        owner = self._owner(request)
        if owner is None:
            return _json({"detail": "인증이 필요하다"}, 401)
        return _json(self._public_user(owner))

    # --- 업로드 ---

    def _upload_body(self, upload: str) -> dict[str, Any]:
        found = self.uploads[upload]
        files: dict[str, bytes] = found["files"]
        return {
            "id": upload,
            "owner_id": self.accounts.get(found["owner"]),
            "expires_at": found["expires_at"],
            "used_at": found["used_at"],
            "files": sorted(files),
            "bytes": sum(len(raw) for raw in files.values()),
            "sha256": {name: hashlib.sha256(raw).hexdigest() for name, raw in files.items()},
        }

    def _new_upload(self, request: httpx.Request) -> httpx.Response:
        owner = self._owner(request)
        if owner is None:
            return _json({"detail": "인증이 필요하다"}, 401)
        upload = _hex_id(self.uploads)
        self.uploads[upload] = {
            "owner": owner,
            "files": {},
            "used_at": None,
            "expires_at": _iso(datetime.now(UTC) + timedelta(hours=24)),
        }
        return _json(
            {
                **self._upload_body(upload),
                "ticket": secrets.token_urlsafe(16),
                "put_path": f"/api/uploads/{upload}/{{filename}}",
            },
            201,
        )

    def _put(self, request: httpx.Request, upload: str, name: str) -> httpx.Response:
        owner = self._owner(request)
        if owner is None:
            return _json({"detail": "인증이 필요하다"}, 401)
        found = self.uploads.get(upload)
        if found is None or found["owner"] != owner:
            return _json({"detail": "업로드를 찾지 못했다"}, 404)
        if found["used_at"]:
            return _json({"detail": "이미 제출에 쓴 업로드다"}, 409)
        if "/" in name or name.startswith(".") or name in RESERVED:
            return _json({"detail": f"쓸 수 없는 파일 이름: {name!r}"}, 400)
        self.put_types.append(request.headers.get("content-type", ""))
        data = request.read()
        if self.mangle_put:
            data = data[:-1] + bytes([(data[-1] if data else 0) ^ 0x01])
        files: dict[str, bytes] = found["files"]
        total = sum(len(raw) for other, raw in files.items() if other != name) + len(data)
        if total > self.max_upload_bytes:
            return _json({"detail": "업로드 합계가 상한을 넘는다"}, 413)
        files[name] = data
        body: dict[str, Any] = {
            "id": upload,
            "file": name,
            "bytes": total,
            "files": sorted(files),
        }
        if self.put_sha256:
            body["sha256"] = self._upload_body(upload)["sha256"]
        return _json(body)

    def _upload_view(self, request: httpx.Request, upload: str) -> httpx.Response:
        owner = self._owner(request)
        found = self.uploads.get(upload)
        if owner is None:
            return _json({"detail": "인증이 필요하다"}, 401)
        if found is None or found["owner"] != owner:
            return _json({"detail": "업로드를 찾지 못했다"}, 404)
        return _json(self._upload_body(upload))

    # --- 잡 ---

    def _submit(self, request: httpx.Request) -> httpx.Response:
        owner = self._owner(request)
        if owner is None:
            return _json({"detail": "인증이 필요하다"}, 401)
        kind = request.headers.get("content-type", "")
        self.submit_types.append(kind.split(";")[0])
        form, files = _form(kind, request.read())
        if not form.get("app"):
            missing = {"type": "missing", "loc": ["body", "app"], "msg": "Field required"}
            return _json({"detail": [missing]}, 422)
        app = form["app"]
        if app != APP or self.app_missing:
            return _json({"detail": f"알 수 없는 앱: {app}"}, 404)
        upload = None
        inputs = list(files)
        if form.get("upload_id"):
            upload = self.uploads.get(form["upload_id"])
            if upload is None or upload["owner"] != owner:
                # 업로드 주인과 제출자가 다르면 404 — 남의 업로드가 있는지조차 말하지 않는다.
                return _json({"detail": "업로드가 없다"}, 404)
            if upload["used_at"]:
                return _json({"detail": "이미 제출된 업로드다"}, 409)
            if not upload["files"]:
                return _json({"detail": "업로드에 파일이 없다"}, 400)
            inputs += sorted(upload["files"].items())
        elif not files:
            return _json({"detail": "files 또는 upload_id 가 필요하다"}, 400)
        try:
            given = json.loads(form.get("params") or "{}")
        except ValueError as failure:
            return _json({"detail": f"params 가 JSON 이 아니다: {failure}"}, 400)
        self.submitted_params.append(dict(given) if isinstance(given, dict) else {})
        if self.app_unavailable is not None:
            return _json(
                {
                    "detail": "이 클러스터에는 이 솔버를 실행할 환경(솔루션 폴더 또는 해석기 "
                    "이미지)이 갖춰져 있지 않다 — 관리자에게 문의할 것"
                },
                400,
            )
        if self.cluster is None:
            return _json({"detail": "제출 실패: sinfo 가 답하지 않는다"}, 503)
        clean, problem = self._params(given if isinstance(given, dict) else {})
        if problem:
            return _json({"detail": problem}, 400)
        names = [Path(name).name for name, _ in inputs]
        taken = sorted(set(names) & RESERVED)
        if taken:
            return _json({"detail": f"입력 파일 이름으로 쓸 수 없다: {taken[0]}"}, 400)
        main = next(
            (
                one
                for one in names
                if fnmatch.fnmatch(one, "*.inp") and not one.startswith(".")
            ),
            None,
        )
        if main is None:
            return _json(
                {"detail": "주 입력 파일을 찾지 못했다 (앱 정의의 inputs.pattern 확인)"}, 400
            )
        if upload is not None:
            upload["used_at"] = _iso(datetime.now(UTC))
        job = _hex_id(self.jobs)
        folder = self.root / job / "result"
        folder.mkdir(parents=True)
        for name, data in inputs:
            (folder / Path(name).name).write_bytes(data)
        stamp = self.now()
        self.jobs[job] = Job(
            job,
            next(self.slurm_ids),
            owner,
            self.accounts.get(owner, 0),
            APP,
            clean,
            folder,
            main,
            stamp,
            stamp,
            sync_wanted=int(self.sync_wanted),
        )
        if not self.lazy:
            threading.Thread(target=self._run, args=(self.jobs[job],), daemon=True).start()
        return _json(self._row(self.jobs[job]))

    def _params(self, given: dict[str, Any]) -> tuple[dict[str, Any], str | None]:
        """앱 schema 대로(STE `registry.validate_params`) — `ncpu` 하나, 모르는 키는 조용히
        버린다."""
        raw = given.get("ncpu")
        if raw is None:
            raw = 2
        try:
            value = int(raw)
        except (TypeError, ValueError):
            return {}, f"ncpu: 정수여야 한다 (받은 값 {raw!r})"
        top = self.app_ncpu_max
        if top == "node_cpus":
            top = int((self.cluster or {}).get("max_ncpu") or 1)
        if value < 1:
            return {}, f"ncpu: 최소 1 (받은 값 {value})"
        if isinstance(top, int) and value > top:
            return {}, f"ncpu: 최대 {top} (받은 값 {value})"
        return {"ncpu": value}, None

    def _job(self, request: httpx.Request, job: str) -> Job | httpx.Response:
        owner = self._owner(request)
        if owner is None:
            return _json({"detail": "인증이 필요하다"}, 401)
        found = self.jobs.get(job)
        if found is None or found.owner != owner:
            return _json({"detail": job}, 404)
        return found

    def _row(self, job: Job) -> dict[str, Any]:
        """잡 행 — 실제 STE 의 행처럼 낸 사람 메일 · 주소가 실린다(우리 장부로 옮기지
        않는다)."""
        row: dict[str, Any] = {
            "id": job.id,
            "slurm_id": job.slurm_id,
            "app": job.app,
            "state": job.state,
            "exit_code": job.exit_code,
            "params": dict(job.params),
            "submitted_by": job.owner,
            "owner_id": job.owner_id,
            "source_ip": job.source_ip,
            "created_at": job.created_at,
            "updated_at": job.updated_at,
            "sync_wanted": job.sync_wanted,
            "synced_at": None,
            "synced_device": None,
            "purged_at": None,
            "failed_stage": job.failed_stage,
            "reason_code": job.reason_code,
            "stages": job.stages,
            "workdir": str(job.folder.parent),
            "has_result": job.folder.is_dir(),
        }
        if self.report_max_rss:
            row["max_rss_mb"] = job.max_rss_mb
        if self.report_ccx_sha256:
            row["ccx_sha256"] = self._sha()
        return row

    def _listing(self, request: httpx.Request) -> httpx.Response:
        """잡 목록 — 사람 토큰은 늘 자기 잡만(`mine` 이어도 같다). `counts` 는 상태별 건수에
        `all` · `active`."""
        owner = self._owner(request)
        if owner is None:
            return _json({"detail": "인증이 필요하다"}, 401)
        asked = parse_qs(request.url.query.decode())
        limit = int((asked.get("limit") or ["50"])[0])
        mine = [one for one in self.jobs.values() if one.owner == owner]
        counts: dict[str, int] = {}
        for one in mine:
            counts[one.state] = counts.get(one.state, 0) + 1
        counts["all"] = len(mine)
        counts["active"] = sum(one.state in ACTIVE for one in mine)
        items = [{**self._row(one), "mine": True} for one in mine[:limit]]
        for item in items:
            item.pop("stages", None)
        return _json(
            {
                "items": items,
                "total": len(mine),
                "limit": limit,
                "offset": 0,
                "counts": counts,
                "scope": "mine",
            }
        )

    def _status(self, request: httpx.Request, job: str) -> httpx.Response:
        found = self._job(request, job)
        if isinstance(found, httpx.Response):
            return found
        self._step(found)
        asked = parse_qs(request.url.query.decode())
        lines = int((asked.get("log_lines") or ["100"])[0])
        out = _read(found.folder / "slurm.out").splitlines()
        return _json({**self._row(found), "log": "\n".join(out[-lines:])})

    def _step(self, job: Job) -> None:
        """상태를 물을 때 한 걸음 — 취소 중이면 큐에서 빠지고(CANCELLED · 143), `lazy` 면
        PENDING → RUNNING → 끝."""
        if job.state == "CANCELLING":
            if self.ignore_cancel:
                return
            if job.cancelling_left > 0:
                job.cancelling_left -= 1
                return
            self._cancelled(job)
            return
        if not self.lazy:
            return
        if job.state == "PENDING":
            job.state, job.updated_at = "RUNNING", self.now()
        elif job.state == "RUNNING" and not self.hold:
            self._finish(job)

    def _cancel(self, request: httpx.Request, job: str) -> httpx.Response:
        """`DELETE /api/jobs/{id}` — 도는 잡은 scancel(CANCELLING), **끝난 잡은 CANCELLED 로
        덮어쓴다**(STE `jobs.cancel`). 답은 지금 행."""
        if self.cancel_status is not None:
            self.requests.append((request.method, request.url.path, None))
            words = {404: "Not Found", 405: "Method Not Allowed"}
            return _json(
                {"detail": words.get(self.cancel_status, "가짜 STE")}, self.cancel_status
            )
        found = self._job(request, job)
        if isinstance(found, httpx.Response):
            return found
        if found.state in ACTIVE:
            found.state, found.updated_at = "CANCELLING", self.now()
            found.cancelling_left = self.cancelling_polls
        elif self.overwrite_finished:
            found.state, found.updated_at = "CANCELLED", self.now()
        return _json(self._row(found))

    def _patch(self, request: httpx.Request, job: str) -> httpx.Response:
        found = self._job(request, job)
        if isinstance(found, httpx.Response):
            return found
        try:
            body = json.loads(request.read() or b"null")
        except ValueError:
            body = None
        if not isinstance(body, dict) or not isinstance(body.get("sync_wanted"), bool):
            missing = {"type": "missing", "loc": ["body", "sync_wanted"], "msg": "required"}
            return _json({"detail": [missing]}, 422)
        self.patches.append((job, body))
        found.sync_wanted = int(body["sync_wanted"])
        return _json(self._row(found))

    def _result(self, request: httpx.Request, job: str) -> httpx.Response:
        found = self._job(request, job)
        if isinstance(found, httpx.Response):
            return found
        files = [
            {
                "name": str(path.relative_to(found.folder)),
                "size": path.stat().st_size,
                "mtime": round(path.stat().st_mtime, 3),
            }
            for path in sorted(found.folder.rglob("*"))
            if path.is_file() and not path.name.endswith(".part")
        ]
        return _json({"id": job, "files": files})

    def _summary(self, request: httpx.Request, job: str) -> httpx.Response:
        """STE 의 판정에 앱이 남긴 요약(`summary.json`)을 얹는다 — 판정 칸은 STE 값이
        이긴다."""
        found = self._job(request, job)
        if isinstance(found, httpx.Response):
            return found
        app: dict[str, Any] = {}
        if found.state in FINISHED:
            with_summary = found.folder / "summary.json"
            if with_summary.is_file():
                app = json.loads(with_summary.read_text(encoding="utf-8"))
        ste = {
            "job_id": found.id,
            "app": found.app,
            "state": found.state,
            "exit_code": found.exit_code,
            "failed_stage": found.failed_stage,
            "reason_code": found.reason_code,
            "stages": found.stages,
            "report": None,
        }
        return _json(
            {**ste, "metrics": None, "verdict": None, "case_digest": None, **app, **ste}
        )

    def _file(self, request: httpx.Request, job: str, name: str) -> httpx.Response:
        """결과 — 잡 `result/` 기준 상대 경로(하위 폴더도). 폴더 밖은 없는 것으로."""
        found = self._job(request, job)
        if isinstance(found, httpx.Response):
            return found
        parts = name.split("/")
        if any(part in ("", ".", "..") for part in parts):
            return _json({"detail": "파일이 없다"}, 404)
        target = found.folder.joinpath(*parts)
        if not target.resolve().is_relative_to(found.folder.resolve()) or not target.is_file():
            return _json({"detail": "파일이 없다"}, 404)
        data = target.read_bytes()
        if self.short_reads.get(name):
            self.short_reads[name] -= 1
            data = data[: len(data) // 2]
        return httpx.Response(200, content=data)

    def _cluster(self, request: httpx.Request) -> httpx.Response:
        owner = self._owner(request)
        if owner is None:
            return _json({"detail": "인증이 필요하다"}, 401)
        if self.cluster is None:
            return _json({"detail": "클러스터 조회 실패: sinfo 가 답하지 않는다"}, 503)
        return _json(self.cluster)

    def _app(self, request: httpx.Request, app: str) -> httpx.Response:
        """앱 정보 — 실제 STE 의 꼴(`routes/apps.py`). 지문 칸은 없다."""
        owner = self._owner(request)
        if owner is None:
            return _json({"detail": "인증이 필요하다"}, 401)
        if app != APP or self.app_missing:
            return _json({"detail": f"알 수 없는 앱: {app}"}, 404)
        ncpu = {
            "key": "ncpu",
            "type": "int",
            "default": 2,
            "min": 1,
            "max": self.app_ncpu_max,
            "choices": None,
            "doc": "OpenMP 스레드 수 — ccx 는 한 노드 안에서만 병렬로 돈다",
        }
        return _json(
            {
                "id": APP,
                "name": "CalculiX 유한요소 해석 (ccx 2.23, OpenMP) — Abaqus 꼴 .inp",
                "runtime": "solution",
                "mpi_mode": None,
                "license": {},
                "schema": {
                    "inputs": [{"key": "main", "pattern": "*.inp", "role": "primary"}],
                    "params": [ncpu],
                },
                "available": self.app_unavailable is None,
                "unavailable_reason": UNAVAILABLE
                if self.app_unavailable is not None
                else None,
                "workdir": "shared",
                "solution": "KooCalculiX",
                **self.app_extra,
            }
        )

    # --- 잡이 도는 일 ---

    def _run(self, job: Job) -> None:
        time.sleep(0.05)
        with self.lock:
            if job.state != "PENDING":
                return
            job.state, job.updated_at = "RUNNING", self.now()
        if self.hold:
            return
        self._finish(job)

    def _finish(self, job: Job) -> None:
        outcome = self.runner(job.folder, dict(job.params))
        with self.lock:
            if job.state == "CANCELLING":
                self._cancelled(job)
            elif job.state == "RUNNING":
                self._publish(job, outcome)

    def _cancelled(self, job: Job) -> None:
        """scancel 된 잡이 큐에서 빠졌다 — 잡 스크립트의 trap 이 143 을 적고 `ste-run.sh` 가
        「신호로 중단」 단계를 남긴다."""
        stage = {
            "stage": "calculix",
            "status": "fail",
            "reason_code": "interrupted",
            "note": INTERRUPTED,
        }
        _append(
            job.folder / "slurm.err",
            f"slurmstepd: error: *** JOB {job.slurm_id} ON node01 CANCELLED AT "
            f"{self.now()} ***",
        )
        (job.folder / "stage.json").write_text(json.dumps([stage], ensure_ascii=False))
        job.state, job.exit_code, job.stages = "CANCELLED", 143, [stage]
        job.updated_at = self.now()

    def _publish(self, job: Job, outcome: Outcome) -> None:
        """러너가 본 일 → STE 가 내보일 끝. `run.sh`(실패 판정 · 사유) → `ste-run.sh`(단계
        기록) → 잡 스크립트의 trap(종료 코드 + stage.json) → 폴러(`jobs.reconcile`) 차례
        그대로."""
        folder, kind = job.folder, outcome.kind
        ncpu = job.params.get("ncpu", 2)
        log = _read(folder / "ccx.log")
        out = [f"[ste-run] 솔루션 — {SOLUTION}/run.sh · 스레드 {ncpu}"]
        err: list[str] = []
        stage: dict[str, str] | None = {"stage": "calculix", "status": "ok"}
        rc: int | None = 0
        if kind in ENVIRONMENT:
            rc, default = ENVIRONMENT[kind]
            stage = {
                "stage": "calculix",
                "status": "fail",
                "reason_code": kind,
                "note": outcome.note or default,
            }
        else:
            out.append(
                f"[ccx] {job.main} · 스레드 {ncpu} · This is Version {self.ccx_version}"
            )
            out += log.splitlines()
        if kind in ("ok", "post_failed"):
            out.append("[post] .frd → .vtu · 잡 요약")
            if kind == "ok":
                self._write_summary(job)
                out.append("[ccx] 완료")
            else:
                err.append("[post] 후처리가 실패했다 — 해석 결과(.frd · .dat)는 남았다")
                stage = {"stage": "calculix", "status": "ok", "note": POST_FAILED}
            out.append("[ste-run] 완료")
        elif kind in ("solver_failed", "oom"):
            code = 137 if kind == "oom" else outcome.rc
            first = next((one.strip() for one in log.splitlines() if "*ERROR" in one), None)
            default = f"ccx 가 끝까지 가지 못했다(종료 코드 {code}) — ccx.log 를 볼 것"
            note = outcome.note or (default if kind == "oom" else first or default)
            err.append(f"ERROR: {note}")
            if kind == "oom":
                err.append(_oom_line(job.slurm_id))
            stage = {
                "stage": "calculix",
                "status": "fail",
                "reason_code": "solver_failed",
                "note": note,
            }
            rc = 1
        elif kind == "timeout":
            rc = 143
            stage = {
                "stage": "calculix",
                "status": "fail",
                "reason_code": "interrupted",
                "note": INTERRUPTED,
            }
            err.append(
                f"slurmstepd: error: *** JOB {job.slurm_id} ON node01 CANCELLED AT "
                f"{self.now()} DUE TO TIME LIMIT ***"
            )
        elif kind in ("oom_batch", "node_fail"):
            rc, stage = None, None
            err.append(
                _oom_line(job.slurm_id)
                if kind == "oom_batch"
                else f"slurmstepd: error: *** JOB {job.slurm_id} ON node01 CANCELLED AT "
                f"{self.now()} DUE TO NODE FAILURE ***"
            )
        elif kind == "unreadable":
            stage = None
        (folder / "slurm.out").write_text("\n".join(out) + "\n", encoding="utf-8")
        (folder / "slurm.err").write_text("".join(f"{one}\n" for one in err), encoding="utf-8")
        if stage is not None:
            (folder / "stage.json").write_text(json.dumps([stage], ensure_ascii=False))
        job.max_rss_mb = outcome.max_rss_mb
        job.updated_at = self.now()
        # 폴러의 판정(`jobs.reconcile`).
        if kind in ("oom_batch", "node_fail"):
            job.state, job.exit_code = "FAILED", None
        elif kind == "unreadable":
            job.state, job.exit_code, job.reason_code = "FAILED", 0, "stage_record_unreadable"
        elif rc == 143:
            job.state, job.exit_code, job.stages = "CANCELLED", 143, [stage] if stage else None
        elif stage is not None and stage["status"] == "fail":
            job.state, job.exit_code, job.stages = "FAILED", rc, [stage]
            job.failed_stage, job.reason_code = stage["stage"], stage.get("reason_code")
        else:
            job.state, job.exit_code = ("COMPLETED" if rc == 0 else "FAILED"), rc
            job.stages = [stage] if stage else None

    def _write_summary(self, job: Job) -> None:
        """KooCalculiX `ccx_post.py` 의 잡 요약."""
        summary = {
            "solver": f"CalculiX ccx {self.ccx_version}",
            "metrics": {"steps": None, "increments": None, "vtu_files": 0},
            "verdict": None,
            "case_digest": {"inp_sha256": self.inp_digest or _sha256(job.folder / job.main)},
            "units": "입력 그대로(ccx 는 단위를 모른다)",
        }
        (job.folder / "summary.json").write_text(
            json.dumps(summary, ensure_ascii=False), encoding="utf-8"
        )

    def _sha(self) -> str | None:
        if self.ccx_sha256 is not None:
            return self.ccx_sha256
        if self.runner is ccx_runner:
            from app.core.calculix import tools

            self.ccx_sha256 = _sha256(tools.ccx_bin())
        return self.ccx_sha256


def _client_of(raw: str) -> str:
    """STE 가 client 이름을 접는 꼴(`routes/authn.py` 의 `_client_of`)."""
    safe = "".join(one for one in raw.strip().lower() if one.isalnum() or one in "-_")[:32]
    return safe or "web"


def _form(kind: str, raw: bytes) -> tuple[dict[str, str], list[tuple[str, bytes]]]:
    """제출 본문 → (폼 칸, 파일). urlencoded · multipart 만 읽는다(STE 의 `Form` · `File`)."""
    if kind.startswith("application/x-www-form-urlencoded"):
        decoded = parse_qs(raw.decode("utf-8"), keep_blank_values=True)
        return {key: values[0] for key, values in decoded.items()}, []
    if not kind.startswith("multipart/form-data"):
        return {}, []
    message = message_from_bytes(f"Content-Type: {kind}\r\n\r\n".encode() + raw)
    fields: dict[str, str] = {}
    files: list[tuple[str, bytes]] = []
    parts = message.get_payload()
    for part in parts if isinstance(parts, list) else []:
        if not isinstance(part, Message):
            continue
        name = part.get_param("name", header="content-disposition")
        payload = part.get_payload(decode=True)
        data = payload if isinstance(payload, bytes) else b""
        filename = part.get_filename()
        if filename:
            files.append((filename, data))
        elif isinstance(name, str):
            fields[name] = data.decode("utf-8")
    return fields, files


def _oom_line(slurm_id: int) -> str:
    """Slurm 이 메모리 초과를 slurm.err 에 적는 꼴."""
    return (
        f"slurmstepd: error: Detected 1 oom_kill event in StepId={slurm_id}.batch. "
        "Some of the step tasks have been OOM Killed."
    )


def _append(path: Path, line: str) -> None:
    with path.open("a", encoding="utf-8") as out:
        out.write(line + "\n")


def _hex_id(taken: dict[str, Any]) -> str:
    """STE 의 번호 — 12자리 16진(`301e2c766da6`). Slurm 번호가 아니다."""
    while True:
        made = secrets.token_hex(6)
        if made not in taken:
            return made


def _json(body: Any, status: int = 200) -> httpx.Response:
    return httpx.Response(status, json=body)


def serve(
    fake: FakeSte, host: str = "127.0.0.1", port: int = 0
) -> tuple[ThreadingHTTPServer, str]:
    """진짜 HTTP 로 띄운다(다른 프로세스 — 단계 실행기 · 개발 서버가 부를 때). (서버, 주소)."""

    class Handler(BaseHTTPRequestHandler):
        def _any(self) -> None:
            length = int(self.headers.get("Content-Length") or 0)
            body = self.rfile.read(length) if length else b""
            request = httpx.Request(
                self.command,
                f"http://{host}{self.path}",
                headers=dict(self.headers.items()),
                content=body,
            )
            response = fake.handle(request)
            payload = response.content
            self.send_response(response.status_code)
            self.send_header(
                "Content-Type",
                response.headers.get("content-type", "application/octet-stream"),
            )
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        do_GET = do_POST = do_PUT = do_DELETE = do_PATCH = _any

        def log_message(self, *_: Any) -> None:
            return

    server = ThreadingHTTPServer((host, port), Handler)
    threading.Thread(target=server.serve_forever, name="fake-ste", daemon=True).start()
    return server, f"http://{host}:{server.server_port}"


def main() -> None:
    parser = argparse.ArgumentParser(description="가짜 STE(진짜 ccx 로 푼다)")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8097)
    parser.add_argument("--secret", default="dev-ste-secret")
    args = parser.parse_args()
    fake = FakeSte(secret=args.secret, lazy=False)
    server, url = serve(fake, args.host, args.port)
    print(f"가짜 STE {url} — 잡 폴더 {fake.root}", flush=True)
    try:
        threading.Event().wait()
    except KeyboardInterrupt:
        server.shutdown()


if __name__ == "__main__":
    main()
