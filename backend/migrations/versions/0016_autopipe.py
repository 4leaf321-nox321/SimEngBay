"""자동 파이프라인(ADR 0018) — 자동 profile(판마다 한 줄)과 자동 실행 기록.

실행 기록의 `idem_key` 유일 색인이 「같은 키면 같은 실행」 을 동시 호출에서도 지킨다. 실행이 건
해석 작업은 표를 늘리지 않고 `simulations.source_meta.auto_run` 으로 가리킨다(마이그레이션 없음).
`subject` 는 JSONB 가 아니라 JSON 이다 — 받은 칸의 차례 · 글자를 그대로 두었다가 결과 봉투에
돌려준다.

Revision ID: 0016_autopipe
Revises: 0015_sp_ontology
Create Date: 2026-12-19 12:00:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0016_autopipe"
down_revision: str | Sequence[str] | None = "0015_sp_ontology"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "autopipe_profiles",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("slug", sa.String(length=64), nullable=False),
        sa.Column("title", sa.String(length=120), nullable=False),
        sa.Column("enabled", sa.Boolean(), server_default="false", nullable=False),
        sa.Column("current_version", sa.Integer(), server_default="1", nullable=False),
        sa.Column("cost", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("created_by_id", sa.UUID(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["created_by_id"],
            ["users.id"],
            name=op.f("fk_autopipe_profiles_created_by_id_users"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_autopipe_profiles")),
    )
    op.create_index(
        op.f("ix_autopipe_profiles_slug"), "autopipe_profiles", ["slug"], unique=True
    )
    op.create_table(
        "autopipe_profile_versions",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("profile_id", sa.UUID(), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("spec", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("criteria", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("objective", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("content_sha256", sa.String(length=64), nullable=False),
        sa.Column("created_by_id", sa.UUID(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["created_by_id"],
            ["users.id"],
            name=op.f("fk_autopipe_profile_versions_created_by_id_users"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["profile_id"],
            ["autopipe_profiles.id"],
            name=op.f("fk_autopipe_profile_versions_profile_id_autopipe_profiles"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_autopipe_profile_versions")),
        sa.UniqueConstraint(
            "profile_id", "version", name=op.f("uq_autopipe_profile_versions_profile_id")
        ),
    )
    op.create_index(
        op.f("ix_autopipe_profile_versions_profile_id"),
        "autopipe_profile_versions",
        ["profile_id"],
        unique=False,
    )
    op.create_table(
        "autopipe_runs",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("idem_key", sa.String(length=64), nullable=False),
        sa.Column("subject", postgresql.JSON(astext_type=sa.Text()), nullable=False),
        sa.Column("profile_id", sa.UUID(), nullable=False),
        sa.Column("profile_slug", sa.String(length=64), nullable=False),
        sa.Column("profile_version_id", sa.UUID(), nullable=False),
        sa.Column("study_id", sa.String(length=120), nullable=False),
        sa.Column("study_sha256", sa.String(length=64), nullable=False),
        sa.Column("upstream", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("requested_by_id", sa.UUID(), nullable=True),
        sa.Column("import_job_id", sa.UUID(), nullable=True),
        sa.Column("imported_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("skipped", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["import_job_id"],
            ["jobs.id"],
            name=op.f("fk_autopipe_runs_import_job_id_jobs"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["profile_id"],
            ["autopipe_profiles.id"],
            name=op.f("fk_autopipe_runs_profile_id_autopipe_profiles"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["profile_version_id"],
            ["autopipe_profile_versions.id"],
            name=op.f("fk_autopipe_runs_profile_version_id_autopipe_profile_versions"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["requested_by_id"],
            ["users.id"],
            name=op.f("fk_autopipe_runs_requested_by_id_users"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_autopipe_runs")),
    )
    op.create_index(
        op.f("ix_autopipe_runs_idem_key"), "autopipe_runs", ["idem_key"], unique=True
    )
    op.create_index(
        op.f("ix_autopipe_runs_study_id"), "autopipe_runs", ["study_id"], unique=False
    )


def downgrade() -> None:
    # 지우면 자동 profile 과 실행 기록이 사라진다 — 실행이 건 해석 작업 · 결과는 그대로 남는다
    # (`source_meta.auto_run` 이 가리킬 줄만 없어진다).
    op.drop_index(op.f("ix_autopipe_runs_study_id"), table_name="autopipe_runs")
    op.drop_index(op.f("ix_autopipe_runs_idem_key"), table_name="autopipe_runs")
    op.drop_table("autopipe_runs")
    op.drop_index(
        op.f("ix_autopipe_profile_versions_profile_id"), table_name="autopipe_profile_versions"
    )
    op.drop_table("autopipe_profile_versions")
    op.drop_index(op.f("ix_autopipe_profiles_slug"), table_name="autopipe_profiles")
    op.drop_table("autopipe_profiles")
