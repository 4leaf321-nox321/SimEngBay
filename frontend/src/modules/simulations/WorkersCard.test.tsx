/**
 * 「워커 · 솔버」 카드 — **영원히 대기하는 작업을 말하는가.**
 *
 * CalculiX 작업이 있는데 CalculiX 를 집는 워커가 없으면 그 작업은 대기에서 안 움직이고, 아무도
 * 그 사실을 말해 주지 않는다. 신호가 끊긴 워커는 「응답 없음」 으로 보여야 한다. 워커가 집는 풀 곳이
 * 갈리면(ADR 0020) 솔버를 집는 워커는 있어도 그 풀 곳을 아무도 안 집을 수 있다 — 그것도 말한다.
 */

import { render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import { simulationApi } from '@/modules/simulations/api'
import type { WorkersOverview } from '@/modules/simulations/api'
import { ago, placesOf, WorkersCard } from '@/modules/simulations/WorkersCard'

vi.mock('@/modules/simulations/api', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/modules/simulations/api')>()
  return { ...actual, simulationApi: { ...actual.simulationApi, workers: vi.fn() } }
})

const NOW = '2026-10-03T09:00:00Z'

const OVERVIEW: WorkersOverview = {
  alive: 1,
  workers: [
    {
      id: 'srv1:4101',
      hostname: 'srv1',
      pid: 4101,
      version: '0.3.0',
      executor: 'local',
      solvers: ['ansys'],
      places: [],
      tools: { ccx: '/usr/bin/ccx', gmsh: '/usr/bin/gmsh', ansys: { path: '/ansys_inc/v252/ansys/bin/ansys252', checked: true } },
      state: 'busy',
      started_at: NOW,
      last_seen_at: NOW,
      silent_seconds: 4,
      job: {
        id: 'b6f1b5aa-0000-4000-8000-000000000001',
        name: '브래킷 p0003',
        status: 'solving',
        recipe: 'modal',
        solver: 'ansys',
        started_at: NOW,
        cancelling: false,
      },
    },
    {
      id: 'srv1:4102',
      hostname: 'srv1',
      pid: 4102,
      version: '0.3.0',
      executor: 'local',
      solvers: ['calculix'],
      places: ['ste'],
      tools: { ccx: null, gmsh: null, ansys: { checked: false, note: '모의' } },
      state: 'lost',
      started_at: NOW,
      last_seen_at: NOW,
      silent_seconds: 312,
      job: null,
    },
  ],
  queues: [
    { solver: 'ansys', queued: 0, running: 1, oldest_queued_seconds: null, workers_alive: 1 },
    { solver: 'calculix', queued: 3, running: 0, oldest_queued_seconds: 600, workers_alive: 0 },
  ],
  place_gaps: [],
  license_holders: [
    {
      simulation_id: 'b6f1b5aa-0000-4000-8000-000000000001',
      name: '브래킷 p0003',
      status: 'solving',
      worker_id: 'srv1:4101',
      started_at: NOW,
    },
  ],
}

function show() {
  return render(
    <MemoryRouter>
      <WorkersCard />
    </MemoryRouter>,
  )
}

describe('워커 · 솔버', () => {
  beforeEach(() => {
    vi.mocked(simulationApi.workers).mockReset().mockResolvedValue(OVERVIEW)
  })

  it('집을 워커가 없는 솔버의 대기를 맨 위에 말한다', async () => {
    show()
    await waitFor(() =>
      expect(screen.getByText(/CalculiX \(오픈소스\) 작업 3개가 기다리지만/)).toBeDefined(),
    )
  })

  it('CalculiX 워커가 하나뿐이면 한 줄로 선다고 말한다(Ansys 하나는 정상)', async () => {
    const lonely = OVERVIEW.queues.map((one) =>
      one.solver === 'calculix' ? { ...one, workers_alive: 1 } : one,
    )
    vi.mocked(simulationApi.workers).mockResolvedValue({ ...OVERVIEW, queues: lonely })
    show()
    await waitFor(() =>
      expect(screen.getByText(/CalculiX 를 집는 워커가 1개입니다/)).toBeDefined(),
    )
    expect(screen.getByText(/지금 3건 대기/)).toBeDefined()
  })

  it('CalculiX 워커가 여럿이어도 이 서버 자리가 하나면 STE 전용을 빼고 센다', async () => {
    // STE 전용 워커는 솔브 동안 STE 를 기다리기만 한다 — 이 서버 작업은 그래도 한 줄로 선다(ADR 0020).
    const queues = OVERVIEW.queues.map((one) =>
      one.solver === 'calculix'
        ? { ...one, workers_alive: 3, workers_by_place: { local: 1, ste: 2 } }
        : one,
    )
    vi.mocked(simulationApi.workers).mockResolvedValue({ ...OVERVIEW, queues })
    show()
    await waitFor(() =>
      expect(
        screen.getByText(/이 서버에서 푸는 CalculiX 를 집는 워커가 1개입니다\(STE 전용 워커 2개는 빼고 셉니다\)/),
      ).toBeDefined(),
    )
  })

  it('이 서버 자리가 둘 이상이면 하나뿐이라고 말하지 않는다', async () => {
    const queues = OVERVIEW.queues.map((one) =>
      one.solver === 'calculix'
        ? { ...one, workers_alive: 3, workers_by_place: { local: 2, ste: 2 } }
        : one,
    )
    vi.mocked(simulationApi.workers).mockResolvedValue({ ...OVERVIEW, queues })
    show()
    await waitFor(() => expect(screen.getByText('응답 없음')).toBeDefined())
    expect(screen.queryByText(/워커가 1개입니다/)).toBeNull()
  })

  it('신호가 끊긴 워커를 응답 없음으로 보여 준다', async () => {
    show()
    await waitFor(() => expect(screen.getByText('응답 없음')).toBeDefined())
    expect(screen.getByText('5분 전')).toBeDefined()
    // 워커가 적은 값 — 집는 솔버와 깔린 도구.
    expect(screen.getAllByText('Ansys').length).toBeGreaterThan(0)
    expect(screen.getByText(/ccx 없음/)).toBeDefined()
  })

  it('워커마다 집는 풀 곳을 보인다 — 비면 둘 다', async () => {
    show()
    await waitFor(() => expect(screen.getByText('집는 풀 곳')).toBeDefined())
    expect(screen.getByText('둘 다')).toBeDefined()
    expect(screen.getByText('STE 클러스터')).toBeDefined()
    expect(placesOf({ places: ['local', 'ste'] })).toBe('이 서버 · STE 클러스터')
    // 모르는 이름은 그대로 — 워커가 적은 값을 감추지 않는다(워커는 경고하고 그 이름을 안 집는다).
    expect(placesOf({ places: ['local', 'stee'] })).toBe('이 서버 · stee')
  })

  it('솔버를 집는 워커는 있는데 그 풀 곳을 아무도 안 집으면 운영자가 할 일을 말한다', async () => {
    vi.mocked(simulationApi.workers).mockResolvedValue({
      ...OVERVIEW,
      place_gaps: [
        { solver: 'calculix', place: 'ste', queued: 2 },
        { solver: 'calculix', place: 'local', queued: 5 },
      ],
    })
    show()
    await waitFor(() =>
      expect(
        screen.getByText(/STE 클러스터로 푸는 CalculiX \(오픈소스\) 작업 2개가 기다리지만 STE 작업을 집는/),
      ).toBeDefined(),
    )
    expect(screen.getByText(/지금 워커는 모두 이 서버 작업만 집습니다/)).toBeDefined()
    expect(
      screen.getByText(/이 서버에서 푸는 CalculiX \(오픈소스\) 작업 5개가 기다리지만 이 서버 작업을 집는/),
    ).toBeDefined()
    expect(screen.getByText(/지금 워커는 모두 STE 작업만 집습니다/)).toBeDefined()
  })

  it('풀 곳이 모자라지 않으면 그 경고를 안 보인다', async () => {
    show()
    await waitFor(() => expect(screen.getByText('집는 풀 곳')).toBeDefined())
    expect(screen.queryByText(/살아 있는 워커가 없습니다 — 지금 워커는 모두/)).toBeNull()
  })

  it('라이선스를 쥔 작업을 해석 작업 기준이라고 밝혀 보여 준다', async () => {
    show()
    await waitFor(() => expect(screen.getByText('Ansys 라이선스를 쥔 작업')).toBeDefined())
    expect(screen.getAllByText('브래킷 p0003').length).toBe(2)
    expect(screen.getByText(/해석 작업 기준입니다/)).toBeDefined()
  })

  it('신호를 적는 워커가 없으면 그 까닭을 말한다', async () => {
    vi.mocked(simulationApi.workers).mockResolvedValue({ ...OVERVIEW, workers: [], alive: 0 })
    show()
    await waitFor(() => expect(screen.getByText('신호를 적는 워커가 없습니다')).toBeDefined())
  })

  it('지난 시간을 사람의 말로 적는다', () => {
    expect(ago(12)).toBe('12초 전')
    expect(ago(312)).toBe('5분 전')
    expect(ago(7300)).toBe('2시간 전')
  })
})
