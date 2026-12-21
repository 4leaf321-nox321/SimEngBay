"""로그인 시도 제한(`login_throttles`) — 입력한 아이디마다 센다(SP ADR 0123 B2 · B8).

로그인 실패를 계정 행(`users.failed_logins`)에 세고 그 요청의 스레드를 재워(2~30초) 늦추던 것을,
입력한 아이디(계정이 있든 없든)마다 이 표에 세고 막는 동안의 시도를 곧바로 429 로 돌려보내는
것으로 바꾼다. 재우던 때는 틀린 로그인이 몰리면 잠든 요청이 스레드 자리를 다 쥐어 서비스 전체가
멈췄고, 있는 아이디만 늦어 응답 시간으로 아이디가 있는지 갈렸다.

새 표만 — `users.failed_logins` · `last_failed_login_at` 은 지우지 않는다(더는 쓰지 않을 뿐이라
앞 판으로 되돌려도 그대로 돈다). 줄은 길어야 마지막 실패 + 창(기본 15분) 산다. SP 의
`0122_login_throttles` 와 같은 표다.

Revision ID: 0018_login_throttles
Revises: 0017_ste_access
Create Date: 2026-12-21 12:00:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0018_login_throttles"
down_revision: str | Sequence[str] | None = "0017_ste_access"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "login_throttles",
        sa.Column("key", sa.String(length=64), nullable=False),
        sa.Column("failures", sa.Integer(), nullable=False),
        sa.Column("blocked_until", sa.DateTime(timezone=True), nullable=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("key", name=op.f("pk_login_throttles")),
    )
    op.create_index(
        op.f("ix_login_throttles_expires_at"),
        "login_throttles",
        ["expires_at"],
        unique=False,
    )


def downgrade() -> None:
    # 지워도 잃는 것이 없다 — 줄은 길어야 마지막 실패 + 창(기본 15분) 산다. 내린 판은 계정
    # 행에 세는 옛 길로 돌아간다(그 칸은 남아 있다).
    op.drop_index(op.f("ix_login_throttles_expires_at"), table_name="login_throttles")
    op.drop_table("login_throttles")
