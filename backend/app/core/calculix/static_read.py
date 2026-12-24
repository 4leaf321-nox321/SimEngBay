"""정적 해석 결과 — `.frd` 에서 **얼마나 밀리고 어디가 버거운가.**

**결과 모양은 Ansys 쪽과 같다**(`app/core/dpf/static.py`) — 화면이 그 열쇠를 읽는다. 변위는
`.frd` 의 `DISP` 블록, 상당응력은 `STRESS` 블록(성분 여섯)에서 낸다.

**0 인 결과는 「해석이 됐다」 처럼 보인다.** 그림도 표도 멀쩡하게 나오므로, 0 이면 그 사실을
경고로 적는다 — Ansys 쪽에서 쓴 것과 같은 말이다.
"""

from __future__ import annotations

import json
import logging
import re
from pathlib import Path
from typing import Any

from app.core import boundary
from app.core.calculix import frd as frd_reader
from app.core.calculix import probes, vtp
from app.core.calculix.deck import SHARED_SET
from app.core.calculix.mesh import read_mesh
from app.core.numbers import significant
from app.core.spec import StaticSpec
from app.core.stages import ArtifactSpec, StageFailure, StageResult

logger = logging.getLogger(__name__)

RESULT_NAME = "result.json"
FRD_NAME = "model.frd"


def extract(spec: StaticSpec, workdir: Path, **_ignored: object) -> StageResult:
    """`model.frd` → `result.json` (+ 변형 그림)."""
    result_file = workdir / FRD_NAME
    if not result_file.is_file():
        raise StageFailure("solver_failed", f"결과 파일이 없습니다: {FRD_NAME}")

    blocks = frd_reader.read_folded(workdir, result_file)
    # **마지막 증분을 읽는다.** 비선형 정적은 하중을 나눠 걸므로 `.frd` 에 증분마다 블록이
    # 쌓인다 — 첫 블록을 읽으면 **하중의 일부만** 걸린 상태가 나온다(실측 2026-10-03: 접착
    # 1.93e-4 대 마찰 3.35e-5, 비가 0.17 로 첫 증분이었다). 선형 정적은 블록이 하나라 같다.
    moved = next((one for one in reversed(blocks) if one.kind == "DISP"), None)
    if moved is None:
        raise StageFailure(
            "solver_failed", f"{FRD_NAME} 에 변위 블록이 없습니다 — 솔버 로그를 보세요."
        )
    magnitude = frd_reader.magnitudes(moved)
    max_displacement = significant(max(magnitude.values(), default=0.0))

    stressed = next((one for one in reversed(blocks) if one.kind == "STRESS"), None)
    # **못 읽으면 `None`** — 없는 값을 0 으로 적지 않는다(0 은 「응력이 없다」 로 읽힌다).
    max_von_mises: float | None = None
    if stressed is not None:
        values = frd_reader.von_mises(stressed)
        max_von_mises = significant(max(values.values(), default=0.0)) or None

    result: dict[str, Any] = {
        "recipe": "static",
        "solver": "calculix",
        # 덱을 mm · tonne · N 으로 쓴다(`calculix/deck.py`) — 그래서 mm 와 MPa 다.
        "units": {
            "system": "ConsistentNMM",
            "displacement": "mm",
            "stress": "MPa",
            # 반력의 단위 — 값만 보면 N 인지 kN 인지 모른다(mm · t · s 계의 힘은 N 이다).
            "force": "N",
        },
        "max_displacement": max_displacement,
        "max_von_mises": max_von_mises,
        "material": boundary.used_material(workdir, spec),
    }
    mesh_counts = _draw(workdir, moved, magnitude, result)
    # **측정점의 변위** — 전체 최대는 구속 모서리의 수치적 첨두일 수 있고, 센서는 그 자리에
    # 없다. 실측과 견줄 수 있는 값은 이쪽이다.
    # 변형률(`*EL FILE` 의 E → TOSTRAIN, 마지막 증분) — 스트레인 게이지와 견주는 값이다.
    strained = next((one for one in reversed(blocks) if one.kind == "TOSTRAIN"), None)
    strains = (
        {node: values[:3] for node, values in strained.values.items() if len(values) >= 3}
        if strained is not None
        else None
    )
    spots = _probe(workdir, magnitude, moved.values, strains)
    if spots:
        result["probes"] = spots
    # **반력** — 변위로 당긴 자리가 버틴 힘. 미끄러지는 이음이면 μN 에서 멈춘다(실측: CompCore
    # 전단 이음 μ 0.15 · 클램프 10 kN 에서 1,499.6 N — 손셈 1,500 N).
    forces = _reactions(workdir)
    if forces:
        result["reactions"] = forces
    bolts = _bolts(workdir)
    if bolts:
        result["bolts"] = bolts
    staged = _cases(workdir, blocks)
    if staged:
        result["cases"] = staged
    stepped = _cases(workdir, blocks, key="steps")
    if stepped:
        result["steps"] = stepped
    plastic = _peak_plastic(blocks)
    if plastic is not None:
        result["max_equivalent_plastic_strain"] = plastic
    if mesh_counts:
        result["mesh"] = mesh_counts
    if max_displacement <= 0:
        result["warning"] = (
            "변형이 0 입니다 — 하중이 걸리지 않았거나 걸린 자리가 구속면과 같습니다."
        )

    path = workdir / RESULT_NAME
    path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    artifacts = [ArtifactSpec("result_json", path)]
    shape = workdir / "mode_01.vtp"
    if shape.is_file():
        artifacts.append(ArtifactSpec("mode_vtp", shape))
    return StageResult(
        artifacts=artifacts,
        summary={
            "solver": "calculix",
            "max_displacement": max_displacement,
            "max_von_mises": max_von_mises,
        },
        detail=(
            f"최대 변형 {max_displacement:.4g} mm"
            + (f" · 최대 응력 {max_von_mises:.4g} MPa" if max_von_mises else "")
        ),
    )


def _cases(
    workdir: Path, blocks: list[frd_reader.Block], key: str = "cases"
) -> list[dict[str, Any]]:
    """**정적 다단(판 2)의 케이스마다 끝 상태** — 최대 변위 · 응력, 반력, 볼트 힘. 케이스의 끝
    단계(`boundary.json` 의 `cases`)의 마지막 증분을 읽는다. 끝 케이스의 값은 맨 위의 값과
    같다. `key` 가 `steps` 면 **하중 단계(CompCore ②)의 단계 끝마다**다 — 끝 시각(`time`)까지의
    마지막 것을 읽고 등가 소성 변형률도 싣는다."""
    try:
        written = json.loads((workdir / "boundary.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    rows = written.get(key) or []
    out: list[dict[str, Any]] = []
    for row in rows:
        step = int(row.get("step") or 0)
        moved = next(
            (one for one in reversed(blocks) if one.kind == "DISP" and one.stage == step), None
        )
        stressed = next(
            (one for one in reversed(blocks) if one.kind == "STRESS" and one.stage == step),
            None,
        )
        case: dict[str, Any] = {
            "name": str(row.get("name") or ""),
            **({"end_time": row["time"]} if "time" in row else {}),
            "max_displacement": significant(
                max(frd_reader.magnitudes(moved).values(), default=0.0)
            )
            if moved is not None
            else None,
            "max_von_mises": (
                significant(max(frd_reader.von_mises(stressed).values(), default=0.0)) or None
            )
            if stressed is not None
            else None,
        }
        until = float(row.get("time") or step)
        forces = _reactions(workdir, until=until, offsets=row.get("reaction_offsets") or {})
        if forces:
            case["reactions"] = forces
        bolts = _bolts(workdir, until=until)
        if bolts:
            case["bolts"] = bolts
        plastic = _peak_plastic([one for one in blocks if one.stage == step])
        if plastic is not None:
            case["max_equivalent_plastic_strain"] = plastic
        if moved is not None:
            case["displacement_peak"] = _peak_components(moved)
        out.append(case)
    return out


def _peak_plastic(blocks: list[frd_reader.Block]) -> float | None:
    """**등가 소성 변형률의 최대**(ccx PEEQ — `.frd` 의 `PE` 블록, 마지막 증분). 소성 재료가
    없으면 그 블록이 없어 `None`."""
    found = next((one for one in reversed(blocks) if one.kind == "PE"), None)
    if found is None:
        return None
    values = [row[0] for row in found.values.values() if row]
    return significant(max(values, default=0.0))


def _peak_components(block: frd_reader.Block) -> list[float]:
    """변위 성분마다 절댓값이 가장 큰 값(부호를 지킨다) — 단계 끝의 처짐 · 잔류 변위를
    견준다."""
    out = [0.0, 0.0, 0.0]
    for row in block.values.values():
        for axis in range(min(3, len(row))):
            if abs(row[axis]) > abs(out[axis]):
                out[axis] = row[axis]
    return [significant(one) for one in out]


def _probe(
    workdir: Path,
    magnitude: dict[int, float],
    vectors: dict[int, list[float]],
    strains: dict[int, list[float]] | None = None,
) -> list[dict[str, Any]]:
    """측정점의 변위(mm) — 크기와 **성분**, 그리고 수직 변형률. 점 그룹이 없으면 빈 목록."""
    topology = workdir / "topology.json"
    msh = workdir / "model.msh"
    if not topology.is_file() or not msh.is_file():
        return []
    try:
        payload = json.loads(topology.read_text(encoding="utf-8"))
        if not probes.wanted(payload):
            return []
        mesh = read_mesh(msh, require_solid=False)
    except Exception:  # pragma: no cover - 파일이 깨진 경우
        logger.warning("측정점을 못 읽었습니다 — 없이 갑니다", exc_info=True)
        return []
    return probes.read(
        payload,
        mesh.nodes,
        magnitude,
        unit="mm",
        vectors=vectors,
        body_nodes=probes.body_nodes(workdir, mesh.solids),
        strains=strains,
        renamed=probes.renamed_nodes(workdir),
    )


#: `.dat` 의 반력 합 머리 — `total force (fx,fy,fz) for set HOLD2 and time  0.1E+01`.
_TOTAL = re.compile(r"total force \(fx,fy,fz\) for set (\S+) and time\s+(\S+)")


def _reactions(
    workdir: Path,
    until: float | None = None,
    offsets: dict[str, list[float]] | None = None,
) -> dict[str, list[float]]:
    """영역 이름 → **반력 합** `[Fx, Fy, Fz]`(N). 증분마다 찍히므로 **마지막 것**을 쓴다.

    첫 것을 쓰면 하중의 일부만 걸린 상태다 — `.frd` 에서 이미 밟은 함정이다. 가속도 · 중력이
    반력 절점에 얹은 몫은 ccx 가 빼고 내므로 덱을 쓸 때 셈해 둔 것을 더한다
    (`reaction_offsets`, `deck._inertia_offsets`).
    """
    boundary = workdir / "boundary.json"
    data = workdir / "model.dat"
    if not boundary.is_file() or not data.is_file():
        return {}
    try:
        written = json.loads(boundary.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    sets = written.get("reaction_sets") or {}
    if offsets is None:
        offsets = written.get("reaction_offsets") or {}
    if not sets:
        return {}
    by_set: dict[str, list[float]] = {}
    lines = data.read_text(encoding="utf-8", errors="replace").splitlines()
    shares = written.get("reaction_shares") or {}
    pulls = _node_forces(lines, until) if shares else {}
    for index, line in enumerate(lines):
        found = _TOTAL.search(line)
        if not found or not _before(found.group(2), until):
            continue
        for follow in lines[index + 1 : index + 4]:
            parts = follow.split()
            if len(parts) == 3:
                try:
                    by_set[found.group(1).upper()] = [float(one) for one in parts]
                except ValueError:
                    continue
                break
    out: dict[str, list[float]] = {}
    for region, names in sets.items():
        # 축마다 집합이 다르면 [X, Y, Z] 이름이다 — 그 축의 성분만 제 집합에서 읽는다(겹친
        # 절점을 축마다 가른 것, `deck._separate_reactions`). 비어 있는 축은 0 이다.
        row = names if isinstance(names, list) else [names, names, names]
        if any(name and str(name).upper() not in by_set for name in row):
            continue
        extra = list(offsets.get(region) or (0.0, 0.0, 0.0))
        # **본딩을 타고 온 힘** — 상대 파트가 이 구속에 준 몫(`deck.add_shares`).
        for node, matrix in (shares.get(region) or {}).items():
            force = pulls.get(int(node), (0.0, 0.0, 0.0))
            for axis in range(3):
                extra[axis] += sum(matrix[axis][j] * force[j] for j in range(3))
        out[region] = [
            significant((by_set[str(name).upper()][axis] if name else 0.0) + extra[axis])
            for axis, name in enumerate(row)
        ]
    return out


#: `.dat` 의 절점마다 힘 — `forces (fx,fy,fz) for set BONDRF and time  0.1E+01`.
_FORCES = re.compile(r"^\s*forces \(fx,fy,fz\) for set (\S+) and time\s+(\S+)")


def _node_forces(lines: list[str], until: float | None) -> dict[int, list[float]]:
    """본딩을 타고 힘을 넘기는 절점(`deck.SHARED_SET`)의 힘 — 마지막 증분."""
    out: dict[int, list[float]] = {}
    for index, line in enumerate(lines):
        found = _FORCES.search(line)
        if not found or found.group(1).upper() != SHARED_SET:
            continue
        if not _before(found.group(2), until):
            continue
        out = {}
        for follow in lines[index + 1 :]:
            parts = follow.split()
            if not parts and not out:
                continue
            if len(parts) != 4 or not parts[0].isdigit():
                break
            out[int(parts[0])] = [float(one) for one in parts[1:]]
    return out


#: `.dat` 의 변위 머리 — `displacements (vx,vy,vz) for set BOLT1 and time  0.2000000E+01`.
_MOVED = re.compile(r"displacements \(vx,vy,vz\) for set (\S+) and time\s+(\S+)")


def _before(time: str, until: float | None) -> bool:
    """`.dat` 머리의 시각이 `until`(케이스의 끝 — 총 시각) 이하인가. `until` 이 없으면 늘
    참."""
    if until is None:
        return True
    try:
        return float(time) <= until + 1e-9
    except ValueError:
        return False


def _last_rows(
    lines: list[str], pattern: re.Pattern[str], width: int, until: float | None = None
) -> dict[str, list[float]]:
    """집합 이름 → 그 머리 뒤 첫 수 줄(칸 `width` 개)의 **마지막 것**(증분마다 찍힌다).
    `until` 을 주면 그 시각까지의 마지막 것(정적 다단의 케이스 끝)."""
    found: dict[str, list[float]] = {}
    for index, line in enumerate(lines):
        head = pattern.search(line)
        if not head or not _before(head.group(2), until):
            continue
        for follow in lines[index + 1 : index + 4]:
            parts = follow.split()
            if len(parts) != width:
                continue
            try:
                found[head.group(1).upper()] = [float(one) for one in parts]
            except ValueError:
                continue
            break
    return found


def _pull(total: list[float], axis: list[float]) -> float:
    """단면 앞쪽 내력 합 → 볼트 힘(인장이 양수)."""
    return -sum(part * one for part, one in zip(total, axis, strict=True))


def _bolts(workdir: Path, until: float | None = None) -> dict[str, dict[str, float | None]]:
    """볼트 이름 → **조인 힘 · 끝의 힘(N, 인장이 양수) · 조임량(mm)**.

    기준점의 1번 자유도가 조임량이고(`deck.BoltSection`), 단면 앞쪽 절점의 내력 합을 축에
    내린 것이 볼트 힘이다 — 앞쪽 요소가 뒤쪽에 끌려 축의 반대로 당겨지므로 부호를 뒤집는다.
    ① 끝은 `…A`, 끝은 이름 그대로의 집합으로 따로 찍었다(같은 절점).
    """
    boundary_path = workdir / "boundary.json"
    data = workdir / "model.dat"
    if not boundary_path.is_file() or not data.is_file():
        return {}
    try:
        report = json.loads(boundary_path.read_text(encoding="utf-8")).get("bolts") or {}
    except (OSError, ValueError):
        return {}
    if not report:
        return {}
    lines = data.read_text(encoding="utf-8", errors="replace").splitlines()
    forces = _last_rows(lines, _TOTAL, 3, until)
    moved = _last_rows(lines, _MOVED, 4, until)
    out: dict[str, dict[str, float | None]] = {}
    for name, row in report.items():
        tag = str(row.get("set") or "").upper()
        axis = row.get("axis") or [0.0, 0.0, 0.0]
        final = forces.get(f"{tag}CUT")
        if final is None:
            continue
        early = forces.get(f"{tag}CUTA")
        out[name] = {
            "tightened_n": significant(_pull(early, axis)) if early else None,
            "force_n": significant(_pull(final, axis)),
            "adjustment_mm": significant(moved[tag][1]) if tag in moved else None,
        }
    return out


def _draw(
    workdir: Path,
    block: frd_reader.Block,
    magnitude: dict[int, float],
    result: dict[str, Any],
) -> dict[str, int]:
    """변형 그림 한 장(`mode_01.vtp`) — 모달의 모드 형상과 같은 길이라 화면이 그대로 읽는다.

    **못 그려도 해석은 끝난 것이다** — 그림이 없다고 결과를 버리지 않는다.
    """
    msh = workdir / "model.msh"
    if not msh.is_file():
        return {}
    try:
        mesh = read_mesh(msh, require_solid=False)
        try:
            triangles, parts, names = vtp.parted(mesh, workdir)
        except Exception:  # pragma: no cover - 나누기만 못 한다
            logger.warning("그림을 파트로 못 나눴습니다 — 나누지 않고 그립니다", exc_info=True)
            triangles, parts, names = list(mesh.triangles), None, []
        counts = vtp.write(
            workdir / "mode_01.vtp",
            nodes=mesh.nodes,
            triangles=triangles,
            displacement=block.values,
            magnitude=magnitude,
            parts=parts,
        )
    except Exception:  # pragma: no cover - 파일이 깨진 경우
        logger.warning("변형 그림을 못 만들었습니다 — 그림 없이 갑니다", exc_info=True)
        return {}
    result["shape"] = {"vtp": "mode_01.vtp", "points": counts["points"]}
    if names:
        # 그림의 셀 배열 `part` 번호의 이름 — 화면이 파트마다 보이고 숨긴다.
        result["parts"] = names
    return {"nodes": len(mesh.nodes), "elements": mesh.element_count}
