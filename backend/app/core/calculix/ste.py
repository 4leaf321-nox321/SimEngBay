"""STE(Smart Twin Explorer, Slurm 클러스터)에서 ccx 를 푼다 — **ccx 한 번 = STE 잡 한 번.**

요청서 「CalculiX 솔브를 STE 에서 — SimEngBay 경유 · 건 사람 명의 제출」(2026-11-24)의 E-1 ·
E-3. 메시 · 덱 쓰기 · 결과 뽑기는 그대로 이 서버에서 하고, `solve()` 가 ccx 를 부르는 자리만
이것으로 갈린다(`solve.LocalCcx` ↔ `SteCcx`). 판정(`_judged`) · 메모리 재시도 · 모드 찾기 ·
질량 대조는 로컬과 **같은 코드**다 — 이 모듈은 결과 파일을 작업 폴더에 같은 이름으로
내려놓기만 한다.

## 명의 — 건 사람 것만 (E-3)

토큰은 작업을 건 사람(`requested_by`) 명의로만 받는다: SimEngBay 전용 비밀로 STE 의
`POST /api/auth/sso` 를 부른다(조직 표준 「ste 방식」, HWAXPortal `docs/sso-delegation`). 못
받으면 `ste_auth` 로 끝낸다 — 서비스 계정 · 남의 토큰으로 대신하지 않고, **로컬로 몰래 풀지도
않는다** (사람은 그것을 STE 결과로 읽는다). 업로드 · 제출 · 상태 · 결과 · 취소를 모두 그 한
토큰으로 하므로 「업로드 주인 = 제출자」(STE 가 강제한다, 다르면 404)가 저절로 맞는다. STE 잡
인자 · 업로드 파일에는 어떤 자격도 넣지 않는다.

## STE 계약 — 무엇을 확인했고 무엇이 짐작인가 (2026-11-24, 2026-12-18 다시 맞춤)

붙는 서버는 **SmartTwinExplorer**(24대 클러스터의 웹 · REST)다 — 같은 조직의 SmartTwinCluster
(stcx 356대의 KooSlurm 대시보드, `/api/jobs/submit` 등)와 **다른 서버**라 그쪽 경로를 들이지
않는다. STE 서버 소스는 공개 저장소에 없어, 운영 STE 에 붙어 돈 클라이언트 코드(HWAXPortal
`ste_credential.py` · HWAXMcpGateway `gateway.py`)와 HWAXPortal 문서가 STE 소스를 인용한 곳
(`docs/ste-cae00` · `docs/ste-stepforge-1117`)에서 맞췄다.

- 확인: `POST /api/auth/sso`(머리 넷 → 200 `{access_token, expires_in}`, 401 비밀 틀림 ·
  403 계정 정지 · 404 위임 꺼짐), `POST /api/auth/sso/verify`(204 맞음 · 401 틀림 · 404
  꺼짐 — 사람 · 토큰을 안 건드린다), `GET /api/auth/me`, `GET /api/health`(인증 없음),
  `POST /api/uploads` → 201 `{id, owner_id, expires_at, used_at, files, bytes, sha256,
  ticket, put_path}`, `PUT /api/uploads/{id}/{파일}`(이름은 `quote(…, safe="")`,
  octet-stream → `{id, file, bytes, files, sha256}` — `sha256` 은 새 판부터), 결과 `GET
  /api/jobs/{id}/result/file/{파일}`, 대기열 `GET /api/cluster`(확인된 칸은 `nodes_total` ·
  `controller` 뿐), 오류 본문 `{"detail": …}`.
- 짐작 — **`ENDPOINTS` · `_submit_form` · `_state` 세 곳만 고치면 된다**: 제출 `POST
  /api/jobs`(폼 `app` · `upload_id` · `params`), 상태 `GET /api/jobs/{id}`(`state` ·
  `exit_code` · `reason_code` · `max_rss_mb` · `ccx_sha256` — STE 의 상태 낱말은 PENDING ·
  RUNNING · COMPLETED · FAILED · CANCELLED 다섯이고 accounting 이 없어 최대 메모리 칸은 안 올
  공산이 크다), 취소 `POST /api/jobs/{id}/cancel`, 앱 정보 `GET /api/apps/{app}`(메타의
  `ccx_sha256` — `sha_in`). 취소가 404 · 405 면 창구가 없거나 틀린 것으로 보고 기다리지 않고
  크게 남긴다(`_close_one`).

## 취소를 STE 까지 (E-4, 2026-11-26)

자식은 SIGTERM 에 곧바로 죽어 낸 잡의 「끝」 을 장부에 못 적는다 — 그 잡은 클러스터에서 계속
돈다. **닫는 것은 워커다**(`close_open`): 장부에서 끝이 없는 잡을 낸 사람 명의로 취소하고
`CANCELLED` 를 볼 때까지 묻는다. 부르는 곳은 `simulations.services._note_ste_jobs` ·
`_close_stale_ste_jobs`.

## ccx 지문 (E-5)

잡마다 STE 가 알려 준 지문과 이 기계의 ccx 지문을 견줘 남긴다(`ccx_matches_local`). 고르기
전의 점검(앱 정보 · 마지막 잡 ↔ 워커들의 지문)은 `simulations.services.ste_fingerprint`.

## 토큰을 왜 기계 안에서 나눠 쓰나

STE 의 위임 창구는 **같은 (사람, client)의 직전 토큰을 지운다**(클라이언트당 활성 하나 —
게이트웨이가 백엔드마다 client 이름을 갈라 쓴 까닭, HWAXMcpGateway 7bcdf49). 워커 여럿이 한
사람의 DOE 점을 동시에 풀면서 저마다 받으면 서로의 토큰을 죽이고, 「401 이면 한 번 다시 받기」
가 또 서로를 죽인다. 그래서 받은 토큰을 메모리 파일시스템(`/dev/shm`)의 사람별 파일(0600)에
두고 파일 잠금으로 **한 번만** 받는다(`Tokens`). DB · 로그 · 작업 폴더에는 남기지 않는다.
"""

from __future__ import annotations

import contextlib
import fcntl
import functools
import hashlib
import json
import logging
import math
import os
import re
import ssl
import stat
import string
import subprocess
import time
from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Literal
from urllib.parse import quote

import httpx

from app.core.calculix import tools
from app.core.stages import StageFailure

logger = logging.getLogger(__name__)

# --- 설정 — 환경 변수(앱이 `.env` 에서 읽어 실행기가 자식에 넘긴다) ---------------------

BASE_URL_ENV = "STE_BASE_URL"
SECRET_ENV = "STE_SSO_SECRET"
CLIENT_ENV = "STE_SSO_CLIENT"
APP_ENV = "STE_CALCULIX_APP"
POLL_ENV = "STE_POLL_SECONDS"
POLL_GRACE_ENV = "STE_POLL_GRACE_SECONDS"
MEM_MAX_ENV = "STE_MEM_GB_MAX"
TOKEN_DIR_ENV = "STE_TOKEN_DIR"
#: STE 인증서를 믿을 CA 파일(PEM) — 포털 인증서가 사설 CA 일 수 있다(cae00 포털이 그랬다).
#: 비우면 httpx 기본 검증(certifi 묶음 · `SSL_CERT_FILE`).
CA_BUNDLE_ENV = "STE_CA_BUNDLE"

DEFAULT_APP = "calculix"
#: 상태를 묻는 간격(초) — 요청서 E-1 의 15초.
POLL_SECONDS = 15.0
#: 상태를 못 읽어도 이만큼은 기다린다 — STE 백엔드 재기동 · 포털 nginx 재적재 한 번에 몇
#: 시간짜리 해석을 버리지 않는다. 업로드 · 제출은 기다리지 않는다(아직 아무것도 안 걸었다).
POLL_GRACE_SECONDS = 300.0
#: 토큰 수명이 이만큼 남으면 미리 새로 받는다.
RENEW_MARGIN_SECONDS = 600.0
#: STE 가 수명을 안 적으면 — 포털 중계의 기본(12시간).
DEFAULT_TOKEN_SECONDS = 43200
#: SPOOLES 어림에 곱하는 여유(요청서 E-1). `solve.MEMORY_SHARE`(0.7)의 역수보다 작아야 직접
#: 솔버를 그대로 고른다 — 1/1.5 = 0.67 < 0.7.
MEMORY_MARGIN = 1.5
MEM_GB_MIN = 2
MEM_GB_MAX = 64
HTTP_TIMEOUT = httpx.Timeout(60.0, connect=10.0)

#: 짐작이 든 경로는 여기 한 곳(모듈 머리글).
ENDPOINTS = {
    "sso": "/api/auth/sso",
    # 위임 비밀이 맞나 — 사람 · 토큰을 안 건드린다(204 · 401 · 404). 서버 화면의 연결 점검.
    "sso_verify": "/api/auth/sso/verify",
    # 토큰이 살아 있나(그 사람 명의) — 풀 곳 고르기.
    "me": "/api/auth/me",
    # 닿나 — 인증 없음.
    "health": "/api/health",
    "uploads": "/api/uploads",
    "upload_file": "/api/uploads/{upload}/{name}",
    # --- 아래 넷은 짐작이다(제출 · 상태 · 취소 · 앱 정보) ---
    "jobs": "/api/jobs",
    "job": "/api/jobs/{job}",
    "cancel": "/api/jobs/{job}/cancel",
    # 앱 정보 — 앱이 쓰는 ccx 의 sha256(요청서 A-2 「앱 정보(`app.yaml` 메타)」).
    "app": "/api/apps/{app}",
    # --- 확인 ---
    "result_file": "/api/jobs/{job}/result/file/{name}",
    # 대기열 요약 — STE 의 `routes/cluster.py`(MCP `cluster_info` 가 그대로 넘긴다). 확인된
    # 칸은 `nodes_total` · `controller` 뿐이고, 나머지는 요청서 S-3 이 바라는 이름으로 있으면
    # 읽는다(`_queue`) — 모르는 칸은 버린다.
    "cluster": "/api/cluster",
}

#: 결과로 받아 올 파일 — 로컬 ccx 가 작업 폴더에 남기는 것과 같은 이름(요청서 A-2).
RESULT_FILES = ("model.frd", "model.dat", "model.sta", "model.cvg", "ccx.out")
#: Slurm 로그는 이름을 바꿔 둔다 — 실패를 읽을 단서다.
SLURM_LOG = ("slurm.out", "ste-slurm.out")
#: 이 작업이 낸 STE 잡의 장부(한 줄에 하나, 토큰 없음) — 부모(워커)가 읽어 단계 기록 · 감사로
#: 옮긴다. 자식이 도중에 죽어도 낸 잡은 여기 남는다.
LEDGER_NAME = ".ste-jobs.jsonl"

#: 끝난 상태들 — STE 가 내는 셋(COMPLETED · FAILED · CANCELLED)과, `_state` 가 FAILED 에서 갈라
#: 내거나 Slurm 낱말을 그대로 싣는 판이 줄 수 있는 것.
FINISHED = frozenset(
    {
        "COMPLETED",
        "FAILED",
        "OUT_OF_MEMORY",
        "TIMEOUT",
        "CANCELLED",
        "NODE_FAIL",
        "PREEMPTED",
        "BOOT_FAIL",
        "DEADLINE",
    }
)
RUNNING = frozenset({"RUNNING", "COMPLETING"})

#: 이름 머리에서 그대로 두는 글자 — 출력 가능한 ASCII 에서 `%` 만 뺀다(HWAXPortal
#: `ste_credential._NAME_SAFE` 와 같은 규칙 — 한글 이름이면 httpx 가 머리를 못 싣는다).
_NAME_SAFE = "".join(c for c in string.printable if c not in "%\t\n\r\x0b\x0c")
_SHA = re.compile(r"sha256\s*[:=]\s*([0-9a-f]{64})", re.IGNORECASE)
_HEX64 = re.compile(r"[0-9a-f]{64}")


@dataclass(frozen=True)
class SteConfig:
    base_url: str
    secret: str
    client: str
    app: str = DEFAULT_APP
    poll_seconds: float = POLL_SECONDS
    poll_grace_seconds: float = POLL_GRACE_SECONDS
    mem_gb_max: int = MEM_GB_MAX
    token_dir: Path | None = None
    ca_bundle: str = ""
    """STE 인증서를 믿을 CA 파일(`STE_CA_BUNDLE`). 비우면 httpx 기본 검증."""

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> SteConfig:
        """**비밀이 비면 STE 를 못 쓴다** — 그때 STE 로 걸린 작업은 `ste_auth` 로 끝난다."""
        env = os.environ if env is None else env
        base = env.get(BASE_URL_ENV, "").strip().rstrip("/")
        secret = env.get(SECRET_ENV, "").strip()
        client = env.get(CLIENT_ENV, "").strip()
        if not base or not secret or not client:
            raise StageFailure(
                "ste_auth",
                "이 서버에 STE 가 설정돼 있지 않습니다(STE_BASE_URL · STE_SSO_SECRET). "
                "STE 에서 풀도록 건 작업이라 로컬로 돌리지 않습니다 — 풀 곳을 「이 서버」 로 "
                "다시 거세요.",
            )
        given = env.get(TOKEN_DIR_ENV, "").strip()
        return cls(
            base_url=base,
            secret=secret,
            client=client,
            app=env.get(APP_ENV, "").strip() or DEFAULT_APP,
            poll_seconds=float(env.get(POLL_ENV, "") or POLL_SECONDS),
            poll_grace_seconds=float(env.get(POLL_GRACE_ENV, "") or POLL_GRACE_SECONDS),
            mem_gb_max=int(env.get(MEM_MAX_ENV, "") or MEM_GB_MAX),
            token_dir=Path(given) if given else default_token_dir(client),
            ca_bundle=env.get(CA_BUNDLE_ENV, "").strip(),
        )


def default_token_dir(client: str) -> Path | None:
    """메모리 파일시스템이 있으면 그 아래 — 같은 기계의 워커(Apptainer 도 호스트의 `/dev/shm`
    을 본다)가 나눠 쓴다. 없으면 프로세스 안에서만."""
    shm = Path("/dev/shm")
    return shm / f"{client}-ste-{os.getuid()}" if shm.is_dir() else None


#: 시험이 가짜 STE 를 꽂는 자리(`httpx.MockTransport`). 운영은 비운다.
TRANSPORT: httpx.BaseTransport | None = None


def http_client(
    config: SteConfig | None = None, *, timeout: httpx.Timeout = HTTP_TIMEOUT
) -> httpx.Client:
    """STE 를 부를 클라이언트 — 인증서는 `config.ca_bundle` 로 믿는다(`tls_verify`). CA 파일을
    못 읽으면 `ste_unavailable`."""
    return httpx.Client(
        timeout=timeout,
        transport=TRANSPORT,
        verify=tls_verify(config.ca_bundle if config else ""),
    )


def tls_verify(ca_bundle: str) -> ssl.SSLContext | bool:
    """STE 인증서를 무엇으로 믿나 — 비면 httpx 기본(certifi 묶음 · `SSL_CERT_FILE`), 있으면
    **그 파일의 CA 만**(STE 포털이 사설 CA 일 때 — cae00 포털은 자체서명이었다). 경로를
    글자로 넘기는 것은 httpx 0.28 에서 낡은 길이라 맥락을 만들어 준다."""
    path = ca_bundle.strip()
    if not path:
        return True
    try:
        return ssl.create_default_context(cafile=path)
    except (OSError, ssl.SSLError) as failure:
        raise StageFailure(
            "ste_unavailable",
            f"STE 인증서를 믿을 CA 파일({CA_BUNDLE_ENV}={path})을 읽지 못했습니다: {failure}",
        ) from failure


def _detail(response: httpx.Response) -> str:
    """STE 의 오류 한 줄(`{"detail": …}`) — 사람이 읽을 문장이면 그대로 보인다(요청서 P-2)."""
    try:
        body = response.json()
    except ValueError:
        return response.text.strip()[:200]
    if isinstance(body, dict):
        for key in ("detail", "error", "message"):
            if body.get(key):
                return str(body[key])[:300]
    return str(body)[:200]


# --- 토큰 ---------------------------------------------------------------------------------


def mint(
    config: SteConfig, http: httpx.Client, email: str, name: str = ""
) -> tuple[str, float]:
    """그 사람 명의의 STE 토큰 하나(토큰, 만료 시각 epoch)."""
    headers = {
        "X-Heax-Gateway-Secret": config.secret,
        "X-Heax-User-Email": email,
        "X-Heax-User-Name": quote(name or "", safe=_NAME_SAFE),
        "X-Heax-Client": config.client,
    }
    try:
        response = http.post(config.base_url + ENDPOINTS["sso"], headers=headers)
    except httpx.HTTPError as failure:
        raise StageFailure(
            "ste_unavailable",
            f"STE 에 닿지 못해 {email} 명의의 토큰을 받지 "
            f"못했습니다({type(failure).__name__}).",
        ) from failure
    if response.status_code >= 500:
        raise StageFailure(
            "ste_unavailable",
            f"STE 가 토큰 발급에 {response.status_code} 로 답했습니다: {_detail(response)}",
        )
    if response.status_code != 200:
        raise StageFailure(
            "ste_auth",
            f"STE 가 {email} 명의의 토큰을 내주지 않았습니다(HTTP {response.status_code}): "
            f"{_detail(response)}",
        )
    try:
        body = response.json()
    except ValueError:
        body = {}
    token = str((body or {}).get("access_token") or "").strip()
    if not token:
        raise StageFailure("ste_auth", f"STE 가 {email} 명의의 토큰을 비워 보냈습니다.")
    seconds = int((body or {}).get("expires_in") or DEFAULT_TOKEN_SECONDS)
    return token, time.time() + seconds


class Tokens:
    """사람별 STE 토큰 — 프로세스 안 + **같은 기계의 워커끼리**(모듈 머리글 「토큰을 왜…」).

    `get` 은 살아 있는 것을 주고(없거나 곧 끝나면 받는다), `renew` 는 401 을 받은 뒤에 부른다 —
    나눠 둔 것이 그 죽은 토큰과 다르면 **다른 워커가 이미 새로 받은 것**이라 그대로 쓴다.
    """

    def __init__(
        self,
        config: SteConfig,
        http: httpx.Client,
        *,
        minter: Callable[[SteConfig, httpx.Client, str, str], tuple[str, float]] = mint,
    ) -> None:
        self.config = config
        self.http = http
        self.minter = minter
        self._memo: dict[str, tuple[str, float]] = {}
        self.directory = _usable_dir(config.token_dir)

    def get(self, email: str, name: str = "") -> str:
        memo = self._memo.get(email)
        if memo and _alive(memo):
            return memo[0]
        with self._shared(email) as shared:
            found = shared.read()
            if found and _alive(found):
                self._memo[email] = found
                return found[0]
            return self._mint(email, name, shared)

    def renew(self, email: str, stale: str, name: str = "") -> str:
        with self._shared(email) as shared:
            found = shared.read()
            if found and found[0] != stale and _alive(found):
                self._memo[email] = found
                return found[0]
            return self._mint(email, name, shared)

    def _mint(self, email: str, name: str, shared: _Shared) -> str:
        fresh = self.minter(self.config, self.http, email, name)
        self._memo[email] = fresh
        shared.write(fresh)
        logger.info("STE 토큰을 받았습니다(%s, client %s)", email, self.config.client)
        return fresh[0]

    @contextlib.contextmanager
    def _shared(self, email: str) -> Iterator[_Shared]:
        if self.directory is None:
            yield _Shared(None)
            return
        key = hashlib.sha256(f"{self.config.client}\n{email}".encode()).hexdigest()[:32]
        lock = os.open(self.directory / f"{key}.lock", os.O_RDWR | os.O_CREAT, 0o600)
        try:
            fcntl.flock(lock, fcntl.LOCK_EX)
            yield _Shared(self.directory / f"{key}.json")
        finally:
            fcntl.flock(lock, fcntl.LOCK_UN)
            os.close(lock)


def _alive(entry: tuple[str, float]) -> bool:
    return entry[1] - time.time() > RENEW_MARGIN_SECONDS


def _usable_dir(directory: Path | None) -> Path | None:
    """나눠 쓸 폴더 — **내 것이고 남이 못 들여다볼 때만**(0700). 아니면 프로세스 안에서만
    둔다."""
    if directory is None:
        return None
    try:
        directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        info = directory.stat()
    except OSError as failure:
        logger.warning(
            "STE 토큰 폴더를 못 씁니다(%s): %s — 워커마다 따로 받습니다", directory, failure
        )
        return None
    if info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) & 0o077:
        logger.warning(
            "STE 토큰 폴더 %s 가 내 것이 아니거나 남이 읽을 수 있습니다 — 쓰지 않습니다",
            directory,
        )
        return None
    return directory


@dataclass(frozen=True)
class _Shared:
    path: Path | None

    def read(self) -> tuple[str, float] | None:
        if self.path is None:
            return None
        try:
            saved = json.loads(self.path.read_text(encoding="utf-8"))
            return str(saved["token"]), float(saved["expires_at"])
        except (OSError, ValueError, KeyError, TypeError):
            return None

    def write(self, entry: tuple[str, float]) -> None:
        if self.path is None:
            return
        temporary = self.path.with_suffix(f".{os.getpid()}.tmp")
        handle = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(handle, "w", encoding="utf-8") as out:
            json.dump({"token": entry[0], "expires_at": entry[1]}, out)
        os.replace(temporary, self.path)


# --- 한 사람 명의의 호출 ------------------------------------------------------------------


class SteSession:
    """한 사람 명의로 STE 를 부른다 — **401 이면 한 번만** 다시 받아 같은 요청을 다시
    보낸다."""

    def __init__(
        self,
        config: SteConfig,
        email: str,
        *,
        name: str = "",
        http: httpx.Client,
        tokens: Tokens,
    ) -> None:
        self.config = config
        self.email = email
        self.name = name
        self.http = http
        self.tokens = tokens

    def call(
        self,
        method: str,
        path: str,
        *,
        what: str,
        headers: Mapping[str, str] | None = None,
        **kwargs: Any,
    ) -> httpx.Response:
        """보낸다. 닿지 못함 · 5xx 는 `ste_unavailable`, 두 번째 401 은 `ste_auth` — 나머지
        응답은 부른 쪽이 가른다."""
        token = self.tokens.get(self.email, self.name)
        for attempt in (0, 1):
            try:
                response = self.http.request(
                    method,
                    self.config.base_url + path,
                    headers={**(headers or {}), "Authorization": f"Bearer {token}"},
                    **kwargs,
                )
            except httpx.HTTPError as failure:
                raise StageFailure(
                    "ste_unavailable",
                    f"STE 에 닿지 못했습니다({what}: {type(failure).__name__}).",
                ) from failure
            if response.status_code == 401 and attempt == 0:
                token = self.tokens.renew(self.email, token, self.name)
                continue
            break
        if response.status_code == 401:
            raise StageFailure(
                "ste_auth",
                f"STE 가 {self.email} 명의의 토큰을 받지 않습니다({what}, 다시 받아도 401): "
                f"{_detail(response)}",
            )
        if response.status_code >= 500:
            raise StageFailure(
                "ste_unavailable",
                f"STE 가 {what} 에 {response.status_code} 로 답했습니다: {_detail(response)}",
            )
        return response

    def accepted(self, response: httpx.Response, what: str) -> dict[str, Any]:
        """업로드 · 제출의 답 — 4xx 면 `ste_rejected`(STE 의 문장을 그대로)."""
        if response.status_code >= 400:
            raise StageFailure(
                "ste_rejected",
                f"STE 가 {what} 을 거절했습니다(HTTP {response.status_code}): "
                f"{_detail(response)}",
            )
        try:
            body = response.json()
        except ValueError:
            body = None
        if not isinstance(body, dict):
            raise StageFailure("ste_rejected", f"STE 의 {what} 답이 JSON 이 아닙니다.")
        return body


def _submit_form(app: str, upload: str, params: dict[str, Any]) -> dict[str, str]:
    """제출 본문 — 짐작(모듈 머리글). 폼 칸 셋, 인자는 JSON 글자로."""
    return {"app": app, "upload_id": upload, "params": json.dumps(params)}


def _state(status: dict[str, Any]) -> str:
    """STE 상태 → Slurm 낱말 하나. 일반 FAILED 에 Slurm 최종 상태가 따로 실려 오면 그것을
    본다(메모리 · 시간 초과는 재시도가 갈린다 — 요청서 A-3). `CANCELLED by 1000` 같은 꼴도
    받는다."""
    words = [
        str(status.get(key) or "").strip().upper().split(" ")[0]
        for key in ("state", "slurm_state")
    ]
    state, slurm = words
    if slurm in {"OUT_OF_MEMORY", "TIMEOUT", "CANCELLED"} and state in {"", "FAILED"}:
        return slurm
    reason = str(status.get("reason_code") or "").lower()
    if state == "FAILED" and reason in {"out_of_memory", "oom"}:
        return "OUT_OF_MEMORY"
    if state == "FAILED" and reason == "timeout":
        return "TIMEOUT"
    return state or slurm


# --- 고를 수 있나(요청서 E-2) -------------------------------------------------------

#: 화면이 기다리는 한도 — 고르는 창이 STE 를 오래 기다리면 안 된다.
PROBE_TIMEOUT = httpx.Timeout(8.0, connect=5.0)
#: 대기열 요약에서 읽는 칸 — `nodes_total` 만 STE 에서 확인됐고(`slurm.cluster_info`),
#: 나머지는 요청서 S-3 이 바라는 이름이다(있으면 읽고 없으면 모름). STE 가 다른 이름을 쓰면
#: 여기만 고친다.
QUEUE_KEYS = (
    "nodes_total",
    "partition",
    "cpus_total",
    "cpus_allocated",
    "cpus_idle",
    "jobs_pending",
    "jobs_running",
)


@dataclass(frozen=True)
class Probe:
    """이 사람 명의로 STE 를 쓸 수 있나 — 못 쓰면 까닭(사람이 읽을 한 줄), 쓰면 대기열."""

    available: bool
    reason: str | None = None
    queue: dict[str, Any] | None = None


def probe(config: SteConfig, email: str, name: str = "") -> Probe:
    """**닿나 · 그 사람의 토큰이 사나**로 고를 수 있나를 정하고, 대기열은 덤으로 묻는다.

    - 닿나 — `GET /api/health`(인증 없음). 못 닿거나 5xx 면 못 고른다.
    - 토큰 — 그 사람 명의로 받아(워커와 같은 자리에 나눠 둔 것을 쓴다 — `Tokens`, 살아 있으면
      새로 받지 않는다) `GET /api/auth/me`. 거절이면 STE 의 문장 그대로.
    - 대기열 — `GET /api/cluster`. **헤드의 slurm 조회 하나가 STE 전체를 막지 않게** 5xx ·
      4xx · 못 닿음은 「모름」(대기열 없음)으로 두고 고를 수는 있다.
    """
    try:
        http = http_client(config, timeout=PROBE_TIMEOUT)
    except StageFailure as failure:
        return Probe(False, failure.message)
    try:
        down = _health(config, http)
        if down:
            return Probe(False, down)
        session = SteSession(config, email, name=name, http=http, tokens=Tokens(config, http))
        try:
            me = session.call("GET", ENDPOINTS["me"], what="토큰 확인")
        except StageFailure as failure:
            return Probe(False, failure.message)
        # 404 · 405 면 이 창구가 없는 판이다 — 토큰은 이미 받았으니 고를 수 있다고 본다.
        if me.status_code >= 400 and me.status_code not in (404, 405):
            return Probe(
                False,
                f"STE 가 {email} 명의의 토큰을 받지 않습니다(HTTP {me.status_code}): "
                f"{_detail(me)}",
            )
        return Probe(True, None, _cluster_queue(session))
    finally:
        http.close()


def _health(config: SteConfig, http: httpx.Client) -> str | None:
    """STE 에 닿나(`GET /api/health`, 인증 없음) — 닿으면 `None`, 아니면 사람이 읽을 한 줄."""
    try:
        response = http.get(config.base_url + ENDPOINTS["health"])
    except httpx.HTTPError as failure:
        return f"STE 에 닿지 못했습니다({type(failure).__name__})."
    if response.status_code >= 500:
        return f"STE 가 상태 확인에 {response.status_code} 로 답했습니다: {_detail(response)}"
    return None


def _cluster_queue(session: SteSession) -> dict[str, Any] | None:
    """대기열 요약 — 못 읽으면 `None`(모름). 고르기는 막지 않는다."""
    try:
        response = session.call("GET", ENDPOINTS["cluster"], what="대기열 요약")
    except StageFailure as failure:
        logger.info("STE 대기열 요약을 못 읽었습니다(고르기는 막지 않음): %s", failure.message)
        return None
    if response.status_code >= 400:
        return None
    try:
        body = response.json()
    except ValueError:
        return None
    return _queue(body)


def app_fingerprint(config: SteConfig, email: str, name: str = "") -> str | None:
    """**STE 앱이 쓰는 ccx 의 sha256**(요청서 E-5 · A-2) — 그 사람 명의로 앱 정보를 묻는다.
    길이 없거나(404) · 칸이 없거나 · 못 닿으면 `None`(모른다 — 다르다가 아니다)."""
    try:
        http = http_client(config, timeout=PROBE_TIMEOUT)
    except StageFailure:
        return None
    try:
        session = SteSession(config, email, name=name, http=http, tokens=Tokens(config, http))
        response = session.call("GET", ENDPOINTS["app"].format(app=config.app), what="앱 정보")
    except StageFailure:
        return None
    finally:
        http.close()
    if response.status_code >= 400:
        return None
    return sha_in(_json_dict(response))


def sha_in(body: dict[str, Any]) -> str | None:
    """앱 정보에서 ccx 지문 — 맨 위 · `meta` · `metadata` 의 `ccx_sha256`(STE 가 어디에
    싣든)."""
    for holder in (body, body.get("meta"), body.get("metadata")):
        if isinstance(holder, dict):
            value = str(holder.get("ccx_sha256") or "").strip().lower()
            if _HEX64.fullmatch(value):
                return value
    return None


def _queue(body: Any) -> dict[str, Any] | None:
    """`GET /api/cluster` → `QUEUE_KEYS` 와 `mine: {running, pending}` 중 있는 것만. 남은
    코어는 없으면 셈한다."""
    if not isinstance(body, dict):
        return None
    summary = body.get("summary")
    source: dict[str, Any] = summary if isinstance(summary, dict) else body
    found: dict[str, Any] = {
        key: source[key]
        for key in QUEUE_KEYS
        if isinstance(source.get(key), int | float | str)
    }
    total, allocated = found.get("cpus_total"), found.get("cpus_allocated")
    if "cpus_idle" not in found and isinstance(total, int) and isinstance(allocated, int):
        found["cpus_idle"] = total - allocated
    mine = source.get("mine")
    if isinstance(mine, dict):
        found["mine"] = {
            key: mine[key] for key in ("running", "pending") if isinstance(mine.get(key), int)
        }
    return found or None


# --- 서버 화면의 연결 점검 ----------------------------------------------------------------

#: 위임 비밀 확인의 답 — `ok` 맞음 · `wrong` 틀림 · `off` 위임 꺼짐(또는 확인 창구가 없는
#: 옛 판) · `unknown` 못 물음 · 모르는 답.
SecretState = Literal["ok", "wrong", "off", "unknown"]


@dataclass(frozen=True)
class Connection:
    """**사람 토큰 없이** 본 STE 연결 — 닿나(`GET /api/health`) · 위임 비밀이 맞나(`POST
    /api/auth/sso/verify`). 둘 다 사람 · 토큰을 안 건드린다."""

    reachable: bool
    reach_note: str
    secret: SecretState
    secret_note: str


def check_connection(config: SteConfig) -> Connection:
    """서버 화면의 「연결 점검」 — 주소 · 인증서 · 위임 비밀을 사람 토큰 없이 본다. 비밀이
    비었으면(`config.secret == ""`) 닿나만 본다(부른 쪽이 「비밀 없음」 을 적는다)."""
    try:
        http = http_client(config, timeout=PROBE_TIMEOUT)
    except StageFailure as failure:
        return Connection(
            False, failure.message, "unknown", "인증서를 못 믿어 묻지 않았습니다."
        )
    try:
        try:
            health = http.get(config.base_url + ENDPOINTS["health"])
        except httpx.HTTPError as failure:
            note = f"STE 에 닿지 못했습니다({type(failure).__name__}: {str(failure)[:200]})."
            if "CERTIFICATE_VERIFY_FAILED" in str(failure):
                note += (
                    f" STE 인증서가 사설 CA 면 .env 의 {CA_BUNDLE_ENV} 에 그 CA 파일 경로를 "
                    "입력하세요."
                )
            return Connection(False, note, "unknown", "닿지 못해 비밀을 확인하지 못했습니다.")
        if health.status_code >= 500:
            reachable = False
            reach_note = (
                f"STE 에 닿지만 상태 확인이 {health.status_code} 입니다: {_detail(health)}"
            )
        else:
            reachable = True
            reach_note = f"STE 에 닿습니다(상태 확인 HTTP {health.status_code})."
        if not config.secret:
            return Connection(reachable, reach_note, "unknown", "")
        secret, secret_note = _verify_secret(config, http)
        return Connection(reachable, reach_note, secret, secret_note)
    finally:
        http.close()


def _verify_secret(config: SteConfig, http: httpx.Client) -> tuple[SecretState, str]:
    """`POST /api/auth/sso/verify` — 204 맞음 · 401 틀림 · 404 위임 꺼짐. 사람 머리는 싣지
    않는다(누구의 토큰도 안 만든다)."""
    try:
        response = http.post(
            config.base_url + ENDPOINTS["sso_verify"],
            headers={"X-Heax-Gateway-Secret": config.secret, "X-Heax-Client": config.client},
        )
    except httpx.HTTPError as failure:
        return "unknown", f"위임 비밀을 확인하지 못했습니다({type(failure).__name__})."
    status = response.status_code
    if status in (200, 204):
        return "ok", f"STE 가 이 서버의 위임 비밀을 받습니다(client {config.client})."
    if status == 401:
        return "wrong", (
            f"STE 가 이 서버의 위임 비밀이 틀렸다고 합니다(401) — .env 의 {SECRET_ENV} 를 STE "
            "담당과 맞추세요."
        )
    if status == 404:
        return "off", (
            "STE 의 위임이 꺼져 있거나(STE 에 비밀이 없음) 확인 창구가 없는 옛 판입니다(404)."
        )
    return "unknown", f"STE 가 위임 확인에 {status} 로 답했습니다: {_detail(response)}"


# --- ccx 한 번 ------------------------------------------------------------------------------


@dataclass
class SteCcx:
    """`solve()` 의 ccx 자리 — STE 판. **부를 때마다 업로드 · 잡이 새로 생긴다**(업로드는 한
    번만 쓴다). 재시도 · 모드 찾기로 다시 부르면 STE 대기열에 다시 선다 — 그 사실이 `jobs` 에
    남는다."""

    session: SteSession
    workdir: Path
    threads: int = 2
    mem_gb: int = MEM_GB_MIN
    jobs: list[dict[str, Any]] = field(default_factory=list)
    sleep: Callable[[float], None] = time.sleep
    where: str = "ste"

    @classmethod
    def start(cls, workdir: Path, *, email: str | None, name: str = "") -> SteCcx:
        config = SteConfig.from_env()
        if not email:
            raise StageFailure(
                "ste_auth",
                "작업을 건 사람이 없어 STE 를 쓸 수 없습니다 — STE 잡은 건 사람 명의로만 "
                "냅니다(옛 작업 · 시스템 작업은 「이 서버」 로 거세요).",
            )
        http = http_client(config)
        session = SteSession(config, email, name=name, http=http, tokens=Tokens(config, http))
        return cls(
            session=session,
            workdir=workdir,
            threads=_threads(os.environ.get(tools.THREADS_ENV, "")),
        )

    # --- solve() 가 부르는 셋 ---

    def available_mb(self, estimate_mb: float) -> float:
        """**잡에 청할 메모리가 곧 쓸 수 있는 메모리다** — SPOOLES 어림 x 여유, 위아래를
        묶는다. 어림이 상한을 넘으면 상한을 주고, `plan_solver` 가 반복 솔버를 고른다(고를 수
        있으면)."""
        wanted = math.ceil(max(estimate_mb, 1.0) * MEMORY_MARGIN / 1024)
        self.mem_gb = max(MEM_GB_MIN, min(self.session.config.mem_gb_max, wanted))
        return float(self.mem_gb * 1024)

    def run(
        self, deck: Path, *, timeout_seconds: int, env_extra: Mapping[str, str] | None
    ) -> subprocess.CompletedProcess[str]:
        session = self.session
        config = session.config
        equation = int((env_extra or {}).get("CCX_NPROC_EQUATION_SOLVER") or self.threads)
        params = {
            "deck": deck.stem,
            "threads": self.threads,
            "equation_solver_threads": equation,
            "mem_gb": self.mem_gb,
            "time_limit_min": max(1, math.ceil(timeout_seconds / 60)),
        }
        # **지난 결과를 먼저 지운다** — 이번 잡이 어떤 파일을 못 내면, 지난 잡의 것을 이번
        # 것으로 읽게 된다(모드 찾기 · 반복 솔버 재시도가 같은 폴더를 다시 푼다).
        for name in (*RESULT_FILES, SLURM_LOG[1]):
            (self.workdir / name).unlink(missing_ok=True)

        upload = session.accepted(
            session.call("POST", ENDPOINTS["uploads"], what="업로드 만들기"), "업로드 만들기"
        )
        upload_id = str(upload.get("id") or "")
        if not upload_id:
            raise StageFailure("ste_rejected", "STE 가 업로드 번호를 주지 않았습니다.")
        data = deck.read_bytes()
        put = session.accepted(self._put(upload_id, deck.name, data), "덱 올리기")
        _check_sent(put, deck.name, hashlib.sha256(data).hexdigest(), upload_id)
        submitted = session.accepted(
            session.call(
                "POST",
                ENDPOINTS["jobs"],
                what="잡 내기",
                data=_submit_form(config.app, upload_id, params),
            ),
            "잡 내기",
        )
        job = str(submitted.get("id") or submitted.get("job_id") or "")
        if not job:
            raise StageFailure("ste_rejected", "STE 가 잡 번호를 주지 않았습니다.")
        record: dict[str, Any] = {
            "where": "ste",
            "ste_job_id": job,
            "upload_id": upload_id,
            "mem_gb": self.mem_gb,
            "threads": self.threads,
            "equation_solver_threads": equation,
        }
        self._ledger({"event": "submit", **record, "at": time.time()})
        logger.info(
            "STE 잡 %s 를 냈습니다(%s 명의, 메모리 %d GB · 스레드 %d)",
            job,
            session.email,
            self.mem_gb,
            self.threads,
        )

        status, queued, running = self._wait(job, timeout_seconds)
        state = _state(status)
        self._fetch(job)
        log_path = self.workdir / RESULT_FILES[-1]
        log = (
            log_path.read_text(encoding="utf-8", errors="replace")
            if log_path.is_file()
            else ""
        )
        found = _SHA.search(log.split("\n", 1)[0])
        record.update(
            ste_state=state,
            exit_code=status.get("exit_code"),
            reason_code=status.get("reason_code"),
            queued_s=round(queued, 1),
            run_s=round(running, 1),
            max_rss_mb=status.get("max_rss_mb"),
            ccx_sha256=status.get("ccx_sha256") or (found.group(1) if found else None),
        )
        # **잡마다 지문을 견줘 남긴다**(요청서 E-5) — 고르기 전 점검을 지나도 STE 앱이 그사이
        # 바뀔 수 있다.
        local = _local_ccx_sha()
        if local and record["ccx_sha256"]:
            record.update(
                local_ccx_sha256=local,
                ccx_matches_local=str(record["ccx_sha256"]).lower() == local,
            )
        self.jobs.append(record)
        self._ledger({"event": "end", **record, "at": time.time()})
        return self._outcome(record, log)

    def summary(self) -> dict[str, object]:
        if not self.jobs:
            return {}
        return {
            "solved_on": "ste",
            "ste_jobs": len(self.jobs),
            "ste_mem_gb": self.mem_gb,
            "ste_queued_seconds": round(sum(one.get("queued_s") or 0 for one in self.jobs), 1),
            "ste_run_seconds": round(sum(one.get("run_s") or 0 for one in self.jobs), 1),
        }

    def detail(self) -> str:
        if not self.jobs:
            return ""
        queued = sum(one.get("queued_s") or 0 for one in self.jobs)
        return f" · STE 잡 {len(self.jobs)}개(대기 {queued:.0f}초)"

    # --- 속 ---

    def _put(self, upload_id: str, name: str, data: bytes) -> httpx.Response:
        """덱 하나를 올린다 — 이름은 `quote(…, safe="")`, 본문은 octet-stream(게이트웨이가 운영
        STE 에 올리는 꼴, HWAXMcpGateway `gateway.py`)."""
        return self.session.call(
            "PUT",
            ENDPOINTS["upload_file"].format(upload=upload_id, name=quote(name, safe="")),
            what="덱 올리기",
            content=data,
            headers={"content-type": "application/octet-stream"},
        )

    def _wait(self, job: str, timeout_seconds: int) -> tuple[dict[str, Any], float, float]:
        """끝날 때까지 묻는다 → (마지막 상태, 대기 초, 실행 초). 못 읽는 동안은 `poll_grace`
        까지 참는다. 시간을 넘기면 STE 에서 취소하고 `timeout`."""
        config = self.session.config
        submitted = time.monotonic()
        last_heard = submitted
        began: float | None = None
        while True:
            status: dict[str, Any] | None = None
            try:
                response = self.session.call(
                    "GET", ENDPOINTS["job"].format(job=job), what="잡 상태"
                )
            except StageFailure as failure:
                if failure.code != "ste_unavailable":
                    raise
                if time.monotonic() - last_heard > config.poll_grace_seconds:
                    raise StageFailure(
                        "ste_unavailable",
                        f"STE 잡 {job} 의 상태를 {config.poll_grace_seconds:.0f}초 넘게 못 "
                        f"읽었습니다 — {failure.message}",
                    ) from failure
                logger.warning("STE 잡 %s 상태를 못 읽었습니다 — 다시 묻습니다", job)
            else:
                if response.status_code >= 400:
                    raise StageFailure(
                        "ste_rejected",
                        f"STE 가 잡 {job} 의 상태를 주지 않습니다"
                        f"(HTTP {response.status_code}): {_detail(response)}",
                    )
                last_heard = time.monotonic()
                body = response.json()
                status = body if isinstance(body, dict) else {}
            now = time.monotonic()
            if status is not None:
                state = _state(status)
                if began is None and state in RUNNING:
                    began = now
                if state in FINISHED:
                    started = began if began is not None else now
                    return (status, *_durations(status, started - submitted, now - started))
            if now - submitted > timeout_seconds:
                problem = self._cancel(job)
                raise StageFailure(
                    "timeout",
                    f"STE 잡 {job} 이 {timeout_seconds}초 안에 끝나지 않았습니다(대기열에 선 "
                    "시간 포함) — "
                    + (
                        f"STE 에서 취소하지 못했습니다: {problem}"
                        if problem
                        else "STE 에서 취소했습니다."
                    ),
                )
            self.sleep(config.poll_seconds)

    def _cancel(self, job: str) -> str | None:
        """되는 만큼만 — 취소가 실패해도 이쪽의 판정은 그대로다. 못 했으면 그 까닭(사람이 읽을
        한 줄)을 돌려준다 — 취소 창구가 없다는 답(404 · 405)은 경고 로그도 남긴다. 그 밖의 4xx
        (이미 끝남 등)는 `None`. 끝을 장부에 적는 것은 워커의 `close_open` 이다(한 번 더 취소를
        청하고 끝을 본다)."""
        try:
            response = self.session.call(
                "POST", ENDPOINTS["cancel"].format(job=job), what="잡 취소"
            )
        except StageFailure as failure:
            return failure.message
        return cancel_refused(self.session.config, job, response)

    def _fetch(self, job: str) -> None:
        """결과를 같은 이름으로. 없는 파일(404)은 건너뛴다 — 무엇이 빠졌는지는 판정이
        말한다."""
        for name in RESULT_FILES:
            self._download(job, name, self.workdir / name)
        with contextlib.suppress(StageFailure):
            self._download(job, SLURM_LOG[0], self.workdir / SLURM_LOG[1])

    def _download(self, job: str, name: str, target: Path) -> None:
        path = ENDPOINTS["result_file"].format(job=job, name=name)
        token = self.session.tokens.get(self.session.email, self.session.name)
        url = self.session.config.base_url + path
        for attempt in (0, 1):
            try:
                with self.session.http.stream(
                    "GET", url, headers={"Authorization": f"Bearer {token}"}
                ) as response:
                    if response.status_code == 401 and attempt == 0:
                        token = self.session.tokens.renew(
                            self.session.email, token, self.session.name
                        )
                        continue
                    if response.status_code == 404:
                        return
                    if response.status_code >= 400:
                        raise StageFailure(
                            "ste_unavailable"
                            if response.status_code >= 500
                            else "ste_rejected",
                            f"STE 잡 {job} 의 {name} 을 받지 못했습니다"
                            f"(HTTP {response.status_code}).",
                        )
                    partial = target.with_name(target.name + ".part")
                    with partial.open("wb") as out:
                        for chunk in response.iter_bytes():
                            out.write(chunk)
                    os.replace(partial, target)
                    return
            except httpx.HTTPError as failure:
                raise StageFailure(
                    "ste_unavailable",
                    f"STE 잡 {job} 의 {name} 을 받다 끊겼습니다({type(failure).__name__}).",
                ) from failure
        raise StageFailure(
            "ste_auth",
            f"STE 가 {self.session.email} 명의의 토큰을 받지 않습니다({name} 받기).",
        )

    def _outcome(self, record: dict[str, Any], log: str) -> subprocess.CompletedProcess[str]:
        """Slurm 의 끝 → 로컬과 같은 판정 재료. 메모리 · 시간 초과는 로컬의 그 실패 코드로
        올린다 (`solve()` 가 메모리면 반복 솔버로 한 번 더 푼다)."""
        from app.core.calculix.solve import ERROR_MARK  # 순환 import 를 피한다

        job, state = record["ste_job_id"], record["ste_state"]
        exit_code = record.get("exit_code")
        if state == "OUT_OF_MEMORY":
            used = record.get("max_rss_mb")
            raise StageFailure(
                "out_of_memory",
                f"CalculiX 가 STE 잡 메모리({self.mem_gb} GB)를 넘어 Slurm 이 끊었습니다"
                f"(잡 {job}"
                + (f", 최대 {used:,.0f} MB" if isinstance(used, int | float) else "")
                + ").",
            )
        if state == "TIMEOUT":
            raise StageFailure(
                "timeout", f"STE 잡 {job} 이 시간 한도를 넘어 Slurm 이 끊었습니다."
            )
        if state == "CANCELLED":
            raise StageFailure(
                "solver_failed",
                f"STE 에서 잡 {job} 이 취소됐습니다 — 이 서버가 멈춘 것이 아닙니다(STE 화면 · "
                "관리자가 멈췄을 수 있습니다).",
            )
        code = int(exit_code) if isinstance(exit_code, int | float) else 0
        if state == "COMPLETED" or (
            state == "FAILED" and (code != 0 or ERROR_MARK.search(log))
        ):
            # 판정은 `_judged` 가 로컬과 똑같이 — 같은 덱이면 같은 실패 문장이다.
            return subprocess.CompletedProcess(
                args=["ccx", "(STE)", job], returncode=code, stdout=log, stderr=""
            )
        reason = record.get("reason_code")
        raise StageFailure(
            "solver_failed",
            f"STE 잡 {job} 이 {state}"
            + (f"({reason})" if reason else "")
            + " 로 끝났습니다 — ccx 는 오류를 적지 않았습니다. "
            f"{SLURM_LOG[1]} 을 보거나 다시 걸어 보세요.",
        )

    def _ledger(self, entry: dict[str, Any]) -> None:
        append_ledger(self.workdir, entry)


def append_ledger(workdir: Path, entry: dict[str, Any]) -> None:
    with (workdir / LEDGER_NAME).open("a", encoding="utf-8") as out:
        out.write(json.dumps(entry, ensure_ascii=False) + "\n")


# --- 취소를 STE 까지(요청서 E-4) ---------------------------------------------------------

#: 취소한 뒤 `CANCELLED` 를 기다리는 시간(초) — 요청서 받아들임 7 「다음 폴링 안에」. 넘으면
#: 「취소를 청함」 으로 적고 이쪽은 끝낸다(사람을 붙들지 않는다).
CANCEL_CONFIRM_SECONDS = 60.0
#: 그동안 묻는 간격 — 폴링 간격(15초)보다 짧게.
CANCEL_POLL_SECONDS = 3.0
#: 취소를 청했는데 끝을 못 본 잡의 상태 — Slurm 낱말이 아니다.
CANCEL_REQUESTED = "CANCEL_REQUESTED"
#: 장부의 `canceled_by` — 이 서버가 취소했다(STE 화면 · 관리자가 멈춘 것과 가른다).
CANCELED_HERE = "server"


#: 취소의 답 중 「취소 창구가 없다 · 경로가 틀렸다」 로 보는 것 — 취소 경로는 짐작이라(모듈
#: 머리글) 이 답에 `CANCELLED` 를 기다리면 60초 뒤 「취소를 청함」 으로 끝나고 잡은 STE 에서
#: 끝까지 돈다. 기다리지 않고 곧바로 크게 남긴다.
CANCEL_ROUTE_MISSING = frozenset({404, 405})


def cancel_refused(config: SteConfig, job: str, response: httpx.Response) -> str | None:
    """취소의 답이 404 · 405 면 **경고 로그**(잡 · 주소 · 상태 코드)를 남기고 장부의
    `cancel_error` 에 실을 한 줄을 돌려준다. 아니면 `None`."""
    if response.status_code not in CANCEL_ROUTE_MISSING:
        return None
    path = ENDPOINTS["cancel"].format(job=job)
    logger.warning(
        "STE 잡 %s 를 취소하지 못했습니다 — POST %s 가 %d 로 답했습니다(취소 창구가 없거나 "
        "경로가 틀렸습니다). 잡은 STE 에서 계속 돕니다.",
        job,
        config.base_url + path,
        response.status_code,
    )
    return (
        f"STE 가 취소(POST {path})에 {response.status_code} 로 답했습니다"
        f"({_detail(response)}) — 취소 창구가 없거나 경로가 틀렸습니다. 잡은 STE 에서 계속 "
        "돕니다 — STE 화면에서 멈추세요."
    )


def mark_unclosed(workdir: Path, job: str, why: str) -> dict[str, Any]:
    """**닫지 못한 잡**을 장부에 끝으로 적는다 — 상태는 `CANCEL_REQUESTED`, 까닭은
    `cancel_error`. 다음에 다시 해 보지 않는다(같은 까닭으로 또 못 닫는다)."""
    entry: dict[str, Any] = {
        "ste_job_id": job,
        "ste_state": CANCEL_REQUESTED,
        "canceled_by": CANCELED_HERE,
        "cancel_error": why,
    }
    append_ledger(workdir, {"event": "end", **entry, "at": time.time()})
    return entry


def open_jobs(workdir: Path, offset: int = 0) -> list[dict[str, Any]]:
    """**낸 뒤 끝을 못 적은 잡** — 자식이 취소 · 단계 시간 초과 · 죽음으로 멈췄다. 자식은 낸
    즉시 장부에 적으므로(`SteCcx.run`) 여기 없는 잡은 STE 에도 없다 — 제출 답을 받기 전에
    죽은 한 번만 빼고."""
    return [one for one in read_ledger(workdir, offset) if not one.get("ste_state")]


def close_open(
    config: SteConfig,
    workdir: Path,
    offset: int = 0,
    *,
    email: str,
    name: str = "",
    wait_seconds: float = CANCEL_CONFIRM_SECONDS,
    sleep: Callable[[float], None] = time.sleep,
) -> list[dict[str, Any]]:
    """**끝을 못 적은 잡을 STE 에서 취소한다**(요청서 E-4) — 낸 사람 명의(워커끼리 나눠 쓰는
    같은 토큰)로 취소하고, `CANCELLED` 를 볼 때까지 `wait_seconds` 동안 묻는다. 끝을 장부에
    적고 그 줄들을 돌려준다.

    이미 끝나 있던 잡은 그 상태를 적고 **결과를 버린다**(`discarded` — 받아 오지 않는다, 이쪽
    작업은 취소다). 예외를 던지지 않는다 — 못 닫은 것은 `cancel_error` 로 남고 상태는
    `CANCEL_REQUESTED` 다."""
    pending = open_jobs(workdir, offset)
    if not pending:
        return []
    try:
        http = http_client(config)
    except StageFailure as failure:
        logger.warning("STE 잡을 닫지 못했습니다: %s", failure.message)
        return [
            mark_unclosed(workdir, str(job["ste_job_id"]), failure.message) for job in pending
        ]
    try:
        session = SteSession(config, email, name=name, http=http, tokens=Tokens(config, http))
        return [
            _close_one(session, workdir, str(job["ste_job_id"]), wait_seconds, sleep)
            for job in pending
        ]
    finally:
        http.close()


def _close_one(
    session: SteSession,
    workdir: Path,
    job: str,
    wait_seconds: float,
    sleep: Callable[[float], None],
) -> dict[str, Any]:
    entry: dict[str, Any] = {"ste_job_id": job, "canceled_by": CANCELED_HERE}
    state = ""
    deadline = time.monotonic() + wait_seconds
    try:
        response = session.call("POST", ENDPOINTS["cancel"].format(job=job), what="잡 취소")
        refused = cancel_refused(session.config, job, response)
        if refused:
            # 취소 창구가 없다 — 기다려도 멈추지 않는다(곧바로 크게 남긴다).
            raise StageFailure("ste_rejected", refused)
        if response.status_code < 400:
            state = _state(_json_dict(response))
        # 취소의 답이 끝을 말하지 않으면(4xx — 이미 끝남 · 409 도) 상태를 따로 묻는다.
        while state not in FINISHED:
            status = session.call("GET", ENDPOINTS["job"].format(job=job), what="잡 상태")
            if status.status_code >= 400:
                raise StageFailure(
                    "ste_rejected",
                    f"STE 가 잡 {job} 의 상태를 주지 않습니다(HTTP {status.status_code}): "
                    f"{_detail(status)}",
                )
            state = _state(_json_dict(status))
            if state in FINISHED or time.monotonic() >= deadline:
                break
            sleep(min(session.config.poll_seconds, CANCEL_POLL_SECONDS))
    except StageFailure as failure:
        entry["cancel_error"] = failure.message
    entry["ste_state"] = state if state in FINISHED else CANCEL_REQUESTED
    if state in FINISHED and state != "CANCELLED":
        entry["discarded"] = True
    append_ledger(workdir, {"event": "end", **entry, "at": time.time()})
    if "cancel_error" in entry:
        logger.warning(
            "STE 잡 %s 를 취소하지 못했습니다(%s 명의): %s",
            job,
            session.email,
            entry["cancel_error"],
        )
    else:
        logger.info(
            "STE 잡 %s 를 취소했습니다(%s 명의) → %s", job, session.email, entry["ste_state"]
        )
    return entry


def _check_sent(answer: dict[str, Any], name: str, sent: str, upload: str) -> None:
    """**보낸 덱이 그대로 닿았나** — PUT 의 답(`sha256: {이름: hex}`)에 그 파일 칸이 있으면
    보낸 것의 sha256 과 견준다. 다르면 전송 중에 바뀐 것이라(프록시 · 끊겼다 이어진 전송) 잡을
    내지 않고 `ste_transfer` 로 끝낸다. 칸이 없으면(옛 판 — STE 4e2bf0b 전) 건너뛴다."""
    sums = answer.get("sha256")
    if not isinstance(sums, dict):
        return
    got = str(sums.get(name) or "").strip().lower()
    if not got or got == sent:
        return
    raise StageFailure(
        "ste_transfer",
        f"STE 가 받은 {name} 의 sha256({got[:12]}…)이 보낸 것({sent[:12]}…)과 다릅니다(업로드 "
        f"{upload}) — 전송 중에 손상돼 잡을 내지 않았습니다. 다시 실행하거나 「이 서버」 에서 "
        "푸세요.",
    )


def _json_dict(response: httpx.Response) -> dict[str, Any]:
    try:
        body = response.json()
    except ValueError:
        return {}
    return body if isinstance(body, dict) else {}


@functools.cache
def _local_ccx_sha() -> str | None:
    """이 기계의 ccx 지문 — 자식 하나에서 한 번만 잰다. ccx 가 없으면 `None`."""
    from app.core.toolcheck import sha256_of  # 순환 import 를 피한다

    try:
        return sha256_of(tools.ccx_bin())
    except StageFailure:
        return None


def _threads(given: str) -> int:
    """`OMP_NUM_THREADS` → 잡의 스레드 수. `4,2`(OpenMP 겹 단계)면 바깥 수, 못 읽으면 2."""
    head = given.split(",")[0].strip()
    return int(head) if head.isdigit() and int(head) > 0 else 2


def _durations(status: dict[str, Any], queued: float, running: float) -> tuple[float, float]:
    """(대기 초, 실행 초) — **STE 가 시각을 적어 주면 그것**(폴링 간격 15초보다 정확하다),
    아니면 이쪽에서 본 것. 짧은 잡은 RUNNING 을 못 보고 끝나므로 본 것으로는 실행이 0 이
    된다."""

    def moment(*keys: str) -> float | None:
        for key in keys:
            value = status.get(key)
            if isinstance(value, int | float):
                return float(value)
            if isinstance(value, str) and value:
                with contextlib.suppress(ValueError):
                    return datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp()
        return None

    begun = moment("started_at", "start_time")
    ended = moment("ended_at", "finished_at", "end_time")
    asked = moment("submitted_at", "created_at", "submit_time")
    if begun is not None and ended is not None and ended >= begun:
        running = ended - begun
        if asked is not None and begun >= asked:
            queued = begun - asked
    return queued, running


def ledger_size(workdir: Path) -> int:
    """장부의 지금 크기 — 부모가 단계 앞에서 재 두고, 뒤에 그 뒤만 읽는다(`read_ledger`)."""
    try:
        return (workdir / LEDGER_NAME).stat().st_size
    except OSError:
        return 0


def read_ledger(workdir: Path, offset: int = 0) -> list[dict[str, Any]]:
    """`offset` 뒤에 적힌 잡들 — 잡마다 한 행(낸 것 + 끝난 것을 합친다), 낸 차례대로."""
    try:
        with (workdir / LEDGER_NAME).open("rb") as handle:
            handle.seek(offset)
            raw = handle.read().decode("utf-8", errors="replace")
    except OSError:
        return []
    jobs: dict[str, dict[str, Any]] = {}
    for line in raw.splitlines():
        try:
            entry = json.loads(line)
        except ValueError:
            continue
        if not isinstance(entry, dict) or not entry.get("ste_job_id"):
            continue
        entry.pop("event", None)
        entry.pop("at", None)
        jobs.setdefault(str(entry["ste_job_id"]), {}).update(entry)
    return list(jobs.values())
