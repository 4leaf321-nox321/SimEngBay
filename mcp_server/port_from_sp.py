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

# SP 판 뒤의 고침 — SP 가 이 판(v0.4.111) 뒤에 고친 것 가운데 SimEngBay 백엔드도 받은 것만 여기서
# 바꿔 쓴다(그 판의 SP 에 없는 기능 — 데이터 규칙 경고 · 상태 흐름 — 은 싣지 않는다). SP 판을 올리면
# 그 판의 글에 이미 든 고침은 여기서 뺀다(assert 가 알린다).
for old, new in (
    # 연도를 **비우는 길**(`clear`, SP ADR 0123 G12)과, 고치기가 거절되면 별칭을 보내지 않고 그
    # 거절을 돌려주는 것(SP ADR 0123 B6) — 백엔드도 보낸 칸의 null 로 연도를 비운다.
    (
        """    base_updated_at: str | None = None,
) -> Any:
    \"\"\"객체를 고친다 — **보낸 것만.**""",
        """    base_updated_at: str | None = None,
    clear: list[str] | None = None,
) -> Any:
    \"\"\"객체를 고친다 — **보낸 것만.**""",
    ),
    (
        """    `valid_from_year` · `valid_to_year` 는 유효 연도.
""",
        """    `valid_from_year` · `valid_to_year` 는 유효 연도(끝 연도는 그해까지 유효 — 시작이 끝보다
    늦으면 거절된다). 연도 인자의 `null` 은 「안 보냄」 이라, **연도를 비우려면 `clear` 에 그
    이름을 적는다** — `clear=["valid_to_year"]` 면 끝이 열린다(단종을 취소해 「지금도 유효」),
    `"valid_from_year"` 면 「처음부터」. 같은 연도를 값으로 주면서 비울 수는 없다.
""",
    ),
    (
        """    객체가 쓰는 별칭이면 거절된다.

    **계보의 원천**이면""",
        """    객체가 쓰는 별칭이면 거절된다. 다른 칸과 함께 주면 **다른 칸을 저장한 뒤에** 따로
    저장한다 — 다른 칸이 거절되면 별칭도 보내지 않고 그 거절을 돌려준다(아무것도 안 바뀐다).
    다른 칸은 저장됐는데 별칭만 거절되면 답은 그 거절(`error`)에 **`saved`**(이미 저장된
    객체)를 함께 싣는다 — 사람에게 「다른 칸은 저장됐고 별칭만 거절됐다」 고 전하고, 별칭은
    까닭을 고쳐 `aliases` 만 다시 보낸다.

    **계보의 원천**이면""",
    ),
    (
        """    아무것도 안 바꾸고 409(OBJECTS-0162)다 — 다시 읽고 무엇이 바뀌었는지 본 뒤 고친다. 안
    주면 지금 값 위에 보낸 칸만 병합한다(다른 칸을 함께 고친 것은 둘 다 남는다).\"\"\"""",
        """    아무것도 안 바꾸고(별칭도) 409(OBJECTS-0162)다 — 다시 읽고 무엇이 바뀌었는지 본 뒤
    고친다. 안 주면 지금 값 위에 보낸 칸만 병합한다(다른 칸을 함께 고친 것은 둘 다 남는다).
    별칭만 보내면 견주지 않는다.\"\"\"""",
    ),
    (
        """    if body and base_updated_at:
        # 바꿀 것이 있을 때만 싣는다 — 이것만으로는 고칠 것이 없다.
        body["base_updated_at"] = base_updated_at
    path = f"/api/objects/{_seg(type_slug)}/{_seg(object_id)}"
    got = await _patch(ctx, path, body) if body else None
    if aliases is not None:
        got = await _put(ctx, f"{path}/aliases", {"aliases": aliases})
    return got if got is not None else {"ok": True, "message": "바꿀 것이 없었습니다"}""",
        """    # 「안 보냄」 과 「비움」 을 가른다 — 비울 연도는 이름으로 받아 null 로 싣는다(서버가 그쪽
    # 끝을 연다). 연도 인자의 None 은 「안 보냄」 이라, 이것이 없던 때는 AI 가 연도를 비울 길이
    # 없었다(SP ADR 0123 G12).
    clearable = ("valid_from_year", "valid_to_year")
    for name in clear or []:
        if name not in clearable:
            return {"error": f"clear 에는 {' · '.join(clearable)} 만 적는다: {name!r}"}
        if body.get(name) is not None:
            return {"error": f"{name} 을(를) 값으로 주면서 비울 수 없다 — 하나만 적는다."}
        body[name] = None
    if body and base_updated_at:
        # 바꿀 것이 있을 때만 싣는다 — 이것만으로는 고칠 것이 없다.
        body["base_updated_at"] = base_updated_at
    path = f"/api/objects/{_seg(type_slug)}/{_seg(object_id)}"
    patched = await _patch(ctx, path, body) if body else None
    if patched is None and aliases is None:
        return {"ok": True, "message": "바꿀 것이 없었습니다"}
    if aliases is None or _failed(patched):
        # 고치기가 거절됐으면(OBJECTS-0162 · 422) 별칭도 보내지 않는다 — 보내면 별칭만
        # 저장되고, 그 답(옛 값이 든 객체)이 거절을 덮어 AI 는 「고쳤다」 고 말했다(SP ADR
        # 0123 B6).
        return patched
    got = await _put(ctx, f"{path}/aliases", {"aliases": aliases})
    if isinstance(patched, dict) and _failed(got):
        # 앞의 고치기는 이미 저장됐다 — 별칭의 거절만 돌려주면 저장된 변경이 가려진다.
        got = {
            **got,
            "saved": patched,
            "note": (
                "별칭 말고 보낸 칸은 저장됐다(`saved`) — 별칭만 거절돼 그대로다. 사람에게 "
                "둘을 함께 전하고, 별칭은 까닭을 고쳐 `aliases` 만 다시 보낸다(저장된 칸을 "
                "다시 보내지 않는다)."
            ),
        }
    return got""",
    ),
    # 목록 통계의 시간 축(SP ADR 0113 §1) — 차례를 안 주면 날짜 축은 시간순(`key`), 시간순은 최근
    # 30기간 · 빈 기간 0 칸, `offset` 은 기간 수(다음 쪽은 `next_offset`), 그림 모양 `chart_hint`.
    # 히트맵 규칙(SP ADR 0123 M2)과 먼 날짜 — 9999년의 마지막 막대는 `range.lt` 가 null, 2100년부터의
    # 기간은 「그 뒤」(`later_groups`)로 따로 센다(SP ADR 0123 F1).
    (
        """    split_by: str | None = None,
    metric: str = "count",
    metric_field: str | None = None,
    order: str = "desc",
    grain: str | None = None,""",
        """    split_by: str | None = None,
    metric: str = "count",
    metric_field: str | None = None,
    order: str | None = None,
    grain: str | None = None,""",
    ),
    (
        """      날짜 축을 **시간순**으로 볼 때).
    - `as_of`: 기준일""",
        """      날짜 축을 **시간순**으로 볼 때). 안 주면 날짜 축은 `key`, 나머지는 `desc`.
    - `as_of`: 기준일""",
    ),
    (
        """      추이」 는 `grain="month", order="key"`. 날짜 칸의 `buckets[].key` 는 그 기간의
      **시작일**이고""",
        """      추이」 는 `grain="month"`(차례는 저절로 시간순). **날짜 축 시간순은 최근 30기간**이
      남고(`recent`) 그 안의 빈 기간은 `count` 0 칸이다 — 더 앞은 기간 조건으로 좁히거나
      `next_offset` 으로(기간 수로 넘어간다). 날짜 칸의 `buckets[].key` 는 그 기간의
      **시작일**이고""",
    ),
    (
        """      `{field: <칸>, op: "gte"}` 와 `{op: "lt"}` 둘을 건다(`eq` 는 0건).
""",
        """      `{field: <칸>, op: "gte"}` 와 `{op: "lt"}` 둘을 건다(`eq` 는 0건). `lt` 가 null 이면
      끝이 열렸다(9999년의 마지막 기간) — `gte` 하나만 건다. 그럴듯한 해 뒤(2100년부터 —
      「종료 없음」 9999-12-31 · 먼 미래 오타)의 기간은 창의 끝을 정하지 않고 `later_groups` ·
      `later_count`(시작일 `later_from`)로 따로 센다 — 보려면 `gte` 를 `later_from` 으로.
""",
    ),
    (
        """      `offset + len(buckets) < groups` 면 다음 쪽이 있다. 문턱에 못 미친 막대는""",
        """      다음 쪽은 응답의 `next_offset`(null 이면 끝). 문턱에 못 미친 막대는""",
    ),
    (
        """    - `other_groups`·`other_count` 가 0 이 아니면 「그 밖에 N종류 M건」.
    - `overlap` 이 true 면 한 객체가 여러 칸에 든다(여러 값 칸, 여럿과 이어진""",
        """    - `other_groups`·`other_count` 가 0 이 아니면 「그 밖에 N종류 M건」 — `recent` 이고 첫
      쪽이면 「이전 기간 N개 M건」. `later_groups` 가 0 이 아니면 「그 뒤(2100년부터) N개
      M건」(「종료 없음」 9999-12-31 같은 값일 수 있다).
    - 그림으로 옮기면 `chart_hint`(규칙으로 정한 모양 — 날짜 축은 꺾은선, 세부 기준 값이
      여덟을 넘고 막대가 둘 이상이면 히트맵)를 따른다.
    - `overlap` 이 true 면 한 객체가 여러 칸에 든다(여러 값 칸, 여럿과 이어진""",
    ),
    (
        """        ("metric", metric),
        ("order", order),
    ]
    if split_by:""",
        """        ("metric", metric),
    ]
    if order:
        params.append(("order", order))
    if split_by:""",
    ),
    (
        """      `order` · `grain`, `objects_summary` 와 같다). 없으면 목록 뷰.
""",
        """      `order` · `grain`, `objects_summary` 와 같다). 없으면 목록 뷰. `chart` · `order` 를 안
      주면 규칙대로 담긴다 — 날짜 기준은 꺾은선 · 시간순, 세부 기준 값이 여덟을 넘고
      막대가 둘 이상이면 히트맵, 나머지는 막대 · 큰 값부터(`objects_summary` 의 `chart_hint`
      와 같다).
""",
    ),
    # 지표 추이 · 코호트의 끝(`later_count`, F1 · N9)과 기간 상한을 넘은 추이(`trimmed`, F2) ·
    # 칸 상한을 넘은 코호트 행렬(코호트의 `trimmed`, C1).
    (
        """      으로 선을 나눈다(`lines[]`).
    - `shape="cohort"`""",
        """      으로 선을 나눈다(`lines[]`). 기간이 상한(1만 기간 — 일 단위 약 27년)을 넘으면 마지막
      기록 뒤의 빈 기간부터 자르고, 그래도 넘으면 **최근 쪽만** 그리고 `truncated` 와
      `trimmed`(`shown_from` — 그린 첫 기간, `earliest` — 그리지 않은 가장 이른 기간,
      `dropped_count` — 그 앞의 기록 수)를 준다. 앞 기간은 `period_to`(=`shown_from`) ·
      `period_from` 으로 좁혀 다시 묻는다.
    - `shape="cohort"`""",
    ),
    (
        """      누적 — 「판매 후 n개월째까지의 누적 인입률」. 행마다 `denominator`(분모가 코호트로
      짝지어졌을 때 — 판매 대수).
""",
        """      누적 — 「판매 후 n개월째까지의 누적 인입률」. 행마다 `denominator`(분모가 코호트로
      짝지어졌을 때 — 판매 대수). 칸(코호트 x 경과)이 상한을 넘으면 **최근 코호트 · 앞쪽
      경과만** 싣고 `truncated` 와 `trimmed`(`cohorts_total` x `ages_total` — 자르기 전의
      칸, `dropped_count` — 싣지 않은 칸의 기록 수)를 준다. 앞선 코호트는 `cohort_to`(실은
      첫 코호트) · `cohort_from` 으로 좁혀 다시 묻고, 빈 칸 없이 셀만 보려면
      `shape="table", by=["cohort", "age"]`.
""",
    ),
    (
        """    - `period_from` · `period_to`(앞까지) · `cohort_from` · `cohort_to`: `YYYY-MM-DD`.
    - `composition`""",
        """    - `period_from` · `period_to`(앞까지) · `cohort_from` · `cohort_to`: `YYYY-MM-DD`.
      「끝 없이」 는 `period_to` 를 비운다(9999-12-31 처럼 2100년 뒤의 끝도 받는다 — 끝이
      열린 것과 같다).
    - `composition`""",
    ),
    (
        """      비었거나 못 읽어 기간이 없는 기록 수, `truncated` 는 상한에서 잘렸다는 뜻 — 좁혀서 다시.
    - `denominator.missing`""",
        """      비었거나 못 읽어 기간이 없는 기록 수, `truncated` 는 상한에서 잘렸다는 뜻 — 좁혀서 다시.
      코호트에 `trimmed` 가 있으면 「최근 코호트 N개 · 경과 M칸만」 이라고 밝히고,
      `dropped_count` 가 몇 건뿐이면 판매일 같은 코호트 날짜를 잘못 넣은 기록일 수 있다고
      함께 말한다.
    - `later_count` 가 0 이 아니면 그럴듯한 해 뒤(`later_from`, 2100년부터)의 기간 · 코호트에
      든 기록이 그만큼 있어 추이 · 행렬에 그리지 않았다 — 「종료 없음」 을 9999-12-31 로 적은
      값이나 날짜 오타일 수 있다고 함께 말한다(그 셀은 `shape="table"` 이 싣는다).
    - 추이에 `trimmed` 가 있으면 「○○부터만 그렸다 — 그 앞 기록 N건」 이라고 밝힌다. `earliest`
      가 1970-01-01 · 1900-01-01 · 0001-01-01 같은 날이고 몇 건뿐이면 날짜를 모를 때 적은
      값일 수 있다고 함께 말한다(그 셀은 `shape="table", by=["period"]` 가 싣는다).
    - `denominator.missing`""",
    ),
    # 고를 값 이름 변경 · 코드표 승격이 값이 많으면 작업으로(SP ADR 0123 G3) — 백엔드가
    # ONTOLOGY-0125 로 답하면 같은 내용의 계획 작업을 세우고 `job_apply` 를 안내한다.
    (
        """        "ontology_retype",
        "filestore_gc",""",
        """        "ontology_retype",
        "ontology_codebook",
        "filestore_gc",""",
    ),
    (
        """    `apply=False`(기본)면 몇 개가 함께 바뀌는지(`objects_with_value`)만 말한다.\"\"\"
    base = _property_owner(owner)
    if base is None:
        return {"error": f"owner 는 type · interface 중 하나입니다: {owner}"}
    return await _post(
        ctx,
        f"/api/ontology/{_seg(base)}/{_seg(slug)}/properties/{_seg(key)}/rename-option",
        {"from": from_value, "to": to_value, "apply": apply},
    )""",
        """    `apply=False`(기본)면 몇 개가 함께 바뀌는지(`objects_with_value`)만 말한다.
    값이 있는 객체가 2만 건을 넘으면(또는 타입이 아주 크면) **작업이 된다**(`apply` 와 상관없이
    계획 작업) — 돌아온 `result` 가 계획이다. 사용자 확인 뒤 `job_apply(job_id)`.\"\"\"
    base = _property_owner(owner)
    if base is None:
        return {"error": f"owner 는 type · interface 중 하나입니다: {owner}"}
    path = f"/api/ontology/{_seg(base)}/{_seg(slug)}/properties/{_seg(key)}/rename-option"
    body: dict[str, Any] = {"from": from_value, "to": to_value, "apply": apply}
    got = await _post(ctx, path, body)
    if isinstance(got, dict) and "ONTOLOGY-0125" in str(got.get("error", "")):
        # 값이 많다 — 요청 안에서 안 끝나 작업이 된다. 작업은 늘 계획부터다.
        job = await _post(ctx, f"{path}/job", {**body, "apply": False})
        return await _wait_job(ctx, job, JOB_WAIT_MAX)
    return got""",
    ),
    (
        """    사람의 판단을 받은 뒤에만 `apply=True`.\"\"\"
    return await _post(
        ctx,
        f"/api/ontology/types/{_seg(slug)}/properties/{_seg(key)}/promote",
        {
            "target_type_slug": target_type_slug,
            "new_slug": new_slug,
            "new_label": new_label,
            "nav_group_slug": nav_group_slug,
            "apply": apply,
        },
    )""",
        """    사람의 판단을 받은 뒤에만 `apply=True`. 옮길 저장값이 2만 건을 넘으면(또는 타입이 아주
    크면) **작업이 된다**(계획 작업) — 사용자 확인 뒤 `job_apply(job_id)`.\"\"\"
    path = f"/api/ontology/types/{_seg(slug)}/properties/{_seg(key)}/promote"
    body: dict[str, Any] = {
        "target_type_slug": target_type_slug,
        "new_slug": new_slug,
        "new_label": new_label,
        "nav_group_slug": nav_group_slug,
        "apply": apply,
    }
    got = await _post(ctx, path, body)
    if isinstance(got, dict) and "ONTOLOGY-0125" in str(got.get("error", "")):
        # 옮길 값이 많다 — 요청 안에서 안 끝나 작업이 된다. 작업은 늘 계획부터다.
        job = await _post(ctx, f"{path}/job", {**body, "apply": False})
        return await _wait_job(ctx, job, JOB_WAIT_MAX)
    return got""",
    ),
    # 병합만 한 판(SP ADR 0123 E3 · N10) — 무덤의 병합을 되돌릴 기록에 표시 줄로 남기자 그런 판도
    # 목록에 남는데, 되돌릴 줄이 없어 `undoable` 이 거짓이다. 그것을 「이미 되돌린 판」 ·
    # 「기록이 지워진 판」 으로 옮기지 않게 까닭 셋을 밝힌다.
    (
        """    적용한 묶음만 있다(미리 보기는 아무것도 안 바꾼다). `undoable` 이 거짓이면 되돌릴 수
    없다 — 이미 되돌렸거나 보관 기간(30일)이 지나 기록을 지웠다.\"\"\"""",
        """    적용한 묶음만 있다(미리 보기는 아무것도 안 바꾼다). `undoable` 이 거짓이면 되돌릴 수
    없다 — 까닭은 셋이고 사람에게 옮길 때 섞지 않는다:
    ① 이미 되돌렸다 — `undone_at` · `undo_note` 가 있다.
    ② 보관 기간(기본 30일)이 지나 되돌릴 기록을 지웠다 — `at` 이 그보다 오래됐다.
    ③ 삭제 표식(`tombstones`)의 병합만 한 판이다 — 코어 구독 · 허브 묶음이 흔히 그렇다.
       병합은 되돌리지 않아 되돌릴 줄이 없다(`bundle_undo` 계획을 보면 병합한 객체가 까닭과
       함께 `unchanged` 로만 선다). 「이미 되돌린 판」 · 「기록이 지워진 판」 이 아니다.\"\"\"""",
    ),
    # 객체 이력을 쪽으로(SP ADR 0123 L3) — 백엔드가 `GET .../history/page` 를 받았다. 옛 경로는
    # 쪽 상한(토큰 2,000)까지만 주므로, 도구는 쪽 경로를 부르고 **반환이 목록에서 봉투로**
    # 바뀐다(`{items, total, counts, limit, next_before}`). SP 의 같은 도구 글에서 근거(`evidence`,
    # SP ADR 0110 — 이 플랫폼에 없음) 문장은 이 판의 글에 없어 싣지 않는다.
    (
        """async def object_history(ctx: Context, type_slug: str, object_id: str) -> Any:
    \"\"\"객체의 **변경 이력** — 최근 것이 앞. 언제·누가·어느 칸을 전→후, 관계를 맺고 끊은 것.

    값 기록에는""",
        """async def object_history(
    ctx: Context,
    type_slug: str,
    object_id: str,
    limit: int = 50,
    before: str | None = None,
    kind: str = "all",
) -> Any:
    \"\"\"객체의 **변경 이력** — 최근 것이 앞. 언제·누가·어느 칸을 전→후, 관계를 맺고 끊은 것.

    **쪽으로 온다**: `{items, total, counts, limit, next_before}`. `items` 는 최근 것부터
    `limit`(기본 50, 2,000 까지)건이고, `next_before` 가 있으면 더 오래된 기록이 있다 —
    `before=<next_before>` 로 다시 부른다. 끝까지 안 읽었으면 「처음부터 그 값이었다」 고
    답하지 않는다. `counts` 는 값 기록(`object`) · 관계 기록(`relation`) 수다 — 많이 이어진
    객체(공통 부품 · 공급사)는 관계 기록이 수만 건이라, 「작년엔 무슨 값이었나」 는
    `kind="object"`(값 기록만)로, 「언제 무엇과 이어졌나」 는 `kind="relation"` 으로 넘긴다.

    값 기록에는""",
    ),
    (
        """    return await _get(ctx, f"/api/objects/{_seg(type_slug)}/{_seg(object_id)}/history")
""",
        """    params: list[tuple[str, Any]] = [("limit", limit)]
    if before:
        params.append(("before", before))
    if kind and kind != "all":
        params.append(("kind", kind))
    return await _get(
        ctx, f"/api/objects/{_seg(type_slug)}/{_seg(object_id)}/history/page", params=params
    )
""",
    ),
):
    assert text.count(old) == 1, old[:60]
    text = text.replace(old, new)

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
- **SP 판 뒤의 고침** — SP 가 이 판 뒤에 고친 것 가운데 백엔드도 받은 것: `object_update` 의
  `clear`(연도 비우기) · 고치기가 거절되면 별칭을 보내지 않음(SP ADR 0123 G12 · B6), 먼 날짜 —
  통계 막대의 끝 열린 `range.lt` · 통계의 「그 뒤」 `later_groups` · 지표의 `later_count` · 추이의
  `trimmed`(F1 · F2 · N9) · 코호트 행렬의 칸 상한 `trimmed`(C1), 목록 통계의 시간 축 — 차례를 안
  주면 날짜 축은 시간순 · 최근 30기간 · `next_offset` · `chart_hint`(SP ADR 0113 §1)와 뷰 저장의
  히트맵 규칙(SP ADR 0123 M2), 고를 값 이름 변경 · 코드표 승격이 값이 많으면 계획 작업으로
  (`ontology_codebook`, G3), `bundle_runs` 의 `undoable` 이 거짓인 까닭 셋 — 병합만 한 판(E3 · N10), `object_history` 를
  쪽으로 — 반환이 봉투 `{items, total, counts, limit, next_before}`(L3).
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
    # SP 판 뒤의 고침(위의 도구 바꿔 쓰기와 짝) — `object_update` 의 `clear` · 별칭 거절(SP ADR 0123
    # G12 · B6).
    (
        "| 객체 고치기 | `object_update` | **보낸 키만** 병합. 비우려면 `null`. 식별자 · 상태 · 유효 연도 · 별칭도 |",
        '| 객체 고치기 | `object_update` | **보낸 키만** 병합. 비우려면 `null`. 식별자 · 상태 · 유효 연도 · 별칭도 — 유효 연도를 비우려면 `clear=["valid_to_year"]` |',
    ),
    (
        "- `object_update(type_slug, object_id, properties=)` — **보낸 키만** 병합한다.\n  값을 비우려면 그 키에 `null`. 통째로 덮지 않는다.\n",
        "- `object_update(type_slug, object_id, properties=)` — **보낸 키만** 병합한다.\n"
        "  값을 비우려면 그 키에 `null`. 통째로 덮지 않는다. 유효 연도(`valid_from_year` · `valid_to_year`)는\n"
        '  인자의 `null` 이 「안 보냄」 이라, 비우려면 `clear=["valid_to_year"]` 처럼 이름을 적는다(단종을\n'
        "  취소해 「지금도 유효」 로). `aliases=` 를 다른 칸과 함께 주면 다른 칸을\n"
        "  저장한 **뒤에** 별칭을 저장한다 — 다른 칸이 거절되면 별칭도 안 바뀐다. 다른 칸은 저장됐는데\n"
        "  별칭만 거절되면 답의 `error` 곁에 `saved`(이미 저장된 객체)가 온다 — 「다른 칸은 저장됐고 별칭만\n"
        "  거절됐다」 고 전하고 별칭만 다시 보낸다.\n",
    ),
    (
        '- **자주검증 회의 표(`jajuverify`)는 온톨로지가 아니다**(ADR 0044 — 먼저 독립된 표). `objects_*` 로 안\n  보인다 — 읽고 쓰는 길 전부가 `get_guide(topic="jajuverify")` 에 있다.\n',
        "",
    ),
    # SP 판 뒤의 고침 — 고를 값 이름 변경 · 승격이 값이 많으면 작업으로(SP ADR 0123 G3).
    (
        "- `ontology_promote(slug, key, new_slug=, new_label=)` — 고를 값을 코드표(참조 타입)로. 값 이전은\n"
        "  스냅샷이 못 되돌린다.\n",
        "- `ontology_promote(slug, key, new_slug=, new_label=)` — 고를 값을 코드표(참조 타입)로. 값 이전은\n"
        "  스냅샷이 못 되돌린다.\n"
        "  - 둘 다 바꿀 저장값이 **2만 건을 넘으면 작업이 된다** — 도구가 계획 작업을 돌려준다(`apply=True`\n"
        "    로 불러도 계획부터). 사용자 확인 뒤 `task_apply(job_id)`. 그 사이 무엇을 무엇으로 바꾸는지 ·\n"
        "    막는 것이 달라지면 적용이 `JOBS-0020` 으로 멈춘다 — 다시 계획을 본다.\n",
    ),
    # SP 판 뒤의 고침 — 목록 통계의 시간 축(SP ADR 0113 §1)과 「그 뒤」(`later_groups`, SP ADR 0123 F1).
    (
        '- `order="asc"` 는 「가장 낮은 것」 을 찾을 때. **「월별 추이」 는 `grain="month", order="key"`** —\n'
        '  `grain`(`day`·`week`·`month`·`quarter`·`year`)이 날짜 축을 그 단위로 묶고, `order="key"` 가\n'
        "  시간순으로 세운다. 날짜 칸의 `buckets[].key` 는 기간의 **시작일**, `range` 가 `{gte, lt}` 다.\n",
        '- `order="asc"` 는 「가장 낮은 것」 을 찾을 때. **「월별 추이」 는 `grain="month"`** —\n'
        "  `grain`(`day`·`week`·`month`·`quarter`·`year`)이 날짜 축을 그 단위로 묶고, 차례를 안 주면 날짜\n"
        "  축은 시간순(`key`)이다. 날짜 칸의 `buckets[].key` 는 기간의 **시작일**, `range` 가 `{gte, lt}` 다.\n"
        "- **날짜 축 시간순은 최근 30기간**(`recent`)이다 — 그 안의 빈 기간은 `count` 0 칸으로 서고, 더 앞\n"
        "  기간은 「그 밖에(이전 기간)」 로 접힌다. 더 앞이 필요하면 **기간 조건**(`gte` · `lt`)으로 좁히거나\n"
        "  응답의 `next_offset` 으로 다음 쪽을 받는다(`offset + len(buckets)` 로 셈하지 않는다 — 빈 기간도\n"
        "  칸이다). 그림으로 옮기면 `chart_hint`(날짜 축은 꺾은선)를 따른다.\n"
        "- 2100년부터의 기간(「종료 없음」 9999-12-31 · 먼 미래 오타)은 창의 끝을 정하지 않고 `later_groups` ·\n"
        "  `later_count` 로 따로 센다 — 「그 뒤(2100년부터) N개 M건」 으로 옮기고, 보려면 `gte` 를 `later_from`\n"
        "  으로 건다.\n",
    ),
    (
        'grain="month", order="key")`, `group_by="properties.ra_workspace"`.',
        'grain="month")`, `group_by="properties.ra_workspace"`.',
    ),
    # SP 판 뒤의 고침 — 먼 날짜(SP ADR 0123 F1 · F2 · N9) · 코호트 칸 상한(코호트의 `trimmed`, C1).
    (
        '  `{field, op: "gte", value: range.gte}` 와 `{op: "lt", value: range.lt}` 둘(`eq` 는 0건).\n',
        '  `{field, op: "gte", value: range.gte}` 와 `{op: "lt", value: range.lt}` 둘(`eq` 는 0건).\n'
        "  `range.lt` 가 null 이면 끝이 열린 기간(9999년의 마지막 기간)이라 `gte` 하나만 건다.\n",
    ),
    (
        "- `unbucketed` — 시간 칸이 비었거나 못 읽어 기간이 없는 기록 수. `truncated` — 상한에서 잘렸다. 좁혀서 다시.\n",
        "- `unbucketed` — 시간 칸이 비었거나 못 읽어 기간이 없는 기록 수. `truncated` — 상한에서 잘렸다. 좁혀서 다시.\n"
        "  코호트 행렬은 칸(코호트 x 경과)이 상한을 넘으면 **최근 코호트 · 앞쪽 경과만** 싣고 `trimmed` 를 준다 —\n"
        "  `cohorts_total` x `ages_total` 이 자르기 전의 칸, `dropped_count` 가 싣지 않은 칸의 기록 수다. 「전부」 로\n"
        "  말하지 않고, 앞선 코호트는 `cohort_to`(실은 첫 코호트) · `cohort_from` 으로 좁혀 다시 묻는다. 빈 칸을\n"
        '  채우지 않고 셀만 보려면(아주 긴 경과의 셀 하나) `shape="table", by=["cohort", "age"]`.\n'
        "  `dropped_count` 가 몇 건뿐이면 판매일 같은 코호트 날짜를 잘못 넣은 기록(1900-01-01)일 수 있다고 함께 말한다.\n"
        "- `later_count` — 2100년부터의 기간(추이) · 코호트(행렬)에 든 기록 수로, 그리지 않았다. 「종료 없음」 을\n"
        "  9999-12-31 로 적은 값이나 날짜 오타일 수 있다고 함께 말한다. 「끝 없이」 는 `period_to` 를 비운다(2100년\n"
        "  뒤의 끝 — `period_to=9999-12-31` — 은 끝이 열린 것과 같다).\n"
        "- 추이의 `trimmed` — 기간이 상한(1만 기간 — 일 단위 약 27년, 주 단위 약 192년)을 넘어 **최근 쪽만**\n"
        "  그렸다(`truncated` 도 true). 자를 때는 마지막 기록 뒤의 빈 기간부터 자르므로 요청한 끝이 멀다고 기록이\n"
        "  빠지지는 않는다. `shown_from` 이 그린 첫 기간, `dropped_count` 가 그 앞의 기록 수, `earliest` 가 그\n"
        "  가운데 가장 이른 기간이다. 「○○부터만 그렸다 — 그 앞 기록 N건」 으로 옮기고, `earliest` 가 1970-01-01 ·\n"
        "  1900-01-01 · 0001-01-01 같은 날이고 몇 건뿐이면 날짜를 모를 때 적은 값일 수 있다고 함께 말한다. 앞 기간은\n"
        "  `period_to`(=`shown_from`) · `period_from` 으로 좁혀 다시 묻는다. 분석은 같은 내용이 `caveats` 의\n"
        "  `earlier_excluded` 로 온다.\n",
    ),
    # SP 판 뒤의 고침(위의 도구 바꿔 쓰기와 짝) — 병합만 한 판의 `undoable`(SP ADR 0123 E3 · N10).
    (
        "- `bundle_runs(limit=)` — 넣은 판들(적용한 것만). `undoable` 이 거짓이면 이미 되돌렸거나\n"
        "  보관 기간(30일)이 지난 것이다.\n",
        "- `bundle_runs(limit=)` — 넣은 판들(적용한 것만). `undoable` 이 거짓인 까닭은 셋이다 — 이미\n"
        "  되돌렸다(`undone_at` 이 있다), 보관 기간(기본 30일)이 지나 되돌릴 기록을 지웠다, 삭제\n"
        "  표식(`tombstones`)의 병합만 한 판이다(코어 구독 · 허브 묶음 — 병합은 되돌리지 않아 되돌릴\n"
        "  줄이 없다). 셋째를 「이미 되돌린 판」 · 「기록이 지워진 판」 으로 옮기지 않는다.\n",
    ),
    # SP 판 뒤의 고침(위의 도구 바꿔 쓰기와 짝) — 객체 이력을 쪽으로(SP ADR 0123 L3).
    (
        "`snapshot` 이 그 시점의 값 전체다. 되돌리기는 `object_restore(entry_id)` — 그 `snapshot` 을\n"
        "사람에게 보이고 그가 고른 시점으로만.\n",
        "`snapshot` 이 그 시점의 값 전체다. 되돌리기는 `object_restore(entry_id)` — 그 `snapshot` 을\n"
        "사람에게 보이고 그가 고른 시점으로만. **쪽으로 온다** — `items` 는 최근 것부터 `limit`(기본\n"
        "50)건, `next_before` 가 있으면 `before=<next_before>` 로 더 오래된 쪽을 읽는다(끝까지 안 읽고\n"
        "「처음부터 그 값」 이라 하지 않는다). `counts` 가 값 기록 · 관계 기록 수다 — 관계가 수만 건인\n"
        '객체는 `kind="object"`(값 기록만) · `kind="relation"` 으로 따로 넘긴다.\n',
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
    # SP 판 뒤의 고침(ADR 0123 L3) — `object_history` 가 쪽 봉투로 온다.
    (
        """    history = bot.call(server.object_history, slug, small["id"])
    assert history[0]["kind"] == "object" and "properties.power" in history[0]["changes"]
""",
        """    history = bot.call(server.object_history, slug, small["id"])
    first = history["items"][0]
    assert first["kind"] == "object" and "properties.power" in first["changes"]
    # 쪽으로 온다 — 수가 먼저 오고, 더 오래된 기록은 `next_before` 로 넘긴다.
    assert history["total"] == 2 and history["counts"] == {"object": 2, "relation": 0}
    page = bot.call(server.object_history, slug, small["id"], limit=1, kind="object")
    assert len(page["items"]) == 1 and page["next_before"] == page["items"][0]["id"]
    older = bot.call(server.object_history, slug, small["id"], before=page["next_before"])
    assert [one["action"] for one in older["items"]] == ["object.create"]
    assert older["next_before"] is None
""",
    ),
    (
        """    first = bot.call(server.object_history, kind, bolt["id"])[-1]
""",
        """    first = bot.call(server.object_history, kind, bolt["id"])["items"][-1]
""",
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
