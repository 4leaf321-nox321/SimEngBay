"""변경 이벤트는 **진짜 커밋 뒤에만** 나간다 — 세이브포인트를 놓거나 거두는 것은 커밋도 전체
롤백도 아니다(`shared/events.py`)."""

from __future__ import annotations

import uuid
from collections.abc import Iterator

import pytest

from app.database import SessionLocal
from app.shared import events


def _event(action: str) -> events.ChangeEvent:
    return events.ChangeEvent(
        action=action,
        target_table="objects",
        target_id=uuid.uuid4(),
        target_label=action,
        workspace_id=None,
        actor_id=None,
        actor_label="시험",
        actor_client=None,
        actor_token=None,
    )


@pytest.fixture
def heard() -> Iterator[list[str]]:
    """들은 이벤트의 이름 — 들은 차례로."""
    actions: list[str] = []

    def listen(staged: list[events.ChangeEvent]) -> None:
        actions.extend(one.action for one in staged)

    events.register_listener(listen)
    try:
        yield actions
    finally:
        events._listeners.remove(listen)


def test_세이브포인트를_놓아도_바깥이_커밋될_때_내보낸다(heard: list[str]) -> None:
    with SessionLocal() as db:
        events.stage(db, _event("앞"))
        with db.begin_nested():
            events.stage(db, _event("안"))
        assert heard == []
        db.commit()
        assert heard == ["앞", "안"]


def test_세이브포인트를_놓은_뒤_바깥이_롤백되면_안_내보낸다(heard: list[str]) -> None:
    with SessionLocal() as db:
        with db.begin_nested():
            events.stage(db, _event("안"))
        db.rollback()
        db.commit()
        assert heard == []


def test_세이브포인트를_거두면_그_안에서_적은_것만_버린다(heard: list[str]) -> None:
    with SessionLocal() as db:
        events.stage(db, _event("앞"))
        outer = db.begin_nested()
        events.stage(db, _event("바깥 세이브포인트"))
        inner = db.begin_nested()
        events.stage(db, _event("거둘 것"))
        inner.rollback()
        outer.commit()
        events.stage(db, _event("뒤"))
        db.commit()
        assert heard == ["앞", "바깥 세이브포인트", "뒤"]


def test_모아_두는_세션도_세이브포인트를_거두면_그_안의_것만_버린다(heard: list[str]) -> None:
    with SessionLocal() as db:
        events.hold(db)
        events.stage(db, _event("앞"))
        inner = db.begin_nested()
        events.stage(db, _event("거둘 것"))
        inner.rollback()
        db.commit()
        assert heard == []
        events.release(db)
        assert heard == ["앞"]
