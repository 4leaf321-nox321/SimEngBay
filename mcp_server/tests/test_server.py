"""어댑터가 서는가 — **`mcp` 가 API 를 바꾸면 여기서 걸린다.**

이 시험만 따로 도는 이유: `mcp` 를 백엔드 개발 환경에 깔면 `starlette.testclient` 가 쓰는 HTTP
스택이 바뀌어 그쪽 시험이 흔들린다(Standard Platform 이 실측으로 겪었다). 그래서 **환경을
가른다.**

    cd mcp_server && python3 -m venv venv && ./venv/bin/pip install -r requirements.txt pytest
    cd .. && mcp_server/venv/bin/python -m pytest mcp_server/tests

진짜 앱에 붙여 보는 시험은 백엔드 쪽에 있다(`backend/tests/api/test_mcp_tools.py`). 여기서는
**헤더가 그대로 건너가는가, 오류가 서버의 말을 잃지 않는가, 401 이 게이트웨이의 다시 받기
신호 모양인가, 도구가 어느 경로로 무엇을 보내는가, 안내서가 읽히는가**를 본다 — 백엔드 없이
확인할 수 있는 전부다.
"""

from __future__ import annotations

import asyncio
import json
import re
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx
import ontology
import pytest
import server

TOOLS = {
    "get_guide",
    "whoami",
    "recipe_schema",
    "capabilities",
    "folder_find",
    "folder_browse",
    "folder_preview",
    "jobs_create",
    "jobs_list",
    "jobs_folders",
    "jobs_move",
    "job_get",
    "job_result",
    "job_retry",
    "job_cancel",
    "job_publish",
    "studies_list",
    "study_get",
    "study_publish",
    "study_analyze",
    "study_frequency",
    "study_cancel",
    "study_rerun",
    "server_status",
    "files_tidy",
    "convergence_start",
    "convergence_get",
    "measurements_get",
    "measurement_add",
    "panel_data",
    # 자동 파이프라인(ADR 0018) — HWAX 포털의 엔진이 계약(contract v1.3)의 이름 그대로 부른다.
    "auto_profiles",
    "auto_check",
    "auto_submit",
    "auto_status",
    "auto_result",
}
#: 자동 파이프라인의 다섯 — 이름 · 표지 · 답의 꼴이 계약(HWAXPortal `docs/auto-pipeline`)이다.
AUTO_TOOLS = {"auto_profiles", "auto_check", "auto_submit", "auto_status", "auto_result"}

#: SP 에서 옮긴 온톨로지 도구(`ontology.py` — `port_from_sp.py` 가 만든다). 해석 도구와 겹치는
#: 이름이 없어야 한다(겹치면 늦게 붙은 쪽이 앞의 것을 덮는다).
ONTOLOGY_TOOLS = {fn.__name__ for fn in ontology._TOOLS}
ALL_TOOLS = TOOLS | ONTOLOGY_TOOLS
#: 정제 키트(사용자 PC 의 로컬 MCP, `pipeline/sp_mcp.py`)의 도구 — 안내서의 모델링 절이 그 길을
#: 말한다. 이 서버의 도구는 아니다.
KIT_TOOLS = set(
    re.findall(
        r"^@mcp\.tool\([^)]*\)\n(?:async )?def (\w+)\(",
        (Path(__file__).resolve().parents[2] / "pipeline" / "sp_mcp.py").read_text(
            encoding="utf-8"
        ),
        re.M,
    )
)

#: 결과 화면(MCP Apps 패널)을 여는 도구 → 화면.
PANELS = {
    "study_get": "study",
    "study_analyze": "explore",
    "study_frequency": "frequency",
    "job_result": "result",
    "convergence_get": "convergence",
    "measurements_get": "measurements",
}

REQUEST_TEMPLATE = (
    Path(__file__).resolve().parents[2] / "docs" / "[참고] HWAX포탈_연동_요청서.md"
)


def _ctx(authorization: str | None) -> Any:
    """들어온 MCP HTTP 요청 흉내 — `_forward_headers` 가 보는 것은 헤더뿐이다."""
    headers = {"authorization": authorization} if authorization else {}
    request = SimpleNamespace(headers=headers)
    return SimpleNamespace(request_context=SimpleNamespace(request=request))


def _serve(handler: Any) -> list[httpx.Request]:
    """가짜 백엔드. 받은 요청을 모아 두고 handler 의 응답을 돌려준다."""
    seen: list[httpx.Request] = []

    def respond(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return handler(request)

    server._TRANSPORT = httpx.MockTransport(respond)
    return seen


def _route(table: dict[tuple[str, str], Any]) -> list[httpx.Request]:
    """경로마다 다른 응답 — (메서드, 경로) → JSON. 없는 것은 404 봉투."""

    def respond(request: httpx.Request) -> httpx.Response:
        found = table.get((request.method, request.url.path))
        if found is None:
            return httpx.Response(404, json={"error": {"code": "X", "message": "없음"}})
        return httpx.Response(200, json=found)

    return _serve(respond)


def _run(tool: Any, *args: Any, **kwargs: Any) -> Any:
    return asyncio.run(tool(_ctx("Bearer t"), *args, **kwargs))


def test_도구가_그대로_선다() -> None:
    """도구 이름은 안내문 · 안내서 · 요청서가 함께 부르는 이름이다 — 하나 빠지면 안내가 없는
    도구를 가리킨다."""
    listed = asyncio.run(server.mcp.list_tools())
    assert {one.name for one in listed} == ALL_TOOLS
    assert not TOOLS & ONTOLOGY_TOOLS, TOOLS & ONTOLOGY_TOOLS
    assert len(ONTOLOGY_TOOLS) == len(ontology._TOOLS)  # 온톨로지 쪽 안에서도 겹치지 않는다


def test_안내문과_안내서가_가리키는_도구는_다_있다() -> None:
    """안내가 이름을 바꾼 도구를 가리키면 모델은 없는 도구를 부르려다 헤맨다."""
    # 「하려는 일 → 부를 것」 표의 줄(두 칸 들여 쓴 줄) — 도구가 아닌 밑줄 이름은 인자뿐이다.
    # 표 밖의 글은 CompCore 의 도구(`doe_export`)와 칸(`study_id`)도 말한다.
    rows = "\n".join(
        line for line in server.INSTRUCTIONS.splitlines() if line.startswith("  ")
    )
    in_table = set(re.findall(r"\b[a-z]+_[a-z_]+\b", rows))
    assert in_table - {"wait_seconds", "study_id"} <= TOOLS, in_table - TOOLS
    _version, sections = server._guide_sections()
    called = set(re.findall(r"\b([a-z]+_[a-z_]+)\(", "\n".join(sections.values())))
    assert KIT_TOOLS and not KIT_TOOLS & ALL_TOOLS
    assert called and called <= ALL_TOOLS | KIT_TOOLS, called - ALL_TOOLS - KIT_TOOLS


def test_토큰을_그대로_건넨다() -> None:
    """**만능 토큰이 없다.** 들어온 Authorization 을 그대로 백엔드에 넘기므로 같은 서버를
    여러 사람이 각자 권한으로 쓴다."""
    seen = _route(
        {
            ("GET", "/api/auth/me"): {"email": "a@x"},
            ("GET", ontology.PROFILE_LIVE_PATH): {"name": "SimEngBay"},
        }
    )
    got = asyncio.run(server.whoami(_ctx("Bearer abc")))
    # `platform` 은 지금 어느 플랫폼에 묻고 있나 — SP 의 MCP 와 함께 붙으면 이것으로 가른다.
    assert got == {"email": "a@x", "platform": {"name": "SimEngBay"}}
    assert all(one.headers["authorization"] == "Bearer abc" for one in seen)
    assert seen[0].url.path == "/api/auth/me"


def test_서버의_말을_그대로_전한다() -> None:
    """오류 문구에 무엇을 고쳐야 하는지가 적혀 있다 — 여기서 고쳐 쓰면 그것을 잃는다."""
    _serve(
        lambda _r: httpx.Response(
            400,
            json={
                "error": {
                    "code": "SEB-SIMULATIONS-0031",
                    "message": (
                        "CalculiX 로는 못 거는 조건이 있습니다: 구속 「바닥」(elastic_support)"
                    ),
                    "details": {"solver": "calculix"},
                }
            },
        )
    )
    got = _run(server.jobs_create, {"recipe": "modal"}, path="/data/doe/a")
    assert got == {
        "error": "[SEB-SIMULATIONS-0031] CalculiX 로는 못 거는 조건이 있습니다: "
        "구속 「바닥」(elastic_support)",
        "details": {"solver": "calculix"},
    }


def test_빈_성공은_확인_신호가_된다() -> None:
    _serve(lambda _r: httpx.Response(204))
    assert _run(server.study_publish, "s1")["ok"] is True


# --- HWAX 게이트웨이(Standard Platform ADR 0028 결정 12 · 13) -------------------------

GATEWAY_TOKEN_REJECTED = re.compile(
    r"^Error executing tool \S+: (?:GET|POST|PUT|PATCH|DELETE) \S+ → HTTP 401\b"
)


def _through_fastmcp(name: str, arguments: dict[str, Any], authorization: str) -> Any:
    """게이트웨이가 보는 그대로 — FastMCP 의 도구 호출 처리기(`tools/call`)를 거친 결과.
    도구에서 난 예외를 FastMCP 가 어떻게 감싸는지까지 이 길에서 돈다."""
    from mcp import types
    from mcp.server.lowlevel.server import request_ctx
    from mcp.shared.context import RequestContext

    handler = server.mcp._mcp_server.request_handlers[types.CallToolRequest]
    request = SimpleNamespace(headers={"authorization": authorization})
    held = request_ctx.set(
        RequestContext(
            request_id=1, meta=None, session=None, lifespan_context=None, request=request
        )
    )
    try:
        got = asyncio.run(
            handler(
                types.CallToolRequest(
                    method="tools/call",
                    params=types.CallToolRequestParams(name=name, arguments=arguments),
                )
            )
        )
    finally:
        request_ctx.reset(held)
    return got.root


def _text(result: Any) -> str:
    """게이트웨이가 읽는 글 — 내용 조각을 이어 붙여 앞뒤 공백을 뗀 것."""
    return "".join(getattr(one, "text", "") or "" for one in result.content).strip()


def test_백엔드가_토큰을_거절하면_게이트웨이가_다시_받는_모양으로_실패한다() -> None:
    """401 은 결과(`{"error": …}`)가 아니라 **오류**로 — 문구가 게이트웨이의 정규식에 맞아야
    게이트웨이가 위임 토큰을 새로 받아 한 번 다시 부른다."""
    seen = _serve(
        lambda _r: httpx.Response(
            401,
            json={"error": {"code": "SEB-AUTH-0101", "message": "토큰이 유효하지 않습니다."}},
        )
    )
    got = _through_fastmcp("jobs_list", {"status": "done"}, "Bearer old")
    assert got.isError is True
    text = _text(got)
    assert GATEWAY_TOKEN_REJECTED.match(text), text
    # 경로는 물음표 앞까지 — 서버의 말은 그대로다.
    assert text == (
        "Error executing tool jobs_list: GET /api/simulations/items → HTTP 401: "
        "[SEB-AUTH-0101] 토큰이 유효하지 않습니다."
    )
    assert seen[0].headers["authorization"] == "Bearer old"

    # 쓰는 도구도 같다(POST) · 본문이 JSON 이 아니어도 같다.
    _serve(lambda _r: httpx.Response(401, text="Unauthorized"))
    got = _through_fastmcp("job_retry", {"job_id": "j1"}, "Bearer t")
    assert got.isError is True and GATEWAY_TOKEN_REJECTED.match(_text(got)), _text(got)
    assert _text(got).startswith(
        "Error executing tool job_retry: POST /api/simulations/j1/retry"
    )


def test_401_이_아닌_오류는_결과로_전한다() -> None:
    """권한 없음(403) · 검증(422) 은 토큰 문제가 아니다 — 게이트웨이가 다시 받으면 같은 일이
    두 번 돈다. 결과로 그대로 전해 Claude 가 서버의 말을 읽는다."""
    for status in (403, 404, 409, 422, 500):
        _serve(
            lambda _r, status=status: httpx.Response(
                status, json={"error": {"code": "SEB-X-0001", "message": "안 됩니다"}}
            )
        )
        got = _through_fastmcp("job_get", {"job_id": "j1"}, "Bearer t")
        assert got.isError is False, status
        assert not GATEWAY_TOKEN_REJECTED.match(_text(got))
        assert "[SEB-X-0001] 안 됩니다" in _text(got)


#: 이름만 보고도 지움 · 되돌리기 · 멈춤인 도구 — 새로 생기면 위험 목록에 들어 있어야 한다.
_DESTRUCTIVE_WORDS = ("delete", "remove", "cancel", "undo", "merge", "restore", "tidy")


def test_위험_도구는_실제_도구이고_이름이_그런_것은_빠짐없다() -> None:
    """HWAX 게이트웨이에 범용 실행기 차단을 요청하는 목록 — 없는 이름을 적으면 요청이 헛돌고,
    새 지우기 도구를 빠뜨리면 그 도구는 게이트웨이의 이름 규칙(`delete_` 로 **시작**)에도 안
    걸린다."""
    assert server.DESTRUCTIVE_TOOLS <= ALL_TOOLS
    named = {one for one in ALL_TOOLS if any(word in one for word in _DESTRUCTIVE_WORDS)}
    assert named <= server.DESTRUCTIVE_TOOLS, named - server.DESTRUCTIVE_TOOLS
    # 게이트웨이에 막아 달라는 것은 둘 다, MCP 로 시스템 관리자만 쓰게 좁히는 것은 온톨로지
    # 쪽만(`ontology._admin_only`) — 해석 도구는 건 사람이 멈추고 치운다.
    assert (
        server.DESTRUCTIVE_TOOLS
        == server.SIMULATION_DESTRUCTIVE_TOOLS | ontology.DESTRUCTIVE_TOOLS
    )
    assert not server.SIMULATION_DESTRUCTIVE_TOOLS & ontology.DESTRUCTIVE_TOOLS


def test_요청서_틀의_위험_도구_목록이_서버와_같다() -> None:
    """요청서 틀(`deploy.sh hwax-request` 가 채운다)이 포털 담당에게 넘기는 목록은 코드의
    목록과 **같아야** 한다 — 두 벌이 갈리면 늘 느슨한 쪽이 게이트웨이에 들어간다."""
    text = REQUEST_TEMPLATE.read_text(encoding="utf-8")
    start = text.index("<!-- 위험 도구: 시작 -->")
    end = text.index("<!-- 위험 도구: 끝 -->")
    listed = set(re.findall(r'"([a-z_]+)"', text[start:end]))
    assert listed == set(server.DESTRUCTIVE_TOOLS)


# --- 안내서 -------------------------------------------------------------------------


def test_안내서는_서버가_쥐고_주제마다_나뉜다() -> None:
    overview = asyncio.run(server.get_guide(_ctx(None)))
    assert overview["topic"] == "overview"
    assert "folder_preview" in overview["content"] and "jobs_create" in overview["content"]
    assert set(overview["more_topics"]) == {
        "run",
        "conditions",
        "results",
        "compare",
        "publish",
        # 온톨로지 — SP 안내서에서 옮긴 주제(SP 의 overview 는 `ontology`).
        "ontology",
        "modeling",
        "schema",
        "find",
        "objects",
        "bulk",
        "relations",
        "sparql",
        "metrics",
        "reports",
        "platforms",
        "extensions",
        "slides",
        "admin",
    }
    # 해석의 차례가 앞이다 — 온톨로지 주제는 그 뒤에.
    assert overview["more_topics"][:5] == [
        "run",
        "conditions",
        "results",
        "compare",
        "publish",
    ]
    ontology_guide = asyncio.run(server.get_guide(_ctx(None), topic="ontology"))
    assert "ontology_schema" in ontology_guide["content"] and "jajuverify" not in str(
        ontology_guide
    )

    # 거절을 읽는 법 · 단위 · 첨두응력 · 게시는 사람이 — **안내서에 있어야** AI 가 묻기 전에
    # 안다.
    conditions = asyncio.run(server.get_guide(_ctx(None), topic="conditions"))
    assert "refused" in conditions["content"] and "skipped" in conditions["content"]
    results = asyncio.run(server.get_guide(_ctx(None), topic="RESULTS"))
    assert "mm · MPa · N · Hz" in results["content"] and "첨두" in results["content"]
    # 다물체(ADR 0017 M-3) — 구동이 걸린 축의 모멘트는 반력에서 0 이고 구동 토크에
    # 있다, 정해지지 않는 성분은 설계 값이 아니다. 안내서에 없으면 AI 가 반력의 0 을
    # 「토크가 없다」 로 읽는다.
    assert "driven_by" in results["content"] and "driver_effort" in results["content"]
    assert "undetermined" in results["content"]
    assert "multibody" in conditions["content"]
    publish = asyncio.run(server.get_guide(_ctx(None), topic="publish"))
    assert "사용자가" in publish["content"]

    missing = asyncio.run(server.get_guide(_ctx(None), topic="없는주제"))
    assert "error" in missing and "run" in missing["topics"]


# --- 도구가 무엇을 보내나 ---------------------------------------------------------------


def test_걸기는_폴더_가져오기로_스펙을_dict_그대로_보낸다() -> None:
    """스펙을 MCP 가 고쳐 쓰지 않는다 — 검증은 서버가 하고, 칸이 늘어도 이 파일은 그대로다.
    부서를 안 주면 **화면의 새 작업 창과 같은 기본**(대표 부서 → 첫 소속) — 비워 보내면 서버는
    전역 작업으로 읽고 시스템 관리자가 아니면 거절한다."""
    seen = _route(
        {
            ("GET", "/api/auth/me"): {
                "home_workspace_slug": None,
                "memberships": [{"slug": "cae"}],
            },
            ("POST", "/api/simulations/doe/import"): {"study_id": "s", "created": ["j1"]},
        }
    )
    spec = {"recipe": "static", "solver": "ansys", "mesh": {"element_size_mm": 3}}
    got = _run(server.jobs_create, spec, path="/data/doe/브래킷", numbers=[2, 5])
    assert got["created"] == ["j1"]
    assert (seen[1].method, seen[1].url.path) == ("POST", "/api/simulations/doe/import")
    body = json.loads(seen[1].content)
    assert body["spec"] == spec and body["numbers"] == [2, 5]
    assert (body["path"], body["workspace_slug"]) == ("/data/doe/브래킷", "cae")

    # 부서를 주면 묻지 않는다.
    seen.clear()
    _run(server.jobs_create, spec, path="/d", workspace_slug="qa")
    assert [one.url.path for one in seen] == ["/api/simulations/doe/import"]
    assert json.loads(seen[0].content)["workspace_slug"] == "qa"


def test_풀_곳은_스펙에_싣고_다시_걸기는_바꿀_때만_몸통을_보낸다() -> None:
    """STE 는 사용자가 말할 때만 — `solve_on` 을 주면 스펙에 싣고, 다시 걸기는 바꿀 곳만
    보낸다."""
    seen = _route(
        {
            ("POST", "/api/simulations/doe/import"): {"study_id": "s", "created": ["j1"]},
            ("POST", "/api/simulations/j1/retry"): {"id": "j1", "status": "queued"},
        }
    )
    spec = {"recipe": "modal"}
    _run(server.jobs_create, spec, path="/d", workspace_slug="qa", solve_on="ste")
    assert json.loads(seen[0].content)["spec"] == {"recipe": "modal", "solve_on": "ste"}
    assert spec == {"recipe": "modal"}, "받은 스펙은 그대로 둔다"

    seen.clear()
    _run(server.job_retry, "j1")
    assert seen[0].content == b"", "그대로 다시 걸면 몸통이 없다"
    _run(server.job_retry, "j1", solve_on="local")
    assert json.loads(seen[1].content) == {"solve_on": "local"}


def test_찾기는_스터디_id_나_이름을_보내고_못_찾으면_무엇을_할지_말한다() -> None:
    """사용자는 공유 폴더 경로를 모른다 — CompCore 의 스터디 id 나 이름으로 찾는다. 못 찾으면
    「CompCore 에서 내보내기」 를 말한다(0건을 「없다」 로만 전하지 않게)."""
    seen = _serve(
        lambda r: httpx.Response(
            200,
            json={
                "query": r.url.params["q"],
                "found": [{"name": "브래킷-3f9a2177", "path": "/data/doe/브래킷-3f9a2177"}]
                if r.url.params["q"] == "3f9a2177"
                else [],
            },
        )
    )
    got = _run(server.folder_find, "3f9a2177")
    assert got["found"][0]["path"] == "/data/doe/브래킷-3f9a2177" and "hint" not in got
    assert (seen[0].url.path, seen[0].url.params["q"]) == (
        "/api/simulations/doe/find",
        "3f9a2177",
    )
    missing = _run(server.folder_find, "없는 스터디")
    assert missing["found"] == [] and "doe_export" in missing["hint"]


FOUND = "/data/doe/솔버_덱_함께-51d7a12a"
COMPCORE_PATH = "F:\\data\\0_Program\\73_CompCore\\솔버_덱_함께-51d7a12a"


def _compcore_backend(
    *, import_error: dict[str, Any] | None = None, found: list[dict[str, Any]] | None = None
) -> list[httpx.Request]:
    """찾기 · 가져오기 · 미리 보기가 있는 가짜 백엔드 — 이 서버가 보는 경로만 받는다."""
    hits = (
        [{"path": FOUND, "matched_by": "id", "study_id": "51d7a12a-6804"}]
        if found is None
        else found
    )

    def respond(request: httpx.Request) -> httpx.Response:
        where = request.url.path
        if where == "/api/auth/me":
            return httpx.Response(200, json={"home_workspace_slug": "cae"})
        if where == "/api/simulations/doe/find":
            return httpx.Response(200, json={"found": hits, "roots": ["/data/doe"]})
        sent = (
            json.loads(request.content)["path"]
            if request.method == "POST"
            else request.url.params["path"]
        )
        if import_error is not None:
            return httpx.Response(422, json={"error": import_error})
        if sent != FOUND:
            refused = {
                "code": "SEB-SIMULATIONS-0020",
                "message": f"공용 폴더 밖입니다: {sent}",
            }
            return httpx.Response(400, json={"error": refused})
        if where == "/api/simulations/doe/import":
            return httpx.Response(201, json={"study_id": "51d7a12a-6804", "created": ["j1"]})
        return httpx.Response(200, json={"points": [], "path": sent})

    return _serve(respond)


def test_걸기는_CompCore_스터디_id_를_그대로_받는다() -> None:
    """CompCore 의 doe_run · doe_export 가 준 study_id 를 넘기면 서버가 폴더를 찾아 건다 — AI
    가 folder_find 를 끼워 부르는 것을 잊어도 된다(2026-10-23, 거기서 멈췄다)."""
    seen = _compcore_backend()
    got = _run(server.jobs_create, {"recipe": "modal"}, study_id="51d7a12a")
    assert got["created"] == ["j1"] and got["folder"] == FOUND
    asked = [(one.method, one.url.path) for one in seen]
    assert ("GET", "/api/simulations/doe/find") in asked
    assert json.loads(seen[-1].content)["path"] == FOUND

    preview = _run(server.folder_preview, study_id="51d7a12a")
    assert preview["path"] == FOUND and preview["folder"] == FOUND


def test_CompCore_가_준_경로를_넘겨도_꼬리의_id_로_찾아_건다() -> None:
    """`F:\\…\\<이름>-<id8>` 은 이 서버의 경로가 아니다 — 「공용 폴더 밖」 이면 꼬리의 id 로
    찾아 다시 건다(경로 탓인 거절일 때만)."""
    seen = _compcore_backend()
    got = _run(server.jobs_create, {"recipe": "modal"}, path=COMPCORE_PATH)
    assert got["created"] == ["j1"] and got["folder"] == FOUND
    finds = [one for one in seen if one.url.path == "/api/simulations/doe/find"]
    assert [one.url.params["q"] for one in finds] == ["51d7a12a"]


def test_경로_탓이_아닌_거절은_다시_찾지_않고_그대로_전한다() -> None:
    """스펙이 틀린 것을 다른 폴더로 다시 걸면 안 된다 — 서버의 말 그대로."""
    seen = _compcore_backend(import_error={"code": "SEB-SIMULATIONS-0001", "message": "스펙"})
    got = _run(server.jobs_create, {"recipe": "nope"}, path=COMPCORE_PATH)
    assert got["error"] == "[SEB-SIMULATIONS-0001] 스펙"
    assert all(one.url.path != "/api/simulations/doe/find" for one in seen)


def test_스터디_id_로_못_찾거나_여럿이면_무엇을_할지_말한다() -> None:
    _compcore_backend(found=[])
    missing = _run(server.jobs_create, {"recipe": "modal"}, study_id="deadbeef")
    assert "없습니다" in missing["error"] and "doe_export" in missing["hint"]
    assert missing["roots"] == ["/data/doe"]

    twin = [
        {"path": "/data/doe/a-51d7a12a", "matched_by": "id"},
        {"path": "/data/doe2/a-51d7a12a", "matched_by": "id"},
    ]
    _compcore_backend(found=twin)
    many = _run(server.jobs_create, {"recipe": "modal"}, study_id="51d7a12a")
    assert "여럿" in many["error"] and len(many["found"]) == 2

    assert "study_id" in _run(server.jobs_create, {"recipe": "modal"})["error"]


def test_미리_보기는_번호를_주면_설계점_하나로_간다() -> None:
    seen = _route(
        {
            ("GET", "/api/simulations/doe/preview"): {"points": []},
            ("GET", "/api/simulations/doe/point"): {"regions": []},
        }
    )
    _run(server.folder_preview, "/d/s")
    _run(server.folder_preview, "/d/s", number=3, recipe="static")
    assert seen[0].url.path == "/api/simulations/doe/preview"
    assert "recipe" not in seen[0].url.params  # 안 준 것은 안 보낸다(CAD 가 권한 것)
    assert seen[1].url.path == "/api/simulations/doe/point"
    assert dict(seen[1].url.params) == {"path": "/d/s", "number": "3", "recipe": "static"}


def test_목록은_줄여_보이고_전부는_scope_를_안_보낸다() -> None:
    """「해석」 목록 — 단일 해석과 DOE 한 벌이 한 줄씩(화면과 같다). 상태로 거르면 서버가
    설계점까지 낱개 작업으로 편다."""
    job = {
        "id": "j1",
        "name": "브래킷 p0002",
        "recipe": "modal",
        "solver": "calculix",
        "status": "done",
        "published_at": None,
        "folder": "고객A",
        "source_meta": {"study_id": "s1", "point": 2, "params": {"두께": 6}},
        "summary": {"first_elastic_hz": 812.4},
        "stages": [{"name": "solve"}],
        "artifacts": [{"kind": "frd"}],
    }
    study = {
        "study_id": "s1",
        "name": "브래킷",
        "recipe": "modal",
        "points": 3,
        "done": 2,
        "failed": 1,
        "running": 0,
        "published": 0,
        "folder": "",
        "owner_name": "나",
        "created_at": "2026-10-24T00:00:00Z",
    }
    rows = [
        {"kind": "job", "key": "job:j1", "job": job, "study": None},
        {"kind": "doe", "key": "doe:s1", "job": None, "study": study},
    ]
    seen = _serve(
        lambda _r: httpx.Response(200, json={"items": rows, "total": 2, "offset": 0})
    )
    got = _run(server.jobs_list, scope="all", limit=500, kind="doe", folder="고객A")
    assert seen[0].url.path == "/api/simulations/items"
    assert "scope" not in seen[0].url.params and seen[0].url.params["limit"] == "100"
    assert seen[0].url.params["kind"] == "doe" and seen[0].url.params["folder"] == "고객A"
    one, doe = got["items"]
    assert one["key"] == "job:j1" and one["kind"] == "job" and one["folder"] == "고객A"
    assert one["study_id"] == "s1" and one["params"] == {"두께": 6}
    assert one["published"] is False and "stages" not in one and "artifacts" not in one
    assert doe == {
        "kind": "doe",
        "key": "doe:s1",
        "study_id": "s1",
        "name": "브래킷",
        "recipe": "modal",
        "points": 3,
        "done": 2,
        "failed": 1,
        "running": 0,
        "published": 0,
        "folder": "",
        "owner": "나",
        "created_at": "2026-10-24T00:00:00Z",
    }

    _run(server.jobs_list)
    assert seen[1].url.params["scope"] == "mine"


def test_정리_폴더_나무와_옮기기는_제_경로로() -> None:
    """정리 폴더(사람이 나눈 것)는 CAD 공유 폴더와 다른 길이다 — 「해석」 목록의 항목
    열쇠로."""
    seen = _serve(lambda _r: httpx.Response(200, json=[{"path": "", "count": 2}]))
    assert _run(server.jobs_folders) == {"total": 1, "folders": [{"path": "", "count": 2}]}
    assert seen[0].url.path == "/api/simulations/items/folders"
    assert seen[0].url.params["scope"] == "mine"

    moved = _serve(lambda _r: httpx.Response(200, json={"moved": 2}))
    _run(server.jobs_move, ["job:j1", "doe:s1"], folder="고객A/2026")
    assert moved[0].method == "POST"
    assert moved[0].url.path == "/api/simulations/items/move"
    assert json.loads(moved[0].content) == {
        "ids": ["job:j1", "doe:s1"],
        "folder": "고객A/2026",
    }


def test_기다리면_끝날_때까지_묻고_안_끝났으면_도는_채로_말한다(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """**끝났다는 말을 지어내지 않는다** — 시간이 지나도 돌고 있으면 그 상태와 다음 할 일을
    준다."""
    monkeypatch.setattr(server, "_POLL_SECONDS", 0.0)
    states = iter(["solving", "extracting", "done"])
    seen = _serve(lambda _r: httpx.Response(200, json={"id": "j1", "status": next(states)}))
    got = _run(server.job_get, "j1", wait_seconds=25)
    assert got["status"] == "done" and "job_result" in got["next"]
    assert len(seen) == 3 and all(one.url.path.endswith("/status") for one in seen)

    _serve(lambda _r: httpx.Response(200, json={"id": "j1", "status": "solving"}))
    running = _run(server.job_get, "j1")
    assert running["status"] == "solving" and "job_get" in running["next"]


def test_대기_중이면_줄의_어디쯤인지와_워커가_없는지를_말한다() -> None:
    """「대기」 만 전하면 사람은 얼마나 기다릴지 모른다 — 서버가 준 줄을 그대로 싣고, 집을
    워커가 없으면 「끝날 때까지 기다리자」 가 아니라 사람에게 알리게 한다(ADR 0011)."""
    line = {"solver": "calculix", "queued": 7, "mine_ahead": 2, "people": 3, "running": 4}
    _serve(
        lambda _r: httpx.Response(
            200, json={"id": "j1", "status": "queued", "queue": {**line, "workers_alive": 4}}
        )
    )
    waiting = _run(server.job_get, "j1")
    assert waiting["queue"]["mine_ahead"] == 2
    assert "7건" in waiting["next"] and "3명" in waiting["next"]

    _serve(
        lambda _r: httpx.Response(
            200, json={"id": "j1", "status": "queued", "queue": {**line, "workers_alive": 0}}
        )
    )
    assert "워커가 없다" in _run(server.job_get, "j1")["next"]


def test_워커가_비어도_안_집히는_대기는_까닭과_할_일을_가른다() -> None:
    """그 풀 곳을 집는 워커가 없으면(ADR 0020) 기다리라고 하지 않고 사람에게 알리게 하고, STE
    동시 한도면(E-6) 그 까닭을 전하며 다시 묻게 한다."""
    line = {"solver": "calculix", "queued": 7, "mine_ahead": 2, "people": 3, "running": 4}
    stranded = "STE 작업을 집는 워커가 없습니다 — 운영자가 그 워커를 실행해야 합니다."
    _serve(
        lambda _r: httpx.Response(
            200,
            json={
                "id": "j1",
                "status": "queued",
                "queue": {**line, "workers_alive": 4, "held": stranded, "held_by": "places"},
            },
        )
    )
    told = _run(server.job_get, "j1")["next"]
    assert stranded in told
    assert "끝났다고 말하지 않는다" in told and "wait_seconds" not in told

    full = "STE 동시 작업 한도(이 서버 전체 4개)가 찼습니다 — 도는 STE 작업이 끝나면 집힙니다."
    _serve(
        lambda _r: httpx.Response(
            200,
            json={
                "id": "j1",
                "status": "queued",
                "queue": {**line, "workers_alive": 4, "held": full, "held_by": "ste_limit"},
            },
        )
    )
    told = _run(server.job_get, "j1")["next"]
    assert full in told and "wait_seconds=25" in told


def test_실패한_작업은_단계의_오류와_조건_줄을_싣는다() -> None:
    _serve(
        lambda _r: httpx.Response(
            200,
            json={
                "id": "j1",
                "status": "failed",
                "error_message": "못 거는 조건",
                "stages": [
                    {"name": "modeling", "status": "failed", "error_message": "못 거는 조건"}
                ],
                "conditions": {
                    "lines": [
                        {
                            "kind": "constraint",
                            "label": "바닥",
                            "status": "refused",
                            "why": "x",
                        }
                    ]
                },
            },
        )
    )
    got = _run(server.job_get, "j1")
    assert got["stages"][0]["error_message"] == "못 거는 조건"
    assert got["conditions"][0]["status"] == "refused"
    assert "job_retry" in got["next"]


def test_모달_결과는_견줄_값에_모드_방향을_붙인다() -> None:
    seen = _route(
        {
            ("GET", "/api/simulations/j1/values"): {"recipe": "modal", "frequencies": [100.0]},
            ("GET", "/api/simulations/j1/result"): {
                "modes": [
                    {"number": 1, "rigid_body": True, "frequency_hz": 0.0},
                    {
                        "number": 7,
                        "elastic_number": 1,
                        "rigid_body": False,
                        "frequency_hz": 100.0,
                        "dominant_direction": "Z",
                        "effective_mass_ratio": 0.61,
                    },
                ]
            },
        }
    )
    got = _run(server.job_result, "j1")
    assert got["modes"] == [
        {
            "elastic_number": 1,
            "frequency_hz": 100.0,
            "dominant_direction": "Z",
            "effective_mass_ratio": 0.61,
        }
    ]
    assert "result" not in got and len(seen) == 2


def test_정적_결과는_견줄_값만_원본은_달라고_할_때만() -> None:
    seen = _route(
        {
            ("GET", "/api/simulations/j1/values"): {
                "recipe": "static",
                "max_von_mises_mpa": 120.0,
            },
            ("GET", "/api/simulations/j1/result"): {"points": [1, 2]},
        }
    )
    assert _run(server.job_result, "j1") == {"recipe": "static", "max_von_mises_mpa": 120.0}
    assert len(seen) == 1
    assert _run(server.job_result, "j1", detail=True)["result"] == {"points": [1, 2]}


def test_목록은_객체_하나로_싸고_결과의_빈칸은_뺀다() -> None:
    """FastMCP 는 리스트의 항목마다 내용 조각을 따로 내 받는 쪽에 `}{` 로 이어 붙는다 —
    객체 하나로 싼다. 견줄 값 · 설계점 비교는 세 레시피의 칸을 다 실어 모달에 정적 · 조화의
    빈칸이 붙는다 — 뺀다(0 은 값이라 남긴다)."""
    _route(
        {
            ("GET", "/api/simulations/studies"): [{"study_id": "a"}, {"study_id": "b"}],
            ("GET", "/api/simulations/j1/measurements"): [],
            ("GET", "/api/simulations/studies/s1"): {
                "study_id": "s1",
                "points": [{"number": 1, "peak_hz": None, "reactions_n": {}, "nodes": 0}],
            },
            ("GET", "/api/simulations/j2/values"): {
                "recipe": "static",
                "max_displacement_mm": 0.0,
                "frequencies": [],
                "peak_hz": None,
            },
        }
    )
    assert _run(server.studies_list) == {
        "total": 2,
        "studies": [{"study_id": "a"}, {"study_id": "b"}],
    }
    assert _run(server.measurements_get, job_id="j1") == {"total": 0, "measurements": []}
    assert _run(server.study_get, "s1")["points"] == [{"number": 1, "nodes": 0}]
    assert _run(server.job_result, "j2") == {"recipe": "static", "max_displacement_mm": 0.0}


def test_게시와_해제는_제_경로로() -> None:
    seen = _serve(lambda _r: httpx.Response(200, json={"id": "j1", "status": "done"}))
    _run(server.job_publish, "j1")
    _run(server.job_publish, "j1", unpublish=True)
    _run(server.study_publish, "s1", unpublish=True)
    assert [one.url.path for one in seen] == [
        "/api/simulations/j1/publish",
        "/api/simulations/j1/unpublish",
        "/api/simulations/studies/s1/unpublish",
    ]


def test_분석은_조건을_여럿_보내고_결과를_안_고르면_주효과를_뺀다() -> None:
    """설계점 200개를 AI 가 손으로 셈하지 않게 서버가 셈한다 — 주효과(변수 x 결과 x 수준)는
    결과를 고를 때만 싣는다."""
    body = {"columns": [], "sensitivity": [], "effects": [{"factor": "factor:두께"}]}
    seen = _serve(lambda _r: httpx.Response(200, json=body))
    got = _run(
        server.study_analyze,
        "s1",
        objective="mass_kg",
        where=["mode:1>=300", "max_mpa<=200"],
    )
    assert seen[0].url.path == "/api/simulations/studies/s1/analysis"
    assert seen[0].url.params.get_list("where") == ["mode:1>=300", "max_mpa<=200"]
    assert seen[0].url.params["objective"] == "mass_kg"
    assert "result" not in seen[0].url.params
    assert "effects" not in got
    assert "effects" in _run(server.study_analyze, "s1", result="max_mm")


def test_주파수_요구_판정은_기본으로_모드별_줄을_뺀다() -> None:
    """점마다 모드 열 개의 역할 · 까닭까지 실으면 점 200개에서 문맥을 다 먹는다 — 판정과
    요약만, `detail` 이면 전부."""
    body = {
        "counts": {"conform": 1},
        "crossings": [{"kind": "target"}],
        "points": [{"number": 1, "verdict": "conform", "modes": [{}], "sensitivity": [{}]}],
    }
    seen = _serve(lambda _r: httpx.Response(200, json=body))
    got = _run(server.study_frequency, "s1")
    assert seen[0].url.path == "/api/simulations/studies/s1/frequency"
    assert "crossings" not in got and "modes" not in got["points"][0]
    assert got["points"][0]["verdict"] == "conform"
    full = _run(server.study_frequency, "s1", detail=True)
    assert "crossings" in full and "modes" in full["points"][0]


def test_결과_도구는_화면을_달고_읽기로_표시한다() -> None:
    """도구 정의의 `_meta.ui.resourceUri` 가 있어야 HWAX 챗 · Claude 가 결과 아래에 화면을
    띄우고, `readOnlyHint` 가 있어야 HWAX 가 패널의 호출을 사람에게 묻지 않는다."""
    listed = {one.name: one for one in asyncio.run(server.mcp.list_tools())}
    for tool, view in PANELS.items():
        assert listed[tool].meta == {"ui": {"resourceUri": f"ui://simengbay/{view}"}}, tool
        assert listed[tool].annotations and listed[tool].annotations.readOnlyHint, tool
    # 패널 전용 — 모델에게는 보이지 않게(visibility 에 model 이 없다).
    data = listed["panel_data"]
    assert data.meta == {"ui": {"visibility": ["app"]}}
    assert data.annotations and data.annotations.readOnlyHint
    # 쓰기 · 걸기 도구에는 화면도 읽기 표지도 없다.
    for tool in ("jobs_create", "job_cancel", "study_publish", "files_tidy"):
        assert not listed[tool].meta and not listed[tool].annotations, tool


def test_화면은_HTML_한_장으로_읽히고_없으면_왜_없는지_말한다(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    resources = {str(one.uri): one for one in asyncio.run(server.mcp.list_resources())}
    assert set(resources) == {f"ui://simengbay/{view}" for view in PANELS.values()}
    assert {one.mimeType for one in resources.values()} == {"text/html;profile=mcp-app"}
    monkeypatch.setattr(server, "_PANEL_DIRS", (str(tmp_path),))
    (tmp_path / "frequency.html").write_text("<p>판정</p>", encoding="utf-8")
    read = asyncio.run(server.mcp.read_resource("ui://simengbay/frequency"))
    assert read[0].content == "<p>판정</p>"
    assert read[0].mime_type == "text/html;profile=mcp-app"
    missing = asyncio.run(server.mcp.read_resource("ui://simengbay/result"))[0].content
    assert "해석 결과" in missing and "build:panels" in missing


def test_패널_자료는_해석_경로를_읽기만_한다() -> None:
    """패널이 웹 화면과 같은 자료를 읽는 길 — `/simulations` 아래 GET 과 판정 미리 보기 POST
    만. 백엔드의 답(오류 봉투까지)을 그대로 건넨다."""
    seen = _serve(
        lambda r: httpx.Response(
            404 if r.url.path.endswith("/gone") else 200,
            json={"error": {"code": "X", "message": "없음"}}
            if r.url.path.endswith("/gone")
            else {"path": r.url.path},
        )
    )
    got = _run(server.panel_data, "/simulations/studies/s1/frequency")
    assert got == {"status": 200, "body": {"path": "/api/simulations/studies/s1/frequency"}}
    assert seen[0].method == "GET" and seen[0].headers["authorization"] == "Bearer t"
    _run(server.panel_data, "/simulations/studies?scope=mine")
    assert seen[1].url.params["scope"] == "mine"
    preview = _run(
        server.panel_data, "/simulations/studies/s1/frequency/check", {"requirements": []}
    )
    assert preview["status"] == 200
    assert seen[2].method == "POST" and json.loads(seen[2].content) == {"requirements": []}
    assert _run(server.panel_data, "/simulations/gone") == {
        "status": 404,
        "body": {"error": {"code": "X", "message": "없음"}},
    }
    # 막는 것 — 백엔드에 닿지 않는다.
    count = len(seen)
    for path, body, status in (
        ("/auth/me", None, 403),
        (
            "/simulations/studies/s1/frequency",
            {"requirements": []},
            403,
        ),  # 저장(PUT)과 같은 자리
        ("/simulations/j1/retry", {}, 403),
        ("/simulations/../auth/me", None, 400),
        ("/simulations/%2e%2e/auth/me", None, 400),
        ("simulations/j1", None, 400),
    ):
        refused = _run(server.panel_data, path, body)
        assert refused["status"] == status, path
        assert refused["body"]["error"]["message"]
    assert len(seen) == count


def test_패널_자료도_401_이면_게이트웨이가_다시_받는_모양으로_실패한다() -> None:
    _serve(lambda _r: httpx.Response(401, json={"error": {"code": "A", "message": "만료"}}))
    with pytest.raises(
        server.BackendUnauthorized, match=r"^GET /api/simulations/j1 → HTTP 401"
    ):
        _run(server.panel_data, "/simulations/j1")


#: 도구 인자로 주소를 바꾸려는 꼴 — 작업 이름 · 결과 · 문서에 심은 글(프롬프트 주입)로 닿는다.
ATTACKS = (
    "j1/cancel#",
    "j1/cancel?x=1",
    "../j2/cancel",
    "j1/../j2",
    "..",
    ".",
    "j1#",
    "j1\\cancel",
    "j1%2Fcancel",
    "j1%2e%2e",
    "j1\x00",
)


def test_도구_인자는_경로의_마디_하나라_다른_엔드포인트를_부르지_못한다() -> None:
    """**인자가 주소를 바꾸지 못한다**(Standard Platform ADR 0102 §5 와 같은 규칙). httpx 는
    `..` 를 접고 `#` 뒤를 버리고 `?` 뒤를 쿼리로 읽는다 — 고치기 전에는
    `job_publish("<id>/cancel#")` 가 `POST /api/simulations/<id>/cancel`, 곧 위험 도구
    `job_cancel` 이 됐다(HWAX 게이트웨이는 도구 **이름**으로 막는다). 이제 인자는 마디 하나로
    인용되고(`_seg`), 그래도 주소를 바꾸는 꼴은 보내기 전에 막혀 보통 오류로 끝난다."""
    seen = _serve(lambda _r: httpx.Response(200, json={"id": "j1", "status": "done"}))
    for attack in ATTACKS:
        before = len(seen)
        got = _run(server.job_publish, attack)
        sent = seen[before:]
        if isinstance(got, dict) and got.get("unsafe_path"):
            assert sent == [], attack
            assert got["error"].startswith("부를 수 없는 경로입니다"), got
            continue
        # 보냈다면 인자는 마디 하나다 — 늘 그 작업의 게시 자리로 간다.
        assert [one.method for one in sent] == ["POST"], attack
        parts = sent[0].url.raw_path.decode("ascii").split("/")
        assert parts[:3] == ["", "api", "simulations"] and parts[4:] == ["publish"], (
            attack,
            parts,
        )
    assert not any(one.url.path.endswith(("/cancel", "/retry")) for one in seen)
    # 고치기 전에 해석 취소를 부르던 바로 그 꼴은 보내기 전에 막힌다.
    assert _run(server.job_publish, "j1/cancel#").get("unsafe_path") is True
    # 보통 id 는 그대로 간다.
    _run(server.job_publish, "j1")
    assert seen[-1].url.raw_path == b"/api/simulations/j1/publish"


def test_스터디_인자도_같고_패널은_쿼리를_떼어_보낸다() -> None:
    seen = _serve(lambda _r: httpx.Response(200, json={"ok": True}))
    for tool in (server.study_publish, server.study_cancel):
        got = _run(tool, "s1/../../j1/cancel")
        assert got.get("unsafe_path") is True, tool
    assert seen == []
    # 패널의 쪽 · 거르기는 쿼리로 — 경로를 지키는 자리를 지나도록 `params=` 로 떼어 보낸다.
    _run(server.panel_data, "/simulations/studies?scope=mine&limit=20")
    assert seen[-1].url.raw_path == b"/api/simulations/studies?scope=mine&limit=20"
    assert dict(seen[-1].url.params) == {"scope": "mine", "limit": "20"}


def test_경로를_지키는_자리는_주소를_바꾸는_꼴을_보내기_전에_막는다() -> None:
    """도구마다 따로 보면 새 도구를 넣은 사람이 그 한 줄을 잊는다 — **모든 요청이 지나는 한
    자리**(`_GuardedClient`)가 본다. 그래서 인용(`_seg`)을 잊은 경로도 여기서 걸린다."""
    for path in (
        "/api/simulations/j1/cancel#/publish",
        "/api/simulations/j1?x=1",
        "/api/simulations/../auth/me",
        "/api/simulations/./j1",
        "/api/simulations/j1%2Fcancel",
        "/api/simulations/%2e%2e/auth/me",
        "/api/simulations/j1%5Ccancel",
        "/api/simulations/j1\\cancel",
        "/api/simulations/j1\x7f",
        "/auth/me",
    ):
        assert server._path_refusal(path), path
    for path in (
        "/api/simulations/j1/publish",
        "/api/simulations/studies/%EC%8A%A4%ED%84%B0%EB%94%94",  # 한글 slug
        "/api/simulations/j1%252Fcancel",  # 인자의 `%` 는 `%25` — 마디 하나 그대로
    ):
        assert server._path_refusal(path) is None, path
    seen = _serve(lambda _r: httpx.Response(200, json={}))
    with pytest.raises(server.UnsafePath):
        asyncio.run(server._post(_ctx("Bearer t"), "/api/simulations/j1/cancel#/publish"))
    assert seen == []


def test_서버_상태는_누구나_솔버_요약_관리자는_워커까지() -> None:
    solvers = [{"solver": "calculix", "workers_alive": 0, "queued": 3}]
    _route({("GET", "/api/simulations/solvers"): solvers})
    # 관리자가 아니면 /workers 가 404·403 — 요약만 준다.
    assert _run(server.server_status) == {"solvers": solvers}

    gaps = [{"solver": "calculix", "place": "ste", "queued": 2}]
    detail = {
        "queues": [{"solver": "calculix", "queued": 3, "running": 1}],
        "workers": [
            {
                "id": "h:1",
                "state": "busy",
                "hostname": "h",
                "places": ["local"],
                "tools": {"ccx": "/x"},
            }
        ],
        "place_gaps": gaps,
        "license_holders": [],
        "alive": 1,
    }
    _route(
        {
            ("GET", "/api/simulations/solvers"): solvers,
            ("GET", "/api/simulations/workers"): detail,
        }
    )
    got = _run(server.server_status)
    assert got["queues"] == detail["queues"]
    # 설치 경로(도구) · 호스트는 싣지 않는다 — 판단에 필요한 것만.
    assert got["workers"] == [
        {
            "id": "h:1",
            "state": "busy",
            "solvers": None,
            "places": ["local"],
            "silent_seconds": None,
            "job": None,
        }
    ]
    # 풀 곳이 맞는 워커가 없어 기다리는 작업(ADR 0020) — 운영자가 할 일이라 그대로 싣는다.
    assert got["place_gaps"] == gaps


def test_DOE_모드_수_바꿔_다시_걸기는_제_경로로_모드_수를_싣는다() -> None:
    answer = {"created": [], "skipped": [], "notes": []}
    seen = _serve(lambda _r: httpx.Response(201, json=answer))
    _run(server.study_rerun, "s1", 10)
    assert [(one.method, one.url.path) for one in seen] == [
        ("POST", "/api/simulations/studies/s1/rerun")
    ]
    assert json.loads(seen[0].content) == {"modes": 10}


def test_DOE_멈추기와_중간_파일_정리는_제_경로로() -> None:
    seen = _serve(lambda _r: httpx.Response(200, json={"points": 3}))
    _run(server.study_cancel, "s1")
    _run(server.files_tidy, job_id="j1")
    _run(server.files_tidy, study_id="s1")
    assert [(one.method, one.url.path) for one in seen] == [
        ("POST", "/api/simulations/studies/s1/cancel"),
        ("POST", "/api/simulations/j1/tidy"),
        ("POST", "/api/simulations/studies/s1/tidy"),
    ]
    assert "error" in _run(server.files_tidy)


def test_수렴_점검은_비율을_안_주면_화면과_같은_제안으로() -> None:
    seen = _serve(lambda _r: httpx.Response(201, json={"levels": []}))
    _run(server.convergence_start, "j1")
    _run(server.convergence_start, "j1", ratios=[0.5], solver="ansys")
    assert json.loads(seen[0].content) == {"ratios": [0.7, 0.5]}
    assert json.loads(seen[1].content) == {"ratios": [0.5], "solver": "ansys"}


def test_실측은_표를_파일로_붙이고_대상은_하나만() -> None:
    seen = _serve(lambda _r: httpx.Response(201, json={"id": "m1"}))
    table = "측정점,종류,주파수\n,공진,812\n"
    _run(server.measurement_add, table, study_id="s1", label="1차 시험")
    assert seen[0].url.path == "/api/simulations/studies/s1/measurements"
    sent = seen[0].content
    assert table.encode() in sent and "1차 시험".encode() in sent

    assert "error" in _run(server.measurement_add, table)
    assert "error" in _run(server.measurements_get, job_id="j1", study_id="s1")


def test_능력표는_솔버를_골라_그대로_묻는다() -> None:
    """CompCore 가 부르는 표와 같은 것 — 백엔드가 만들고 MCP 는 묻기만 한다."""
    table = [{"solver": "ansys", "analyses": {}}]
    seen = _route({("GET", "/api/simulations/capabilities"): table})
    assert _run(server.capabilities, "ansys") == table
    assert _run(server.capabilities) == table
    assert [dict(one.url.params) for one in seen] == [{"solver": "ansys"}, {}]


def test_해석_케이스로_나뉜_DOE_는_케이스를_골라_읽는다() -> None:
    """CompCore 판 2 — 사슬마다 따로 견준다. 고르지 않으면 서버가 첫 사슬을 준다."""
    study = {"study_id": "st", "cases": ["모달 단독", "외력"], "case": "외력", "points": []}
    seen = _route({("GET", "/api/simulations/studies/st"): study})
    assert _run(server.study_get, "st", "외력")["case"] == "외력"
    _run(server.study_get, "st")
    assert [dict(one.url.params) for one in seen] == [{"case": "외력"}, {}]


# --- 자동 파이프라인(ADR 0018 — HWAX 포털 엔진의 계약 v1.3) ---------------------------------

_AUTO_BODY = {
    "subject": {"project": "FAKE-TASK-001", "revision": "dv1"},
    "profile": "modal-basic",
    "idem_key": "a" * 64,
}


def _json_of(result: Any) -> Any:
    """`isError` 결과의 글 — 머리 없이 JSON 하나여야 한다(계약 0.3)."""
    return json.loads(_text(result))


def test_자동_도구는_계약의_이름과_표지다() -> None:
    """계약 3절 — `auto_submit` 만 `readOnlyHint` 가 없고(`destructiveHint: false`), 나머지는
    읽기다. 게이트웨이는 이 표지로 사람에게 묻지 않고 부른다."""
    listed = {one.name: one for one in asyncio.run(server.mcp.list_tools())}
    assert set(listed) >= AUTO_TOOLS and "auto_cancel" not in listed
    for name in AUTO_TOOLS - {"auto_submit"}:
        annotations = listed[name].annotations
        assert annotations is not None and annotations.readOnlyHint is True, name
    submit = listed["auto_submit"].annotations
    assert submit is not None
    assert not submit.readOnlyHint and submit.destructiveHint is False
    assert {"subject", "profile", "idem_key", "upstream"} <= set(
        listed["auto_submit"].inputSchema["properties"]
    )


def test_자동_도구의_실패는_isError_와_낱말_하나() -> None:
    """**`isError: false` 에 오류를 싣지 않는다**(계약 0.3) — 백엔드의 낱말(`details.reason`)을
    `error` 로, 입력 부족은 `missing` 까지."""
    missing = [{"kind": "input", "name": "compcore_study", "why": "앞 단계 봉투에 없다"}]
    seen = _serve(
        lambda _r: httpx.Response(
            409,
            json={
                "error": {
                    "code": "SEB-AUTOPIPE-0003",
                    "message": "입력이 갖춰지지 않아 내지 않았습니다",
                    "details": {"reason": "not_ready", "missing": missing},
                }
            },
        )
    )
    got = _through_fastmcp("auto_submit", _AUTO_BODY, "Bearer t")
    assert got.isError is True
    body = _json_of(got)
    assert body == {
        "error": "not_ready",
        "detail": "[SEB-AUTOPIPE-0003] 입력이 갖춰지지 않아 내지 않았습니다",
        "missing": missing,
    }
    assert (seen[0].method, seen[0].url.path) == ("POST", "/api/autopipe/runs")
    assert json.loads(seen[0].content) == {**_AUTO_BODY, "upstream": None}

    # 끝나지 않은 결과 — not_done(지금 상태도 함께).
    _serve(
        lambda _r: httpx.Response(
            409,
            json={
                "error": {
                    "code": "SEB-AUTOPIPE-0005",
                    "message": "아직 done 이 아닙니다(running).",
                    "details": {"reason": "not_done", "state": "running"},
                }
            },
        )
    )
    got = _through_fastmcp("auto_result", {"run_ref": "r1"}, "Bearer t")
    assert got.isError is True
    assert _json_of(got)["error"] == "not_done" and _json_of(got)["state"] == "running"

    # 낱말이 없는 오류는 HTTP 상태로 — 404 → not_found, 5xx → infra, 422 → bad_request.
    for status, word in ((404, "not_found"), (500, "infra"), (422, "bad_request")):
        _serve(
            lambda _r, status=status: httpx.Response(
                status, json={"error": {"code": "SEB-X-0001", "message": "안 됩니다"}}
            )
        )
        got = _through_fastmcp("auto_status", {"run_ref": "r1"}, "Bearer t")
        assert got.isError is True, status
        assert _json_of(got) == {"error": word, "detail": "[SEB-X-0001] 안 됩니다"}, status


def test_자동_도구의_성공에는_error_칸이_없다() -> None:
    """계약 4절 시험 3 — 성공은 백엔드의 답 그대로(객체), `error` 칸이 없다."""
    status = {"state": "running", "progress": 0.5, "detail": "4개 중 2개 끝"}
    seen = _route(
        {
            ("GET", "/api/autopipe/runs/r-1/status"): status,
            ("GET", "/api/autopipe/catalog"): {
                "app_version": "abc12345",
                "service_identity": False,
                "profiles": [],
            },
        }
    )
    got = _through_fastmcp("auto_status", {"run_ref": "r-1"}, "Bearer t")
    assert got.isError is False
    assert json.loads(_text(got)) == status and "error" not in json.loads(_text(got))
    got = _through_fastmcp("auto_profiles", {}, "Bearer t")
    assert got.isError is False and json.loads(_text(got))["app_version"] == "abc12345"
    assert all(one.headers["authorization"] == "Bearer t" for one in seen)

    # 백엔드가 `error` 칸을 실은 성공을 주면 그대로 흘리지 않는다 — 실패로.
    _serve(lambda _r: httpx.Response(200, json={"error": "x"}))
    got = _through_fastmcp("auto_status", {"run_ref": "r-1"}, "Bearer t")
    assert got.isError is True and _json_of(got)["error"] == "infra"


def test_자동_도구의_401_은_게이트웨이가_다시_받는_모양이다() -> None:
    """서비스 계정의 위임 토큰도 하루짜리다 — 401 은 다른 도구와 같은 꼴이라야 게이트웨이가
    새로 받아 한 번 다시 부른다."""
    _serve(
        lambda _r: httpx.Response(
            401,
            json={"error": {"code": "SEB-AUTH-0101", "message": "토큰이 유효하지 않습니다."}},
        )
    )
    got = _through_fastmcp("auto_check", {"subject": {}, "profile": "p"}, "Bearer old")
    assert got.isError is True
    assert GATEWAY_TOKEN_REJECTED.match(_text(got)), _text(got)
    assert _text(got).startswith("Error executing tool auto_check: POST /api/autopipe/check")


def test_자동_도구는_닿지_못하면_infra_이고_인자로_경로를_바꾸지_못한다() -> None:
    def down(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("연결 거부", request=request)

    _serve(down)
    got = _through_fastmcp("auto_profiles", {}, "Bearer t")
    assert got.isError is True and _json_of(got)["error"] == "infra"

    seen = _serve(lambda _r: httpx.Response(200, json={}))
    for run_ref in ("../catalog", "r1/../../catalog", "..", "."):
        got = _through_fastmcp("auto_result", {"run_ref": run_ref}, "Bearer t")
        assert got.isError is True, run_ref
        assert _json_of(got)["error"] == "bad_request", run_ref
    assert seen == [], "막힌 인자는 백엔드에 닿지 않는다"


# --- 업로드 주소(SP ADR 0105 §1.1 — 생성기 `port_from_sp.py` 가 당겨 온 고침) -----------

_UPLOAD_TICKET = {
    "ticket": "t1",
    "upload_path": "/api/attachments/upload",
    "accept": None,
    "max_bytes": 1,
    "expires_in_seconds": 300,
}


def _origin_of(headers: dict[str, str]) -> str | None:
    return ontology._public_origin(
        SimpleNamespace(
            request_context=SimpleNamespace(request=SimpleNamespace(headers=headers))
        )
    )


def _host_ctx(host: str) -> Any:
    headers = {"authorization": "Bearer t", "host": host}
    return SimpleNamespace(
        request_context=SimpleNamespace(request=SimpleNamespace(headers=headers))
    )


def _prepare(handler: Any, host: str, path: str) -> Any:
    ontology._TRANSPORT = httpx.MockTransport(handler)
    try:
        return asyncio.run(
            ontology.attachment_upload_prepare(_host_ctx(host), "part", "o1", path)
        )
    finally:
        ontology._TRANSPORT = None


def test_업로드_주소의_호스트는_모양을_보고_X_Forwarded_Host_는_믿는_설치에서만(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """들어온 `Host` 는 사람의 AI 가 셸에서 돌리는 `curl` 줄에 들어간다 — 따옴표 · 공백 · `;` ·
    `@` 가 든 값은 주소로 안 쓴다. `X-Forwarded-Host` 는 누구나 적으므로 `MCP_TRUST_PROXY`
    를 켠 설치에서만 본다(그 전에는 그것만으로 파일과 표를 남의 호스트로 보냈다)."""
    monkeypatch.delenv("MCP_TRUST_PROXY", raising=False)
    monkeypatch.delenv("MCP_PORT", raising=False)
    for forged in (
        "seb.example.com'; touch /tmp/x; echo '",
        "seb.example.com rm",
        "evil.example.com/x",
        "me@evil.example.com",
        "seb.example.com:99999",
    ):
        assert _origin_of({"host": forged}) is None, forged
    # 믿지 않는 설치 — 머리는 버리고 `Host` 로.
    sent = {"host": "seb.example.com", "x-forwarded-host": "evil.example.com"}
    assert _origin_of(sent) == "http://seb.example.com"
    # 스킴은 둘만 — 그 밖의 값은 버린다.
    assert _origin_of({"host": "seb.example.com", "x-forwarded-proto": "javascript"}) == (
        "http://seb.example.com"
    )
    assert _origin_of({"host": "seb.example.com", "x-forwarded-proto": "https"}) == (
        "https://seb.example.com"
    )
    # MCP 포트(8072)로 바로 들어왔으면 앱은 그 -2(8070)다.
    assert _origin_of({"host": "[fd00::5]:8072"}) == "http://[fd00::5]:8070"

    monkeypatch.setenv("MCP_TRUST_PROXY", "1")
    assert _origin_of(sent) == "http://evil.example.com"
    # 믿는 설치에서도 모양은 본다.
    piped = {"host": "seb.example.com", "x-forwarded-host": "a.example.com'|sh"}
    assert _origin_of(piped) is None


def test_업로드_curl_은_인자마다_따옴표로_싸여_주소가_한_인자다(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """주소를 손으로 `'…'` 에 넣던 때는 따옴표 하나가 그 줄을 끝내고 뒤를 명령으로 돌렸다 —
    주소(백엔드가 준 `upload_url` 이어도)는 셸이 쪼개도 **한 인자**로 남는다. 모양이 아닌
    `Host` 면 명령을 안 주고 MCP_PUBLIC_URL 을 적으라고 말한다."""
    import shlex

    monkeypatch.delenv("MCP_TRUST_PROXY", raising=False)
    monkeypatch.delenv("MCP_PORT", raising=False)
    odd = "https://seb.example.com/a'b; touch /tmp/pwned; echo /api/attachments/upload"
    got = _prepare(
        lambda _r: httpx.Response(201, json={**_UPLOAD_TICKET, "upload_url": odd}),
        "seb.example.com",
        "/tmp/사진 (1).png",
    )
    assert shlex.split(got["curl"]) == [
        "curl",
        "-sS",
        "-T",
        "/tmp/사진 (1).png",
        "-H",
        "X-Upload-Ticket: t1",
        f"{odd}?filename=%EC%82%AC%EC%A7%84%20%281%29.png",
    ]

    ticket = lambda _r: httpx.Response(201, json=_UPLOAD_TICKET)  # noqa: E731
    forged = _prepare(ticket, "seb.example.com'; touch /tmp/pwned; echo '", "/tmp/a.png")
    assert "curl" not in forged and "MCP_PUBLIC_URL" in forged["error"]
    plain = _prepare(ticket, "10.0.0.5:8072", "/tmp/a.png")
    assert shlex.split(plain["curl"])[-1] == (
        "http://10.0.0.5:8070/api/attachments/upload?filename=a.png"
    )
