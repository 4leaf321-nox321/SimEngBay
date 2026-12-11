/**
 * 제목 줄의 설명은 글 한 줄만이 아니다 — DOE 스터디는 기준정보 칩 목록(`<ul>`)을 싣는다.
 */

import { render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, describe, expect, it, vi } from 'vitest'

import { PageHeader } from '@/shared/components/PageHeader'

describe('제목 줄', () => {
  afterEach(() => vi.restoreAllMocks())

  it('설명에 목록을 실어도 HTML 중첩 경고가 나지 않는다', () => {
    // 설명을 <p> 로 감싸던 때는 스터디 화면이 「<ul> cannot be a descendant of <p>」 를 콘솔에
    // 냈다(2026-12-12 (h) 실측 — v0.40.1 부터).
    const errors = vi.spyOn(console, 'error').mockImplementation(() => {})
    render(
      <MemoryRouter>
        <PageHeader
          title="스터디"
          description={
            <>
              설계점 2개
              <span className="block">
                <ul aria-label="기준정보">
                  <li>적용 모델 P5 플립</li>
                </ul>
              </span>
            </>
          }
        />
      </MemoryRouter>,
    )
    expect(screen.getByRole('list', { name: '기준정보' })).toBeDefined()
    const nesting = errors.mock.calls.filter((args) => /descendant|nested|hydration/.test(String(args[0])))
    expect(nesting).toEqual([])
  })
})
