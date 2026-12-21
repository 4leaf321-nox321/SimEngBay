import { render, screen, waitFor } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import { simulationApi } from '@/modules/simulations/api'
import { SolverSelect } from '@/modules/simulations/SolverSelect'

vi.mock('@/modules/simulations/api', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/modules/simulations/api')>()
  return { ...actual, simulationApi: { ...actual.simulationApi, solvers: vi.fn() } }
})

const LOCAL = /이 서버에서 푸는 작업을 집는 워커가 없습니다/
const STE = /STE 작업을 집는 워커가 없습니다/
const NONE = /이 솔버를 집는 워커가 없습니다/

function show(solveOn?: 'local' | 'ste') {
  return render(<SolverSelect id="s" value="calculix" onChange={() => {}} solveOn={solveOn} />)
}

describe('솔버 선택 — 고른 풀 곳을 집는 워커(ADR 0020)', () => {
  beforeEach(() => {
    vi.mocked(simulationApi.solvers).mockReset()
  })

  it('워커가 모두 STE 전용이면 이 서버로 걸 때 미리 말한다', async () => {
    vi.mocked(simulationApi.solvers).mockResolvedValue([
      { solver: 'calculix', workers_alive: 2, queued: 0, workers_by_place: { local: 0, ste: 2 } },
    ])
    show()
    await waitFor(() => expect(screen.getByText(LOCAL)).toBeDefined())
    expect(screen.queryByText(NONE)).toBeNull()
  })

  it('워커가 모두 이 서버 전용이면 STE 로 걸 때 미리 말한다', async () => {
    vi.mocked(simulationApi.solvers).mockResolvedValue([
      { solver: 'calculix', workers_alive: 1, queued: 0, workers_by_place: { local: 1, ste: 0 } },
    ])
    show('ste')
    await waitFor(() => expect(screen.getByText(STE)).toBeDefined())
  })

  it('고른 풀 곳을 집는 워커가 있으면 말하지 않는다', async () => {
    vi.mocked(simulationApi.solvers).mockResolvedValue([
      { solver: 'calculix', workers_alive: 2, queued: 0, workers_by_place: { local: 1, ste: 1 } },
    ])
    show('ste')
    await waitFor(() => expect(simulationApi.solvers).toHaveBeenCalled())
    expect(screen.queryByText(STE)).toBeNull()
    expect(screen.queryByText(LOCAL)).toBeNull()
  })

  it('솔버를 집는 워커가 아예 없으면 그 말만 한다 — 같은 일을 두 번 말하지 않는다', async () => {
    vi.mocked(simulationApi.solvers).mockResolvedValue([
      { solver: 'calculix', workers_alive: 0, queued: 1, workers_by_place: { local: 0, ste: 0 } },
    ])
    show()
    await waitFor(() => expect(screen.getByText(NONE)).toBeDefined())
    expect(screen.queryByText(LOCAL)).toBeNull()
  })

  it('서버가 모르거나(-1) 칸이 없는 옛 서버면 말하지 않는다', async () => {
    vi.mocked(simulationApi.solvers).mockResolvedValue([
      { solver: 'calculix', workers_alive: -1, queued: 0, workers_by_place: { local: -1, ste: -1 } },
    ])
    const { unmount } = show()
    await waitFor(() => expect(simulationApi.solvers).toHaveBeenCalled())
    expect(screen.queryByText(LOCAL)).toBeNull()
    unmount()

    vi.mocked(simulationApi.solvers).mockResolvedValue([{ solver: 'calculix', workers_alive: 2, queued: 0 }])
    show()
    await waitFor(() => expect(simulationApi.solvers).toHaveBeenCalledTimes(2))
    expect(screen.queryByText(LOCAL)).toBeNull()
  })
})
