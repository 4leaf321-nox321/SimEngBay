"""Exudyn 어댑터 — 기구 덱(`mechanism.json`)을 Exudyn 모델로 짓고 푼다(ADR 0017).

**Exudyn 을 부르는 곳은 이 파일 하나다.** 판마다 API 이름이 바뀐다(1.14 에서 풀이 설정
`solutionSettings` → `solution`) — 판을 올릴 때 고칠 자리가 여기 하나면, 덱 · 이력 ·
결과는 그대로다. 판은 `exudyn==1.14.6` 으로 고정했다(`requirements-multibody.txt`, 사용자
결정). 워커는 그 판일 때만 `exudyn` 을 집는다(`PINNED` — `worker.solvers_for`).

## 왜 자식 프로세스에서 도나

단계 실행기(`app.core.run`)가 이 모듈을 **또 한 번 자식으로** 띄운다(`run_child` —
`python … assemble|solve <작업 폴더>`). 네이티브 확장이 죽어도(세그폴트) 단계는 살아
까닭을 적고, 자식 환경에 `OPENBLAS_NUM_THREADS=1` 을 심는다(`CHILD_ENV` — 안 주면 같은
진자에 CPU 2.5 s, 주면 0.2 s, 설계 초안 2.7). 결과는 파일로만 주고받는다
(`.exudyn-<할 일>.json`) — 종료 코드를 믿지 않는다.

## 대응(설계 초안 2.4, 픽스처 셋으로 실측)

- 바디: `CreateRigidBody` — 처음 자리 = 무게중심, 회전 없음, 관성은 **무게중심 기준
  텐서를 부호 그대로**(비대각 -∫, 뒤집으면 비대칭 회전체의 모멘트가 63 % 어긋난다).
- 조인트: base · action 에 `MarkerBodyRigid` 를 **좌표계 축으로 직접** 세운다 — 편의
  함수(`CreateRevoluteJoint`)는 축만 받고 x · y 를 스스로 고른다(축 Z 면 조인트 x =
  전역 -Y, 실측). 그러면 반력 성분이 돌아 나온다. 객체는 모두 `ObjectJointGeneric`
  이다 — 회전 `[1,1,1,1,1,0]`, 미끄럼 `[1,1,0,1,1,1]`(Z 자유), 구동이 걸린 회전 `[1]*6`
  + `offsetUserFunction` 으로 각을 준다(각속도 구동은 배율 표를 해석적으로 적분 —
  `deck.angle_integral`; Exudyn 의 `offsetUserFunction_t` 는 아직 없다).
- 반력: `ForceLocal` · `TorqueLocal` 은 **base(marker 0)에 걸리는 힘, marker 0 틀
  성분**이다(실측: 매단 막대, 중력 -Y 에서 Exudyn 값이 -mg) → 부호를 바꿔 action 쪽으로
  낸다(CompCore ADR 0014 의 12 — base 에 붙어 도는 조인트 좌표계 성분). 구동 토크 =
  -`TorqueLocal.z`.
- 과구속: 조립 뒤 `ComputeSystemDegreeOfFreedom` → 중복 구속이 **있을 때만**
  `EigenDense` + `ignoreSingularJacobian`(늘 켜면 진짜로 모순된 조인트까지 「풀린」 것처럼
  지나간다 — 풀이 뒤 구속 잔차를 추출이 잰다, `checks.residual`).
- 적분: generalized-α, **ρ∞ = 0.8 고정**(`SPECTRAL_RADIUS` — 코드 상수, 사용자 결정).
  ρ∞ = 1 이면 과구속 크랭크의 토크가 17 배로 튄다(설계 초안 5.3). 간격은 고정이다
  (`adaptiveStep` 끔 — 재현성).
"""

from __future__ import annotations

import json
import math
import re
import subprocess
import sys
import time
from importlib import import_module
from pathlib import Path
from typing import Any

from app.core.multibody import deck as deck_io
from app.core.multibody import histories as history_io
from app.core.multibody.read import GROUND
from app.core.stages import StageFailure

#: 고정한 판 — 워커는 이 판일 때만 `exudyn` 을 집는다(`worker.solvers_for`).
PINNED = "1.14.6"
#: generalized-α 의 ρ∞ — 결과를 바꾸는 값이라 코드 상수다(ADR 0017 결정 3).
SPECTRAL_RADIUS = 0.8
#: 자식 환경 — 선형대수 스레드를 하나로(워커 묶음이 코어를 나눠 쓴다, ADR 0012).
CHILD_ENV = {"OPENBLAS_NUM_THREADS": "1", "OMP_NUM_THREADS": "1"}
#: 조인트 종류 → Generic 의 묶는 축 [x y z rx ry rz](조인트 좌표계).
AXES = {
    "revolute": [1, 1, 1, 1, 1, 0],
    "translational": [1, 1, 0, 1, 1, 1],
}
DRIVEN_AXES = [1, 1, 1, 1, 1, 1]
#: 걸음 결과가 출력 시각에 떨어졌나 볼 때의 허용(걸음의 비율).
TIME_TOLERANCE = 1e-6

_BOOTSTRAP = (
    "import sys; sys.path.insert(0, {backend!r}); "
    "from app.core.multibody.exudyn_adapter import main; sys.exit(main(sys.argv[1:]))"
)
#: 저장소의 backend 폴더 — 자식이 `app` 을 찾을 자리.
BACKEND_DIR = Path(__file__).resolve().parents[3]


def _exudyn(name: str = "exudyn") -> Any:
    """Exudyn 의 모듈 — **이 파일만** 부른다(`tests/architecture/test_boundaries.py`).

    `Any` 로 쓴다: 휠의 타입 스텁이 런타임과 다르고(1.14.6 의 `HT` 스텁에 칸 이름 생성자가
    없다) 깔리지 않은 CI 의 mypy 는 스텁을 못 본다 — 어느 쪽이든 같은 답이게 한다."""
    return import_module(name)


def version() -> str:
    return str(_exudyn().__version__)


# --- 짓기 -------------------------------------------------------------------------


class _Built:
    """지은 모델 — Exudyn 객체 번호와 우리 이름의 짝."""

    def __init__(self) -> None:
        self.mbs: Any = None
        self.bodies: list[int] = []
        """덱 차례의 바디 객체 번호."""
        self.joints: list[int] = []
        """덱 차례의 조인트 객체 번호."""
        self.names: dict[int, str] = {}
        """객체 번호 → 사람의 이름(「조인트 「…」」 · 「파트 「…」」) — 오류 문장을 바꾼다."""
        self.sensors: dict[str, int] = {}


def _tensor(six: list[float]) -> list[list[float]]:
    ixx, iyy, izz, ixy, iyz, ixz = (float(one) for one in six)
    return [[ixx, ixy, ixz], [ixy, iyy, iyz], [ixz, iyz, izz]]


def _columns(axes: list[list[float]]) -> list[list[float]]:
    """좌표계 축 셋(전역 성분) → 회전 행렬(열이 x · y · z)."""
    x, y, z = axes
    return [[x[0], y[0], z[0]], [x[1], y[1], z[1]], [x[2], y[2], z[2]]]


def _build(deck: dict[str, Any], *, sensors: bool) -> _Built:
    exu = _exudyn()
    kit = _exudyn("exudyn.utilities")

    built = _Built()
    container = exu.SystemContainer()
    mbs = container.AddSystem()
    built.mbs = mbs
    # 컨테이너를 붙들어 둔다 — 놓으면 시스템이 함께 사라진다.
    mbs.variables["container"] = container
    ground = mbs.AddObject(kit.ObjectGround())
    gravity = (deck.get("gravity") or {}).get("vector") or [0.0, 0.0, 0.0]
    places: dict[str, tuple[int, list[float]]] = {GROUND: (ground, [0.0, 0.0, 0.0])}
    for body in deck["bodies"]:
        center = [float(one) for one in body["center"]]
        made = mbs.CreateRigidBody(
            inertia=kit.RigidBodyInertia(
                mass=float(body["mass"]),
                inertiaTensor=_tensor(body["inertia"]),
                com=[0.0, 0.0, 0.0],
                inertiaTensorAtCOM=True,
            ),
            referencePosition=center,
            gravity=[float(one) for one in gravity],
        )
        number = int(made)
        built.bodies.append(number)
        built.names[number] = f"파트 「{body['name']}」"
        places[body["name"]] = (number, center)

    drivers = {one["name"]: one for one in deck["drivers"]}
    for joint in deck["joints"]:
        rotation = _columns(joint["axes"])
        origin = [float(one) for one in joint["origin"]]
        markers = []
        for side in (joint["base"], joint["action"]):
            number, center = places[side]
            # 마커의 틀 = 좌표계 축(바디는 회전 없이 시작하므로 바디 틀 = 전역 틀) — Generic 의
            # `rotationMarker0/1` 은 1.12.244 부터 버려질 칸이라 마커의 localHT 로 준다.
            markers.append(
                mbs.AddMarker(
                    kit.MarkerBodyRigid(
                        bodyNumber=number,
                        localHT=exu.HT().Set(
                            rotation=rotation,
                            translation=[origin[k] - center[k] for k in range(3)],
                        ),
                    )
                )
            )
        driver = drivers.get(joint["driver"]) if joint.get("driver") else None
        options: dict[str, Any] = {
            "markerNumbers": markers,
            "constrainedAxes": DRIVEN_AXES if driver else AXES[joint["kind"]],
        }
        if driver is not None:
            options["offsetUserFunction"] = _offset(driver)
        number = int(mbs.AddObject(kit.ObjectJointGeneric(**options)))
        built.joints.append(number)
        built.names[number] = f"조인트 「{joint['name']}」"

    if sensors:
        kinds = {
            "position": exu.OutputVariableType.Position,
            "velocity": exu.OutputVariableType.Velocity,
            "acceleration": exu.OutputVariableType.Acceleration,
            "angular_velocity": exu.OutputVariableType.AngularVelocity,
            "angular_acceleration": exu.OutputVariableType.AngularAcceleration,
            "rotation": exu.OutputVariableType.RotationMatrix,
        }
        for index, number in enumerate(built.bodies):
            for key, kind in kinds.items():
                built.sensors[f"body.{index}.{key}"] = mbs.AddSensor(
                    kit.SensorBody(
                        bodyNumber=number,
                        outputVariableType=kind,
                        storeInternal=True,
                        writeToFile=False,
                    )
                )
        for index, number in enumerate(built.joints):
            for key, kind in (
                ("force", exu.OutputVariableType.ForceLocal),
                ("moment", exu.OutputVariableType.TorqueLocal),
            ):
                built.sensors[f"joint.{index}.{key}"] = mbs.AddSensor(
                    kit.SensorObject(
                        objectNumber=number,
                        outputVariableType=kind,
                        storeInternal=True,
                        writeToFile=False,
                    )
                )
        names = {one["name"]: index for index, one in enumerate(deck["bodies"])}
        for index, history in enumerate(deck["histories"]):
            place = history.get("at") if history["kind"] == "body_motion" else None
            if not place:
                continue
            number, center = places[history["target"]]
            local = [float(place["origin"][k]) - center[k] for k in range(3)]
            assert history["target"] in names
            for key, kind in (
                ("position", exu.OutputVariableType.Position),
                ("velocity", exu.OutputVariableType.Velocity),
                ("acceleration", exu.OutputVariableType.Acceleration),
            ):
                built.sensors[f"point.{index}.{key}"] = mbs.AddSensor(
                    kit.SensorBody(
                        bodyNumber=number,
                        localPosition=local,
                        outputVariableType=kind,
                        storeInternal=True,
                        writeToFile=False,
                    )
                )
    try:
        mbs.Assemble()
    except Exception as failure:  # Exudyn 은 RuntimeError 하나로 던진다
        raise StageFailure(
            "mechanism_invalid", f"기구를 조립하지 못했습니다: {_named(str(failure), built)}"
        ) from None
    return built


def _offset(driver: dict[str, Any]) -> Any:
    """구동 조인트의 어긋남 — Z 둘레 각만 준다(각속도 구동의 적분)."""

    def offset(mbs: Any, t: float, item: int, parameters: Any) -> list[float]:
        return [0.0, 0.0, 0.0, 0.0, 0.0, deck_io.angle_integral(driver, t)]

    return offset


def _named(message: str, built: _Built) -> str:
    """Exudyn 이 번호로 가리킨 객체(「object 7」)를 우리 이름으로 바꾼다(설계 초안 2.6)."""

    def swap(found: re.Match[str]) -> str:
        number = int(found.group(1))
        return built.names.get(number, found.group(0))

    text = re.sub(
        r"\bobject(?:\s+number)?\s*[:#]?\s*(\d+)", swap, message, flags=re.IGNORECASE
    )
    return " ".join(text.split())[:600]


def _freedom(built: _Built) -> dict[str, int]:
    found = built.mbs.ComputeSystemDegreeOfFreedom()
    return {
        "dof": int(found["degreeOfFreedom"]),
        "redundant": int(found["redundantConstraints"]),
        "constraints": int(found["nAE"]),
        "coordinates": int(found["nODE2"]),
    }


# --- 할 일 ------------------------------------------------------------------------


def assemble(deck: dict[str, Any]) -> dict[str, Any]:
    """조립만 — 자유도 · 중복 구속 수(모델링 단계의 요약)."""
    built = _build(deck, sensors=False)
    return {"solver": "exudyn", "solver_version": version(), **_freedom(built)}


def solve(
    deck: dict[str, Any], *, spectral_radius: float = SPECTRAL_RADIUS
) -> tuple[dict[str, Any], dict[str, Any]]:
    """풀고 (이력, meta) 를 낸다 — 이력은 `histories` 의 열쇠 · SI · 우리 부호다.

    `spectral_radius` 는 **시험만** 바꾼다(음성 대조 ρ∞ = 1 — 판정이 실패해야 한다). 작업은 늘
    `SPECTRAL_RADIUS` 다."""
    import numpy as np

    exu = _exudyn()
    built = _build(deck, sensors=True)
    freedom = _freedom(built)
    plan = deck["time"]
    settings = exu.SimulationSettings()
    settings.timeIntegration.endTime = float(plan["end"])
    settings.timeIntegration.numberOfSteps = int(plan["steps"])
    settings.timeIntegration.adaptiveStep = False
    settings.timeIntegration.verboseMode = 0
    settings.timeIntegration.generalizedAlpha.spectralRadius = spectral_radius
    settings.timeIntegration.newton.useModifiedNewton = False
    settings.solution.file.write = False
    # 걸음마다 적는다 — 출력 시각은 걸음 끝에서 골라낸다(`deck.time_plan`). **주기를
    # 걸음보다 짧게 두지 않는다**: Exudyn 은 적을 시각에 맞춰 걸음을 줄인다(실측 1.14.6 —
    # 주기가 ½ 걸음이면 걸음이 두 배가 됐다). 주기 = 걸음이면 걸음 수가 덱 그대로다.
    settings.solution.sensors.writePeriod = float(plan["step"])
    settings.parallel.numberOfThreads = 1
    if freedom["redundant"] > 0:
        settings.linearSolver.solverType = exu.LinearSolverType.EigenDense
        settings.linearSolver.ignoreSingularJacobian = True
    try:
        done = built.mbs.SolveDynamic(settings)
    except Exception as failure:  # Exudyn 은 RuntimeError 하나로 던진다
        raise StageFailure(
            "solver_failed",
            f"Exudyn 이 풀다 멈췄습니다: {_named(str(failure), built)} — 최대 시간 간격을 "
            "줄이거나 구동 · 조인트를 확인하세요.",
        ) from None
    if not done:
        raise StageFailure(
            "solver_failed",
            "Exudyn 이 끝까지 풀지 못했습니다 — 최대 시간 간격을 줄이거나 구동 · 조인트를 "
            "확인하세요.",
        )

    every = deck_io.times(deck)
    per = int(plan["per_output"])
    raw: dict[str, Any] = {
        key: np.asarray(built.mbs.GetSensorStoredData(number), dtype=float)
        for key, number in built.sensors.items()
    }
    first = next(iter(raw.values()))
    steps_taken = first.shape[0] - 1
    wanted = [index * per for index in range(len(every))]
    if steps_taken != int(plan["steps"]) or any(
        abs(first[row, 0] - at) > TIME_TOLERANCE * float(plan["step"])
        for row, at in zip(wanted, every, strict=True)
    ):
        raise StageFailure(
            "internal",
            f"Exudyn 의 기록 시각이 출력 시각과 맞지 않습니다(기록 {first.shape[0]}줄, 걸음 "
            f"{plan['steps']}).",
        )
    picked = {key: value[wanted, 1:] for key, value in raw.items()}

    out: dict[str, Any] = {"time": np.asarray(every)}
    for key, value in picked.items():
        if key.startswith("joint."):
            # Exudyn 은 base 쪽 힘이다 — action 쪽으로 부호를 바꾼다(머리말).
            out[key] = -value
        else:
            out[key] = value
    for index, joint in enumerate(deck["joints"]):
        if not joint.get("driver"):
            continue
        driver = next(one for one in deck["drivers"] if one["name"] == joint["driver"])
        number = deck["drivers"].index(driver)
        moment = out[f"joint.{index}.moment"]
        out[f"driver.{number}.effort"] = moment[:, 2].copy()
        # 회전 조인트 자체는 Z 로 버티지 않는다 — 그 성분은 구동 토크로만 낸다.
        moment[:, 2] = 0.0
    meta = {
        "solver": "exudyn",
        "solver_version": version(),
        "spectral_radius": spectral_radius,
        "steps": steps_taken,
        "step_s": float(plan["step"]),
        **freedom,
    }
    return out, meta


# --- 자식 프로세스 -----------------------------------------------------------------


def status_path(workdir: Path, task: str) -> Path:
    return workdir / f".exudyn-{task}.json"


def main(argv: list[str] | None = None) -> int:
    """`python … assemble|solve <작업 폴더>` — 결과는 `.exudyn-<할 일>.json` 에 쓴다."""
    args = list(sys.argv[1:] if argv is None else argv)
    task, workdir = args[0], Path(args[1])
    target = status_path(workdir, task)
    target.unlink(missing_ok=True)
    started = time.monotonic()
    try:
        deck = deck_io.load(workdir)
        if task == "assemble":
            payload: dict[str, Any] = assemble(deck)
        elif task == "solve":
            arrays, meta = solve(deck)
            history_io.write(workdir / history_io.HISTORIES_NAME, arrays, meta)
            payload = dict(meta)
        else:
            raise StageFailure("internal", f"모르는 할 일입니다: {task}")
    except StageFailure as failure:
        target.write_text(
            json.dumps(
                {"ok": False, "code": failure.code, "message": failure.message},
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        return 1
    except Exception as failure:  # 코어의 버그 — 트레이스백을 남긴다
        import traceback

        target.write_text(
            json.dumps(
                {
                    "ok": False,
                    "code": "internal",
                    "message": f"{type(failure).__name__}: {failure}",
                    "traceback": traceback.format_exc(),
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        return 2
    payload["seconds"] = round(time.monotonic() - started, 3)
    target.write_text(
        json.dumps({"ok": True, **payload}, ensure_ascii=False), encoding="utf-8"
    )
    return 0


def run_child(task: str, workdir: Path, *, timeout_seconds: int) -> dict[str, Any]:
    """이 모듈을 자식으로 띄워 `task` 를 시킨다 — 결과 파일을 읽어 돌려주고, 실패는
    `StageFailure` 로 던진다. 네이티브가 죽으면(신호) 솔버 실패다."""
    import os

    env = {**os.environ, **CHILD_ENV}
    target = status_path(workdir, task)
    target.unlink(missing_ok=True)
    try:
        finished = subprocess.run(
            [
                sys.executable,
                "-X",
                "utf8",
                "-c",
                _BOOTSTRAP.format(backend=str(BACKEND_DIR)),
                task,
                str(workdir),
            ],
            cwd=str(workdir),
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout_seconds,
            check=False,
        )
    except subprocess.TimeoutExpired:
        raise StageFailure(
            "timeout", f"Exudyn 이 {math.ceil(timeout_seconds / 60)}분 안에 끝나지 않았습니다."
        ) from None
    if not target.is_file():
        tail = " ".join((finished.stderr or "").split()[-40:])
        if finished.returncode < 0:
            raise StageFailure(
                "solver_failed",
                f"Exudyn 이 신호 {-finished.returncode} 로 죽었습니다"
                f"{f' — {tail}' if tail else ''}.",
            )
        if "No module named 'exudyn'" in (finished.stderr or ""):
            raise StageFailure(
                "internal",
                "이 워커에 Exudyn 이 없습니다 — requirements-multibody.txt 를 까세요"
                f"(판 {PINNED}).",
            )
        raise StageFailure(
            "internal",
            f"Exudyn 자식이 결과를 남기지 않았습니다(종료 코드 {finished.returncode})"
            f"{f' — {tail}' if tail else ''}.",
        )
    loaded: dict[str, Any] = json.loads(target.read_text(encoding="utf-8"))
    if not loaded.get("ok"):
        raise StageFailure(
            loaded.get("code") or "internal",
            loaded.get("message") or "Exudyn 자식이 까닭을 남기지 않았습니다.",
        )
    loaded.pop("ok", None)
    return loaded


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
