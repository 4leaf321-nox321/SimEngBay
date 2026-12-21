"""해석 작업 API 형태."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


class StageOut(BaseModel):
    name: str
    status: str
    """pending · running · done · failed · skipped"""
    started_at: datetime | None = None
    finished_at: datetime | None = None
    detail: str = ""
    error_code: str | None = None
    error_message: str | None = None
    ste_jobs: list[dict[str, Any]] = Field(default_factory=list)
    """STE 에서 푼 솔브 단계가 낸 잡(`calculix/ste.py` 의 장부) — `ste_job_id` · `ste_state` ·
    `exit_code` · `reason_code` · `failed_stage` · `ste_note`(STE 가 적은 까닭) · `queued_s` ·
    `run_s` · `ncpu`(청한 스레드) · `ste_params`(STE 가 실제로 쓴 인자) · `ccx_version`(STE 의
    ccx 판 글자) · `result_problem` · `max_rss_mb` · `ccx_sha256`(STE 가 주면). 재시도 · 모드
    찾기면 여럿이다. 이 서버가 닫으려다 못 닫은 잡은 `cancel_error`(까닭 — STE 가 취소를
    거절 · 못 닿음 · 설정 없음)를 싣는다 — 그 잡은 STE 에서 계속 돌 수 있다. 옛 작업의 잡에는
    `mem_gb`(청한 줄 알았던 메모리)가 남아 있을 수 있다."""


class ArtifactOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    stage: str
    kind: str
    filename: str
    content_type: str
    size_bytes: int
    created_at: datetime


class SimulationSummaryOut(BaseModel):
    """목록 한 줄. 스펙 · 단계 · 산출물은 싣지 않는다 — 50줄에 그것까지 실으면 목록이
    무겁다."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    name: str
    recipe: str
    status: str
    source_kind: str
    source_ref: str
    source_meta: dict[str, Any]
    """DOE 면 스터디 · 점 번호 · 바꾼 변수. 비교 화면이 이것으로 묶는다."""
    auto_run_id: uuid.UUID | None = None
    """**자동 파이프라인이 건 작업**이면 그 실행 id(ADR 0018) — 화면이 「자동」 배지를 단다.
    사람이 건 작업은 비어 있다. 자동 실행의 끝난 작업은 끝날 때 저절로 게시된다(D3)."""
    solver: str = "ansys"
    """스펙의 솔버 — 칸이 없는 옛 작업은 Ansys 다(`claim_next` 와 같다)."""
    solve_on: str = "local"
    """어디서 풀었나 — `local` 이 서버 · `ste` STE 클러스터(요청서 E-2, 스펙의 `solve_on`)."""
    owner_workspace_id: uuid.UUID | None
    owner_workspace_name: str | None
    requested_by_id: uuid.UUID | None
    requested_by_name: str | None
    """건 사람 — **이 작업의 주인.** 게시 전에는 이 사람과 시스템 관리자만 본다."""
    published_at: datetime | None = None
    """게시한 시각. 차 있으면 누구나 본다(읽기만)."""
    published_by_name: str | None = None
    folder: str = ""
    """사람이 나눠 둔 폴더(`고객A/2026`) — 맨 위는 빈 것."""
    error_code: str | None
    summary: dict[str, Any] | None
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None


class StudyMoveRequest(BaseModel):
    """DOE 여럿을 한 폴더로 — 스터디는 행이 아니라 id 가 글자다(`source_meta.study_id`)."""

    ids: list[str] = Field(min_length=1, max_length=500)
    folder: str = Field(default="", max_length=255)


class ConditionLine(BaseModel):
    """CAD 가 보낸 조건 한 줄 — **반영하나 안 하나**를 화면이 그대로 읽는다."""

    kind: str
    """`constraint` · `contact` · `load` · `mesh` · `body` · `frame` · `analysis`, 다물체
    동역학이면 `joint` · `driver` · `history` · `force_element` · `body_load` · `initial`
    도."""
    label: str
    detail: str = ""
    status: Literal["applied", "skipped", "refused"] = "applied"
    why: str = ""
    """넘기거나 막은 까닭. 반영한 줄에 있으면 막지 않고 알리는 것이다(「주의 — …」, 다물체의
    바닥과 안 이어진 파트 · 출발 충격)."""


class ConditionsOut(BaseModel):
    """작업 하나에 딸린 조건 전부.

    **없으면 `lines` 가 비어 있다** — 사람이 준 스펙으로 돈 것이다.
    """

    lines: list[ConditionLine] = []
    unit_system: str = ""
    prestressed: bool = False
    drives: bool = False
    """0 이 아닌 강제 변위 · 원격 변위가 있나 — 하중 없이도 정적 해석에 답이 있다(변위로 당기는
    시편 시험). 창이 「하중이 없으면 멈춘다」 를 그때는 말하지 않는다."""


class RegionOut(BaseModel):
    """점 파일의 선택 그룹 하나."""

    name: str
    count: int
    kind: Literal["face", "point", "other"]
    """face(면 지문) · point(점 — 측정점) · other."""


class CadMaterialOut(BaseModel):
    """CAD 가 보낸 물성 한 벌 — 사람이 읽는 단위로."""

    name: str
    bodies: list[str]
    """붙는 파트 이름. **비면 모든 파트**(「전체」)."""
    youngs_modulus_gpa: float
    poisson_ratio: float
    density_kg_m3: float


class CadBodyOut(BaseModel):
    """CAD 가 이름 붙인 파트 하나와 거기 붙을 물성."""

    name: str
    volume_mm3: float | None = None
    material: str | None = None
    """붙을 물성 이름. **없으면 모델링이 멈춘다** — CompCore 에서 재료를 지정해야 한다(해석에서
    뺀 파트는 빼고)."""
    suppressed: bool = False
    """해석에서 뺀 파트 — 물성이 없어도 되고 메시에도 안 나온다."""
    shell: bool = False
    """쉘로 푸는 파트 — 중간면 형상(`pNNNN_mid.step`)이 함께 있어야 한다."""
    setting: str = ""
    """파트별 설정 한 줄(「강체 · 요소 4」). 적히지 않은 파트는 빈 글자(기본값)."""


class CaseOut(BaseModel):
    """해석 케이스로 나뉜 점(판 2)의 사슬 하나 — 작업 하나가 된다."""

    name: str = Field(description="끝 케이스의 이름 — 작업 스펙의 `case`")
    kind: str = Field(description="끝 케이스의 해석 종류 — 작업의 레시피")
    solver: str = Field(description="대상 솔버(비면 작업의 솔버)")
    chain: list[str] = Field(description="앞 케이스부터 끝까지의 이름")
    problem: str = Field(default="", description="작업으로 걸 수 없는 까닭(비면 건다)")


class ConditionsPreviewOut(BaseModel):
    """CAD 점 파일 한 장을 **작업을 만들기 전에** 읽은 것 — 무엇이 들었고 어떻게 다뤄지나."""

    recipe: str
    """조건 줄을 편 해석 종류(물은 것, 없으면 CAD 가 적은 것, 그것도 없으면 모달)."""
    cases: list[CaseOut] = Field(default_factory=list)
    """해석 케이스로 나뉜 점(판 2)이면 사슬들 — 판 1 이면 비어 있다."""
    case: str | None = None
    """조건 줄을 편 사슬(물은 것, 없으면 걸 수 있는 첫 사슬)."""
    regions: list[RegionOut]
    unresolved: list[str] = Field(default_factory=list)
    """CAD 가 형상에서 못 푼 이름 — 그 이름으로는 자리가 없다."""
    bodies: list[CadBodyOut] = Field(default_factory=list)
    """CAD 가 이름 붙인 파트들 — 형상 하나에 파트가 여럿일 수 있다."""
    materials: list[CadMaterialOut] = Field(default_factory=list)
    """CAD 가 보낸 물성. **비면 사람이 지정한 한 벌이 모든 파트에 붙는다.**"""
    material_error: str = ""
    """CAD 가 보낸 물성을 읽지 못한 까닭 — 그대로 걸면 모델링이 멈춘다."""
    suggested_recipe: str | None = None
    suggested_modes: int | None = None
    suggested_element_size_mm: float | None = None
    suggested_element_size_from: Literal["cad", "compcore"] | None = None
    """그 크기가 어디서 왔나 — `cad` 사람이 적은 「전체」 메시 힌트 · `compcore` CompCore 가
    형상으로 셈한 제안(`mesh_suggestion`, 2026-10-23). 비면 크기가 없다."""
    suggested_element_size_basis: str | None = None
    """제안의 까닭(CompCore 의 말 그대로) — 제안일 때만."""
    suggested_order: str | None = None
    """CAD 가 「전체」 에 적은 요소 차수(`linear` · `quadratic`) — 창이 미리 채운다."""
    suggested_large_deflection: bool | None = None
    """CAD 가 정적에 적은 큰 변형 — 창이 미리 채운다(사람이 고칠 수 있다)."""
    suggested_frequency_range_hz: list[float] | None = None
    """CAD 가 모달에 적은 **찾을 주파수 범위**(Hz) — 그것이 먼저다(`modes.search`, 창은
    보여만 준다)."""
    conditions: ConditionsOut
    """그 해석 종류에서 조건이 어떻게 다뤄지나 — 반영 · 넘김 · 막음."""


#: 대기 중인 작업이 안 집히는 까닭의 갈래(`QueueOut.held_by`).
HeldBy = Literal["places", "ste_limit"]


class QueueOut(BaseModel):
    """대기 중인 작업이 **어디쯤 서 있나**(ADR 0011) — 같은 솔버의 줄. 「대기」 만 보이면
    사람도 AI 도 얼마나 기다릴지 모른다.

    워커는 **사람마다 번갈아** 집는다 — 그래서 내 차례는 「내 앞의 내 작업」 과 「줄을 나눠
    쓰는 사람 수」 로 가늠한다(앞에 선 남의 작업 수로는 안 된다)."""

    solver: str
    queued: int
    """그 솔버에 대기 중인 작업 전부(누구 것이든)."""
    mine_ahead: int
    """같은 사람이 이것보다 먼저 건 대기 작업 — 한 사람의 작업끼리는 먼저 건 순서다."""
    people: int
    """대기 작업이 있는 사람 수(나 포함) — 워커가 이 사람들 사이를 번갈아 돈다."""
    running: int
    """그 솔버에서 지금 도는 작업."""
    workers_alive: int
    """그 솔버를 집는 살아 있는 워커(풀 곳은 따지지 않는다). -1 은 모른다(신호를 적는 워커가
    없는 설치), 0 이면 워커가 뜰 때까지 움직이지 않는다."""
    held: str | None = None
    """워커가 비어도 이 작업이 **안 집히는 까닭** 한 줄(사람이 읽는다) — 갈래는 `held_by`."""
    held_by: HeldBy | None = None
    """`held` 의 갈래 — `places` 는 그 솔버를 집는 워커는 있는데 이 작업의 풀 곳(이 서버 ·
    STE)을 집는 살아 있는 워커가 없다(ADR 0020 — 운영자가 워커를 실행할 때까지 움직이지
    않는다), `ste_limit` 은 STE 동시 작업 한도(요청서 E-6)가 찼다(도는 STE 작업이 끝나면
    집힌다 — 다른 작업은 그동안도 집힌다)."""


class SimulationOut(SimulationSummaryOut):
    spec: dict[str, Any]
    stages: list[StageOut]
    error_message: str | None
    artifacts: list[ArtifactOut]
    attempts: int
    worker_id: str | None
    conditions: ConditionsOut = ConditionsOut()
    """CAD 가 보낸 조건과 **우리가 그것을 어떻게 다뤘나**. 조용히 무시하지 않으려고 싣는다."""
    queue: QueueOut | None = None
    """대기 중일 때만 — 줄의 어디쯤인가."""


class ValuesOut(BaseModel):
    """작업 하나의 **견줄 값** — 늘 mm · MPa · N · Hz(`app/core/values.py` 가 맞춘다).

    스터디 비교 · 메시 수렴 · 실측 맞추기가 보는 값과 같다. `result.json` 은 레시피 · 솔버마다
    칸과 단위가 달라서(Ansys 를 SI 로 돌리면 m · Pa), 읽는 쪽(MCP · 연계 스크립트)마다 맞추면
    언젠가 하나가 1000배 틀린다 — 그래서 서버가 한 번 맞춰 준다. 레시피에 없는 칸은 비어 있다
    (0 으로 적지 않는다)."""

    simulation_id: uuid.UUID
    recipe: str
    solver: str
    mass_kg: float | None = None
    mass_by_body: dict[str, float] = Field(default_factory=dict)
    """바디가 둘 이상이면 **바디마다** 질량(파트 이름 → kg). 지그와 부품은 같은 바디다 — 전체
    질량에 강체 지그까지 든다. 시편만 견주려면 그 바디의 값을 본다."""
    nodes: int | None = None
    # --- 모달
    first_elastic_hz: float | None = None
    frequencies: list[float] = Field(default_factory=list)
    """탄성 모드 주파수(앞에서부터, Hz). 강체 모드는 뺐다."""
    # --- 정적
    max_displacement_mm: float | None = None
    max_von_mises_mpa: float | None = None
    max_equivalent_plastic_strain: float | None = None
    """최대 등가 소성 변형률(무차원) — 소성 재료로 푼 정적에만 있다(항복하지 않았으면 0).
    탄성 재료이거나 못 읽었으면 비어 있다. `max_von_mises_mpa` 처럼 끝 상태(마지막 단계 ·
    케이스 끝)의 값이다(`app/core/values.py`)."""
    reactions_n: dict[str, list[float]] = Field(default_factory=dict)
    """변위를 준 영역 → 반력 합 `[Fx, Fy, Fz]`(N)."""
    bolts_n: dict[str, float] = Field(default_factory=dict)
    """볼트 → 끝의 볼트 힘(N, 인장이 양수) — 잠근 뒤 다른 하중까지 받은 값(`result.json` 의
    `bolts[이름].force_n`)."""
    probe_vectors_mm: dict[str, list[float]] = Field(default_factory=dict)
    """측정점 → 변위 성분 `[ux, uy, uz]`(mm)."""
    probe_strains: dict[str, list[float]] = Field(default_factory=dict)
    """측정점 → 수직 변형률 `[εxx, εyy, εzz]`(무차원)."""
    relative_mm: dict[str, list[float]] = Field(default_factory=dict)
    """같은 자리 · 다른 바디의 두 측정점 「A - B」 → 변위 차(mm). 전단 이음의 미끄럼."""
    # --- 조화
    peak_hz: float | None = None
    peak_displacement_mm: float | None = None
    probe_peaks_hz: dict[str, float] = Field(default_factory=dict)
    """측정점 → 그 자리 곡선의 봉우리 주파수(Hz)."""
    # --- 랜덤 진동 — `max_displacement_mm` · `probes_mm` 은 **1σ 변위**(지지부 기준)다.
    probe_grms: dict[str, float] = Field(default_factory=dict)
    """측정점 → 절대 가속도 1σ(g, Grms)."""
    # --- 정적 · 조화
    probes_mm: dict[str, float] = Field(default_factory=dict)
    """측정점 → 값(mm). 정적은 변위 크기, 조화는 **그 자리 곡선의 봉우리** 진폭."""
    # --- 다물체 동역학 — 시간 이력마다 크기의 시간 최대(`app/core/values.py` 의 「다물체」)
    joint_force_n: dict[str, float] = Field(default_factory=dict)
    """조인트 → 반력(힘) 크기의 최대(N). 정해지지 않은 성분(중복 구속)은 빼고 잰다."""
    joint_moment_nmm: dict[str, float] = Field(default_factory=dict)
    """조인트 → 반력 모멘트 크기의 최대(N·mm). 구동이 걸린 축은 0 이다(그 값은 구동 토크 ·
    힘)."""
    driver_torque_nmm: dict[str, float] = Field(default_factory=dict)
    """구동 → 토크 |값| 의 최대(N·mm)."""
    driver_torque_rms_nmm: dict[str, float] = Field(default_factory=dict)
    """구동 → 토크 RMS(N·mm)."""
    driver_force_n: dict[str, float] = Field(default_factory=dict)
    """미끄럼 구동 → 힘 |값| 의 최대(N). 토크와 칸을 나눈다."""
    driver_force_rms_n: dict[str, float] = Field(default_factory=dict)
    """미끄럼 구동 → 힘 RMS(N)."""
    motion_displacement_mm: dict[str, float] = Field(default_factory=dict)
    """바디 운동(바디 · 「바디 @ 좌표계」) → 변위 크기의 최대(mm)."""
    motion_velocity_mm_s: dict[str, float] = Field(default_factory=dict)
    """바디 운동 → 속도 크기의 최대(mm/s)."""
    motion_acceleration_mm_s2: dict[str, float] = Field(default_factory=dict)
    """바디 운동 → 가속도 크기의 최대(mm/s²)."""


class SimulationCreateForm(BaseModel):
    """multipart 의 글자 칸들. 파일은 따로 온다(`file`)."""

    spec: dict[str, Any]
    """`app/core/spec.py` 의 JobSpec — 라우트가 JSON 문자열로 받아 여기 넣는다."""
    workspace_slug: str | None = None
    name: str | None = Field(default=None, max_length=120)


class OntologyRefOut(BaseModel):
    """CompCore 가 이은 기준정보 객체 하나 — 내보낼 때의 사본(`study.json` 의 `ontology`)."""

    object_id: str = ""
    key: str = ""
    label: str
    type_slug: str = ""
    type_label: str = ""
    known: bool = False
    """우리 온톨로지(SP 코어 구독으로 받은 객체, ADR 0015)에 같은 타입 · 식별자의 객체가
    있나 — 있으면 화면이 그 객체로 잇는다. 「일반 태그」(`cc_tag`)처럼 CompCore 에만 있는
    것은 없다."""
    local_id: str = ""
    """그 객체의 **우리** id(`objects.id`) — 화면이 `/o/<타입>/<id>` 로 연다. `object_id` 는
    CompCore 쪽 id 라 여기서는 아무것도 못 가리킨다."""


class OntologyOwnerOut(BaseModel):
    """기준정보 칸의 주인 — CompCore 의 부품 · 지그."""

    kind: str = ""
    """`part` · `jig`."""
    id: str = ""
    name: str = ""


class OntologyLinkOut(OntologyRefOut):
    """부품 · 지그의 기준정보 칸 한 줄 — 「(부품) — 적용 모델: (객체)」."""

    on: OntologyOwnerOut = Field(default_factory=OntologyOwnerOut)
    relation: str = ""
    relation_label: str = ""


class StudyOntologyOut(BaseModel):
    """DOE 대상 작업에 이은 기준정보 — **「무엇의 해석인가」 를 폴더만 보고 안다**(CompCore
    2026-10-26). 그 전에 내보낸 폴더면 둘 다 비어 있다."""

    tags: list[OntologyRefOut] = Field(default_factory=list)
    links: list[OntologyLinkOut] = Field(default_factory=list)


class DoePointPreview(BaseModel):
    """가져오기 전에 보여 줄 한 줄 — **걸 수 있나, 아니면 왜 못 거나.**"""

    number: int
    params: dict[str, float | str]
    usable: bool
    skip_reason: str = ""
    case: str | None = None
    """해석 케이스로 나뉜 점(판 2)이면 그 사슬(끝 케이스의 이름) — 점 하나에 줄이 사슬
    수만큼"""


class DoePreviewOut(BaseModel):
    """폴더를 훑어 본 결과.

    **먼저 보여 주고 나서 건다** — 200개를 잘못 걸면 되돌리기 어렵다.
    """

    path: str
    study_id: str
    name: str
    factors: list[str]
    single: bool = False
    """설계 하나 — 인자가 0개인 폴더(CompCore v0.9.0 「해석용으로 내보내기」)."""
    method: str = ""
    seed: int | None = None
    points: list[DoePointPreview]
    usable: int
    skipped: int
    cases: list[CaseOut] = Field(default_factory=list)
    """첫 점이 해석 케이스로 나뉘었으면(판 2) 그 사슬들 — 가져오면 점마다 사슬 수만큼
    작업이다."""
    case: str | None = None
    """`conditions` 를 편 사슬."""
    suggested_modes: int | None = None
    """CAD 가 적어 보낸 모드 수 — 화면이 **미리 채우고 사람이 고친다.**

    조용히 쓰면 그쪽 기본값(6)이 우리 기본값(10)을 말없이 덮는다. 보여 주고 고르게 한다."""
    materials: list[str] = []
    """CAD 가 함께 보낸 재료 이름들. 비어 있으면 물성은 사람이 넣어야 한다 — 화면이 그 차이를
    말해 주지 않으면, 재료를 훑는 DOE 가 **이름만 다른 결과**로 돌아도 아무도 모른다."""
    suggested_recipe: str | None = None
    """CAD 가 적은 해석 종류(`modal` · `static` · `harmonic`). 화면이 레시피를 미리 고른다 —
    모달로 못 박아 두면 전단 이음 같은 정적 DOE 가 하중을 건너뛴 채 모달로 돈다."""
    suggested_element_size_mm: float | None = None
    suggested_element_size_from: Literal["cad", "compcore"] | None = None
    """그 크기가 어디서 왔나 — `cad` 사람이 적은 「전체」 메시 힌트 · `compcore` CompCore 가
    형상으로 셈한 제안(`mesh_suggestion`, 2026-10-23). 비면 크기가 없다."""
    suggested_element_size_basis: str | None = None
    """제안의 까닭(CompCore 의 말 그대로) — 제안일 때만."""
    suggested_order: str | None = None
    """CAD 가 「전체」 에 적은 요소 차수(`linear` · `quadratic`) — 창이 미리 채운다."""
    """CAD 가 「전체」 로 적은 요소 크기(mm). **CalculiX 는 이것이나 사람이 준 값이 있어야
    돈다** — 둘 다 없으면 설계점마다 메시 단계에서 멈춘다."""
    suggested_large_deflection: bool | None = None
    """CAD 가 정적에 적은 큰 변형 — 창이 미리 채운다(사람이 고칠 수 있다)."""
    suggested_frequency_range_hz: list[float] | None = None
    """CAD 가 모달에 적은 **찾을 주파수 범위**(Hz) — 그것이 먼저다(`modes.search`, 창은
    보여만 준다)."""
    ontology: StudyOntologyOut = Field(default_factory=StudyOntologyOut)
    """대상 작업에 이은 기준정보(태그 · 적용 모델 …) — 걸기 전에 무엇의 해석인가를 본다."""
    conditions: ConditionsOut | None = None
    """조건이 든 첫 점의 조건이 그 해석 종류에서 어떻게 다뤄지나(반영 · 넘김 · 막음). 조건 없는
    폴더면 비운다."""


class DoeEntryOut(BaseModel):
    """탐색기의 한 줄."""

    name: str
    path: str
    is_study: bool
    """`manifest.csv` 가 있나 — **가져올 수 있는 폴더인가.**"""
    modified_at: datetime | None = None


class DoeListingOut(BaseModel):
    path: str
    parent: str | None = None
    """한 칸 위. **뿌리 밖으로는 못 올라간다** — 그때는 없다."""
    entries: list[DoeEntryOut]
    truncated: bool = False
    is_study: bool = False
    roots: list[str] = Field(default_factory=list)
    """설정된 공용 폴더들. 화면이 뿌리를 고르는 데 쓴다."""


class DoeFoundOut(BaseModel):
    """찾은 스터디 폴더 하나 — `path` 를 미리 보기 · 가져오기에 그대로 쓴다."""

    name: str
    """폴더 이름 — CompCore 가 내보낸 것은 `<이름>-<스터디 id 앞 8자리>`."""
    path: str
    study_id: str
    """`study.json` 의 id — CompCore 의 스터디 id 이고 우리 `study_id` 와 같다."""
    study_name: str
    matched_by: Literal["id", "name"]
    modified_at: datetime | None = None
    """폴더가 마지막으로 바뀐 때 — 대개 CompCore 가 내보낸 때."""


class DoeFindOut(BaseModel):
    """공용 폴더에서 스터디를 **id 나 이름으로** 찾은 것(ADR 0010) — 경로를 모르는 사람과 AI
    용."""

    query: str
    found: list[DoeFoundOut]
    truncated: bool = False
    roots: list[str] = Field(default_factory=list)


class DoeImportRequest(BaseModel):
    path: str = Field(min_length=1)
    """가져올 폴더. **공용 폴더(DOE_ROOTS) 아래여야 한다.**

    브라우저가 파일을 올리는 것이 아니다 — 설계점 200개면 STEP 만 수십 MB 이고, 그 폴더는
    대개 공유 스토리지에 있다. 사람은 화면의 탐색기에서 고른다."""
    spec: dict[str, Any]
    """모든 점에 같은 스펙을 쓴다. 물성 · 모드 수 · 구속 영역 이름이 여기 들어간다."""
    workspace_slug: str | None = None
    numbers: list[int] | None = None
    """고른 점만. 비우면 걸 수 있는 전부."""
    name: str | None = Field(default=None, max_length=120)
    """작업 이름 — 비우면 폴더 이름(설계 하나) · 「폴더 pNNNN (변수 값)」. 새 작업 창이 설계점
    하나를 고를 때 쓴다."""


class StudyRerunRequest(BaseModel):
    """끝난 DOE 를 **모드 수만 바꿔** 다시 건다 — 비교가 끊긴 DOE 를 고치는 길."""

    modes: int = Field(ge=1, le=100)
    """새로 구할 탄성 모드 수. DOE 비교는 기준점의 앞 6개를 점마다 앞 10개 안에서 잇는다 —
    10 을 권한다."""


class DoeImportOut(BaseModel):
    study_id: str
    name: str
    created: list[uuid.UUID]
    skipped: list[DoePointPreview]
    notes: list[str] = Field(default_factory=list)
    """막지는 않지만 알아야 할 것 — 모드를 비교하는 수(6) 이하로만 구하면 끊길 수 있다 등."""


class StudySummaryOut(BaseModel):
    """DOE 한 벌 — 목록 한 줄."""

    study_id: str
    name: str
    factors: list[str]
    recipe: str = "modal"
    """가장 많은 점의 해석 종류. 한 스터디는 한 스펙으로 가져오므로 보통 하나다."""
    solvers: list[str] = Field(default_factory=list)
    """점들이 쓴 솔버. **둘이면 섞인 것이다** — 그 차이(몇 %)가 변수의 효과로 읽힐 수 있다."""
    points: int
    done: int
    failed: int
    running: int
    workspace_name: str | None = None
    owner_id: uuid.UUID | None = None
    """점들을 건 사람(가장 많이 건 사람) — 스터디를 게시 · 해제하는 주인."""
    owner_name: str | None = None
    published: int = 0
    """게시된 설계점 수. 남에게는 이것만 보인다."""
    auto_run_id: uuid.UUID | None = None
    """**자동 파이프라인의 실행 하나가 건 DOE** 면 그 실행 id(ADR 0018) — 목록 줄의 「자동」
    배지. 점(점 · 케이스마다 마지막 작업)에 붙은 실행 표시가 모두 한 실행일 때만 채운다 —
    표시가 없는 점(사람이 실패한 점을 다시 가져온 것)은 보지 않고, 두 실행이 섞였으면 비운다.
    이미 읽은 점에서 셈해 질의를 더하지 않는다."""
    folder: str = ""
    """그 설계점 작업들의 폴더(가장 많은 것) — 해석 작업과 한 폴더 공간이다."""
    created_at: datetime
    finished_at: datetime | None = None
    ontology: StudyOntologyOut = Field(default_factory=StudyOntologyOut)
    """대상 작업에 이은 기준정보 — 목록이 「적용 모델」 을 줄에 보인다."""


class StudyTableOut(BaseModel):
    """DOE 비교 표 — CSV 와 같은 머리 · 줄(`services.study_table`). **화면은 이것을
    클립보드로** 복사한다 — 사내 DRM 으로 파일을 내려받지 못하는 자리라, 엑셀에 붙여 넣는 길이
    하나다."""

    name: str
    head: list[str]
    rows: list[list[str]]


class ItemOut(BaseModel):
    """「해석」 목록의 한 줄 — **단일 해석 하나이거나 DOE 한 벌**(ADR 0014). DOE 설계점 · 메시
    수렴 수준은 줄로 서지 않는다(설계점은 DOE 줄을 펼쳐 본다)."""

    kind: Literal["job", "doe"]
    key: str
    """고르기 · 폴더 옮기기의 열쇠 — `job:<작업 id>` · `doe:<스터디 id>`."""
    job: SimulationSummaryOut | None = None
    study: StudySummaryOut | None = None


class ItemMoveRequest(BaseModel):
    """항목 여럿을 한 폴더로 — `job:<작업 id>` · `doe:<스터디 id>` 가 섞여도 된다."""

    ids: list[str] = Field(min_length=1, max_length=500)
    folder: str = Field(default="", max_length=255)


class StudyPointOut(BaseModel):
    """설계점 하나 — **바꾼 값과 그 결과를 한 줄에.** 비교는 이 줄들을 견주는 일이다."""

    simulation_id: uuid.UUID
    number: int
    case: str | None = None
    """해석 케이스로 나뉜 점(판 2)이면 그 사슬(끝 케이스의 이름) — 판 1 이면 비어 있다."""
    params: dict[str, float | str]
    """바꾼 값. **숫자만이 아니다** — 재료처럼 고르는 인자가 온다."""
    status: str
    error_code: str | None = None
    published: bool = False
    auto_run_id: uuid.UUID | None = None
    """자동 파이프라인이 건 점이면 그 실행 id — 「자동」 배지(`SimulationSummaryOut` 과
    같다)."""
    recipe: str = "modal"
    solver: str = "ansys"
    solve_on: str = "local"
    first_elastic_hz: float | None = None
    mass_kg: float | None = None
    mass_by_body: dict[str, float] = Field(default_factory=dict)
    """바디가 둘 이상이면 **바디마다** 질량(파트 이름 → kg). 지그와 부품은 같은 바디다 — 전체
    질량에 강체 지그까지 든다. 시편만 견주려면 그 바디의 값을 본다."""
    nodes: int | None = None
    frequencies: list[float] = Field(default_factory=list)
    """탄성 모드 주파수(앞에서부터). `k` 차 모드로 견주려면 이것이 있어야 한다."""
    # --- 정적 · 조화 — **늘 mm · MPa · N · Hz**(`app/core/values.py` 가 맞춘다). 결과 파일의
    # 단위가 솔버마다 달라서(Ansys 를 SI 로 돌리면 m · Pa) 여기서 맞추지 않으면 1000배 차이가
    # 숫자로만 보인다.
    max_displacement_mm: float | None = None
    max_von_mises_mpa: float | None = None
    max_equivalent_plastic_strain: float | None = None
    """정적 — 최대 등가 소성 변형률(무차원). 소성 재료로 푼 점에만 있다(항복하지 않았으면
    0)."""
    peak_hz: float | None = None
    peak_displacement_mm: float | None = None
    reactions_n: dict[str, list[float]] = Field(default_factory=dict)
    """변위를 준 영역 → 반력 합 `[Fx, Fy, Fz]`(N)."""
    bolts_n: dict[str, float] = Field(default_factory=dict)
    """볼트 → 끝의 볼트 힘(N, 인장이 양수) — 잠근 뒤 다른 하중까지 받은 값(`result.json` 의
    `bolts[이름].force_n`)."""
    probes_mm: dict[str, float] = Field(default_factory=dict)
    """측정점 → 값(mm). 정적은 변위 크기, 조화는 **그 자리 곡선의 봉우리** 진폭."""
    probe_vectors_mm: dict[str, list[float]] = Field(default_factory=dict)
    """정적 — 측정점 → 변위 성분(mm). 같은 자리 두 바디의 차가 미끄럼이다."""
    probe_peaks_hz: dict[str, float] = Field(default_factory=dict)
    """조화 — 측정점 → 그 자리 곡선의 봉우리 주파수(Hz)."""
    probe_grms: dict[str, float] = Field(default_factory=dict)
    """랜덤 진동 — 측정점 → 절대 가속도 1σ(g). 그때 `max_displacement_mm` · `probes_mm` 은 1σ
    변위다."""
    relative_mm: dict[str, list[float]] = Field(default_factory=dict)
    """정적 — 같은 자리 · 다른 바디의 두 측정점 「A - B」 → 변위 차(mm). 전단 이음의 미끄럼."""
    joint_force_n: dict[str, float] = Field(default_factory=dict)
    """다물체 — 조인트 → 반력(힘) 크기의 최대(N). 정해지지 않은 성분은 빼고 잰다."""
    joint_moment_nmm: dict[str, float] = Field(default_factory=dict)
    """다물체 — 조인트 → 반력 모멘트 크기의 최대(N·mm)."""
    driver_torque_nmm: dict[str, float] = Field(default_factory=dict)
    """다물체 — 구동 → 토크 |값| 의 최대(N·mm)."""
    driver_torque_rms_nmm: dict[str, float] = Field(default_factory=dict)
    """다물체 — 구동 → 토크 RMS(N·mm)."""
    driver_force_n: dict[str, float] = Field(default_factory=dict)
    """다물체 — 미끄럼 구동 → 힘 |값| 의 최대(N). 토크와 칸을 나눈다."""
    driver_force_rms_n: dict[str, float] = Field(default_factory=dict)
    """다물체 — 미끄럼 구동 → 힘 RMS(N)."""
    motion_displacement_mm: dict[str, float] = Field(default_factory=dict)
    """다물체 — 바디 운동 → 변위 크기의 최대(mm)."""
    motion_velocity_mm_s: dict[str, float] = Field(default_factory=dict)
    """다물체 — 바디 운동 → 속도 크기의 최대(mm/s)."""
    motion_acceleration_mm_s2: dict[str, float] = Field(default_factory=dict)
    """다물체 — 바디 운동 → 가속도 크기의 최대(mm/s²)."""
    mode_mass: list[dict[str, float]] = Field(default_factory=list)
    """모달 — `frequencies` 와 같은 차례로 모드마다 방향(X · Y · Z) → **유효질량비**(0~1). 표가
    없으면 빈 칸이다(자유-자유는 탄성 모드의 값이 0 이다)."""
    mode_probes: list[dict[str, float]] = Field(default_factory=list)
    """모달 — `frequencies` 와 같은 차례로 모드마다 측정점 → **그 자리에서 얼마나 움직이나**
    (그 측정점이 가장 크게 움직인 모드 대비 0~1 — 실측 맞추기와 같은 셈,
    `core/measured.visibility`)."""


class ModeTrackOut(BaseModel):
    """기준 설계점의 모드 하나가 다른 점들에서 몇 번 모드인가.

    **순번으로 견주지 않는다.** 치수가 바뀌면 모드 순서가 뒤바뀌고(mode crossing), 그때
    「2차 대 두께」 는 서로 다른 모드를 이은 선이 된다.
    """

    reference: int
    """기준 설계점에서의 탄성 모드 번호(1차 · 2차 …)."""
    numbers: dict[int, int]
    """설계점 번호 → 그 점에서의 모드 번호. 못 이은 점은 빠진다."""
    confidence: dict[int, float]
    """설계점 번호 → MAC(0~1). 못 이었으면 가장 높았던 값."""


class StudyOut(BaseModel):
    study_id: str
    name: str
    factors: list[str]
    cases: list[str] = Field(default_factory=list)
    """해석 케이스로 나뉜 DOE(판 2)의 사슬들 — 둘 이상이면 비교 · 분석은 **한 케이스씩** 한다
    (`case`). 판 1 이면 비어 있다."""
    case: str | None = None
    """이 응답이 담은 사슬 — 물은 것, 없으면 첫 사슬."""
    recipe: str = "modal"
    """가장 많은 점의 해석 종류 — 화면이 이것으로 비교 화면을 가른다."""
    solvers: list[str] = Field(default_factory=list)
    """점들이 쓴 솔버. 둘이면 섞인 것이다."""
    points: list[StudyPointOut]
    owner_id: uuid.UUID | None = None
    owner_name: str | None = None
    published: int = 0
    reference_point: int | None = None
    """모드를 잇는 기준이 된 설계점. 지문이 있는 첫 점이다."""
    tracks: list[ModeTrackOut] = Field(default_factory=list)
    ontology: StudyOntologyOut = Field(default_factory=StudyOntologyOut)
    """대상 작업에 이은 기준정보(태그 · 부품 · 지그의 기준정보 칸) — 가져올 때의 사본."""


# --- DOE 분석 — 화면의 「다변수」 탭과 같은 표 · 같은 셈(`analysis.py`) ----------------------


class AnalysisColumnOut(BaseModel):
    """분석이 쓰는 열 하나 — 조건 · 목표 · 격자에 이 `key` 를 쓴다."""

    key: str
    """`factor:<변수>` · `mode:<기준 차수>` · `max_mm` · `max_mpa` · `reaction:<영역>` ·
    `bolt:<볼트>` · `probe:<이름>` · 다물체 `joint-force:<조인트>` · `driver-torque:<구동>` ·
    `driver-force:<구동>` · `motion:<바디>` · `mass_kg` …"""
    label: str
    unit: str
    kind: Literal["factor", "result"]
    numeric: bool
    """글자 값(재료 이름 같은 것)이 섞인 변수는 범주다 — 상관을 셈하지 않는다."""


class EffectLevelOut(BaseModel):
    level: float | str
    """수준 값. 수준이 많은 숫자 변수는 구간(「2~3.1」)이다."""
    mean: float
    min: float
    max: float
    count: int


class EffectOut(BaseModel):
    """주효과 — 변수의 수준마다 결과의 평균 · 최소 · 최대(다른 변수는 섞인 채로)."""

    factor: str
    result: str
    levels: list[EffectLevelOut]
    spread: float | None = None
    """수준별 평균의 최대 - 최소(결과의 단위)."""
    spread_pct: float | None = None
    """그 폭을 결과 평균에 견준 % — 변수끼리 견주는 민감도다."""
    correlation: float | None = None
    """피어슨 상관(숫자 변수만, 셋 이상). 부호가 방향이다."""


class FactorRankOut(BaseModel):
    factor: str
    spread_pct: float | None = None
    correlation: float | None = None


class SensitivityOut(BaseModel):
    """결과 하나에 대해 **어느 변수가 가장 많이 움직이나** — 폭(%)이 큰 차례."""

    result: str
    factors: list[FactorRankOut]


class RangeOut(BaseModel):
    result: str
    min: float
    max: float
    min_point: int
    max_point: int


class ChosenPointOut(BaseModel):
    number: int
    simulation_id: uuid.UUID
    params: dict[str, float | str]
    values: dict[str, float | str | None]
    """목표 · 조건 열의 값."""


class ChoiceOut(BaseModel):
    """조건을 만족하는 점과 그중 목표가 가장 좋은 점."""

    objective: str | None = None
    goal: Literal["min", "max"] = "min"
    where: list[str] = Field(default_factory=list)
    feasible: int
    """조건을 만족한 끝난 점 수."""
    best: ChosenPointOut | None = None
    ranked: list[ChosenPointOut] = Field(default_factory=list)
    """목표 차례로 앞의 다섯(목표가 없으면 만족한 점 앞의 다섯)."""


class PairGridOut(BaseModel):
    """두 변수의 수준마다 결과 평균 — `z[j][i]` 는 `ys[j]` 행 · `xs[i]` 열. 빈 칸은 `None`."""

    x: str
    y: str
    result: str
    xs: list[float | str]
    ys: list[float | str]
    z: list[list[float | None]]
    complete: bool
    """모든 조합에 값이 있나(전 조합 설계)."""


class StudyAnalysisOut(BaseModel):
    """DOE 분석 — 민감도 · 주효과 · 결과마다 최소 · 최대 점, (주면) 조건을 건 최적점 · 격자."""

    study_id: str
    name: str
    recipe: str
    done: int
    total: int
    columns: list[AnalysisColumnOut]
    sensitivity: list[SensitivityOut]
    effects: list[EffectOut]
    ranges: list[RangeOut]
    choice: ChoiceOut | None = None
    pair: PairGridOut | None = None
    notes: list[str] = Field(default_factory=list)


class PublishOut(BaseModel):
    """스터디 게시 · 해제의 결과."""

    points: int
    """바꾼 대상이 된 설계점(내가 건 점) 수."""
    jobs: int
    """실제로 바뀐 작업 수 — 메시 수렴 수준까지 센다."""


class RemovedOut(BaseModel):
    """작업 · 스터디 지우기의 결과."""

    jobs: int
    """내린 작업 수 — 메시 수렴 수준 · 설계점의 앞선 시도까지 센다."""
    bytes_freed: int
    """지운 작업 폴더의 크기."""
    points: int | None = None
    """지운 설계점 수(스터디를 지울 때만)."""


class RecipeOut(BaseModel):
    """화면이 새 작업 폼을 그리는 데 쓰는 레시피 목록과 JSON 스키마."""

    name: str
    runnable: bool
    schema_: dict[str, Any] = Field(alias="schema")
    model_config = ConfigDict(populate_by_name=True)


# --- 워커 · 솔버 -------------------------------------------------------------------


class WorkerJobOut(BaseModel):
    """워커가 지금 붙든 작업."""

    id: uuid.UUID
    name: str
    status: str
    recipe: str
    solver: str
    started_at: datetime | None = None
    cancelling: bool = False


WorkerState = Literal["idle", "busy", "stopping", "stopped", "lost"]


class SimulationWorkerOut(BaseModel):
    """워커 하나 — 살아 있나 · 무엇을 집나 · 무엇이 깔렸나 · 지금 무엇을 하나."""

    id: str
    hostname: str
    pid: int
    version: str
    executor: str
    solvers: list[str]
    """집는 솔버. **비면 전부.**"""
    places: list[str]
    """집는 풀 곳 — `local`(이 서버에서 푸는 작업) · `ste`(STE 클러스터로 푸는 작업). **비면 둘
    다**(`SIMULATION_PLACES` 를 안 준 워커 · 옛 워커). 워커가 적은 값이다(ADR 0020)."""
    tools: dict[str, Any]
    """그 워커가 기동 때 찾은 도구 `{gmsh, ccx, ansys, exudyn}` — Exudyn 은 경로가 아니라
    판이다."""
    state: WorkerState
    """`lost` 는 신호가 끊긴 것 — 워커가 적은 값이 아니라 서버가 판정한다."""
    started_at: datetime
    last_seen_at: datetime
    silent_seconds: float
    job: WorkerJobOut | None = None


class SolverQueueOut(BaseModel):
    """솔버 하나의 줄 — **기다리는 작업이 있는데 집을 워커가 없으면** 영원히 안 움직인다."""

    solver: str
    queued: int
    running: int
    oldest_queued_seconds: float | None = None
    workers_alive: int
    """이 솔버를 집는 살아 있는 워커 수(「전부」 를 집는 워커 포함)."""
    workers_by_place: dict[str, int] = Field(default_factory=dict)
    """그 가운데 풀 곳마다 집는 워커 수(`local` · `ste`, ADR 0020) — 둘 다 집는 워커는 양쪽에
    센다. 「CalculiX 워커가 하나뿐」 알림은 STE 전용 워커를 빼고 `local` 로 센다."""


class PlaceGapOut(BaseModel):
    """그 솔버의 그 풀 곳 작업이 기다리는데 **그것을 집는 살아 있는 워커가 없다** — 그 솔버를
    집는 워커는 있지만 풀 곳(`SIMULATION_PLACES`)이 다르다(ADR 0020). 운영자가 그 풀 곳을
    집는 워커를 실행할 때까지 움직이지 않는다. 작업 상세의 대기 까닭(`QueueOut.held`)과 같은
    판정이다."""

    solver: str
    place: Literal["local", "ste"]
    queued: int


class LicenseHolderOut(BaseModel):
    """Ansys 라이선스를 쥐고 있을 작업 — **모델링(Mechanical) · 솔버 단계**."""

    simulation_id: uuid.UUID
    name: str
    status: str
    worker_id: str | None = None
    started_at: datetime | None = None


class WorkersOut(BaseModel):
    """서버 화면의 「워커 · 솔버」 — 워커 · 솔버별 줄 · 라이선스를 쥔 작업."""

    workers: list[SimulationWorkerOut]
    queues: list[SolverQueueOut]
    place_gaps: list[PlaceGapOut]
    """풀 곳이 맞는 워커가 없어 기다리는 작업(솔버 · 풀 곳마다) — 비면 그런 일이 없다."""
    license_holders: list[LicenseHolderOut]
    """**해석 작업 기준**이다 — 사람이 따로 연 Mechanical 이나 다른 플랫폼이 쥔 것은 못
    본다."""
    alive: int


class SteQueueOut(BaseModel):
    """STE 대기열 요약 — STE 가 준 것만 찬다(못 읽은 칸은 비운다 — 모름). 노드 · 코어는 STE
    의 `GET /api/cluster`(`slurm.cluster_info()`), 내 잡 수는 `GET /api/jobs?mine=1` 의
    `counts` 에서 온다(STE 소스로 확인, 2026-12-19). 클러스터 전체의 대기 · 실행 잡 수와
    파티션은 STE 가 주지 않는다."""

    nodes_total: int | None = None
    nodes_idle: int | None = None
    """놀고 있는(응답하는 idle) 노드 수."""
    cpus_total: int | None = None
    cpus_allocated: int | None = None
    """STE 의 `cpus_alloc`."""
    cpus_idle: int | None = None
    """`cpus_total - cpus_allocated` — 이 서버가 셈한다."""
    max_ncpu: int | None = None
    """한 잡이 청할 수 있는 스레드 상한(가장 큰 노드의 CPU 수) — calculix 앱의 `ncpu` 상한."""
    slurm_version: str | None = None
    mine_pending: int | None = None
    """이 사람의 STE 잡 중 대기 — STE 웹 · 다른 도구로 낸 것까지."""
    mine_running: int | None = None
    """이 사람의 STE 잡 중 실행 · 취소 중."""


class SolvePlaceOut(BaseModel):
    """풀 곳 하나를 **지금 이 사람이** 고를 수 있나(요청서 E-2). 못 고르면 까닭을 그대로
    보인다."""

    place: Literal["local", "ste"]
    label: str
    available: bool
    reason: str | None = None
    queue: SteQueueOut | None = None
    note: str = ""
    allowed: bool = True
    """이 사람에게 이 풀 곳이 허용됐나 — STE 는 시스템 관리자가 사람마다 켠다(2026-12-20
    사용자 결정, 관리 › 계정). 거짓이면 `available` 도 거짓이고 STE 를 묻지 않았다(그 사람
    명의로 토큰을 받지 않는다). 설정이 없는 서버는 허용과 상관없이 「설정 없음」 이
    까닭이다."""


class RetryIn(BaseModel):
    """다시 걸 때 풀 곳을 바꾼다 — STE 가 안 돼 실패한 작업을 「이 서버에서 다시」(요청서 E-2).
    비우면 그대로."""

    solve_on: Literal["local", "ste"] | None = None


class SolverAvailabilityOut(BaseModel):
    """솔버 하나를 지금 쓸 수 있나 — 작업을 거는 화면이 묻는다(관리자가 아니어도)."""

    solver: str
    workers_alive: int
    queued: int
    workers_by_place: dict[str, int] = Field(default_factory=dict)
    """풀 곳마다(`local` · `ste`) 이 솔버를 집는 살아 있는 워커 수 — 둘 다 집는 워커는 양쪽에
    센다(ADR 0020). 작업을 거는 화면이 **고른 풀 곳을 집는 워커가 없다**고 미리 말한다.
    `workers_alive` 처럼 서버가 모르면 값마다 -1 이다."""


class CapabilityNote(BaseModel):
    """조건이 붙은 항목 — 받되 그때만 쓰이거나 다르게 풀린다(`app/core/capabilities.py`)."""

    name: str
    note: str


class AnalysisCapabilitiesOut(BaseModel):
    """해석 하나에서 받는 것 — 묶음마다 종류(CompCore 의 `type` 이름), 읽는 해석 설정 칸, 재료
    모델. 표에 없는 것은 막거나 그 해석에서 쓰지 않는다.

    기구 다섯 묶음(`joints` · `force_elements` · `drivers` · `body_loads` · `histories`)은
    **다물체 동역학의 장에만** 싣는다(ADR 0017). 구조 해석의 장에서는 칸째 빠진다 — 빈 목록은
    「아무것도 받지 않음」 이고, 없으면 CompCore 가 거르지 않는다(경로가 설정되지 않은 칸을
    빼고 낸다)."""

    constraints: list[str | CapabilityNote]
    loads: list[str | CapabilityNote]
    contacts: list[str | CapabilityNote]
    initial: list[str | CapabilityNote]
    joints: list[str | CapabilityNote] | None = Field(
        default=None, description="받는 조인트 종류(다물체만)"
    )
    force_elements: list[str | CapabilityNote] | None = Field(
        default=None, description="받는 힘 요소 종류(다물체만)"
    )
    drivers: list[str | CapabilityNote] | None = Field(
        default=None, description="받는 구동 종류 — 구동 줄의 `kind`(다물체만)"
    )
    body_loads: list[str | CapabilityNote] | None = Field(
        default=None, description="받는 바디 외력 종류(다물체만)"
    )
    histories: list[str | CapabilityNote] | None = Field(
        default=None, description="받는 시간 이력 종류(다물체만)"
    )
    fields: dict[str, list[str]]
    materials: list[str]
    follows: list[str] = Field(
        default_factory=list,
        description="앞 케이스로 올 수 있는 해석(판 2 의 사슬) — 비면 첫 케이스로만",
    )


class CapabilitiesOut(BaseModel):
    """능력표 한 장 — **솔버 하나**(CompCore 해석-확장-설계 5장). CompCore 가 관리 화면에서
    불러 복사본을 두고, 케이스의 대상 솔버로 저장 · 내보내기 때 거른다."""

    receiver: str = Field(description="받는 쪽 설치 이름(`app_slug`)")
    solver: str = Field(description="작업 스펙의 `solver` 값 — calculix · ansys · exudyn")
    version: str | None = Field(
        description="솔버 판(Ansys 「2025 R2」 · Exudyn 「1.14.6」) — 모르면 비운다"
    )
    receiver_version: str = Field(description="이 설치의 판 — 복사본을 바꿀 때를 안다")
    contract: list[int] = Field(description="받는 조건 판(`schema_version`)")
    analyses: dict[str, AnalysisCapabilitiesOut]


# --- 메시 수렴 ----------------------------------------------------------------------


class ConvergenceRequest(BaseModel):
    """같은 설계점을 **요소 크기만 바꿔** 다시 푼다 — 수준마다 작업 하나.

    `ratios` 가 기본이다 — **원래 대비 비율**(예: 0.7 · 0.5)로 전체 크기와 CAD 가 크기를 적은
    파트 · 면을 모두 같은 비율로 줄인다. 원래 작업의 크기를 몰라도 사람이 mm 를 맞춰 칠 일이
    없다. `sizes_mm` 는 옛 방식이다(전체 크기를 mm 로 — 파트 · 면은 그 비율로 따라간다).
    """

    ratios: list[float] | None = Field(default=None, min_length=1, max_length=4)
    """원래 대비 정련 비율. 1 보다 작으면 촘촘하게, 크면 성기게."""
    sizes_mm: list[float] | None = Field(default=None, min_length=1, max_length=4)
    """(옛 방식) 새로 풀 전체 요소 크기들(mm)."""
    solver: Literal["ansys", "calculix"] | None = None
    """비우면 원래 작업의 솔버. **솔버를 바꾸면 그 차이(몇 %)가 메시 차이로 읽힌다** — 그래서
    판정은 한 솔버의 수준끼리만 하고, 원래 크기도 그 솔버로 다시 푼다(CalculiX 로 점검하면
    Ansys 라이선스를 쓰지 않는다)."""

    @model_validator(mode="after")
    def _one_way(self) -> ConvergenceRequest:
        if (self.ratios is None) == (self.sizes_mm is None):
            raise ValueError("ratios 와 sizes_mm 중 하나만 줍니다")
        # services.MIN_RATIO · MAX_RATIO 와 같다 — 열 배 촘촘하게(요소 수 천 배)부터 두 배
        # 성기게까지.
        if self.ratios is not None and any(not 0.1 <= one <= 2 for one in self.ratios):
            raise ValueError("비율은 0.1 이상 2 이하여야 합니다")
        return self


class ConvergenceLevelOut(BaseModel):
    """수준 하나 = 요소 크기 하나 = 작업 하나."""

    simulation_id: uuid.UUID
    element_size_mm: float | None = None
    nodes: int | None = None
    status: str
    solver: str
    is_original: bool = False
    local_scale: float = 1.0
    """CAD 가 적은 파트 · 면 요소 크기에 곱한 배율(비례 정련). 원래 작업은 1 이다."""
    ratio: float | None = None
    """원래 대비 전체 크기 비율. 원래 작업은 1, 원래 크기를 모르면 없다."""


class ConvergenceLocalSizeOut(BaseModel):
    """CAD 가 요소 크기를 적은 자리 하나 — 점검 수준마다 같은 비율로 줄어든다."""

    name: str
    kind: Literal["part", "face"]
    """파트(파트별 설정) · 면(국부 메시)."""
    size_mm: float
    """원래 작업이 쓴 크기(mm). CAD 가 선언한 계의 값을 mm 로 바꿨다."""


ConvergenceStatus = Literal[
    "converged", "not_converged", "oscillating", "diverging", "insufficient"
]


class ConvergenceMetricOut(BaseModel):
    """견준 값 하나와 그 판정(`app/core/convergence.py`)."""

    key: str
    label: str
    unit: str
    values: list[float | None]
    """`levels` 와 같은 순서."""
    status: ConvergenceStatus
    tolerance_pct: float
    change_pct: float | None = None
    """가장 촘촘한 두 수준의 상대 변화(%)."""
    order: float | None = None
    """관측 수렴 차수 — 수준이 셋 이상이어야 잰다."""
    gci_pct: float | None = None
    """격자 수렴 지수(%) — 가장 촘촘한 메시의 값이 무한히 촘촘한 값과 얼마나 다를 수 있나."""
    extrapolated: float | None = None
    note: str = ""


class ConvergenceOut(BaseModel):
    original_id: uuid.UUID
    recipe: str
    base_size_mm: float | None = None
    """원래 작업이 실제로 쓴 전역 요소 크기 — 화면이 줄일 크기를 이것으로 제안한다."""
    levels: list[ConvergenceLevelOut]
    """절점 수가 적은 것(성긴 것)부터."""
    metrics: list[ConvergenceMetricOut]
    notes: list[str] = Field(default_factory=list)
    """판정을 읽을 때 알아야 할 것 — 솔버가 섞였다 · 접촉 강성이 크기를 따라간다 등."""
    local_sizes: list[ConvergenceLocalSizeOut] = Field(default_factory=list)
    """CAD 가 요소 크기를 적은 파트 · 면 — 점검 창이 수준마다 몇 mm 가 되는지 미리 보인다."""


# --- 실측 ---------------------------------------------------------------------------


class ResonanceMatchOut(BaseModel):
    """실측 공진 하나와 그 짝 — **센서 자리에서 움직이는 모드 중** 가장 가까운 것."""

    probe: str | None = None
    measured_hz: float
    mode: int | None = None
    """짝지은 모드의 전체 번호. 창(±25%) 안에 없으면 비운다 — 억지로 짓지 않는다."""
    elastic_number: int | None = None
    analysis_hz: float | None = None
    diff_pct: float | None = None
    visibility: float | None = None
    """그 모드가 센서 자리에서 얼마나 움직이나(그 자리 최대에 대한 비)."""
    ambiguous: bool = False
    """10% 안에 후보가 둘 이상 — 짝이 확실하지 않다."""


class FrequencyComparisonOut(BaseModel):
    matches: list[ResonanceMatchOut]
    mean_abs_pct: float | None = None
    max_abs_pct: float | None = None
    explanation: str = ""
    suggested_modulus_gpa: float | None = None


class FrfComparisonOut(BaseModel):
    """측정점 하나의 FRF — 실측과 해석을 **같은 물리량 · 같은 단위**로 겹친다."""

    probe: str
    quantity: str
    """displacement · velocity · acceleration — 해석 변위를 실측 물리량으로 옮겨 견준다."""
    unit: str
    measured: list[list[float]]
    """`[[Hz, 진폭], …]` — 화면에 실을 만큼 솎았다(봉우리는 남긴다)."""
    analysis: list[list[float]]
    measured_peak_hz: float | None = None
    analysis_peak_hz: float | None = None
    peak_diff_pct: float | None = None
    amplitude_ratio: float | None = None
    """해석 봉우리 / 실측 봉우리. 가진력으로 나눈 FRF 면 비운다."""
    measured_damping: float | None = None
    """실측 곡선의 반전력 대역에서 잰 감쇠비."""
    analysis_damping: float | None = None
    suggested_damping: float | None = None
    note: str = ""


class StaticMatchOut(BaseModel):
    probe: str | None = None
    kind: str
    """displacement · strain"""
    component: str
    """x · y · z · magnitude"""
    measured: float
    analysis: float | None = None
    unit: str
    """변위는 mm, 변형률은 무차원(빈 글자)."""
    diff_pct: float | None = None
    note: str = ""


class StaticComparisonOut(BaseModel):
    matches: list[StaticMatchOut]
    mean_abs_pct: float | None = None
    explanation: str = ""
    suggested_modulus_gpa: float | None = None


class ComparisonOut(BaseModel):
    """실측 한 벌과 작업 하나의 결과를 견준 것 — **읽을 때 견준다**(저장하지 않는다)."""

    recipe: str
    frequency: FrequencyComparisonOut | None = None
    frf: list[FrfComparisonOut] = Field(default_factory=list)
    static: StaticComparisonOut | None = None
    skipped: list[str] = Field(default_factory=list)
    """그 레시피로 못 견주는 종류와 그 까닭."""
    score_pct: float | None = None
    """차이의 절댓값 평균(%) — 스터디가 설계점을 줄 세운다."""


class MeasurementOut(BaseModel):
    id: uuid.UUID
    label: str
    original_name: str
    simulation_id: uuid.UUID | None = None
    study_id: str | None = None
    kinds: list[str]
    probes: list[str]
    rows: int
    created_at: datetime
    created_by_id: uuid.UUID | None = None
    """올린 사람 — 그 사람과 시스템 관리자만 내린다."""
    created_by_name: str | None = None
    comparison: ComparisonOut | None = None
    """작업에서 물었을 때 그 작업의 결과와 견준 것. 결과가 아직 없으면 비운다."""


class StudyMatchOut(BaseModel):
    """설계점 하나가 실측에 얼마나 가까운가."""

    simulation_id: uuid.UUID
    number: int
    params: dict[str, float | str]
    status: str
    score_pct: float | None = None


class StudyMeasurementOut(MeasurementOut):
    points: list[StudyMatchOut] = Field(default_factory=list)
    best_point: int | None = None
    """실측에 가장 가까운 설계점 번호 — 물성 · 감쇠를 훑은 DOE 면 그 값이 차이를 설명한다."""
    explanation: str = ""


# --- 주파수 요구 조건 — 목표 주파수 · 회피 대역(`frequency.py`, 2026-11-16) ----------------


class FrequencyTarget(BaseModel):
    """**목표 주파수** — 추적한 모드 하나를 목표 ± 허용 안에 둔다."""

    kind: Literal["target"] = "target"
    label: str = Field(default="", max_length=120)
    mode: int = Field(ge=1, le=50)
    """맞출 모드 — 기준 설계점의 탄성 모드 차수(형상으로 이은 모드, 순번이 아니다)."""
    target_hz: float = Field(gt=0, le=1e7)
    tolerance_pct: float = Field(ge=0, le=100)


class FrequencyBand(BaseModel):
    """**회피 대역** — 판정 대상 모드가 대역(± 이격 여유) 밖에 있어야 한다.

    판정 대상은 실제로 들뜨는 모드다 — 유효질량비(가진 방향) 또는 측정점 움직임이 문턱을
    넘는 모드. 둘 다 끄면 모든 모드가 대상이다."""

    kind: Literal["band"] = "band"
    label: str = Field(default="", max_length=120)
    low_hz: float = Field(gt=0, le=1e7)
    high_hz: float = Field(gt=0, le=1e7)
    margin_pct: float = Field(default=0, ge=0, le=100)
    """이격 여유 — 대역 끝에서 이만큼(%) 더 떨어져야 한다."""
    mass_filter: bool = True
    mass_direction: Literal["X", "Y", "Z"] = "Z"
    mass_min_pct: float = Field(default=5, ge=0, le=100)
    probe_filter: bool = False
    probe: str | None = Field(default=None, max_length=120)
    """측정점 이름. 비우면 측정점 가운데 가장 크게 움직인 값으로 본다."""
    probe_min_pct: float = Field(default=20, ge=0, le=100)

    @model_validator(mode="after")
    def _ordered(self) -> FrequencyBand:
        if self.high_hz <= self.low_hz:
            raise ValueError("회피 대역의 상한이 하한보다 커야 합니다.")
        return self


FrequencyRequirement = Annotated[FrequencyTarget | FrequencyBand, Field(discriminator="kind")]

#: 판정 — 적합 · 대역 침범(목표 충족, 회피 대역에 걸림) · 목표 이탈(대역 회피, 목표 벗어남) ·
#: 부적합(둘 다) · 판정 보류(끝나지 않았거나 그 모드를 잇지 못함).
FrequencyVerdict = Literal[
    "conform", "band_violation", "target_deviation", "nonconform", "pending"
]


class FrequencyRequirementsIn(BaseModel):
    requirements: list[FrequencyRequirement] = Field(default_factory=list, max_length=20)


class FrequencyModeOut(BaseModel):
    """설계점의 모드 하나 — 주파수와 판정에서의 역할."""

    index: int
    """그 설계점의 탄성 모드 차례(1부터)."""
    track: int | None = None
    """형상으로 이은 기준 차수. 못 이었으면 None."""
    frequency_hz: float
    mass_pct: dict[str, float] = Field(default_factory=dict)
    probe_pct: dict[str, float] = Field(default_factory=dict)
    role: Literal["target", "judged", "excluded"]
    """목표 주파수 대상 · 회피 대역 판정 대상 · 판정 제외."""
    bands: list[int] = Field(default_factory=list)
    """이 모드를 판정 대상으로 삼는 회피 대역(요구 조건의 차례). 대역마다 거르는 기준이 달라
    — Z 가진 대역의 대상이 Y 가진 대역에서는 제외일 수 있다."""
    in_band: bool = False
    """**판정 대상으로 삼는 회피 대역** 안인가. 대상이 아닌 대역 안에 든 것은 세지 않는다
    (그 대역의 판정에 들지 않으므로)."""
    reason: str = ""


class FrequencyTargetResultOut(BaseModel):
    requirement: int
    """요구 조건의 차례(0부터)."""
    index: int | None = None
    frequency_hz: float | None = None
    error_pct: float | None = None
    ok: bool = False
    note: str | None = None
    """판정하지 못한 까닭(그 모드를 잇지 못함 등)."""


class FrequencyBandResultOut(BaseModel):
    requirement: int
    closest_index: int | None = None
    closest_track: int | None = None
    closest_hz: float | None = None
    margin_pct: float | None = None
    """대역 끝까지의 이격률(%). 대역 안이면 0."""
    inside: bool = False
    ok: bool = True
    judged: int = 0
    """판정 대상 모드 수."""


class FrequencySensitivityOut(BaseModel):
    """맞출 모드가 설계 변수에 얼마나 민감한가 — 이웃 설계점 사이의 기울기."""

    factor: str
    hz_per_unit: float
    equivalent: float | None = None
    """목표 허용 폭(± Hz)에 해당하는 변수 폭(±) — 이 공차 안이어야 목표를 지킨다."""


class FrequencyPointOut(BaseModel):
    simulation_id: uuid.UUID
    number: int
    params: dict[str, float | str]
    status: str
    verdict: FrequencyVerdict
    mass_kg: float | None = None
    targets: list[FrequencyTargetResultOut] = Field(default_factory=list)
    bands: list[FrequencyBandResultOut] = Field(default_factory=list)
    modes: list[FrequencyModeOut] = Field(default_factory=list)
    sensitivity: list[FrequencySensitivityOut] = Field(default_factory=list)


class FrequencyCrossingOut(BaseModel):
    """한 설계 변수를 따라 이웃 설계점 사이를 곧게 이은 선이 기준을 지나는 자리."""

    kind: Literal["target", "band_edge"]
    requirement: int
    track: int
    factor: str
    value: float
    """그 변수의 값(보간)."""
    fixed: dict[str, float | str]
    """나머지 변수 — 이 값들을 둔 선 위다."""
    level_hz: float
    label: str


class FrequencyEstimateOut(BaseModel):
    """DOE 에 없는 자리의 보간 추정 — 모든 요구를 만족할 것으로 보이는 자리."""

    params: dict[str, float | str]
    margin_pct: float | None = None
    closest: str | None = None
    mass_kg: float | None = None
    text: str


class FrequencyCheckOut(BaseModel):
    study_id: str
    requirements: list[FrequencyRequirement] = Field(default_factory=list)
    saved: bool = False
    """저장된 요구 조건으로 셈했나(아니면 미리보기)."""
    updated_at: datetime | None = None
    updated_by_name: str | None = None
    factors: list[str] = Field(default_factory=list)
    probes: list[str] = Field(default_factory=list)
    """스터디에 나온 측정점 — 회피 대역의 측정점 기준에 쓴다."""
    tracks: list[int] = Field(default_factory=list)
    """고를 수 있는 기준 차수(형상으로 이은 모드)."""
    tracked: bool = True
    """모드를 형상으로 이었나 — 아니면 차례로 셌다."""
    counts: dict[str, int] = Field(default_factory=dict)
    points: list[FrequencyPointOut] = Field(default_factory=list)
    crossings: list[FrequencyCrossingOut] = Field(default_factory=list)
    estimate: FrequencyEstimateOut | None = None
    notes: list[str] = Field(default_factory=list)
