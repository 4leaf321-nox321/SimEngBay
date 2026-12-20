/**
 * 작업 스펙 만들기 — 새 해석 작업 창이 이 함수로 만든다(설계 하나든 DOE 든 같은 함수다).
 *
 * 서버의 스펙(`backend/app/core/spec.py`)은 레시피마다 받는 칸이 다르고 **모르는 칸은 통째로
 * 거절한다**(정적에 `modes` 를 실으면 400). 창마다 조립하면(전에는 새 작업 · DOE 두 창이었다) 한쪽만
 * 고쳐지고, 그때 한 창은 400 을 받는다. 그래서 여기 한 곳에서 레시피별로 칸을 고른다.
 *
 * **물성은 싣지 않는다** — CompCore 가 점 파일에 파트마다 정해 보낸다(서버 `material_from` 기본
 * `cad`). 화면에서 한 벌을 받아 모든 파트에 붙이는 길은 없앴다: 조립품에서는 뜻이 없고,
 * 결과가 CompCore 의 정의로 거슬러 올라가지 않는다.
 */

import type { Solver } from '@/modules/simulations/SolverSelect'

export type RecipeName = 'modal' | 'static' | 'harmonic' | 'random'

export const RECIPE_NAMES: RecipeName[] = ['modal', 'static', 'harmonic', 'random']

export function isRecipe(value: string | null | undefined): value is RecipeName {
  return RECIPE_NAMES.includes(value as RecipeName)
}

/**
 * 작업의 레시피 — 구조 해석 넷과 다물체 동역학(ADR 0017). 다물체는 점의 케이스가 정하므로 해석 종류
 * 칸(`RECIPE_NAMES`)에서 고르지 않는다.
 */
export type JobRecipe = RecipeName | 'multibody'

/** 조화 응답의 설정. **CAD 가 적은 값이 있으면 그것이 먼저다**(서버의 `harmonic_plan`). */
export interface HarmonicInput {
  low: string
  high: string
  intervals: string
  /** 감쇠비(%) — 사람은 2% 로 말한다. 서버에는 0.02 로 간다. */
  dampingPercent: string
}

/** 서버 스펙의 기본값과 같다(`HarmonicSpec`). */
export const HARMONIC_DEFAULTS: HarmonicInput = {
  low: '0',
  high: '2000',
  intervals: '10',
  dampingPercent: '2',
}

/**
 * 랜덤 진동의 설정 — 감쇠비. CAD 가 적은 값이 먼저다. **가진(PSD)과 그 대역은 CAD 조건에서만 온다** — 화면에서
 * 받지 않는다. 찾을 주파수 범위는 모달과 같은 칸이다(`modalRange` — CompCore 의 랜덤 `frequency_range` 는 모달
 * 단계의 범위다).
 */
export interface RandomInput {
  /** 감쇠비(%) — 서버에는 0.02 로 간다. */
  dampingPercent: string
}

export const RANDOM_DEFAULTS: RandomInput = { dampingPercent: '2' }

/** 찾을 주파수 범위를 받는 레시피 — 모달 · 랜덤 진동(모드 중첩에 쓸 모드를 그 안에서 고른다). */
export function searchesModes(recipe: RecipeName): boolean {
  return recipe === 'modal' || recipe === 'random'
}

/**
 * 모달의 **찾을 주파수 범위**(Hz). 둘 다 비우면 낮은 차수부터 모드 수만큼, 주면 그 범위 안의 모드만
 * 모드 수까지 찾는다(서버 `modes.search`). 하한을 비우면 0 이다. CAD 가 적었으면 그것이 먼저다.
 */
export interface RangeInput {
  low: string
  high: string
}

export const NO_RANGE: RangeInput = { low: '', high: '' }

/** 입력 칸 → 범위. 둘 다 비었으면 `null`. */
export function rangeOf(input: RangeInput): [number, number] | null {
  if (!input.low.trim() && !input.high.trim()) return null
  return [input.low.trim() ? Number(input.low) : 0, Number(input.high)]
}

export type MeshOrder = 'quadratic' | 'linear'

export function isOrder(value: string | null | undefined): value is MeshOrder {
  return value === 'quadratic' || value === 'linear'
}

export interface SpecInput {
  recipe: JobRecipe
  solver: Solver
  conditionsFrom: 'cad' | 'spec'
  /** 비우면 CAD 의 「전체」 크기 → 없으면 Ansys 기본(CalculiX 는 멈춘다). */
  elementSize: string
  order: MeshOrder
  /** 탄성 모드 수(모달) · 모드 중첩에 쓸 모드 수(조화). */
  modes: string
  /** 완전 고정할 영역 이름 — CAD 조건이 있으면 그것이 먼저다. */
  constraints: string[]
  largeDeflection: boolean
  harmonic: HarmonicInput
  /** 모달 · 랜덤 진동의 찾을 주파수 범위 — CAD 가 적었으면 화면이 비워 보낸다(CAD 것이 먼저다). */
  modalRange: RangeInput
  /** 랜덤 진동 — 없으면 기본값(감쇠비 2%). */
  random?: RandomInput
  /** 풀 곳(요청서 E-2) — 비우면 이 서버. STE 는 CalculiX 만이라 Ansys 면 싣지 않는다. */
  solveOn?: 'local' | 'ste'
  /** 해석 케이스로 나뉜 점(판 2)의 사슬 — 작업 하나를 만들 때만 싣는다(여러 점이면 사슬마다 다 건다). */
  case?: string | null
}

/** 화면의 입력 → 서버 스펙. 레시피가 받지 않는 칸은 싣지 않는다. */
export function buildSpec(input: SpecInput): Record<string, unknown> {
  if (input.recipe === 'multibody') {
    // **다물체는 메시 · 물성 · 구속 칸이 없다**(서버 `MultibodySpec` 은 모르는 칸을 거절한다) — 질량 · 관성 ·
    // 조인트 · 구동은 점 파일에 있다. 풀 곳도 이 서버뿐이다.
    const mechanism: Record<string, unknown> = { recipe: 'multibody', solver: input.solver }
    if (input.case) mechanism.case = input.case
    return mechanism
  }
  const size = input.elementSize.trim()
  const spec: Record<string, unknown> = {
    recipe: input.recipe,
    solver: input.solver,
    conditions_from: input.conditionsFrom,
    mesh: { ...(size ? { element_size_mm: Number(size) } : {}), order: input.order },
    constraints: input.constraints.map((region) => ({ region, kind: 'fixed' })),
  }
  // **기본(이 서버)이면 싣지 않는다** — 서버도 기본값이면 저장하지 않는다(옛 워커가 읽게).
  if (input.solveOn === 'ste' && input.solver === 'calculix') spec.solve_on = 'ste'
  if (input.case) spec.case = input.case
  if (searchesModes(input.recipe)) {
    spec.modes = Number(input.modes)
    const range = rangeOf(input.modalRange)
    if (range) spec.frequency_range_hz = range
  }
  if (input.recipe === 'static') spec.large_deflection = input.largeDeflection
  if (input.recipe === 'harmonic') {
    spec.modes = Number(input.modes)
    spec.frequency_range_hz = [Number(input.harmonic.low), Number(input.harmonic.high)]
    spec.intervals = Number(input.harmonic.intervals)
    spec.damping_ratio = Number(input.harmonic.dampingPercent) / 100
  }
  if (input.recipe === 'random') {
    const random = input.random ?? RANDOM_DEFAULTS
    spec.damping_ratio = Number(random.dampingPercent) / 100
  }
  return spec
}

/** 보내기 전에 막을 것 — 서버가 400 으로 답할 것을 미리 말한다. 없으면 `null`. */
export function specProblem(input: SpecInput): string | null {
  if (input.recipe === 'multibody')
    return input.solver === 'exudyn' || input.solver === 'ansys'
      ? null
      : '다물체 동역학은 Exudyn 으로 풉니다(대조는 Ansys Mechanical).'
  if (input.recipe !== 'static' && !(Number(input.modes) >= 1)) return '모드 수는 1 이상입니다.'
  if (input.elementSize.trim() && !(Number(input.elementSize) > 0))
    return '요소 크기는 0 보다 커야 합니다.'
  if (searchesModes(input.recipe)) {
    const range = rangeOf(input.modalRange)
    if (range && (!input.modalRange.high.trim() || !(range[1] > range[0] && range[0] >= 0)))
      return '찾을 주파수 범위가 올바르지 않습니다 — 0 ≤ 하한 < 상한이어야 합니다(비우면 낮은 차수부터).'
  }
  if (input.recipe === 'random') {
    const random = input.random ?? RANDOM_DEFAULTS
    if (!(Number(random.dampingPercent) > 0 && Number(random.dampingPercent) < 100))
      return '감쇠비는 0 보다 크고 100% 보다 작아야 합니다.'
  }
  if (input.recipe === 'harmonic') {
    const { low, high, intervals, dampingPercent } = input.harmonic
    if (!(Number(high) > Number(low) && Number(low) >= 0)) return '주파수 범위가 올바르지 않습니다.'
    if (!(Number(intervals) >= 1)) return '점 수는 1 이상입니다.'
    if (!(Number(dampingPercent) > 0 && Number(dampingPercent) < 100))
      return '감쇠비는 0 보다 크고 100% 보다 작아야 합니다.'
  }
  return null
}
