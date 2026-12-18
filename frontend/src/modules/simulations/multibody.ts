/**
 * 다물체 결과를 읽는 작은 도구 — 결과 화면(`MultibodyResult`)과 한눈에 보기 줄(`ResultGlance`)이 함께
 * 쓴다(ADR 0017 M-3).
 *
 * **크기의 최대는 서버의 견줄 값과 같은 규칙이다**(`backend/app/core/values.py` 의 「다물체」) —
 * 정해지지 않은 성분(중복 구속)은 빼고 재고, 뺀 뒤 남은 성분이 내내 0 이면(자유 축뿐) 모름이다.
 * 가리지 못한 결과(`undetermined` 가 없음)는 중복 구속이 있으면 모름이다. 값이 없는 시각(`null`)은
 * 건너뛴다. **한쪽을 고치면 다른 쪽도 고친다** — 결과 화면의 최대와 스터디 비교의 값이 갈리면 둘 다
 * 믿을 수 없다.
 */

import type {
  DriverEffortHistory,
  JointReactionHistory,
  MultibodyComponents,
  MultibodyHistory,
} from '@/modules/simulations/api'

export const HISTORY_LABELS: Record<string, string> = {
  joint_reaction: '조인트 반력',
  driver_effort: '구동 힘·토크',
  body_motion: '바디 운동',
}

export const AXES = ['x', 'y', 'z'] as const
export type Axis = (typeof AXES)[number]

/** 결과의 단위 이름을 화면 글자로 — `N*mm` → `N·mm`, `mm/s^2` → `mm/s²`. */
export function shownUnit(unit: string | null | undefined): string {
  return (unit ?? '').replaceAll('*', '·').replaceAll('^2', '²').replaceAll('^3', '³')
}

/** 이력의 대상 — 반력이면 조인트, 구동이면 구동, 바디 운동이면 파트(점을 골랐으면 「파트 @ 좌표계」). */
export function targetOf(history: MultibodyHistory): string {
  if (history.type === 'joint_reaction') return history.joint
  if (history.type === 'driver_effort') return history.driver
  if (history.type === 'body_motion') return history.at ? `${history.body} @ ${history.at}` : history.body
  return '—'
}

export function titleOf(history: MultibodyHistory): string {
  return `${HISTORY_LABELS[history.type] ?? history.type} · ${targetOf(history)}`
}

/** 빼고 잴 성분(`force.z` …) — 모르면 `null`. 적혀 있지 않아도 중복 구속이 0 이면 다 정해진다. */
export function hiddenOf(history: JointReactionHistory, redundant: number | null | undefined): Set<string> | null {
  if (Array.isArray(history.undetermined)) return new Set(history.undetermined)
  return redundant === 0 ? new Set() : null
}

function finite(value: unknown): value is number {
  return typeof value === 'number' && Number.isFinite(value)
}

/**
 * 성분의 크기의 시간 최대 — 한 성분이라도 빈 시각은 건너뛴다. 성분을 뺐는데 남은 것이 내내 0 이면
 * 모름(`null`)이다.
 */
export function peakOf(
  block: MultibodyComponents | undefined,
  hidden: Set<string> = new Set(),
  prefix = '',
): number | null {
  if (!block) return null
  const kept = AXES.filter((axis) => !hidden.has(`${prefix}.${axis}`))
  const series = kept.map((axis) => block[axis])
  if (kept.length === 0 || series.some((one) => !Array.isArray(one))) return null
  if (new Set(series.map((one) => one.length)).size !== 1) return null
  let best: number | null = null
  for (let index = 0; index < series[0].length; index += 1) {
    const values = series.map((one) => one[index])
    if (!values.every(finite)) continue
    const size = Math.sqrt(values.reduce((sum, one) => sum + (one as number) ** 2, 0))
    best = best === null ? size : Math.max(best, size)
  }
  if (best === null || (hidden.size > 0 && best === 0)) return null
  return best
}

/** 반력(힘) 크기의 최대 — 서버 `joint_force_n` 과 같은 규칙(단위는 결과의 것 그대로). */
export function reactionPeak(
  history: JointReactionHistory,
  redundant: number | null | undefined,
  part: 'force' | 'moment',
): number | null {
  const hidden = hiddenOf(history, redundant)
  return hidden === null ? null : peakOf(history[part], hidden, part)
}

/** 반력 성분의 이름 — 구동이 정하는 성분을 글로 적을 때. */
export const COMPONENT_LABELS: Record<string, string> = {
  'force.x': 'X 힘',
  'force.y': 'Y 힘',
  'force.z': 'Z 힘',
  'moment.x': 'X 모멘트',
  'moment.y': 'Y 모멘트',
  'moment.z': 'Z 모멘트',
}

/**
 * 구동이 정하는 반력 성분 → 구동 이름. 옛 결과(M-4a 전)는 구동 이름 하나였다 — 회전 구동만 있었으니
 * Z 모멘트다.
 */
export function drivenOf(history: JointReactionHistory): Record<string, string> {
  const driven = history.driven_by
  if (!driven) return {}
  return typeof driven === 'string' ? { 'moment.z': driven } : driven
}

/** 구동 힘 · 토크가 하나로 정해졌나 — `undetermined` 가 거짓이거나, 없는데 중복 구속이 0. */
export function determinedEffort(history: DriverEffortHistory, redundant: number | null | undefined): boolean {
  if (typeof history.undetermined === 'boolean') return !history.undetermined
  return redundant === 0
}

/** 회전 구동이면 토크, 미끄럼 구동이면 힘(`quantity`) — 옛 결과에는 칸이 없다(토크). */
export function effortIsForce(history: DriverEffortHistory): boolean {
  return history.quantity === 'force'
}

/** 구동 토크 · 힘 `|값|` 의 최대 — 정해지지 않았거나 값이 없으면 `null`. */
export function effortPeak(history: DriverEffortHistory, redundant: number | null | undefined): number | null {
  if (!determinedEffort(history, redundant)) return null
  const values = (history.value ?? []).filter(finite)
  return values.length ? Math.max(...values.map((one) => Math.abs(one))) : null
}
