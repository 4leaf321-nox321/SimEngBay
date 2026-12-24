"""다물체의 나머지 칸(ADR 0017 의 M-4a)을 **Exudyn 으로 풀어 손셈과 견주는 시험**.

픽스처는 CompCore 의 공식 열 「동역학_*」 열 개다(CompCore bbe5ee2 · 25a96b4 · 4b5392a
(push 전) — 고정외팔 · 구면진자 · 원통구동둘 · 회전각진자 · 연직피스톤 · 스프링예하중 ·
부싱 · 바디외력 · 외부토크 · 처음속도진자). 손셈은 `tests/fixtures/doe/README-조건픽스처.md`
의 「나머지 칸 열」 ④ ~ ⑬ 숫자 그대로다(점 파일의 질량 · 관성으로 센 값, 길이 mm · 힘 N ·
모멘트 N·mm). 판정은 **1 %** 다. 구동 표가 꺾이는 곳(0 s 포함) 뒤 0.1 s 와 가속도 ·
각가속도 구동의 처음 60 걸음은 견주지 않는다(충격 · 처음 가속도 — M-4 설계 2.2). 일률 점검
(`checks.power_balance` — 스프링 · 부싱 · 외력 항까지)도 1 % 안이어야 한다.

점 파일 → 읽기 → 덱 → Exudyn → `result.json` 을 이 프로세스에서 밟는다
(`exudyn_adapter.solve` · `extract.build_result` — 네 단계를 자식 프로세스로 밟는 길은
`test_exudyn.py` 가 본다).

**음성 대조** — 고침 하나를 끈 풀이(`exudyn_adapter.UNDO`)나 틀리게 읽은 덱은 판정을
넘어야 한다. 판(1.14.6)을 올려 Exudyn 의 출력 틀 · offset 뜻이 바뀌면 여기가 먼저 깨진다.
CompCore 가 고른 것:

- 원통의 평면 안 모멘트를 Exudyn 값 그대로(base 쪽 점 · 틀 고침 없이, `frames`) 두면
  미끄러진 거리 x 힘만큼 어긋난다(Q1 — action 쪽 점이면 거리와 상관없다).
- 예하중 부호를 뒤집으면(`preload_sign`) 35 mm 로 간다.
- 부싱 감쇠를 Exudyn 내장(A0ᵀ(v1 - v0))으로 두면(`objective_bushing`) 정속에서도 접선
  늘음 ≈ 0.0089 mm 와 구동 토크 m ω² R δ_t ≈ 0.0036 N·mm 가 남는다(처음 README 는
  0.89 N·mm(끌림 x R)였고 2026-12-18 CompCore 4b5392a 에서 고침).
- 외력이 따라 돌면(`fixed_direction`) 180° 를 넘는다.
- 외부 토크의 방향을 좌표계 성분이 아니라 전역으로 읽으면 돌지 않는다(덱을 고쳐 흉내).
- 처음 속도를 투영하지 않으면 반력이 수십 배 튄다(덱의 `initial.project` 를 끔) — 0 s
  줄은 아직 ω = 0 이라 m g 이고, 튐은 0.005 ~ 0.03 s 줄의 F_x(≈ 200 m g)다.
- 구면 조인트를 회전 조인트로 지으면 흔들리지 않는다.

공식 픽스처에 없는 고침 하나(`split_slide` — 미끄럼 구동을 따로 둔 z' 구속)는 도는 base
위 미끄럼 구동 덱(손으로 지은 SI 덱, M-4 설계 1.1)으로 본다 — 팔(1 kg, 0.4 m)이 2 rad/s
로 돌며 슬라이더(0.5 kg)를 반지름 바깥으로 0.1 m/s 로 민다(둘 다 0.2 s 경사). 경사 뒤
r = 0.19 + 0.1 t 에서 미끄럼 구동 힘 = -m r ω², 레일 접선 반력 = 2 m v ω = 0.2 N(코리올리),
팔 토크 = dL/dt = 2 m r v ω. 고침을 끄면 팔 토크가 31 % 어긋난다.
"""

from __future__ import annotations

import json
import math
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
import pytest

pytest.importorskip(
    "exudyn",
    reason="Exudyn 이 없습니다 — pip install -r requirements-multibody.txt(판 1.14.6)",
)

from app.core import cases, units
from app.core.multibody import checks as mechanism_checks
from app.core.multibody import deck as deck_io
from app.core.multibody import extract as mechanism_extract
from app.core.multibody import exudyn_adapter
from app.core.multibody.read import read

pytestmark = pytest.mark.multibody

DOE = Path(__file__).resolve().parents[1] / "fixtures" / "doe"
#: 판정(%) — README 「나머지 칸 열」.
LIMIT = 1.0
#: 꺾인 점 뒤 견주지 않는 시간(s) · 가속도 구동의 처음 걸음(README).
SHOCK_S = 0.1
FIRST_STEPS = 60
#: 표준 중력(mm/s²) — README 의 g.
G = 9806.65


@dataclass
class Run:
    """한 케이스를 푼 것 — 덱 · 이력(SI) · meta · `result.json`(내보내기 단위)."""

    deck: dict[str, Any]
    arrays: dict[str, Any]
    meta: dict[str, Any]
    result: dict[str, Any]

    @property
    def time(self) -> np.ndarray:
        return np.asarray(self.result["time"], dtype=float)

    @property
    def step(self) -> float:
        return float(self.deck["time"]["step"])

    def history(self, kind: str, name: str) -> dict[str, Any]:
        key = {"joint_reaction": "joint", "driver_effort": "driver", "body_motion": "body"}[
            kind
        ]
        found: dict[str, Any] = next(
            one for one in self.result["histories"] if one["type"] == kind and one[key] == name
        )
        return found


def _view(folder: str, case: str | None = None) -> dict[str, Any]:
    """점 파일의 사슬 하나의 보기 — 케이스가 여럿이면 이름으로 고른다."""
    raw = json.loads((DOE / folder / "points" / "p0001.json").read_text("utf-8"))
    found, broken = cases.chains(raw)
    assert not broken
    for chain in found:
        viewed = cases.view(raw, chain)
        assert viewed is not None
        if case is None or viewed["conditions"]["case"]["name"] == case:
            return viewed
    raise AssertionError(f"{folder} 에 케이스 「{case}」 가 없다")


_RUNS: dict[tuple[Any, ...], Run] = {}


def _run(
    folder: str,
    case: str | None = None,
    *,
    undo: frozenset[str] = frozenset(),
    change: Callable[[dict[str, Any]], None] | None = None,
    tag: str = "",
) -> Run:
    """푼다(한 번만) — `undo` · `change` 는 음성 대조(고침을 끈 풀이 · 틀리게 읽은 덱)."""
    key = (folder, case, undo, tag)
    if key not in _RUNS:
        view = _view(folder, case)
        made = read(view)
        assert not made.refused, made.refused
        deck = deck_io.build(made, export_units=units.declared_in(view).key)
        if change is not None:
            change(deck)
        arrays, meta = exudyn_adapter.solve(deck, undo=undo)
        result = mechanism_extract.build_result(deck, arrays, meta)
        _RUNS[key] = Run(deck, arrays, meta, result)
    return _RUNS[key]


def _vector(block: dict[str, list[float]]) -> np.ndarray:
    return np.stack([np.asarray(block[axis], dtype=float) for axis in "xyz"], axis=1)


def _place(motion: dict[str, Any]) -> np.ndarray:
    """바디 운동의 자리 = 처음 자리 + 변위(전역, mm)."""
    place: np.ndarray = np.asarray(motion["start"], dtype=float) + _moved(motion)
    return place


def _moved(motion: dict[str, Any]) -> np.ndarray:
    """바디 운동의 변위(전역, mm) — 처음 자리에서 잰다."""
    return _vector(motion["displacement"])


def _calm(time: np.ndarray, cuts: list[float], width: float = SHOCK_S) -> np.ndarray:
    """꺾인 점마다 그 뒤 `width` 를 뺀 시각."""
    keep = np.ones(time.size, dtype=bool)
    for at in cuts:
        keep &= ~((time >= at - 1e-12) & (time <= at + width + 1e-12))
    return keep


def _error(got: Any, hand: Any, scale: float) -> float:
    """가장 큰 차이 / 잣대(%)."""
    gap = np.abs(np.asarray(got, dtype=float) - np.asarray(hand, dtype=float))
    return float(np.max(gap) / scale * 100.0)


def _crossings(time: np.ndarray, values: np.ndarray) -> list[float]:
    """+ 에서 - 로 0 을 지나는 시각(선형 보간)."""
    return [
        float(
            time[k - 1] + values[k - 1] / (values[k - 1] - values[k]) * (time[k] - time[k - 1])
        )
        for k in range(1, time.size)
        if values[k - 1] > 0 >= values[k]
    ]


def _power(run: Run) -> float:
    found = run.result["checks"]["power_balance_pct"]
    assert found is not None
    return float(found)


# --- ④ 고정 외팔 ---------------------------------------------------------------------------


def measure_fixed(run: Run) -> dict[str, float]:
    reaction = run.history("joint_reaction", "뿌리")
    weight = 3.07929
    return {
        "반력 F": _error(_vector(reaction["force"]), [weight, 0.0, 0.0], weight),
        "반력 M": _error(_vector(reaction["moment"]), [0.0, 307.929, 0.0], 307.929),
    }


def test_고정_외팔의_반력은_처음부터_무게와_그_모멘트다() -> None:
    """④ — 조인트 좌표계 x' = Y · y' = Z · z' = X 성분. 0 s 줄부터 상수다."""
    run = _run("동역학_고정외팔")
    for name, error in measure_fixed(run).items():
        assert error < LIMIT, (name, error)
    reaction = run.history("joint_reaction", "뿌리")
    assert reaction["undetermined"] == [] and "driven_by" not in reaction
    checks = run.result["checks"]
    assert (checks["dof"], checks["redundant"]) == (0, 0)
    assert run.result["warnings"] == []


# --- ⑤ 구면 진자 ---------------------------------------------------------------------------

SPHERICAL_PERIOD = 0.715513


def _swing(run: Run) -> tuple[np.ndarray, np.ndarray]:
    """무게중심의 자리(mm)와 YZ 면의 흔들림 각(연직 -Y 에서, X 둘레)."""
    place = _place(run.history("body_motion", "막대"))
    return place, np.arctan2(place[:, 2], -place[:, 1])


def measure_spherical(run: Run) -> dict[str, float]:
    place, angle = _swing(run)
    t = run.time
    passes = _crossings(t, angle)
    period = float(np.mean(np.diff(passes))) if len(passes) >= 2 else math.inf
    force = _vector(run.history("joint_reaction", "볼")["force"])
    whole = t <= passes[-1] if passes else t >= 0
    start = t >= passes[0] if passes else t >= 0
    span = whole & start
    weight = 3.07929
    return {
        "주기": abs(period / SPHERICAL_PERIOD - 1) * 100,
        "한 주기 평균 F_y": abs(float(force[span, 1].mean()) / weight - 1) * 100,
        "무게중심 X(mm)": float(np.max(np.abs(place[:, 0]))),
    }


def test_구면_진자는_YZ_면에서_손셈_주기로_흔들리고_모멘트가_없다() -> None:
    """⑤ — X 둘레로 3° 돌려 놓은 막대가 YZ 면에서 흔들린다. 구면은 모멘트를 지지 않는다."""
    run = _run("동역학_구면진자")
    found = measure_spherical(run)
    assert found["주기"] < LIMIT, found
    assert found["한 주기 평균 F_y"] < LIMIT, found
    assert found["무게중심 X(mm)"] < 1e-6, found
    moment = _vector(run.history("joint_reaction", "볼")["moment"])
    assert float(np.max(np.abs(moment))) < 1e-9
    assert _power(run) < LIMIT


def test_구면을_회전_조인트로_지으면_흔들리지_않는다() -> None:
    """**음성 대조** — 조인트 종류를 회전(Z)으로 읽으면 X 둘레 흔들림이 막힌다."""

    def revolute(deck: dict[str, Any]) -> None:
        deck["joints"][0]["kind"] = "revolute"

    run = _run("동역학_구면진자", change=revolute, tag="-revolute")
    place, angle = _swing(run)
    assert _crossings(run.time, angle) == []
    assert float(np.max(np.abs(place - place[0]))) < 1e-6


# --- ⑥ 원통 -------------------------------------------------------------------------------

#: 원통구동둘 — 몸통 질량(t) · 편심(mm) · 축 둘레 관성(t·mm²).
CYLINDER_MASS = 2.826e-4
ECCENTRICITY = 20.0
CYLINDER_INERTIA = 0.219015


def _in_plane(theta: np.ndarray, omega: np.ndarray, alpha: np.ndarray) -> np.ndarray:
    """평면 안 반력 m e (α e_θ - ω² e_r), e_r = (cos θ, sin θ) — 조인트 좌표계(바닥) 성분."""
    radial = np.stack([np.cos(theta), np.sin(theta)], axis=1)
    tangent = np.stack([-np.sin(theta), np.cos(theta)], axis=1)
    found: np.ndarray = (
        CYLINDER_MASS
        * ECCENTRICITY
        * (alpha[:, None] * tangent - (omega * omega)[:, None] * radial)
    )
    return found


def measure_two_drivers(run: Run) -> dict[str, float]:
    t = run.time
    keep = _calm(t, [0.0, 0.4])
    ramp = t < 0.4
    theta = np.where(t <= 0.4, 7.5 * t * t, 1.2 + 6.0 * (t - 0.4))
    omega = np.where(t <= 0.4, 15.0 * t, 6.0)
    alpha = np.where(ramp, 15.0, 0.0)
    lift = np.where(ramp, 500.0, 0.0)
    torque = np.asarray(run.history("driver_effort", "돌림")["value"], dtype=float)
    push = np.asarray(run.history("driver_effort", "올림")["value"], dtype=float)
    reaction = run.history("joint_reaction", "원통")
    force, moment = _vector(reaction["force"]), _vector(reaction["moment"])
    turning = CYLINDER_MASS * ECCENTRICITY * (G + lift)
    hand_moment = np.stack([turning * np.sin(theta), -turning * np.cos(theta)], axis=1)
    height = _moved(run.history("body_motion", "몸통"))[:, 1]
    hand_height = np.where(t <= 0.4, 250.0 * t * t, 40.0 + 200.0 * (t - 0.4))
    return {
        "돌림 토크": _error(torque[keep], np.where(ramp, 3.28523, 0.0)[keep], 3.28523),
        "올림 힘": _error(push[keep], np.where(ramp, 2.91266, 2.77136)[keep], 2.77136),
        "평면 안 힘": _error(force[keep, :2], _in_plane(theta, omega, alpha)[keep], 0.203472),
        "평면 안 모멘트": _error(moment[keep, :2], hand_moment[keep], 55.4272),
        "올라간 자리": _error(height, hand_height, float(hand_height[-1])),
    }


def test_원통에_구동_둘을_걸면_토크_힘_반력이_손셈과_1퍼센트_안이다() -> None:
    """⑥ 「구동 둘」 — 축(전역 Y)을 돌리며 올린다. 반력의 z' 힘 · z' 모멘트는 구동 축이라
    0 이고 그 값은 구동 이력에만 있다. 평면 안 모멘트는 action 쪽 조인트 점 둘레라 올라간
    거리와 상관없다(Q1)."""
    run = _run("동역학_원통구동둘", "구동 둘")
    for name, error in measure_two_drivers(run).items():
        assert error < LIMIT, (name, error)
    reaction = run.history("joint_reaction", "원통")
    assert reaction["driven_by"] == {"moment.z": "돌림", "force.z": "올림"}
    assert not any(reaction["force"]["z"]) and not any(reaction["moment"]["z"])
    push = run.history("driver_effort", "올림")
    assert (push["quantity"], push["unit"]) == ("force", "N")
    assert run.history("driver_effort", "돌림")["quantity"] == "torque"
    checks = run.result["checks"]
    assert (checks["dof"], checks["redundant"]) == (0, 0)
    assert _power(run) < LIMIT


def test_원통의_반력을_Exudyn_값_그대로_두면_모멘트가_미끄러진_거리만큼_어긋난다() -> None:
    """**음성 대조(Q1)** — 틀 · 점 고침(`_to_contract`)을 끄면 평면 안 힘은 몸통에 붙은 틀
    성분이고 모멘트는 base 쪽 점 둘레라 y x F 가 붙는다."""
    run = _run("동역학_원통구동둘", "구동 둘", undo=frozenset({"frames"}))
    found = measure_two_drivers(run)
    assert found["평면 안 모멘트"] > LIMIT, found
    assert found["평면 안 힘"] > LIMIT, found


def measure_drop(run: Run) -> dict[str, float]:
    t = run.time
    keep = t > FIRST_STEPS * run.step
    torque = np.asarray(run.history("driver_effort", "돌림")["value"], dtype=float)
    reaction = run.history("joint_reaction", "원통")
    force, moment = _vector(reaction["force"]), _vector(reaction["moment"])
    hand_force = _in_plane(2.0 * t * t, 4.0 * t, np.full(t.size, 4.0))
    drop = _moved(run.history("body_motion", "몸통"))[:, 1]
    held = CYLINDER_MASS * ECCENTRICITY * G
    return {
        "돌림 토크": _error(torque[keep], 0.87606, 0.87606),
        "평면 안 힘": _error(
            force[keep, :2], hand_force[keep], float(np.max(np.abs(hand_force[keep])))
        ),
        "평면 안 모멘트(m e g 에 견줌)": _error(moment[keep, :2], 0.0, held),
        "떨어진 자리": _error(drop, -G * t * t / 2, 1225.83),
        "z' 힘(N)": float(np.max(np.abs(force[:, 2]))),
    }


def test_원통을_각가속도로_돌리며_떨어뜨리면_손셈과_1퍼센트_안이다() -> None:
    """⑥ 「돌리며 떨어뜨리기」 — 각가속도 4 rad/s² 만, 미끄럼은 자유낙하. 평면 안 모멘트는
    g + a = 0 이라 0 이다(base 쪽 점이면 y x F 가 붙는다)."""
    run = _run("동역학_원통구동둘", "돌리며 떨어뜨리기")
    found = measure_drop(run)
    for name in ("돌림 토크", "평면 안 힘", "평면 안 모멘트(m e g 에 견줌)", "떨어진 자리"):
        assert found[name] < LIMIT, (name, found)
    assert found["z' 힘(N)"] < 1e-9, found
    reaction = run.history("joint_reaction", "원통")
    assert reaction["driven_by"] == {"moment.z": "돌림"}
    assert _power(run) < LIMIT
    negative = measure_drop(
        _run("동역학_원통구동둘", "돌리며 떨어뜨리기", undo=frozenset({"frames"}))
    )
    assert negative["평면 안 모멘트(m e g 에 견줌)"] > LIMIT, negative


# --- ⑦ 회전각 진자 -------------------------------------------------------------------------


def measure_angle(run: Run) -> dict[str, float]:
    t = run.time
    keep = _calm(t, [0.0, 1.0])
    theta = np.where(t <= 1.0, math.pi / 2 * t, math.pi / 2)
    torque = np.asarray(run.history("driver_effort", "올림각")["value"], dtype=float)
    lever = 277.136  # m g d(N·mm)
    middle = int(np.argmin(np.abs(t - 0.5)))
    return {
        "구동 토크 m g d sin θ": _error(torque[keep], lever * np.sin(theta[keep]), lever),
        "0.5 s 토크": abs(torque[middle] / 195.965 - 1) * 100,
    }


def test_회전각_구동은_처음_자세에서_잰_각을_따르고_토크가_손셈이다() -> None:
    """⑦ — θ = 90° x [[0, 0], [1, 1]]. 사이는 각가속도 0 이라 τ = m g d sin θ. 0 s · 1 s 의
    꺾임 뒤 0.1 s 는 충격이라 견주지 않고, 그 알림이 결과에 있다."""
    run = _run("동역학_회전각진자")
    for name, error in measure_angle(run).items():
        assert error < LIMIT, (name, error)
    reaction = run.history("joint_reaction", "피벗")
    assert reaction["driven_by"] == {"moment.z": "올림각"}
    assert not any(reaction["moment"]["z"])
    assert any(
        "자리 구동의 시간 배율이 꺾이는 곳마다" in one for one in run.result["warnings"]
    )
    # 일률 점검은 자리 구동의 꺾인 점 뒤 100 걸음을 뺀다(`checks.POSITION_SETTLE_STEPS`).
    assert _power(run) < LIMIT


# --- ⑧ 연직 피스톤 -------------------------------------------------------------------------

PISTON_WEIGHT = 2.77136


def measure_piston(run: Run, case: str) -> dict[str, float]:
    t = run.time
    push = np.asarray(run.history("driver_effort", "구동")["value"], dtype=float)
    height = _moved(run.history("body_motion", "피스톤"))[:, 1]
    if case == "가속도":
        keep = t > FIRST_STEPS * run.step
        hand_push = np.full(t.size, 3.33656)
        hand_height = 1000.0 * t * t
    elif case == "속도":
        keep = _calm(t, [0.0, 0.5])
        hand_push = np.where(t < 0.5, 3.05396, PISTON_WEIGHT)
        hand_height = np.where(t <= 0.5, 500.0 * t * t, 125.0 + 500.0 * (t - 0.5))
    else:
        keep = _calm(t, [0.0, 1.0])
        hand_push = np.full(t.size, PISTON_WEIGHT)
        hand_height = np.where(t <= 1.0, 100.0 * t, 100.0)
    reaction = run.history("joint_reaction", "미끄럼")
    rest = np.concatenate([_vector(reaction["force"]), _vector(reaction["moment"])], axis=1)
    return {
        "구동 힘": _error(push[keep], hand_push[keep], PISTON_WEIGHT),
        "자리": _error(height, hand_height, float(np.max(np.abs(hand_height)))),
        "반력(무게에 견줌)": _error(rest[keep], 0.0, PISTON_WEIGHT),
    }


@pytest.mark.parametrize("case", ["가속도", "속도", "변위"])
def test_미끄럼_구동_셋은_힘이_m_a_더하기_g_다(case: str) -> None:
    """⑧ — 연직 미끄럼(z' = Y)을 가속도 · 속도 · 변위로 민다. 구동 힘은 N(`quantity: force`),
    반력의 z' 힘은 구동 축이라 0, 나머지도 0(무게중심이 축 위)."""
    run = _run("동역학_연직피스톤", case)
    for name, error in measure_piston(run, case).items():
        assert error < LIMIT, (name, error)
    reaction = run.history("joint_reaction", "미끄럼")
    assert reaction["driven_by"] == {"force.z": "구동"}
    push = run.history("driver_effort", "구동")
    assert (push["quantity"], push["unit"], push["undetermined"]) == ("force", "N", False)
    assert _power(run) < LIMIT


# --- ⑨ 스프링 예하중 -----------------------------------------------------------------------


def _spring_hand(t: np.ndarray) -> np.ndarray:
    """x(t) = (P/k)[1 - e^(-ζ ω_n t)(cos ω_d t + ζ/√(1 - ζ²) sin ω_d t)](mm)."""
    natural, ratio, damped = 79.8087, 0.498804, 69.1714
    shape = np.cos(damped * t) + ratio / math.sqrt(1 - ratio * ratio) * np.sin(damped * t)
    found: np.ndarray = 5.0 * (1 - np.exp(-ratio * natural * t) * shape)
    return found


def measure_spring(run: Run) -> dict[str, float]:
    t = run.time
    moved = _moved(run.history("body_motion", "블록"))[:, 0]
    first = (t > 0.02) & (t < 0.08)
    return {
        "x(t)": _error(moved, _spring_hand(t), 5.0),
        "첫 꼭대기": abs(float(np.max(moved[first])) / 5.81989 - 1) * 100,
        "정적 길이 45 mm": abs((40.0 + float(moved[-1])) / 45.0 - 1) * 100,
    }


def test_스프링_예하중은_처음부터_밀고_정적_길이가_자유_길이_더하기_P_나누기_k_다() -> None:
    """⑨ — 자유 길이를 비워 L0 = 처음 거리 40 mm, 예하중 2 N 이 처음부터 민다."""
    run = _run("동역학_스프링예하중")
    for name, error in measure_spring(run).items():
        assert error < LIMIT, (name, error)
    assert run.deck["force_elements"][0]["free_length"] == pytest.approx(0.04)
    assert _power(run) < LIMIT
    assert run.result["warnings"] == []


def test_예하중_부호를_뒤집으면_35_mm_로_간다() -> None:
    """**음성 대조** — Exudyn 의 force 는 당김이 + 다. 계약의 예하중(밀어냄 +)을 그대로 주면
    두 끝을 당겨 L0 - P/k 로 간다."""
    run = _run("동역학_스프링예하중", undo=frozenset({"preload_sign"}))
    moved = _moved(run.history("body_motion", "블록"))[:, 0]
    assert 40.0 + float(moved[-1]) == pytest.approx(35.0, abs=0.05)
    assert measure_spring(run)["정적 길이 45 mm"] > LIMIT


# --- ⑩ 부싱 -------------------------------------------------------------------------------

BUSHING_STRETCH = 0.100581
#: 내장 감쇠의 정속 접선 늘음(mm) · 구동 토크(N·mm) — README 의 두 자리 값.
BUILTIN_LAG = 0.0089
BUILTIN_TORQUE = 0.0036
#: 두 자리 값과 견주는 폭 — 끝자리의 반.
TWO_DIGITS = 0.00005


def measure_bushing(run: Run) -> dict[str, float]:
    """1 s 뒤(정속): 반지름 방향 늘음 · 접선 늘음(mm) · 구동 토크(N·mm).

    늘음은 0.1 mm 인데 추의 자리는 100 mm 라, `result.json` 의 유효숫자 여섯 자리(0.0001 mm)로
    재면 그것만으로 0.1 % 가 흔들린다 — 풀이의 이력(SI, 자르지 않은 값)으로 잰다."""
    t = np.asarray(run.arrays["time"], dtype=float)
    steady = t >= 1.0
    place = np.asarray(run.arrays["body.1.position"], dtype=float) * 1000.0
    driver = run.deck["drivers"][0]
    arm = math.radians(30.0) + np.array([deck_io.drive(driver, float(one))[0] for one in t])
    radial = np.stack([np.cos(arm), np.sin(arm)], axis=1)
    tangent = np.stack([-np.sin(arm), np.cos(arm)], axis=1)
    out = np.einsum("ij,ij->i", place[:, :2], radial) - 100.0
    side = np.einsum("ij,ij->i", place[:, :2], tangent)
    torque = np.asarray(run.arrays["driver.0.effort"], dtype=float) * 1000.0
    return {
        "반지름 늘음": _error(out[steady], BUSHING_STRETCH, BUSHING_STRETCH),
        "접선 늘음(mm)": float(np.max(np.abs(side[steady]))),
        "구동 토크(N·mm)": float(np.max(np.abs(torque[steady]))),
    }


def test_도는_팔_위의_부싱은_원심력만큼_늘고_접선으로_끌리지_않는다() -> None:
    """⑩ — 팔(base)이 8 rad/s 로 돈다. 감쇠는 base 틀의 변형 빠르기에 건다(사용자 결정 U1) —
    굳은 채 같이 돌면 접선 늘음 · 구동 토크가 0 이다. 내장 감쇠면 남는 값(아래 음성 대조)의
    1/100 을 문턱으로 둔다."""
    run = _run("동역학_부싱")
    found = measure_bushing(run)
    assert found["반지름 늘음"] < LIMIT, found
    assert found["접선 늘음(mm)"] < BUILTIN_LAG / 100, found
    assert found["구동 토크(N·mm)"] < BUILTIN_TORQUE / 100, found
    assert _power(run) < LIMIT
    # 상대 회전은 0.1 rad 보다 훨씬 작다 — 알림이 없다.
    assert run.result["warnings"] == []


def test_부싱을_Exudyn_내장_감쇠로_두면_정속에서도_끌린다() -> None:
    """**음성 대조(U1)** — A0ᵀ(v1 - v0) 는 같이 도는 강체 운동에도 감쇠를 건다: 접선 늘음
    δ_t = c_t ω δ_r / (k_t - m ω²) ≈ 0.0089 mm. 그 끌림은 접선 스프링이 받고, 팔에 남는 구동
    토크는 뒤처진 추의 구심력이 피벗을 비껴가는 모멘트 m ω² R δ_t ≈ 0.0036 N·mm 다."""
    found = measure_bushing(_run("동역학_부싱", undo=frozenset({"objective_bushing"})))
    assert found["접선 늘음(mm)"] == pytest.approx(BUILTIN_LAG, abs=TWO_DIGITS), found
    assert found["구동 토크(N·mm)"] == pytest.approx(BUILTIN_TORQUE, abs=TWO_DIGITS), found


# --- ⑪ 바디 외력 ---------------------------------------------------------------------------


def _turned(run: Run) -> tuple[np.ndarray, np.ndarray]:
    """막대의 각(rad, 펼침 — Z 둘레)과 각속도(rad/s)."""
    turn = run.arrays["body.0.rotation"].reshape(-1, 3, 3)
    angle = np.unwrap(np.arctan2(turn[:, 1, 0], turn[:, 0, 0]))
    spin = _vector(run.history("body_motion", "막대")["angular_velocity"])[:, 2]
    return angle, spin


def measure_body_force(run: Run) -> dict[str, float]:
    t = run.time
    angle, spin = _turned(run)
    back = [one for one in _crossings(t, -spin) if one > 0.05]
    period = back[0] if back else math.inf
    return {
        "ω_max": abs(float(np.max(spin)) / 14.1412 - 1) * 100,
        "주기": abs(period / 0.741682 - 1) * 100,
        "가장 큰 각 180°": abs(float(np.max(angle)) / math.pi - 1) * 100,
    }


def test_바디_외력은_공간에_고정된_방향으로_막대를_0_에서_180도_사이로_흔든다() -> None:
    """⑪ — 끝(180 mm)에 +Y 2 N, 따라 돌지 않는다. ½ I_O ω² = F R sin θ."""
    run = _run("동역학_바디외력")
    for name, error in measure_body_force(run).items():
        assert error < LIMIT, (name, error)
    assert _power(run) < LIMIT


def test_외력이_따라_돌면_180도를_넘어_계속_빨라진다() -> None:
    """**음성 대조** — `bodyFixed=True`(파트에 붙은 방향)면 막대를 늘 밀어 돌린다."""
    run = _run("동역학_바디외력", undo=frozenset({"fixed_direction"}))
    angle, _ = _turned(run)
    assert float(np.max(angle)) > 2 * math.pi
    assert measure_body_force(run)["가장 큰 각 180°"] > LIMIT


# --- ⑫ 외부 토크 ---------------------------------------------------------------------------


def measure_torque(run: Run) -> dict[str, float]:
    t = run.time
    angle, spin = _turned(run)
    reaction = run.history("joint_reaction", "피벗")
    return {
        "ω = α t": _error(spin, 14.7021 * t, 14.7021),
        "θ(1)": abs(float(angle[-1]) / 7.35104 - 1) * 100,
        "반력 F(N)": float(np.max(np.abs(_vector(reaction["force"])))),
        "반력 M(N·mm)": float(np.max(np.abs(_vector(reaction["moment"])))),
    }


def test_외부_토크는_좌표계_성분의_방향으로_막대를_돌린다() -> None:
    """⑫ — 토크 좌표계 x' = Z 로 돌리고 방향 (1, 0, 0) = 전역 Z 둘레 2 N·mm. 무게중심이 축
    위라 반력은 0 이다."""
    run = _run("동역학_외부토크")
    found = measure_torque(run)
    assert found["ω = α t"] < LIMIT and found["θ(1)"] < LIMIT, found
    assert found["반력 F(N)"] < 1e-6 and found["반력 M(N·mm)"] < 1e-6, found
    assert _power(run) < LIMIT


def test_외부_토크의_방향을_전역으로_읽으면_돌지_않는다() -> None:
    """**음성 대조** — (1, 0, 0) 을 전역 X 로 읽으면 회전 조인트가 그 토크를 받아 낸다."""

    def global_axis(deck: dict[str, Any]) -> None:
        size = math.hypot(*deck["body_loads"][0]["vector"])
        deck["body_loads"][0]["vector"] = [size, 0.0, 0.0]

    found = measure_torque(_run("동역학_외부토크", change=global_axis, tag="-global"))
    assert found["θ(1)"] > LIMIT, found


# --- ⑬ 처음 속도 ---------------------------------------------------------------------------


def measure_initial(run: Run) -> dict[str, float]:
    t = run.time
    motion = run.history("body_motion", "막대")
    spin = _vector(motion["angular_velocity"])[:, 2]
    speed = _vector(motion["velocity"])
    place = _place(motion)
    # 피벗은 (0, 0, 5) — XY 에서 원점이다.
    angle = np.arctan2(place[:, 0], -place[:, 1])
    swings = _crossings(t, -spin)
    period = float(np.mean(np.diff(swings))) if len(swings) >= 2 else math.inf
    force = _vector(run.history("joint_reaction", "피벗")["force"])
    return {
        "0 s ω*": abs(spin[0] / 3.92445 - 1) * 100,
        "0 s 무게중심 빠르기": abs(speed[0, 0] / 357.696 - 1) * 100,
        "θ_max": abs(math.degrees(float(np.max(angle))) / 25.8479 - 1) * 100,
        "주기": abs(period / 0.725385 - 1) * 100,
        "0 s 반력 F_y": abs(force[0, 1] / 3.47583 - 1) * 100,
    }


def test_처음_속도는_조인트에_맞게_투영하고_알린다() -> None:
    """⑬ — 「전체」 +X 500 mm/s. 피벗 둘레 각운동량을 지키는 쪽(운동 에너지가 가장 작은
    쪽)으로 투영한다: ω* = 3.92445 rad/s, 0 s 반력 1.143 m g."""
    run = _run("동역학_처음속도진자")
    for name, error in measure_initial(run).items():
        assert error < LIMIT, (name, error)
    assert run.deck["initial"] == {"project": True}
    assert run.meta["initial_velocities_projected"] is True
    assert run.result["checks"]["initial_velocity"] == {"projected": True, "changed": ["막대"]}
    assert any(
        one.startswith("처음 속도가 조인트와 맞지 않아") for one in run.result["warnings"]
    )
    assert _power(run) < LIMIT


def test_처음_속도를_투영하지_않으면_첫_걸음들의_반력이_튄다() -> None:
    """**음성 대조** — 조인트와 맞지 않는 속도로 출발하면 첫 걸음들이 그것을 충격으로 없앤다.
    0 s 줄은 아직 ω = 0 이라 m g 이고, 튐은 그 뒤 줄들의 F_x(±600 N 안팎, 0.005 ~ 0.03 s)다."""

    def unprojected(deck: dict[str, Any]) -> None:
        deck["initial"]["project"] = False

    run = _run("동역학_처음속도진자", change=unprojected, tag="-raw")
    force = _vector(run.history("joint_reaction", "피벗")["force"])
    found = measure_initial(run)
    assert found["0 s ω*"] > LIMIT and found["0 s 반력 F_y"] > LIMIT, found
    first = run.time <= 0.05
    assert float(np.max(np.linalg.norm(force[first], axis=1))) > 10 * 3.47583


# --- 도는 base 위 미끄럼 구동(손으로 지은 덱, M-4 설계 1.1) ----------------------------------

I3 = [[1.0, 0.0, 0.0], [0.0, 1.0, 0.0], [0.0, 0.0, 1.0]]


def _box(
    name: str, mass: float, size: tuple[float, float, float], center: list[float]
) -> dict[str, Any]:
    a, b, c = size
    return {
        "name": name,
        "mass": mass,
        "center": center,
        "inertia": [
            mass * (b * b + c * c) / 12,
            mass * (a * a + c * c) / 12,
            mass * (a * a + b * b) / 12,
            0.0,
            0.0,
            0.0,
        ],
        "velocity": [0.0, 0.0, 0.0],
    }


def _rotating_rail() -> dict[str, Any]:
    """팔(1 kg, 0.4 m)이 2 rad/s 로 돌고(0.2 s 경사) 그 위 슬라이더(0.5 kg)를 반지름 바깥으로
    0.1 m/s 로 민다(0.2 s 경사). 무중력, SI 덱(판 2)."""
    rail = [[0.0, 0.0, -1.0], [0.0, 1.0, 0.0], [1.0, 0.0, 0.0]]  # z' = 팔의 x(바깥)
    ramp = [[0.0, 0.0], [0.2, 1.0]]
    return {
        "format": deck_io.FORMAT,
        "case": "도는 레일",
        "units": {"length": "m", "mass": "kg", "time": "s", "angle": "rad", "force": "N"},
        "export_units": "si",
        "time": deck_io.time_plan(1.0, 1000, None),
        "gravity": None,
        "bodies": [
            _box("팔", 1.0, (0.4, 0.04, 0.04), [0.0, 0.0, 0.0]),
            _box("슬라이더", 0.5, (0.04, 0.04, 0.04), [0.2, 0.0, 0.0]),
        ],
        "joints": [
            {
                "name": "축",
                "kind": "revolute",
                "base": "ground",
                "action": "팔",
                "frame": "축",
                "origin": [0.0, 0.0, 0.0],
                "axes": I3,
                "drivers": ["돌림"],
            },
            {
                "name": "레일",
                "kind": "translational",
                "base": "팔",
                "action": "슬라이더",
                "frame": "레일",
                "origin": [0.2, 0.0, 0.0],
                "axes": rail,
                "drivers": ["밀기"],
            },
        ],
        "drivers": [
            {
                "name": "돌림",
                "joint": "축",
                "kind": "angular_velocity",
                "value": 2.0,
                "unit": "rad/s",
                "written": 2.0,
                "table": ramp,
            },
            {
                "name": "밀기",
                "joint": "레일",
                "kind": "velocity",
                "value": 0.1,
                "unit": "m/s",
                "written": 0.1,
                "table": ramp,
            },
        ],
        "force_elements": [],
        "body_loads": [],
        "initial": {"project": False},
        "histories": [],
        "warnings": [],
    }


def _arm_torque_error(arrays: dict[str, Any]) -> float:
    """팔 토크 = dL/dt = 2 m r v ω(경사 · 60 걸음 뒤), r = 0.19 + 0.1 t."""
    t = np.asarray(arrays["time"])
    keep = t > 0.2 + FIRST_STEPS * 1e-3
    hand = 2 * 0.5 * (0.19 + 0.1 * t) * 0.1 * 2.0
    return _error(arrays["driver.0.effort"][keep], hand[keep], float(np.max(hand[keep])))


def test_도는_팔_위의_미끄럼_구동은_코리올리_힘과_팔_토크가_손셈이다() -> None:
    deck = _rotating_rail()
    arrays, meta = exudyn_adapter.solve(deck)
    t = np.asarray(arrays["time"])
    keep = t > 0.2 + FIRST_STEPS * 1e-3
    radius = 0.19 + 0.1 * t
    # 미끄럼 구동 힘 = -m r ω²(구심), 반력 y'(접선) = 2 m v ω(코리올리).
    push = arrays["driver.1.effort"]
    assert _error(push[keep], -0.5 * radius[keep] * 4.0, 0.5 * 0.3 * 4.0) < LIMIT
    side = arrays["joint.1.force"][:, 1]
    assert _error(side[keep], 0.2, 0.2) < LIMIT
    assert _arm_torque_error(arrays) < LIMIT
    assert (meta["dof"], meta["redundant"]) == (0, 0)
    power = mechanism_checks.power_balance(deck, arrays)
    assert power is not None and power < LIMIT


def test_미끄럼_구동을_조인트_객체에_넣으면_팔_토크가_빠진다() -> None:
    """**음성 대조(split_slide)** — 이동 셋이 다 묶인 Generic 의 offset 은 전역 벡터라
    base 의 회전을 Jacobian 이 모른다: 팔이 받는 모멘트에서 (p1 - p0) x F 가 빠진다(설계
    1.1 — 31 %)."""
    arrays, _ = exudyn_adapter.solve(_rotating_rail(), undo=frozenset({"split_slide"}))
    assert _arm_torque_error(arrays) > 10.0


# --- action 이 바닥인 조인트 --------------------------------------------------------------
#
# 픽스처의 조인트는 모두 base 가 바닥이다. 두 끝을 바꾸고 구동 값의 부호를 뒤집으면 **같은
# 운동**이라, 반력을 손으로 되돌리면 같은 손셈(`measure_*`)이 판정이 된다.


def swapped(view: dict[str, Any]) -> None:
    """바닥에 건 조인트의 두 끝을 바꾼다(점 파일의 보기) — action 의 base 에 대한 운동이
    거꾸로라 그 조인트의 구동 값도 뒤집는다."""
    conditions = view["conditions"]
    turned = set()
    for row in conditions["joints"]:
        if row["base"] == "ground":
            row["base"], row["action"] = row["action"], "ground"
            turned.add(row["name"])
    assert turned
    for row in conditions["drivers"]:
        if row["joint"] in turned:
            row["value"] = -row["value"]


def turned_back(deck: dict[str, Any], arrays: dict[str, Any], meta: dict[str, Any]) -> Run:
    """action 이 바닥인 풀이 → base 가 바닥인 같은 기구의 풀이 꼴(손셈이 읽는 꼴).

    계약(CompCore ADR 0014 의 12)의 반력은 조인트가 action 에 거는 힘 F 의 base 틀 성분, 모멘트
    M 은 action 쪽 점 둘레다. 바닥(점 p_g)이 받는 (F, M) 의 반작용이 파트가 받는 것이고, 그것을
    파트 쪽 점 p_b 둘레로 옮긴다: F' = -F, M' = -M + (p_b - p_g) x F(전역 → 바닥 틀)."""
    back = json.loads(json.dumps(deck))
    out = dict(arrays)
    for index, joint in enumerate(deck["joints"]):
        if joint["action"] != "ground":
            continue
        back["joints"][index].update(base="ground", action=joint["base"])
        number = next(
            k for k, one in enumerate(deck["bodies"]) if one["name"] == joint["base"]
        )
        frame = np.asarray(joint["axes"], dtype=float).T
        origin = np.asarray(joint["origin"], dtype=float)
        turn = np.asarray(arrays[f"body.{number}.rotation"], dtype=float).reshape(-1, 3, 3)
        place = np.asarray(arrays[f"body.{number}.position"], dtype=float) + turn @ (
            origin - np.asarray(deck["bodies"][number]["center"], dtype=float)
        )
        force = np.einsum("nij,nj->ni", turn @ frame, arrays[f"joint.{index}.force"])
        moment = np.einsum("nij,nj->ni", turn @ frame, arrays[f"joint.{index}.moment"])
        out[f"joint.{index}.force"] = -force @ frame
        out[f"joint.{index}.moment"] = (np.cross(place - origin, force) - moment) @ frame
        for driver in deck_io.drivers_of(deck, joint):
            at = deck_io.driver_index(deck, driver["name"])
            back["drivers"][at]["value"] = -driver["value"]
            out[f"driver.{at}.effort"] = -arrays[f"driver.{at}.effort"]
    return Run(back, out, meta, mechanism_extract.build_result(back, out, meta))


#: (픽스처, 케이스, 판정) — 조인트 다섯 · 회전 구동 셋 · 미끄럼 구동 셋 · 한 원통에 둘.
SWAPPED: list[tuple[str, str | None, Callable[[Run], dict[str, float]]]] = [
    ("동역학_고정외팔", None, measure_fixed),
    ("동역학_구면진자", None, measure_spherical),
    ("동역학_회전각진자", None, measure_angle),
    ("동역학_원통구동둘", "구동 둘", measure_two_drivers),
    ("동역학_원통구동둘", "돌리며 떨어뜨리기", measure_drop),
    ("동역학_연직피스톤", "가속도", lambda run: measure_piston(run, "가속도")),
    ("동역학_연직피스톤", "속도", lambda run: measure_piston(run, "속도")),
    ("동역학_연직피스톤", "변위", lambda run: measure_piston(run, "변위")),
]
#: 골라 돌리기(`-k`) 쉽게 — 한글 이름은 pytest 가 이스케이프로 바꾼다.
SWAPPED_IDS = (
    "fixed",
    "spherical",
    "angle",
    "two-drivers",
    "drop",
    "slide-acceleration",
    "slide-velocity",
    "slide-displacement",
)


@pytest.mark.parametrize(("folder", "case", "measure"), SWAPPED, ids=SWAPPED_IDS)
def test_두_끝을_바꿔_action_을_바닥에_두어도_같은_손셈이다(
    folder: str, case: str | None, measure: Callable[[Run], dict[str, float]]
) -> None:
    view = _view(folder, case)
    swapped(view)
    made = read(view)
    assert not made.refused, made.refused
    deck = deck_io.build(made, export_units=units.declared_in(view).key)
    assert {one["action"] for one in deck["joints"]} == {"ground"}
    arrays, meta = exudyn_adapter.solve(deck)
    found = measure(turned_back(deck, arrays, meta))
    checked = {key: value for key, value in found.items() if "(mm)" not in key}
    assert max(checked.values()) < LIMIT, found
    assert mechanism_checks.power_balance(deck, arrays) in (None, pytest.approx(0, abs=LIMIT))
