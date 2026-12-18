/**
 * 한눈에 보기 줄 — **해석 종류마다 대표 숫자를, 「믿어도 되나」 를 한 마디로.**
 */

import { describe, expect, it } from 'vitest'

import type { Convergence, Measurement, Simulation } from '@/modules/simulations/api'
import { convergenceWord, headline, measurementWord } from '@/modules/simulations/ResultGlance'
import type { AnyResult } from '@/modules/simulations/ResultPanel'

const SIM = { summary: { mass_kg: 0.502, nodes: 29890 } } as unknown as Simulation

describe('한눈에 보기 줄', () => {
  it('모달은 1차 고유진동수(방향 · 유효질량) · 탄성 모드 수 · 질량 · 절점', () => {
    const result = {
      recipe: 'modal',
      rigid_body_modes: 0,
      units: { frequency: 'Hz' },
      modes: [
        { number: 1, elastic_number: 1, frequency_hz: 1263.5, rigid_body: false, dominant_direction: 'Y', effective_mass_ratio: 0.62 },
        { number: 2, elastic_number: 2, frequency_hz: 2583.1, rigid_body: false },
      ],
    } as unknown as AnyResult
    const stats = headline(SIM, result)
    expect(stats.map((one) => one.label)).toEqual(['1차 고유진동수', '탄성 모드', '질량', '절점'])
    expect(stats[0].value).toBe('1,263.5 Hz')
    expect(stats[0].hint).toBe('Y 이동 62%')
    expect(stats[1].value).toBe('2개')
    expect(stats[3].value).toBe('29,890')
  })

  it('정적은 최대 변형 · 최대 상당응력 · 가장 큰 반력 · 측정점', () => {
    const result = {
      recipe: 'static',
      units: { displacement: 'mm', stress: 'MPa', force: 'N' },
      max_displacement: 0.3236,
      max_von_mises: 91.1,
      reactions: { 고정단: [0, 0, 66], 바닥: [1, 0, 0] },
      probes: [{ name: '끝', value: 0.31, unit: 'mm' }],
    } as unknown as AnyResult
    const stats = headline(SIM, result)
    expect(stats.map((one) => one.label)).toEqual(['최대 변형', '최대 상당응력', '반력', '측정점'])
    expect(stats[2]).toMatchObject({ value: '66 N', hint: '고정단' })
  })

  it('조화는 봉우리 주파수 · 봉우리 변위 · 감쇠비 · 측정점 봉우리', () => {
    const result = {
      recipe: 'harmonic',
      units: { frequency: 'Hz', displacement: 'mm' },
      damping_ratio: 0.02,
      points: [],
      peak: { frequency_hz: 820, max_displacement: 1.2434 },
      probes: [{ name: '측정점', value: 1.2434, unit: 'mm' }],
    } as unknown as AnyResult
    const stats = headline(SIM, result)
    expect(stats.map((one) => one.label)).toEqual(['봉우리 주파수', '봉우리 변위', '감쇠비', '측정점 봉우리'])
    expect(stats[2].value).toBe('2.0%')
  })

  it('다물체는 자유도 · 일률 균형 · 가장 큰 구동 토크 · 가장 큰 조인트 반력', () => {
    const zero = { x: [0, 0], y: [0, 0], z: [0, 0] }
    const result = {
      recipe: 'multibody',
      units: { force: 'N', moment: 'N*mm' },
      time: [0, 1],
      histories: [
        // 면 밖 성분(Fz)은 정해지지 않았다 — 크기에서 뺀다(스터디 비교 값과 같은 규칙).
        { type: 'joint_reaction', joint: '크랭크 핀', force: { x: [3, 0], y: [4, 0], z: [99, 99] }, moment: zero, undetermined: ['force.z'] },
        { type: 'joint_reaction', joint: '피스톤 핀', force: { x: [1, 0], y: [1, 0], z: [0, 0] }, moment: zero, undetermined: [] },
        { type: 'driver_effort', driver: '모터', unit: 'N*mm', value: [3, -16.9], undetermined: false },
      ],
      checks: { dof: 0, redundant: 3, steps: 10, step_s: 0.1, power_balance_pct: 0.0114 },
      warnings: [],
    } as unknown as AnyResult
    const stats = headline(SIM, result)
    expect(stats.map((one) => one.label)).toEqual(['자유도', '일률 균형', '구동 토크 최대', '반력 최대'])
    expect(stats[0]).toMatchObject({ value: '0', hint: '중복 구속 3' })
    expect(stats[2]).toMatchObject({ value: '16.9 N·mm', hint: '모터' })
    expect(stats[3]).toMatchObject({ value: '5 N', hint: '크랭크 핀' })
  })

  it('미끄럼 구동의 힘은 토크와 견주지 않는다 — 회전 구동이 없을 때만 구동 힘 최대', () => {
    const zero = { x: [0, 0], y: [0, 0], z: [0, 0] }
    const reaction = { type: 'joint_reaction', joint: '레일', force: zero, moment: zero, undetermined: [] }
    const push = { type: 'driver_effort', driver: '밀기', unit: 'N', quantity: 'force', value: [0, 250] }
    const turn = { type: 'driver_effort', driver: '돌림', unit: 'N*mm', quantity: 'torque', value: [0, -12] }
    const glance = (histories: unknown[]) =>
      headline(SIM, {
        recipe: 'multibody',
        units: { force: 'N', moment: 'N*mm' },
        time: [0, 1],
        histories,
        checks: { dof: 0, redundant: 0, steps: 10, step_s: 0.1, power_balance_pct: 0.01 },
        warnings: [],
      } as unknown as AnyResult)
    // 250 N 이 12 N·mm 보다 「크다」고 고르지 않는다 — 단위가 다르다.
    expect(glance([reaction, push, turn])[2]).toMatchObject({ label: '구동 토크 최대', value: '12 N·mm', hint: '돌림' })
    expect(glance([reaction, push])[2]).toMatchObject({ label: '구동 힘 최대', value: '250 N', hint: '밀기' })
  })

  it('메시 수렴과 실측을 한 마디로', () => {
    expect(convergenceWord(null).text).toBe('점검 안 함')
    const levels = [{ status: 'done' }, { status: 'done' }]
    expect(
      convergenceWord({ levels, metrics: [{ status: 'converged' }] } as unknown as Convergence),
    ).toMatchObject({ text: '수렴', tone: 'good' })
    expect(
      convergenceWord({
        levels,
        metrics: [{ status: 'converged' }, { status: 'diverging' }],
      } as unknown as Convergence).text,
    ).toBe('발산 있음')
    expect(measurementWord([]).text).toBe('없음')
    expect(
      measurementWord([
        { comparison: { score_pct: 7.5 } },
        { comparison: { score_pct: 2.34 } },
      ] as unknown as Measurement[]),
    ).toMatchObject({ text: '차이 2.3%', tone: 'good' })
  })
})
