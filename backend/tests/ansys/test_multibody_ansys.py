"""다물체 동역학을 **Ansys Mechanical 로 대조하는 시험**(ADR 0017 의 M-5 · M-4b · M-4c).
기본으로는 안 돈다.

    ANSYS_TEST_EXECUTOR=windows-bridge \\
      ANSYS_TEST_PYTHON=/mnt/c/simengbay/venv/Scripts/python.exe \\
      ANSYS_TEST_WORK_DIR=/mnt/c/simengbay/pytest \\
      .venv/bin/python -m pytest -m ansys tests/ansys/test_multibody_ansys.py

CompCore v0.37.0 의 픽스처 셋(「동역학_*」)과 나머지 칸 열 전부(④ ~ ⑬ — M-4b 의 ④ ⑤ ⑥ ⑦ ⑪ ⑫,
M-4c 의 ⑥ 「구동 둘」 · ⑧ · ⑨ · ⑩ · ⑬)를 솔버 `ansys` 로 네 단계 그대로 풀고(모델링 · 솔브는
Windows 의 Mechanical · MAPDL, 추출은 Exudyn 과 같은 `extract.py`) 두 잣대로 본다. 파트끼리
이은 고정 · 원통 · 구면은 부싱 픽스처의 부싱을 조인트로 바꿔 푼다.

- **손셈**(`tests/fixtures/doe/README-조건픽스처.md`, `tests/multibody/test_exudyn.py` ·
  `test_mechanism_items.py` 와 같은 판정): 진자 주기 1 %, 크랭크 피스톤 자리 0.1 % · 모터 토크
  되풀이 1 % · 일률 1 %, 회전체 반력 1 %, 나머지 칸 열은 `measure_*` 그대로 1 % — ⑩ 의 구동
  토크만 MAPDL 의 HHT-α 가 정속 회전에 남기는 몫(`_hht_drag`)에 1 % 로 견준다.
- **Exudyn**: 같은 덱(`mechanism.json`)을 Exudyn 으로 풀어 이력 곡선이 5 % 안이다(가장 큰
  |Exudyn| 에 견줌 — 0 인 곡선은 기구 크기의 바닥에 견준다, `curve_gaps`). 하나로 정해지지 않는
  반력 성분(중복 구속)과 출발 · 구동 표의 꺾인 점 뒤 40 걸음은 뺀다 — 두 적분기가 계단
  가속도에 서로 다르게 출렁이는 구간이다(탐색 9장). 0 s 줄은 MAPDL 이 풀지 않아(반력 ·
  가속도 모름, null) 빠진다. 자리 구동은 꺾인 점 뒤 150 걸음(`POSITION_CURVE_STEPS`), 가속도
  구동은 처음 60 걸음을 뺀다. 가속도의 바닥에는 중력의 크기를 둔다(M-4c — 등속 피스톤).

**실측**(2026-12-18, 2025 R2 Student): 진자 주기 +0.0176 % · +0.0178 %, 크랭크 피스톤
6.2e-5 % · 토크 되풀이 0.0001 %, 회전체 M 0.076 % · F 0.0025 %. Exudyn 대비 가장 큰 차이는
진자 1.77 %(각가속도 — HHT-α 의 진폭 감쇠, 주기당 약 0.3 %, 3 s 에 0.9 · 1.4 %), 크랭크
0.47 %, 회전체 0.54 %. M-4b 의 나머지 칸은 손셈과 0.16 % 안(원통 낙하 0.155 %), Exudyn 과
2.95 % 안(바디외력 — 진폭 감쇠)이다. M-4c 의 다섯은 손셈과 0.87 % 안(⑨ 의 x(t) — MAPDL 은
처음 가속도를 0 으로 두고 출발한다), Exudyn 과 3.75 % 안(⑨ 의 가속도 — 같은 까닭)이다. 숫자 ·
음성 대조는 ADR 0017 의 「M-4b」 · 「M-4c」. 한 점이 짓기 약 1 분 · 풀기 1~3.5 분(Windows
디스크)이고 서른넷이 한 시간 남짓이다. 라이선스가 하나라 xdist 로 돌리지 않는다.
Exudyn(1.14.6)이 없으면 까닭을 적고 건너뛴다 — 대조가 이 시험의 뜻이다.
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
from tests.multibody import test_mechanism_items as items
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
#: 자리 구동(회전각)의 꺾인 점 뒤 두 솔버 곡선을 견주지 않는 걸음 수. 빠르기가 계단으로 뛰어
#: 가속도가 충격(회전각 진자 2.2e4 rad/s²)이고, 두 적분기가 그 울림을 다르게 줄인다 — 손셈이
#: 빼는 100 걸음(`checks.POSITION_SETTLE_STEPS`) 뒤에도 Exudyn 의 각가속도가 1.2e-3 rad/s²
#: (MAPDL 6e-6, 5 ms 마다 1/2.75 로 준다 — M-4b 실측)라 ω² 바닥의 47 % 다. 150 걸음이면 둘 다
#: 1e-7 rad/s² 아래다.
POSITION_CURVE_STEPS = 150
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


def _solve(
    workdir: Path,
    folder: str,
    point: int,
    view: dict[str, Any],
    edit: Callable[[Path], None] | None = None,
) -> Solved:
    """네 단계를 그대로 돌린다 — `edit` 은 모델링이 쓴 입력 파일을 풀기 전에 고친다(음성
    대조만 쓴다)."""
    shutil.copy(DOE / folder / "points" / f"p{point:04d}.step", workdir / "input.step")
    (workdir / TOPOLOGY_NAME).write_text(
        json.dumps(view, ensure_ascii=False), encoding="utf-8"
    )
    spec = parse_spec(SPEC)
    (workdir / "spec.json").write_text(spec.model_dump_json(indent=2), encoding="utf-8")
    runner = _executor()
    summaries: dict[str, dict[str, Any]] = {}
    for stage in STAGES:
        done = runner.run(StageContext(stage=stage, spec=SPEC, workdir=workdir))
        summaries[stage] = done.summary
        if stage == "modeling" and edit is not None:
            edit(workdir)
    return Solved(workdir, summaries)


_SOLVED: dict[tuple[str, int, str | None, str], Solved] = {}
_EXUDYN: dict[tuple[str, int], dict[str, Any]] = {}


@pytest.fixture(scope="module")
def solved(tmp_path_factory: pytest.TempPathFactory) -> Callable[..., Solved]:
    """픽스처 점 하나를 Mechanical 로 한 번만 푼다 — 판정 여럿이 같은 풀이를 읽는다. 케이스가
    여럿인 점은 `case` 로 사슬 하나를 고르고, `change` 는 음성 대조(틀리게 읽은 점 파일),
    `edit` 은 음성 대조(모델링이 쓴 입력 파일을 풀기 전에 고친다)다."""

    def get(
        folder: str,
        point: int = 1,
        *,
        case: str | None = None,
        change: Callable[[dict[str, Any]], None] | None = None,
        edit: Callable[[Path], None] | None = None,
        tag: str = "",
    ) -> Solved:
        key = (folder, point, case, tag)
        if key not in _SOLVED:
            view = items._view(folder, case) if case is not None else _view(folder, point)
            if change is not None:
                change(view)
            made = tmp_path_factory.mktemp(f"mbm-{folder}-p{point}{tag}")
            _SOLVED[key] = _solve(_folder(made), folder, point, view, edit)
        return _SOLVED[key]

    return get


def _run(done: Solved | items.Run) -> items.Run:
    """Mechanical 풀이 → 손셈 판정(`test_mechanism_items` 의 `measure_*`)이 읽는 꼴. **0 s 줄은
    뺀다** — MAPDL 은 0 s 를 풀지 않아 반력 · 구동 토크 · 가속도가 null 이다(자리 · 속도는
    처음 상태라 빼도 판정이 같다)."""
    count = len(done.result["time"])

    def cut(value: Any) -> Any:
        if isinstance(value, list) and len(value) == count:
            return value[1:]
        if isinstance(value, dict):
            return {key: cut(one) for key, one in value.items()}
        return value

    result = {**done.result, "time": done.result["time"][1:]}
    result["histories"] = [cut(one) for one in done.result["histories"]]
    arrays = {
        key: (value[1:] if np.ndim(value) and len(value) == count else value)
        for key, value in done.arrays.items()
    }
    return items.Run(done.deck, arrays, done.meta, result)


def _exudyn(done: Solved) -> dict[str, Any]:
    """같은 덱을 Exudyn 으로 — 이력(SI · 우리 부호)."""
    key = (str(done.workdir), 0)
    if key not in _EXUDYN:
        _EXUDYN[key], _meta = exudyn_adapter.solve(done.deck)
    return _EXUDYN[key]


def _sizes(deck: dict[str, Any], theirs: dict[str, Any], keep: np.ndarray) -> dict[str, float]:
    """갈래(열쇠의 끝 이름 — `force` · `moment` · `velocity` …)마다 기구 전체의 크기 — 가장 큰
    |Exudyn| 과 걸린 바디 하중. 0 인 곡선은 두 솔버 다 셈 찌꺼기라 이 크기에 견준다
    (`curve_gaps`). 힘과 모멘트, 병진과 회전은 기구의 길이 L 로 서로 바닥을 준다 — L 은 조인트
    원점과 이은 파트 무게중심 사이와 파트의 회전 반경 √(I/m) 가운데 가장 긴 것. 실측:

    - 진자의 피벗 모멘트는 두 솔버 다 0(1e-15 · 1e-21 N·m, M-5) — 모멘트 ≥ 힘 x L.
    - 정속으로 도는 파트의 각가속도는 0(울림 찌꺼기, 회전각 진자, M-4b) — 각 ≥ 병진 / L
      (구심 가속도 / 팔 = ω²).
    - 외부 토크만 받는 막대(무게중심이 축 위, M-4b)는 반력 모멘트가 셈 찌꺼기(1.6e-28 ·
      2.2e-19 N·m)이고 반력 힘 · 무게중심 가속도는 CAD 의 무게중심이 축에서 3.2e-19 m 벗어난
      몫(1e-17 N · 6e-17 m/s² — 토크를 기울이면 Mechanical 4e-17 N 대 Exudyn 5e-18 N) —
      모멘트 ≥ 걸린 토크, 힘 ≥ 모멘트 / L, 병진 ≥ 각 x L.
    - 자리 구동으로 등속으로 미는 피스톤(M-4c)은 가속도가 0 이라 두 솔버 다 셈 찌꺼기
      (Exudyn 3.2e-9 · Mechanical 1.1e-10 m/s²)다 — 중력이 걸린 기구의 가속도 크기는 g 다
      (구동 힘이 무게를 받는다): 가속도 ≥ |g|. 바닥만 올리므로 앞선 판정의 차이는 줄기만
      한다.
    """
    sizes: dict[str, float] = {}
    for key, values in theirs.items():
        if key == "time":
            continue
        kind = key.rsplit(".", 1)[-1]
        found = float(np.max(np.abs(np.asarray(values, dtype=float)[keep])))
        sizes[kind] = max(sizes.get(kind, 0.0), found)
    for load in deck.get("body_loads") or []:
        peak = max((abs(float(pair[1])) for pair in load.get("table") or []), default=1.0)
        size = float(np.linalg.norm(load["vector"])) * peak
        for kind in ("moment", "effort") if load["kind"] == "torque" else ("force",):
            sizes[kind] = max(sizes.get(kind, 0.0), size)
    gravity = (deck.get("gravity") or {}).get("vector") or [0.0, 0.0, 0.0]
    sizes["acceleration"] = max(
        sizes.get("acceleration", 0.0), float(np.linalg.norm(np.asarray(gravity, dtype=float)))
    )
    length = _length(deck)
    if length <= 0:
        return sizes
    for kind in ("moment", "effort"):
        sizes[kind] = max(sizes.get(kind, 0.0), sizes.get("force", 0.0) * length)
    sizes["force"] = max(sizes.get("force", 0.0), sizes.get("moment", 0.0) / length)
    for kind in ("velocity", "acceleration"):
        turn = f"angular_{kind}"
        sizes[turn] = max(sizes.get(turn, 0.0), sizes.get(kind, 0.0) / length)
        sizes[kind] = max(sizes.get(kind, 0.0), sizes[turn] * length)
    return sizes


def _length(deck: dict[str, Any]) -> float:
    """기구의 길이(m) — 조인트 원점과 이은 파트 무게중심 사이, 파트의 회전 반경
    √(가장 큰 대각 관성 / 질량) 가운데 가장 긴 것."""
    centers = {one["name"]: np.asarray(one["center"], dtype=float) for one in deck["bodies"]}
    arms = [
        float(np.linalg.norm(np.asarray(joint["origin"], dtype=float) - centers[name]))
        for joint in deck["joints"]
        for name in (joint["base"], joint["action"])
        if name in centers
    ]
    radii = [
        (max(float(one) for one in body["inertia"][:3]) / float(body["mass"])) ** 0.5
        for body in deck["bodies"]
        if float(body["mass"]) > 0
    ]
    return max([*arms, *radii], default=0.0)


def _cuts(deck: dict[str, Any]) -> list[tuple[float, int]]:
    """견주지 않는 구간 — (꺾인 시각, 그 뒤 걸음 수). 출발 · 구동 표 · 바디 하중 표의 꺾인
    점 뒤 `SETTLE_STEPS`, 자리 구동(회전각)은 `POSITION_CURVE_STEPS`(빠르기가 튀어 충격이
    울린다), 가속도 구동은 `FIRST_STEPS`(README — 처음 가속도의 충격)."""
    cuts: list[tuple[float, int]] = [(0.0, SETTLE_STEPS)]
    for driver in deck["drivers"]:
        if deck_io.positional(driver):
            steps = POSITION_CURVE_STEPS
        elif deck_io.ORDER[str(driver["kind"])] == 2:
            steps = items.FIRST_STEPS
        else:
            steps = SETTLE_STEPS
        cuts += [(at, steps) for at in deck_io.breaks(driver)]
    for load in deck.get("body_loads") or []:
        cuts += [(at, SETTLE_STEPS) for at in deck_io.breaks(load)]
    return cuts


def curve_gaps(
    deck: dict[str, Any], ours: dict[str, Any], theirs: dict[str, Any]
) -> dict[str, float]:
    """이력 열쇠마다 두 솔버의 가장 큰 차이 / 가장 큰 |Exudyn|(%) — 0 s · 꺾인 점 뒤
    (`_cuts`) · 하나로 정해지지 않는 반력 성분은 뺀다. **0 인 곡선**은 같은 갈래의 기구 크기 x
    `ZERO_FLOOR` 를 바닥으로 견준다(`_sizes`) — 0 이어야 할 성분이 Mechanical 에서도 0 인지(그
    크기의 0.005 % 안)를 본다."""
    time = np.asarray(ours["time"], dtype=float)
    step = float(deck["time"]["step"])
    keep = np.ones(time.size, dtype=bool)
    for at, steps in _cuts(deck):
        keep &= ~((time >= at - 1e-12) & (time <= at + steps * step + 1e-12))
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
    """솔버 · 적분 · 걸음 · 0 s 줄 — 픽스처마다 같다."""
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
    # 0 s 줄: 자리 · 속도는 처음 상태(처음 속도가 있는 파트는 넣은 값 — 따로 본다), 반력 ·
    # 가속도는 모름(null). 구동이 걸린 반력 성분은 늘 0 이다(값은 구동 이력에, Exudyn 과 같다).
    moving = {one["name"] for one in done.deck["bodies"] if any(one.get("velocity") or [])}
    for history in result["histories"]:
        if history["type"] == "joint_reaction":
            driven = set(history.get("driven_by") or {})
            for part in ("force", "moment"):
                for axis in "xyz":
                    first = history[part][axis][0]
                    if f"{part}.{axis}" in driven:
                        assert first == 0.0
                    else:
                        assert first is None
        elif history["type"] == "driver_effort":
            assert history["value"][0] is None
        else:
            assert all(history["displacement"][axis][0] == 0.0 for axis in "xyz")
            if history["body"] not in moving:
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


# --- M-4b: 나머지 칸(고정 · 구면 · 원통, 회전각 · 각가속도, 바디 외력 · 외부 토크) ----
#
# 손셈 판정은 Exudyn 시험(`test_mechanism_items`)의 `measure_*` 그대로다 — README 「나머지 칸
# 열」 의 숫자, 1 %. 0 s 줄은 MAPDL 이 풀지 않아 뺀다(`_run`).


def _within(found: dict[str, float], names: tuple[str, ...] | None = None) -> None:
    for name in names or tuple(found):
        assert found[name] < items.LIMIT, (name, found)


def test_고정_외팔을_Mechanical_로_풀면_반력이_손셈과_1퍼센트_안이다(
    solved: Callable[..., Solved],
) -> None:
    """④ — 고정은 모두 묶은 General(MPC184)로 짓는다(Mechanical 의 Fixed 는 반력 요소가 없다,
    `ansys_map.MECHANICAL_TYPES`). 반력은 조인트 좌표계(x' = Y · y' = Z · z' = X) 성분이다."""
    done = solved("동역학_고정외팔")
    _common(done)
    _within(items.measure_fixed(_run(done)))
    checks = done.result["checks"]
    assert (checks["dof"], checks["redundant"], checks["released"]) == (0, 0, [])
    assert done.result["warnings"] == []
    _assert_close_to_exudyn(done)


def test_구면_진자를_Mechanical_로_풀면_손셈_주기로_흔들리고_모멘트가_없다(
    solved: Callable[..., Solved],
) -> None:
    """⑤ — 구면(MPC184 KEYOPT(1) 15)은 모멘트를 지지 않는다(SMISC 4..6 이 0)."""
    done = solved("동역학_구면진자")
    _common(done)
    run = _run(done)
    found = items.measure_spherical(run)
    _within(found, ("주기", "한 주기 평균 F_y"))
    assert found["무게중심 X(mm)"] < 1e-6, found
    moment = items._vector(run.history("joint_reaction", "볼")["moment"])
    assert float(np.max(np.abs(moment))) < 1e-9
    assert done.result["checks"]["power_balance_pct"] < items.LIMIT
    _assert_close_to_exudyn(done)


def test_회전각_구동을_Mechanical_로_풀면_처음_자세에서_잰_각을_따르고_토크가_손셈이다(
    solved: Callable[..., Solved],
) -> None:
    """⑦ — 회전각 구동은 Joint Load 「Rotation」(`dj,all,rotz,%표%`) — 각은 처음 자세에서 잰다.
    0 s · 1 s 의 꺾임 뒤 0.1 s 는 충격이라 손셈과 견주지 않는다(README), Exudyn 곡선과는 0.15 s
    (`POSITION_CURVE_STEPS`)."""
    done = solved("동역학_회전각진자")
    _common(done)
    run = _run(done)
    _within(items.measure_angle(run))
    reaction = run.history("joint_reaction", "피벗")
    assert reaction["driven_by"] == {"moment.z": "올림각"}
    assert not any(reaction["moment"]["z"])
    # 바디가 돈 각 = 덱의 구동 자리(값 x 배율) — 처음 자세에서 잰 각이다.
    turn = np.asarray(done.arrays["body.0.rotation"], dtype=float).reshape(-1, 3, 3)
    angle = np.arctan2(turn[:, 1, 0], turn[:, 0, 0])
    driver = done.deck["drivers"][0]
    hand = np.array([deck_io.drive(driver, float(one))[0] for one in done.arrays["time"]])
    assert float(np.max(np.abs(angle - hand))) < 1e-6
    assert done.result["checks"]["power_balance_pct"] < items.LIMIT
    _assert_close_to_exudyn(done)


def test_원통을_Mechanical_로_각가속도로_돌리며_떨어뜨리면_손셈과_1퍼센트_안이다(
    solved: Callable[..., Solved],
) -> None:
    """⑥ 「돌리며 떨어뜨리기」 — 원통(MPC184 KEYOPT(1) 11, Z 가 회전 · 미끄럼 축)에 각가속도
    구동(DOF RotationZ 를 골라야 `dj,all,dmgz` 가 적힌다). 평면 안 힘은 바닥에 선 틀 성분,
    평면 안 모멘트는 action 쪽 점(떨어진 몸통의 조인트 점) 둘레라 0 이다(Q1). 각가속도의 처음
    60 걸음은 견주지 않는다(README · 설계 5.3)."""
    done = solved("동역학_원통구동둘", case="돌리며 떨어뜨리기")
    _common(done)
    run = _run(done)
    found = items.measure_drop(run)
    _within(found, ("돌림 토크", "평면 안 힘", "평면 안 모멘트(m e g 에 견줌)", "떨어진 자리"))
    assert found["z' 힘(N)"] < 1e-9, found
    reaction = run.history("joint_reaction", "원통")
    assert reaction["driven_by"] == {"moment.z": "돌림"}
    checks = done.result["checks"]
    assert (checks["dof"], checks["redundant"], checks["released"]) == (1, 0, [])
    assert checks["power_balance_pct"] < items.LIMIT
    _assert_close_to_exudyn(done)


def test_원통의_모멘트를_base_쪽_점으로_옮기면_평면_안_모멘트가_어긋난다(
    solved: Callable[..., Solved],
) -> None:
    """**음성 대조(Q1)** — MPC184 가 잰 모멘트를 M-5 처럼 base 쪽 점(바닥에 선 조인트 원점)
    둘레로 옮기면(M_p0 = M_p1 + (p1 - p0) x F, p1 - p0 = (0, 0, 떨어진 거리)) 떨어진 거리 x
    힘만큼 어긋난다 — 판정이 두 점을 가른다."""
    run = _run(solved("동역학_원통구동둘", case="돌리며 떨어뜨리기"))
    reaction = run.history("joint_reaction", "원통")
    force = items._vector(reaction["force"])
    drop = items._moved(run.history("body_motion", "몸통"))[:, 1]  # z' = 전역 Y
    moment = reaction["moment"]
    moved = {
        "x": (np.asarray(moment["x"]) - drop * force[:, 1]).tolist(),
        "y": (np.asarray(moment["y"]) + drop * force[:, 0]).tolist(),
        "z": moment["z"],
    }
    reaction["moment"] = moved
    assert items.measure_drop(run)["평면 안 모멘트(m e g 에 견줌)"] > items.LIMIT


def test_바디_외력을_Mechanical_로_풀면_공간에_고정된_방향으로_0_에서_180도_사이로_흔든다(
    solved: Callable[..., Solved],
) -> None:
    """⑪ — Remote Force(전역 성분 표, 거는 점은 강체에 이은 원격 점)는 따라 돌지 않는다: 가장
    큰 각이 180° 다(따라 돌면 넘어서 계속 빨라진다 — Exudyn 의 음성 대조)."""
    done = solved("동역학_바디외력")
    _common(done)
    _within(items.measure_body_force(_run(done)))
    assert done.result["checks"]["power_balance_pct"] < items.LIMIT
    _assert_close_to_exudyn(done)


def test_외부_토크를_Mechanical_로_풀면_좌표계_성분의_방향으로_막대를_돌린다(
    solved: Callable[..., Solved],
) -> None:
    """⑫ — Moment(전역 성분 표). 무게중심이 축 위라 반력은 0 이다."""
    done = solved("동역학_외부토크")
    _common(done)
    found = items.measure_torque(_run(done))
    _within(found, ("ω = α t", "θ(1)"))
    assert found["반력 F(N)"] < 1e-6 and found["반력 M(N·mm)"] < 1e-6, found
    assert done.result["checks"]["power_balance_pct"] < items.LIMIT
    _assert_close_to_exudyn(done)


def test_외부_토크는_큰_회전에서도_공간에_고정된_방향이다(
    solved: Callable[..., Solved],
) -> None:
    """**follower 실측** — 토크 좌표계의 x' 를 Z 와 X 사이(45°)로 기울이면 Z 몫이 막대를 돌리고
    X 몫은 회전 조인트가 받는다. 공간에 고정된 토크(계약)면 반력 모멘트가 -X 몫 그대로이고,
    파트를 따라 돌면 X 몫이 막대와 함께 XY 면에서 돌아 반력 모멘트 Y 가 생긴다(θ(1) = 5.2 rad
    라 한 바퀴 가까이 돈다). 외부토크 픽스처는 토크 축이 회전축이라 이것을 가르지 못한다.
    실측(M-4b): X 몫 -1.41421 ~ -1.41422 N·mm, Y 는 시간에 비례해 1 s 에 0.00163 N·mm(X 몫의
    0.115 %) — X 몫 x α_f ω Δt(HHT-α 가 걸음 안의 α_f 자리에서 평형을 세운 몫)와 같다."""
    tilt = 0.5**0.5

    def tilted(view: dict[str, Any]) -> None:
        for row in view["coordinate_systems"]:
            if row["name"] == "토크축":
                row.update(x=[tilt, 0.0, tilt], y=[0.0, 1.0, 0.0], z=[-tilt, 0.0, tilt])

    done = solved("동역학_외부토크", change=tilted, tag="-tilted")
    assert done.deck["body_loads"][0]["vector"] == pytest.approx(
        [0.002 * tilt, 0, 0.002 * tilt]
    )
    _common(done)
    run = _run(done)
    angle, _spin = items._turned(run)
    assert abs(float(angle[-1]) / (7.35104 * tilt) - 1) * 100 < items.LIMIT
    moment = items._vector(run.history("joint_reaction", "피벗")["moment"])  # N·mm
    held = 2.0 * tilt
    assert float(np.max(np.abs(moment[:, 0] + held))) < items.LIMIT / 100 * held, moment
    assert float(np.max(np.abs(moment[:, 1]))) < items.LIMIT / 100 * held, moment
    _assert_close_to_exudyn(done)


def test_외부_토크의_방향을_전역으로_읽으면_Mechanical_도_돌리지_못한다(
    solved: Callable[..., Solved],
) -> None:
    """**음성 대조** — 토크 좌표계를 전역 축으로 바꾼 점 파일(방향 (1, 0, 0) 이 전역 X)이면
    회전 조인트가 그 토크를 받아 낸다."""

    def global_axis(view: dict[str, Any]) -> None:
        for row in view["coordinate_systems"]:
            if row["name"] == "토크축":
                row.update(x=[1.0, 0.0, 0.0], y=[0.0, 1.0, 0.0], z=[0.0, 0.0, 1.0])

    done = solved("동역학_외부토크", change=global_axis, tag="-global")
    assert done.deck["body_loads"][0]["vector"] == pytest.approx([0.002, 0.0, 0.0])
    assert items.measure_torque(_run(done))["θ(1)"] > items.LIMIT


def test_고리_속_고정은_releases_규칙으로_풀어_짓고_Mechanical_이_푼다(
    solved: Callable[..., Solved],
) -> None:
    """진자에 피벗과 같은 자리의 고정 「용접」 을 더하면 중복 구속 5 — 덱 차례로 피벗의 다섯
    성분을 다 풀어(General, 묶는 자유도 없음) 고정이 막대를 다 받는다. 반력은 정적 평형
    (무게 · 그 모멘트)이고 막대는 처음 자리에 선다."""

    def welded(view: dict[str, Any]) -> None:
        conditions = view["conditions"]
        conditions["joints"].append(
            {"name": "용접", "type": "fixed", "base": "ground", "action": "막대", "cs": "피벗"}
        )
        conditions["analysis"].update(end_time=0.5, output_count=100)

    done = solved("동역학_진자", change=welded, tag="-welded")
    checks = done.result["checks"]
    assert (checks["dof"], checks["redundant"]) == (0, 5)
    assert checks["released"] == [
        {
            "joint": "피벗",
            "components": ["force.x", "force.y", "force.z", "moment.x", "moment.y"],
        }
    ]
    body = done.deck["bodies"][0]
    weight = body["mass"] * np.asarray(done.deck["gravity"]["vector"])
    lever = np.asarray(body["center"]) - np.asarray(done.deck["joints"][1]["origin"])
    force = done.arrays["joint.1.force"][1:]
    moment = done.arrays["joint.1.moment"][1:]
    size = float(np.linalg.norm(weight))
    assert float(np.max(np.abs(force + weight))) < 1e-6 * size
    assert float(np.max(np.abs(moment + np.cross(lever, weight)))) < 1e-6 * size
    # 다 푼 피벗(묶는 자유도 없는 General)은 힘을 지지 않는다 — MAPDL 의 셈 찌꺼기 7e-32 N.
    assert float(np.max(np.abs(done.arrays["joint.0.force"][1:]))) < 1e-12 * size
    moved = done.arrays["body.0.position"] - done.arrays["body.0.position"][0]
    assert float(np.max(np.abs(moved))) < 1e-9
    _assert_close_to_exudyn(done)


# --- M-4c: 나머지 칸(미끄럼 구동 셋 · 구동 둘, 스프링-댐퍼 · 부싱, 처음 속도) ------------
#
# 손셈 판정은 M-4b 처럼 `measure_*` 그대로다(README, 1 %). 꺾인 점 뒤 0.1 s 와 가속도 구동의
# 처음 60 걸음은 README 대로 뺀다.


@pytest.mark.parametrize("case", ["가속도", "속도", "변위"])
def test_미끄럼_구동_셋을_Mechanical_로_풀면_힘이_m_a_더하기_g_다(
    solved: Callable[..., Solved], case: str
) -> None:
    """⑧ — 미끄럼 구동은 Joint Load 「Acceleration · Velocity · Displacement」(`dj,all,accx` ·
    `velx` · `ux` — 미끄럼 조인트의 축은 Mechanical 의 X = 우리 z')다. 구동 힘은 -SMISC 1
    (내보내기 힘 단위 N — Q8)이고 부호 · 크기가 손셈이다. 속도 · 가속도 구동은 정지에서
    출발한다(Q3 — `deck.drive` 와 같다, 실측)."""
    done = solved("동역학_연직피스톤", case=case)
    _common(done)
    run = _run(done)
    _within(items.measure_piston(run, case))
    reaction = run.history("joint_reaction", "미끄럼")
    assert reaction["driven_by"] == {"force.z": "구동"}
    push = run.history("driver_effort", "구동")
    assert (push["quantity"], push["unit"], push["undetermined"]) == ("force", "N", False)
    checks = done.result["checks"]
    assert (checks["dof"], checks["redundant"], checks["released"]) == (0, 0, [])
    assert checks["power_balance_pct"] < items.LIMIT
    _assert_close_to_exudyn(done)


def test_원통에_구동_둘을_Mechanical_로_걸면_토크_힘_반력이_손셈과_1퍼센트_안이다(
    solved: Callable[..., Solved],
) -> None:
    """⑥ 「구동 둘」 — 원통 하나에 회전(각속도 `omgz`, DOF RotationZ)과 미끄럼(속도 `velz`,
    DOF ZDisplacement)을 따로 건다. 원통은 DOF 를 고르지 않으면 `dj` 줄을 쓰지 않는다(실측).
    돌림 토크는 -SMISC 6, 올림 힘은 -SMISC 3(원통의 미끄럼 축은 Mechanical 의 Z)이다."""
    done = solved("동역학_원통구동둘", case="구동 둘")
    _common(done)
    run = _run(done)
    _within(items.measure_two_drivers(run))
    reaction = run.history("joint_reaction", "원통")
    assert reaction["driven_by"] == {"moment.z": "돌림", "force.z": "올림"}
    assert not any(reaction["force"]["z"]) and not any(reaction["moment"]["z"])
    push = run.history("driver_effort", "올림")
    assert (push["quantity"], push["unit"]) == ("force", "N")
    assert run.history("driver_effort", "돌림")["quantity"] == "torque"
    checks = done.result["checks"]
    assert (checks["dof"], checks["redundant"], checks["released"]) == (0, 0, [])
    assert checks["power_balance_pct"] < items.LIMIT
    _assert_close_to_exudyn(done)


def test_스프링_예하중을_Mechanical_로_풀면_처음부터_밀고_정적_길이가_45_mm_다(
    solved: Callable[..., Solved],
) -> None:
    """⑨ — COMBIN14(KEYOPT(3) 0) 하나, 두 끝은 파트에 이은 원격 점이다. 예하중은 Preload
    「Length」 로 준다: COMBIN14 의 탄성 힘은 k(L - ILEN)(당김 +, 실측)이라 ILEN = L0 + P/k 면
    정적 길이가 L0 + P/k = 45 mm 다(Q6 — 부호가 거꾸로면 35 mm, 아래 음성 대조). 힘 이력은
    SMISC 1 + c dL/dt(운동에서 잰 빠르기 — COMBIN14 의 NMISC 2 는 HHT-α 의 α_f 자리
    빠르기다). x(t) 는 0.87 % 로 1 % 에 가깝다 — MAPDL 은 처음 가속도를 0 으로 두고 출발해 첫
    걸음에 (1 - gamma)Δt a0 만큼 빠르기를 잃는다(0.001 s 에 24.69 대 Exudyn 30.6 mm/s)."""
    done = solved("동역학_스프링예하중")
    _common(done)
    _within(items.measure_spring(_run(done)))
    assert done.deck["force_elements"][0]["free_length"] == pytest.approx(0.04)
    assert done.result["warnings"] == []
    assert done.result["checks"]["power_balance_pct"] < items.LIMIT
    _assert_close_to_exudyn(done)


def test_스프링_예하중을_당김으로_읽으면_Mechanical_도_35_mm_로_간다(
    solved: Callable[..., Solved],
) -> None:
    """**음성 대조(Q6)** — 예하중을 당김 +(Exudyn · COMBIN14 의 힘 부호)로 읽은 점 파일(-2 N)
    이면 ILEN = L0 - P/k 라 두 끝을 당겨 35 mm 로 간다 — 판정이 부호를 가른다."""

    def pulled(view: dict[str, Any]) -> None:
        for row in view["conditions"]["force_elements"]:
            row["preload"] = -row["preload"]

    run = _run(solved("동역학_스프링예하중", change=pulled, tag="-pulled"))
    moved = items._moved(run.history("body_motion", "블록"))[:, 0]
    assert 40.0 + float(moved[-1]) == pytest.approx(35.0, abs=0.05)
    assert items.measure_spring(run)["정적 길이 45 mm"] > items.LIMIT


def test_강성_없는_스프링의_예하중은_Mechanical_에서도_두_끝을_밀어낸다(
    solved: Callable[..., Solved],
) -> None:
    """k = 0 이면 자유 길이로 예하중을 줄 수 없어 Preload 「Load」 로 준다 — COMBIN14 의
    IFORCE 는 당김 + 라 IFORCE = -P(`ansys_map.SPRING_LOAD_SIGN`, 실측). 감쇠만 남은 블록은
    x(t) = (P/c)(t - τ(1 - e^(-t/τ))), τ = m/c 로 밀려난다(실측 0.5 s 에 194.898 대 손셈
    194.976 mm — 처음 가속도 0 으로 출발한 몫 (1 - gamma)Δt a0 τ = 0.078 mm)."""

    def loose(view: dict[str, Any]) -> None:
        for row in view["conditions"]["force_elements"]:
            row["stiffness"] = 0.0

    done = solved("동역학_스프링예하중", change=loose, tag="-load")
    run = _run(done)
    element = done.deck["force_elements"][0]
    push, damping = float(element["preload"]), float(element["damping"])
    late = float(done.deck["bodies"][0]["mass"]) / damping
    t = run.time
    hand = push / damping * (t - late * (1 - np.exp(-t / late))) * 1000.0
    moved = items._moved(run.history("body_motion", "블록"))[:, 0]
    assert items._error(moved, hand, float(hand[-1])) < items.LIMIT
    assert done.result["checks"]["power_balance_pct"] < items.LIMIT
    _assert_close_to_exudyn(done)


def _hht_drag(done: Solved) -> float:
    """정속으로 도는 기구에 HHT-α 가 남기는 구동 토크(N·mm) — 평형을 걸음 안의 α_f 자리에서
    세워 원심력 m ω² r 이 α_f Δt ω 만큼 뒤진 쪽을 향한다: τ = α_f Δt ω³ Σ m r²(r 은 파트
    무게중심과 구동 조인트 축 사이, 정속 구간의 풀이 평균)."""
    deck = done.deck
    driver = deck["drivers"][0]
    joint = next(one for one in deck["joints"] if one["name"] == driver["joint"])
    origin = np.asarray(joint["origin"], dtype=float)
    axis = np.asarray(joint["axes"][2], dtype=float)
    time = np.asarray(done.arrays["time"], dtype=float)
    steady = time >= 1.0
    spin = deck_io.drive(driver, float(time[-1]))[1]
    total = 0.0
    for index, body in enumerate(deck["bodies"]):
        place = np.asarray(done.arrays[f"body.{index}.position"], dtype=float)[steady] - origin
        across = place - np.outer(place @ axis, axis)
        total += float(body["mass"]) * float(np.mean(np.einsum("ij,ij->i", across, across)))
    step = float(deck["time"]["step"])
    return ansys_map.integration().alpha_f * step * spin**3 * total * 1000.0


def test_도는_팔_위의_부싱을_Mechanical_로_풀면_원심력만큼_늘고_접선으로_끌리지_않는다(
    solved: Callable[..., Solved],
) -> None:
    """⑩ — 부싱은 다 푼 General(MPC184, `secjoint,rdof`)에 TB,JOIN 의 STIFF · DAMP(21 아래
    삼각, 회전 성분은 도 당 — 실측)로 짓는다. 행렬은 base 를 따라 도는 부싱 틀에서 걸리고
    감쇠는 객관이다(사용자 결정 U1 — 정속에서 Mechanical 의 감쇠 힘 SMISC 49 · 50 이 7.9e-6 ·
    3.1e-9 N, 내장 감쇠라면 0.00886 N). 힘 이력은 탄성 SMISC 43..48 + 운동에서 셈한 감쇠다.

    구동 토크는 README 의 문턱(내장 감쇠가 남기는 0.0036 N·mm 의 1/100)에 견주지 못한다 —
    정속으로 도는 기구는 HHT-α 때문에 α_f Δt ω³ Σ m r² = 0.0313 N·mm 를 진다(`_hht_drag`,
    M-4b 의 기운 토크와 같은 몫). 그 값에 1 % 로 견준다 — 내장 감쇠의 0.0036 N·mm 가 얹히면
    11.5 % 다."""
    done = solved("동역학_부싱")
    _common(done)
    found = items.measure_bushing(_run(done))
    assert found["반지름 늘음"] < items.LIMIT, found
    assert found["접선 늘음(mm)"] < items.BUILTIN_LAG / 100, found
    drag = _hht_drag(done)
    assert abs(found["구동 토크(N·mm)"] / drag - 1) * 100 < items.LIMIT, (found, drag)
    assert done.result["warnings"] == []
    assert done.result["checks"]["power_balance_pct"] < items.LIMIT
    _assert_close_to_exudyn(done)


def test_처음_속도를_Mechanical_에_투영해_넣으면_손셈_진폭과_주기로_흔들린다(
    solved: Callable[..., Solved],
) -> None:
    """⑬ — Mechanical 에는 처음 속도의 투영이 없다. Exudyn 과 같은 투영(운동 에너지가 가장
    작은 쪽, `ansys_map.project_velocities`)을 질량 절점의 `ic`(UX..UZ mm/s · ROTX..ROTZ
    rad/s, 절점 좌표계)로 하중 덩이 첫머리에 넣는다. 0 s 줄의 ω* · 빠르기는 넣은 값이고
    반력은 모름(null)이다."""
    done = solved("동역학_처음속도진자")
    _common(done)
    _within(items.measure_initial(_run(done)), ("θ_max", "주기"))
    motion = done.history("body_motion")
    assert abs(motion["angular_velocity"]["z"][0] / 3.92445 - 1) * 100 < items.LIMIT
    assert abs(motion["velocity"]["x"][0] / 357.696 - 1) * 100 < items.LIMIT
    assert done.history("joint_reaction")["force"]["y"][0] is None
    assert done.meta["initial_velocities_projected"] is True
    checks = done.result["checks"]
    assert checks["initial_velocity"] == {"projected": True, "changed": ["막대"]}
    assert any(
        one.startswith("처음 속도가 조인트와 맞지 않아") for one in done.result["warnings"]
    )
    assert checks["power_balance_pct"] < items.LIMIT
    _assert_close_to_exudyn(done)


def _unprojected(workdir: Path) -> None:
    """모델링이 쓴 처음 속도(`ic`)를 투영하지 않은 준 값으로 바꾼다 — 바디의 처음 속도(전역)를
    절점 좌표계로 돌리고 각속도는 0(Mechanical 의 Initial Velocity 「Velocity」 가 쓰는 꼴)."""
    deck = deck_io.load(workdir)
    saved = ansys_map.load_map(workdir)
    wanted: dict[tuple[int, str], float] = {}
    for body, record in zip(deck["bodies"], saved["bodies"], strict=True):
        turn = np.asarray(record["rotation"], dtype=float).reshape(3, 3)
        given = np.asarray(body.get("velocity") or [0.0] * 3, dtype=float) * 1000.0
        values = [*(turn.T @ given), 0.0, 0.0, 0.0]
        for label, value in zip(
            ("ux", "uy", "uz", "rotx", "roty", "rotz"), values, strict=True
        ):
            wanted[(int(record["node"]), label)] = float(value)
    dat = workdir / "model.dat"
    # 바이트로 읽고 쓴다 — 글 모드는 Mechanical 이 쓴 줄 끝(CRLF)을 바꾼다.
    lines = dat.read_bytes().decode("latin-1").splitlines(keepends=True)
    changed = 0
    for index, line in enumerate(lines):
        parts = line.strip().split(",")
        if parts[0].lower() != "ic" or len(parts) < 3:
            continue
        key = (int(parts[1]), parts[2].lower())
        ending = line[len(line.rstrip("\r\n")) :]
        lines[index] = f"ic,{parts[1]},{parts[2]},,{wanted[key]:.15g}{ending}"
        changed += 1
    assert changed == len(wanted), changed
    dat.write_bytes("".join(lines).encode("latin-1"))


def test_처음_속도를_투영하지_않고_넣으면_Mechanical_도_첫_걸음들의_반력이_튄다(
    solved: Callable[..., Solved],
) -> None:
    """**음성 대조** — 모델링이 쓴 `ic` 를 준 속도 그대로(+X 500 mm/s, 각속도 0)로 바꿔 풀면 첫
    걸음들이 그것을 충격으로 없앤다: 피벗 반력이 0.05 s 안에 무게의 100 배쯤(실측 376 N)으로
    튀고 각속도가 출렁인다(6.65 · 2.54 · 4.49 rad/s). 투영해 넣으면 3.5 N 이다. 0.1 s 뒤는 두
    풀이가 같다 — 충격이 하는 일도 같은 질량 계량의 투영이다."""
    raw = _run(solved("동역학_처음속도진자", edit=_unprojected, tag="-raw"))
    projected = _run(solved("동역학_처음속도진자"))
    first = raw.time <= 0.05
    weight = 3.47583

    def peak(run: items.Run) -> float:
        force = items._vector(run.history("joint_reaction", "피벗")["force"])
        return float(np.max(np.linalg.norm(force[first], axis=1)))

    assert peak(raw) > 10 * weight
    assert peak(projected) < 1.1 * weight
    spin = items._vector(raw.history("body_motion", "막대")["angular_velocity"])[:, 2]
    assert float(np.max(np.abs(spin[first] - 3.92445))) > 0.1 * 3.92445
    assert items.measure_initial(raw)["θ_max"] < items.LIMIT


# --- 파트끼리 이은 조인트(M-4b 의 열린 것) -------------------------------------------------


@pytest.mark.parametrize(("kind", "dof"), [("fixed", 0), ("cylindrical", 2), ("spherical", 3)])
def test_파트끼리_이은_조인트를_Mechanical_로_풀면_도는_팔의_틀에서_원심력을_받는다(
    solved: Callable[..., Solved], kind: str, dof: int
) -> None:
    """파트끼리 이은 고정 · 원통 · 구면 — 나머지 칸 열의 조인트는 모두 바닥에 잇는다(M-4b 의
    열린 것). 부싱 픽스처의 부싱을 같은 자리 · 같은 틀의 조인트(base 팔 → action 추)로 바꾼다.
    팔이 8 rad/s 로 돌면(0.5 s 까지 올림) 추를 붙든 조인트의 반력은 base(팔) 틀 성분으로
    x' = -m ω² R(안쪽으로 당김)이고 나머지는 0 이다 — 추의 무게중심이 조인트 점 위라 모멘트도
    0 이다. 출발 표가 꺾인 0.5 s 뒤 0.1 s 까지는 손셈과 견주지 않는다."""

    def joined(view: dict[str, Any]) -> None:
        conditions = view["conditions"]
        (element,) = conditions["force_elements"]
        conditions["force_elements"] = []
        conditions["joints"].append(
            {
                "name": "잇기",
                "type": kind,
                "base": element["base"],
                "action": element["action"],
                "cs": element["cs"],
            }
        )
        conditions["histories"].append(
            {"type": "joint_reaction", "joint": "잇기", "driver": "", "body": "", "at": ""}
        )

    done = solved("동역학_부싱", change=joined, tag=f"-{kind}")
    _common(done)
    checks = done.result["checks"]
    assert (checks["dof"], checks["redundant"], checks["released"]) == (dof, 0, [])
    deck = done.deck
    assert [one["kind"] for one in deck["joints"]] == ["revolute", kind]
    bob = next(one for one in deck["bodies"] if one["name"] == "추")
    center = np.asarray(bob["center"], dtype=float)
    arm = float(np.hypot(center[0], center[1]))  # 회전축은 원점을 지나는 Z
    spin = deck_io.drive(deck["drivers"][0], float(deck["time"]["end"]))[1]
    pull = float(bob["mass"]) * spin**2 * arm
    time = np.asarray(done.arrays["time"], dtype=float)
    steady = time >= 0.6
    force = np.asarray(done.arrays["joint.1.force"], dtype=float)[steady]
    moment = np.asarray(done.arrays["joint.1.moment"], dtype=float)[steady]
    assert items._error(force, [-pull, 0.0, 0.0], pull) < items.LIMIT, force
    reaction = done.history("joint_reaction")
    assert reaction["force"]["x"][-1] == pytest.approx(force[-1, 0], rel=1e-5)
    assert float(np.max(np.abs(moment))) < items.LIMIT / 100 * pull * arm, moment
    assert checks["power_balance_pct"] < items.LIMIT
    _assert_close_to_exudyn(done)


# --- action 이 바닥인 조인트 ----------------------------------------------------------------


@pytest.mark.parametrize(("folder", "case", "measure"), items.SWAPPED, ids=items.SWAPPED_IDS)
def test_action_이_바닥인_조인트를_Mechanical_로_풀면_손셈과_1퍼센트_안이다(
    solved: Callable[..., Solved],
    folder: str,
    case: str | None,
    measure: Callable[[items.Run], dict[str, float]],
) -> None:
    """Mechanical 은 바닥을 Reference 쪽으로만 짓는다 — 바닥 → 파트로 짓고 입력 파일의 요소
    줄에서 두 절점을 바꾼다(`en,4,,5` → `en,4,5,`). 그러면 MPC184 의 I 절점(반력의 틀)이 base
    파트라 반력 · 구동의 뜻이 계약 그대로다. 판정은 픽스처의 손셈이다(`items.turned_back`)."""
    done = solved(folder, case=case, change=items.swapped, tag="-swapped")
    _common(done)
    assert {one["action"] for one in done.deck["joints"]} == {"ground"}
    found = measure(_run(items.turned_back(done.deck, done.arrays, done.meta)))
    checked = {key: value for key, value in found.items() if "(mm)" not in key}
    assert max(checked.values()) < items.LIMIT, found
    power = done.result["checks"]["power_balance_pct"]
    assert power is None or power < items.LIMIT
    _assert_close_to_exudyn(done)


def test_중복_구속이_있는_기구도_action_을_바닥에_둘_수_있다(
    solved: Callable[..., Solved],
) -> None:
    """크랭크의 바닥 조인트 둘(회전 · 미끄럼)을 바꾼다 — 피스톤 자리 · 모터 토크의 되풀이는
    그대로이고 구동 토크의 부호만 뒤집힌다."""
    done = solved("동역학_슬라이더크랭크", change=items.swapped, tag="-swapped")
    _common(done)
    piston = _place(done.history("body_motion"))[:, 0]
    hand = _piston(CRANK_RADIUS[1], _crank_angle(done.time))
    assert float(np.max(np.abs(piston - hand) / hand) * 100) < 0.1
    assert done.result["checks"]["power_balance_pct"] < items.LIMIT
    _assert_close_to_exudyn(done)


# --- 파트끼리 이은 미끄럼 --------------------------------------------------------------------


def _railed(axes: dict[str, list[float]], extra: Callable[[dict[str, Any]], None]) -> Any:
    """부싱 픽스처의 부싱을 미끄럼 조인트(base 팔 → action 추)로 바꾼다 — 틀은 `axes`."""

    def change(view: dict[str, Any]) -> None:
        conditions = view["conditions"]
        (element,) = conditions["force_elements"]
        conditions["force_elements"] = []
        frame = next(one for one in view["coordinate_systems"] if one["name"] == element["cs"])
        view["coordinate_systems"].append({**frame, "name": "레일", **axes})
        conditions["joints"].append(
            {
                "name": "잇기",
                "type": "translational",
                "base": element["base"],
                "action": element["action"],
                "cs": "레일",
            }
        )
        conditions["histories"].append(
            {"type": "joint_reaction", "joint": "잇기", "driver": "", "body": "", "at": ""}
        )
        conditions["analysis"].update(end_time=1.0, output_count=200)
        extra(conditions)

    return change


#: 팔이 뻗은 방향(반지름 바깥) — 픽스처의 30°.
OUT = [0.866025, 0.5, 0.0]
AROUND = [-0.5, 0.866025, 0.0]


def _bob(done: Solved) -> tuple[float, float, np.ndarray]:
    """(추의 질량 kg, 처음 반지름 m, 정속 구간)."""
    bob = next(one for one in done.deck["bodies"] if one["name"] == "추")
    time = np.asarray(done.arrays["time"], dtype=float)
    return float(bob["mass"]), float(np.hypot(*bob["center"][:2])), time >= 0.6


def test_파트끼리_이은_미끄럼을_Mechanical_로_풀면_도는_팔_위에서_미끄러져_떨어진다(
    solved: Callable[..., Solved],
) -> None:
    """미끄럼 축을 회전축(Z)과 나란히 두고 중력을 -Z 로 건다 — 추는 팔을 따라 8 rad/s 로 돌며
    g t²/2 만큼 떨어진다. 조인트는 원심력(x' = -m ω² R)만 지고 축 힘 · 모멘트는 0 이다(모멘트는
    추 쪽 조인트 점 = 추의 무게중심 둘레라 미끄러진 거리와 상관없다)."""

    def fall(conditions: dict[str, Any]) -> None:
        conditions["loads"].append(
            {
                "name": "중력",
                "type": "standard_earth_gravity",
                "on": "",
                "cs": "global",
                "magnitude": None,
                "unit": "",
                "direction": [0, 0, -1],
            }
        )

    change = _railed({"x": OUT, "y": AROUND, "z": [0.0, 0.0, 1.0]}, fall)
    done = solved("동역학_부싱", change=change, tag="-rail-free")
    _common(done)
    checks = done.result["checks"]
    assert (checks["dof"], checks["redundant"], checks["released"]) == (1, 0, [])
    mass, arm, steady = _bob(done)
    time = np.asarray(done.arrays["time"], dtype=float)
    pull = mass * 64.0 * arm
    force = np.asarray(done.arrays["joint.1.force"], dtype=float)[steady]
    moment = np.asarray(done.arrays["joint.1.moment"], dtype=float)[steady]
    assert items._error(force, [-pull, 0.0, 0.0], pull) < items.LIMIT, force
    assert float(np.max(np.abs(moment))) < items.LIMIT / 100 * pull * arm, moment
    drop = np.asarray(done.arrays["body.1.position"], dtype=float)[:, 2]
    fallen = 9.80665 * time**2 / 2
    assert items._error(drop - drop[0], -fallen, float(fallen[-1])) < items.LIMIT
    assert checks["power_balance_pct"] < items.LIMIT
    _assert_close_to_exudyn(done)


def test_도는_팔_위의_미끄럼_구동을_Mechanical_로_풀면_코리올리_힘과_팔_토크가_손셈이다(
    solved: Callable[..., Solved],
) -> None:
    """미끄럼 축을 반지름 바깥으로 두고 추를 50 mm/s 로 민다(0.5 s 경사, 팔은 8 rad/s). 경사
    뒤 r = R + v (t - 0.25): 구동 힘 = -m r ω², 접선 반력 y' = 2 m v ω, 팔 토크 = 2 m r v ω +
    HHT-α 가 정속 회전에 남기는 α_f Δt ω³ Σ m r²(`_hht_drag`)."""

    def push(conditions: dict[str, Any]) -> None:
        conditions["drivers"].append(
            {
                "name": "밀기",
                "joint": "잇기",
                "kind": "velocity",
                "value": 50.0,
                "unit": "mm/s",
                "time_table": [[0, 0], [0.5, 1]],
            }
        )
        conditions["histories"].append(
            {"type": "driver_effort", "joint": "", "driver": "밀기", "body": "", "at": ""}
        )

    change = _railed({"x": [0.0, 0.0, -1.0], "y": AROUND, "z": OUT}, push)
    done = solved("동역학_부싱", change=change, tag="-rail-driven")
    _common(done)
    checks = done.result["checks"]
    assert (checks["dof"], checks["redundant"], checks["released"]) == (0, 0, [])
    found = measure_rail(done)
    assert max(found.values()) < items.LIMIT, found
    assert checks["power_balance_pct"] < items.LIMIT
    _assert_close_to_exudyn(done)


def measure_rail(done: Solved) -> dict[str, float]:
    mass, arm, steady = _bob(done)
    time = np.asarray(done.arrays["time"], dtype=float)[steady]
    radius = arm + 0.05 * (time - 0.25)
    pull = mass * 64.0 * radius
    side = 2 * mass * 0.05 * 8.0
    bar = next(one for one in done.deck["bodies"] if one["name"] == "팔")
    inertia = mass * radius**2 + float(bar["mass"]) * float(np.hypot(*bar["center"][:2])) ** 2
    drag = ansys_map.integration().alpha_f * float(done.deck["time"]["step"]) * 512.0 * inertia
    torque = side * radius + drag
    force = np.asarray(done.arrays["joint.1.force"], dtype=float)[steady]
    moment = np.asarray(done.arrays["joint.1.moment"], dtype=float)[steady]
    effort = [np.asarray(done.arrays[f"driver.{k}.effort"], float)[steady] for k in (0, 1)]
    return {
        "미는 힘": items._error(effort[1], -pull, float(pull[-1])),
        "접선 반력": items._error(force[:, 1], side, side),
        "나머지 반력(원심력에 견줌)": items._error(force[:, [0, 2]], 0.0, float(pull[-1])),
        "모멘트": items._error(moment, 0.0, float(pull[-1]) * arm),
        "팔 토크": items._error(effort[0], torque, float(torque[-1])),
    }
