/**
 * profile 양식의 셈 — 화면 부품과 떼어 둔다(시험이 부품 없이 본다).
 *
 * **판은 서버가 올린다** — 해석 스펙 · 판정 기준 · 목표의 내용 해시가 바뀌면 새 판, 제목 · 비용은 판을 올리지
 * 않는다(`autopipe/services.update_profile`). 화면은 저장하기 전에 「새 판이 생기나」 를 미리 말하려고 같은
 * 셋을 견주고, **바뀐 칸만 보낸다**(PATCH 는 준 칸만 바꾼다). 손대지 않은 스펙을 다시 보내면 숫자의 글자
 * 모양(`5` · `5.0`)만으로 서버의 해시가 갈려 판이 올라갈 수 있다 — 판이 오르면 엔진의 입력 지문
 * (`<식별자>@<판>`)이 바뀌어 같은 과제를 다시 실행한다. 저장한 뒤에는 서버가 돌려준 판을 믿는다.
 */

import type {
  AutoProfile,
  AutoProfileCreate,
  AutoProfilePatch,
  Criterion,
  Objective,
} from '@/modules/autopipe/api'

/** 비교 — 서버 `Criterion.op` 의 다섯. 표가 열쇠를 다 가져야 타입이 지나간다. */
export const OP_LABELS: Record<Criterion['op'], string> = {
  '>=': '≥ 이상',
  '<=': '≤ 이하',
  '>': '> 초과',
  '<': '< 미만',
  '=': '= 같음',
}
export const OPS = Object.keys(OP_LABELS) as Criterion['op'][]

export const GOAL_LABELS: Record<Objective['goal'], string> = { min: '최소', max: '최대' }

/** 서버의 상한(`AutoProfileIn.criteria` 의 `max_length`). */
export const MAX_CRITERIA = 20

/** 판정 기준 한 줄 — 칸은 입력한 글자 그대로 들고, 보낼 때 다듬는다(`criteriaOut`). */
export interface CriterionRow {
  /** 화면의 줄 열쇠 — 보내지 않는다. */
  id: number
  column: string
  op: Criterion['op']
  value: string
  unit: string
  source: string
}

export interface ProfileDraft {
  slug: string
  title: string
  /** 해석 스펙 — `jobs_create` 에 주는 것과 같은 JSON 글자. */
  spec: string
  criteria: CriterionRow[]
  /** 목표 — 열이 비면 목표 없음. */
  objectiveColumn: string
  objectiveGoal: Objective['goal']
  /** 비용 — JSON 글자, 비면 없음. */
  cost: string
}

let lastRow = 0

export function blankRow(): CriterionRow {
  lastRow += 1
  return { id: lastRow, column: '', op: '>=', value: '', unit: '', source: '' }
}

function text(value: unknown): string {
  return value === null || value === undefined ? '' : String(value)
}

function isOp(value: unknown): value is Criterion['op'] {
  return typeof value === 'string' && value in OP_LABELS
}

/** 서버가 준 기준(지금 판) → 양식의 줄. */
export function rowsOf(stored: Record<string, unknown>[]): CriterionRow[] {
  return stored.map((one) => ({
    ...blankRow(),
    column: text(one.column),
    op: isOp(one.op) ? one.op : '>=',
    value: text(one.value),
    unit: text(one.unit),
    source: text(one.source),
  }))
}

/** 서버가 준 목표 → 같은 모양(`null` 이면 목표 없음). */
export function objectiveOf(stored: Record<string, unknown> | null | undefined): Objective | null {
  if (!stored || typeof stored.column !== 'string' || !stored.column) return null
  return { column: stored.column, goal: stored.goal === 'max' ? 'max' : 'min' }
}

/** 새로 만들 때는 빈 양식, 고칠 때는 지금 판의 내용. */
export function draftOf(profile: AutoProfile | null): ProfileDraft {
  if (!profile) {
    return {
      slug: '',
      title: '',
      spec: '',
      criteria: [],
      objectiveColumn: '',
      objectiveGoal: 'min',
      cost: '',
    }
  }
  const objective = objectiveOf(profile.current.objective)
  return {
    slug: profile.slug,
    title: profile.title,
    spec: JSON.stringify(profile.current.spec, null, 2),
    criteria: rowsOf(profile.current.criteria),
    objectiveColumn: objective?.column ?? '',
    objectiveGoal: objective?.goal ?? 'min',
    cost: profile.cost ? JSON.stringify(profile.cost, null, 2) : '',
  }
}

export interface Parsed<T> {
  value: T | null
  /** 사람이 읽을 한 줄 — 문법 오류는 브라우저의 말을 그대로 싣는다(줄 · 칸 자리가 거기 있다). */
  error: string | null
}

/** JSON 칸 하나 — 비면 `null`, 객체(`{ … }`)가 아니면 오류. */
export function parseObject(raw: string): Parsed<Record<string, unknown>> {
  if (!raw.trim()) return { value: null, error: null }
  let parsed: unknown
  try {
    parsed = JSON.parse(raw)
  } catch (caught) {
    const why = caught instanceof Error ? caught.message : String(caught)
    return { value: null, error: `JSON 문법 오류 — ${why}` }
  }
  if (parsed === null || typeof parsed !== 'object' || Array.isArray(parsed)) {
    return { value: null, error: 'JSON 객체({ … })여야 합니다.' }
  }
  return { value: parsed as Record<string, unknown>, error: null }
}

/** 비용 — 값은 숫자나 글자만(서버 `dict[str, float | int | str]`). */
export function parseCost(raw: string): Parsed<Record<string, number | string>> {
  const found = parseObject(raw)
  if (!found.value) return { value: null, error: found.error }
  const bad = Object.entries(found.value).find(
    ([, value]) => typeof value !== 'number' && typeof value !== 'string',
  )
  if (bad) return { value: null, error: `비용의 값은 숫자나 글자여야 합니다 — 「${bad[0]}」` }
  return { value: found.value as Record<string, number | string>, error: null }
}

/**
 * 값 칸 — 숫자로 읽히면 숫자, 아니면 글자(설계 변수의 `=` — 재료 이름 같은 것). DOE 분석이 조건 글자
 * (`factor:두께=3`)를 읽는 길(`analysis.parse_condition`)과 같다 — 거기서도 `=` 의 `3` 은 숫자로 견준다.
 */
export function valueOf(raw: string): number | string {
  const trimmed = raw.trim()
  const number = Number(trimmed)
  return trimmed !== '' && Number.isFinite(number) ? number : trimmed
}

/**
 * 이 줄로는 저장할 수 없는 까닭 — 없으면 `null`. **출처가 없는 기준은 저장하지 않는다**(규격 SB-AP1 —
 * 서버의 스키마도 막는다). 열 이름 · 단위가 맞는지는 서버가 본다(`study_analyze` 의 열과 그 단위).
 */
export function rowProblem(row: CriterionRow): string | null {
  if (!row.column.trim()) return '열을 입력해야 저장할 수 있습니다.'
  if (!row.value.trim()) return '값을 입력해야 저장할 수 있습니다.'
  if (row.op !== '=' && typeof valueOf(row.value) !== 'number') {
    return '크기를 견주는 비교(≥ · ≤ · > · <)의 값은 숫자여야 합니다.'
  }
  if (!row.source.trim()) {
    return '출처를 입력해야 저장할 수 있습니다 — 규격 · 사내 기준의 이름과 절을 적습니다.'
  }
  return null
}

/** 보낼 기준 — 앞뒤 공백을 다듬는다(서버는 열 · 값의 앞뒤 공백을 거절한다). */
export function criteriaOut(rows: CriterionRow[]): Criterion[] {
  return rows.map((row) => ({
    column: row.column.trim(),
    op: row.op,
    value: valueOf(row.value),
    unit: row.unit.trim(),
    source: row.source.trim(),
  }))
}

export function objectiveOut(draft: ProfileDraft): Objective | null {
  const column = draft.objectiveColumn.trim()
  return column ? { column, goal: draft.objectiveGoal } : null
}

/** 열쇠 차례와 공백을 뺀 JSON — 「같은 내용인가」 를 견준다(서버의 내용 해시도 열쇠를 줄 세운다). */
export function canonical(value: unknown): string {
  return JSON.stringify(value ?? null, (_key, inner: unknown) =>
    inner && typeof inner === 'object' && !Array.isArray(inner)
      ? Object.fromEntries(
          Object.entries(inner as Record<string, unknown>).sort(([a], [b]) =>
            a < b ? -1 : a > b ? 1 : 0,
          ),
        )
      : inner,
  )
}

/**
 * 저장을 막는 까닭 전부(차례대로) — 비면 저장할 수 있다. 줄마다의 까닭은 그 줄 아래에도 선다.
 */
export function draftProblems(
  draft: ProfileDraft,
  { isNew }: { isNew: boolean },
): string[] {
  const problems: string[] = []
  if (isNew && !draft.slug.trim()) problems.push('식별자를 입력해야 저장할 수 있습니다.')
  if (!draft.title.trim()) problems.push('제목을 입력해야 저장할 수 있습니다.')
  const spec = parseObject(draft.spec)
  if (spec.error) problems.push(`해석 스펙 — ${spec.error}`)
  else if (!spec.value) problems.push('해석 스펙을 입력해야 저장할 수 있습니다.')
  if (draft.criteria.length > MAX_CRITERIA) {
    problems.push(`판정 기준은 ${MAX_CRITERIA}줄까지입니다.`)
  }
  draft.criteria.forEach((row, index) => {
    const why = rowProblem(row)
    if (why) problems.push(`판정 기준 ${index + 1}번째 줄 — ${why}`)
  })
  const cost = parseCost(draft.cost)
  if (cost.error) problems.push(`비용 — ${cost.error}`)
  return problems
}

/** 새 profile 의 몸 — 막는 까닭이 없을 때만 부른다. */
export function createBody(draft: ProfileDraft): AutoProfileCreate {
  return {
    slug: draft.slug.trim(),
    title: draft.title.trim(),
    spec: parseObject(draft.spec).value ?? {},
    criteria: criteriaOut(draft.criteria),
    objective: objectiveOut(draft),
    cost: parseCost(draft.cost).value,
  }
}

export interface Plan {
  /** 보낼 것 — **바뀐 칸만.** 비면 바뀐 것이 없다. */
  patch: AutoProfilePatch
  /** 서버가 새 판을 세울 것인가 — 해석 스펙 · 판정 기준 · 목표 중 하나가 바뀌었다. */
  bumps: boolean
}

/** 고칠 때 — 지금 판과 견줘 바뀐 칸만 고른다. 막는 까닭이 없을 때만 부른다. */
export function planOf(profile: AutoProfile, draft: ProfileDraft): Plan {
  const patch: AutoProfilePatch = {}
  const title = draft.title.trim()
  if (title !== profile.title) patch.title = title
  const cost = parseCost(draft.cost).value
  if (canonical(cost) !== canonical(profile.cost)) patch.cost = cost
  const spec = parseObject(draft.spec).value ?? {}
  if (canonical(spec) !== canonical(profile.current.spec)) patch.spec = spec
  // 두 쪽을 **같은 길**로 다듬어 견준다 — 서버가 글자로 둔 값(`"3"`)을 화면이 숫자로 읽어도 갈리지 않게.
  const criteria = criteriaOut(draft.criteria)
  if (canonical(criteria) !== canonical(criteriaOut(rowsOf(profile.current.criteria)))) {
    patch.criteria = criteria
  }
  const objective = objectiveOut(draft)
  if (canonical(objective) !== canonical(objectiveOf(profile.current.objective))) {
    patch.objective = objective
  }
  return { patch, bumps: 'spec' in patch || 'criteria' in patch || 'objective' in patch }
}
