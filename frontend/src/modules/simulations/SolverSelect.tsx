/**
 * 솔버 선택 — 작업을 만드는 자리가 **같은 칸**을 쓴다(새 해석 작업 창 · 메시 수렴 점검).
 *
 * 두 창이 각자 글을 들고 있으면 한쪽만 고쳐진다(실측: 새 작업 창은 CalculiX 가 정적 · 조화를
 * 풀게 된 뒤에도 「지금은 모달만 된다」 고 적고 있었다).
 *
 * 네이티브 `<select>` 다 — 고를 것이 둘이고, 시험이 `selectOptions` 로 바로 고를 수 있다.
 *
 * **다물체 동역학은 고를 것이 다르다**(ADR 0017) — Exudyn 이 풀고(기본), Ansys Mechanical 은 같은
 * 기구를 풀어 대조한다(M-5 — 라이선스 PC 의 Ansys 워커가 집는다).
 *
 * ## 집을 워커가 없으면 말한다
 *
 * 그 솔버를 집는 살아 있는 워커가 없으면 작업은 **대기에서 영원히 안 움직이고**, 아무도 그
 * 사실을 말해 주지 않는다. 그래서 고르는 자리에서 미리 말한다. 서버가 모르면(`-1` — 신호를
 * 적는 워커가 없는 옛 설치 · 요청 안에서 도는 설치) 말하지 않는다: 「모른다」 를 「없다」 로
 * 말하면 멀쩡한 설치에서 사람을 놀라게 한다.
 *
 * **풀 곳까지 본다**(ADR 0020) — 그 솔버를 집는 워커는 있어도 고른 풀 곳(이 서버 · STE)을 집는
 * 워커가 없으면 작업은 똑같이 대기에 남는다(예: 워커가 모두 STE 전용인데 이 서버로 건다). 서버가
 * 준 풀 곳마다의 수(`workers_by_place`)로 미리 말한다 — 칸이 없는 옛 서버 · `-1`(모름)이면 말하지
 * 않는다. 솔버를 집는 워커가 아예 없으면 그 말이 먼저고, 같은 일을 두 번 말하지 않는다.
 */

import { useEffect, useState } from 'react'

import { simulationApi } from '@/modules/simulations/api'
import type { SolverAvailability } from '@/modules/simulations/api'
import type { SolveOn } from '@/modules/simulations/labels'
import { Label } from '@/shared/components/ui/label'

export type Solver = 'ansys' | 'calculix' | 'exudyn'

interface Props {
  id: string
  value: Solver
  onChange: (next: Solver) => void
  /** 다물체 동역학의 점 — Exudyn 과 Mechanical 대조만 보인다. */
  mechanism?: boolean
  /** 이 작업을 풀 곳 — 비우면 이 서버(스펙에 `solve_on` 이 없을 때와 같다). */
  solveOn?: SolveOn
}

/** 고른 풀 곳을 집는 워커가 없을 때의 말 — 서버의 대기 까닭(`held_by: places`)과 같은 뜻이다. */
const PLACE_STRANDED: Record<SolveOn, string> = {
  local:
    '지금 이 서버에서 푸는 작업을 집는 워커가 없습니다(워커가 모두 STE 작업만 집습니다) — 실행하면 운영자가 이 서버 작업을 집는 워커를 띄울 때까지 대기합니다.',
  ste: '지금 STE 작업을 집는 워커가 없습니다(워커가 모두 이 서버 작업만 집습니다) — 실행하면 운영자가 STE 작업을 집는 워커를 띄울 때까지 대기합니다.',
}

export function SolverSelect({ id, value, onChange, mechanism = false, solveOn = 'local' }: Props) {
  const [known, setKnown] = useState<SolverAvailability[]>([])

  useEffect(() => {
    let disposed = false
    simulationApi
      .solvers()
      .then((found) => {
        if (!disposed) setKnown(found)
      })
      // **못 물어봐도 고르는 일은 막지 않는다** — 경고만 빠진다.
      .catch(() => {})
    return () => {
      disposed = true
    }
  }, [])

  const chosen = known.find((one) => one.solver === value)
  const stranded = chosen !== undefined && chosen.workers_alive === 0
  const placeStranded =
    !stranded &&
    chosen !== undefined &&
    chosen.workers_alive > 0 &&
    chosen.workers_by_place?.[solveOn] === 0

  return (
    <div className="space-y-1.5">
      <Label htmlFor={id}>솔버</Label>
      <select
        id={id}
        className="border-input bg-background h-9 w-full rounded-md border px-3 text-sm"
        value={value}
        onChange={(event) => onChange(event.target.value as Solver)}
      >
        {mechanism ? (
          <>
            <option value="exudyn">Exudyn (다물체 · 서버에서 바로)</option>
            <option value="ansys">Ansys Mechanical 대조 (라이선스 PC)</option>
          </>
        ) : (
          <>
            <option value="calculix">CalculiX (기본 · 서버에서 바로)</option>
            <option value="ansys">Ansys (라이선스 PC)</option>
          </>
        )}
      </select>
      <p className="text-muted-foreground text-xs">
        {mechanism
          ? value === 'ansys'
            ? '같은 기구를 Ansys Mechanical(과도 구조 해석 · 강체 · 조인트)로 풀어 Exudyn 과 대조합니다. 라이선스가 있는 PC 에서 한 점에 몇 분씩 풉니다.'
            : '오픈소스 다물체 해석기로 서버에서 바로 풉니다. 메시 · 물성 없이 CAD 가 보낸 질량 · 관성 · 조인트 · 구동으로 풉니다.'
          : value === 'ansys'
            ? '라이선스가 있는 PC 에서 실행합니다. 조건을 가장 많이 반영합니다.'
            : '라이선스 없이 서버에서 바로 실행하고 여러 건을 동시에 처리합니다. 요소 크기가 필요하고, 반영하지 못하는 조건은 까닭과 함께 거절합니다.'}
      </p>
      {stranded && (
        <p className="text-xs text-amber-700 dark:text-amber-400">
          지금 이 솔버를 집는 워커가 없습니다 — 실행하면 워커가 뜰 때까지 대기합니다
          {chosen.queued > 0 ? `(이미 ${chosen.queued}건 대기 중)` : ''}.
        </p>
      )}
      {placeStranded && (
        <p className="text-xs text-amber-700 dark:text-amber-400">{PLACE_STRANDED[solveOn]}</p>
      )}
    </div>
  )
}
