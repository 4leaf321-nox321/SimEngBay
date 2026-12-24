"""구조 해석의 Ansys 길 — **강체 면의 하중 · 강체끼리의 본딩 · 랜덤 진동의 선응력**(v0.48.0).
기본으로는 안 돈다(`-m ansys`, 도는 법은 `test_pipeline` 머리말).

- 강체 면의 힘 · 압력은 원격 힘으로, 모멘트는 그대로 건다(`mechanical.build._make_load`).
  면에 바로 걸면 `UnderDefined` 다(실측 2026-10-04). 판정은 외팔보 손셈이다: 「조건_측면가진」
  의 알루미늄 기둥(10 x 10 x 80)을 위 끝에서 잡고 아래의 강체 받침판에 건다.
- 강체끼리의 본딩은 고정 조인트다 — 받침판 아래에 강체 블록을 하나 더 붙인 형상
  (`fixtures/step/column_plate_block.step`)으로, 하중이 조인트를 지나는지(손셈)와 두 강체의
  질량이 함께 흔들리는지(보 유한요소 손셈)를 본다.
- 랜덤 진동의 선응력은 정적 → 선응력 모달 → PSD 의 덱 셋이다 — CalculiX 의 같은 문제와 견준다.
"""

from __future__ import annotations

import json
import math
import os
import shutil
from pathlib import Path
from typing import Any

import numpy as np
import pytest

from app.core import executors
from app.core.spec import parse_spec
from app.core.stages import STAGES, StageContext, StageFailure

pytestmark = pytest.mark.ansys

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"
SIDE_SHAKE = FIXTURES / "doe" / "조건_측면가진" / "points"
RANDOM = FIXTURES / "doe" / "조건_랜덤진동" / "points"
STACK = FIXTURES / "step" / "column_plate_block.step"
#: 기둥(알루미늄) — 폭 · 길이(mm).
WIDTH, LENGTH = 10.0, 80.0


def _executor() -> executors.Executor:
    name = os.environ.get("ANSYS_TEST_EXECUTOR", "local")
    python = os.environ.get("ANSYS_TEST_PYTHON")
    return executors.resolve(name, python=Path(python) if python else None)


def _solve(
    made: Path, step: Path, payload: dict[str, Any], spec: dict[str, Any]
) -> tuple[dict[str, Any], dict[str, Any]]:
    """(결과, 단계 요약) — Ansys 가 쓸 수 있는 폴더에서 네 단계를 돈다."""
    base = os.environ.get("ANSYS_TEST_WORK_DIR")
    work = Path(base) / made.name if base else made
    shutil.rmtree(work, ignore_errors=True)
    work.mkdir(parents=True)
    shutil.copy(step, work / "input.step")
    (work / "topology.json").write_text(json.dumps(payload, ensure_ascii=False), "utf-8")
    parse_spec(spec)
    (work / "spec.json").write_text(json.dumps(spec), encoding="utf-8")
    runner = _executor()
    summary: dict[str, Any] = {}
    for stage in STAGES:
        summary.update(runner.run(StageContext(stage=stage, spec=spec, workdir=work)).summary)
    return json.loads((work / "result.json").read_text(encoding="utf-8")), summary


def _load(name: str, kind: str, on: str, size: float, unit: str, way: Any) -> dict[str, Any]:
    return {
        "name": name,
        "type": kind,
        "on": on,
        "cs": "global",
        "magnitude": size,
        "unit": unit,
        "direction": way,
        "preload": None,
    }


def _hanging(analysis: str, loaded: str) -> dict[str, Any]:
    """기둥 위 끝을 잡고 받침판을 강체로 — 하중은 `loaded` 면에(정적). 측정점은 기둥 아래
    모서리 (5, 5, 10)."""
    payload: dict[str, Any] = json.loads((SIDE_SHAKE / "p0001.json").read_text("utf-8"))
    conditions = payload["conditions"]
    conditions["analysis"] = (
        {"type": "static", "large_deflection": False}
        if analysis == "static"
        else {"type": "modal", "modes": 6, "prestressed": False}
    )
    conditions["constraints"][0]["on"] = "기둥 끝"
    conditions["body_settings"] = [{"name": "받침판", "behavior": "rigid"}]
    conditions["loads"] = (
        [
            _load("옆 힘", "force", loaded, FORCE, "N", [1, 0, 0]),
            _load("모멘트", "moment", loaded, MOMENT, "N mm", [1, 0, 0]),
            _load("누름", "pressure", loaded, PRESSURE, "MPa", "normal"),
        ]
        if analysis == "static"
        else []
    )
    payload["regions"]["측정점"] = [{"point": [5.0, 5.0, 10.0], "body": "기둥"}]
    return payload


def _stacked(payload: dict[str, Any], *, tied: bool) -> dict[str, Any]:
    """받침판 아래에 강체 블록(40 x 40 x 20, 강)을 하나 더 — `tied` 면 본딩을 CAD 가 걸고,
    아니면 접촉을 하나도 안 적는다(자동 접촉이 잇는다)."""
    conditions = payload["conditions"]
    payload["bodies"].append(
        {
            "name": "블록",
            "step_product": "body_3",
            "volume": 32000.0,
            "kind": "solid",
            "area": 6400.0,
            "centroid": [0.0, 0.0, -10.0],
            "bbox": [[-20.0, -20.0, -20.0], [20.0, 20.0, 0.0]],
        }
    )
    face = {"area": 1600.0, "body": "블록"}
    payload["regions"]["블록 바닥"] = [
        {**face, "centroid": [0.0, 0.0, -20.0], "normal": [0.0, 0.0, -1.0]}
    ]
    payload["regions"]["블록 위"] = [
        {**face, "centroid": [0.0, 0.0, 0.0], "normal": [0.0, 0.0, 1.0]}
    ]
    # 이 형상의 받침판 윗면은 기둥 자리로 나누지 않은 한 면이다.
    payload["regions"]["접합 판쪽"][0]["area"] = 6400.0
    conditions["body_settings"].append({"name": "블록", "behavior": "rigid"})
    steel = next(one for one in conditions["materials"] if "받침판" in one["apply_to"])
    steel["apply_to"].append("블록")
    if tied:
        conditions["contacts"].append(
            {
                **conditions["contacts"][0],
                "name": "판-블록",
                "source": "블록 위",
                "target": "바닥",
            }
        )
    else:
        conditions["contacts"] = []
    return payload


FORCE, MOMENT, PRESSURE = 10.0, 1000.0, 0.1


def _hand(modulus: float, poisson: float, arm: float, area: float) -> np.ndarray:
    """측정점의 변위(mm) — 위 끝을 잡은 외팔보(전단 포함). 힘은 기둥 아래 끝에서 `arm` 아래."""
    inertia = WIDTH**4 / 12
    bend = modulus * inertia
    shear = modulus / (2 * (1 + poisson)) * WIDTH**2 * 5 / 6
    side = (
        FORCE * LENGTH**3 / (3 * bend)
        + FORCE * arm * LENGTH**2 / (2 * bend)
        + FORCE * LENGTH / shear
    )
    # 아래 끝의 회전 — 힘은 -Y, 모멘트는 +X 둘레.
    about_y = -(FORCE * LENGTH**2 / 2 + FORCE * arm * LENGTH) / bend
    about_x = MOMENT * LENGTH / bend
    lift = PRESSURE * area * LENGTH / (modulus * WIDTH**2)
    return np.array([side, MOMENT * LENGTH**2 / (2 * bend), lift + 5 * about_x - 5 * about_y])


def _aluminium(payload: dict[str, Any]) -> tuple[float, float]:
    row = next(one for one in payload["conditions"]["materials"] if "기둥" in one["apply_to"])
    modulus = next(
        one["points"][0]["value_si"]
        for one in row["payload"]["declared_properties"]
        if one["item"] == "탄성계수"
    )
    return modulus / 1e6, float(row["payload"]["poisson_ratio"])


STATIC = {"recipe": "static", "solver": "ansys", "mesh": {"element_size_mm": 2.5}}


@pytest.mark.parametrize(("blocks", "arm", "area"), [(1, 10.0, 6400.0), (2, 30.0, 1600.0)])
def test_강체_면의_힘_압력_모멘트는_원격_힘으로_걸려_외팔보_손셈과_맞는다(
    tmp_path: Path, blocks: int, arm: float, area: float
) -> None:
    """블록이 둘이면 하중이 강체끼리의 본딩(고정 조인트)을 지나 기둥에 간다."""
    payload = _hanging("static", "바닥" if blocks == 1 else "블록 바닥")
    step = SIDE_SHAKE / "p0001.step"
    if blocks == 2:
        payload, step = _stacked(payload, tied=True), STACK
    hand = _hand(*_aluminium(payload), arm, area)
    result, summary = _solve(tmp_path / f"rigid-load-{blocks}", step, payload, STATIC)
    spot = next(one for one in result["probes"] if one["name"] == "측정점")
    assert spot["vector"] == pytest.approx(hand.tolist(), rel=0.02), summary
    reaction = result["reactions"]["기둥 끝"]
    assert reaction == pytest.approx([-FORCE, 0.0, -PRESSURE * area], rel=1e-3, abs=1e-2)
    if blocks == 2:
        assert "rigid_tie:판-블록" in summary["constrained_regions"]


def _bent(modulus: float, poisson: float, force: float, moment: float) -> np.ndarray:
    """큰 휨의 손셈 — 위 끝을 잡고 매달린 막대의 축을 잘게 따라간다. 힘(+X, 방향 고정)은 아래
    끝에서 강체 10 mm 를 더 간 점에, 모멘트(Y 둘레)는 어디 걸어도 같다. 측정점 (5, 5, 10) 의
    변위(mm)."""
    count = 2000
    size = LENGTH / count
    bend = modulus * WIDTH**4 / 12
    shear = force * LENGTH / (modulus / (2 * (1 + poisson)) * WIDTH**2 * 5 / 6)
    height = -(np.arange(count) + 0.5) * size  # 처음 모양 — 되풀이하며 고친다
    applied = -LENGTH - 10.0
    x = z = end = 0.0
    for _ in range(200):
        turn = np.cumsum((moment + (applied - height) * force) / bend * size)
        x = float(np.sum(-np.sin(turn)) * size)
        z = float(np.sum(-np.cos(turn)) * size)
        height = np.cumsum(-np.cos(turn)) * size
        end = float(turn[-1])
        applied = z - 10.0 * math.cos(end)
    return np.array([x + 5 * (math.cos(end) - 1) + shear, 0.0, z + LENGTH - 5 * math.sin(end)])


@pytest.mark.parametrize(
    ("kind", "force", "moment"), [("force", 3000.0, 0.0), ("moment", 0.0, 2.0e5)]
)
def test_큰_변형에서도_강체_면의_힘은_방향을_지키고_모멘트는_줄지_않는다(
    tmp_path: Path, kind: str, force: float, moment: float
) -> None:
    payload = _hanging("static", "바닥")
    conditions = payload["conditions"]
    conditions["analysis"]["large_deflection"] = True
    conditions["loads"] = [
        _load("힘", "force", "바닥", force, "N", [1, 0, 0])
        if kind == "force"
        else _load("모멘트", "moment", "바닥", moment, "N mm", [0, 1, 0])
    ]
    hand = _bent(*_aluminium(payload), force, moment)
    step = SIDE_SHAKE / "p0001.step"
    result, summary = _solve(tmp_path / f"rigid-large-{kind}", step, payload, STATIC)
    assert summary["large_deflection"] is True
    spot = next(one for one in result["probes"] if one["name"] == "측정점")
    size = float(np.linalg.norm(hand))
    assert np.max(np.abs(np.asarray(spot["vector"]) - hand)) < 0.02 * size, (spot, hand)


def _beam_with_rigid_end(
    modulus: float, density: float, blocks: list[tuple[float, float, float]]
) -> float:
    """첫 굽힘 고유진동수(Hz) — 위 끝을 잡은 보(3 차 요소 20 개) + 아래 끝의 강체들
    (질량 t, 무게중심이 끝에서 떨어진 거리 mm, 무게중심 둘레 관성 t·mm²)."""
    count = 20
    size = LENGTH / count
    bend = modulus * WIDTH**4 / 12 / size**3
    line = density * WIDTH**2 * size / 420
    stiff = bend * np.array(
        [
            [12, 6 * size, -12, 6 * size],
            [6 * size, 4 * size**2, -6 * size, 2 * size**2],
            [-12, -6 * size, 12, -6 * size],
            [6 * size, 2 * size**2, -6 * size, 4 * size**2],
        ]
    )
    mass = line * np.array(
        [
            [156, 22 * size, 54, -13 * size],
            [22 * size, 4 * size**2, 13 * size, -3 * size**2],
            [54, 13 * size, 156, -22 * size],
            [-13 * size, -3 * size**2, -22 * size, 4 * size**2],
        ]
    )
    k, m = np.zeros((2 * count + 2,) * 2), np.zeros((2 * count + 2,) * 2)
    for one in range(count):
        at = slice(2 * one, 2 * one + 4)
        k[at, at] += stiff
        m[at, at] += mass
    for weight, apart, inertia in blocks:
        m[-2:, -2:] += [
            [weight, weight * apart],
            [weight * apart, weight * apart**2 + inertia],
        ]
    values = np.linalg.eigvals(np.linalg.solve(m[2:, 2:], k[2:, 2:])).real
    return math.sqrt(float(np.min(values))) / (2 * math.pi)


def test_맞닿은_강체끼리는_접촉을_안_적어도_한_덩이로_흔들린다(tmp_path: Path) -> None:
    """접촉을 하나도 안 적으면 Mechanical 의 자동 접촉이 잇는다 — 강체끼리의 것은 고정 조인트로
    바꾼다(`_orient_contacts`). 블록이 떨어졌으면 0 Hz 모드가 여섯 나오고, 질량이 빠졌으면
    진동수가 높다."""
    payload = _stacked(_hanging("modal", ""), tied=False)
    spec = {**STATIC, "recipe": "modal", "modes": 6}
    result, summary = _solve(tmp_path / "rigid-auto", STACK, payload, spec)
    assert result["rigid_body_modes"] == 0, summary
    modulus, _ = _aluminium(payload)
    density = {
        name: one["payload"]["density"] * 1e-12
        for one in payload["conditions"]["materials"]
        for name in one["apply_to"]
    }
    plate, block = density["받침판"] * 64000.0, density["블록"] * 32000.0
    hand = _beam_with_rigid_end(
        modulus,
        density["기둥"],
        [
            (plate, 5.0, plate * (80.0**2 + 10.0**2) / 12),
            (block, 20.0, block * (40.0**2 + 20.0**2) / 12),
        ],
    )
    assert result["modes"][0]["frequency_hz"] == pytest.approx(hand, rel=0.02)


def test_강체끼리의_마찰_접촉은_그대로_막는다(tmp_path: Path) -> None:
    payload = _stacked(_hanging("static", "블록 바닥"), tied=True)
    payload["conditions"]["contacts"][-1].update(type="frictional", friction=0.2)
    with pytest.raises(StageFailure, match="본딩만"):
        _solve(tmp_path / "rigid-friction", STACK, payload, STATIC)


#: CalculiX 로 푼 같은 문제(2026-12-25, 요소 5 mm · 모드 6) — 축 힘 N → (1 차 Hz, 기둥 끝
#: 가속도 1σ g, 1σ 변위 mm). 힘이 없으면 1,263.42 Hz · 36.721 g · 0.0058046 mm.
CALCULIX = {5000.0: (1386.97, 36.4984, 0.00479294), -5000.0: (1121.46, 36.9362, 0.00739911)}


@pytest.mark.parametrize("force", [5000.0, -5000.0], ids=["pull", "push"])
def test_랜덤_진동의_선응력을_Mechanical_로_풀면_CalculiX_와_같다(
    tmp_path: Path, force: float
) -> None:
    """기둥 끝을 축 방향으로 5 kN 당기면(누르면) 굽힘 공진이 1,263 → 1,387(1,121) Hz 로 옮기고
    1σ 변위가 준다(는다)."""
    payload = json.loads((RANDOM / "p0001.json").read_text("utf-8"))
    conditions = payload["conditions"]
    conditions["analysis"]["prestressed"] = True
    way = [0, 0, math.copysign(1, force)]
    conditions["loads"].append(_load("축 힘", "force", "기둥 끝", abs(force), "N", way))
    spec = {**STATIC, "recipe": "random", "mesh": {"element_size_mm": 5}, "modes": 6}
    made = tmp_path / f"random-pre-{force:g}"
    result, summary = _solve(made, RANDOM / "p0001.step", payload, spec)
    assert summary["prestressed"] is True
    first, shaken, moved = CALCULIX[force]
    tip = next(one for one in result["probes"] if one["name"] == "측정점")
    assert result["modes"][0]["frequency_hz"] == pytest.approx(first, rel=0.01)
    assert tip["value"] == pytest.approx(shaken, rel=0.01)
    assert tip["displacement_1sigma_mm"] == pytest.approx(moved, rel=0.01)


# --- 강체 파트 여럿에 걸친 원격 변위 --------------------------------------------------------

DUMBBELL = FIXTURES / "step" / "bar_two_blocks.step"


def _dumbbell(turn: float | None, location: str) -> dict[str, Any]:
    """막대(80 x 10 x 10)의 두 끝에 강체 블록(20 mm)을 붙이고, 두 블록의 바닥(한 그룹)을 원격
    변위 하나로 잡는다 — Z 둘레만 `turn` 도(없으면 자유), 나머지는 0."""
    payload: dict[str, Any] = json.loads((SIDE_SHAKE / "p0001.json").read_text("utf-8"))
    conditions = payload["conditions"]
    payload["bodies"] = [
        {
            "name": name,
            "step_product": f"body_{at}",
            "volume": size[0] * size[1] * size[2],
            "kind": "solid",
            "area": 2 * (size[0] * size[1] + size[1] * size[2] + size[2] * size[0]),
            "centroid": [x, 0.0, 0.0],
            "bbox": [
                [x - size[0] / 2, -size[1] / 2, -size[2] / 2],
                [x + size[0] / 2, size[1] / 2, size[2] / 2],
            ],
        }
        for at, (name, x, size) in enumerate(
            [
                ("막대", 0.0, (80.0, 10.0, 10.0)),
                ("왼쪽", -50.0, (20.0, 20.0, 20.0)),
                ("오른쪽", 50.0, (20.0, 20.0, 20.0)),
            ],
            start=1,
        )
    ]

    def face(body: str, spot: list[float], area: float, normal: list[float]) -> dict[str, Any]:
        return {"centroid": spot, "area": area, "normal": normal, "body": body}

    regions: dict[str, Any] = {
        "두 바닥": [
            face("왼쪽", [-50.0, 0.0, -10.0], 400.0, [0.0, 0.0, -1.0]),
            face("오른쪽", [50.0, 0.0, -10.0], 400.0, [0.0, 0.0, -1.0]),
        ],
        "막대 옆": [face("막대", [0.0, 5.0, 0.0], 800.0, [0.0, 1.0, 0.0])],
        "오른쪽 옆": [face("오른쪽", [50.0, 10.0, 0.0], 400.0, [0.0, 1.0, 0.0])],
        "오른 끝": [{"point": [40.0, 5.0, 5.0], "body": "막대"}],
        "왼 끝": [{"point": [-40.0, 5.0, 5.0], "body": "막대"}],
    }
    glue = []
    for name, way in (("왼쪽", -1.0), ("오른쪽", 1.0)):
        regions[f"막대-{name}"] = [face("막대", [40 * way, 0.0, 0.0], 100.0, [way, 0.0, 0.0])]
        regions[f"{name}-막대"] = [face(name, [40 * way, 0.0, 0.0], 400.0, [-way, 0.0, 0.0])]
        glue.append(
            {
                **conditions["contacts"][0],
                "name": f"{name} 붙임",
                "source": f"막대-{name}",
                "target": f"{name}-막대",
            }
        )
    payload["regions"] = regions
    conditions["contacts"] = glue
    frame = {
        "name": "가운데",
        "source": "conditions",
        "origin": [0.0, 0.0, -10.0],
        "x": [1.0, 0.0, 0.0],
        "y": [0.0, 1.0, 0.0],
        "z": [0.0, 0.0, 1.0],
    }
    payload["coordinate_systems"] = [frame]
    conditions["coordinate_systems"] = []
    by_body = {name: one for one in conditions["materials"] for name in one["apply_to"]}
    by_body["기둥"]["apply_to"], by_body["받침판"]["apply_to"] = ["막대"], ["왼쪽", "오른쪽"]
    conditions["body_settings"] = [
        {"name": name, "behavior": "rigid"} for name in ("왼쪽", "오른쪽")
    ]
    conditions["analysis"] = {"type": "static", "large_deflection": turn is not None}
    held = {
        **conditions["constraints"][0],
        "name": "함께",
        "type": "remote_displacement",
        "on": "두 바닥",
        "cs": "가운데" if location == "cs_origin" else "global",
        "location": location,
        "behavior": "rigid",
        **dict.fromkeys(("x", "y", "z", "rx", "ry"), 0.0),
        "rz": turn,
    }
    conditions["constraints"], conditions["loads"] = [held], []
    return payload


def test_강체_둘에_걸친_원격_변위의_회전은_두_강체를_함께_돌린다(tmp_path: Path) -> None:
    """원격점(그룹 중심 = 원점) 하나를 축으로 5 도 — 막대는 휘지 않고 통째로 돈다. 파트마다 제
    중심으로 돌면 두 끝이 제자리에 남고 막대가 S 자로 휜다."""
    payload = _dumbbell(5.0, "centroid")
    result, summary = _solve(tmp_path / "rigid-together-turn", DUMBBELL, payload, STATIC)
    cos, sin = math.cos(math.radians(5)), math.sin(math.radians(5))
    for name, x in (("오른 끝", 40.0), ("왼 끝", -40.0)):
        spot = next(one for one in result["probes"] if one["name"] == name)
        hand = [x * cos - 5 * sin - x, x * sin + 5 * cos - 5, 0.0]
        assert spot["vector"] == pytest.approx(hand, abs=0.01 * 40 * sin), (spot, summary)


def test_강체_둘에_걸친_자유_회전은_원격점_하나를_축으로_함께_돈다(tmp_path: Path) -> None:
    """좌표계 원점에 세운 원격점의 Z 회전만 자유 — 오른쪽 블록만 옆으로 밀면 막대에 깐 탄성
    지지(1 N/mm³)가 버틴다. 함께 돌면 θ = 50 F / (k w L³/12). 파트마다 돌면 두 끝이 다르다."""
    payload = _dumbbell(None, "cs_origin")
    conditions = payload["conditions"]
    conditions["constraints"].append(
        {
            **conditions["constraints"][0],
            "name": "바닥 스프링",
            "type": "elastic_support",
            "on": "막대 옆",
            "cs": "global",
            "location": "centroid",
            **dict.fromkeys(("x", "y", "z", "rx", "ry", "rz")),
            "stiffness": 1.0,
        }
    )
    conditions["loads"] = [_load("옆 힘", "force", "오른쪽 옆", 100.0, "N", [0, 1, 0])]
    result, summary = _solve(tmp_path / "rigid-together-free", DUMBBELL, payload, STATIC)
    angle = 100.0 * 50.0 / (1.0 * 10.0 * 80.0**3 / 12)
    moved = {one["name"]: one["vector"][1] for one in result["probes"]}
    assert moved["오른 끝"] == pytest.approx(40 * angle, rel=0.02), (moved, summary)
    assert moved["왼 끝"] == pytest.approx(-40 * angle, rel=0.02), (moved, summary)
