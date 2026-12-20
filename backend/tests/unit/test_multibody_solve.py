"""다물체를 푸는 길의 **Exudyn 없이 보는 부분**(ADR 0017 의 M-2 · M-4a) — 기구 덱(판 2) ·
시간 간격 · 구동의 자리와 빠르기 · 중복 구속 · 구속 잔차 · `result.json` 의 모양 · 가짜
실행기 · 솔버 짝 규칙 · Mechanical 대조가 아직 받지 않는 종류의 뒤 받침.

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
from app.core.multibody import read as multibody_read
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


def _view(folder: str, point: int = 1, case: str | None = None) -> dict[str, Any]:
    raw = json.loads((DOE / folder / "points" / f"p{point:04d}.json").read_text("utf-8"))
    found, broken = cases.chains(raw)
    assert not broken and (len(found) == 1 or case is not None)
    for chain in found:
        viewed = cases.view(raw, chain)
        assert viewed is not None
        if case is None or viewed["conditions"]["case"]["name"] == case:
            return viewed
    raise AssertionError(f"케이스 「{case}」 가 없다")


def _deck(folder: str, point: int = 1, case: str | None = None) -> dict[str, Any]:
    return deck_io.build(read(_view(folder, point, case)), export_units="mm_n_tonne")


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
        assert deck_io.drive(driver, t)[0] == pytest.approx(omega * t * t / 0.4)
    for t in (0.2, 0.7, 2.2):
        assert deck_io.drive(driver, t)[0] == pytest.approx(omega * (t - 0.1))
    assert deck_io.drive(driver, 0.1)[1] == pytest.approx(omega / 2)
    assert deck_io.drive(driver, 1.0)[1] == pytest.approx(omega)


@pytest.mark.parametrize(
    ("case", "at", "place", "speed"),
    [
        # 가속도 2000 mm/s² 상수 — 정지에서: y = a t² / 2, v = a t.
        ("가속도", 0.5, 0.25, 1.0),
        # 속도 500 mm/s 를 0.5 s 동안 올림 — y(0.5) = 125 mm, 그 뒤 500 mm/s.
        ("속도", 0.25, 0.03125, 0.25),
        ("속도", 1.0, 0.375, 0.5),
        # 변위 100 mm x [[0, 0], [1, 1]] — 자리는 값 x 배율, 빠르기는 그 기울기.
        ("변위", 0.5, 0.05, 0.1),
        ("변위", 1.5, 0.1, 0.0),
    ],
)
def test_미끄럼_구동의_자리와_빠르기는_처음_자세_정지에서_잰다(
    case: str, at: float, place: float, speed: float
) -> None:
    """README ⑧ — 덱의 구동 값은 SI(m · m/s · m/s²)다(M-4 설계 2장, CompCore Q3)."""
    driver = _deck("동역학_연직피스톤", case=case)["drivers"][0]
    assert deck_io.drive(driver, at) == pytest.approx((place, speed))


def test_각가속도_구동은_정지에서_두_번_적분한다() -> None:
    """README ⑥ 「돌리며 떨어뜨리기」 — 4 rad/s² 상수: θ = 2 t², ω = 4 t."""
    driver = _deck("동역학_원통구동둘", case="돌리며 떨어뜨리기")["drivers"][0]
    for t in (0.0, 0.25, 0.5):
        assert deck_io.drive(driver, t) == pytest.approx((2 * t * t, 4 * t))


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
    assert "조인트도 힘 요소도 하나도 없습니다" in caught.value.message


def test_덱_판_2_는_구동_힘_요소_바디_외력_처음_속도를_SI_로_싣는다() -> None:
    cylinder = _deck("동역학_원통구동둘", case="구동 둘")
    # 판 2 — 앞 이름은 플랫폼 이름이라 시험에 박지 않는다(`test_boundaries`).
    assert cylinder["format"] == deck_io.FORMAT and deck_io.FORMAT.endswith(".mechanism/2")
    assert cylinder["joints"][0]["drivers"] == ["돌림", "올림"]
    assert [
        (one["kind"], one["value"], one["unit"], one["written"]) for one in cylinder["drivers"]
    ] == [
        ("angular_velocity", 6.0, "rad/s", 6.0),
        ("velocity", pytest.approx(0.2), "mm/s", 200.0),
    ]
    assert cylinder["initial"] == {"project": False}
    # 스프링 — 자유 길이를 비우면 처음 거리(40 mm)로 채운다. 예하중은 N.
    (spring,) = _deck("동역학_스프링예하중")["force_elements"]
    assert spring["free_length"] == pytest.approx(0.04)
    assert (spring["preload"], spring["stiffness"], spring["damping"]) == (
        2.0,
        pytest.approx(400.0),
        pytest.approx(5.0),
    )
    assert spring["base_point"] == pytest.approx([0.0, 0.0, 0.0])
    assert spring["action_point"] == pytest.approx([0.04, 0.0, 0.0])
    # 부싱 — 틀은 base(팔)에 붙는다, 축마다 강성 · 감쇠.
    (bushing,) = _deck("동역학_부싱")["force_elements"]
    assert (bushing["base"], bushing["action"]) == ("팔", "추")
    assert bushing["stiffness"] == pytest.approx([4000.0, 1000.0, 4000.0])
    assert bushing["axes"][0] == pytest.approx([0.866025, 0.5, 0.0])
    # 바디 외력 — 전역에 고정한 벡터(N)와 거는 자리(m).
    (load,) = _deck("동역학_바디외력")["body_loads"]
    assert (load["kind"], load["body"]) == ("force", "막대")
    assert load["vector"] == pytest.approx([0.0, 2.0, 0.0])
    assert load["origin"] == pytest.approx([0.18, 0.0, 0.005])
    # 처음 속도 — 파트마다 전역 병진 속도, 투영을 켠다.
    initial = _deck("동역학_처음속도진자")
    assert initial["bodies"][0]["velocity"] == pytest.approx([0.5, 0.0, 0.0])
    assert initial["initial"] == {"project": True}


@pytest.mark.parametrize(
    ("folder", "case"),
    [
        ("동역학_원통구동둘", "구동 둘"),
        ("동역학_연직피스톤", "변위"),
        ("동역학_회전각진자", None),
    ],
)
def test_구동이_정하는_성분은_중복_구속도_반력도_아니다(folder: str, case: str | None) -> None:
    """구동은 그 축을 묶는다 — 자유도 0 · 중복 0, 반력의 그 성분은 0 이고 구동 이력에 있다
    (`driven_by`)."""
    deck = _deck(folder, case=case)
    assert mechanism_checks.undetermined(deck) == (0, {})
    assert mechanism_checks.freedom(deck)["dof"] == 0
    result = mechanism_extract.build_result(
        deck, history_io.still(deck), {"redundant": 0, "dof": 0}
    )
    turning = {one["name"]: deck_io.turns(one) for one in deck["drivers"]}
    reaction = next(one for one in result["histories"] if one["type"] == "joint_reaction")
    assert reaction["driven_by"] == {
        ("moment.z" if turns else "force.z"): name for name, turns in turning.items()
    }
    assert reaction["undetermined"] == []
    for effort in (one for one in result["histories"] if one["type"] == "driver_effort"):
        assert (effort["quantity"], effort["unit"]) == (
            ("torque", "N*mm") if turning[effort["driver"]] else ("force", "N")
        )


def test_처음_속도를_투영했으면_결과에_적고_알린다() -> None:
    deck = _deck("동역학_처음속도진자")
    arrays = history_io.still(deck)
    meta = {"redundant": 0, "initial_velocities_projected": True}
    result = mechanism_extract.build_result(deck, arrays, meta)
    # 제자리 이력의 0 s 속도는 0 — 준 값(0.5 m/s)과 다르니 투영이 바꾼 파트다.
    assert result["checks"]["initial_velocity"] == {"projected": True, "changed": ["막대"]}
    assert any(one.startswith("처음 속도가 조인트와 맞지 않아") for one in result["warnings"])
    # 처음 속도 줄이 없으면 칸째 없다.
    plain = _deck("동역학_진자")
    result = mechanism_extract.build_result(plain, history_io.still(plain), {"redundant": 0})
    assert "initial_velocity" not in result["checks"]


def test_속도_구동이_0_이_아닌_값에서_시작하면_결과의_경고에_실린다() -> None:
    """CompCore 의 답(Q3 덧붙임) — 막지 않고 알린다. 읽기의 알림이 덱 · 결과까지 간다."""
    payload = _view("동역학_연직피스톤", case="속도")
    payload["conditions"]["drivers"][0]["time_table"] = []
    deck = deck_io.build(read(payload), export_units="mm_n_tonne")
    said = (
        "구동 「구동」 — 0 이 아닌 속도에서 시작합니다. 구동은 정지에서 출발하므로 첫 순간에"
        " 큰 힘이 생깁니다(시간 곡선을 0 에서 올리기를 권합니다)."
    )
    assert deck["warnings"] == [said]
    result = mechanism_extract.build_result(deck, history_io.still(deck), {"redundant": 0})
    assert said in result["warnings"]


def test_부싱의_큰_상대_회전과_스프링이_너무_줄면_알린다() -> None:
    deck = _deck("동역학_부싱")
    arrays = history_io.still(deck)
    arrays["element.0.rotation"] = arrays["element.0.rotation"] + np.array([0.0, 0.0, 0.2])
    result = mechanism_extract.build_result(deck, arrays, {"redundant": 0})
    assert any("부싱 「고무」 의 상대 회전이 0.2 rad" in one for one in result["warnings"])

    deck = _deck("동역학_스프링예하중")
    arrays = history_io.still(deck)
    arrays["element.0.length"] = arrays["element.0.length"] * 0.005
    result = mechanism_extract.build_result(deck, arrays, {"redundant": 0})
    assert any("스프링 「누름 스프링」 의 길이가" in one for one in result["warnings"])


@pytest.mark.parametrize(
    ("folder", "case", "kinds"),
    [
        ("동역학_스프링예하중", None, ["force_element"]),
        ("동역학_원통구동둘", "구동 둘", ["driver"]),
        ("동역학_처음속도진자", None, ["initial"]),
    ],
)
def test_Mechanical_대조의_모델링은_받지_않는_종류를_까닭으로_멈춘다(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    folder: str,
    case: str | None,
    kinds: list[str],
) -> None:
    """작업 만들기 · DOE 가져오기가 먼저 막는다 — 덱 짓기는 뒤 받침이다(가짜 실행기도 같다).
    M-4c 부터 Mechanical 대조는 계약 전부를 받아 덱을 짓고(아래), 받는 표가 좁으면(M-4b 까지의
    회전 구동 셋 · 힘 요소 없음 · 처음 속도 없음으로 좁혀 본다) 까닭으로 멈춘다."""
    (tmp_path / mechanism_build.TOPOLOGY_NAME).write_text(
        json.dumps(_view(folder, case=case), ensure_ascii=False), encoding="utf-8"
    )
    assert mechanism_build.make_deck(tmp_path, solver="ansys")["format"] == deck_io.FORMAT
    (tmp_path / deck_io.DECK_NAME).unlink()
    narrow = {
        **multibody_read.ANSYS_GROUPS,
        "drivers": multibody_read.ROTATION_DRIVERS,
        "force_elements": (),
    }
    monkeypatch.setitem(multibody_read.SOLVERS, "ansys", (narrow, ()))
    with pytest.raises(StageFailure) as caught:
        mechanism_build.make_deck(tmp_path, solver="ansys")
    assert caught.value.code == "mechanism_invalid"
    assert "Mechanical 대조가 아직 받지 않습니다" in caught.value.message
    assert caught.value.details == {"solver": "ansys", "kinds": kinds}
    assert not (tmp_path / deck_io.DECK_NAME).exists()
    # Exudyn 으로는 짓는다.
    assert mechanism_build.make_deck(tmp_path)["format"] == deck_io.FORMAT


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


@pytest.mark.parametrize("kind", ["fixed", "translational"])
def test_여섯_자리로_잘린_좌표계_축이어도_붙어_있는_조인트는_떨어졌다고_하지_않는다(
    kind: str,
) -> None:
    """점 파일의 좌표계 축은 여섯 자리다 — 부싱 픽스처의 30° 틀이 (0.866025, 0.5, 0) 이라 정규
    직교에서 7e-7 어긋난다. 두 틀의 상대 회전을 arccos((tr R - 1)/2) 로 재면 그 어긋남이
    √(2 · 7e-7) = 0.00118 rad 로 커져, 붙어 있는 고정 · 미끄럼이 0 s 부터 문턱(1e-6 rad)을
    넘었다(M-4c 의 파트끼리 조인트에서 찾음). 잔차는 틀을 가장 가까운 회전으로 고쳐 잰다."""
    view = _view("동역학_부싱")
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
    deck = deck_io.build(read(view), export_units="mm_n_tonne")
    axes = np.asarray(deck["joints"][1]["axes"], dtype=float)
    assert float(np.max(np.abs(axes @ axes.T - np.eye(3)))) > 1e-7  # 잘린 축 그대로 싣는다
    arrays = {key: np.asarray(value)[:1] for key, value in history_io.still(deck).items()}
    found = mechanism_checks.residual(deck, arrays)
    assert found["joints"]["잇기"][1] < mechanism_checks.RESIDUAL_ANGLE_RAD / 10
    assert mechanism_checks.too_loose(found) is None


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


@pytest.mark.parametrize(
    "folder",
    ["동역학_비대칭회전체", "동역학_부싱", "동역학_스프링예하중", "동역학_처음속도진자"],
)
def test_덱을_다시_지어도_같은_바이트다(tmp_path: Path, folder: str) -> None:
    """같은 점 → 같은 덱(재현성의 앞쪽 반). 풀이의 반은 `tests/multibody` 가 본다."""
    payload = _view(folder)
    for name in ("a", "b"):
        made = tmp_path / name
        made.mkdir()
        (made / mechanism_build.TOPOLOGY_NAME).write_text(
            json.dumps(copy.deepcopy(payload), ensure_ascii=False), encoding="utf-8"
        )
        mechanism_build.make_deck(made)
    assert (tmp_path / "a" / deck_io.DECK_NAME).read_bytes() == (
        tmp_path / "b" / deck_io.DECK_NAME
    ).read_bytes()
