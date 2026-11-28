"""선의 트리거 글(`objects/effectivity.py` · `objects/pinning.py`) — 시험이 스키마를 세울 때
거는 모델 쪽 DDL.

운영이 마이그레이션으로 거는 사본과 같은 글인지는 `tests/api/test_migration_copy.py` 가 본다
(SimEngBay 는 SP 의 마지막 판을 `0015_sp_ontology` 한 번에 들였다 — SP 의 0086 · 0088 과 견주던
시험은 그것으로 바꿨다).
"""

from __future__ import annotations

from app.modules.objects import effectivity, pinning


def test_트리거_글에_퍼센트가_없다() -> None:
    """시험은 `exec_driver_sql` 로 건다 — 드라이버가 글의 퍼센트를 자리표로 읽어 스키마를 못
    세웠다(2026-10-30). 메시지는 이어 붙인다."""
    for sql in (
        effectivity.FUNCTIONS,
        effectivity.TRIGGERS,
        pinning.FUNCTIONS,
        pinning.TRIGGERS,
    ):
        assert "%" not in sql
