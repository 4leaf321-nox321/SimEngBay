/**
 * 판 기록 — profile 의 판마다 만든 때 · 만든 사람 · 내용 해시와 **앞 판에서 바뀐 칸**(`GET
 * /api/autopipe/profiles/{slug}/versions`, ADR 0018 의 12). 바뀐 칸은 서버가 셈한다 — 화면에 같은 셈을 한 벌 더
 * 두지 않는다. 값은 글자 그대로 견준다(`5` 와 `5.0` 도 다르다 — 내용 해시가 그렇게 센다).
 *
 * 판은 해석 스펙 · 판정 기준 · 목표가 바뀔 때만 선다. 제목 · 비용의 수정은 판을 올리지 않아 여기 없고 변경
 * 이력(`autopipe.profile_changed`)에 남는다 — 판이 오르면 엔진의 입력 지문(`<식별자>@<판>`)이 바뀌어 같은 과제를
 * 다시 실행하기 때문이다.
 */

import { autopipeApi } from '@/modules/autopipe/api'
import type { AutoProfile, AutoProfileChange } from '@/modules/autopipe/api'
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

const CHANGE_LABELS: Record<AutoProfileChange['change'], string> = {
  added: '추가',
  removed: '삭제',
  changed: '수정',
}

/** 칸의 값 — 글자는 그대로, 그 밖은 JSON 으로(서버가 견준 모양 그대로). 없으면 「—」. */
function shown(value: unknown): string {
  if (value === undefined || value === null) return '—'
  return typeof value === 'string' ? value : JSON.stringify(value)
}

export function VersionsDialog({ profile, onClose }: { profile: AutoProfile; onClose: () => void }) {
  const history = useResource(() => autopipeApi.versions(profile.slug), [profile.slug])
  const rows = history.data ?? []

  return (
    <Dialog open onOpenChange={(open) => !open && onClose()}>
      <DialogContent className="max-h-[85vh] overflow-y-auto sm:max-w-3xl">
        <DialogHeader>
          <DialogTitle>판 기록 — {profile.slug}</DialogTitle>
          <DialogDescription>
            판은 해석 스펙 · 판정 기준 · 목표를 수정할 때만 오릅니다. 제목 · 비용의 수정은 판을 올리지 않아 여기에 없고
            변경 이력(autopipe.profile_changed)에 남습니다 — 판이 오르면 엔진이 입력이 바뀐 것으로 보고 같은 과제를 다시
            실행하기 때문입니다. 이미 낸 실행은 낸 때의 판 그대로입니다.
          </DialogDescription>
        </DialogHeader>

        <ErrorNotice error={history.error} />
        {rows.length > 0 && (
          <ol className="space-y-4" aria-label="판 기록">
            {rows.map((one, index) => {
              const changes = one.changes ?? []
              return (
                <li key={one.version} className="space-y-2 rounded-md border p-3">
                  <p className="flex flex-wrap items-baseline gap-x-2 text-sm">
                    <span className="font-medium">판 {one.version}</span>
                    {one.version === profile.version && <span className="text-muted-foreground text-xs">지금 판</span>}
                    <span className="text-muted-foreground text-xs">
                      {shownDateTime(one.created_at)} · {one.created_by_name ?? '—'} · 내용 해시{' '}
                      <code title={one.content_sha256}>{one.content_sha256.slice(0, 12)}…</code>
                    </span>
                  </p>
                  {index === rows.length - 1 ? (
                    <p className="text-muted-foreground text-xs">처음 판입니다.</p>
                  ) : changes.length === 0 ? (
                    <p className="text-muted-foreground text-xs">
                      바뀐 칸을 찾지 못했습니다 — 내용 해시만 다릅니다.
                    </p>
                  ) : (
                    <Table aria-label={`판 ${one.version} 에서 바뀐 칸`}>
                      <TableHeader>
                        <TableRow>
                          <TableHead>칸</TableHead>
                          <TableHead>변경</TableHead>
                          <TableHead>앞 판</TableHead>
                          <TableHead>이 판</TableHead>
                        </TableRow>
                      </TableHeader>
                      <TableBody>
                        {changes.map((change) => (
                          <TableRow key={change.path}>
                            <TableCell className="font-mono text-xs">{change.path}</TableCell>
                            <TableCell>{CHANGE_LABELS[change.change]}</TableCell>
                            <TableCell className="font-mono text-xs break-all whitespace-normal">
                              {shown(change.before)}
                            </TableCell>
                            <TableCell className="font-mono text-xs break-all whitespace-normal">
                              {shown(change.after)}
                            </TableCell>
                          </TableRow>
                        ))}
                      </TableBody>
                    </Table>
                  )}
                  <details className="text-xs">
                    <summary className="text-muted-foreground cursor-pointer">이 판의 내용</summary>
                    <pre className="bg-muted mt-2 overflow-x-auto rounded p-2">
                      {JSON.stringify({ spec: one.spec, criteria: one.criteria, objective: one.objective }, null, 2)}
                    </pre>
                  </details>
                </li>
              )
            })}
          </ol>
        )}

        <DialogFooter>
          <Button variant="outline" onClick={onClose}>
            닫기
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}
