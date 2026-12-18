"""다물체의 **견줄 값** — 시간 이력을 이력마다 한 수로(ADR 0017 M-3, `app/core/values.py`).

스터디 비교 · CSV · 다변수 분석 · MCP `/values` 가 같은 값을 본다. 여기서 못 박는 것:

- 이력마다 크기의 시간 최대 — 조인트 반력(힘 N · 모멘트 N·mm), 구동 토크(회전 구동, 최대 ·
  RMS, N·mm) · 구동 힘(미끄럼 구동, 최대 · RMS, N — M-4a), 바디 운동(변위 mm · 속도 mm/s ·
  가속도 mm/s²). 결과의 단위(SI 로 내보낸 점이면 m · N*m)를 옮긴다 — 모르는 단위면 비운다.
- **정해지지 않은 성분**(중복 구속)은 빼고 잰다. 남은 성분이 내내 0 이면(자유 축뿐) 모름이다.
  성분을 가리지 못한 결과(`undetermined` 가 없음)는 중복 구속이 있으면 그 조인트를 비운다.
- 값이 빈 시각(`null` — Mechanical 은 0 s 의 반력 · 가속도를 모른다)은 건너뛴다.
"""

from __future__ import annotations

import math
import uuid
from typing import Any

from app.core import values
from app.modules.simulations import analysis, services
from app.modules.simulations.schemas import StudyOut, StudyPointOut

MM = {
    "system": "mm_n_tonne",
    "time": "s",
    "length": "mm",
    "velocity": "mm/s",
    "acceleration": "mm/s^2",
    "force": "N",
    "moment": "N*mm",
}
SI = {
    "system": "si",
    "time": "s",
    "length": "m",
    "velocity": "m/s",
    "acceleration": "m/s^2",
    "force": "N",
    "moment": "N*m",
}


def _vector(x: list[Any], y: list[Any], z: list[Any]) -> dict[str, list[Any]]:
    return {"x": x, "y": y, "z": z}


def _result(histories: list[dict[str, Any]], **extra: Any) -> dict[str, Any]:
    return {
        "recipe": "multibody",
        "solver": "exudyn",
        "units": MM,
        "time": [0.0, 0.5, 1.0],
        "histories": histories,
        "checks": {"dof": 0, "redundant": 3},
        **extra,
    }


#: 슬라이더 크랭크의 크랭크 핀 — 중복 구속 셋이 면 밖 성분(Fz · Mx · My)을 가린다. Mz 는 회전
#: 조인트가 묶지 않는 자유 축이라 내내 0 이다.
PIN = {
    "type": "joint_reaction",
    "joint": "크랭크 핀",
    "frame": "핀B",
    "base": "크랭크",
    "on": "링크",
    "force": _vector([3.0, -6.0, 0.0], [4.0, 8.0, 1.0], [99.0, 99.0, 99.0]),
    "moment": _vector([50.0, 50.0, 50.0], [7.0, 7.0, 7.0], [0.0, 0.0, 0.0]),
    "undetermined": ["force.z", "moment.x", "moment.y"],
}
#: 비대칭 회전체의 회전 조인트 — 구동이 걸려 Z 모멘트는 0 이고 그 값은 구동 토크다.
DRIVEN = {
    "type": "joint_reaction",
    "joint": "회전",
    "frame": "회전축",
    "base": "ground",
    "on": "회전체",
    "force": _vector([0.0, 0.1, 0.0], [0.0, 0.0, 0.0], [0.0, 0.0, 0.0]),
    "moment": _vector([3.0, 0.0, -6.0], [4.0, 0.0, 8.0], [0.0, 0.0, 0.0]),
    "undetermined": [],
    "driven_by": {"moment.z": "모터"},
}
TORQUE = {
    "type": "driver_effort",
    "driver": "모터",
    "joint": "크랭크 축",
    "quantity": "torque",
    "unit": "N*mm",
    "value": [3.0, -4.0, 0.0],
    "undetermined": False,
}
MOTION = {
    "type": "body_motion",
    "body": "피스톤",
    "at": None,
    "frame": "global",
    "start": [0.0, 0.0, 0.0],
    "displacement": _vector([0.0, 30.0, 80.0], [0.0, 40.0, 0.0], [0.0, 0.0, 0.0]),
    "velocity": _vector([0.0, 3.0, 0.0], [0.0, 4.0, 0.0], [0.0, 0.0, 0.0]),
    "acceleration": _vector([1.0, 0.0, 0.0], [0.0, 0.0, -2.0], [0.0, 0.0, 0.0]),
    "angular_velocity": _vector([0.0] * 3, [0.0] * 3, [0.0] * 3),
    "angular_acceleration": _vector([0.0] * 3, [0.0] * 3, [0.0] * 3),
}


def test_이력마다_크기의_시간_최대를_꺼낸다() -> None:
    found = values.read(_result([PIN, DRIVEN, TORQUE, MOTION]))
    # 핀의 힘은 면 안 성분(Fx, Fy)만 — Fz(99, 정해지지 않음)를 넣으면 99 가 된다.
    assert found.joint_force_n == {"크랭크 핀": 10.0, "회전": 0.1}
    # 핀의 모멘트는 정해진 성분이 자유 축(Mz)뿐이라 모름 — 0 으로 적지 않는다.
    assert "크랭크 핀" not in found.joint_moment_nmm
    # 구동이 걸린 조인트의 모멘트는 굽힘(Mx, My)만 남는다(Mz 는 구동 토크).
    assert found.joint_moment_nmm == {"회전": 10.0}
    assert found.driver_torque_nmm == {"모터": 4.0}
    assert math.isclose(found.driver_torque_rms_nmm["모터"], math.sqrt(25 / 3))
    assert found.motion_displacement_mm == {"피스톤": 80.0}
    assert found.motion_velocity_mm_s == {"피스톤": 5.0}
    assert found.motion_acceleration_mm_s2 == {"피스톤": 2.0}
    # 구조 해석의 칸은 비어 있다.
    assert found.max_displacement_mm is None and found.probes_mm == {}


def test_SI_로_내보낸_점도_N_mm_와_mm_로_맞추고_모르는_단위는_비운다() -> None:
    si = values.read(_result([PIN, {**TORQUE, "unit": "N*m"}, MOTION], units=SI))
    assert si.joint_force_n == {"크랭크 핀": 10.0}
    assert si.driver_torque_nmm == {"모터": 4000.0}
    assert si.motion_displacement_mm == {"피스톤": 80000.0}
    assert si.motion_velocity_mm_s == {"피스톤": 5000.0}
    assert si.motion_acceleration_mm_s2 == {"피스톤": 2000.0}
    odd = values.read(
        _result(
            [PIN, {**TORQUE, "unit": "lbf*in"}, MOTION],
            units={**MM, "force": "lbf", "length": "in", "acceleration": "g"},
        )
    )
    assert odd.joint_force_n == {} and odd.driver_torque_nmm == {}
    assert odd.motion_displacement_mm == {} and odd.motion_acceleration_mm_s2 == {}
    assert odd.motion_velocity_mm_s == {"피스톤": 5.0}


def test_가리지_못한_반력은_중복_구속이_있으면_비운다() -> None:
    unsure = {**PIN, "undetermined": None}
    torque = {**TORQUE, "undetermined": None}
    found = values.read(_result([unsure, torque]))
    assert found.joint_force_n == {} and found.joint_moment_nmm == {}
    assert found.driver_torque_nmm == {}
    # 중복 구속이 없으면 가릴 것이 없다 — 칸이 없는 결과(다른 솔버)도 모든 성분을 쓴다.
    plain = {key: value for key, value in PIN.items() if key != "undetermined"}
    bare = {key: value for key, value in TORQUE.items() if key != "undetermined"}
    whole = values.read(_result([plain, bare], checks={"dof": 1, "redundant": 0}))
    assert whole.joint_force_n == {"크랭크 핀": math.sqrt(6**2 + 8**2 + 99**2)}
    assert whole.joint_moment_nmm == {"크랭크 핀": math.sqrt(50**2 + 7**2)}
    assert whole.driver_torque_nmm == {"모터": 4.0}
    # 구동 토크가 정해지지 않았으면 비운다.
    stuck = values.read(_result([{**TORQUE, "undetermined": True}]))
    assert stuck.driver_torque_nmm == {} and stuck.driver_torque_rms_nmm == {}


def test_빈_시각은_건너뛰고_남는_시각이_없으면_비운다() -> None:
    """Mechanical 대조(M-5)는 0 s 의 반력 · 가속도를 모른다 — 그 점은 `null` 이다."""
    late = {
        **PIN,
        "force": _vector([None, -6.0, 0.0], [None, 8.0, 1.0], [None, 99.0, 99.0]),
    }
    motion = {
        **MOTION,
        "acceleration": _vector([None, 0.0, 0.0], [None, 0.0, -2.0], [None, 0.0, 0.0]),
    }
    torque = {**TORQUE, "value": [None, -4.0, 0.0]}
    found = values.read(_result([late, motion, torque]))
    assert found.joint_force_n == {"크랭크 핀": 10.0}
    assert found.motion_acceleration_mm_s2 == {"피스톤": 2.0}
    assert found.driver_torque_nmm == {"모터": 4.0}
    assert math.isclose(found.driver_torque_rms_nmm["모터"], math.sqrt(16 / 2))
    empty = {**PIN, "force": _vector([None] * 3, [None] * 3, [None] * 3)}
    assert values.read(_result([empty])).joint_force_n == {}
    # 성분의 길이가 어긋난 이력은 읽지 않는다(망가진 파일 — 짐작하지 않는다).
    broken = {**PIN, "force": _vector([1.0, 2.0], [1.0, 2.0, 3.0], [0.0])}
    assert values.read(_result([broken])).joint_force_n == {}


def test_미끄럼_구동은_힘으로_따로_꺼낸다() -> None:
    """미끄럼 구동의 `driver_effort` 는 `quantity: force`(N) — 토크 칸에 섞지 않는다."""
    push = {
        "type": "driver_effort",
        "driver": "구동",
        "joint": "미끄럼",
        "quantity": "force",
        "unit": "N",
        "value": [3.0, -4.0, 0.0],
        "undetermined": False,
    }
    found = values.read(_result([TORQUE, push], checks={"dof": 0, "redundant": 0}))
    assert found.driver_torque_nmm == {"모터": 4.0}
    assert found.driver_force_n == {"구동": 4.0}
    assert math.isclose(found.driver_force_rms_n["구동"], math.sqrt(25 / 3))
    assert "구동" not in found.driver_torque_nmm
    # SI 로 내보낸 점도 힘은 N 그대로, 모르는 힘 단위면 비운다.
    si = values.read(_result([push], units=SI, checks={"dof": 0, "redundant": 0}))
    assert si.driver_force_n == {"구동": 4.0}
    odd = values.read(_result([{**push, "unit": "lbf"}], units={**MM, "force": "lbf"}))
    assert odd.driver_force_n == {} and odd.driver_force_rms_n == {}
    # 정해지지 않은 구동 힘은 비운다.
    stuck = values.read(_result([{**push, "undetermined": True}]))
    assert stuck.driver_force_n == {}
    # 스터디 표의 열 — `driver-force:<구동>` · `driver-force-rms:<구동>`(N).
    points = [
        _point(1, 40, driver_force_n={"구동": 3.34}, driver_force_rms_n={"구동": 3.3}),
        _point(2, 50, driver_force_n={"구동": 3.05}, driver_force_rms_n={"구동": 2.9}),
    ]
    columns = analysis.columns_of(_study(points))
    assert [(one.key, one.label, one.unit) for one in columns if one.kind == "result"] == [
        ("driver-force:구동", "구동 구동 힘 최대", "N"),
        ("driver-force-rms:구동", "구동 구동 힘 RMS", "N"),
    ]
    head, rows = services.study_table(_study(points))
    at = head.index("구동 구동 힘 최대 (N)")
    assert head[at + 1] == "구동 구동 힘 RMS (N)"
    assert [row[at] for row in rows] == ["3.34", "3.05"]


def test_바디_운동은_고른_점이_있으면_바디_at_좌표계로_적는다() -> None:
    tip = {**MOTION, "at": "끝점"}
    found = values.read(_result([MOTION, tip]))
    assert set(found.motion_displacement_mm) == {"피스톤", "피스톤 @ 끝점"}
    assert values.motion_name(tip) == "피스톤 @ 끝점"


def _point(number: int, length: float, **found: Any) -> StudyPointOut:
    return StudyPointOut(
        simulation_id=uuid.uuid4(),
        number=number,
        params={"크랭크 길이": length},
        status="done",
        recipe="multibody",
        solver="exudyn",
        **found,
    )


def _study(points: list[StudyPointOut]) -> StudyOut:
    return StudyOut(
        study_id="s", name="크랭크", factors=["크랭크 길이"], recipe="multibody", points=points
    )


POINTS = [
    _point(
        1,
        40,
        joint_force_n={"크랭크 핀": 0.53},
        driver_torque_nmm={"모터": 16.9},
        driver_torque_rms_nmm={"모터": 4.87},
        motion_displacement_mm={"피스톤": 80.0},
        motion_velocity_mm_s={"피스톤": 265.0},
        motion_acceleration_mm_s2={"피스톤": 2399.0},
    ),
    # 둘째 점은 반력을 가리지 못했다 — 그 칸만 빈다.
    _point(
        2,
        50,
        driver_torque_nmm={"모터": 21.0},
        driver_torque_rms_nmm={"모터": 6.1},
        motion_displacement_mm={"피스톤": 100.0},
        motion_velocity_mm_s={"피스톤": 331.0},
        motion_acceleration_mm_s2={"피스톤": 3010.0},
    ),
]


def test_다변수_분석의_열은_이력마다_한_열이고_값이_없는_열은_뺀다() -> None:
    columns = analysis.columns_of(_study(POINTS))
    results = [(one.key, one.label, one.unit) for one in columns if one.kind == "result"]
    assert results == [
        ("joint-force:크랭크 핀", "조인트 크랭크 핀 반력 최대", "N"),
        ("driver-torque:모터", "구동 모터 토크 최대", "N·mm"),
        ("driver-torque-rms:모터", "구동 모터 토크 RMS", "N·mm"),
        ("motion:피스톤", "바디 피스톤 변위 최대", "mm"),
        ("motion-velocity:피스톤", "바디 피스톤 속도 최대", "mm/s"),
        ("motion-acceleration:피스톤", "바디 피스톤 가속도 최대", "mm/s²"),
    ]
    found = analysis.analyze(
        _study(POINTS), objective="driver-torque:모터", goal="min", where=[]
    )
    assert found.choice is not None and found.choice.best is not None
    assert found.choice.best.number == 1


def test_스터디_CSV_는_화면과_같은_열을_단위와_함께_낸다() -> None:
    head, rows = services.study_table(_study(POINTS))
    assert head[: len(head) - 3][-6:] == [
        "조인트 크랭크 핀 반력 최대 (N)",
        "구동 모터 토크 최대 (N·mm)",
        "구동 모터 토크 RMS (N·mm)",
        "바디 피스톤 변위 최대 (mm)",
        "바디 피스톤 속도 최대 (mm/s)",
        "바디 피스톤 가속도 최대 (mm/s²)",
    ]
    at = head.index("조인트 크랭크 핀 반력 최대 (N)")
    assert [row[at] for row in rows] == ["0.53", ""]
    assert rows[0][head.index("해석 종류")] == "multibody"
