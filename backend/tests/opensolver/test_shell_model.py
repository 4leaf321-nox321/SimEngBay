"""CompCore 「해석용 셸 모델(시트 바디)」(2026-10-15)을 **CalculiX 로 끝까지** 푼다.

시트 바디는 두께가 없는 면 파트다(`bodies[].kind: "sheet"`). 중간면이 곧 형상이고
(`midsurface.bodies[].source: "sheet"`), 두께는 파트 설정의 쉘 두께로 온다. 막던 것은 넷이었다
(2026-10-16):

- 부피가 없는 형상을 「gmsh 가 부피를 읽지 못했다」 로 막았다(`mesh.probe_volumes`).
- 본 형상의 시트와 중간면의 시트가 한 자리에 두 벌 메시됐다(`mesh._head_lines` 가 지운다).
- 쉘 삼각형을 S3 로 적으면서 6절점을 줬다 — 외팔보가 30% 단단했다(`mesh.read_mesh`).
- 시트의 접착 띠와 받침 윗면이 같은 자리라 「쉘끼리의 접촉」 으로 읽혔다
  (`build._with_face_parts`).

손셈은 CompCore 픽스처 설명서(`README-조건픽스처.md`) 그대로다 — SECC(E 205 GPa · 푸아송비
0.29), 요소 2 mm.
"""

from __future__ import annotations

import json
import re
import shutil
from pathlib import Path
from typing import Any

import pytest

from app.core.calculix import tools
from app.core.calculix.mesh import read_mesh
from app.core.regions import match_regions
from app.core.run import run_stage
from app.core.spec import parse_spec
from app.core.stages import STAGES, StageFailure

pytestmark = pytest.mark.opensolver

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "doe"
CANTILEVER = FIXTURES / "셸모델_시트외팔보"
ASSEMBLY = FIXTURES / "셸모델_시트받침조립"
NO_THICKNESS = FIXTURES / "셸모델_두께없음"


@pytest.fixture
def ready() -> None:
    for find in (tools.gmsh_bin, tools.ccx_bin):
        try:
            find()
        except StageFailure as failure:
            pytest.skip(str(failure))


def _place(folder: Path, workdir: Path) -> None:
    points = folder / "points"
    workdir.mkdir(parents=True, exist_ok=True)
    shutil.copy(points / "p0001.step", workdir / "input.step")
    shutil.copy(points / "p0001.json", workdir / "topology.json")
    if (points / "p0001_mid.step").is_file():
        shutil.copy(points / "p0001_mid.step", workdir / "input_mid.step")


def _spec(**extra: Any) -> dict[str, Any]:
    return {"recipe": "static", "solver": "calculix", "mesh": {"element_size_mm": 2}, **extra}


def _solve(workdir: Path, spec: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    summary: dict[str, Any] = {}
    for stage in STAGES:
        done = run_stage(
            stage,
            parse_spec(spec),
            workdir,
            input_name="input.step",
            version=252,
            ansys_root=None,
            solver_processes=2,
            timeout_seconds=900,
            visual_modes=6,
        )
        summary.update(done.summary)
    result = json.loads((workdir / "result.json").read_text(encoding="utf-8"))
    return result, summary


def test_시트_외팔보가_손셈에_맞는다(ready: None, tmp_path: Path) -> None:
    """100 x 20 x t1.2 시트 외팔보, 하중면에 1.8 N. 손셈 끝 처짐 0.278 mm(보 이론 — 판 이론의
    아래 한계 0.254), 뿌리 응력 16.9 MPa. 실측(2026-10-16): 0.2766 mm · 17.18 MPa.

    부피가 하나도 없는 형상이다 — 고치기 전에는 메시 전에 멈췄고, 고친 뒤에도 S3 에 6절점을
    물려 0.185 mm 로 단단했다.
    """
    _place(CANTILEVER, tmp_path)
    result, summary = _solve(tmp_path, _spec())
    assert summary["shell_bodies"] == "전체 1.2 mm"
    deck = (tmp_path / "model.inp").read_text(encoding="utf-8")
    assert "TYPE=S6" in deck and "TYPE=S3," not in deck and "TYPE=C3D" not in deck
    assert result["max_displacement"] == pytest.approx(0.278, rel=0.03)
    # 응력은 겉면이다 — 손셈은 뿌리의 굽힘 응력이고, 뿌리 구석의 집중이 조금 얹힌다.
    assert result["max_von_mises"] == pytest.approx(16.9, rel=0.1)
    # 질량 = 넓이 x 두께 x 밀도(2000 mm² x 1.2 mm x 7850 kg/m³).
    assert summary["mass_kg"] == pytest.approx(0.0188, rel=0.01)
    # 반력 = 압력 x 하중면(0.001 MPa x 90 x 20) — 손셈 1.8 N. 하중면이 물림 띠와 모서리를
    # 나눠 그 절점의 압력이 RF 에서 빠지던 몫(1.7945 N)을 덱이 되돌린다.
    assert result["reactions"]["물림 띠"] == pytest.approx([0.0, 0.0, 1.8], abs=1e-4)
    # 솔리드가 없어도 그림이 나온다.
    assert (tmp_path / "mode_01.vtp").is_file()


def test_시트를_솔리드_받침에_접착해_푼다(ready: None, tmp_path: Path) -> None:
    """솔리드 받침(base) 위에 시트(skin)를 접착 띠로 붙였다. 손셈 끝 처짐 0.173 mm.
    실측(2026-10-16): 0.1767 mm · 12.54 MPa · *TIE 하나. 2026-11-17 부터 `*TIE` 가 아니라
    구속식(`*EQUATION`, x · y · z)으로 묶는다 — `*TIE` 는 쉘을 펼친 절점을 모두 묶어 강체
    회전을 잡았다(`test_bonding` 의 자유-자유 시험).

    접착 띠(시트)와 받침 윗면(솔리드)이 같은 자리에 있다 — 쉘 면에 파트 이름을 달기 전에는
    두 면을 한 파트로 읽어 「쉘끼리의 접촉」 으로 막았다.
    """
    _place(ASSEMBLY, tmp_path)
    result, summary = _solve(tmp_path, _spec())
    assert summary["shell_bodies"] == "skin 1.2 mm"
    deck = (tmp_path / "model.inp").read_text(encoding="utf-8")
    assert "*TIE" not in deck and deck.count("*EQUATION") == 1
    assert "TYPE=S6" in deck and "TYPE=C3D10" in deck
    assert result["max_displacement"] == pytest.approx(0.173, rel=0.05)
    # 받침(4000 mm³) + 시트(2000 mm² x 1.2 mm) = 6400 mm³ x 7850 kg/m³.
    assert summary["mass_kg"] == pytest.approx(0.0502, rel=0.01)
    # 반력 — 손셈 1.6 N(0.001 MPa x 80 x 20). 시트가 구속식으로 받침에 얹혀 받침 바닥이
    # 받는다.
    assert result["reactions"]["받침 바닥"] == pytest.approx([0.0, 0.0, 1.6], abs=1e-4)


def test_쉘이_있어도_솔리드_면의_메시_힌트가_그_면에_걸린다(
    ready: None, tmp_path: Path
) -> None:
    """면 힌트는 면만 먼저 메시해 번호를 찾는다(1차 통과). 중간면은 본 통과에서 **먼저** 읽혀
    번호 앞자리를 차지하는데 1차 통과는 그것을 안 읽어서, 쉘이 있는 모델의 솔리드 면 힌트가
    중간면 면 수만큼 밀린 다른 면에 걸렸다(2026-10-16 — 「받침 바닥」 이 5 로, 본 통과에서는
    7)."""
    _place(ASSEMBLY, tmp_path)
    topology = tmp_path / "topology.json"
    payload = json.loads(topology.read_text(encoding="utf-8"))
    payload["conditions"].setdefault("mesh_hints", []).append(
        {"name": "바닥 촘촘히", "on": "받침 바닥", "element_size": 0.7}
    )
    topology.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    run_stage(
        "modeling",
        parse_spec(_spec()),
        tmp_path,
        input_name="input.step",
        version=252,
        ansys_root=None,
        solver_processes=2,
        timeout_seconds=900,
        visual_modes=6,
    )
    geo = (tmp_path / "model.geo").read_text(encoding="utf-8")
    hinted = [int(one) for one in re.findall(r"Surface\{(\d+)\}; \} \} = 0\.7;", geo)]
    mesh = read_mesh(tmp_path / "model.msh", require_solid=False)
    found = match_regions(payload, mesh.faces, wanted_regions=["받침 바닥"])
    assert hinted and hinted == found.faces["받침 바닥"]


def test_두께_없는_시트는_까닭을_달고_멈춘다(ready: None, tmp_path: Path) -> None:
    """CompCore 가 두께를 못 받아 중간면을 못 만들었다 — 그 말을 그대로 전한다."""
    _place(NO_THICKNESS, tmp_path)
    with pytest.raises(StageFailure) as caught:
        _solve(tmp_path, _spec())
    assert "두께가 없습니다" in str(caught.value)


def test_CAD_조건을_끄면_시트를_풀_길이가_없다(ready: None, tmp_path: Path) -> None:
    """쉘 두께는 CAD 의 파트 설정으로만 온다. 끄고 돌리면 시트를 지운 채 풀 것이 아니라 멈춘다
    — 지운 채 풀면 그 파트 없이 그럴듯한 답이 나온다."""
    _place(ASSEMBLY, tmp_path)
    spec = _spec(
        conditions_from="spec",
        constraints=[{"region": "받침 바닥"}],
    )
    with pytest.raises(StageFailure) as caught:
        _solve(tmp_path, spec)
    message = str(caught.value)
    assert "skin" in message and "CAD 가 보낸 조건 사용" in message


@pytest.mark.ansys
@pytest.mark.parametrize(
    ("folder", "held", "tip", "force"),
    [(CANTILEVER, "물림 띠", 0.278, 1.8), (ASSEMBLY, "받침 바닥", 0.173, 1.6)],
    ids=["외팔보", "받침조립"],
)
def test_두_솔버가_시트_모델을_같게_푼다(
    ready: None, tmp_path: Path, folder: Path, held: str, tip: float, force: float
) -> None:
    """**교차 검증 — 시트.** Ansys 는 본 형상의 시트를 빼고 중간면의 시트를 쉘로 푼다.
    실측(2026-10-16, 손셈 / CalculiX / Ansys): 외팔보 0.278 / 0.2766 / 0.2714 mm · 반력 1.8 N
    셋 다, 받침조립 0.173 / 0.1767 / 0.1702 mm · 반력 1.6 N 셋 다.

    본 형상의 시트를 그대로 두면 두께 없는 면 바디가 남아 Mechanical 이 입력 파일을 「Send
    Sheet Properties」 에서 끊었다. 쉘 파트의 구속은 추출이 중간면 판으로 조건을 읽다 「못
    옮겼다」 로 잃어 반력이 비었다. 받침조립의 쉘은 전체 차수가 거절되면 1차(SHELL181)로 떨어져
    0.1757 mm 가 났다 — 면 바디마다 차수를 못 박는다(SHELL281).
    """
    import os

    from app.core import executors
    from app.core.stages import StageContext

    found: dict[str, dict[str, Any]] = {}
    for solver in ("calculix", "ansys"):
        work = tmp_path / solver
        _place(folder, work)
        spec = _spec(solver=solver)
        (work / "spec.json").write_text(json.dumps(spec, ensure_ascii=False), encoding="utf-8")
        if solver == "calculix":
            _solve(work, spec)
        else:
            runner = executors.resolve(
                os.environ.get("ANSYS_TEST_EXECUTOR", "local"),
                python=(
                    Path(os.environ["ANSYS_TEST_PYTHON"])
                    if os.environ.get("ANSYS_TEST_PYTHON")
                    else None
                ),
            )
            for stage in STAGES:
                runner.run(StageContext(stage=stage, spec=spec, workdir=work))
            deck = (work / "model.dat").read_text(encoding="utf-8", errors="replace")
            assert re.search(r"^et,\d+,281", deck, re.M), "쉘이 2차(SHELL281)가 아니다"
        found[solver] = json.loads((work / "result.json").read_text(encoding="utf-8"))
    for solver, result in found.items():
        assert result["max_displacement"] == pytest.approx(tip, rel=0.05), solver
        assert result["reactions"][held] == pytest.approx([0.0, 0.0, force], abs=1e-3), solver


# --- 쉘의 모서리(두께 쪽 면) -------------------------------------------------------

#: 시트 외팔보(100 x 20 x t1.2, E 205 GPa)의 단면 2차 모멘트 b t³ / 12 = 2.88 mm⁴.
STIFFNESS = 205_000 * 20 * 1.2**3 / 12
ROOT_FIXED = {"name": "뿌리 고정", "type": "fixed_support", "on": "뿌리"}
TIP_FORCE = {
    "name": "끝 힘",
    "type": "force",
    "on": "끝",
    "magnitude": 1.0,
    "unit": "N",
    "direction": [0, 0, -1],
}
TIP_PULL = {"name": "끝 당김", "type": "displacement", "on": "끝", "z": -0.5}


def _edge_model(
    work: Path,
    constraints: list[dict[str, Any]],
    loads: list[dict[str, Any]],
    hints: list[dict[str, Any]] | None = None,
) -> None:
    """시트 외팔보의 조건을 모서리로 옮긴다 — x = 0 「뿌리」, x = 100 「끝」, y = 0 의 「옆」
    은 물림 띠의 경계에서 두 모서리로 갈렸다."""

    def edge(x: float, y: float, length: float) -> dict[str, Any]:
        row = {"midpoint": [x, y, 0.0], "length": length}
        return {**row, "mid": [{"edge": row}]}

    _place(CANTILEVER, work)
    path = work / "topology.json"
    payload = json.loads(path.read_text(encoding="utf-8"))
    payload["regions"].update(
        {
            "뿌리": [edge(0, 10, 20)],
            "끝": [edge(100, 10, 20)],
            "옆": [edge(5, 0, 10), edge(55, 0, 90)],
        }
    )
    payload["conditions"].update(
        constraints=constraints, loads=loads, mesh_hints=list(hints or [])
    )
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")


def _model(work: Path, element: float) -> dict[str, Any]:
    """모델링까지만 — 메시를 보려고."""
    done = run_stage(
        "modeling",
        parse_spec({**_spec(), "mesh": {"element_size_mm": element}}),
        work,
        input_name="input.step",
        version=252,
        ansys_root=None,
        solver_processes=2,
        timeout_seconds=300,
        visual_modes=6,
    )
    return done.summary


def _check_edges(held: dict[str, Any], pulled: dict[str, Any]) -> None:
    """손셈 — 끝 힘 1 N 의 처짐 PL³/3EI = 0.5646 mm, 끝을 0.5 mm 당긴 반력 3EIδ/L³ = 0.886 N.
    판이라 뿌리가 폭 방향으로 못 휘어 손셈보다 2 % 단단하다(푸아송비를 0 으로 두면 0.56459 mm
    — 손셈과 다섯 자리가 같다)."""
    assert held["max_displacement"] == pytest.approx(1e6 / (3 * STIFFNESS), rel=0.03)
    assert held["reactions"]["뿌리"] == pytest.approx([0, 0, 1.0], abs=1e-3)
    force = 3 * STIFFNESS * 0.5 / 1e6
    assert pulled["reactions"]["끝"] == pytest.approx([0, 0, -force], rel=0.03, abs=1e-3)
    assert pulled["reactions"]["뿌리"] == pytest.approx([0, 0, force], rel=0.03, abs=1e-3)


def test_쉘_모서리의_고정과_힘과_변위가_손셈에_맞는다(ready: None, tmp_path: Path) -> None:
    """실측(2026-12-25, 요소 2 mm): 0.55348 mm · 반력 1.0 N, 당김 반력 0.9036 N. 고정 지지가
    회전을 안 묶으면 같은 덱이 1.3e8 mm 로 **오류 없이** 끝난다."""
    _edge_model(tmp_path / "held", [ROOT_FIXED], [TIP_FORCE])
    _edge_model(tmp_path / "pulled", [ROOT_FIXED, TIP_PULL], [])
    held, _ = _solve(tmp_path / "held", _spec())
    pulled, _ = _solve(tmp_path / "pulled", _spec())
    _check_edges(held, pulled)


def test_모서리와_쉘_면의_메시_힌트가_걸리고_못_건_것은_넘김으로_나온다(
    ready: None, tmp_path: Path
) -> None:
    """쉘 파트의 면 힌트는 원래 겉면의 지문으로 찾아 두께의 절반만큼 비켜났다 — 전역 크기로
    풀고 로그에만 남았다. 이제 중간면에서 찾는다."""

    hints = [{"on": "옆", "element_size": 0.7}, {"on": "사라진 곳", "element_size": 0.7}]
    _edge_model(tmp_path / "edge", [ROOT_FIXED], [TIP_FORCE], hints)
    path = tmp_path / "edge" / "topology.json"
    payload = json.loads(path.read_text(encoding="utf-8"))
    lost = {"midpoint": [50, 10, 30], "length": 20}
    payload["regions"]["사라진 곳"] = [{**lost, "mid": [{"edge": lost}]}]
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    summary = _model(tmp_path / "edge", 2)
    mesh = read_mesh(tmp_path / "edge" / "model.msh", require_solid=False)
    pitch = {
        tuple(round(one, 3) for one in edge.midpoint): edge.length
        / len(mesh.edge_rings[edge.id])
        for edge in mesh.edges
    }
    assert pitch[(5, 0, 0)] < 0.71 and pitch[(55, 0, 0)] < 0.71
    assert pitch[(55, 20, 0)] == pytest.approx(2)
    assert "국부 메시 「사라진 곳」" in summary["conditions_skipped"]
    assert "「옆」" not in summary["conditions_skipped"]

    bracket = FIXTURES / "조건_강체지그_쉘브래킷"
    counts = []
    for name, more in (("plain", []), ("hinted", [{"on": "하중면", "element_size": 0.8}])):
        _place(bracket, tmp_path / name)
        path = tmp_path / name / "topology.json"
        payload = json.loads(path.read_text(encoding="utf-8"))
        payload["conditions"]["mesh_hints"] += more
        path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        counts.append(_model(tmp_path / name, 5)["nodes"])
    assert counts[1] > 2 * counts[0]


def test_솔리드의_엣지_그룹에도_요소_크기가_걸린다(ready: None, tmp_path: Path) -> None:
    """CompCore 의 엣지 줄 그대로(`{midpoint, length, radius?, body?}`). 구멍 둘레는 중점이
    이음매에 달려 있어, 이음매에서 비켜난 자리를 줘도 찾아야 한다."""
    for name, row, size, element in (
        ("조건_두바디_두재료", [0, -20, 25, 40, None, "블록"], 1.0, 5),
        ("조건_원통_SI", [20, 5, 10, 31.416, 5, None], 0.0006, 5),
    ):
        x, y, z, length, radius, body = row
        fingerprint = {"midpoint": [x, y, z], "length": length, "radius": radius, "body": body}
        work = tmp_path / name
        work.mkdir()
        shutil.copy(FIXTURES / name / "points" / "p0001.step", work / "input.step")
        payload = json.loads(
            (FIXTURES / name / "points" / "p0001.json").read_text(encoding="utf-8")
        )
        payload["regions"]["테두리"] = [
            {k: v for k, v in fingerprint.items() if v is not None}
        ]
        payload["conditions"]["mesh_hints"] = [{"on": "테두리", "element_size": size}]
        (work / "topology.json").write_text(
            json.dumps(payload, ensure_ascii=False), encoding="utf-8"
        )
        summary = _model(work, element)
        assert "테두리" not in str(summary.get("conditions_skipped"))
        mesh = read_mesh(work / "model.msh")
        near = [one for one in mesh.edges if one.length == pytest.approx(length, rel=0.01)]
        # 크기는 선언된 길이 단위(SI 면 m)로 온다 — 0.0006 m = 0.6 mm.
        wanted = size * (1000 if name.endswith("SI") else 1)
        finest = min(one.length / len(mesh.edge_rings[one.id]) for one in near)
        assert finest == pytest.approx(wanted, rel=0.1)


@pytest.mark.ansys
def test_두_솔버가_쉘_모서리의_조건을_같게_푼다(ready: None, tmp_path: Path) -> None:
    """**교차 검증 — 쉘의 모서리.** 고정 지지가 회전까지 묶나, 힘이 길이로 고르게 나뉘나,
    변위가 이동만 정하나, 엣지 그룹의 요소 크기가 그 모서리에 듣나를 함께 본다. 실측은 문서의
    「쉘의 모서리」 절."""
    import os

    from app.core import executors
    from app.core.stages import StageContext

    runner = executors.resolve(
        os.environ.get("ANSYS_TEST_EXECUTOR", "local"),
        python=(
            Path(os.environ["ANSYS_TEST_PYTHON"])
            if os.environ.get("ANSYS_TEST_PYTHON")
            else None
        ),
    )
    base = Path(os.environ.get("ANSYS_TEST_WORK_DIR") or tmp_path) / tmp_path.name
    shutil.rmtree(base, ignore_errors=True)
    hints: list[dict[str, Any]] = [{"on": "옆", "element_size": 0.7}]
    cases: list[tuple[str, list[dict[str, Any]], list[dict[str, Any]]]] = [
        ("held", [ROOT_FIXED], [TIP_FORCE]),
        ("pulled", [ROOT_FIXED, TIP_PULL], []),
    ]
    found: dict[str, dict[str, Any]] = {}
    for name, constraints, loads in cases:
        work = base / name
        _edge_model(work, constraints, loads, hints if name == "held" else [])
        spec = _spec(solver="ansys")
        (work / "spec.json").write_text(json.dumps(spec, ensure_ascii=False), encoding="utf-8")
        summary: dict[str, Any] = {}
        for stage in STAGES:
            summary.update(
                runner.run(StageContext(stage=stage, spec=spec, workdir=work)).summary
            )
        found[name] = json.loads((work / "result.json").read_text(encoding="utf-8"))
        found[name]["nodes"] = summary["nodes"]
    _check_edges(found["held"], found["pulled"])
    assert found["held"]["nodes"] > 1.5 * found["pulled"]["nodes"]
