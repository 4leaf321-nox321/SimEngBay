"""다물체 동역학을 **Exudyn 으로 끝까지 푸는 시험**(ADR 0017 의 M-2).

CompCore v0.37.0 의 픽스처 셋(「동역학_*」)을 네 단계 그대로 — 모델링 · 솔브는 Exudyn 을 자식
프로세스로 — 풀고, `tests/fixtures/doe/README-조건픽스처.md` 의 손셈과 그 판정 그대로 견준다:

- ① 진자의 주기 — 길이 200 · 150 에서 0.716168 · 0.61632 s, 1 % 안
- ② 크랭크의 피스톤 자리 0.1 % 안, 모터 토크가 0.5 s 부터 1 s 주기로 되풀이(1 % 안),
  τ·ω = d(운동 에너지)/dt(1 % 안 — 질량 · 관성을 바로 썼는지)
- ③ 비대칭 회전체의 조인트 반력 — 모멘트 (11.186 sin θ, -11.186 cos θ, 0) N·mm · 구심력
  0.11775 N, 0.6 s 뒤 1 % 안(곱관성의 부호)

**판정이 틀린 모델을 잡는지도 본다(음성 대조).** 곱관성의 부호를 뒤집은 회전체는 ③ 을, ρ∞ = 1
(수치 감쇠 없음)로 푼 크랭크는 ② 의 토크 · 일률을 넘어야 한다 — 판정이 아무것이나 통과시키면 위
초록불은 뜻이 없다. 그리고 **같은 점을 두 번 풀면 같은 바이트**다(재현성).

    pip install -r requirements-multibody.txt     # exudyn==1.14.6
    python -m pytest -m multibody

Exudyn 이 없으면 까닭을 적고 건너뛴다 — CI 는 그 앞 줄에서 `import exudyn` 을 해 보므로 조용히
건너뛰지 않는다(「다물체(Exudyn)」 단계).
"""

from __future__ import annotations

import json
import math
from collections.abc import Callable
from pathlib import Path
from typing import Any

import numpy as np
import pytest

pytest.importorskip(
    "exudyn",
    reason="Exudyn 이 없습니다 — pip install -r requirements-multibody.txt(판 1.14.6)",
)

from app.core import cases
from app.core.multibody import deck as deck_io
from app.core.multibody import extract as mechanism_extract
from app.core.multibody import exudyn_adapter
from app.core.multibody import histories as history_io
from app.core.multibody.build import TOPOLOGY_NAME
from app.core.multibody.read import read
from app.core.run import run_stage
from app.core.spec import parse_spec
from app.core.stages import STAGES

pytestmark = pytest.mark.multibody

DOE = Path(__file__).resolve().parents[1] / "fixtures" / "doe"
STEP = b"ISO-10303-21;\nHEADER;\nENDSEC;\nDATA;\nENDSEC;\nEND-ISO-10303-21;\n"
#: README ① — 점 파일의 값으로 셈한 주기(s).
PERIOD = {1: 0.716168, 2: 0.61632}
#: README ② — 크랭크 반지름(mm) · 링크 길이(mm) · 모터 60 rpm.
CRANK_RADIUS = {1: 40.0, 2: 30.0}
LINK = 120.0
OMEGA = 2 * math.pi
#: README ③ — 정속 10 rad/s 에서 조인트가 회전체에 거는 모멘트의 진폭(N·mm, = T_O,xz ω²)과
#: 구심력(N).
ROTOR_MOMENT = 0.1118625 * 100.0
ROTOR_FORCE = 0.11775


def _view(
    folder: str, point: int = 1, change: Callable[[dict[str, Any]], None] | None = None
) -> dict[str, Any]:
    raw = json.loads((DOE / folder / "points" / f"p{point:04d}.json").read_text("utf-8"))
    if change is not None:
        change(raw)
    found, broken = cases.chains(raw)
    assert not broken and len(found) == 1
    viewed = cases.view(raw, found[0])
    assert viewed is not None
    return viewed


class Solved:
    """네 단계를 돌린 작업 폴더 — 결과 · 덱 · 이력 · 단계 요약."""

    def __init__(self, workdir: Path, summaries: dict[str, dict[str, Any]]) -> None:
        self.workdir = workdir
        self.summaries = summaries
        self.result: dict[str, Any] = json.loads(
            (workdir / mechanism_extract.RESULT_NAME).read_text("utf-8")
        )
        self.deck = deck_io.load(workdir)
        self.arrays, self.meta = history_io.read(workdir / history_io.HISTORIES_NAME)

    @property
    def time(self) -> np.ndarray:
        return np.asarray(self.result["time"])

    def history(self, kind: str) -> dict[str, Any]:
        found: dict[str, Any] = next(
            one for one in self.result["histories"] if one["type"] == kind
        )
        return found


def _solve(workdir: Path, payload: dict[str, Any]) -> Solved:
    """네 단계를 그대로 — 실행기를 안 끼운다(같은 리눅스에서 다 돈다)."""
    workdir.mkdir(parents=True)
    (workdir / "input.step").write_bytes(STEP)
    (workdir / TOPOLOGY_NAME).write_text(
        json.dumps(payload, ensure_ascii=False), encoding="utf-8"
    )
    spec = parse_spec({"recipe": "multibody"})
    summaries: dict[str, dict[str, Any]] = {}
    for stage in STAGES:
        done = run_stage(
            stage,
            spec,
            workdir,
            input_name="input.step",
            version=252,
            ansys_root=None,
            solver_processes=1,
            timeout_seconds=600,
            visual_modes=0,
        )
        summaries[stage] = done.summary
    return Solved(workdir, summaries)


_SOLVED: dict[tuple[str, int, str], Solved] = {}


@pytest.fixture(scope="module")
def solved(tmp_path_factory: pytest.TempPathFactory) -> Callable[..., Solved]:
    """픽스처 점 하나를 한 번만 푼다 — 판정 여럿이 같은 풀이를 읽는다."""

    def get(
        folder: str,
        point: int = 1,
        *,
        tag: str = "",
        change: Callable[[dict[str, Any]], None] | None = None,
    ) -> Solved:
        key = (folder, point, tag)
        if key not in _SOLVED:
            where = tmp_path_factory.mktemp("mb") / f"{folder}-p{point}{tag}"
            _SOLVED[key] = _solve(where, _view(folder, point, change))
        return _SOLVED[key]

    return get


def _vector(block: dict[str, list[float]]) -> np.ndarray:
    return np.stack([np.asarray(block[axis], dtype=float) for axis in "xyz"], axis=1)


def _place(motion: dict[str, Any]) -> np.ndarray:
    """바디 운동의 자리 = 처음 자리 + 변위(전역, 내보내기 단위)."""
    place: np.ndarray = np.asarray(motion["start"], dtype=float) + _vector(
        motion["displacement"]
    )
    return place


# --- 판 ---------------------------------------------------------------------------------


def test_고정한_판의_Exudyn_이다() -> None:
    """판이 다르면 같은 점이 다른 답을 낼 수 있다 — 워커도 이 판일 때만 집는다."""
    assert exudyn_adapter.version() == exudyn_adapter.PINNED


# --- ① 진자 -------------------------------------------------------------------------------


def _period(solved: Solved) -> float:
    """막대 무게중심의 각(연직 -Y 에서 잰)이 + 에서 - 로 0 을 지나는 시각 사이."""
    pivot = np.asarray(solved.deck["joints"][0]["origin"]) * 1000.0  # m → mm
    rel = _place(solved.history("body_motion")) - pivot
    angle = np.arctan2(rel[:, 0], -rel[:, 1])
    t = solved.time
    crossings = [
        t[k - 1] + angle[k - 1] / (angle[k - 1] - angle[k]) * (t[k] - t[k - 1])
        for k in range(1, len(t))
        if angle[k - 1] > 0 >= angle[k]
    ]
    assert len(crossings) >= 3, "세 주기는 봐야 한다"
    return float(np.mean(np.diff(crossings)))


@pytest.mark.parametrize("point", [1, 2])
def test_진자의_주기는_손셈과_1퍼센트_안이다(
    solved: Callable[..., Solved], point: int
) -> None:
    done = solved("동역학_진자", point)
    period = _period(done)
    # 3° 진폭의 유한 진폭 보정 +0.017 % 가 남는다(README ①) — 판정은 1 %.
    assert abs(period / PERIOD[point] - 1) < 0.01, (period, PERIOD[point])
    checks = done.result["checks"]
    assert (checks["dof"], checks["redundant"]) == (1, 0)
    assert checks["power_balance_pct"] < 1.0
    assert done.summaries["modeling"]["dof"] == 1
    assert done.result["warnings"] == []


def test_진자의_피벗_반력은_한_주기_평균이_무게다(solved: Callable[..., Solved]) -> None:
    """반력은 조인트가 **막대에** 거는 힘이다(CompCore ADR 0014 의 12) — 위(+Y)로 무게만큼."""
    done = solved("동역학_진자", 1)
    reaction = done.history("joint_reaction")
    assert (reaction["joint"], reaction["on"], reaction["base"]) == ("피벗", "막대", "ground")
    force = _vector(reaction["force"])
    t = done.time
    whole = t <= t[-1] - (t[-1] % PERIOD[1])  # 온 주기만
    weight = done.result["bodies"][0]["mass"] * 9806.65  # t · mm/s² = N
    assert force[whole, 1].mean() == pytest.approx(weight, rel=0.01)
    assert abs(force[whole, 0].mean()) < 0.01 * weight


# --- ② 슬라이더크랭크 ---------------------------------------------------------------------


def _crank_angle(t: np.ndarray) -> np.ndarray:
    """θ(t) = ω₀ t² / 0.4(t ≤ 0.2 s), ω₀ (t - 0.1)(그 뒤) — README ②."""
    return np.where(t <= 0.2, OMEGA * t * t / 0.4, OMEGA * (t - 0.1))


def _piston(radius: float, angle: np.ndarray) -> np.ndarray:
    return np.asarray(
        radius * np.cos(angle) + np.sqrt(LINK**2 - (radius * np.sin(angle)) ** 2)
    )


def _torque_repeat(time: np.ndarray, torque: np.ndarray) -> float:
    """0.5 s 뒤 τ(t + 1 s) 와 τ(t) 의 가장 큰 차이 / 가장 큰 토크(%)."""
    steady = time >= 0.5
    both = steady & (time + 1.0 <= time[-1] + 1e-9)
    shifted = np.interp(time[both] + 1.0, time, torque)
    return float(np.max(np.abs(shifted - torque[both])) / np.max(np.abs(torque[steady])) * 100)


def test_README_의_피스톤_자리_손셈() -> None:
    """손셈 식이 README 의 세 값을 내는지 — 판정의 잣대를 먼저 잰다."""
    spots = np.array([0.0, math.pi / 2, math.pi])
    assert _piston(40.0, spots) == pytest.approx([160.0, 113.1371, 80.0], abs=1e-4)
    assert _piston(30.0, spots) == pytest.approx([150.0, 116.1895, 90.0], abs=1e-4)


@pytest.mark.parametrize("point", [1, 2])
def test_크랭크의_피스톤_자리는_손셈과_0_1퍼센트_안이다(
    solved: Callable[..., Solved], point: int
) -> None:
    done = solved("동역학_슬라이더크랭크", point)
    piston = _place(done.history("body_motion"))[:, 0]
    hand = _piston(CRANK_RADIUS[point], _crank_angle(done.time))
    worst = float(np.max(np.abs(piston - hand) / hand) * 100)
    assert worst < 0.1, worst
    checks = done.result["checks"]
    # 평면 기구를 3D 조인트로 지었다 — 중복 구속 셋(README ②), 구동이 남은 자유도를 묶는다.
    assert (checks["dof"], checks["redundant"]) == (0, 3)
    assert checks["constraint_residual"]["position"] < 1e-6


@pytest.mark.parametrize("point", [1, 2])
def test_크랭크의_모터_토크는_1초마다_되풀이한다(
    solved: Callable[..., Solved], point: int
) -> None:
    done = solved("동역학_슬라이더크랭크", point)
    effort = done.history("driver_effort")
    assert (effort["driver"], effort["unit"], effort["undetermined"]) == (
        "모터",
        "N*mm",
        False,
    )
    repeat = _torque_repeat(done.time, np.asarray(effort["value"]))
    assert repeat < 1.0, repeat


def _power_gap(solved: Solved) -> float:
    """τ·ω 와 d(운동 에너지)/dt 의 가장 큰 차이 / 가장 큰 τ·ω(%) — 0.5 s 뒤, 이력(SI)에서
    따로 셈한다(추출의 점검과 다른 셈)."""
    deck, arrays = solved.deck, solved.arrays
    t = np.asarray(arrays["time"])
    energy = np.zeros_like(t)
    for index, body in enumerate(deck["bodies"]):
        velocity = arrays[f"body.{index}.velocity"]
        spin = arrays[f"body.{index}.angular_velocity"]
        turn = arrays[f"body.{index}.rotation"].reshape(-1, 3, 3)
        ixx, iyy, izz, ixy, iyz, ixz = body["inertia"]
        tensor = np.array([[ixx, ixy, ixz], [ixy, iyy, iyz], [ixz, iyz, izz]])
        now = np.einsum("kij,jl,kml->kim", turn, tensor, turn)  # R I Rᵀ
        energy += 0.5 * body["mass"] * np.einsum("ki,ki->k", velocity, velocity)
        energy += 0.5 * np.einsum("ki,kij,kj->k", spin, now, spin)
    driver = deck["drivers"][0]
    power = arrays["driver.0.effort"] * np.array([deck_io.drive(driver, one)[1] for one in t])
    change = np.gradient(energy, t)
    inner = (t >= 0.5) & (t < t[-1])
    inner[[0, -1]] = False
    return float(
        np.max(np.abs(change[inner] - power[inner])) / np.max(np.abs(power[inner])) * 100
    )


@pytest.mark.parametrize("point", [1, 2])
def test_크랭크의_구동_일률은_운동_에너지_변화와_1퍼센트_안이다(
    solved: Callable[..., Solved], point: int
) -> None:
    done = solved("동역학_슬라이더크랭크", point)
    gap = _power_gap(done)
    assert gap < 1.0, gap
    # 추출의 점검(구동 틈의 출렁임을 뺀 전 구간)도 같은 말을 한다.
    assert done.result["checks"]["power_balance_pct"] < 1.0
    assert "energy_warning" not in done.summaries["extracting"]


def test_ρ_1_로_풀면_크랭크의_토크_일률_판정이_실패한다(tmp_path: Path) -> None:
    """**음성 대조** — 수치 감쇠가 없으면(ρ∞ = 1) 중복 구속의 출렁임이 토크에 남는다. 판정이
    이것을 통과시키면 위 판정은 뜻이 없다. 작업은 늘 ρ∞ = 0.8 이다(`SPECTRAL_RADIUS`)."""
    deck = deck_io.build(read(_view("동역학_슬라이더크랭크")), export_units="mm_n_tonne")
    arrays, meta = exudyn_adapter.solve(deck, spectral_radius=1.0)
    result = mechanism_extract.build_result(deck, arrays, meta)
    effort = next(one for one in result["histories"] if one["type"] == "driver_effort")
    repeat = _torque_repeat(np.asarray(result["time"]), np.asarray(effort["value"]))
    assert repeat > 1.0, repeat
    assert result["checks"]["power_balance_pct"] > 1.0
    assert any("일률이" in one for one in result["warnings"])


# --- ③ 비대칭 회전체 ----------------------------------------------------------------------


def _rotor_errors(solved: Solved) -> tuple[float, float]:
    """0.6 s 뒤 (모멘트, 힘)의 가장 큰 차이 / 진폭(%) — 조인트 좌표계(바닥에 붙음) 성분."""
    reaction = solved.history("joint_reaction")
    t = solved.time
    after = t >= 0.6
    angle = 2.5 + 10.0 * (t[after] - 0.5)
    moment = _vector(reaction["moment"])[after]
    force = _vector(reaction["force"])[after]
    hand_moment = np.stack(
        [ROTOR_MOMENT * np.sin(angle), -ROTOR_MOMENT * np.cos(angle), 0 * angle], axis=1
    )
    hand_force = np.stack(
        [-ROTOR_FORCE * np.cos(angle), -ROTOR_FORCE * np.sin(angle), 0 * angle], axis=1
    )
    return (
        float(np.max(np.abs(moment - hand_moment)) / ROTOR_MOMENT * 100),
        float(np.max(np.abs(force - hand_force)) / ROTOR_FORCE * 100),
    )


def test_비대칭_회전체의_반력은_손셈과_1퍼센트_안이다(solved: Callable[..., Solved]) -> None:
    done = solved("동역학_비대칭회전체")
    reaction = done.history("joint_reaction")
    # 구동이 정하는 성분 → 구동 이름(M-4a 부터 사전 — Z 모멘트는 구동 토크다).
    assert (reaction["joint"], reaction["frame"], reaction["driven_by"]) == (
        "회전",
        "회전축",
        {"moment.z": "모터"},
    )
    moment, force = _rotor_errors(done)
    assert moment < 1.0, moment
    assert force < 1.0, force
    checks = done.result["checks"]
    assert (checks["dof"], checks["redundant"]) == (0, 0)


def test_곱관성의_부호를_뒤집으면_회전체_판정이_실패한다(
    solved: Callable[..., Solved],
) -> None:
    """**음성 대조** — README ③ 이 잡으려는 실수(∫xz dm 을 텐서로 그대로 읽기). 모멘트의
    진폭이 11.19 → 4.12 N·mm 로 바뀌어 판정을 넘어야 한다."""

    def flipped(raw: dict[str, Any]) -> None:
        raw["bodies"][0]["inertia"][5] = -raw["bodies"][0]["inertia"][5]

    done = solved("동역학_비대칭회전체", tag="-flipped", change=flipped)
    moment, _force = _rotor_errors(done)
    assert moment > 1.0, moment


# --- 재현성 -------------------------------------------------------------------------------


def test_같은_점을_두_번_풀면_같은_바이트다(solved: Callable[..., Solved]) -> None:
    first = solved("동역학_진자", 1)
    second = solved("동역학_진자", 1, tag="-again")
    for name in (deck_io.DECK_NAME, history_io.HISTORIES_NAME, mechanism_extract.RESULT_NAME):
        assert (first.workdir / name).read_bytes() == (second.workdir / name).read_bytes(), (
            name
        )
