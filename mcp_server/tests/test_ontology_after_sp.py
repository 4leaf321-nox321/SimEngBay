"""SP 판(v0.4.111) 뒤에 들인 온톨로지 도구의 고침 — `port_from_sp.py` 의 「SP 판 뒤의
고침」 바꿔 쓰기가 만든 것을 본다. 옮긴 시험(`test_ontology_sp.py`)은 그 판의 SP 시험이라
이 고침을 모른다 — SP 판을 올려 그 고침이 SP 의 글에 들어오면 이 시험도 그쪽 시험으로
옮긴다.
"""

from __future__ import annotations

import asyncio
import json

import httpx
import ontology
from test_ontology_sp import _ctx, _serve


def test_객체_연도는_clear_로_비우고_같은_칸을_값으로_주면서_비우면_보내기_전에_거절한다() -> (
    None
):
    """연도 인자의 None 은 「안 보냄」 이다 — 비울 연도는 `clear` 에 이름으로 적어 null 로
    싣는다(SP ADR 0123 G12). 모르는 이름 · 값과 함께 비우기는 보내기 전에 거절한다."""
    seen = _serve(lambda _r: httpx.Response(200, json={"id": "o1"}))
    ctx = _ctx("Bearer t")
    asyncio.run(ontology.object_update(ctx, "part", "o1", clear=["valid_to_year"]))
    assert json.loads(seen[-1].content) == {"valid_to_year": None}
    bad = asyncio.run(ontology.object_update(ctx, "part", "o1", clear=["label"]))
    assert "clear 에는" in bad["error"]
    both = asyncio.run(
        ontology.object_update(ctx, "part", "o1", valid_to_year=2030, clear=["valid_to_year"])
    )
    assert "비울 수 없다" in both["error"] and len(seen) == 1


def test_객체_고치기가_거절되면_별칭을_보내지_않고_그_거절을_돌려준다() -> None:
    """예전에는 409(OBJECTS-0162)를 받고도 별칭을 보내, 그 답(옛 값의 객체)이 거절을 덮어
    AI 는 「고쳤다」 고 말했다(SP ADR 0123 B6). 다른 칸은 저장되고 별칭만 거절되면 저장된
    객체를 `saved` 로 함께 싣는다."""
    ctx = _ctx("Bearer t")
    rejected = {"error": {"code": "OBJECTS-0162", "message": "그 사이 바뀌었습니다"}}
    seen = _serve(lambda _r: httpx.Response(409, json=rejected))
    got = asyncio.run(
        ontology.object_update(ctx, "part", "o1", label="볼트", aliases=["앵커"])
    )
    assert [one.method for one in seen] == ["PATCH"] and "OBJECTS-0162" in got["error"]

    def answer(request: httpx.Request) -> httpx.Response:
        if request.method == "PATCH":
            return httpx.Response(200, json={"id": "o1", "label": "볼트"})
        return httpx.Response(
            422, json={"error": {"code": "OBJECTS-0080", "message": "다른 객체가 씁니다"}}
        )

    seen = _serve(answer)
    got = asyncio.run(
        ontology.object_update(ctx, "part", "o1", label="볼트", aliases=["앵커"])
    )
    assert [one.method for one in seen] == ["PATCH", "PUT"]
    assert "OBJECTS-0080" in got["error"] and got["saved"]["label"] == "볼트", got
    assert "별칭만 거절" in got["note"]

    # 별칭만 보내면 고치기 없이 그 답 그대로 — 저장된 칸이 없으니 `saved` 도 없다.
    seen = _serve(answer)
    got = asyncio.run(ontology.object_update(ctx, "part", "o1", aliases=["앵커"]))
    assert [one.method for one in seen] == ["PUT"] and "saved" not in got


def test_고를_값_이름_변경과_승격은_값이_많으면_작업이_된다() -> None:
    """값이 많은 타입의 고를 값 이름 변경 · 승격은 서버가 ONTOLOGY-0125 로 작업을 가리킨다
    (SP ADR 0123 G3). 도구는 계획 작업을 만들어 기다리고, 적용은 사람 확인 뒤 `task_apply`."""
    ctx = _ctx("Bearer t")
    seen = _serve(lambda _r: httpx.Response(200, json={"applied": False, "errors": []}))
    asyncio.run(ontology.ontology_rename_option(ctx, "part", "grade", "A", "AA"))
    assert seen[-1].url.path == "/api/ontology/types/part/properties/grade/rename-option"
    assert json.loads(seen[-1].content) == {"from": "A", "to": "AA", "apply": False}

    def big(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith(("/rename-option", "/promote")):
            return httpx.Response(
                409,
                json={"error": {"code": "SEB-ONTOLOGY-0125", "message": "작업으로"}},
            )
        if request.url.path.endswith("/job"):
            return httpx.Response(202, json={"id": "j3", "status": "queued"})
        return httpx.Response(
            200,
            json={
                "id": "j3",
                "kind": "ontology_codebook",
                "status": "done",
                "result": {"applied": False, "errors": [], "ok": True},
            },
        )

    seen = _serve(big)
    got = asyncio.run(
        ontology.ontology_rename_option(
            ctx, "site", "grade", "A", "AA", owner="interface", apply=True
        )
    )
    job = next(one for one in seen if one.url.path.endswith("/job"))
    assert job.url.path == "/api/ontology/interfaces/site/properties/grade/rename-option/job"
    assert json.loads(job.content) == {"from": "A", "to": "AA", "apply": False}, (
        "작업은 늘 계획부터다"
    )
    assert got["job_id"] == "j3"
    assert "task_apply" in got["next"], "적용은 사람 확인 뒤 task_apply"

    seen = _serve(big)
    got = asyncio.run(
        ontology.ontology_promote(ctx, "part", "grade", new_slug="g", apply=True)
    )
    job = next(one for one in seen if one.url.path.endswith("/job"))
    assert job.url.path == "/api/ontology/types/part/properties/grade/promote/job"
    assert json.loads(job.content)["apply"] is False
    assert json.loads(job.content)["new_slug"] == "g"
    assert got["job_id"] == "j3"
