"""알림 칸에 맞추기 — **넘친 한 통이 그 일까지 되돌리지 않는다**(SP ADR 0123 F3 · F8).

알림 제목은 200자, 링크는 300자 칸이다. 객체 이름 · 글 제목 · 작업 이름은 저마다 200자까지라
말을 붙이면 칸을 넘는다. 넘친 한 통은 DB 가 거절하고 그러면 같은 트랜잭션의 일(댓글
작성)과 함께 모은 다른 알림까지 사라졌다. 그래서 알림을 저장하는 한 곳
(`notifications.notify`)이 맞춘다:

- 제목은 넘치면 **가운데를** 「…」 로 줄인다 — 우리말 제목은 끝이 무슨 일인지 말한다.
- 링크는 **자르지 않는다**(잘린 주소는 깨진다) — 같은 화면의 주소로, 그것도 넘치면 링크 없이.
- 「이름 — 무슨 일」 제목(지켜보기 · 관계)은 이름을 먼저 줄인다(`titled`).

SP 5ebbc1e 의 시험 가운데 SimEngBay 에 있는 길만 옮겼다(행동 · 눈여겨볼 것의 알림 받기는 이
플랫폼에 없다). 게시판 댓글은 `test_board.py`, 지켜보기는 `test_watches.py` 에 있다.
"""

from __future__ import annotations

import uuid

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app.modules.notifications import services as notifications
from app.modules.notifications.models import Notification
from tests.api.conftest import Signed


def test_제목은_넘치면_가운데를_줄이고_링크는_자르지_않는다() -> None:
    short = "가입이 승인되었습니다"
    assert notifications.fit_title(short) == short
    exact = "가" * notifications.TITLE_MAX
    assert notifications.fit_title(exact) == exact

    long = "홍길동 님이 「" + "나" * 250 + "」 에 댓글을 작성했습니다"
    fitted = notifications.fit_title(long)
    assert len(fitted) == notifications.TITLE_MAX
    assert fitted.startswith("홍길동 님이 「나") and fitted.endswith(
        "나」 에 댓글을 작성했습니다"
    )
    assert "…" in fitted

    assert notifications.fit_link(None) is None
    near = "/o/part/" + "x" * (notifications.LINK_MAX - len("/o/part/"))
    assert notifications.fit_link(near) == near
    # 거르기 값을 다 실은 분석 링크 — 같은 화면의 주소로.
    analysis = "/metrics/svc_rate?tab=analysis&d.symptom=" + "%EB%94%94" * 40
    assert notifications.fit_link(analysis) == "/metrics/svc_rate"
    # 주소 자체가 넘치면 링크 없이(잘린 주소보다 낫다).
    assert notifications.fit_link("/o/" + "y" * 400) is None


def test_이름_무슨_일_제목은_이름을_먼저_줄인다() -> None:
    assert notifications.titled("볼트", "값이 수정됐습니다") == "볼트 — 값이 수정됐습니다"
    name = "회" * 195
    title = notifications.titled(name, "값이 수정됐습니다")
    assert len(title) == notifications.TITLE_MAX
    assert title.startswith("회" * 150) and title.endswith("회… — 값이 수정됐습니다")
    # 무슨 일까지 길면 이름은 조금만 남기고 칸에 맞춘다.
    both = notifications.titled(name, "「" + "행" * 200 + "」 실행")
    assert len(both) == notifications.TITLE_MAX
    assert both.startswith("회" * (notifications.NAME_MIN - 1) + "… — 「행")
    assert both.endswith("행」 실행")


def test_이름이_긴_웹훅의_알림도_같은_알림이면_한_번만_간다(
    db: Session, admin: Signed
) -> None:
    """「같은 알림」 은 저장된 제목 · 링크로 견준다 — 칸에 맞춰 줄인 제목과 원래 제목을
    견주면 한 번도 같지 않아, 받는 쪽이 죽은 동안 1분마다 다시 쌓인다."""
    title = f"웹훅 「{'수' * 200}」 보내기를 포기했습니다"
    link = f"/admin/webhooks?hook={uuid.uuid4()}"
    kind = notifications.WEBHOOK_FAILED
    try:
        assert notifications.notify_system_admins_once(db, kind=kind, title=title, link=link)
        db.commit()
        stored = notifications.fit_title(title)
        sent = db.scalar(
            select(func.count()).select_from(Notification).where(Notification.link == link)
        )
        assert sent and sent >= 1
        assert set(
            db.scalars(select(Notification.title).where(Notification.link == link))
        ) == {stored}
        assert not notifications.notify_system_admins_once(
            db, kind=kind, title=title, link=link
        )
    finally:
        db.rollback()
        db.execute(delete(Notification).where(Notification.link == link))
        db.commit()
