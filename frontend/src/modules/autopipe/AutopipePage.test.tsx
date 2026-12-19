/**
 * 자동 파이프라인 화면 — **준비 상태는 서버의 문장을 그대로 보이고, 출처 없는 기준은 저장하지 않고, 판이
 * 오를지를 저장하기 전에 말한다.**
 */

import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import type { AutoProfile, AutoSetup } from '@/modules/autopipe/api'
import { ApiError } from '@/shared/api/client'

const autopipeApi = vi.hoisted(() => ({
  setup: vi.fn(),
  profiles: vi.fn(),
  create: vi.fn(),
  update: vi.fn(),
  enable: vi.fn(),
  disable: vi.fn(),
}))
vi.mock('@/modules/autopipe/api', () => ({ autopipeApi }))

import AutopipePage from '@/modules/autopipe/AutopipePage'

const EMAIL = 'gateway@hwax.example'

/** 서버(`autopipe/services.setup`)가 내는 문장 그대로 — 화면은 고쳐 쓰지 않는다. */
const PROBLEMS = [
  `서비스 계정(${EMAIL})이 없습니다 — 운영자가 계정을 만들어 승인해야 합니다.`,
  '전용 부서(autopipe)가 없습니다 — 운영자가 부서를 만들어야 합니다.',
  '게이트웨이 위임이 꺼져 있습니다(HEAX_SSO_SECRET) — 서비스 신원이 닿을 길이 없습니다.',
]

const BLOCKED: AutoSetup = {
  service_email: EMAIL,
  workspace_slug: 'autopipe',
  service_identity: false,
  problems: PROBLEMS,
}
const READY: AutoSetup = { ...BLOCKED, service_identity: true, problems: [] }

const MODAL = {
  recipe: 'modal',
  material: { name: 'SS400', youngs_modulus_gpa: 200, poisson_ratio: 0.3, density_kg_m3: 7850 },
  modes: 5,
  mesh: { element_size_mm: 5 },
}
const SOURCE = '시험 규격 SB-T-01 3.2'
const CRITERION = { column: 'first_elastic_hz', op: '>=', value: 150, unit: 'Hz', source: SOURCE }

const PROFILE: AutoProfile = {
  id: '6f1c0d4e-0000-4000-8000-000000000001',
  slug: 'modal-bracket',
  title: '브래킷 모달',
  enabled: false,
  version: 2,
  cost: null,
  current: {
    version: 2,
    spec: MODAL,
    criteria: [CRITERION],
    objective: { column: 'mass_kg', goal: 'min' },
    content_sha256: 'c0ffee'.padEnd(64, '0'),
    created_at: '2026-12-19T01:00:00Z',
  },
  created_at: '2026-12-18T01:00:00Z',
  updated_at: '2026-12-19T01:00:00Z',
}

function show() {
  return render(
    <MemoryRouter>
      <AutopipePage />
    </MemoryRouter>,
  )
}

beforeEach(() => {
  for (const one of Object.values(autopipeApi)) one.mockReset()
  autopipeApi.setup.mockResolvedValue(READY)
  autopipeApi.profiles.mockResolvedValue([])
})

describe('준비 상태', () => {
  it('거짓이면 빠진 것을 서버의 문장 그대로 줄마다 보이고, 준비 순서를 펼쳐 둔다', async () => {
    autopipeApi.setup.mockResolvedValue(BLOCKED)
    show()
    const heading = await screen.findByRole('heading', { name: /준비 상태/ })
    await waitFor(() => expect(heading).toHaveTextContent('준비 안 됨'))
    expect(screen.getByText('거짓 — 엔진이 이 설치를 부르지 못합니다')).toBeInTheDocument()
    expect(screen.getByText('service_identity: false')).toBeInTheDocument()
    expect(screen.getByText(EMAIL)).toBeInTheDocument()
    expect(screen.getByText('전용 부서(주소 이름)').parentElement).toHaveTextContent('autopipe')

    expect(screen.getByText('빠진 것 3가지')).toBeInTheDocument()
    const lines = within(screen.getByRole('list', { name: '빠진 것' })).getAllByRole('listitem')
    expect(lines.map((one) => one.textContent)).toEqual(PROBLEMS)
    // 무엇을 할지 — 준비되지 않았으면 펼쳐 둔다.
    expect(screen.getByText('준비 순서 · 비활성화').closest('details')).toHaveAttribute('open')
  })

  it('참이면 「준비됨」 — 빠진 것 목록이 없고 준비 순서는 접어 둔다', async () => {
    show()
    const heading = await screen.findByRole('heading', { name: /준비 상태/ })
    await waitFor(() => expect(heading).toHaveTextContent('준비됨'))
    expect(screen.getByText('참 — 엔진이 이 설치를 부를 수 있습니다')).toBeInTheDocument()
    expect(screen.queryByRole('list', { name: '빠진 것' })).toBeNull()
    expect(screen.getByText('준비 순서 · 비활성화').closest('details')).not.toHaveAttribute('open')
  })

  it('이메일을 비운 설치는 「비활성」 — 막힌 것이 아니라 끈 것이다', async () => {
    autopipeApi.setup.mockResolvedValue({
      service_email: '',
      workspace_slug: 'autopipe',
      service_identity: false,
      problems: ['서비스 계정 이메일이 설정되지 않았습니다(AUTOPIPE_SERVICE_EMAIL).'],
    })
    show()
    const heading = await screen.findByRole('heading', { name: /준비 상태/ })
    await waitFor(() => expect(heading).toHaveTextContent('비활성'))
    expect(heading).not.toHaveTextContent('준비 안 됨')
    expect(screen.getByText('— (AUTOPIPE_SERVICE_EMAIL 이 비어 있습니다)')).toBeInTheDocument()
  })
})

describe('profile 목록', () => {
  it('식별자 · 제목 · 상태 · 판 · 기준 수를 보이고, 활성화 · 비활성화를 부른 뒤 목록을 다시 읽는다', async () => {
    const enabled = { ...PROFILE, enabled: true }
    autopipeApi.profiles.mockResolvedValueOnce([PROFILE]).mockResolvedValue([enabled])
    autopipeApi.enable.mockResolvedValue(enabled)
    autopipeApi.disable.mockResolvedValue(PROFILE)
    show()

    const row = (await screen.findByText('modal-bracket')).closest('tr')!
    expect(within(row).getByText('브래킷 모달')).toBeInTheDocument()
    expect(within(row).getByText('비활성')).toBeInTheDocument()
    expect(within(row).getByText('판 2')).toBeInTheDocument()
    expect(row).toHaveTextContent('1개')
    expect(row).toHaveTextContent('목표 mass_kg 최소')

    await userEvent.click(screen.getByRole('button', { name: 'modal-bracket 활성화' }))
    expect(autopipeApi.enable).toHaveBeenCalledWith('modal-bracket')
    expect(autopipeApi.disable).not.toHaveBeenCalled()
    expect(await screen.findByRole('status')).toHaveTextContent('「modal-bracket」 을(를) 활성화했습니다')
    // 서버가 정한 상태를 다시 읽어 그린다.
    const off = await screen.findByRole('button', { name: 'modal-bracket 비활성화' })
    expect(autopipeApi.profiles).toHaveBeenCalledTimes(2)
    expect(within(screen.getByText('modal-bracket').closest('tr')!).getByText('활성')).toBeInTheDocument()

    autopipeApi.profiles.mockResolvedValue([PROFILE])
    await userEvent.click(off)
    expect(autopipeApi.disable).toHaveBeenCalledWith('modal-bracket')
    await waitFor(() =>
      expect(screen.getByRole('status')).toHaveTextContent(
        '「modal-bracket」 을(를) 비활성화했습니다 — 새 제출만 막히고 이미 낸 실행은 끝까지 갑니다.',
      ),
    )
    expect(await screen.findByRole('button', { name: 'modal-bracket 활성화' })).toBeInTheDocument()
  })
})

/** 생성 창을 열어 식별자 · 제목 · 스펙을 채운다. */
async function openCreate() {
  show()
  await screen.findByText('profile 이 없습니다')
  await userEvent.click(screen.getByRole('button', { name: '생성' }))
  const dialog = await screen.findByRole('dialog')
  await userEvent.type(within(dialog).getByLabelText('식별자'), 'modal-bracket')
  await userEvent.type(within(dialog).getByLabelText('제목'), '브래킷 모달')
  fireEvent.change(within(dialog).getByLabelText('해석 스펙(JSON)'), {
    target: { value: JSON.stringify(MODAL, null, 2) },
  })
  return dialog
}

describe('profile 생성', () => {
  it('출처가 빈 기준이 있으면 저장하지 않는다 — 출처를 채우면 그 기준을 실어 보낸다', async () => {
    autopipeApi.create.mockResolvedValue({ ...PROFILE, version: 1, current: { ...PROFILE.current, version: 1 } })
    const dialog = await openCreate()
    const save = within(dialog).getByRole('button', { name: '생성' })
    expect(save).toBeEnabled()
    expect(within(dialog).getByRole('status')).toHaveTextContent('생성하면 판 1 · 비활성으로 시작합니다.')

    await userEvent.click(within(dialog).getByRole('button', { name: '줄 추가' }))
    await userEvent.type(within(dialog).getByLabelText('1번째 기준의 열'), 'first_elastic_hz')
    await userEvent.type(within(dialog).getByLabelText('1번째 기준의 값'), '150')
    await userEvent.type(within(dialog).getByLabelText('1번째 기준의 단위'), 'Hz')
    // 공백만 있는 출처도 빈 것이다.
    await userEvent.type(within(dialog).getByLabelText('1번째 기준의 출처'), '   ')

    expect(save).toBeDisabled()
    expect(
      within(dialog).getByText('출처를 입력해야 저장할 수 있습니다 — 규격 · 사내 기준의 이름과 절을 적습니다.'),
    ).toBeInTheDocument()
    expect(within(dialog).getByText(/^저장할 수 없습니다 — 판정 기준 1번째 줄 — 출처를/)).toBeInTheDocument()
    await userEvent.click(save)
    expect(autopipeApi.create).not.toHaveBeenCalled()

    const source = within(dialog).getByLabelText('1번째 기준의 출처')
    await userEvent.clear(source)
    await userEvent.type(source, SOURCE)
    expect(save).toBeEnabled()
    await userEvent.click(save)

    await waitFor(() =>
      expect(autopipeApi.create).toHaveBeenCalledWith({
        slug: 'modal-bracket',
        title: '브래킷 모달',
        spec: MODAL,
        criteria: [CRITERION],
        objective: null,
        cost: null,
      }),
    )
    // 창이 닫히기 전에는 창의 판 안내도 role="status" 다 — 글자로 찾는다.
    expect(
      await screen.findByText(
        '「modal-bracket」 을(를) 생성했습니다 — 판 1 · 비활성입니다. 활성화해야 엔진이 이 profile 을 봅니다.',
      ),
    ).toBeInTheDocument()
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
  })

  it('스펙의 JSON 문법 오류는 칸 아래에, 서버 검사의 오류는 저장할 때 그대로 보인다', async () => {
    autopipeApi.create.mockRejectedValue(
      new ApiError(400, {
        error: {
          code: 'SEB-SIMULATIONS-0001',
          message: 'modes 는 1 이상이어야 합니다.',
          request_id: 'req-7',
        },
      }),
    )
    const dialog = await openCreate()
    const spec = within(dialog).getByLabelText('해석 스펙(JSON)')
    fireEvent.change(spec, { target: { value: '{"recipe": "modal",' } })
    expect(within(dialog).getByText(/^JSON 문법 오류 — /)).toBeInTheDocument()
    expect(spec).toHaveAttribute('aria-invalid', 'true')
    expect(within(dialog).getByRole('button', { name: '생성' })).toBeDisabled()

    fireEvent.change(spec, { target: { value: JSON.stringify({ ...MODAL, modes: 0 }) } })
    expect(within(dialog).queryByText(/^JSON 문법 오류 — /)).toBeNull()
    await userEvent.click(within(dialog).getByRole('button', { name: '생성' }))
    // 서버의 말과 코드 · 요청 ID 를 그대로 — 창은 닫지 않는다(고쳐서 다시 저장한다).
    expect(await within(dialog).findByText('modes 는 1 이상이어야 합니다.')).toBeInTheDocument()
    expect(within(dialog).getByText('SEB-SIMULATIONS-0001 · req-7')).toBeInTheDocument()
    expect(screen.getByRole('dialog')).toBeInTheDocument()
  })
})

describe('profile 수정 — 판 안내', () => {
  async function openEdit() {
    autopipeApi.profiles.mockResolvedValue([PROFILE])
    show()
    await userEvent.click(await screen.findByRole('button', { name: 'modal-bracket 수정' }))
    const dialog = await screen.findByRole('dialog')
    expect(within(dialog).getByText('profile 수정 — modal-bracket')).toBeInTheDocument()
    // 식별자는 생성할 때만 정한다.
    expect(within(dialog).queryByLabelText('식별자')).toBeNull()
    return dialog
  }

  it('제목만 고치면 판은 그대로라고 말하고, 제목만 보낸다', async () => {
    autopipeApi.update.mockResolvedValue({ ...PROFILE, title: '브래킷 모달 — 2차' })
    const dialog = await openEdit()
    expect(within(dialog).getByRole('status')).toHaveTextContent('바뀐 것이 없습니다.')
    expect(within(dialog).getByRole('button', { name: '저장' })).toBeDisabled()

    const title = within(dialog).getByLabelText('제목')
    await userEvent.clear(title)
    await userEvent.type(title, '브래킷 모달 — 2차')
    expect(within(dialog).getByRole('status')).toHaveTextContent(
      '제목 · 비용만 바뀌었습니다 — 저장해도 판은 2 그대로입니다.',
    )
    await userEvent.click(within(dialog).getByRole('button', { name: '저장' }))
    await waitFor(() =>
      expect(autopipeApi.update).toHaveBeenCalledWith('modal-bracket', { title: '브래킷 모달 — 2차' }),
    )
    expect(
      await screen.findByText('「modal-bracket」 을(를) 저장했습니다 — 판은 2 그대로입니다.'),
    ).toBeInTheDocument()
  })

  it('스펙을 고치면 새 판이 생긴다고 말하고, 저장한 뒤에는 서버가 준 판으로 말한다', async () => {
    const spec = { ...MODAL, modes: 8 }
    autopipeApi.update.mockResolvedValue({
      ...PROFILE,
      version: 3,
      current: { ...PROFILE.current, version: 3, spec },
    })
    const dialog = await openEdit()
    fireEvent.change(within(dialog).getByLabelText('해석 스펙(JSON)'), {
      target: { value: JSON.stringify(spec, null, 2) },
    })
    expect(within(dialog).getByRole('status')).toHaveTextContent(
      '저장하면 새 판(판 3)이 생깁니다 — 해석 스펙 · 판정 기준 · 목표가 바뀌었습니다. 이미 낸 실행은 판 2 그대로입니다.',
    )
    await userEvent.click(within(dialog).getByRole('button', { name: '저장' }))
    // 손대지 않은 기준 · 목표는 보내지 않는다 — 서버의 해시가 숫자 모양만으로 갈리지 않게.
    await waitFor(() => expect(autopipeApi.update).toHaveBeenCalledWith('modal-bracket', { spec }))
    expect(
      await screen.findByText(
        '「modal-bracket」 을(를) 저장했습니다 — 새 판(판 3)이 생겼습니다. 이미 낸 실행은 판 2 그대로입니다.',
      ),
    ).toBeInTheDocument()
  })
})
