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
"""

from __future__ import annotations

import json
import math
from itertools import pairwise
from pathlib import Path
from typing import Any

from app.core.multibody.read import GROUND, Mechanism
from app.core.stages import StageFailure

#: 작업 폴더의 덱 이름.
DECK_NAME = "mechanism.json"
#: 덱의 판 — 칸을 바꾸면 올린다(읽는 쪽이 모르는 판을 조용히 읽지 않는다).
FORMAT = "simengbay.mechanism/1"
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
    driven = {one.joint: one.name for one in mechanism.drivers}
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
                "driver": driven.get(joint.name),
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
                "unit": driver.unit or "rad/s",
                "written": driver.value,
                "table": [list(pair) for pair in driver.table],
            }
            for driver in mechanism.drivers
        ],
        "histories": histories,
        "warnings": [f"{one.what} — {one.why}" for one in mechanism.warnings],
    }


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


def angle_integral(driver: dict[str, Any], time_s: float) -> float:
    """각속도 구동의 각(rad) — 크기 x 시간별 배율의 **적분**. 배율 표는 선형 보간이라 구간마다
    2차식으로 닫힌 꼴이다(마지막 점 뒤는 그 배율, 표가 비면 늘 1)."""
    value = float(driver["value"])
    table = [(float(a), float(b)) for a, b in driver.get("table") or []]
    if not table:
        return value * time_s
    total = 0.0
    for (t0, f0), (t1, f1) in pairwise(table):
        if time_s <= t0:
            break
        end = min(time_s, t1)
        at_end = f0 + (f1 - f0) * (end - t0) / (t1 - t0)
        total += 0.5 * (f0 + at_end) * (end - t0)
    last_t, last_f = table[-1]
    if time_s > last_t:
        total += last_f * (time_s - last_t)
    return value * total


def angular_speed(driver: dict[str, Any], time_s: float) -> float:
    """각속도 구동의 각속도(rad/s) — 크기 x 그 시각의 배율."""
    value = float(driver["value"])
    table = [(float(a), float(b)) for a, b in driver.get("table") or []]
    if not table:
        return value
    if time_s <= table[0][0]:
        return value * table[0][1]
    for (t0, f0), (t1, f1) in pairwise(table):
        if time_s <= t1:
            return value * (f0 + (f1 - f0) * (time_s - t0) / (t1 - t0))
    return value * table[-1][1]


def is_ground(name: str) -> bool:
    return name == GROUND
