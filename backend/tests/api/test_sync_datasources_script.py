"""타이머가 부르는 `scripts/sync_datasources.py` 의 기록 한 줄 — **실제로 무엇이 도나.**

코어 구독의 소스는 `services.due` 가 고르지 않는다 — 차례 작업이 구독을 확인한 뒤 함께 돌린다.
넣은 목록만 찍던 때는 구독만 있는 서버의 타이머 기록이 늘 「이 순서로 돕니다: (없음)」 이었다 —
실제로는 그 구독의 소스 다섯이 돌았는데(2026-12-12 (h) 실측, SP 개발 허브).
"""

from __future__ import annotations

import importlib.util
import sys
import uuid
from pathlib import Path
from types import ModuleType
from typing import Any

from sqlalchemy.orm import Session

from app.modules.datasources.models import CoreSubscription, DataSource
from app.modules.ontology.models import ObjectType

BACKEND = Path(__file__).resolve().parents[2]


def _script() -> ModuleType:
    spec = importlib.util.spec_from_file_location(
        "sync_datasources_script", BACKEND / "scripts" / "sync_datasources.py"
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def test_구독의_소스도_도는_차례에_찍는다(db: Session) -> None:
    script = _script()
    tag = uuid.uuid4().hex[:8]
    kind = ObjectType(id=uuid.uuid4(), slug=f"part_{tag}", label="부품")
    row = CoreSubscription(
        base_url=f"http://hub-{tag}.local/api", source_name="hub", interval_minutes=0
    )
    db.add_all([kind, row])
    db.flush()

    def source(slug: str, **more: Any) -> DataSource:
        return DataSource(
            slug=slug, name=slug, kind="sp_core", entity_set=slug, type_id=kind.id, **more
        )

    owned = source(f"a_{tag}_core", subscription_id=row.id)
    paused = source(f"b_{tag}_core", subscription_id=row.id, is_active=False)
    alone = source(f"c_{tag}_plm")
    db.add_all([owned, paused, alone])
    db.flush()
    try:
        order = script.round_order(db, [alone], [str(row.id)])
        # 비활성 소스는 구독의 것이어도 안 돈다 — `jobs/kinds._active_sources` 와 같다.
        assert order == ([f"a_{tag}_core", f"c_{tag}_plm"], 1)
        assert script.round_text("j1", order, checks=1) == (
            f"작업 j1 넣음 — 코어 구독 1개를 확인한 뒤 이 순서로 돕니다: "
            f"a_{tag}_core → c_{tag}_plm (그중 구독의 소스 1개)"
        )
        # 넣은 목록에 이미 있는 구독의 소스는 두 번 찍지 않는다.
        assert script.round_order(db, [owned], [str(row.id)]) == ([f"a_{tag}_core"], 0)
    finally:
        db.rollback()


def test_구독의_소스가_아직_없으면_없다고_하지_않고_확인이_정한다고_말한다() -> None:
    script = _script()
    # 막 만든 구독 — 소스는 첫 확인이 허브에 맞춰 만든다.
    assert script.round_text("j2", ([], 0), checks=1) == (
        "작업 j2 넣음 — 코어 구독 1개를 확인한 뒤 이 순서로 돕니다: "
        "구독의 소스가 아직 없어 확인이 정합니다"
    )
    # 구독 없이 소스만 — 예전 모양 그대로.
    assert script.round_text("j3", (["x", "y"], 0), checks=0) == (
        "작업 j3 넣음 — 이 순서로 돕니다: x → y"
    )
