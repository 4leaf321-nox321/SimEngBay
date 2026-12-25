"""STEP → 메시, 그리고 **그 메시에서 면 · 바디를 되찾기.**

Ansys 쪽은 Mechanical 이 형상을 들고 있어서 면을 물어보면 됐다. 여기서는 형상이 없고 메시만
있으므로, **표면 요소를 모아** 면마다 무게중심 · 면적 · 법선을 계산한다 — Mechanical 이 주던
것과 같은 종류의 값이다. 그래서 `app/core/regions` 의 매처를 **한 줄도 안 고치고** 쓴다
(실측 2026-10-02: `조건_측면가진` 의 바닥 · 기둥 끝 · 접합면이 그대로 풀렸다).

## 맞닿은 면을 쪼개 하나로 만든다

`BooleanFragments` 를 걸면 두 솔리드가 맞닿은 자리가 **한 면**이 되어 절점을 공유한다. 그것이
본딩 접촉의 상한이고, Ansys 의 bonded(MPC)와 1차에서 0.23% 차이였다(실측). 안 걸면 두 솔리드가
따로 메시되어 **붙어 있지 않은 모델**이 되고, 강체 모드가 바디마다 6개씩 나온다 — 값은
그럴듯한데 모델이 떨어져 있는 상태다.

## 파트를 메시 전에 안다

파트별 설정(해석 제외 · 파트 요소 크기)은 **메시를 만들기 전에** 걸려야 한다 — 빼려는
파트가 메시가 안 나오는 부품(나사산 붙은 나사)일 때가 많고, 크기는 메시가 시작할 때
정해진다. 그래서 gmsh 에게 형상만 읽혀(`-0`, 메시 없이) **부피마다 부피값 · 무게중심**을
묻는다(`probe_volumes`). `.geo` 의 `Mass` · `CenterOfMass` 가 답한다 — 실측 0.06초
(2026-10-04). 그 값으로 CAD 파트와 짝지은 뒤, 뺄 부피를 지우고(`Recursive Delete`) 파트
크기를 그 부피의 점에 준다.

## 단위

형상은 **늘 mm** 다(CompCore 계약). 그래서 메시도 mm 이고, 덱은 mm · tonne · N (MPa) 로 쓴다 —
Ansys 쪽 `ConsistentNMM` 과 같은 계라 주파수가 Hz, 변위가 mm 로 나온다.
"""

from __future__ import annotations

import logging
import math
from collections import defaultdict
from dataclasses import dataclass, field, replace
from itertools import pairwise
from pathlib import Path

from app.core.bodies import BodyRecord
from app.core.calculix import tools
from app.core.regions import EdgeRecord, FaceRecord
from app.core.stages import StageFailure

logger = logging.getLogger(__name__)

#: 2차 사면체(gmsh 형 11) → CalculiX `C3D10`. **마지막 두 절점이 바뀐다** — 모서리 순서가
#: gmsh 는 (3-4) · (2-4), CalculiX 는 (2-4) · (3-4) 다. 틀리면 ccx 가 야코비안으로 죽는다.
TET10_ORDER = (0, 1, 2, 3, 4, 5, 6, 7, 9, 8)
#: 1차 사면체. 굽힘에 지나치게 단단해서 기본으로 쓰지 않는다.
TET4_ORDER = (0, 1, 2, 3)
#: gmsh 요소형 번호 — 삼각형(1차 · 2차), 사면체(1차 · 2차).
TRIANGLE_KINDS = (2, 9)
#: 모서리 요소(1차 · 2차 — 2차의 가운데 절점은 셋째다).
LINE_KINDS = (1, 8)
TET_KINDS = {4: TET4_ORDER, 11: TET10_ORDER}


@dataclass(frozen=True)
class Mesh:
    """메시 한 벌 — 절점, 사면체(솔리드별), 면(지문), 바디(부피 · 무게중심)."""

    nodes: dict[int, tuple[float, float, float]]
    #: 솔리드(기하 부피 번호) → [(요소 번호, 절점들)]
    solids: dict[int, list[tuple[int, list[int]]]]
    faces: list[FaceRecord]
    bodies: list[BodyRecord]
    #: 면 번호 → 그 면의 절점 전부(2차 요소의 중간 절점까지)
    face_nodes: dict[int, set[int]]
    #: 껍데기 삼각형(모서리 셋) — 모드 형상 파일이 이것만 쓴다(`vtp.py`).
    triangles: list[tuple[int, int, int]]
    #: 면 번호 → 그 면의 삼각형들(모서리 셋). 압력 하중이 요소면을 적을 때 쓴다.
    face_triangles: dict[int, list[tuple[int, int, int]]]
    #: 면 번호 → 그 면 요소의 **절점 전부**(2차면 여섯). 힘을 나눌 때 쓴다 — 중간 절점을
    #: 빼면 모서리만 하중을 받아, 2차 요소에서는 오히려 **거꾸로 된** 분포가 된다(일관 하중은
    #: 모서리에 0 을 준다). 실측 2026-10-03: 구멍면 절점 436 중 57 만 받았다.
    face_rings: dict[int, list[list[int]]]
    second_order: bool
    #: 쉘 면(중간면의 기하 면 번호) → [(요소 번호, 절점들)]. 삼각형 — 2차면 6절점(`S6`).
    shells: dict[int, list[tuple[int, list[int]]]] = field(default_factory=dict)
    #: 형상의 모서리(선 번호가 `id`)와 그 요소의 절점들(끝 둘, 2차면 가운데 하나 더).
    edges: list[EdgeRecord] = field(default_factory=list)
    edge_rings: dict[int, list[list[int]]] = field(default_factory=dict)
    #: 메시를 고친 것 — 곡률 크기로 다시 만들었다 · 뒤집힌 2차 요소를 폈다. 사람에게 그대로
    #: 간다.
    repairs: tuple[str, ...] = ()
    #: 펴고도 남은 뒤집힌 요소(det J ≤ 0 — 꼭짓점 사면체가 뒤집힌 곧은 요소까지). 0 이어야
    #: 솔버에 넘긴다(`build_mesh`).
    inverted: int = 0

    @property
    def element_count(self) -> int:
        return sum(len(rows) for rows in self.solids.values()) + sum(
            len(rows) for rows in self.shells.values()
        )


#: `probe_volumes` 가 gmsh 에게 찍게 하는 줄의 머리. 다른 출력과 섞여도 이것으로 고른다.
PROBE_MARK = "SEB_VOLUME"
#: 쉘(중간면)의 면 하나 — 넓이 · 무게중심.
SURFACE_MARK = "SEB_SURFACE"
#: 메시가 쓰는 형상의 면 하나 — 넓이 · 무게중심(`measure`).
FACE_MARK = "SEB_FACE"
#: 그 형상의 모서리 하나 — 길이 · 무게중심(`measure`).
CURVE_MARK = "SEB_CURVE"
#: 부피 하나의 상자 — 겹칠 수 있는 바디 쌍을 고른다(`probe_volumes`).
BOX_MARK = "SEB_BOX"
#: 두 부피가 겹친 곳 — 부피 · 무게중심(`overlaps`).
OVERLAP_MARK = "SEB_OVERLAP"

#: 메시가 안 서면 곡률 크기를 켜고 다시 만든다 — 원 하나를 이만큼으로 나눈다(`build_mesh`).
#: 6 이 Ansys 의 기본 곡률 포착(약 70도, 원 하나에 다섯 남짓)과 비슷하다. 그래도 안 서면 12.
CURVATURE_TRIES = (6, 12)


@dataclass(frozen=True)
class Probe:
    """메시 없이 잰 형상 — 부피와 중간면의 면들(`volume` 칸이 넓이다)."""

    volumes: list[BodyRecord]
    surfaces: list[BodyRecord] = field(default_factory=list)
    curves: list[BodyRecord] = field(default_factory=list)
    """형상의 모서리들(`volume` 칸이 길이다) — `measure` 만 잰다."""
    #: 부피 번호 → 상자(xmin, ymin, zmin, xmax, ymax, zmax).
    boxes: dict[int, tuple[float, ...]] = field(default_factory=dict)


def probe_volumes(
    step: Path,
    workdir: Path,
    *,
    fragment: bool = True,
    timeout_seconds: int = 300,
    shell_step: Path | None = None,
    sheets: bool = False,
    tolerance: float = 0.0,
) -> Probe:
    """메시 없이 **gmsh 부피 번호마다 부피 · 무게중심 · 상자**(mm)를 잰다 — 파트와 짝짓는 데
    쓴다. 중간면이 있으면 **면 번호마다 넓이 · 무게중심**도 잰다(쉘 파트에 나눠 준다).

    `build_mesh` 와 **같은 머리**(형상 읽기 · 쪼개기)를 지나야 번호가 같다.
    """
    geo = workdir / "probe.geo"
    geo.write_text(
        "\n".join(
            [
                # 쪼개기 없이 잰다 — 지우기는 쪼개기 전에 하므로 그때의 번호가 필요하다.
                *_head_lines(step, False, shell_step, sheets=sheets, tolerance=tolerance),
                "vols() = Volume{:};",
                "For i In {0:#vols()-1}",
                "  m = Mass Volume{vols(i)};",
                "  c() = CenterOfMass Volume{vols(i)};",
                f'  Printf("{PROBE_MARK} %g %.12g %.12g %.12g %.12g", vols(i), m, c(0), c(1), '
                "c(2));",
                "  b() = BoundingBox Volume{vols(i)};",
                f'  Printf("{BOX_MARK} %g %.12g %.12g %.12g %.12g %.12g %.12g", vols(i), '
                "b(0), b(1), b(2), b(3), b(4), b(5));",
                "EndFor",
                *(
                    [
                        "For i In {0:#sh()-1}",
                        "  a = Mass Surface{sh(i)};",
                        "  c() = CenterOfMass Surface{sh(i)};",
                        f'  Printf("{SURFACE_MARK} %g %.12g %.12g %.12g %.12g", sh(i), a, '
                        "c(0), c(1), c(2));",
                        "EndFor",
                    ]
                    if shell_step is not None
                    else []
                ),
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    # `-v 3` 이어야 `Printf` 가 나온다(실측 — `-v 2` 면 아무것도 안 찍는다).
    done = tools.run(
        tools.gmsh_bin(),
        [str(geo), "-0", "-o", str(workdir / "probe.geo_unrolled"), "-nopopup", "-v", "3"],
        cwd=workdir,
        timeout_seconds=timeout_seconds,
        what="gmsh",
    )
    found = parse_probe(done.stdout or "")
    surfaces = parse_probe(done.stdout or "", mark=SURFACE_MARK)
    # **쉘만 있는 모델**(시트 하나 — 셸 모델)은 부피가 없다. 중간면의 면이 있으면 정상이다.
    if not found and not surfaces:
        tail = (done.stdout or "")[-1500:] + (done.stderr or "")[-1500:]
        raise StageFailure("mesh_failed", f"gmsh 가 형상의 부피를 읽지 못했습니다:\n{tail}")
    return Probe(volumes=found, surfaces=surfaces, boxes=parse_boxes(done.stdout or ""))


def parse_boxes(text: str) -> dict[int, tuple[float, ...]]:
    """`SEB_BOX 번호 xmin ymin zmin xmax ymax zmax` 줄들 → 부피 번호 → 상자."""
    found: dict[int, tuple[float, ...]] = {}
    for line in text.splitlines():
        parts = line.split()
        if BOX_MARK not in parts:
            continue
        values = parts[parts.index(BOX_MARK) + 1 :]
        if len(values) < 7:
            continue
        try:
            found[int(float(values[0]))] = tuple(float(one) for one in values[1:7])
        except ValueError:
            continue
    return found


def parse_probe(text: str, *, mark: str = PROBE_MARK) -> list[BodyRecord]:
    """`SEB_VOLUME 번호 부피 cx cy cz` 줄들 → 바디 기록(`SEB_SURFACE` 면 넓이)."""
    found: list[BodyRecord] = []
    for line in text.splitlines():
        parts = line.split()
        if mark not in parts:
            continue
        values = parts[parts.index(mark) + 1 :]
        if len(values) < 5:
            continue
        try:
            tag = int(float(values[0]))
            volume, x, y, z = (float(one) for one in values[1:5])
        except ValueError:
            continue
        found.append(BodyRecord(index=tag, volume=volume, centroid=(x, y, z)))
    return found


def build_mesh(
    step: Path,
    workdir: Path,
    *,
    element_size_mm: float,
    second_order: bool = True,
    timeout_seconds: int = 1800,
    local_sizes: dict[int, float] | None = None,
    surface_only: bool = False,
    fragment: bool = True,
    removed: frozenset[int] = frozenset(),
    volume_sizes: dict[int, float] | None = None,
    shell_step: Path | None = None,
    shell_sizes: dict[int, float] | None = None,
    sheets: bool = False,
    tolerance: float = 0.0,
    edge_sizes: dict[int, float] | None = None,
) -> Mesh:
    """gmsh 를 불러 메시를 만들고 읽는다. `.geo` 와 `.msh` 가 작업 폴더에 남는다.

    `local_sizes` 는 **면 번호 → 요소 크기(mm)** 다 — CAD 의 영역별 메시 힌트가 그렇게
    들어온다. `surface_only` 는 **면 번호를 먼저 알아내는 1차 통과**에 쓴다(2차원만 메시하므로
    빠르다): 힌트는 영역 **이름**으로 오고, 그 이름을 면 번호로 바꾸려면 면 지문이 필요한데
    그 지문이 메시에서 나온다(닭과 달걀). 그 순서는 `build.py` 가 쥔다.

    `removed` 는 **해석에서 뺄 부피 번호**다 — `probe_volumes` 로 파트와 짝지은(쪼개기 전)
    번호다. `volume_sizes` 는 **부피 번호 → 파트 요소 크기(mm)** 인데, 쪼개기 **뒤의** 번호다
    (`build._sizes_after_fragment` — 겹친 바디는 쪼개며 번호가 밀린다).

    **요소 크기가 작은 곡면보다 크면 부피 메시가 안 선다**(R60 원통에 R4 구멍, 크기 15 —
    「No elements in volume」, 2026-11-13). 그때는 곡률 크기를 켜고 다시 만든다
    (`CURVATURE_TRIES`) — 처음부터 켜지 않는 것은 서는 모델의 메시 밀도와 결과를 바꾸지
    않으려고다.
    """
    geo = workdir / ("surface.geo" if surface_only else "model.geo")
    msh = workdir / ("surface.msh" if surface_only else "model.msh")
    shell_surfaces = frozenset(shell_sizes or {}) if shell_step is not None else frozenset()
    repairs: list[str] = []
    failure: StageFailure | None = None
    mesh: Mesh | None = None

    def attempt(curvature: int, straight: bool) -> Mesh | None:
        nonlocal failure
        msh.unlink(missing_ok=True)
        geo.write_text(
            _geo(
                step,
                element_size_mm,
                second_order,
                local_sizes or {},
                fragment,
                removed=removed,
                volume_sizes=volume_sizes or {},
                shell_step=shell_step,
                shell_sizes=shell_sizes or {},
                sheets=sheets,
                tolerance=tolerance,
                curvature=curvature,
                straight=straight,
                edge_sizes=edge_sizes or {},
            ),
            encoding="utf-8",
        )
        done = tools.run(
            tools.gmsh_bin(),
            [str(geo), "-2" if surface_only else "-3", "-o", str(msh), "-nopopup", "-v", "2"],
            cwd=workdir,
            timeout_seconds=timeout_seconds,
            what="gmsh",
        )
        tail = (done.stdout or "")[-1500:] + (done.stderr or "")[-1500:]
        if not msh.is_file():
            failure = StageFailure("mesh_failed", f"gmsh 가 메시를 못 만들었습니다:\n{tail}")
            return None
        try:
            # 1차 통과는 **면만** 만든다 — 사면체가 없는 것이 정상이다.
            return read_mesh(
                msh,
                require_solid=not surface_only,
                shell_surfaces=shell_surfaces,
                straighten=not surface_only,
            )
        except StageFailure as caught:
            failure = StageFailure(caught.code, f"{caught.message}\n{tail}")
            return None

    for curvature in (0, *CURVATURE_TRIES):
        mesh = attempt(curvature, straight=False)
        if mesh is None:
            continue
        if mesh.inverted and mesh.second_order:
            # **펴고도 뒤집힌 요소가 남았다** — 꼭짓점 사면체까지 뒤집힌 것이다(휜 요소
            # 바로잡기가 꼭짓점을 옮겼거나 바늘 같은 요소). 중간 절점을 처음부터 직선에 두고
            # 다시 만든다 — 꼭짓점은 1차 메시의 것이라 뒤집히지 않는다(운영 VOC: v0.25.1 에서도
            # 「nonpositive jacobian」 이었다, 2026-11-16).
            left = mesh.inverted
            again = attempt(curvature, straight=True)
            if again is None or again.inverted:
                raise StageFailure(
                    "mesh_failed",
                    f"2차 요소 {left}개가 뒤집혀(det J ≤ 0) 중간 절점을 직선에 두고 다시 "
                    f"만들어도 {again.inverted if again else left}개가 남습니다 — 요소 "
                    f"크기({element_size_mm:g} mm)가 얇은 벽 · 작은 바디보다 큽니다. 그 "
                    "바디에 파트 크기를 작게 주거나 전역 크기를 줄이세요.",
                )
            mesh = again
            repairs.append(
                f"뒤집힌 2차 요소 {left}개가 펴도 남아 중간 절점을 직선에 두고 다시 "
                "메시했습니다(곡면을 모서리로 근사합니다)."
            )
        elif mesh.inverted:
            raise StageFailure(
                "mesh_failed",
                f"뒤집힌 요소(부피 ≤ 0)가 {mesh.inverted}개 있습니다 — 요소 크기"
                f"({element_size_mm:g} mm)가 얇은 벽 · 작은 바디보다 큽니다.",
            )
        if curvature:
            repairs.append(
                f"요소 크기({element_size_mm:g} mm)로는 부피 메시가 안 서서 곡률 크기(원 "
                f"하나를 {curvature}개로)를 켜고 다시 만들었습니다 — 작은 곡면 · 구멍 "
                "둘레가 전역 크기보다 촘촘합니다."
            )
        break
    if mesh is None:
        raise StageFailure(
            failure.code if failure else "mesh_failed",
            f"요소 크기({element_size_mm:g} mm)로 메시를 만들지 못했습니다 — 곡률 크기를 켜고 "
            "다시 해도 안 됐습니다. 요소 크기를 줄이거나 형상의 작은 면 · 틈을 보세요.\n"
            f"{failure.message if failure else ''}",
        )
    if repairs:
        mesh = replace(mesh, repairs=(*repairs, *mesh.repairs))
    try:
        measured = measure(
            step,
            workdir,
            fragment=fragment,
            removed=removed,
            shell_step=shell_step,
            sheets=sheets,
            tolerance=tolerance,
            timeout_seconds=min(timeout_seconds, 300),
        )
    except (StageFailure, OSError):
        # 형상을 못 재도 메시로 잰 값이 있다 — 작은 면 · 작은 파트만 짝을 못 찾을 수 있다.
        logger.warning(
            "형상의 넓이 · 부피를 못 쟀습니다 — 메시로 잰 값을 씁니다", exc_info=True
        )
        return mesh
    return with_geometry(mesh, measured)


def measure(
    step: Path,
    workdir: Path,
    *,
    fragment: bool = True,
    removed: frozenset[int] = frozenset(),
    shell_step: Path | None = None,
    sheets: bool = False,
    timeout_seconds: int = 300,
    tolerance: float = 0.0,
) -> Probe:
    """**형상에서** 면마다 넓이 · 무게중심, 부피마다 부피 · 무게중심(mm)을 잰다.

    메시로 재면 작은 면 · 작은 파트가 어긋난다 — 삼각형은 곡선을 깎아 지름 1 mm 원(0.79 mm²)을
    13% 작게 재고, 사면체는 작은 롤러(127 mm³)를 11% 작게 잰다. 짝짓기 허용오차는 넓이 · 부피
    5%라 굽힘 시험의 대칭점 · 강체 롤러가 짝을 못 찾았다(CompCore 시험 규격, 2026-10-07). OCC
    형상의 `Mass` · `CenterOfMass` 는 메시와 무관하게 정확하다.

    `build_mesh` 와 **같은 머리**(읽기 · 지우기 · 쪼개기)를 지나야 번호가 같다. 메시를 만들지
    않으므로 빠르다(`-0`).
    """
    geo = workdir / "measure.geo"
    geo.write_text(
        "\n".join(
            [
                *_head_lines(
                    step, fragment, shell_step, removed, sheets=sheets, tolerance=tolerance
                ),
                "faces() = Surface{:};",
                "For i In {0:#faces()-1}",
                "  a = Mass Surface{faces(i)};",
                "  c() = CenterOfMass Surface{faces(i)};",
                f'  Printf("{FACE_MARK} %g %.12g %.12g %.12g %.12g", faces(i), a, c(0), c(1), '
                "c(2));",
                "EndFor",
                "lines() = Curve{:};",
                "For i In {0:#lines()-1}",
                "  l = Mass Curve{lines(i)};",
                "  c() = CenterOfMass Curve{lines(i)};",
                f'  Printf("{CURVE_MARK} %g %.12g %.12g %.12g %.12g", lines(i), l, c(0), '
                "c(1), c(2));",
                "EndFor",
                "vols() = Volume{:};",
                "For i In {0:#vols()-1}",
                "  m = Mass Volume{vols(i)};",
                "  c() = CenterOfMass Volume{vols(i)};",
                f'  Printf("{PROBE_MARK} %g %.12g %.12g %.12g %.12g", vols(i), m, c(0), c(1), '
                "c(2));",
                "EndFor",
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    # `-v 3` 이어야 `Printf` 가 나온다(`probe_volumes` 와 같다).
    done = tools.run(
        tools.gmsh_bin(),
        [str(geo), "-0", "-o", str(workdir / "measure.geo_unrolled"), "-nopopup", "-v", "3"],
        cwd=workdir,
        timeout_seconds=timeout_seconds,
        what="gmsh",
    )
    text = done.stdout or ""
    return Probe(
        volumes=parse_probe(text),
        surfaces=parse_probe(text, mark=FACE_MARK),
        curves=parse_probe(text, mark=CURVE_MARK),
    )


def with_geometry(mesh: Mesh, measured: Probe) -> Mesh:
    """메시로 잰 면 · 바디 지문을 **형상으로 잰 값으로** 바꾼다.

    면은 넓이 · 무게중심을 바꾼다 — 곡면도 넓이 무게중심이다(CompCore faeede1 부터 CAD 지문이
    그렇고, Mechanical 도 그것을 낸다). 반지름 · 축은 메시에서 되맞춘 그대로다(`_classify`).
    바디는 부피 · 무게중심을 바꾼다. 형상에 없는 번호(그럴 일은 없다)는 메시 값 그대로 둔다.
    """
    areas = {one.index: one for one in measured.surfaces}
    volumes = {one.index: one for one in measured.volumes}
    faces = [
        replace(
            face,
            area=areas[face.id].volume,
            centroid=areas[face.id].centroid,
        )
        if face.id in areas and areas[face.id].volume > 0
        else face
        for face in mesh.faces
    ]
    bodies = [
        replace(body, volume=volumes[body.index].volume, centroid=volumes[body.index].centroid)
        if body.index in volumes and volumes[body.index].volume > 0
        else body
        for body in mesh.bodies
    ]
    # 모서리는 길이만 바꾼다 — 메시는 호를 현으로 깎아 짧게 잰다. 중점은 메시가 잰 그대로다
    # (형상이 주는 것은 무게중심이라 굽은 모서리면 선 위에 있지 않다).
    lengths = {one.index: one.volume for one in measured.curves}
    edges = [
        replace(edge, length=lengths[edge.id]) if lengths.get(edge.id, 0.0) > 0 else edge
        for edge in mesh.edges
    ]
    return replace(mesh, faces=faces, bodies=bodies, edges=edges)


def overlaps(
    step: Path,
    workdir: Path,
    pairs: list[tuple[int, int]],
    *,
    removed: frozenset[int] = frozenset(),
    shell_step: Path | None = None,
    sheets: bool = False,
    tolerance: float = 0.0,
    timeout_seconds: int = 300,
) -> dict[tuple[int, int], BodyRecord]:
    """**쪼개기 전** 두 부피가 겹친 곳 — 쌍마다 부피 · 무게중심(mm). 안 겹치면 빠진다.

    상자가 겹치는 쌍만 묻는다(맞닿기만 한 쌍은 부피 0 이라 빠진다). 쪼갠 뒤 조각을 원래 바디와
    짝짓는 데 쓴다(`fragment_owners`).
    """
    lines = [
        *_head_lines(step, False, shell_step, removed, sheets=sheets, tolerance=tolerance)
    ]
    for first, second in pairs:
        lines += [
            f"r() = BooleanIntersection{{ Volume{{{first}}}; }}{{ Volume{{{second}}}; }};",
            "If (#r() > 0)",
            "  mm = 0; mx = 0; my = 0; mz = 0;",
            "  For j In {0:#r()-1}",
            "    m = Mass Volume{r(j)};",
            "    c() = CenterOfMass Volume{r(j)};",
            "    mm += m; mx += m * c(0); my += m * c(1); mz += m * c(2);",
            "  EndFor",
            "  If (mm > 0)",
            f'    Printf("{OVERLAP_MARK} {first} {second} %.12g %.12g %.12g %.12g", mm, '
            "mx / mm, my / mm, mz / mm);",
            "  EndIf",
            "  Recursive Delete { Volume{r()}; }",
            "EndIf",
        ]
    geo = workdir / "overlap.geo"
    geo.write_text("\n".join(lines) + "\n", encoding="utf-8")
    done = tools.run(
        tools.gmsh_bin(),
        [str(geo), "-0", "-o", str(workdir / "overlap.geo_unrolled"), "-nopopup", "-v", "3"],
        cwd=workdir,
        timeout_seconds=timeout_seconds,
        what="gmsh",
    )
    found: dict[tuple[int, int], BodyRecord] = {}
    for line in (done.stdout or "").splitlines():
        parts = line.split()
        if OVERLAP_MARK not in parts:
            continue
        values = parts[parts.index(OVERLAP_MARK) + 1 :]
        try:
            first, second = int(values[0]), int(values[1])
            volume, x, y, z = (float(one) for one in values[2:6])
        except (ValueError, IndexError):
            continue
        found[(first, second)] = BodyRecord(index=0, volume=volume, centroid=(x, y, z))
    return found


def boxes_meet(
    first: tuple[float, ...], second: tuple[float, ...], margin: float = 0.0
) -> bool:
    """두 상자가 (여유만큼 넓혀) 겹치나."""
    return all(
        first[axis] - margin <= second[axis + 3] and second[axis] - margin <= first[axis + 3]
        for axis in range(3)
    )


def _same_body(
    one: BodyRecord, other: BodyRecord | tuple[float, tuple[float, float, float]]
) -> bool:
    """부피 · 무게중심이 같은가 — 허용오차로 맞춘 자리만큼은 흔들려도 같다고 본다."""
    volume, centroid = (
        (other.volume, other.centroid) if isinstance(other, BodyRecord) else other
    )
    scale = max(abs(volume), abs(one.volume), 1e-12)
    reach = max(scale ** (1 / 3), 1e-6)
    return (
        abs(one.volume - volume) <= 1e-3 * scale
        and math.dist(one.centroid, centroid) <= 1e-3 * reach
    )


def fragment_owners(
    before: list[BodyRecord],
    after: list[BodyRecord],
    met: dict[tuple[int, int], BodyRecord] | None = None,
    boxes: dict[int, tuple[float, ...]] | None = None,
) -> tuple[dict[int, frozenset[int]], list[int]]:
    """쪼갠 뒤 부피 번호 → **그 조각이 속한 원래 부피 번호들**(겹친 조각은 둘). 못 맞춘
    조각도 준다.

    ⚠️ 쪼개기 전 번호를 쪼갠 뒤에도 쓰던 때, 0.01 mm 겹친 블록에 준 2 mm 가 겹친 조각(세 번째
       부피)에 붙고 블록은 3.69 mm 가 됐다(운영 보고, 2026-11-13). 쪼개기는 겹친 곳을 따로 떼어
       번호를 민다.

    겹침이 없으면 조각과 바디가 하나씩 같다(부피 · 무게중심). 있으면 질량 성질로 셈한다 — 겹친
    곳(`met`, 쌍마다)은 그대로 조각이고, 바디에서 겹친 곳을 뺀 나머지는 부피 `V - Σv`, 무게중심
    `(V·c - Σv·c_o) / (V - Σv)` 의 조각이다. 셋이 함께 겹치거나 나머지가 둘로 갈리면 안
    맞는다 — 그 조각은 무게중심이 상자 안에 드는 바디로, 그것도 없으면 못 맞춘 채 돌려준다.
    """
    owners: dict[int, frozenset[int]] = {}
    left = list(after)
    for piece in after:
        same = [body for body in before if _same_body(piece, body)]
        if len(same) == 1:
            owners[piece.index] = frozenset({same[0].index})
            left.remove(piece)
    if not left:
        return owners, []

    expected: list[tuple[frozenset[int], float, tuple[float, float, float]]] = []
    for (first, second), shared in (met or {}).items():
        expected.append((frozenset({first, second}), shared.volume, shared.centroid))
    for body in before:
        taken = [shared for pair, shared in (met or {}).items() if body.index in pair]
        if not taken:
            continue
        volume = body.volume - sum(one.volume for one in taken)
        if volume <= 1e-9 * body.volume:
            continue
        centroid = tuple(
            (
                body.volume * body.centroid[axis]
                - sum(o.volume * o.centroid[axis] for o in taken)
            )
            / volume
            for axis in range(3)
        )
        expected.append((frozenset({body.index}), volume, centroid))  # type: ignore[arg-type]

    unmatched: list[int] = []
    for piece in left:
        hits = [
            owner
            for owner, volume, centroid in expected
            if _same_body(piece, (volume, centroid))
        ]
        if len(hits) != 1:
            point = (*piece.centroid, *piece.centroid)
            hits = [
                frozenset({body.index})
                for body in before
                if body.index in (boxes or {}) and boxes_meet((boxes or {})[body.index], point)
            ]
        if len(hits) == 1:
            owners[piece.index] = hits[0]
        else:
            unmatched.append(piece.index)
    return owners, unmatched


def _head_lines(
    step: Path,
    fragment: bool,
    shell_step: Path | None = None,
    removed: frozenset[int] = frozenset(),
    *,
    sheets: bool = False,
    tolerance: float = 0.0,
) -> list[str]:
    """형상 읽기 · 지우기 · 쪼개기 — **부피 · 면 번호가 여기서 정해진다**(모든 통과가 같이
    지난다).

    **허용오차(`tolerance`, mm)는 형상을 읽기 전에 준다**(`Geometry.ToleranceBoolean`).
    0.01 mm 겹친 블록은 두께 0.01 조각 부피와 「ill-shaped tets」 를, 0.005 mm 뜬 블록은 공유
    절점 0개(떠 있는 블록)를 냈다 — 0.02 를 주면 둘 다 꼭 맞닿은 것과 같다(부피 2 · 공유
    절점 144, 2026-11-13).
    끼워 맞춤 틈새까지 닫을 수 있으므로 작게 둔다(`build._boolean_tolerance`).

    중간면(쉘)은 **먼저** 읽는다 — 그래야 그 면 번호가 형상 쪽 지우기 · 쪼개기에 흔들리지
    않는다. 중간면은 솔리드와 쪼개지 않는다 — 두께의 절반만큼 떨어져 있어 닿지 않고, 잇는 것은
    접촉(`*TIE`)이다.

    **뺄 부피(해석 제외 · 쉘 파트의 솔리드)는 쪼개기 전에 지운다.** 쪼갠 뒤에 지우면 이웃 면에
    맞닿았던 자국이 남아 면이 둘로 갈라지고, 그 면을 가리키는 조건이 「중심이 떨어져 있다」 로
    멈춘다(실측 2026-10-04: 쉘 브래킷을 지운 강체 블록의 윗면). 그래서 쪼개기 없이 잰
    번호(`probe_volumes`)로 지운다. **크기는 쪼갠 뒤 번호로 준다** — 맞닿기만 하면 쪼개기가
    번호를 안 바꾸지만, 겹친 바디는 겹친 곳이 따로 떨어져 번호가 밀린다(`fragment_owners`).
    """
    return [
        'SetFactory("OpenCASCADE");',
        *([f"Geometry.ToleranceBoolean = {tolerance:g};"] if tolerance > 0 else []),
        *([f'sh() = ShapeFromFile("{shell_step.resolve()}");'] if shell_step else []),
        # **절대경로로 적는다** — gmsh 는 `.geo` 가 있는 폴더를 기준으로 찾으므로
        # 상대경로를 주면 「파일을 못 읽는다」 로 끝난다(실측 2026-10-03).
        f'v() = ShapeFromFile("{step.resolve()}");',
        # **본 형상의 시트(어느 부피의 경계도 아닌 면)는 지운다**(`sheets` — 점 파일에 시트
        # 파트가 있을 때만). 시트 바디(두께 없는 셸 모델, CompCore `bodies[].kind: "sheet"`)는
        # 쉘로 풀면 중간면이 곧 형상이라 `_mid.step` 에 같은 면이 한 벌 더 있고(두면 두 번
        # 메시된다), 해석에서 빼면 지워야 한다. 쉘로도 안 두고 빼지도 않은 시트는 조건
        # 점검이 먼저 막는다(`conditions.sheet_gap`).
        *(
            [
                "free() = Surface{:};",
                "free() -= Abs(Boundary{ Volume{:}; });",
                *(["free() -= sh();"] if shell_step else []),
                "If (#free() > 0)",
                "  Recursive Delete { Surface{free()}; }",
                "EndIf",
            ]
            if sheets
            else []
        ),
        *(f"Recursive Delete {{ Volume{{{tag}}}; }}" for tag in sorted(removed)),
        # **맞닿은 면을 하나로 — 절점을 공유해야 붙은 모델이 된다.**
        #
        # 안 쪼개면(`fragment=False`) 두 솔리드가 따로 메시되어 접합면이 **두 장**으로
        # 남는다. 그때는 접촉 쌍을 써야 하고, 안 쓰면 바디가 떨어져 있어 강체 모드가
        # 바디마다 6개씩 나온다 — 값은 그럴듯한데 모델이 붙어 있지 않은 상태다.
        *(["BooleanFragments{ Volume{:}; Delete; }{}"] if fragment else []),
    ]


def _geo(
    step: Path,
    size: float,
    second_order: bool,
    local_sizes: dict[int, float],
    fragment: bool = True,
    *,
    removed: frozenset[int] = frozenset(),
    volume_sizes: dict[int, float] | None = None,
    shell_step: Path | None = None,
    shell_sizes: dict[int, float] | None = None,
    sheets: bool = False,
    tolerance: float = 0.0,
    curvature: int = 0,
    straight: bool = False,
    edge_sizes: dict[int, float] | None = None,
) -> str:
    """gmsh 에게 줄 쪽지. **`.geo` 파일이 경계다** — 파이썬 API 를 안 쓴다(`tools` 참고)."""
    parts = dict(volume_sizes or {})
    shell_faces = dict(shell_sizes or {})
    # 파트 크기가 전역보다 크면 상한을, 작으면 하한을 그만큼 넓힌다 — 안 그러면 gmsh 가 그
    # 파트를 전역 범위 안으로 되돌린다.
    largest = max([size, *parts.values(), *shell_faces.values()])
    # 모서리 크기도 하한에 넣는다 — 안 그러면 전역의 1/4 보다 작은 힌트가 말없이 잘린다.
    smallest = min(
        [size, *parts.values(), *shell_faces.values(), *(edge_sizes or {}).values()]
    )
    return (
        "\n".join(
            [
                *_head_lines(
                    step, fragment, shell_step, removed, sheets=sheets, tolerance=tolerance
                ),
                f"Mesh.MeshSizeMax = {largest:g};",
                f"Mesh.MeshSizeMin = {smallest / 4:g};",
                f"Mesh.ElementOrder = {2 if second_order else 1};",
                # **휜 2차 요소를 바로잡는다.** 중간 절점을 곡면에 올리면 작은 구멍 둘레의
                # 요소가 뒤집힌다 — R60 원통의 R4 구멍, 크기 8 에서 det J ≤ 0 이 27개였고
                # ccx 가 멈췄다. 켜면 0 개(요소 수는 그대로, 2026-11-13). 남는 것은 읽을 때
                # 편다(`_straighten`).
                *(["Mesh.HighOrderOptimize = 2;"] if second_order and not straight else []),
                # 그래도 뒤집히면 중간 절점을 처음부터 직선에 둔다(`build_mesh`).
                *(["Mesh.SecondOrderLinear = 1;"] if second_order and straight else []),
                *([f"Mesh.MeshSizeFromCurvature = {curvature};"] if curvature else []),
                # 물리 그룹을 안 만들어도 전부 저장한다 — 우리는 기하 번호로 찾는다.
                "Mesh.SaveAll = 1;",
                "Mesh.MshFileVersion = 2.2;",
                # **파트 크기는 그 부피에 묶은 크기장으로 준다**(`_part_fields`) — 점에 주면
                # gmsh
                # 가 점의 크기를 **자리로** 찾아, 같은 자리에 맞닿은 이웃 바디의 점까지 그
                # 크기를
                # 받았다. 기둥만 1.5 mm 로 줄였는데 따로 메시한 받침판 요소가 3,031 → 5,150
                # 으로
                # 늘었다(크기장으로는 3,031 그대로, 2026-11-16). 전역 크기는 점에 준다(상한을
                # 넓혔으므로 안 주면 다른 파트가 성겨진다) — 전역보다 큰 파트의 점만 빼고.
                # 면 힌트는 점에 준다 — 전역 · 파트보다 커도 그대로 따른다(CompCore 의 순서:
                # 「전체」 < 파트 < 선택 그룹).
                *_part_fields(size, parts),
                # 쉘 면은 그 파트의 크기(없으면 전역) — 중간면 점에 준다.
                *(
                    f"MeshSize{{ PointsOf{{ Surface{{{tag}}}; }} }} = {value:g};"
                    for tag, value in sorted(shell_faces.items(), key=lambda pair: -pair[1])
                ),
                # **영역별 힌트는 그 면의 점에 크기를 준다.** `MeshSize{ PointsOf{ … } }` 는
                # gmsh 의 고전적인 방법이고, 필드를 세우는 것보다 읽기 쉽다. 전역 크기보다 큰
                # 값을 줘도 gmsh 가 받아 준다 — 그것이 CAD 가 말한 것이면 그대로 쓴다.
                *(
                    f"MeshSize{{ PointsOf{{ Surface{{{face}}}; }} }} = {value:g};"
                    for face, value in sorted(local_sizes.items())
                ),
                # 모서리 힌트는 면보다 좁은 자리라 나중에 준다(뒤에 준 것이 이긴다).
                *(
                    f"MeshSize{{ PointsOf{{ Curve{{{edge}}}; }} }} = {value:g};"
                    for edge, value in sorted((edge_sizes or {}).items())
                ),
            ]
        )
        + "\n"
    )


def _part_fields(size: float, parts: dict[int, float]) -> list[str]:
    """파트 크기 — 그 부피(와 그 경계)에만 듣는 상수 크기장들의 최솟값을 배경으로. 전역 크기는
    점에 주되, 전역보다 큰 파트의 점에는 주지 않는다(주면 그 파트가 전역보다 커지지 못한다)."""
    if not parts:
        return []
    bigger = sorted(tag for tag, value in parts.items() if value > size)
    lines = (
        [
            "rest() = Volume{:};",
            f"rest() -= {{{', '.join(str(tag) for tag in bigger)}}};",
            "If (#rest() > 0)",
            f"  MeshSize{{ PointsOf{{ Volume{{rest()}}; }} }} = {size:g};",
            "EndIf",
        ]
        if bigger
        else [f"MeshSize{{ PointsOf{{ Volume{{:}}; }} }} = {size:g};"]
    )
    for number, (tag, value) in enumerate(sorted(parts.items()), start=1):
        lines += [
            f"Field[{number}] = Constant;",
            f"Field[{number}].VIn = {value:g};",
            f"Field[{number}].VOut = 1e22;",
            f"Field[{number}].VolumesList = {{{tag}}};",
            f"Field[{number}].IncludeBoundary = 1;",
        ]
    if len(parts) > 1:
        top = len(parts) + 1
        lines += [
            f"Field[{top}] = Min;",
            f"Field[{top}].FieldsList = {{{', '.join(str(i) for i in range(1, top))}}};",
            f"Background Field = {top};",
        ]
    else:
        lines.append("Background Field = 1;")
    return lines


def read_mesh(
    msh: Path,
    *,
    require_solid: bool = True,
    shell_surfaces: frozenset[int] = frozenset(),
    straighten: bool = False,
) -> Mesh:
    """`.msh`(2.2) 를 읽어 절점 · 요소 · 면 지문 · 바디 지문을 낸다.

    `require_solid` 를 끄면 **면만 있는 메시**도 받는다(면 번호를 알아내는 1차 통과). 켜 두면
    사면체가 없을 때 멈춘다 — 그대로 풀면 요소가 없는 해석이 끝까지 돌 수 있다.

    `straighten` 을 켜면 **뒤집힌 2차 사면체의 중간 절점을 곧게 편다**(`_straighten`) — 면
    지문을 재기 전에 해야 지문이 덱과 같은 절점을 본다.
    """
    nodes, elements = _parse(msh)
    if not nodes:
        raise StageFailure("mesh_failed", "메시에 절점이 없습니다.")
    solids: dict[int, list[tuple[int, list[int]]]] = defaultdict(list)
    second_order = False
    number = 0
    for kind, entity, ids in elements:
        order = TET_KINDS.get(kind)
        if order is None:
            continue
        number += 1
        second_order = second_order or kind == 11
        solids[entity].append((number, [ids[one] for one in order]))
    repairs: list[str] = []
    if straighten and second_order:
        nodes, fixed, everything = _straighten(nodes, solids)
        if everything:
            repairs.append(
                "뒤집힌 2차 요소가 남아 모든 요소의 중간 절점을 곧게 폈습니다(곡면을 모서리로 "
                "근사합니다)."
            )
        elif fixed:
            repairs.append(f"뒤집힌 2차 요소 {fixed}개의 중간 절점을 곧게 폈습니다.")
    left = _still_inverted(nodes, solids) if straighten else 0
    # **쉘 요소** — 중간면의 삼각형. 번호는 사면체 다음부터(덱에서 한 줄 번호다).
    shells: dict[int, list[tuple[int, list[int]]]] = defaultdict(list)
    for kind, entity, ids in elements:
        if kind in TRIANGLE_KINDS and entity in shell_surfaces:
            number += 1
            shells[entity].append((number, list(ids)))
            # **쉘만 있는 모델은 차수를 쉘에서 읽는다** — 사면체로만 보면 1차(`S3`)로
            # 떨어져, 6절점 삼각형을 3절점 요소로 적었다(시트 외팔보가 30% 단단하게
            # 나왔다, 2026-10-16).
            second_order = second_order or kind == 9
    if not solids and not shells and require_solid:
        raise StageFailure(
            "mesh_failed", "메시에 사면체가 없습니다 — 형상이 솔리드인지 보세요."
        )
    faces, face_nodes = _faces(nodes, elements)
    by_face = _triangles(elements)
    rings = _rings(elements)
    edges, edge_rings = _edges(nodes, elements)
    return Mesh(
        nodes=nodes,
        solids=dict(solids),
        faces=faces,
        bodies=_bodies(nodes, solids),
        face_nodes=face_nodes,
        triangles=[one for rows in by_face.values() for one in rows],
        face_triangles=by_face,
        face_rings=rings,
        second_order=second_order,
        shells=dict(shells),
        edges=edges,
        edge_rings=edge_rings,
        repairs=tuple(repairs),
        inverted=left,
    )


#: C3D10 의 네 적분점(자연 좌표) — **ccx 가 야코비안을 재는 자리**다. 여기서 0 이하이면 ccx 가
#: 「nonpositive jacobian」 으로 멈춘다. 꼭짓점도 함께 본다(응력을 그리로 옮기므로).
_TET10_POINTS = (
    (0.1381966011250105, 0.1381966011250105, 0.1381966011250105),
    (0.5854101966249685, 0.1381966011250105, 0.1381966011250105),
    (0.1381966011250105, 0.5854101966249685, 0.1381966011250105),
    (0.1381966011250105, 0.1381966011250105, 0.5854101966249685),
    (0.0, 0.0, 0.0),
    (1.0, 0.0, 0.0),
    (0.0, 1.0, 0.0),
    (0.0, 0.0, 1.0),
)
#: C3D10 중간 절점 5 ~ 10 이 놓인 모서리(꼭짓점 번호).
_TET10_EDGES = ((0, 1), (1, 2), (2, 0), (0, 3), (1, 3), (2, 3))


def _tet10_gradients(r: float, s: float, t: float) -> tuple[tuple[float, ...], ...]:
    """C3D10 형상함수의 (r, s, t) 미분 — 꼭짓점 넷, 그다음 중간 절점 여섯."""
    lam = (1 - r - s - t, r, s, t)
    grad = ((-1.0, -1.0, -1.0), (1.0, 0.0, 0.0), (0.0, 1.0, 0.0), (0.0, 0.0, 1.0))
    corners = tuple(
        tuple((4 * lam[i] - 1) * grad[i][axis] for axis in range(3)) for i in range(4)
    )
    middles = tuple(
        tuple(4 * (grad[i][axis] * lam[j] + lam[i] * grad[j][axis]) for axis in range(3))
        for i, j in _TET10_EDGES
    )
    return corners + middles


_TET10_TABLES = tuple(_tet10_gradients(*point) for point in _TET10_POINTS)


def _inverted(points: list[tuple[float, float, float]]) -> bool:
    """2차 사면체가 뒤집혔나 — 적분점 · 꼭짓점 중 한 곳이라도 det J ≤ 0 이면."""
    for table in _TET10_TABLES:
        j = [
            [sum(points[n][a] * table[n][b] for n in range(10)) for b in range(3)]
            for a in range(3)
        ]
        det = (
            j[0][0] * (j[1][1] * j[2][2] - j[1][2] * j[2][1])
            - j[0][1] * (j[1][0] * j[2][2] - j[1][2] * j[2][0])
            + j[0][2] * (j[1][0] * j[2][1] - j[1][1] * j[2][0])
        )
        if det <= 0:
            return True
    return False


def _curved(points: list[tuple[float, float, float]]) -> bool:
    """중간 절점이 모서리 가운데서 비켜 있나 — 곧은 2차 사면체는 1차와 같아 안 뒤집힌다."""
    for offset, (a, b) in enumerate(_TET10_EDGES):
        middle = points[4 + offset]
        reach = math.dist(points[a], points[b])
        if math.dist(middle, tuple((points[a][x] + points[b][x]) / 2 for x in range(3))) > (
            1e-9 * reach
        ):
            return True
    return False


def _corner_volume(points: list[tuple[float, float, float]]) -> float:
    """꼭짓점 사면체의 부호 있는 부피 x 6 — 양이어야 한다(ccx 의 절점 차례)."""
    a, b, c, d = points[:4]
    ab = (b[0] - a[0], b[1] - a[1], b[2] - a[2])
    ac = (c[0] - a[0], c[1] - a[1], c[2] - a[2])
    ad = (d[0] - a[0], d[1] - a[1], d[2] - a[2])
    return (
        ab[0] * (ac[1] * ad[2] - ac[2] * ad[1])
        - ab[1] * (ac[0] * ad[2] - ac[2] * ad[0])
        + ab[2] * (ac[0] * ad[1] - ac[1] * ad[0])
    )


def _still_inverted(
    nodes: dict[int, tuple[float, float, float]],
    solids: dict[int, list[tuple[int, list[int]]]],
) -> int:
    """**펴고도 남은 뒤집힌 요소** — 휜 2차는 적분점 · 꼭짓점의 det J, 곧은 요소(1차 포함)는
    꼭짓점 사면체의 부피로 본다. 곧은 요소는 펴서 고쳐지지 않는다."""
    count = 0
    for rows in solids.values():
        for _, ids in rows:
            points = [nodes[one] for one in ids]
            if len(ids) == 10 and _curved(points):
                count += _inverted(points)
            elif _corner_volume(points) <= 0:
                count += 1
    return count


def _straighten(
    nodes: dict[int, tuple[float, float, float]],
    solids: dict[int, list[tuple[int, list[int]]]],
    rounds: int = 3,
) -> tuple[dict[int, tuple[float, float, float]], int, bool]:
    """뒤집힌 2차 사면체의 **중간 절점을 모서리 가운데로** 옮긴다 — (절점, 편 요소 수,
    다 폈나).

    곧은 2차 사면체는 꼭짓점 사면체(gmsh 가 양으로 만든다)와 야코비안이 같아 안 뒤집힌다. 중간
    절점은 이웃 요소와 함께 쓰므로 편 뒤 이웃을 다시 본다. 몇 번 돌아도 남으면 **모든** 요소를
    편다(`Mesh.SecondOrderLinear` 와 같다 — 곡면을 모서리로 근사한다). 휜 요소만 재므로
    빠르다(휜 요소 2만 개에 1.3초).
    """
    moved = dict(nodes)
    rows = [ids for entries in solids.values() for _, ids in entries if len(ids) == 10]

    def points(ids: list[int]) -> list[tuple[float, float, float]]:
        return [moved[one] for one in ids]

    bad = [ids for ids in rows if _curved(points(ids)) and _inverted(points(ids))]
    fixed: set[int] = set()
    touching: dict[int, list[list[int]]] | None = None
    for _ in range(rounds):
        if not bad:
            return moved, len(fixed), False
        fixed.update(id(ids) for ids in bad)
        changed: set[int] = set()
        for ids in bad:
            for offset, (a, b) in enumerate(_TET10_EDGES):
                first, second = moved[ids[a]], moved[ids[b]]
                moved[ids[4 + offset]] = (
                    (first[0] + second[0]) / 2,
                    (first[1] + second[1]) / 2,
                    (first[2] + second[2]) / 2,
                )
                changed.add(ids[4 + offset])
        if touching is None:
            touching = defaultdict(list)
            for ids in rows:
                for node in ids[4:]:
                    touching[node].append(ids)
        around = {id(ids): ids for node in changed for ids in touching.get(node, [])}
        bad = [ids for ids in around.values() if _inverted(points(ids))]
    if not bad:
        return moved, len(fixed), False
    for ids in rows:
        for offset, (a, b) in enumerate(_TET10_EDGES):
            first, second = moved[ids[a]], moved[ids[b]]
            moved[ids[4 + offset]] = (
                (first[0] + second[0]) / 2,
                (first[1] + second[1]) / 2,
                (first[2] + second[2]) / 2,
            )
    return moved, len(fixed), True


def _parse(
    path: Path,
) -> tuple[dict[int, tuple[float, float, float]], list[tuple[int, int, list[int]]]]:
    """msh2 를 읽는다 — 절점과 (요소형, 기하 자리, 절점들).

    요소 줄은 `번호 형 꼬리표수 [꼬리표...] 절점...` 이고, 꼬리표 둘째가 **기하 자리**(면 ·
    부피 번호)다. 우리가 찾는 것이 그 번호다 — 물리 그룹이 아니다.
    """
    nodes: dict[int, tuple[float, float, float]] = {}
    elements: list[tuple[int, int, list[int]]] = []
    lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    index = 0
    while index < len(lines):
        head = lines[index].strip()
        if head == "$Nodes":
            count = int(lines[index + 1])
            for row in lines[index + 2 : index + 2 + count]:
                parts = row.split()
                nodes[int(parts[0])] = (float(parts[1]), float(parts[2]), float(parts[3]))
            index += 2 + count
            continue
        if head == "$Elements":
            count = int(lines[index + 1])
            for row in lines[index + 2 : index + 2 + count]:
                numbers = [int(one) for one in row.split()]
                kind, tags = numbers[1], numbers[2]
                entity = numbers[3 + tags - 1] if tags >= 2 else 0
                elements.append((kind, entity, numbers[3 + tags :]))
            index += 2 + count
            continue
        index += 1
    return nodes, elements


#: 법선이 이 안에서 모이면 **평면**으로 본다. 2차 요소의 곡면 삼각형도 모서리 셋으로 재면
#: 몇 도씩 흔들리므로 0 도로 못 박을 수 없다.
PLANE_DEGREES = 5.0
#: 축에서의 거리가 이만큼 고르면 **원통**으로 본다(평균 대비 표준편차).
CYLINDER_SPREAD = 0.05


@dataclass(frozen=True)
class Shape:
    """그 면이 무엇인가 — 종류 · 반지름 · 축."""

    kind: str = ""
    radius: float | None = None
    axis: tuple[float, float, float] | None = None


def _classify(
    nodes: dict[int, tuple[float, float, float]],
    triangles: list[tuple[int, int, int]],
    members: set[int],
) -> Shape:
    """그 면이 평면인가 원통인가 — **지문을 되맞추려면 반지름이 필요하다.**

    조건은 면 번호로 오지 않는다. 평면은 `무게중심 · 면적 · 법선`, 원통은 `반지름 · 축` 으로
    온다(CompCore 계약). Mechanical 은 형상을 들고 있어 그 둘을 바로 주지만, 우리는 메시만
    있으므로 **삼각형에서 되맞춘다.** 못 맞추면 원통 지문이 영구히 안 풀린다(실측 2026-10-03:
    `조건_원통_SI` 의 구멍면).

    판정 순서가 중요하다. **평면을 먼저 가린다** — 평면을 원통으로 잘못 보면 지금 잘 풀리는
    지문들이 「평면이 아닙니다」 로 깨진다. 법선이 한 방향으로 모이면 평면이고, 그렇지 않으면
    축을 찾아 반지름이 고른지 본다. 둘 다 아니면 **아무 말도 하지 않는다**(빈 글자) — 모르는
    것을 원통이라고 적으면 그 지문이 조용히 엉뚱한 면에 붙는다.
    """
    if len(triangles) < 4:
        return Shape()
    normals: list[tuple[float, float, float]] = []
    middles: list[tuple[float, float, float]] = []
    for triangle in triangles:
        a, b, c = (nodes[one] for one in triangle)
        u = [b[axis] - a[axis] for axis in range(3)]
        v = [c[axis] - a[axis] for axis in range(3)]
        cross = (
            u[1] * v[2] - u[2] * v[1],
            u[2] * v[0] - u[0] * v[2],
            u[0] * v[1] - u[1] * v[0],
        )
        size = math.sqrt(sum(one * one for one in cross))
        if size == 0:
            continue
        normals.append(tuple(one / size for one in cross))  # type: ignore[arg-type]
        middles.append(tuple((a[axis] + b[axis] + c[axis]) / 3 for axis in range(3)))  # type: ignore[arg-type]
    if len(normals) < 4:
        return Shape()

    mean = [sum(one[axis] for one in normals) / len(normals) for axis in range(3)]
    mean_size = math.sqrt(sum(one * one for one in mean))
    if mean_size > 0:
        unit = [one / mean_size for one in mean]
        worst = max(_angle(one, unit) for one in normals)
        if worst <= PLANE_DEGREES:
            return Shape(kind="plane")

    # **구가 먼저다** — 구는 법선이 모든 방향을 향하므로 「가장 안 퍼진 축」 이 뜻을 갖지 않고,
    # 원통으로 잘못 읽힐 수 있다. 중심에서의 거리가 고르면 구다.
    ball = _sphere(nodes, members)
    if ball is not None:
        return Shape(kind="sphere", radius=ball)

    # 원통 · 원뿔이면 법선이 **축에 수직**이다 — 그래서 축은 법선들이 가장 안 퍼진 방향이다.
    matrix = [[sum(one[i] * one[j] for one in normals) for j in range(3)] for i in range(3)]
    axis = _smallest_eigenvector(matrix)

    # **반지름은 절점으로 맞춘다.** 삼각형 무게중심은 원통 **안쪽**에 있어서(내접 다각형)
    # 반지름이 작게 나온다 — 실측 2026-10-03: 요소 4 mm 에서 5.0 이 4.75 로 읽혔고, 그 차이로
    # 지문이 안 풀렸다. 절점은 gmsh 가 면 위에 놓으므로 그것이 정본이다.
    #
    # 원을 맞추는 것은 **반쪽 원통**(구멍의 절반 등) 때문이다. 축의 방향만 알고 중심을 면의
    # 무게중심으로 두면, 잘린 면에서는 중심이 축에서 비켜 있어 반지름이 틀어진다.
    flat = _project(nodes, members, axis)
    if len(flat) < 4:
        return Shape()
    radius = _circle_radius(flat)
    if radius is not None and radius > 0:
        return Shape(
            kind="cylinder",
            radius=radius,
            axis=(axis[0], axis[1], axis[2]),
        )
    # **원뿔은 축을 따라 반지름이 변한다.** 그 기울기가 뚜렷하고 잔차가 작으면 원뿔이다.
    # 반지름은 적지 않는다 — CAD 가 보내는 원뿔의 `radius` 가 어느 자리의 것인지 계약에 없어서,
    # 맞춰 보는 척하면 **엉뚱한 면에 붙는다.** 종류만 적어 평면 지문이 붙는 것을 막는다.
    if _is_cone(nodes, members, axis):
        return Shape(kind="cone", axis=(axis[0], axis[1], axis[2]))
    return Shape()


def _angle(first: tuple[float, float, float], second: list[float]) -> float:
    dot = max(-1.0, min(1.0, sum(first[axis] * second[axis] for axis in range(3))))
    return math.degrees(math.acos(dot))


def _sphere(nodes: dict[int, tuple[float, float, float]], members: set[int]) -> float | None:
    """구면 맞춤 — 반지름. 고르지 않으면 `None`.

    대수적 맞춤: `x²+y²+z² + Dx + Ey + Fz + G = 0` 은 네 미지수에 선형이다. **구를 먼저 가리는
    이유**는 구의 법선이 모든 방향을 향해서, 원통을 찾는 「가장 안 퍼진 축」 이 뜻을 갖지 않기
    때문이다 — 그대로 두면 구가 원통으로 읽힌다.
    """
    points = [nodes[node] for node in sorted(members) if node in nodes]
    if len(points) < 8:
        return None
    rows: list[list[float]] = [[0.0] * 4 for _ in range(4)]
    right = [0.0] * 4
    for point in points:
        basis = [point[0], point[1], point[2], 1.0]
        value = -(point[0] ** 2 + point[1] ** 2 + point[2] ** 2)
        for i in range(4):
            for j in range(4):
                rows[i][j] += basis[i] * basis[j]
            right[i] += basis[i] * value
    solved = _solve4(rows, right)
    if solved is None:
        return None
    d, e, f, g = solved
    center = (-d / 2, -e / 2, -f / 2)
    inside = center[0] ** 2 + center[1] ** 2 + center[2] ** 2 - g
    if inside <= 0:
        return None
    radius = math.sqrt(inside)
    spread = (
        math.sqrt(sum((math.dist(one, center) - radius) ** 2 for one in points) / len(points))
        / radius
    )
    return radius if spread <= CYLINDER_SPREAD else None


def _is_cone(
    nodes: dict[int, tuple[float, float, float]], members: set[int], axis: list[float]
) -> bool:
    """원뿔인가 — **축을 따라 반지름이 곧게 변하면** 그렇다.

    반지름을 돌려주지 않는다: CAD 가 보내는 원뿔의 `radius` 가 어느 자리의 것인지 계약에
    없어서,
    맞춰 보는 척하면 엉뚱한 면에 붙는다. 종류만 알면 **평면 지문이 곡면에 붙는 것**은 막는다.
    """
    points = [nodes[node] for node in sorted(members) if node in nodes]
    if len(points) < 8:
        return False
    # **원점은 축 위에 있어야 한다** — 첫 절점을 쓰면 그 점이 축에서 비켜 있어서 반지름이
    # 고리를 따라 요동치고, 원뿔이 「모르는 면」 으로 떨어진다(실측 2026-10-03). 전체 평균은
    # 꽉 찬 원뿔 · 원통에서 축 위에 놓인다. 잘린 면에서는 안 맞아 판정이 실패하는데, 그쪽은
    # **모른다고 두는 편이** 엉뚱한 종류로 적는 것보다 낫다.
    origin = tuple(
        sum(one[axis_index] for one in points) / len(points) for axis_index in range(3)
    )
    pairs: list[tuple[float, float]] = []
    for point in points:
        offset = [point[index] - origin[index] for index in range(3)]
        along = sum(offset[index] * axis[index] for index in range(3))
        radial = [offset[index] - along * axis[index] for index in range(3)]
        pairs.append((along, math.sqrt(sum(one * one for one in radial))))
    span = max(one[0] for one in pairs) - min(one[0] for one in pairs)
    if span <= 0:
        return False
    # 최소제곱 직선 — 반지름이 축 위치의 1차 함수인가.
    count = len(pairs)
    mean_x = sum(one[0] for one in pairs) / count
    mean_y = sum(one[1] for one in pairs) / count
    top = sum((one[0] - mean_x) * (one[1] - mean_y) for one in pairs)
    bottom = sum((one[0] - mean_x) ** 2 for one in pairs)
    if bottom == 0:
        return False
    slope = top / bottom
    if abs(slope) * span < CYLINDER_SPREAD * max(mean_y, 1e-9):
        # 기울기가 거의 0 이면 원통인데, 그쪽은 앞에서 이미 걸렀다 — 여기 오면 모르는 면이다.
        return False
    residual = math.sqrt(
        sum((one[1] - (mean_y + slope * (one[0] - mean_x))) ** 2 for one in pairs) / count
    )
    return residual <= CYLINDER_SPREAD * max(mean_y, 1e-9)


def _solve4(matrix: list[list[float]], right: list[float]) -> tuple[float, ...] | None:
    """4x4 선형계 — 가우스 소거. 특이하면 `None`(짐작하지 않는다)."""
    rows = [[*row, right[index]] for index, row in enumerate(matrix)]
    for column in range(4):
        pivot = max(range(column, 4), key=lambda index: abs(rows[index][column]))
        if abs(rows[pivot][column]) < 1e-12:
            return None
        rows[column], rows[pivot] = rows[pivot], rows[column]
        for index in range(4):
            if index == column:
                continue
            factor = rows[index][column] / rows[column][column]
            for j in range(column, 5):
                rows[index][j] -= factor * rows[column][j]
    return tuple(rows[index][4] / rows[index][index] for index in range(4))


def _project(
    nodes: dict[int, tuple[float, float, float]], members: set[int], axis: list[float]
) -> list[tuple[float, float]]:
    """절점을 **축에 수직한 평면**으로 눕힌다 — 거기서는 원통이 원이다."""
    first = [1.0, 0.0, 0.0]
    if abs(axis[0]) > 0.9:
        first = [0.0, 1.0, 0.0]
    u = _cross(axis, first)
    size = math.sqrt(sum(one * one for one in u))
    if size == 0:
        return []
    u = [one / size for one in u]
    v = _cross(axis, u)
    return [
        (
            sum(nodes[node][index] * u[index] for index in range(3)),
            sum(nodes[node][index] * v[index] for index in range(3)),
        )
        for node in sorted(members)
        if node in nodes
    ]


def _circle_radius(points: list[tuple[float, float]]) -> float | None:
    """평면 위 점들에 원을 맞춘다 — 반지름만 돌려준다. **고르지 않으면 `None`.**

    대수적 원 맞춤(Kåsa): `x² + y² + Dx + Ey + F = 0` 은 D · E · F 에 선형이라 3x3 한 번으로
    풀린다. 원통이 아니면 잔차가 커지므로 거기서 가려낸다 — 모르는 것을 원통이라고 적으면
    그 지문이 조용히 엉뚱한 면에 붙는다.
    """
    count = len(points)
    sum_x = sum(one[0] for one in points)
    sum_y = sum(one[1] for one in points)
    sum_xx = sum(one[0] ** 2 for one in points)
    sum_yy = sum(one[1] ** 2 for one in points)
    sum_xy = sum(one[0] * one[1] for one in points)
    sum_xr = sum(one[0] * (one[0] ** 2 + one[1] ** 2) for one in points)
    sum_yr = sum(one[1] * (one[0] ** 2 + one[1] ** 2) for one in points)
    sum_r = sum(one[0] ** 2 + one[1] ** 2 for one in points)
    matrix = [
        [sum_xx, sum_xy, sum_x],
        [sum_xy, sum_yy, sum_y],
        [sum_x, sum_y, float(count)],
    ]
    right = [-sum_xr, -sum_yr, -sum_r]
    solved = _solve3(matrix, right)
    if solved is None:
        return None
    d, e, f = solved
    center = (-d / 2, -e / 2)
    inside = center[0] ** 2 + center[1] ** 2 - f
    if inside <= 0:
        return None
    radius = math.sqrt(inside)
    spread = (
        math.sqrt(sum((math.dist(one, center) - radius) ** 2 for one in points) / count)
        / radius
    )
    return radius if spread <= CYLINDER_SPREAD else None


def _cross(first: list[float], second: list[float]) -> list[float]:
    return [
        first[1] * second[2] - first[2] * second[1],
        first[2] * second[0] - first[0] * second[2],
        first[0] * second[1] - first[1] * second[0],
    ]


def _solve3(
    matrix: list[list[float]], right: list[float]
) -> tuple[float, float, float] | None:
    """3x3 선형계 — 크라메르. 특이하면 `None`(짐작하지 않는다)."""

    def determinant(rows: list[list[float]]) -> float:
        return (
            rows[0][0] * (rows[1][1] * rows[2][2] - rows[1][2] * rows[2][1])
            - rows[0][1] * (rows[1][0] * rows[2][2] - rows[1][2] * rows[2][0])
            + rows[0][2] * (rows[1][0] * rows[2][1] - rows[1][1] * rows[2][0])
        )

    base = determinant(matrix)
    if abs(base) < 1e-12:
        return None
    found: list[float] = []
    for column in range(3):
        swapped = [row[:] for row in matrix]
        for index in range(3):
            swapped[index][column] = right[index]
        found.append(determinant(swapped) / base)
    return found[0], found[1], found[2]


def _smallest_eigenvector(matrix: list[list[float]]) -> list[float]:
    """대칭 3x3 의 **가장 작은 고윳값**의 고유벡터 — 야코비 회전 몇 번으로 끝난다.

    numpy 를 쓰지 않는다: 리눅스 워커에 없고, 이 한 가지를 위해 넣을 만한 꾸러미가 아니다
    (`vtp.py` 와 같은 판단이다).
    """
    a = [row[:] for row in matrix]
    vectors = [[1.0 if i == j else 0.0 for j in range(3)] for i in range(3)]
    for _ in range(50):
        # 비대각 중 가장 큰 자리를 없앤다.
        pivot = max((abs(a[i][j]), i, j) for i in range(3) for j in range(3) if i < j)
        size, i, j = pivot
        if size < 1e-12:
            break
        if a[i][i] == a[j][j]:
            angle = math.pi / 4
        else:
            angle = 0.5 * math.atan2(2 * a[i][j], a[i][i] - a[j][j])
        cos, sin = math.cos(angle), math.sin(angle)
        for k in range(3):
            first, second = a[k][i], a[k][j]
            a[k][i] = cos * first + sin * second
            a[k][j] = -sin * first + cos * second
        for k in range(3):
            first, second = a[i][k], a[j][k]
            a[i][k] = cos * first + sin * second
            a[j][k] = -sin * first + cos * second
        for k in range(3):
            first, second = vectors[k][i], vectors[k][j]
            vectors[k][i] = cos * first + sin * second
            vectors[k][j] = -sin * first + cos * second
    diagonal = [a[index][index] for index in range(3)]
    least = diagonal.index(min(diagonal))
    column = [vectors[row][least] for row in range(3)]
    size = math.sqrt(sum(one * one for one in column))
    return [one / size for one in column] if size else [0.0, 0.0, 1.0]


def _faces(
    nodes: dict[int, tuple[float, float, float]],
    elements: list[tuple[int, int, list[int]]],
) -> tuple[list[FaceRecord], dict[int, set[int]]]:
    """표면 삼각형을 면마다 모아 **면적 · 무게중심 · 법선**을 낸다.

    면적으로 가중한다 — 삼각형 크기가 고르지 않으므로 단순 평균을 쓰면 촘촘한 구석으로 중심이
    끌려간다. 법선도 같은 이유로 면적 가중이다(평면이면 어차피 같다).
    """
    area_of: dict[int, float] = defaultdict(float)
    center: dict[int, list[float]] = defaultdict(lambda: [0.0, 0.0, 0.0])
    normal: dict[int, list[float]] = defaultdict(lambda: [0.0, 0.0, 0.0])
    members: dict[int, set[int]] = defaultdict(set)
    for kind, entity, ids in elements:
        if kind not in TRIANGLE_KINDS:
            continue
        members[entity].update(ids)
        a, b, c = (nodes[one] for one in ids[:3])
        u = [b[axis] - a[axis] for axis in range(3)]
        v = [c[axis] - a[axis] for axis in range(3)]
        cross = [
            u[1] * v[2] - u[2] * v[1],
            u[2] * v[0] - u[0] * v[2],
            u[0] * v[1] - u[1] * v[0],
        ]
        twice = math.sqrt(sum(one * one for one in cross))
        if twice == 0:
            continue
        area = twice / 2
        area_of[entity] += area
        for axis in range(3):
            center[entity][axis] += area * (a[axis] + b[axis] + c[axis]) / 3
            normal[entity][axis] += cross[axis] / twice * area
    records: list[FaceRecord] = []
    rows = _triangles(elements)
    for entity, area in sorted(area_of.items()):
        size = math.sqrt(sum(one * one for one in normal[entity]))
        middle: tuple[float, float, float] = tuple(  # type: ignore[assignment]
            one / area for one in center[entity]
        )
        # **곡면이면 되맞춘다** — 지문이 반지름 · 축으로 면을 가리킨다(`_classify`).
        shape = _classify(nodes, rows.get(entity, []), members.get(entity, set()))
        records.append(
            FaceRecord(
                id=entity,
                # 곡면도 **넓이 무게중심**이다 — CAD 지문 · Mechanical 과 같은 정의.
                centroid=middle,
                area=area,
                surface=shape.kind,
                normal=(
                    tuple(one / size for one in normal[entity])  # type: ignore[arg-type]
                    if size
                    else None
                ),
                radius=shape.radius,
                axis=shape.axis,
            )
        )
    return records, dict(members)


def _edges(
    nodes: dict[int, tuple[float, float, float]],
    elements: list[tuple[int, int, list[int]]],
) -> tuple[list[EdgeRecord], dict[int, list[list[int]]]]:
    """모서리 요소를 선마다 모아 **길이 · 중점 · 따라가는 점들**을 낸다. 중점은 길이의 절반
    자리다 — 닫힌 선이면 이음매의 맞은편이다."""
    rows: dict[int, list[list[int]]] = defaultdict(list)
    for kind, entity, ids in elements:
        if kind in LINE_KINDS:
            rows[entity].append(list(ids))
    records: list[EdgeRecord] = []
    for entity, members in sorted(rows.items()):
        path = _chain(members)
        points = tuple(nodes[one] for one in path)
        steps = [math.dist(a, b) for a, b in pairwise(points)]
        length = sum(steps)
        if length <= 0:
            continue
        left = length / 2
        middle = points[0]
        for a, b, step in zip(points, points[1:], steps, strict=False):
            if step >= left:
                at = left / step if step else 0.0
                middle = (
                    a[0] + at * (b[0] - a[0]),
                    a[1] + at * (b[1] - a[1]),
                    a[2] + at * (b[2] - a[2]),
                )
                break
            left -= step
        records.append(EdgeRecord(id=entity, midpoint=middle, length=length, points=points))
    return records, dict(rows)


def _chain(members: list[list[int]]) -> list[int]:
    """모서리 요소들(끝 · 끝 · [가운데])을 이어 절점 차례로. gmsh 는 선을 따라 차례로 적지만
    그것에 기대지 않는다."""
    at: dict[int, list[list[int]]] = defaultdict(list)
    for ids in members:
        at[ids[0]].append(ids)
        at[ids[1]].append(ids)
    here = next((one for one in at if len(at[one]) == 1), members[0][0])
    path = [here]
    used: set[int] = set()
    while True:
        step = next((ids for ids in at[here] if id(ids) not in used), None)
        if step is None:
            return path
        used.add(id(step))
        path += step[2:3]
        here = step[1] if step[0] == here else step[0]
        path.append(here)


def line_shares(mesh: Mesh, edges: list[int]) -> dict[int, float]:
    """그 모서리들의 절점마다 **분담 길이** — 선에 고르게 걸린 힘의 일관 하중이다. 1차 요소는
    끝마다 1/2, 2차는 끝마다 1/6 · 가운데 4/6(면의 `tributary_areas` 와 같은 자리)."""
    shares: dict[int, float] = {}
    for edge in edges:
        for ring in mesh.edge_rings.get(edge, []):
            length = math.dist(mesh.nodes[ring[0]], mesh.nodes[ring[1]])
            weights = (1 / 6, 1 / 6, 4 / 6) if len(ring) > 2 else (1 / 2, 1 / 2)
            for node, weight in zip(ring, weights, strict=True):
                shares[node] = shares.get(node, 0.0) + length * weight
    return shares


def demote(
    mesh: Mesh, solids: set[int], shells: frozenset[int] | set[int] = frozenset()
) -> Mesh:
    """**정한 바디만 1차로** — 2차로 메시한 뒤 그 솔리드의 사면체에서 중간 절점을 빼 C3D4 로,
    그 쉘의 삼각형을 S3 로 낮춘다. 그 바디의 면 절점 · 하중 분배 고리에서도 중간 절점을 뺀다.

    gmsh 의 요소 차수는 모델 하나에 하나라, 바디마다 다르게 하려면 높은 쪽으로 메시하고 낮춘다.
    **바디를 따로 메시해야 한다**(`bonding.py`) — 1차 바디와 2차 바디는 절점을 나눠 쓰지 않고
    `*TIE` 로 묶이므로 접합부의 중간 절점을 따로 묶지 않아도 맞는다. 절점을 공유하는 옛
    방식에서는 2차 쪽 모서리의 중간 절점이 떠서 쓰지 않는다(`build._layout` 이 그렇게
    적는다).
    """
    if not solids and not shells:
        return mesh
    lookup = element_faces(mesh)
    solid_of = {number: entity for entity, rows in mesh.solids.items() for number, _ in rows}
    new_solids = {
        entity: [(number, ids[:4]) for number, ids in rows] if entity in solids else rows
        for entity, rows in mesh.solids.items()
    }
    new_shells = {
        entity: [(number, ids[:3]) for number, ids in rows] if entity in shells else rows
        for entity, rows in mesh.shells.items()
    }
    used = {node for rows in new_solids.values() for _, ids in rows for node in ids}
    used |= {node for rows in new_shells.values() for _, ids in rows for node in ids}
    # 낮춘 바디의 면(그 면의 첫 삼각형이 든 요소가 그 솔리드 · 그 쉘 면 자체).
    lowered: set[int] = set(shells)
    for face, triangles in mesh.face_triangles.items():
        hit = lookup.get(frozenset(triangles[0])) if triangles else None
        if hit is not None and solid_of.get(hit[0]) in solids:
            lowered.add(face)
    return replace(
        mesh,
        nodes={number: point for number, point in mesh.nodes.items() if number in used},
        solids=new_solids,
        shells=new_shells,
        face_nodes={
            face: (members & used) if face in lowered else members
            for face, members in mesh.face_nodes.items()
        },
        face_rings={
            face: [ring[:3] for ring in rings] if face in lowered else rings
            for face, rings in mesh.face_rings.items()
        },
        edge_rings={
            edge: [[node for node in ring if node in used] for ring in rings]
            for edge, rings in mesh.edge_rings.items()
        },
        second_order=any(len(ids) > 4 for rows in new_solids.values() for _, ids in rows[:1])
        or any(len(ids) > 3 for rows in new_shells.values() for _, ids in rows[:1]),
    )


def element_faces(mesh: Mesh) -> dict[frozenset[int], tuple[int, str]]:
    """모서리 절점 셋 → (요소 번호, 면 이름). **압력을 요소면에 걸 때** 쓴다.

    CalculiX 는 압력을 `요소, P번호, 값` 으로 받는다 — 면을 절점으로 가리키지 않는다. 그래서
    표면 삼각형을 요소의 어느 면인지로 되돌려야 한다. 면 번호를 틀리면 압력이 **엉뚱한 면에**
    걸리고, 그 결과는 오류 없이 그럴듯하게 나온다.
    """
    from app.core.calculix.deck import TET_FACES

    found: dict[frozenset[int], tuple[int, str]] = {}
    for rows in mesh.solids.values():
        for number, ids in rows:
            for name, corners in TET_FACES.items():
                key = frozenset(ids[one] for one in corners)
                found.setdefault(key, (number, name))
    return found


def tributary_areas(mesh: Mesh, faces: list[int]) -> dict[int, float]:
    """그 면들의 절점마다 **분담 면적** — 힘을 나눌 때 쓴다. **고른 견인력의 일관 하중**이다:
    1차 삼각형은 꼭짓점마다 1/3, 2차(여섯 절점)는 꼭짓점 0 · 중간 절점마다 1/3.

    전에는 2차 면도 여섯 절점에 1/6 씩 나눴다. 합력은 맞지만 꼭짓점이 과하게 당겨져 하중면 바로
    아래에 응력이 솟는다 — 탄성이면 그 자리의 응력만 틀리지만, **소성이면 그 자리가 크게
    항복한다**(2026-11-28, CompCore 「조건_봉_항복_이선형」: 28000 N 끝 힘에 국부 ε_p 0.215 ·
    δz 1.855 mm — 손셈 0.0149 · 1.62195 mm, 다선형은 표 끝 뒤에서 증분이 최소보다 작아져
    멈췄다). Ansys 는 면 하중을 요소면 하중으로 건다(일관 하중과 같다).
    """
    shares: dict[int, float] = {}
    for face in faces:
        for ring in mesh.face_rings.get(face, []):
            a, b, c = (mesh.nodes[one] for one in ring[:3])
            u = [b[axis] - a[axis] for axis in range(3)]
            v = [c[axis] - a[axis] for axis in range(3)]
            cross = [
                u[1] * v[2] - u[2] * v[1],
                u[2] * v[0] - u[0] * v[2],
                u[0] * v[1] - u[1] * v[0],
            ]
            area = math.sqrt(sum(one * one for one in cross)) / 2
            if area <= 0:
                continue
            # 2차면은 중간 절점(넷째 ~ 여섯째)에만 — 꼭짓점에 주면 분포가 거꾸로다.
            carriers = ring[3:6] if len(ring) >= 6 else ring[:3]
            for node in carriers:
                shares[node] = shares.get(node, 0.0) + area / 3
            for node in ring[:3]:
                shares.setdefault(node, 0.0)
    return shares


def _triangles(
    elements: list[tuple[int, int, list[int]]],
) -> dict[int, list[tuple[int, int, int]]]:
    """면마다 **모서리 셋만** 남긴 삼각형. 2차 요소의 중간 절점은 그림에 필요 없다."""
    found: dict[int, list[tuple[int, int, int]]] = defaultdict(list)
    for kind, entity, ids in elements:
        if kind in TRIANGLE_KINDS and len(ids) >= 3:
            found[entity].append((ids[0], ids[1], ids[2]))
    return dict(found)


def _rings(elements: list[tuple[int, int, list[int]]]) -> dict[int, list[list[int]]]:
    """면마다 표면 요소의 **절점 전부** — 1차면 셋, 2차면 여섯."""
    found: dict[int, list[list[int]]] = defaultdict(list)
    for kind, entity, ids in elements:
        if kind in TRIANGLE_KINDS and len(ids) >= 3:
            found[entity].append(list(ids))
    return dict(found)


def _bodies(
    nodes: dict[int, tuple[float, float, float]],
    solids: dict[int, list[tuple[int, list[int]]]],
) -> list[BodyRecord]:
    """솔리드마다 부피 · 무게중심 — **CAD 의 바디 이름을 붙이는 데 쓴다**(`match_bodies`).

    STEP 이 한글 이름을 망치므로 이름으로는 못 짝짓는다. 부피와 무게중심이 정본이다.
    """
    records: list[BodyRecord] = []
    for entity, rows in sorted(solids.items()):
        total = 0.0
        center = [0.0, 0.0, 0.0]
        for _, ids in rows:
            a, b, c, d = (nodes[one] for one in ids[:4])
            volume = _tet_volume(a, b, c, d)
            total += volume
            for axis in range(3):
                center[axis] += volume * (a[axis] + b[axis] + c[axis] + d[axis]) / 4
        if total <= 0:
            continue
        records.append(
            BodyRecord(
                index=entity,
                volume=total,
                centroid=tuple(one / total for one in center),  # type: ignore[arg-type]
            )
        )
    return records


#: 평균비 품질이 이것보다 낮으면 「나쁜 요소」 로 센다(정사면체가 1, 납작해질수록 0).
POOR_QUALITY = 0.1


def quality(mesh: Mesh) -> tuple[float, int, int]:
    """사면체의 **평균비 품질**(꼭짓점으로, 12·(3V)^(2/3) / Σ모서리²) — (최저, 나쁜 요소
    수, 전체).

    det J 가 0 이하인 것은 읽을 때 폈다(`_straighten`). 이것은 그 앞의 모양 — 납작하거나 바늘
    같은 요소가 많으면 응력이 흔들린다. 작은 바디 · 얇은 벽을 큰 요소로 메시하면 낮아진다(운영
    VOC, 2026-11-16). 요소 2만 개에 0.2 초쯤.
    """
    worst = 1.0
    poor = 0
    total = 0
    for rows in mesh.solids.values():
        for _, ids in rows:
            a, b, c, d = (mesh.nodes[one] for one in ids[:4])
            volume = _tet_volume(a, b, c, d)
            squares = sum(
                (first[axis] - second[axis]) ** 2
                for first, second in ((a, b), (a, c), (a, d), (b, c), (b, d), (c, d))
                for axis in range(3)
            )
            score = 12 * (3 * volume) ** (2 / 3) / squares if squares > 0 else 0.0
            total += 1
            worst = min(worst, score)
            if score < POOR_QUALITY:
                poor += 1
    return (worst if total else 0.0), poor, total


def _tet_volume(
    a: tuple[float, float, float],
    b: tuple[float, float, float],
    c: tuple[float, float, float],
    d: tuple[float, float, float],
) -> float:
    ab = [b[axis] - a[axis] for axis in range(3)]
    ac = [c[axis] - a[axis] for axis in range(3)]
    ad = [d[axis] - a[axis] for axis in range(3)]
    return (
        abs(
            ab[0] * (ac[1] * ad[2] - ac[2] * ad[1])
            - ab[1] * (ac[0] * ad[2] - ac[2] * ad[0])
            + ab[2] * (ac[0] * ad[1] - ac[1] * ad[0])
        )
        / 6
    )
