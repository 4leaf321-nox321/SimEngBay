"""결과 파일에서 **견줄 값**을 꺼낸다 — 스터디 비교 · 메시 수렴 · 실측 맞추기가 같은 값을 본다.

`result.json` 이 정본이고, 레시피 · 솔버마다 칸과 단위가 조금씩 다르다: Ansys 는 DPF 가
읽은 계 그대로 적고(SI 로 돌면 m · Pa), CalculiX 는 늘 mm · MPa 다. 견주는 자리가 셋인데 셋이
저마다 단위를 맞추면 언젠가 하나가 안 맞고, **그때 1000배 차이가 숫자로만 보인다.** 그래서
여기서 한 번 **mm · MPa · N · Hz** 로 맞춘다.

**모르는 단위는 옮기지 않는다** — 값을 비워 둔다. 짐작해서 곱하면 그럴듯하게 틀린 수가 된다.
단위가 아예 적혀 있지 않으면 mm 로 본다(이 플랫폼의 계와 모의 실행기의 결과가 그렇다).

## 다물체 동역학 — 시간 이력을 한 수로(ADR 0017 M-3)

다물체의 결과는 시간 이력이라 설계점끼리 견주려면 이력마다 한 수로 줄여야 한다. 이력마다
**크기의 최대**를 견준다(구동 토크는 RMS 도) — 단위는 N · N·mm · mm · mm/s · mm/s².

- 조인트 반력 — 힘 · 모멘트 크기 `|(x, y, z)|` 의 시간 최대. **정해지지 않은 성분**
  (`undetermined`, 중복 구속)은 빼고 잰다. 뺀 뒤 남은 성분이 내내 0 이면(조인트가 묶지 않는
  자유 축뿐) 모름이다. `undetermined` 가 없는데(가리지 못함 · 다른 솔버) 중복 구속이 있거나
  모르면 그 조인트는 비운다 — 하나로 안 정해지는 성분이 섞인 최대는 그럴듯하게 틀린 수다.
  구동이 걸린 축의 성분은 반력에서 0 이고 그 값은 구동 토크다(CompCore ADR 0014 의 12).
- 구동 토크 — `|값|` 의 시간 최대와 RMS. 정해지지 않은 토크(`undetermined` 참)는 비운다.
- 바디 운동 — 변위 · 속도 · 가속도 크기의 시간 최대(전역 성분). 이력 이름은 바디, 점을 골랐으면
  「바디 @ 좌표계」 다.

값이 빈 시각(`null` — Mechanical 은 0 s 의 반력 · 가속도를 모른다)은 건너뛴다. 남는 시각이
없으면 비운다.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any

#: 길이 단위 → mm 곱수.
_TO_MM: dict[str, float] = {
    "": 1.0,
    "mm": 1.0,
    "m": 1000.0,
    "meter": 1000.0,
    "metre": 1000.0,
    "cm": 10.0,
    "um": 1e-3,
    "µm": 1e-3,
    "μm": 1e-3,
}

#: 응력 단위 → MPa 곱수.
_TO_MPA: dict[str, float] = {
    "": 1.0,
    "mpa": 1.0,
    "n/mm^2": 1.0,
    "n/mm2": 1.0,
    "pa": 1e-6,
    "kpa": 1e-3,
    "gpa": 1e3,
}


#: 힘 단위 → N 곱수(다물체 반력).
_TO_N: dict[str, float] = {"": 1.0, "n": 1.0, "kn": 1e3}
#: 모멘트 · 토크 단위 → N·mm 곱수(다물체 반력 · 구동 토크 — `multibody.extract.UNIT_NAMES`).
_TO_NMM: dict[str, float] = {"": 1.0, "n*mm": 1.0, "n·mm": 1.0, "n*m": 1e3, "n·m": 1e3}
#: 속도 단위 → mm/s 곱수.
_TO_MM_S: dict[str, float] = {"": 1.0, "mm/s": 1.0, "m/s": 1e3}
#: 가속도 단위 → mm/s² 곱수.
_TO_MM_S2: dict[str, float] = {
    "": 1.0,
    "mm/s^2": 1.0,
    "mm/s²": 1.0,
    "m/s^2": 1e3,
    "m/s²": 1e3,
}


def to_mm(unit: str | None) -> float | None:
    """길이 단위의 mm 곱수. 모르면 `None`."""
    return _TO_MM.get((unit or "").strip().lower())


def _factor(table: dict[str, float], unit: Any) -> float | None:
    return table.get(str(unit or "").strip().lower())


def to_mpa(unit: str | None) -> float | None:
    """응력 단위의 MPa 곱수. 모르면 `None`."""
    return _TO_MPA.get((unit or "").strip().lower())


def _scaled(value: Any, scale: float | None) -> float | None:
    if scale is None or not isinstance(value, int | float):
        return None
    return float(value) * scale


@dataclass
class Values:
    """설계점 하나의 견줄 값 — **늘 mm · MPa · N · Hz**(다물체는 N·mm · mm/s · mm/s² 도)."""

    recipe: str
    first_elastic_hz: float | None = None
    frequencies: list[float] = field(default_factory=list)
    """탄성 모드 주파수(앞에서부터, Hz)."""
    max_displacement_mm: float | None = None
    max_von_mises_mpa: float | None = None
    max_equivalent_plastic_strain: float | None = None
    """정적 — 최대 등가 소성 변형률(무차원, CompCore 의 `equivalent_plastic_strain`).
    **소성 재료로 푼 정적에만 있다** — 항복하지 않았으면 0(두 솔버가 결과에 0 을 적는다),
    탄성 재료이거나 **못 읽었으면 비운다**(모름 — 0 으로 지어내면 「소성 변형률 ≤ …」
    조건에서 위험한 설계점이 좋은 후보로 올라간다).

    `max_von_mises_mpa` 와 같은 규칙으로 **끝 상태**의 값이다: 하중 단계 · 사슬이면 마지막 단계
    (케이스) 끝. 등가 소성 변형률은 줄지 않으니 보통 단계 전체의 최대와 같다. CalculiX 는 PEEQ
    (`.frd` 의 PE, 마지막 증분), Ansys 는 EPPL 등가(DPF `plastic_strain_eqv`, 마지막 세트)다 —
    적분점 값을 절점으로 옮기는 방식이 달라 두 솔버의 최댓값은 조금 갈릴 수 있고, 상당응력처럼
    모서리 · 하중점에 몰리면 메시를 줄일수록 커진다."""
    peak_hz: float | None = None
    peak_displacement_mm: float | None = None
    reactions_n: dict[str, list[float]] = field(default_factory=dict)
    """변위를 준 영역 → 반력 합 `[Fx, Fy, Fz]`(N)."""
    bolts_n: dict[str, float] = field(default_factory=dict)
    """볼트 → 끝의 볼트 힘(N, 인장이 양수) — 잠근 뒤 다른 하중까지 받은 값(`result.json` 의
    `bolts[이름].force_n`)."""
    probes_mm: dict[str, float] = field(default_factory=dict)
    """측정점 → 값(mm). 정적은 변위 크기, 조화는 **그 자리 곡선의 봉우리** 진폭."""
    probe_vectors_mm: dict[str, list[float]] = field(default_factory=dict)
    """정적 — 측정점 → 변위 성분 `[ux, uy, uz]`(mm)."""
    probe_strains: dict[str, list[float]] = field(default_factory=dict)
    """정적 — 측정점 → 수직 변형률 `[εxx, εyy, εzz]`(무차원)."""
    probe_peaks_hz: dict[str, float] = field(default_factory=dict)
    """조화 — 측정점 → 그 자리 곡선의 봉우리 주파수(Hz)."""
    probe_grms: dict[str, float] = field(default_factory=dict)
    """랜덤 진동 — 측정점 → **절대 가속도 1σ**(g, Grms). 그때 `probes_mm` 은 1σ 변위,
    `max_displacement_mm` 은 모든 절점의 1σ 변위 최대다(지지부 기준)."""
    relative_mm: dict[str, list[float]] = field(default_factory=dict)
    """정적 — **같은 자리 · 다른 바디**의 두 측정점 `「A - B」` → 변위 차 `[dx, dy, dz]`(mm).
    전단 이음이면 이것이 미끄럼이다. 크기만 보면 두 판이 함께 밀린 것과 서로 미끄러진 것이
    구별되지 않는다."""
    joint_force_n: dict[str, float] = field(default_factory=dict)
    """다물체 — 조인트 → 반력(힘) 크기의 시간 최대(N). 정해지지 않은 성분은 빼고 잰다.
    미끄럼 구동이 걸린 축(Z 힘)은 0 이다(그 값은 구동 힘)."""
    joint_moment_nmm: dict[str, float] = field(default_factory=dict)
    """다물체 — 조인트 → 반력 모멘트 크기의 시간 최대(N·mm). 구동이 걸린 축은 0 이다(그
    값은 구동 토크)."""
    driver_torque_nmm: dict[str, float] = field(default_factory=dict)
    """다물체 — 구동 → 토크 `|값|` 의 시간 최대(N·mm)."""
    driver_torque_rms_nmm: dict[str, float] = field(default_factory=dict)
    """다물체 — 구동 → 토크 RMS(N·mm, 출력 시각마다 같은 무게)."""
    driver_force_n: dict[str, float] = field(default_factory=dict)
    """다물체 — 미끄럼 구동 → 힘 `|값|` 의 시간 최대(N). 토크와 칸을 나눈다(N 과 N·mm 를
    섞지 않는다)."""
    driver_force_rms_n: dict[str, float] = field(default_factory=dict)
    """다물체 — 미끄럼 구동 → 힘 RMS(N, 출력 시각마다 같은 무게)."""
    motion_displacement_mm: dict[str, float] = field(default_factory=dict)
    """다물체 — 바디 운동(바디 · 「바디 @ 좌표계」) → 변위 크기의 시간 최대(mm)."""
    motion_velocity_mm_s: dict[str, float] = field(default_factory=dict)
    """다물체 — 바디 운동 → 속도 크기의 시간 최대(mm/s)."""
    motion_acceleration_mm_s2: dict[str, float] = field(default_factory=dict)
    """다물체 — 바디 운동 → 가속도 크기의 시간 최대(mm/s²)."""
    nodes: int | None = None


def elastic_modes(result: dict[str, Any]) -> list[dict[str, Any]]:
    """강체를 뺀 모드들(앞에서부터)."""
    return [one for one in result.get("modes") or [] if not one.get("rigid_body")]


def read(result: dict[str, Any]) -> Values:
    """`result.json` 한 장 → 견줄 값. 없는 칸은 비워 둔다(0 으로 적지 않는다)."""
    recipe = str(result.get("recipe") or "modal")
    units = result.get("units") or {}
    made = Values(recipe=recipe)
    mesh = result.get("mesh") or {}
    if isinstance(mesh.get("nodes"), int):
        made.nodes = int(mesh["nodes"])

    if recipe == "modal":
        made.frequencies = [
            float(one["frequency_hz"])
            for one in elastic_modes(result)
            if isinstance(one.get("frequency_hz"), int | float)
        ]
        made.first_elastic_hz = made.frequencies[0] if made.frequencies else None
        return made

    if recipe == "multibody":
        _multibody(result, made)
        return made

    length = to_mm(units.get("displacement"))
    if recipe == "static":
        made.max_displacement_mm = _scaled(result.get("max_displacement"), length)
        made.max_von_mises_mpa = _scaled(
            result.get("max_von_mises"), to_mpa(units.get("stress"))
        )
        # 무차원이라 옮길 단위가 없다. 탄성 · 못 읽은 결과에는 이 칸이 없다(0 이 아니라 비움).
        made.max_equivalent_plastic_strain = _scaled(
            result.get("max_equivalent_plastic_strain"), 1.0
        )
        for region, vector in (result.get("reactions") or {}).items():
            if isinstance(vector, list) and len(vector) == 3:
                made.reactions_n[str(region)] = [float(one) for one in vector]
        for name, row in (result.get("bolts") or {}).items():
            if isinstance(row, dict) and isinstance(row.get("force_n"), int | float):
                made.bolts_n[str(name)] = float(row["force_n"])
        placed: list[tuple[str, list[float], str]] = []
        for row in result.get("probes") or []:
            scale = to_mm(row.get("unit"))
            value = _scaled(row.get("value"), scale)
            if value is None:
                continue
            name = str(row["name"])
            made.probes_mm[name] = value
            vector = row.get("vector")
            if isinstance(vector, list) and len(vector) == 3 and scale is not None:
                made.probe_vectors_mm[name] = [float(one) * scale for one in vector]
                point, body = row.get("point"), row.get("body")
                if isinstance(point, list) and len(point) == 3 and isinstance(body, str):
                    placed.append((name, [float(one) for one in point], body))
            strain = row.get("strain")
            if isinstance(strain, list) and len(strain) == 3:
                made.probe_strains[name] = [float(one) for one in strain]
        for index, (first, where, body) in enumerate(placed):
            for second, there, other in placed[index + 1 :]:
                if (
                    body == other
                    or max(abs(a - b) for a, b in zip(where, there, strict=True)) > 1e-6
                ):
                    continue
                made.relative_mm[f"{first} - {second}"] = [
                    a - b
                    for a, b in zip(
                        made.probe_vectors_mm[first],
                        made.probe_vectors_mm[second],
                        strict=True,
                    )
                ]
        return made

    if recipe == "random":
        worst = result.get("max_displacement") or {}
        made.max_displacement_mm = _scaled(worst.get("value_mm"), 1.0)
        # 상당응력 1σ(Segalman) — CalculiX 가 모드 응력으로 셈한다(2026-11-18). 옛 결과는 없다.
        made.max_von_mises_mpa = _scaled(
            (result.get("stress") or {}).get("max_von_mises_mpa"), 1.0
        )
        for row in result.get("probes") or []:
            name = str(row.get("name") or "")
            if not name:
                continue
            if row.get("unit") == "g" and isinstance(row.get("value"), int | float):
                made.probe_grms[name] = float(row["value"])
            moved = _scaled(row.get("displacement_1sigma_mm"), 1.0)
            if moved is not None:
                made.probes_mm[name] = moved
        return made

    if recipe == "harmonic":
        peak = result.get("peak") or {}
        if isinstance(peak.get("frequency_hz"), int | float):
            made.peak_hz = float(peak["frequency_hz"])
        made.peak_displacement_mm = _scaled(peak.get("max_displacement"), length)
        # 봉우리 주파수의 최대 상당응력(위상을 돌린 최대, CalculiX — 2026-11-18).
        made.max_von_mises_mpa = _scaled(
            (result.get("stress") or {}).get("max_von_mises_mpa"), 1.0
        )
        tops = {str(one["name"]): one for one in result.get("probes") or [] if "name" in one}
        names = list(tops) or sorted(
            {name for one in result.get("points") or [] for name in (one.get("probes") or {})}
        )
        for name in names:
            top = tops.get(name) or _curve_peak(result.get("points") or [], name)
            if top is None:
                continue
            value = _scaled(
                top.get("value"), to_mm(top.get("unit")) if "unit" in top else length
            )
            if value is not None:
                made.probes_mm[name] = value
            if isinstance(top.get("frequency_hz"), int | float):
                made.probe_peaks_hz[name] = float(top["frequency_hz"])
    return made


def _curve_peak(points: list[dict[str, Any]], name: str) -> dict[str, Any] | None:
    """옛 조화 결과(측정점 봉우리 줄이 없다) — 곡선에서 직접 찾는다."""
    best: dict[str, Any] | None = None
    for one in points:
        value = (one.get("probes") or {}).get(name)
        if isinstance(value, int | float) and (best is None or value > best["value"]):
            best = {"value": float(value), "frequency_hz": one.get("frequency_hz")}
    return best


# --- 다물체 동역학 ------------------------------------------------------------------------

_AXES = ("x", "y", "z")


def motion_name(row: dict[str, Any]) -> str:
    """바디 운동 이력의 이름 — 바디, 점(좌표계)을 골랐으면 「바디 @ 좌표계」."""
    body = str(row.get("body") or "")
    at = str(row.get("at") or "")
    return f"{body} @ {at}" if body and at else body


def _multibody(result: dict[str, Any], made: Values) -> None:
    units = result.get("units") or {}
    redundant = (result.get("checks") or {}).get("redundant")
    force = _factor(_TO_N, units.get("force"))
    moment = _factor(_TO_NMM, units.get("moment"))
    length = to_mm(units.get("length"))
    velocity = _factor(_TO_MM_S, units.get("velocity"))
    acceleration = _factor(_TO_MM_S2, units.get("acceleration"))
    for row in result.get("histories") or []:
        if not isinstance(row, dict):
            continue
        kind = row.get("type")
        if kind == "joint_reaction":
            name = str(row.get("joint") or "")
            hidden = _hidden(row.get("undetermined"), redundant)
            if not name or hidden is None:
                continue
            _put(made.joint_force_n, name, _peak(row.get("force"), force, hidden, "force"))
            _put(
                made.joint_moment_nmm,
                name,
                _peak(row.get("moment"), moment, hidden, "moment"),
            )
        elif kind == "driver_effort":
            name = str(row.get("driver") or "")
            quantity = row.get("quantity")
            # 회전 구동은 토크(N·mm), 미끄럼 구동은 힘(N) — 칸을 나눈다(섞지 않는다).
            if not name or quantity not in ("torque", "force"):
                continue
            if not _determined(row.get("undetermined"), redundant):
                continue
            if quantity == "torque":
                scale = _factor(_TO_NMM, row.get("unit") or units.get("moment"))
                peak, rms = made.driver_torque_nmm, made.driver_torque_rms_nmm
            else:
                scale = _factor(_TO_N, row.get("unit") or units.get("force"))
                peak, rms = made.driver_force_n, made.driver_force_rms_n
            samples = _numbers(row.get("value"))
            if scale is None or not samples:
                continue
            peak[name] = max(abs(one) for one in samples) * scale
            rms[name] = math.sqrt(sum(one * one for one in samples) / len(samples)) * scale
        elif kind == "body_motion":
            name = motion_name(row)
            if not name:
                continue
            _put(made.motion_displacement_mm, name, _peak(row.get("displacement"), length))
            _put(made.motion_velocity_mm_s, name, _peak(row.get("velocity"), velocity))
            _put(
                made.motion_acceleration_mm_s2,
                name,
                _peak(row.get("acceleration"), acceleration),
            )


def _hidden(undetermined: Any, redundant: Any) -> set[str] | None:
    """빼고 잴 성분(`force.z` …) — 모르면 `None`. 적혀 있지 않아도 중복 구속이 0 이면 다
    정해진다."""
    if isinstance(undetermined, list):
        return {str(one) for one in undetermined}
    return set() if redundant == 0 else None


def _determined(undetermined: Any, redundant: Any) -> bool:
    """구동 토크가 하나로 정해졌나 — `undetermined` 가 거짓이거나, 없는데 중복 구속이 0."""
    if isinstance(undetermined, bool):
        return not undetermined
    return bool(redundant == 0)


def _numbers(values: Any) -> list[float]:
    """값이 있는 시각만 — `null` 은 건너뛴다."""
    if not isinstance(values, list):
        return []
    return [
        float(one)
        for one in values
        if isinstance(one, int | float) and not isinstance(one, bool) and math.isfinite(one)
    ]


def _peak(
    block: Any, scale: float | None, hidden: set[str] | None = None, prefix: str = ""
) -> float | None:
    """성분 `{x, y, z}` 의 크기의 시간 최대. 한 성분이라도 빈 시각은 건너뛴다. 성분을 뺐는데
    남은 것이 내내 0 이면 모름이다(자유 축뿐이다)."""
    if scale is None or not isinstance(block, dict):
        return None
    hidden = hidden or set()
    axes = [axis for axis in _AXES if f"{prefix}.{axis}" not in hidden]
    series: list[list[Any]] = [
        one for one in (block.get(axis) for axis in axes) if isinstance(one, list)
    ]
    if not axes or len(series) != len(axes) or len({len(one) for one in series}) != 1:
        return None
    best: float | None = None
    for values in zip(*series, strict=True):
        if not all(
            isinstance(one, int | float) and not isinstance(one, bool) and math.isfinite(one)
            for one in values
        ):
            continue
        size = math.sqrt(sum(float(one) ** 2 for one in values))
        best = size if best is None else max(best, size)
    if best is None or (hidden and best == 0):
        return None
    return best * scale


def _put(target: dict[str, float], name: str, value: float | None) -> None:
    if value is not None:
        target[name] = value
