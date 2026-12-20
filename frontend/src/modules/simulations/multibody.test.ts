/**
 * 다물체의 「크기 최대」 — **서버의 견줄 값과 같은 규칙**인가(`backend/tests/unit/test_multibody_values.py`
 * 와 같은 예). 결과 화면 · 한눈에 보기 줄의 최대와 스터디 비교의 값이 갈리면 둘 다 믿을 수 없다.
 */

import { describe, expect, it } from 'vitest'

import type { DriverEffortHistory, JointReactionHistory } from '@/modules/simulations/api'
import {
  drivenOf,
  effortIsForce,
  effortPeak,
  reactionPeak,
  shownUnit,
  targetOf,
} from '@/modules/simulations/multibody'

const PIN: JointReactionHistory = {
  type: 'joint_reaction',
  joint: '크랭크 핀',
  force: { x: [3, -6, 0], y: [4, 8, 1], z: [99, 99, 99] },
  moment: { x: [50, 50, 50], y: [7, 7, 7], z: [0, 0, 0] },
  undetermined: ['force.z', 'moment.x', 'moment.y'],
}
const TORQUE: DriverEffortHistory = {
  type: 'driver_effort',
  driver: '모터',
  quantity: 'torque',
  unit: 'N*mm',
  value: [3, -4, 0],
  undetermined: false,
}

describe('다물체 크기 최대', () => {
  it('정해지지 않은 성분은 빼고, 남은 것이 자유 축뿐이면 모름이다', () => {
    expect(reactionPeak(PIN, 3, 'force')).toBe(10)
    expect(reactionPeak(PIN, 3, 'moment')).toBeNull()
  })

  it('가리지 못한 반력은 중복 구속이 있으면 모름, 없으면 모든 성분', () => {
    const unsure = { ...PIN, undetermined: null }
    expect(reactionPeak(unsure, 3, 'force')).toBeNull()
    expect(reactionPeak(unsure, 0, 'force')).toBeCloseTo(Math.hypot(6, 8, 99))
    expect(reactionPeak({ ...PIN, undetermined: undefined }, 0, 'moment')).toBeCloseTo(Math.hypot(50, 7))
  })

  it('값이 없는 시각은 건너뛰고, 남는 시각이 없으면 모름이다', () => {
    const late = { ...PIN, force: { x: [null, -6, 0], y: [null, 8, 1], z: [null, 99, 99] } }
    expect(reactionPeak(late, 3, 'force')).toBe(10)
    const empty = { ...PIN, force: { x: [null], y: [null], z: [null] } }
    expect(reactionPeak(empty, 3, 'force')).toBeNull()
  })

  it('구동 토크는 정해졌을 때만 |값| 의 최대', () => {
    expect(effortPeak(TORQUE, 3)).toBe(4)
    expect(effortPeak({ ...TORQUE, undetermined: true }, 0)).toBeNull()
    expect(effortPeak({ ...TORQUE, undetermined: null }, 3)).toBeNull()
    expect(effortPeak({ ...TORQUE, undetermined: undefined }, 0)).toBe(4)
    expect(effortPeak({ ...TORQUE, value: [null, null] }, 0)).toBeNull()
  })

  it('구동이 정하는 성분은 성분 → 구동, 옛 결과의 이름 하나는 Z 모멘트다', () => {
    expect(drivenOf({ ...PIN, driven_by: { 'moment.z': '돌림', 'force.z': '올림' } })).toEqual({
      'moment.z': '돌림',
      'force.z': '올림',
    })
    expect(drivenOf({ ...PIN, driven_by: '모터' })).toEqual({ 'moment.z': '모터' })
    expect(drivenOf(PIN)).toEqual({})
  })

  it('미끄럼 구동은 힘이다 — 옛 결과(칸 없음)는 토크', () => {
    expect(effortIsForce({ ...TORQUE, quantity: 'force', unit: 'N' })).toBe(true)
    expect(effortIsForce(TORQUE)).toBe(false)
    expect(effortIsForce({ ...TORQUE, quantity: undefined })).toBe(false)
  })

  it('단위 · 이름을 화면 글자로', () => {
    expect(shownUnit('N*mm')).toBe('N·mm')
    expect(shownUnit('mm/s^2')).toBe('mm/s²')
    expect(shownUnit(undefined)).toBe('')
    expect(targetOf({ type: 'body_motion', body: '막대', at: '끝점' })).toBe('막대 @ 끝점')
    expect(targetOf({ type: 'body_motion', body: '막대', at: null })).toBe('막대')
  })
})
