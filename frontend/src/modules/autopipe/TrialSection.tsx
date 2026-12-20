/**
 * 「이 과제로 확인」 — 엔진이 이 과제 · profile · 스터디로 부르면 받을 답을 미리 본다(`POST
 * /api/autopipe/admin/check`, ADR 0018 의 12). 시스템 관리자만.
 *
 * **엔진의 `auto_check` 와 같은 판단이다**(서버의 `_examine` 하나) — 서비스 계정 명의로 판단하고 DB · 큐 · 파일 ·
 * 변경 이력을 바꾸지 않는다(접근 로그 · 요청 시간 기록에만 한 줄씩 남는다 — 폴링이 아니다). 다른 것은 둘: 비활성
 * profile 도 끝까지 판단하고 「엔진에는 보이지 않는 profile」 이라고 표시한다. 준비됐으면 입력(폴더 해시)과
 * 실행할 설계점 수 · 실행하지 않을 점을 보인다.
 *
 * 빠진 것은 서버의 문장을 그대로 보인다 — 엔진이 받는 낱말(`kind/name`)도 함께. 화면이 고쳐 쓰면 두 벌이 된다.
 */

import { useState } from 'react'
import type { FormEvent } from 'react'

import { autopipeApi } from '@/modules/autopipe/api'
import type { AutoAdminCheck, AutoAdminCheckIn, AutoProfile } from '@/modules/autopipe/api'
import { ErrorNotice } from '@/shared/components/ErrorNotice'
import { StatusBadge } from '@/shared/components/StatusBadge'
import { Button } from '@/shared/components/ui/button'
import { Input } from '@/shared/components/ui/input'
import { Label } from '@/shared/components/ui/label'

const SELECT = 'border-input bg-background h-8 w-full rounded-md border px-2 text-sm'

/** 한 줄 머리 — 준비됐어도 비활성 profile 이면 엔진은 아직 부르지 못한다. */
function headline(result: AutoAdminCheck): string {
  if (!result.ready) {
    return `빠진 것 ${result.missing.length}가지 — 엔진의 확인도 같은 까닭으로 막힙니다.`
  }
  if (result.profile_enabled === false) {
    return 'profile 을 활성화하면 엔진이 이 과제로 실행을 낼 수 있습니다.'
  }
  return '엔진이 이 과제로 실행을 낼 수 있습니다.'
}

export function TrialSection({ profiles }: { profiles: AutoProfile[] }) {
  const [project, setProject] = useState('')
  const [profile, setProfile] = useState('')
  const [studyId, setStudyId] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<Error | null>(null)
  const [result, setResult] = useState<{ asked: AutoAdminCheckIn; answer: AutoAdminCheck } | null>(null)
  const complete = Boolean(project.trim() && profile && studyId.trim())

  async function submit(event: FormEvent) {
    event.preventDefault()
    if (!complete) return
    const asked = { project: project.trim(), profile, study_id: studyId.trim() }
    setBusy(true)
    setError(null)
    try {
      setResult({ asked, answer: await autopipeApi.check(asked) })
    } catch (caught) {
      setResult(null)
      setError(caught instanceof Error ? caught : new Error('알 수 없는 오류'))
    } finally {
      setBusy(false)
    }
  }

  const answer = result?.answer
  const skipped = answer?.skipped ?? []

  return (
    <section className="space-y-3" aria-labelledby="autopipe-trial">
      <div>
        <h2 id="autopipe-trial" className="text-base font-semibold">
          이 과제로 확인
        </h2>
        <p className="text-muted-foreground text-sm">
          엔진이 이 과제 · profile · 스터디로 부르면 받을 답을 미리 봅니다 — 엔진의 확인(auto_check)과 같은 판단을 서비스
          계정 명의로 하고, <b>아무것도 남기지 않습니다</b>(작업 · 실행 · 변경 이력). 비활성 profile 도 판단합니다.
        </p>
      </div>

      <form className="grid gap-3 sm:grid-cols-[1fr_1fr_1.4fr_auto] sm:items-end" onSubmit={submit}>
        <div className="space-y-1.5">
          <Label htmlFor="ap-trial-project">과제코드</Label>
          <Input
            id="ap-trial-project"
            className="h-8"
            value={project}
            onChange={(event) => setProject(event.target.value)}
          />
        </div>
        <div className="space-y-1.5">
          <Label htmlFor="ap-trial-profile">profile</Label>
          <select
            id="ap-trial-profile"
            className={SELECT}
            value={profile}
            onChange={(event) => setProfile(event.target.value)}
          >
            <option value="">선택</option>
            {profiles.map((one) => (
              <option key={one.slug} value={one.slug}>
                {one.slug} — {one.title}
                {one.enabled ? '' : ' (비활성)'}
              </option>
            ))}
          </select>
        </div>
        <div className="space-y-1.5">
          <Label htmlFor="ap-trial-study">CompCore 스터디 id</Label>
          <Input
            id="ap-trial-study"
            className="h-8 font-mono"
            value={studyId}
            onChange={(event) => setStudyId(event.target.value)}
          />
        </div>
        <Button type="submit" size="sm" disabled={busy || !complete}>
          확인
        </Button>
      </form>

      <ErrorNotice error={error} />

      {result && answer && (
        <section className="space-y-3 rounded-md border p-4 text-sm" aria-label="확인 결과">
          <p className="flex flex-wrap items-center gap-2">
            <StatusBadge kind="autopipe" value={answer.ready ? 'ready' : 'blocked'} />
            <span className="font-medium">{headline(answer)}</span>
            <span className="text-muted-foreground text-xs">
              {result.asked.project} · <code>{result.asked.profile}</code> · <code>{result.asked.study_id}</code>
            </span>
          </p>

          {answer.profile_enabled === false && (
            <p className="rounded-md border border-amber-300 bg-amber-50 px-3 py-2 text-amber-900 dark:border-amber-800 dark:bg-amber-950 dark:text-amber-200">
              <b>엔진에는 보이지 않는 profile 입니다</b> — 비활성이라 엔진의 목록(auto_profiles)에 없고, 엔진의 확인은 「켜진
              자동 profile 이 아닙니다」 로 막힙니다. 이 확인은 활성화했다고 보고 끝까지 판단했습니다.
            </p>
          )}

          {answer.missing.length > 0 && (
            <ul aria-label="확인에서 빠진 것" className="list-disc space-y-1 pl-5">
              {answer.missing.map((one, index) => (
                <li key={`${one.kind}/${one.name}/${index}`}>
                  <code className="text-xs">
                    {one.kind}/{one.name}
                  </code>{' '}
                  — {one.why}
                </li>
              ))}
            </ul>
          )}

          <dl className="grid gap-3 sm:grid-cols-2">
            <div>
              <dt className="text-muted-foreground text-xs">서비스 계정</dt>
              <dd>
                {answer.service_email || '— (AUTOPIPE_SERVICE_EMAIL 이 비어 있습니다)'}
                {!answer.service_ready && (
                  <span className="text-muted-foreground block text-xs">
                    준비되지 않아 스터디 폴더 · 설계점은 확인하지 않았습니다 — 위 「준비 상태」 를 먼저 확인합니다.
                  </span>
                )}
              </dd>
            </div>
            <div>
              <dt className="text-muted-foreground text-xs">스터디 폴더</dt>
              <dd className="font-mono text-xs break-all">{answer.folder ?? '—'}</dd>
            </div>
            {answer.planned_points != null && (
              <div>
                <dt className="text-muted-foreground text-xs">실행할 설계점</dt>
                <dd>
                  {answer.planned_points}개
                  {answer.planned != null && answer.planned !== answer.planned_points && (
                    <span className="text-muted-foreground"> · 작업 {answer.planned}개(해석 케이스마다)</span>
                  )}
                </dd>
              </div>
            )}
            {answer.inputs.length > 0 && (
              <div className="sm:col-span-2">
                <dt className="text-muted-foreground text-xs">입력 — 엔진이 입력 지문으로 받는 것</dt>
                <dd>
                  <ul className="space-y-0.5">
                    {answer.inputs.map((one) => (
                      <li key={one.kind} className="font-mono text-xs break-all">
                        {one.kind} · {one.ref} · 해시 <span title={one.sha256}>{one.sha256.slice(0, 12)}…</span>
                      </li>
                    ))}
                  </ul>
                </dd>
              </div>
            )}
          </dl>

          {skipped.length > 0 && (
            <details>
              <summary className="text-muted-foreground cursor-pointer text-xs">
                실행하지 않을 점 {skipped.length}개
              </summary>
              <ul className="mt-1 space-y-0.5 text-xs">
                {skipped.map((one) => (
                  <li key={`${one.number}/${one.case ?? ''}`}>
                    p{String(one.number).padStart(4, '0')}
                    {one.case ? ` · ${one.case}` : ''}
                    {one.cad_failed && <span className="font-medium"> · 형상 생성 실패</span>} — {one.reason}
                  </li>
                ))}
              </ul>
            </details>
          )}
        </section>
      )}
    </section>
  )
}
