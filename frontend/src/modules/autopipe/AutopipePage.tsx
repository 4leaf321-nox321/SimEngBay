/**
 * 자동 파이프라인(ADR 0018) — **바깥 엔진이 이 설치에 해석을 맡기는 자리.** 시스템 관리자만 연다(사이드바의
 * 「관리」, 권한은 서버가 판정한다 — 아니면 403 을 그대로 보인다).
 *
 * HWAX 포털의 엔진이 「과제 개정 → CompCore 형상 DOE → 해석 → 판정」 을 사람이 묻지 않고 잇는다. 이 설치의
 * 몫은 서비스 계정이 스터디째 실행하고, 실행이 끝나면 끝난 작업을 저절로 게시하는 것이다. 화면이 답하는 물음은
 * 넷이다:
 *
 *   엔진이 지금 이 설치를 부를 수 있나(준비 상태) · 엔진의 규칙이 어떤 profile 을 부르나(판 기록까지) ·
 *   엔진이 무엇을 냈고 어디까지 왔나(자동 실행) · 이 과제로 부르면 엔진이 무엇을 받나(이 과제로 확인)
 *
 * 엔진이 부르는 창구(`auto_*`)는 화면이 부르지 않는다 — 「자동 실행」 · 「이 과제로 확인」 은 시스템 관리자의 관리
 * 창구(`/api/autopipe/admin/*`)이고, 같은 셈(`auto_status`) · 같은 판단(`auto_check`)을 서버가 한 벌로 한다. 실행
 * 하나의 작업은 해석 목록에서 「자동」 배지로 보인다. profile 목록은 이 화면이 한 번 읽어 아래 칸들에 나눠 준다.
 */

import { useState } from 'react'
import { Plus } from 'lucide-react'

import { autopipeApi } from '@/modules/autopipe/api'
import type { AutoProfile } from '@/modules/autopipe/api'
import { ProfileDialog } from '@/modules/autopipe/ProfileDialog'
import { GOAL_LABELS, objectiveOf } from '@/modules/autopipe/profileForm'
import { RunsSection } from '@/modules/autopipe/RunsSection'
import { SetupCard } from '@/modules/autopipe/SetupCard'
import { TrialSection } from '@/modules/autopipe/TrialSection'
import { VersionsDialog } from '@/modules/autopipe/VersionsDialog'
import { EmptyState } from '@/shared/components/EmptyState'
import { ErrorNotice } from '@/shared/components/ErrorNotice'
import { PageHeader } from '@/shared/components/PageHeader'
import { StatusBadge } from '@/shared/components/StatusBadge'
import { Button } from '@/shared/components/ui/button'
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from '@/shared/components/ui/table'
import { useResource } from '@/shared/hooks/useResource'
import { shownDateTime } from '@/shared/lib/datetime'

/** 저장한 뒤의 한 줄 — **서버가 돌려준 판**으로 말한다(화면의 짐작이 아니라). */
function savedNotice(saved: AutoProfile, before: AutoProfile | null): string {
  if (!before) {
    return `「${saved.slug}」 을(를) 생성했습니다 — 판 ${saved.version} · 비활성입니다. 활성화해야 엔진이 이 profile 을 봅니다.`
  }
  if (saved.version > before.version) {
    return `「${saved.slug}」 을(를) 저장했습니다 — 새 판(판 ${saved.version})이 생겼습니다. 이미 낸 실행은 판 ${before.version} 그대로입니다.`
  }
  return `「${saved.slug}」 을(를) 저장했습니다 — 판은 ${saved.version} 그대로입니다.`
}

export default function AutopipePage() {
  const list = useResource(() => autopipeApi.profiles(), [])
  const [editing, setEditing] = useState<AutoProfile | 'new' | null>(null)
  const [history, setHistory] = useState<AutoProfile | null>(null)
  const [busy, setBusy] = useState<string | null>(null)
  const [error, setError] = useState<Error | null>(null)
  const [notice, setNotice] = useState<string | null>(null)

  async function toggle(one: AutoProfile) {
    setBusy(one.slug)
    setError(null)
    setNotice(null)
    try {
      const saved = one.enabled
        ? await autopipeApi.disable(one.slug)
        : await autopipeApi.enable(one.slug)
      setNotice(
        saved.enabled
          ? `「${saved.slug}」 을(를) 활성화했습니다 — 엔진이 이 profile 로 서비스 계정 명의의 해석을 낼 수 있습니다.`
          : `「${saved.slug}」 을(를) 비활성화했습니다 — 새 제출만 막히고 이미 낸 실행은 끝까지 갑니다.`,
      )
      list.reload()
    } catch (caught) {
      setError(caught instanceof Error ? caught : new Error('알 수 없는 오류'))
    } finally {
      setBusy(null)
    }
  }

  const rows = list.data ?? []

  return (
    <div className="mx-auto max-w-5xl space-y-8">
      <PageHeader
        title="자동 파이프라인"
        description="HWAX 포털의 엔진이 이 설치에 해석을 맡기는 자리입니다. 서비스 계정이 스터디째 실행하고, 실행이 끝나면 끝난 작업을 저절로 게시합니다."
      />

      <SetupCard />

      <section className="space-y-3" aria-labelledby="autopipe-profiles">
        <div className="flex items-start justify-between gap-4">
          <div className="min-w-0">
            <h2 id="autopipe-profiles" className="text-base font-semibold">
              profile
            </h2>
            <p className="text-muted-foreground text-sm">
              엔진의 규칙이 식별자로 부르는 해석 한 벌입니다 — 해석 스펙 · 판정 기준 · 목표.{' '}
              <b>활성인 profile 만 엔진에 보입니다.</b> 생성하면 비활성으로 시작하고, 비활성화하면 새 제출만
              막히고 이미 낸 실행은 끝까지 갑니다. 생성 · 수정 · 활성화 · 비활성화는 변경 이력에 남습니다(
              <code>autopipe.profile_changed</code> · <code>autopipe.profile_toggled</code>).
            </p>
          </div>
          <Button size="sm" onClick={() => setEditing('new')}>
            <Plus className="size-4" />
            생성
          </Button>
        </div>

        <ErrorNotice error={error ?? list.error} />
        {notice && (
          <p role="status" className="text-sm text-emerald-700 dark:text-emerald-400">
            {notice}
          </p>
        )}

        {list.data && rows.length === 0 ? (
          <EmptyState
            title="profile 이 없습니다"
            hint="생성하면 비활성으로 시작합니다 — 활성화한 profile 만 엔진의 목록(auto_profiles)에 보입니다."
          />
        ) : (
          rows.length > 0 && (
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead>식별자</TableHead>
                  <TableHead>제목</TableHead>
                  <TableHead>상태</TableHead>
                  <TableHead>판</TableHead>
                  <TableHead>판정 기준</TableHead>
                  <TableHead className="text-right">관리</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {rows.map((one) => {
                  const objective = objectiveOf(one.current.objective)
                  return (
                    <TableRow key={one.id}>
                      <TableCell className="font-mono text-xs">{one.slug}</TableCell>
                      <TableCell>{one.title}</TableCell>
                      <TableCell>
                        <StatusBadge kind="auto_profile" value={one.enabled ? 'enabled' : 'disabled'} />
                      </TableCell>
                      <TableCell
                        className="whitespace-nowrap"
                        title={`내용 해시 ${one.current.content_sha256} · ${shownDateTime(one.current.created_at)} 생성`}
                      >
                        판 {one.version}
                      </TableCell>
                      <TableCell className="text-sm">
                        {one.current.criteria.length}개
                        {objective && (
                          <span className="text-muted-foreground block text-xs">
                            목표 <span className="font-mono">{objective.column}</span>{' '}
                            {GOAL_LABELS[objective.goal]}
                          </span>
                        )}
                      </TableCell>
                      <TableCell className="text-right">
                        <span className="inline-flex gap-1">
                          <Button
                            size="sm"
                            variant="outline"
                            aria-label={`${one.slug} ${one.enabled ? '비활성화' : '활성화'}`}
                            disabled={busy === one.slug}
                            onClick={() => void toggle(one)}
                          >
                            {one.enabled ? '비활성화' : '활성화'}
                          </Button>
                          <Button
                            size="sm"
                            variant="outline"
                            aria-label={`${one.slug} 수정`}
                            onClick={() => setEditing(one)}
                          >
                            수정
                          </Button>
                          <Button
                            size="sm"
                            variant="outline"
                            aria-label={`${one.slug} 판 기록`}
                            onClick={() => setHistory(one)}
                          >
                            판 기록
                          </Button>
                        </span>
                      </TableCell>
                    </TableRow>
                  )
                })}
              </TableBody>
            </Table>
          )
        )}
      </section>

      <RunsSection profiles={rows} />

      <TrialSection profiles={rows} />

      {history && <VersionsDialog profile={history} onClose={() => setHistory(null)} />}

      {/* **열 때마다 새로 띄운다** — 앞에서 수정하던 글자가 다른 profile 에 남지 않게. */}
      {editing && (
        <ProfileDialog
          profile={editing === 'new' ? null : editing}
          onClose={() => setEditing(null)}
          onSaved={(saved) => {
            setNotice(savedNotice(saved, editing === 'new' ? null : editing))
            setError(null)
            setEditing(null)
            list.reload()
          }}
        />
      )}
    </div>
  )
}
