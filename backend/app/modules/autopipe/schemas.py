"""자동 파이프라인의 입출력 — 엔진이 읽는 칸은 계약(HWAXPortal `docs/auto-pipeline/contract.md`
v1.3)의 이름 그대로다. 관리 API(profile)는 시스템 관리자의 것이다."""

from __future__ import annotations

import math
import re
import uuid
from datetime import datetime
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator

#: 기준의 열 — `study_analyze` 의 열쇠와 같은 꼴(`mode:1` · `max_mpa` · `factor:두께`). 비교
#: 기호 (`<` · `>` · `=`)가 들면 `where` 식으로 옮길 때 갈라진다.
_COLUMN = re.compile(r"[^<>=\s][^<>=]*[^<>=\s]|[^<>=\s]")

Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]


class Criterion(BaseModel):
    """판정 기준 하나 — `<열> <비교> <값>`(예: `mode:1` ≥ 300 Hz, 출처 「제품 규격서 3.2」)."""

    model_config = ConfigDict(extra="forbid")

    column: str = Field(min_length=1, max_length=120)
    """`study_analyze` 의 열쇠 — 결과(`mode:1` · `first_elastic_hz` · `max_mpa` ·
    `probe:<이름>` …) 나 설계 변수(`factor:<이름>`)."""
    op: Literal[">=", "<=", ">", "<", "="]
    value: float | str
    """견줄 값 — 크기를 견주는 비교(`>=` …)는 숫자만. 글자는 설계 변수의 `=`(재료
    이름)뿐이다."""
    unit: str = Field(default="", max_length=20)
    """값의 단위 — 결과 열이면 그 열의 단위와 같아야 한다(서버가 맞춘 단위: Hz · mm · MPa · N ·
    kg …). 무차원 열은 「무차원」 이나 빈 글자."""
    source: Text = Field(max_length=300)
    """**기준의 출처**(규격 · 사내 기준의 이름과 절) — 비면 저장하지 않는다(규격 SB-AP1). 결과
    봉투의 `limit_source` 로 나간다."""

    @field_validator("column")
    @classmethod
    def _column_shape(cls, value: str) -> str:
        if not _COLUMN.fullmatch(value):
            raise ValueError(
                "열 이름에 비교 기호(< > =)나 앞뒤 공백을 둘 수 없습니다 — study_analyze 의 "
                "열쇠를 그대로 씁니다"
            )
        return value

    @field_validator("value")
    @classmethod
    def _finite(cls, value: float | str) -> float | str:
        if isinstance(value, float) and not math.isfinite(value):
            raise ValueError("값은 유한한 숫자여야 합니다")
        if isinstance(value, str) and (not value.strip() or value != value.strip()):
            raise ValueError("글자 값은 비우거나 앞뒤 공백을 둘 수 없습니다")
        return value


class Objective(BaseModel):
    """만족하는 점 중 무엇이 가장 좋은가 — 예: `mass_kg` 최소."""

    model_config = ConfigDict(extra="forbid")

    column: str = Field(min_length=1, max_length=120)
    goal: Literal["min", "max"] = "min"


class AutoProfileIn(BaseModel):
    """profile 만들기 — 만들면 **꺼져 있다**(켜는 것은 따로, 사용자 결정 D5)."""

    model_config = ConfigDict(extra="forbid")

    slug: str = Field(pattern=r"^[a-z0-9][a-z0-9-]{0,62}$")
    """엔진의 규칙이 부르는 이름 — 바꿀 수 없다."""
    title: Text = Field(max_length=120)
    spec: dict[str, Any]
    """`jobs_create` 에 주는 것과 같은 해석 스펙."""
    criteria: list[Criterion] = Field(default_factory=list, max_length=20)
    objective: Objective | None = None
    cost: dict[str, float | int | str] | None = None


class AutoProfilePatch(BaseModel):
    """profile 고치기 — 스펙 · 기준 · 목표가 바뀌면 **새 판**이 선다(제목 · 비용은 판을
    올리지 않는다). 준 칸만 바꾼다(`objective` 를 `null` 로 주면 목표를 지운다)."""

    model_config = ConfigDict(extra="forbid")

    title: Text | None = Field(default=None, max_length=120)
    spec: dict[str, Any] | None = None
    criteria: list[Criterion] | None = Field(default=None, max_length=20)
    objective: Objective | None = None
    cost: dict[str, float | int | str] | None = None


class AutoProfileVersionOut(BaseModel):
    version: int
    spec: dict[str, Any]
    criteria: list[dict[str, Any]]
    objective: dict[str, Any] | None
    content_sha256: str
    created_at: datetime


class AutoProfileOut(BaseModel):
    """관리 화면의 한 줄 — 지금 판의 내용까지."""

    id: uuid.UUID
    slug: str
    title: str
    enabled: bool
    version: int
    cost: dict[str, Any] | None
    current: AutoProfileVersionOut
    created_at: datetime
    updated_at: datetime


# --- 엔진이 부르는 다섯(계약 §2) -----------------------------------------------------------


class InputOut(BaseModel):
    kind: str
    ref: str
    sha256: str


class AutoProfileEntryOut(BaseModel):
    """`auto_profiles` 의 profile 하나 — 계약의 칸 이름 그대로."""

    id: str
    title: str
    version: int
    inputs: list[dict[str, Any]]
    sync: bool = False
    criteria_source: str | None = None
    outputs: list[str]
    cost: dict[str, Any] | None = None


class AutoCatalogOut(BaseModel):
    app_version: str
    """비지 않는 글 — 모르면 `unknown`(계약 — 비면 엔진이 봉투를 버린다)."""
    service_identity: bool
    """서비스 신원을 받을 수 있나 — 조건은 ADR 0018(설정 · 계정 · 전용 부서 · 위임)."""
    profiles: list[AutoProfileEntryOut]


class MissingOut(BaseModel):
    kind: Literal["project_key", "revision", "input", "human_input", "infra", "permission"]
    name: str
    why: str


class AutoCheckIn(BaseModel):
    subject: dict[str, Any]
    profile: str = Field(min_length=1, max_length=64)
    upstream: dict[str, Any] | None = None


class AutoCheckOut(BaseModel):
    ready: bool
    missing: list[MissingOut]
    inputs: list[InputOut]


class AutoSubmitIn(AutoCheckIn):
    idem_key: str = Field(min_length=1, max_length=200)
    """엔진이 만든 64자 소문자 16진수 — 모양은 서비스가 본다(말을 정해 답하려고)."""


class AutoSubmitOut(BaseModel):
    run_ref: str
    state: Literal["queued", "running", "done", "failed", "cancelled"]
    created: bool


class AutoStatusOut(BaseModel):
    state: Literal["queued", "running", "done", "failed", "cancelled"]
    progress: float | None = None
    """끝난 작업 ÷ 전체(0 ~ 1)."""
    detail: str | None = None
    """사람이 읽을 한 줄 — `failed` 면 까닭."""
    updated_at: str | None = None


class AutoMetricOut(BaseModel):
    name: str
    """영문 소문자 · 숫자 · 밑줄(`policy.metric_name` — `mode:1` → `best_mode_1`)."""
    label: str
    unit: str
    """**늘 채운다**(계약 3.3) — 개수는 「개」, 설계점 번호는 「번」, 무차원은 「무차원」."""
    value: int | float
    limit: int | float | None = None
    limit_source: str | None = None
    verdict: Literal["pass", "fail", "marginal", "unknown"] | None = None


class ArtifactRefOut(BaseModel):
    kind: str
    location: str


class AutoResultOut(BaseModel):
    """결과 봉투(계약 §2 `auto_result`) — 설계점 전체 표는 싣지 않는다(100만 자 상한)."""

    run_ref: str
    subject: dict[str, Any]
    profile: str
    app_version: str
    verdict: Literal["pass", "fail", "marginal", "unknown"]
    metrics: list[AutoMetricOut]
    artifacts: list[ArtifactRefOut]
    inputs: list[InputOut]
    notes: list[str]
    finished_at: str


class AutoSetupOut(BaseModel):
    """시스템 관리자가 보는 「자동 파이프라인을 받을 수 있나」 — 빠진 것을 말한다."""

    service_email: str
    workspace_slug: str
    service_identity: bool
    problems: list[str]
