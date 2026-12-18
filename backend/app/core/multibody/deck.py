"""기구 덱(`mechanism.json`) — 다물체의 모델링이 남기는 **솔버 중립 입력**(ADR 0017).

CalculiX 의 `.inp` 자리다. 점 파일을 읽은 기구(`read.Mechanism`)를 SI(kg · m · s · rad · N)로
한 장에 적는다 — 사람이 열어 보고, 풀이(`exudyn_adapter`)와 추출(`extract`)이 이것만 읽는다.
**같은 덱을 두 솔버가 읽게** 하려고(Mechanical 대조 M-5) 솔버의 말(마커 · 객체 번호 · ρ∞)은
싣지 않는다 — 그것은 어댑터 안에 있다.

## 시간 간격 — 출력 시각에 걸음이 꼭 떨어지게

출력은 `output_count` = N 이면 t = k · `end_time` / N(k = 0 … N)이다(CompCore ADR 0014 의 12).
걸음은 고정 간격이고(재현성), 출력 한 칸을 같은 크기의 걸음 n 개로 나눈다 — n 은 걸음이
`max_time_step` 을 넘지 않는 가장 작은 정수. 그래서 출력 시각이 늘 걸음 끝에 떨어진다(보간이
없다). `max_time_step` 이 비면 min(`end_time` / N, 1 ms) 다.

## 판 2(M-4a) — 무엇이 늘었나

- 조인트의 `drivers` — 그 조인트를 정하는 구동 이름의 목록(원통은 회전 하나 · 미끄럼 하나까지).
  구동은 `kind` · SI 값(회전 rad · rad/s · rad/s², 미끄럼 m · m/s · m/s²) · 배율 표다.
- `force_elements` — 스프링(두 끝 점 · 자유 길이 · 예하중 · 강성 · 감쇠, 자유 길이를 비웠으면
  처음 거리로 채운다)과 부싱(자리 · 축 · 여섯 성분의 강성 · 감쇠).
- `body_loads` — 거는 점(좌표계 원점) · 전역 고정 벡터(N · N·m) · 배율 표.
- 바디의 `velocity`(처음 속도, 전역 m/s)와 `initial.project` — 처음 속도 줄이 있을 때만 참이다
  (조인트와 맞지 않는 성분을 풀이가 투영한다). 없으면 판 1 의 풀이와 같은 모델이다.

구동의 자리 · 빠르기는 배율 표의 닫힌 꼴이다(`integrals` · `drive`) — 자리 구동은 값 x 배율,
속도 · 가속도 구동은 처음 자세 · 정지에서 적분한다(CompCore 에 청한 뜻 Q3).
"""

from __future__ import annotations

import json
import math
from itertools import pairwise
from pathlib import Path
from typing import Any

from app.core.multibody.read import GROUND, POSITION_DRIVERS, ROTATION_DRIVERS, Mechanism
from app.core.stages import StageFailure

#: 작업 폴더의 덱 이름.
DECK_NAME = "mechanism.json"
#: 덱의 판 — 칸을 바꾸면 올린다(읽는 쪽이 모르는 판을 조용히 읽지 않는다).
FORMAT = "simengbay.mechanism/2"
#: `max_time_step` 이 비었을 때의 상한(s) — CompCore ADR 0014 의 12.
DEFAULT_MAX_STEP = 1e-3


def time_plan(end: float, count: int, max_step: float | None) -> dict[str, Any]:
    """출력 칸 · 걸음 크기 · 걸음 수. 걸음은 출력 한 칸을 똑같이 나눈 것이다(머리말)."""
    interval = end / count
    limit = max_step if max_step is not None else min(interval, DEFAULT_MAX_STEP)
    # 1e-9 는 0.002 / 0.0005 = 4.0000000001 같은 셈 찌꺼기로 한 칸을 더 나누지 않으려고.
    per_output = max(1, math.ceil(interval / limit - 1e-9))
    return {
        "end": end,
        "output_count": count,
        "max_step": limit,
        "per_output": per_output,
        "step": interval / per_output,
        "steps": count * per_output,
    }


def build(mechanism: Mechanism, *, export_units: str) -> dict[str, Any]:
    """기구 → 덱. 막힌 것이 있는 기구는 받지 않는다(서비스가 만들기 전에 막는다)."""
    if mechanism.refused:
        raise StageFailure(
            "mechanism_invalid",
            "기구를 지을 수 없습니다: "
            + " · ".join(f"{one.what} — {one.why}" for one in mechanism.refused),
        )
    settings = mechanism.settings
    if settings is None:  # pragma: no cover - read 가 막는다
        raise StageFailure(
            "mechanism_invalid", "해석 설정(종료 시간 · 결과 저장 횟수)이 없습니다."
        )
    joints: list[dict[str, Any]] = []
    for joint in mechanism.joints:
        frame = mechanism.frame(joint.frame)
        assert frame is not None  # read 가 확인했다
        joints.append(
            {
                "name": joint.name,
                "kind": joint.kind,
                "base": joint.base,
                "action": joint.action,
                "frame": joint.frame,
                "origin": list(frame.origin_m),
                # 축 셋(전역 성분) — 원점이 조인트 자리, Z 가 회전축 · 미끄럼 방향.
                "axes": [list(frame.x_axis), list(frame.y_axis), list(frame.z_axis)],
                # 이 조인트를 정하는 구동(덱의 구동 차례) — 원통은 회전 · 미끄럼 하나씩까지.
                "drivers": [one.name for one in mechanism.drivers if one.joint == joint.name],
            }
        )
    histories: list[dict[str, Any]] = []
    for history in mechanism.histories:
        row: dict[str, Any] = {"kind": history.kind, "target": history.target}
        if history.kind == "body_motion":
            place = mechanism.frame(history.at) if history.at else None
            row["at"] = (
                {"frame": place.name, "origin": list(place.origin_m)} if place else None
            )
        histories.append(row)
    gravity = mechanism.gravity
    return {
        "format": FORMAT,
        "case": mechanism.case,
        "units": {"length": "m", "mass": "kg", "time": "s", "angle": "rad", "force": "N"},
        # 결과를 되돌릴 계 — 점 파일이 선언한 내보내기 단위계(`units.declared_in`).
        "export_units": export_units,
        "time": time_plan(
            settings.end_time_s, settings.output_count, settings.max_time_step_s
        ),
        "gravity": (
            {
                "name": gravity.name,
                "vector": [gravity.acceleration_m_s2 * one for one in gravity.direction],
            }
            if gravity is not None
            else None
        ),
        "bodies": [
            {
                "name": body.name,
                "mass": body.mass_kg,
                "center": list(body.center_m),
                # 무게중심 기준 · 전역 축 [Ixx, Iyy, Izz, Ixy, Iyz, Ixz]
                # (비대각 -∫, 부호 그대로).
                "inertia": list(body.inertia_kg_m2),
                # 처음 속도(전역 m/s) — 처음 속도 줄이 없으면 0(정지에서 출발).
                "velocity": list(mechanism.velocity_of(body.name) or (0.0, 0.0, 0.0)),
            }
            for body in mechanism.bodies
        ],
        "joints": joints,
        "drivers": [
            {
                "name": driver.name,
                "joint": driver.joint,
                "kind": driver.kind,
                "value": driver.value_si,
                "unit": driver.unit,
                "written": driver.value,
                "table": [list(pair) for pair in driver.table],
            }
            for driver in mechanism.drivers
        ],
        "force_elements": [_element(mechanism, one) for one in mechanism.force_elements],
        "body_loads": [
            {
                "name": load.name,
                "kind": load.kind,
                "body": load.body,
                "frame": load.frame,
                # 거는 점(처음 자리, 파트와 함께 움직인다)과 전역에 고정한 벡터(N · N·m).
                "origin": list(_origin(mechanism, load.frame)),
                "vector": list(load.vector_si),
                "table": [list(pair) for pair in load.table],
            }
            for load in mechanism.body_loads
        ],
        # 처음 속도 줄이 있을 때만 투영한다 — 없으면 판 1 과 같은 풀이다(바이트까지).
        "initial": {"project": bool(mechanism.initial)},
        "histories": histories,
        "warnings": [f"{one.what} — {one.why}" for one in mechanism.warnings],
    }


def _origin(mechanism: Mechanism, name: str) -> tuple[float, float, float]:
    frame = mechanism.frame(name)
    assert frame is not None  # read 가 확인했다
    return frame.origin_m


def _element(mechanism: Mechanism, element: Any) -> dict[str, Any]:
    """힘 요소 한 줄 — 스프링은 두 끝 점 · 자유 길이(비웠으면 처음 거리), 부싱은 자리 · 축."""
    out: dict[str, Any] = {
        "name": element.name,
        "kind": element.kind,
        "base": element.base,
        "action": element.action,
    }
    if element.kind == "spring_damper":
        start = _origin(mechanism, element.base_at)
        end = _origin(mechanism, element.action_at)
        out.update(
            {
                "base_frame": element.base_at,
                "action_frame": element.action_at,
                "base_point": list(start),
                "action_point": list(end),
                # 비웠으면 처음 자세의 두 끝 거리 — 예하중이 없으면 처음에 힘이 0 이다.
                "free_length": (
                    element.free_length_m
                    if element.free_length_m is not None
                    else math.dist(start, end)
                ),
                "preload": element.preload_n,
                "stiffness": element.stiffness[0],
                "damping": element.damping[0],
            }
        )
        return out
    frame = mechanism.frame(element.frame)
    assert frame is not None  # read 가 확인했다
    out.update(
        {
            "frame": element.frame,
            "origin": list(frame.origin_m),
            "axes": [list(frame.x_axis), list(frame.y_axis), list(frame.z_axis)],
            "stiffness": list(element.stiffness),
            "damping": list(element.damping),
            "rotational_stiffness": list(element.rotational_stiffness),
            "rotational_damping": list(element.rotational_damping),
        }
    )
    return out


def write(deck: dict[str, Any], workdir: Path) -> Path:
    """줄 끝은 늘 LF — Mechanical 대조는 Windows 파이썬이 덱을 써서(windows-bridge) CRLF 가
    되면 같은 점의 덱이 솔버마다 바이트가 달라진다(M-5 실측)."""
    path = workdir / DECK_NAME
    path.write_text(
        json.dumps(deck, ensure_ascii=False, indent=2), encoding="utf-8", newline="\n"
    )
    return path


def load(workdir: Path) -> dict[str, Any]:
    """작업 폴더의 덱. 없거나 모르는 판이면 모델링이 남긴 것이 없는 것이다."""
    path = workdir / DECK_NAME
    if not path.is_file():
        raise StageFailure(
            "internal", f"{DECK_NAME} 이 없습니다 — 모델링 단계가 남긴 것이 없습니다."
        )
    deck: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
    if deck.get("format") != FORMAT:
        raise StageFailure(
            "internal",
            f"{DECK_NAME} 의 판({deck.get('format')!r})을 모릅니다 — 다시 실행하세요.",
        )
    return deck


def times(deck: dict[str, Any]) -> list[float]:
    """출력 시각 t = k · end / N(k = 0 … N) — 결과의 시간 축."""
    plan = deck["time"]
    end, count = float(plan["end"]), int(plan["output_count"])
    return [end * index / count for index in range(count + 1)]


#: 구동 종류 → 값이 몇 번 적분돼 자리가 되나(0 자리 · 1 빠르기 · 2 가속도).
ORDER = {
    "angle": 0,
    "displacement": 0,
    "angular_velocity": 1,
    "velocity": 1,
    "angular_acceleration": 2,
    "acceleration": 2,
}
#: 구동이 정하는 반력 성분(`checks.COMPONENTS` 의 번호) — 회전은 Z 모멘트, 미끄럼은 Z 힘.
ROTATION_COMPONENT = 5
SLIDE_COMPONENT = 2


def turns(driver: dict[str, Any]) -> bool:
    """회전 구동인가(아니면 미끄럼)."""
    return str(driver["kind"]) in ROTATION_DRIVERS


def component(driver: dict[str, Any]) -> int:
    """구동이 정하는 반력 성분 번호 — 그 성분은 반력에서 0 이고 구동 힘 · 토크로 낸다."""
    return ROTATION_COMPONENT if turns(driver) else SLIDE_COMPONENT


def drivers_of(deck: dict[str, Any], joint: dict[str, Any]) -> list[dict[str, Any]]:
    """그 조인트를 정하는 구동(덱의 구동 차례)."""
    names = set(joint.get("drivers") or [])
    return [one for one in deck["drivers"] if one["name"] in names]


def driver_index(deck: dict[str, Any], name: str) -> int:
    return next(index for index, one in enumerate(deck["drivers"]) if one["name"] == name)


def factor(table: list[list[float]] | list[tuple[float, float]], time_s: float) -> float:
    """배율 표의 그 시각 값 — 선형 보간, 마지막 점 뒤는 그 배율, 표가 비면 1."""
    pairs = [(float(a), float(b)) for a, b in table]
    if not pairs:
        return 1.0
    if time_s <= pairs[0][0]:
        return pairs[0][1]
    for (t0, f0), (t1, f1) in pairwise(pairs):
        if time_s <= t1:
            return f0 + (f1 - f0) * (time_s - t0) / (t1 - t0)
    return pairs[-1][1]


def integrals(
    table: list[list[float]] | list[tuple[float, float]], time_s: float
) -> tuple[float, float, float]:
    """(f(t), ∫₀ᵗ f, ∫₀ᵗ∫₀ˢ f) — 선형 보간 표의 **닫힌 꼴**(구간마다 다항식). 표가 비면 f = 1,
    마지막 점 뒤는 그 배율 그대로다. 적분은 0 s 에서 시작한다(처음 자세 · 정지)."""
    pairs = [(float(a), float(b)) for a, b in table] or [(0.0, 1.0)]
    first = 0.0
    second = 0.0
    for (t0, f0), (t1, f1) in pairwise(pairs):
        if time_s <= t0:
            break
        span = min(time_s, t1) - t0
        slope = (f1 - f0) / (t1 - t0)
        # 구간 시작의 ∫f 로 ∫∫f 를 먼저 늘린다.
        second += first * span + f0 * span * span / 2 + slope * span**3 / 6
        first += f0 * span + slope * span * span / 2
    last_t, last_f = pairs[-1]
    if time_s > last_t:
        span = time_s - max(last_t, 0.0)
        second += first * span + last_f * span * span / 2
        first += last_f * span
    return factor(pairs, time_s), first, second


def drive(driver: dict[str, Any], time_s: float) -> tuple[float, float]:
    """(자리, 빠르기) — 회전은 rad · rad/s, 미끄럼은 m · m/s. 자리 구동은 값 x 배율 그대로(처음
    값이 0 이 아니면 읽기가 막는다), 속도 · 가속도 구동은 처음 자세 · 정지에서 적분한다."""
    value = float(driver["value"])
    table = driver.get("table") or []
    order = ORDER[str(driver["kind"])]
    now, first, second = integrals(table, time_s)
    if order == 0:
        return value * now, value * _slope(table, time_s)
    if order == 1:
        return value * first, value * now
    return value * second, value * first


def _slope(table: list[list[float]] | list[tuple[float, float]], time_s: float) -> float:
    """배율의 기울기 — 꺾인 점에서는 뒤 구간의 것, 표 밖은 0(상수)."""
    pairs = [(float(a), float(b)) for a, b in table]
    for (t0, f0), (t1, f1) in pairwise(pairs):
        if t0 <= time_s < t1:
            return (f1 - f0) / (t1 - t0)
    return 0.0


def breaks(item: dict[str, Any]) -> list[float]:
    """구동 · 바디 외력의 꺾인 점(가속도가 뛰는 곳) — 0 s 와 배율 표의 점."""
    return [0.0, *(float(pair[0]) for pair in item.get("table") or [])]


def positional(driver: dict[str, Any]) -> bool:
    """자리 구동인가 — 꺾인 점마다 빠르기가 튄다(충격이 길다)."""
    return str(driver["kind"]) in POSITION_DRIVERS


def is_ground(name: str) -> bool:
    return name == GROUND
