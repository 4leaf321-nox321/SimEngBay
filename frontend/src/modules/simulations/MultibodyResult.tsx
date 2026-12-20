/**
 * 다물체 동역학 결과 — **풀이를 믿어도 되나**(점검 숫자 · 경고)와 **시간 이력 그림**(ADR 0017 M-3).
 *
 * 위 띠는 풀이를 가르는 숫자다 — 자유도 · 중복 구속 · 걸음 · 일률 균형 · 구속 잔차. 그 아래에서 이력을
 * 하나 고르면 시간 축 꺾은선으로 그린다(`shared/charts` 의 `Chart` — 조화 응답 곡선과 같은 부품,
 * 설계 초안 2.5). 값은 `result.json` 그대로 — 점 파일의 내보내기 계 단위(`units`)다.
 *
 * - **조인트 반력** — 조인트가 움직이는 파트(`on`)에 거는 힘 · 모멘트를 기준 파트(`base`)에 붙어 도는
 *   조인트 좌표계(`frame`) 성분으로. 중복 구속으로 하나로 정해지지 않는 성분(`undetermined`)은
 *   **흐리게** 그리고 까닭을 적는다. 구동이 정하는 성분(`driven_by` — 회전 구동의 Z 모멘트 · 미끄럼
 *   구동의 Z 힘, 원통은 둘까지)은 0 이다 — 그 값은 구동 이력에 있다(CompCore ADR 0014 의 12).
 * - **구동 힘·토크** — 구동이 정해진 움직임을 지키려고 낸 토크(회전 구동) · 힘(미끄럼 구동, `quantity`).
 * - **바디 운동** — 점의 변위 · 속도 · 가속도, 파트의 각속도 · 각가속도(전역 성분).
 *
 * 그림 옆의 「크기 최대」 는 스터디 비교의 값과 같은 규칙이다(`multibody.ts` — 서버 `values.py`).
 * **값이 없는 시각(`null`)은 비운다** — Mechanical 대조는 0 s 의 반력 · 가속도를 모른다. 0 으로 메우면
 * 출발 충격이 없는 것처럼 보인다. 3D 움직임은 뒤로 미뤘다(M-6).
 */

import { useMemo, useState } from 'react'

import type {
  BodyMotionHistory,
  DriverEffortHistory,
  JointReactionHistory,
  MultibodyComponents,
  MultibodyHistory,
  MultibodyResult as MultibodyResultData,
  MultibodySeries,
} from '@/modules/simulations/api'
import { shownMass, shownValue } from '@/modules/simulations/format'
import {
  AXES,
  COMPONENT_LABELS,
  determinedEffort,
  drivenOf,
  effortIsForce,
  effortPeak,
  hiddenOf,
  reactionPeak,
  shownUnit,
  targetOf,
  titleOf,
} from '@/modules/simulations/multibody'
import { Chart, colorAt } from '@/shared/charts'
import type { ChartSeries } from '@/shared/charts'
import { Alert, AlertDescription, AlertTitle } from '@/shared/components/ui/alert'
import { Button } from '@/shared/components/ui/button'

type Props = {
  result: MultibodyResultData
}

/** 정해지지 않은 성분의 색 — 흐리게(계열 색이 아니다: 「다른 것」 이 아니라 「믿지 않을 것」). */
const MUTED = '#cbd5e1'

type Part = 'force' | 'moment'
const PARTS = ['force', 'moment'] as const
const PART_LABELS: Record<Part, string> = { force: '힘', moment: '모멘트' }
const PART_SYMBOLS: Record<Part, string> = { force: 'F', moment: 'M' }

type Motion = 'displacement' | 'velocity' | 'acceleration' | 'angular_velocity' | 'angular_acceleration'
const MOTIONS: readonly Motion[] = [
  'displacement',
  'velocity',
  'acceleration',
  'angular_velocity',
  'angular_acceleration',
]
const MOTION_LABELS: Record<Motion, string> = {
  displacement: '변위',
  velocity: '속도',
  acceleration: '가속도',
  angular_velocity: '각속도',
  angular_acceleration: '각가속도',
}
/** 바디 운동의 값마다 단위 칸(`units`). */
const MOTION_UNITS: Record<Motion, keyof MultibodyResultData['units']> = {
  displacement: 'length',
  velocity: 'velocity',
  acceleration: 'acceleration',
  angular_velocity: 'angular_velocity',
  angular_acceleration: 'angular_acceleration',
}

function shownCount(value: number | null | undefined): string {
  return value == null ? '—' : value.toLocaleString()
}

/** 결과의 질량 단위 → kg 곱수. 모르는 단위면 적힌 그대로 보인다. */
const MASS_TO_KG: Record<string, number> = { tonne: 1e3, t: 1e3, kg: 1, g: 1e-3 }

function shownBodyMass(mass: number, unit: string | undefined): string {
  const factor = MASS_TO_KG[unit ?? '']
  return factor ? shownMass(mass * factor) : shownValue(mass, unit)
}

type Columns = Record<string, MultibodySeries | undefined>

/** 시각마다 한 줄 — 값이 없는 시각은 `null`(선이 끊긴다). */
function rowsOf(time: number[], columns: Columns): Record<string, unknown>[] {
  return time.map((t, index) => {
    const row: Record<string, unknown> = { t }
    for (const [key, values] of Object.entries(columns)) {
      const value = values?.[index]
      row[key] = typeof value === 'number' && Number.isFinite(value) ? value : null
    }
    return row
  })
}

function componentsOf(block: MultibodyComponents | undefined): Columns {
  return { x: block?.x, y: block?.y, z: block?.z }
}

function Toggle<T extends string>({
  label,
  options,
  value,
  names,
  onChange,
}: {
  label: string
  options: readonly T[]
  value: T
  names: Record<T, string>
  onChange: (next: T) => void
}) {
  return (
    <div className="flex flex-wrap gap-1" role="group" aria-label={label}>
      {options.map((one) => (
        <Button
          key={one}
          size="sm"
          variant={value === one ? 'secondary' : 'ghost'}
          aria-pressed={value === one}
          onClick={() => onChange(one)}
        >
          {names[one]}
        </Button>
      ))}
    </div>
  )
}

function TimeChart({
  time,
  columns,
  series,
  title,
}: {
  time: number[]
  columns: Columns
  series: ChartSeries[]
  title: string
}) {
  const data = useMemo(() => rowsOf(time, columns), [time, columns])
  return (
    <Chart
      kind="line"
      data={data}
      x="t"
      series={series}
      height={280}
      title={title}
      emptyText="이 이력에 출력 시각이 없습니다. 결과 파일(result.json)을 확인하세요."
    />
  )
}

function ReactionView({
  history,
  result,
  onOpenDriver,
}: {
  history: JointReactionHistory
  result: MultibodyResultData
  onOpenDriver: (driver: string) => void
}) {
  const [part, setPart] = useState<Part>('force')
  const redundant = result.checks.redundant
  const hidden = hiddenOf(history, redundant)
  const unit = shownUnit(part === 'force' ? result.units.force : result.units.moment)
  const undetermined = AXES.filter((axis) => history.undetermined?.includes(`${part}.${axis}`))
  const series: ChartSeries[] = AXES.map((axis, index) => {
    const muted = undetermined.includes(axis)
    return {
      key: axis,
      label: `${PART_SYMBOLS[part]}${axis}${muted ? ' (정해지지 않음)' : ''}`,
      color: muted ? MUTED : colorAt(index),
    }
  })
  const columns = useMemo(() => componentsOf(history[part]), [history, part])
  const peak = reactionPeak(history, redundant, part)
  const frame = history.frame ? ` 「${history.frame}」` : ''
  const base =
    !history.base || history.base === 'ground'
      ? `전역에 선 조인트 좌표계${frame}`
      : `「${history.base}」 에 붙어 함께 도는 조인트 좌표계${frame}`
  const driven = Object.entries(drivenOf(history))
  const shownDriver = (driver: string) =>
    result.histories.some((one) => one.type === 'driver_effort' && one.driver === driver)
  return (
    <div className="space-y-2">
      <p className="text-muted-foreground text-xs">
        조인트 「{history.joint}」 가 {history.on ? `「${history.on}」 에` : '움직이는 파트에'} 거는{' '}
        {PART_LABELS[part]} — {base}의 성분, 단위 {unit || '—'} · 가로축 시간(s).
      </p>
      <div className="flex flex-wrap items-center gap-3">
        <Toggle label="반력으로 볼 값" options={PARTS} value={part} names={PART_LABELS} onChange={setPart} />
        <span className="text-xs">
          크기 최대 <b>{peak === null ? '모름' : `${shownValue(peak)} ${unit}`}</b>
          {undetermined.length > 0 && peak !== null && <span className="text-muted-foreground"> (정해진 성분만)</span>}
        </span>
      </div>
      <TimeChart
        time={result.time}
        columns={columns}
        series={series}
        title={`조인트 ${history.joint} 반력 ${PART_LABELS[part]} 시간 이력`}
      />
      {undetermined.length > 0 && (
        <p className="text-muted-foreground text-xs">
          흐린 성분({undetermined.map((axis) => `${PART_SYMBOLS[part]}${axis}`).join(' · ')})은 <b>정해지지 않음</b>
          입니다 — 중복 구속{redundant ? ` ${redundant}개` : ''}: 다른 조인트가 이미 막은 방향이라 그 힘을 조인트끼리
          어떻게 나눠 받는지 강체 기구로는 하나로 정해지지 않습니다(평면 기구를 3D 조인트로 지으면 생깁니다). 설계
          값으로 쓰지 마십시오.
        </p>
      )}
      {hidden === null && (
        <p className="text-xs text-amber-700 dark:text-amber-400">
          중복 구속{redundant ? ` ${redundant}개` : ''}가 있는데 어느 성분이 정해지지 않는지 가리지 못했습니다. 이
          반력에는 하나로 정해지지 않는 성분이 섞였을 수 있습니다.
        </p>
      )}
      {driven.map(([component, driver]) => (
        <p key={component} className="text-muted-foreground text-xs">
          구동 「{driver}」 가 이 조인트의 {COMPONENT_LABELS[component] ?? component} 성분을 정합니다. 그 성분은 이
          반력에서 0 이고, 값은 그 구동의 {component.startsWith('force') ? '힘' : '토크'} 이력에 있습니다.{' '}
          {shownDriver(driver) ? (
            <Button size="sm" variant="link" className="h-auto p-0 text-xs" onClick={() => onOpenDriver(driver)}>
              「{driver}」 이력 보기
            </Button>
          ) : (
            '그 이력은 남기지 않았습니다 — CAD 의 이력 요청에 더하면 다음 풀이부터 보입니다.'
          )}
        </p>
      ))}
    </div>
  )
}

function EffortView({ history, result }: { history: DriverEffortHistory; result: MultibodyResultData }) {
  const force = effortIsForce(history)
  const unit = shownUnit(history.unit ?? (force ? result.units.force : result.units.moment))
  const determined = determinedEffort(history, result.checks.redundant)
  const peak = effortPeak(history, result.checks.redundant)
  const label = force ? '힘' : '토크'
  const columns = useMemo(() => ({ value: history.value }), [history])
  return (
    <div className="space-y-2">
      <p className="text-muted-foreground text-xs">
        구동 「{history.driver}」 가 조인트 「{history.joint ?? '—'}」 의 Z 축으로 움직이는 파트에 거는 {label} — 단위{' '}
        {unit || '—'} · 가로축 시간(s).
      </p>
      <p className="text-xs">
        {label} 크기 최대 <b>{peak === null ? '모름' : `${shownValue(peak)} ${unit}`}</b>
      </p>
      <TimeChart
        time={result.time}
        columns={columns}
        series={[{ key: 'value', label, color: determined ? colorAt(0) : MUTED }]}
        title={`구동 ${history.driver} ${label} 시간 이력`}
      />
      {!determined && (
        <p className="text-muted-foreground text-xs">
          {history.undetermined === true
            ? `이 구동의 ${label}는 중복 구속으로 하나로 정해지지 않습니다 — 흐리게 그립니다. 설계 값으로 쓰지 마십시오.`
            : `중복 구속이 있는데 이 ${label}가 하나로 정해지는지 가리지 못했습니다.`}
        </p>
      )}
    </div>
  )
}

function MotionView({ history, result }: { history: BodyMotionHistory; result: MultibodyResultData }) {
  const [motion, setMotion] = useState<Motion>('displacement')
  const unit = shownUnit(result.units[MOTION_UNITS[motion]])
  const columns = useMemo(() => componentsOf(history[motion]), [history, motion])
  const angular = motion === 'angular_velocity' || motion === 'angular_acceleration'
  const where = history.at ? `좌표계 「${history.at}」 원점` : '무게중심'
  const start = history.start?.length === 3 ? history.start.map((one) => shownValue(one)).join(', ') : null
  return (
    <div className="space-y-2">
      <p className="text-muted-foreground text-xs">
        {angular
          ? `파트 「${history.body}」 의 ${MOTION_LABELS[motion]}`
          : `파트 「${history.body}」 ${where}의 ${MOTION_LABELS[motion]}`}{' '}
        — 전역 성분, 단위 {unit || '—'} · 가로축 시간(s).
        {motion === 'displacement' && start && ` 처음 자리 (${start}) 에서 잰 변위입니다.`}
      </p>
      <Toggle label="바디 운동으로 볼 값" options={MOTIONS} value={motion} names={MOTION_LABELS} onChange={setMotion} />
      <TimeChart
        time={result.time}
        columns={columns}
        series={AXES.map((axis, index) => ({ key: axis, label: axis.toUpperCase(), color: colorAt(index) }))}
        title={`바디 ${targetOf(history)} ${MOTION_LABELS[motion]} 시간 이력`}
      />
    </div>
  )
}

function HistoryView({
  history,
  result,
  onOpenDriver,
}: {
  history: MultibodyHistory
  result: MultibodyResultData
  onOpenDriver: (driver: string) => void
}) {
  if (history.type === 'joint_reaction') {
    return <ReactionView history={history} result={result} onOpenDriver={onOpenDriver} />
  }
  if (history.type === 'driver_effort') return <EffortView history={history} result={result} />
  if (history.type === 'body_motion') return <MotionView history={history} result={result} />
  return (
    <p className="text-muted-foreground text-sm">
      이 화면이 모르는 이력입니다. 값은 「파일」 탭에서 <span className="font-mono">result.json</span> 을
      다운로드합니다.
    </p>
  )
}

export function MultibodyResult({ result }: Props) {
  const { checks } = result
  const end = result.time.length > 0 ? result.time[result.time.length - 1] : null
  const power = checks.power_balance_pct
  const residual = checks.constraint_residual
  const [picked, setPicked] = useState(0)
  const shown = result.histories[picked] ? picked : 0
  const history = result.histories[shown]
  const length = shownUnit(result.units.length)

  /** 구동의 이력으로 넘어간다(반력 화면의 「그 이력 보기」). */
  function openDriver(driver: string) {
    const index = result.histories.findIndex((one) => one.type === 'driver_effort' && one.driver === driver)
    if (index >= 0) setPicked(index)
  }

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
            {result.solver === 'ansys' ? 'Mechanical' : 'Exudyn'}
            {result.solver_version ? ` ${result.solver_version}` : ''}
          </dd>
        </div>
        {checks.initial_velocity && (
          <div className="col-span-2">
            <dt className="text-muted-foreground text-xs">처음 속도</dt>
            <dd className="font-medium">
              {checks.initial_velocity.changed.length > 0
                ? `조인트에 맞게 덜어 냄 — ${checks.initial_velocity.changed.map((one) => `「${one}」`).join(' · ')}`
                : '준 값 그대로(조인트와 맞음)'}
            </dd>
          </div>
        )}
        {residual?.joint && (
          <div className="col-span-2">
            <dt className="text-muted-foreground text-xs">구속 잔차(가장 큰 조인트)</dt>
            <dd className="font-medium">
              {residual.joint} · {shownValue(residual.position, length)} · {shownValue(residual.angle_rad, 'rad')}
            </dd>
          </div>
        )}
      </dl>
      {result.bodies && result.bodies.length > 0 && (
        <p className="text-muted-foreground text-xs">
          풀이에 쓴 질량 —{' '}
          {result.bodies.map((one) => `${one.name} ${shownBodyMass(one.mass, result.units.mass)}`).join(' · ')}
        </p>
      )}

      <div className="space-y-2">
        <h3 className="text-muted-foreground text-xs font-medium">시간 이력 ({result.histories.length})</h3>
        {history ? (
          <>
            <div className="flex flex-wrap gap-1" role="group" aria-label="볼 이력">
              {result.histories.map((one, index) => (
                <Button
                  key={`${one.type}-${targetOf(one)}-${index}`}
                  size="sm"
                  variant={index === shown ? 'secondary' : 'ghost'}
                  aria-pressed={index === shown}
                  onClick={() => setPicked(index)}
                >
                  {titleOf(one)}
                </Button>
              ))}
            </div>
            <HistoryView key={shown} history={history} result={result} onOpenDriver={openDriver} />
          </>
        ) : (
          <p className="text-muted-foreground text-sm">CAD 가 남길 이력을 정하지 않았습니다.</p>
        )}
        <p className="text-muted-foreground text-xs">
          값은 결과 파일의 단위(점 파일의 단위계) 그대로입니다. 전체 값은 「파일」 탭에서{' '}
          <span className="font-mono">result.json</span> 을 다운로드합니다.
        </p>
      </div>
    </section>
  )
}
