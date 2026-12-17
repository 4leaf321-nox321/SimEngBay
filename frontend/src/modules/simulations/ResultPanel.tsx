/**
 * 결과 요약을 받아 그리는 자리 — **못 받으면 왜인지 말한다.**
 *
 * 처음에는 실패를 조용히 삼켰다(「없는 작업도 있으니 카드가 안 뜰 뿐」). 그랬더니 작업 폴더를
 * 못 찾는 설치에서 **글과 표만 나오고 그림이 통째로 사라졌는데 화면은 아무 말도 안 했다** —
 * 실측으로 겪었다(WORK_DIR 이 작업을 만들 때와 달라져 파일이 그 자리에 없었다). 서버는 무엇을
 * 확인해야 하는지까지 메시지에 담아 주는데, 그것을 화면이 버리면 아무 데도 안 남는다.
 */

import { useEffect, useState } from 'react'

import { simulationApi } from '@/modules/simulations/api'
import type {
  Artifact,
  HarmonicResult as HarmonicResultData,
  MultibodyResult as MultibodyResultData,
  RandomResult as RandomResultData,
  SimulationResult,
  StaticResult as StaticResultData,
} from '@/modules/simulations/api'
import { HarmonicResult } from '@/modules/simulations/HarmonicResult'
import { ModalResult } from '@/modules/simulations/ModalResult'
import { MultibodyResult } from '@/modules/simulations/MultibodyResult'
import { RandomResult } from '@/modules/simulations/RandomResult'
import { StaticResult } from '@/modules/simulations/StaticResult'
import { ApiError } from '@/shared/api/client'
import { ErrorNotice } from '@/shared/components/ErrorNotice'

interface Props {
  simulationId: string
  /** 작업 상태. **끝난 작업에만 결과가 있다** — 도는 동안에는 받지 않는다. */
  status: string
  artifacts: Artifact[]
  /**
   * 화면이 이미 받은 결과. 주면 여기서 다시 받지 않는다 — 상세 화면은 한눈에 보기 줄과 결과 탭이
   * 같은 결과를 쓴다(같은 파일을 두 번 읽지 않는다).
   */
  loaded?: LoadedResult
}

export interface LoadedResult {
  result: AnyResult | null
  error: ApiError | Error | null
}

/** 화면이 받을 수 있는 결과 — **레시피마다 모양이 다르다.** */
export type AnyResult =
  | SimulationResult
  | StaticResultData
  | HarmonicResultData
  | RandomResultData
  | MultibodyResultData

/** **레시피로 가른다** — `SimulationResult.recipe` 가 넓은 글자형이라 좁혀 준다. */
export function isStatic(result: AnyResult): result is StaticResultData {
  return result.recipe === 'static'
}

export function isHarmonic(result: AnyResult): result is HarmonicResultData {
  return result.recipe === 'harmonic'
}

export function isRandom(result: AnyResult): result is RandomResultData {
  return result.recipe === 'random'
}

export function isMultibody(result: AnyResult): result is MultibodyResultData {
  return result.recipe === 'multibody'
}

/**
 * 끝난 작업의 결과 요약을 **한 번** 받는다. 폴링에 실으면 같은 파일을 2초마다 읽는다.
 * `enabled` 가 거짓이면 받지 않는다(화면이 이미 받아 넘겨준 경우).
 */
export function useSimulationResult(
  simulationId: string,
  status: string,
  enabled = true,
): LoadedResult {
  const [result, setResult] = useState<AnyResult | null>(null)
  const [error, setError] = useState<ApiError | Error | null>(null)

  useEffect(() => {
    setResult(null)
    setError(null)
  }, [simulationId])

  useEffect(() => {
    if (status !== 'done' || !enabled) return
    let disposed = false
    simulationApi
      .result(simulationId)
      .then((next) => {
        if (!disposed) {
          setResult(next)
          setError(null)
        }
      })
      .catch((caught: unknown) => {
        if (disposed) return
        setResult(null)
        setError(caught instanceof Error ? caught : new Error('결과 요약을 받지 못했습니다.'))
      })
    return () => {
      disposed = true
    }
  }, [simulationId, status, enabled])

  return { result, error }
}

export function ResultPanel({ simulationId, status, artifacts, loaded }: Props) {
  const own = useSimulationResult(simulationId, status, loaded === undefined)
  const { result, error } = loaded ?? own

  if (status !== 'done') return null
  if (result) {
    // **레시피마다 보는 것이 다르다** — 모달은 모드, 정적은 변형 · 응력, 조화는 곡선.
    // **모르는 레시피를 모달로 보내지 않는다** — 모달 화면은 `modes` 를 바로 훑어서, 그 칸이
    // 없는 결과(조화)를 주면 화면이 통째로 깨진다(실측).
    if (isStatic(result)) {
      return <StaticResult simulationId={simulationId} result={result} artifacts={artifacts} />
    }
    if (isHarmonic(result)) {
      return <HarmonicResult result={result} />
    }
    if (isRandom(result)) {
      return <RandomResult simulationId={simulationId} result={result} artifacts={artifacts} />
    }
    if (isMultibody(result)) {
      return <MultibodyResult result={result} />
    }
    return (
      <ModalResult
        simulationId={simulationId}
        result={result as SimulationResult}
        artifacts={artifacts}
      />
    )
  }
  if (error) {
    return (
      <section className="space-y-2">
        <h2 className="text-sm font-medium">결과</h2>
        <ErrorNotice error={error} />
      </section>
    )
  }
  return <p className="text-muted-foreground text-sm">결과를 불러오는 중…</p>
}
