"""Mechanical 대조 어댑터(ADR 0017 의 M-5) — 기구 덱을 Ansys Mechanical 「과도 구조 해석 +
강체 + 조인트(MPC184)」 로 짓고(모델링) MAPDL 로 푼다(솔브). 셈 · 대응은 `ansys_map` 에 있다
(Ansys 없이 시험한다) — 여기는 Ansys 를 부르는 쪽만이다.

## 길

- **모델링**(Ansys 워커 · PyMechanical 임베디드): 점 파일 → 덱(`build.make_deck` — Exudyn 과
  같은 `mechanism.json`) → 짓는 계획(`ansys_map.plan` — 중복 구속이면 풀 성분을 고르고, 못
  고르면 Mechanical 을 띄우기 전에 멈춘다) → 형상 · 바디 짝짓기(`bodies.match_bodies`) →
  강체 · 조인트(좌표계는 늘 우리 축, `ReferenceCoordinateSystem` — 고정은 모두 묶은
  General) · 구동(회전 · 미끄럼의 자리 · 빠르기 · 가속도 시간 표, 원통은 DOF 를 고른다) ·
  바디 외력 · 외부 토크(Remote Force · Moment, 전역 성분 표) · 스프링-댐퍼(Spring, 두 끝은
  원격 점 — 예하중은 Length 나 Load) · 부싱(Bushing 워크시트, 부싱 틀) · 중력 · 해석
  설정(걸음 = 덱 간격, 자동 간격 끔, 결과 N 점) · 명령 조각(HHT-α) → `WriteInputFile` →
  입력 파일 확인(`check_input` — 조인트 종류 · 구동의 `dj` · 하중의 원격 점 · 스프링 · 부싱의
  실수 상수 · 처음 속도) · 고치기(`patch` — 점 파일의 질량 · 관성 · 무게중심, 투영한 처음
  속도 `ic`, POST26 내보내기) → `model.dat` · `ansys_map.json`.
- **솔브**: MAPDL 배치(`-smp -np 1`) → 로그로 HHT-α · 걸음 수 · 파트 질량 확인 → POST26 CSV →
  `histories.npz`(Exudyn 과 같은 꼴 · 같은 부호). 추출은 두 솔버가 같다(`extract`).

Mechanical 짓기와 MAPDL 풀기는 각자 라이선스를 잡는다 — 워커가 한 번에 작업 하나만 돈다
(구조 해석과 같다). MAPDL 은 한 코어로 푼다 — 다물체는 자유도가 수십이라 코어를 늘려도 빨라지지
않고(걸음마다의 고정 비용이다), 공유 메모리(`-smp`)면 결과 파일이 하나다.
"""

from __future__ import annotations

import json
import logging
import math
from pathlib import Path
from typing import Any

from app.core import units
from app.core.bodies import match_bodies
from app.core.mechanical.build import (
    _body_records,
    _check_input_complete,
    _clear_automatic_contacts,
    _close,
    _global,
    _guard_solver_units,
    _import_geometry,
    _is_sheet,
    _start_app,
    _translated,
    _use_unit_system,
)
from app.core.multibody import ansys_map
from app.core.multibody import checks as mechanism_checks
from app.core.multibody import deck as deck_io
from app.core.multibody import histories as history_io
from app.core.multibody.build import TOPOLOGY_NAME, make_deck, model_summary
from app.core.multibody.exudyn_adapter import SPECTRAL_RADIUS
from app.core.solve import mapdl
from app.core.spec import MultibodySpec
from app.core.stages import ArtifactSpec, StageFailure, StageResult

logger = logging.getLogger(__name__)

#: Mechanical 세션의 단위계 — 형상이 mm 다(`ansys_map.MM`). 점 파일의 내보내기 계와 상관없다
#: (덱은 SI 이고, 입력 파일에 쓰는 값은 이 계로 옮긴다).
SYSTEM = units.MM_N_TONNE
DAT_NAME = "model.dat"
#: 좌표계를 세운 뒤 되읽은 축이 이만큼 어긋나면 멈춘다.
AXIS_TOLERANCE = 1e-6


# --- 모델링 ---------------------------------------------------------------------------


def build(
    spec: MultibodySpec, workdir: Path, *, input_name: str = "input.step", version: int = 252
) -> StageResult:
    """점 파일 → 덱 → Mechanical 모델 → 고친 `model.dat` · 대응(`ansys_map.json`).

    Mechanical 대조가 아직 받지 않는 종류(`read.ANSYS_GROUPS` 밖)는 덱을 쓰기 전에 멈춘다
    (`make_deck` — 작업 만들기 · DOE 가져오기가 먼저 막으니 뒤 받침이다)."""
    made = make_deck(workdir, solver="ansys")
    drawn = ansys_map.plan(made)
    step = workdir / input_name
    if not step.is_file() or step.stat().st_size == 0:
        raise StageFailure("geometry_import", f"입력 형상이 없습니다: {input_name}")
    payload = json.loads((workdir / TOPOLOGY_NAME).read_text(encoding="utf-8"))
    freedom = mechanism_checks.freedom(made)
    dat = workdir / DAT_NAME
    artifacts = [ArtifactSpec("mechanism", workdir / deck_io.DECK_NAME)]

    app = _start_app(version)
    try:
        analysis, volumes = _model(app, made, drawn, payload, step)
        try:
            analysis.WriteInputFile(str(dat))
        except Exception as failure:  # pragma: no cover - Ansys 없이는 안 돈다
            raise _translated(
                failure, "solver_failed", "솔버 입력 파일을 쓰지 못했습니다"
            ) from failure
        mechdb = workdir / "model.mechdb"
        try:
            app.save_as(str(mechdb), overwrite=True)
            artifacts.append(ArtifactSpec("mechdb", mechdb))
        except Exception:  # pragma: no cover - 저장 실패가 모델링을 망치지는 않는다(UNC 실측)
            logger.warning("mechdb 저장 실패 — 모델은 그대로 씁니다", exc_info=True)
    finally:
        _close(app)

    if not dat.is_file():
        raise StageFailure("solver_failed", "솔버 입력 파일이 만들어지지 않았습니다.")
    _check_input_complete(dat)
    found = ansys_map.read_input(dat.read_bytes())
    ansys_map.check_input(found, drawn, made)
    rows, warnings = ansys_map.mass_check(drawn, found, volumes)
    dat.write_bytes(ansys_map.patch(found, drawn, made))
    record = ansys_map.map_record(
        drawn, found, freedom=freedom, mass_rows=rows, warnings=warnings
    )
    ansys_map.write_map(workdir, record)
    artifacts.append(ArtifactSpec("dat", dat))

    released = record["released"]
    summary: dict[str, Any] = {
        **model_summary(made),
        **freedom,
        "solver": "ansys",
        "ansys_version": version,
    }
    if released:
        summary["released"] = " · ".join(
            f"{name} {' · '.join(found_)}" for name, found_ in released.items()
        )
    if warnings:
        summary["geometry_warning"] = warnings
    tail = f" · 중복 구속 {freedom['redundant']}(풀어 지음)" if freedom["redundant"] else ""
    return StageResult(
        artifacts=artifacts,
        summary=summary,
        detail=(
            f"파트 {summary['bodies']} · 조인트 {summary['joints']} · 자유도"
            f" {freedom['dof']}{tail}"
        ),
    )


def _model(
    app: Any,
    deck: dict[str, Any],
    drawn: ansys_map.Plan,
    payload: dict[str, Any],
    step: Path,
) -> tuple[Any, dict[str, tuple[float, float | None]]]:
    """Mechanical 모델 — (과도 해석, 파트 → (Mechanical 부피, 점 파일 부피) mm³)."""
    enums = _global("Ansys").Mechanical.DataModel.Enums
    _use_unit_system(app, SYSTEM)
    imported = _import_geometry(app, step)
    solids = []
    for body in imported:
        if _is_sheet(body):
            body.Suppressed = True
        else:
            solids.append(body)
    records = _body_records(solids, SYSTEM)
    names = {one["name"] for one in deck["bodies"]}
    wanted = [
        one
        for one in payload.get("bodies") or []
        if isinstance(one, dict) and one.get("name") in names
    ]
    matched = match_bodies({"bodies": wanted}, records)
    missing = sorted(names - set(matched.bodies))
    if matched.failures or missing:
        raise StageFailure(
            "mechanism_invalid",
            "형상의 바디를 점 파일의 파트와 짝짓지 못했습니다: "
            + " · ".join(matched.failures or missing),
            details={"failures": matched.failures, "missing": missing},
        )
    used = set(matched.bodies.values())
    for index, body in enumerate(solids):
        if index not in used:
            body.Suppressed = True
    by_name: dict[str, Any] = {}
    volumes: dict[str, tuple[float, float | None]] = {}
    given = {one["name"]: one for one in wanted}
    for plan_body in drawn.bodies:
        index = matched.bodies[plan_body.name]
        body = solids[index]
        try:
            body.StiffnessBehavior = enums.StiffnessBehavior.Rigid
            # 입력 파일에 「Elements for Body n 'SEB_B1'」 로 적힌다 — 한글 이름은
            # 깨진다(실측).
            body.Name = plan_body.tag
        except Exception as failure:  # pragma: no cover - Ansys 없이는 안 돈다
            raise _translated(
                failure, "internal", f"파트 「{plan_body.name}」 을 강체로 두지 못했습니다"
            ) from failure
        by_name[plan_body.name] = body
        volume = given[plan_body.name].get("volume")
        volumes[plan_body.name] = (
            records[index].volume,
            float(volume) if isinstance(volume, int | float) and volume > 0 else None,
        )

    analysis = app.Model.AddTransientStructuralAnalysis()
    analysis.Name = "SimEngBay multibody"
    if app.Model.Connections is None:  # pragma: no cover - 형상에 따라 없을 수 있다
        app.Model.AddConnections()
    # 자동 접촉은 다물체에서 뜻이 없다 — 파트는 조인트로만 잇는다(접촉은 받지 않는다).
    _clear_automatic_contacts(app)
    joints: dict[str, Any] = {}
    for joint in drawn.joints:
        joints[joint.name] = _joint(app, joint, by_name)
    for driver in drawn.drivers:
        _driver(analysis, driver, joints[driver.joint])
    for load in drawn.loads:
        _body_load(app, analysis, load, by_name[load.body])
    for spring in drawn.springs:
        _spring(app, spring, by_name)
    for bushing in drawn.bushings:
        _bushing(app, bushing, by_name)
    vector = (deck.get("gravity") or {}).get("vector")
    axis = ansys_map.gravity_axis(vector)
    if axis is not None:
        gravity = analysis.AddEarthGravity()
        gravity.Direction = getattr(enums.GravityOrientationType, axis)
    _settings(analysis, deck)
    snippet = analysis.AddCommandSnippet()
    snippet.Name = "SimEngBay multibody"
    snippet.AppendText(ansys_map.solution_commands(deck))
    _guard_solver_units(analysis, SYSTEM)
    try:
        app.Model.Mesh.GenerateMesh()
    except Exception as failure:  # pragma: no cover - Ansys 없이는 안 돈다
        raise _translated(
            failure, "internal", "강체 모델의 메시를 만들지 못했습니다"
        ) from failure
    return analysis, volumes


def _joint(app: Any, plan: ansys_map.JointPlan, bodies: dict[str, Any]) -> Any:
    """조인트 하나 — 종류 · 풀린 성분 · 좌표계(우리 축) · 붙는 면 · APDL 이름."""
    enums = _global("Ansys").Mechanical.DataModel.Enums
    try:
        joint = app.Model.Connections.AddJoint()
        joint.Name = plan.name
        # action 이 바닥이면 base 를 Mobile 로 짓는다(두 끝은 `ansys_map.patch` 가 바꾼다).
        mobile = plan.base if plan.flipped else plan.action
        grounded = plan.flipped or deck_io.is_ground(plan.base)
        joint.ConnectionType = (
            enums.JointScopingType.BodyToGround
            if grounded
            else enums.JointScopingType.BodyToBody
        )
        joint.Type = getattr(enums.JointType, plan.mechanical)
        if plan.mechanical == "General":
            free = enums.FixedOrFree
            joint.TranslationX = free.Free if plan.free_translations[0] else free.Fixed
            joint.TranslationY = free.Free if plan.free_translations[1] else free.Fixed
            joint.TranslationZ = free.Free if plan.free_translations[2] else free.Fixed
            joint.Rotations = getattr(enums.JointRotationDOFType, plan.rotations)
        # 강체라 면은 어느 것이든 같은 강체에 붙는다 — 조인트 자리에 가장 가까운 면 하나.
        joint.MobileLocation = _face_near(app, bodies[mobile], plan.origin_mm)
        if not grounded:
            joint.ReferenceLocation = _face_near(app, bodies[plan.base], plan.origin_mm)
        joint.ReferenceCoordinateSystem = _frame(app, plan.name, plan.origin_mm, plan.axes)
        # 입력 파일에 「SEB_J1 = 요소 번호」 로 적힌다 — 이름 대신 이것으로 요소를 찾는다.
        joint.JointElementAPDLName = plan.tag
    except StageFailure:
        raise
    except Exception as failure:  # pragma: no cover - Ansys 없이는 안 돈다
        raise _translated(
            failure, "internal", f"조인트 「{plan.name}」({plan.mechanical})를 짓지 못했습니다"
        ) from failure
    return joint


def _face_near(app: Any, body: Any, origin_mm: ansys_map.Vec) -> Any:
    selection_type = _global("Ansys").ACT.Interfaces.Common.SelectionTypeEnum
    faces = list(body.GetGeoBody().Faces)
    best = min(
        faces, key=lambda face: math.dist([float(one) for one in face.Centroid], origin_mm)
    )
    info = app.ExtAPI.SelectionManager.CreateSelectionInfo(selection_type.GeometryEntities)
    info.Ids = [int(best.Id)]
    return info


def _frame(
    app: Any,
    owner: str,
    origin_mm: ansys_map.Vec,
    frame_axes: tuple[ansys_map.Vec, ansys_map.Vec, ansys_map.Vec],
) -> Any:
    """조인트 · 부싱 좌표계 — 원점 · 회전 변환(Z → Y → X, `ansys_map.transformations`)을 넣고
    **되읽어 본다**(틀린 좌표계는 반력 성분을 딴 축으로 낸다)."""
    enums = _global("Ansys").Mechanical.DataModel.Enums
    quantity = _global("Quantity")
    cs = app.Model.CoordinateSystems.AddCoordinateSystem()
    cs.Name = f"SimEngBay {owner}"
    for name, value in zip(("OriginX", "OriginY", "OriginZ"), origin_mm, strict=True):
        setattr(cs, name, quantity(f"{value:.15g} [mm]"))
    axes = {
        "X": enums.CoordinateSystemAxisType.PositiveXAxis,
        "Y": enums.CoordinateSystemAxisType.PositiveYAxis,
        "Z": enums.CoordinateSystemAxisType.PositiveZAxis,
    }
    for index, (axis, angle) in enumerate(ansys_map.transformations(frame_axes), start=1):
        cs.AddTransformation(enums.TransformationType.Rotation, axes[axis])
        cs.SetTransformationValue(index, angle)
    for name, wanted in zip(("XAxis", "YAxis", "ZAxis"), frame_axes, strict=True):
        got = [float(one) for one in getattr(cs, name)]
        if math.dist(got, wanted) > AXIS_TOLERANCE:
            raise StageFailure(
                "internal",
                f"「{owner}」 의 좌표계 {name} 이 {got} 입니다({list(wanted)} 로 세웠습니다).",
            )
    return cs


def _driver(analysis: Any, plan: ansys_map.DriverPlan, joint: Any) -> None:
    """구동 — 조인트의 Z 회전(각 · 각속도 · 각가속도) · z' 이동(변위 · 속도 · 가속도)을 시간
    표로(덱의 배율 표 x 크기, 세션 단위). 원통은 DOF 를 RotationZ · ZDisplacement 로 고른다 —
    고르지 않으면 Mechanical 이 `dj` 줄을 쓰지 않는다(실측, 입력 파일 확인이 잡는다)."""
    enums = _global("Ansys").Mechanical.DataModel.Enums
    quantity = _global("Quantity")
    try:
        load = analysis.AddJointLoad()
        load.Name = plan.name
        load.Joint = joint
        load.JointConditionType = getattr(enums.JointConditionType, plan.condition)
        if plan.dof:
            load.DOF = getattr(enums.KinematicDOF, plan.dof)
        load.Magnitude.Inputs[0].DiscreteValues = [
            quantity(f"{time_s:.15g} [sec]") for time_s, _ in plan.table
        ]
        load.Magnitude.Output.DiscreteValues = [
            quantity(f"{value:.15g} [{plan.unit}]") for _, value in plan.table
        ]
    except Exception as failure:  # pragma: no cover - Ansys 없이는 안 돈다
        raise _translated(
            failure, "internal", f"구동 「{plan.name}」 을 걸지 못했습니다"
        ) from failure


def _body_load(app: Any, analysis: Any, plan: ansys_map.LoadPlan, body: Any) -> None:
    """바디 외력(Remote Force) · 외부 토크(Moment) — 파트 전체에 걸고 성분은 전역 표로.
    Remote Force 는 거는 점을 좌표로 준다(원격 점이 강체의 질량 절점에 강체로 이어져 파트와
    함께 움직인다). 따라 돌지 않게 `FollowerLoad` 를 끈다 — 성분으로 정의한 하중은 켜도 입력
    파일이 같았다(실측: 원격 점 절점의 `f` 는 전역 방향 그대로다)."""
    enums = _global("Ansys").Mechanical.DataModel.Enums
    quantity = _global("Quantity")
    selection_type = _global("Ansys").ACT.Interfaces.Common.SelectionTypeEnum
    unit = ansys_map.LOAD_UNITS[plan.kind]
    try:
        load = analysis.AddRemoteForce() if plan.kind == "force" else analysis.AddMoment()
        # 입력 파일에 「Remote Point Used by "SEB_L1"」 로 적힌다 — 한글 이름은 깨진다(실측).
        load.Name = plan.tag
        whole = app.ExtAPI.SelectionManager.CreateSelectionInfo(
            selection_type.GeometryEntities
        )
        whole.Ids = [int(body.GetGeoBody().Id)]
        load.Location = whole
        load.DefineBy = enums.LoadDefineBy.Components
        if plan.kind == "force":
            load.FollowerLoad = False
            for name, value in zip(
                ("XCoordinate", "YCoordinate", "ZCoordinate"), plan.origin_mm, strict=True
            ):
                setattr(load, name, quantity(f"{value:.15g} [mm]"))
        times = [quantity(f"{time_s:.15g} [sec]") for time_s in plan.times]
        for axis, name in enumerate(("XComponent", "YComponent", "ZComponent")):
            component = getattr(load, name)
            component.Inputs[0].DiscreteValues = times
            component.Output.DiscreteValues = [
                quantity(f"{values[axis]:.15g} [{unit}]") for values in plan.values
            ]
    except Exception as failure:  # pragma: no cover - Ansys 없이는 안 돈다
        raise _translated(
            failure, "internal", f"하중 「{plan.name}」 을 걸지 못했습니다"
        ) from failure


def _spring(app: Any, plan: ansys_map.SpringPlan, bodies: dict[str, Any]) -> None:
    """스프링-댐퍼 — Mechanical Spring(세로, 선형). 두 끝은 덱의 두 끝 점(좌표로 준다 — 붙는
    면은 파트를 고르는 데만 쓴다, 강체라 원격 점이 질량 절점에 강체로 이어진다). 바닥 쪽은
    Reference 다. 예하중은 강성이 있으면 자유 길이(Length)로, 없으면 힘(Load)으로 준다
    (`ansys_map.spring_plan`)."""
    enums = _global("Ansys").Mechanical.DataModel.Enums
    quantity = _global("Quantity")
    try:
        spring = app.Model.Connections.AddSpring()
        # 원격 점에 「Remote Point Used by "SEB_F1"」 로 적힌다 — 한글 이름은 깨진다(실측).
        spring.Name = plan.tag.upper()
        grounded = deck_io.is_ground(plan.reference)
        spring.Scope = (
            enums.SpringScopingType.BodyToGround
            if grounded
            else enums.SpringScopingType.BodyToBody
        )
        if not grounded:
            spring.ReferenceScopeLocation = _face_near(
                app, bodies[plan.reference], plan.reference_mm
            )
        spring.MobileScopeLocation = _face_near(app, bodies[plan.mobile], plan.mobile_mm)
        for side, spot in (("Reference", plan.reference_mm), ("Mobile", plan.mobile_mm)):
            for axis, value in zip("XYZ", spot, strict=True):
                setattr(spring, f"{side}{axis}Coordinate", quantity(f"{value:.15g} [mm]"))
        spring.LongitudinalStiffness = quantity(f"{plan.stiffness:.15g} [N mm^-1]")
        spring.LongitudinalDamping = quantity(f"{plan.damping:.15g} [N sec mm^-1]")
        spring.PreloadType = getattr(enums.SpringPreloadType, plan.preload)
        if plan.free_length_mm is not None:
            spring.FreeLength = quantity(f"{plan.free_length_mm:.15g} [mm]")
        if plan.load_n is not None:
            spring.Load = quantity(f"{plan.load_n:.15g} [N]")
        # 입력 파일에 「SEB_F1 = 요소 번호」 로 적힌다.
        spring.SpringElementAPDLName = plan.tag
    except Exception as failure:  # pragma: no cover - Ansys 없이는 안 돈다
        raise _translated(
            failure, "internal", f"스프링 「{plan.name}」 을 짓지 못했습니다"
        ) from failure


def _bushing(app: Any, plan: ansys_map.BushingPlan, bodies: dict[str, Any]) -> None:
    """부싱 — Mechanical Bushing 조인트(좌표계는 덱의 부싱 좌표계, Reference = base). 강성 ·
    감쇠는 워크시트의 대각에 넣는다 — 회전 칸은 세션의 각 단위(도)로 받아(실측) rad 값에
    `PER_DEGREE` 를 곱한다. 입력 파일 확인이 TB,JOIN 의 rad 값을 견준다."""
    enums = _global("Ansys").Mechanical.DataModel.Enums
    try:
        joint = app.Model.Connections.AddJoint()
        joint.Name = plan.name
        grounded = deck_io.is_ground(plan.base)
        joint.ConnectionType = (
            enums.JointScopingType.BodyToGround
            if grounded
            else enums.JointScopingType.BodyToBody
        )
        joint.Type = enums.JointType.Bushing
        joint.MobileLocation = _face_near(app, bodies[plan.action], plan.origin_mm)
        if not grounded:
            joint.ReferenceLocation = _face_near(app, bodies[plan.base], plan.origin_mm)
        joint.ReferenceCoordinateSystem = _frame(app, plan.name, plan.origin_mm, plan.axes)
        joint.JointElementAPDLName = plan.tag
        sheet = joint.BushingWorksheet
        for row, axis in enumerate(("X", "Y", "Z")):
            getattr(sheet, f"SetBushingStiffnessPerUnit{axis}")(row, plan.stiffness[row])
            getattr(sheet, f"SetBushingDampingPerUnit{axis}")(row, plan.damping[row])
            getattr(sheet, f"SetBushingStiffnessPerThetaUnit{axis}")(
                row + 3, plan.stiffness[row + 3] * ansys_map.PER_DEGREE
            )
            getattr(sheet, f"SetBushingDampingPerThetaUnit{axis}")(
                row + 3, plan.damping[row + 3] * ansys_map.PER_DEGREE
            )
    except StageFailure:
        raise
    except Exception as failure:  # pragma: no cover - Ansys 없이는 안 돈다
        raise _translated(
            failure, "internal", f"부싱 「{plan.name}」 을 짓지 못했습니다"
        ) from failure


def _settings(analysis: Any, deck: dict[str, Any]) -> None:
    """해석 설정 — 한 단계, 걸음 = 덱 간격(자동 간격 끔), 결과는 고른 N 점, 큰 변형 · 관성,
    조인트 힘(`outres,misc`)."""
    enums = _global("Ansys").Mechanical.DataModel.Enums
    quantity = _global("Quantity")
    plan = deck["time"]
    settings = analysis.AnalysisSettings
    settings.NumberOfSteps = 1
    settings.StepEndTime = quantity(f"{float(plan['end']):.15g} [sec]")
    settings.AutomaticTimeStepping = enums.AutomaticTimeStepping.Off
    settings.DefineBy = enums.TimeStepDefineByType.Time
    settings.TimeStep = quantity(f"{float(plan['step']):.15g} [sec]")
    settings.StoreResultsAt = enums.TimePointsOptions.EquallySpacedPoints
    settings.StoreResulsAtValue = int(plan["output_count"])  # API 이름의 오타 그대로(실측)
    settings.LargeDeflection = True
    settings.TimeIntegration = True
    settings.GeneralMiscellaneous = True


# --- 솔브 -----------------------------------------------------------------------------


def solve(
    spec: MultibodySpec,
    workdir: Path,
    *,
    version: int = 252,
    root: Path | None = None,
    timeout_seconds: int = 10800,
) -> StageResult:
    """`model.dat` → MAPDL → `histories.npz`."""
    deck = deck_io.load(workdir)
    saved = ansys_map.load_map(workdir)
    dat = workdir / DAT_NAME
    if not dat.is_file():
        raise StageFailure(
            "solver_failed", f"{DAT_NAME} 이 없습니다. 모델링 단계가 남긴 것이 없습니다."
        )
    for old in workdir.glob("seb_*.csv"):
        old.unlink()
    log = mapdl._run_deck(
        workdir,
        dat,
        version=version,
        root=root,
        processes=1,
        timeout_seconds=timeout_seconds,
        output_name=mapdl.OUTPUT_NAME,
        extra=("-smp",),
    )
    artifacts = [ArtifactSpec("solve_out", workdir / mapdl.OUTPUT_NAME)]
    echo = ansys_map.check_integration(log, ansys_map.integration())
    planned = int(deck["time"]["steps"])
    taken = ansys_map.substeps(log)
    if taken != planned:
        raise StageFailure(
            "solver_failed",
            f"MAPDL 이 걸음 {taken}개를 풀었습니다(덱 {planned}). 솔버 로그를 확인하세요.",
            details={"steps": taken, "planned": planned},
        )
    masses = ansys_map.check_masses(log, saved)
    arrays = ansys_map.to_histories(deck, saved, workdir)
    plan = ansys_map.integration()
    meta = {
        "solver": "ansys",
        "solver_version": ansys_map.mapdl_version(log),
        "spectral_radius": SPECTRAL_RADIUS,
        "integration": {
            "method": "HHT-alpha",
            "alpha_f": plan.alpha_f,
            "alpha_m": plan.alpha_m,
            "gamma": plan.gamma,
            "beta": plan.beta,
            "echo": echo,
        },
        "steps": taken,
        "step_s": float(deck["time"]["step"]),
        "dof": saved.get("dof"),
        "redundant": saved.get("redundant"),
        "constraints": saved.get("constraints"),
        "released": saved.get("released") or {},
        "warnings": list(saved.get("warnings") or []),
        "mass_checked": masses,
    }
    if saved.get("projected"):
        # 처음 속도는 모델링이 조인트에 맞게 투영해 `ic` 로 넣었다
        # (`ansys_map.project_velocities`).
        meta["initial_velocities_projected"] = True
    path = history_io.write(workdir / history_io.HISTORIES_NAME, arrays, meta)
    result = workdir / mapdl.RESULT_NAME
    if result.is_file():
        artifacts.append(ArtifactSpec("rst", result))
    artifacts.append(ArtifactSpec("histories", path))
    seconds = mapdl._elapsed(log)
    return StageResult(
        artifacts=artifacts,
        summary={
            "solver_version": meta["solver_version"],
            "steps": taken,
            "spectral_radius": SPECTRAL_RADIUS,
            **({"solver_seconds": seconds} if seconds is not None else {}),
        },
        detail=(
            f"{meta['solver_version'] or 'MAPDL'} · 걸음 {taken}"
            f" · HHT-α ρ∞ {SPECTRAL_RADIUS:g}"
            + (f" · {seconds:.0f} s" if seconds is not None else "")
        ),
    )
