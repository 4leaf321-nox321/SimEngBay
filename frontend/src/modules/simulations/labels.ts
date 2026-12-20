/** 해석 작업 화면이 쓰는 이름표 — 코드값을 사람의 말로. 한 곳에 두어 목록과 상세가 같은 말을 한다. */

export const STAGE_LABELS: Record<string, string> = {
  fetching: '형상 준비',
  modeling: 'FE 모델링',
  solving: '솔버',
  extracting: '결과 추출',
}

export const RECIPE_LABELS: Record<string, string> = {
  modal: '모달(고유진동수)',
  static: '정적',
  harmonic: '조화 응답',
  random: '랜덤 진동',
  // Exudyn 으로 푼다(ADR 0017). 점의 케이스가 정하므로 해석 종류 칸에서 고르지 않는다.
  multibody: '다물체 동역학',
}

/**
 * 솔버 이름표. **어느 솔버로 풀었나**가 안 보이면 「왜 어제와 값이 다르냐」 를 아무도 설명할
 * 수 없다 — 두 솔버의 수는 몇 % 갈린다(1차 굽힘 Ansys 1,266.4 · CalculiX 1,263.5 Hz).
 */
export const SOLVER_LABELS: Record<string, string> = {
  ansys: 'Ansys',
  calculix: 'CalculiX (오픈소스)',
  exudyn: 'Exudyn (다물체 · 오픈소스)',
}

/** 솔버 칸이 없는 옛 작업은 Ansys 로 돌았다(서버의 `COALESCE(spec->>'solver','ansys')` 와 같다). */
/** 풀 곳(요청서 E-2) — 스펙의 `solve_on`. 칸이 없으면 이 서버다. */
export type SolveOn = 'local' | 'ste'

export const SOLVE_ON_LABELS: Record<SolveOn, string> = {
  local: '이 서버',
  ste: 'STE 클러스터',
}

export function solveOnOf(spec: Record<string, unknown> | null | undefined): SolveOn {
  return spec?.solve_on === 'ste' ? 'ste' : 'local'
}

/**
 * 「자동」 배지 — 자동 파이프라인(ADR 0018)이 건 작업(`auto_run_id`). 서비스 계정 명의라 게시할 사람이 없어,
 * 그 실행이 끝나면 끝난 작업이 저절로 게시된다(ADR 0008 의 예외 하나). 작업 목록 줄 · 작업 상세 머리 · DOE 의
 * 설계점 표 · DOE 목록 줄(스터디의 점이 한 자동 실행의 것일 때)이 같은 말을 단다(`Publishing.tsx` 의
 * `AutoRunBadge`).
 */
export const AUTO_RUN_LABEL = '자동'
export const AUTO_RUN_HINT = '자동 파이프라인이 실행한 작업 — 실행이 끝나면 자동으로 게시됩니다'

/**
 * 자동 작업의 「다시 실행」 · 「이 서버에서 다시 풀기」 를 막는 까닭 — 서버도 막는다(SIMULATIONS-0049, ADR 0018).
 * 같은 줄을 다시 실행하면 엔진에 끝 상태를 답한 실행의 셈이 바뀌고, 엔진은 그 실행을 다시 묻지 않는다. 서버의
 * 문장과 같은 말이다.
 */
export const AUTO_RETRY_BLOCKED =
  '자동 파이프라인이 실행한 작업은 그 자리에서 다시 실행하지 않습니다 — 엔진에 답한 결과가 바뀝니다. DOE 를 다시 가져오면 실패한 점을 새 작업으로 실행합니다.'

/**
 * STE 가 안 돼 실패한 코드 — 「이 서버에서 다시 풀기」 를 권한다(서버는 몰래 바꾸지 않는다). `ste_not_allowed` 는
 * 건 사람의 STE 사용이 솔브 직전에 허용돼 있지 않았던 것(2026-12-20 사용자 결정 — 관리 › 계정)이다.
 */
export const STE_FAILURES = new Set(['ste_auth', 'ste_unavailable', 'ste_rejected', 'ste_transfer', 'ste_not_allowed'])

export function solverOf(spec: Record<string, unknown> | null | undefined): string {
  const value = spec?.solver
  if (typeof value === 'string' && value) return value
  // 다물체는 솔버 칸이 생긴 뒤에 왔다 — 칸이 없으면 기본(Exudyn)이다(서버 `parse_stored_spec`).
  return spec?.recipe === 'multibody' ? 'exudyn' : 'ansys'
}

export const ARTIFACT_LABELS: Record<string, string> = {
  input_step: '입력 형상',
  input_mid_step: '중간면 형상(쉘)',
  spec: '스펙',
  topology: '영역 지문(CAD)',
  mechdb: 'Mechanical DB',
  dat: '솔버 입력(.dat)',
  solve_out: '솔버 로그',
  rst: '결과(.rst)',
  frd: '결과(.frd)',
  result_json: '결과 요약',
  mechanism: '기구 덱(mechanism.json)',
  histories: '시간 이력(.npz)',
  mode_png: '모드 그림',
  mode_vtp: '모드 메시',
  log: '로그',
}

/** 실패 코드 → 사람이 무엇을 봐야 하는지. 코드만 보여 주면 「license」 를 읽고도 다음 할 일을 모른다. */
export const FAILURE_LABELS: Record<string, string> = {
  geometry_import: '형상을 읽지 못했습니다 — CAD 쪽 파일을 확인합니다',
  region_unresolved: '영역을 형상에서 찾지 못했습니다 — topology 와 형상이 같은 버전인지 확인합니다',
  mesh_failed: '메시 생성에 실패했습니다 — 요소 크기를 키우거나 형상을 확인합니다',
  solver_failed: '솔버가 실패했습니다 — 솔버 로그를 확인합니다',
  license: '라이선스를 받지 못했습니다 — 동시에 도는 작업 수와 라이선스 서버를 확인합니다',
  timeout: '제한 시간을 넘겼습니다',
  out_of_memory:
    '메모리가 모자라 멈췄습니다 — 요소 크기를 키우거나 동시에 도는 해석 수(워커 수)를 줄입니다',
  worker_lost: '워커가 응답하지 않았습니다 — 워커 프로세스를 확인합니다',
  ste_auth: 'STE 에 건 사람 명의로 들어가지 못했습니다 — STE 권한 · 서버의 STE 설정을 보거나 이 서버에서 다시 풉니다',
  ste_unavailable: 'STE 가 응답하지 않았거나 잡의 끝을 적지 못했습니다 — 잠시 뒤 다시 걸거나 이 서버에서 풉니다',
  ste_rejected:
    'STE 가 잡을 받지 않았거나 STE 쪽 실행 환경이 잡을 못 돌렸습니다 — 메시지의 STE 사유를 확인합니다',
  ste_transfer: 'STE 와 덱 · 결과를 주고받다 달라졌습니다 — 다시 실행하거나 이 서버에서 풉니다',
  ste_not_allowed:
    'STE 사용이 허용되지 않아 STE 에 잡을 내지 않았습니다 — 이 서버에서 다시 풀거나 시스템 관리자에게 STE 사용 허용을 청합니다',
  mechanism_invalid: '기구가 맞지 않습니다 — 메시지의 조인트 · 파트를 CompCore 에서 확인하고 다시 내보냅니다',
  internal: '내부 오류입니다 — 서버 로그를 확인합니다',
}

export function shownSize(bytes: number): string {
  if (bytes < 1024) return `${bytes}B`
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(0)}KB`
  return `${(bytes / 1024 / 1024).toFixed(1)}MB`
}

/** 걸린 시간 「1분 12초」. 초 단위까지만 — 해석은 분 · 시간 단위다. */
export function shownDuration(start: string | null | undefined, end: string | null | undefined): string {
  if (!start) return '—'
  const from = new Date(start).getTime()
  const to = end ? new Date(end).getTime() : Date.now()
  const seconds = Math.max(0, Math.round((to - from) / 1000))
  if (seconds < 60) return `${seconds}초`
  const minutes = Math.floor(seconds / 60)
  if (minutes < 60) return `${minutes}분 ${seconds % 60}초`
  return `${Math.floor(minutes / 60)}시간 ${minutes % 60}분`
}
