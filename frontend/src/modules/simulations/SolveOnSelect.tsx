/**
 * 풀 곳 — 「이 서버 / STE 클러스터」(요청서 E-2). 작업을 거는 창이 쓴다(새 작업 · DOE 가져오기).
 *
 * **STE 를 못 고르면 까닭을 그대로 보인다** — 서버가 그 사람 명의로 물어 본 답이다(설정 없음 ·
 * STE 가 그 사람을 거절함 · 응답 없음 · STE 에 CalculiX 앱이 없음, `GET /simulations/solve-places`).
 * **STE 사용은 시스템 관리자가 사람마다 허용한다**(2026-12-20 사용자 결정, 관리 › 계정) — 허용되지 않은
 * 사람에게는 서버가 STE 를 묻지 않고 `allowed: false` 로 답하고, 선택지는 「허용되지 않음」 으로 닫힌다.
 * 고를 수 있으면 대기열 요약(남은 코어 · 내 대기 잡)을 옆에 둔다 — 92% 할당이면 기다릴 수 있다는
 * 것을 미리 안다.
 *
 * STE 는 **CalculiX 의 솔브만** 보낸다 — Ansys 면 고를 수 없다. DOE 는 실행 한 번에 풀 곳 하나다
 * (점마다 다르면 설계점 비교가 흔들린다) — 이 칸이 모든 점의 스펙에 같이 실린다.
 */

import { useEffect, useState } from 'react'

import { simulationApi } from '@/modules/simulations/api'
import type { SolvePlace } from '@/modules/simulations/api'
import { SOLVE_ON_LABELS } from '@/modules/simulations/labels'
import type { SolveOn } from '@/modules/simulations/labels'
import type { Solver } from '@/modules/simulations/SolverSelect'
import { Label } from '@/shared/components/ui/label'

interface Props {
  id: string
  value: SolveOn
  solver: Solver
  onChange: (next: SolveOn) => void
}

function queueLine(place: SolvePlace): string | null {
  const queue = place.queue
  if (!queue) return null
  const parts: string[] = []
  // STE 의 `GET /api/cluster`(노드 · 코어)와 내 잡 수(`GET /api/jobs?mine=1`) — 못 읽은 칸은
  // 비어 오고, 지어내지 않는다. 클러스터 전체의 대기 잡 수는 STE 가 주지 않는다.
  if (queue.nodes_total != null) parts.push(`노드 ${queue.nodes_total.toLocaleString()}대`)
  if (queue.nodes_idle != null) parts.push(`빈 노드 ${queue.nodes_idle.toLocaleString()}`)
  if (queue.cpus_idle != null)
    parts.push(
      `남은 코어 ${queue.cpus_idle.toLocaleString()}` +
        (queue.cpus_total != null ? ` / ${queue.cpus_total.toLocaleString()}` : ''),
    )
  if (queue.mine_pending != null || queue.mine_running != null)
    parts.push(`내 잡 대기 ${queue.mine_pending ?? 0} · 실행 ${queue.mine_running ?? 0}`)
  return parts.length ? parts.join(' · ') : null
}

export function SolveOnSelect({ id, value, solver, onChange }: Props) {
  const [places, setPlaces] = useState<SolvePlace[]>([])

  useEffect(() => {
    let disposed = false
    simulationApi
      .solvePlaces()
      .then((found) => {
        if (!disposed) setPlaces(found)
      })
      // **못 물어봐도 이 서버로는 건다** — STE 선택지만 빠진다.
      .catch(() => {})
    return () => {
      disposed = true
    }
  }, [])

  const ste = places.find((one) => one.place === 'ste')
  const calculix = solver === 'calculix'
  // 허용은 서버가 정한다 — 화면은 받은 값으로만 가른다(칸이 없는 옛 서버는 허용으로 본다).
  const allowed = ste?.allowed !== false
  const steOk = calculix && allowed && ste?.available === true

  // 고를 수 없게 됐으면(솔버를 Ansys 로 바꿈) 이 서버로 돌린다 — 몰래 STE 로 남기지 않는다.
  useEffect(() => {
    if (value === 'ste' && !steOk && places.length > 0) onChange('local')
  }, [value, steOk, places.length, onChange])

  const why =
    ste && !allowed
      ? ste.reason
      : !calculix
        ? 'STE 에서는 CalculiX 만 풉니다.'
        : ste && !ste.available
          ? ste.reason
          : null
  const chosen = value === 'ste' ? ste : places.find((one) => one.place === 'local')
  const queue = value === 'ste' && ste ? queueLine(ste) : null

  return (
    <div className="space-y-1.5">
      <Label htmlFor={id}>풀 곳</Label>
      <select
        id={id}
        className="border-input bg-background h-9 w-full rounded-md border px-3 text-sm"
        value={value}
        onChange={(event) => onChange(event.target.value as SolveOn)}
      >
        <option value="local">{SOLVE_ON_LABELS.local} (기본)</option>
        <option value="ste" disabled={!steOk}>
          {SOLVE_ON_LABELS.ste}
          {steOk ? '' : allowed ? ' — 지금 고를 수 없음' : ' — 허용되지 않음'}
        </option>
      </select>
      {chosen?.note && <p className="text-muted-foreground text-xs">{chosen.note}</p>}
      {queue && <p className="text-muted-foreground text-xs">STE 지금: {queue}</p>}
      {why && value === 'local' && ste && (
        <p className="text-muted-foreground text-xs">STE 클러스터를 못 고르는 까닭: {why}</p>
      )}
    </div>
  )
}
