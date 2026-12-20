/**
 * 「자동 실행」 — 엔진이 낸 실행의 목록(`GET /api/autopipe/admin/runs`, ADR 0018 의 12). 시스템 관리자만 본다.
 *
 * 줄마다 과제(과제코드) · 개발 단계 · profile@판 · 스터디 · 상태 · 설계점 · 시각 · 게시. **상태는 엔진이 받는
 * `auto_status` 와 같은 셈이다** — 저장하지 않고 부를 때마다 작업에서 센다(서버의 `_state_of` 하나). 판정(합부)은
 * 싣지 않는다 — 줄마다 그 실행의 결과 파일을 읽어야 해 무겁다. 스터디 화면에서 같은 기준으로 본다.
 *
 * 작업이 모두 끝나고 게시되기까지 1분쯤의 틈(데이터 워커의 차례, ADR 0018 의 10)은 「게시 대기」 로 그대로 보인다 —
 * 일부러 둔 틈이고 엔진에는 영향이 없다.
 */

import { useState } from 'react'
import type { FormEvent } from 'react'
import { Link } from 'react-router-dom'

import { autopipeApi } from '@/modules/autopipe/api'
import type { AutoProfile, AutoRunRow, AutoRunState } from '@/modules/autopipe/api'
import { EmptyState } from '@/shared/components/EmptyState'
import { ErrorNotice } from '@/shared/components/ErrorNotice'
import { Pagination } from '@/shared/components/Pagination'
import { StatusBadge } from '@/shared/components/StatusBadge'
import { Button } from '@/shared/components/ui/button'
import { Input } from '@/shared/components/ui/input'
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

const LIMIT = 50
const SELECT = 'border-input bg-background h-8 rounded-md border px-2 text-sm'

/** 상태 — 엔진이 받는 다섯 낱말(`auto_status`). 화면 이름은 상태 배지(`auto_run`)와 같다. */
const RUN_STATES: { value: AutoRunState; label: string }[] = [
  { value: 'queued', label: '대기' },
  { value: 'running', label: '진행 중' },
  { value: 'done', label: '완료' },
  { value: 'failed', label: '실패' },
  { value: 'cancelled', label: '취소됨' },
]

/** 게시 칸 — 게시한 때가 정본이다(`AutoRun.finished_at`). 끝났는데 아직이면 데이터 워커의 차례를 기다린다. */
function Published({ row }: { row: AutoRunRow }) {
  if (row.published_at) {
    return (
      <>
        게시 {row.points_published}개
        <span className="text-muted-foreground block text-xs">{shownDateTime(row.published_at)}</span>
      </>
    )
  }
  if (row.finished_at) {
    return <span title="작업이 모두 끝났습니다 — 데이터 워커가 1분쯤 안에 끝난 작업을 게시합니다.">게시 대기</span>
  }
  return <>—</>
}

export function RunsSection({ profiles }: { profiles: AutoProfile[] }) {
  const [state, setState] = useState<AutoRunState | ''>('')
  const [profile, setProfile] = useState('')
  const [typed, setTyped] = useState('')
  const [project, setProject] = useState('')
  const [offset, setOffset] = useState(0)
  const runs = useResource(
    () =>
      autopipeApi.runs({
        state: state || undefined,
        profile: profile || undefined,
        project: project || undefined,
        limit: LIMIT,
        offset,
      }),
    [state, profile, project, offset],
  )
  const filtered = Boolean(state || profile || project)
  const page = runs.data

  function search(event: FormEvent) {
    event.preventDefault()
    setProject(typed.trim())
    setOffset(0)
  }

  return (
    <section className="space-y-3" aria-labelledby="autopipe-runs">
      <div>
        <h2 id="autopipe-runs" className="text-base font-semibold">
          자동 실행
        </h2>
        <p className="text-muted-foreground text-sm">
          엔진이 낸 실행입니다 — 새것부터. 상태는 엔진이 받는 것과 같은 셈입니다(그때그때 작업에서 셉니다). 판정(합부)은
          이 표에 없습니다 — 스터디를 클릭해 같은 기준으로 확인합니다. 작업이 모두 끝나면 1분쯤 뒤 끝난 작업이 게시되고,
          그 사이는 「게시 대기」 로 표시됩니다.
        </p>
      </div>

      <form className="flex flex-wrap items-center gap-2" onSubmit={search}>
        <select
          aria-label="자동 실행 상태"
          className={SELECT}
          value={state}
          onChange={(event) => {
            setState(event.target.value as AutoRunState | '')
            setOffset(0)
          }}
        >
          <option value="">상태 전체</option>
          {RUN_STATES.map((one) => (
            <option key={one.value} value={one.value}>
              {one.label}
            </option>
          ))}
        </select>
        <select
          aria-label="자동 실행 profile"
          className={SELECT}
          value={profile}
          onChange={(event) => {
            setProfile(event.target.value)
            setOffset(0)
          }}
        >
          <option value="">profile 전체</option>
          {profiles.map((one) => (
            <option key={one.slug} value={one.slug}>
              {one.slug} — {one.title}
            </option>
          ))}
        </select>
        <Input
          aria-label="자동 실행 과제코드"
          placeholder="과제코드(일부)"
          className="h-8 w-48"
          value={typed}
          onChange={(event) => setTyped(event.target.value)}
        />
        <Button type="submit" size="sm" variant="outline">
          검색
        </Button>
      </form>

      <ErrorNotice error={runs.error} />
      {page && page.items.length === 0 ? (
        <EmptyState
          title={filtered ? '조건에 맞는 자동 실행이 없습니다' : '자동 실행이 없습니다'}
          hint={
            filtered
              ? '상태 · profile · 과제코드를 해제하면 모든 자동 실행이 표시됩니다.'
              : '엔진이 활성 profile 로 실행을 내면 여기에 표시됩니다 — 준비 상태가 「준비됨」 이고 profile 이 활성이어야 합니다.'
          }
        />
      ) : (
        page && (
          <>
            <Table aria-label="자동 실행">
              <TableHeader>
                <TableRow>
                  <TableHead>과제</TableHead>
                  <TableHead>profile</TableHead>
                  <TableHead>스터디</TableHead>
                  <TableHead>상태</TableHead>
                  <TableHead>설계점</TableHead>
                  <TableHead>시각</TableHead>
                  <TableHead>게시</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {page.items.map((row) => (
                  <TableRow key={row.run_ref}>
                    <TableCell>
                      {row.project ?? '—'}
                      <span className="text-muted-foreground block text-xs">개발 단계 {row.revision ?? '—'}</span>
                    </TableCell>
                    <TableCell className="font-mono text-xs">
                      {row.profile}@{row.profile_version}
                    </TableCell>
                    <TableCell className="font-mono text-xs">
                      <Link
                        to={`/simulations/studies/${encodeURIComponent(row.study_id)}`}
                        className="hover:underline"
                        title={row.study_id}
                      >
                        {row.study_id.slice(0, 8)}
                      </Link>
                    </TableCell>
                    <TableCell>
                      <StatusBadge kind="auto_run" value={row.state} />
                      {row.detail && (
                        <span className="text-muted-foreground block max-w-64 truncate text-xs" title={row.detail}>
                          {row.detail}
                        </span>
                      )}
                    </TableCell>
                    <TableCell className="text-sm whitespace-nowrap tabular-nums">
                      끝남 {row.points_finished}/{row.points_total}
                      {row.points_failed > 0 && ` · 실패 ${row.points_failed}`}
                      {row.points_skipped > 0 && (
                        <span className="text-muted-foreground block text-xs">실행하지 않은 점 {row.points_skipped}</span>
                      )}
                    </TableCell>
                    <TableCell className="text-xs whitespace-nowrap">
                      생성 {shownDateTime(row.created_at)}
                      <span className="text-muted-foreground block">
                        끝남 {row.finished_at ? shownDateTime(row.finished_at) : '—'}
                      </span>
                    </TableCell>
                    <TableCell className="text-sm whitespace-nowrap">
                      <Published row={row} />
                    </TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
            <Pagination total={page.total} limit={page.limit} offset={page.offset} onChange={setOffset} unit="개" />
          </>
        )
      )}
    </section>
  )
}
