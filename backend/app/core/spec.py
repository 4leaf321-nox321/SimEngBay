"""JobSpec — 해석 작업의 입력. **레시피별로 허용 칸을 제한한다.**

Mechanical 의 모든 기능을 노출하지 않는다. 오케스트레이터(와 사람)가 줄 수 있는 것은 레시피가
받는 칸뿐이고, 그 밖의 것은 여기서 거절된다 — 워커가 집어 들고 나서 모르는 칸 때문에 실패하면
사람은 「왜 실패했나」 를 목록에서 찾아야 한다.

구조 해석 레시피는 넷이다 — `modal` · `static` · `harmonic` · `random`. 솔버도 둘이다
(`ansys` · `calculix`) — 랜덤 진동은 두 솔버가 다르게 푼다(`RandomSpec`). 다섯째 `multibody`
(다물체 동역학, `MultibodySpec`)는 솔버가 따로다(`exudyn` · 대조 `ansys`, ADR 0017) — 지금은
`exudyn` 으로 푼다(M-2). Mechanical 대조는 아직 없다(M-5, `solver_problem`).

## 단위

Mechanical 은 단위계를 여러 개 받지만 **이 스펙은 하나로 못 박는다** — 칸 이름에 단위가 있다
(`youngs_modulus_gpa` · `density_kg_m3` · `element_size_mm`). 이름에 단위가 없으면 값 하나가
1000배 틀려도 아무도 모르고, 그 사실은 고유진동수가 31.6배 어긋난 뒤에야 드러난다.
"""

from __future__ import annotations

from typing import Annotated, Literal, Protocol, Self, get_args

from pydantic import BaseModel, ConfigDict, Field, model_validator

#: 강체 모드 수 — 구속이 없는 3차원 물체는 자유도 6개(이동 3 · 회전 3)가 0 Hz 로 나온다.
RIGID_BODY_MODES = 6


class MaterialSpec(BaseModel):
    """등방성 선형 탄성 물성. 물성 DB 가 붙기 전엔 직접 준다."""

    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=80)
    youngs_modulus_gpa: float = Field(gt=0, le=2000)
    poisson_ratio: float = Field(ge=0, lt=0.5)
    density_kg_m3: float = Field(gt=0, le=30000)


class _HasMaterial(Protocol):
    material: MaterialSpec | None
    material_from: Literal["cad", "spec"]


def _needs_material[S: _HasMaterial](spec: S) -> S:
    """「내 값으로」(`material_from="spec"`)를 골랐으면 그 값이 있어야 한다 — 없으면 무엇으로
    풀지 모른다. CAD 쪽으로 가는 경우는 여기서 못 본다(점 파일은 스펙 밖에 있다) — 작업을 만들
    때 본다."""
    if spec.material_from == "spec" and spec.material is None:
        raise ValueError("물성 출처가 「스펙」 이면 물성(material)이 있어야 합니다.")
    return spec


#: 풀 곳 — `local` 이 이 서버(기본), `ste` 가 STE 클러스터(요청서 2026-11-24 E-1 · E-2).
SolveOn = Literal["local", "ste"]


class _HasSolveOn(Protocol):
    @property
    def solver(self) -> str: ...

    @property
    def solve_on(self) -> str: ...


def _ste_needs_calculix[S: _HasSolveOn](spec: S) -> S:
    """STE 로 보내는 것은 **CalculiX 솔브 하나**다 — Ansys(MAPDL)는 요청서의 범위 밖이다."""
    if spec.solve_on == "ste" and spec.solver != "calculix":
        raise ValueError("STE 에서 풀 수 있는 것은 CalculiX 뿐입니다(solver=calculix).")
    return spec


class MeshSpec(BaseModel):
    model_config = ConfigDict(extra="forbid")

    element_size_mm: float | None = Field(default=None, gt=0)
    """비우면 Mechanical 의 기본 크기. Student 판은 절점 상한이 있어 개발 PC 에서는 크게
    준다."""
    order: Literal["quadratic", "linear"] = "quadratic"
    local_scale: float = Field(default=1.0, gt=0, le=10)
    """CAD 가 적은 **파트 요소 크기 · 면 국부 크기**에 곱하는 배율. 1 이면 CAD 값 그대로다.

    메시 수렴 점검이 쓴다(비례 정련) — 전체 크기만 줄이면 CAD 가 크기를 적은 파트 · 면은
    그대로라 정련이 고르지 않았다. 점검은 수준마다 「새 크기 / 원래 크기」 를 여기 적고,
    모델링이 조건을 읽은 직후 곱한다(`conditions.scaled`). 점 파일은 CAD 가 보낸 그대로 둔다 —
    출처를 따라가야 한다."""


class Constraint(BaseModel):
    """영역 하나에 거는 구속. 영역 이름은 CAD 가 준 `topology.json` 의 것이다(4단계)."""

    model_config = ConfigDict(extra="forbid")

    region: str = Field(min_length=1, max_length=80)
    kind: Literal["fixed"] = "fixed"


class ModalSpec(BaseModel):
    """모달 해석. **구속이 비면 자유-자유** — 앞 6개 모드가 강체(≈0 Hz)로 나온다."""

    model_config = ConfigDict(extra="forbid")

    recipe: Literal["modal"] = "modal"
    solver: Literal["ansys", "calculix"] = "calculix"
    """무엇으로 풀까. **`calculix` 가 기본**이다(2026-10-08 — 그 전에는 `ansys`).

    `calculix` 는 오픈소스 솔버로, **깔린 서버에서 바로 돌고 동시에 여러 점을 푼다**(라이선스
    노드락이 없다). CompCore 시험 규격 20개(가속도 · 모멘트 · 원격 변위까지)가 끝까지 풀린 뒤
    기본으로 바꿨다. 못 거는 조건은 모델링이 **까닭을 달아 거절**한다(`calculix/deck.py` 의
    능력표). `ansys` 는 라이선스가 있는 PC 에서 돈다. 두 솔버의 수는 몇 % 갈리므로 결과에
    **어느 쪽으로 풀었는지 도장**을 찍는다. 칸이 없는 **옛 작업은 Ansys 다**(`solver_of`) —
    기본값을 바꿔도 이미 저장된 작업의 솔버는 바뀌지 않는다(저장한 스펙에는 늘 이 칸이
    있다)."""
    solve_on: SolveOn = "local"
    """**어디서 풀까** — `local`(이 서버, 기본) · `ste`(STE 클러스터, 건 사람 명의 ·
    `calculix/ste.py`). STE 를 골랐는데 못 쓰면 실패로 끝난다 — 로컬로 몰래 풀지 않는다.
    메시 · 덱 · 추출은 어느 쪽이든 이 서버다."""
    material: MaterialSpec | None = None
    """물성 한 벌 — **모든 바디에 같은 것이 붙는다.** 화면은 이 칸을 보내지 않는다: 물성은
    CompCore 가 점 파일에 파트마다 정해 보내고, 한 벌을 조립품 전체에 붙이는 것은 뜻이 없다.
    점 파일 없이 부르는 시험 · 스크립트를 위해 남겨 둔 칸이다. CAD 물성도 이것도 없으면
    작업을 만들 때 거절한다."""
    material_from: Literal["cad", "spec"] = "cad"
    """물성을 어디서 가져오나. `cad` 면 **CAD 가 보낸 것이 먼저**고 없으면 `material` 을 쓴다.

    `spec` 은 「내가 지정한 값으로 풀어라」 다 — CAD 가 보낸 것을 일부러 무시한다(그때는
    `material` 이 있어야 한다). 어느 쪽으로 풀었는지는 모델링 단계 요약에 적힌다(안 적으면
    나중에 결과를 믿을 수 없다)."""
    case: str | None = Field(default=None, min_length=1, max_length=60)
    """CAD 조건이 **해석 케이스로 나뉘었을 때**(판 2) 풀 사슬 — 끝 케이스의 이름이다
    (`app/core/cases.py`). 사슬이 하나면 비워도 된다. 판 1 이면 쓰지 않는다."""
    conditions_from: Literal["cad", "spec"] = "cad"
    """구속 · 접촉을 어디서 가져오나. `cad` 면 **CAD 가 보낸 조건이 먼저**고, 없으면 아래
    `constraints` 를 쓴다. `spec` 은 「내가 고른 영역만 완전 고정으로」 다."""
    mesh: MeshSpec = Field(default_factory=MeshSpec)
    modes: int = Field(default=10, ge=1, le=100)
    """찾을 **탄성** 모드 수. 강체 모드는 여기 세지 않는다 — 실행기가 6개를 더해 찾는다.

    CAD 폴더(DOE)를 가져올 때 **비워 보내면 CAD 가 적은 값**이 들어간다
    (`services._with_cad_modes`) — 10 은 CAD 도 적지 않았을 때다."""
    frequency_range_hz: tuple[float, float] | None = None
    """**찾을 주파수 범위**(Hz, 하한 · 상한). 주면 그 범위 안의 모드만 `modes` 개까지 찾는다 —
    낮은 차수부터 세지 않으므로, 보고 싶은 대역이 모드 수 밖으로 밀려나지 않는다. 비우면 낮은
    차수부터 `modes` 개. **CAD 가 적어 보내면 그것이 먼저다**(`modes.search.mode_search`)."""
    constraints: list[Constraint] = Field(default_factory=list)

    @model_validator(mode="after")
    def _own_material(self) -> Self:
        return _needs_material(self)

    @model_validator(mode="after")
    def _ste_solver(self) -> Self:
        return _ste_needs_calculix(self)

    @model_validator(mode="after")
    def _range_order(self) -> Self:
        span = self.frequency_range_hz
        if span is not None and not 0 <= span[0] < span[1]:
            raise ValueError("찾을 주파수 범위는 0 ≤ 하한 < 상한 이어야 합니다.")
        return self

    @property
    def is_free_free(self) -> bool:
        return not self.constraints

    @property
    def modes_to_find(self) -> int:
        """Mechanical 에 줄 수. 자유-자유면 강체 6개를 얹어야 탄성 모드가 `modes` 개 나온다."""
        return self.modes + (RIGID_BODY_MODES if self.is_free_free else 0)


#: 작업 조건이 쓰는 것 중 워커가 알아야 할 것(`StaticSpec.needs`) — 소성 재료 · 하중 이력(하중
#: 단계 · 시간별 배율 · 적용 단계 · 볼트 단계).
Need = Literal["plastic", "load_history"]


class StaticSpec(BaseModel):
    """정적 해석 — 하중을 걸고 **변형과 응력**을 본다.

    모달과 달리 **하중이 답을 만든다.** 그래서 조건에 하중이 하나도 없으면 풀어도 전부 0 이
    나오는데, 그 그림은 「해석이 됐다」 처럼 보인다 — 모델링이 그때 멈춘다.
    """

    model_config = ConfigDict(extra="forbid")

    recipe: Literal["static"] = "static"
    solver: Literal["ansys", "calculix"] = "calculix"
    """무엇으로 풀까 — `ModalSpec.solver` 참고."""
    solve_on: SolveOn = "local"
    """어디서 풀까 — `ModalSpec.solve_on` 참고."""
    material: MaterialSpec | None = None
    """`ModalSpec.material` 참고."""
    material_from: Literal["cad", "spec"] = "cad"
    case: str | None = Field(default=None, min_length=1, max_length=60)
    """CAD 조건이 **해석 케이스로 나뉘었을 때**(판 2) 풀 사슬 — 끝 케이스의 이름이다
    (`app/core/cases.py`). 사슬이 하나면 비워도 된다. 판 1 이면 쓰지 않는다."""
    conditions_from: Literal["cad", "spec"] = "cad"
    mesh: MeshSpec = Field(default_factory=MeshSpec)
    constraints: list[Constraint] = Field(default_factory=list)
    """사람이 고른 구속. **CAD 조건이 있으면 그것이 먼저다**(`conditions_from`)."""
    large_deflection: bool | None = None
    """변형이 커서 모양이 바뀌면 켠다 — 비선형이라 느리다. **비우면 CAD 가 적은 대로**
    (`analysis.large_deflection`, 없으면 끈다 — `statics.static_plan`). 새 작업 창은 CAD 값을
    미리 채워 늘 적어 보낸다."""
    needs: list[Need] = Field(default_factory=list)
    """이 작업의 조건이 쓰는 **워커가 알아야 할 것**(CompCore ② — 소성 · 하중 이력). 작업을
    만들 때 서버가 점 파일에서 채운다(`services._with_needs`) — 사람이 적지 않는다. 비면
    저장하지 않는다.

    **옛 워커를 크게 실패시키려고 둔다**: 무중단 갱신(B 먼저 그다음 A) 중 새 서버가 만든 소성
    작업을 v0.37.0 워커가 집으면 모르는 조건 칸(재료 모델 · 하중 단계)을 말없이 버리고 탄성으로
    풀어 정상 결과처럼 끝낸다. 이 칸이 있으면 그 워커의 스펙(`extra="forbid"`)이 거절한다."""

    @model_validator(mode="after")
    def _own_material(self) -> Self:
        return _needs_material(self)

    @model_validator(mode="after")
    def _ste_solver(self) -> Self:
        return _ste_needs_calculix(self)


class HarmonicSpec(BaseModel):
    """조화 응답 — **주파수를 훑으며 흔든다.** 모달이 「어디서 떠는가」 라면 이것은 「그 떨림이
    얼마나 크게 나오는가」 다.

    감쇠가 없으면 공진에서 응답이 **끝없이 커진다** — 그래서 감쇠비를 안 주면 거절한다.
    수치가 무한대로 가는 그림은 「해석이 됐다」 처럼 보인다.
    """

    model_config = ConfigDict(extra="forbid")

    recipe: Literal["harmonic"] = "harmonic"
    solver: Literal["ansys", "calculix"] = "calculix"
    """무엇으로 풀까 — `ModalSpec.solver` 참고."""
    solve_on: SolveOn = "local"
    """어디서 풀까 — `ModalSpec.solve_on` 참고."""
    material: MaterialSpec | None = None
    """`ModalSpec.material` 참고."""
    material_from: Literal["cad", "spec"] = "cad"
    case: str | None = Field(default=None, min_length=1, max_length=60)
    """CAD 조건이 **해석 케이스로 나뉘었을 때**(판 2) 풀 사슬 — 끝 케이스의 이름이다
    (`app/core/cases.py`). 사슬이 하나면 비워도 된다. 판 1 이면 쓰지 않는다."""
    conditions_from: Literal["cad", "spec"] = "cad"
    mesh: MeshSpec = Field(default_factory=MeshSpec)
    constraints: list[Constraint] = Field(default_factory=list)
    frequency_range_hz: tuple[float, float] = (0.0, 2000.0)
    """훑을 범위. CAD 조건이 있으면 그것이 먼저다."""
    intervals: int = Field(default=10, ge=1, le=1000)
    """범위를 몇 점으로 나눠 푸나 — 공진 근처를 자세히 보려면 늘린다."""
    modes: int = Field(default=10, ge=1, le=100)
    """모드 중첩에 쓸 모드 수."""
    damping_ratio: float = Field(default=0.02, gt=0, lt=1)
    """임계 감쇠에 대한 비. 강 구조는 0.01 ~ 0.03."""

    @model_validator(mode="after")
    def _own_material(self) -> Self:
        return _needs_material(self)

    @model_validator(mode="after")
    def _ste_solver(self) -> Self:
        return _ste_needs_calculix(self)


class RandomSpec(BaseModel):
    """랜덤 진동 — **가속도 PSD 로 지지부를 흔들어** 응답의 1σ(실효값)를 본다(CompCore
    2026-11-17, 가진 프로파일).

    모드를 풀고, 모드 형상 · 참여계수 · PSD 로 응답을 셈한다(모드 중첩, `random_vibration`).
    가진은 CAD 가 적은 `psd_acceleration` 하중이다 — 스펙에는 PSD 칸이 없다(조화 응답의 하중과
    같은 규칙). 여럿이면 **서로 무관한 가진**으로 더한다. 감쇠가 없으면 공진에서 응답이 끝없이
    커지므로 감쇠비를 안 주면 거절한다.

    **두 솔버가 다르게 푼다**(2026-11-18) — CalculiX 는 모드를 풀고 우리가 PSD 를 셈한다(잔여
    벡터 · 상당응력 1σ 까지, `random_vibration`). Ansys 는 Mechanical 의 Random Vibration 이 푼
    1σ 를 읽는다(`dpf/random.py` — 잔여 벡터 · 상당응력 1σ 는 없다, PSD 방향은 축만).
    """

    model_config = ConfigDict(extra="forbid")

    recipe: Literal["random"] = "random"
    solver: Literal["ansys", "calculix"] = "calculix"
    """무엇으로 풀까 — `ModalSpec.solver` 참고(위 「두 솔버가 다르게 푼다」)."""
    solve_on: SolveOn = "local"
    """어디서 풀까 — `ModalSpec.solve_on` 참고."""
    material: MaterialSpec | None = None
    """`ModalSpec.material` 참고."""
    material_from: Literal["cad", "spec"] = "cad"
    case: str | None = Field(default=None, min_length=1, max_length=60)
    """CAD 조건이 **해석 케이스로 나뉘었을 때**(판 2) 풀 사슬 — 끝 케이스의 이름이다
    (`app/core/cases.py`). 사슬이 하나면 비워도 된다. 판 1 이면 쓰지 않는다."""
    conditions_from: Literal["cad", "spec"] = "cad"
    mesh: MeshSpec = Field(default_factory=MeshSpec)
    constraints: list[Constraint] = Field(default_factory=list)
    frequency_range_hz: tuple[float, float] | None = None
    """**모드를 찾을 범위**(Hz) — 모달의 `frequency_range_hz` 와 같은 뜻이다(CompCore 계약:
    랜덤의 `frequency_range` 는 모달 단계의 범위). 주면 그 안의 모드만 `modes` 개까지 중첩에
    쓴다. **가진 대역은 PSD 표가 정한다** — 이 범위로 PSD 를 자르지 않는다. CAD 가 적어 보내면
    그것이 먼저다(`modes.search`)."""
    modes: int = Field(default=10, ge=1, le=100)
    """모드 중첩에 쓸 모드 수 — 낮은 차수부터(범위를 주면 그 안에서). PSD 대역 위쪽 모드도 정적
    몫을 보탠다."""
    damping_ratio: float = Field(default=0.02, gt=0, lt=1)
    """임계 감쇠에 대한 비(모든 모드). 응답 1σ 는 대략 1/√ζ 로 간다."""

    @model_validator(mode="after")
    def _own_material(self) -> Self:
        return _needs_material(self)

    @model_validator(mode="after")
    def _ste_solver(self) -> Self:
        return _ste_needs_calculix(self)

    @model_validator(mode="after")
    def _range_order(self) -> Self:
        span = self.frequency_range_hz
        if span is not None and not 0 <= span[0] < span[1]:
            raise ValueError("찾을 주파수 범위는 0 ≤ 하한 < 상한 이어야 합니다.")
        return self


class MultibodySpec(BaseModel):
    """다물체 동역학 — 강체 여럿을 조인트로 잇고 구동 · 중력 아래 **시간에 따라 움직인다**
    (CompCore ③, ADR 0017). 결과는 조인트 반력 · 구동 힘·토크 · 바디 운동의 시간 이력이고, 그
    틀(성분의 축)과 시각은 CompCore ADR 0014 의 12 와 맞춘다(풀이 M-2).

    **물성 · 구속 · 메시 칸이 없다** — 질량 · 관성 · 조인트 · 구동이 모두 점 파일에 있으므로
    점 파일이 있어야 한다(`app/core/multibody/read.py`). 판 2 의 다물체 케이스로만 온다.

    **`exudyn` 으로 푼다**(M-2) — 모델링이 기구 덱(`mechanism.json`)을, 솔브가 시간
    이력(`histories.npz`)을, 추출이 `result.json` 을 남긴다(`app/core/multibody/`). `ansys`
    (Mechanical 대조)는 스펙이 받지만 작업 만들기가 「아직」 으로 막는다(`solver_problem`,
    M-5).
    """

    model_config = ConfigDict(extra="forbid")

    recipe: Literal["multibody"] = "multibody"
    solver: Literal["exudyn", "ansys"] = "exudyn"
    """무엇으로 풀까. **`exudyn` 이 기본**이다(오픈소스 다물체 해석기, ADR 0017) — 구조 해석의
    CalculiX 자리다. `ansys` 는 Mechanical 「과도 구조 해석 + 조인트」 로 대조한다(M-5).
    CalculiX 는 조인트 · 구동이 없어 다물체를 풀지 않는다."""
    solve_on: Literal["local"] = "local"
    """이 서버에서만 — STE 로 보내는 것은 CalculiX 솔브 하나다."""
    case: str | None = Field(default=None, min_length=1, max_length=60)
    """풀 케이스의 이름(판 2). 다물체 케이스는 사슬에 들지 않으므로 케이스 하나가 작업 하나다.
    케이스가 하나면 비워도 된다."""


#: 구조 해석 스펙 — 메시 · 물성 · 구속이 있는 넷. 두 솔버(CalculiX · Ansys)의 모델링 · 추출이
#: 받는 것이다(다물체는 단계가 다르다 — ADR 0017).
StructuralSpec = ModalSpec | StaticSpec | HarmonicSpec | RandomSpec

#: 레시피 스펙 하나 — 실행기 · 추출이 받는 것.
AnySpec = StructuralSpec | MultibodySpec

JobSpec = Annotated[AnySpec, Field(discriminator="recipe")]

#: 실행기가 있는 레시피. 여기 없는 것은 API 가 만들기 전에 거절한다.
RUNNABLE_RECIPES: tuple[str, ...] = ("modal", "static", "harmonic", "random", "multibody")
#: 구조 해석 레시피 — 메시 · 물성 · 구속이 있는 것(솔버 `ansys` · `calculix`).
STRUCTURAL_RECIPES: tuple[str, ...] = ("modal", "static", "harmonic", "random")

#: 레시피 이름 → 스펙 모델. **`JobSpec` 의 갈래에서 뽑는다** — 손으로 적으면 하나가 빠진다
#: (`GET /simulations/recipes` 가 조화 응답을 빼고 냈다, 2026-10-20).
SPEC_MODELS: dict[str, type[AnySpec]] = {
    model.model_fields["recipe"].default: model for model in get_args(get_args(JobSpec)[0])
}


class _SpecEnvelope(BaseModel):
    spec: JobSpec


def parse_spec(raw: object) -> AnySpec:
    """dict(JSON) → 스펙. 레시피 판별과 칸 검증을 한 번에 — 오류는 pydantic 의 것 그대로."""
    return _SpecEnvelope.model_validate({"spec": raw}).spec


#: 솔버 칸이 생기기 전(2026-10-02)의 작업이 쓴 솔버.
LEGACY_SOLVER = "ansys"


def parse_stored_spec(raw: object) -> AnySpec:
    """**저장된** 스펙(작업 행 · `spec.json`)을 읽는다 — 솔버 칸이 없으면 옛 작업이라 Ansys 다.

    새 요청은 `parse_spec` 으로 읽어 기본값(CalculiX)을 받는다. 저장된 스펙에 칸이 없는 것은
    솔버 칸이 생기기 전의 작업뿐이고 그때는 Ansys 로 풀었다 — 큐(`claim_next`)도 그렇게 집는다.
    기본값을 바꾼 뒤(2026-10-08) 이것 없이 읽으면 Ansys 워커가 집은 옛 작업을 CalculiX 로
    풀었다(재시도 · 메시 수렴 점검).

    **구조 해석에만 그렇다** — 다물체는 솔버 칸이 생긴 뒤에 왔고 저장할 때 늘 적는다
    (`services._stored_spec`). 칸이 없으면 기본(`exudyn`)으로 읽는다 — Ansys 로 채우면
    Mechanical 대조(아직 없음)로 읽힌다.
    """
    if (
        isinstance(raw, dict)
        and "solver" not in raw
        and raw.get("recipe", "modal") in STRUCTURAL_RECIPES
    ):
        raw = {**raw, "solver": LEGACY_SOLVER}
    return parse_spec(raw)


def choices_of(recipe: str, field: str) -> tuple[str, ...]:
    """그 레시피의 스펙이 그 칸(`solver` · `solve_on`)에 받는 글자들 — 모르는 레시피 ·
    칸이면 빈 것."""
    model = SPEC_MODELS.get(recipe)
    if model is None or field not in model.model_fields:
        return ()
    return tuple(str(one) for one in get_args(model.model_fields[field].annotation))


def solvers_of(recipe: str) -> tuple[str, ...]:
    """그 레시피의 스펙이 받는 솔버 이름(`solver` 칸의 글자들) — 모르는 레시피면 빈 것."""
    return choices_of(recipe, "solver")


#: 레시피 · 솔버 짝 중 스펙은 받지만 **아직 풀 길이 없는 것** — 까닭(작업 만들기 ·
#: DOE 가져오기가 막는다). Mechanical 로 다물체를 대조하는 길은 M-5 다(ADR 0017).
NOT_YET: dict[tuple[str, str], str] = {
    ("multibody", "ansys"): (
        "\u2018ansys\u2019(Mechanical 대조)로 다물체 동역학을 푸는 길은 아직 없습니다."
        " \u2018exudyn\u2019 을 고르십시오."
    ),
}


def solver_problem(recipe: str, solver: str | None) -> str:
    """그 레시피를 그 솔버로 걸 수 없는 까닭 — 걸 수 있으면 빈 글자.

    스펙 검증(`Literal`)도 막지만 그 말은 칸 이름 · 허용 값의 나열이라(「Input should be
    'exudyn' or 'ansys'」) 사람이 까닭을 못 읽는다. 문장은 작업을 만들 때의 오류로
    CompCore · MCP 에도 보이므로 그쪽 문구 규칙(줄표 없음 · 칸 이름표는 작은 꺾쇠
    따옴표)을 따른다. 솔버를 비우면 그 레시피의 기본이라 늘 된다.
    """
    if not solver:
        return ""
    accepted = solvers_of(recipe)
    if not accepted or solver in accepted:
        return NOT_YET.get((recipe, solver), "")
    if recipe == "multibody":
        return (
            f"\u2018{solver}\u2019 는 다물체 동역학을 풀지 않습니다."
            " \u2018exudyn\u2019 을 고르십시오."
        )
    if solver == "exudyn":
        return (
            "\u2018exudyn\u2019 은 다물체 동역학만 풉니다. 구조 해석은"
            " \u2018calculix\u2019 나 \u2018ansys\u2019 를 고르십시오."
        )
    return f"모르는 솔버입니다(\u2018{solver}\u2019)."
