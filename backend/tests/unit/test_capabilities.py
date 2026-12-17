"""능력표가 **받는 코드와 같은 말을 하나** — 종류마다 점 파일을 지어 실제 조건 읽기와 만들 때
점검(`services.conditions_gap` 의 솔버 점검)에 넣고 표와 견준다.

표의 뜻(`app/core/capabilities.py`):
- 이름만 → 막지도 넘기지도 않는다(받고 쓴다).
- `{name, note}` → 막지 않는다. 선응력 note 면 선응력을 켰을 때 쓴다.
- 표에 없음 → 막거나 넘긴다(그 해석에서 안 쓴다).

다물체 동역학의 장(ADR 0017 M-3)은 세 픽스처(`동역학_*`)를 고쳐 다물체 조건 읽기
(`multibody.read`)에 넣고 견준다. CompCore 가 이 장으로 픽스처를 거를 때 막히지 않는지도 그쪽
거르기 규칙(`conditions/capabilities.py` 의 `findings` · `check_untargeted`)을 흉내 내 본다.
"""

from __future__ import annotations

import copy
import json
import typing
from pathlib import Path
from typing import Any

import pytest

from app.core import capabilities, cases, conditions, materials
from app.core.calculix import deck as calculix_deck
from app.core.mechanical.build import unsupported as ansys_unsupported
from app.core.multibody import read as multibody_read
from app.core.spec import (
    NOT_YET,
    RUNNABLE_RECIPES,
    STRUCTURAL_RECIPES,
    ModalSpec,
    solvers_of,
)
from app.modules.simulations import services

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "doe"

#: CompCore 등록부의 종류 전부(CompCore `conditions/registry.py` 의 `ITEMS`) — 표가 고를 우주.
COMPCORE_ITEMS = {
    "constraints": (
        "fixed_support",
        "displacement",
        "remote_displacement",
        "frictionless",
        "cylindrical",
        "compression_only",
        "elastic_support",
    ),
    "loads": (
        "pressure",
        "force",
        "moment",
        "bearing",
        "bolt_pretension",
        "standard_earth_gravity",
        "acceleration",
        "rotational_velocity",
        "psd_acceleration",
    ),
    "contacts": ("bonded", "no_separation", "frictional", "frictionless", "rough"),
    "initial": ("environment_temperature", "velocity", "temperature", "prestress"),
}
#: CompCore 등록부가 해석마다 내는 해석 설정 칸(`ANALYSES[*].fields`).
COMPCORE_FIELDS = {
    "modal": ("modes", "frequency_range", "prestressed", "solver"),
    "static": (
        "large_deflection",
        "steps",
        "substeps",
        "solver",
        # ② 비선형 정적(CompCore 2026-11-27) — 수렴 제어 · 출력 요청은 아직 받지 않는다.
        "load_steps",
        "convergence",
        "outputs",
    ),
    "harmonic": (
        "modes",
        "frequency_range",
        "solution_intervals",
        "method",
        "damping_ratio",
        "solver",
    ),
    "random": ("modes", "frequency_range", "prestressed", "damping_ratio", "solver"),
}
PSD = {
    "name": "랜덤 가진",
    "type": "psd_acceleration",
    "psd_table": [[10, 0.01], [100, 0.01]],
    "unit": "g^2/Hz",
    "direction": [0, 0, 1],
}
FORCE = {"name": "힘", "type": "force", "on": "면A", "magnitude": 1, "unit": "N"}


def _row(group: str, kind: str) -> dict[str, Any]:
    if group == "constraints":
        return {"name": "구속", "type": kind, "on": "면A", "stiffness": 1.0}
    if group == "contacts":
        return {"name": "접촉", "type": kind, "source": "면A", "target": "면B"}
    if group == "initial":
        return {"type": kind, "value": 22, "unit": "C"}
    if kind == "psd_acceleration":
        return dict(PSD)
    return {
        "name": "하중",
        "type": kind,
        "on": "면A",
        "magnitude": 1,
        "unit": "N",
        "direction": [0, 0, 1],
        "preload": 100,
    }


def _payload(recipe: str, group: str, kind: str, *, prestressed: bool) -> dict[str, Any]:
    block: dict[str, Any] = {
        "analysis": {"type": recipe, "prestressed": prestressed},
        "named_selections": [
            {"name": "면A", "entity": "face"},
            {"name": "면B", "entity": "face"},
        ],
        "constraints": [],
        "loads": [],
        "contacts": [],
        "initial": [],
    }
    block[group].append(_row(group, kind))
    if recipe == "random" and kind != "psd_acceleration":
        block["loads"].append(dict(PSD))  # 랜덤의 가진 — 없으면 그 해석이 아니다
    if group == "initial" and kind == "prestress":
        block["loads"].append(dict(FORCE))  # 선응력은 하중이 있어야 뜻이 있다
    return {"schema_version": 1, "regions": {"면A": {}, "면B": {}}, "conditions": block}


def _verdict(solver: str, recipe: str, payload: dict[str, Any]) -> tuple[bool, bool]:
    """(막았나, 넘겼나) — 작업을 만들 때와 같은 점검."""
    given = conditions.read(payload, recipe=recipe)
    if solver == "calculix":
        blocked = calculix_deck.unsupported(given)
    else:
        blocked = ansys_unsupported(given, recipe)
    return bool(given.refused or blocked), bool(given.skipped)


def _listed(table: dict[str, Any], recipe: str, group: str) -> dict[str, str]:
    """표의 항목 → note(이름만이면 빈 말)."""
    return {
        one if isinstance(one, str) else one["name"]: ""
        if isinstance(one, str)
        else one["note"]
        for one in table[recipe][group]
    }


CASES = [
    (solver, recipe, group, kind)
    for solver in capabilities.STRUCTURAL_SOLVERS
    for recipe in capabilities.RECIPES
    for group, kinds in COMPCORE_ITEMS.items()
    for kind in kinds
]


@pytest.mark.parametrize(("solver", "recipe", "group", "kind"), CASES)
def test_표의_항목은_받는_코드와_같은_말을_한다(
    solver: str, recipe: str, group: str, kind: str
) -> None:
    listed = _listed(capabilities.analyses(solver), recipe, group)
    off_refused, off_skipped = _verdict(
        solver, recipe, _payload(recipe, group, kind, prestressed=False)
    )
    on_refused, on_skipped = _verdict(
        solver, recipe, _payload(recipe, group, kind, prestressed=True)
    )
    if kind not in listed:
        # 표에 없으면 받는 코드도 막거나 넘긴다 — 선응력을 켜도 마찬가지다.
        assert off_refused or off_skipped, "표에는 없는데 받는 코드는 받는다"
        assert on_refused or on_skipped, "표에는 없는데 선응력을 켜면 받는다"
        return
    assert not off_refused, "표에는 있는데 받는 코드가 막는다"
    note = listed[kind]
    if note in (capabilities.PRESTRESS_LOAD, capabilities.PRESTRESS):
        # 선응력일 때만 쓰는 것 — 켜면 막지도 넘기지도 않는다.
        assert not on_refused and not on_skipped, "선응력을 켜도 쓰지 않는다"
        if note == capabilities.PRESTRESS_LOAD:
            assert off_skipped, "선응력을 끄면 쓰지 않는다고 알려야 한다"
    elif not note:
        assert not off_skipped, "표에는 조건 없이 있는데 받는 코드가 넘긴다"


def test_해석_설정_칸은_읽는_칸만_싣는다() -> None:
    """조건 읽기가 실제로 묻는 칸 = 표에 실린 칸 전부(+ 종류). CompCore 의 칸 중 나머지는
    「받지 않음」 이다."""
    asked: set[str] = set()

    class Spy(dict[str, Any]):
        def get(self, key: str, default: Any = None) -> Any:
            asked.add(key)
            return super().get(key, default)

    conditions._analysis(Spy())
    declared = {one for fields in conditions.ANALYSIS_FIELDS.values() for one in fields}
    assert asked - {"type"} == declared
    for recipe, fields in conditions.ANALYSIS_FIELDS.items():
        assert set(fields) <= set(COMPCORE_FIELDS[recipe]), recipe
    for solver in capabilities.STRUCTURAL_SOLVERS:
        table = capabilities.analyses(solver)
        for recipe in capabilities.RECIPES:
            shown = table[recipe]["fields"]["analysis"]
            assert ("prestressed" in shown) == (
                recipe in capabilities.prestress_recipes(solver)
            ), (solver, recipe)
            assert "steps" not in shown and "solver" not in shown


class _Spy(dict[str, Any]):
    """읽힌 칸을 적는 줄 — 조건 읽기가 실제로 묻는 칸을 모은다."""

    def __init__(self, row: dict[str, Any], asked: set[str]) -> None:
        super().__init__(row)
        self.asked = asked

    def get(self, key: str, default: Any = None) -> Any:
        self.asked.add(key)
        return super().get(key, default)

    def __getitem__(self, key: str) -> Any:
        self.asked.add(key)
        return super().__getitem__(key)


@pytest.mark.parametrize("recipe", capabilities.RECIPES)
def test_하중_칸은_읽는_칸만_싣는다(recipe: str) -> None:
    """`fields.loads` = 그 해석에서 하중 줄에서 실제로 읽는 칸 전부(선응력을 켰을 때). 랜덤의
    가속도 PSD 는 따로 센다. CompCore 가 그 묶음을 이 목록으로 거른다."""
    plain: set[str] = set()
    shaken: set[str] = set()
    payload = _payload(recipe, "loads", "force", prestressed=True)
    payload["conditions"]["loads"] = [
        _Spy(_row("loads", kind), plain)
        for kind in COMPCORE_ITEMS["loads"]
        if kind != "psd_acceleration"
    ] + ([_Spy(dict(PSD), shaken)] if recipe == "random" else [])
    conditions.read(payload, recipe=recipe)
    assert plain == set(conditions.LOAD_FIELDS[recipe])
    if recipe == "random":
        assert shaken == set(conditions.PSD_FIELDS)
    for solver in capabilities.STRUCTURAL_SOLVERS:
        shown = capabilities.analyses(solver)[recipe]["fields"]["loads"]
        wanted = set(conditions.PSD_FIELDS) if recipe == "random" else set()
        if recipe in ("static", "harmonic") or recipe in capabilities.prestress_recipes(
            solver
        ):
            wanted |= plain
        assert shown == [one for one in conditions.LOAD_FIELD_ORDER if one in wanted]
        assert "curve" not in shown


def test_솔버와_해석은_작업_스펙과_같은_이름이다() -> None:
    """구조 해석은 두 솔버 · 네 해석, 다물체 동역학은 `MULTIBODY_SOLVERS` 의 솔버마다 한
    해석이다. 다물체를 싣는 솔버 = 작업 스펙이 받고 **풀 길이가 있는** 솔버(`NOT_YET` 밖) —
    솔버가 `NOT_YET` 에서 빠지면 표에도 한 줄을 더해야 이 시험이 지난다(Mechanical 대조가
    M-5 에서 그랬다)."""
    literal = typing.get_args(ModalSpec.model_fields["solver"].annotation)
    assert set(capabilities.STRUCTURAL_SOLVERS) == set(literal)
    assert set(capabilities.SOLVERS) == set(services.SOLVERS)
    assert set(capabilities.RECIPES) == set(STRUCTURAL_RECIPES)
    assert {*capabilities.RECIPES, capabilities.MULTIBODY} == set(RUNNABLE_RECIPES)
    runnable = {
        one
        for one in solvers_of(capabilities.MULTIBODY)
        if (capabilities.MULTIBODY, one) not in NOT_YET
    }
    assert set(capabilities.MULTIBODY_SOLVERS) == runnable
    # 기본 해석기(결정 1)와 Mechanical 대조(M-5) — 둘 다 다물체 장을 싣는다.
    assert {"exudyn", "ansys"} <= runnable
    for solver in capabilities.SOLVERS:
        shown = capabilities.analyses(solver)
        structural = solver in capabilities.STRUCTURAL_SOLVERS
        assert set(capabilities.RECIPES) <= set(shown) or not structural, solver
        assert not set(capabilities.RECIPES) & set(shown) or structural, solver
        assert (capabilities.MULTIBODY in shown) == (
            solver in capabilities.MULTIBODY_SOLVERS
        ), solver


def test_솔버마다_갈리는_곳() -> None:
    calculix = capabilities.analyses("calculix")
    ansys = capabilities.analyses("ansys")
    # Ansys 랜덤은 선응력이 없어 가진만 받는다.
    assert _listed(ansys, "random", "loads") == {
        "psd_acceleration": capabilities.PSD_AXES_ONLY
    }
    assert "prestress" not in _listed(ansys, "random", "initial")
    assert "prestress" in _listed(calculix, "random", "initial")
    # 조화는 두 솔버 모두 선응력 · 볼트 · 회전 속도 · 중력을 받지 않는다(중력은 사용자가 두
    # 솔버 모두 막기로 정했다 — Mechanical 은 실측으로 못 푼다).
    for table in (calculix, ansys):
        assert "prestress" not in _listed(table, "harmonic", "initial")
        assert "prestressed" not in table["harmonic"]["fields"]["analysis"]
        assert _listed(table, "harmonic", "loads") == {
            "pressure": "",
            "force": "",
            "moment": "",
            "bearing": "",
            "acceleration": "",
        }
        # 소성(CompCore ②)은 정적에서만 — 모드 · 주파수 해석은 선형 탄성만 싣는다(이름만).
        assert table["static"]["materials"] == [
            "linear_elastic",
            "bilinear_isotropic",
            "multilinear_isotropic",
        ]
        for recipe in ("modal", "harmonic", "random"):
            assert table[recipe]["materials"] == ["linear_elastic"]
        assert "convergence" not in table["static"]["fields"]["analysis"]
        assert "outputs" not in table["static"]["fields"]["analysis"]


def test_모르는_솔버는_표를_내지_않는다() -> None:
    with pytest.raises(ValueError, match="모르는 솔버"):
        capabilities.analyses("abaqus")


@pytest.mark.parametrize("solver", capabilities.STRUCTURAL_SOLVERS)
@pytest.mark.parametrize("recipe", capabilities.RECIPES)
def test_follows_는_받는_코드와_같은_말을_한다(solver: str, recipe: str) -> None:
    """「볼트 예압 → 그 해석」 사슬 — `follows` 에 정적이 있으면 사슬 규칙 · 만들 때 점검을
    지나고, 없으면 어느 한쪽이 막는다."""
    payload = json.loads(
        (FIXTURES / "조건_볼트예압_두케이스_솔버없음" / "points" / "p0001.json").read_text()
    )
    end = payload["conditions"]["cases"][1]
    end["analysis"] = {"type": recipe}
    if recipe == "random":
        end["loads"] = [dict(PSD)]
    elif recipe == "modal":
        end["loads"] = []
    [chain] = cases.chains(payload)[0]
    why = cases.problem(chain)
    blocked = bool(why)
    if not why:
        given = conditions.read(cases.view(payload, chain), recipe=recipe)
        refused = given.refused or (
            calculix_deck.unsupported(given)
            if solver == "calculix"
            else ansys_unsupported(given, recipe)
        )
        blocked = bool(refused)
    follows = capabilities.analyses(solver)[recipe]["follows"]
    assert ("static" in follows) == (not blocked), (solver, recipe, why)


# --- 다물체 동역학(ADR 0017 M-3) ------------------------------------------------------------

MULTIBODY_FIXTURES = ("동역학_진자", "동역학_슬라이더크랭크", "동역학_비대칭회전체")
#: 구조 해석의 묶음 — 다물체 케이스에도 칸은 있다(CompCore 판 2 의 케이스 칸).
STRUCTURAL_GROUPS = ("constraints", "loads", "contacts", "initial")
#: 묶음마다 종류를 적는 칸(CompCore `_GROUPS`) — 구동만 `kind`.
KIND_KEY = {"drivers": "kind"}
#: 공유 칸(케이스 밖)에 적는 묶음 — 나머지는 케이스에 적는다.
SHARED_GROUPS = ("joints", "force_elements", "contacts")
#: 다물체 케이스에 올 수 있는 종류(CompCore 계약, ADR 0014) — 구조 묶음은 등록부의 종류 전부.
MULTIBODY_UNIVERSE: dict[str, tuple[str, ...]] = {
    **COMPCORE_ITEMS,
    "joints": multibody_read.CONTRACT_JOINTS,
    "force_elements": multibody_read.CONTRACT_FORCE_ELEMENTS,
    "drivers": multibody_read.CONTRACT_DRIVERS,
    "body_loads": multibody_read.CONTRACT_BODY_LOADS,
    "histories": multibody_read.CONTRACT_HISTORIES,
}
#: 묶음 → 다물체 읽기가 막을 때 적는 줄 갈래(`Flag.kind`).
LINE = {
    "constraints": "constraint",
    "loads": "load",
    "contacts": "contact",
    "initial": "initial",
    "joints": "joint",
    "force_elements": "force_element",
    "drivers": "driver",
    "body_loads": "body_load",
    "histories": "history",
}
#: 받는 종류를 그대로 담은 픽스처 — 표에 있는 종류는 이 점을 막음 없이 읽어야 한다.
CARRIES = {
    ("loads", "standard_earth_gravity"): "동역학_진자",
    ("joints", "revolute"): "동역학_진자",
    ("joints", "translational"): "동역학_슬라이더크랭크",
    ("drivers", "angular_velocity"): "동역학_슬라이더크랭크",
    ("histories", "joint_reaction"): "동역학_진자",
    ("histories", "body_motion"): "동역학_진자",
    ("histories", "driver_effort"): "동역학_슬라이더크랭크",
}


def _point(folder: str, point: int = 1) -> dict[str, Any]:
    loaded: dict[str, Any] = json.loads(
        (FIXTURES / folder / "points" / f"p{point:04d}.json").read_text(encoding="utf-8")
    )
    return loaded


def _mechanism_view(payload: dict[str, Any]) -> dict[str, Any]:
    """사슬 하나의 보기 — 작업을 만드는 길이 다물체 읽기에 넣는 것."""
    found, broken = cases.chains(payload)
    assert not broken and len(found) == 1
    viewed = cases.view(payload, found[0])
    assert viewed is not None
    return viewed


def _rows_of(payload: dict[str, Any], group: str) -> list[dict[str, Any]]:
    block = payload["conditions"]
    rows: list[dict[str, Any]] = (
        block[group] if group in SHARED_GROUPS else block["cases"][0][group]
    )
    return rows


def _with_unlisted(group: str, kind: str) -> dict[str, Any]:
    """진자 점에 표에 없는 종류 하나를 넣는다 — 있는 줄은 종류만 바꾸고, 없는 묶음은 줄을
    더한다(값은 그럴듯하게 — 막힌 까닭이 종류여야 뜻이 있다)."""
    payload = copy.deepcopy(_point("동역학_진자"))
    rows = _rows_of(payload, group)
    key = KIND_KEY.get(group, "type")
    if group == "joints":
        rows[0][key] = kind
    elif group == "histories":
        rows[0] = {"type": kind, "joint": "", "driver": "", "body": "", "at": ""}
    elif group == "drivers":
        rows.append({"name": "구동", "joint": "피벗", "kind": kind, "value": 1.0, "unit": ""})
    elif group == "force_elements":
        rows.append(
            {"name": "스프링", "type": kind, "base": "ground", "action": "막대", "cs": ""}
        )
    elif group == "body_loads":
        rows.append({"name": "외력", "type": kind, "body": "막대", "magnitude": 1, "cs": ""})
    elif group == "loads":
        rows[:] = [_row(group, kind)]
    else:
        rows.append(_row(group, kind))
    return payload


MULTIBODY_CASES = [
    (solver, group, kind)
    for solver in capabilities.MULTIBODY_SOLVERS
    for group, kinds in MULTIBODY_UNIVERSE.items()
    for kind in kinds
]


@pytest.mark.parametrize(("solver", "group", "kind"), MULTIBODY_CASES)
def test_다물체_장의_항목은_다물체_읽기와_같은_말을_한다(
    solver: str, group: str, kind: str
) -> None:
    """표에 있는 종류는 그 종류를 담은 픽스처가 막음 없이 읽히고 기구에 남는다. 표에 없는
    종류는 진자에 넣으면 막힌다 — 조용히 버려지지 않는다."""
    listed = _listed(capabilities.analyses(solver), capabilities.MULTIBODY, group)
    if kind not in listed:
        made = multibody_read.read(_mechanism_view(_with_unlisted(group, kind)))
        assert [one.kind for one in made.refused] == [LINE[group]], (
            "표에는 없는데 다물체 읽기가 받는다(또는 다른 까닭으로 막는다)"
        )
        assert not made.skipped
        return
    assert listed[kind] == "", "다물체 장에는 아직 조건이 붙는 항목이 없다"
    folder = CARRIES[(group, kind)]
    payload = _point(folder)
    key = KIND_KEY.get(group, "type")
    assert any(row.get(key) == kind for row in _rows_of(payload, group)), "픽스처에 없다"
    made = multibody_read.read(_mechanism_view(payload))
    assert not made.refused and not made.skipped, "표에는 있는데 다물체 읽기가 막는다"
    kept: dict[str, list[str]] = {
        "loads": ["standard_earth_gravity"] if made.gravity is not None else [],
        "joints": [one.kind for one in made.joints],
        "drivers": [one.kind for one in made.drivers],
        "histories": [one.kind for one in made.histories],
    }
    assert kind in kept[group], "읽고 버렸다"


def test_다물체_장은_받는_목록의_정본을_그대로_싣는다() -> None:
    for solver, groups in capabilities.MULTIBODY_SOLVERS.items():
        table = capabilities.analyses(solver)[capabilities.MULTIBODY]
        assert groups is multibody_read.GROUPS
        for group, kinds in multibody_read.GROUPS.items():
            assert table[group] == list(kinds), (solver, group)
        assert table["loads"] == list(multibody_read.LOADS)
        assert table["initial"] == list(multibody_read.INITIAL)
        assert table["constraints"] == [] and table["contacts"] == []
        assert table["follows"] == []
        # 강체는 재료 모델을 읽지 않는다 — 거르지 않으려고 모델 전부를 싣는다.
        assert table["materials"] == list(materials.MODELS)
        assert table["fields"] == {
            "analysis": list(multibody_read.ANALYSIS_FIELDS),
            "loads": list(multibody_read.GRAVITY_KEYS),
            "joints": list(multibody_read.JOINT_KEYS),
            "drivers": list(multibody_read.DRIVER_KEYS),
            "histories": ["type", "joint", "driver", "body", "at"],
        }
    # 구조 해석의 장에는 기구 묶음이 칸째 없다(빈 목록은 「아무것도 받지 않음」 이다).
    for solver in capabilities.STRUCTURAL_SOLVERS:
        for recipe, table in capabilities.analyses(solver).items():
            if recipe != capabilities.MULTIBODY:
                assert not set(multibody_read.GROUPS) & set(table), (solver, recipe)


def test_다물체_칸은_읽는_칸만_싣는다() -> None:
    """`fields.<묶음>` = 다물체 읽기가 그 묶음의 줄에서 실제로 묻는 칸 전부. 구동의
    `curve` 는 시간별 배율 표가 비었을 때만 묻는다 — 두 번 읽어 합친다."""
    asked: dict[str, set[str]] = {
        group: set() for group in ("analysis", "loads", "joints", "drivers", "histories")
    }
    for folder, without_table in (
        ("동역학_진자", False),
        ("동역학_슬라이더크랭크", False),
        ("동역학_슬라이더크랭크", True),
    ):
        payload = copy.deepcopy(_point(folder))
        if without_table:
            for row in _rows_of(payload, "drivers"):
                row["time_table"] = []
        view = _mechanism_view(payload)
        block = view["conditions"]
        block["analysis"] = _Spy(block["analysis"], asked["analysis"])
        for group in ("loads", "joints", "drivers", "histories"):
            block[group] = [_Spy(row, asked[group]) for row in block[group]]
        multibody_read.read(view)
    for solver in capabilities.MULTIBODY_SOLVERS:
        fields = capabilities.analyses(solver)[capabilities.MULTIBODY]["fields"]
        assert asked["analysis"] - {"type"} == set(fields["analysis"])
        assert asked["loads"] == set(fields["loads"])
        for group in ("joints", "drivers", "histories"):
            assert asked[group] == set(fields[group]), group


def test_다물체는_재료_모델을_보지_않는다() -> None:
    """표가 재료 모델 전부를 싣는 까닭 — 소성 재료가 붙은 파트도 강체로 읽는다(질량 ·
    관성은 점 파일 `bodies[]` 의 값)."""
    payload = copy.deepcopy(_point("동역학_진자"))
    for row in payload["conditions"]["materials"]:
        row["model"] = "bilinear_isotropic"
    made = multibody_read.read(_mechanism_view(payload))
    assert not made.refused and not made.skipped


def _compcore_kind(group: str, row: dict[str, Any]) -> str:
    return str(row.get(KIND_KEY.get(group, "type")) or "")


def _compcore_findings(view: dict[str, Any], table: dict[str, Any]) -> list[str]:
    """CompCore 의 거르기(`conditions/capabilities.py`)를 흉내 낸다 — 그쪽보다 **엄하게**.

    - 해석 종류가 표에 없으면 막는다(`findings` · `check_untargeted`).
    - 묶음마다 종류가 표에 없으면 막는다(`findings` — 대상 솔버를 고른 케이스).
    - `fields.<묶음>` 이 있는 묶음은 찬 칸이 모두 그 안이어야 한다. CompCore 는 기본값과
      다른 칸만 보고 결과를 바꾸는 칸(`RESULT_CHANGING`)만 막지만, 여기서는 알림 거리도
      남기지 않게 찬 칸 전부를 본다. 하중의 `curve` 는 CompCore 쪽 칸이다(`_COMPCORE_ONLY`).
    """
    block = view["conditions"]
    kind = str(block["analysis"].get("type") or "")
    caps = table.get(kind)
    if caps is None:
        return [f"analysis: {kind}"]
    found: list[str] = []
    for group in (*STRUCTURAL_GROUPS, *multibody_read.GROUPS):
        listed = caps.get(group)
        read_fields = caps["fields"].get(group)
        for index, row in enumerate(block.get(group) or []):
            if listed is not None and _compcore_kind(group, row) not in listed:
                found.append(f"{group}[{index}]: {_compcore_kind(group, row)}")
            if read_fields is None:
                continue
            known = {*read_fields, *({"curve"} if group == "loads" else set())}
            unread = sorted(
                key for key, value in row.items() if key not in known and _filled(value)
            )
            if unread:
                found.append(f"{group}[{index}] 칸: {unread}")
    analysis = caps["fields"]["analysis"]
    extra = sorted(
        key
        for key, value in block["analysis"].items()
        if key != "type" and key not in analysis and _filled(value)
    )
    if extra:
        found.append(f"analysis 칸: {extra}")
    return found


def _filled(value: Any) -> bool:
    return value not in (None, "", [], {})


@pytest.mark.parametrize(
    "path",
    [
        path
        for folder in MULTIBODY_FIXTURES
        for path in sorted((FIXTURES / folder / "points").glob("p*.json"))
    ],
    ids=lambda path: f"{path.parents[1].name}-{path.stem}",
)
def test_CompCore_가_다물체_장으로_세_픽스처를_막지_않는다(path: Path) -> None:
    """M-3 의 끝 기준(CompCore 의 다물체 DOE 막기가 풀린다) — 대상 솔버를 비운 케이스는
    표 하나라도 다물체를 받으면 되고(`check_untargeted`), 고른 케이스는 그 장으로 거른다."""
    payload: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
    assert all(not one["target"]["solver"] for one in payload["conditions"]["cases"])
    tables = {solver: capabilities.analyses(solver) for solver in capabilities.SOLVERS}
    view = _mechanism_view(payload)
    assert any(capabilities.MULTIBODY in table for table in tables.values())
    for solver in capabilities.MULTIBODY_SOLVERS:
        assert _compcore_findings(view, tables[solver]) == [], solver
    # 구조 해석만 받는 솔버를 대상으로 고르면 막힌다(해석 종류가 없다).
    for solver in set(capabilities.STRUCTURAL_SOLVERS) - set(capabilities.MULTIBODY_SOLVERS):
        assert _compcore_findings(view, tables[solver]) == ["analysis: multibody"], solver
