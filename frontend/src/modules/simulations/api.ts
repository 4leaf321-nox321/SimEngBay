/**
 * 해석 작업 API. 타입은 서버가 낸 스키마에서 온다 — **손으로 적지 않는다.**
 *
 *     cd backend  ; python scripts/export_openapi.py
 *     cd frontend ; npm run api:types
 */

import { api, downloadFile, fetchBytes } from '@/shared/api/client'
import type { Page } from '@/shared/api/paging'
import type { components } from '@/shared/api/schema'
import type { FolderApi, FolderRow } from '@/shared/folders/paths'

export type Simulation = components['schemas']['SimulationOut']
export type SimulationSummary = components['schemas']['SimulationSummaryOut']
export type Stage = components['schemas']['StageOut']
export type Artifact = components['schemas']['ArtifactOut']
export type Recipe = components['schemas']['RecipeOut']
export type DoePreview = components['schemas']['DoePreviewOut']
export type DoePointPreview = components['schemas']['DoePointPreview']
export type DoeImport = components['schemas']['DoeImportOut']
export type DoeListing = components['schemas']['DoeListingOut']
export type DoeEntry = components['schemas']['DoeEntryOut']
export type StudySummary = components['schemas']['StudySummaryOut']
export type Study = components['schemas']['StudyOut']
export type StudyOntology = components['schemas']['StudyOntologyOut']
export type StudyPoint = components['schemas']['StudyPointOut']
export type ModeTrack = components['schemas']['ModeTrackOut']
/** 주파수 요구 판정 — 목표 주파수 · 회피 대역(서버가 셈한다, `frequency.py`). */
export type FrequencyCheck = components['schemas']['FrequencyCheckOut']
export type FrequencyPoint = components['schemas']['FrequencyPointOut']
export type FrequencyMode = components['schemas']['FrequencyModeOut']
export type FrequencyCrossing = components['schemas']['FrequencyCrossingOut']
export type FrequencyRequirementInput = NonNullable<
  components['schemas']['FrequencyRequirementsIn']['requirements']
>[number]
export type WorkersOverview = components['schemas']['WorkersOut']
export type WorkerRow = components['schemas']['SimulationWorkerOut']
export type SolverAvailability = components['schemas']['SolverAvailabilityOut']
/** 풀 곳마다 지금 이 사람이 고를 수 있나(요청서 E-2). */
export type SolvePlace = components['schemas']['SolvePlaceOut']
export type Convergence = components['schemas']['ConvergenceOut']
export type ConvergenceLocalSize = components['schemas']['ConvergenceLocalSizeOut']
export type ConditionsPreview = components['schemas']['ConditionsPreviewOut']
export type CadBody = components['schemas']['CadBodyOut']
export type CadMaterial = components['schemas']['CadMaterialOut']
export type Measurement = components['schemas']['MeasurementOut']
export type StudyMeasurement = components['schemas']['StudyMeasurementOut']
export type Comparison = components['schemas']['ComparisonOut']
export type FrfComparison = components['schemas']['FrfComparisonOut']
export type ConvergenceMetric = components['schemas']['ConvergenceMetricOut']
export type Removed = components['schemas']['RemovedOut']
export type Item = components['schemas']['ItemOut']
export type StudyTable = components['schemas']['StudyTableOut']

/**
 * `result.json` 의 모양 — **서버가 스키마로 굳히지 않는 것**이라 화면 쪽에 적는다.
 *
 * 해석이 낸 파일이 정본이고 레시피마다 칸이 다르다. 그래서 여기 적은 것은 「이만큼은 있다고
 * 보고 그린다」 는 뜻이고, 없을 수 있는 칸은 전부 optional 이다.
 */
export interface ModeResult {
  number: number
  elastic_number: number | null
  frequency_hz: number
  rigid_body: boolean
  /** 모드 형상 파일 이름. 산출물 목록에서 같은 이름을 찾아 내려받는다. */
  vtp?: string
  png?: string
  max_displacement?: number
  /** 유효질량이 가장 큰 방향(X · Y · Z · ROTX …). 전부 작으면 없다. */
  dominant_direction?: string
  effective_mass_ratio?: number
  /**
   * 축별 변위 에너지 비중 — **자유-자유에서 모드를 설명하는 값.**
   *
   * 유효질량비는 구속이 없으면 0 이다(강체 모드가 전부 가져간다). 이것은 변위장의 비율이라
   * 구속과 무관하게 「이 모드가 주로 어느 축으로 움직이나」 를 말한다.
   */
  direction_share?: { x: number; y: number; z: number }
  /** 위 비중에서 절반을 넘는 축. 섞인 모드면 없다. */
  dominant_axis?: string
  /**
   * 전역(1)에서 국부(≈0)까지 — **움직이는 부피의 몫**(부피 가중 참여비). 한 구석만 떠는 모드를
   * 가려낸다. 파트가 둘 이상이면 `dominant_part` **안에서** 잰 값이다.
   */
  localization?: number
  local_mode?: boolean
  /** 파트가 둘 이상일 때 파트마다 움직임의 몫(합 1) — 「어느 파트의 모드인가」. */
  part_share?: Record<string, number>
  /** 가장 많이 움직이는 파트. */
  dominant_part?: string
}

/**
 * **측정점 한 줄** — CAD 가 점 그룹으로 보낸 자리(센서를 붙이는 자리)의 값. 두 솔버가 같은
 * 모양을 낸다(`backend/app/core/probes.py` 의 `row`).
 *
 * `vector` · `body` · `warning` 은 **없을 수 있다** — 옛 결과에는 성분이 없고, 바디는 그 바디
 * 안에서만 찾았을 때만 적힌다. `point` 와 `distance_mm` 는 늘 mm 지만 `value` 는 `unit` 의
 * 단위다(Ansys 가 SI 로 돌면 m).
 */
export interface ProbeRow {
  name: string
  point: [number, number, number]
  node: number
  distance_mm: number
  value: number
  unit: string
  vector?: [number, number, number]
  body?: string
  /** 가장 가까운 절점이 1 mm 넘게 떨어졌을 때 백엔드가 적는 문장 — 그대로 보여 준다. */
  warning?: string
  /** 모달 — 그 값을 읽은 모드의 **전체** 번호(`modes[].number`). */
  mode?: number
  /** 조화 — 그 자리 곡선의 봉우리 주파수. */
  frequency_hz?: number
  /** 조화 — 그 자리 **가속도의 봉우리**(g)와 그 주파수 · 변위 봉우리에서의 위상(도). */
  acceleration_g?: number
  acceleration_hz?: number
  phase_deg?: number
}

/** 조화 응답의 결과 — **주파수 점마다 최대 변위**, 곧 곡선이다. */
export interface HarmonicResult {
  recipe: 'harmonic'
  solver?: string
  units: { frequency: string; displacement?: string; system?: string }
  mesh?: { nodes: number; elements: number }
  /** 감쇠비. **봉우리 높이를 거의 이 값이 정한다**(1/2ζ) — 그래서 곡선과 같이 보여 준다. */
  damping_ratio: number
  /**
   * `probes` 는 측정점 이름 → 그 주파수에서의 진폭(단위는 `units.displacement`). `probes_accel_g` 는
   * 가속도(g — `acceleration` 이 기준), `probes_phase_deg` 는 위상(도, CalculiX 만).
   */
  points: {
    frequency_hz: number
    max_displacement: number
    probes?: Record<string, number>
    probes_accel_g?: Record<string, number>
    probes_phase_deg?: Record<string, number>
  }[]
  /** 가장 크게 흔들린 점. 창 끝에 붙어 있으면 공진의 옆구리만 본 것이다. */
  peak: { frequency_hz: number; max_displacement: number; probes?: Record<string, number> }
  /** 측정점마다 **그 자리 곡선의 봉우리** 한 줄(절점 거리 · 경고가 여기 실린다). 옛 결과엔 없다. */
  probes?: ProbeRow[]
  /**
   * 측정점 가속도의 기준 — 기저 가진(고정 지지 + 가속도 하중)이면 덱은 지지부 기준 **상대** 변위를 낸다.
   * CalculiX 는 기저 가속도를 더해 **절대**(가속도계가 재는 값)로, Ansys 는 위상을 안 읽어 상대로 낸다.
   */
  acceleration?: 'absolute' | 'relative'
  base_excitation?: boolean
  /**
   * 빠진 높은 모드의 정적 몫(잔여 벡터)을 더했나(CalculiX, 2026-11-18) — 고유진동수가 범위보다 훨씬 높은
   * 부품(준정적)도 모드 수와 상관없이 맞는다. 옛 결과 · Ansys 는 없다.
   */
  residual?: boolean
  /** **봉우리 주파수의 최대 상당응력**(MPa, 위상을 돌린 최대) — 모드 응력 중첩 + 잔여 응력(CalculiX). */
  stress?: { frequency_hz: number; max_von_mises_mpa: number; node?: number; point?: [number, number, number] }
  material?: string
  warning?: string
  fake?: boolean
}

/** 랜덤 진동의 측정점 한 줄 — `value` 가 **절대 가속도 1σ**(g, Grms), `vector` 가 축 성분(g). */
export interface RandomProbeRow extends ProbeRow {
  /** 지지부 기준 1σ 변위(mm). */
  displacement_1sigma_mm?: number
  /** 응답 PSD 의 봉우리 주파수(Hz)와 그 값(g²/Hz). */
  psd_peak_hz?: number | null
  psd_peak?: number | null
}

/**
 * 랜덤 진동의 결과(CalculiX — 모드 중첩, `app/core/random_vibration.py`) — **응답의 1σ**(실효값). 3σ 는
 * 세 배다. 측정점 가속도는 **절대**(가속도계가 재는 값), 변위는 **지지부 기준**이다.
 */
export interface RandomResult {
  recipe: 'random'
  solver?: string
  units: { frequency: string; displacement: string; acceleration: string; psd: string; system?: string }
  mesh?: { nodes: number; elements: number }
  sigma: number
  damping_ratio: number
  /** **가진 대역** — PSD 표들이 덮는 범위(적분 범위). v0.29.0 의 결과에는 없다(그때는 `frequency_range_hz`). */
  band_hz?: [number, number]
  /**
   * **모드를 찾은 범위**(모달과 같은 열쇠 · 뜻 — CompCore 의 랜덤 `frequency_range`). 그 안의 모드만 중첩에
   * 썼다. 없으면 낮은 차수부터.
   */
  frequency_range_hz?: [number, number]
  /** v0.29.0 의 결과에는 `psd`(그때의 적분 대역 출처)도 있다. */
  range_from?: 'cad' | 'spec' | 'psd'
  /** 빠진 모드의 정적 몫(잔여 벡터)을 더했나 — 못 더했으면(선응력 · 비선형 접촉) 모드 수에 따라 응답이 출렁인다. */
  residual?: boolean
  /** 가진마다 — 전역 방향 · 표의 Grms · CAD 가 셈한 값(있으면). */
  inputs: {
    name: string
    direction: [number, number, number]
    grms: number
    declared_grms?: number
    table: [number, number][]
  }[]
  /** 모드 중첩에 쓴 모드 — 가진마다 참여(Γ) · 유효질량 몫. */
  modes: {
    number: number
    frequency_hz: number
    participation: Record<string, number>
    mass_share?: Record<string, number>
  }[]
  acceleration: 'absolute'
  displacement: 'relative'
  frequency_points: number
  /** 그림 격자(Hz)와 가진의 입력 PSD · 측정점의 응답 PSD(g²/Hz, 가진들의 합 · 세 축의 합). */
  curves: {
    frequency_hz: number[]
    input_psd: Record<string, number[]>
    probes?: Record<string, number[]>
  }
  /** 모든 절점의 1σ 변위 최대(mm)와 그 자리. */
  max_displacement?: { value_mm: number; node: number; point?: [number, number, number] }
  /** **최대 상당응력 1σ**(MPa, Segalman — 모드 응력 + 잔여 응력, CalculiX 2026-11-18). 옛 결과엔 없다. */
  stress?: { max_von_mises_mpa: number; node?: number; point?: [number, number, number] | null; method?: string }
  probes?: RandomProbeRow[]
  shape?: { vtp: string; points?: number; field?: string }
  parts?: string[]
  material?: string
  warning?: string
  fake?: boolean
}

/** 정적 해석의 결과 — **모드가 아니라 변형 · 응력**이다. */
export interface StaticResult {
  recipe: 'static'
  solver?: string
  units: { system?: string; displacement?: string; stress?: string; force?: string }
  mesh?: { nodes: number; elements: number }
  max_displacement: number
  max_von_mises: number | null
  material?: string
  shape?: { vtp: string; png?: string; points?: number }
  /** 그림의 셀 배열 `part` 번호의 이름 — 뷰어가 파트마다 보이고 숨긴다. 옛 결과에는 없다. */
  parts?: string[]
  /** 측정점의 변위 — 크기(`value`)와 성분(`vector`). */
  probes?: ProbeRow[]
  /** 변위로 당긴 영역 → 그 자리가 버틴 **반력 합** `[Fx, Fy, Fz]`(단위는 `units.force`). */
  reactions?: Record<string, [number, number, number]>
  /** 볼트 이름 → 조인 힘 · 끝의 힘(N, 인장이 양수) · 조임량(mm). 볼트가 없으면 없다. */
  bolts?: Record<string, BoltRow>
  /**
   * 해석 케이스의 사슬(정적 다단)이면 **케이스마다 끝 상태** — 차례대로, 마지막이 맨 위의 값과 같다.
   * 하중은 케이스 사이에 이어지지 않는다(조인 볼트만 그 길이로 잠긴 채 이어진다).
   */
  cases?: StaticCaseResult[]
  /**
   * 하중 단계(CompCore ②)를 쓴 정적이면 **단계 끝마다** — 차례대로, 마지막이 맨 위의 값과 같다. 하중은
   * 시간별 배율 · 적용 단계를 따른다(당겼다 풀면 마지막 단계에 잔류 변형만 남는다).
   */
  steps?: StaticCaseResult[]
  /** 등가 소성 변형률의 최대(ccx PEEQ · Ansys EPPL) — 소성 재료가 있을 때만. */
  max_equivalent_plastic_strain?: number
  warning?: string
  fake?: boolean
}

/** 정적 다단의 케이스 하나(또는 하중 단계 하나) — 그 끝의 값(단위는 결과의 `units`). */
export interface StaticCaseResult {
  name: string
  max_displacement: number | null
  max_von_mises: number | null
  reactions?: Record<string, [number, number, number]>
  bolts?: Record<string, BoltRow>
  /** 하중 단계의 끝 시각(총 시각, s) — 단계에만. */
  end_time?: number
  /** 그 단계 끝의 등가 소성 변형률 최대 — 소성 재료가 있을 때만. */
  max_equivalent_plastic_strain?: number
}

/**
 * 볼트 하나 — **두 단계**(① 조임 · ② 길이를 잠그고 다른 하중)의 값. `tightened_n` 은 ① 끝의 힘(힘으로
 * 조였으면 준 예압), `force_n` 은 끝의 힘(외력이 바꾼 뒤), `adjustment_mm` 은 조임량(단면이 줄어든 길이).
 */
export interface BoltRow {
  tightened_n: number | null
  force_n: number | null
  /** 끝의 힘이 잰 값이 아니라 **준 예압**이다(Ansys 의 힘으로 조이는 단계 — 예압 절점에 반력이 없다). */
  force_given?: boolean
  adjustment_mm: number | null
}

/**
 * 다물체 동역학의 결과(ADR 0017) — 모드도 응력도 아닌 **시간 이력**이다(`result.json` 그대로,
 * `backend/app/core/multibody/extract.py`). 값은 점 파일의 내보내기 계 단위다(`units` — mm · N · t
 * 면 길이 mm · 모멘트 N*mm). 결과 API 는 파일을 그대로 내므로 이 타입은 손으로 적는다.
 */
export interface MultibodyResult {
  recipe: 'multibody'
  solver?: string
  solver_version?: string | null
  case?: string | null
  units: MultibodyUnits
  /** 출력 시각(s) — `output_count` = N 이면 0 s 를 넣어 N + 1 점. */
  time: number[]
  histories: MultibodyHistory[]
  /** 풀이에 쓴 질량 · 무게중심 · 관성(내보내기 계 단위) — Mechanical 대조가 이것과 견준다. */
  bodies?: { name: string; mass: number; center: number[]; inertia: number[] }[]
  checks: {
    dof: number | null
    redundant: number | null
    constraints?: number | null
    steps: number | null
    step_s: number | null
    spectral_radius?: number | null
    power_balance_pct: number | null
    /** 풀이 중 조인트의 두 틀이 가장 벌어진 자리 — 길이는 `units.length`, 각은 rad. */
    constraint_residual?: { joint: string | null; position: number | null; angle_rad: number | null }
    /**
     * 처음 속도를 준 풀이만 — 솔버가 조인트에 맞게 투영했나(`projected`)와 0 s 의 속도가 준 값과 달라진
     * 파트(`changed`, 운동 에너지가 가장 작은 쪽으로 덜어 냈다).
     */
    initial_velocity?: { projected: boolean | null; changed: string[] }
  }
  warnings: string[]
  fake?: boolean
}

/** 결과의 단위 이름 — `N*mm` · `mm/s^2` 처럼 적힌다(화면은 `N·mm` · `mm/s²` 로 보인다). */
export interface MultibodyUnits {
  system?: string
  time?: string
  angle?: string
  angular_velocity?: string
  angular_acceleration?: string
  length?: string
  velocity?: string
  acceleration?: string
  force?: string
  moment?: string
  mass?: string
  inertia?: string
}

/**
 * 시각마다의 값 — `time` 과 같은 길이. **값이 없는 시각은 `null`** 이다(Mechanical 대조는 0 s 의
 * 반력 · 가속도를 모른다). 그 자리는 선이 끊긴다.
 */
export type MultibodySeries = (number | null)[]
export interface MultibodyComponents {
  x: MultibodySeries
  y: MultibodySeries
  z: MultibodySeries
}

/**
 * 조인트 반력 — 조인트가 움직이는 파트(`on` = 조인트의 action)에 거는 힘 · 모멘트를, 기준 파트
 * (`base`)에 붙어 함께 도는 조인트 좌표계(`frame`) 성분으로 적는다(`base` 가 ground 면 전역에 선
 * 틀). `undetermined` 는 중복 구속으로 하나로 정해지지 않는 성분(`force.z` …) — `null` 이면 가리지
 * 못했다. `driven_by` 는 구동이 정하는 성분(회전 구동 `moment.z` · 미끄럼 구동 `force.z`) → 그 구동
 * 이름이다 — 그 성분은 0 이고 값은 그 구동의 힘 · 토크 이력에 있다. 원통 조인트는 둘까지 적힌다. 옛
 * 결과(M-4a 전)는 구동 이름 하나(회전 구동 — Z 모멘트)다.
 */
export interface JointReactionHistory {
  type: 'joint_reaction'
  joint: string
  frame?: string
  base?: string
  on?: string
  force?: MultibodyComponents
  moment?: MultibodyComponents
  undetermined?: string[] | null
  driven_by?: string | Record<string, string>
}

/**
 * 구동 힘 · 토크 — 구동이 움직이는 파트에 거는 조인트 Z 축 성분. `quantity` 가 `torque` 면 회전 구동의
 * 토크(`units.moment`), `force` 면 미끄럼 구동의 힘(`units.force`)이다. 옛 결과에는 칸이 없다(토크).
 */
export interface DriverEffortHistory {
  type: 'driver_effort'
  driver: string
  joint?: string
  quantity?: 'torque' | 'force' | string
  unit?: string
  value?: MultibodySeries
  undetermined?: boolean | null
}

/**
 * 바디 운동 — 파트의 한 점(`at` 좌표계의 원점, 비우면 무게중심)의 처음 자리(`start`)에서의 변위 ·
 * 속도 · 가속도와 파트의 각속도 · 각가속도. 모두 전역 성분이다.
 */
export interface BodyMotionHistory {
  type: 'body_motion'
  body: string
  at?: string | null
  frame?: string
  start?: number[]
  displacement?: MultibodyComponents
  velocity?: MultibodyComponents
  acceleration?: MultibodyComponents
  angular_velocity?: MultibodyComponents
  angular_acceleration?: MultibodyComponents
}

export type MultibodyHistory = JointReactionHistory | DriverEffortHistory | BodyMotionHistory

export interface SimulationResult {
  recipe: string
  solver?: string
  boundary: 'free-free' | 'constrained'
  units: { frequency: string; system?: string }
  normalization: string
  rigid_body_modes: number
  mesh?: { nodes: number; elements: number }
  modes: ModeResult[]
  participation?: Record<string, Record<string, number>>
  /** 그림의 셀 배열 `part` 번호의 이름 — 뷰어가 파트마다 보이고 숨긴다. 옛 결과에는 없다. */
  parts?: string[]
  /**
   * 측정점마다 · **탄성 모드마다** 한 줄(`mode` 로 가른다). 질량 정규화된 값이라 절대 크기가
   * 아니다 — 같은 측정점 안에서 모드끼리 견준다. 옛 결과는 1차 탄성 모드 한 줄뿐이다.
   */
  probes?: ProbeRow[]
  warning?: string
  /**
   * **찾을 주파수 범위**(Hz) — 있으면 `modes` 는 그 범위 안의 모드뿐이고 탄성 차수도 그 안에서 1 부터다
   * (서버 `modes.search`). `range_from` 은 누가 정했나(CAD · 스펙).
   */
  frequency_range_hz?: [number, number]
  range_from?: 'cad' | 'spec'
  /** 범위 아래에서 뺀 탄성 모드 수(CalculiX — Ansys 는 범위 안만 찾아 모른다). */
  modes_below_range?: number
  /** 범위 찾기가 모자랐을 때의 말 — 범위 안에 모드가 없다 · 끝까지 못 훑었다. */
  range_note?: string
  fake?: boolean
}

/** 끝난 상태 — 여기서는 더 안 움직이므로 폴링을 멈춘다. */
export const FINAL_STATUSES = new Set(['done', 'failed', 'canceled'])

/** 상태 기계의 순서. 화면의 타임라인이 이 순서로 선다. */
export const STAGE_NAMES = ['fetching', 'modeling', 'solving', 'extracting'] as const

export interface NewSimulation {
  file: File
  /** CAD 가 보낸 영역 지문. **구속을 걸려면 있어야 한다** — 서버가 걸기 전에 막는다. */
  topology?: File | null
  /** 쉘 파트의 중간면(CAD 의 `pNNNN_mid.step`) — 쉘 파트가 있으면 서버가 요구한다. */
  midsurface?: File | null
  spec: Record<string, unknown>
  workspaceSlug: string | null
  name?: string
}

function scoped(path: string, scope?: ListScope): string {
  return scope && scope !== 'all' ? `${path}?scope=${scope}` : path
}

/**
 * **「해석」 목록의 폴더** — 항목(단일 해석 · DOE 한 벌) 단위로 센다(ADR 0013 · 0014). DOE 를 옮기면
 * 그 설계점 작업들이, 단일 해석을 옮기면 메시 수렴 수준까지 따라간다. 고르기 열쇠는 항목의 `key`
 * (`job:<id>` · `doe:<스터디 id>`)다.
 */
export function itemFolders(scope?: ListScope): FolderApi {
  return {
    folders: () => api.get<FolderRow[]>(scoped('/simulations/items/folders', scope)),
    renameFolder: (path, to) => api.post<{ moved: number }>('/simulations/folders/rename', { path, to }),
    move: (ids, folder) => api.post<{ moved: number }>('/simulations/items/move', { ids, folder }),
  }
}

/** 「해석」 목록의 종류 거르개 — 비우면 둘 다. */
export type ItemKind = 'job' | 'doe'

/**
 * 목록의 보기 — **작업은 건 사람의 것**이고, 게시해야 남이 본다.
 * `mine` 내가 건 것 · `published` 게시된 것 · `all` 볼 수 있는 것 전부(시스템 관리자는 모두).
 */
export type ListScope = 'mine' | 'published' | 'all'

export const simulationApi = {
  list: (query: {
    status?: string
    workspaceSlug?: string
    scope?: ListScope
    /** null = 전부, '' = 폴더에 넣지 않은 것만. 고른 폴더는 하위까지. */
    folder?: string | null
    limit: number
    offset: number
  }) => {
    const params = new URLSearchParams({
      limit: String(query.limit),
      offset: String(query.offset),
    })
    if (query.status) params.set('status', query.status)
    if (query.workspaceSlug) params.set('workspace_slug', query.workspaceSlug)
    if (query.scope && query.scope !== 'all') params.set('scope', query.scope)
    if (query.folder != null) params.set('folder', query.folder)
    return api.get<Page<SimulationSummary>>(`/simulations?${params}`)
  },
  /**
   * 「해석」 목록 — **단일 해석과 DOE 한 벌이 한 줄씩**(설계점 · 메시 수렴 수준은 줄로 서지 않는다).
   * `status` 를 주면 서버가 설계점까지 낱개 작업으로 편다(대기 · 실패 중인 것 전부 보기).
   */
  items: (query: {
    scope?: ListScope
    kind?: ItemKind
    status?: string
    workspaceSlug?: string
    folder?: string | null
    limit: number
    offset: number
  }) => {
    const params = new URLSearchParams({ limit: String(query.limit), offset: String(query.offset) })
    if (query.scope && query.scope !== 'all') params.set('scope', query.scope)
    if (query.kind) params.set('kind', query.kind)
    if (query.status) params.set('status', query.status)
    if (query.workspaceSlug) params.set('workspace_slug', query.workspaceSlug)
    if (query.folder != null) params.set('folder', query.folder)
    return api.get<Page<Item>>(`/simulations/items?${params}`)
  },
  get: (id: string) => api.get<Simulation>(`/simulations/${id}`),
  /** 폴링용 — 상세와 같지만 접근 로그에 안 남는다. */
  status: (id: string) => api.get<Simulation>(`/simulations/${id}/status`),
  recipes: () => api.get<Recipe[]>('/simulations/recipes'),
  create: (input: NewSimulation) => {
    const form = new FormData()
    form.append('file', input.file)
    if (input.topology) form.append('topology', input.topology)
    if (input.midsurface) form.append('midsurface', input.midsurface)
    form.append('spec', JSON.stringify(input.spec))
    if (input.workspaceSlug) form.append('workspace_slug', input.workspaceSlug)
    if (input.name) form.append('name', input.name)
    return api.postForm<Simulation>('/simulations', form)
  },
  /** 다시 건다 — `solveOn` 을 주면 풀 곳을 바꿔서(「이 서버에서 다시 풀기」). */
  retry: (id: string, solveOn?: 'local' | 'ste') =>
    api.post<Simulation>(`/simulations/${id}/retry`, solveOn ? { solve_on: solveOn } : undefined),
  /** 끝난 작업을 게시한다 — 누구나 본다(읽기만). 메시 수렴 수준도 함께. */
  publish: (id: string) => api.post<Simulation>(`/simulations/${id}/publish`),
  /** 게시를 해제한다 — 다시 건 사람과 시스템 관리자만 본다. */
  unpublish: (id: string) => api.post<Simulation>(`/simulations/${id}/unpublish`),
  /** DOE 한 벌의 끝난 설계점을 게시 · 해제한다(내가 건 점만). */
  publishStudy: (studyId: string) =>
    api.post<{ points: number; jobs: number }>(
      `/simulations/studies/${encodeURIComponent(studyId)}/publish`,
    ),
  unpublishStudy: (studyId: string) =>
    api.post<{ points: number; jobs: number }>(
      `/simulations/studies/${encodeURIComponent(studyId)}/unpublish`,
    ),
  /** 멈춘다 — 대기 중이면 곧바로, 돌고 있으면 워커가 몇 초 안에 본다. */
  cancel: (id: string) => api.post<Simulation>(`/simulations/${id}/cancel`),
  /** 중간 파일(.mechdb · .rst · 솔버 scratch)을 지운다. **결과는 남는다.** */
  tidy: (id: string) =>
    api.post<{ bytes_freed: number; files: number }>(`/simulations/${id}/tidy`),
  tidyStudy: (studyId: string) =>
    api.post<{ bytes_freed: number; files: number; points: number }>(
      `/simulations/studies/${encodeURIComponent(studyId)}/tidy`,
    ),
  /**
   * 지운다 — 목록에서 사라지고 **작업 폴더(결과 파일)도 지운다.** 메시 수렴 수준 · 붙은 실측 ·
   * (DOE 설계점이면) 그 점의 앞선 시도까지. 도는 작업은 먼저 멈춰야 한다(SIMULATIONS-0035).
   */
  remove: (id: string) => api.delete<Removed>(`/simulations/${id}`),
  /** DOE 한 벌을 지운다(내가 건 점만). */
  removeStudy: (studyId: string) =>
    api.delete<Removed>(`/simulations/studies/${encodeURIComponent(studyId)}`),
  /** DOE 한 벌의 끝나지 않은 설계점을 모두 멈춘다(내가 건 점만). */
  cancelStudy: (studyId: string) =>
    api.post<{ points: number }>(`/simulations/studies/${encodeURIComponent(studyId)}/cancel`),
  /** 끝난 DOE 를 **모드 수만 바꿔** 다시 건다 — 점마다 같은 입력, 옛 결과는 기록으로(내가 건 점만). */
  rerunStudy: (studyId: string, modes: number) =>
    api.post<DoeImport>(`/simulations/studies/${encodeURIComponent(studyId)}/rerun`, { modes }),
  /**
   * DOE 폴더 훑어 보기 — **걸기 전에** 점 몇 개 · 변수 무엇 · 건너뛸 것 몇 개인지.
   *
   * 폴더는 **서버가 보는 경로**다(공유 스토리지). 브라우저가 올리는 것이 아니다 — 설계점
   * 200개면 STEP 만 수십 MB 다.
   */
  /** 가져온 DOE 목록. **작업 표에서 모은다** — 스터디를 따로 저장하지 않는다. */
  studies: (scope?: ListScope, folder: string | null = null) => {
    const params = new URLSearchParams()
    if (scope && scope !== 'all') params.set('scope', scope)
    if (folder != null) params.set('folder', folder)
    const query = params.toString()
    return api.get<StudySummary[]>(`/simulations/studies${query ? `?${query}` : ''}`)
  },
  /** 해석 케이스로 나뉜 DOE(판 2)면 `kase` 로 사슬 하나를 고른다(비우면 첫 사슬). */
  study: (studyId: string, kase?: string | null) =>
    api.get<Study>(
      `/simulations/studies/${studyId}${kase ? `?case=${encodeURIComponent(kase)}` : ''}`,
    ),
  /**
   * 공용 폴더 훑기 — **설정된 뿌리 아래만.** 경로를 안 주면 첫 뿌리부터.
   *
   * 아무 경로나 받으면 그 칸이 서버의 모든 폴더를 여는 문이 된다(서버가 막는다).
   */
  browseDoe: (path?: string) =>
    api.get<DoeListing>(
      `/simulations/doe/browse${path ? `?path=${encodeURIComponent(path)}` : ''}`,
    ),
  /** `recipe` 를 주면 첫 점의 조건을 그 해석 종류로 편다(안 주면 CAD 가 적은 종류). */
  previewDoe: (path: string, recipe?: string) =>
    api.get<DoePreview>(
      `/simulations/doe/preview?path=${encodeURIComponent(path)}${recipe ? `&recipe=${recipe}` : ''}`,
    ),
  /**
   * CAD 점 파일 한 장을 **작업을 만들기 전에** 서버가 읽어 준다 — 영역 · 물성 · 해석 설정과, 그
   * 해석 종류에서 조건이 어떻게 다뤄지나. 화면이 따로 해석하지 않는다(거는 길과 같은 코드).
   */
  previewConditions: (file: File, recipe?: string, kase?: string | null) => {
    const form = new FormData()
    form.append('file', file)
    if (recipe) form.append('recipe', recipe)
    // 해석 케이스로 나뉜 점(판 2) — 그 사슬로 편다(비우면 걸 수 있는 첫 사슬).
    if (kase) form.append('case', kase)
    return api.postForm<ConditionsPreview>('/simulations/conditions/preview', form)
  },
  importDoe: (body: {
    path: string
    spec: Record<string, unknown>
    workspace_slug?: string | null
    numbers?: number[] | null
    /** 작업 이름 — 설계점 하나를 고를 때만 쓴다(비우면 폴더 이름). */
    name?: string | null
  }) => api.post<DoeImport>('/simulations/doe/import', body),
  /** 폴더의 **설계점 하나**를 점 파일을 올렸을 때와 똑같이 읽어 준다(새 작업 창). */
  previewDoePoint: (path: string, number: number, recipe?: string, kase?: string | null) =>
    api.get<ConditionsPreview>(
      `/simulations/doe/point?path=${encodeURIComponent(path)}&number=${number}${recipe ? `&recipe=${recipe}` : ''}${
        kase ? `&case=${encodeURIComponent(kase)}` : ''
      }`,
    ),
  /** 모드 목록 · 단위계 · 참여계수. 아직 없으면 404 와 함께 **왜 없는지**가 온다. */
  result: (id: string) =>
    api.get<SimulationResult | StaticResult | HarmonicResult | RandomResult>(`/simulations/${id}/result`),
  /** 모드 형상(VTP). vtk.js 가 ArrayBuffer 를 그대로 읽는다. */
  mesh: (simulationId: string, artifactId: string) =>
    fetchBytes(`/simulations/${simulationId}/artifacts/${artifactId}/content`),
  /** 그 작업(과 그 스터디)에 붙은 실측 — 이 결과와 견준 것을 함께. */
  measurements: (id: string) => api.get<Measurement[]>(`/simulations/${id}/measurements`),
  addMeasurement: (id: string, file: File, label: string) => {
    const form = new FormData()
    form.append('file', file)
    if (label.trim()) form.append('label', label.trim())
    return api.postForm<Measurement>(`/simulations/${id}/measurements`, form)
  },
  /** 저장된 주파수 요구로 판정한다. */
  studyFrequency: (studyId: string) =>
    api.get<FrequencyCheck>(`/simulations/studies/${encodeURIComponent(studyId)}/frequency`),
  /** 저장하지 않은 요구로 판정한다(미리보기). */
  checkStudyFrequency: (studyId: string, requirements: FrequencyRequirementInput[]) =>
    api.post<FrequencyCheck>(`/simulations/studies/${encodeURIComponent(studyId)}/frequency/check`, {
      requirements,
    }),
  saveStudyFrequency: (studyId: string, requirements: FrequencyRequirementInput[]) =>
    api.put<FrequencyCheck>(`/simulations/studies/${encodeURIComponent(studyId)}/frequency`, { requirements }),
  studyMeasurements: (studyId: string) =>
    api.get<StudyMeasurement[]>(`/simulations/studies/${encodeURIComponent(studyId)}/measurements`),
  addStudyMeasurement: (studyId: string, file: File, label: string) => {
    const form = new FormData()
    form.append('file', file)
    if (label.trim()) form.append('label', label.trim())
    return api.postForm<StudyMeasurement>(
      `/simulations/studies/${encodeURIComponent(studyId)}/measurements`,
      form,
    )
  },
  removeMeasurement: (measurementId: string) =>
    api.delete<void>(`/simulations/measurements/${measurementId}`),
  /** 메시 수렴 묶음 — 원래 작업이나 수준 작업 어느 쪽으로 물어도 같다. */
  convergence: (id: string) => api.get<Convergence>(`/simulations/${id}/convergence`),
  /** 끝난 작업을 요소 크기만 바꿔 다시 건다 — 크기마다 작업 하나. */
  requestConvergence: (
    id: string,
    body: { ratios?: number[]; sizes_mm?: number[]; solver?: string | null },
  ) =>
    api.post<Convergence>(`/simulations/${id}/convergence`, body),
  /** 워커 · 솔버별 줄 · 라이선스를 쥔 작업(시스템 관리자). 서버 화면이 10초마다 묻는다. */
  workers: () => api.get<WorkersOverview>('/simulations/workers'),
  /** 솔버마다 집을 워커가 살아 있나 — 작업을 거는 창이 경고에 쓴다. */
  solvers: () => api.get<SolverAvailability[]>('/simulations/solvers'),
  solvePlaces: () => api.get<SolvePlace[]>('/simulations/solve-places'),
  /**
   * DOE 비교 표 — CSV 와 같은 머리 · 줄(mm · MPa · N · Hz). **화면은 클립보드로 복사한다** — 사내 DRM 으로
   * 파일을 내려받지 못한다(엑셀에 붙여 넣는다). CSV 파일(`export.csv`)은 연계 스크립트용으로 남아 있다.
   */
  studyTable: (studyId: string, kase?: string | null) =>
    api.get<StudyTable>(
      `/simulations/studies/${encodeURIComponent(studyId)}/table${
        kase ? `?case=${encodeURIComponent(kase)}` : ''
      }`,
    ),
  /** 산출물 전부를 ZIP 하나로 — 없는 파일은 묶음 안의 `빠진_파일.txt` 가 말한다. */
  downloadAll: (simulationId: string, filename: string) =>
    downloadFile(`/simulations/${simulationId}/artifacts.zip`, filename),
  download: (simulationId: string, artifact: Artifact) =>
    downloadFile(`/simulations/${simulationId}/artifacts/${artifact.id}/content`, artifact.filename),
}
