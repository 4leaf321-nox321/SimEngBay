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


class AutoProfileChangeOut(BaseModel):
    """앞 판과 견준 한 칸 — 판 기록 창이 줄마다 그린다."""

    path: str
    """바뀐 자리 — `spec.modes` · `spec.mesh.element_size_mm` · `criteria[0].value` ·
    `objective`(목록의 자리는 0 부터)."""
    change: Literal["added", "removed", "changed"]
    before: Any = None
    """앞 판의 값 — 더한 칸이면 비어 있다."""
    after: Any = None
    """이 판의 값 — 뺀 칸이면 비어 있다."""


class AutoProfileHistoryOut(AutoProfileVersionOut):
    """판 기록의 한 줄(`GET /api/autopipe/profiles/{slug}/versions`, 새 판부터) — 판의 내용에
    만든 사람과 **앞 판에서 바뀐 칸**을 더한다. 제목 · 비용은 판을 올리지 않아 여기 없다."""

    created_by_name: str | None = None
    changes: list[AutoProfileChangeOut] = Field(default_factory=list)
    """앞 판과 견주어 바뀐 칸 — 첫 판은 비어 있다. 값은 **글자 그대로** 견준다(`5` 와 `5.0` 도
    다르다 — 내용 해시가 그렇게 셈해 판이 올랐다)."""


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


# --- 관리 화면(시스템 관리자) — 엔진은 부르지 않는다 ------------------------------------


class AutoRunRowOut(BaseModel):
    """관리 › 자동 파이프라인의 「자동 실행」 한 줄. 상태 · `detail` 은 엔진이 받는
    `auto_status` 와 **같은 셈**이다(`services._state_of`).

    **판정(합부)은 싣지 않는다** — 줄마다 그 실행의 스터디 표를 짓고 설계점의 결과 파일을
    읽어야 해서 무겁다(엔진의 `auto_result` 와 같은 셈). 판정은 스터디 화면에서 같은 기준으로
    본다."""

    run_ref: str
    project: str | None
    """`subject.project`(과제코드) — 받은 글자 그대로."""
    revision: str | None
    """`subject.revision`(개발 단계) — 비었거나 없으면 null."""
    profile: str
    profile_version: int
    """낼 때의 판 — 화면은 `<식별자>@<판>` 으로 적는다(엔진의 입력 지문과 같은 꼴)."""
    study_id: str
    state: Literal["queued", "running", "done", "failed", "cancelled"]
    detail: str | None = None
    points_total: int
    """이 실행이 건 설계점(점 · 케이스마다 마지막 작업) — 걸지 못한 점은 `points_skipped`."""
    points_finished: int
    """끝 상태(완료 · 실패 · 취소)인 것 — `auto_status` 의 진행률과 같은 셈."""
    points_done: int
    points_failed: int
    points_skipped: int
    """걸지 못한 점(CompCore 가 형상을 못 만든 점 포함)."""
    points_published: int
    """지금 게시된 것 — 시스템 관리자가 나중에 해제했으면 준다."""
    created_at: datetime
    finished_at: datetime | None = None
    """작업이 모두 끝 상태가 된 때(가장 늦게 끝난 작업) — 하나라도 안 끝났으면 null."""
    published_at: datetime | None = None
    """끝난 작업을 게시한 때(`AutoRun.finished_at`, 사용자 결정 D3) — 작업이 다 끝나고 1분쯤
    뒤(데이터 워커의 차례)라 그 사이에는 `finished_at` 만 차 있다."""


class AutoAdminCheckIn(BaseModel):
    """「이 과제로 확인」 — 엔진이 이 과제 · profile · 스터디로 부르면 받을 답을 미리 본다."""

    model_config = ConfigDict(extra="forbid")

    project: str = Field(min_length=1, max_length=200)
    """과제코드(`subject.project`) — 받은 글자 그대로 쓴다(엔진의 길과 같다)."""
    profile: str = Field(min_length=1, max_length=64)
    """profile 식별자 — **비활성인 것도** 본다(켜기 전에 맞춰 보려고)."""
    study_id: str = Field(min_length=1, max_length=120)
    """CompCore 스터디 id 전체 — 앞 단계 봉투의 `compcore_study` 자리에 넣어 판단한다."""


class AutoAdminSkipOut(BaseModel):
    """걸지 못할 설계점 하나와 까닭."""

    number: int
    case: str | None = None
    reason: str
    cad_failed: bool = False
    """CompCore 가 형상을 못 만든 점 — 해석 대상에서 빠진다(판정의 설계점 수에도 안 든다)."""


class AutoAdminCheckOut(BaseModel):
    """「이 과제로 확인」 의 답 — `ready` · `missing` · `inputs` 는 엔진의 `auto_check` 와 같은
    판단(`services._examine`)에서 나온다. **아무것도 쓰지 않는다.**"""

    ready: bool
    missing: list[MissingOut]
    inputs: list[InputOut]
    profile_enabled: bool | None = None
    """**false 면 엔진에는 보이지 않는 profile 이다** — 엔진의 확인은 그 자리에서 「켜진 자동
    profile 이 아닙니다」 하나로 멈춘다. 이 확인은 활성화했다고 보고 끝까지 판단했다. 없는
    profile 이면 null."""
    service_email: str
    """판단에 쓴 서비스 계정(설정의 `AUTOPIPE_SERVICE_EMAIL`) — 비면 설정되지 않았다."""
    service_ready: bool
    """서비스 계정이 작업을 걸 수 있나 — 아니면 폴더 · 설계점은 보지 않았다(빠진 것에 까닭)."""
    folder: str | None = None
    """찾은 스터디 폴더의 이름."""
    planned: int | None = None
    """걸릴 작업 수(설계점 · 케이스마다 하나) — 폴더를 읽어 셈했을 때만."""
    planned_points: int | None = None
    """걸릴 설계점 수."""
    skipped: list[AutoAdminSkipOut] = Field(default_factory=list)
    """걸지 못할 설계점(이미 건 점 · 물성 빠짐 · 형상 생성 실패 …)."""
