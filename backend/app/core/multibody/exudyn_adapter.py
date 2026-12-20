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
  텐서를 부호 그대로**(비대각 -∫, 뒤집으면 비대칭 회전체의 모멘트가 63 % 어긋난다). 처음
  속도(덱의 `velocity`)는 `initialVelocity` 로 주고, 처음 속도 줄이 있을 때만
  `projectInitialVelocities` 로 조인트에 맞춘다(최소 운동 에너지 투영 — M-4 설계 1.3).
- 조인트: base · action 에 `MarkerBodyRigid` 를 **좌표계 축으로 직접** 세운다 — 편의
  함수(`CreateRevoluteJoint`)는 축만 받고 x · y 를 스스로 고른다(축 Z 면 조인트 x =
  전역 -Y, 실측). 그러면 반력 성분이 돌아 나온다. 객체는 모두 `ObjectJointGeneric` 이고
  묶음은 `AXES` 다. 회전 구동은 그 조인트의 Z 회전을 묶고 `offsetUserFunction` 으로 각을
  준다. **미끄럼 구동은 z' 한 성분만 묶는 Generic 을 따로 둔다**(`[0,0,1,0,0,0]`, offset
  `[0, 0, s, 0, 0, 0]`) — 한 객체에 `[1]*6` 으로 묶으면 이동 offset 이 전역 벡터라(1.14.6
  실측) base 가 돌 때 base 가 받는 모멘트에서 (p1 - p0) x F 가 빠진다(도는 팔의 구동 토크
  31 %). 구동의 자리는 배율 표의 닫힌 꼴이다(`deck.drive`). Exudyn 의 `offsetUserFunction_t`
  는 아직 없어(주면 처음 점검 · 투영이 꺼진다) 주지 않는다 — 구동은 정지에서 출발한다.
- 반력: `ForceLocal` · `TorqueLocal` 은 **base(marker 0)에 걸리는 힘**이다(실측: 매단 막대,
  중력 -Y 에서 Exudyn 값이 -mg) → 부호를 바꿔 action 쪽으로 낸다. 틀 · 점은 묶음마다 다르다
  (1.14.6 실측, M-4 설계 1.2) — `[1,1,0,1,1,1]`(미끄럼, 원통 + 회전 구동)이면 `ForceLocal` 이
  action 쪽 틀(J1)이라 base 쪽 틀(J0)로 돌리고, 미끄럼 축이 풀린 묶음이면 `TorqueLocal` 이
  base 쪽 점 p0 둘레라 **action 쪽 점 p1 둘레로 옮긴다**(CompCore 에 청한 Q1, `_to_contract`).
  구동 토크 = 조인트 Z 모멘트, 구동 힘 = 따로 둔 z' 구속의 Z 힘.
- 힘 요소: 스프링 `ObjectConnectorSpringDamper`(두 끝 = 좌표계 원점, `force = -예하중` —
  Exudyn 은 당김이 +, 계약은 밀어냄이 +), 부싱 `ObjectConnectorRigidBodySpringDamper`(틀 =
  좌표계, marker 0 = base). Exudyn 의 부싱 감쇠는 A0ᵀ(v1 - v0) 라 base 가 돌면 굳은 채 같이
  돌아도 끌린다(실측 15.9 %) — **base 가 바닥이 아니면** 사용자 함수로 base 틀의 변형 빠르기
  Δv - ω0 x Δp 에 건다(사용자 결정 U1, 파이썬 콜백이라 그 작업만 느려진다).
- 바디 외력 · 외부 토크: `LoadForceVector` · `LoadTorqueVector`(`bodyFixed=False` — 방향이
  공간에 고정, 거는 점은 파트를 따라 움직인다), 배율 표는 사용자 함수.
- 과구속: 조립 뒤 `ComputeSystemDegreeOfFreedom` → 중복 구속이 **있을 때만**
  `EigenDense` + `ignoreSingularJacobian`(늘 켜면 진짜로 모순된 조인트까지 「풀린」 것처럼
  지나간다 — 풀이 뒤 구속 잔차를 추출이 잰다, `checks.residual`).
- 적분: generalized-α, **ρ∞ = 0.8 고정**(`SPECTRAL_RADIUS` — 코드 상수, 사용자 결정).
  ρ∞ = 1 이면 과구속 크랭크의 토크가 17 배로 튄다(설계 초안 5.3). 간격은 고정이다
  (`adaptiveStep` 끔 — 재현성).

판(1.14.6)을 올리면 위 실측이 바뀔 수 있다 — 시험의 음성 대조(`UNDO` 의 고침을 하나씩 끈
풀이가 판정을 넘어야 한다)가 먼저 깨진다(`tests/multibody/test_mechanism_items.py`).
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
#: 조인트 종류 → Generic 의 묶는 축 [x y z rx ry rz](조인트 좌표계). 원통 = Z 이동 · Z 회전
#: 자유. 회전 구동은 rz 를, 미끄럼 구동은 따로 둔 구속(`SLIDE_AXES`)이 z 를 묶는다.
AXES = {
    "fixed": [1, 1, 1, 1, 1, 1],
    "revolute": [1, 1, 1, 1, 1, 0],
    "translational": [1, 1, 0, 1, 1, 1],
    "cylindrical": [1, 1, 0, 1, 1, 0],
    "spherical": [1, 1, 1, 0, 0, 0],
}
SLIDE_AXES = [0, 0, 1, 0, 0, 0]
#: `ForceLocal` 이 action 쪽 틀(J1)로 나오는 묶음(1.14.6 실측 — 미끄럼만 풀림).
J1_FORCE = [1, 1, 0, 1, 1, 1]
#: 음성 대조로 끌 수 있는 고침 — **시험만** 쓴다(`solve(…, undo=…)`). 판을 올려 실측이
#: 바뀌면 고침을 끈 풀이가 판정을 넘지 못해 먼저 드러난다(M-4 설계 5.3).
UNDO = frozenset(
    {
        "frames",  # 반력의 틀 · 모멘트 점 고침(`_to_contract`)
        "split_slide",  # 미끄럼 구동을 따로 둔 z' 구속 대신 조인트 객체에 [1]*6 으로
        "preload_sign",  # 스프링 force = +예하중(Exudyn 의 당김 + 그대로)
        "fixed_direction",  # 바디 외력이 파트를 따라 돈다(bodyFixed=True)
        "objective_bushing",  # 부싱 감쇠를 Exudyn 내장(A0ᵀ(v1 - v0)) 그대로
    }
)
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
        self.patterns: list[list[int]] = []
        """덱 차례의 조인트 묶음(구동 축까지) — 반력의 틀 · 점 고침이 본다."""
        self.slides: dict[int, int] = {}
        """조인트 차례 → 미끄럼 구동의 z' 구속 객체 번호."""
        self.elements: list[int] = []
        """덱 차례의 힘 요소 객체 번호."""
        self.loads: list[int] = []
        """덱 차례의 바디 외력 번호."""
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


def _build(
    deck: dict[str, Any], *, sensors: bool, undo: frozenset[str] = frozenset()
) -> _Built:
    exu = _exudyn()
    kit = _exudyn("exudyn.utilities")
    import numpy as np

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
        options: dict[str, Any] = {
            "inertia": kit.RigidBodyInertia(
                mass=float(body["mass"]),
                inertiaTensor=_tensor(body["inertia"]),
                com=[0.0, 0.0, 0.0],
                inertiaTensorAtCOM=True,
            ),
            "referencePosition": center,
            "gravity": [float(one) for one in gravity],
        }
        velocity = [float(one) for one in body.get("velocity") or [0.0, 0.0, 0.0]]
        if any(velocity):
            options["initialVelocity"] = velocity
        made = mbs.CreateRigidBody(**options)
        number = int(made)
        built.bodies.append(number)
        built.names[number] = f"파트 「{body['name']}」"
        places[body["name"]] = (number, center)

    def rigid(side: str, origin: list[float], axes: list[list[float]]) -> int:
        """그 파트에 좌표계 축 · 원점의 마커 — 바디는 회전 없이 시작하므로 바디 틀 = 전역
        틀(Generic 의 `rotationMarker0/1` 은 1.12.244 부터 버려질 칸이라 마커의 localHT 로
        준다)."""
        number, center = places[side]
        return int(
            mbs.AddMarker(
                kit.MarkerBodyRigid(
                    bodyNumber=number,
                    localHT=exu.HT().Set(
                        rotation=_columns(axes),
                        translation=[float(origin[k]) - center[k] for k in range(3)],
                    ),
                )
            )
        )

    for index, joint in enumerate(deck["joints"]):
        origin = [float(one) for one in joint["origin"]]
        markers = [
            rigid(joint["base"], origin, joint["axes"]),
            rigid(joint["action"], origin, joint["axes"]),
        ]
        mine = deck_io.drivers_of(deck, joint)
        turning = [one for one in mine if deck_io.turns(one)]
        sliding = [one for one in mine if not deck_io.turns(one)]
        pattern = list(AXES[joint["kind"]])
        if turning:
            pattern[5] = 1
        if sliding and "split_slide" in undo:
            pattern[2] = 1
        options = {"markerNumbers": markers, "constrainedAxes": pattern}
        joined = turning + (sliding if "split_slide" in undo else [])
        if joined:
            options["offsetUserFunction"] = _offset(
                joined, joint, places[joint["base"]][0] if joint["base"] != GROUND else None
            )
        number = int(mbs.AddObject(kit.ObjectJointGeneric(**options)))
        built.joints.append(number)
        built.patterns.append(pattern)
        built.names[number] = f"조인트 「{joint['name']}」"
        if sliding and "split_slide" not in undo:
            # 미끄럼 구동 — z' 한 성분만 묶는 Generic 을 따로 둔다(머리말). 이동이 하나라도
            # 풀린 Generic 의 offset 은 조인트 틀 성분이라 [0, 0, s] 다(1.14.6 실측).
            slide = int(
                mbs.AddObject(
                    kit.ObjectJointGeneric(
                        markerNumbers=markers,
                        constrainedAxes=SLIDE_AXES,
                        offsetUserFunction=_slide_offset(sliding[0]),
                    )
                )
            )
            built.slides[index] = slide
            built.names[slide] = f"구동 「{sliding[0]['name']}」"

    for element in deck.get("force_elements") or []:
        if element["kind"] == "spring_damper":
            ends = []
            for side, point in (
                (element["base"], element["base_point"]),
                (element["action"], element["action_point"]),
            ):
                number, center = places[side]
                ends.append(
                    mbs.AddMarker(
                        kit.MarkerBodyPosition(
                            bodyNumber=number,
                            localPosition=[float(point[k]) - center[k] for k in range(3)],
                        )
                    )
                )
            preload = float(element.get("preload") or 0.0)
            number = int(
                mbs.AddObject(
                    kit.ObjectConnectorSpringDamper(
                        markerNumbers=ends,
                        referenceLength=float(element["free_length"]),
                        stiffness=float(element["stiffness"]),
                        damping=float(element.get("damping") or 0.0),
                        # Exudyn 의 force 는 > 0 이 당김 — 계약의 예하중은 > 0 이 밀어냄.
                        force=preload if "preload_sign" in undo else -preload,
                    )
                )
            )
        else:
            origin = [float(one) for one in element["origin"]]
            stiffness = [*element["stiffness"], *element["rotational_stiffness"]]
            damping = [*element["damping"], *element["rotational_damping"]]
            options = {
                "markerNumbers": [
                    rigid(element["base"], origin, element["axes"]),
                    rigid(element["action"], origin, element["axes"]),
                ],
                "stiffness": np.diag([float(one) for one in stiffness]),
                "damping": np.diag([float(one) for one in damping]),
            }
            if element["base"] != GROUND and "objective_bushing" not in undo:
                options["springForceTorqueUserFunction"] = _objective(
                    places[element["base"]][0], element["axes"]
                )
            number = int(mbs.AddObject(kit.ObjectConnectorRigidBodySpringDamper(**options)))
        built.elements.append(number)
        built.names[number] = f"힘 요소 「{element['name']}」"

    for load in deck.get("body_loads") or []:
        number, center = places[load["body"]]
        marker = mbs.AddMarker(
            kit.MarkerBodyRigid(
                bodyNumber=number,
                localPosition=[float(load["origin"][k]) - center[k] for k in range(3)],
            )
        )
        kind = kit.LoadForceVector if load["kind"] == "force" else kit.LoadTorqueVector
        built.loads.append(
            int(
                mbs.AddLoad(
                    kind(
                        markerNumber=marker,
                        loadVector=[float(one) for one in load["vector"]],
                        # 거짓 = 방향이 공간에 고정(계약 — 따라 돌지 않는 힘).
                        bodyFixed="fixed_direction" in undo,
                        loadVectorUserFunction=_scaled(load),
                    )
                )
            )
        )

    if sensors:
        _sensors(deck, built, places, exu, kit)
    try:
        mbs.Assemble()
    except Exception as failure:  # Exudyn 은 RuntimeError 하나로 던진다
        raise StageFailure(
            "mechanism_invalid", f"기구를 조립하지 못했습니다: {_named(str(failure), built)}"
        ) from None
    return built


def _sensors(
    deck: dict[str, Any],
    built: _Built,
    places: dict[str, tuple[int, list[float]]],
    exu: Any,
    kit: Any,
) -> None:
    """걸음마다 남길 값 — 이력 파일의 열쇠 그대로(`histories` 머리말)."""
    mbs = built.mbs
    kind = exu.OutputVariableType

    def body(name: str, number: int, output: Any, **extra: Any) -> None:
        built.sensors[name] = mbs.AddSensor(
            kit.SensorBody(
                bodyNumber=number,
                outputVariableType=output,
                storeInternal=True,
                writeToFile=False,
                **extra,
            )
        )

    def item(name: str, number: int, output: Any) -> None:
        built.sensors[name] = mbs.AddSensor(
            kit.SensorObject(
                objectNumber=number,
                outputVariableType=output,
                storeInternal=True,
                writeToFile=False,
            )
        )

    motions = {
        "position": kind.Position,
        "velocity": kind.Velocity,
        "acceleration": kind.Acceleration,
        "angular_velocity": kind.AngularVelocity,
        "angular_acceleration": kind.AngularAcceleration,
        "rotation": kind.RotationMatrix,
    }
    for index, number in enumerate(built.bodies):
        for key, output in motions.items():
            body(f"body.{index}.{key}", number, output)
    for index, number in enumerate(built.joints):
        item(f"joint.{index}.force", number, kind.ForceLocal)
        item(f"joint.{index}.moment", number, kind.TorqueLocal)
    for index, number in built.slides.items():
        item(f"slide.{index}.force", number, kind.ForceLocal)
    for index, (number, element) in enumerate(
        zip(built.elements, deck.get("force_elements") or [], strict=True)
    ):
        outputs = (
            (
                ("force", kind.ForceLocal),
                ("length", kind.Distance),
                ("displacement", kind.Displacement),
                ("velocity", kind.Velocity),
            )
            if element["kind"] == "spring_damper"
            else (
                ("force", kind.ForceLocal),
                ("moment", kind.TorqueLocal),
                ("displacement", kind.DisplacementLocal),
                ("rotation", kind.Rotation),
                ("velocity", kind.VelocityLocal),
                ("angular_velocity", kind.AngularVelocityLocal),
            )
        )
        for key, output in outputs:
            item(f"element.{index}.{key}", number, output)
    for index, number in enumerate(built.loads):
        built.sensors[f"load.{index}.vector"] = mbs.AddSensor(
            kit.SensorLoad(loadNumber=number, storeInternal=True, writeToFile=False)
        )
    names = {one["name"]: index for index, one in enumerate(deck["bodies"])}
    for index, history in enumerate(deck["histories"]):
        place = history.get("at") if history["kind"] == "body_motion" else None
        if not place:
            continue
        number, center = places[history["target"]]
        local = [float(place["origin"][k]) - center[k] for k in range(3)]
        assert history["target"] in names
        for key in ("position", "velocity", "acceleration"):
            body(f"point.{index}.{key}", number, motions[key], localPosition=local)


def _offset(joined: list[dict[str, Any]], joint: dict[str, Any], base: int | None) -> Any:
    """구동 조인트의 어긋남 — 회전 구동은 Z 둘레 각(offset 5, J0 축 둘레). 미끄럼 구동을 이
    객체에 넣는 것은 음성 대조뿐이다(`UNDO` 의 split_slide): 이동 셋이 다 묶인 Generic 의
    offset 은 전역 벡터라 base 의 지금 회전으로 z' 를 돌려 준다."""
    import numpy as np

    exu = _exudyn()
    axis = np.asarray(_columns(joint["axes"]), dtype=float)[:, 2]

    def offset(mbs: Any, t: float, item: int, parameters: Any) -> list[float]:
        out = [0.0] * 6
        for driver in joined:
            place = deck_io.drive(driver, t)[0]
            if deck_io.turns(driver):
                out[5] = place
                continue
            now = axis
            if base is not None:
                turn = np.asarray(
                    mbs.GetObjectOutputBody(
                        base,
                        exu.OutputVariableType.RotationMatrix,
                        [0.0, 0.0, 0.0],
                        exu.ConfigurationType.Current,
                    )
                ).reshape(3, 3)
                now = turn @ axis
            out[0], out[1], out[2] = (float(place * one) for one in now)
        return out

    return offset


def _slide_offset(driver: dict[str, Any]) -> Any:
    """따로 둔 z' 구속의 어긋남 — 조인트 틀 성분 [0, 0, s(t)]."""

    def offset(mbs: Any, t: float, item: int, parameters: Any) -> list[float]:
        return [0.0, 0.0, deck_io.drive(driver, t)[0], 0.0, 0.0, 0.0]

    return offset


def _objective(base: int, axes: list[list[float]]) -> Any:
    """부싱의 객관 감쇠 — 병진 감쇠를 base 틀에서 본 변형 빠르기 Δv - ω0 x Δp 에 건다
    (ω0 = base 각속도의 부싱 틀 성분). 회전 감쇠는 이미 상대 각속도라 그대로다."""
    import numpy as np

    exu = _exudyn()
    frame = np.asarray(_columns(axes), dtype=float)

    def force(
        mbs: Any,
        t: float,
        item: int,
        displacement: Any,
        rotation: Any,
        velocity: Any,
        angular_velocity: Any,
        stiffness: Any,
        damping: Any,
        rotation_j0: Any,
        rotation_j1: Any,
        offset: Any,
    ) -> list[float]:
        spin = frame.T @ np.asarray(
            mbs.GetObjectOutputBody(
                base,
                exu.OutputVariableType.AngularVelocityLocal,
                [0.0, 0.0, 0.0],
                exu.ConfigurationType.Current,
            )
        )
        rate = np.asarray(velocity) - np.cross(spin, np.asarray(displacement))
        out = np.asarray(stiffness) @ np.concatenate([displacement, rotation]) + np.asarray(
            damping
        ) @ np.concatenate([rate, angular_velocity])
        return [float(one) for one in out]

    return force


def _scaled(load: dict[str, Any]) -> Any:
    """바디 외력의 그 시각 벡터 — 덱의 벡터 x 배율."""
    vector = [float(one) for one in load["vector"]]
    table = load.get("table") or []

    def now(mbs: Any, t: float, given: Any) -> list[float]:
        scale = deck_io.factor(table, t)
        return [one * scale for one in vector]

    return now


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
    deck: dict[str, Any],
    *,
    spectral_radius: float = SPECTRAL_RADIUS,
    undo: frozenset[str] = frozenset(),
) -> tuple[dict[str, Any], dict[str, Any]]:
    """풀고 (이력, meta) 를 낸다 — 이력은 `histories` 의 열쇠 · SI · 우리 부호다.

    `spectral_radius` · `undo` 는 **시험만** 바꾼다(음성 대조 — ρ∞ = 1 이나 고침을 끈 풀이는
    판정이 실패해야 한다, `UNDO`). 작업은 늘 `SPECTRAL_RADIUS` 에 고침을 다 켠다."""
    import numpy as np

    unknown = set(undo) - UNDO
    if unknown:  # pragma: no cover - 시험의 오타
        raise ValueError(f"모르는 음성 대조입니다: {sorted(unknown)}")
    exu = _exudyn()
    built = _build(deck, sensors=True, undo=undo)
    freedom = _freedom(built)
    plan = deck["time"]
    settings = exu.SimulationSettings()
    settings.timeIntegration.endTime = float(plan["end"])
    settings.timeIntegration.numberOfSteps = int(plan["steps"])
    settings.timeIntegration.adaptiveStep = False
    settings.timeIntegration.verboseMode = 0
    settings.timeIntegration.generalizedAlpha.spectralRadius = spectral_radius
    settings.timeIntegration.newton.useModifiedNewton = False
    project = bool((deck.get("initial") or {}).get("project"))
    if project:
        # 처음 속도를 속도 구속 위로 최소 운동 에너지 투영(자리는 그대로, M-4 설계 1.3) —
        # 처음 속도 줄이 있을 때만 켠다(없으면 판 1 과 같은 풀이).
        settings.timeIntegration.generalizedAlpha.projectInitialVelocities = True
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
        # 한 값짜리(스프링의 당김 · 길이)는 (M,) 로 편다.
        found = value[:, 0] if value.shape[1] == 1 else value
        if key.startswith(("joint.", "slide.")):
            # Exudyn 은 base 쪽 힘이다 — action 쪽으로 부호를 바꾼다(머리말).
            out[key] = -found
        else:
            out[key] = found
    if "frames" not in undo:
        _to_contract(deck, built, out)
    for index, joint in enumerate(deck["joints"]):
        for driver in deck_io.drivers_of(deck, joint):
            number = deck_io.driver_index(deck, driver["name"])
            if deck_io.turns(driver):
                moment = out[f"joint.{index}.moment"]
                out[f"driver.{number}.effort"] = moment[:, 2].copy()
                # 조인트 자체는 Z 로 버티지 않는다 — 그 성분은 구동 토크로만 낸다.
                moment[:, 2] = 0.0
            elif f"slide.{index}.force" in out:
                out[f"driver.{number}.effort"] = out[f"slide.{index}.force"][:, 2].copy()
            else:  # 음성 대조(split_slide) — 조인트가 Z 힘을 진다
                force = out[f"joint.{index}.force"]
                out[f"driver.{number}.effort"] = force[:, 2].copy()
                force[:, 2] = 0.0
    meta = {
        "solver": "exudyn",
        "solver_version": version(),
        "spectral_radius": spectral_radius,
        "steps": steps_taken,
        "step_s": float(plan["step"]),
        **freedom,
    }
    if project:
        meta.update(_initial_flags(built))
    return out, meta


def _to_contract(deck: dict[str, Any], built: _Built, out: dict[str, Any]) -> None:
    """반력을 계약 꼴로 — base 에 붙은 조인트 틀(J0) 성분, 모멘트는 action 쪽 조인트 점 p1
    둘레(M-4 설계 1.2, 1.14.6 실측).

    - 묶음이 `[1,1,0,1,1,1]`(미끄럼만 풀림)이면 `ForceLocal` 이 J1 성분이다 → F_J0 = A0ᵀA1 F
      (A = 바디 회전 x 좌표계 축). 미끄럼이 묶이지 않아 두 틀이 같으면 바뀌지 않는다.
    - 미끄럼 축이 풀린 묶음이면 `TorqueLocal` 이 base 쪽 점 p0 둘레다 → M_p1 = M_p0 -
      (p1 - p0) x F(J0 성분). 회전 · 고정 · 구면은 p0 = p1 이라 그대로다. Z 성분(구동 토크)은
      두 고침 모두에 바뀌지 않는다((p1 - p0) 가 Z 축을 따른다)."""
    import numpy as np

    from app.core.multibody import checks as mechanism_checks

    for index, joint in enumerate(deck["joints"]):
        pattern = built.patterns[index]
        if pattern[2] == 1:
            continue
        frame = np.asarray(joint["axes"], dtype=float).T  # 열이 x · y · z(전역)
        origin = np.asarray(joint["origin"], dtype=float)
        base_at, base_turn, base_center = mechanism_checks.pose(deck, out, joint["base"])
        act_at, act_turn, act_center = mechanism_checks.pose(deck, out, joint["action"])
        a0 = base_turn @ frame
        a1 = act_turn @ frame
        force = out[f"joint.{index}.force"]
        if pattern == J1_FORCE:
            force = np.einsum("nji,njk,nk->ni", a0, a1, force)
            out[f"joint.{index}.force"] = force
        apart = (act_at + act_turn @ (origin - act_center)) - (
            base_at + base_turn @ (origin - base_center)
        )
        gap = np.einsum("nji,nj->ni", a0, apart)  # (p1 - p0) 의 J0 성분
        out[f"joint.{index}.moment"] = out[f"joint.{index}.moment"] - np.cross(gap, force)


def _initial_flags(built: _Built) -> dict[str, Any]:
    """투영 여부 · 처음 구속 잔차 — 1.14.6 은 `mbs.sys["dynamicSolver"].output` 에 있다."""
    found = built.mbs.sys["dynamicSolver"].output
    return {
        "initial_velocities_projected": bool(found.initialVelocitiesProjected),
        "initial_residual_velocity": float(found.initialConstraintsResidualVelocity),
        "initial_residual_position": float(found.initialConstraintsResidualPosition),
    }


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
