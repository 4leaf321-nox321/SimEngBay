"""시간 이력 파일(`histories.npz`) — 풀이가 남기고 추출이 읽는 **솔버 중립 이력**(ADR 0017).

풀이(`exudyn_adapter` · Mechanical 대조의 `ansys_map.to_histories`)가 출력 시각마다 값을 SI 로
적는다. 솔버의 부호 · 틀은 여기 오기 전에 우리 약속으로 맞춘다(CompCore ADR 0014 의 12).
**모르는 값은 NaN** 이다 — MAPDL 은 0 s 를 풀지 않아 Mechanical 대조의 0 s 반력 · 구동 토크 ·
가속도가 그렇다(추출이 null 로 적는다):

    time                    (M,)    출력 시각 t = k · end / N
    body.<i>.position       (M, 3)  바디 i(덱 차례)의 무게중심, 전역
    body.<i>.velocity       (M, 3)  그리고 .acceleration · .angular_velocity ·
                                    .angular_acceleration — 전역
    body.<i>.rotation       (M, 9)  회전 행렬(바디 → 전역, 행 우선)
    joint.<j>.force         (M, 3)  조인트 j 가 action 에 거는 힘(그리고 .moment — action 쪽
                                    조인트 점 둘레), base 에 붙은 조인트 좌표계 성분. 구동이
                                    정하는 성분(회전 구동의 Z 모멘트, 미끄럼 구동의 Z 힘)은
                                    0(그것은 구동 토크 · 힘이다)
    driver.<d>.effort       (M,)    구동 d 가 action 에 거는 토크(N·m) · 힘(N)
    point.<h>.position      (M, 3)  바디 운동 이력 h 의 좌표계 원점(그리고 .velocity ·
                                    .acceleration), 전역

일률 점검(`checks.power_balance`)만 읽는 값 — 계약 이력에는 싣지 않는다(M-4 설계 2.3 · 2.4):

    slide.<j>.force         (M, 3)  미끄럼 구동의 z' 구속이 action 에 거는 힘(Exudyn 만)
    element.<i>.force       (M,)    스프링 i 의 당김(+) — 부싱이면 (M, 3) 힘 · .moment 토크
                                    (부싱 틀 성분, base 가 받는 쪽)
    element.<i>.length      (M,)    스프링 두 끝 거리(그리고 .displacement · .velocity — 두
                                    끝의 차, 전역)
    element.<i>.displacement (M, 3) 부싱의 상대 변위(그리고 .rotation · .velocity ·
                                    .angular_velocity — 부싱 틀 성분)
    load.<i>.vector         (M, 3)  바디 외력 · 외부 토크 i 의 그 시각 벡터(배율을 곱한
                                    것), 전역
    meta                    ()      JSON — 솔버 · 판 · ρ∞ · 걸음 수 · 자유도 · 중복 구속

**같은 덱을 두 번 풀면 파일이 바이트까지 같다** — zip 항목의 시각을 1980-01-01 로
고정한다(`np.savez` 는 쓸 때의 시각을 적는다).
"""

from __future__ import annotations

import io
import json
import zipfile
from pathlib import Path
from typing import Any

import numpy as np

from app.core.multibody import deck as deck_io

#: 작업 폴더의 이력 파일 이름.
HISTORIES_NAME = "histories.npz"
#: zip 항목의 시각 — 고정(머리말).
_STAMP = (1980, 1, 1, 0, 0, 0)


def write(path: Path, arrays: dict[str, Any], meta: dict[str, Any]) -> Path:
    """이력을 쓴다. 열쇠 차례로 적어 같은 값이면 같은 바이트다."""
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        items = {key: np.asarray(value, dtype=float) for key, value in arrays.items()}
        # 글자 하나를 1 차원 배열로 — `ascontiguousarray` 가 0 차원을 1 차원으로 바꾼다.
        items["meta"] = np.array([json.dumps(meta, ensure_ascii=False, sort_keys=True)])
        for key in sorted(items):
            buffer = io.BytesIO()
            np.lib.format.write_array(
                buffer, np.ascontiguousarray(items[key]), allow_pickle=False
            )
            info = zipfile.ZipInfo(f"{key}.npy", date_time=_STAMP)
            info.compress_type = zipfile.ZIP_DEFLATED
            archive.writestr(info, buffer.getvalue())
    return path


def read(path: Path) -> tuple[dict[str, Any], dict[str, Any]]:
    """(배열들, meta). 배열은 numpy 배열이다."""
    with np.load(path, allow_pickle=False) as loaded:
        arrays = {key: loaded[key] for key in loaded.files if key != "meta"}
        meta: dict[str, Any] = {}
        if "meta" in loaded.files:
            meta = json.loads(str(loaded["meta"].reshape(-1)[0]))
    return arrays, meta


def still(deck: dict[str, Any]) -> dict[str, Any]:
    """**제자리 이력** — 바디는 처음 자리에 서 있고 힘은 0 이다. 가짜 실행기가 모양만 맞출 때
    쓴다(열쇠 · 꼴이 풀이와 같다 — 추출 · 화면이 그대로 읽는다). 값은 지어낸 것이다."""
    count = int(deck["time"]["output_count"]) + 1
    end = float(deck["time"]["end"])
    arrays: dict[str, Any] = {
        "time": np.array([end * k / (count - 1) for k in range(count)]),
    }
    zero = np.zeros((count, 3))
    for index, body in enumerate(deck["bodies"]):
        arrays[f"body.{index}.position"] = np.tile(
            np.asarray(body["center"], float), (count, 1)
        )
        for key in ("velocity", "acceleration", "angular_velocity", "angular_acceleration"):
            arrays[f"body.{index}.{key}"] = zero.copy()
        arrays[f"body.{index}.rotation"] = np.tile(np.eye(3).reshape(9), (count, 1))
    for index in range(len(deck["joints"])):
        arrays[f"joint.{index}.force"] = zero.copy()
        arrays[f"joint.{index}.moment"] = zero.copy()
    for index, joint in enumerate(deck["joints"]):
        if any(not deck_io.turns(one) for one in deck_io.drivers_of(deck, joint)):
            arrays[f"slide.{index}.force"] = zero.copy()
    for index in range(len(deck["drivers"])):
        arrays[f"driver.{index}.effort"] = np.zeros(count)
    for index, element in enumerate(deck.get("force_elements") or []):
        if element["kind"] == "spring_damper":
            apart = np.asarray(element["action_point"], float) - np.asarray(
                element["base_point"], float
            )
            arrays[f"element.{index}.force"] = np.zeros(count)
            arrays[f"element.{index}.length"] = np.full(count, float(np.linalg.norm(apart)))
            arrays[f"element.{index}.displacement"] = np.tile(apart, (count, 1))
            arrays[f"element.{index}.velocity"] = zero.copy()
            continue
        for key in (
            "force",
            "moment",
            "displacement",
            "rotation",
            "velocity",
            "angular_velocity",
        ):
            arrays[f"element.{index}.{key}"] = zero.copy()
    for index, load in enumerate(deck.get("body_loads") or []):
        vector = np.asarray(load["vector"], float)
        arrays[f"load.{index}.vector"] = np.array(
            [
                vector * deck_io.factor(load.get("table") or [], float(t))
                for t in arrays["time"]
            ]
        )
    for index, history in enumerate(deck["histories"]):
        place = history.get("at") if history["kind"] == "body_motion" else None
        if place:
            arrays[f"point.{index}.position"] = np.tile(
                np.asarray(place["origin"], float), (count, 1)
            )
            arrays[f"point.{index}.velocity"] = zero.copy()
            arrays[f"point.{index}.acceleration"] = zero.copy()
    return arrays
