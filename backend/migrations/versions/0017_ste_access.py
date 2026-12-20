"""STE 사용 허용(`users.ste_allowed`) — 시스템 관리자가 사람마다 정한다(2026-12-20 사용자 결정).

STE 는 위임 비밀(포털과 같은 값)을 쥔 쪽이 준 아무 이메일에 계정을 만들어 주고 「누가 쓰나」 를
부르는 쪽에 맡긴다. 그래서 이 서버가 거른다 — 칸 하나, 기본은 거짓(아무도 STE 를 못 고른다).
시스템 관리자가 관리 › 계정에서 켠다(`account.ste_changed`).

Revision ID: 0017_ste_access
Revises: 0016_autopipe
Create Date: 2026-12-20 10:00:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0017_ste_access"
down_revision: str | Sequence[str] | None = "0016_autopipe"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # 기본값이 있는 NOT NULL 칸 — PostgreSQL 11 부터는 표를 다시 쓰지 않는다(계정 표는 작기도
    # 하다). 있던 사람은 모두 거짓으로 선다 — 올린 뒤 시스템 관리자가 STE 를 쓸 사람을 켠다.
    op.add_column(
        "users",
        sa.Column("ste_allowed", sa.Boolean(), server_default="false", nullable=False),
    )


def downgrade() -> None:
    # 지우면 「누가 STE 를 쓰나」 를 거르지 않는 판으로 돌아간다 — STE 가 설정된 설치면 아무나
    # STE 를 고를 수 있다. 내린 판이 그 칸을 모르니 켠 사람 목록도 함께 사라진다.
    op.drop_column("users", "ste_allowed")
