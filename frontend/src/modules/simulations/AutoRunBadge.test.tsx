/**
 * 「자동」 배지 — **자동 파이프라인이 건 작업(`auto_run_id`)에만** 단다. 그 작업은 서비스 계정 명의라 게시할
 * 사람이 없어 실행이 끝나면 저절로 게시된다 — 툴팁이 그것을 말한다.
 */

import { render, screen, within } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { describe, expect, it } from 'vitest'

import type { StudyPoint } from '@/modules/simulations/api'
import { AUTO_RUN_HINT, AUTO_RUN_LABEL } from '@/modules/simulations/labels'
import { AutoRunBadge } from '@/modules/simulations/Publishing'
import { StudyPoints } from '@/modules/simulations/StudyPoints'

const point = (number: number, extra: Partial<StudyPoint> = {}): StudyPoint => ({
  simulation_id: `p${number}`,
  number,
  params: { 두께: number + 2 },
  status: 'done',
  published: false,
  recipe: 'modal',
  solver: 'calculix',
  solve_on: 'local',
  ...extra,
})

describe('「자동」 배지', () => {
  it('「자동」 이라 적고, 툴팁은 저절로 게시된다는 것을 말한다', () => {
    render(<AutoRunBadge />)
    const badge = screen.getByText(AUTO_RUN_LABEL)
    expect(badge).toHaveTextContent('자동')
    expect(badge).toHaveAttribute('title', '자동 파이프라인이 실행한 작업 — 실행이 끝나면 자동으로 게시됩니다')
    expect(AUTO_RUN_HINT).toBe(badge.getAttribute('title'))
  })

  it('DOE 의 설계점 표 — 자동 실행의 점에만 단다(대화 안 화면도 같다)', () => {
    const points = [point(1, { auto_run_id: 'run-1', published: true }), point(2, { auto_run_id: null }), point(3)]
    const { unmount } = render(
      <MemoryRouter>
        <StudyPoints points={points} factors={['두께']} />
      </MemoryRouter>,
    )
    const rowOf = (name: string) => screen.getByText(name).closest('tr')!
    expect(within(rowOf('p0001')).getByTitle(AUTO_RUN_HINT)).toHaveTextContent('자동')
    expect(within(rowOf('p0002')).queryByTitle(AUTO_RUN_HINT)).toBeNull()
    expect(within(rowOf('p0003')).queryByTitle(AUTO_RUN_HINT)).toBeNull()
    unmount()

    // 패널(`linked={false}`)은 점을 잇지 않을 뿐 배지는 같다.
    render(<StudyPoints points={points} factors={['두께']} linked={false} />)
    expect(screen.getAllByTitle(AUTO_RUN_HINT)).toHaveLength(1)
  })
})
