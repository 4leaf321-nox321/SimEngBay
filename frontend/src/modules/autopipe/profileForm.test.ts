/**
 * profile 양식의 셈 — **출처 없는 기준은 저장하지 않고, 바뀐 칸만 보내고, 판이 오를지를 미리 말한다.**
 */

import { describe, expect, it } from 'vitest'

import type { AutoProfile } from '@/modules/autopipe/api'
import {
  blankRow,
  canonical,
  createBody,
  draftOf,
  draftProblems,
  parseCost,
  parseObject,
  planOf,
  rowProblem,
} from '@/modules/autopipe/profileForm'

const PROFILE: AutoProfile = {
  id: 'p1',
  slug: 'modal-bracket',
  title: '브래킷 모달',
  enabled: true,
  version: 2,
  cost: { minutes: 30 },
  current: {
    version: 2,
    // 서버가 `5.0` 으로 적어 둔 값도 화면에서는 5 다 — 손대지 않으면 보내지 않는다.
    spec: { recipe: 'modal', mesh: { element_size_mm: 5.0 }, modes: 5 },
    criteria: [
      { column: 'first_elastic_hz', op: '>=', value: 150.0, unit: 'Hz', source: '시험 규격 SB-T-01 3.2' },
      // 설계 변수의 `=` 는 글자 값일 수 있다 — 서버가 글자로 둔 "3" 을 화면이 숫자로 읽어도 바뀐 것이 아니다.
      { column: 'factor:두께', op: '=', value: '3', unit: '', source: '설계 지침 2.1' },
    ],
    objective: { column: 'mass_kg', goal: 'min' },
    content_sha256: 'a'.repeat(64),
    created_at: '2026-12-19T01:00:00Z',
  },
  created_at: '2026-12-18T01:00:00Z',
  updated_at: '2026-12-19T01:00:00Z',
}

describe('profile 양식', () => {
  it('JSON 칸 — 비면 없음, 문법 오류는 브라우저의 말을 싣고, 객체만 받는다', () => {
    expect(parseObject('   ')).toEqual({ value: null, error: null })
    expect(parseObject('{"recipe": "modal",').error).toMatch(/^JSON 문법 오류 — /)
    expect(parseObject('[1, 2]').error).toBe('JSON 객체({ … })여야 합니다.')
    expect(parseObject('{"recipe": "modal"}').value).toEqual({ recipe: 'modal' })
    expect(parseCost('{"minutes": 30, "note": "그림자"}').error).toBeNull()
    expect(parseCost('{"minutes": [30]}').error).toBe('비용의 값은 숫자나 글자여야 합니다 — 「minutes」')
  })

  it('출처가 비면 그 줄로는 저장할 수 없다 — 공백만 있어도 빈 것이다', () => {
    const row = { ...blankRow(), column: 'first_elastic_hz', value: '300', unit: 'Hz', source: '   ' }
    expect(rowProblem(row)).toMatch(/^출처를 입력해야 저장할 수 있습니다/)
    expect(rowProblem({ ...row, source: '제품 규격서 3.2' })).toBeNull()
    // 크기를 견주는 비교는 숫자만, `=` 는 글자도 된다(재료 이름).
    expect(rowProblem({ ...row, value: '삼백', source: '규격' })).toMatch(/숫자여야 합니다/)
    expect(rowProblem({ ...row, op: '=', column: 'factor:재료', value: 'SS400', source: '규격' })).toBeNull()

    const draft = { ...draftOf(null), slug: 'modal-new', title: '새 모달', spec: '{"recipe": "modal"}' }
    expect(draftProblems({ ...draft, criteria: [row] }, { isNew: true })).toEqual([
      expect.stringMatching(/^판정 기준 1번째 줄 — 출처를 입력해야/),
    ])
    expect(draftProblems(draft, { isNew: true })).toEqual([])
  })

  it('생성 — 글자를 다듬고 값은 숫자로 읽히면 숫자로 보낸다', () => {
    const draft = {
      ...draftOf(null),
      slug: ' modal-new ',
      title: ' 새 모달 ',
      spec: '{"recipe": "modal", "modes": 5}',
      criteria: [
        { ...blankRow(), column: ' mode:1 ', op: '>=' as const, value: ' 300 ', unit: ' Hz ', source: ' 규격 3.2 ' },
      ],
    }
    expect(createBody(draft)).toEqual({
      slug: 'modal-new',
      title: '새 모달',
      spec: { recipe: 'modal', modes: 5 },
      criteria: [{ column: 'mode:1', op: '>=', value: 300, unit: 'Hz', source: '규격 3.2' }],
      objective: null,
      cost: null,
    })
  })

  it('손대지 않은 칸은 보내지 않는다 — 열쇠 차례 · 공백 · 5.0 은 바뀐 것이 아니다', () => {
    const draft = draftOf(PROFILE)
    expect(planOf(PROFILE, draft)).toEqual({ patch: {}, bumps: false })
    // 열쇠 차례를 바꾸고 한 줄로 적어도 같은 스펙이다(서버의 내용 해시도 열쇠를 줄 세운다).
    const reordered = { ...draft, spec: '{"modes":5,"recipe":"modal","mesh":{"element_size_mm":5}}' }
    expect(planOf(PROFILE, reordered).patch).toEqual({})
    expect(canonical({ b: 1, a: { d: 2, c: 3 } })).toBe('{"a":{"c":3,"d":2},"b":1}')
  })

  it('제목 · 비용만 바꾸면 판은 그대로, 스펙 · 기준 · 목표를 바꾸면 새 판이다', () => {
    const draft = draftOf(PROFILE)
    expect(planOf(PROFILE, { ...draft, title: '브래킷 모달 — 2차', cost: '{"minutes": 45}' })).toEqual({
      patch: { title: '브래킷 모달 — 2차', cost: { minutes: 45 } },
      bumps: false,
    })
    // 비용을 비우면 지운다(null 을 보낸다).
    expect(planOf(PROFILE, { ...draft, cost: '' }).patch).toEqual({ cost: null })

    const [first, second] = draft.criteria
    const criteria = planOf(PROFILE, { ...draft, criteria: [{ ...first, value: '160' }, second] })
    expect(criteria.bumps).toBe(true)
    expect(criteria.patch).toEqual({
      criteria: [
        { column: 'first_elastic_hz', op: '>=', value: 160, unit: 'Hz', source: '시험 규격 SB-T-01 3.2' },
        { column: 'factor:두께', op: '=', value: 3, unit: '', source: '설계 지침 2.1' },
      ],
    })

    // 목표를 비우면 목표를 지운다(null) — 판이 오른다.
    expect(planOf(PROFILE, { ...draft, objectiveColumn: '' })).toEqual({
      patch: { objective: null },
      bumps: true,
    })
    expect(planOf(PROFILE, { ...draft, spec: '{"recipe": "modal", "modes": 8}' }).bumps).toBe(true)
  })
})
