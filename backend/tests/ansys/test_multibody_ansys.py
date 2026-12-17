"""다물체 동역학을 **Ansys Mechanical 로 대조하는 시험**(ADR 0017 의 M-5). 기본으로는 안 돈다.

    ANSYS_TEST_EXECUTOR=windows-bridge \\
      ANSYS_TEST_PYTHON=/mnt/c/simengbay/venv/Scripts/python.exe \\
      ANSYS_TEST_WORK_DIR=/mnt/c/simengbay/pytest \\
      .venv/bin/python -m pytest -m ansys tests/ansys/test_multibody_ansys.py

CompCore v0.37.0 의 픽스처 셋(「동역학_*」)을 솔버 `ansys` 로 네 단계 그대로 풀고(모델링 ·
솔브는 Windows 의 Mechanical · MAPDL, 추출은 Exudyn 과 같은 `extract.py`) 두 잣대로 본다.

- **손셈**(`tests/fixtures/doe/README-조건픽스처.md`, `tests/multibody/test_exudyn.py` 와 같은
  판정): 진자 주기 1 %, 크랭크 피스톤 자리 0.1 % · 모터 토크 되풀이 1 % · 일률 1 %, 회전체
  반력 1 %.
- **Exudyn**: 같은 덱(`mechanism.json`)을 Exudyn 으로 풀어 이력 곡선이 5 % 안이다(가장 큰
  |Exudyn| 에 견줌 — 0 인 곡선은 기구 크기의 바닥에 견준다, `curve_gaps`). 하나로 정해지지 않는
  반력 성분(중복 구속)과 출발 · 구동 표의 꺾인 점 뒤 40 걸음은 뺀다 — 두 적분기가 계단
  가속도에 서로 다르게 출렁이는 구간이다(탐색 9장). 0 s 줄은 MAPDL 이 풀지 않아(반력 ·
  가속도 모름, null) 빠진다.

**실측**(2026-12-18, 2025 R2 Student): 진자 주기 +0.0176 % · +0.0178 %, 크랭크 피스톤
6.2e-5 % · 토크 되풀이 0.0001 %, 회전체 M 0.076 % · F 0.0025 %. Exudyn 대비 가장 큰 차이는
진자 1.77 %(각가속도 — HHT-α 의 진폭 감쇠, 주기당 약 0.3 %, 3 s 에 0.9 · 1.4 %), 크랭크
0.47 %, 회전체 0.54 %. 한 점이 짓기 약 1 분 · 풀기 1.5~3.5 분(Windows 디스크)이다. 라이선스가
하나라 xdist 로 돌리지 않는다. Exudyn(1.14.6)이 없으면 까닭을 적고 건너뛴다 — 대조가 이
시험의 뜻이다.
"""

from __future__ import annotations

import json
import os
import shutil
from collections.abc import Callable
from pathlib import Path
from typing import Any

import numpy as np
import pytest

pytest.importorskip(
    "exudyn",
    reason="Exudyn 이 없습니다 — pip install -r requirements-multibody.txt(판 1.14.6)",
)

from app.core import executors
from app.core.multibody import ansys_map, exudyn_adapter
from app.core.multibody import checks as mechanism_checks
from app.core.multibody import deck as deck_io
from app.core.multibody.build import TOPOLOGY_NAME
from app.core.multibody.read import read
from app.core.spec import parse_spec
from app.core.stages import STAGES, StageContext
from tests.multibody.test_exudyn import (
    CRANK_RADIUS,
    DOE,
    PERIOD,
    Solved,
    _crank_angle,
    _period,
    _piston,
    _place,
    _power_gap,
    _rotor_errors,
    _torque_repeat,
    _vector,
    _view,
)

pytestmark = pytest.mark.ansys

SPEC = {"recipe": "multibody", "solver": "ansys"}
#: 두 솔버 곡선의 문턱(%) — ADR 0017 의 나감 기준.
CURVE_PCT = 5.0
#: 출발 · 구동 표의 꺾인 점 뒤 비교에서 빼는 걸음 수(탐색 9장 「두 솔버 곡선」).
SETTLE_STEPS = 40
#: 0 인 곡선의 바닥 — 같은 갈래(힘 · 모멘트 · 속도 …)의 기구 전체 크기에 이 비를 곱한다.
ZERO_FLOOR = 1e-3


def _executor() -> executors.Executor:
    """이 시험들만의 실행기 — `SIMULATION_EXECUTOR` 과 다른 이름을 본다(`test_pipeline`
    머리말)."""
    name = os.environ.get("ANSYS_TEST_EXECUTOR", "local")
    python = os.environ.get("ANSYS_TEST_PYTHON")
    return executors.resolve(name, python=Path(python) if python else None)


def _folder(made: Path) -> Path:
    """Ansys 가 쓸 수 있는 폴더 — windows-bridge 면 Windows 쪽 디스크(`ANSYS_TEST_WORK_DIR`).
    UNC(`\\\\wsl.localhost`)에서 풀면 MAPDL 이 네 배 느리다(탐색 13장)."""
    base = os.environ.get("ANSYS_TEST_WORK_DIR")
    if base is None:
        return made
    target = Path(base) / made.name
    shutil.rmtree(target, ignore_errors=True)
    target.mkdir(parents=True, exist_ok=True)
    return target


def _solve(workdir: Path, folder: str, point: int) -> Solved:
    shutil.copy(DOE / folder / "points" / f"p{point:04d}.step", workdir / "input.step")
    (workdir / TOPOLOGY_NAME).write_text(
        json.dumps(_view(folder, point), ensure_ascii=False), encoding="utf-8"
    )
    spec = parse_spec(SPEC)
    (workdir / "spec.json").write_text(spec.model_dump_json(indent=2), encoding="utf-8")
    runner = _executor()
    summaries: dict[str, dict[str, Any]] = {}
    for stage in STAGES:
        done = runner.run(StageContext(stage=stage, spec=SPEC, workdir=workdir))
        summaries[stage] = done.summary
    return Solved(workdir, summaries)


_SOLVED: dict[tuple[str, int], Solved] = {}
_EXUDYN: dict[tuple[str, int], dict[str, Any]] = {}


@pytest.fixture(scope="module")
def solved(tmp_path_factory: pytest.TempPathFactory) -> Callable[[str, int], Solved]:
    """픽스처 점 하나를 Mechanical 로 한 번만 푼다 — 판정 여럿이 같은 풀이를 읽는다."""

    def get(folder: str, point: int = 1) -> Solved:
        key = (folder, point)
        if key not in _SOLVED:
            made = tmp_path_factory.mktemp(f"mbm-{folder}-p{point}")
            _SOLVED[key] = _solve(_folder(made), folder, point)
        return _SOLVED[key]

    return get


def _exudyn(done: Solved) -> dict[str, Any]:
    """같은 덱을 Exudyn 으로 — 이력(SI · 우리 부호)."""
    key = (str(done.workdir), 0)
    if key not in _EXUDYN:
        _EXUDYN[key], _meta = exudyn_adapter.solve(done.deck)
    return _EXUDYN[key]


def _sizes(deck: dict[str, Any], theirs: dict[str, Any], keep: np.ndarray) -> dict[str, float]:
    """갈래(열쇠의 끝 이름 — `force` · `moment` · `velocity` …)마다 기구 전체의 크기(가장 큰
    |Exudyn|). 모멘트 · 구동 토크는 적어도 가장 큰 조인트 힘 x 가장 긴 팔(조인트 원점과 이은
    파트 무게중심 사이) — 진자의 피벗 모멘트는 두 솔버 다 0(셈 찌꺼기 1e-15 · 1e-21 N·m)이라
    가장 큰 |Exudyn| 에 견주면 수억 % 가 나온다(실측)."""
    sizes: dict[str, float] = {}
    for key, values in theirs.items():
        if key == "time":
            continue
        kind = key.rsplit(".", 1)[-1]
        found = float(np.max(np.abs(np.asarray(values, dtype=float)[keep])))
        sizes[kind] = max(sizes.get(kind, 0.0), found)
    centers = {one["name"]: np.asarray(one["center"], dtype=float) for one in deck["bodies"]}
    arm = max(
        (
            float(np.linalg.norm(np.asarray(joint["origin"], dtype=float) - centers[name]))
            for joint in deck["joints"]
            for name in (joint["base"], joint["action"])
            if name in centers
        ),
        default=0.0,
    )
    for kind in ("moment", "effort"):
        sizes[kind] = max(sizes.get(kind, 0.0), sizes.get("force", 0.0) * arm)
    return sizes


def curve_gaps(
    deck: dict[str, Any], ours: dict[str, Any], theirs: dict[str, Any]
) -> dict[str, float]:
    """이력 열쇠마다 두 솔버의 가장 큰 차이 / 가장 큰 |Exudyn|(%) — 0 s · 출발과 구동 표의
    꺾인 점 뒤 `SETTLE_STEPS` 걸음 · 하나로 정해지지 않는 반력 성분은 뺀다. **0 인 곡선**은
    같은 갈래의 기구 크기 x `ZERO_FLOOR` 를 바닥으로 견준다(`_sizes`) — 0 이어야 할 성분이
    Mechanical 에서도 0 인지(그 크기의 0.005 % 안)를 본다."""
    time = np.asarray(ours["time"], dtype=float)
    step = float(deck["time"]["step"])
    breaks = [0.0]
    for driver in deck["drivers"]:
        breaks += [float(pair[0]) for pair in driver.get("table") or []]
    keep = np.ones(time.size, dtype=bool)
    for at in breaks:
        keep &= ~((time >= at - 1e-12) & (time <= at + SETTLE_STEPS * step + 1e-12))
    _, loose = mechanism_checks.undetermined(deck)
    sizes = _sizes(deck, theirs, keep)
    out: dict[str, float] = {}
    for key in sorted(ours):
        if key == "time":
            continue
        mine = np.asarray(ours[key], dtype=float)
        other = np.asarray(theirs[key], dtype=float)
        if mine.ndim == 1:
            mine, other = mine[:, None], other[:, None]
        columns = list(range(mine.shape[1]))
        if key.startswith("joint."):
            joint = deck["joints"][int(key.split(".")[1])]
            part = key.split(".")[2]
            gone = loose.get(joint["name"], [])
            columns = [k for k in columns if f"{part}.{'xyz'[k]}" not in gone]
        if not columns:
            continue
        mine, other = mine[keep][:, columns], other[keep][:, columns]
        floor = ZERO_FLOOR * sizes.get(key.rsplit(".", 1)[-1], 0.0)
        scale = max(float(np.max(np.abs(other))), floor)
        if scale <= 0:
            continue
        out[key] = float(np.max(np.abs(mine - other)) / scale * 100)
    return out


def _assert_close_to_exudyn(done: Solved) -> None:
    gaps = curve_gaps(done.deck, done.arrays, _exudyn(done))
    worst = max(gaps.items(), key=lambda item: item[1])
    assert worst[1] < CURVE_PCT, gaps


def _common(done: Solved) -> None:
    """솔버 · 적분 · 걸음 · 0 s 줄 — 세 픽스처가 같다."""
    result, meta = done.result, done.meta
    assert result["solver"] == "ansys"
    assert str(result["solver_version"]).startswith("MAPDL ")
    assert result["checks"]["steps"] == done.deck["time"]["steps"]
    assert result["checks"]["spectral_radius"] == 0.8
    # MAPDL 이 받은 HHT-α — 로그가 되읽은 값이 우리 값이다(다르면 솔브가 멈췄다).
    plan = ansys_map.integration()
    echo = meta["integration"]["echo"]
    assert echo["ALPHAF"] == pytest.approx(plan.alpha_f, abs=1e-4)
    assert echo["ALPHAM"] == pytest.approx(0.0, abs=1e-9)
    assert meta["mass_checked"] is True
    # 0 s 줄: 자리 · 속도는 처음 상태, 반력 · 가속도는 모름(null).
    for history in result["histories"]:
        if history["type"] == "joint_reaction":
            assert all(history["force"][axis][0] is None for axis in "xyz")
        elif history["type"] == "driver_effort":
            assert history["value"][0] is None
        else:
            assert all(history["displacement"][axis][0] == 0.0 for axis in "xyz")
            assert all(history["velocity"][axis][0] == 0.0 for axis in "xyz")
            assert all(history["acceleration"][axis][0] is None for axis in "xyz")
    assert result["checks"]["constraint_residual"]["angle_rad"] < 1e-6


# --- ① 진자 -------------------------------------------------------------------------------


@pytest.mark.parametrize("point", [1, 2])
def test_진자를_Mechanical_로_풀면_주기가_손셈과_1퍼센트_안이다(
    solved: Callable[[str, int], Solved], point: int
) -> None:
    done = solved("동역학_진자", point)
    _common(done)
    period = _period(done)
    assert abs(period / PERIOD[point] - 1) < 0.01, (period, PERIOD[point])
    checks = done.result["checks"]
    assert (checks["dof"], checks["redundant"], checks["released"]) == (1, 0, [])
    assert checks["power_balance_pct"] < 1.0
    assert done.result["warnings"] == []
    # 피벗 반력의 온 주기 평균 = 무게(0 s 줄은 모름이라 뺀다).
    force = _vector(done.history("joint_reaction")["force"])
    t = done.time
    whole = (t > 0) & (t <= t[-1] - (t[-1] % PERIOD[point]))
    weight = done.result["bodies"][0]["mass"] * 9806.65
    assert force[whole, 1].mean() == pytest.approx(weight, rel=0.01)


@pytest.mark.parametrize("point", [1, 2])
def test_진자를_Mechanical_로_풀면_Exudyn_과_5퍼센트_안이다(
    solved: Callable[[str, int], Solved], point: int
) -> None:
    _assert_close_to_exudyn(solved("동역학_진자", point))


# --- ② 슬라이더크랭크 ---------------------------------------------------------------------


@pytest.mark.parametrize("point", [1, 2])
def test_크랭크를_Mechanical_로_풀면_손셈_판정을_넘는다(
    solved: Callable[[str, int], Solved], point: int
) -> None:
    done = solved("동역학_슬라이더크랭크", point)
    _common(done)
    piston = _place(done.history("body_motion"))[:, 0]
    hand = _piston(CRANK_RADIUS[point], _crank_angle(done.time))
    assert float(np.max(np.abs(piston - hand) / hand) * 100) < 0.1
    effort = np.asarray(
        [np.nan if one is None else one for one in done.history("driver_effort")["value"]]
    )
    assert _torque_repeat(done.time, effort) < 1.0
    assert _power_gap(done) < 1.0
    checks = done.result["checks"]
    assert (checks["dof"], checks["redundant"]) == (0, 3)
    assert checks["power_balance_pct"] < 1.0
    # 중복 구속 셋을 크랭크 핀에서 푼다(`ansys_map.releases` — 덱 차례, 모멘트 먼저).
    assert checks["released"] == [
        {"joint": "크랭크 핀", "components": ["force.z", "moment.x", "moment.y"]}
    ]
    pin = next(
        one
        for one in done.result["histories"]
        if one["type"] == "joint_reaction" and one["joint"] == "크랭크 핀"
    )
    assert set(pin["undetermined"]) >= {"force.z", "moment.x", "moment.y"}


@pytest.mark.parametrize("point", [1, 2])
def test_크랭크를_Mechanical_로_풀면_Exudyn_과_5퍼센트_안이다(
    solved: Callable[[str, int], Solved], point: int
) -> None:
    _assert_close_to_exudyn(solved("동역학_슬라이더크랭크", point))


# --- ③ 비대칭 회전체 ----------------------------------------------------------------------


def test_회전체를_Mechanical_로_풀면_반력이_손셈과_1퍼센트_안이다(
    solved: Callable[[str, int], Solved],
) -> None:
    done = solved("동역학_비대칭회전체", 1)
    _common(done)
    moment, force = _rotor_errors(done)
    assert moment < 1.0, moment
    assert force < 1.0, force
    checks = done.result["checks"]
    assert (checks["dof"], checks["redundant"], checks["released"]) == (0, 0, [])


def test_회전체를_Mechanical_로_풀면_Exudyn_과_5퍼센트_안이다(
    solved: Callable[[str, int], Solved],
) -> None:
    _assert_close_to_exudyn(solved("동역학_비대칭회전체", 1))


def test_덱은_솔버와_상관없다(solved: Callable[[str, int], Solved]) -> None:
    """Mechanical 대조의 덱은 Exudyn 이 읽는 덱과 같다(같은 점 파일 → 같은
    `mechanism.json`)."""
    done = solved("동역학_진자", 1)

    again = deck_io.build(
        read(_view("동역학_진자", 1)), export_units=done.deck["export_units"]
    )
    assert again == done.deck
