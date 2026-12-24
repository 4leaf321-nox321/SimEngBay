"""MAPDL 배치 실행 — `ANSYS252 -b -i model.dat -o solve.out`.

## 실측으로 정한 것 (2026-09-20, 2025 R2 · Student · Windows)

- 잡 이름을 안 주면 결과가 `file.rst` 로 나온다. **이름을 우리 것으로 바꾸지 않는다** —
  `.dat` 안의 Workbench 생성 코드가 기본 잡 이름을 전제로 파일을 여닫는다.
- 라이선스 실패 · 수렴 실패가 **종료 코드로는 잘 안 드러난다.** `solve.out` 을 읽어 가른다 —
  「어느 코드로 실패했나」 를 세려면 메시지가 아니라 코드여야 한다.
- Student 판은 절점 수 상한이 있다. 넘기면 솔버가 `solve.out` 에 그 말을 적고 멈춘다.
"""

from __future__ import annotations

import os
import platform
import re
import subprocess
from pathlib import Path

from app.core.stages import ArtifactSpec, StageFailure, StageResult

#: 솔버가 남기는 결과 파일. `.dat` 가 기본 잡 이름(`file`)을 쓴다.
RESULT_NAME = "file.rst"
OUTPUT_NAME = "solve.out"
#: 랜덤 진동(PSD) 덱의 실행 이름 · 결과 파일 — 앞 모달(`file`)과 이름이 같으면 시작하면서
#: 모달의 `file.rst` 를 새 결과 파일로 덮어 「file.rst 가 없다」 로 멈췄다(실측 2026-11-18).
PSD_JOB = "psd"
PSD_RESULT = "psd.rst"

#: **오류 줄에** 이것이 보이면 라이선스 문제다 — 고칠 곳이 다르므로 따로 센다.
#:
#: 로그 전체를 보면 안 된다: MAPDL 은 **머리말에 늘 라이선스를 적는다**(「Ansys Student
#: License」). 그래서 선응력 재시작이 실패한 것을 「라이선스」 로 읽어 사람을 엉뚱한 데로
#: 보냈다(실측 2026-10-02 — 진짜 원인은 재시작 파일이 없다는 것이었다).
_LICENSE_MARKS = (
    "license",
    "licence",
    "ANSYSLI",
)
#: 솔버가 스스로 적는 오류 표식.
_ERROR_MARKS = ("*** ERROR ***", "*** FATAL")


def executable(root: Path | None, version: int) -> Path:
    """이 기계의 MAPDL 실행 파일.

    `root` 를 안 주면 Ansys 가 설치될 때 심는 `AWP_ROOT<버전>` 을 본다 — 경로를 `.env` 에 또
    적으면 버전을 올린 날 한쪽만 바뀐다.
    """
    base = root or _root_from_env(version)
    if base is None:
        raise StageFailure(
            "solver_failed",
            f"Ansys 설치 경로를 모릅니다. ANSYS_ROOT 를 주거나 AWP_ROOT{version} 이 "
            f"설정된 환경에서 워커를 띄우세요.",
        )
    if platform.system() == "Windows":
        return base / "ansys" / "bin" / "winx64" / f"ANSYS{version}.exe"
    return base / "ansys" / "bin" / f"ansys{version}"


def _root_from_env(version: int) -> Path | None:
    value = os.environ.get(f"AWP_ROOT{version}")
    return Path(value) if value else None


def _run_deck(
    workdir: Path,
    dat: Path,
    *,
    version: int,
    root: Path | None,
    processes: int,
    timeout_seconds: int,
    output_name: str,
    extra: tuple[str, ...] = (),
) -> str:
    """덱 하나를 MAPDL 로 돌리고 로그를 돌려준다. **실패하면 여기서 멈춘다.**"""
    binary = executable(root, version)
    if not binary.is_file():
        raise StageFailure(
            "solver_failed",
            f"솔버 실행 파일이 없습니다: {binary}",
            details={"executable": str(binary)},
        )
    command = [
        str(binary),
        "-b",
        *extra,
        "-np",
        str(processes),
        "-i",
        dat.name,
        "-o",
        output_name,
    ]
    try:
        finished = subprocess.run(
            command,
            cwd=workdir,
            capture_output=True,
            text=True,
            timeout=timeout_seconds,
            check=False,
        )
    except subprocess.TimeoutExpired as failure:
        raise StageFailure(
            "timeout", f"솔버가 {timeout_seconds // 60}분 안에 끝나지 않았습니다."
        ) from failure

    output = workdir / output_name
    log = output.read_text(encoding="utf-8", errors="replace") if output.is_file() else ""
    if _has(log, _ERROR_MARKS):
        raise _diagnose(log, finished.returncode, [])
    return log


def solve(
    workdir: Path,
    *,
    version: int = 252,
    root: Path | None = None,
    processes: int = 2,
    timeout_seconds: int = 10800,
) -> StageResult:
    """`model.dat` 를 풀고 `.rst` 를 남긴다.

    **선응력이면 정적 덱이 먼저다.** 모달의 덱은 재시작(linear perturbation)이라 앞선 정적
    해석의 `.rdb` · `.rnnn` 이 같은 폴더에 있어야 한다 — 없으면 MAPDL 이 「multiframe restart
    파일이 없다」 로 죽는다. 조화 응답(모드 중첩)도 같은 꼴이다 — 앞선 모달의 `file.db` 를
    `resume` 한다. 모델링이 `upstream.dat` 를 남겼으면 **그것부터** 푼다
    (둘 다 실측 2026-10-02).
    """
    # **랜덤 진동은 공유 메모리로 · 다른 실행 이름으로 푼다**(실측 2026-11-18) — 분산(DMP)으로
    # 풀면 모달이 `file0.rst` · `file1.rst` 로 나뉘어 PSD 단계가 못 찾았고, 같은 이름이면 PSD
    # 실행이 모달의 `file.rst` 를 덮었다.
    psd = _recipe(workdir) == "random"
    extra: tuple[str, ...] = ("-smp",) if psd else ()
    lead = workdir / "lead.dat"
    if lead.is_file():
        # 랜덤 진동의 선응력 — 앞 정적이 재시작 파일을 남기고, `upstream.dat`(모달)이 그것을
        # 이어받는다.
        _run_deck(
            workdir,
            lead,
            version=version,
            root=root,
            processes=processes,
            timeout_seconds=timeout_seconds,
            output_name="lead.out",
            extra=extra,
        )
    upstream = workdir / "upstream.dat"
    upstream_log = ""
    if upstream.is_file():
        upstream_log = _run_deck(
            workdir,
            upstream,
            version=version,
            root=root,
            processes=processes,
            timeout_seconds=timeout_seconds,
            output_name="upstream.out",
            extra=extra,
        )
    dat = workdir / "model.dat"
    if not dat.is_file():
        raise StageFailure(
            "solver_failed", "model.dat 이 없습니다 — 모델링 단계가 남긴 것이 없습니다."
        )
    binary = executable(root, version)
    if not binary.is_file():
        raise StageFailure(
            "solver_failed",
            f"솔버 실행 파일이 없습니다: {binary}",
            details={"executable": str(binary)},
        )

    command = [
        str(binary),
        "-b",
        *extra,
        *(("-j", PSD_JOB) if psd else ()),
        "-np",
        str(processes),
        "-i",
        dat.name,
        "-o",
        OUTPUT_NAME,
    ]
    try:
        finished = subprocess.run(
            command,
            cwd=workdir,
            capture_output=True,
            text=True,
            timeout=timeout_seconds,
            check=False,
        )
    except subprocess.TimeoutExpired as failure:
        raise StageFailure(
            "timeout",
            f"솔버가 {timeout_seconds // 60}분 안에 끝나지 않았습니다.",
        ) from failure

    output = workdir / OUTPUT_NAME
    log = output.read_text(encoding="utf-8", errors="replace") if output.is_file() else ""
    artifacts: list[ArtifactSpec] = []
    if output.is_file():
        artifacts.append(ArtifactSpec("solve_out", output))

    result = workdir / (PSD_RESULT if psd else RESULT_NAME)
    if not result.is_file():
        raise _diagnose(log, finished.returncode, artifacts)
    artifacts.append(ArtifactSpec("rst", result))

    # **결과 파일이 있어도 오류를 흘려보내지 않는다.** 반쯤 풀린 `.rst` 는 모드 수가 모자란
    # 채로 그럴듯하게 읽히고, 그 사실은 아무 데도 안 적힌다.
    if _has(log, _ERROR_MARKS):
        raise _diagnose(log, finished.returncode, artifacts)

    return StageResult(
        artifacts=artifacts,
        summary={
            "solver_seconds": _elapsed(log),
            # 질량 요약은 모달 쪽에 적힌다 — 랜덤이면 앞 덱의 로그다.
            **(mass_summary(workdir, log) or mass_summary(workdir, upstream_log)),
        },
        detail=f"MAPDL {version} · {processes} 코어",
    )


def _recipe(workdir: Path) -> str:
    """모델링이 남긴 해석 종류(`boundary.json` 의 `recipe`) — 못 읽으면 빈 것."""
    import json

    try:
        saved = json.loads((workdir / "boundary.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return ""
    return str(saved.get("recipe") or "") if isinstance(saved, dict) else ""


#: MAPDL 이 `PRECISE MASS SUMMARY` 에 적는 전체 질량 — 세션 단위계의 질량(mm · N · t 면 톤).
_TOTAL_MASS = re.compile(r"TOTAL MASS\s*=\s*([-+0-9.Ee]+)")


def mass_summary(workdir: Path, log: str) -> dict[str, object]:
    """**솔버가 셈한 전체 질량**(`solve.out` 의 `TOTAL MASS`)을 kg 로 옮겨 모델링이 셈한 질량
    (형상 부피 x 밀도, `boundary.json`)과 견준다 — `solver_mass_kg` · `mass_warning`
    (`unit_checks.mass_check`, CalculiX 와 같은 말). 못 읽으면 빈 것."""
    import json

    from app.core import unit_checks, units

    found = _TOTAL_MASS.search(log)
    if found is None:
        return {}
    try:
        saved = json.loads((workdir / "boundary.json").read_text(encoding="utf-8"))
        # 단위계를 모르면(옛 경계 파일) 옮기지 않는다 — SI 로 짐작하면 그 짐작이 틀린 질량이다.
        if not isinstance(saved, dict) or not saved.get("unit_system"):
            return {}
        system = units.resolve(saved["unit_system"])
        solver_kg = system.mass_kg(float(found.group(1)))
    except (OSError, ValueError, units.UnknownUnitSystem):
        return {}
    ours = saved.get("mass_kg")
    return unit_checks.mass_check(
        solver_kg, float(ours) if isinstance(ours, int | float) else None
    )


def _has(log: str, marks: tuple[str, ...]) -> bool:
    lowered = log.lower()
    return any(mark.lower() in lowered for mark in marks)


def _error_text(log: str) -> str:
    """오류 · 치명 블록만 모은다 — 표식이 보인 줄부터 빈 줄까지.

    **머리말은 보지 않는다.** 거기에는 늘 라이선스 이름이 적혀 있다.
    """
    found: list[str] = []
    keeping = False
    for line in log.splitlines():
        if any(mark.lower() in line.lower() for mark in _ERROR_MARKS):
            keeping = True
        elif keeping and not line.strip():
            keeping = False
        if keeping:
            found.append(line)
    return "\n".join(found)


def _diagnose(log: str, return_code: int, artifacts: list[ArtifactSpec]) -> StageFailure:
    """왜 결과가 없나. **라이선스를 따로 가른다** — 그것은 워커 수나 라이선스 서버의 일이다."""
    tail = "\n".join(line for line in log.splitlines()[-40:] if line.strip())
    if _has(_error_text(log), _LICENSE_MARKS):
        return StageFailure(
            "license",
            "솔버가 라이선스를 받지 못했습니다. "
            "동시에 도는 작업 수와 라이선스 서버를 확인하세요.",
            details={"return_code": return_code, "tail": tail},
        )
    return StageFailure(
        "solver_failed",
        f"솔버가 결과를 내지 못했습니다(종료 코드 {return_code}). 솔버 로그를 확인하세요.",
        details={"return_code": return_code, "tail": tail, "artifacts": len(artifacts)},
    )


def _elapsed(log: str) -> float | None:
    """`solve.out` 의 경과 시간 — 끝 머리의 「Elapsed Time (sec) =」. 못 찾으면 None — 없는
    값을 0 으로 적지 않는다.

    2025 R2 는 그 앞에 「Elapsed time spent obtaining a license : 1.2 seconds」 같은 나눔 줄을
    먼저 적는다 — 처음 줄을 집으면 라이선스 받는 시간이 솔버 시간이 된다(실측: 19 s 가 1.2 s,
    다물체 98 s 가 1.6 s). 끝 머리가 없으면 나눔 줄이 아닌 처음 줄을 본다."""
    lines = [line for line in log.splitlines() if "ELAPSED TIME" in line.upper()]
    banner = [line for line in lines if "ELAPSED TIME (SEC)" in line.upper()]
    others = [line for line in lines if "SPENT" not in line.upper()]
    for line in banner[-1:] or others:
        for token in line.replace("=", " ").split():
            try:
                return float(token)
            except ValueError:
                continue
    return None
