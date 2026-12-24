"""**CalculiX 의 구속 · 강체** — 기운 좌표계의 변위 · 원격 변위, 강체 여럿의 회전, 강체 면의
하중, 강체끼리의 본딩(2026-12-25 — 전에는 다섯 다 「아직 못 겁니다」 였다).

판정은 손셈이다. 막대(10 x 10, 포아송비 0)를 쌓아 만든 모델이라 늘어남 · 굽힘의 답을 안다.
기운 좌표계는 **형상과 좌표계를 함께 돌린다** — 답도 같이 돌아야 한다.
"""

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any

import pytest

from app.core.calculix import frd, tools
from app.core.stages import StageFailure
from tests.opensolver.test_calculix import SIDE_SHAKE, _run

pytestmark = pytest.mark.opensolver

Vector = tuple[float, float, float]
#: 탄성계수(MPa) · 단면(10 x 10 mm)의 넓이와 단면 2차 모멘트.
E = 2000.0
AREA = 100.0
INERTIA = 10.0**4 / 12
#: 전단 변형 — 직사각 단면의 보정 5/6, 포아송비 0 이면 G = E/2.
SHEAR = 5 / 6 * E / 2 * AREA
#: 돌리는 축 · 각 — 세 축 어디와도 나란하지 않다.
AXIS: Vector = (1.0, 2.0, 3.0)
ANGLE = math.radians(40)


@pytest.fixture
def ready() -> None:
    for find in (tools.gmsh_bin, tools.ccx_bin):
        try:
            find()
        except StageFailure as failure:
            pytest.skip(str(failure))


def _turn(point: Vector, axis: Vector, angle: float) -> Vector:
    """원점을 지나는 축 둘레로 돌린다(로드리게스)."""
    size = math.sqrt(sum(one * one for one in axis))
    k = [one / size for one in axis]
    dot = sum(a * b for a, b in zip(k, point, strict=True))
    cross = (
        k[1] * point[2] - k[2] * point[1],
        k[2] * point[0] - k[0] * point[2],
        k[0] * point[1] - k[1] * point[0],
    )
    x, y, z = (
        point[i] * math.cos(angle)
        + cross[i] * math.sin(angle)
        + k[i] * dot * (1 - math.cos(angle))
        for i in range(3)
    )
    return (x, y, z)


def _stack(
    work: Path,
    parts: dict[str, tuple[float, float]],
    *,
    turned: bool = False,
    rigid: tuple[str, ...] = (),
    constraints: list[dict[str, Any]],
    loads: list[dict[str, Any]] | None = None,
    contacts: list[dict[str, Any]] | None = None,
    large: bool = False,
    origin: Vector = (0.0, 0.0, 0.0),
    groups: dict[str, tuple[str, ...]] | None = None,
) -> None:
    """z 로 쌓은 막대(파트 → z 시작 · 끝). 면 그룹은 「<파트> 아래 · 위 · 옆(-X)」. 좌표계
    「막대 계」 는 막대와 함께 돈다(원점 `origin` 도)."""

    def at(point: Vector) -> Vector:
        return _turn(point, AXIS, ANGLE) if turned else point

    work.mkdir(parents=True, exist_ok=True)
    geo = work / "stack.geo"
    lines = ['SetFactory("OpenCASCADE");']
    for tag, (low, high) in enumerate(parts.values(), start=1):
        lines.append(f"Box({tag}) = {{0, 0, {low}, 10, 10, {high - low}}};")
    if turned:
        axis = ", ".join(str(one) for one in AXIS)
        lines.append(f"Rotate {{{{{axis}}}, {{0, 0, 0}}, {ANGLE!r}}} {{ Volume{{:}}; }}")
    geo.write_text("\n".join(lines) + "\n", encoding="utf-8")
    tools.run(
        tools.gmsh_bin(),
        [str(geo), "-0", "-o", str(work / "input.step"), "-v", "1"],
        cwd=work,
        timeout_seconds=120,
        what="gmsh",
    )
    payload: dict[str, Any] = json.loads(
        (SIDE_SHAKE / "points" / "p0001.json").read_text(encoding="utf-8")
    )
    payload["bodies"], payload["regions"] = [], {}
    payload["quality"]["touching"] = []
    payload["quality"]["contacts"] = []
    for name, (low, high) in parts.items():
        corners = [at((x, y, z)) for x in (0, 10) for y in (0, 10) for z in (low, high)]
        middle = (low + high) / 2
        payload["bodies"].append(
            {
                "name": name,
                "kind": "solid",
                "volume": AREA * (high - low),
                "centroid": at((5, 5, middle)),
                "bbox": [
                    [min(one[k] for one in corners) for k in range(3)],
                    [max(one[k] for one in corners) for k in range(3)],
                ],
            }
        )
        for label, center, normal, area in (
            ("아래", (5, 5, low), (0, 0, -1), AREA),
            ("위", (5, 5, high), (0, 0, 1), AREA),
            ("옆", (0, 5, middle), (-1, 0, 0), 10 * (high - low)),
        ):
            payload["regions"][f"{name} {label}"] = [
                {
                    "centroid": at(center),
                    "normal": at(normal),
                    "area": area,
                    "body": name,
                }
            ]
    for group, members in (groups or {}).items():
        payload["regions"][group] = [row for one in members for row in payload["regions"][one]]
    conditions = payload["conditions"]
    for key in ("materials", "mesh", "initial"):
        conditions[key] = []
    conditions["analysis"] = {"type": "static", "large_deflection": large}
    conditions["constraints"] = constraints
    conditions["loads"] = loads or []
    conditions["contacts"] = contacts or []
    conditions["body_settings"] = [{"name": one, "behavior": "rigid"} for one in rigid]
    conditions["coordinate_systems"] = payload["coordinate_systems"] = [
        {
            "name": "막대 계",
            "origin": at(origin),
            "x": at((1, 0, 0)),
            "y": at((0, 1, 0)),
            "z": at((0, 0, 1)),
        }
    ]
    payload["named_selections"] = []
    (work / "topology.json").write_text(
        json.dumps(payload, ensure_ascii=False), encoding="utf-8"
    )


def _solve(work: Path, size: float = 5) -> tuple[dict[str, Any], dict[str, Any]]:
    """(요약, 결과) — 정적 네 단계."""
    summary = _run(
        work,
        {
            "recipe": "static",
            "solver": "calculix",
            "material_from": "spec",
            "material": {
                "name": "무른 것",
                "youngs_modulus_gpa": E / 1000,
                "poisson_ratio": 0.0,
                "density_kg_m3": 1000,
            },
            "mesh": {"element_size_mm": size},
        },
    )
    return summary, json.loads((work / "result.json").read_text(encoding="utf-8"))


def _moved(work: Path) -> list[tuple[Vector, Vector]]:
    """절점마다 (처음 자리, 마지막 변위) — 메시 절점만."""
    places = frd.read_nodes(work / "model.frd")
    block = [one for one in frd.read(work / "model.frd") if one.kind == "DISP"][-1]
    out = []
    for node, row in block.values.items():
        x, y, z = places[node]
        out.append(((x, y, z), (row[0], row[1], row[2])))
    return out


def _face(work: Path, z: float, *, turned: bool = False) -> Vector:
    """막대의 z 면 절점의 평균 변위 — 막대 계의 성분으로."""
    rows = []
    for place, move in _moved(work):
        if turned:
            place, move = _turn(place, AXIS, -ANGLE), _turn(move, AXIS, -ANGLE)
        if abs(place[2] - z) < 1e-3:
            rows.append(move)
    assert rows
    x, y, w = (sum(one[k] for one in rows) / len(rows) for k in range(3))
    return (x, y, w)


def _held(name: str, on: str, kind: str = "displacement", **parts: Any) -> dict[str, Any]:
    return {"name": name, "type": kind, "on": on, **parts}


FIXED = _held("바닥 고정", "막대 아래", "fixed_support")


# --- 기운 좌표계 -----------------------------------------------------------------


def test_기운_좌표계의_변위_제어는_그_축으로만_당긴다(ready: None, tmp_path: Path) -> None:
    """막대를 돌려 놓고 제 축으로 0.3 mm 당긴다 — 옆은 자유다. σ = E δ/L = 10 MPa, 반력은 막대
    축으로 ±1000 N. 전역으로 읽었거나 옆까지 묶었으면 둘 다 틀린다."""
    _stack(
        tmp_path,
        {"막대": (0, 60)},
        turned=True,
        constraints=[FIXED, _held("당김", "막대 위", cs="막대 계", z=0.3)],
        # 같은 절점에 건 옆 힘 — 옆은 자유라 휜다. 면이 고르게 당겨져 기울지는 못하므로
        # 양끝이 안 도는 보다: δ = FL³/12EI + FL/kGA.
        loads=[
            {
                "name": "옆 힘",
                "type": "force",
                "on": "막대 위",
                "magnitude": 5.0,
                "unit": "N",
                "direction": [1, 0, 0],
                "cs": "막대 계",
            }
        ],
    )
    summary, result = _solve(tmp_path)
    assert "displacement:막대 위" in summary["constrained_regions"]
    side = 5 * 60**3 / (12 * E * INERTIA) + 5 * 60 / SHEAR
    x, y, z = _face(tmp_path, 60, turned=True)
    assert (x, y, z) == pytest.approx((side, 0.0, 0.3), rel=0.01, abs=1e-4)
    pulled = _turn(tuple(result["reactions"]["막대 위"]), AXIS, -ANGLE)
    ground = _turn(tuple(result["reactions"]["막대 아래"]), AXIS, -ANGLE)
    # 당기는 면은 옆으로 자유라 옆 힘을 받치지 않는다.
    assert pulled == pytest.approx((0.0, 0.0, 1000.0), abs=1.0)
    assert ground == pytest.approx((-5.0, 0.0, -1000.0), abs=1.0)


def test_모서리를_나눈_기운_구속끼리도_함께_풀린다(ready: None, tmp_path: Path) -> None:
    """바닥 · 옆면을 그 축으로만 막고 위를 0.3 mm 당긴다 — 어디나 σ = 10 MPa 한결같다. 모서리
    절점의 식 셋이 같은 자유도를 종속으로 쓰면 ccx 가 멈추고, 하나라도 빠지면 응력이
    흐트러진다."""
    _stack(
        tmp_path,
        {"막대": (0, 60)},
        turned=True,
        constraints=[
            _held("바닥", "막대 아래", cs="막대 계", y=0, z=0),
            _held("옆", "막대 옆", cs="막대 계", x=0),
            _held("당김", "막대 위", cs="막대 계", z=0.3),
        ],
    )
    summary, result = _solve(tmp_path)
    assert result["max_von_mises"] == pytest.approx(10.0, rel=1e-3)
    # 비스듬한 구속끼리 나눈 절점의 힘은 가를 수 없다 — 틀린 반력 대신 까닭을 적는다.
    assert "reactions" not in result
    assert "반력을 가를 수 없어" in summary["conditions_skipped"]


@pytest.mark.parametrize("on", ["막대 위", "윗막대 아래"])
@pytest.mark.parametrize("move", [{"z": 0.05}, {"x": 0, "y": 0, "z": 0.05}])
def test_접합면을_기운_축으로_당겨도_두_파트가_함께_간다(
    ready: None, tmp_path: Path, on: str, move: dict[str, Any]
) -> None:
    """돌린 두 토막의 접합면을 막대 축으로 0.05 mm 당긴다 — 아래 토막이 EA δ/L 로 버티고 위
    토막은 따라간다. 한 절점에 식 둘을 못 써 본딩이 빠지던 자리라 전에는 막았다. 구속식끼리
    만나 그 면의 반력은 가르지 못한다(전역 성분으로 옮겨지는 뒤의 것은 읽힌다)."""
    _stack(
        tmp_path,
        {"막대": (0.0, 31.0), "윗막대": (31.0, 60.0)},
        turned=True,
        contacts=[
            {"name": "붙임", "type": "bonded", "source": "막대 위", "target": "윗막대 아래"}
        ],
        constraints=[FIXED, _held("당김", on, cs="막대 계", **move)],
    )
    summary, result = _solve(tmp_path)
    pull = E * AREA * 0.05 / 31
    ground = _turn(tuple(result["reactions"]["막대 아래"]), AXIS, -ANGLE)
    assert ground == pytest.approx((0, 0, -pull), abs=0.2)
    assert _face(tmp_path, 60, turned=True) == pytest.approx((0, 0, 0.05), abs=1e-5)
    if len(move) == 1:
        assert on not in result["reactions"]
        assert "반력을 읽지" in summary["conditions_skipped"]
    else:
        pulled = _turn(tuple(result["reactions"][on]), AXIS, -ANGLE)
        assert pulled == pytest.approx((0, 0, pull), abs=0.2)


@pytest.mark.parametrize("large", [False, True], ids=["선형", "큰_변형"])
def test_기운_좌표계의_원격_변위로_강체를_돌린다(
    ready: None, tmp_path: Path, large: bool
) -> None:
    """강체 하나를 막대 끝에 붙이고, 좌표계 원점을 축으로 막대 계의 x 둘레로 돌린다 — 옆(y)과
    축 방향(z) 이동은 자유다. 이동이 자유라 막대는 **순수 굽힘**만 받는다: θ = ML/EI 의 원호,
    끝의 옆 이동 R(1 - cos θ) · 축 방향 R sin θ - L(R = L/θ). 섞인 성분(회전 셋 정함 · 이동
    하나 정함)이라 구속식으로 걸린다."""
    degrees = 25.0 if large else 0.5
    _stack(
        tmp_path,
        {"막대": (0, 60), "머리": (60, 70)},
        turned=True,
        rigid=("머리",),
        contacts=[
            {"name": "붙임", "type": "bonded", "source": "막대 위", "target": "머리 아래"}
        ],
        constraints=[
            FIXED,
            _held(
                "돌림",
                "머리 위",
                "remote_displacement",
                cs="막대 계",
                location="cs_origin",
                behavior="rigid",
                x=0,
                rx=degrees,
                ry=0,
                rz=0,
            ),
        ],
        origin=(5.0, 5.0, 60.0),
        large=large,
    )
    _solve(tmp_path)
    assert "*EQUATION" in (tmp_path / "model.inp").read_text(encoding="utf-8")
    theta = math.radians(degrees)
    radius = 60 / theta
    x, y, z = _face(tmp_path, 60, turned=True)
    if large:
        want = (0.0, -radius * (1 - math.cos(theta)), radius * math.sin(theta) - 60)
    else:
        want = (0.0, -60 * theta / 2, 0.0)
    # 축 방향은 두께가 있는 막대라 원호보다 κ²I/A·L(0.02 mm)쯤 더 준다.
    assert (x, y) == pytest.approx(want[:2], rel=0.01, abs=2e-3)
    assert z == pytest.approx(want[2], abs=0.03)


# --- 강체 여럿의 회전 -------------------------------------------------------------


@pytest.mark.parametrize("large", [False, True], ids=["선형", "큰_변형"])
def test_강체_여럿은_원격점_하나를_축으로_함께_돈다(
    ready: None, tmp_path: Path, large: bool
) -> None:
    """강체 둘 사이에 막대를 끼우고 두 강체를 한 그룹으로 돌린다 — 통째로 도는 것이라 막대는
    변형하지 않는다. 자리마다 로드리게스 회전과 같고 응력은 0 이다. 파트마다 제자리에서 돌면
    막대가 비틀리고 휜다."""
    degrees = 20.0 if large else 0.5
    center = (5.0, 5.0, 40.0)
    _stack(
        tmp_path,
        {"왼": (0, 10), "막대": (10, 70), "오른": (70, 80)},
        rigid=("왼", "오른"),
        groups={"양쪽": ("왼 아래", "오른 위")},
        contacts=[
            {"name": "왼 붙임", "type": "bonded", "source": "왼 위", "target": "막대 아래"},
            {
                "name": "오른 붙임",
                "type": "bonded",
                "source": "막대 위",
                "target": "오른 아래",
            },
        ],
        constraints=[
            _held(
                "함께 돌림",
                "양쪽",
                "remote_displacement",
                behavior="rigid",
                x=0,
                y=0,
                z=0,
                rx=0,
                ry=degrees,
                rz=0,
            )
        ],
        large=large,
    )
    _, result = _solve(tmp_path)
    angle = math.radians(degrees)
    worst = 0.0
    for place, move in _moved(tmp_path):
        arm: Vector = (place[0] - center[0], place[1] - center[1], place[2] - center[2])
        if large:
            end = _turn(arm, (0, 1, 0), angle)
            want: Vector = (end[0] - arm[0], end[1] - arm[1], end[2] - arm[2])
        else:
            want = (angle * arm[2], 0.0, -angle * arm[0])
        worst = max(worst, *(abs(a - b) for a, b in zip(move, want, strict=True)))
    assert worst < 2e-3 * 40 * angle
    # 막대가 휘면 수십 MPa 다(E θ c / L).
    assert (result["max_von_mises"] or 0.0) < 0.05


def test_강체_여럿은_자유로운_성분도_원격점_하나를_따라_간다(
    ready: None, tmp_path: Path
) -> None:
    """떨어진 두 강체를 z 만 자유로운 원격 변위 하나로 묶고 막대가 없는 쪽을 100 N 으로 민다 —
    힘이 원격점을 지나 막대로 간다: δ = FL/EA = 0.03 mm. 파트마다 따로 묶으면 민 강체는 잡아
    주는 것이 없다."""
    _stack(
        tmp_path,
        {"막대": (0, 60), "가까이": (60, 70), "멀리": (100, 110)},
        rigid=("가까이", "멀리"),
        groups={"둘": ("가까이 위", "멀리 아래")},
        contacts=[
            {"name": "붙임", "type": "bonded", "source": "막대 위", "target": "가까이 아래"}
        ],
        constraints=[
            FIXED,
            _held(
                "함께",
                "둘",
                "remote_displacement",
                behavior="rigid",
                x=0,
                y=0,
                rx=0,
                ry=0,
                rz=0,
            ),
        ],
        loads=[
            {
                "name": "밀기",
                "type": "force",
                "on": "멀리 위",
                "magnitude": 100,
                "unit": "N",
                "direction": [0, 0, -1],
            }
        ],
    )
    _, result = _solve(tmp_path)
    want = -100 * 60 / (E * AREA)
    for height in (60, 110):
        assert _face(tmp_path, height)[2] == pytest.approx(want, rel=0.01)
    assert result["reactions"]["막대 아래"] == pytest.approx([0, 0, 100], abs=0.1)


# --- 강체 면의 하중 ---------------------------------------------------------------


def _headed(work: Path, load: dict[str, Any], *, large: bool = False) -> None:
    """바닥을 고정한 막대(60) 위에 강체 머리(20) — 하중은 머리에."""
    _stack(
        work,
        {"막대": (0, 60), "머리": (60, 80)},
        rigid=("머리",),
        contacts=[
            {"name": "붙임", "type": "bonded", "source": "막대 위", "target": "머리 아래"}
        ],
        constraints=[FIXED],
        loads=[{"name": "하중", **load}],
        large=large,
    )


def test_강체_면의_힘은_팔_길이만큼_모멘트를_낸다(ready: None, tmp_path: Path) -> None:
    """머리 윗면(막대 끝에서 20 mm)을 옆으로 10 N — 막대 끝은 힘 F 와 모멘트 F·20 을 받는다:
    δ = FL³/3EI + F·a·L²/2EI + FL/kGA. 모멘트를 빠뜨리면 1/3 모자란다."""
    _headed(
        tmp_path,
        {
            "type": "force",
            "on": "머리 위",
            "magnitude": 10,
            "unit": "N",
            "direction": [1, 0, 0],
        },
    )
    summary, result = _solve(tmp_path)
    assert "force:머리 위" in summary["constrained_regions"]
    bend = 10 * 60**3 / 3 + 10 * 20 * 60**2 / 2
    assert _face(tmp_path, 60)[0] == pytest.approx(
        bend / (E * INERTIA) + 10 * 60 / SHEAR, rel=0.01
    )
    assert result["reactions"]["막대 아래"] == pytest.approx([-10, 0, 0], abs=1e-2)


def test_강체_면의_압력과_모멘트(ready: None, tmp_path: Path) -> None:
    """윗면 압력 2 MPa → 막대가 pL/E = 0.06 mm 줄고 반력 200 N. 옆면 압력 0.1 MPa 는 면
    중심(막대 끝에서 10 mm)의 힘 20 N 과 같다. 모멘트 1000 N·mm → θ = ML/EI, 끝 이동 θL/2."""
    top = tmp_path / "top"
    _headed(top, {"type": "pressure", "on": "머리 위", "magnitude": 2, "unit": "MPa"})
    _, result = _solve(top)
    assert _face(top, 60)[2] == pytest.approx(-2 * 60 / E, rel=2e-3)
    assert result["reactions"]["막대 아래"][2] == pytest.approx(200, rel=1e-4)

    side = tmp_path / "side"
    _headed(side, {"type": "pressure", "on": "머리 옆", "magnitude": 0.1, "unit": "MPa"})
    _, result = _solve(side)
    bend = 20 * 60**3 / 3 + 20 * 10 * 60**2 / 2
    assert _face(side, 60)[0] == pytest.approx(
        bend / (E * INERTIA) + 20 * 60 / SHEAR, rel=0.01
    )
    assert result["reactions"]["막대 아래"][0] == pytest.approx(-20, rel=1e-3)

    turn = tmp_path / "turn"
    _headed(
        turn,
        {
            "type": "moment",
            "on": "머리 위",
            "magnitude": 1000,
            "unit": "N*mm",
            "direction": [0, 1, 0],
        },
    )
    _solve(turn)
    assert _face(turn, 60)[0] == pytest.approx(1000 * 60**2 / (2 * E * INERTIA), rel=0.01)


def test_강체에_건_모멘트는_크게_돌아도_줄지_않는다(ready: None, tmp_path: Path) -> None:
    """큰 변형 30° — 막대가 반지름 L/θ 의 원호로 휜다. 고정 방향 힘 짝이면 모멘트가 cos θ 로
    준다(강체의 회전 절점에 건다)."""
    theta = math.radians(30)
    _headed(
        tmp_path,
        {
            "type": "moment",
            "on": "머리 위",
            "magnitude": theta * E * INERTIA / 60,
            "unit": "N*mm",
            "direction": [0, 1, 0],
        },
        large=True,
    )
    summary, _ = _solve(tmp_path)
    assert "약 40°" in summary["conditions_skipped"]
    radius = 60 / theta
    x, _, z = _face(tmp_path, 60)
    assert x == pytest.approx(radius * (1 - math.cos(theta)), rel=0.01)
    # 두께가 있는 막대라 원호보다 κ²I/A·L(0.04 mm)의 두 배쯤 더 준다.
    assert z == pytest.approx(radius * math.sin(theta) - 60, abs=0.1)


# --- 강체끼리의 본딩 --------------------------------------------------------------


def _two_heads(work: Path, kind: str, *, declared: bool = True) -> None:
    contacts = [
        {
            "name": "막대 붙임",
            "type": "bonded",
            "source": "막대 위",
            "target": "아랫머리 아래",
        },
        {"name": "머리 붙임", "type": kind, "source": "아랫머리 위", "target": "윗머리 아래"},
    ]
    _stack(
        work,
        {"막대": (0, 60), "아랫머리": (60, 70), "윗머리": (70, 80)},
        rigid=("아랫머리", "윗머리"),
        contacts=contacts if declared else [],
        constraints=[FIXED],
        loads=[
            {
                "name": "옆 힘",
                "type": "force",
                "on": "윗머리 위",
                "magnitude": 10,
                "unit": "N",
                "direction": [1, 0, 0],
            }
        ],
    )


@pytest.mark.parametrize(
    ("mode", "declared"), [("lever", True), ("lever", False), ("shared", True)]
)
def test_본딩한_강체끼리는_한_강체로_움직인다(
    ready: None,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    mode: str,
    declared: bool,
) -> None:
    """강체 머리를 둘로 나눠 붙여도 하나일 때와 같은 손셈이다. 접촉을 선언하지 않으면 맞닿은
    바디를 묶는 규칙으로 같은 답이 나온다."""
    monkeypatch.setenv("CALCULIX_BONDING", mode)
    _two_heads(tmp_path, "bonded", declared=declared)
    summary, result = _solve(tmp_path)
    assert summary["rigid_bodies"] == "아랫머리 · 윗머리"
    deck = (tmp_path / "model.inp").read_text(encoding="utf-8")
    assert deck.count("*RIGID BODY") == 1
    bend = 10 * 60**3 / 3 + 10 * 20 * 60**2 / 2
    assert _face(tmp_path, 60)[0] == pytest.approx(
        bend / (E * INERTIA) + 10 * 60 / SHEAR, rel=0.01
    )
    assert result["reactions"]["막대 아래"] == pytest.approx([-10, 0, 0], abs=1e-2)


@pytest.mark.parametrize("mode", ["lever", "shared"])
def test_강체끼리의_마찰은_막는다(
    ready: None, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, mode: str
) -> None:
    monkeypatch.setenv("CALCULIX_BONDING", mode)
    _two_heads(tmp_path, "frictional")
    with pytest.raises(StageFailure, match="본딩만 받습니다"):
        _solve(tmp_path)
