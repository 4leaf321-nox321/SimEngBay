"""SP 의 MCP 서버 · 안내서 · 시험에서 **온톨로지 도구**를 SimEngBay 로 옮긴다(ADR 0015 D 단계).

    python3 mcp_server/port_from_sp.py ../StandardPlatform f530538

SP 저장소의 그 판에서 `mcp_server/server.py` · `guide/GUIDE.md` · `tests/test_server.py` 와 백엔드 시험
`tests/api/test_mcp_tools.py` · `test_mcp_admin_tools.py` 를 읽어(git, 읽기만) 다음을 **다시 쓴다**:
`mcp_server/ontology.py` · `mcp_server/tests/test_ontology_sp.py` · `guide/GUIDE.md` 의 표시 사이
(`<!-- port_from_sp.py 가 쓴다: 시작 -->` … `끝`) · `backend/tests/api/test_mcp_ontology_tools.py` ·
`test_mcp_ontology_admin_tools.py`. 모두 손으로 고치지 말고 이 스크립트를 고친다. 끝에서 그 다섯에 백엔드
venv 의 ruff(`check --fix` · `format`)를 스스로 돌린다 — 쓰지 않게 된 import 를 걷고 줄을 맞출 뿐이고, 그래야
CI 의 ruff 를 지나 다시 만들어도 같다. 손으로 줄 번호를 박지 않는다: 최상위 덩어리로 잘라 이름으로 고르므로
SP 가 바뀌어도 같은 방법으로 다시 옮긴다(CompCore `mcp_server/port_from_sp.py` 와 같은 방식).

SP 판을 바꿀 때는 백엔드도 같은 판이어야 한다 — 도구 인자가 백엔드의 경로 · 칸에 묶여 있다.
"""

# ruff: noqa: E501 — 안내서 문장을 그대로 품는 생성 스크립트다(줄을 나누면 옮긴 글이 갈린다).
from __future__ import annotations

import re
import shutil
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
SP_REPO, REV = sys.argv[1], sys.argv[2]


def sp(path: str) -> str:
    return subprocess.run(
        ["git", "-C", SP_REPO, "show", f"{REV}:{path}"],
        capture_output=True,
        text=True,
        check=True,
    ).stdout


SRC = sp("mcp_server/server.py")
GUIDE_SRC = sp("mcp_server/guide/GUIDE.md")
TESTS = sp("mcp_server/tests/test_server.py")
BACKEND_TESTS = sp("backend/tests/api/test_mcp_tools.py")
ADMIN_TESTS = sp("backend/tests/api/test_mcp_admin_tools.py")
OUT = HERE / "ontology.py"
OUT_TESTS = HERE / "tests" / "test_ontology_sp.py"
OUT_BACKEND = HERE.parent / "backend" / "tests" / "api" / "test_mcp_ontology_tools.py"
OUT_ADMIN = HERE.parent / "backend" / "tests" / "api" / "test_mcp_ontology_admin_tools.py"
GUIDE = HERE / "guide" / "GUIDE.md"
BEGIN = "<!-- port_from_sp.py 가 쓴다: 시작 — 아래는 SP 안내서에서 옮긴 온톨로지 주제다. 손으로 고치지 않는다. -->"
END = "<!-- port_from_sp.py 가 쓴다: 끝 -->"

# --- 최상위 덩어리 ----------------------------------------------------------------
START = re.compile(
    r"^(@|def |async def |class |# -{5,}|# --- |#: |if __name__|[A-Za-z_][A-Za-z0-9_]*\s*[:=])"
)


def chunks_of(source: str) -> list[list[str]]:
    out: list[list[str]] = []
    for line in source.split("\n"):
        if START.match(line):
            lead = [one for one in (out[-1] if out else []) if one.strip()]
            only_lead = bool(lead) and all(one.startswith(("@", "#: ")) for one in lead)
            if out and only_lead and not line.startswith(("# ---", "if __name__")):
                out[-1].append(line)
                continue
            out.append([line])
        else:
            if not out:
                out.append([])
            out[-1].append(line)
    return out


def name_of(chunk: list[str]) -> str:
    for one in chunk:
        m = re.match(r"^class (\w+)", one)
        if m:
            return m.group(1)
        m = re.match(r"^(?:async )?def (\w+)\(", one)
        if m:
            return m.group(1)
        m = re.match(r"^(\w+)\s*[:=]", one)
        if m:
            return m.group(1)
        if one.startswith("if __name__"):
            return "__main__"
    return ""


named = [(name_of(chunk), chunk) for chunk in chunks_of(SRC)]
index = {name: i for i, (name, _chunk) in enumerate(named) if name}

#: 들이지 않는 것 — 까닭은 ontology.py 머리에 적는다.
DROP = {
    # 서버 껍데기 — SimEngBay 의 `server.py` 를 쓴다(이름 · 안내문 · 기동 · 받을 Host).
    "API_BASE",
    "_JSON_RESPONSE",
    "BASE_INSTRUCTIONS",
    "mcp",
    "__main__",
    # 접속마다 안내문 첫머리에 싣는 자기소개(SP ADR 0019) — SimEngBay 껍데기는 고정 안내문이다.
    # 플랫폼을 가르는 단서는 `whoami` 의 `platform` 과 `platform_profile` 이 준다.
    "PROFILE_TTL",
    "_SYNC_TRANSPORT",
    "_profile_cache",
    "_CACHE_MAX",
    "_CONNECTING_TOKEN",
    "SAME_TOOLS_RULE",
    "_fetch_profile",
    "profile_now",
    "identity",
    "_install_identity",
    "_RememberToken",
    "http_app",
    # 이름이 겹치는 도구 — SimEngBay 의 것을 남긴다(안내서는 하나, `get_guide` 가 SP 주제도 낸다).
    "_GUIDE_PATH",
    "_GUIDE_TOPICS",
    "_guide_sections",
    "get_guide",
    "whoami",
}
#: 들이는 감싸기(SP 의 `tool()` 그대로 — 바깥에서 안으로): `_named`(도구 이름을 백엔드로, SP ADR
#: 0078 — 백엔드의 요청 시간 기록이 SP 판이라 받는다) · `_traced`(`MCP_TRACE_FILE` 이 있을 때만) ·
#: `_with_screen_urls`(답의 `link` 옆에 화면 주소 — `/api/health` 의 공개 주소로) · `_admin_only`
#: (위험 도구는 시스템 관리자만, SP ADR 0030 — 이 모듈의 `DESTRUCTIVE_TOOLS` 에만 건다) ·
#: `_paths_guarded`(인자로 경로를 바꾸지 못한다, SP ADR 0102 §5 — SimEngBay v0.40.1 과 같은 규칙).

first = index["_TRACE_PATH"]
body: list[str] = []
for name, chunk in named[first:]:
    if name in DROP:
        continue
    body.extend(chunk)
text = "\n".join(body)

# 도구 등록 — SP 는 모듈의 `mcp` 에 곧장 붙인다. 여기서는 모았다가 SimEngBay 의 서버에 붙인다.
old = """    def wrap(fn: Any) -> Any:
        return mcp.tool()(_named(_traced(_with_screen_urls(_admin_only(_paths_guarded(fn))))))

    return wrap"""
new = """    def wrap(fn: Any) -> Any:
        wrapped = _named(_traced(_with_screen_urls(_admin_only(_paths_guarded(fn)))))
        _TOOLS.append(wrapped)
        return wrapped

    return wrap"""
assert text.count(old) == 1, "tool()"
text = text.replace(old, new)

# 자기소개 고치기 — 접속마다 안내문에 싣는 장치를 안 들였으므로 그 미리 보기 · 캐시 비우기를 뺀다.
for old, new in (
    (
        """    `apply=false`(기본)는 미리 보기: 지금 → 바꿀 것, 그리고 **다른 에이전트가 볼 안내문
    첫머리**(자동 요약까지). 사람이 확인한 뒤 `apply=true`. 저장하면 「지금 담긴 것을 보고
    썼다」 가 남아 낡음(`stale`)이 비워진다 — 글을 안 바꾸고 저장만 해도 그 확인이 된다. 새
    접속부터 실린다(1분 안). 비우려면 `""` 를 보낸다.\"\"\"""",
        """    `apply=false`(기본)는 미리 보기: 지금 → 바꿀 것. 사람이 확인한 뒤 `apply=true`. 저장하면
    「지금 담긴 것을 보고 썼다」 가 남아 낡음(`stale`)이 비워진다 — 글을 안 바꾸고 저장만 해도
    그 확인이 된다. 비우려면 `""` 를 보낸다(`whoami` · `platform_profile` 이 이 소개를 싣는다).\"\"\"""",
    ),
    (
        """            "instructions_preview": identity({**current, **after, "stale": []}),
""",
        "",
    ),
    (
        """        _profile_cache.clear()  # 다음 접속이 새로 읽는다
        return {
            "applied": True,
            "profile": saved,
            "note": "새 접속부터 안내문에 실린다 — 이미 열린 접속은 그대로다.",
        }""",
        """        return {"applied": True, "profile": saved}""",
    ),
):
    assert text.count(old) == 1, old[:60]
    text = text.replace(old, new)
assert "identity(" not in text and "_profile_cache" not in text, "자기소개 자리가 남았다"

# 업로드 주소 — SP 다음 판(v0.4.112, SP ADR 0105 §1.1)의 고침을 당겨 온다. 들어온 `Host` ·
# `X-Forwarded-Host` 를 그대로 `'…'` 에 붙여, 따옴표 하나로 사람의 AI 가 돌리는 curl 줄이 다른
# 명령이 됐고 `X-Forwarded-Host` 만으로 파일을 남의 호스트로 보냈다. 호스트는 모양만 받고,
# `X-Forwarded-Host` 는 `MCP_TRUST_PROXY=1` 인 설치에서만 보며, curl 인자를 하나씩 셸 따옴표로 싼다.
# SP 를 그 판 이상으로 올려 다시 옮기면 이 고침은 SP 에 이미 있다 — 그때 이 덩어리를 걷는다.
for old, new in (
    (
        '''def _public_origin(ctx: Context) -> str | None:
    """사용자 PC 가 **이 MCP 에 들어온 주소**의 앞부분 — 업로드 주소를 거기에 붙인다.

    nginx 뒤면 `Host` 에 포트가 없다(`$host`) — 앱도 같은 호스트 · 같은 포트다. MCP
    포트로 바로 들어왔으면 앱은 그 -2 다(설치 규칙: MCP = 앱 +2). 그 둘로 안 되는 설치는
    `MCP_PUBLIC_URL` 을 적고, 그때는 백엔드가 완전한 주소를 준다(`upload_url`)."""
    req = getattr(getattr(ctx, "request_context", None), "request", None)
    headers = getattr(req, "headers", None) or {}
    host = (headers.get("x-forwarded-host") or headers.get("host") or "").split(",")[0].strip()
    if not host:
        return None
    proto = (headers.get("x-forwarded-proto") or "").split(",")[0].strip()
    if not proto:
        proto = getattr(getattr(req, "url", None), "scheme", None) or "http"
    parts = urlsplit(f"//{host}")
    if parts.hostname is None:
        return None
    name = f"[{parts.hostname}]" if ":" in parts.hostname else parts.hostname
    port = parts.port
    if port''',
        '''#: 들어온 주소로 받을 **호스트의 모양** — 이름(글자 · 숫자 · `.` · `-` · `_`)이나 대괄호
#: IPv6, 그 뒤 `:포트`. 이 값은 사람의 AI 가 셸에서 그대로 돌리는 `curl` 줄에 들어간다 —
#: 따옴표 · 공백 · `;` · `/` · `@` 가 든 `Host` 는 그 줄을 다른 명령으로 바꾸거나 파일 · 표를
#: 남의 주소로 보냈다(SP ADR 0105 §1.1). 모양이 다르면 주소를 만들지 않는다(`MCP_PUBLIC_URL`
#: 을 적으라고 말한다).
_HOST_SHAPE = re.compile(
    r"(?:[A-Za-z0-9_](?:[A-Za-z0-9_.-]{0,251}[A-Za-z0-9_])?"  # 이름
    r"|\\[[0-9A-Fa-f:.]{2,45}\\])"  # 대괄호 IPv6
    r"(?::[0-9]{1,5})?"  # 포트
)


def _trusts_proxy() -> bool:
    """앞의 프록시가 넘기는 `X-Forwarded-Host` 를 믿나 — **설치가 밝혔을 때만**
    (`MCP_TRUST_PROXY`).

    그 머리는 누구나 적을 수 있다 — 프록시 없이 받으면 부르는 쪽이 업로드 주소의 호스트를
    마음대로 정한다. 포털 nginx 는 `Host` 를 그대로 넘기므로(`$host`) 켤 일이 없고,
    `X-Forwarded-Host` 만 넘기는 프록시 뒤에서만 켠다. (`X-Forwarded-Proto` 는 호스트를
    못 바꾸므로 `http` · `https` 둘만 받는다 — nginx 의 TLS 뒤에서 https 를 알 길이 그것뿐
    이다.)"""
    return os.environ.get("MCP_TRUST_PROXY", "").strip().lower() in (
        "1",
        "true",
        "yes",
        "on",
    )


def _public_origin(ctx: Context) -> str | None:
    """사용자 PC 가 **이 MCP 에 들어온 주소**의 앞부분 — 업로드 주소를 거기에 붙인다.

    nginx 뒤면 `Host` 에 포트가 없다(`$host`) — 앱도 같은 호스트 · 같은 포트다. MCP
    포트로 바로 들어왔으면 앱은 그 -2 다(설치 규칙: MCP = 앱 +2). 그 둘로 안 되는 설치는
    `MCP_PUBLIC_URL` 을 적고, 그때는 백엔드가 완전한 주소를 준다(`upload_url` — 이것이 먼저다).

    `X-Forwarded-Host` 는 `MCP_TRUST_PROXY` 를 켠 설치에서만 본다(`_trusts_proxy`). 호스트가
    모양(`_HOST_SHAPE`)에 안 맞으면 None — 짐작으로 만든 주소가 남의 곳이거나 셸 명령이
    된다."""
    req = getattr(getattr(ctx, "request_context", None), "request", None)
    headers = getattr(req, "headers", None) or {}
    forwarded = headers.get("x-forwarded-host") if _trusts_proxy() else None
    host = (forwarded or headers.get("host") or "").split(",")[0].strip()
    if not host or not _HOST_SHAPE.fullmatch(host):
        return None
    proto = (headers.get("x-forwarded-proto") or "").split(",")[0].strip().lower()
    if proto not in ("http", "https"):
        proto = getattr(getattr(req, "url", None), "scheme", None) or "http"
    if proto not in ("http", "https"):
        proto = "http"
    parts = urlsplit(f"//{host}")
    try:
        port = parts.port
    except ValueError:  # 65535 를 넘는 포트 — 모양은 맞아도 주소가 아니다
        return None
    if parts.hostname is None:
        return None
    name = f"[{parts.hostname}]" if ":" in parts.hostname else parts.hostname
    if port''',
    ),
    (
        """                    "error": "이 MCP 에 들어온 주소를 알 수 없어 업로드 주소를 못 만듭니다 — "
                    "운영자에게 `.env` 의 MCP_PUBLIC_URL 을 적어 달라고 하세요.",""",
        """                    "error": "이 MCP 에 들어온 주소를 알 수 없거나 주소의 모양이 아니어서 "
                    "업로드 주소를 못 만듭니다 — 운영자에게 `.env` 의 MCP_PUBLIC_URL 을 적어 "
                    "달라고 하세요.",""",
    ),
    (
        """        command = (
            f"curl -sS -T {shlex.quote(path)} "
            f"-H 'X-Upload-Ticket: {issued['ticket']}' "
            f"'{url}?filename={quote(name, safe='')}'"
        )""",
        """        # **인자마다 셸 따옴표로 싼다** — 주소도. 주소를 손으로 `'…'` 에 넣던 때는 들어온
        # `Host` 의 따옴표 하나가 그 줄을 끝내고 뒤를 명령으로 돌렸다(SP ADR 0105 §1.1).
        command = " ".join(
            [
                "curl",
                "-sS",
                "-T",
                shlex.quote(path),
                "-H",
                shlex.quote(f"X-Upload-Ticket: {issued['ticket']}"),
                shlex.quote(f"{url}?filename={quote(name, safe='')}"),
            ]
        )""",
    ),
):
    assert text.count(old) == 1, old[:60]
    text = text.replace(old, new)

# 이름 — SimEngBay 의 해석 작업 도구(`jobs_list` · `job_cancel` …)와 겹친다. SP 의 데이터 작업은
# `task_*`(CompCore 와 같은 이름), 경로는 `/api/jobs` 그대로.
RENAMES = {
    "job_status": "task_status",
    "job_apply": "task_apply",
    "jobs_list": "tasks_list",
    "job_cancel": "task_cancel",
    "jobs_purge": "tasks_purge",
    # SP 의 서버 상태(판 · 디스크 · 확장 · 키트 · 느린 곳 · 끊긴 질문) — SimEngBay 의
    # `server_status`(솔버 · 워커 · 줄)와 이름만 겹친다.
    "server_status": "platform_status",
}
for old_name, new_name in RENAMES.items():
    assert text.count(f"async def {old_name}(") == 1, old_name
    text = re.sub(rf"\b{old_name}\b", new_name, text)
# SP 안내서의 overview 는 SimEngBay 안내서에서 `ontology` 주제다.
text = text.replace('get_guide(topic="overview")', 'get_guide(topic="ontology")')
text = text.replace("get_guide('overview')", "get_guide('ontology')")
# MCP 포트 — SimEngBay 는 앱 8070 · MCP 8072(SP 는 8040 · 8042).
assert text.count('os.environ.get("MCP_PORT", "8042")') <= 1
text = text.replace('os.environ.get("MCP_PORT", "8042")', 'os.environ.get("MCP_PORT", "8072")')

HEADER = '''"""SimEngBay MCP 의 **온톨로지 도구** — StandardPlatform v0.4.111(`f530538`)의
`mcp_server/server.py` 에서 옮겼다(ADR 0015 D 단계). 도구 이름 · 설명 · 규칙은 SP 와 같고, 다른 것은
아래뿐이다:

- **이름이 겹치는 것** — SimEngBay 의 해석 작업 도구(`jobs_list` · `job_cancel` …)와 겹쳐 SP 의
  데이터 작업 도구를 `task_*` 로 바꿨다(`task_status` · `task_apply` · `tasks_list` ·
  `task_cancel` · `tasks_purge`, CompCore 와 같은 이름 — 경로는 `/api/jobs` 그대로). `get_guide`
  · `whoami` · `server_status` 는 SimEngBay 의 것을 쓴다(안내서는 하나 — SP 의 주제는
  `guide/GUIDE.md` 의 표시 사이, SP 의 overview 는 주제 `ontology`).
- **들이지 않은 것** — 접속마다 안내문 첫머리에 싣는 자기소개(SP ADR 0019 — SimEngBay 껍데기는
  고정 안내문이다; 소개는 `whoami` 의 `platform` · `platform_profile` 로 읽는다), 서버
  껍데기(이름 · 안내문 · 기동). 받을 Host · Origin 규칙(`transport_security`)은 들여 `server.py`
  의 기동부가 쓴다(포털 nginx 의 `<id>-mcp` 길 — 사용자 결정 2026-11-29).
- **들인 감싸기**(SP 의 `tool()` 그대로): `_named`(도구 이름을 백엔드로, SP ADR 0078) ·
  `_traced` · `_with_screen_urls` · `_admin_only`(이 모듈의 `DESTRUCTIVE_TOOLS` 는 MCP 로는
  시스템 관리자만, SP ADR 0030) · `_paths_guarded`(인자로 경로를 바꾸지 못한다, SP ADR 0102
  §5 — `server.py` 의 해석 도구와 같은 규칙).
- **등록** — SP 는 모듈의 `mcp` 에 곧장 붙인다. 여기서는 모았다가 `register(mcp)` 가
  SimEngBay 의 서버에 붙인다(`server.py` 의 끝, `mcp.run()` 앞).
- **SP 다음 판에서 당겨 온 고침** — 업로드 주소(`_HOST_SHAPE` · `_trusts_proxy` ·
  `_public_origin`, curl 인자마다 셸 따옴표 — SP v0.4.112 · SP ADR 0105 §1.1).
  `X-Forwarded-Host` 는 `MCP_TRUST_PROXY=1` 인 설치에서만 본다.

이 파일은 `port_from_sp.py` 가 SP 의 파일에서 다시 만든다 — 손으로 고치지 말고 그 스크립트를
고친다. 줄 길이는 보지 않는다(`noqa: E501`) — SP 의 글을 그대로 옮기고 이름만 바꿔(`job_` →
`task_`) 몇 줄이 한 글자 넘는다.
"""

# ruff: noqa: E501

from __future__ import annotations

import asyncio
import base64
import contextlib
import contextvars
import functools
import inspect
import json
import os
import random
import re
import secrets
import shlex
import time
from collections.abc import Mapping
from pathlib import PureWindowsPath
from typing import Any
from urllib.parse import quote, urlsplit

import httpx
from mcp.server.fastmcp import Context, FastMCP

API_BASE = os.environ.get("PLATFORM_API_BASE", "http://127.0.0.1:8070").rstrip("/")

#: 시험이 갈아 끼우는 자리 — 진짜 앱(ASGI)이나 가짜 응답을 여기로 붙인다. 운영에서는 None.
#: `server._TRANSPORT` 와 따로다(시험은 둘 다 붙인다).
_TRANSPORT: httpx.AsyncBaseTransport | None = None

#: `@tool()` 이 모은 도구 — `register(mcp)` 가 서버에 붙인다.
_TOOLS: list[Any] = []

#: 서버 안내문에 덧붙는 몫(SP 의 `BASE_INSTRUCTIONS` 를 줄인 것) — `server.py` 가 붙인다.
INSTRUCTIONS = (
    "**온톨로지(기준정보)** — 타입 · 객체 · 관계 · 지표 · 장표를 읽고 쓴다(Standard Platform 과 "
    '같은 도구). **`get_guide(topic="ontology")` 와 `ontology_schema` 를 먼저 부른다.** '
    "지켜야 할 셋: (1) 이름은 `object_resolve` 로 해소하고 쓴다 — `candidates` 가 오면 고르지 "
    "말고 사람에게 묻는다. (2) 0건은 「없다」 가 아니다 — 응답의 `diagnosis` 를 읽는다. "
    "(3) 바꾸거나 지울 때는 미리 보기(apply=false) 먼저 — 계획을 사람에게 보이고 판단을 받은 "
    "뒤 적용한다(`task_apply`). 데이터 작업은 `task_*` 다(해석 작업 `job_*` 와 다르다). "
    "Standard Platform 의 MCP 와 함께 붙어 있으면 도구 이름이 같다 — `whoami` 의 `platform` "
    "으로 어느 플랫폼인지 가르고, 0건은 「이 플랫폼에는 없다」 로 말한다."
)


def register(mcp: FastMCP) -> None:
    """모은 도구를 서버에 붙인다 — **`mcp.run()` 보다 앞에서** 불러야 한다(그 뒤는 안 붙는다).
    감싸기(관리자 확인 · 경로 지키기 …)는 `tool()` 이 이미 둘렀다."""
    for fn in _TOOLS:
        mcp.tool()(fn)


'''

OUT.write_text(HEADER + text.rstrip() + "\n", encoding="utf-8")
print("tools:", len(re.findall(r"^@tool\(\)", text, re.M)))

# --- 안내서 ---------------------------------------------------------------------
guide = GUIDE_SRC
first_topic = re.search(r"^<!--@ \w+ -->$", guide, re.M)
assert first_topic, "SP 안내서에 주제 표시가 없다"
guide = guide[first_topic.start() :]


def drop_section(src: str, topic: str) -> str:
    start = src.index(f"<!--@ {topic} -->")
    nxt = src.find("<!--@ ", start + 5)
    return src[:start] + (src[nxt:] if nxt != -1 else "")


guide = drop_section(guide, "jajuverify")  # SP 확장(자주검증) — 들이지 않았다(ADR 0015)
guide = guide.replace("<!--@ overview -->", "<!--@ ontology -->", 1)
for old_name, new_name in RENAMES.items():
    guide = re.sub(rf"\b{old_name}\b", new_name, guide)
guide = guide.replace('get_guide(topic="overview")', 'get_guide(topic="ontology")')
GUIDE_FIXES = (
    # 접속마다 안내문 첫머리에 싣는 자기소개(SP ADR 0019)는 안 들였다 — `whoami` 의 `platform`.
    (
        "— 안내문\n  첫머리 · `whoami` 의 `platform` 이 이름과 담는 것을 말한다.",
        "— `whoami` 의\n  `platform` 이 이름과 담는 것을 말한다.",
    ),
    (
        "- **소개를 먼저 읽는다** — 접속 때 안내문 첫머리, `whoami` 의 `platform`, `get_guide()` 의\n  `platform`.",
        "- **소개를 먼저 읽는다** — `whoami` 의 `platform` · `platform_profile`.",
    ),
    (
        "바깥인 타입, 지표, 켠 확장과 그 하는 일. 접속 · 조회 때 센다)",
        "바깥인 타입, 지표, 켠 확장과 그 하는 일. 조회 때 센다)",
    ),
    ("`stale`(안내문의 ⚠ — 타입 · 데이터 소스", "`stale`(타입 · 데이터 소스"),
    (
        "설명이 전부 같다.** 클라이언트는 서버 이름(slug)으로 갈라 부르지만, 어느 서버에 물을지는 네가\n고른다.",
        "설명이 전부 같다.** SimEngBay 의 온톨로지 도구도 그 이름 그대로다(해석 도구는 SimEngBay 에만). 클라이언트는\n서버 이름(slug)으로 갈라 부르지만, 어느 서버에 물을지는 네가 고른다.",
    ),
    (
        "`jajuverify_objects_list` · `failuretrace_objects_list`",
        "`simengbay_objects_list` · `plmhub_objects_list`",
    ),
    (
        "`jajuverify_object_resolve`\n  로 찾은 id 를 `failuretrace_object_get` 에",
        "`simengbay_object_resolve`\n  로 찾은 id 를 `plmhub_object_get` 에",
    ),
    (
        "`platform_profile_update(summary=, notes=)` 미리 보기(다른 에이전트가 볼 안내문 첫머리까지)를\n   사람에게 보이고,",
        "`platform_profile_update(summary=, notes=)` 미리 보기를\n   사람에게 보이고,",
    ),
    (
        "사실에 없는 것을 지어 쓰지 않는다. 저장하면 새 접속부터 실린다(1분 안).",
        "사실에 없는 것을 지어 쓰지 않는다. 저장하면 `whoami` · `platform_profile` 이 바로 싣는다.",
    ),
    # 확장 — SP 의 확장(자주검증 · 디지털 트윈)은 안 들였다(ADR 0015).
    ("한다(디지털 트윈은 `caegroup:write`).", "한다(`<확장>:write`)."),
    (
        '- **자주검증 회의 표(`jajuverify`)는 온톨로지가 아니다**(ADR 0044 — 먼저 독립된 표). `objects_*` 로 안\n  보인다 — 읽고 쓰는 길 전부가 `get_guide(topic="jajuverify")` 에 있다.\n',
        "",
    ),
)
for old, new in GUIDE_FIXES:
    assert guide.count(old) == 1, old[:60]
    guide = guide.replace(old, new)
# 「하려는 일」 표의 자주검증 줄
guide = "\n".join(
    line for line in guide.split("\n") if not line.startswith("| **자주검증 회의 표**")
)
assert 'jajuverify")' not in guide and 'topic="jajuverify"' not in guide, (
    "자주검증 가리킴이 남았다"
)
guide = guide.replace(
    "<!--@ ontology -->\n",
    "<!--@ ontology -->\n> 이 주제부터 끝 표시까지는 Standard Platform 의 안내서에서 옮겼다 — 온톨로지 도구(타입 · 객체 · 관계 · 지표 · 장표)의 규칙이다. 해석은 `overview` 부터.\n\n",
    1,
)
current = GUIDE.read_text(encoding="utf-8")
block = f"{BEGIN}\n{guide.strip()}\n\n{END}"
if BEGIN in current:
    head = current[: current.index(BEGIN)]
    tail = current[current.index(END) + len(END) :]
    current = head + block + tail
else:
    current = current.rstrip() + "\n\n" + block + "\n"
GUIDE.write_text(current.rstrip() + "\n", encoding="utf-8")
print("guide topics:", re.findall(r"<!--@ (\w+) -->", guide))

# --- 시험 -----------------------------------------------------------------------
#: 들이지 않은 시험 — 들이지 않은 것(자기소개 · 서버 껍데기 · SP 의 안내서 도구 · 확장)을 보거나, 같은
#: 것을 SimEngBay 의 시험이 따로 본다(`tests/test_server.py`).
DROP_TESTS = {
    "test_도구가_그대로_선다",  # 목록은 `test_server.py` 가 SimEngBay 것과 합쳐 본다
    "test_가이드는_서버가_쥔다",  # SimEngBay 의 `get_guide` — test_server.py
    "test_자주검증_가이드가_읽고_나서_쓰는_길을_말한다",  # 확장(자주검증)은 안 들였다
    "test_기동_블록_뒤에_도구가_없다",  # SimEngBay 의 기동 — test_server.py
    "test_안내문_첫머리는_사람의_소개_지금_담긴_것_낡음을_함께_싣는다",
    "test_접속하는_사람의_토큰으로_지금_담긴_것을_세어_안내문에_싣는다",
    "test_whoami_와_안내서는_지금의_플랫폼을_싣는다",  # SimEngBay 의 whoami — test_server.py
    "test_토큰마다_짧게_붙들고_백엔드가_안_닿으면_붙들던_것으로",  # 접속마다의 자기소개 캐시
    "test_요청서_틀의_위험_도구_목록이_서버와_같다",  # 합집합(해석 + 온톨로지)은 test_server.py 가
}
DROP_TOOLS = {"get_guide", "whoami"}

tchunks = chunks_of(TESTS)
kept: list[str] = []
dropped: list[str] = []
for chunk in tchunks:
    name = name_of(chunk)
    if name in DROP_TESTS:
        dropped.append(name)
        continue
    kept.extend(chunk)
missing = DROP_TESTS - set(dropped)
assert not missing, f"뺄 시험이 SP 에 없다(이름이 바뀌었나): {missing}"
tests = "\n".join(kept)

# 도구 이름 목록 — 들이지 않은 것을 빼고 바꾼 이름으로.
start = tests.index("TOOLS = {")
end = tests.index("}", start)
names = re.findall(r'"([a-z_]+)"', tests[start:end])
names = [RENAMES.get(one, one) for one in names if one not in DROP_TOOLS]
listing = "TOOLS = {\n" + "".join(f'    "{one}",\n' for one in names) + "}"
tests = tests[:start] + listing + tests[end + 1 :]
for old_name, new_name in RENAMES.items():
    tests = re.sub(rf"\b{old_name}\b", new_name, tests)
old_import = "import httpx\nimport pytest\n\nimport server\n"
assert tests.count(old_import) == 1, "SP 시험의 import 꼴이 바뀌었다"
tests = tests.replace(
    old_import,
    "import httpx\nimport ontology as server  # SP 의 `server` 자리 — 옮긴 도구는 여기 있다\n"
    "import pytest\nimport server as seb_server  # SimEngBay 의 서버 — 거기 붙었고 안내서 · 기동은 그쪽 것\n"
    "from mcp.server.fastmcp import FastMCP\n",
    1,
)
tests = (
    '"""SP v0.4.111 의 `mcp_server/tests/test_server.py` 에서 `port_from_sp.py` 가 옮긴 시험 —\n'
    "온톨로지 도구(`ontology.py`)를 본다. 손으로 고치지 말고 그 스크립트를 고친다. 뺀 시험과 까닭은\n"
    "그 스크립트의 `DROP_TESTS` 에 있다. 줄 길이는 보지 않는다(SP 의 글 그대로, 이름만 바꿈).\n"
    '"""\n\n# ruff: noqa: E501\n\n' + tests[tests.index("from __future__") :]
)
for old, new in (
    # 자취를 켠 사본 — SP 는 모듈의 `mcp` 에 붙는다. 여기서는 새 서버에 붙여 본다.
    (
        "    listed = asyncio.run(traced.mcp.list_tools())\n",
        '    fresh = FastMCP("traced")\n    traced.register(fresh)\n    listed = asyncio.run(fresh.list_tools())\n',
    ),
    # 포트 — SimEngBay 는 앱 8070 · MCP 8072.
    (
        '"http://10.0.0.5:8040/sp/o/part?f.grade.empty=1"',
        '"http://10.0.0.5:8070/sp/o/part?f.grade.empty=1"',
    ),
    # 게이트웨이가 보는 길 — 도구는 SimEngBay 의 서버에 붙어 있다.
    (
        "    handler = server.mcp._mcp_server.request_handlers",
        "    handler = seb_server.mcp._mcp_server.request_handlers",
    ),
    # 자기소개 고치기 — 접속마다의 안내문 · 그 캐시를 안 들였다.
    ('    server._profile_cache["x"] = (0.0, LIVE)\n', ""),
    (
        """    preview = plan["instructions_preview"]
    assert "보고서 쌍둥이" in preview and "지금 담긴 것" in preview and "⚠" not in preview
""",
        "",
    ),
    ("    assert server._profile_cache == {}  # 다음 접속이 새로 읽는다\n", ""),
):
    assert tests.count(old) == 1, old[:60]
    tests = tests.replace(old, new)
# 포트 — MCP 포트로 바로 들어온 접속(두 시험).
assert tests.count('_host_ctx("10.0.0.5:8042")') == 2
tests = tests.replace('_host_ctx("10.0.0.5:8042")', '_host_ctx("10.0.0.5:8072")')
# 안내서는 SimEngBay 의 `get_guide` 가 낸다(SP 의 주제 이름 그대로, overview 는 `ontology`).
tests = tests.replace("server.get_guide(", "seb_server.get_guide(")
assert 'get_guide(_ctx(None), topic="overview")' not in tests
OUT_TESTS.write_text(tests.rstrip() + "\n", encoding="utf-8")
print(
    "tests kept:",
    len(re.findall(r"^(?:async )?def test_", tests, re.M)),
    "dropped:",
    len(dropped),
)


# --- 백엔드 시험(진짜 앱에 붙여 본다) ------------------------------------------------
#: SP 의 싣개 — SimEngBay 의 `tests/api/test_mcp_tools.py` 가 서버를 싣고, 옮긴 도구는 그 안의
#: `ontology` 모듈이다.
BACKEND_DROP = {
    "SERVER_PY",
    "_FakeFastMCP",
    "_load_server",
    # 들이지 않은 확장(자주검증 · 디지털 트윈, ADR 0015)을 본다.
    "test_확장_기능도_도구_둘로_닿는다",
    "test_자주검증_칸_사진도_curl_명령으로_붙인다",
}
kept = []
seen_server = False
for chunk in chunks_of(BACKEND_TESTS):
    name = name_of(chunk)
    if name in BACKEND_DROP:
        continue
    if name == "server" and chunk[0].startswith("server = _load_server()"):
        seen_server = True
        kept.append(
            "#: SimEngBay 의 MCP 서버(가짜 `mcp` 로 실은 것) 안의 온톨로지 도구 — SP 의 `server` 자리."
        )
        kept.append("server = _seb_server.ontology")
        kept.extend(chunk[1:])
        continue
    kept.extend(chunk)
assert seen_server, "SP 백엔드 시험의 `server = _load_server()` 가 없다"
backend = "\n".join(kept)
old_import = "from tests.api.conftest import Signed\n"
assert backend.count(old_import) == 1
backend = backend.replace(
    old_import,
    old_import + "from tests.api.test_mcp_tools import server as _seb_server\n",
    1,
)
for old, new in (
    # 오류 코드의 머리는 빌드에 박힌 SimEngBay 의 것(`app/branding.py` 의 ERROR_PREFIX).
    ("[APP-AUTH-0100]", "[SEB-AUTH-0100]"),
    # 안내서는 SimEngBay 의 `get_guide` — SP 의 overview 는 주제 `ontology`.
    (
        """    got = bot.call(server.get_guide)
    assert got["topic"] == "overview" and""",
        """    got = bot.call(_seb_server.get_guide, topic="ontology")
    assert got["topic"] == "ontology" and""",
    ),
    # 포트 — SimEngBay 는 앱 8070 · MCP 8072.
    (
        'origin({"host": "10.0.0.5:8042"}) == "http://10.0.0.5:8040"',
        'origin({"host": "10.0.0.5:8072"}) == "http://10.0.0.5:8070"',
    ),
):
    assert backend.count(old) == 1, old[:60]
    backend = backend.replace(old, new)
# `whoami` 는 SimEngBay 의 것(SP 와 같이 `platform` 을 싣는다).
backend = backend.replace("server.whoami", "_seb_server.whoami")
# 앱으로 돌리는 자리 — SimEngBay 서버의 도구(`whoami` · `get_guide`)도 같은 앱으로.
assert backend.count("server._TRANSPORT = httpx.ASGITransport(app=fastapi_app)") >= 1
backend = backend.replace(
    "server._TRANSPORT = httpx.ASGITransport(app=fastapi_app)",
    "server._TRANSPORT = _seb_server._TRANSPORT = httpx.ASGITransport(app=fastapi_app)",
)
backend = backend.replace(
    "server._TRANSPORT = None", "server._TRANSPORT = _seb_server._TRANSPORT = None"
)
admin = ADMIN_TESTS
old_import = "from tests.api.test_mcp_tools import "
assert admin.count(old_import) == 1
admin = admin.replace(old_import, "from tests.api.test_mcp_ontology_tools import ", 1)
NOTE = (
    "이 파일은 `mcp_server/port_from_sp.py` 가 SP v0.4.111 의 `backend/tests/api/{name}` 에서 옮긴다 —\n"
    "손으로 고치지 말고 그 스크립트를 고친다(도구 이름 `task_*` · `platform_status`, 서버는 SimEngBay 의\n"
    "것 안의 `ontology`).\n\n"
)
for out, src, name in (
    (OUT_BACKEND, backend, "test_mcp_tools.py"),
    (OUT_ADMIN, admin, "test_mcp_admin_tools.py"),
):
    for old_name, new_name in RENAMES.items():
        src = re.sub(rf"\b{old_name}\b", new_name, src)
    assert src.startswith('"""'), name
    src = '"""' + NOTE.format(name=name) + src[3:]
    out.write_text("# ruff: noqa: E501\n" + src.rstrip() + "\n", encoding="utf-8")
print("backend tests:", OUT_BACKEND.name, OUT_ADMIN.name)

# --- 마무리 — 생성물에 ruff(쓰지 않게 된 import 걷기 · 차례 · 줄 맞추기) --------------------
# CI 의 ruff 를 그대로 지나야 「다시 만들어도 같다」 가 선다. 백엔드 venv 의 ruff 를 쓴다(판이 고정돼 있다).
BACKEND = HERE.parent / "backend"
ruff = BACKEND / ".venv" / "bin" / "ruff"
ruff_bin = str(ruff) if ruff.exists() else shutil.which("ruff")
made = [OUT, OUT_TESTS, OUT_BACKEND, OUT_ADMIN]
if ruff_bin is None:
    sys.exit(
        "ruff 를 찾지 못했다 — backend 에서 이것을 돌린다: .venv/bin/ruff check --fix "
        + " ".join(str(one) for one in made)
        + " --config pyproject.toml && .venv/bin/ruff format <같은 파일> --config pyproject.toml"
    )
for args in (["check", "--fix", "--quiet"], ["format", "--quiet"]):
    subprocess.run(
        [ruff_bin, *args, *(str(one) for one in made), "--config", "pyproject.toml"],
        cwd=BACKEND,
        check=True,
    )
print("ruff: check --fix · format —", len(made), "files")
