"""운영 기본 — 뜻으로 찾기 · 리랭커를 **끈** 설치의 길(ADR 0015).

`tests/conftest.py` 는 SP 에서 옮긴 시험을 위해 둘을 켠다. 이 파일은 운영 기본(둘 다 off)으로
되돌려, 운영 서버가 실제로 지나는 길이 **오류 없이** 도는지 본다 — 찾기는 글자로만 찾고, 정의
미리 보기는 이름으로만 견주며, 계산 작업은 쌓이지 않고, 서버 화면 · MCP 는 「끔」 이라 말한다.
그리고 Ollama · 리랭커에는 **한 번도 닿지 않는다.**
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.modules.jobs.models import Job
from app.modules.ontology import similar
from app.modules.semantic import services as semantic
from app.shared import embedding, rerank
from tests.api.conftest import Signed
from tests.api.test_mcp_ontology_tools import Bot, bot, server  # noqa: F401 — 픽스처
from tests.api.test_ontology import _make_object, _make_type


@pytest.fixture(autouse=True)
def operating_default(monkeypatch: pytest.MonkeyPatch) -> Iterator[list[str]]:
    """둘 다 끈다 — 그리고 닿으면 적는다(닿으면 안 된다)."""
    asked: list[str] = []

    def record(request: httpx.Request) -> httpx.Response:
        asked.append(str(request.url))
        return httpx.Response(500)

    monkeypatch.setattr(get_settings(), "embedding_backend", "off")
    monkeypatch.setattr(get_settings(), "rerank_backend", "off")
    monkeypatch.setattr(embedding, "transport", httpx.MockTransport(record))
    monkeypatch.setattr(rerank, "transport", httpx.MockTransport(record))
    similar.forget()
    yield asked
    similar.forget()
    assert asked == [], f"끈 설치가 Ollama · 리랭커에 닿았습니다: {asked}"


def _tag() -> str:
    return uuid.uuid4().hex[:10]


def test_찾기는_뜻을_물어도_글자로_찾고_끔이라_말한다(
    client: TestClient, admin: Signed
) -> None:
    label = f"냉각 팬 {_tag()}"
    kind = _make_type(client, admin, label=f"부품 {_tag()}")
    made = _make_object(client, admin, kind, label=label)
    got = client.get(
        "/api/search", params={"q": label, "meaning": "true"}, headers=admin.headers
    )
    assert got.status_code == 200, got.text
    body = got.json()
    assert body["meaning_state"] == "off"
    assert made["id"] in [one["id"] for one in body["items"]]


def test_정의_미리_보기는_이름으로만_견주고_끔이라_말한다(
    client: TestClient, admin: Signed
) -> None:
    """뜻으로 못 견준 것은 「이름으로만 비교했습니다」(못 계산함)가 아니라 「끔」 이다 — 경고로
    쌓지 않는다. 이름이 같은 것은 그대로 말한다."""
    label = f"냉각수 펌프 {_tag()}"
    had = _make_type(client, admin, label=label)
    got = client.post(
        "/api/ontology/import",
        json={"types": [{"slug": f"pump_{_tag()}", "label": label}]},
        headers=admin.headers,
    )
    assert got.status_code == 200, got.text
    body = got.json()
    assert body["similar_meaning"] == "off"
    assert not any("이름으로만 비교했습니다" in one for one in body["warnings"])
    assert any(near["slug"] == had for one in body["similar"] for near in one["near"])


def test_뜻으로_찾기_대상을_켜도_계산_작업이_쌓이지_않는다(
    client: TestClient, admin: Signed, db: Session
) -> None:
    """Ollama 가 없는 서버에서 계산을 넣으면 그 작업이 「비활성입니다」 로 실패해 쌓였다(대상
    켜기 · 「지금 다시 맞추기」 마다, 2026-11-29 이 시험이 찾았다) — 끈 설치는 넣지 않는다."""
    kind = _make_type(client, admin, label=f"부품 {_tag()}")
    _make_object(client, admin, kind, label=f"볼트 {_tag()}")

    def count() -> int:
        db.expire_all()
        return len(db.scalars(select(Job.id).where(Job.kind == semantic.SYNC_KIND)).all())

    before = count()
    put = client.put(
        "/api/semantic/targets",
        json={"targets": [{"type_slug": kind, "fields": None}]},
        headers=admin.headers,
    )
    assert put.status_code == 200, put.text
    again = client.post("/api/semantic/sync", headers=admin.headers)
    assert again.status_code == 200, again.text
    assert count() == before
    assert semantic.schedule(db) is None


def test_서버_화면은_뜻으로_찾기와_리랭커를_끔이라_말한다(
    client: TestClient, admin: Signed
) -> None:
    got = client.get("/api/server/status", headers=admin.headers)
    assert got.status_code == 200, got.text
    body = got.json()
    assert body["embedding"]["state"] == "off" and body["embedding"]["problem"] is None
    if body.get("rerank") is not None:
        assert body["rerank"]["state"] == "off" and body["rerank"].get("problem") is None


def test_MCP_찾기_도구도_끔이라_말하고_오류가_없다(
    client: TestClient,
    admin: Signed,
    bot: Bot,  # noqa: F811 — 픽스처
) -> None:
    label = f"송풍기 {_tag()}"
    kind = _make_type(client, admin, label=f"부품 {_tag()}")
    made = _make_object(client, admin, kind, label=label)
    found = bot.call(server.search, label, meaning=True)
    assert found["meaning_state"] == "off"
    assert made["id"] in [one["id"] for one in found["items"]]
