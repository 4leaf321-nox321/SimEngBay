"""운영 기본값 — 이 플랫폼이 SP 에서 들였지만 **기본으로 끈** 것(ADR 0015).

시험 환경(`tests/conftest.py`)은 SP 에서 옮긴 시험을 위해 뜻으로 찾기 · 리랭커를 켠다 — 그래서
기본값은 환경이 아니라 설정 클래스의 정의에서 본다.
"""

from __future__ import annotations

from app.config import Settings


def test_뜻으로_찾기와_리랭커는_기본으로_끈다() -> None:
    """Ollama · 리랭커가 없는 운영 서버에서 켜 두면 검색 · 비슷한 정의 알리기 · 작업이 부를
    때마다 닿기를 시도하고, 서버 화면의 「뜻으로 찾기」 가 「문제」 로 보인다 — 배포는 그 둘을
    깔지 않는다."""
    fields = Settings.model_fields
    assert fields["embedding_backend"].default == "off"
    assert fields["rerank_backend"].default == "off"
    assert fields["graphdb_url"].default == ""


def test_옛_온톨로지_수신_설정은_없다() -> None:
    """0015 와 함께 걷었다 — 코어 구독은 화면에서. 운영 .env 에 남아 있어도 읽지 않는다."""
    fields = Settings.model_fields
    for name in ("ontology_source_url", "ontology_source_token", "ontology_sync_minutes"):
        assert name not in fields, name
    assert Settings.model_config.get("extra") == "ignore"
