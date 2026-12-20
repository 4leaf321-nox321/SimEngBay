/**
 * 서버 화면의 「해석 설정」 — **재시작 없이 고치는 값**(`/server/settings`, 2026-11-25).
 *
 * 전에는 `.env` 에 적고 앱을 다시 띄워야 들었다. 읽는 순서는 **서버 설정 → `.env` · 환경 → 기본값**이고,
 * 줄마다 지금 값이 어디서 왔는지 적는다. **결과를 바꾸는 값**(본딩 · 선형 솔버 · 허용오차 · 스레드 ·
 * STE 잡 메모리 가정)은 작업을 만들 때 그 작업에 고정된다 — 고치면 그 뒤에 거는 작업부터 듣고, 이미 건
 * 작업 · 다시 돌리기는 그때 값 그대로다. STE 연결은 다음에 시작하는 단계부터 듣는다.
 *
 * 실행 파일 자리(`CCX_BIN` · `GMSH_BIN`)와 STE 위임 비밀 · CA 파일은 여기 없다 — 워커마다 다르거나
 * 비밀이라 `.env` 에 남는다. 대신 STE 묶음 끝의 「연결 점검」 이 **사람 토큰 없이** 그 값들로 STE 에
 * 닿는지 · 위임 비밀이 맞는지를 본다(`GET /server/ste-check` — STE 의 health · sso/verify, 2026-12-18). 2026-12-19
 * 부터 이 서버가 쓰는 창구(STE 의 `/openapi.json`)와 client 이름도 본다.
 *
 * STE 묶음 머리에 「STE 를 쓸 수 있는 사람 N명」 — 누가 쓰나는 사람마다 시스템 관리자가 관리 › 계정에서
 * 정한다(2026-12-20 사용자 결정). 서버가 센 수(`/accounts/summary` 의 `ste_allowed`)를 그대로 쓴다.
 */

import { useState } from 'react'

import { accountApi } from '@/modules/accounts/api'
import { api } from '@/shared/api/client'
import type { RuntimeSetting, SteCheck } from '@/shared/api/types'
import { ErrorNotice } from '@/shared/components/ErrorNotice'
import { Button } from '@/shared/components/ui/button'
import { Input } from '@/shared/components/ui/input'
import { useResource } from '@/shared/hooks/useResource'
import { shownDateTime } from '@/shared/lib/datetime'

const GROUPS: { key: RuntimeSetting['group']; title: string }[] = [
  { key: 'calculix', title: 'CalculiX 해석' },
  { key: 'ste', title: 'STE 클러스터' },
]

const SOURCE_LABELS: Record<RuntimeSetting['source'], string> = {
  server: '서버 설정',
  env: '.env · 환경',
  default: '기본값',
}

const APPLIES_LABELS: Record<RuntimeSetting['applies'], string> = {
  new_jobs: '새로 거는 작업부터 (작업에 고정)',
  next_stage: '다음에 시작하는 단계부터',
}

/** 화면에 보일 값 — 빈 값은 「코어가 정한다」 는 뜻이다(허용오차 → CompCore 의 「바디 사이 틈」). */
function shown(row: RuntimeSetting, value: string): string {
  if (!value) return row.key === 'calculix_boolean_tolerance_mm' ? 'CompCore 기준' : '(없음)'
  return row.unit ? `${value} ${row.unit}` : value
}

function Row({ row, onChanged }: { row: RuntimeSetting; onChanged: () => void }) {
  const [draft, setDraft] = useState(row.value)
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState<Error | null>(null)
  const id = `runtime-${row.key}`

  async function run(action: () => Promise<unknown>) {
    setSaving(true)
    setError(null)
    try {
      await action()
      onChanged()
    } catch (failure) {
      setError(failure as Error)
    } finally {
      setSaving(false)
    }
  }

  const save = () =>
    run(() => api.put<RuntimeSetting>(`/server/settings/${row.key}`, { value: draft }))
  const reset = () => run(() => api.delete<RuntimeSetting>(`/server/settings/${row.key}`))

  return (
    <li className="space-y-2 rounded-md border p-4" data-testid={id}>
      <div className="flex flex-wrap items-baseline justify-between gap-2">
        <label htmlFor={id} className="font-medium">
          {row.label}
        </label>
        <span className="text-muted-foreground text-xs">
          지금 <span className="text-foreground font-medium">{shown(row, row.value)}</span> ·{' '}
          {SOURCE_LABELS[row.source]} · {APPLIES_LABELS[row.applies]}
        </span>
      </div>
      <p className="text-muted-foreground text-xs">{row.help}</p>
      {row.problem && (
        <p className="text-xs text-amber-700 dark:text-amber-400">{row.problem}</p>
      )}
      <div className="flex flex-wrap items-center gap-2">
        {row.kind === 'choice' ? (
          <select
            id={id}
            className="border-input bg-background h-8 rounded-md border px-2 text-sm"
            value={draft}
            onChange={(event) => setDraft(event.target.value)}
          >
            {row.choices.map((choice) => (
              <option key={choice} value={choice}>
                {choice}
                {choice === row.default ? ' (기본)' : ''}
              </option>
            ))}
          </select>
        ) : (
          <Input
            id={id}
            className="max-w-xs"
            inputMode={row.kind === 'integer' || row.kind === 'number' ? 'decimal' : undefined}
            placeholder={row.default ? `기본 ${row.default}` : '비우면 CompCore 기준'}
            value={draft}
            onChange={(event) => setDraft(event.target.value)}
          />
        )}
        <Button size="sm" onClick={save} disabled={saving || draft.trim() === '' || draft === row.value}>
          저장
        </Button>
        {row.source === 'server' && (
          <Button size="sm" variant="outline" onClick={reset} disabled={saving}>
            서버 설정 지우기
          </Button>
        )}
        <span className="text-muted-foreground font-mono text-xs">{row.env}</span>
      </div>
      {row.source === 'server' && row.updated_at && (
        <p className="text-muted-foreground text-xs">
          {row.updated_by_name ?? '누군가'} · {shownDateTime(row.updated_at)}
          {row.env_value ? ` — 지우면 .env 의 ${shown(row, row.env_value)}` : ' — 지우면 기본값'}
        </p>
      )}
      <ErrorNotice error={error} />
    </li>
  )
}

const SECRET_LABELS: Record<SteCheck['secret'], string> = {
  ok: '맞음',
  wrong: '틀림',
  off: 'STE 위임 꺼짐',
  unknown: '확인 못 함',
  missing: '.env 에 없음',
}

const CONTRACT_LABELS: Record<SteCheck['contract'], string> = {
  ok: '있음',
  missing: '빠진 것이 있음',
  unknown: '확인 못 함',
}

/** 맞음 · 틀림의 색 — 모르는 것은 회색으로 둔다(틀렸다고 말하지 않는다). */
function tone(good: boolean | null): string {
  if (good === true) return 'text-emerald-700 dark:text-emerald-400'
  if (good === false) return 'text-destructive'
  return 'text-muted-foreground'
}

/**
 * STE 「연결 점검」 — 단추를 클릭할 때만 STE 에 묻는다(화면을 열 때마다 바깥 서버를 부르지 않는다).
 * 사람 토큰을 받지 않으므로 누구의 STE 토큰도 바뀌지 않는다.
 */
function SteCheckPanel() {
  const [result, setResult] = useState<SteCheck | null>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<Error | null>(null)

  async function run() {
    setBusy(true)
    setError(null)
    try {
      setResult(await api.get<SteCheck>('/server/ste-check'))
    } catch (failure) {
      setError(failure as Error)
    } finally {
      setBusy(false)
    }
  }

  const secretGood =
    result?.secret === 'ok' ? true : result?.secret === 'wrong' || result?.secret === 'missing' ? false : null
  const contractGood = result?.contract === 'ok' ? true : result?.contract === 'missing' ? false : null
  return (
    <div className="space-y-2 rounded-md border p-4" data-testid="ste-check">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <span className="font-medium">연결 점검</span>
        <Button size="sm" variant="outline" onClick={run} disabled={busy}>
          연결 점검
        </Button>
      </div>
      <p className="text-muted-foreground text-xs">
        사람 토큰 없이 지금 주소 · .env 의 위임 비밀 · CA 파일로 STE 에 연결되는지, 이 서버가 쓰는
        창구(잡 취소 · 앱 정보 · 결과 목록)가 STE 에 있는지, 위임 비밀이 맞는지, client 이름을 쓸 수
        있는지 확인합니다. STE 의 사람 · 토큰은 변경하지 않습니다.
      </p>
      {result && (
        <dl className="grid grid-cols-[auto_1fr] gap-x-4 gap-y-1 text-xs">
          <dt className="text-muted-foreground">연결</dt>
          <dd className={tone(result.reachable)}>{result.reach_note}</dd>
          <dt className="text-muted-foreground">창구</dt>
          <dd className={tone(contractGood)}>
            {CONTRACT_LABELS[result.contract]}
            {result.contract_note ? ` — ${result.contract_note}` : ''}
          </dd>
          <dt className="text-muted-foreground">위임 비밀</dt>
          <dd className={tone(secretGood)}>
            {SECRET_LABELS[result.secret]}
            {result.secret_note ? ` — ${result.secret_note}` : ''}
          </dd>
          <dt className="text-muted-foreground">client</dt>
          <dd>
            <span className="font-mono">{result.client}</span>
            {result.client_note && <span className={tone(false)}> — {result.client_note}</span>}
          </dd>
          {result.ca_bundle && (
            <>
              <dt className="text-muted-foreground">CA 파일</dt>
              <dd className="font-mono">{result.ca_bundle}</dd>
            </>
          )}
        </dl>
      )}
      <ErrorNotice error={error} />
    </div>
  )
}

/**
 * STE 를 쓸 수 있는 사람의 수 — 정지 · 삭제된 계정은 세지 않는다(서버가 센다). 못 읽으면 줄을 두지 않는다.
 */
function SteUsersLine() {
  const summary = useResource(() => accountApi.summary(), [])
  const count = summary.data?.ste_allowed
  if (typeof count !== 'number') return null
  return (
    <p className="text-sm" data-testid="ste-users">
      STE 를 쓸 수 있는 사람 <span className="font-medium">{count.toLocaleString()}명</span> — 관리 › 계정에서
      정합니다
    </p>
  )
}

export function RuntimeSettingsCard() {
  const settings = useResource(() => api.get<RuntimeSetting[]>('/server/settings'), [])
  if (settings.error) return <ErrorNotice error={settings.error} />
  if (!settings.data) return null
  const rows = settings.data
  return (
    <section className="space-y-3">
      <div>
        <h2 className="text-base font-semibold">해석 설정</h2>
        <p className="text-muted-foreground text-sm">
          다시 띄우지 않아도 듣습니다. 결과를 바꾸는 값은 작업을 만들 때 그 작업에 고정되어, 이미 건
          작업 · 다시 돌리기는 그때 값으로 풉니다.
        </p>
      </div>
      {GROUPS.map((group) => (
        <div key={group.key} className="space-y-2">
          <h3 className="text-sm font-medium">{group.title}</h3>
          {group.key === 'ste' && <SteUsersLine />}
          <ul className="space-y-2">
            {rows
              .filter((row) => row.group === group.key)
              .map((row) => (
                // 값이 바뀌면 줄을 새로 그린다 — 입력 칸이 저장된 값으로 돌아간다.
                <Row key={`${row.key}:${row.value}:${row.source}`} row={row} onChanged={settings.reload} />
              ))}
          </ul>
          {group.key === 'ste' && <SteCheckPanel />}
        </div>
      ))}
    </section>
  )
}
