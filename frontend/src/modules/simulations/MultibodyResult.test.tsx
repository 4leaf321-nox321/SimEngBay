/**
 * **다물체 시간 이력을 읽을 수 있게 보여 주는가**(ADR 0017 M-3).
 *
 * 그림 부품(`Chart`)은 jsdom 에서 크기가 0 이라 아무것도 그리지 않는다 — 그래서 그 자리에 계열 ·
 * 행을 적는 가짜를 둔다. 보는 것: ① 정해지지 않은 반력 성분은 흐린 색 · 「정해지지 않음」 이름과 까닭이
 * 함께 나오고, 크기 최대는 정해진 성분만으로 잰다. ② 구동이 걸린 조인트는 Z 모멘트가 구동 토크
 * 이력에 있다고 말하고 그 이력으로 넘어간다. ③ 값이 없는 시각(`null` — Mechanical 은 0 s 의 반력 ·
 * 가속도를 모른다)은 0 으로 메우지 않는다. ④ 바디 운동은 값마다 결과의 단위를 적는다.
 */

import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'

import type { MultibodyResult as MultibodyResultData } from '@/modules/simulations/api'
import { MultibodyResult } from '@/modules/simulations/MultibodyResult'
import type { ChartProps } from '@/shared/charts'

vi.mock('@/shared/charts', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/shared/charts')>()
  return {
    ...actual,
    Chart: (props: ChartProps) => (
      <div role="img" aria-label={props.title}>
        {props.series.map((one) => (
          <span key={one.key} data-testid="series" data-color={one.color}>
            {one.label}
          </span>
        ))}
        <span data-testid="rows">{props.data.length}</span>
        <span data-testid="empty">
          {props.data.filter((row) => props.series.every((one) => row[one.key] === null)).length}
        </span>
      </div>
    ),
  }
})

const zero = { x: [0, 0, 0], y: [0, 0, 0], z: [0, 0, 0] }

/** 슬라이더 크랭크를 세 시각으로 줄였다 — 크랭크 핀은 면 밖 성분(Fz · Mx · My)이 정해지지 않는다. */
const crank: MultibodyResultData = {
  recipe: 'multibody',
  solver: 'exudyn',
  solver_version: '1.14.6',
  units: {
    system: 'mm_n_tonne',
    time: 's',
    length: 'mm',
    velocity: 'mm/s',
    acceleration: 'mm/s^2',
    angular_velocity: 'rad/s',
    angular_acceleration: 'rad/s^2',
    force: 'N',
    moment: 'N*mm',
    mass: 'tonne',
  },
  time: [0, 1.1, 2.2],
  histories: [
    {
      type: 'joint_reaction',
      joint: '크랭크 핀',
      frame: '핀B',
      base: '크랭크',
      on: '링크',
      force: { x: [3, -6, 0], y: [4, 8, 1], z: [99, 99, 99] },
      moment: { x: [50, 50, 50], y: [7, 7, 7], z: [0, 0, 0] },
      undetermined: ['force.z', 'moment.x', 'moment.y'],
    },
    {
      type: 'driver_effort',
      driver: '모터',
      joint: '크랭크 축',
      quantity: 'torque',
      unit: 'N*mm',
      value: [3, -16.9, 0],
      undetermined: false,
    },
    {
      type: 'body_motion',
      body: '피스톤',
      at: null,
      frame: 'global',
      start: [120, 0, 0],
      displacement: { x: [0, -80, 0], y: [0, 0, 0], z: [0, 0, 0] },
      velocity: zero,
      acceleration: zero,
      angular_velocity: zero,
      angular_acceleration: zero,
    },
  ],
  bodies: [{ name: '크랭크', mass: 8.63083e-5, center: [0, 0, 0], inertia: [0, 0, 0, 0, 0, 0] }],
  checks: {
    dof: 0,
    redundant: 3,
    constraints: 21,
    steps: 4400,
    step_s: 0.0005,
    spectral_radius: 0.8,
    power_balance_pct: 0.0114,
    constraint_residual: { joint: '크랭크 핀', position: 1.2e-9, angle_rad: 3e-10 },
  },
  warnings: [],
}

describe('다물체 동역학 결과', () => {
  it('정해지지 않은 반력 성분은 흐리게 그리고 까닭을 적는다', async () => {
    render(<MultibodyResult result={crank} />)
    expect(screen.getByRole('img', { name: '조인트 크랭크 핀 반력 힘 시간 이력' })).toBeDefined()
    const series = screen.getAllByTestId('series')
    expect(series.map((one) => one.textContent)).toEqual(['Fx', 'Fy', 'Fz (정해지지 않음)'])
    expect(series[2].dataset.color).not.toBe(series[0].dataset.color)
    expect(screen.getByText(/흐린 성분\(Fz\)/)).toBeDefined()
    // 크기 최대는 면 안 성분만 — Fz(99)를 넣으면 99 가 된다.
    expect(screen.getByText('10 N')).toBeDefined()
    expect(screen.getByText('(정해진 성분만)')).toBeDefined()
    // 모멘트는 정해진 성분이 자유 축(Mz)뿐 — 0 이 아니라 모름이다.
    await userEvent.click(screen.getByRole('button', { name: '모멘트' }))
    expect(screen.getByText('모름')).toBeDefined()
    expect(screen.getByText(/흐린 성분\(Mx · My\)/)).toBeDefined()
    // 조인트 좌표계가 기준 파트에 붙어 돈다는 말 — 성분의 틀이다.
    expect(screen.getByText(/「크랭크」 에 붙어 함께 도는 조인트 좌표계 「핀B」의 성분/)).toBeDefined()
  })

  it('구동이 걸린 조인트는 Z 모멘트가 구동 토크 이력에 있다고 말하고 그리로 넘어간다(옛 결과의 이름 하나)', async () => {
    const driven: MultibodyResultData = {
      ...crank,
      checks: { ...crank.checks, redundant: 0 },
      histories: [
        {
          type: 'joint_reaction',
          joint: '회전',
          frame: '회전축',
          base: 'ground',
          on: '회전체',
          force: zero,
          moment: { x: [3, 0, -6], y: [4, 0, 8], z: [0, 0, 0] },
          undetermined: [],
          driven_by: '모터',
        },
        crank.histories[1],
      ],
    }
    render(<MultibodyResult result={driven} />)
    expect(screen.getByText(/전역에 선 조인트 좌표계 「회전축」의 성분/)).toBeDefined()
    expect(screen.getByText(/구동 「모터」 가 이 조인트의 Z 모멘트 성분을 정합니다/)).toBeDefined()
    expect(screen.getByText(/값은 그 구동의 토크 이력에 있습니다/)).toBeDefined()
    await userEvent.click(screen.getByRole('button', { name: '모멘트' }))
    expect(screen.getByText('10 N·mm')).toBeDefined()
    await userEvent.click(screen.getByRole('button', { name: '「모터」 이력 보기' }))
    expect(screen.getByRole('button', { name: '구동 힘·토크 · 모터' }).getAttribute('aria-pressed')).toBe('true')
    expect(screen.getByRole('img', { name: '구동 모터 토크 시간 이력' })).toBeDefined()
    expect(screen.getByText('16.9 N·mm')).toBeDefined()
  })

  it('구동 이력을 남기지 않았으면 어디서 더하는지 말한다', () => {
    render(
      <MultibodyResult
        result={{
          ...crank,
          checks: { ...crank.checks, redundant: 0 },
          histories: [{ ...crank.histories[0], undetermined: [], driven_by: '모터' } as MultibodyResultData['histories'][number]],
        }}
      />,
    )
    expect(screen.getByText(/그 이력은 남기지 않았습니다/)).toBeDefined()
    expect(screen.queryByRole('button', { name: '「모터」 이력 보기' })).toBeNull()
  })

  it('원통의 구동 둘은 성분마다 그 구동을 말하고, 미끄럼 구동은 힘(N)으로 그린다', async () => {
    const cylinder: MultibodyResultData = {
      ...crank,
      units: { ...crank.units, force: 'N', moment: 'N*mm' },
      checks: { ...crank.checks, redundant: 0, initial_velocity: { projected: true, changed: ['몸통'] } },
      histories: [
        {
          type: 'joint_reaction',
          joint: '원통',
          frame: '원통축',
          base: 'ground',
          on: '몸통',
          force: { x: [0.2, 0.2, 0.2], y: [0, 0, 0], z: [0, 0, 0] },
          moment: { x: [55, 55, 55], y: [0, 0, 0], z: [0, 0, 0] },
          undetermined: [],
          driven_by: { 'moment.z': '돌림', 'force.z': '올림' },
        },
        {
          type: 'driver_effort',
          driver: '올림',
          joint: '원통',
          quantity: 'force',
          unit: 'N',
          value: [2.91, 2.91, 2.77],
          undetermined: false,
        },
      ],
    }
    render(<MultibodyResult result={cylinder} />)
    expect(screen.getByText(/구동 「돌림」 가 이 조인트의 Z 모멘트 성분을 정합니다/)).toBeDefined()
    expect(screen.getByText(/구동 「올림」 가 이 조인트의 Z 힘 성분을 정합니다/)).toBeDefined()
    // 「돌림」 의 이력은 남기지 않았다 — 「올림」 만 넘어갈 수 있다.
    expect(screen.queryByRole('button', { name: '「돌림」 이력 보기' })).toBeNull()
    expect(screen.getByText('조인트에 맞게 덜어 냄 — 「몸통」')).toBeDefined()
    await userEvent.click(screen.getByRole('button', { name: '「올림」 이력 보기' }))
    expect(screen.getByRole('img', { name: '구동 올림 힘 시간 이력' })).toBeDefined()
    expect(screen.getByText('2.91 N')).toBeDefined()
  })

  it('값이 없는 시각은 0 으로 메우지 않는다', () => {
    const late: MultibodyResultData = {
      ...crank,
      solver: 'ansys',
      solver_version: '2025 R2',
      histories: [
        {
          ...crank.histories[0],
          force: { x: [null, -6, 0], y: [null, 8, 1], z: [null, 99, 99] },
        } as MultibodyResultData['histories'][number],
      ],
    }
    render(<MultibodyResult result={late} />)
    expect(screen.getByTestId('rows').textContent).toBe('3')
    expect(screen.getByTestId('empty').textContent).toBe('1')
    expect(screen.getByText('10 N')).toBeDefined()
    expect(screen.getByText('Mechanical 2025 R2')).toBeDefined()
  })

  it('가리지 못한 반력은 그렇다고 말하고 크기를 내지 않는다', () => {
    render(
      <MultibodyResult
        result={{
          ...crank,
          histories: [{ ...crank.histories[0], undetermined: null } as MultibodyResultData['histories'][number]],
        }}
      />,
    )
    expect(screen.getByText(/어느 성분이 정해지지 않는지 가리지 못했습니다/)).toBeDefined()
    expect(screen.getByText('모름')).toBeDefined()
  })

  it('바디 운동은 값마다 결과의 단위를 적고 처음 자리를 밝힌다', async () => {
    render(<MultibodyResult result={crank} />)
    await userEvent.click(screen.getByRole('button', { name: '바디 운동 · 피스톤' }))
    expect(screen.getByText(/무게중심의 변위 — 전역 성분, 단위 mm/)).toBeDefined()
    expect(screen.getByText(/처음 자리 \(120, 0, 0\) 에서 잰 변위/)).toBeDefined()
    await userEvent.click(screen.getByRole('button', { name: '각가속도' }))
    expect(screen.getByText(/파트 「피스톤」 의 각가속도 — 전역 성분, 단위 rad\/s²/)).toBeDefined()
    // 풀이에 쓴 질량 — t 를 사람이 읽는 단위로.
    expect(screen.getByText(/크랭크 86.31 g/)).toBeDefined()
    expect(screen.getByText(/크랭크 핀 · 1.2e-9 mm/)).toBeDefined()
  })
})
