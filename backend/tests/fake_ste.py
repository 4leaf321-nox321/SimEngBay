"""가짜 STE — SimEngBay 가 부르는 STE(SmartTwinExplorer) REST 를 흉내 낸다(요청서
2026-11-24 E-1 · E-3 시험용, 2026-12-18 실제 모양에 다시 맞춤).

    # 개발 서버를 여기에 붙일 때
    python -m tests.fake_ste --port 8097 --secret dev-ste-secret

그다음 개발 `.env` 에 `STE_BASE_URL=http://127.0.0.1:8097` · `STE_SSO_SECRET=dev-ste-secret`
을 적으면 `solve_on: ste` 작업이 이 가짜로 간다. 잡은 **이 기계의 ccx 로 진짜
푼다**(`ccx_runner`).

**진짜 STE 와 같게 하는 것** — 근거는 운영 STE 에 붙어 돈 클라이언트(HWAXPortal
`ste_credential.py` · HWAXMcpGateway `gateway.py` 와 그 시험의 STE 가짜)와 HWAXPortal
문서가 STE 소스를 인용한 곳(`docs/ste-cae00` · `docs/ste-stepforge-1117`). 같은 조직의
SmartTwinCluster(stcx 대시보드)는 **다른 서버**라 본뜨지 않는다(`kst_` 토큰 · `username`
칸 · 이메일 앞부분 규칙이 그쪽 것이었다):

- 위임 `POST /api/auth/sso`: **비밀은 하나**(STE 의 `STE_SSO_SECRET` — 포털 · 게이트웨이와
  같은 값), client 별 비밀은 요청서 S-1 모드(`secrets_by_client`). 비밀이 없으면 위임이 꺼진
  것(404). 머리 넷, 처음 보는 이메일은 계정을 만든다(JIT), **같은 (사람, client)의 직전
  토큰은 죽인다**, 거절 목록의 사람은 403 + 한 줄. 답은 `{access_token, expires_in}`.
  client 허용 목록은 손잡이(`allowed_clients` — 있는지 모른다). `POST
  /api/auth/sso/verify`(204 · 401 · 404 — 사람 · 토큰을 안 건드린다) · `POST
  /api/auth/sso/revoke`(200) · `GET /api/auth/me` · `GET /api/health`(인증 없음).
- 업로드: 만들기 **201** `{id(12자리 16진), owner_id, expires_at(ISO), used_at, files: [],
  bytes: 0, sha256: {}, ticket, put_path}`. PUT 은 `{id, file, bytes(업로드 합계), files:
  [이름], sha256: {이름: hex}}` — `sha256` 은 새 판부터라 끄는 손잡이(`put_sha256`), 합계
  상한(`max_upload_bytes`, STE 기본 10240 MB). 주인 = 제출자(다르면 404), 한 번만(제출 뒤
  409), 평평한 이름 · 점으로 시작 금지 · 예약 이름.
- 잡: 번호는 12자리 16진. `PENDING → RUNNING → COMPLETED · FAILED · CANCELLED` — **상태
  낱말은 다섯뿐**이다. 메모리 · 시간 초과는 FAILED + 종료 코드(값은 STE 답(Q4)까지 짐작 —
  `oom_exit_code` · `timeout_exit_code`), `reason_code` 는 있는 판 · 없는 판
  (`reason_codes`). STE 에는 Slurm accounting 이 없어 **최대 메모리(`max_rss_mb`) · ccx
  지문(`ccx_sha256`) 칸은 기본으로 싣지 않는다**(`report_max_rss` · `report_ccx_sha256` 로
  켠다). 잡 행에는 `submitted_by` · `source_ip` · `owner_id` · `app` 이 실린다. 주인만
  본다(남의 잡은 404). `*ERROR` 면 FAILED(요청서 A-4).
- 결과 `GET /api/jobs/{id}/result/file/{경로}` — 잡 폴더 기준 하위 경로도 받는다.
- 대기열 `GET /api/cluster` — 확인된 칸은 `nodes_total` · `controller`(헤드 호스트 이름)
  뿐이고, 내 잡 수(`mine`)는 없다(손잡이 `cluster_mine`).
- 인자는 A-2 표의 다섯 개만 받는다(환경 변수를 자유롭게 받는 인자는 없다 — S-2).

경로 중 **짐작인 것**(제출 · 상태 · 취소 · 앱 정보)은 `ste.py` 의 `ENDPOINTS` 와 같은
꼴이다 — 진짜 STE 의 답을 받으면 둘을 함께 고친다.
"""

from __future__ import annotations

import argparse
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
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, unquote

import httpx

from app.branding import DEFAULT_APP_SLUG

#: 이 설치가 STE 에 내미는 이름(`X-Heax-Client`) — 설정이 비면 `app_slug` 다.
CLIENT = DEFAULT_APP_SLUG
RESERVED = {"slurm.out", "status", "job.sh"}
PARAMS = {"deck", "threads", "equation_solver_threads", "mem_gb", "time_limit_min"}
#: STE 가 내는 끝 상태 — 셋뿐이다.
FINISHED = {"COMPLETED", "FAILED", "CANCELLED"}
ERROR_MARK = re.compile(r"\*ERROR|not converged|too many iterations", re.IGNORECASE)
#: STE 업로드 합계 상한의 기본(`STE_MAX_UPLOAD_MB` 10240).
MAX_UPLOAD_BYTES = 10240 * 1024 * 1024


@dataclass
class Outcome:
    """잡 하나의 끝 — 러너가 돌려준다. 결과 파일은 러너가 잡 폴더에 쓴다.

    `state` 는 **러너가 본 일**이라 Slurm 낱말(`OUT_OF_MEMORY` · `TIMEOUT` · `NODE_FAIL` …)도
    받는다 — STE 가 내보일 때는 다섯 낱말로 접는다(`FakeSte._publish`)."""

    state: str = "COMPLETED"
    exit_code: int | None = 0
    reason_code: str | None = None
    max_rss_mb: float | None = None


#: (잡 폴더 — 올린 덱이 들어 있다, 인자) → 끝.
Runner = Callable[[Path, dict[str, Any]], Outcome]


def ccx_runner(folder: Path, params: dict[str, Any]) -> Outcome:
    """**진짜 ccx 로 푼다** — STE 앱 `calculix` 의 약속(요청서 A-2) 그대로: 작업 폴더에서 `ccx
    <deck>`, `OMP_NUM_THREADS` = threads, `CCX_NPROC_EQUATION_SOLVER` =
    equation_solver_threads, 표준 출력 · 오류는 `ccx.out`."""
    from app.core.calculix import tools

    binary = tools.ccx_bin()
    env = {
        "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
        "HOME": str(folder),
        "OMP_NUM_THREADS": str(params.get("threads", 2)),
        "CCX_NPROC_EQUATION_SOLVER": str(
            params.get("equation_solver_threads", params.get("threads", 2))
        ),
    }
    if os.environ.get(tools.LD_ENV):
        env["LD_LIBRARY_PATH"] = os.environ[tools.LD_ENV]
    try:
        done = subprocess.run(
            [str(binary), str(params.get("deck", "model"))],
            cwd=folder,
            env=env,
            capture_output=True,
            text=True,
            timeout=60 * int(params.get("time_limit_min", 60)),
        )
    except subprocess.TimeoutExpired:
        return Outcome("TIMEOUT", None, "timeout")
    log = (done.stdout or "") + (done.stderr or "")
    (folder / "ccx.out").write_text(log, encoding="utf-8")
    if done.returncode == -9:
        return Outcome("OUT_OF_MEMORY", None, "out_of_memory")
    if done.returncode != 0:
        return Outcome("FAILED", done.returncode, "exit_code")
    if ERROR_MARK.search(log):
        reason = "ccx_error" if "*ERROR" in log.upper() else "not_converged"
        return Outcome("FAILED", 0, reason)
    return Outcome("COMPLETED", 0)


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _iso(moment: datetime) -> str:
    return moment.isoformat().replace("+00:00", "Z")


@dataclass
class Job:
    id: str
    owner: str
    owner_id: int
    app: str
    params: dict[str, Any]
    folder: Path
    source_ip: str = "127.0.0.1"
    state: str = "PENDING"
    exit_code: int | None = None
    reason_code: str | None = None
    max_rss_mb: float | None = None
    submitted_at: float = field(default_factory=time.time)
    started_at: float | None = None
    ended_at: float | None = None


class FakeSte:
    """`handle(httpx.Request) → httpx.Response` — `httpx.MockTransport` 에 꽂거나 `serve` 로
    띄운다.

    `lazy=True`(시험 기본)면 상태를 물을 때마다 한 걸음씩 간다(PENDING → RUNNING → 러너를 돌려
    끝) — 스레드 없이 순서가 정해진다. `lazy=False` 면 제출하자마자 뒤에서 돈다(`serve` 용)."""

    def __init__(
        self,
        *,
        secret: str = "ste-secret",
        secrets_by_client: dict[str, str] | None = None,
        runner: Runner | None = None,
        lazy: bool = True,
        ccx_sha256: str | None = None,
        token_seconds: int = 43200,
        hold: bool = False,
    ) -> None:
        #: 위임 비밀 — STE 에 하나(`STE_SSO_SECRET`). 비우면 위임이 꺼진 STE(404).
        self.secret = secret
        #: 요청서 S-1 모드 — 받는 곳(client)마다 다른 비밀. 주면 `secret` 을 안 본다.
        self.secrets_by_client = secrets_by_client
        #: client 허용 목록 — STE 에 있는지 모른다(Q1). `None` 이면 누구나.
        self.allowed_clients: set[str] | None = None
        #: 잡을 끝내지 않고 RUNNING 에 둔다 — 취소(E-4)를 보는 시험.
        self.hold = hold
        #: 취소를 받고도 상태를 안 바꾼다 — 「멈춘 것을 못 봤다」 를 보는 시험.
        self.ignore_cancel = False
        #: 취소 길의 답을 늘 이 코드로 — 404 · 405 는 「취소 창구가 없다 · 틀렸다」(Q5 전까지).
        self.cancel_status: int | None = None
        #: 앱 정보(`GET /api/apps/{app}`, 요청서 A-2 의 메타) — `None` 이면 없는 길(404).
        self.app_info: dict[str, Any] | None = None
        self.runner = runner or ccx_runner
        self.lazy = lazy
        self.ccx_sha256 = ccx_sha256
        self.token_seconds = token_seconds
        #: PUT 답에 `sha256` 맵을 싣나 — 끄면 옛 판(STE 4e2bf0b 전).
        self.put_sha256 = True
        #: 전송 중 손상 — 받은 바이트의 끝 한 바이트를 바꿔 둔다(PUT 답의 sha256 이 달라진다).
        self.mangle_put = False
        self.max_upload_bytes = MAX_UPLOAD_BYTES
        #: 상태에 `reason_code` 를 싣는 판인가(ST 코어 `stage.json` — 11-25 「코드에 있음 ·
        #: 미배포」).
        self.reason_codes = True
        #: 메모리 · 시간 초과의 종료 코드 — STE 가 무엇을 주는지 모른다(Q4). 짐작.
        self.oom_exit_code = 137
        self.timeout_exit_code = 143
        #: STE 에 accounting 이 없어 기본으로 안 싣는 칸 — 켜면 상태에 싣는다.
        self.report_max_rss = False
        self.report_ccx_sha256 = False
        #: 대기열 요약에 내 잡 수(`mine`)를 싣나 — 실제 STE 에는 없었다(ST-14).
        self.cluster_mine = False
        self.root = Path(tempfile.mkdtemp(prefix="fake-ste-"))
        self.lock = threading.RLock()
        self.tokens: dict[str, tuple[str, str]] = {}
        self.active: dict[tuple[str, str], str] = {}
        #: 이메일 → STE 계정 번호(JIT 로 만든다).
        self.accounts: dict[str, int] = {}
        self.denied: dict[str, str] = {}
        self.uploads: dict[str, dict[str, Any]] = {}
        self.jobs: dict[str, Job] = {}
        #: 기록 — 시험이 본다.
        self.mints: list[tuple[str, str]] = []
        #: 낸 토큰 전부(죽인 것까지) — 작업 폴더 · 장부에 새지 않았나 보는 시험.
        self.issued: list[str] = []
        self.requests: list[tuple[str, str, str | None]] = []
        self.submitted_params: list[dict[str, Any]] = []
        #: PUT 의 `content-type` 머리.
        self.put_types: list[str] = []
        #: 길 이름(`sso` · `submit` · `status` …) → 다음에 낼 상태 코드들 — 5xx 를 흉내 낸다.
        self.faults: dict[str, list[int]] = {}
        #: 대기열 요약(`GET /api/cluster`) — `slurm.cluster_info()` 꼴. `None` 이면 없는 길.
        self.cluster: dict[str, Any] | None = {"nodes_total": 24, "controller": "ste-head-01"}

    # --- 바깥에서 부르는 것 ---

    def revoke(self, email: str, client: str = CLIENT) -> None:
        """그 사람의 토큰을 죽인다 — 포털 · 다른 기계가 같은 client 로 새로 받은 것과 같다."""
        with self.lock:
            token = self.active.pop((email, client), None)
            if token:
                self.tokens.pop(token, None)

    def fault(self, route: str, *codes: int) -> None:
        """다음 `route` 요청 몇 번을 이 코드로 답한다(`sso` · `verify` · `me` · `health` ·
        `new_upload` · `put` · `submit` · `status` · `cancel` · `file` · `cluster`)."""
        self.faults.setdefault(route, []).extend(codes)

    # --- 길 ---

    def handle(self, request: httpx.Request) -> httpx.Response:
        path = unquote(request.url.path)
        at = path.find("/api/")
        path = path[at:] if at >= 0 else path
        method = request.method
        routes: list[tuple[str, str, Callable[..., httpx.Response]]] = [
            ("GET", r"/api/health", self._health),
            ("POST", r"/api/auth/sso", self._sso),
            ("POST", r"/api/auth/sso/verify", self._verify),
            ("POST", r"/api/auth/sso/revoke", self._revoke),
            ("GET", r"/api/auth/me", self._me),
            ("POST", r"/api/uploads", self._new_upload),
            ("PUT", r"/api/uploads/(?P<upload>[^/]+)/(?P<name>.+)", self._put),
            ("GET", r"/api/uploads/(?P<upload>[^/]+)", self._upload_view),
            ("POST", r"/api/jobs", self._submit),
            ("GET", r"/api/jobs/(?P<job>[^/]+)", self._status),
            ("POST", r"/api/jobs/(?P<job>[^/]+)/cancel", self._cancel),
            ("GET", r"/api/jobs/(?P<job>[^/]+)/result/file/(?P<name>.+)", self._file),
            ("GET", r"/api/cluster", self._cluster),
            ("GET", r"/api/apps/(?P<app>[^/]+)", self._app),
        ]
        for want, pattern, route in routes:
            matched = re.fullmatch(pattern, path)
            if want == method and matched:
                queued = self.faults.get(route.__name__.lstrip("_"))
                if queued:
                    return _json({"detail": "가짜 STE 고장"}, queued.pop(0))
                with self.lock:
                    return route(request, **matched.groupdict())
        return _json({"detail": "Not Found"}, 404)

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

    def _delegation(self, request: httpx.Request) -> tuple[str, httpx.Response | None]:
        """위임 창구 셋의 공통 문 — 꺼짐 404 · 허용 밖 400 · 비밀 401. (client, 거절 답)."""
        self.requests.append((request.method, request.url.path, None))
        client = request.headers.get("x-heax-client", "").strip().lower()
        if self.secrets_by_client is None and not self.secret:
            return client, _json({"detail": "위임이 꺼져 있다"}, 404)
        if self.allowed_clients is not None and client not in self.allowed_clients:
            return client, _json({"detail": f"알 수 없는 클라이언트: {client!r}"}, 400)
        wanted = (
            self.secrets_by_client.get(client)
            if self.secrets_by_client is not None
            else self.secret
        )
        given = request.headers.get("x-heax-gateway-secret", "")
        if not wanted or not secrets.compare_digest(given, wanted):
            return client, _json({"detail": "시크릿이 맞지 않는다"}, 401)
        return client, None

    def _sso(self, request: httpx.Request) -> httpx.Response:
        client, refused = self._delegation(request)
        if refused is not None:
            return refused
        email = request.headers.get("x-heax-user-email", "").strip().lower()
        if not email:
            return _json({"detail": "이메일이 없다"}, 400)
        if email in self.denied:
            return _json({"detail": self.denied[email]}, 403)
        self.accounts.setdefault(email, len(self.accounts) + 1)
        previous = self.active.pop((email, client), None)
        if previous:
            self.tokens.pop(previous, None)
        token = secrets.token_urlsafe(24)
        self.tokens[token] = (email, client)
        self.active[(email, client)] = token
        self.issued.append(token)
        self.mints.append((email, client))
        return _json({"access_token": token, "expires_in": self.token_seconds})

    def _verify(self, request: httpx.Request) -> httpx.Response:
        """비밀이 맞나만 — 사람 · 토큰을 안 건드린다."""
        _, refused = self._delegation(request)
        if refused is not None:
            return refused
        return httpx.Response(204)

    def _revoke(self, request: httpx.Request) -> httpx.Response:
        client, refused = self._delegation(request)
        if refused is not None:
            return refused
        email = request.headers.get("x-heax-user-email", "").strip().lower()
        token = self.active.pop((email, client), None)
        if token:
            self.tokens.pop(token, None)
        return _json({"revoked": bool(token)})

    def _me(self, request: httpx.Request) -> httpx.Response:
        owner = self._owner(request)
        if owner is None:
            return _json({"detail": "인증이 필요하다"}, 401)
        return _json({"id": self.accounts.get(owner), "email": owner})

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

    # --- 잡(제출 · 상태 · 취소는 짐작 — 모듈 머리글) ---

    def _submit(self, request: httpx.Request) -> httpx.Response:
        owner = self._owner(request)
        if owner is None:
            return _json({"detail": "인증이 필요하다"}, 401)
        raw = request.read().decode("utf-8")
        kind = request.headers.get("content-type", "")
        form = (
            json.loads(raw)
            if "json" in kind
            else {key: values[0] for key, values in parse_qs(raw).items()}
        )
        if form.get("app") != "calculix":
            return _json({"detail": f"모르는 앱: {form.get('app')!r}"}, 404)
        upload = self.uploads.get(str(form.get("upload_id")))
        if upload is None or upload["owner"] != owner:
            # 업로드 주인과 제출자가 다르면 404 — 남의 업로드가 있는지조차 말하지 않는다.
            return _json({"detail": "업로드를 찾지 못했다"}, 404)
        if upload["used_at"]:
            return _json({"detail": "이미 제출에 쓴 업로드다"}, 409)
        params = form.get("params") or "{}"
        params = json.loads(params) if isinstance(params, str) else params
        unknown = set(params) - PARAMS
        if unknown:
            return _json({"detail": f"모르는 인자: {sorted(unknown)}"}, 400)
        upload["used_at"] = _iso(datetime.now(UTC))
        job = _hex_id(self.jobs)
        folder = self.root / job
        folder.mkdir()
        for name, data in upload["files"].items():
            (folder / name).write_bytes(data)
        self.jobs[job] = Job(
            job, owner, self.accounts.get(owner, 0), "calculix", dict(params), folder
        )
        self.submitted_params.append(dict(params))
        if not self.lazy:
            threading.Thread(target=self._run, args=(self.jobs[job],), daemon=True).start()
        return _json({"id": job, "state": "PENDING"})

    def _job(self, request: httpx.Request, job: str) -> Job | httpx.Response:
        owner = self._owner(request)
        if owner is None:
            return _json({"detail": "인증이 필요하다"}, 401)
        found = self.jobs.get(job)
        if found is None or found.owner != owner:
            return _json({"detail": "잡을 찾지 못했다"}, 404)
        return found

    def _view(self, job: Job) -> dict[str, Any]:
        """잡 행 — 실제 STE 의 행처럼 낸 사람 메일 · 주소가 실린다(우리 장부로 옮기지 않는다).
        accounting 이 없는 칸(`max_rss_mb`)과 근거 없는 칸(`ccx_sha256`)은 손잡이로만."""
        body: dict[str, Any] = {
            "id": job.id,
            "app": job.app,
            "state": job.state,
            "exit_code": job.exit_code,
            "submitted_by": job.owner,
            "source_ip": job.source_ip,
            "owner_id": job.owner_id,
            "submitted_at": job.submitted_at,
            "started_at": job.started_at,
            "ended_at": job.ended_at,
        }
        if self.reason_codes:
            body["reason_code"] = job.reason_code
        if self.report_max_rss:
            body["max_rss_mb"] = job.max_rss_mb
        if self.report_ccx_sha256:
            body["ccx_sha256"] = self._sha()
        return body

    def _status(self, request: httpx.Request, job: str) -> httpx.Response:
        found = self._job(request, job)
        if isinstance(found, httpx.Response):
            return found
        if self.lazy and found.state == "PENDING":
            found.state = "RUNNING"
            found.started_at = time.time()
        elif self.lazy and found.state == "RUNNING" and not self.hold:
            self._finish(found)
        return _json(self._view(found))

    def _cancel(self, request: httpx.Request, job: str) -> httpx.Response:
        if self.cancel_status is not None:
            self.requests.append((request.method, request.url.path, None))
            words = {404: "Not Found", 405: "Method Not Allowed"}
            return _json(
                {"detail": words.get(self.cancel_status, "가짜 STE")}, self.cancel_status
            )
        found = self._job(request, job)
        if isinstance(found, httpx.Response):
            return found
        if found.state not in FINISHED and not self.ignore_cancel:
            found.state = "CANCELLED"
            found.ended_at = time.time()
        return _json(self._view(found))

    def _file(self, request: httpx.Request, job: str, name: str) -> httpx.Response:
        """결과 — 잡 폴더 기준 상대 경로(하위 폴더도). 폴더 밖 · 숨은 이름은 없는 것으로."""
        found = self._job(request, job)
        if isinstance(found, httpx.Response):
            return found
        parts = name.split("/")
        if any(part in ("", ".", "..") for part in parts):
            return _json({"detail": "파일이 없다"}, 404)
        target = found.folder.joinpath(*parts)
        if not target.resolve().is_relative_to(found.folder.resolve()) or not target.is_file():
            return _json({"detail": "파일이 없다"}, 404)
        return httpx.Response(200, content=target.read_bytes())

    def _cluster(self, request: httpx.Request) -> httpx.Response:
        """대기열 요약 — `slurm.cluster_info()` 꼴. `cluster` 가 `None` 이면 이 길이 없는
        STE."""
        owner = self._owner(request)
        if owner is None:
            return _json({"detail": "인증이 필요하다"}, 401)
        if self.cluster is None:
            return _json({"detail": "Not Found"}, 404)
        body = dict(self.cluster)
        if self.cluster_mine:
            mine = [one for one in self.jobs.values() if one.owner == owner]
            body["mine"] = {
                "running": sum(one.state == "RUNNING" for one in mine),
                "pending": sum(one.state == "PENDING" for one in mine),
            }
        return _json(body)

    def _app(self, request: httpx.Request, app: str) -> httpx.Response:
        """앱 정보 — 앱이 쓰는 ccx 의 지문을 메타에 싣는다(E-5 가 읽는다). 길은 짐작(Q6)."""
        owner = self._owner(request)
        if owner is None:
            return _json({"detail": "인증이 필요하다"}, 401)
        if self.app_info is None or app != "calculix":
            return _json({"detail": "Not Found"}, 404)
        return _json({"id": app, **self.app_info})

    # --- 잡 ---

    def _run(self, job: Job) -> None:
        time.sleep(0.05)
        with self.lock:
            if job.state != "PENDING":
                return
            job.state = "RUNNING"
            job.started_at = time.time()
        if self.hold:
            return
        self._finish(job)

    def _finish(self, job: Job) -> None:
        outcome = self.runner(job.folder, job.params)
        state, exit_code, reason = self._publish(outcome)
        (job.folder / "slurm.out").write_text(f"job {job.id} {state}\n", encoding="utf-8")
        with self.lock:
            if job.state == "CANCELLED":
                return
            job.state = state
            job.exit_code = exit_code
            job.reason_code = reason
            job.max_rss_mb = outcome.max_rss_mb
            job.ended_at = time.time()

    def _publish(self, outcome: Outcome) -> tuple[str, int | None, str | None]:
        """러너가 본 일 → STE 가 내보이는 (상태, 종료 코드, 까닭). **상태는 셋으로
        접는다** — 메모리 · 시간 초과도 FAILED 이고 종료 코드(짐작)와 `reason_code`(있는
        판만)로만 갈린다."""
        state = outcome.state.upper()
        reason = (outcome.reason_code or "").lower() or None
        exit_code = outcome.exit_code
        if state == "OUT_OF_MEMORY" or reason in {"out_of_memory", "oom"}:
            state, reason = "FAILED", reason or "out_of_memory"
            exit_code = self.oom_exit_code if exit_code is None else exit_code
        elif state == "TIMEOUT" or reason == "timeout":
            state, reason = "FAILED", "timeout"
            exit_code = self.timeout_exit_code if exit_code is None else exit_code
        elif state not in FINISHED:
            # NODE_FAIL · PREEMPTED … — STE 는 부모 `status` 파일만 보므로 FAILED 다.
            state, reason = "FAILED", reason or outcome.state.lower()
        return state, exit_code, reason

    def _sha(self) -> str | None:
        if self.ccx_sha256 is not None:
            return self.ccx_sha256
        if self.runner is ccx_runner:
            from app.core.calculix import tools

            self.ccx_sha256 = _sha256(tools.ccx_bin())
        return self.ccx_sha256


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

        do_GET = do_POST = do_PUT = do_DELETE = _any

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
