"""**쉘끼리의 묶음 · 쉘이 낀 정적의 접촉 쌍**(CalculiX, 2026-12-25).

겹친 두 판의 중간면은 두께만큼 떨어진 채 묶는다.

전에는 「쉘끼리의 접촉은 아직 못 겁니다」 로 막았다. 병진만 묶으면 두 판이 서로 미끄러져 두
장을 포갠 만큼만 단단하고, 펼친 절점을 다 묶으면 강체 회전이 잡힌다(가짜 주파수). 여기서는
답을 아는 모양으로 본다 — 두께를 합친 한 장, 물린 외팔보의 손셈, 자유-자유의 0 Hz 여섯.
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import Any

import pytest

from app.core.calculix import tools
from app.core.stages import StageFailure
from tests.opensolver.test_shell_model import ASSEMBLY, _solve, _spec, ready

pytestmark = pytest.mark.opensolver

__all__ = ["ready"]
WIDTH = 20.0
E = 205000.0  # SECC, MPa

#: 판 하나 — (모서리 자리, 길이 방향 벡터, 두께, 요소 크기). 폭은 늘 y 로 20 mm.
Plate = tuple[tuple[float, float, float], tuple[float, float, float], float, float]


def _plates(
    work: Path,
    plates: dict[str, Plate],
    kind: str | None,
    *,
    constraints: list[dict[str, Any]] | None = None,
    loads: list[dict[str, Any]] | None = None,
    block: tuple[float, float] | None = None,
) -> None:
    """시트 파트만 든 점 파일 — 영역 이름은 판 이름이고, 접촉은 앞의 두 판 사이다. `block` 이면
    그 (길이, 높이)의 솔리드 블록을 z = 0 부터 더하고, 접촉은 판과 「블록 위」 사이다."""
    work.mkdir(parents=True, exist_ok=True)
    point = json.loads((ASSEMBLY / "points" / "p0001.json").read_text(encoding="utf-8"))
    given = point["conditions"]
    point["bodies"], point["regions"], given["body_settings"], sheets = [], {}, [], []
    lines = ['SetFactory("OpenCASCADE");']
    for index, (name, (corner, along, thick, size)) in enumerate(plates.items()):
        corners = [
            [corner[k] + s * along[k] + (WIDTH * t if k == 1 else 0.0) for k in range(3)]
            for s, t in ((0, 0), (1, 0), (1, 1), (0, 1))
        ]
        first = 10 * index + 1
        for at, spot in enumerate(corners):
            lines.append(f"Point({first + at}) = {{{', '.join(f'{x:.9g}' for x in spot)}}};")
        for at in range(4):
            lines.append(f"Line({first + at}) = {{{first + at}, {first + (at + 1) % 4}}};")
        lines.append(f"Curve Loop({first}) = {{{first}:{first + 3}}};")
        lines.append(f"Plane Surface({first}) = {{{first}}};")
        length = sum(one * one for one in along) ** 0.5
        shape = {
            "area": WIDTH * length,
            "centroid": [sum(one[k] for one in corners) / 4 for k in range(3)],
        }
        face = {**shape, "normal": [-along[2] / length, 0.0, along[0] / length]}
        box = [[pick(one[k] for one in corners) for k in range(3)] for pick in (min, max)]
        body = {"name": name, "step_product": name, "bbox": box, **shape}
        point["regions"][name] = [{**face, "body": name, "mid": [{"face": face}]}]
        point["bodies"].append({**body, "volume": 0.0, "kind": "sheet"})
        sheets.append({**body, "thickness": thick, "faces": 1, "source": "sheet"})
        given["body_settings"].append(
            {
                "name": name,
                "behavior": "deformable",
                "representation": "shell",
                "thickness": thick,
                "suppressed": False,
                "mesh": {"element_size": size, "method": "automatic", "order": "quadratic"},
            }
        )
    point["midsurface"].update(bodies=sheets, area=sum(one["area"] for one in sheets))
    point["quality"]["solids"] = 0
    (work / "plates.geo").write_text("\n".join(lines), encoding="utf-8")
    tools.run(
        tools.gmsh_bin(),
        ["plates.geo", "-0", "-o", "input.step", "-v", "1"],
        cwd=work,
        timeout_seconds=60,
        what="gmsh",
    )
    names = list(plates)
    shutil.copy(work / "input.step", work / "input_mid.step")
    if block:
        length, height = block
        lines[1:] = [f"Box(1) = {{0, 0, 0, {length}, {WIDTH}, {height}}};"]
        (work / "plates.geo").write_text("\n".join(lines), encoding="utf-8")
        tools.run(
            tools.gmsh_bin(),
            ["plates.geo", "-0", "-o", "input.step", "-v", "1"],
            cwd=work,
            timeout_seconds=60,
            what="gmsh",
        )
        point["bodies"].append(
            {
                "name": "블록",
                "step_product": "블록",
                "volume": length * WIDTH * height,
                "kind": "solid",
                "area": 2 * (length * (WIDTH + height) + WIDTH * height),
                "centroid": [length / 2, 10, height / 2],
                "bbox": [[0, 0, 0], [length, WIDTH, height]],
            }
        )
        point["quality"]["solids"] = 1
        for label, z, up in (("위", height, 1), ("아래", 0, -1)):
            point["regions"][f"블록 {label}"] = [
                {
                    "body": "블록",
                    "centroid": [length / 2, 10, z],
                    "area": length * WIDTH,
                    "normal": [0, 0, up],
                }
            ]
        names.insert(1, "블록")
    given["named_selections"] = []
    given["materials"][0]["apply_to"] = names
    given["constraints"] = constraints or []
    given["loads"] = loads or []
    contact = {**given["contacts"][0], "type": kind, "friction": None}
    if kind == "frictional":
        contact["friction"] = 0.2
    given["contacts"] = (
        [{**contact, "source": names[0], "target": "블록 위" if block else names[1]}]
        if kind is not None
        else []
    )
    (work / "topology.json").write_text(
        json.dumps(point, ensure_ascii=False), encoding="utf-8"
    )


def _modes(work: Path) -> list[float]:
    result, _ = _solve(work, _spec(recipe="modal", modes=4))
    return [one["frequency_hz"] for one in result["modes"]]


def _flat(x: float, length: float, z: float, thick: float, size: float) -> Plate:
    return ((x, 0.0, z), (length, 0.0, 0.0), thick, size)


FIXED = {"name": "고정", "type": "fixed_support", "on": "물림", "cs": "global"}


@pytest.mark.parametrize("thin", [1.2, 0.8], ids=["같은두께", "다른두께"])
def test_붙인_두_판은_두께를_합친_한_장처럼_떤다(
    ready: None, tmp_path: Path, thin: float
) -> None:
    """100 x 20 자유-자유 — 0 Hz 여섯(강체 회전을 잡지 않는다)과 굽힘 1차가 한 장과 같다."""
    thick = 2.4 - thin
    _plates(tmp_path / "one", {"판": _flat(0, 100, 0, 2.4, 2.0)}, None)
    _plates(
        tmp_path / "two",
        {"위": _flat(0, 100, 1.2, thin, 2.7), "아래": _flat(0, 100, 0, thick, 2.0)},
        "bonded",
    )
    one, two = _modes(tmp_path / "one"), _modes(tmp_path / "two")
    bending = next(at for at, value in enumerate(one) if value > 1)
    assert bending == 6
    assert max(two[:6]) < 1
    assert two[6:8] == pytest.approx(one[6:8], rel=0.01)


@pytest.mark.parametrize("roots", [("위", "아래"), ("아래",)], ids=["둘다", "아래만"])
def test_붙인_두_판의_끝_모서리를_고정하면_두께를_합친_외팔보다(
    ready: None, tmp_path: Path, roots: tuple[str, ...]
) -> None:
    """모서리 고정(회전까지)과 본딩이 **같은 절점에서 만난다** — 어느 쪽이 빠져도 처짐이 배로
    커진다. 끝 처짐 PL³/3EI(두께 2.4), 반력의 합은 건 힘이다.

    아래판만 고정하면 윗판의 끝은 **떠 있는 것이 맞다** — 두께의 절반이 갈라진 보의 반쪽이라
    뿌리가 더 돈다: 굽힘 균열 보(a/h = 0.5)의 회전 24 V M / (E' b h²) 의 절반, V = 1.71(Tada).
    실측 0.0764 mm, 손셈 0.0785."""
    held = [{**FIXED, "name": f"고정 {one}", "on": f"뿌리 {one}"} for one in roots]
    force = {"name": "끝 힘", "type": "force", "on": "끝", "magnitude": 1.0, "unit": "N"}
    _plates(
        tmp_path,
        {"위": _flat(0, 100, 1.2, 1.2, 2.7), "아래": _flat(0, 100, 0, 1.2, 2.0)},
        "bonded",
        constraints=held,
        loads=[{**force, "direction": [0, 0, -1]}],
    )
    path = tmp_path / "topology.json"
    point = json.loads(path.read_text(encoding="utf-8"))
    for name, part, x, z in (
        ("뿌리 위", "위", 0.0, 1.2),
        ("뿌리 아래", "아래", 0.0, 0.0),
        ("끝", "위", 100.0, 1.2),
    ):
        edge = {"midpoint": [x, WIDTH / 2, z], "length": WIDTH}
        point["regions"][name] = [{**edge, "body": part, "mid": [{"edge": edge}]}]
    path.write_text(json.dumps(point, ensure_ascii=False), encoding="utf-8")
    result, _ = _solve(tmp_path, _spec())
    tip = 1e6 / (3 * E * WIDTH * 2.4**3 / 12)
    if len(roots) == 1:
        tip += 12 * 1.71 * (1 - 0.3**2) * 1e4 / (E * WIDTH * 2.4**2)
    assert result["max_displacement"] == pytest.approx(tip, rel=0.04)
    total = [sum(one[k] for one in result["reactions"].values()) for k in range(3)]
    assert total == pytest.approx([0, 0, 1.0], abs=1e-3)


@pytest.mark.parametrize("kind", ["frictionless", "no_separation"])
def test_미끄러지는_두_판은_따로_휜다(ready: None, tmp_path: Path, kind: str) -> None:
    """법선으로만 묶으면 휨은 두께 1.2 한 장의 주파수(2.4 의 절반)이고, 면을 따라 미끄러지는
    0 Hz 셋이 더 있다."""
    _plates(tmp_path / "one", {"판": _flat(0, 100, 0, 1.2, 2.0)}, None)
    _plates(
        tmp_path / "two",
        {"위": _flat(0, 100, 1.2, 1.2, 2.7), "아래": _flat(0, 100, 0, 1.2, 2.0)},
        kind,
    )
    one, two = _modes(tmp_path / "one"), _modes(tmp_path / "two")
    assert max(two[:9]) < 1
    assert two[9] == pytest.approx(one[6], rel=0.01)


@pytest.mark.parametrize("kind", ["bonded", "no_separation"])
def test_겹쳐_물린_판의_처짐과_반력이_손셈과_같다(
    ready: None, tmp_path: Path, kind: str
) -> None:
    """위판(100 mm)의 뿌리 20 mm 를 고정한 밑판에 겹쳤다 — 80 mm 외팔보에 고른 압력. 끝 처짐
    qL⁴/8EI, 반력은 압력 x 위판 넓이. no separation 도 뿌리의 회전은 전한다(면을 따라 밀리는
    것만 옆 구속이 잡는다)."""
    pressure = 0.001
    held: list[dict[str, Any]] = [FIXED]
    if kind == "no_separation":
        held.append(
            {"name": "옆", "type": "displacement", "on": "판", "x": 0, "y": 0, "cs": "global"}
        )
    _plates(
        tmp_path,
        {"판": _flat(0, 100, 1.2, 1.2, 2.0), "물림": _flat(0, 20, 0, 1.2, 1.7)},
        kind,
        constraints=held,
        loads=[
            {
                "name": "압력",
                "type": "pressure",
                "on": "판",
                "magnitude": pressure,
                "unit": "MPa",
                "direction": "normal",
            }
        ],
    )
    result, _ = _solve(tmp_path, _spec())
    tip = pressure * 80.0**4 / (8 * E * 1.2**3 / 12)
    assert result["max_displacement"] == pytest.approx(tip, rel=0.03)
    total = [sum(one[k] for one in result["reactions"].values()) for k in range(3)]
    assert abs(total[2]) == pytest.approx(pressure * 100 * WIDTH, rel=1e-3)
    assert total[:2] == pytest.approx([0, 0], abs=1e-3)


def test_모서리가_닿은_T_자는_까닭을_말하며_멈춘다(ready: None, tmp_path: Path) -> None:
    """누운 판 위에 선 판 — 모서리 절점 한 줄의 병진만 묶여 경첩이 되므로 걸지 않는다."""
    _plates(
        tmp_path,
        {"선판": ((50, 0, 0.6), (0, 0, 30), 1.2, 2.0), "판": _flat(0, 100, 0, 1.2, 2.0)},
        "bonded",
    )
    with pytest.raises(StageFailure, match="T 자 이음"):
        _solve(tmp_path, _spec(recipe="modal", modes=4))


def test_솔리드에_덧댄_판은_두께를_합친_한_장처럼_떤다(ready: None, tmp_path: Path) -> None:
    """2 mm 솔리드 보에 1 mm 쉘 판을 덧댔다 — 중간면은 면에서 0.5 mm 떨어져 있다. 전에는 병진만
    묶어 그 간극의 몫이 빠졌다: 굽힘 1차가 3 mm 한 장 1574 Hz 자리에서 1250 Hz(강성 -37 %)."""
    _plates(tmp_path / "one", {"판": _flat(0, 100, 0, 3.0, 2.0)}, None)
    _plates(
        tmp_path / "two", {"판": _flat(0, 100, 2.5, 1.0, 3.0)}, "bonded", block=(100.0, 2.0)
    )
    one, two = _modes(tmp_path / "one"), _modes(tmp_path / "two")
    assert max(two[:6]) < 1
    assert two[6:8] == pytest.approx(one[6:8], rel=0.01)


CUBE = (20.0, 10.0)
PRESSED = {
    "name": "누름",
    "type": "pressure",
    "on": "판",
    "magnitude": 2.5,
    "unit": "MPa",
    "direction": "normal",
}
PULLED = {
    "name": "당김",
    "type": "displacement",
    "on": "판",
    "x": 0.05,
    "y": 0,
    "cs": "global",
}


def _on(block: bool, size: float = 4.0) -> tuple[dict[str, Plate], dict[str, Any], str]:
    """누를 판(20 x 20 x 1.2)과 그 밑 — 솔리드 블록이거나 다른 쉘. (판들, 고정, 바닥 이름)"""
    if block:
        return {"판": _flat(0, 20, 10.6, 1.2, size)}, {**FIXED, "on": "블록 아래"}, "블록 아래"
    plates = {"판": _flat(0, 20, 1.2, 1.2, size), "물림": _flat(0, 20, 0, 1.2, 3.3)}
    return plates, FIXED, "물림"


@pytest.mark.parametrize("block", [True, False], ids=["솔리드위", "쉘위"])
@pytest.mark.parametrize(("kind", "slip"), [("frictional", 200.0), ("frictionless", 0.0)])
def test_눌러_끌면_마찰력이_마찰계수에_누르는_힘을_곱한_만큼이다(
    ready: None, tmp_path: Path, block: bool, kind: str, slip: float
) -> None:
    """1000 N 으로 누른 쉘 판을 0.05 mm 끈다 — 반력은 μN = 200 N(무마찰이면 0), 누르는 힘은
    그대로 전해진다. 판은 겉면끼리 닿으므로(중간면은 두께의 절반만큼 떨어져 있다) 틈을 메우며
    내려앉지 않는다."""
    plates, fixed, floor = _on(block)
    _plates(
        tmp_path,
        plates,
        kind,
        constraints=[fixed, PULLED],
        loads=[PRESSED],
        block=CUBE if block else None,
    )
    result, _ = _solve(tmp_path, _spec())
    assert "*CONTACT PAIR" in (tmp_path / "model.inp").read_text(encoding="utf-8")
    assert result["reactions"][floor] == pytest.approx([-slip, 0.0, 1000.0], abs=0.1)
    assert result["max_displacement"] == pytest.approx(0.05, rel=1e-3)


def test_힘으로_밀어도_미끄러지기_전이면_접촉으로_버틴다(ready: None, tmp_path: Path) -> None:
    """옆힘 100 N < μN 200 N — 접촉만으로 잡힌 판이 그 힘을 그대로 전한다."""
    plates, fixed, floor = _on(True)
    side = {"name": "옆힘", "type": "force", "on": "판", "magnitude": 100.0, "unit": "N"}
    _plates(
        tmp_path,
        plates,
        "frictional",
        constraints=[fixed],
        loads=[PRESSED, {**side, "direction": [1, 0, 0]}],
        block=CUBE,
    )
    result, _ = _solve(tmp_path, _spec())
    assert result["reactions"][floor] == pytest.approx([-100.0, 0.0, 1000.0], abs=0.1)


def test_상대_면_위에_그대로_그린_중간면은_까닭을_말하며_멈춘다(
    ready: None, tmp_path: Path
) -> None:
    """겉면이 처음부터 두께 절반만큼 파고든다 — 풀면 그만큼 밀려난 답이 나온다."""
    plates, fixed, _ = _on(True)
    plates["판"] = _flat(0, 20, 10.0, 1.2, 4.0)
    _plates(tmp_path, plates, "frictional", constraints=[fixed], loads=[PRESSED], block=CUBE)
    with pytest.raises(StageFailure, match="파고든 채"):
        _solve(tmp_path, _spec())
