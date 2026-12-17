/**
 * 다물체 동역학 결과 — **이 판은 풀이를 믿어도 되는지만 보인다**(ADR 0017 M-2).
 *
 * 시간 이력 그림 · 이론값 견주기는 다음 판의 일이다. 그 전까지 결과 탭이 모달 화면으로 떨어지면
 * 화면이 통째로 깨진다(모달 화면은 `modes` 를 바로 훑는다) — 사람은 「풀렸나」 조차 알 수 없다.
 * 그래서 풀이를 가르는 넷(자유도 · 중복 구속 · 걸음 · 일률 균형)과 경고, 남긴 이력의 목록만
 * 보이고, 값은 「파일」 탭의 `result.json` 으로 넘긴다.
 */

import type { MultibodyHistory, MultibodyResult as MultibodyResultData } from '@/modules/simulations/api'
import { Alert, AlertDescription, AlertTitle } from '@/shared/components/ui/alert'

type Props = {
  result: MultibodyResultData
}

const HISTORY_LABELS: Record<string, string> = {
  joint_reaction: '조인트 반력',
  driver_effort: '구동 힘·토크',
  body_motion: '바디 운동',
}

/** 이력의 대상 — 구동이면 구동 이름, 바디 운동이면 파트, 반력이면 조인트. */
function targetOf(one: MultibodyHistory): string {
  return one.driver ?? one.body ?? one.joint ?? '—'
}

function shownCount(value: number | null | undefined): string {
  return value == null ? '—' : value.toLocaleString()
}

export function MultibodyResult({ result }: Props) {
  const { checks } = result
  const end = result.time.length > 0 ? result.time[result.time.length - 1] : null
  const power = checks.power_balance_pct
  return (
    <section className="space-y-3">
      <h2 className="text-sm font-medium">다물체 동역학 결과</h2>

      {result.fake && (
        <Alert>
          <AlertTitle>가짜 실행기</AlertTitle>
          <AlertDescription>
            이 작업은 <span className="font-mono">fake</span> 실행기로 돌았습니다. 이력의 모양은 실제와
            같지만 값은 계산한 것이 아닙니다.
          </AlertDescription>
        </Alert>
      )}
      {result.warnings.length > 0 && (
        <Alert variant="destructive">
          <AlertTitle>확인이 필요합니다</AlertTitle>
          <AlertDescription>
            <ul className="list-disc space-y-1 pl-4">
              {result.warnings.map((one) => (
                <li key={one}>{one}</li>
              ))}
            </ul>
          </AlertDescription>
        </Alert>
      )}

      <dl className="grid grid-cols-2 gap-x-6 gap-y-2 rounded-md border p-4 text-sm sm:grid-cols-4">
        <div>
          <dt className="text-muted-foreground text-xs">자유도</dt>
          <dd className="font-medium">{shownCount(checks.dof)}</dd>
        </div>
        <div>
          <dt className="text-muted-foreground text-xs">중복 구속</dt>
          <dd className="font-medium">{shownCount(checks.redundant)}</dd>
        </div>
        <div>
          <dt className="text-muted-foreground text-xs">걸음 · 시간 간격</dt>
          <dd className="font-medium">
            {shownCount(checks.steps)}
            {checks.step_s != null && ` · ${checks.step_s} s`}
          </dd>
        </div>
        <div>
          <dt className="text-muted-foreground text-xs">일률 균형</dt>
          <dd className="font-medium">{power == null ? '—' : `${power} %`}</dd>
        </div>
        <div>
          <dt className="text-muted-foreground text-xs">해석 시간</dt>
          <dd className="font-medium">{end == null ? '—' : `${end} s`}</dd>
        </div>
        <div>
          <dt className="text-muted-foreground text-xs">솔버</dt>
          <dd className="font-medium">
            Exudyn{result.solver_version ? ` ${result.solver_version}` : ''}
          </dd>
        </div>
      </dl>

      <div className="space-y-1">
        <h3 className="text-muted-foreground text-xs font-medium">시간 이력 ({result.histories.length})</h3>
        {result.histories.length === 0 ? (
          <p className="text-muted-foreground text-sm">CAD 가 남길 이력을 정하지 않았습니다.</p>
        ) : (
          <ul className="text-sm">
            {result.histories.map((one, index) => (
              <li key={`${one.type}-${targetOf(one)}-${index}`}>
                {HISTORY_LABELS[one.type] ?? one.type} · {targetOf(one)}
              </li>
            ))}
          </ul>
        )}
        <p className="text-muted-foreground text-xs">
          이력 그림은 다음 판에서 표시합니다. 값은 「파일」 탭에서 <span className="font-mono">result.json</span> 을
          다운로드합니다.
        </p>
      </div>
    </section>
  )
}
