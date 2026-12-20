"""**진짜 Ansys 로 도는 시험.** 기본으로는 안 돈다(`-m ansys`).

    ANSYS_TEST_EXECUTOR=windows-bridge \
      ANSYS_TEST_PYTHON=/mnt/c/simengbay/venv/Scripts/python.exe \
      ANSYS_TEST_WORK_DIR=/mnt/c/simengbay/pytest \
      .venv/bin/python -m pytest -m ansys

**`SIMULATION_EXECUTOR` 이 아니라 전용 이름을 쓴다.** `tests/conftest.py` 가 그 값을 `fake` 로
못 박기 때문이다(시험이 개발 `.env` 를 따라가면 안 된다) — 같은 이름을 쓰면 이 시험들이
조용히 가짜 실행기로 돌고, **가짜 결과를 진짜로 읽어** 통과하거나 엉뚱하게 실패한다(실측).

여기서 보는 것은 **로드맵의 리스크 1 · 3**이다 — CAD 플랫폼(build123d/OpenCascade)이 낸 STEP 이
임포트되고 면 순회 · 메시 · `.dat` 까지 가는가, 그리고 그 결과를 솔버와 DPF 가 받아 주는가.
형상은 `tests/fixtures/step/` 에 있고 AutoJigGenerator 와 같은 도구로 만들었다.

**실측(2026-09-20, 2025 R2 Student · Windows)**: 판 100x60x5 — 절점 836 · 1차 탄성 2583.1 Hz,
L 브래킷 — 절점 1,976 · 3315.2 Hz. 둘 다 강체 모드 6개.
"""

from __future__ import annotations

import json
import math
import os
import shutil
import time
from pathlib import Path
from typing import Any

import pytest

from app.core import executors
from app.core.modes import signature
from app.core.spec import RIGID_BODY_MODES, parse_spec
from app.core.stages import STAGES, StageContext, StageFailure

pytestmark = pytest.mark.ansys

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"
STEPS = FIXTURES / "step"
TOPOLOGY = FIXTURES / "topology"
#: CompCore 가 낸 DOE 폴더 한 벌 — 형상을 **나눠 쓰는** 쪽(`shapes/`)을 일부러 고른다.
SHARED_DOE = FIXTURES / "doe" / "재료훑기-7c1d3a44"
#: 바디 둘에 다른 재료가 붙은 폴더(CompCore 2026-09-28).
TWO_BODIES = FIXTURES / "doe" / "조건_두바디_두재료"
#: 기둥 끝을 **옆으로** 흔드는 폴더(CompCore 4e2f39a) — 공진이 200~2000 Hz 안에 있다.
SIDE_SHAKE = FIXTURES / "doe" / "조건_측면가진"
#: 조건 · 물성 배율까지 훑는 폴더(CompCore 2026-09-29) — **값이 다 들어 있다.**
CONDITION_SWEEP = FIXTURES / "doe" / "조건_조건훑기"
#: 점마다 바디의 재료가 바뀌는 폴더(CompCore 2026-10-02 에 값까지 채워 다시 뽑았다).
MATERIAL_SWEEP = FIXTURES / "doe" / "조건_재료훑기"
SPEC = {
    "recipe": "modal",
    # 기본 솔버는 CalculiX 다(2026-10-08) — 이 시험들은 Ansys 를 잰다.
    "solver": "ansys",
    "material": {
        "name": "SS400",
        "youngs_modulus_gpa": 200,
        "poisson_ratio": 0.3,
        "density_kg_m3": 7850,
    },
    "mesh": {"element_size_mm": 10},
    "modes": 5,
}


def _executor(*, shape_cache: Path | None = None) -> executors.Executor:
    """이 시험들만의 실행기 — **`SIMULATION_EXECUTOR` 과 다른 이름을 본다**(머리말 참고)."""
    name = os.environ.get("ANSYS_TEST_EXECUTOR", "local")
    python = os.environ.get("ANSYS_TEST_PYTHON")
    return executors.resolve(
        name, python=Path(python) if python else None, shape_cache=shape_cache
    )


@pytest.fixture
def workdir(tmp_path: Path) -> Path:
    """**Ansys 가 쓸 수 있는 폴더여야 한다.** windows-bridge 면 Windows 쪽 경로를 준다 —
    `\\\\wsl$` 에 쓰게 하면 느리고 잠금 문제가 난다(계획서 3.1).

    **매번 비운다.** 이름이 시험 이름에서 나오므로 같은 폴더가 실행마다 다시 쓰이는데, 앞
    실행의 찌꺼기가 남으면 시험이 **조용히 다른 것을 재게 된다** — 형상 캐시가 남아 「첫 점이
    캐시를 만든다」 가 깨졌고(실측 2026-10-02), 남은 `result.json` 은 안 푼 해석을 푼 것처럼
    보이게 할 수 있다.
    """
    base = os.environ.get("ANSYS_TEST_WORK_DIR")
    if base is None:
        return tmp_path
    target = Path(base) / tmp_path.name
    # Ansys 가 파일을 물고 있으면 못 지우는 것도 있다 — 지울 수 있는 것만 지운다.
    shutil.rmtree(target, ignore_errors=True)
    target.mkdir(parents=True, exist_ok=True)
    return target


@pytest.mark.parametrize("name", ["plate.step", "bracket.step"])
def test_CAD_가_낸_STEP_이_끝까지_간다(name: str, workdir: Path) -> None:
    shutil.copy(STEPS / name, workdir / "input.step")
    spec = parse_spec(SPEC)
    (workdir / "spec.json").write_text(spec.model_dump_json(indent=2), encoding="utf-8")

    runner = _executor()
    summary: dict[str, Any] = {}
    for stage in STAGES:
        result = runner.run(StageContext(stage=stage, spec=SPEC, workdir=workdir))
        summary.update(result.summary)

    assert (workdir / "model.dat").is_file()
    assert (workdir / "result.json").is_file()

    result = json.loads((workdir / "result.json").read_text(encoding="utf-8"))
    assert result["boundary"] == "free-free"
    # **강체 모드가 6개여야 한다.** 다중 바디에서 접촉이 안 잡히면 바디마다 6개가 나온다 —
    # 값은 그럴듯한데 모델이 붙어 있지 않은 상태다.
    assert result["rigid_body_modes"] == RIGID_BODY_MODES
    assert "warning" not in result
    assert len(result["modes"]) == 5 + RIGID_BODY_MODES
    assert result["units"]["frequency"] == "Hz"
    assert "MKS" in result["units"]["system"]

    elastic = [one for one in result["modes"] if not one["rigid_body"]]
    # 강체 모드는 0 근처, 첫 탄성 모드는 그것과 자릿수가 다르다.
    assert elastic[0]["frequency_hz"] > 100
    assert all(one["frequency_hz"] < 1.0 for one in result["modes"] if one["rigid_body"])
    assert int(summary["nodes"]) > 0
    # **모드 지문** — 설계점 사이에서 같은 모드를 잇는 열쇠. 칸 · 순서 · 정규화는 CalculiX 쪽과
    # 같은 함수다(`core/modes/signature.py`) — 가장 가까운 절점만 numpy 로 찾는다.
    assert all(len(one["signature"]) == 3 * signature.GRID**3 for one in elastic)

    # --- 모드 형상 (3단계) ---------------------------------------------------
    drawn = [one for one in elastic if one.get("vtp")]
    assert drawn, "탄성 모드에 형상 파일이 하나도 없습니다"
    for one in drawn:
        vtp = workdir / str(one["vtp"])
        assert vtp.is_file() and vtp.stat().st_size > 0
        # 썸네일은 곁들이라 없을 수 있다 — 있으면 빈 파일이면 안 된다.
        if one.get("png"):
            assert (workdir / str(one["png"])).stat().st_size > 0
        assert float(one["max_displacement"]) > 0

    # 참여계수 — 자유-자유는 강체 모드가 유효질량을 전부 가져간다.
    assert sorted(result["participation"]) == ["ROTX", "ROTY", "ROTZ", "X", "Y", "Z"]


def test_볼트_구멍을_고정하면_강체_모드가_사라진다(workdir: Path) -> None:
    """**4단계의 완료 기준.** CAD 가 보낸 영역 지문으로 볼트 구멍을 찾아 고정한다.

    자유-자유와 갈리는 것은 두 가지다 — 0 Hz 여섯 개가 없어지고, **유효질량비가 살아난다**
    (구속이 없으면 강체 모드가 전부 가져가서 탄성 모드는 0 이다).

    실측(2026-09-23, L 브래킷 120x80 · 벽 60 · 볼트 4): 1차 1,519 Hz · ROTY 유효질량 0.40.
    """
    shutil.copy(STEPS / "bracket_bolted.step", workdir / "input.step")
    shutil.copy(TOPOLOGY / "bracket_bolted.topology.json", workdir / "topology.json")
    spec = dict(SPEC)
    spec["mesh"] = {"element_size_mm": 6}
    spec["constraints"] = [{"region": "bolt_holes", "kind": "fixed"}]
    parse_spec(spec)
    (workdir / "spec.json").write_text(json.dumps(spec, ensure_ascii=False), encoding="utf-8")

    runner = _executor()
    for stage in STAGES:
        result = runner.run(StageContext(stage=stage, spec=spec, workdir=workdir))
        if stage == "modeling":
            assert result.summary["constrained_regions"] == ["bolt_holes"]

    result = json.loads((workdir / "result.json").read_text(encoding="utf-8"))
    assert result["boundary"] == "constrained"
    assert result["rigid_body_modes"] == 0
    assert all(one["frequency_hz"] > 1.0 for one in result["modes"])
    # 유효질량비가 실값을 갖는다 — 이것이 구속 해석의 값이다.
    assert any((one.get("effective_mass_ratio") or 0) > 0.1 for one in result["modes"])


def test_DOE_점_파일_한_장으로_구속까지_간다(workdir: Path) -> None:
    """**CompCore 2026-09-24 계약**을 진짜 Ansys 로 받아 본다.

    바뀐 것은 두 가지다 — 점마다의 정보가 `pNNNN.json` 한 장으로 합쳐졌고(영역 · 바디 · 조건),
    형상은 여러 점이 나눠 쓰면 `shapes/<지문>.step` 에 있다. 폴더 읽기만 시험하면 「합친 파일을
    Mechanical 이 받아 주는가」 는 아무도 안 본 채로 남는다 — 조건 뭉치가 늘어난 파일을
    모델링이 그대로 읽는지 여기서 본다.

    **그리고 단위계다.** 이 폴더는 `conditions.units.system = mm_n_tonne` 을 선언한다 — 세션을
    그 계로 세우고 물성 숫자도 그 계로 적는다(2026-09-24 결정 1+3). 환산이 틀리면 나오는 것은
    오류가 아니라 **그럴듯한 값**이다: 탄성계수를 Pa 로 적으면 10⁶ 배 작아져 1차가 1.5 Hz 로
    내려간다. 그래서 MKS 로 돌린 같은 형상의 값과 견준다.

    실측(2026-09-24, 2025 R2 Student · Windows): mm 계로 세워도 1차 1,519 Hz — MKS 와 같다.
    """
    shutil.copy(SHARED_DOE / "shapes" / "8f3a1c92.step", workdir / "input.step")
    # **점 파일을 그대로 `topology.json` 자리에 둔다** — 가져오기가 하는 일과 같다.
    shutil.copy(SHARED_DOE / "points" / "p0001.json", workdir / "topology.json")
    spec = dict(SPEC)
    spec["mesh"] = {"element_size_mm": 6}
    spec["constraints"] = [{"region": "bolt_holes", "kind": "fixed"}]
    parse_spec(spec)
    (workdir / "spec.json").write_text(json.dumps(spec, ensure_ascii=False), encoding="utf-8")

    runner = _executor()
    for stage in STAGES:
        result = runner.run(StageContext(stage=stage, spec=spec, workdir=workdir))
        if stage == "modeling":
            # **CAD 조건이 먼저다.** 이 폴더는 `fixed_support` on `bolt_holes` 를 들고
            # 있어서, 위에서 사람이 넣은 구속이 아니라 그것이 걸린다 — 요약 이름의
            # `fixed_support:` 머리가 그 증거다(사람 것이 걸렸으면 `bolt_holes` 였다).
            # 둘이 같은 면을 잡으므로 주파수는 아래의 1,519 Hz 그대로여야 한다.
            assert result.summary["constrained_regions"] == ["fixed_support:bolt_holes"]
            assert result.summary["conditions_from"] == "cad"
            # 물성도 CAD 가 먼저다 — 아래 주파수의 자릿수가 여기서 정해진다.
            assert result.summary["material_from"] == "cad"
            assert float(result.summary["youngs_modulus_gpa"]) == 206.0
            # 선언대로 세웠는가 — `.dat` 의 숫자가 읽히는 계까지 함께 남긴다.
            assert result.summary["unit_system"] == "mm_n_tonne"
            assert result.summary["solver_unit_system"] == "ConsistentNMM"
            # 질량은 계와 상관없이 kg 이다 — 부피를 mm³ 로 받고 안 고치면 10⁹ 배 커진다.
            assert 0.5 < float(result.summary["mass_kg"]) < 1.5

    result = json.loads((workdir / "result.json").read_text(encoding="utf-8"))
    assert result["boundary"] == "constrained"
    assert result["rigid_body_modes"] == 0
    assert all(one["frequency_hz"] > 1.0 for one in result["modes"])
    # **1,541.6 Hz 의 유래.** MKS 로 돌린 같은 형상이 1,519 Hz 였고 그때 탄성계수는 스펙의
    # 200 GPa 였다. 이 폴더는 CAD 물성(SS400 · 206 GPa)을 들고 있고 **CAD 가 먼저다** —
    # 주파수는 √E 에 비례하므로 1519 * √(206/200) = 1,541.5 Hz 다(실측 1,541.644).
    # 단위가 어긋나면 이 자리에서 자릿수가 갈린다(Pa 로 적으면 10³ 배 작아진다).
    assert 1530 < result["modes"][0]["frequency_hz"] < 1555


#: 여러 번 돌린 좌표계 둘 — **회전이 하나뿐이면 넣는 차례와 상관없이 맞아서** 예전 시험이
#: 놓쳤다. 「두 번」 은 Z 가 전역 +X 인 [90°, 0, 90°](X → Y → Z 로 넣으면 Z 가 -Y 로 섰다),
#: 「세 번」 은 롤 45° · 피치 -19.47° · 요 45° 다.
TURNED_FRAMES = [
    {
        "name": "두 번 돌린 계",
        "source": "시험",
        "origin": [10.0, 20.0, 5.0],
        "x": [0.0, 1.0, 0.0],
        "y": [0.0, 0.0, 1.0],
        "z": [1.0, 0.0, 0.0],
    },
    {
        "name": "세 번 돌린 계",
        "source": "시험",
        "origin": [0.0, 0.0, 0.0],
        "x": [2 / 3, 2 / 3, 1 / 3],
        "y": [-2 / 3, 1 / 3, 2 / 3],
        "z": [1 / 3, -2 / 3, 2 / 3],
    },
]


def test_여러_번_돌린_좌표계가_원래_축으로_선다(workdir: Path) -> None:
    """**Mechanical 의 회전 변환은 움직이는 축으로 쌓인다** — v0.41.1 까지는 고정축 각을
    X → Y → Z 차례로 넣어 회전이 둘 이상인 좌표계(볼트 예압 · 좌표계 성분 구속)가 딴 축으로
    섰다. 이제 Z → Y → X 로 넣고 **세운 뒤 축을 되읽는다**(`_check_axes`) — 축이 어긋나면
    모델링이 `internal` 로 멈추므로, 모델링이 지나가면 진짜 Mechanical 에서 축이 맞게 선
    것이다. 흉내 낸 시험은 `tests/unit/test_mechanical_frames.py`.
    """
    shutil.copy(SHARED_DOE / "shapes" / "8f3a1c92.step", workdir / "input.step")
    point = json.loads((SHARED_DOE / "points" / "p0001.json").read_text(encoding="utf-8"))
    point["coordinate_systems"] = TURNED_FRAMES
    (workdir / "topology.json").write_text(
        json.dumps(point, ensure_ascii=False), encoding="utf-8"
    )
    spec = dict(SPEC)
    spec["constraints"] = [{"region": "bolt_holes", "kind": "fixed"}]
    parse_spec(spec)
    (workdir / "spec.json").write_text(json.dumps(spec, ensure_ascii=False), encoding="utf-8")

    runner = _executor()
    runner.run(StageContext(stage="fetching", spec=spec, workdir=workdir))
    result = runner.run(StageContext(stage="modeling", spec=spec, workdir=workdir))

    assert result.summary["conditions_from"] == "cad"


@pytest.mark.parametrize(
    ("number", "material", "modulus_gpa", "density", "mass_kg"),
    [
        (1, "SS400", 206.0, 7850.0, 0.8902),
        (2, "AL6061", 68.9, 2700.0, 0.3062),
    ],
)
def test_CAD_가_보낸_물성으로_돈다(
    number: int,
    material: str,
    modulus_gpa: float,
    density: float,
    mass_kg: float,
    workdir: Path,
) -> None:
    """**재료를 훑는 DOE 가 뜻을 갖는 자리.** 점 파일의 물성을 읽어 그 값으로 푼다.

    여태는 사람이 넣은 한 벌을 모든 점에 썼다 — 그래서 SS400 점과 AL6061 점이 **이름만 다르고
    결과가 똑같이** 나왔다. 여기서 보는 것은 셋이다:

    - 스펙에 적힌 200 GPa 가 아니라 **CAD 의 206 GPa** 로 푼다(1번 점).
    - 점마다 다른 재료로 푼다(2번은 68.9 GPa · 2,700).
    - **질량이 갈린다** — 0.89 kg 대 0.31 kg. 주파수는 강과 알루미늄의 E/밀도 비가 비슷해서
      1% 안쪽으로 닮으므로(1,542 · 1,520 Hz), 물성이 안 들어간 것을 주파수만 보고는 알 수 없다.
      **질량이 그 유일한 증인이다.**
    """
    shutil.copy(SHARED_DOE / "shapes" / "8f3a1c92.step", workdir / "input.step")
    shutil.copy(SHARED_DOE / "points" / f"p{number:04d}.json", workdir / "topology.json")
    spec = dict(SPEC)  # 스펙의 물성은 SS400 200 GPa · 7,850 — CAD 가 이것을 덮는다
    spec["mesh"] = {"element_size_mm": 6}
    spec["constraints"] = [{"region": "bolt_holes", "kind": "fixed"}]
    parse_spec(spec)
    (workdir / "spec.json").write_text(json.dumps(spec, ensure_ascii=False), encoding="utf-8")

    runner = _executor()
    for stage in STAGES:
        result = runner.run(StageContext(stage=stage, spec=spec, workdir=workdir))
        if stage == "modeling":
            summary = result.summary
            # **무슨 물성으로 돌았나를 요약이 말한다** — 값만 보고는 알 수 없다.
            assert summary["material"] == material
            assert summary["material_from"] == "cad"
            assert summary["youngs_modulus_gpa"] == pytest.approx(modulus_gpa, rel=1e-6)
            assert summary["density_kg_m3"] == pytest.approx(density, rel=1e-6)
            # 질량은 그 밀도로 낸다 — 재료가 안 바뀌면 여기가 같아진다.
            assert float(summary["mass_kg"]) == pytest.approx(mass_kg, rel=0.01)

    result = json.loads((workdir / "result.json").read_text(encoding="utf-8"))
    assert result["rigid_body_modes"] == 0
    first = result["modes"][0]["frequency_hz"]
    # 스펙의 200 GPa 로 풀면 1,519 Hz 다(다른 시험이 그 값을 잰다). CAD 의 값으로 풀면
    # 1번은 206 GPa 라서 **더 높고**, 2번은 알루미늄인데도 비슷하다.
    assert 1400 < first < 1700
    if number == 1:
        assert first > 1530  # 200 GPa 로 풀었으면 1,519 였다


def test_파트마다_다른_물성을_바디마다_붙인다(workdir: Path) -> None:
    """**조립은 파트마다 재료가 다르다** — 강판 받침판 위에 알루미늄 블록.

    어느 Mechanical 바디가 CAD 의 어느 파트인지는 **이름으로 알 수 없다**: STEP 이 한글을 못
    나른다(실측 2026-09-28 — Mechanical 이 「챘째혴챙쨔짢챠혣혨|Solid」 로 읽었다). 그래서
    부피 · 무게중심으로 짝짓는다(`app/core/bodies.py`).

    **질량이 그 증인이다.** 받침판 30,000 mm³ · 블록 32,000 mm³ 이므로
    강(7,850)+알루미늄(2,700) 이면 0.2355 + 0.0864 = **0.3219 kg**, 물성이 뒤바뀌면
    0.081 + 0.2512 = 0.3322 kg 다 — 3% 차이라서 주파수만 보고는 못 가른다.

    폴더의 물성에는 **탄성계수가 없다**(CompCore 가 고른 MatNexus 줄에 그 값이 없다 —
    `missing_structural`). 그래서 여기서는 값이 있는 `converted` 두 벌을 **CompCore 의 환산
    코드로 만든 것**(`tests/fixtures/materials/`)으로 바꿔 끼운다. 바꾸는 것은 재료 선택뿐이고
    모양은 그쪽이 낸 그대로다.
    """
    point = json.loads((TWO_BODIES / "points" / "p0001.json").read_text(encoding="utf-8"))
    steel = json.loads(
        (FIXTURES / "materials" / "등록재료-mm_n_tonne.json").read_text(encoding="utf-8")
    )
    aluminium = json.loads(
        (FIXTURES / "materials" / "문헌물성-mm_n_tonne.json").read_text(encoding="utf-8")
    )
    point["conditions"]["materials"] = [
        {"apply_to": ["받침판"], "ref": {"name": "SS400"}, "converted": steel},
        {"apply_to": ["블록"], "ref": {"name": "AL6061"}, "converted": aluminium},
    ]
    shutil.copy(TWO_BODIES / "points" / "p0001.step", workdir / "input.step")
    (workdir / "topology.json").write_text(
        json.dumps(point, ensure_ascii=False), encoding="utf-8"
    )

    spec = dict(SPEC)
    spec["mesh"] = {"element_size_mm": 8}
    spec["constraints"] = [{"region": "바닥", "kind": "fixed"}]
    parse_spec(spec)
    (workdir / "spec.json").write_text(json.dumps(spec, ensure_ascii=False), encoding="utf-8")

    runner = _executor()
    for stage in STAGES:
        result = runner.run(StageContext(stage=stage, spec=spec, workdir=workdir))
        if stage == "modeling":
            summary = result.summary
            assert summary["bodies"] == 2
            assert summary["material_from"] == "cad"
            # **어느 파트에 무엇을 붙였나**를 요약이 말한다 — 값 하나로 줄이면 뒤바뀐 것을
            # 알아볼 수 없다.
            assert summary["material_bodies"] == "받침판=SS400 · 블록=AL6061"
            assert float(summary["mass_kg"]) == pytest.approx(0.3219, rel=0.005)
            # **단위 점검**(2026-11-18, CalculiX 와 같은 말) — 덱에 쓴 물성을 바디와 함께 적고,
            # 형상 부피가 CAD 와 같다(경고 없음).
            assert (
                "받침판" in summary["deck_materials"] and "블록" in summary["deck_materials"]
            )
            assert "size_warning" not in summary, summary.get("size_warning")
        if stage == "solving":
            # MAPDL 이 덱으로 셈한 전체 질량(`TOTAL MASS`, 세션 단위계 → kg)이 손셈과 같다.
            assert float(result.summary["solver_mass_kg"]) == pytest.approx(0.3219, rel=0.01)
            assert "mass_warning" not in result.summary

    result = json.loads((workdir / "result.json").read_text(encoding="utf-8"))
    assert result["boundary"] == "constrained"
    assert result["rigid_body_modes"] == 0


def test_CAD_폴더_그대로_두_설계점을_돈다(workdir: Path) -> None:
    """**바꿔 끼운 값이 하나도 없는 첫 판** — CAD 가 보낸 폴더를 그대로 돌린다.

    `조건_조건훑기` 는 블록의 탄성계수를 배율로 훑는다(0.9 · 1.1). 형상 · 재료 · 밀도는 두
    점이 같고 **블록의 탄성계수만** 다르다. 그래서 답이 갈리는 곳이 정해져 있다:

    - **질량은 같아야 한다** — 밀도가 안 바뀐다(받침판 강 0.2355 + 블록 알루미늄 0.0858).
    - **주파수는 올라야 한다** — 블록이 단단해지면(0.9 → 1.1) 고유진동수가 높아진다.

    물성을 안 읽으면 둘이 **똑같이** 나오고, 바디를 뒤바꿔 붙이면 질량이 어긋난다.
    """
    seen: dict[int, dict[str, Any]] = {}
    for number in (1, 2):
        place = workdir / f"p{number:04d}"
        place.mkdir(parents=True, exist_ok=True)
        shutil.copy(CONDITION_SWEEP / "shapes" / "c3aed82c2d74.step", place / "input.step")
        shutil.copy(
            CONDITION_SWEEP / "points" / f"p{number:04d}.json", place / "topology.json"
        )
        spec = dict(SPEC)
        spec["mesh"] = {"element_size_mm": 8}
        spec["constraints"] = [{"region": "바닥", "kind": "fixed"}]
        parse_spec(spec)
        (place / "spec.json").write_text(
            json.dumps(spec, ensure_ascii=False), encoding="utf-8"
        )

        runner = _executor()
        summary: dict[str, Any] = {}
        for stage in STAGES:
            result = runner.run(StageContext(stage=stage, spec=spec, workdir=place))
            summary.update(result.summary)
        result_json = json.loads((place / "result.json").read_text(encoding="utf-8"))
        seen[number] = {
            "mass": float(summary["mass_kg"]),
            "from": summary["material_from"],
            "bodies": summary["material_bodies"],
            "first": result_json["modes"][0]["frequency_hz"],
            "rigid": result_json["rigid_body_modes"],
        }

    for number, found in seen.items():
        assert found["from"] == "cad", f"p{number} 이 CAD 물성으로 안 돌았다"
        assert found["rigid"] == 0
        # 받침판 · 블록에 각각 다른 재료가 붙었다.
        assert "받침판=" in found["bodies"] and "블록=" in found["bodies"]
        assert found["mass"] == pytest.approx(0.3213, rel=0.01)

    # **밀도가 같으니 질량도 같다** — 다르면 바디에 물성을 뒤바꿔 붙인 것이다.
    assert seen[1]["mass"] == pytest.approx(seen[2]["mass"], rel=1e-6)
    # **블록이 단단해지면 주파수가 오른다**(E 배율 0.9 → 1.1).
    assert seen[2]["first"] > seen[1]["first"]


def test_CAD_가_보낸_구속과_접촉을_건다(workdir: Path) -> None:
    """**조건을 읽어 거는 첫 판** — 스펙에는 구속을 하나도 안 적고 CAD 것만으로 돈다.

    `조건_조건훑기` 는 접촉 종류를 훑는다(1번 본딩 · 3번 마찰). 접촉이 바뀌면 두 바디가 붙은
    정도가 달라지므로 **고유진동수가 달라져야 한다** — 조건을 안 읽으면 두 점이 같은 답을 낸다.

    실측(2026-10-02, 2025 R2 Student · Windows): 본딩 30,090.3 Hz · 마찰 쪽은 더 낮다.
    """
    seen: dict[int, dict[str, Any]] = {}
    for number in (1, 3):
        place = workdir / f"p{number:04d}"
        place.mkdir(parents=True, exist_ok=True)
        shutil.copy(CONDITION_SWEEP / "shapes" / "c3aed82c2d74.step", place / "input.step")
        shutil.copy(
            CONDITION_SWEEP / "points" / f"p{number:04d}.json", place / "topology.json"
        )
        # **스펙에는 구속이 없다** — 전부 CAD 가 보낸 조건에서 온다.
        spec = dict(SPEC)
        spec["mesh"] = {"element_size_mm": 8}
        parse_spec(spec)
        (place / "spec.json").write_text(
            json.dumps(spec, ensure_ascii=False), encoding="utf-8"
        )

        runner = _executor()
        summary: dict[str, Any] = {}
        for stage in STAGES:
            result = runner.run(StageContext(stage=stage, spec=spec, workdir=place))
            summary.update(result.summary)
        result_json = json.loads((place / "result.json").read_text(encoding="utf-8"))
        seen[number] = {
            "from": summary["conditions_from"],
            "regions": summary["constrained_regions"],
            "skipped": summary.get("conditions_skipped", ""),
            "first": result_json["modes"][0]["frequency_hz"],
            "rigid": result_json["rigid_body_modes"],
            "boundary": result_json["boundary"],
            "modes": len(result_json["modes"]),
            "requested": summary["modes_requested"],
        }

    for number, found in seen.items():
        assert found["from"] == "cad", f"p{number} 이 CAD 조건으로 안 돌았다"
        # 바닥 고정 지지 + 접촉 한 쌍이 걸렸다.
        assert any("fixed_support" in one for one in found["regions"])
        assert any("contact" in one for one in found["regions"])
        assert found["rigid"] == 0, "구속이 걸렸으면 강체 모드가 없어야 한다"
        # **스펙에는 구속이 없다** — 그래도 결과는 「구속」 이어야 한다. CAD 조건으로 걸었기
        # 때문이다. 여기가 「자유-자유」 로 적히면 강체 모드를 세는 경고까지 거짓이 된다.
        assert found["boundary"] == "constrained"
        # 자유-자유가 아니므로 강체 6개를 얹지 않는다 — 요청한 만큼만 나온다.
        assert found["requested"] == 5
        assert found["modes"] == 5
        # **모달에서 못 쓰는 하중은 버리지 않고 말한다.**
        assert "하중" in found["skipped"]

    # 본딩(1번)과 마찰(3번)은 붙은 정도가 다르다 — 같은 값이면 접촉이 안 걸린 것이다.
    assert seen[1]["first"] != pytest.approx(seen[3]["first"], rel=1e-4)


def test_선응력을_켜면_하중이_쓰인다(workdir: Path) -> None:
    """**조여 놓고 떠는 상태** — CompCore 의 주 용도다(볼트를 조인 뒤의 공진).

    같은 폴더를 두 번 돌린다. 한 번은 그대로(하중은 「건너뜀」), 한 번은 조건의 `prestressed`
    를 켜서. 켜면 정적 해석이 먼저 돌고 모달이 그 응력을 안고 푼다 — **주파수가 달라져야
    한다.** 같으면 하중이 안 걸린 것이다.
    """
    seen: dict[str, Any] = {}
    for label, prestressed in (("그냥", False), ("선응력", True)):
        place = workdir / label
        place.mkdir(parents=True, exist_ok=True)
        point = json.loads(
            (CONDITION_SWEEP / "points" / "p0001.json").read_text(encoding="utf-8")
        )
        point["conditions"]["analysis"]["prestressed"] = prestressed
        shutil.copy(CONDITION_SWEEP / "shapes" / "c3aed82c2d74.step", place / "input.step")
        (place / "topology.json").write_text(
            json.dumps(point, ensure_ascii=False), encoding="utf-8"
        )
        spec = dict(SPEC)
        spec["mesh"] = {"element_size_mm": 8}
        parse_spec(spec)
        (place / "spec.json").write_text(
            json.dumps(spec, ensure_ascii=False), encoding="utf-8"
        )

        runner = _executor()
        summary: dict[str, Any] = {}
        for stage in STAGES:
            result = runner.run(StageContext(stage=stage, spec=spec, workdir=place))
            summary.update(result.summary)
        result_json = json.loads((place / "result.json").read_text(encoding="utf-8"))
        seen[label] = {
            "prestressed": summary.get("prestressed", False),
            "loads": summary.get("loads", ""),
            "skipped": summary.get("conditions_skipped", ""),
            "first": result_json["modes"][0]["frequency_hz"],
            # **앞선 해석의 덱은 `upstream.dat` 한 이름이다** — 선응력의 정적이든 조화의
            # 모달이든 같은 자리다(솔브가 그것부터 푼다).
            "upstream": (place / "upstream.dat").is_file(),
        }

    # 그냥 돌리면 하중은 걸지 않고 **그 사실을 말한다.**
    assert seen["그냥"]["prestressed"] is False
    assert "하중" in seen["그냥"]["skipped"]
    # 켜면 하중이 정적 해석에 걸린다.
    assert seen["선응력"]["prestressed"] is True
    assert "pressure" in seen["선응력"]["loads"]
    # 정적 덱이 따로 나왔다 — 모달의 덱은 그 재시작이다.
    assert seen["선응력"]["upstream"], "앞선 정적 해석의 덱(upstream.dat)이 없다"
    # 안 켠 쪽에는 없어야 한다 — 있으면 덱이 하나로 끝나지 않았다는 뜻이다.
    assert not seen["그냥"]["upstream"]
    # **응력을 안고 풀면 값이 달라진다.** 누르는 하중은 구조를 무르게 하므로 **낮아진다** —
    # 실측(2026-10-02): 30,090.3497 → 30,090.1351 Hz(압력 1.5 MPa · 2,400 N).
    # 차이는 작지만(0.0007%) 방향이 정해져 있다. 같은 값이면 선응력이 안 걸린 것이다.
    assert seen["선응력"]["first"] < seen["그냥"]["first"]
    assert abs(seen["선응력"]["first"] - seen["그냥"]["first"]) > 0.05


def test_재료를_훑으면_설계점마다_물성이_갈린다(workdir: Path) -> None:
    """**CAD 폴더 그대로, 재료 DOE 를 끝까지.** 여태 폴더에 탄성계수가 없어 못 하던 검증이다.

    `조건_재료훑기` 는 블록의 재료를 바꿔 끼운다 — 1번은 알루미늄(AL5052), 2번은 두 바디 모두
    강(SECC). 형상은 한 벌을 나눠 쓴다.

    **질량이 갈려야 한다**: 받침판 30,000 mm³ · 블록 32,000 mm³ 이므로 1번은 강+알루미늄
    (0.2355 + 0.0858 = 0.3213 kg), 2번은 둘 다 강(0.2355 + 0.2512 = 0.4867 kg). 물성을 안
    읽으면 두 점이 **같은 값**으로 나온다.
    """
    seen: dict[int, dict[str, Any]] = {}
    for number in (1, 2):
        place = workdir / f"p{number:04d}"
        place.mkdir(parents=True, exist_ok=True)
        point = json.loads(
            (MATERIAL_SWEEP / "points" / f"p{number:04d}.json").read_text(encoding="utf-8")
        )
        shape = MATERIAL_SWEEP / point["point"]["step_file"]
        shutil.copy(shape, place / "input.step")
        shutil.copy(MATERIAL_SWEEP / "points" / f"p{number:04d}.json", place / "topology.json")
        spec = dict(SPEC)
        spec["mesh"] = {"element_size_mm": 8}
        parse_spec(spec)
        (place / "spec.json").write_text(
            json.dumps(spec, ensure_ascii=False), encoding="utf-8"
        )

        runner = _executor()
        summary: dict[str, Any] = {}
        for stage in STAGES:
            result = runner.run(StageContext(stage=stage, spec=spec, workdir=place))
            summary.update(result.summary)
        result_json = json.loads((place / "result.json").read_text(encoding="utf-8"))
        seen[number] = {
            "mass": float(summary["mass_kg"]),
            "material": summary["material"],
            "first": result_json["modes"][0]["frequency_hz"],
        }

    # 1번: 강판 + 알루미늄 블록. 2번: 둘 다 강.
    assert seen[1]["mass"] == pytest.approx(0.3213, rel=0.01)
    assert seen[2]["mass"] == pytest.approx(0.4867, rel=0.01)
    # **무거워지면 주파수가 내려간다** — 블록이 알루미늄에서 강으로 바뀌면 질량이 더 는다.
    assert seen[2]["first"] < seen[1]["first"]


def test_정적_해석이_변형과_응력을_낸다(workdir: Path) -> None:
    """**하중이 답을 만드는 해석** — `조건_두바디_두재료` 가 바로 그 폴더다(바닥 고정 ·
    블록 윗면 압력 1.5 MPa · 해석 종류 `static`).

    모달과 달리 보는 것이 다르다: **얼마나 밀리고 어디가 버거운가.** 그래서 결과에 모드가
    없고 최대 변형 · 최대 상당응력이 있다.

    실측(2026-10-02, 2025 R2 Student · Windows): 최대 변형 **5.204e-4 mm** · 최대 상당응력
    **2.523 MPa**(요소 8 mm). 응력은 DPF 에서 부르는 길이 판마다 달라 **차례로 해 본다** —
    첫 길이 없다고 포기하면 사람이 가장 보고 싶어 하는 수가 비어서 나간다(실측으로 겪었다).
    """
    shutil.copy(TWO_BODIES / "points" / "p0001.step", workdir / "input.step")
    shutil.copy(TWO_BODIES / "points" / "p0001.json", workdir / "topology.json")
    spec = {
        "recipe": "static",
        "solver": "ansys",
        "material": SPEC["material"],
        "mesh": {"element_size_mm": 8},
    }
    parse_spec(spec)
    (workdir / "spec.json").write_text(json.dumps(spec, ensure_ascii=False), encoding="utf-8")

    runner = _executor()
    summary: dict[str, Any] = {}
    for stage in STAGES:
        result = runner.run(StageContext(stage=stage, spec=spec, workdir=workdir))
        summary.update(result.summary)
        if stage == "modeling":
            # 구속도 하중도 CAD 조건에서 왔다.
            assert summary["conditions_from"] == "cad"
            assert "pressure" in summary["loads"]

    result_json = json.loads((workdir / "result.json").read_text(encoding="utf-8"))
    assert result_json["recipe"] == "static"
    assert "modes" not in result_json
    # **밀린 만큼이 0 이 아니어야 한다** — 0 인 결과는 「해석이 됐다」 처럼 보인다.
    assert result_json["max_displacement"] > 0
    assert "warning" not in result_json
    assert result_json["max_displacement"] == pytest.approx(5.204e-4, rel=0.05)
    # 응력도 함께 — 못 읽으면 None 이고, 그때는 수를 지어내지 않는다.
    assert result_json["max_von_mises"] == pytest.approx(2.523, rel=0.05)
    assert result_json["units"]["displacement"] == "mm"
    # 변형 그림도 남는다(모달의 모드 형상과 같은 길).
    assert (workdir / "mode_01.vtp").is_file()


def test_조화_응답이_공진에서_솟고_감쇠가_그_높이를_정한다(workdir: Path) -> None:
    """**주파수를 훑으며 흔든다** — 모달이 「어디서 떠는가」 라면 이것은 「그때 얼마나 크게
    흔들리는가」 다.

    `조건_측면가진`(강판 위 알루미늄 기둥 · 바닥 고정 · **기둥 끝에 X 10 N**)을 돌린다. CAD 가
    해석 설정까지 적어 보낸다 — 200~2000 Hz · 90점 · 감쇠 0.02 · 모드 중첩.

    **하중이 모드를 흔들어야 공진이 보인다.** 앞서 `조건_두바디_두재료`(윗면 Z 압력)로는
    29~31 kHz 가 준정적이어서 응답이 정적값에서 안 움직였다 — 그 창의 모드는 Z 유효질량비가
    0.12 여도 압력이 하는 일이 거의 0 이다(모드 힘은 하중 모양과 모드 모양의 겹침이다).
    60 kHz 까지 올라가서야 봉우리를 봤다. 측면 가진은 **첫 굽힘을 바로 흔든다.**

    **세 번 돌린다.**

        ① CAD 그대로(감쇠 0.02)        봉우리 1260 Hz · 0.703 mm · 창 최저의 37.8배
        ② 감쇠만 0.05 로 바꿔          봉우리가 1/2ζ 대로 낮아진다
        ③ 기둥 100 mm 짜리 설계점      봉우리가 820 Hz 로 **내려간다**

    ①에서 **스펙은 일부러 다른 값을 들고 있다**(10~100 Hz · 5점 · 감쇠 0.05) — CAD 가 적어
    보낸 설정이 이기는지 보려는 것이다. 조용히 스펙으로 풀면 봉우리는 창 밖이고 결과는 오류
    없이 평평하게 나온다.

    실측 2026-10-02(2025 R2 Student · Windows). CompCore 어림은 1290 · 830 Hz 였다 —
    판이 조금 휘므로 실제가 약간 낮다는 그쪽 설명과 맞는다.
    """
    cache = workdir / "cache"
    spec = {
        "recipe": "harmonic",
        "solver": "ansys",
        "material": SPEC["material"],
        "mesh": {"element_size_mm": 5},
        # **일부러 CAD 와 다르게 둔다** — 아래에서 CAD 가 이기는 것을 본다.
        "frequency_range_hz": [10, 100],
        "intervals": 5,
        "modes": 6,
        "damping_ratio": 0.05,
    }
    parse_spec(spec)

    def run(label: str, point: int, *, damping: float | None = None) -> dict[str, Any]:
        """한 번 돌리고 결과를 돌려준다.

        `damping` 을 주면 **CAD 조건의 감쇠비를 그 값으로 바꿔** 쓴다.
        """
        work = workdir / label
        work.mkdir()
        shutil.copy(SIDE_SHAKE / "points" / f"p{point:04d}.step", work / "input.step")
        payload = json.loads(
            (SIDE_SHAKE / "points" / f"p{point:04d}.json").read_text(encoding="utf-8")
        )
        if damping is not None:
            payload["conditions"]["analysis"]["damping_ratio"] = damping
        (work / "topology.json").write_text(
            json.dumps(payload, ensure_ascii=False), encoding="utf-8"
        )
        (work / "spec.json").write_text(json.dumps(spec, ensure_ascii=False), encoding="utf-8")
        runner = _executor(shape_cache=cache)
        summary: dict[str, Any] = {}
        for stage in STAGES:
            summary.update(
                runner.run(StageContext(stage=stage, spec=spec, workdir=work)).summary
            )
        out: dict[str, Any] = json.loads((work / "result.json").read_text(encoding="utf-8"))
        out["summary"] = summary
        out["deck"] = (
            (work / "model.dat").read_text(encoding="utf-8", errors="replace").lower()
        )
        return out

    # ① CAD 가 적어 보낸 설정으로 푼다.
    sharp = run("감쇠020", 1)
    assert sharp["recipe"] == "harmonic"
    # **CAD 가 이겼다.** 스펙은 10~100 Hz · 5점 · 감쇠 0.05 였다.
    assert sharp["summary"]["settings_from"] == "cad"
    assert len(sharp["points"]) == 90, "점 수가 CAD 가 말한 90 이어야 한다"
    assert "harfrq,200,2000" in sharp["deck"]
    # **감쇠가 덱에 실렸는가.** 속성(`DampingRatio` · `ConstantDamping` ·
    # `StructuralDampingCoefficient`)으로는 한 줄도 안 적힌다 — 셋 다 해 봤다(실측).
    # 그래서 명령 조각으로 넣는다. 감쇠 없이 풀면 공진에서 응답이 끝없이 커지고, 그 큰 수는
    # 그럴듯해 보인다.
    assert "dmprat,0.02" in sharp["deck"], "감쇠가 덱에 안 실렸다"
    # 결과도 **실제로 쓴 값**을 적는다 — 스펙 값(0.05)을 적으면 화면이 거짓말을 한다.
    assert sharp["damping_ratio"] == 0.02
    assert sharp["units"]["displacement"] == "mm"
    # **측정점** — CAD 가 점 그룹으로 보낸 자리(기둥 끝 꼭짓점)의 곡선. 전체 최대만 보면 센서를
    # 붙인 자리와 견줄 수 없고, CalculiX 경로도 같은 열쇠를 낸다(`tests/opensolver`).
    assert all("측정점" in one["probes"] for one in sharp["points"])
    spot_peak = max(sharp["points"], key=lambda one: one["probes"]["측정점"])
    assert spot_peak["frequency_hz"] == pytest.approx(1260, abs=40)
    # 측정점마다 **그 자리의 봉우리 한 줄** — 거리 · 경고가 곡선 대신 여기 실린다(CalculiX 와
    # 같은 모양).
    top = next(one for one in sharp["probes"] if one["name"] == "측정점")
    assert top["frequency_hz"] == spot_peak["frequency_hz"]
    assert top["distance_mm"] < 1.0
    # **실제로 쓴 전역 요소 크기**가 요약에 남는다 — 메시 수렴 점검의 기준이다(스펙의 5 mm 가
    # CAD 의 「전체」 2 mm 를 이긴다).
    assert sharp["summary"]["element_size_mm"] == pytest.approx(5.0)

    peak = sharp["peak"]
    floor = min(one["max_displacement"] for one in sharp["points"])
    # **첫 굽힘이 창 안에 있다** — 끝에 붙으면 공진을 지나지 않은 것이다.
    assert 1200 < peak["frequency_hz"] < 1330
    assert peak["max_displacement"] == pytest.approx(0.703, rel=0.15)
    # 공진에서 솟았다 — 창에서 가장 조용한 자리의 열 배를 넘는다(실측 37.8배).
    assert peak["max_displacement"] > 10 * floor

    # ② 감쇠만 키운다 — 봉우리 높이는 감쇠에 반비례한다(1/2ζ).
    soft = run("감쇠050", 1, damping=0.05)
    assert "dmprat,0.05" in soft["deck"]
    assert soft["damping_ratio"] == 0.05
    taller = peak["max_displacement"] / soft["peak"]["max_displacement"]
    assert taller == pytest.approx(2.5, rel=0.25), "감쇠가 응답을 못 바꾼다"

    # ③ 설계점이 바뀌면 봉우리가 옮겨 간다 — 기둥 80 → 100 mm.
    taller_column = run("기둥100", 2)
    assert taller_column["peak"]["frequency_hz"] < peak["frequency_hz"] - 300
    assert 760 < taller_column["peak"]["frequency_hz"] < 890


def test_구속이_여럿이어도_원격_변위의_반력을_낸다(workdir: Path) -> None:
    """핀 베어링(D5961) — 시편 그립은 고정, 강체 핀은 원격 변위로 0.2 mm 당긴다.

    전에는 원격 변위 · 강체 구속의 반력을 그 구속이 **모델의 유일한 구속일 때만** 냈다(모델
    전체 반력 합). 이 시험은 구속이 둘이라 핀 반력이 비어 나왔다 — CalculiX 는 75,958 N(붙임)
    · 56,009 N(접촉)을 냈다. 원격 변위마다 원격점 절점을 찾아 그 절점의 반력을 더한다.

    실측(2026-10-13, 2025 R2 · 요소 1 mm): 핀 끝면 53,741 N — CalculiX(접촉 · 2 mm) 56,009 N 과
    4% 안.
    """
    folder = FIXTURES / "doe" / "시험규격" / "시험_핀베어링_D5961" / "points"
    shutil.copy(folder / "p0001.step", workdir / "input.step")
    shutil.copy(folder / "p0001.json", workdir / "topology.json")
    spec = {"recipe": "static", "solver": "ansys", "mesh": {"element_size_mm": 1}}
    parse_spec(spec)
    (workdir / "spec.json").write_text(json.dumps(spec, ensure_ascii=False), encoding="utf-8")
    runner = _executor()
    for stage in STAGES:
        runner.run(StageContext(stage=stage, spec=spec, workdir=workdir))
    reactions = json.loads((workdir / "result.json").read_text(encoding="utf-8"))["reactions"]
    pull = reactions["핀 끝면"]
    assert pull[0] == pytest.approx(53741, rel=0.1)
    assert abs(pull[1]) < 0.01 * pull[0] and abs(pull[2]) < 0.01 * pull[0]


def test_탄성_지지의_반력을_면_요소의_절점력으로_읽는다_Ansys(workdir: Path) -> None:
    """측면가진 — 바닥 고정 · 기둥 끝 탄성 지지 1000 N/mm³ · 기둥 끝 아래로 1000 N.

    Mechanical 은 탄성 지지를 면 요소(SURF154)의 기초 강성으로 건다 — 묶인 절점이 없어 반력이
    0 이라 전에는 비어 나갔다. 그 요소의 절점력이 받친 힘이다(`dpf.probes.foundation_on`).
    실측(2026-10-30, 요소 3 mm): 끝 535.66 · 바닥 464.34 N — CalculiX 537.94 · 462.06 N.
    """
    payload = json.loads((SIDE_SHAKE / "points" / "p0001.json").read_text(encoding="utf-8"))
    conditions = payload["conditions"]
    fixed = conditions["constraints"][0]
    support = {**fixed, "name": "끝 받침", "type": "elastic_support", "on": "기둥 끝"}
    conditions["constraints"].append({**support, "stiffness": 1e3})
    conditions["loads"][0].update(magnitude=1000.0, direction=[0, 0, -1])
    conditions.setdefault("analysis", {})["type"] = "static"
    shutil.copy(SIDE_SHAKE / "points" / "p0001.step", workdir / "input.step")
    (workdir / "topology.json").write_text(
        json.dumps(payload, ensure_ascii=False), encoding="utf-8"
    )
    spec = {
        "recipe": "static",
        "solver": "ansys",
        "material": SPEC["material"],
        "mesh": {"element_size_mm": 3},
    }
    parse_spec(spec)
    (workdir / "spec.json").write_text(json.dumps(spec, ensure_ascii=False), encoding="utf-8")
    runner = _executor()
    for stage in STAGES:
        runner.run(StageContext(stage=stage, spec=spec, workdir=workdir))

    reactions = json.loads((workdir / "result.json").read_text(encoding="utf-8"))["reactions"]
    assert reactions["기둥 끝"][2] + reactions["바닥"][2] == pytest.approx(1000.0, rel=1e-3)
    assert reactions["기둥 끝"][2] == pytest.approx(537.94, rel=0.01)


def test_압축_전용_지지는_당기는_쪽이_들린다_Ansys(workdir: Path) -> None:
    """측면가진 — 바닥 압축 전용 · 기둥 끝은 수평만 잡고 아래로 100 N · y 축 3000 N·mm. 편심
    30 mm 가 판의 핵(13.3 mm)을 넘어 한쪽 모서리가 들린다.

    실측(2026-10-30, 요소 3 mm): 최대 변위 0.16957 mm · 들린 모서리 Z 0.0016336 mm —
    CalculiX(간극 요소) 0.17066 · 0.0016107 mm. Ansys 는 선형이라 하중 10배면 정확히 10배다.
    Ansys 의 압축 전용 반력은 읽지 않는다 — 강체 목표면의 파일럿 반력이 112.6 N(하중
    100 N)으로, 느슨한 힘 수렴(잔차 3.85 · 기준 4.28)의 평형 오차가 그대로 실린다.
    """
    payload = json.loads((SIDE_SHAKE / "points" / "p0001.json").read_text(encoding="utf-8"))
    conditions = payload["conditions"]
    base = conditions["constraints"][0]
    conditions["constraints"] = [
        {**base, "name": "바닥 받침", "type": "compression_only"},
        {
            **base,
            "name": "끝 잡기",
            "type": "displacement",
            "on": "기둥 끝",
            "x": 0.0,
            "y": 0.0,
        },
    ]
    push = conditions["loads"][0]
    bend = {"type": "moment", "magnitude": 3000.0, "unit": "N*mm", "direction": [0, 1, 0]}
    conditions["loads"] = [
        {**push, "name": "누름", "magnitude": 100.0, "direction": [0, 0, -1]},
        {**push, "name": "굽힘", **bend},
    ]
    conditions.setdefault("analysis", {})["type"] = "static"
    for name, point in (("오른 모서리", [40.0, 40.0, 0.0]), ("왼 모서리", [-40.0, 40.0, 0.0])):
        select = {"near": point, "what": "vertices", "limit": 1}
        conditions["named_selections"].append(
            {"name": name, "entity": "vertex", "select": select}
        )
        payload["regions"][name] = [{"point": point, "body": "받침판"}]
    shutil.copy(SIDE_SHAKE / "points" / "p0001.step", workdir / "input.step")
    (workdir / "topology.json").write_text(
        json.dumps(payload, ensure_ascii=False), encoding="utf-8"
    )
    spec = {
        "recipe": "static",
        "solver": "ansys",
        "material": SPEC["material"],
        "mesh": {"element_size_mm": 3},
    }
    parse_spec(spec)
    (workdir / "spec.json").write_text(json.dumps(spec, ensure_ascii=False), encoding="utf-8")
    runner = _executor()
    for stage in STAGES:
        runner.run(StageContext(stage=stage, spec=spec, workdir=workdir))

    result = json.loads((workdir / "result.json").read_text(encoding="utf-8"))
    corner = {row["name"]: row["vector"][2] for row in result["probes"]}
    assert corner["왼 모서리"] == pytest.approx(0.0016107, rel=0.03)
    assert abs(corner["오른 모서리"]) < 1e-5
    assert result["max_displacement"] == pytest.approx(0.17066, rel=0.02)


def test_같은_형상은_두_번_임포트하지_않는다(workdir: Path) -> None:
    """**형상 캐시** — STEP 임포트가 모델링 시간의 거의 전부다(실측: 임포트 18.9초 · 메시
    1.7초 · 캐시 다시 열기 0.7초).

    `조건_재료훑기` 의 두 점은 형상 한 벌을 나눠 쓴다(재료만 바뀐다). 그러면 두 번째 점은
    **임포트를 건너뛰고 캐시를 연다** — 그만큼 빨라져야 한다.

    캐시가 틀리면 조용히 어긋난다(앞 점의 조건을 물려받거나 면 번호가 달라진다). 그래서 수만
    보지 않고 **결과가 점마다 제대로 갈리는지**까지 본다.
    """
    cache = workdir / "cache"
    seen: dict[int, dict[str, Any]] = {}
    for number in (1, 2):
        place = workdir / f"p{number:04d}"
        place.mkdir(parents=True, exist_ok=True)
        point = json.loads(
            (MATERIAL_SWEEP / "points" / f"p{number:04d}.json").read_text(encoding="utf-8")
        )
        shutil.copy(MATERIAL_SWEEP / point["point"]["step_file"], place / "input.step")
        shutil.copy(MATERIAL_SWEEP / "points" / f"p{number:04d}.json", place / "topology.json")
        spec = dict(SPEC)
        spec["mesh"] = {"element_size_mm": 8}
        parse_spec(spec)
        (place / "spec.json").write_text(
            json.dumps(spec, ensure_ascii=False), encoding="utf-8"
        )

        runner = _executor(shape_cache=cache)
        started = time.perf_counter()
        summary: dict[str, Any] = {}
        for stage in ("fetching", "modeling"):
            result = runner.run(StageContext(stage=stage, spec=spec, workdir=place))
            summary.update(result.summary)
        seen[number] = {
            "reused": summary["shape_reused"],
            "seconds": time.perf_counter() - started,
            "mass": float(summary["mass_kg"]),
            "material": summary.get("material_bodies", summary["material"]),
        }

    # 첫 점이 캐시를 만들고, 둘째 점이 그것을 쓴다.
    assert seen[1]["reused"] is False
    assert seen[2]["reused"] is True
    assert list(cache.glob("*.mechdb")), "캐시 파일이 안 남았다"
    # **빨라져야 한다** — 임포트를 건너뛴 만큼. 다만 **고정 초로 재면 안 된다**: PC 가 다른
    # 일을 하고 있으면 두 점이 **함께** 부풀어서(실측 2026-10-02: 54.2초 대 46.2초, 차이 8초)
    # 「10초 이상」 이 애먼 이유로 깨진다. 비율은 같이 부풀어도 유지되므로 그것으로 본다.
    saved = 1 - seen[2]["seconds"] / seen[1]["seconds"]
    assert saved > 0.1, (
        f"캐시가 시간을 못 줄였다: {seen[1]['seconds']:.1f}초 → {seen[2]['seconds']:.1f}초"
    )

    # **그리고 결과가 점마다 달라야 한다** — 캐시가 앞 점의 물성을 물려받으면 같아진다.
    assert seen[1]["mass"] == pytest.approx(0.3213, rel=0.01)
    assert seen[2]["mass"] == pytest.approx(0.4867, rel=0.01)


def test_영역_이름이_없으면_모델링에서_즉시_실패한다(workdir: Path) -> None:
    """**조용히 자유-자유로 풀지 않는다.** 그 결과는 0 Hz 여섯 개를 달고 나오고, 사람은 그것을
    「해석이 됐다」 로 읽는다."""
    shutil.copy(STEPS / "bracket_bolted.step", workdir / "input.step")
    shutil.copy(TOPOLOGY / "bracket_bolted.topology.json", workdir / "topology.json")
    spec = dict(SPEC)
    spec["constraints"] = [{"region": "load_face", "kind": "fixed"}]
    (workdir / "spec.json").write_text(json.dumps(spec, ensure_ascii=False), encoding="utf-8")

    runner = _executor()
    runner.run(StageContext(stage="fetching", spec=spec, workdir=workdir))
    with pytest.raises(StageFailure) as caught:
        runner.run(StageContext(stage="modeling", spec=spec, workdir=workdir))
    assert caught.value.code == "region_unresolved"


#: CompCore 의 전단 이음(2026-10-03) — 마찰이 일을 하는지 보는 폴더.
SHEAR_JOINT = FIXTURES / "doe" / "조건_전단이음"


def test_전단_이음에서_마찰이_일을_한다_Ansys(workdir: Path) -> None:
    """**마찰이 μN 에서 버티기를 멈춘다** — 클램프 10 kN · μ 0.15 → 1,500 N.

    이 시험이 처음에 **떨어졌다**: 마찰 점의 반력이 접착과 7자리까지 같았다(3,627 N). 덱에
    접촉이 두 벌 있었다 — Mechanical 이 형상을 읽을 때 맞닿은 면마다 스스로 만든 **자동 접착
    접촉**(「Contact Region」)과, 그 위에 우리가 건 마찰 접촉. 같은 면에서 접착이 이긴다.

    그래서 CAD 가 접촉을 선언하면 자동 접촉을 지운다. 실측 2026-10-03(요소 2.5 mm): 접착
    3,627 N · 마찰 **1,483 N** · 미끄럼 0.0218 mm(CalculiX 1,499.6 N · 0.0217 mm).
    """
    seen: dict[int, dict[str, Any]] = {}
    for point in (1, 2):
        place = workdir / f"p{point:04d}"
        place.mkdir()
        shutil.copy(next(iter((SHEAR_JOINT / "shapes").glob("*.step"))), place / "input.step")
        shutil.copy(SHEAR_JOINT / "points" / f"p{point:04d}.json", place / "topology.json")
        spec = {
            "recipe": "static",
            "solver": "ansys",
            "material": SPEC["material"],
            "mesh": {"element_size_mm": 2.5},
        }
        parse_spec(spec)
        (place / "spec.json").write_text(
            json.dumps(spec, ensure_ascii=False), encoding="utf-8"
        )
        runner = _executor()
        for stage in STAGES:
            runner.run(StageContext(stage=stage, spec=spec, workdir=place))
        seen[point] = json.loads((place / "result.json").read_text(encoding="utf-8"))
        # **그림과 수가 같은 결과 단계다** — 마찰 접촉은 비선형이라 부단계가 결과 파일에
        # 남는다.
        # 2026-10-24 전에는 그림이 첫 단계에 박혀 첫 부단계의 모양을 그렸다(`static._draw`).
        shape = seen[point]["shape"]
        assert shape["max_displacement"] == pytest.approx(
            seen[point]["max_displacement"], rel=0.02
        ), f"그림 {shape['max_displacement']} · 수 {seen[point]['max_displacement']}"
        print(f"p{point:04d} 결과 단계 {shape['set']}개 중 마지막을 그렸다")
        deck = (place / "model.dat").read_text(encoding="utf-8", errors="replace")
        # **접촉은 CAD 가 선언한 하나뿐이어야 한다** — 자동 접촉이 남으면 그것이 이긴다.
        assert deck.count("Create Contact") == 1, "자동 접촉이 남아 있다"

    bonded = seen[1]["reactions"]["당기는 끝"][0]
    rubbing = seen[2]["reactions"]["당기는 끝"][0]
    assert 3200 < bonded < 3900
    assert rubbing == pytest.approx(1500, rel=0.05), f"마찰이 접착처럼 버텼다: {rubbing} N"
    spots = {one["name"]: one for one in seen[2]["probes"]}
    slip = spots["이음 입구 위판"]["vector"][0] - spots["이음 입구 아래판"]["vector"][0]
    assert 0.018 < slip < 0.026, f"미끄럼 {slip} mm"
    assert spots["이음 입구 위판"]["body"] == "위판"
    # **반력의 단위**와 **측정점의 변형률**(수직 셋) — 실측(로드셀 · 스트레인 게이지)과 견주는
    # 값이다. CalculiX 와 같은 자릿수여야 한다.
    assert seen[2]["units"]["force"] == "N"
    strain = spots["이음 입구 위판"]["strain"]
    assert len(strain) == 3
    assert 1e-6 < abs(strain[0]) < 1e-2, f"εxx {strain[0]}"


BOLTED = FIXTURES / "doe" / "조건_볼트예압_정적"
BOLTED_MODAL = FIXTURES / "doe" / "조건_볼트예압_선응력모달"
#: 같은 체결에 예압을 바디 「볼트」 에 걸고 단면을 좌표계 「볼트 단면」 으로 정한 폴더.
BOLTED_BODY = FIXTURES / "doe" / "조건_볼트예압_바디"


def _bolted(workdir: Path, folder: Path, point: int, recipe: str) -> dict[str, Any]:
    """볼트 폴더의 한 점을 CAD 의 메시 힌트 그대로(전체 2 mm · 자유 몸통 1 mm) 푼다."""
    place = workdir / f"{folder.name}-{recipe}-p{point:04d}"
    place.mkdir()
    shutil.copy(next(iter((folder / "shapes").glob("*.step"))), place / "input.step")
    shutil.copy(folder / "points" / f"p{point:04d}.json", place / "topology.json")
    spec: dict[str, Any] = {"recipe": recipe, "solver": "ansys", "material": SPEC["material"]}
    if recipe == "modal":
        spec["modes"] = 6
    parse_spec(spec)
    (place / "spec.json").write_text(json.dumps(spec, ensure_ascii=False), encoding="utf-8")
    runner = _executor()
    for stage in STAGES:
        runner.run(StageContext(stage=stage, spec=spec, workdir=place))
    loaded: dict[str, Any] = json.loads((place / "result.json").read_text(encoding="utf-8"))
    return loaded


def test_볼트는_조인_뒤_길이를_잠그고_외력을_받는다_Ansys(workdir: Path) -> None:
    """CompCore 볼트 예압 픽스처(f500bcd) — 판정은 그 README 그대로다.

    - 점 1(1000 N): 1단계 끝 1000 N, 2단계 ≈ 1.05 ~ 1.2 kN. **정확히 1000 N 이면 길이를 안
      잠근 것**(차례가 틀림), 1.6 kN 이상이면 예압이 사라진 것.
    - 점 2(조임량 0.0025 mm): 1단계 끝 ≈ 1.0 ~ 1.2 kN, 2단계는 점 1 과 같은 꼴로 는다.
    - 선응력 모달: 두 점의 주파수가 거의 같다 — 크게 다르면 정적의 접촉 상태가 안 넘어간 것.

    실측 2026-10-27(2025 R2): 점 1 1000 → 1066.2 N · 점 2 1011.7 → 1076.7 N · 바닥 -600 N ·
    1차 2235.1 · 2239.8 Hz. CalculiX 는 아직 이 조립을 수렴시키지 못한다(판 사이 마찰 + 볼트,
    첫 증분에서 잔차가 줄지 않는다).
    """
    forced = _bolted(workdir, BOLTED, 1, "static")
    bolt = forced["bolts"]["볼트 예압"]
    assert bolt["tightened_n"] == pytest.approx(1000.0)
    assert 1050 < bolt["force_n"] < 1200, f"2단계 볼트 힘 {bolt['force_n']} N"
    assert forced["reactions"]["바닥"][2] == pytest.approx(-600.0, rel=0.01)

    adjusted = _bolted(workdir, BOLTED, 2, "static")
    tight = adjusted["bolts"]["볼트 예압"]
    assert tight["adjustment_mm"] == pytest.approx(0.0025, rel=0.01)
    assert 1000 < tight["tightened_n"] < 1200, f"1단계 끝 예압 {tight['tightened_n']} N"
    assert tight["force_n"] - tight["tightened_n"] == pytest.approx(
        bolt["force_n"] - bolt["tightened_n"], rel=0.2
    ), "2단계에 는 몫이 점 1 과 같은 꼴이어야 한다"

    first = [
        _first_elastic(_bolted(workdir, BOLTED_MODAL, point, "modal")) for point in (1, 2)
    ]
    assert first[0] == pytest.approx(first[1], rel=0.02), f"선응력 모달 1차 {first}"

    # **바디에 건 예압**(좌표계가 단면) — 원통면 예압의 자유 몸통 가운데와 같은 자리를 자르므로
    # 볼트 힘이 같아야 한다(CompCore 2f402f2).
    body = _bolted(workdir, BOLTED_BODY, 1, "static")["bolts"]["볼트 예압"]
    assert body["tightened_n"] == pytest.approx(1000.0)
    assert body["force_n"] == pytest.approx(bolt["force_n"], rel=0.02), (
        f"바디 예압 {body['force_n']} N · 원통면 예압 {bolt['force_n']} N"
    )


#: 판끼리까지 본딩인 가벼운 볼트 폴더(CompCore 9e32998) — 접촉 셋이 모두 본딩이라 선형이다.
BOLTED_BONDED = FIXTURES / "doe" / "조건_볼트예압_판본딩"


def test_판까지_본딩한_볼트는_선형이라_두_점의_증가분이_같다_Ansys(workdir: Path) -> None:
    """CompCore 판정(README 「조건_볼트예압_판본딩」): 점 1 끝은 1000 N 보다 크고 마찰 폴더의
    +66 N 보다 훨씬 작다(판끼리 붙어 끌어올림을 나눠 받는다), 두 점의 2단계 증가분이 같다.

    실측 2026-10-29(2025 R2): 점 1 1000 → 1012.54 N · 점 2 1092.79 → 1105.51 N · 바닥 -600 N,
    두 점 3분 남짓. CalculiX 는 1012.48 · 1082.23 → 1094.71 N(`tests/opensolver`).
    """
    forced = _bolted(workdir, BOLTED_BONDED, 1, "static")
    bolt = forced["bolts"]["볼트 예압"]
    assert bolt["tightened_n"] == pytest.approx(1000.0)
    assert 1000.5 < bolt["force_n"] < 1066, f"2단계 볼트 힘 {bolt['force_n']} N"
    assert forced["reactions"]["바닥"][2] == pytest.approx(-600.0, rel=0.01)

    adjusted = _bolted(workdir, BOLTED_BONDED, 2, "static")
    tight = adjusted["bolts"]["볼트 예압"]
    assert tight["adjustment_mm"] == pytest.approx(0.0025, rel=0.01)
    assert tight["force_n"] - tight["tightened_n"] == pytest.approx(
        bolt["force_n"] - bolt["tightened_n"], rel=0.05
    ), "선형이라 두 점의 2단계 증가분이 같아야 한다"
    # CalculiX 와 5 % 안(실측 2026-10-29 — 0.01 % · 1 %).
    assert bolt["force_n"] == pytest.approx(1012.48, rel=0.05)
    assert tight["tightened_n"] == pytest.approx(1082.23, rel=0.05)


def _first_elastic(result: dict[str, Any]) -> float:
    return float(next(one["frequency_hz"] for one in result["modes"] if not one["rigid_body"]))


def test_형상_캐시가_앞_점의_접촉을_물려주지_않는다(workdir: Path) -> None:
    """**캐시는 조건을 걸기 전에 남긴다.**

    전에는 해석 · 접촉 · 하중을 다 건 뒤에 남겼다. 접촉은 모델 수준 객체라서, 다음 점이 그
    캐시를 열면 **앞 점의 접촉을 물려받는다** — 접촉 종류를 훑는 DOE(`조건_조건훑기`: 접착 ↔
    마찰)에서 마찰 점이 앞 점의 접착에 덮여 **조용히 접착으로 풀렸다.** 운영 DOE 는 캐시를
    켜므로 그 결과가 그대로 화면에 나갔을 것이다.

    접착 점(p0001)을 먼저 풀어 캐시를 만들고, 마찰 점(p0003)이 그 캐시를 연다 — 덱에 접촉이
    **하나**, 그리고 그것이 마찰(μ 0.2)이어야 한다.
    """
    cache = workdir / "cache"
    shape = next(iter((CONDITION_SWEEP / "shapes").glob("*.step")))
    seen: dict[int, dict[str, Any]] = {}
    for point in (1, 3):
        place = workdir / f"p{point:04d}"
        place.mkdir()
        shutil.copy(shape, place / "input.step")
        shutil.copy(CONDITION_SWEEP / "points" / f"p{point:04d}.json", place / "topology.json")
        spec = dict(SPEC)
        spec["mesh"] = {"element_size_mm": 8}
        parse_spec(spec)
        (place / "spec.json").write_text(
            json.dumps(spec, ensure_ascii=False), encoding="utf-8"
        )
        runner = _executor(shape_cache=cache)
        summary: dict[str, Any] = {}
        for stage in ("fetching", "modeling"):
            summary.update(
                runner.run(StageContext(stage=stage, spec=spec, workdir=place)).summary
            )
        seen[point] = {
            "summary": summary,
            "deck": (place / "model.dat").read_text(encoding="utf-8", errors="replace"),
        }

    assert seen[1]["summary"]["shape_reused"] is False
    assert seen[3]["summary"]["shape_reused"] is True, (
        "둘째 점이 캐시를 열어야 시험이 뜻을 갖는다"
    )
    deck = seen[3]["deck"]
    assert deck.count("Create Contact") == 1, "앞 점의 접촉이 따라왔다"
    assert "mp,mu,cid,0.2" in deck.lower(), "마찰 점인데 마찰계수가 덱에 없다"


def test_마찰_접촉은_모달에서_접착보다_낮다(workdir: Path) -> None:
    """Ansys 는 마찰 접촉을 모달에서 **미끄러짐을 허용해** 푼다 — 그래서 접착보다 낮다.

    실측 2026-10-03(`조건_조건훑기`, 요소 8 mm · 물성은 스펙): 접착 27,940.6 Hz · 마찰
    26,472.8 Hz(5.3% 낮다). 전에는 둘이 0.2% 밖에 안 갈렸는데, 그때는 Mechanical 의 **자동 접착
    접촉**이 같은 면에 깔려 있어서 마찰이 할 일이 없었다 — 그 값으로 「모달에서는 접촉 종류가
    거의 상관없다」 고 문서에 적었다. 틀린 기준이 틀린 결론을 확인해 준 자리다.

    자동 접촉이 다시 남으면 이 시험이 깨진다(두 값이 같아진다).
    """
    shape = next(iter((CONDITION_SWEEP / "shapes").glob("*.step")))
    seen: dict[int, float] = {}
    for point in (1, 3):
        place = workdir / f"p{point:04d}"
        place.mkdir()
        shutil.copy(shape, place / "input.step")
        shutil.copy(CONDITION_SWEEP / "points" / f"p{point:04d}.json", place / "topology.json")
        spec = dict(SPEC)
        spec["material_from"] = "spec"
        spec["mesh"] = {"element_size_mm": 8}
        spec["modes"] = 6
        parse_spec(spec)
        (place / "spec.json").write_text(
            json.dumps(spec, ensure_ascii=False), encoding="utf-8"
        )
        runner = _executor()
        for stage in STAGES:
            runner.run(StageContext(stage=stage, spec=spec, workdir=place))
        result = json.loads((place / "result.json").read_text(encoding="utf-8"))
        seen[point] = result["modes"][0]["frequency_hz"]

    assert seen[3] < seen[1] * 0.99, f"마찰이 접착처럼 굴었다: {seen}"
    assert seen[1] == pytest.approx(27940.6, rel=0.02)
    assert seen[3] == pytest.approx(26472.8, rel=0.02)


def _side_shake_body_settings(work: Path, settings: list[dict[str, Any]]) -> None:
    """`조건_측면가진`(강판 위 알루미늄 기둥, 바닥 고정)에 파트별 설정을 얹는다."""
    shutil.copy(SIDE_SHAKE / "points" / "p0001.step", work / "input.step")
    payload = json.loads((SIDE_SHAKE / "points" / "p0001.json").read_text(encoding="utf-8"))
    payload["conditions"]["body_settings"] = settings
    (work / "topology.json").write_text(
        json.dumps(payload, ensure_ascii=False), encoding="utf-8"
    )


def _modal(work: Path) -> tuple[dict[str, Any], float]:
    spec = {"recipe": "modal", "solver": "ansys", "mesh": {"element_size_mm": 5}, "modes": 4}
    (work / "spec.json").write_text(json.dumps(spec), encoding="utf-8")
    runner = _executor()
    summary: dict[str, Any] = {}
    for stage in STAGES:
        summary.update(runner.run(StageContext(stage=stage, spec=spec, workdir=work)).summary)
    result = json.loads((work / "result.json").read_text(encoding="utf-8"))
    first = next(one["frequency_hz"] for one in result["modes"] if not one["rigid_body"])
    return summary, float(first)


def test_파트별_설정을_Mechanical_에_건다(workdir: Path) -> None:
    """CompCore `body_settings`(2026-10-04) — **강체 · 해석 제외 · 파트 메시.**

    실측(2026-10-04, 2025 R2, 요소 5 mm): 기본 1,266.4 Hz · 받침판 강체 1,289.3 Hz(CalculiX
    1,289.0) · 기둥 제외 76,472.9 Hz, 판만 0.5024 kg(CalculiX 76,126.1) · 기둥 1.5 mm 면 절점
    2,278 → 14,913.

    **강체 면의 고정 지지는 원격 변위로 건다** — Mechanical 은 강체 면의 고정 지지를
    `UnderDefined` 로 둔다(같은 날 실측). 강체는 접촉의 대상면이어야 해서 CAD 접촉(기둥 →
    판)은 그대로 맞는다.
    """
    rigid = workdir / "rigid"
    rigid.mkdir()
    _side_shake_body_settings(rigid, [{"name": "받침판", "behavior": "rigid"}])
    summary, first = _modal(rigid)
    assert summary["rigid_bodies"] == "받침판"
    assert "remote_displacement:바닥" in summary["constrained_regions"]
    assert first == pytest.approx(1289.3, rel=0.01)

    off = workdir / "off"
    off.mkdir()
    # 기둥을 빼면 「접합 기둥쪽」 접촉도 없다 — 넘기고 판만 푼다(엉뚱한 면을 집지 않는다).
    _side_shake_body_settings(off, [{"name": "기둥", "suppressed": True}])
    summary, first = _modal(off)
    assert summary["bodies"] == 1 and summary["suppressed_bodies"] == "기둥"
    assert summary["mass_kg"] == pytest.approx(0.5024, rel=0.01)
    assert first > 20_000

    fine = workdir / "fine"
    fine.mkdir()
    _side_shake_body_settings(fine, [{"name": "기둥", "mesh": {"element_size": 1.5}}])
    summary, first = _modal(fine)
    assert int(summary["nodes"]) > 5_000
    assert first == pytest.approx(1266.4, rel=0.02)


#: 강체 지그블록 위 판금 브래킷(쉘) · 명판은 해석 제외(CompCore v0.8.1).
SHELL_BRACKET = FIXTURES / "doe" / "조건_강체지그_쉘브래킷"


def test_쉘_브래킷을_중간면과_두께로_푼다(workdir: Path) -> None:
    """**쉘** — 중간면 형상을 두 번째 형상으로 들여와 면 바디에 두께를 주고, 브래킷 솔리드는
    끈다. 쉘 바닥과 강체 블록 윗면의 본딩은 쉘 두께를 접촉에 넣는다(`ShellThicknessEffect`).

    실측(2026-10-04, 2025 R2): 끝 처짐 t2 0.3236 · t3 0.0962 mm(CalculiX 0.3223 · 0.0959),
    반력 66.0 · 64.5 N(= 0.05 MPa x 하중면 넓이), 최대 상당응력 90.3 · 40.5 MPa(CalculiX
    91.1 · 39.1). 강체 블록 면의 원격 변위가 유일한 구속이라 반력은 모델 전체의 합이다.
    """
    found: dict[int, dict[str, Any]] = {}
    for number in (1, 2):
        work = workdir / f"p{number}"
        work.mkdir()
        points = SHELL_BRACKET / "points"
        shutil.copy(points / f"p{number:04d}.step", work / "input.step")
        shutil.copy(points / f"p{number:04d}_mid.step", work / "input_mid.step")
        shutil.copy(points / f"p{number:04d}.json", work / "topology.json")
        spec = {"recipe": "static", "solver": "ansys"}
        (work / "spec.json").write_text(json.dumps(spec), encoding="utf-8")
        runner = _executor()
        summary: dict[str, Any] = {}
        for stage in STAGES:
            summary.update(
                runner.run(StageContext(stage=stage, spec=spec, workdir=work)).summary
            )
        found[number] = {
            **json.loads((work / "result.json").read_text(encoding="utf-8")),
            "summary": summary,
        }

    t2, t3 = found[1], found[2]
    assert t2["summary"]["shell_bodies"] == "브래킷 2 mm"
    assert t2["summary"]["mass_kg"] == pytest.approx(0.5428, rel=0.01)
    assert t2["reactions"]["블록 바닥"][0] == pytest.approx(66.0, rel=0.01)
    assert t3["reactions"]["블록 바닥"][0] == pytest.approx(64.5, rel=0.01)
    assert t2["max_displacement"] == pytest.approx(0.3236, rel=0.03)
    assert 3.2 < t2["max_displacement"] / t3["max_displacement"] < 3.7
    assert t2["max_von_mises"] > 60


#: 반쪽 둘로 갈린 원통면 · 처음부터 반쪽인 모서리 구멍(CompCore faeede1).
HALF_HOLES = FIXTURES / "doe" / "조건_반쪽구멍"


def test_갈린_원통면과_모서리_반쪽_구멍을_축에서_돌린다_Ansys(workdir: Path) -> None:
    """원통 지지(접선 자유) · 원격 변위(좌표계 원점, rz 0.5°, 변형체)가 같은 면을 잡는다.

    모서리 쪽은 구속 둘을 모서리 반쪽 구멍으로 옮기고 그 축 (60, 25, 5) 에 좌표계를 세운
    변형이다(하중 없음) — 그룹 중심 (60, 21.817)이 축 밖이라, 원격점이 좌표계 원점에 서는지
    가른다(Mechanical 의 자리 칸이 고른 계의 좌표인지도). 축 밖이면 x = y = 0 인 채 돌아 반지름
    고정과 맞서 응력이 수백 MPa 다(CompCore 판정). CalculiX 와 같은 손셈을 본다
    (`tests/opensolver`).

    실측(2026-11-01, 2025 R2, 요소 4 mm): 갈린 구멍 0.56631 mm · 7.68 MPa, 모서리 구멍
    0.681573 mm · 0.0006 MPa · 원격점 절점 (60, 25, 5). 「구멍」 반력 Y 800.97 N 은 원격 변위의
    몫뿐이다 — 원통 지지의 반력은 읽지 않는다(CalculiX 는 둘을 한 강체 묶음으로 받아 1100 N).
    """
    turn = math.radians(0.5)
    spec = {
        "recipe": "static",
        "solver": "ansys",
        "material": SPEC["material"],
        "mesh": {"element_size_mm": 4},
    }
    parse_spec(spec)
    runner = _executor()
    for edge, reach in ((False, 65.0), (True, math.hypot(60.0, 50.0))):
        work = workdir / ("edge" if edge else "split")
        work.mkdir()
        payload = json.loads(
            (HALF_HOLES / "points" / "p0001.json").read_text(encoding="utf-8")
        )
        if edge:
            frame = {**payload["coordinate_systems"][0], "name": "홈 축"}
            payload["coordinate_systems"].append({**frame, "origin": [60.0, 25.0, 5.0]})
            for rule in payload["conditions"]["constraints"]:
                rule["on"] = "모서리 반쪽 구멍"
                if "cs" in rule:
                    rule["cs"] = "홈 축"
            payload["conditions"]["loads"] = []
        shutil.copy(HALF_HOLES / "points" / "p0001.step", work / "input.step")
        (work / "topology.json").write_text(
            json.dumps(payload, ensure_ascii=False), encoding="utf-8"
        )
        (work / "spec.json").write_text(json.dumps(spec, ensure_ascii=False), encoding="utf-8")
        for stage in STAGES:
            runner.run(StageContext(stage=stage, spec=spec, workdir=work))
        result = json.loads((work / "result.json").read_text(encoding="utf-8"))
        assert result["max_displacement"] == pytest.approx(turn * reach, rel=0.01)
        assert result["max_von_mises"] < (1.0 if edge else 20.0)


SINE_SWEEP = FIXTURES / "doe" / "조건_사인스윕"


def _harmonic_once(
    workdir: Path, folder: Path, name: str, patch: Any = None, spec_recipe: str = "harmonic"
) -> dict[str, Any]:
    """CAD 점 하나를 Ansys 조화 응답(또는 `spec_recipe`)으로 — `patch(point)` 로 조건을
    바꿔서."""
    work = workdir / name
    work.mkdir()
    point = json.loads((folder / "points" / "p0001.json").read_text(encoding="utf-8"))
    if patch is not None:
        patch(point)
    shutil.copy(folder / "points" / "p0001.step", work / "input.step")
    (work / "topology.json").write_text(
        json.dumps(point, ensure_ascii=False), encoding="utf-8"
    )
    spec = {
        "recipe": spec_recipe,
        "solver": "ansys",
        "mesh": {"element_size_mm": 5},
        "modes": 6,
    }
    (work / "spec.json").write_text(json.dumps(spec, ensure_ascii=False), encoding="utf-8")
    runner = _executor()
    for stage in STAGES:
        runner.run(StageContext(stage=stage, spec=spec, workdir=work))
    loaded: dict[str, Any] = json.loads((work / "result.json").read_text(encoding="utf-8"))
    return loaded


def test_조화_응답의_주파수별_배율과_위상이_Ansys_에서도_먹는다(workdir: Path) -> None:
    """**가진 프로파일**(CompCore 2026-11-17)을 Ansys 로 풀어 본다(실측 2026-11-18, 2025 R2).

    - 배율 표(Tabular Data): 「조건_사인스윕」 의 220 Hz 응답이 표가 없을 때의 0.5857 배(표의
      배율 0.5 + 120/700 x 0.5)다. 봉우리(배율 1)는 같다 — 1,260 Hz · 기둥 끝 0.005854 mm
      (CalculiX 1,263 Hz · 0.006074 mm, 3.6 % — 측면가진의 두 솔버 차이와 같다).
    - 위상(PhaseAngle): 「조건_측면가진」 의 끝 힘을 하나 더 걸어 위상 180° 면 응답이 0, 90° 면
      √2 배다. **성분의 위상각은 필드라** 값을 바로 넣으면 「property is read-only」 로 막혔다
      (`_phase`).
    """

    def flat(point: dict[str, Any]) -> None:
        point["conditions"]["loads"][0]["frequency_table"] = None

    profiled = _harmonic_once(workdir, SINE_SWEEP, "table")
    plain = _harmonic_once(workdir, SINE_SWEEP, "flat", flat)

    def at(result: dict[str, Any], hz: float) -> float:
        row = min(result["points"], key=lambda one: abs(one["frequency_hz"] - hz))
        return float(row["probes"]["측정점"])

    assert at(profiled, 220) / at(plain, 220) == pytest.approx(0.5 + 120 / 700 * 0.5, rel=1e-3)
    assert at(profiled, 1260) == pytest.approx(at(plain, 1260), rel=1e-6)

    def twin(phase: float) -> Any:
        def change(point: dict[str, Any]) -> None:
            first = point["conditions"]["loads"][0]
            first["phase"] = 0.0
            point["conditions"]["loads"].append(
                {**first, "name": "측면 가진 2", "phase": phase}
            )

        return change

    single = _harmonic_once(workdir, SIDE_SHAKE, "single")["peak"]["max_displacement"]
    cancel = _harmonic_once(workdir, SIDE_SHAKE, "opposed", twin(180.0))
    quarter = _harmonic_once(workdir, SIDE_SHAKE, "quarter", twin(90.0))
    assert cancel["peak"]["max_displacement"] < 1e-9 * single
    assert quarter["peak"]["max_displacement"] == pytest.approx(
        math.sqrt(2) * single, rel=1e-3
    )


RANDOM_FOLDER = FIXTURES / "doe" / "조건_랜덤진동"


def test_랜덤_진동을_Mechanical_의_Random_Vibration_으로_풀면_CalculiX_셈과_같다(
    workdir: Path,
) -> None:
    """**두 셈이 서로 독립이다** — CalculiX 경로는 모드를 풀고 우리가 PSD 를 셈하고(잔여 벡터
    까지), 여기는 Mechanical 의 Random Vibration(MAPDL PSD)이 셈한 1σ 를 읽는다(2026-11-18).

    「조건_랜덤진동」(요소 5 mm, 모드 6): 기둥 끝 가속도 1σ(절대) Ansys 36.7645 · CalculiX
    36.721 g(0.12 %), 기둥 끝 1σ 변위 0.00577941 · 0.0058046 mm(0.43 %), 1차 1,266.4 ·
    1,263.4 Hz.
    지킬 것은 `mechanical.build.localized_random_deck`(경로 · g) 와 `solve.mapdl`(`-smp` ·
    `-j psd`)이다."""
    result = _harmonic_once(workdir, RANDOM_FOLDER, "random", spec_recipe="random")
    tip = next(one for one in result["probes"] if one["name"] == "측정점")
    assert result["solver"] == "ansys" and result["acceleration"] == "absolute"
    assert tip["value"] == pytest.approx(36.721, rel=0.01) and tip["unit"] == "g"
    assert tip["displacement_1sigma_mm"] == pytest.approx(0.0058046, rel=0.01)
    assert result["inputs"][0]["grms"] == pytest.approx(6.058, abs=1e-3)
    assert result["modes"][0]["frequency_hz"] == pytest.approx(1263.4, rel=0.01)
    deck = (workdir / "random" / "model.dat").read_text(encoding="utf-8", errors="replace")
    assert "resume,file,db" in deck and "ACCG,9806.65" in deck
