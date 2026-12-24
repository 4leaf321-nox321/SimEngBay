"""능력표 — 솔버마다 **CompCore 조건에서 무엇을 받나**(CompCore 해석-확장-설계 5장).

CompCore 는 케이스의 대상 솔버(`target.solver`)로 저장 · 내보내기 때 이 표를 겹쳐
거르고, 화면에 「이 솔버가 아직 받지 않음」 을 붙인다. 표는 **1차 거르기**다 — 자리 · 방향 ·
크기처럼 값을 봐야 아는 것은 작업을 만들 때(`services.conditions_gap`)와 모델링이 판정한다.

## 손으로 적지 않는다

목록은 받는 코드의 표에서 끌어온다 — 조건 읽기(`conditions`), CalculiX 덱(`calculix.deck`),
Ansys 빌드(`mechanical.build`), 물성(`materials`). 해석마다 갈리는 규칙도 그 자리의 상수다
(`PRESTRESS_RECIPES` · `HARMONIC_REFUSED_LOADS` · `ANALYSIS_FIELDS`). 시험
(`tests/unit/test_capabilities.py`)이 종류마다 점 파일을 지어 **실제 조건 읽기와 만들 때
점검**에 넣고 표와 견준다 — 표와 코드가 어긋나면 그 시험이 깨진다.

## 항목의 뜻

- 이름만 — 받고 쓴다.
- `{"name", "note"}` — 받되 조건이 붙는다(선응력일 때만 쓰는 하중, 선형화하는 접촉 …).
- 표에 없음 — 막거나(작업을 만들 때 까닭과 함께), 그 해석에서 뜻이 없어 쓰지 않는다(조화
  응답의 가속도 PSD 처럼 — 조건 처리 알림에 적는다).

`fields.<묶음>` 은 그 해석에서 그 묶음의 **읽는 칸 전부**다(CompCore 와 정함 — 묶음이 없으면
거르지 않는다). `analysis` 의 없는 칸(정적의 `steps` · `solver`)은 지금 말없이 안 읽히던 것이라
「받지 않음」 으로 보인다. `loads` 에는 `curve` 가 없다 — CompCore 가 표로 풀어 보낸다.

## 다물체 동역학(ADR 0017 M-3)

다물체는 솔버 `exudyn` · `ansys`(Mechanical 대조)의 장에 `multibody` 하나로 싣는다
(`MULTIBODY_SOLVERS`). 받는 목록 · 읽는 칸은 다물체 조건 읽기(`multibody.read`)의 상수
그대로이고, 기구 다섯 묶음(`joints` · `force_elements` · `drivers` · `body_loads` ·
`histories`)은 **다물체 장에만** 있다 — 구조 해석의 장에 빈 목록으로 실으면 CompCore 는
「아무것도 받지 않음」 으로 읽는다(묶음이 없으면 거르지 않는다, CompCore 와 정함).

M-4a 부터 **솔버마다 받는 묶음이 따로다**(`multibody.read.SOLVERS`) — Exudyn 은 계약의 종류
전부와 처음 속도, Mechanical 대조는 M-4b 에 조인트 다섯 · 회전 구동 셋 · 바디 외력 · 외부
토크(사용자 결정 U2), M-4c 에 미끄럼 구동 · 스프링-댐퍼 · 부싱 · 처음 속도까지 넓혀 지금은
둘이 같다. 솔버가 받지 않는 종류는 작업을 만들기 전에 까닭과 함께 막는다(`read.beyond`).
움직이는 쪽이 바닥인 부싱을 Mechanical 대조가 막는 것(`read.GROUND_BASE_ONLY`)은 종류가 아니라
값이라 표에 싣지 않는다.
"""

from __future__ import annotations

from typing import Any

from app.core import cases as core_cases
from app.core import conditions as condition_model
from app.core import materials
from app.core.calculix import deck as calculix_deck
from app.core.mechanical.build import PRESTRESS_RECIPES as ANSYS_PRESTRESS
from app.core.mechanical.build import SUPPORTED_CONSTRAINTS as ANSYS_CONSTRAINTS
from app.core.mechanical.build import SUPPORTED_CONTACTS as ANSYS_CONTACTS
from app.core.mechanical.build import SUPPORTED_LOADS as ANSYS_LOADS
from app.core.multibody import read as multibody_read

#: 구조 해석(아래 `RECIPES`)을 받는 솔버.
STRUCTURAL_SOLVERS = ("calculix", "ansys")
#: 다물체 동역학을 받는 솔버 → 기구 다섯 묶음의 받는 종류. 정본은 `multibody.read.SOLVERS`
#: 다(Exudyn = `GROUPS`, Mechanical 대조 = `ANSYS_GROUPS` — M-4a, 사용자 결정 U2). **거기에
#: 한 줄을 더하면 그 솔버의 장에도 `multibody` 가 실린다**. 작업 스펙이 받고
#: (`spec.solvers_of`) 풀 길이가 있는(`spec.NOT_YET` 밖) 솔버와 같아야 한다 — 시험이 견준다.
MULTIBODY_SOLVERS: dict[str, dict[str, tuple[str, ...]]] = {
    solver: groups for solver, (groups, _) in multibody_read.SOLVERS.items()
}
#: 표를 내는 솔버 — 작업 스펙의 `solver` 값과 같은 이름이다.
SOLVERS: tuple[str, ...] = (
    *STRUCTURAL_SOLVERS,
    *(one for one in MULTIBODY_SOLVERS if one not in STRUCTURAL_SOLVERS),
)
#: 받는 구조 해석 — 두 솔버가 같다(`calculix.deck.SUPPORTED_RECIPES`, Ansys 빌드도 넷). 명시적
#: 동해석 · 열은 없다.
RECIPES = calculix_deck.SUPPORTED_RECIPES
#: 다물체 동역학의 해석 이름(`analysis.type` · 작업 스펙의 `recipe`).
MULTIBODY = multibody_read.MULTIBODY
#: 접촉 · 지지를 **선형화하는** 해석 — 모드를 풀고 그 위에서 셈한다.
LINEARIZED = ("modal", "harmonic", "random")


def _tag(name: str) -> str:
    """CompCore 화면의 칸 이름표 — 작은 꺾쇠 따옴표(U+2018 · U+2019)로 감싼다."""
    return f"\u2018{name}\u2019"


#: note 는 CompCore 화면(대상 솔버를 지정한 해석 케이스의 준비 점검)에 글자 그대로 나간다 —
#: 그쪽 화면 규칙대로 줄표로 잇지 않고, 낱말 · 칸 이름표는 CompCore 의 것이다(2026-11-27 정함).
PRESTRESS_LOAD = (
    "해석 케이스에서는 선응력을 만드는 하중을 앞 정적 케이스에 적습니다. 해석 케이스가 없는"
    f" 조건에서는 {_tag('선응력 반영')}을 켤 때만 앞 정적에 겁니다(끄면 고유진동수를"
    " 바꾸지 않아 쓰지 않습니다)."
)
LOAD_STEPS = _tag("하중 단계")
TWO_STEP_BOLT = (
    f"{LOAD_STEPS}를 나누지 않으면 먼저 조이고, 그 길이를 잠근 채 나머지 하중을 겁니다"
    f"(두 단계). {LOAD_STEPS}를 나누면 첫 단계에서 조이고 다음 단계부터 그 길이로 잠급니다."
    " 앞 케이스에서 조인 볼트는 뒤 케이스에서 그 길이로 잠긴 채 이어집니다."
)
#: CalculiX 정적의 면 모멘트 — 큰 변형이면 면을 강체로 묶는다(`calculix.deck._moment_bodies`,
#: 사용자 결정 2026-11-28).
RIGID_MOMENT = (
    f"{_tag('대변형')}을 켜면 면을 강체로 묶어 모멘트를 겁니다. 면이 약 40° 넘게 돌면"
    " CalculiX는 풀지 못하므로 Ansys를 대상 솔버로 지정하십시오."
)
LINEAR_BONDED = "모드 · 주파수 해석에서는 붙은 것으로 풉니다"
LINEAR_SLIDING = "모드 · 주파수 해석에서는 법선만 묶어 미끄러지게 풉니다"
LINEAR_SUPPORT = "모드 · 주파수 해석에서는 닿은 채로(같은 강성의 법선 스프링) 풉니다"
TEMPERATURE = "물성 기준 온도로만 씁니다. 열 변형은 풀지 않습니다."
PRESTRESS = (
    "해석 케이스에서는 앞 정적 케이스가 선응력을 정하므로 적지 않습니다. 해석 케이스가 없는"
    f" 조건에서는 {_tag('선응력 반영')}과 함께 씁니다. {_tag('선행 정적 해석')} 입력란은"
    " 아직 받지 않습니다."
)
PSD_AXES_ONLY = "가진 방향은 X · Y · Z 축만 받습니다"


def analyses(solver: str) -> dict[str, dict[str, Any]]:
    """해석마다 받는 항목 · 칸 · 재료 — 능력표의 `analyses`."""
    if solver not in SOLVERS:
        raise ValueError(f"모르는 솔버입니다: {solver}")
    found = (
        {recipe: _analysis(solver, recipe) for recipe in RECIPES}
        if solver in STRUCTURAL_SOLVERS
        else {}
    )
    if solver in MULTIBODY_SOLVERS:
        found[MULTIBODY] = _multibody(*multibody_read.SOLVERS[solver])
    return found


def _multibody(groups: dict[str, tuple[str, ...]], initial: tuple[str, ...]) -> dict[str, Any]:
    """다물체 한 장 — 받는 종류 · 읽는 칸은 `multibody.read` 의 상수 그대로다(솔버 몫).

    - 구속 · 접촉은 받지 않는다(파트는 조인트로 잇는다 — `read.STRUCTURAL_REFUSED`), 하중은
      표준 중력만, 처음 조건은 처음 속도(Exudyn)거나 없다(Mechanical 대조).
    - 기구 다섯 묶음은 받는 종류만 싣는다 — 받는 것이 없는 묶음(Mechanical 대조의 힘
      요소)은 빈 목록(「아무것도 받지 않음」)이고, 그 묶음의 읽는 칸(`fields.<묶음>`)은 싣지
      않는다. 처음 조건의 읽는 칸(`fields.initial`)도 받는 것이 있을 때만 싣는다.
    - 재료는 거르지 않는다 — 강체는 재료 모델을 읽지 않는다(질량 · 관성은 CompCore 가 밀도로
      셈해 점 파일 `bodies[]` 에 싣는다). 그래서 모델 전부를 싣는다(CompCore 도 다물체의
      재료는 보지 않는다).
    - 앞 케이스로 오는 해석은 없다 — 다물체는 사슬을 받지 않는다(`cases.MULTIBODY_CHAINED`).
    """
    fields: dict[str, list[str]] = {
        "analysis": list(multibody_read.ANALYSIS_FIELDS),
        "loads": list(multibody_read.GRAVITY_KEYS),
    }
    for group, kinds in groups.items():
        if kinds and group in multibody_read.FIELDS:
            fields[group] = list(multibody_read.FIELDS[group])
    if initial:
        fields["initial"] = list(multibody_read.FIELDS["initial"])
    return {
        "constraints": [],
        "loads": list(multibody_read.LOADS),
        "contacts": [],
        "initial": list(initial),
        **{group: list(kinds) for group, kinds in groups.items()},
        "fields": fields,
        "materials": list(materials.MODELS),
        "follows": [],
    }


def _analysis(solver: str, recipe: str) -> dict[str, Any]:
    linear = recipe in LINEARIZED
    prestress = recipe in prestress_recipes(solver)
    return {
        "constraints": [
            _noted(kind, LINEAR_SUPPORT if linear and kind == "compression_only" else "")
            for kind in condition_model.CONSTRAINT_KINDS
            if kind in _supports(solver)
        ],
        "loads": _loads(solver, recipe, prestress=prestress),
        "contacts": [
            _noted(kind, _contact_note(kind) if linear else "")
            for kind in condition_model.CONTACT_KINDS
            if kind in _contacts(solver)
        ],
        "initial": [
            _noted("environment_temperature", TEMPERATURE),
            *([_noted("prestress", PRESTRESS)] if prestress else []),
        ],
        "fields": {
            "analysis": [
                one
                for one in condition_model.ANALYSIS_FIELDS[recipe]
                if one != "prestressed" or prestress
            ],
            "loads": _load_fields(recipe, prestress=prestress),
        },
        "materials": _materials(recipe),
        "follows": follows(solver, recipe),
    }


def _materials(recipe: str) -> list[str]:
    """받는 재료 모델(이름만 — CompCore 와 정함) — 소성(CompCore ②)은 정적에서만 읽는다. 모드 ·
    주파수 해석은 선형 탄성만 싣는다: 소성 재료가 와도 탄성으로 풀고(`materials.elastic_only`)
    그 알림은 CompCore 가 계약대로 낸다."""
    if recipe == "static":
        return list(materials.MODELS)
    return [materials.LINEAR_ELASTIC]


def follows(solver: str, recipe: str) -> list[str]:
    """앞 케이스로 올 수 있는 해석(판 2 의 사슬) — 비면 사슬의 첫 케이스로만 온다.

    앞 케이스는 정적만이다(`cases.LEADS` — 끝 상태를 남긴다). 정적은 정적 뒤에 오고, 선응력을
    받는 해석(`prestress_recipes` — 그 솔버가 받는 것)도 정적 뒤에 온다. 조화 응답은 선응력을
    받지
    않아 첫 케이스로만 온다."""
    if recipe == "static" or recipe in prestress_recipes(solver):
        return list(core_cases.LEADS)
    return []


def _load_fields(recipe: str, *, prestress: bool) -> list[str]:
    """그 해석에서 읽는 하중 칸 전부 — 모달 · 랜덤의 보통 하중 칸은 선응력을 받을 때만, 랜덤은
    가속도 PSD 의 칸이 늘 있다."""
    wanted: set[str] = set()
    if recipe in ("static", "harmonic") or prestress:
        wanted |= set(condition_model.LOAD_FIELDS[recipe])
    if recipe == "random":
        wanted |= set(condition_model.PSD_FIELDS)
    return [one for one in condition_model.LOAD_FIELD_ORDER if one in wanted]


def prestress_recipes(solver: str) -> tuple[str, ...]:
    """그 솔버가 선응력을 받는 해석 — 조건 읽기의 것에서 솔버가 더 좁힌다."""
    narrower = ANSYS_PRESTRESS if solver == "ansys" else condition_model.PRESTRESS_RECIPES
    return tuple(one for one in condition_model.PRESTRESS_RECIPES if one in narrower)


def _loads(solver: str, recipe: str, *, prestress: bool) -> list[str | dict[str, str]]:
    supported = [one for one in condition_model.LOAD_KINDS if one in _load_kinds(solver)]
    if recipe == "static":
        notes = {"bolt_pretension": TWO_STEP_BOLT}
        if solver == "calculix":
            notes["moment"] = RIGID_MOMENT
        return [_noted(one, notes.get(one, "")) for one in supported]
    if recipe == "harmonic":
        return [one for one in supported if one not in condition_model.HARMONIC_REFUSED]
    quiet = [_noted(one, PRESTRESS_LOAD) for one in supported] if prestress else []
    if recipe == "random":
        return [_noted("psd_acceleration", PSD_AXES_ONLY if solver == "ansys" else ""), *quiet]
    return quiet


def _supports(solver: str) -> set[str]:
    if solver == "ansys":
        return set(ANSYS_CONSTRAINTS)
    return {*calculix_deck.SUPPORTED_CONSTRAINTS, *calculix_deck.REMOTE_CONSTRAINTS}


def _load_kinds(solver: str) -> set[str]:
    if solver == "ansys":
        return set(ANSYS_LOADS)
    return set(calculix_deck.SUPPORTED_LOADS)


def _contacts(solver: str) -> set[str]:
    if solver == "ansys":
        return set(ANSYS_CONTACTS)
    return set(calculix_deck.LINEARIZED_CONTACTS)


def _contact_note(kind: str) -> str:
    if kind in ("frictional", "rough"):
        return LINEAR_BONDED
    if kind in ("no_separation", "frictionless"):
        return LINEAR_SLIDING
    return ""


def _noted(name: str, note: str) -> str | dict[str, str]:
    return {"name": name, "note": note} if note else name
