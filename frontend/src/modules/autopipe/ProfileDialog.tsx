/**
 * profile 생성 · 수정 창(ADR 0018 의 4 — SB-AP1).
 *
 * - **식별자는 생성할 때만 정한다** — 엔진의 규칙이 그 이름으로 부르므로 바꾸지 않는다.
 * - 해석 스펙은 `jobs_create` 와 같은 JSON — 문법 오류는 칸 아래에 그 자리에서, 서버 검사(작업을 걸 때와 같은
 *   검사)의 오류는 저장할 때 그대로 보인다.
 * - 판정 기준은 줄마다 열 · 비교 · 값 · 단위 · **출처**. 출처가 비면 저장하지 않는다(서버도 막는다).
 * - **판을 미리 말한다** — 해석 스펙 · 판정 기준 · 목표를 수정하면 새 판, 제목 · 비용만이면 판은 그대로
 *   (`profileForm.planOf`). 이 창은 지금 판만 보인다 — 지난 판과 바뀐 칸은 목록의 「판 기록」(`VersionsDialog`).
 */

import { useState } from 'react'
import { Plus, Trash2 } from 'lucide-react'

import { autopipeApi } from '@/modules/autopipe/api'
import type { AutoProfile } from '@/modules/autopipe/api'
import {
  GOAL_LABELS,
  MAX_CRITERIA,
  OPS,
  OP_LABELS,
  blankRow,
  createBody,
  draftOf,
  draftProblems,
  parseCost,
  parseObject,
  planOf,
  rowProblem,
} from '@/modules/autopipe/profileForm'
import type { CriterionRow, Plan, ProfileDraft } from '@/modules/autopipe/profileForm'
import { ErrorNotice } from '@/shared/components/ErrorNotice'
import { Button } from '@/shared/components/ui/button'
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/shared/components/ui/dialog'
import { Input } from '@/shared/components/ui/input'
import { Label } from '@/shared/components/ui/label'
import { Textarea } from '@/shared/components/ui/textarea'
import { shownDateTime } from '@/shared/lib/datetime'

const SPEC_EXAMPLE = '{\n  "recipe": "modal",\n  "solver": "calculix",\n  "modes": 10\n}'

const SELECT = 'border-input bg-background h-8 rounded-md border px-2 text-sm'

export function ProfileDialog({
  profile,
  onClose,
  onSaved,
}: {
  /** `null` 이면 생성. */
  profile: AutoProfile | null
  onClose: () => void
  onSaved: (saved: AutoProfile) => void
}) {
  const [draft, setDraft] = useState<ProfileDraft>(() => draftOf(profile))
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<Error | null>(null)

  const isNew = profile === null
  const spec = parseObject(draft.spec)
  const cost = parseCost(draft.cost)
  const problems = draftProblems(draft, { isNew })
  const plan = profile && problems.length === 0 ? planOf(profile, draft) : null
  const unchanged = plan !== null && Object.keys(plan.patch).length === 0
  const blocked = problems.length > 0 || unchanged

  function change(next: Partial<ProfileDraft>) {
    setDraft((before) => ({ ...before, ...next }))
  }

  function changeRow(id: number, next: Partial<CriterionRow>) {
    setDraft((before) => ({
      ...before,
      criteria: before.criteria.map((row) => (row.id === id ? { ...row, ...next } : row)),
    }))
  }

  async function save() {
    if (blocked) return
    setBusy(true)
    setError(null)
    try {
      const saved = profile
        ? await autopipeApi.update(profile.slug, plan?.patch ?? {})
        : await autopipeApi.create(createBody(draft))
      onSaved(saved)
    } catch (caught) {
      setError(caught instanceof Error ? caught : new Error('알 수 없는 오류'))
    } finally {
      setBusy(false)
    }
  }

  return (
    <Dialog open onOpenChange={(open) => !open && onClose()}>
      <DialogContent className="max-h-[85vh] overflow-y-auto sm:max-w-3xl">
        <DialogHeader>
          <DialogTitle>{profile ? `profile 수정 — ${profile.slug}` : 'profile 생성'}</DialogTitle>
          <DialogDescription>
            해석 스펙 · 판정 기준 · 목표를 수정하면 새 판이 생기고, 이미 낸 실행은 옛 판을 그대로 가리킵니다.
            제목 · 비용만 수정하면 판은 그대로입니다 — 판이 오르면 엔진이 입력이 바뀐 것으로 보고 같은 과제를
            다시 실행하기 때문입니다.
          </DialogDescription>
        </DialogHeader>

        <div className="space-y-5">
          {profile ? (
            <p className="text-muted-foreground text-xs">
              지금 판 <span className="text-foreground font-medium">{profile.version}</span> ·{' '}
              {shownDateTime(profile.current.created_at)} 생성 · 엔진의 입력{' '}
              <code>
                {profile.slug}@{profile.version}
              </code>{' '}
              · 내용 해시{' '}
              <code title={profile.current.content_sha256}>
                {profile.current.content_sha256.slice(0, 12)}…
              </code>
            </p>
          ) : (
            <div className="space-y-1.5">
              <Label htmlFor="ap-slug">식별자</Label>
              <Input
                id="ap-slug"
                className="font-mono"
                value={draft.slug}
                placeholder="modal-bracket"
                maxLength={63}
                onChange={(event) => change({ slug: event.target.value })}
              />
              <p className="text-muted-foreground text-xs">
                영문 소문자 · 숫자 · 하이픈(-)으로 63자까지, 첫 글자는 영문 소문자나 숫자입니다. 엔진의 규칙이 이
                이름으로 부릅니다 — 생성한 뒤에는 변경할 수 없습니다.
              </p>
            </div>
          )}

          <div className="space-y-1.5">
            <Label htmlFor="ap-title">제목</Label>
            <Input
              id="ap-title"
              value={draft.title}
              maxLength={120}
              onChange={(event) => change({ title: event.target.value })}
            />
          </div>

          <div className="space-y-1.5">
            <Label htmlFor="ap-spec">해석 스펙(JSON)</Label>
            <Textarea
              id="ap-spec"
              className="min-h-40 font-mono text-xs md:text-xs"
              spellCheck={false}
              value={draft.spec}
              placeholder={SPEC_EXAMPLE}
              aria-invalid={spec.error ? true : undefined}
              aria-describedby="ap-spec-help"
              onChange={(event) => change({ spec: event.target.value })}
            />
            {spec.error && <p className="text-destructive text-xs">{spec.error}</p>}
            <p id="ap-spec-help" className="text-muted-foreground text-xs">
              해석 작업 생성(<code>jobs_create</code>)에 주는 것과 같은 스펙입니다. 저장할 때 서버가 작업을 생성할
              때와 같은 검사를 합니다. 스터디의 모든 설계점에 이 스펙 하나를 씁니다.
            </p>
          </div>

          <Criteria
            rows={draft.criteria}
            onAdd={() => change({ criteria: [...draft.criteria, blankRow()] })}
            onChange={changeRow}
            onRemove={(id) => change({ criteria: draft.criteria.filter((row) => row.id !== id) })}
          />

          <fieldset className="space-y-1.5">
            <legend className="text-sm font-medium">목표(선택)</legend>
            <div className="flex flex-wrap items-center gap-2">
              <Input
                aria-label="목표 열"
                className="h-8 max-w-xs font-mono text-xs"
                value={draft.objectiveColumn}
                placeholder="mass_kg"
                maxLength={120}
                onChange={(event) => change({ objectiveColumn: event.target.value })}
              />
              <select
                aria-label="목표 방향"
                className={SELECT}
                value={draft.objectiveGoal}
                onChange={(event) =>
                  change({ objectiveGoal: event.target.value === 'max' ? 'max' : 'min' })
                }
              >
                {Object.entries(GOAL_LABELS).map(([value, label]) => (
                  <option key={value} value={value}>
                    {label}
                  </option>
                ))}
              </select>
            </div>
            <p className="text-muted-foreground text-xs">
              판정 기준을 모두 만족한 설계점 가운데 이 열이 가장 작은(큰) 점을 추천점으로 고릅니다. 비우면 목표가
              없습니다.
            </p>
          </fieldset>

          <div className="space-y-1.5">
            <Label htmlFor="ap-cost">비용(선택, JSON)</Label>
            <Textarea
              id="ap-cost"
              className="min-h-16 font-mono text-xs md:text-xs"
              spellCheck={false}
              value={draft.cost}
              placeholder={'{"minutes": 30}'}
              aria-invalid={cost.error ? true : undefined}
              onChange={(event) => change({ cost: event.target.value })}
            />
            {cost.error && <p className="text-destructive text-xs">{cost.error}</p>}
            <p className="text-muted-foreground text-xs">
              엔진이 대략의 비용으로 씁니다. 판정에 들지 않고 판을 올리지 않습니다. 비우면 비용이 없습니다.
            </p>
          </div>

          <VersionNotice profile={profile} plan={plan} unchanged={unchanged} />
          {problems.length > 0 && (
            <p className="text-muted-foreground text-xs">
              저장할 수 없습니다 — {problems[0]}
              {problems.length > 1 && ` 외 ${problems.length - 1}건`}
            </p>
          )}
          <ErrorNotice error={error} />
        </div>

        <DialogFooter>
          <Button variant="outline" onClick={onClose} disabled={busy}>
            취소
          </Button>
          <Button onClick={() => void save()} disabled={busy || blocked}>
            {profile ? '저장' : '생성'}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}

/** 저장하면 판이 어떻게 되나 — 서버가 정하는 규칙을 미리 말한다(저장한 뒤에는 서버가 준 판을 말한다). */
function VersionNotice({
  profile,
  plan,
  unchanged,
}: {
  profile: AutoProfile | null
  plan: Plan | null
  unchanged: boolean
}) {
  if (!profile) {
    return (
      <p role="status" className="rounded-md border border-sky-500/40 bg-sky-500/5 p-2 text-sm">
        생성하면 판 1 · 비활성으로 시작합니다. 활성화해야 엔진이 이 profile 을 봅니다.
      </p>
    )
  }
  if (!plan) return null
  return (
    <p role="status" className="rounded-md border border-sky-500/40 bg-sky-500/5 p-2 text-sm">
      {unchanged
        ? '바뀐 것이 없습니다.'
        : plan.bumps
          ? `저장하면 새 판(판 ${profile.version + 1})이 생깁니다 — 해석 스펙 · 판정 기준 · 목표가 바뀌었습니다. 이미 낸 실행은 판 ${profile.version} 그대로입니다.`
          : `제목 · 비용만 바뀌었습니다 — 저장해도 판은 ${profile.version} 그대로입니다.`}
    </p>
  )
}

/** 판정 기준 — 줄마다 열 · 비교 · 값 · 단위 · 출처. 줄 아래에 그 줄로는 저장할 수 없는 까닭이 선다. */
function Criteria({
  rows,
  onAdd,
  onChange,
  onRemove,
}: {
  rows: CriterionRow[]
  onAdd: () => void
  onChange: (id: number, next: Partial<CriterionRow>) => void
  onRemove: (id: number) => void
}) {
  return (
    <fieldset className="space-y-2">
      <legend className="text-sm font-medium">판정 기준</legend>
      <p className="text-muted-foreground text-xs">
        열은 DOE 분석(<code>study_analyze</code>)의 열 이름입니다 — 예: <code>first_elastic_hz</code> ·{' '}
        <code>mode:1</code> · <code>max_mpa</code> · <code>mass_kg</code> · <code>probe:&lt;측정점&gt;</code> ·{' '}
        <code>factor:&lt;설계 변수&gt;</code>. 단위는 그 열의 단위(Hz · mm · MPa · N · kg …)와 같아야 하고 서버가
        확인합니다. 기준이 없으면 판정은 늘 「모름(unknown)」 입니다.
      </p>
      {rows.length > 0 && (
        <ul className="space-y-2">
          {rows.map((row, index) => {
            const nth = `${index + 1}번째 기준`
            const why = rowProblem(row)
            return (
              <li key={row.id} className="space-y-1">
                <div className="flex flex-wrap items-center gap-1.5">
                  <Input
                    aria-label={`${nth}의 열`}
                    className="h-8 w-44 font-mono text-xs"
                    value={row.column}
                    placeholder="first_elastic_hz"
                    maxLength={120}
                    onChange={(event) => onChange(row.id, { column: event.target.value })}
                  />
                  <select
                    aria-label={`${nth}의 비교`}
                    className={SELECT}
                    value={row.op}
                    onChange={(event) =>
                      onChange(row.id, {
                        op: OPS.find((op) => op === event.target.value) ?? row.op,
                      })
                    }
                  >
                    {OPS.map((op) => (
                      <option key={op} value={op}>
                        {OP_LABELS[op]}
                      </option>
                    ))}
                  </select>
                  <Input
                    aria-label={`${nth}의 값`}
                    className="h-8 w-24 text-xs"
                    value={row.value}
                    placeholder="300"
                    onChange={(event) => onChange(row.id, { value: event.target.value })}
                  />
                  <Input
                    aria-label={`${nth}의 단위`}
                    className="h-8 w-20 text-xs"
                    value={row.unit}
                    placeholder="Hz"
                    maxLength={20}
                    onChange={(event) => onChange(row.id, { unit: event.target.value })}
                  />
                  <Input
                    aria-label={`${nth}의 출처`}
                    className="h-8 min-w-48 flex-1 text-xs"
                    value={row.source}
                    placeholder="제품 규격서 3.2"
                    maxLength={300}
                    aria-invalid={row.source.trim() ? undefined : true}
                    onChange={(event) => onChange(row.id, { source: event.target.value })}
                  />
                  <Button
                    type="button"
                    size="sm"
                    variant="ghost"
                    aria-label={`${nth} 줄 삭제`}
                    onClick={() => onRemove(row.id)}
                  >
                    <Trash2 className="size-4" />
                  </Button>
                </div>
                {why && <p className="text-destructive text-xs">{why}</p>}
              </li>
            )
          })}
        </ul>
      )}
      <Button type="button" size="sm" variant="outline" onClick={onAdd} disabled={rows.length >= MAX_CRITERIA}>
        <Plus className="size-4" />
        줄 추가
      </Button>
    </fieldset>
  )
}
