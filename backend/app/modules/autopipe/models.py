"""자동 profile(판마다 한 줄)과 자동 실행 기록(ADR 0018).

**profile 은 고치면 새 판이다.** 이미 낸 실행은 그때의 판(`AutoRun.profile_version_id`)을
가리켜, 나중에 기준을 바꿔도 지난 결과의 판정 근거가 그대로 남는다. 판의 내용(스펙 · 기준 ·
목표)은 바꾸지 않는다 — 판이 곧 기록이다.

**실행 기록 줄이 멱등의 자리다.** 엔진은 110초에 호출을 끊고 같은 `idem_key` 로 다시 온다 —
`idem_key` 의 유일 색인이 「같은 키면 같은 실행」 을 동시 호출에서도 지킨다(`services.submit`).
지금의 해석 작업에는 멱등 키가 없어(이미 건 점을 거절할 뿐) 응답을 잃은 재시도에 같은 답을 줄
수 없었다(규격 SB-AP3).

실행의 상태는 **저장하지 않는다** — 그 실행이 건 작업들(`source_meta.auto_run`)과 가져오기
작업(`jobs`)에서 읽을 때 셈한다(`services.status`). 저장하면 사람이 작업을 다시 돌리거나 멈춘
뒤에 둘이 어긋난다. 저장하는 것은 「가져오기를 마쳤다」(`imported_at`)와 「끝나 게시했다」
(`finished_at`) 두 시각뿐이다.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    Boolean,
    DateTime,
    ForeignKey,
    Integer,
    String,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import JSON, JSONB
from sqlalchemy.dialects.postgresql import UUID as PgUUID
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base


class AutoProfile(Base):
    """엔진이 고르는 이름(`slug`) 하나 — 내용은 판(`AutoProfileVersion`)에 있다."""

    __tablename__ = "autopipe_profiles"

    id: Mapped[uuid.UUID] = mapped_column(
        PgUUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    slug: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    """엔진의 규칙이 부르는 이름(`steps[].profile`) — **바꾸지 않는다.** 결과 봉투의 `profile`
    이 받은 값과 글자까지 같아야 엔진이 받는다(규격 3.1)."""
    title: Mapped[str] = mapped_column(String(120))
    enabled: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    """**시스템 관리자가 켠 것만** `auto_profiles` 에 나온다(사용자 결정 D5). 만들면
    꺼져 있다."""
    current_version: Mapped[int] = mapped_column(Integer, default=1, server_default="1")
    cost: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    """대략의 비용(계약의 `cost` — 엔진의 그림자 모드가 센다). 판정에 안 들고 **판을 올리지
    않는다** — 판이 오르면 `auto_check` 의 `inputs`(`<slug>@<판>`)가 바뀌어 엔진이 같은 과제를
    다시 돌린다(계약 — 입력 지문은 kind · ref · sha256)."""
    created_by_id: Mapped[uuid.UUID | None] = mapped_column(
        PgUUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class AutoProfileVersion(Base):
    """profile 의 판 하나 — 스펙 · 기준 · 목표와 그 내용 해시. **바꾸지 않는다.**"""

    __tablename__ = "autopipe_profile_versions"
    __table_args__ = (UniqueConstraint("profile_id", "version"),)

    id: Mapped[uuid.UUID] = mapped_column(
        PgUUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    profile_id: Mapped[uuid.UUID] = mapped_column(
        PgUUID(as_uuid=True),
        ForeignKey("autopipe_profiles.id", ondelete="CASCADE"),
        index=True,
    )
    version: Mapped[int] = mapped_column(Integer)
    spec: Mapped[dict[str, Any]] = mapped_column(JSONB)
    """`jobs_create` 에 주는 것과 같은 해석 스펙 — **받은 그대로**(모드 수를 안 줬으면 CAD 가
    적은 값을 쓰는 규칙이 「줬나」 를 받은 글자에서 본다)."""
    criteria: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, default=list)
    """판정 기준 — 열 · 비교 · 값 · 단위 · **출처**(`schemas.Criterion`). 비어 있으면 판정은 늘
    `unknown` 이다."""
    objective: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    """만족하는 점 중 무엇이 가장 좋은가(`schemas.Objective`) — 없으면 추천점을 고르지
    않는다."""
    content_sha256: Mapped[str] = mapped_column(String(64))
    """스펙 · 기준 · 목표의 정규 JSON 의 sha256(`services.content_hash`) — `auto_check` 의
    `inputs` 에 실려 엔진의 입력 지문이 된다."""
    created_by_id: Mapped[uuid.UUID | None] = mapped_column(
        PgUUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class AutoRun(Base):
    """자동 실행 하나 — `id` 가 엔진의 `run_ref` 다."""

    __tablename__ = "autopipe_runs"

    id: Mapped[uuid.UUID] = mapped_column(
        PgUUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    idem_key: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    """엔진이 만든 64자 소문자 16진수 — **같은 키면 같은 실행**(동시 호출도 유일 색인이
    막는다)."""
    subject: Mapped[dict[str, Any]] = mapped_column(JSON)
    """받은 subject **그대로** — JSONB 가 아니라 JSON 이다: 칸의 차례 · 글자를 받은 그대로
    두었다가 결과 봉투에 돌려준다(엔진은 `project` · `revision` 이 글자까지 같아야 받는다, 규격
    3.1)."""
    profile_id: Mapped[uuid.UUID] = mapped_column(
        PgUUID(as_uuid=True), ForeignKey("autopipe_profiles.id", ondelete="RESTRICT")
    )
    profile_slug: Mapped[str] = mapped_column(String(64))
    """받은 profile 이름 그대로 — 결과 봉투의 `profile`."""
    profile_version_id: Mapped[uuid.UUID] = mapped_column(
        PgUUID(as_uuid=True), ForeignKey("autopipe_profile_versions.id", ondelete="RESTRICT")
    )
    """**낼 때의 판** — profile 을 고쳐도 이 실행은 이 판의 스펙 · 기준으로 걸리고 판정된다."""
    study_id: Mapped[str] = mapped_column(String(120), index=True)
    study_sha256: Mapped[str] = mapped_column(String(64))
    """낼 때 본 폴더 내용 해시(`services.folder_hash`) — 가져오기가 다시 재서 다르면
    멈춘다(제출 뒤에 폴더가 바뀌면 엔진이 지문을 뜬 입력과 다른 것을 풀게 된다)."""
    upstream: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    """받은 앞 단계 봉투(참고 · 추적용)."""
    requested_by_id: Mapped[uuid.UUID | None] = mapped_column(
        PgUUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    """낸 서비스 계정 — 작업도 이 계정 명의로 선다."""
    import_job_id: Mapped[uuid.UUID | None] = mapped_column(
        PgUUID(as_uuid=True), ForeignKey("jobs.id", ondelete="SET NULL"), nullable=True
    )
    """가져오기 작업(데이터 워커). 끊겨 다시 걸면 새 작업을 가리킨다. 오래된 작업 기록이
    정리되면 비지만, 그때는 이미 `imported_at` 이 차 있다."""
    imported_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    """가져오기를 마친 때 — 그 전까지 실행은 `queued`(가져오는 중)다."""
    skipped: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, default=list)
    """걸지 못한 점과 까닭(`{number, case, reason}`) — 결과의 `notes` 에 싣는다. CompCore 가
    형상을 못 만든 점이면 `cad_failed: true` 가 붙고, 결과 셈이 그 점을 해석 대상에서 뺀다
    (`policy.SKIPPED_CAD_FAILED`)."""
    finished_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    """모든 작업이 끝나 **게시까지 마친** 때(사용자 결정 D3, `services.finish_runs`)."""
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )
