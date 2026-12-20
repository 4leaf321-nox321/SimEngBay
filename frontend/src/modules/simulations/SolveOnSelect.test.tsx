/**
 * 풀 곳 — STE 를 못 고르면 까닭을 그대로, 고를 수 있으면 대기열을 보인다(요청서 E-2).
 */

import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import type { SolvePlace } from '@/modules/simulations/api'

const solvePlaces = vi.hoisted(() => vi.fn())
vi.mock('@/modules/simulations/api', () => ({ simulationApi: { solvePlaces } }))

import { SolveOnSelect } from '@/modules/simulations/SolveOnSelect'

const LOCAL: SolvePlace = {
  place: 'local',
  label: '이 서버',
  available: true,
  allowed: true,
  reason: null,
  queue: null,
  note: '메시 · 솔브 · 추출을 모두 이 서버에서 합니다.',
}
const STE: SolvePlace = {
  place: 'ste',
  label: 'STE 클러스터',
  available: true,
  allowed: true,
  reason: null,
  queue: {
    nodes_total: 24,
    nodes_idle: 3,
    cpus_total: 1536,
    cpus_allocated: 1440,
    cpus_idle: 96,
    max_ncpu: 64,
    slurm_version: '23.11.4',
    mine_pending: 1,
    mine_running: 0,
  },
  note: '메시 · 추출은 이 서버, 솔브(ccx)만 STE 에서 — 건 사람 명의로 잡을 냅니다.',
}

describe('풀 곳', () => {
  beforeEach(() => vi.clearAllMocks())

  it('STE 를 고르면 대기열 요약을 보인다', async () => {
    solvePlaces.mockResolvedValue([LOCAL, STE])
    const onChange = vi.fn()
    const { rerender } = render(<SolveOnSelect id="s" value="local" solver="calculix" onChange={onChange} />)
    const option = (await screen.findByRole('option', { name: 'STE 클러스터' })) as HTMLOptionElement
    await waitFor(() => expect(option.disabled).toBe(false))
    await userEvent.selectOptions(screen.getByLabelText('풀 곳'), 'ste')
    expect(onChange).toHaveBeenCalledWith('ste')
    rerender(<SolveOnSelect id="s" value="ste" solver="calculix" onChange={onChange} />)
    expect(
      screen.getByText('STE 지금: 노드 24대 · 빈 노드 3 · 남은 코어 96 / 1,536 · 내 잡 대기 1 · 실행 0'),
    ).toBeInTheDocument()
  })

  it('못 읽은 칸은 지어내지 않는다', async () => {
    solvePlaces.mockResolvedValue([LOCAL, { ...STE, queue: { nodes_total: 24 } }])
    render(<SolveOnSelect id="s" value="ste" solver="calculix" onChange={vi.fn()} />)
    expect(await screen.findByText('STE 지금: 노드 24대')).toBeInTheDocument()
  })

  it('못 고르면 까닭을 그대로 보인다', async () => {
    solvePlaces.mockResolvedValue([
      LOCAL,
      {
        ...STE,
        available: false,
        queue: null,
        reason: '이 STE 에 「calculix」 앱이 없습니다(404: 알 수 없는 앱: calculix)',
      },
    ])
    render(<SolveOnSelect id="s" value="local" solver="calculix" onChange={vi.fn()} />)
    expect(await screen.findByText(/「calculix」 앱이 없습니다/)).toBeInTheDocument()
    const option = screen.getByRole('option', { name: /STE 클러스터 — 지금 고를 수 없음/ }) as HTMLOptionElement
    expect(option.disabled).toBe(true)
  })

  it('STE 사용이 허용되지 않은 사람은 고를 수 없고 까닭을 본다', async () => {
    // 2026-12-20 사용자 결정: 시스템 관리자가 사람마다 허용한다 — 화면은 서버가 준 값으로만 가른다.
    solvePlaces.mockResolvedValue([
      LOCAL,
      {
        ...STE,
        available: false,
        allowed: false,
        queue: null,
        reason: '시스템 관리자가 STE 사용을 허용한 사람만 STE 에서 풀 수 있습니다 — 관리 › 계정에서 정합니다.',
      },
    ])
    render(<SolveOnSelect id="s" value="local" solver="calculix" onChange={vi.fn()} />)
    expect(await screen.findByText(/STE 사용을 허용한 사람만/)).toBeInTheDocument()
    const option = screen.getByRole('option', { name: /STE 클러스터 — 허용되지 않음/ }) as HTMLOptionElement
    expect(option.disabled).toBe(true)
  })

  it('허용이 풀리면 STE 로 골라 둔 값을 이 서버로 돌린다', async () => {
    solvePlaces.mockResolvedValue([LOCAL, { ...STE, available: true, allowed: false }])
    const onChange = vi.fn()
    render(<SolveOnSelect id="s" value="ste" solver="calculix" onChange={onChange} />)
    await waitFor(() => expect(onChange).toHaveBeenCalledWith('local'))
  })

  it('Ansys 로 바꾸면 이 서버로 돌린다 — STE 는 CalculiX 만', async () => {
    solvePlaces.mockResolvedValue([LOCAL, STE])
    const onChange = vi.fn()
    render(<SolveOnSelect id="s" value="ste" solver="ansys" onChange={onChange} />)
    await waitFor(() => expect(onChange).toHaveBeenCalledWith('local'))
  })
})
