"""STE(Smart Twin Explorer, Slurm 클러스터)에서 ccx 를 푼다 — **ccx 한 번 = STE 잡 한 번.**

요청서 「CalculiX 솔브를 STE 에서 — SimEngBay 경유 · 건 사람 명의 제출」(2026-11-24)의 E-1 ·
E-3. 메시 · 덱 쓰기 · 결과 뽑기는 그대로 이 서버에서 하고, `solve()` 가 ccx 를 부르는 자리만
이것으로 갈린다(`solve.LocalCcx` ↔ `SteCcx`). 판정(`_judged`) · 메모리 재시도 · 모드 찾기 ·
질량 대조는 로컬과 **같은 코드**다 — 이 모듈은 결과 파일을 작업 폴더에 같은 이름으로
내려놓기만 한다.

## 명의 — 건 사람 것만 (E-3)

토큰은 작업을 건 사람(`requested_by`) 명의로만 받는다: 위임 비밀로 STE 의 `POST
/api/auth/sso` 를 부른다(조직 표준 「ste 방식」, HWAXPortal `docs/sso-delegation`). 못 받으면
`ste_auth` 로 끝낸다 — 서비스 계정 · 남의 토큰으로 대신하지 않고, **로컬로 몰래 풀지도
않는다** (사람은 그것을 STE 결과로 읽는다). 업로드 · 제출 · 상태 · 결과 · 취소를 모두 그 한
토큰으로 하므로 「업로드 주인 = 제출자」(STE 가 강제한다, 다르면 404)가 저절로 맞는다. STE 잡
인자 · 업로드 파일에는 어떤 자격도 넣지 않는다.

위임 비밀은 STE 에 **하나**다(`STE_SSO_SECRET` — 포털 · 게이트웨이가 쓰는 것과 같은 값). 쥔
쪽은 아무 이메일(STE 관리자 포함)의 토큰을 찍을 수 있고, STE 는 「누가 쓰나」 를 부르는 쪽에
맡긴다. client 이름(`X-Heax-Client`)은 STE 의 규칙대로여야 하고 다른 통로의 이름이면 안 된다
(`client_problem`). **2026-12-20 사용자 결정: HWAX 연계와 같은 방법** — 이 서버가 HWAX
게이트웨이처럼 그 하나뿐인 비밀을 쥐고 같은 머리 넷으로 위임을 부른다.

## 누가 쓰나 — 시스템 관리자가 정한다 (2026-12-20 사용자 결정)

STE 가 거르지 않으니 이 서버가 거른다: 시스템 관리자가 사람마다 켠 사람(`users.ste_allowed`)만
STE 로 푼다. 거르는 곳은 이 모듈 밖(`simulations.services.require_ste` — 작업 만들기 · 재시도 ·
DOE · MCP · 자동 파이프라인, 워커는 솔브 직전)이다. 허용을 끄거나 계정을 정지 · 삭제하면 그
사람의 도는 STE 잡이 끝난 뒤 이 서버의 client 로 받은 토큰을 회수한다(`revoke` — STE 의 포털
토큰은 만료가 없다). 회수는 그 client 의 것만이다(`X-Heax-Revoke-All` 을 보내지 않는다).

## STE 계약 — STE 소스로 확인했다 (2026-12-19)

SmartTwinExplorer main 5ec328e · KooSolverContainer master a6a1536 의 소스로 맞췄다(전에는
운영 STE 에 붙어 돈 클라이언트 · 문서에서 짐작했다). 붙는 서버는 SmartTwinExplorer 다 — 같은
조직의 SmartTwinCluster(stcx 대시보드)와 다른 서버라 그쪽 경로를 들이지 않는다.

- 위임: `POST /api/auth/sso`(머리 넷 → `{access_token, token_type, expires_in, user}` —
  `expires_in` 은 수명이 아니라 다시 받을 때를 알리는 값이다. 404 위임 꺼짐 · 401 비밀 틀림 ·
  이메일 꼴 아님 · 403 계정 정지), `POST /api/auth/sso/verify`(204 · 401 · 404), `GET
  /api/auth/me`. 인증 없이 `GET /api/health` · `GET /openapi.json`.
- 업로드: `POST /api/uploads` → 201 `{id, …}`, `PUT /api/uploads/{id}/{파일}`(octet-stream →
  `{…, sha256: {이름: hex}}` — `_check_sent`).
- 제출: `POST /api/jobs` 폼 `app` · `upload_id` · `params`(JSON 글자) → 잡 행. calculix 앱의
  인자는 **`ncpu` 하나**(1 ~ 노드 CPU 수)이고 모르는 키는 조용히 버린다 — 그래서 `{"ncpu": n}`
  만 보낸다(`SteCcx._ncpu`). 자원은 `--cpus-per-task=ncpu` 와 시간 한도 8시간(앱에 고정)뿐 —
  **메모리를 청할 수 없다**(`SteCcx.available_mb`).
- 상태: `GET /api/jobs/{id}?log_lines=1` — 낱말은 PENDING · RUNNING · CANCELLING · COMPLETED ·
  FAILED · CANCELLED, 끝은 `exit_code` · `failed_stage` · `reason_code` · `stages`(앱의 단계
  기록 — `note` 에 까닭), 시각은 `created_at` · `updated_at` 뿐이다(최대 메모리 · ccx 지문
  칸은 없다). 끝 모양 → 판정은 `SteCcx._outcome`.
- 취소: `DELETE /api/jobs/{id}` — 도는 잡은 scancel 하고 CANCELLING, 큐에서 빠지면
  CANCELLED · 143. **끝난 잡에 부르면 CANCELLED 로 덮어쓴다** — 그래서 먼저 묻고 PENDING ·
  RUNNING 일 때만 부른다(`_close_one`). 404 = 없거나 남의 잡, 503 = scancel 실패.
- 결과: `GET /api/jobs/{id}/result`(목록 — 이름 · 크기) · `…/result/file/{파일}` ·
  `…/summary`(앱 요약 — `solver` · `case_digest.inp_sha256`). ccx 는 STE 에서 `ccx.log` 에
  쓴다(KooCalculiX `run.sh` — 이쪽 이름 `ccx.out` 으로 받는다). Slurm 로그는 `slurm.out`
  (`[ccx] … · This is Version …` 줄 + ccx 로그)과 `slurm.err`(실패 문장 · 메모리 초과).
- 앱 정보: `GET /api/apps/{id}` → `{…, schema: {params}, available, unavailable_reason}`,
  모르는 앱은 404.
- 대기열: `GET /api/cluster` → `{cluster, controller, version, nodes, nodes_total, max_ncpu,
  nodes_idle, cpus_total, cpus_alloc}`(못 읽으면 503). 내 잡 수는 `GET
  /api/jobs?mine=1&limit=1` 의 `counts`.
- 자동 동기화: 그 사람이 STE 에서 켜 두었으면 잡도 동기화 대상이 된다(덱 · frd 가 그 사람
  PC 로 내려가고 STE 사본은 7일 뒤 지워진다) — 결과는 이 서버가 받으므로 낸 뒤 `PATCH
  /api/jobs/{id}` `{"sync_wanted": false}`(`SteCcx._unsync`).
- 오류 본문은 `{"detail": …}`. 맞는 길이 없는 POST 는 405 다(웹 화면을 함께 내는 STE).

운영 STE 에는 calculix 앱이 있다고 들었다(2026-12-20 사용자 — 스테이징 859a02d 에는 없었다).
확인은 앱 정보다: 허용된 사람이 풀 곳을 고를 때 그 사람 명의로 묻고(`probe`), 없으면 그렇게
말한다(앱 정보는 사람 토큰이 있어야 물을 수 있어 서버 화면의 연결 점검은 묻지 않는다). CA
묶음(`GET /api/sync/ca.pem`)은 받아 오지 않는다 — 처음 받는 CA 를 믿을 근거가 없다(관리자가
`STE_CA_BUNDLE` 로 준다).

## 취소를 STE 까지 (E-4, 2026-11-26)

자식은 SIGTERM 에 곧바로 죽어 낸 잡의 「끝」 을 장부에 못 적는다 — 그 잡은 클러스터에서 계속
돈다. **닫는 것은 워커다**(`close_open`): 장부에서 끝이 없는 잡을 낸 사람 명의로 취소하고
`CANCELLED` 를 볼 때까지 묻는다. 부르는 곳은 `simulations.services._note_ste_jobs` ·
`_close_stale_ste_jobs`.

## ccx 지문 (E-5)

잡마다 STE 가 알려 준 지문과 이 기계의 ccx 지문을 견줘 남긴다(`ccx_matches_local`). 고르기
전의 점검(앱 정보 · 마지막 잡 ↔ 워커들의 지문)은 `simulations.services.ste_fingerprint`. 실제
STE 는 지문을 앱 정보에도 잡 행에도 싣지 않는다 — 늘 「모른다」 라 막지 않는다. 대신 STE 의
ccx 판 글자(앱 요약의 `solver` · slurm.out 의 `[ccx]` 줄)를 잡마다 남긴다(`ccx_version` —
정보일 뿐 막지 않는다).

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
import os
import re
import shutil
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
#: STE 잡이 쓸 수 있다고 볼 메모리(GB) — 이름은 메모리를 청하던 때의 것을 그대로 쓴다(서버
#: 설정 `ste_mem_gb_max` 가 작업마다 고정돼 남아 있다).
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
#: STE 가 다시 받을 때를 안 적으면 — STE 가 주는 값(12시간). 토큰 자체에는 만료가 없다.
DEFAULT_TOKEN_SECONDS = 43200
#: **STE 잡이 쓸 수 있다고 볼 메모리**(GB)의 범위와 기본 — STE 의 calculix 앱은 메모리를 청할
#: 수 없어(`--mem` 이 없다) 잡은 Slurm 이 노드에서 주는 만큼으로 돈다. 그 몫을 알 때까지(운영
#: slurm.conf 의 DefMem — STE 담당에게 물을 것) 이 값을 그 잡의 메모리로 본다. 기본 64 GB 를
#: 그대로 두는 것은 2026-12-20 사용자 결정이다.
MEM_GB_MIN = 2
MEM_GB_MAX = 64
#: STE calculix 앱의 잡 시간 한도 — `app.yaml` 의 `slurm.time: "08:00:00"`(앱에 고정, 인자로
#: 못 바꾼다). 넘으면 Slurm 이 끊고 STE 는 CANCELLED · 143 으로 적는다.
STE_TIME_LIMIT_SECONDS = 8 * 3600
#: 이쪽이 청하지 않은 CANCELLED 를 시간 한도로 볼 여유 — 폴링 간격(15초) · STE 폴러(10초) ·
#: Slurm 이 신호를 보내고 기다리는 시간보다 넉넉히.
TIME_LIMIT_MARGIN_SECONDS = 600.0
HTTP_TIMEOUT = httpx.Timeout(60.0, connect=10.0)

#: STE 의 길 — 모두 SmartTwinExplorer 5ec328e 의 소스로 확인했다(모듈 머리글).
ENDPOINTS = {
    "sso": "/api/auth/sso",
    # 위임 비밀이 맞나 — 사람 · 토큰을 안 건드린다(204 · 401 · 404). 서버 화면의 연결 점검.
    "sso_verify": "/api/auth/sso/verify",
    # 그 사람 명의로 **이 client 가 받은** 토큰을 회수한다(`{ok, revoked}` — 없는 사람은 0).
    # `X-Heax-Revoke-All` 은 보내지 않는다(`revoke`).
    "sso_revoke": "/api/auth/sso/revoke",
    # 토큰이 살아 있나(그 사람 명의) — 풀 곳 고르기.
    "me": "/api/auth/me",
    # 닿나 · 어떤 창구가 있나 — 인증 없음.
    "health": "/api/health",
    "openapi": "/openapi.json",
    "uploads": "/api/uploads",
    "upload_file": "/api/uploads/{upload}/{name}",
    # 제출(POST) · 내 잡 수(GET `?mine=1&limit=1` 의 `counts`).
    "jobs": "/api/jobs",
    # 상태(GET) · 동기화 빼기(PATCH).
    "job": "/api/jobs/{job}",
    # 취소는 상태와 같은 길의 **DELETE** 다(`CANCEL_METHOD`).
    "cancel": "/api/jobs/{job}",
    "result": "/api/jobs/{job}/result",
    "result_file": "/api/jobs/{job}/result/file/{name}",
    "summary": "/api/jobs/{job}/summary",
    "app": "/api/apps/{app}",
    "cluster": "/api/cluster",
}
CANCEL_METHOD = "DELETE"
#: 상태를 물을 때 함께 받을 slurm.out 꼬리 줄 수 — 쓰지 않으므로 하나. **0 이면 STE 는 파일
#: 전체를 싣는다**(`log_tail` 이 `[-0:]` 로 자른다).
STATUS_LOG_LINES = 1

#: 결과로 받아 올 파일 — (STE 결과 폴더의 이름, 작업 폴더에 둘 이름). 로컬 ccx 가 남기는 것과
#: 같은 이름으로 둔다(요청서 A-2). STE 의 ccx 로그는 `ccx.log`(KooCalculiX `run.sh`)라 로컬
#: 이름(`ccx.out` — `_judged` · 본딩 보고가 읽는다)으로 바꿔 둔다.
RESULT_FILES = (
    ("model.frd", "model.frd"),
    ("model.dat", "model.dat"),
    ("model.sta", "model.sta"),
    ("model.cvg", "model.cvg"),
    ("ccx.log", "ccx.out"),
)
LOG_NAME = "ccx.out"
#: Slurm 로그 — 이름을 바꿔 둔다(실패를 읽을 단서다). 실패 문장 · 메모리 초과는 err 에 있다.
SLURM_LOGS = (("slurm.out", "ste-slurm.out"), ("slurm.err", "ste-slurm.err"))
SLURM_OUT = SLURM_LOGS[0][1]
SLURM_ERR = SLURM_LOGS[1][1]
#: 끝난 결과가 STE 목록과 어긋나면 다시 받는 횟수 · 간격 — STE 헤드의 NFS 는 계산 노드가 방금
#: 쓴 파일을 한동안 덜 보일 수 있다(STE `job_shared.sh.tmpl`).
RESULT_TRIES = 3
RESULT_RETRY_SECONDS = 5.0
#: 이 작업이 낸 STE 잡의 장부(한 줄에 하나, 토큰 없음) — 부모(워커)가 읽어 단계 기록 · 감사로
#: 옮긴다. 자식이 도중에 죽어도 낸 잡은 여기 남는다.
LEDGER_NAME = ".ste-jobs.jsonl"

#: 끝난 상태 — STE 가 내는 셋과, `_state` 가 FAILED 를 갈라 내는 둘(STE 가 메모리 · 시간 초과를
#: `reason_code` 로 적어 주는 판이 오면).
FINISHED = frozenset({"COMPLETED", "FAILED", "CANCELLED", "OUT_OF_MEMORY", "TIMEOUT"})
#: 도는 중 — CANCELLING 은 scancel 을 보낸 뒤 큐에서 빠지기까지다(STE `jobs.ACTIVE`).
ACTIVE = frozenset({"PENDING", "RUNNING", "CANCELLING"})
#: 취소를 청할 상태 — CANCELLING 은 이미 청했다.
CANCELABLE = frozenset({"PENDING", "RUNNING"})
RUNNING = frozenset({"RUNNING"})
#: 덱이 아니라 **STE 쪽 실행 환경**의 실패 — 입력 받기 · KooCalculiX 솔루션 · SIF(`ste-run.sh`
#: 의 사유, 종료 코드 2 · 3).
ENVIRONMENT_REASONS = frozenset({"bad_input", "solution_missing", "sif_missing"})
ENVIRONMENT_EXIT_CODES = frozenset({2, 3})
#: STE 가 끝을 못 믿는다고 적은 것 — 신호로 중단(취소 · 시간 초과 아닌 것) · 단계 기록 못 읽음.
STE_SIDE_REASONS = frozenset({"interrupted", "stage_record_unreadable"})

#: 이름 머리에서 그대로 두는 글자 — 출력 가능한 ASCII 에서 `%` 만 뺀다(HWAXPortal
#: `ste_credential._NAME_SAFE` 와 같은 규칙 — 한글 이름이면 httpx 가 머리를 못 싣는다).
_NAME_SAFE = "".join(c for c in string.printable if c not in "%\t\n\r\x0b\x0c")
_SHA = re.compile(r"sha256\s*[:=]\s*([0-9a-f]{64})", re.IGNORECASE)
_HEX64 = re.compile(r"[0-9a-f]{64}")
#: STE 가 client 이름을 접는 규칙(`routes/authn.py` 의 `_client_of`) — 소문자 · 숫자 · `-` ·
#: `_`, 32자까지. 이 꼴이 아니면 STE 가 다른 이름으로 접어 토큰 이름 · 회수가 어긋난다.
_CLIENT = re.compile(r"[a-z0-9_-]{1,32}")
#: 다른 통로의 client 이름 — STE 는 같은 (사람, client)의 직전 토큰을 지우므로 이 이름으로
#: 받으면 그 사람의 STE 웹(`web` — 비운 이름도 이것으로 접힌다) · 게이트웨이 · 포털 토큰이
#: 끊긴다.
TAKEN_CLIENTS = frozenset({"web", "gateway", "hwax-portal"})
#: 메모리로 끊긴 흔적 — KooCalculiX `run.sh` 의 실패 메모 「종료 코드 137」(SIGKILL = 128 + 9 —
#: cgroup 의 OOM 킬러가 보내는 신호)과 Slurm 이 slurm.err 에 적는 「oom_kill event」 ·
#: 「OOM Killed」.
_OOM_NOTE = re.compile(r"종료\s*코드\s*137\b")
_OOM_LOG = re.compile(r"oom[-_ ]kill|out[-_ ]of[-_ ]memory", re.IGNORECASE)
#: slurm.out 의 ccx 판 줄 — `[ccx] model.inp · 스레드 4 · This is Version 2.23`(`run.sh`).
_CCX_LINE = re.compile(r"^\[ccx\] .*?Version\s+([0-9][\w.]*)", re.MULTILINE)


def client_problem(client: str) -> str | None:
    """client 이름(`X-Heax-Client`)을 STE 에 쓸 수 없는 까닭 — 쓸 수 있으면 `None`. 이
    이름으로는 토큰을 받지 않는다(`mint`)."""
    if not _CLIENT.fullmatch(client):
        return (
            f"STE client 이름 {client!r} 을 쓸 수 없습니다 — STE 는 소문자 · 숫자 · '-' · '_' "
            f"32자까지만 받습니다(.env 의 {CLIENT_ENV}, 비우면 앱 이름)."
        )
    if client in TAKEN_CLIENTS:
        return (
            f"STE client 이름 {client!r} 은 다른 통로(STE 웹 · 게이트웨이 · 포털)의 "
            "이름입니다 — 이 이름으로 토큰을 받으면 그 사람의 그쪽 토큰이 끊깁니다. .env 의 "
            f"{CLIENT_ENV} 를 이 서버만의 이름으로 두세요(비우면 앱 이름)."
        )
    return None


@dataclass(frozen=True)
class SteConfig:
    base_url: str
    secret: str
    client: str
    app: str = DEFAULT_APP
    poll_seconds: float = POLL_SECONDS
    poll_grace_seconds: float = POLL_GRACE_SECONDS
    mem_gb_max: int = MEM_GB_MAX
    """STE 잡이 쓸 수 있다고 볼 메모리(GB, `STE_MEM_GB_MAX`) — 청하는 값이 아니다(모듈
    머리글)."""
    token_dir: Path | None = None
    ca_bundle: str = ""
    """STE 인증서를 믿을 CA 파일(`STE_CA_BUNDLE`). 비우면 httpx 기본 검증."""

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> SteConfig:
        """**비밀이 비면 STE 를 못 쓴다** — 그때 STE 로 걸린 작업은 `ste_auth` 로 끝난다.
        client 이름이 STE 의 규칙에 어긋나도 같다(`client_problem`)."""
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
        problem = client_problem(client)
        if problem:
            raise StageFailure("ste_auth", problem)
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
    """그 사람 명의의 STE 토큰 하나(토큰, 다시 받을 시각 epoch). client 이름이 STE 의 규칙에
    어긋나면 묻지도 않는다(`client_problem` — 다른 통로의 토큰을 끊지 않게)."""
    problem = client_problem(config.client)
    if problem:
        raise StageFailure("ste_auth", problem)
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
        with _slot(self.directory, self.config.client, email) as path:
            yield _Shared(path)


@contextlib.contextmanager
def _slot(directory: Path, client: str, email: str) -> Iterator[Path]:
    """그 사람의 나눠 둔 토큰 파일 — **파일 잠금을 쥔 채로** 그 자리를 준다. 이름은 (client,
    이메일)의 해시라 폴더를 들여다봐도 누구의 것인지 안 보인다. 잠금 파일은 지우지 않는다 —
    지우면 잠금을 기다리던 쪽과 새로 연 쪽이 서로 다른 파일을 잠근다."""
    key = hashlib.sha256(f"{client}\n{email}".encode()).hexdigest()[:32]
    lock = os.open(directory / f"{key}.lock", os.O_RDWR | os.O_CREAT, 0o600)
    try:
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield directory / f"{key}.json"
    finally:
        fcntl.flock(lock, fcntl.LOCK_UN)
        os.close(lock)


def forget_token(config: SteConfig, email: str) -> bool:
    """**이 기계에 나눠 둔 그 사람의 토큰을 지운다** — 지웠으면 참. 폴더가 없으면 만들지
    않는다(나눠 둔 것이 없다). 다른 기계의 워커가 나눠 둔 것은 그 기계에 남지만, STE 에서
    회수한 토큰이라 쓰면 401 이다 — 그리고 그 사람의 STE 사용이 막혀 있으면 워커가 솔브 전에
    멈춘다."""
    directory = config.token_dir
    if directory is None or not directory.is_dir():
        return False
    usable = _usable_dir(directory)
    if usable is None:
        return False
    with _slot(usable, config.client, email) as path:
        try:
            path.unlink()
        except FileNotFoundError:
            return False
    return True


def revoke(config: SteConfig, email: str) -> int:
    """그 사람 명의로 **이 서버(client)가 받은** STE 토큰을 STE 에서 회수한다 — 회수한
    수(없는 사람 · 이미 회수한 것은 0, 멱등). STE `POST /api/auth/sso/revoke`(머리 셋: 위임
    비밀 · 이메일 · client).

    **`X-Heax-Revoke-All` 은 보내지 않는다** — 보내면 그 사람의 포털 · STE 웹 · 게이트웨이
    토큰까지 통로와 상관없이 끊긴다. 이 서버가 거둘 것은 자기 client 의 것뿐이다. client
    이름이 다른 통로의 것이면(`client_problem`) 묻지도 않는다 — 그 통로의 토큰을 회수하게
    된다.

    STE 를 부르기 전에 이 기계에 나눠 둔 토큰부터 지운다(`forget_token`) — STE 가 안 닿아도
    이 기계는 그 토큰을 더 쓰지 않는다. 못 닿음 · 5xx 는 `ste_unavailable`, 거절(4xx)은
    `ste_auth`.
    """
    forget_token(config, email)
    problem = client_problem(config.client)
    if problem:
        raise StageFailure("ste_auth", problem)
    headers = {
        "X-Heax-Gateway-Secret": config.secret,
        "X-Heax-User-Email": email,
        "X-Heax-Client": config.client,
    }
    try:
        with http_client(config, timeout=PROBE_TIMEOUT) as http:
            response = http.post(config.base_url + ENDPOINTS["sso_revoke"], headers=headers)
    except httpx.HTTPError as failure:
        raise StageFailure(
            "ste_unavailable",
            f"STE 에 닿지 못해 {email} 의 STE 토큰을 회수하지 "
            f"못했습니다({type(failure).__name__}).",
        ) from failure
    if response.status_code >= 500:
        raise StageFailure(
            "ste_unavailable",
            f"STE 가 토큰 회수에 {response.status_code} 로 답했습니다: {_detail(response)}",
        )
    if response.status_code != 200:
        raise StageFailure(
            "ste_auth",
            f"STE 가 {email} 의 토큰 회수를 받지 않았습니다(HTTP {response.status_code}): "
            f"{_detail(response)}",
        )
    revoked = _json_dict(response).get("revoked")
    if isinstance(revoked, bool) or not isinstance(revoked, int):
        return 0
    return revoked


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
    """제출 본문 — 폼 칸 셋(`app` · `upload_id` · `params`), 인자는 JSON 글자로(STE
    `routes/jobs.py` 의 `Form`)."""
    return {"app": app, "upload_id": upload, "params": json.dumps(params)}


def _state(status: dict[str, Any]) -> str:
    """STE 상태 낱말 하나. FAILED 에 `reason_code` 가 메모리 · 시간 초과로 실려 오면 그것으로
    가른다(재시도가 갈린다 — 요청서 A-3). 지금 STE 는 둘 다 `solver_failed` · CANCELLED 로 적어
    판정은 `SteCcx._outcome` 이 흔적으로 한다."""
    state = str(status.get("state") or "").strip().upper().split(" ")[0]
    reason = str(status.get("reason_code") or "").lower()
    if state == "FAILED" and reason in {"out_of_memory", "oom"}:
        return "OUT_OF_MEMORY"
    if state == "FAILED" and reason == "timeout":
        return "TIMEOUT"
    return state


def _stage(status: dict[str, Any]) -> tuple[str | None, str]:
    """STE 단계 기록(`failed_stage` · `stages`) → (실패한 단계, 메모). 실패한 단계가 없으면
    마지막 단계의 메모다(후처리만 실패한 완료 · 신호로 중단된 취소)."""
    failed = status.get("failed_stage")
    stages = status.get("stages")
    rows = [one for one in stages if isinstance(one, dict)] if isinstance(stages, list) else []
    chosen = next((one for one in rows if one.get("status") == "fail"), None)
    if chosen is None and rows:
        chosen = rows[-1]
    note = chosen.get("note") if chosen else None
    return (
        str(failed) if isinstance(failed, str) and failed else None,
        note.strip()[:300] if isinstance(note, str) else "",
    )


# --- 고를 수 있나(요청서 E-2) -------------------------------------------------------

#: 화면이 기다리는 한도 — 고르는 창이 STE 를 오래 기다리면 안 된다.
PROBE_TIMEOUT = httpx.Timeout(8.0, connect=5.0)
#: 대기열 요약(`GET /api/cluster`)에서 읽는 정수 칸 — STE `slurm.cluster_info()` 의 이름. 할당
#: 코어는 이쪽 이름(`cpus_allocated`)으로 싣는다.
QUEUE_KEYS = {
    "nodes_total": "nodes_total",
    "nodes_idle": "nodes_idle",
    "cpus_total": "cpus_total",
    "cpus_alloc": "cpus_allocated",
    "max_ncpu": "max_ncpu",
}


@dataclass(frozen=True)
class Probe:
    """이 사람 명의로 STE 를 쓸 수 있나 — 못 쓰면 까닭(사람이 읽을 한 줄), 쓰면 대기열."""

    available: bool
    reason: str | None = None
    queue: dict[str, Any] | None = None


def probe(config: SteConfig, email: str, name: str = "") -> Probe:
    """**닿나 · 그 사람의 토큰이 사나 · 앱이 있나**로 고를 수 있나를 정하고, 대기열은 덤으로
    묻는다.

    - 닿나 — `GET /api/health`(인증 없음). 못 닿거나 5xx 면 못 고른다.
    - 토큰 — 그 사람 명의로 받아(워커와 같은 자리에 나눠 둔 것을 쓴다 — `Tokens`, 살아 있으면
      새로 받지 않는다) `GET /api/auth/me`. 거절이면 STE 의 문장 그대로.
    - 앱 — `GET /api/apps/{app}`. 없거나(404) STE 가 쓸 수 없다고 하면(`available: false`) 못
      고른다(`app_problem`). 못 읽으면 막지 않는다 — 제출이 같은 까닭으로 거절된다.
    - 대기열 — `GET /api/cluster` 와 내 잡 수(`GET /api/jobs?mine=1&limit=1`). **헤드의 slurm
      조회 하나가 STE 전체를 막지 않게** 못 읽으면 「모름」(그 칸 없음)으로 두고 고를 수는
      있다.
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
        try:
            app = session.call("GET", ENDPOINTS["app"].format(app=config.app), what="앱 정보")
        except StageFailure as failure:
            if failure.code == "ste_auth":
                return Probe(False, failure.message)
            logger.info("STE 앱 정보를 못 읽었습니다(고르기는 막지 않음): %s", failure.message)
        else:
            missing = app_problem(config.app, app)
            if missing:
                return Probe(False, missing)
        return Probe(True, None, _cluster_queue(session))
    finally:
        http.close()


def app_problem(app: str, response: httpx.Response) -> str | None:
    """앱 정보(`GET /api/apps/{app}`)의 답 → 그 앱으로 잡을 못 내는 까닭(사람이 읽을 한 줄).
    404 면 이 STE 에 그 앱이 없고, `available: false` 면 STE 가 적은 까닭(`unavailable_reason`)
    그대로다. 그 밖(다른 4xx · 못 읽음)은 `None` — 막지 않는다."""
    if response.status_code == 404:
        return (
            f"이 STE 에 「{app}」 앱이 없습니다(404: {_detail(response)}) — STE 에 CalculiX "
            "앱(KooCalculiX 솔루션)이 들어와야 STE 로 풀 수 있습니다. 앱 이름이 다르면 서버 "
            "화면의 「STE 앱」 을 고치세요."
        )
    if response.status_code >= 400:
        return None
    body = _json_dict(response)
    if body.get("available") is False:
        why = str(body.get("unavailable_reason") or "").strip() or "까닭을 적지 않았습니다"
        return f"STE 가 「{app}」 앱을 지금 쓸 수 없다고 합니다: {why}"
    return None


def _health(config: SteConfig, http: httpx.Client) -> str | None:
    """STE 에 닿나(`GET /api/health`, 인증 없음) — 닿으면 `None`, 아니면 사람이 읽을 한 줄."""
    try:
        response = http.get(config.base_url + ENDPOINTS["health"])
    except httpx.HTTPError as failure:
        return f"STE 에 닿지 못했습니다({type(failure).__name__})."
    if response.status_code >= 500:
        return f"STE 가 상태 확인에 {response.status_code} 로 답했습니다: {_detail(response)}"
    return None


def _get_json(
    session: SteSession, path: str, what: str, *, params: Mapping[str, Any] | None = None
) -> Any:
    """덤으로 묻는 것 — 못 읽으면(못 닿음 · 5xx · 4xx · JSON 아님) `None`. 두 번째 401 만
    올린다(그 사람의 토큰이 죽었다)."""
    try:
        response = session.call("GET", path, what=what, params=params)
    except StageFailure as failure:
        if failure.code == "ste_auth":
            raise
        logger.info("STE %s 를 못 읽었습니다(막지 않음): %s", what, failure.message)
        return None
    if response.status_code >= 400:
        return None
    try:
        return response.json()
    except ValueError:
        return None


def _cluster_queue(session: SteSession) -> dict[str, Any] | None:
    """대기열 요약 + 내 잡 수 — 못 읽은 칸은 없다(모름). 고르기는 막지 않는다."""
    found: dict[str, Any] = {}
    try:
        found.update(_queue(_get_json(session, ENDPOINTS["cluster"], "대기열 요약")) or {})
        mine = _get_json(
            session, ENDPOINTS["jobs"], "내 잡 수", params={"mine": 1, "limit": 1}
        )
    except StageFailure as failure:
        logger.info("STE 대기열을 못 읽었습니다(고르기는 막지 않음): %s", failure.message)
        return found or None
    found.update(_mine(mine))
    return found or None


def _queue(body: Any) -> dict[str, Any] | None:
    """`GET /api/cluster` → 노드 · 코어 칸(`QUEUE_KEYS`)과 Slurm 판(`slurm_version`). 남은
    코어는 셈한다. 노드 목록 · 컨트롤러(헤드 호스트 이름)는 싣지 않는다."""
    if not isinstance(body, dict):
        return None
    found: dict[str, Any] = {
        ours: body[theirs]
        for theirs, ours in QUEUE_KEYS.items()
        if isinstance(body.get(theirs), int) and not isinstance(body.get(theirs), bool)
    }
    total, allocated = found.get("cpus_total"), found.get("cpus_allocated")
    if total is not None and allocated is not None:
        found["cpus_idle"] = max(0, total - allocated)
    version = body.get("version")
    if isinstance(version, str) and version.strip():
        found["slurm_version"] = version.strip()[:40]
    return found or None


def _mine(body: Any) -> dict[str, int]:
    """`GET /api/jobs?mine=1` 의 `counts`(상태별 건수 — 없는 상태는 빠진다) → 내 대기 · 실행 잡
    수. 취소 중(CANCELLING)인 잡도 아직 클러스터에 있어 실행으로 센다. 그 사람의 STE 잡 전부다
    (STE 웹 · 다른 도구로 낸 것 포함)."""
    counts = body.get("counts") if isinstance(body, dict) else None
    if not isinstance(counts, dict):
        return {}

    def count(*states: str) -> int:
        return sum(
            value
            for state in states
            if isinstance(value := counts.get(state, 0), int) and not isinstance(value, bool)
        )

    return {"mine_pending": count("PENDING"), "mine_running": count("RUNNING", "CANCELLING")}


def app_fingerprint(config: SteConfig, email: str, name: str = "") -> str | None:
    """**STE 앱이 쓰는 ccx 의 sha256**(요청서 E-5 · A-2) — 그 사람 명의로 앱 정보를 묻는다.
    길이 없거나(404) · 칸이 없거나 · 못 닿으면 `None`(모른다 — 다르다가 아니다). 실제 STE 는 이
    칸을 싣지 않는다(모듈 머리글 「ccx 지문」)."""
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


# --- 서버 화면의 연결 점검 ----------------------------------------------------------------

#: 위임 비밀 확인의 답 — `ok` 맞음 · `wrong` 틀림 · `off` 위임 꺼짐(또는 확인 창구가 없는
#: 옛 판) · `unknown` 못 물음 · 모르는 답.
SecretState = Literal["ok", "wrong", "off", "unknown"]
#: STE 의 공개 API 목록(`/openapi.json`)에 이 서버가 쓰는 창구가 있나 — `ok` 다 있음 ·
#: `missing` 빠진 것이 있음(옛 판 · 다른 서버) · `unknown` 못 읽음.
ContractState = Literal["ok", "missing", "unknown"]
#: 연결 점검이 API 목록에서 찾는 창구 — (메서드, 길 꼴, 사람이 읽을 이름). 이 서버가 맞춘 판
#: (SmartTwinExplorer 5ec328e)부터 있는 것이다.
CONTRACT = (
    ("delete", re.compile(r"/api/jobs/\{[^/{}]+\}"), "잡 취소(DELETE /api/jobs/{id})"),
    ("get", re.compile(r"/api/apps/\{[^/{}]+\}"), "앱 정보(GET /api/apps/{id})"),
    ("get", re.compile(r"/api/jobs/\{[^/{}]+\}/result"), "결과 목록(GET …/result)"),
)


@dataclass(frozen=True)
class Connection:
    """**사람 토큰 없이** 본 STE 연결 — 닿나(`GET /api/health`) · 이 서버가 쓰는 창구가 있나
    (`GET /openapi.json`) · 위임 비밀이 맞나(`POST /api/auth/sso/verify`) · client 이름. 모두
    사람 · 토큰을 안 건드린다."""

    reachable: bool
    reach_note: str
    secret: SecretState
    secret_note: str
    contract: ContractState = "unknown"
    contract_note: str = ""
    client_note: str | None = None
    """client 이름을 STE 에 쓸 수 없는 까닭(`client_problem`). 쓸 수 있으면 `None`."""


def check_connection(config: SteConfig) -> Connection:
    """서버 화면의 「연결 점검」 — 주소 · 인증서 · 창구 · 위임 비밀 · client 이름을 사람 토큰
    없이 본다. 비밀이 비었으면(`config.secret == ""`) 비밀은 묻지 않는다(부른 쪽이 「비밀
    없음」 을 적는다)."""
    client_note = client_problem(config.client)
    try:
        http = http_client(config, timeout=PROBE_TIMEOUT)
    except StageFailure as failure:
        return Connection(
            False,
            failure.message,
            "unknown",
            "인증서를 못 믿어 묻지 않았습니다.",
            client_note=client_note,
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
            return Connection(
                False,
                note,
                "unknown",
                "닿지 못해 비밀을 확인하지 못했습니다.",
                client_note=client_note,
            )
        if health.status_code >= 500:
            reachable = False
            reach_note = (
                f"STE 에 닿지만 상태 확인이 {health.status_code} 입니다: {_detail(health)}"
            )
        else:
            reachable = True
            reach_note = f"STE 에 닿습니다(상태 확인 HTTP {health.status_code})."
        contract, contract_note = _contract(config, http)
        secret: SecretState = "unknown"
        secret_note = ""
        if config.secret:
            secret, secret_note = _verify_secret(config, http)
        return Connection(
            reachable,
            reach_note,
            secret,
            secret_note,
            contract,
            contract_note,
            client_note,
        )
    finally:
        http.close()


def _contract(config: SteConfig, http: httpx.Client) -> tuple[ContractState, str]:
    """STE 의 공개 API 목록(`GET /openapi.json`, 인증 없음)에 이 서버가 쓰는 창구(`CONTRACT`)가
    있나. 앱(`calculix`)이 있는지는 사람 토큰이 있어야 물을 수 있어 풀 곳 고르기가 본다."""
    try:
        response = http.get(config.base_url + ENDPOINTS["openapi"])
    except httpx.HTTPError as failure:
        return "unknown", (
            f"STE 의 API 목록(/openapi.json)을 읽지 못했습니다({type(failure).__name__})."
        )
    paths = _json_dict(response).get("paths") if response.status_code < 400 else None
    if not isinstance(paths, dict):
        return "unknown", (
            f"STE 의 API 목록(/openapi.json)을 읽지 못했습니다(HTTP {response.status_code})."
        )
    missing = [
        what
        for method, pattern, what in CONTRACT
        if not any(
            pattern.fullmatch(str(path)) and isinstance(ops, dict) and method in ops
            for path, ops in paths.items()
        )
    ]
    if missing:
        return "missing", (
            f"STE 의 API 목록에 {' · '.join(missing)} 이 없습니다 — 이 서버가 맞춘 판"
            "(SmartTwinExplorer 5ec328e)보다 옛 판이거나 다른 서버입니다. 그 창구를 쓰는 일"
            "(취소 · 고르기 · 결과 확인)이 실패합니다."
        )
    return (
        "ok",
        "STE 의 API 목록에 이 서버가 쓰는 창구(잡 취소 · 앱 정보 · 결과 목록)가 있습니다.",
    )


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
            "의 값과 맞추세요."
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
    jobs: list[dict[str, Any]] = field(default_factory=list)
    sleep: Callable[[float], None] = time.sleep
    where: str = "ste"
    app_info: dict[str, Any] | None = None
    """STE 앱 정보(`GET /api/apps/{app}`) — 첫 잡을 낼 때 한 번 묻는다(`_app`)."""
    ncpu_cap: int | None = None
    cap_known: bool = False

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
        """**STE 잡이 쓸 수 있다고 보는 메모리** — STE 는 메모리를 청할 수 없다(calculix 앱의
        자원은 스레드 · 시간 한도뿐). 운영 Slurm 이 잡에 주는 몫을 알 때까지 설정값
        (`STE_MEM_GB_MAX`)을 그 잡의 메모리로 본다 — 어림이 그 70 % 를 넘으면 `plan_solver` 가
        반복 솔버를 고른다(고를 수 있으면)."""
        return float(self.session.config.mem_gb_max * 1024)

    def run(
        self, deck: Path, *, timeout_seconds: int, env_extra: Mapping[str, str] | None
    ) -> subprocess.CompletedProcess[str]:
        session = self.session
        config = session.config
        self._app()
        # **고유치 덱은 한 스레드**(`solve.eigen_env` — 여러 스레드의 SPOOLES 는 같은 덱에도
        # 다른 고유치를 냈다). STE 의 calculix 앱은 ncpu 하나를 모든 단계(OMP ·
        # CCX_NPROC_*)에 같이 준다 — 방정식 풀이만 한 스레드로 둘 길이 없어 잡 전체를 하나로
        # (2026-12-20 사용자 결정으로 유지 — STE 가 방정식 풀이 스레드를 따로 받으면 바꾼다).
        single = str((env_extra or {}).get("CCX_NPROC_EQUATION_SOLVER") or "").strip() == "1"
        ncpu = self._ncpu(1 if single else self.threads)
        if timeout_seconds > STE_TIME_LIMIT_SECONDS:
            logger.info(
                "이 단계의 시간 한도(%d초)가 STE 잡의 시간 한도(8시간)보다 깁니다 — 실행이 "
                "8시간을 넘으면 STE 가 먼저 끊습니다",
                timeout_seconds,
            )
        # **지난 결과를 먼저 지운다** — 이번 잡이 어떤 파일을 못 내면, 지난 잡의 것을 이번
        # 것으로 읽게 된다(모드 찾기 · 반복 솔버 재시도가 같은 폴더를 다시 푼다).
        for _, name in (*RESULT_FILES, *SLURM_LOGS):
            (self.workdir / name).unlink(missing_ok=True)

        upload = session.accepted(
            session.call("POST", ENDPOINTS["uploads"], what="업로드 만들기"), "업로드 만들기"
        )
        upload_id = str(upload.get("id") or "")
        if not upload_id:
            raise StageFailure("ste_rejected", "STE 가 업로드 번호를 주지 않았습니다.")
        data = deck.read_bytes()
        sent = hashlib.sha256(data).hexdigest()
        put = session.accepted(self._put(upload_id, deck.name, data), "덱 올리기")
        _check_sent(put, deck.name, sent, upload_id)
        submitted = session.accepted(
            session.call(
                "POST",
                ENDPOINTS["jobs"],
                what="잡 내기",
                data=_submit_form(config.app, upload_id, {"ncpu": ncpu}),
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
            "ncpu": ncpu,
        }
        used = submitted.get("params")
        if isinstance(used, dict):
            # STE 가 실제로 쓴 인자 — 모르는 키는 STE 가 조용히 버린다.
            record["ste_params"] = used
        self._ledger({"event": "submit", **record, "at": time.time()})
        logger.info(
            "STE 잡 %s 를 냈습니다(%s 명의, 스레드 %s — 메모리는 청하지 못하고 시간 한도는 "
            "STE 의 8시간)",
            job,
            session.email,
            used.get("ncpu", ncpu) if isinstance(used, dict) else ncpu,
        )
        self._unsync(job, submitted)

        status, queued, running = self._wait(job, timeout_seconds)
        state = _state(status)
        self._fetch(job)
        failed_stage, note = _stage(status)
        problem: str | None = None
        summary: dict[str, Any] = {}
        if state == "COMPLETED":
            problem = self._settle(job)
            summary = self._summary_of(job)
            digest = _inp_digest(summary)
            if problem is None and digest and digest != sent:
                problem = (
                    f"STE 가 푼 덱의 sha256({digest[:12]}…)이 보낸 덱({sent[:12]}…)과 다릅니다"
                )
        log = _read(self.workdir / LOG_NAME)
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
        version = _ccx_version(summary, _read(self.workdir / SLURM_OUT))
        for key, value in (
            ("failed_stage", failed_stage),
            ("ste_note", note),
            ("ccx_version", version),
            ("result_problem", problem),
        ):
            if value:
                record[key] = value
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
        if problem:
            raise StageFailure(
                "ste_transfer",
                f"STE 잡 {job} 의 결과를 온전히 받지 못했습니다({problem}) — 몇 번 다시 "
                "받아도 같았습니다. 다시 실행하거나 「이 서버」 에서 푸세요.",
            )
        return self._outcome(record, log, _read(self.workdir / SLURM_ERR))

    def summary(self) -> dict[str, object]:
        if not self.jobs:
            return {}
        last = self.jobs[-1]
        found: dict[str, object] = {
            "solved_on": "ste",
            "ste_jobs": len(self.jobs),
            "ste_ncpu": (last.get("ste_params") or {}).get("ncpu", last.get("ncpu")),
            "ste_queued_seconds": round(sum(one.get("queued_s") or 0 for one in self.jobs), 1),
            "ste_run_seconds": round(sum(one.get("run_s") or 0 for one in self.jobs), 1),
        }
        if last.get("ccx_version"):
            found["ste_ccx_version"] = last["ccx_version"]
        return found

    def detail(self) -> str:
        if not self.jobs:
            return ""
        queued = sum(one.get("queued_s") or 0 for one in self.jobs)
        return f" · STE 잡 {len(self.jobs)}개(대기 {queued:.0f}초)"

    # --- 속 ---

    def _app(self) -> dict[str, Any]:
        """앱 정보 — 처음 한 번 묻는다. **앱이 없거나(404) · STE 가 쓸 수 없다고 하면
        (`available: false`) 올리기 전에 `ste_rejected`** 로 끝낸다(`app_problem`). 그 밖의
        4xx 는 빈 것으로 두고 낸다(제출이 STE 의 문장으로 거절된다)."""
        if self.app_info is not None:
            return self.app_info
        app = self.session.config.app
        response = self.session.call("GET", ENDPOINTS["app"].format(app=app), what="앱 정보")
        problem = app_problem(app, response)
        if problem:
            raise StageFailure("ste_rejected", problem)
        self.app_info = _json_dict(response) if response.status_code < 400 else {}
        return self.app_info

    def _ncpu(self, wanted: int) -> int:
        """STE 에 낼 `ncpu` — 앱 schema 의 상한(수, 또는 `node_cpus` 면 `/api/cluster` 의
        `max_ncpu`)을 넘으면 그것으로 줄인다(넘기면 STE 가 400 으로 거절한다). 상한을 모르면
        그대로 낸다."""
        if not self.cap_known:
            self.ncpu_cap, self.cap_known = self._read_cap(), True
        cap = self.ncpu_cap
        if cap is not None and wanted > cap:
            logger.info(
                "STE 의 ncpu 상한이 %d 이라 스레드 %d 을 %d 로 줄입니다", cap, wanted, cap
            )
            return cap
        return max(1, wanted)

    def _read_cap(self) -> int | None:
        limit = _param_max(self._app(), "ncpu")
        if isinstance(limit, int):
            return max(1, limit)
        if limit != "node_cpus":
            return None
        body = _get_json(self.session, ENDPOINTS["cluster"], "대기열 요약")
        value = body.get("max_ncpu") if isinstance(body, dict) else None
        if isinstance(value, int) and not isinstance(value, bool) and value > 0:
            return value
        logger.info("STE 의 노드 CPU 수를 못 읽었습니다 — 스레드를 줄이지 않고 냅니다")
        return None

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

    def _unsync(self, job: str, row: dict[str, Any]) -> None:
        """**STE 자동 동기화에서 뺀다** — 그 사람이 STE 에서 자동 동기화를 켰으면 이 잡도
        대상이 돼(잡 행의 `sync_wanted`) 덱 · frd 가 그 사람 PC 로 내려가고 STE 사본은 7일 뒤
        지워진다. 결과는 이 서버가 받으니 뺀다. 못 빼도 해석은 그대로 간다(경고 로그만)."""
        if "sync_wanted" in row and not row["sync_wanted"]:
            return
        try:
            response = self.session.call(
                "PATCH",
                ENDPOINTS["job"].format(job=job),
                what="자동 동기화 빼기",
                json={"sync_wanted": False},
            )
        except StageFailure as failure:
            logger.warning(
                "STE 잡 %s 를 자동 동기화에서 빼지 못했습니다(해석은 이어 갑니다): %s",
                job,
                failure.message,
            )
            return
        if response.status_code >= 400:
            logger.warning(
                "STE 잡 %s 를 자동 동기화에서 빼지 못했습니다(HTTP %d — 해석은 이어 "
                "갑니다): %s",
                job,
                response.status_code,
                _detail(response),
            )

    def _wait(self, job: str, timeout_seconds: int) -> tuple[dict[str, Any], float, float]:
        """끝날 때까지 묻는다 → (마지막 상태, 대기 초, 실행 초). 못 읽는 동안은 `poll_grace`
        까지 참는다. 시간을 넘기면 STE 에서 취소하고 `timeout`."""
        config = self.session.config
        path = ENDPOINTS["job"].format(job=job)
        submitted = time.monotonic()
        last_heard = submitted
        began: float | None = None
        while True:
            status: dict[str, Any] | None = None
            try:
                response = self.session.call(
                    "GET", path, what="잡 상태", params={"log_lines": STATUS_LOG_LINES}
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
                status = _json_dict(response)
            now = time.monotonic()
            if status is not None:
                state = _state(status)
                if began is None and state in RUNNING:
                    began = now
                if state in FINISHED:
                    return (
                        status,
                        *_durations(
                            status,
                            now - submitted,
                            None if began is None else began - submitted,
                        ),
                    )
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
        """시간을 넘긴 잡을 STE 에서 취소한다 — 되는 만큼만(판정은 그대로 `timeout`). **도는
        잡에만** 청한다(`request_cancel` — 끝난 잡에 부르면 STE 가 CANCELLED 로 덮어쓴다). 못
        했으면 그 까닭(사람이 읽을 한 줄). 끝을 장부에 적는 것은 워커의 `close_open` 이다(다시
        묻고 끝을 본다)."""
        try:
            request_cancel(self.session, job)
        except StageFailure as failure:
            return failure.message
        return None

    def _fetch(self, job: str) -> None:
        """결과를 작업 폴더에 — 이름은 로컬 ccx 가 남기는 그대로(`RESULT_FILES`). 없는 파일
        (404)은 건너뛴다 — 무엇이 빠졌는지는 판정이 말한다. ccx 로그(`ccx.log`)가 없으면
        slurm.out 으로 대신한다(`run.sh` 가 ccx 로그를 그대로 싣는다)."""
        for remote, local in RESULT_FILES:
            self._download(job, remote, self.workdir / local)
        for remote, local in SLURM_LOGS:
            with contextlib.suppress(StageFailure):
                self._download(job, remote, self.workdir / local)
        log, slurm_out = self.workdir / LOG_NAME, self.workdir / SLURM_OUT
        if not log.is_file() and slurm_out.is_file():
            shutil.copyfile(slurm_out, log)

    def _settle(self, job: str) -> str | None:
        """**받은 결과가 온전한가** — STE 결과 목록(`…/result`)의 크기와 받은 크기, `model.frd`
        의 끝 표시(` 9999`). STE 헤드의 NFS 는 방금 쓴 파일을 한동안 덜 보일 수 있다 — 어긋나면
        잠시 뒤 그 파일만 다시 받는다. 끝내 어긋나면 그 까닭(사람이 읽을 한 줄), 맞으면
        `None`."""
        problems: dict[str, str] = {}
        for attempt in range(1, RESULT_TRIES + 1):
            problems = self._result_problems(self._listing(job))
            if not problems:
                return None
            if attempt == RESULT_TRIES:
                break
            logger.warning(
                "STE 잡 %s 의 결과가 덜 받아졌습니다(%s) — %.0f초 뒤 다시 받습니다",
                job,
                "; ".join(problems.values()),
                RESULT_RETRY_SECONDS,
            )
            self.sleep(RESULT_RETRY_SECONDS)
            for remote, local in RESULT_FILES:
                if remote in problems:
                    self._download(job, remote, self.workdir / local)
        return "; ".join(problems.values())

    def _result_problems(self, listing: dict[str, int] | None) -> dict[str, str]:
        problems: dict[str, str] = {}
        for remote, local in RESULT_FILES:
            path = self.workdir / local
            want = (listing or {}).get(remote)
            got = path.stat().st_size if path.is_file() else None
            if want is not None and got != want:
                problems[remote] = f"{remote} {got or 0:,} B — STE 목록 {want:,} B"
            elif remote.endswith(".frd") and got and not _frd_complete(path):
                problems[remote] = f"{remote} 의 끝 표시(9999)가 없습니다"
        return problems

    def _listing(self, job: str) -> dict[str, int] | None:
        """STE 결과 목록 → {이름: 크기}. 못 읽으면(옛 판 · 5xx) `None` — 크기는 견주지
        않는다."""
        body = _get_json(self.session, ENDPOINTS["result"].format(job=job), "결과 목록")
        files = body.get("files") if isinstance(body, dict) else None
        if not isinstance(files, list):
            return None
        return {
            str(one["name"]): int(one["size"])
            for one in files
            if isinstance(one, dict)
            and isinstance(one.get("name"), str)
            and isinstance(one.get("size"), int)
        }

    def _summary_of(self, job: str) -> dict[str, Any]:
        """STE 잡 요약(`…/summary` — 앱이 남긴 `summary.json` 위에 STE 의 판정). 못 읽으면
        빈 것."""
        body = _get_json(self.session, ENDPOINTS["summary"].format(job=job), "잡 요약")
        return body if isinstance(body, dict) else {}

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

    def _outcome(
        self, record: dict[str, Any], log: str, err: str
    ) -> subprocess.CompletedProcess[str]:
        """STE 잡의 끝 → 로컬과 같은 판정 재료. KooCalculiX `run.sh` · STE `ste-run.sh` · STE
        폴러가 남기는 끝 모양(STE 소스 5ec328e · a6a1536):

        | 끝 | STE 가 적는 것 | 여기서 |
        |---|---|---|
        | 정상 · 후처리만 실패 | COMPLETED · 0 | `_judged` 가 로컬과 똑같이 |
        | 메모리 초과(ccx 만) | FAILED · 1 · 메모 「종료 코드 137」 | `out_of_memory` |
        | 메모리 초과(잡 셸까지) | FAILED · 종료 코드 없음 | slurm.err 에 OOM 이면 위와 같다 |
        | `*ERROR` · ccx 가 덜 끝남 | FAILED · 1 · `solver_failed` | 로그에 오류면 `_judged` |
        | 시간 한도(8시간) · scancel | CANCELLED · 143 | 8시간 가까이 돌았으면 `timeout` |
        | 한도에서 끝 못 적음 | FAILED · 코드 없음 · `interrupted` | 8시간 가까이면 `timeout` |
        | 입력 거절 · 솔루션 · SIF 없음 | FAILED · 2 · 3 | `ste_rejected` — 덱 탓이 아니다 |
        | 끝을 못 적음 · 단계 기록 못 읽음 | FAILED · 종료 코드 없음 · 0 | `ste_unavailable` |

        메모리 · 시간 초과는 로컬의 그 실패 코드로 올린다(`solve()` 가 메모리면 반복 솔버로
        한 번 더 푼다). 메모리 흔적을 ccx 의 오류보다 먼저 본다 — 로컬도 SIGKILL 이면 로그를
        보기 전에 `out_of_memory` 다(`tools.run`)."""
        from app.core.calculix.solve import ERROR_MARK  # 순환 import 를 피한다

        job, state = record["ste_job_id"], record["ste_state"]
        exit_code = record.get("exit_code")
        reason = record.get("reason_code")
        note = str(record.get("ste_note") or "")
        said = f" — STE: {note}" if note else ""
        if state == "COMPLETED":
            if note:
                logger.info("STE 잡 %s 이 메모를 남겼습니다: %s", job, note)
            # 판정은 `_judged` 가 로컬과 똑같이 — 같은 덱이면 같은 실패 문장이다.
            return subprocess.CompletedProcess(
                args=["ccx", "(STE)", job], returncode=0, stdout=log, stderr=""
            )
        if state == "OUT_OF_MEMORY":
            used = record.get("max_rss_mb")
            raise StageFailure(
                "out_of_memory",
                f"CalculiX 가 STE 노드의 메모리를 넘어 끊겼습니다(잡 {job}"
                + (f", 최대 {used:,.0f} MB" if isinstance(used, int | float) else "")
                + ") — STE 는 잡 메모리를 청할 수 없어 노드가 주는 만큼으로 돕니다.",
            )
        if state == "TIMEOUT":
            raise StageFailure(
                "timeout", f"STE 잡 {job} 이 시간 한도를 넘어 Slurm 이 끊었습니다{said}."
            )
        ran = float(record.get("run_s") or 0)
        at_limit = ran >= STE_TIME_LIMIT_SECONDS - TIME_LIMIT_MARGIN_SECONDS
        if state == "CANCELLED":
            if at_limit:
                raise _time_limit_failure(job, ran)
            raise StageFailure(
                "solver_failed",
                f"STE 에서 잡 {job} 이 취소됐습니다(CANCELLED"
                + (f" · 종료 코드 {exit_code}" if exit_code is not None else "")
                + f"{said}) — 이 서버가 멈춘 것이 아닙니다. STE 화면 · 관리자가 멈췄거나 "
                "Slurm 이 잡을 끊었을 수 있습니다.",
            )
        evidence = _oom_evidence(note, err)
        if evidence:
            raise StageFailure(
                "out_of_memory",
                f"CalculiX 가 STE 잡 {job} 에서 메모리로 끊긴 것으로 보입니다({evidence}) — "
                "STE 는 잡 메모리를 청할 수 없어 노드가 주는 만큼으로 돕니다.",
            )
        if "nonpositive jacobian" in log or ERROR_MARK.search(log):
            # ccx 가 오류를 적었다 — 판정 · 문장은 로컬과 같은 `_judged` 가.
            code = int(exit_code) if isinstance(exit_code, int) and exit_code else 1
            return subprocess.CompletedProcess(
                args=["ccx", "(STE)", job], returncode=code, stdout=log, stderr=""
            )
        if reason in ENVIRONMENT_REASONS or exit_code in ENVIRONMENT_EXIT_CODES:
            raise StageFailure(
                "ste_rejected",
                f"STE 가 잡 {job} 을 돌리지 못했습니다({reason or f'종료 코드 {exit_code}'}"
                f"{said}) — 덱 탓이 아니라 STE 쪽 실행 환경(입력 받기 · KooCalculiX 솔루션 · "
                "SIF)의 문제입니다. STE 담당에게 알리거나 「이 서버」 에서 푸세요.",
            )
        if at_limit and (exit_code is None or reason in STE_SIDE_REASONS):
            # 시간 한도에서 Slurm 이 보낸 TERM 뒤 KillWait 안에 잡 셸이 끝을 못 적으면 STE 는
            # FAILED · 종료 코드 없음으로, 잡 셸의 `$?` 가 143 이 아니면 FAILED ·
            # `interrupted` 로 적는다 — 8시간 가까이 돌았으면 노드 장애가 아니라 시간 초과다.
            raise _time_limit_failure(job, ran, said)
        if exit_code is None:
            raise StageFailure(
                "ste_unavailable",
                f"STE 가 잡 {job} 의 끝(종료 코드)을 적지 못했습니다(FAILED{said}) — 잡 "
                "스크립트가 끝을 남기기 전에 죽었습니다(노드 장애 등). "
                f"{SLURM_ERR} 를 보거나 다시 걸어 보세요.",
            )
        if reason in STE_SIDE_REASONS:
            raise StageFailure(
                "ste_unavailable",
                f"STE 가 잡 {job} 의 끝을 믿지 못한다고 적었습니다({reason}{said}) — 다시 "
                "걸어 보거나 「이 서버」 에서 푸세요.",
            )
        raise StageFailure(
            "solver_failed",
            f"STE 잡 {job} 이 FAILED(종료 코드 {exit_code}"
            + (f" · {reason}" if reason else "")
            + f"{said}) 로 끝났습니다 — ccx 는 오류를 적지 않았습니다. {LOG_NAME} · "
            f"{SLURM_ERR} 를 보거나 다시 걸어 보세요.",
        )

    def _ledger(self, entry: dict[str, Any]) -> None:
        append_ledger(self.workdir, entry)


def _time_limit_failure(job: str, ran: float, said: str = "") -> StageFailure:
    """STE 잡 시간 한도(8시간, 앱에 고정)에 닿아 끊긴 잡 — 로컬의 `timeout` 과 같은 코드."""
    return StageFailure(
        "timeout",
        f"STE 잡 {job} 이 STE 의 잡 시간 한도(8시간)에 닿아 Slurm 이 끊었습니다(실행 "
        f"{ran / 3600:.1f}시간{said}). STE 의 calculix 앱은 이 한도를 늘릴 수 없습니다 — "
        "모델을 줄이거나 「이 서버」 에서 푸세요.",
    )


def append_ledger(workdir: Path, entry: dict[str, Any]) -> None:
    with (workdir / LEDGER_NAME).open("a", encoding="utf-8") as out:
        out.write(json.dumps(entry, ensure_ascii=False) + "\n")


def _param_max(app: dict[str, Any], key: str) -> int | str | None:
    """앱 schema(`schema.params`)에서 그 인자의 `max` — 수 또는 `node_cpus` 같은 글자."""
    schema = app.get("schema")
    params = schema.get("params") if isinstance(schema, dict) else None
    for one in params if isinstance(params, list) else []:
        if isinstance(one, dict) and one.get("key") == key:
            value = one.get("max")
            if isinstance(value, int | str) and not isinstance(value, bool):
                return value
            return None
    return None


def _frd_complete(path: Path) -> bool:
    """`.frd` 가 끝까지 쓰였나 — ccx 는 끝에 ` 9999` 한 줄을 적는다."""
    try:
        with path.open("rb") as handle:
            handle.seek(max(0, path.stat().st_size - 256))
            tail = handle.read()
    except OSError:
        return False
    lines = tail.strip().splitlines()
    return bool(lines) and lines[-1].strip() == b"9999"


def _oom_evidence(note: str, err: str) -> str | None:
    """메모리로 끊긴 흔적 — STE 단계 메모의 「종료 코드 137」 · slurm.err 의 OOM 줄. 없으면
    `None`."""
    if _OOM_NOTE.search(note):
        return "ccx 종료 코드 137(SIGKILL)"
    line = next((one.strip() for one in err.splitlines() if _OOM_LOG.search(one)), None)
    return f"slurm.err: {line[:160]}" if line else None


def _inp_digest(summary: dict[str, Any]) -> str | None:
    """앱 요약의 `case_digest.inp_sha256` — STE 가 푼 덱의 지문(KooCalculiX `ccx_post.py`)."""
    digest = summary.get("case_digest")
    value = digest.get("inp_sha256") if isinstance(digest, dict) else None
    text = str(value or "").strip().lower()
    return text if _HEX64.fullmatch(text) else None


def _ccx_version(summary: dict[str, Any], slurm_out: str) -> str | None:
    """STE 의 ccx 판 글자 — 앱 요약의 `solver`(「CalculiX ccx 2.23」), 없으면 slurm.out 의
    `[ccx] … · This is Version 2.23` 줄. 정보일 뿐 막지 않는다(E-5)."""
    solver = summary.get("solver")
    if isinstance(solver, str) and solver.strip():
        return solver.strip()[:80]
    found = _CCX_LINE.search(slurm_out)
    return f"ccx {found.group(1)}" if found else None


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8", errors="replace") if path.is_file() else ""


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


def cancel_refused(config: SteConfig, job: str, response: httpx.Response) -> str | None:
    """취소(`DELETE /api/jobs/{id}`)의 답이 4xx 면 **경고 로그**(잡 · 주소 · 상태 코드)를
    남기고 장부의 `cancel_error` 에 실을 한 줄을 돌려준다. 받아들였으면 `None`.

    - 405 — 그 길에 DELETE 가 없다: **이 서버의 버그**(취소 경로가 STE 와 다르다).
    - 404 — STE 에 그 잡이 없거나 이 사람의 잡이 아니다.

    5xx(scancel 실패 — 503)는 `SteSession.call` 이 `ste_unavailable` 로 올린다 — 부른 쪽이 다시
    묻고 다시 청한다."""
    status = response.status_code
    if status < 400:
        return None
    path = ENDPOINTS["cancel"].format(job=job)
    if status == 405:
        why = (
            "이 서버의 취소 경로가 STE 와 맞지 않습니다(이 서버의 버그 — 관리자에게 알리세요)"
        )
    elif status == 404:
        why = "STE 에 그 잡이 없거나 이 사람의 잡이 아닙니다"
    else:
        why = "STE 가 취소를 받지 않았습니다"
    logger.warning(
        "STE 잡 %s 를 취소하지 못했습니다 — %s %s 가 %d 로 답했습니다(%s). 잡은 STE 에서 "
        "계속 돌 수 있습니다.",
        job,
        CANCEL_METHOD,
        config.base_url + path,
        status,
        why,
    )
    return (
        f"STE 가 취소({CANCEL_METHOD} {path})에 {status} 로 답했습니다({_detail(response)}) — "
        f"{why}. 잡이 STE 에서 돌고 있으면 STE 화면에서 멈추세요."
    )


def job_status(session: SteSession, job: str) -> dict[str, Any]:
    """잡 하나의 상태(`GET /api/jobs/{id}?log_lines=1`). 404 면 `ste_rejected`(STE 에 없거나
    이 사람의 잡이 아니다), 그 밖의 4xx 도 `ste_rejected`."""
    response = session.call(
        "GET",
        ENDPOINTS["job"].format(job=job),
        what="잡 상태",
        params={"log_lines": STATUS_LOG_LINES},
    )
    if response.status_code == 404:
        raise StageFailure(
            "ste_rejected",
            f"STE 에 잡 {job} 이 없거나 이 사람의 잡이 아닙니다(404: {_detail(response)}).",
        )
    if response.status_code >= 400:
        raise StageFailure(
            "ste_rejected",
            f"STE 가 잡 {job} 의 상태를 주지 않습니다(HTTP {response.status_code}): "
            f"{_detail(response)}",
        )
    return _json_dict(response)


def request_cancel(session: SteSession, job: str) -> str:
    """**도는 잡에만 취소를 청한다** — 먼저 묻고, PENDING · RUNNING 이면 `DELETE`. 끝난 잡에
    부르면 STE 가 그 끝을 CANCELLED 로 덮어써 STE 의 기록이 바뀐다. 청한 뒤(또는 청하지 않은)
    상태 낱말을 돌려준다. 못 했으면 `StageFailure` — 4xx 는 `cancel_refused` 의 문장으로."""
    state = _state(job_status(session, job))
    if state not in CANCELABLE:
        return state
    response = session.call(CANCEL_METHOD, ENDPOINTS["cancel"].format(job=job), what="잡 취소")
    refused = cancel_refused(session.config, job, response)
    if refused:
        raise StageFailure("ste_rejected", refused)
    return _state(_json_dict(response)) or "CANCELLING"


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
    같은 토큰)로 묻고, 도는 잡이면 취소를 청하고, `CANCELLED` 를 볼 때까지 `wait_seconds` 동안
    묻는다. 끝을 장부에 적고 그 줄들을 돌려준다.

    이미 끝나 있던 잡은 그 상태를 적고 **결과를 버린다**(`discarded` — 받아 오지 않는다, 이쪽
    작업은 취소다 — 취소도 청하지 않는다). 예외를 던지지 않는다 — 못 닫은 것은 `cancel_error`
    로 남고 상태는 `CANCEL_REQUESTED` 다."""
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
    """잡 하나를 닫는다 — 묻고(`GET`), PENDING · RUNNING 이면 `DELETE`, 끝(CANCELLED)을 볼
    때까지 짧게 다시 묻는다. CANCELLING 은 이미 청한 것이라 기다리기만 한다. scancel 이
    실패하면(5xx) 다시 묻고 아직 돌면 다시 청한다. 404 · 405 는 기다리지 않고 곧바로 크게
    남긴다."""
    entry: dict[str, Any] = {"ste_job_id": job, "canceled_by": CANCELED_HERE}
    state = ""
    asked = False
    retry: str | None = None
    deadline = time.monotonic() + wait_seconds
    path = ENDPOINTS["cancel"].format(job=job)
    try:
        while True:
            state = _state(job_status(session, job))
            if state in FINISHED:
                break
            if state in CANCELABLE and not asked:
                try:
                    response = session.call(CANCEL_METHOD, path, what="잡 취소")
                except StageFailure as failure:
                    if failure.code != "ste_unavailable":
                        raise
                    retry = failure.message  # scancel 이 실패했다 — 다시 묻고 다시 청한다
                else:
                    refused = cancel_refused(session.config, job, response)
                    if refused:
                        # 기다려도 멈추지 않는다 — 곧바로 크게 남긴다.
                        raise StageFailure("ste_rejected", refused)
                    asked, retry = True, None
                    continue  # 곧바로 다시 묻는다
            if time.monotonic() >= deadline:
                break
            sleep(min(session.config.poll_seconds, CANCEL_POLL_SECONDS))
    except StageFailure as failure:
        entry["cancel_error"] = failure.message
    if retry and state not in FINISHED and "cancel_error" not in entry:
        entry["cancel_error"] = retry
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


def _moment(value: Any) -> float | None:
    """STE 의 시각(ISO, 초까지 — `2026-12-19T01:02:03+00:00`) → epoch. 못 읽으면 `None`."""
    if isinstance(value, int | float) and not isinstance(value, bool):
        return float(value)
    if isinstance(value, str) and value:
        with contextlib.suppress(ValueError):
            return datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp()
    return None


def _durations(
    status: dict[str, Any], waited: float, began_after: float | None
) -> tuple[float, float]:
    """(대기 초, 실행 초). 전체 길이는 **STE 의 시각**(`created_at` → `updated_at` — 끝난 잡의
    `updated_at` 은 STE 폴러가 끝을 적은 때다)이 있으면 그것, 없으면 이쪽이 본 것(`waited`).
    대기는 이쪽이 RUNNING 을 처음 본 때까지다(STE 는 시작 시각을 남기지 않는다) — 실행은 그
    나머지. 두 기계의 시계를 서로 빼지 않는다. RUNNING 을 못 보고 끝난 짧은 잡은 모두 대기로
    센다."""
    asked, ended = _moment(status.get("created_at")), _moment(status.get("updated_at"))
    total = (
        ended - asked if asked is not None and ended is not None and ended >= asked else waited
    )
    if began_after is None:
        return total, 0.0
    queued = min(max(began_after, 0.0), total)
    return queued, total - queued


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
