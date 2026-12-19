/**
 * 자동 파이프라인 API(ADR 0018) — 시스템 관리자의 **준비 상태 · profile 관리**.
 *
 * 엔진(HWAX 포털)이 부르는 다섯(`catalog` · `check` · `runs` · `status` · `result`)은 화면이 부르지 않는다 —
 * MCP `auto_*` 가 옮긴다. 타입은 서버가 낸 스키마에서 온다 — **손으로 적지 않는다.**
 *
 *     cd backend  ; python scripts/export_openapi.py
 *     cd frontend ; npm run api:types
 */

import { api } from '@/shared/api/client'
import type { components } from '@/shared/api/schema'

export type AutoSetup = components['schemas']['AutoSetupOut']
export type AutoProfile = components['schemas']['AutoProfileOut']
export type AutoProfileCreate = components['schemas']['AutoProfileIn']
export type AutoProfilePatch = components['schemas']['AutoProfilePatch']
export type Criterion = components['schemas']['Criterion']
export type Objective = components['schemas']['Objective']

const profilePath = (slug: string) => `/autopipe/profiles/${encodeURIComponent(slug)}`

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
}
