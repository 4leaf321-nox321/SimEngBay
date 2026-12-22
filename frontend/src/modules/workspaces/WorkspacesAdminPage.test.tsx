/**
 * 부서 삭제 확인 창 — 무엇이 이 부서를 가리키나를 보이고, 줄마다 자료 이동이 옮기는가에 따라
 * 안내한다(SP ADR 0123 N10 — SP 5ebbc1e 의 시험을 이 플랫폼의 줄로 옮겼다. 디지털 트윈 · 데이터
 * 규칙은 이 플랫폼에 없다).
 *
 * - **자료 이동으로 비지 않는 줄**(하위 부서 · 관계 · 참조 칸)은 서버가 준 정리하는 길(`how`)을
 *   줄마다 보인다 — 늘 「자료 이동으로 넘기면 이 목록이 빈다」 고 하던 때는 자료 이동을 마쳐도 그
 *   줄이 남아 삭제가 다시 거절됐다.
 * - 길이 없는 막는 줄은 자료 이동으로 넘기면 목록에서 제외된다고 말한다.
 * - 길이 없는 막지 않는 줄(멤버)은 삭제하면 함께 사라진다고 말하고, 남기려면 먼저 자료 이동으로
 *   넘기라고 한다 — 자료 이동은 멤버(대표 소속까지)를 옮긴다. 이 말이 없으면 막지 않는 줄만 남은
 *   부서를 그대로 삭제해 멤버십을 잃고 대표 소속이 빈다.
 */

import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import type { Workspace, WorkspaceReference } from '@/modules/workspaces/api'

const workspaceApi = vi.hoisted(() => ({ list: vi.fn(), references: vi.fn(), remove: vi.fn() }))
vi.mock('@/modules/workspaces/api', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/modules/workspaces/api')>()),
  workspaceApi,
}))
// 상위 부서 피커는 포털 · 검색이 있는 컴포넌트다 — 여기서 보는 것은 삭제 창이라 그리지 않는다.
vi.mock('@/shared/components/SearchablePicker', () => ({ SearchablePicker: () => null }))

function space(slug: string, name: string): Workspace {
  return {
    id: slug,
    slug,
    name,
    description: '',
    parent_slug: null,
    depth: 0,
    path: name,
    sort_order: 0,
    is_active: true,
    created_at: '',
    member_count: 1,
    my_role: 'manager',
  }
}

function ref(
  table: string,
  label: string,
  over: Partial<WorkspaceReference> = {},
): WorkspaceReference {
  return { table, label, count: 1, blocks_delete: true, how: '', ...over }
}

const CHILDREN = ref('workspaces', '하위 부서', {
  count: 2,
  how: '하위 부서를 다른 상위 부서로 옮기거나(끌어 놓기 · 수정) 먼저 삭제합니다.',
})
const LINKS = ref('object_links', '이 부서와 이은 객체(관계)', {
  how: '객체 화면에서 이 부서와의 관계를 해제하거나 다른 부서로 연결합니다.',
})
// 막지 않는 줄 — 삭제하면 함께 사라진다(CASCADE). 자료 이동이 옮기므로 남길 수 있다.
const MEMBERS = ref('workspace_members', '멤버', { count: 4, blocks_delete: false })

const MOVE = /먼저 정리해야 하는 것은/
const CASCADE = /함께 사라집니다/

async function askDelete(references: WorkspaceReference[]) {
  workspaceApi.list.mockResolvedValue([space('lab', '재료시험팀')])
  workspaceApi.references.mockResolvedValue(references)
  const { default: WorkspacesAdminPage } = await import('@/modules/workspaces/WorkspacesAdminPage')
  render(
    <MemoryRouter>
      <WorkspacesAdminPage />
    </MemoryRouter>,
  )
  await userEvent.click(await screen.findByRole('button', { name: '삭제' }))
  const dialog = await screen.findByRole('dialog')
  await within(dialog).findByText('이 부서를 가리키는 것들입니다:')
  return dialog
}

/** 창 안의 문단 가운데 글이 맞는 것 — 안내 문단은 `<strong>` 이 끼어 글이 여러 마디로 나뉜다. */
function notes(dialog: HTMLElement, pattern: RegExp): string[] {
  return Array.from(dialog.querySelectorAll('p'))
    .map((one) => one.textContent ?? '')
    .filter((text) => pattern.test(text))
}

describe('부서 삭제 확인 창', () => {
  beforeEach(() => {
    vi.clearAllMocks()
  })

  it('자료 이동으로 비지 않는 줄은 줄마다 정리하는 길을 보이고, 길이 없는 막는 줄이 없으면 자료 이동으로 제외된다고 하지 않는다', async () => {
    const dialog = await askDelete([CHILDREN, LINKS, MEMBERS])
    expect(within(dialog).getByText(CHILDREN.how)).toBeInTheDocument()
    expect(within(dialog).getByText(LINKS.how)).toBeInTheDocument()
    expect(notes(dialog, MOVE)).toEqual([])
    expect(within(dialog).queryByText(/이 목록이 비고/)).not.toBeInTheDocument()
    // 막지 않는 멤버는 그대로 — 삭제하면 사라지고, 자료 이동으로 넘겨 남길 수 있다.
    expect(notes(dialog, CASCADE)).toEqual([
      '삭제하면 멤버도 함께 사라집니다 — 남기려면 먼저 자료 이동으로 다른 부서에 넘깁니다.',
    ])
  })

  it('길이 없는 막는 줄이 함께 있으면 「그 밖에」 먼저 정리할 것을 자료 이동으로 넘긴다고 말한다', async () => {
    const dialog = await askDelete([ref('objects', '객체', { count: 12 }), CHILDREN, MEMBERS])
    expect(within(dialog).getByText(CHILDREN.how)).toBeInTheDocument()
    expect(notes(dialog, MOVE)).toEqual([
      '그 밖에 먼저 정리해야 하는 것은 자료 이동으로 다른 부서에 넘기면 이 목록에서 제외됩니다 — 먼저 정리할 것이 남지 않으면 삭제할 수 있습니다.',
    ])
    expect(notes(dialog, CASCADE)).toHaveLength(1)
  })

  it('길이 없는 막는 줄만이면(옛 서버 포함) 자료 이동으로 넘긴다고만 말한다', async () => {
    const dialog = await askDelete([ref('simulations', '해석 작업', { count: 12 })])
    expect(notes(dialog, MOVE)).toEqual([
      '먼저 정리해야 하는 것은 자료 이동으로 다른 부서에 넘기면 이 목록에서 제외됩니다 — 먼저 정리할 것이 남지 않으면 삭제할 수 있습니다.',
    ])
    expect(notes(dialog, CASCADE)).toEqual([])
  })

  it('막지 않는 줄만 남은 부서도 삭제하면 함께 사라지는 것을 말하고, 남기려면 자료 이동으로 넘기라고 한다', async () => {
    const dialog = await askDelete([MEMBERS])
    expect(notes(dialog, CASCADE)).toEqual([
      '삭제하면 멤버도 함께 사라집니다 — 남기려면 먼저 자료 이동으로 다른 부서에 넘깁니다.',
    ])
    expect(notes(dialog, MOVE)).toEqual([])
    expect(within(dialog).queryByText(/이 목록이 비고/)).not.toBeInTheDocument()
  })
})
