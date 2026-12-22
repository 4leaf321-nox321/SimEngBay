"""객체 이름의 **비교키 색인**(SP ADR 0123 D4).

데이터 소스가 처음 만나는 행을 이름으로 찾을 때, 타입의 살아 있는 이름을 전부 읽어 파이썬으로
견주던 것을 받은 이름의 비교키로만 묻게 한다(부품 200만 건 타입이면 동기화 차례마다 수십 초 ·
수백 MB 였다). 대소문자만 무시하는 `ix_objects_type_label_lower` 로 좁히면 저장된 이름이 전각
괄호 · 겹친 공백 · 호환 글자 · NBSP 일 때 받은 이름이 못 맞아 같은 이름의 객체를 새로 만든다 —
그래서 NFKC 로 모은 뒤 공백을 모두 빼고 소문자로 낮춘 식으로 색인을 세운다(공백 · 전각 ·
호환 글자만 다른 두 이름은 늘 같은 글자가 된다).

- `ix_objects_type_label_norm` — `(type_id, 이름의 비교키)`. 식은
  `objects.models.NORMALIZED_LABEL_SQL` 과 **같은 글자**여야 질의가 이 색인을 탄다.

새 색인만 — 표 · 칸은 그대로다. `CONCURRENTLY` 가 아니라 세우는 동안 `objects` 에 쓰기가
막힌다(SP 실측 200만 건 12.3초 · 2,000만 건 어림 2분). SimEngBay 운영은 서비스를 내린 채 올리므로
상관없다. SP 의 `0124_label_norm_index` 와 같은 색인이다.

Revision ID: 0019_label_norm_index
Revises: 0018_login_throttles
Create Date: 2026-12-22 12:00:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0019_label_norm_index"
down_revision: str | Sequence[str] | None = "0018_login_throttles"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

#: `objects.models.NORMALIZED_LABEL_SQL` 의 사본 — 마이그레이션은 세운 때의 글자를 든다.
NORMALIZED_LABEL = (
    "lower(regexp_replace(normalize(label, NFKC), '[\\s\\u0085\\u001c-\\u001f]+', '', 'g'))"
)


def upgrade() -> None:
    op.create_index(
        "ix_objects_type_label_norm",
        "objects",
        ["type_id", sa.text(NORMALIZED_LABEL)],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index("ix_objects_type_label_norm", table_name="objects")
