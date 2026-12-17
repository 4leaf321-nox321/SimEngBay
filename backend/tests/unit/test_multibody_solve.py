"""다물체를 푸는 길의 **Exudyn 없이 보는 부분**(ADR 0017 의 M-2) — 기구 덱 · 시간 간격 ·
구동 각 · 중복 구속 · 구속 잔차 · `result.json` 의 모양 · 가짜 실행기 · 솔버 짝 규칙.

Exudyn 으로 실제로 풀어 손셈과 견주는 것은 `tests/multibody/`(`-m multibody`)다. 여기는 그 앞뒤
— 덱이 점 파일을 SI 로 옮겼나, 추출이 틀을 지켰나, 틀린 기구가 까닭으로 멈추나 — 를 CI 의 기본
줄에서 본다.
"""

from __future__ import annotations

import copy
import json
import math
from pathlib import Path
from typing import Any

import numpy as np
import pytest

from app.core import cases
from app.core.executors.fake import FakeExecutor
from app.core.executors.subprocess_executor import SubprocessExecutor, SubprocessOptions
from app.core.multibody import build as mechanism_build
from app.core.multibody import checks as mechanism_checks
from app.core.multibody import deck as deck_io
from app.core.multibody import extract as mechanism_extract
from app.core.multibody import exudyn_adapter
from app.core.multibody import histories as history_io
from app.core.multibody.read import read
from app.core.spec import (
    NOT_YET,
    MultibodySpec,
    choices_of,
    parse_spec,
    parse_stored_spec,
    solver_problem,
)
from app.core.stages import STAGES, StageContext, StageFailure

DOE = Path(__file__).resolve().parents[1] / "fixtures" / "doe"
STEP = "ISO-10303-21;\nHEADER;\nENDSEC;\nDATA;\nENDSEC;\nEND-ISO-10303-21;\n"


def _view(folder: str, point: int = 1) -> dict[str, Any]:
    raw = json.loads((DOE / folder / "points" / f"p{point:04d}.json").read_text("utf-8"))
    found, broken = cases.chains(raw)
    assert not broken and len(found) == 1
    viewed = cases.view(raw, found[0])
    assert viewed is not None
    return viewed


def _deck(folder: str, point: int = 1) -> dict[str, Any]:
    return deck_io.build(read(_view(folder, point)), export_units="mm_n_tonne")


# --- 시간 간격 · 구동 각 ------------------------------------------------------------------


def test_걸음은_출력_한_칸을_똑같이_나눠_출력_시각에_떨어진다() -> None:
    # 진자 — 3 s · 600 회 · 최대 1 ms → 칸 5 ms 를 1 ms 다섯으로.
    plan = deck_io.time_plan(3.0, 600, 0.001)
    assert (plan["per_output"], plan["step"], plan["steps"]) == (5, 0.001, 3000)
    # 크랭크 — 칸 2 ms 를 0.5 ms 넷으로(셈 찌꺼기 4.0000000001 로 다섯이 되지 않는다).
    plan = deck_io.time_plan(2.2, 1100, 0.0005)
    assert (plan["per_output"], plan["steps"]) == (4, 4400)
    assert plan["step"] == pytest.approx(0.0005)
    # 최대 간격이 비면 min(칸, 1 ms) — CompCore ADR 0014 의 12.
    plan = deck_io.time_plan(2.0, 400, None)
    assert (plan["max_step"], plan["per_output"], plan["steps"]) == (0.001, 5, 2000)
    plan = deck_io.time_plan(1.0, 2000, None)
    assert (plan["max_step"], plan["per_output"]) == (0.0005, 1)


def test_구동_각은_README_의_θ_t_다() -> None:
    """크랭크 — θ(t) = ω₀ t² / 0.4(t ≤ 0.2 s), ω₀ (t - 0.1)(그 뒤), ω₀ = 60 rpm = 2π rad/s."""
    driver = _deck("동역학_슬라이더크랭크")["drivers"][0]
    assert driver["value"] == pytest.approx(2 * math.pi)
    assert (driver["unit"], driver["written"]) == ("rpm", 60.0)
    omega = 2 * math.pi
    for t in (0.0, 0.05, 0.2):
        assert deck_io.angle_integral(driver, t) == pytest.approx(omega * t * t / 0.4)
    for t in (0.2, 0.7, 2.2):
        assert deck_io.angle_integral(driver, t) == pytest.approx(omega * (t - 0.1))
    assert deck_io.angular_speed(driver, 0.1) == pytest.approx(omega / 2)
    assert deck_io.angular_speed(driver, 1.0) == pytest.approx(omega)


# --- 기구 덱 --------------------------------------------------------------------------------


def test_덱은_점_파일을_SI_로_옮긴다() -> None:
    deck = _deck("동역학_진자")
    assert deck["format"] == deck_io.FORMAT
    assert deck["export_units"] == "mm_n_tonne"
    body = deck["bodies"][0]
    # 3.10054e-4 t → kg, 무게중심 mm → m(README ①).
    assert body["mass"] == pytest.approx(0.310054, rel=1e-5)
    assert body["center"][2] == pytest.approx(0.005)
    joint = deck["joints"][0]
    assert (joint["kind"], joint["base"], joint["action"]) == ("revolute", "ground", "막대")
    assert joint["origin"] == pytest.approx([0.0, 0.0, 0.005])
    assert joint["axes"][2] == pytest.approx([0.0, 0.0, 1.0])
    assert deck["gravity"]["vector"] == pytest.approx([0.0, -9.80665, 0.0])
    assert [one["kind"] for one in deck["histories"]] == ["body_motion", "joint_reaction"]
    assert deck["warnings"] == []


def test_막힌_기구는_덱을_짓지_않는다() -> None:
    payload = _view("동역학_진자")
    payload["conditions"]["joints"] = []
    payload["conditions"]["histories"] = []
    with pytest.raises(StageFailure) as caught:
        deck_io.build(read(payload), export_units="mm_n_tonne")
    assert caught.value.code == "mechanism_invalid"
    assert "조인트가 하나도 없습니다" in caught.value.message


# --- 중복 구속 · 구속 잔차 ------------------------------------------------------------------


def test_평면_크랭크를_3D_조인트로_지으면_중복_구속이_셋이다() -> None:
    """README ② — 면 밖 반력 성분은 하나로 정해지지 않는다. Exudyn 도 셋이라 한다(실측)."""
    redundant, loose = mechanism_checks.undetermined(_deck("동역학_슬라이더크랭크"))
    assert redundant == 3
    assert loose["크랭크 핀"] == ["force.z", "moment.x", "moment.y"]
    assert loose["미끄럼"] == ["force.y", "moment.x", "moment.z"]
    for folder in ("동역학_진자", "동역학_비대칭회전체"):
        assert mechanism_checks.undetermined(_deck(folder)) == (0, {})


def test_조인트가_풀이_중_떨어지면_mechanism_invalid_로_멈춘다(tmp_path: Path) -> None:
    deck = _deck("동역학_진자")
    arrays = history_io.still(deck)
    assert mechanism_checks.too_loose(mechanism_checks.residual(deck, arrays)) is None
    # 막대가 피벗에서 1 mm 떨어졌다 — 풀이가 조인트를 못 지킨 것이다.
    arrays["body.0.position"] = arrays["body.0.position"] + np.array([0.001, 0.0, 0.0])
    deck_io.write(deck, tmp_path)
    history_io.write(tmp_path / history_io.HISTORIES_NAME, arrays, {"redundant": 0})
    with pytest.raises(StageFailure) as caught:
        mechanism_extract.extract(MultibodySpec(), tmp_path)
    assert caught.value.code == "mechanism_invalid"
    assert "조인트 「피벗」" in caught.value.message
    assert "1 mm" in caught.value.message
    assert not (tmp_path / mechanism_extract.RESULT_NAME).exists()


def test_Exudyn_의_객체_번호를_우리_이름으로_바꾼다() -> None:
    built = exudyn_adapter._Built()
    built.names = {1: "파트 「막대」", 3: "조인트 「피벗」"}
    said = exudyn_adapter._named("Error in object 3: marker 7 invalid; Object number 1", built)
    assert said == "Error in 조인트 「피벗」: marker 7 invalid; 파트 「막대」"
    # 모르는 번호는 그대로 둔다(짐작하지 않는다).
    assert exudyn_adapter._named("object 9 failed", built) == "object 9 failed"


# --- result.json 의 모양 --------------------------------------------------------------------


def test_결과는_내보내기_단위로_시간_이력을_싣는다() -> None:
    deck = _deck("동역학_슬라이더크랭크")
    meta = {"solver": "exudyn", "solver_version": "1.14.6", "redundant": 3, "dof": 0}
    result = mechanism_extract.build_result(deck, history_io.still(deck), meta)
    assert result["recipe"] == "multibody"
    assert result["units"]["length"] == "mm"
    assert result["units"]["moment"] == "N*mm"
    assert len(result["time"]) == 1101
    assert result["time"][:2] == [0.0, 0.002]
    kinds = [one["type"] for one in result["histories"]]
    assert kinds == ["body_motion", "driver_effort", "joint_reaction"]
    motion, effort, reaction = result["histories"]
    # 피스톤의 무게중심은 처음에 (160, 0, 27) mm — 바디 운동은 전역 성분, 처음 자리 기준.
    assert motion["start"] == pytest.approx([160.0, 0.0, 27.0])
    assert motion["frame"] == "global"
    assert set(motion["displacement"]) == {"x", "y", "z"}
    assert effort["unit"] == "N*mm"
    assert effort["undetermined"] is False
    assert (reaction["joint"], reaction["base"], reaction["on"]) == (
        "크랭크 핀",
        "크랭크",
        "링크",
    )
    # 중복 구속으로 하나로 정해지지 않는 성분 — 화면이 흐리게 그린다.
    assert reaction["undetermined"] == ["force.z", "moment.x", "moment.y"]
    assert result["bodies"][0]["mass"] == pytest.approx(8.63083e-5, rel=1e-5)
    # Exudyn 의 중복 구속 수가 우리 셈과 다르면 가리지 못한 것이다 — 비워 두고 알린다.
    other = mechanism_extract.build_result(deck, history_io.still(deck), {"redundant": 2})
    assert other["histories"][2]["undetermined"] is None
    assert any("가리지 못했습니다" in one for one in other["warnings"])


def test_같은_이력은_같은_바이트다(tmp_path: Path) -> None:
    deck = _deck("동역학_진자")
    for name in ("a.npz", "b.npz"):
        history_io.write(tmp_path / name, history_io.still(deck), {"steps": 3000})
    assert (tmp_path / "a.npz").read_bytes() == (tmp_path / "b.npz").read_bytes()
    arrays, meta = history_io.read(tmp_path / "a.npz")
    assert meta == {"steps": 3000}
    assert arrays["body.0.rotation"].shape == (601, 9)


# --- 가짜 실행기 · 실행기의 자리 -----------------------------------------------------------


def test_가짜_실행기는_다물체를_진짜_덱_추출로_끝까지_밟는다(tmp_path: Path) -> None:
    (tmp_path / "input.step").write_text(STEP, encoding="utf-8")
    (tmp_path / mechanism_build.TOPOLOGY_NAME).write_text(
        json.dumps(_view("동역학_슬라이더크랭크"), ensure_ascii=False), encoding="utf-8"
    )
    spec = parse_spec({"recipe": "multibody"}).model_dump()
    kinds: list[str] = []
    for stage in STAGES:
        done = FakeExecutor().run(StageContext(stage=stage, spec=spec, workdir=tmp_path))
        kinds.extend(one.kind for one in done.artifacts)
        if stage == "modeling":
            # 그륍러 셈 — 6 x 3 - (5 + 5 + 5 + 5 + 1 구동) + 중복 3 = 0.
            assert (done.summary["dof"], done.summary["redundant"]) == (0, 3)
            assert done.summary["mass_kg"] == pytest.approx(0.321, rel=1e-3)
    assert kinds == ["mechanism", "histories", "result_json"]
    result = json.loads((tmp_path / mechanism_extract.RESULT_NAME).read_text("utf-8"))
    assert (result["recipe"], result["solver"], result["solver_version"]) == (
        "multibody",
        "exudyn",
        "fake",
    )


def test_windows_bridge_는_Exudyn_을_WSL_에서_돌린다(tmp_path: Path) -> None:
    """CalculiX 처럼 — Windows 파이썬에는 Exudyn 이 없다(그쪽은 Ansys 의 자리다)."""
    options = SubprocessOptions(python=Path("/mnt/c/python/python.exe"))
    bridge = SubprocessExecutor("windows-bridge", options, windows=True)
    for solver, here in (("exudyn", True), ("calculix", True), ("ansys", False)):
        ctx = StageContext(stage="solving", spec={"solver": solver}, workdir=tmp_path)
        assert bridge._here(ctx) is here


# --- 솔버 짝 --------------------------------------------------------------------------------


def test_레시피와_솔버의_짝이_안_맞으면_까닭을_말한다() -> None:
    assert choices_of("multibody", "solver") == ("exudyn", "ansys")
    assert choices_of("modal", "solver") == ("ansys", "calculix")
    assert choices_of("multibody", "solve_on") == ("local",)
    assert solver_problem("multibody", "exudyn") == ""
    assert solver_problem("multibody", None) == ""
    assert solver_problem("modal", "calculix") == ""
    # Mechanical 대조(M-5)가 열렸다 — 다물체를 `ansys` 로 걸 수 있다(Ansys 워커가 집는다).
    assert solver_problem("multibody", "ansys") == ""
    assert NOT_YET == {}
    calculix = solver_problem("multibody", "calculix")
    # 칸 이름표는 작은 꺾쇠 따옴표 — CompCore 의 문구 규칙.
    assert calculix == (
        "\u2018calculix\u2019 는 다물체 동역학을 풀지 않습니다."
        " \u2018exudyn\u2019 을 고르십시오."
    )
    assert "다물체 동역학만" in solver_problem("static", "exudyn")
    # CompCore 에 보이는 문장 — 줄표를 쓰지 않는다.
    for said in (calculix, solver_problem("modal", "exudyn")):
        assert "—" not in said


def test_저장된_다물체_스펙은_솔버_칸이_없어도_Ansys_로_읽지_않는다() -> None:
    """솔버 칸이 없는 옛 작업은 Ansys 다 — 구조 해석만. 다물체는 그 칸이 생긴 뒤에 왔다."""
    multibody = parse_stored_spec({"recipe": "multibody"})
    assert isinstance(multibody, MultibodySpec)
    assert multibody.solver == "exudyn"
    assert parse_stored_spec({"recipe": "modal", "material": _material()}).solver == "ansys"


def _material() -> dict[str, Any]:
    return {
        "name": "SS400",
        "youngs_modulus_gpa": 200,
        "poisson_ratio": 0.3,
        "density_kg_m3": 7850,
    }


def test_덱을_다시_지어도_같은_바이트다(tmp_path: Path) -> None:
    """같은 점 → 같은 덱(재현성의 앞쪽 반). 풀이의 반은 `tests/multibody` 가 본다."""
    payload = _view("동역학_비대칭회전체")
    for name in ("a", "b"):
        folder = tmp_path / name
        folder.mkdir()
        (folder / mechanism_build.TOPOLOGY_NAME).write_text(
            json.dumps(copy.deepcopy(payload), ensure_ascii=False), encoding="utf-8"
        )
        mechanism_build.make_deck(folder)
    assert (tmp_path / "a" / deck_io.DECK_NAME).read_bytes() == (
        tmp_path / "b" / deck_io.DECK_NAME
    ).read_bytes()
