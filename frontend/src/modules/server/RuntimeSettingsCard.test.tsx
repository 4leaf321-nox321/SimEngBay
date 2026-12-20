/**
 * 서버 화면의 「해석 설정」 — 지금 값 · 어디서 왔나 · 언제 듣나를 보이고, 고치면 서버 설정으로 둔다.
 */

import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import type { RuntimeSetting, SteCheck } from '@/shared/api/types'

const get = vi.hoisted(() => vi.fn())
const put = vi.hoisted(() => vi.fn())
const del = vi.hoisted(() => vi.fn())
vi.mock('@/shared/api/client', () => ({ api: { get, put, delete: del } }))
// STE 묶음 머리의 「쓸 수 있는 사람 N명」 은 계정 요약에서 온다 — 설정 목록(`get`)과 따로 센다.
const summary = vi.hoisted(() => vi.fn())
vi.mock('@/modules/accounts/api', () => ({ accountApi: { summary } }))

const BONDING: RuntimeSetting = {
  key: 'calculix_bonding',
  env: 'CALCULIX_BONDING',
  label: '본딩 방식',
  group: 'calculix',
  kind: 'choice',
  help: 'lever — 바디를 따로 메시하고 간극을 둔 채 구속식(기본).',
  choices: ['lever', 'tie', 'shared'],
  minimum: null,
  maximum: null,
  unit: '',
  default: 'lever',
  value: 'lever',
  source: 'default',
  server_value: null,
  env_value: null,
  problem: null,
  applies: 'new_jobs',
  updated_at: null,
  updated_by_name: null,
}
const POLL: RuntimeSetting = {
  ...BONDING,
  key: 'ste_poll_seconds',
  env: 'STE_POLL_SECONDS',
  label: 'STE 상태를 묻는 간격',
  group: 'ste',
  kind: 'number',
  help: '잡이 끝났나 묻는 간격.',
  choices: [],
  minimum: 1,
  maximum: 600,
  unit: '초',
  default: '15',
  value: '30',
  source: 'server',
  server_value: '30',
  env_value: '20',
  applies: 'next_stage',
  updated_at: '2026-11-25T01:00:00Z',
  updated_by_name: '관리자',
}

async function show(rows: RuntimeSetting[]) {
  get.mockResolvedValue(rows)
  const { RuntimeSettingsCard } = await import('@/modules/server/RuntimeSettingsCard')
  render(<RuntimeSettingsCard />)
}

describe('서버 화면 · 해석 설정', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    summary.mockResolvedValue({ active_system_admins: 1, pending: 0, ste_allowed: 3 })
  })

  it('지금 값 · 출처 · 언제 듣나를 보인다', async () => {
    await show([BONDING, POLL])
    expect(await screen.findByText('본딩 방식')).toBeInTheDocument()
    expect(screen.getByText(/기본값 · 새로 거는 작업부터/)).toBeInTheDocument()
    expect(screen.getByText(/서버 설정 · 다음에 시작하는 단계부터/)).toBeInTheDocument()
    expect(screen.getByText(/지우면 \.env 의 20 초/)).toBeInTheDocument()
  })

  it('고르면 서버 설정으로 저장하고 다시 읽는다', async () => {
    await show([BONDING])
    put.mockResolvedValue({ ...BONDING, value: 'tie', source: 'server' })
    fireEvent.change(await screen.findByLabelText('본딩 방식'), { target: { value: 'tie' } })
    fireEvent.click(screen.getByRole('button', { name: '저장' }))
    await waitFor(() =>
      expect(put).toHaveBeenCalledWith('/server/settings/calculix_bonding', { value: 'tie' }),
    )
    await waitFor(() => expect(get).toHaveBeenCalledTimes(2))
  })

  it('서버 설정을 지우면 .env · 기본값으로 돌아간다', async () => {
    await show([POLL])
    del.mockResolvedValue({ ...POLL, value: '20', source: 'env' })
    fireEvent.click(await screen.findByRole('button', { name: '서버 설정 지우기' }))
    await waitFor(() => expect(del).toHaveBeenCalledWith('/server/settings/ste_poll_seconds'))
  })

  it('STE 묶음 머리에 쓸 수 있는 사람의 수와 정하는 곳을 보인다', async () => {
    // 2026-12-20 사용자 결정 — 누가 쓰나는 시스템 관리자가 관리 › 계정에서 사람마다 정한다.
    await show([POLL])
    expect(await screen.findByTestId('ste-users')).toHaveTextContent(
      'STE 를 쓸 수 있는 사람 3명 — 관리 › 계정에서 정합니다',
    )
  })

  it('계정 요약을 못 읽으면 그 줄을 두지 않는다 — 0명으로 지어내지 않는다', async () => {
    summary.mockRejectedValue(new Error('읽기 실패'))
    await show([POLL])
    await screen.findByText('STE 상태를 묻는 간격')
    await waitFor(() => expect(summary).toHaveBeenCalled())
    expect(screen.queryByTestId('ste-users')).toBeNull()
  })

  it('STE 묶음의 연결 점검은 클릭할 때만 묻고, 닿나 · 창구 · 위임 비밀 · client 를 보인다', async () => {
    await show([POLL])
    await screen.findByText('STE 상태를 묻는 간격')
    expect(get).toHaveBeenCalledTimes(1)
    const found: SteCheck = {
      base_url: 'https://hwax.example/ste',
      client: 'example-client',
      ca_bundle: '',
      reachable: true,
      reach_note: 'STE 에 닿습니다(상태 확인 HTTP 200).',
      secret: 'wrong',
      secret_note: 'STE 가 이 서버의 위임 비밀이 틀렸다고 합니다(401)',
      contract: 'missing',
      contract_note: 'STE 의 API 목록에 잡 취소(DELETE /api/jobs/{id}) 이 없습니다',
      client_note: "STE client 이름 'web' 은 다른 통로(STE 웹 · 게이트웨이 · 포털)의 이름입니다",
    }
    get.mockResolvedValueOnce(found)
    fireEvent.click(screen.getByRole('button', { name: '연결 점검' }))
    await waitFor(() => expect(get).toHaveBeenLastCalledWith('/server/ste-check'))
    expect(await screen.findByText('STE 에 닿습니다(상태 확인 HTTP 200).')).toBeInTheDocument()
    expect(screen.getByText(/틀림 — STE 가 이 서버의 위임 비밀이 틀렸다고 합니다/)).toBeInTheDocument()
    expect(screen.getByText(/빠진 것이 있음 — STE 의 API 목록에 잡 취소\(DELETE/)).toBeInTheDocument()
    expect(screen.getByText(/다른 통로\(STE 웹 · 게이트웨이 · 포털\)의 이름입니다/)).toBeInTheDocument()
  })
})
