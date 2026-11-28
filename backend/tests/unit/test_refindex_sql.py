"""참조 색인 트리거 글(`objects/refindex.py`) — 시험이 스키마를 세울 때 거는 모델 쪽 DDL.

운영이 마이그레이션으로 거는 사본과 같은 글인지는 `tests/api/test_migration_copy.py` 가 본다
(SimEngBay 는 SP 의 마지막 판을 `0015_sp_ontology` 한 번에 들였다 — SP 의 0049 · 0075 와 견주던
시험, 0075 를 되돌리면 0049 인가 보던 시험은 그것으로 바꿨다. 되돌릴 옛 판이 없다).
"""

from __future__ import annotations

from app.modules.objects import refindex


def test_큰_문장은_그때_계획하고_작은_문장은_정적_SQL_이다() -> None:
    """두 갈래가 **같은 SQL** 을 돈다 — 한쪽만 고치면 크기에 따라 결과가 갈린다."""
    body = refindex.UPDATED_FUNCTION
    # plpgsql 의 갈래(줄 하나짜리 `ELSE`) — SQL 안의 `CASE … ELSE` 와 섞이지 않게 줄로 찾는다.
    dynamic = body[body.index("EXECUTE $sql$") : body.index("\n    ELSE\n")]
    static = body[body.index("\n    ELSE\n") : body.index("\n    END IF;")]
    for part in (dynamic, static):
        assert refindex._UPDATE_DELETE in part
        assert refindex._UPDATE_INSERT in part
    assert f"> {refindex.PLAN_EACH_ABOVE} THEN" in body
