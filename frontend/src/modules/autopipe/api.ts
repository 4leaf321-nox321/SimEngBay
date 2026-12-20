/**
 * 자동 파이프라인 API(ADR 0018) — 시스템 관리자의 **준비 상태 · profile 관리 · 판 기록 · 자동 실행 목록 ·
 * 「이 과제로 확인」**.
 *
 * 엔진(HWAX 포털)이 부르는 다섯(`catalog` · `check` · `runs` · `status` · `result`)은 화면이 부르지 않는다 —
 * MCP `auto_*` 가 옮긴다. 아래의 `runs` · `check` 는 **관리 창구**(`/autopipe/admin/*`, 시스템 관리자만)다 —
 * 엔진의 제출 · 확인 창구가 아니다. 타입은 서버가 낸 스키마에서 온다 — **손으로 적지 않는다.**
 *
 *     cd backend  ; python scripts/export_openapi.py
 *     cd frontend ; npm run api:types
 */

import { api } from '@/shared/api/client'
import type { Page } from '@/shared/api/paging'
import type { components } from '@/shared/api/schema'

export type AutoSetup = components['schemas']['AutoSetupOut']
export type AutoProfile = components['schemas']['AutoProfileOut']
export type AutoProfileCreate = components['schemas']['AutoProfileIn']
export type AutoProfilePatch = components['schemas']['AutoProfilePatch']
export type Criterion = components['schemas']['Criterion']
export type Objective = components['schemas']['Objective']
export type AutoProfileHistory = components['schemas']['AutoProfileHistoryOut']
export type AutoProfileChange = components['schemas']['AutoProfileChangeOut']
export type AutoRunRow = components['schemas']['AutoRunRowOut']
export type AutoRunState = AutoRunRow['state']
export type AutoAdminCheckIn = components['schemas']['AutoAdminCheckIn']
export type AutoAdminCheck = components['schemas']['AutoAdminCheckOut']

const profilePath = (slug: string) => `/autopipe/profiles/${encodeURIComponent(slug)}`

/** 「자동 실행」 의 거르기와 쪽 — 비운 칸은 보내지 않는다. */
export interface RunQuery {
  state?: AutoRunState
  profile?: string
  project?: string
  limit: number
  offset: number
}

export const autopipeApi = {
  /** 서비스 신원을 받을 수 있나 — 빠진 것(계정 · 부서 · 구성원 · 위임)을 문장으로 준다. */
  setup: () => api.get<AutoSetup>('/autopipe/setup'),
  profiles: () => api.get<AutoProfile[]>('/autopipe/profiles'),
  /** 만들면 **비활성**이다(사용자 결정 D5) — 활성화는 따로. */
  create: (body: AutoProfileCreate) => api.post<AutoProfile>('/autopipe/profiles', body),
  /** **준 칸만 바꾼다** — 해석 스펙 · 판정 기준 · 목표가 바뀌면 서버가 새 판을 세운다. */
  update: (slug: string, body: AutoProfilePatch) => api.patch<AutoProfile>(profilePath(slug), body),
  enable: (slug: string) => api.post<AutoProfile>(`${profilePath(slug)}/enable`),
  disable: (slug: string) => api.post<AutoProfile>(`${profilePath(slug)}/disable`),
  /** 판 기록 — 새 판부터, 판마다 앞 판에서 바뀐 칸(서버가 셈한다). 제목 · 비용은 판을 올리지 않아 없다. */
  versions: (slug: string) => api.get<AutoProfileHistory[]>(`${profilePath(slug)}/versions`),
  /** 「자동 실행」 — 새것부터. 상태는 엔진이 받는 `auto_status` 와 같은 셈이다. 판정은 싣지 않는다. */
  runs: (query: RunQuery) => {
    const params = new URLSearchParams({ limit: String(query.limit), offset: String(query.offset) })
    if (query.state) params.set('state', query.state)
    if (query.profile) params.set('profile', query.profile)
    if (query.project?.trim()) params.set('project', query.project.trim())
    return api.get<Page<AutoRunRow>>(`/autopipe/admin/runs?${params}`)
  },
  /** 「이 과제로 확인」 — 엔진의 `auto_check` 와 같은 판단을 서비스 계정 명의로. **아무것도 쓰지 않는다.** */
  check: (body: AutoAdminCheckIn) => api.post<AutoAdminCheck>('/autopipe/admin/check', body),
}
