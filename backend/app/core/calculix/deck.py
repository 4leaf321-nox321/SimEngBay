"""CalculiX 입력 덱(`.inp`) 을 쓴다.

## 능력표가 먼저다

솔버마다 걸 수 있는 조건이 다르다. 그것을 코드 흐름에 숨기면 **못 거는 조건이 조용히 빠진
해석**이 끝까지 돌고, 그 결과는 오류 없이 그럴듯하게 나온다. 그래서 `SUPPORTED_*` 를 위에 두고,
거기 없는 것은 **이름과 까닭을 달아 거절**한다 — Ansys 쪽과 같은 `applied / skipped / refused`
규칙이다.

## 단위

mm · tonne · N (MPa) 로 쓴다 — 형상이 늘 mm 이므로(CompCore 계약) 그 계가 자연스럽고, Ansys 의
`ConsistentNMM` 과 같아서 **두 솔버의 수를 바로 견줄 수 있다.** 주파수 Hz · 변위 mm.
"""

from __future__ import annotations

import logging
import math
import re
from collections.abc import Sequence
from dataclasses import dataclass, field, replace
from typing import Any

from app.core import conditions as condition_model
from app.core import excitation, history, units
from app.core.harmonic import HarmonicPlan
from app.core.materials import Material
from app.core.regions.match import axis_point
from app.core.statics import Axes, held_axes, held_directions, separate_reactions

logger = logging.getLogger(__name__)

#: 걸 수 있는 구속.
#:
#: **원통 지지는 국부 좌표계로 건다**(`*TRANSFORM, TYPE=C`) — 그 계의 자유도 1 · 2 · 3 이
#: 반경 · 접선 · 축이다. 그래서 「핀에 끼운 채 돈다」(접선만 자유)가 그대로 표현된다. 전역
#: 좌표로 억지로 옮기면 그 모델은 돌지 못하고, 주파수가 올라간 채 그럴듯하게 나온다.
#:
#: **탄성 지지는 면 절점마다 법선 스프링**(`SPRINGA`)을 땅에 붙인다 — 강성은 기초 강성(응력/
#: 길이) x 그 절점이 맡은 넓이다. Ansys 의 탄성 지지(면 법선의 기초 강성)와 같은 뜻이다
#: (2026-10-26 — 전에는 「못 거는 구속」 이었다).
#:
#: **압축 전용 지지는 면 절점마다 간극 요소**(`GAPUNI`)를 같은 자리의 땅 절점에 잇는다 — 바깥
#: 법선 쪽으로 밀 때만 닫혀 받치고, 당기면 열려 떨어진다. 정적은 비선형 단계로 푼다. 모달 ·
#: 조화는 닿은 채로(같은 강성의 법선 스프링) 푼다 — Ansys 도 선형 해석은 처음 닿은 상태로 푼다
#: (2026-10-30 — 전에는 「못 거는 구속」 이었다).
SUPPORTED_CONSTRAINTS = (
    "fixed_support",
    "cylindrical",
    "displacement",
    "frictionless",
    "elastic_support",
    "compression_only",
)
#: 원격 변위는 따로 건다 — 강체 파트 면이면 그 기준점, 변형체 면이면 원격점에 묶는다(`_holds`).
REMOTE_CONSTRAINTS = ("remote_displacement",)


def unsupported(given: condition_model.Conditions) -> list[str]:
    """CalculiX 경로가 **종류부터** 못 거는 조건 — 작업을 만들 때 미리 말한다
    (`services.conditions_gap`). 자리 · 좌표계처럼 메시를 봐야 아는 것은 모델링이 말한다.

    기본 솔버가 CalculiX 가 된 뒤(2026-10-08)로는 만들 때 막지 않으면 DOE 200점이 모델링에서
    하나씩 같은 말을 한다.
    """
    out = [
        f"구속 「{one.name}」({one.kind})"
        for one in given.constraints
        if one.kind not in SUPPORTED_CONSTRAINTS and one.kind not in REMOTE_CONSTRAINTS
    ]
    out += [
        f"하중 「{one.name}」({one.kind})"
        for one in given.all_loads
        if one.kind not in SUPPORTED_LOADS
    ]
    return out


#: 걸 수 있는 접촉 — 바디를 따로 메시하고 **본딩 · 마찰 · rough 는 `*TIE` 로, no separation ·
#: 모달의 무마찰은 법선 구속식(`Slide`)으로** 묶는다(`bonding.py`). 정적에서 변위로 당기는
#: 마찰 · 무마찰 · rough 는 비선형 접촉 쌍이다(`contact_block`). 옛 방식(`CALCULIX_BONDING=
#: shared`)은 절점 공유로 붙인다.
LINEARIZED_CONTACTS = ("bonded", "no_separation", "frictional", "frictionless", "rough")
#: 풀 수 있는 레시피 — 모달 · 정적 · 조화 · 랜덤 진동(`tests/opensolver` 가 끝까지 돌린다).
SUPPORTED_RECIPES = ("modal", "static", "harmonic", "random")


@dataclass
class Plan:
    """덱에 실제로 들어간 것과 빠진 것 — 요약 · 화면이 이 말을 그대로 쓴다."""

    applied: list[str] = field(default_factory=list)
    skipped: list[condition_model.Note] = field(default_factory=list)
    refused: list[condition_model.Note] = field(default_factory=list)
    text: str = ""
    #: 하중 줄들 — **선응력 모달이 그대로 다시 쓴다**(정적 단계에 같은 하중을 걸어야 한다).
    load_rows: list[str] = field(default_factory=list)
    #: 반력을 읽을 영역 → 절점 집합 이름. 축마다 집합이 다르면 [X, Y, Z] 이름이다(`None` 인
    #: 축은 0 — `_separate_reactions`). 그 구속이 버틴 힘이 답이다.
    reaction_sets: dict[str, str | list[str | None]] = field(default_factory=dict)
    #: 그 영역의 절점 전부 — 겹친 절점을 가를 때 · 강체 · 원격점 묶음의 몫을 셀 때 쓴다.
    reaction_nodes: dict[str, frozenset[int]] = field(default_factory=dict)
    #: 반력으로 찍을 집합 이름 → 절점(`*NODE PRINT`). 관성 · 하중의 몫도 집합마다 센다.
    printed_sets: dict[str, frozenset[int]] = field(default_factory=dict)
    #: 영역 → `.dat` 의 반력 합에 **더할** 벡터(N). ccx 의 RF 는 그 절점에 직접 걸린 외력을
    #: 빼고 낸다 — 가속도 · 중력이 반력 절점에 얹은 몫(강체 파트면 그 파트의 무게 전부)이
    #: 빠진다(`_inertia_offsets`).
    reaction_offsets: dict[str, list[float]] = field(default_factory=dict)
    #: 영역 → 종속 절점 → 3 x 3 — 본딩을 타고 온 힘의 몫(`add_shares`).
    reaction_shares: dict[str, dict[str, list[list[float]]]] = field(default_factory=dict)
    #: 변형체 면 구속의 반력 영역 → (막는 병진 자유도 수, 막는 전역 축). 겹친 절점을 축마다
    #: 가를 때 쓴다(`_separate_reactions`).
    reaction_holds: dict[str, tuple[int, Axes]] = field(default_factory=dict)
    #: 국부 좌표계가 걸린 절점 → (축 위의 점, 축 방향).
    #:
    #: **그 절점에서는 `*CLOAD` 의 자유도 번호도 국부로 읽힌다**(1 반경 · 2 접선 · 3 축) —
    #: CalculiX 가 `*TRANSFORM` 을 구속과 하중에 **함께** 적용한다. 전역 성분을 그대로 적으면
    #: 힘이 엉뚱한 방향으로 들어가고, 그 결과는 오류 없이 그럴듯하게 나온다(실측 2026-10-03:
    #: 베어링 하중이 구멍면에 걸릴 때 그 자리였다).
    local_frames: dict[int, tuple[list[float], list[float]]] = field(default_factory=dict)
    #: 원격 변위로 면을 묶은 원격점들(기준점 · 회전 절점) — 결과에서 빼야 한다(`_finish`).
    remote_points: list[int] = field(default_factory=list)
    #: 반력에 더할 몫(`reaction_offsets`)의 재료 — (더한 곳, 배율, 가속도, 회전, 하중 줄).
    #: 본딩의 구속식을 타고 온 힘에도 같은 몫이 있다(`add_shares`).
    pushes: list[tuple[dict[str, list[float]], float, list[float], list[Spin], list[str]]] = (
        field(default_factory=list)
    )
    #: 덱이 새로 세운 절점 — 탄성 지지의 땅 절점 · 볼트 예압의 기준점. 메시 밖이라 결과에서
    #: 뺀다(`_finish`). 다음에 세울 번호도 이것 다음이다.
    extra_nodes: list[int] = field(default_factory=list)
    tilted: dict[int, str] = field(default_factory=dict)
    """기운 좌표계의 변위가 구속식으로 걸린 절점 → 구속 이름 — 본딩과 겹치면 반력을 못 읽는다
    (`add_shares`)."""
    #: 덱이 새로 쓴 요소(스프링)의 마지막 번호 — 탄성 지지가 여럿이면 이어서 매긴다.
    last_element: int = 0
    #: 볼트 예압(`BoltSection`) — 기준점 · 구속식(모델), 조이는 단계의 줄(중력도 함께), 그
    #: 길이를 잠그는 줄. 정적은 「조인다 → 잠그고 다른 하중」 두 단계로 푼다(CompCore 계약의
    #: 차례 — Ansys 경로도 같다). 선응력 모달이 그대로 다시 쓴다.
    bolt_model: list[str] = field(default_factory=list)
    bolt_rows: list[str] = field(default_factory=list)
    bolt_locks: list[str] = field(default_factory=list)
    #: 볼트 이름 → 그 볼트만의 조이는 줄 · 잠그는 줄 — 정적 다단(판 2)에서 그 볼트를 조이는
    #: 케이스의 단계에만 넣는다(`_staged_steps`).
    bolt_tighten: dict[str, list[str]] = field(default_factory=dict)
    bolt_lock: dict[str, list[str]] = field(default_factory=dict)
    #: 정적 다단(판 2)의 케이스마다 — 이름 · 끝 단계(ccx `*STEP` 차례 = 총 시각) · 반력에 더할
    #: 몫. `boundary.json` 의 `cases` 이고, 추출이 케이스마다 결과를 이것으로 고른다.
    cases: list[dict[str, Any]] = field(default_factory=list)
    #: 하중 단계(CompCore ②, `history`)마다 — 이름 · ccx `*STEP` 차례 · 끝 시각(총 시각) ·
    #: 반력에 더할 몫. `boundary.json` 의 `steps` 이고 추출이 단계 끝마다 결과를 고른다.
    steps: list[dict[str, Any]] = field(default_factory=list)
    #: 큰 변형의 면 모멘트 — (하중 이름, 영역) → 그 면을 묶은 강체의 회전 절점
    #: (`_moment_bodies`).
    moment_rotators: dict[tuple[str, str], int] = field(default_factory=dict)
    #: 정적 다단의 **맨 단계들**(출력 요청 없이, NLGEOM 한 증분 — v1 선응력의 앞 정적과 같은
    #: 꼴)
    #: — 선응력 모달 · 랜덤이 그대로 앞에 둔다(`write_modal` 의 `static_steps`). 마지막 단계만
    #: 변위를 남긴다.
    static_steps: list[list[str]] = field(default_factory=list)
    #: 볼트 이름 → 결과에서 되읽을 것 — 기준점 집합 둘(① 끝 `BOLTnA` · 끝 `BOLTn`, 같은
    #: 절점이다)과 단면 앞쪽 집합 둘(`BOLTnCUTA` · `BOLTnCUT`), 예압의 꼴(`force` · `length`)과
    #: 값(N · mm), 볼트 축. `boundary.json` 의 `bolts` 다.
    bolt_report: dict[str, dict[str, Any]] = field(default_factory=dict)
    #: 고유치 단계 뒤에 붙인 **1 g 정적 단계의 방향**(랜덤 진동의 잔여 벡터) — 차례대로
    #: `.frd` 의 마지막 변위 블록들이다. 비었으면 붙이지 않았다.
    residual: list[tuple[float, float, float]] = field(default_factory=list)
    #: 조화 응답의 **잔여 벡터 하중**(차례대로) — 하중마다 정적 단계 · 거의 0 Hz 훑기 단계를
    #: 붙였다(`write_harmonic`). 이름 · 배율 표 · 위상(도). 추출이 `boundary.json` 에서
    #: 읽는다(`calculix/harmonic_read.py`).
    harmonic_loads: list[dict[str, Any]] = field(default_factory=list)


#: 탄성 · 압축 전용 지지 영역 → 절점마다 (맡은 넓이 mm², 면의 바깥 단위 법선) — 모델링이
#: 메시에서 셈한다.
Springs = dict[str, dict[int, tuple[float, tuple[float, float, float]]]]


@dataclass(frozen=True)
class BoltSection:
    """볼트 예압을 걸 **단면** — 볼트 바디의 요소를 축 가운데 평면의 앞뒤로 가르고, 앞쪽 요소가
    쓰던 경계 절점을 **새 절점으로 바꿔 두 쪽을 뗐다**(`pairs`). 덱이 짝마다 「앞 - 뒤 =
    -기준점 1번 자유도 x 축」 을 건다(`*EQUATION`) — 기준점이 곧 조임량이다.

    ccx 의 `*PRE-TENSION SECTION` 은 쓰지 않는다 — 사면체를 가르는 면은 계단 모양이라 모서리 ·
    꼭짓점으로만 닿는 요소가 원래 절점을 함께 쥔 채 남고, 예압이 그 길로 샌다(실측 ccx 2.21:
    예압 1000 N 에 고정 끝 반력이 요소 5 mm 315 N · 2.5 mm 80 N · 1.5 mm 46 N).
    """

    pairs: tuple[tuple[int, int], ...]
    """(뒤쪽에 남은 원래 절점, 앞쪽이 새로 쓰는 절점)."""
    point: tuple[float, float, float]
    axis: tuple[float, float, float]
    """단위 벡터 — 뒤에서 앞으로."""


@dataclass(frozen=True)
class RigidBody:
    """강체로 푸는 파트 하나 — 그 절점이 **기준점 하나를 따라** 움직인다(`*RIGID BODY`).

    요소는 남긴다 — 질량 · 관성이 거기서 나온다(Ansys 는 같은 몫을 `MASS21` 한 점에 싣는다).
    기준점은 무게중심이고, 회전 절점은 같은 자리에 겹쳐 둔다(CalculiX 는 회전 절점의 이동
    자유도로 회전을 나른다). 두 점은 `NALL` 밖에 두어 결과 파일에 안 나온다 — 회전 절점의
    「변위」 는 각(라디안)이라, 섞이면 최대 변위가 그 값을 집는다.
    """

    part: str
    """CAD 파트 이름(사람의 말)."""
    name: str
    """절점 집합 이름(덱의 말, ASCII)."""
    nodes: frozenset[int]
    ref: int
    rot: int
    point: tuple[float, float, float]
    joined: bool = False
    """강체 파트 여럿을 합친 묶음(`join_rigid`) — 두 구속의 반력을 가를 수 없다."""


@dataclass(frozen=True)
class ShellSection:
    """쉘 파트 하나 — 중간면의 삼각형과 두께 · 물성(`*SHELL SECTION`)."""

    part: str
    name: str
    """요소 집합 이름(덱의 말, ASCII)."""
    elements: list[tuple[int, list[int]]]
    thickness: float
    """mm."""
    material: Material


@dataclass(frozen=True)
class Tie:
    """두 면을 구속식으로 묶는다(`*TIE`) — 종(절점)을 주(요소면)에 거리 한도 안에서.

    쉘을 솔리드에 붙일 때(중간면은 맞닿은 솔리드 면에서 두께의 절반만큼 떨어져 있다)와, 따로
    메시한 솔리드끼리 본딩할 때(`bonding.py` — 메시가 맞지 않아도 된다) 쓴다.
    """

    contact: str
    name: str
    slave_nodes: frozenset[int]
    master_faces: list[tuple[int, str]]
    tolerance: float
    """mm — 이 거리 안의 종 절점만 묶는다(쉘은 두께의 절반보다 넉넉히, 본딩은 pinball)."""
    adjust: bool = False
    """종 절점을 주 면 위로 옮긴다(Mechanical 의 「Adjust to Touch」) — 초기 간극을 없앤다."""


@dataclass(frozen=True)
class Lever:
    """두 면을 **간극을 둔 채** 묶는다 — 종 절점마다 x · y · z 구속식 셋(`lever.py`,
    2026-11-20). 절점을 옮기지 않는다(`*TIE` 의 옮김은 얇은 요소를 뒤집고 질량을 늘렸다).

    덱 쓰기는 자리만 둔다 — 아무것도 쓰지 않는다. 식은 **덱을 다 쓴 뒤** `lever.apply` 가 그
    덱의 구속(고정 자유도 · 다른 구속식의 종속)을 읽고 넣는다. 칸 이름은 `Tie` 와 같다(묶음을
    세는 쪽이 둘을 같이 다룬다)."""

    contact: str
    name: str
    slave_nodes: frozenset[int]
    master_faces: list[tuple[int, str]]
    tolerance: float
    """mm — 이 거리 안의 종 절점만 묶는다(pinball)."""


@dataclass(frozen=True)
class Slide:
    """두 면을 **법선으로만** 묶는다 — 떨어지지 않고 미끄러진다(Mechanical 의 No Separation).

    종 절점마다 구속식 하나: 종 변위의 법선 성분 = 주 면(투영한 자리의 형상함수) 변위의 법선
    성분(`*EQUATION`). 접선은 자유다. 모달 · 조화의 마찰 · 무마찰 접촉을 Ansys 처럼 미끄러짐을
    허용해 풀 때 쓴다(`bonding.py`) — 접촉 쌍은 고유치에 안 들어간다.
    """

    contact: str
    name: str
    rows: tuple[tuple[int, tuple[float, float, float], tuple[tuple[int, float], ...]], ...]
    """(종 절점, 단위 법선, ((주 절점, 형상함수 값), …)) — 종마다 한 줄."""
    tolerance: float
    bonded: bool = False
    """**세 방향 다 묶는다**(본딩) — 쉘 ↔ 솔리드 본딩이 쓴다(2026-11-17). `*TIE` 는 쉘을 펼친
    3D 절점(중간면 ± 두께/2)을 모두 솔리드 면에 묶어, 두께만큼 떨어진 절점들이 **강체 회전을
    잡았다**(셸모델_시트받침조립 자유-자유 2.62 · 5.04 · 12.8 Hz). `*EQUATION` 은 원래 쉘 절점
    (펼친 절점의 평균 = 중간면)에 걸려 강체 운동과 맞는다."""
    equations: tuple[tuple[int, dict[tuple[int, int], float]], ...] = ()
    """(종 절점, 식 Σ c u = 0) — `rows` 로 못 적는 식(쉘끼리 — `bonding.sheet_equations`). 덱은
    자리만 두고 `lever.apply` 가 덱의 구속과 함께 넣는다."""

    @property
    def slave_nodes(self) -> frozenset[int]:
        return frozenset({row[0] for row in self.rows} | {row[0] for row in self.equations})

    def lines(self) -> list[str]:
        """`*EQUATION` — 첫 항(종속)은 법선 성분이 가장 큰 자유도다(계수가 0 에 가까우면
        안 된다). 한 줄에 넷까지 적는다. 본딩이면 종 절점의 x · y · z 를 하나씩 —
        u종 = Σ N·u주."""
        if self.bonded:
            return self._bonded_lines()
        out = ["*EQUATION"] if self.rows else []
        for slave, normal, masters in self.rows:
            first = max(range(3), key=lambda axis: abs(normal[axis]))
            terms = [(slave, first + 1, normal[first])]
            terms += [
                (slave, axis + 1, normal[axis])
                for axis in range(3)
                if axis != first and abs(normal[axis]) > 1e-12
            ]
            terms += [
                (node, axis + 1, -weight * normal[axis])
                for node, weight in masters
                for axis in range(3)
                if abs(weight * normal[axis]) > 1e-12
            ]
            out.append(str(len(terms)))
            for at in range(0, len(terms), 4):
                out.append(
                    ", ".join(
                        f"{node}, {dof}, {value:.10g}"
                        for node, dof, value in terms[at : at + 4]
                    )
                )
        return out

    def _bonded_lines(self) -> list[str]:
        out = ["*EQUATION"] if self.rows else []
        for slave, _, masters in self.rows:
            for dof in (1, 2, 3):
                terms = [(slave, dof, 1.0)] + [
                    (node, dof, -weight) for node, weight in masters if abs(weight) > 1e-12
                ]
                out.append(str(len(terms)))
                for at in range(0, len(terms), 4):
                    out.append(
                        ", ".join(
                            f"{node}, {axis}, {value:.10g}"
                            for node, axis, value in terms[at : at + 4]
                        )
                    )
        return out


#: 쉘 요소에 거는 압력의 **부호를 뒤집는** 표시(`_load_rows`). ccx 의 쉘 압력은 양수면 요소
#: 법선(모서리 1-2 x 1-3) **쪽으로** 민다 — 솔리드 면과 반대다(실측 2026-10-04: 바깥 법선과
#: 같은 쪽 요소에 양수를 걸었더니 브래킷이 +X 로 휘었다). 그래서 법선이 바깥 법선과 같은 쪽인
#: 요소에 부호를 뒤집어 건다.
SHELL_PRESSURE = "P"
SHELL_PRESSURE_FLIPPED = "P-"


def rigid_bodies(
    nodes: dict[int, tuple[float, float, float]],
    solids: dict[int, list[tuple[int, list[int]]]],
    picked: dict[str, int],
    centroids: dict[int, tuple[float, float, float]],
) -> list[RigidBody]:
    """파트 이름 → 솔리드 번호 를 강체 묶음으로. 기준점 번호는 메시 절점 다음부터 쓴다."""
    top = max(nodes) if nodes else 0
    made: list[RigidBody] = []
    for index, (part, entity) in enumerate(sorted(picked.items(), key=lambda pair: pair[1])):
        members = frozenset(node for _, ids in solids.get(entity, []) for node in ids)
        point = centroids.get(entity)
        if point is None and members:
            point = tuple(  # type: ignore[assignment]
                sum(nodes[node][axis] for node in members) / len(members) for axis in range(3)
            )
        made.append(
            RigidBody(
                part=part,
                name=f"RIGID{index + 1}",
                nodes=members,
                ref=top + 2 * index + 1,
                rot=top + 2 * index + 2,
                point=point or (0.0, 0.0, 0.0),
            )
        )
    return made


def _bound(rigid: tuple[RigidBody, ...] | list[RigidBody]) -> set[int]:
    """강체가 쥔 절점 전부 — 거기에는 구속 · 하중을 따로 걸지 않는다."""
    return {node for body in rigid for node in body.nodes}


def join_rigid(first: RigidBody, second: RigidBody) -> RigidBody:
    """강체 둘을 **한 강체로** — 본딩한 강체끼리(`bonding`)와 원격점 하나에 함께 묶인
    강체들(`_seat_rigid`)은 같은 움직임이다. 이름 · 기준점 번호는 앞의 것을 쓴다."""
    x, y, z = ((a + b) / 2 for a, b in zip(first.point, second.point, strict=True))
    return replace(
        first,
        part=f"{first.part} · {second.part}",
        nodes=first.nodes | second.nodes,
        point=(x, y, z),
        joined=True,
    )


def _owners(
    members: set[int], rigid: tuple[RigidBody, ...] | list[RigidBody]
) -> list[RigidBody]:
    """그 절점을 **다** 쥔 강체들 — 하나라도 강체 밖이면 빈 목록(변형체 면이다)."""
    found = [body for body in rigid if members & body.nodes]
    return found if found and members <= set().union(*(one.nodes for one in found)) else []


def _seat_rigid(
    rigid: tuple[RigidBody, ...] | list[RigidBody],
    held_nodes: dict[str, set[int]],
    given: condition_model.Conditions,
    nodes: dict[int, tuple[float, float, float]],
    centers: dict[str, tuple[float, float, float]] | None,
    length_mm: float,
    plan: Plan,
) -> list[RigidBody]:
    """강체 파트의 기준점을 **원격 변위의 원격점에 세운다**. 여럿에 걸친 회전은 한 강체로
    합친다.

    회전이 0 으로 막혔으면 기준점이 어디든 답이 같아 무게중심 그대로 둔다. 회전이 있거나
    자유면 이동 성분은 원격점의 것이다 — 무게중심에 두면 엉뚱한 축으로 돈다.

    강체 파트 여럿에 걸친 원격 변위가 회전을 주거나 **자유로운 성분이 있으면** 그 파트들은
    원격점 하나를 따라 함께 움직인다(`conditions.moves_together`, Ansys 경로와 같다) — 합친
    강체 하나가 그 움직임이고 큰 회전에서도 맞다. 여섯 성분이 다 정해졌고 회전이 0 이면
    파트마다 따로 묶어도 답이 같다.
    """
    made = list(rigid)
    if not made:
        return made
    for rule in given.constraints:
        owners = _owners(held_nodes.get(rule.region) or set(), made)
        if rule.kind != "remote_displacement" or len(owners) < 2:
            continue
        if condition_model.moves_together(rule) or any(rule.rotations[:3]):
            joined = owners[0]
            for other in owners[1:]:
                joined = join_rigid(joined, other)
            made = [
                joined if one is owners[0] else one
                for one in made
                if one is owners[0] or not any(one is other for other in owners[1:])
            ]
    for at, body in enumerate(made):
        locked = False
        points: list[tuple[float, float, float]] = []
        for rule in given.constraints:
            owners = _owners(held_nodes.get(rule.region) or set(), made)
            if not any(one is body for one in owners):
                continue
            if rule.kind == "fixed_support" or (
                rule.kind == "remote_displacement"
                and all(one == 0 for one in rule.rotations[:3])
            ):
                locked = True
            elif rule.kind == "remote_displacement" and any(
                one is not None for one in rule.components[:3]
            ):
                point = (
                    body.point
                    if len(owners) > 1
                    else _remote_point(
                        rule, held_nodes[rule.region], given, nodes, centers or {}, length_mm
                    )
                )
                if all(math.dist(point, one) > 1e-6 for one in points):
                    points.append(point)
        if locked or not points:
            continue
        if len(points) > 1:
            plan.refused.append(
                condition_model.Note(
                    f"강체 파트 「{body.part}」",
                    "원격점이 서로 다른 원격 변위가 둘 이상 걸려 있고 회전이 막히지 "
                    "않았습니다 — 기준점 하나로는 걸 수 없습니다. 원격점을 같은 좌표계 "
                    "원점에 두거나 한 구속으로 합치세요.",
                )
            )
            continue
        if math.dist(points[0], body.point) > 1e-6:
            made[at] = replace(body, point=points[0])
    return made


def _finish(
    lines: list[str],
    rigid: tuple[RigidBody, ...] | list[RigidBody],
    shells: tuple[ShellSection, ...] | list[ShellSection] = (),
    *,
    points: bool = False,
) -> str:
    """덱 글을 맺는다. 강체가 있으면 결과를 **메시 절점(`NALL`)만** 내게 한다 — 기준점 ·
    회전 절점이 결과에 섞이지 않게(`RigidBody` 참고). 쉘이 있으면 **펼친 채로**(`OUTPUT=3D`)
    낸다 — `OUTPUT=2D` 는 응력을 중간면에서 내서 굽힘이 빠진다.

    **솔버가 셈한 전체 질량을 `.dat` 에 적게 한다**(`*EL PRINT … EMAS`, 첫 단계 — 2026-11-17).
    덱의 밀도 · 형상이 그대로 든 값이라, 모델링이 셈한 질량과 견주면 단위가 어긋난 것이
    보인다(`tables.model_mass`). 솔리드 · 쉘 요소 묶음만 — 스프링 · 간극 요소는 질량이 없다."""
    lines = _with_mass_print(lines)
    if shells:
        # 펼친 채로 낸다 — 겉면 응력이 거기 있다. 원래 쉘 절점으로 접는 일은 결과를 읽을 때
        # 한다(`frd.fold_shells`). 그때 우리 메시 밖의 절점(펼친 것 · 강체 기준점)은 빠진다.
        lines = [
            "*NODE FILE, OUTPUT=3D"
            if line == "*NODE FILE"
            else "*EL FILE, OUTPUT=3D"
            if line == "*EL FILE"
            else line
            for line in lines
        ]
    elif rigid or points:
        # 원격 변위의 원격점도 같다 — 회전 절점의 「변위」 가 각(라디안)이다.
        lines = ["*NODE FILE, NSET=NALL" if line == "*NODE FILE" else line for line in lines]
    return "\n".join(lines) + "\n"


#: 솔버가 셈한 질량을 적을 요소 묶음 — 솔리드 · 쉘 요소 묶음 전부(`_finish`).
MASS_SET = "EMASS"
_MASSIVE = re.compile(r"^\*ELEMENT,\s*TYPE=(C3D\w*|S\d\w*),\s*ELSET=(\w+)", re.IGNORECASE)


def _with_mass_print(lines: list[str]) -> list[str]:
    """첫 `*STEP` 앞에 질량 묶음, 첫 `*END STEP` 앞에 `*EL PRINT … EMAS` 를 넣는다. 묶을
    요소가 없거나 이미 넣었으면 그대로."""
    sets = list(dict.fromkeys(m.group(2) for line in lines if (m := _MASSIVE.match(line))))
    if not sets or any(line.startswith(f"*ELSET, ELSET={MASS_SET}") for line in lines):
        return lines
    start = next(
        (at for at, line in enumerate(lines) if line.upper().startswith("*STEP")), None
    )
    if start is None:
        return lines
    end = next(
        (at for at, line in enumerate(lines) if at > start and line.upper() == "*END STEP"),
        None,
    )
    if end is None:
        return lines
    members = [", ".join(sets[at : at + 8]) for at in range(0, len(sets), 8)]
    return [
        *lines[:start],
        f"*ELSET, ELSET={MASS_SET}",
        *members,
        *lines[start:end],
        f"*EL PRINT, ELSET={MASS_SET}, TOTALS=ONLY",
        "EMAS",
        *lines[end:],
    ]


def write_modal(
    *,
    nodes: dict[int, tuple[float, float, float]],
    solids: dict[int, list[tuple[int, list[int]]]],
    body_of: dict[str, int],
    materials: list[Material],
    held_nodes: dict[str, set[int]],
    given: condition_model.Conditions,
    shapes: dict[str, dict[str, Any]] | None = None,
    contact_faces: dict[str, list[tuple[int, str]]] | None = None,
    preload: list[str] | None = None,
    element_size_mm: float = 1.0,
    modes: int,
    second_order: bool,
    rigid: tuple[RigidBody, ...] | list[RigidBody] = (),
    shells: tuple[ShellSection, ...] | list[ShellSection] = (),
    ties: Sequence[Tie | Slide | Lever] = (),
    centers: dict[str, tuple[float, float, float]] | None = None,
    length_mm: float = 1.0,
    springs: Springs | None = None,
    stress_mpa: float = 1.0,
    bolt_stage: tuple[list[str], list[str], list[str]] | None = None,
    residual: Sequence[tuple[float, float, float]] = (),
    stress: bool = False,
    static_steps: list[list[str]] | None = None,
    bolt_model: list[str] | None = None,
) -> Plan:
    """모달 덱. 구속 · 물성 · 고유치 단계까지.

    `stress` 면 고유치 단계 · 잔여 벡터 정적 단계에 **응력도 적는다**(랜덤 진동의 상당응력 1σ
    재료 — `random_read`).

    `residual` 을 주면(랜덤 진동) 고유치 단계 뒤에 **방향마다 1 g 정적 단계**를 하나씩 붙인다 —
    모드 중첩이 빠뜨린 모드의 정적 몫(잔여 벡터)을 셈할 재료다(`random_vibration`). 선응력 ·
    비선형 접촉이 있으면 붙이지 않는다(`Plan.residual` 이 비어 있다) — 그 정적 단계는 선형
    섭동이 아니라 다시 비선형으로 풀린다.

    `contact_faces` 를 주면 **접촉 쌍을 쓴다**(메시를 쪼개지 않은 경우). `preload` 를 주면 그
    줄들로 **비선형 정적 단계를 앞에 두고** 그 상태에서 모드를 뽑는다(`*STEP, PERTURBATION`) —
    조여 놓은 상태의 공진을 보는 길이고, 접촉이 열리고 닫히는 것이 거기서 결정된다.

    `held_nodes` 는 **영역 이름 → 절점**이다 — 면 지문을 푼 결과를 부른 쪽에서 넣어 준다
    (그 매칭은 `app/core/regions` 가 하고, 솔버를 모른다). `centers` 는 영역 → **CAD 가 잰
    면적 중심**(mm, 원격점 자리)이고, `length_mm` 은 선언된 단위계의 길이 1 이 몇 mm 인가다 —
    강제 변위의 크기가 그 단위로 온다(덱은 mm 다).
    """
    plan = Plan()
    rigid = _seat_rigid(rigid, held_nodes, given, nodes, centers, length_mm, plan)
    lines = _head(nodes, solids, body_of, materials, plan, second_order, rigid, shells, ties)
    lines += _holds(
        held_nodes,
        given,
        plan,
        shapes,
        rigid,
        nodes,
        centers,
        length_mm,
        springs,
        stress_mpa,
        _top_element(solids, shells),
        penalty=contact_stiffness(materials, element_size_mm),
    )

    if contact_faces is None:
        # 메시를 쪼개 붙였다(절점 공유) — 그 사실을 적어 둔다. 조용히 두면 사람은 마찰이
        # 모델에 들어갔다고 읽는다.
        for pair in given.contacts:
            if pair.kind in LINEARIZED_CONTACTS:
                why = "맞닿은 면의 절점을 공유시켜 **붙은 것으로** 풀었습니다"
                if pair.kind in NONLINEAR_CONTACTS:
                    # **CalculiX 는 고유치에 접촉을 넣지 않는다**(실측 2026-10-03: 접촉 쌍을
                    # 넣으면 바디가 떠서 강체 모드 6개가 나온다). 그래서 붙여서 푼다. Ansys 도
                    # 닫힌 마찰 접촉을 모달에서 붙여 풀지만 **벌칙 강성만큼 물러** 1차 27,940.6
                    # (접착) → 26,472.8 Hz(마찰), 5.3% 낮다 — 이 경로의 주파수가 그만큼 높게
                    # 나올
                    # 수 있다. (이 갈래는 옛 방식 `CALCULIX_BONDING=shared` 다 — 기본은
                    # `bonding.py`.)
                    why += (
                        " — CalculiX 는 고유치 해석에 접촉을 넣지 않습니다. Ansys 는 같은 마찰"
                        " 접촉을 벌칙 강성으로 붙여 풀어 주파수가 조금 낮게 나옵니다"
                        "(실측 5.3%)."
                    )
                else:
                    why += "(본딩은 두 솔버가 같은 답을 냅니다 — 실측 0.23%)."
                plan.skipped.append(
                    condition_model.Note(f"접촉 「{pair.name}」({pair.kind})", why)
                )
                continue
            plan.refused.append(
                condition_model.Note(
                    f"접촉 「{pair.name}」({pair.kind})", "모르는 접촉입니다."
                )
            )
    else:
        lines += contact_block(
            given.contacts,
            contact_faces,
            plan,
            nonlinear=bool(preload or static_steps),
            stiffness=contact_stiffness(materials, element_size_mm),
        )

    staged = bool(static_steps)
    for load in [] if preload or bolt_stage or staged else given.loads:
        # 모달은 하중으로 답이 바뀌지 않는다 — Ansys 쪽과 같은 말을 적는다. **선응력 모달은
        # 다르다** — 그 하중이 앞 정적 단계에서 구조를 조여 답을 바꾼다.
        plan.skipped.append(
            condition_model.Note(
                f"하중 「{load.name}」({load.kind})", "모달에서는 하중이 답을 바꾸지 않습니다."
            )
        )

    # 영역별 메시 힌트는 **메시를 만들 때** 걸린다(`build.py` 의 `_local_sizes`) — 덱에는
    # 남지 않으므로 여기서 할 일이 없다. 못 걸린 힌트는 그 자리에서 경고로 적는다.

    if staged:
        # **정적 다단 → 모드**(판 2 의 사슬) — 앞 정적 케이스들을 차례로 풀고(`write_static` 의
        # 맨 단계, 하중은 이어지지 않는다) 그 끝 상태에서 선형화해 모드를 뽑는다.
        lines += bolt_model or []
        for step in static_steps or []:
            lines += step
        lines += ["*STEP, PERTURBATION"]
    elif preload or bolt_stage:
        if bolt_stage:
            # **볼트를 먼저 조인다** — 단면 · 기준점은 모델 줄이라 단계보다 앞이다. 그다음 그
            # 길이를 잠그고 나머지 하중을 건다(정적 덱과 같은 차례 — `_bolt_blocks`).
            model, rows, locks = bolt_stage
            lines += model
            lines += ["*STEP, NLGEOM", "*STATIC", "1.0, 1.0", *rows, "*END STEP"]
        else:
            locks = []
        # **① 비선형 정적** — 접촉이 닫히고 마찰이 걸리고 하중이 구조를 조인다.
        lines += ["*STEP, NLGEOM", "*STATIC", "1.0, 1.0"]
        lines += locks
        lines += preload or []
        lines += ["*NODE FILE", "U", "*END STEP"]
        # **② 그 상태에서 선형화해 모드를 뽑는다.** `PERTURBATION` 이 앞 단계의 강성(응력 ·
        # 접촉)을 물고 간다 — 물고 가는지는 **재 봐야 안다**(안 물면 선형 모달과 같은 값이
        # 나오고, 그것은 오류 없이 그럴듯하다).
        lines += ["*STEP, PERTURBATION"]
    else:
        lines += ["*STEP"]
    lines += [
        # SPOOLES — 데비안 패키지가 함께 깔아 주는 희소 솔버. ARPACK 로 고유치를 뽑는다.
        "*FREQUENCY, SOLVER=SPOOLES",
        f"{modes}",
        "*NODE FILE",
        "U",
        *(["*EL FILE", "S"] if stress else []),
        "*END STEP",
    ]
    if (
        residual
        and not (preload or bolt_stage or staged)
        and "*CONTACT PAIR" not in "\n".join(lines)
    ):
        # **잔여 벡터 재료** — 지지부를 그 방향으로 1 g 가속하면 몸은 반대로 눌린다(가속도
        # 하중과 같은 관성 — `_inertia_rows`). 앞 단계의 하중은 없다(`OP=NEW`).
        elsets = _elsets(body_of, shells)
        for direction in residual:
            lines += [
                "*STEP",
                "*STATIC",
                "*DLOAD, OP=NEW",
                *(
                    f"{elset}, GRAV, {STANDARD_GRAVITY:.8g}, {-direction[0]:.8g},"
                    f" {-direction[1]:.8g}, {-direction[2]:.8g}"
                    for elset in elsets
                ),
                "*NODE FILE",
                "U",
                *(["*EL FILE", "S"] if stress else []),
                "*END STEP",
            ]
            plan.residual.append(direction)
    plan.text = _finish(
        lines,
        rigid,
        shells,
        points=bool(plan.remote_points or plan.extra_nodes or bolt_stage or bolt_model),
    )
    return plan


def _material_lines(name: str, material: Material) -> list[str]:
    """`*MATERIAL` 한 벌 — 단면(솔리드 · 쉘)은 부른 쪽이 붙인다."""
    modulus_mpa = material.youngs_modulus_pa / units.STRESS_UNITS["mpa"]
    density_tonne_mm3 = material.density_kg_m3 / units.DENSITY_UNITS["tonne/mm3"]
    return [
        f"*MATERIAL, NAME={name}",
        "*ELASTIC",
        f"{modulus_mpa:.8g}, {material.poisson_ratio:.6g}",
        *_plastic_lines(material),
        "*DENSITY",
        f"{density_tonne_mm3:.8g}",
    ]


def _plastic_lines(material: Material) -> list[str]:
    """`*PLASTIC`(등방 경화, von Mises) — 한 줄에 (진응력 MPa, 진소성변형률). **ccx 는 응력이
    먼저다**(CompCore 표는 [ε_p, σ]). 이선형은 두 행(`Plastic.rows` — 끝을 멀리 둔다). 탄성이면
    빈 목록."""
    if material.plastic is None:
        return []
    scale = units.STRESS_UNITS["mpa"]
    return [
        "*PLASTIC",
        *(
            f"{stress / scale:.8g}, {strain:.8g}"
            for strain, stress in material.plastic.rows(material.youngs_modulus_pa)
        ),
    ]


def _material_block(entity: int, material: Material) -> list[str]:
    """선형 탄성 + 밀도. **SI → mm · tonne · N 으로 옮긴다.**

    물성은 늘 SI 로 들고 다닌다(`app/core/materials.py`) — 여기서만 계를 바꾼다. 곱수를 손으로
    적지 않고 **`units` 의 표에서 끌어온다**: 단위 환산의 정본은 한 곳이어야 한다. 이 자리가
    틀리면 오류가 아니라 **그럴듯한 주파수**가 나온다(10³ 배씩 갈린다).
    """
    name = f"M{entity}"
    return [
        *_material_lines(name, material),
        f"*SOLID SECTION, ELSET=E{entity}, MATERIAL={name}",
    ]


def _nset(name: str, members: set[int]) -> list[str]:
    """절점 집합. **한 줄에 몰아 쓰면 CalculiX 가 못 읽는다** — 열여섯 개씩 끊는다."""
    ordered = sorted(members)
    lines = [f"*NSET, NSET={name}"]
    for start in range(0, len(ordered), 16):
        lines.append(", ".join(str(one) for one in ordered[start : start + 16]))
    return lines


#: 걸 수 있는 하중 — 압력(면 법선) · 힘(면 절점에 분배) · 베어링(원통면의 반쪽) · 모멘트(면
#: 절점에 회전 분포) · 가속도 · 중력(몸 전체의 관성력).
#: **회전 속도**는 몸 전체의 원심력(`*DLOAD … CENTRIF`), **볼트 예압**은 볼트 바디를 갈라
#: 그 사이를 조임량으로 묶는 구속식(`*EQUATION`, `BoltSection`)으로 건다(2026-10-26 — 전에는
#: 「못 거는 하중」 이었다).
SUPPORTED_LOADS = (
    "pressure",
    "force",
    "bearing",
    "moment",
    "acceleration",
    "standard_earth_gravity",
    "rotational_velocity",
    "bolt_pretension",
)
#: 모멘트 단위 → N·mm(덱의 계). CAD 는 선언한 계로 적는다(mm 계 N*mm · SI N*m).
MOMENT_UNITS = {
    "n*mm": 1.0,
    "n·mm": 1.0,
    "n.mm": 1.0,
    "nmm": 1.0,
    "n*m": 1000.0,
    "n·m": 1000.0,
    "n.m": 1000.0,
    "nm": 1000.0,
}
#: 가속도 단위 → mm/s²(덱의 계) — 결과의 가속도(`excitation`)와 같은 표.
ACCELERATION_UNITS = excitation.ACCELERATION_MM_S2
#: 표준 중력(mm/s²).
STANDARD_GRAVITY = 9806.65
#: 몸 전체에 거는 하중 — 반력 절점에 얹힌 몫을 되돌려야 한다(`_inertia_offsets`).
INERTIAL_LOADS = ("acceleration", "standard_earth_gravity")

#: C3D10 · C3D4 의 면 번호 → 모서리 절점 자리(1부터). CalculiX 가 쓰는 순서다 —
#: 틀리면 압력이 **엉뚱한 면에** 걸리고, 그 결과는 오류 없이 그럴듯하게 나온다.
TET_FACES = {
    "P1": (0, 1, 2),
    "P2": (0, 3, 1),
    "P3": (1, 3, 2),
    "P4": (2, 3, 0),
}


def write_static(
    *,
    nodes: dict[int, tuple[float, float, float]],
    solids: dict[int, list[tuple[int, list[int]]]],
    body_of: dict[str, int],
    materials: list[Material],
    held_nodes: dict[str, set[int]],
    load_nodes: dict[str, set[int]],
    load_faces: dict[str, list[tuple[int, str]]],
    load_areas: dict[str, dict[int, float]],
    given: condition_model.Conditions,
    shapes: dict[str, dict[str, Any]] | None = None,
    contact_faces: dict[str, list[tuple[int, str]]] | None = None,
    element_size_mm: float = 1.0,
    second_order: bool,
    rigid: tuple[RigidBody, ...] | list[RigidBody] = (),
    shells: tuple[ShellSection, ...] | list[ShellSection] = (),
    ties: Sequence[Tie | Slide | Lever] = (),
    centers: dict[str, tuple[float, float, float]] | None = None,
    length_mm: float = 1.0,
    large_deflection: bool = False,
    substeps: int | None = None,
    masters: set[str] | frozenset[str] = frozenset(),
    springs: Springs | None = None,
    stress_mpa: float = 1.0,
    bolts: dict[str, BoltSection | str] | None = None,
    pairing: str = "SURFACE TO SURFACE",
    average_force: float | None = None,
) -> Plan:
    """정적 덱. **하중이 답을 만든다** — 하나도 못 걸면 전부 0 이 나오고, 그 그림은
    「해석이 됐다」 처럼 보인다. 그래서 하중이 없으면 거절한다.

    `load_faces` 는 영역 → [(요소 번호, 면 이름)] 이고 압력에 쓴다. `load_areas` 는 영역 →
    {절점: 분담 면적} 이고 힘을 나눌 때 쓴다 — 부른 쪽(`build.py`)이 메시에서 만들어 준다.

    `large_deflection`(화면의 「큰 변형」)이면 기하 비선형(`NLGEOM`)으로 증분을 밟는다 —
    Ansys 의 `LargeDeflection` 과 같은 자리다. 기본 솔버가 CalculiX 가 된 뒤(2026-10-08)로는
    이것을 안 받으면 그 체크가 조용히 무시된다. `substeps`(CAD 의 「초기 부단계 수」)가 있으면
    비선형 단계의 첫 증분을 1/그 수로 잡는다 — 없으면 0.1(열 걸음).

    `pairing` 은 접촉 쌍의 꼴이다 — 마찰면을 갈라 요소면이 짝 맞으면 절점-면이 잘 수렴한다
    (`build._open_interfaces`). `average_force`(N)를 주면 비선형 단계마다 수렴 판정의 평균 힘을
    그 값으로 둔다(`*CONTROLS` 의 넷째 칸 — `build._average_force`).
    """
    plan = Plan()
    rigid = _seat_rigid(rigid, held_nodes, given, nodes, centers, length_mm, plan)
    lines = _head(nodes, solids, body_of, materials, plan, second_order, rigid, shells, ties)
    lines += _holds(
        held_nodes,
        given,
        plan,
        shapes,
        rigid,
        nodes,
        centers,
        length_mm,
        springs,
        stress_mpa,
        _top_element(solids, shells),
        penalty=contact_stiffness(materials, element_size_mm),
        unilateral=True,
    )
    lines += _separate_reactions(plan)
    lines += _bolt_blocks(given, bolts, plan, nodes, rigid)
    if large_deflection:
        lines += _moment_bodies(given, load_nodes, held_nodes, nodes, rigid, centers, plan)
    # 압축 전용 지지의 간극은 열리고 닫힌다 — 접촉처럼 증분으로 푼다.
    nonlinear = large_deflection or any(
        one.startswith("compression_only:") for one in plan.applied
    )
    # **소성은 증분으로 푼다**(CompCore ②) — 한 증분이면 항복을 넘는 하중을 한 번에 건다.
    # 기하 비선형(NLGEOM)은 지금처럼 큰 변형 · 접촉 · 압축 전용이 정한다.
    plastic = any(one.plastic is not None for one in materials)
    if contact_faces is not None:
        nonlinear = nonlinear or any(one.kind in NONLINEAR_CONTACTS for one in given.contacts)
        lines += contact_block(
            given.contacts,
            contact_faces,
            plan,
            nonlinear=True,
            stiffness=contact_stiffness(materials, element_size_mm),
            masters=masters,
            pairing=pairing,
        )
    else:
        # 접촉 쌍을 안 쓰면 절점 공유로 붙였다. 접촉 쌍을 쓰면(위) 마찰은 마찰대로 걸렸으니
        # 「붙은 것으로」 라고 적으면 거짓말이다 — 그 말은 이 갈래에서만 한다.
        for pair in given.contacts:
            if pair.kind in LINEARIZED_CONTACTS:
                plan.skipped.append(
                    condition_model.Note(
                        f"접촉 「{pair.name}」({pair.kind})",
                        "맞닿은 면의 절점을 공유시켜 **붙은 것으로** 풀었습니다.",
                    )
                )
                continue
            plan.refused.append(
                condition_model.Note(
                    f"접촉 「{pair.name}」({pair.kind})", "모르는 접촉입니다."
                )
            )

    cases = given.static_cases()
    timeline = history.of(given) if len(cases) == 1 else None
    if timeline is not None:
        # **하중 단계(CompCore ②)** — 케이스 하나 안의 단계 · 하중 이력.
        lines += _history_steps(
            timeline,
            given.loads,
            plan,
            geometric=nonlinear,
            incremental=nonlinear or plastic,
            average_force=average_force,
            plastic=plastic,
            load=lambda one: _load_rows(
                one,
                load_faces,
                load_areas,
                load_nodes,
                nodes,
                shapes,
                plan.local_frames,
                _elsets(body_of, shells),
                given.frames,
                length_mm,
                rotators=plan.moment_rotators,
            ),
            offsets=lambda pull, spins, rows: _case_offsets(
                plan, pull, spins, rows, nodes, solids, body_of, materials, shells
            ),
        )
        if not any(one.kind != "bolt_pretension" for one in given.loads) and not (
            given.drives or plan.bolt_rows
        ):
            plan.refused.append(
                condition_model.Note(
                    "정적 해석", "하중도 강제 변위도 없습니다 — 전부 0 이 나옵니다."
                )
            )
        plan.text = _finish(
            lines, rigid, shells, points=bool(plan.remote_points or plan.extra_nodes)
        )
        return plan
    if len(cases) > 1:
        # **정적 다단**(판 2 의 사슬 — 볼트가 아닌 앞 정적). 케이스가 하나면 아래의 길 그대로다
        # (v1 덱이 한 글자도 안 바뀐다).
        lines += _staged_steps(
            cases,
            plan,
            nonlinear=nonlinear,
            plastic=plastic,
            substeps=substeps,
            average_force=average_force,
            load=lambda one: _load_rows(
                one,
                load_faces,
                load_areas,
                load_nodes,
                nodes,
                shapes,
                plan.local_frames,
                _elsets(body_of, shells),
                given.frames,
                length_mm,
                rotators=plan.moment_rotators,
            ),
            offsets=lambda pull, spins, rows: _case_offsets(
                plan, pull, spins, rows, nodes, solids, body_of, materials, shells
            ),
        )
        if not any(case.loads for case in cases) and not given.drives:
            plan.refused.append(
                condition_model.Note(
                    "정적 해석", "하중도 강제 변위도 없습니다 — 전부 0 이 나옵니다."
                )
            )
        plan.text = _finish(
            lines, rigid, shells, points=bool(plan.remote_points or plan.extra_nodes)
        )
        return plan

    # **비선형(접촉 · 큰 변형)은 증분으로 푼다** — 한 번에 걸면 접촉이 열린 채 수렴하지
    # 못한다.
    step = ["*STEP, NLGEOM" if nonlinear else "*STEP", "*STATIC"]
    if nonlinear or plastic:
        step.append(f"{1 / substeps:.6g}, 1.0" if substeps else "0.1, 1.0")
        if average_force:
            # R_n · C_n · q_0 · **q_u** · R_p · ε · C_ε · R_l — 넷째만 바꾸고 나머지는 ccx 의
            # 기본값이다.
            step[1:1] = [
                "*CONTROLS, PARAMETERS=FIELD",
                f"0.005, 0.01, , {average_force:.6g}, 0.02, 1e-5, 1e-3, 1e-8",
            ]
    applied_loads = sum(1 for one in plan.applied if one.startswith("bolt_pretension:"))
    pull = [0.0, 0.0, 0.0]
    spins: list[Spin] = []
    main: list[str] = []
    # 케이스 하나 — 판 1 이면 `given.loads` 그대로, 판 2 의 앞 정적 하나(선응력)면 그 케이스의
    # 것.
    for load in cases[0].loads:
        if load.kind == "bolt_pretension":
            continue  # 단면 · 단계를 위에서 세웠다(`_bolt_blocks`).
        rows, why = _load_rows(
            load,
            load_faces,
            load_areas,
            load_nodes,
            nodes,
            shapes,
            plan.local_frames,
            _elsets(body_of, shells),
            given.frames,
            length_mm,
            rotators=plan.moment_rotators,
        )
        if why is not None:
            plan.refused.append(why)
            continue
        if plan.bolt_rows and load.kind == "standard_earth_gravity":
            # **중력은 조일 때도 있다** — 볼트와 함께 ① 에 걸고 ② 로 그대로 넘긴다. Ansys 도
            # 중력은 단계마다 끄지 못해 두 단계에 다 걸린다(`mechanical.build._apply_loads`).
            plan.bolt_rows += rows
        else:
            main += rows
            plan.load_rows += rows
        plan.applied.append(f"{load.kind}:{load.region}")
        applied_loads += 1
        if load.kind in INERTIAL_LOADS:
            pull = [
                mine + theirs for mine, theirs in zip(pull, _gravity_of(rows), strict=True)
            ]
        spin = _spin_of(rows) if load.kind == "rotational_velocity" else None
        if spin is not None:
            spins.append(spin)
    if plan.bolt_rows:
        # **① 볼트를 조인다** — 다른 하중 없이(중력만 함께). ② 에서 그 길이를 잠그고 나머지를
        # 건다(CompCore 계약: 「먼저 체결한 뒤 그 길이를 고정한 상태에서 다른 하중을
        # 적용합니다」 — Ansys 경로도 같은 두 단계다). 강제 변위는 모델 줄이라 ① 부터 걸린다
        # (Ansys 도 변위는 첫 단계부터 건다).
        lines += [*step, *plan.bolt_rows, *_bolt_prints(plan, "A"), "*END STEP"]
    lines += [*step, *plan.bolt_locks, *main]
    if plan.printed_sets:
        # ccx 의 RF 는 그 절점에 직접 걸린 외력을 빼고 낸다 — 관성 하중의 몫과 압력 · 힘의 몫을
        # 둘 다 되돌린다. 찍는 집합마다 세고, 영역은 축마다 제 집합의 성분을 갖는다.
        inertia = (
            _inertia_offsets(
                plan.printed_sets, pull, nodes, solids, body_of, materials, shells, spins
            )
            if any(pull) or spins
            else {}
        )
        pushed = _load_offsets(
            plan.printed_sets, plan.load_rows, nodes, solids, shells, plan.local_frames
        )
        zero = [0.0, 0.0, 0.0]
        for region, names in plan.reaction_sets.items():
            row = names if isinstance(names, list) else [names, names, names]
            vector = [
                inertia.get(name, zero)[axis] + pushed.get(name, zero)[axis] if name else 0.0
                for axis, name in enumerate(row)
            ]
            if any(vector):
                plan.reaction_offsets[region] = vector
        plan.pushes.append((plan.reaction_offsets, 1.0, pull, spins, plan.load_rows))

    # **변위로 당기는 시험은 하중이 없어도 답이 있다**(`Conditions.drives`) — 그립 고정 ·
    # 그립 강제 변위. 둘 다 없을 때만 막는다.
    if not applied_loads and not given.drives:
        plan.refused.append(
            condition_model.Note(
                "정적 해석", "하중도 강제 변위도 없습니다 — 전부 0 이 나옵니다."
            )
        )

    for nset in plan.printed_sets:
        # **반력 합** — 그 구속이 버틴 힘. `TOTALS=ONLY` 면 `.dat` 에 합만 찍힌다(절점마다
        # 찍으면 수천 줄이다). 증분마다 찍히므로 마지막 것을 읽는다. **전역 성분으로
        # 찍는다**(`GLOBAL=YES`) — 원통 지지와 절점을 나눈 고정면이면 그 절점은 국부 좌표계라,
        # 안 그러면 반경 · 접선 · 축 성분이 X · Y · Z 에 섞여 더해진다.
        lines += [f"*NODE PRINT, NSET={nset}, TOTALS=ONLY, GLOBAL=YES", "RF"]
    lines += _bolt_prints(plan, "")
    if plan.reaction_sets:
        logger.info("반력 자리 %s", plan.reaction_sets)
    lines += [
        "*NODE FILE",
        "U",
        # 응력 · 변형률은 요소에서 나와 절점으로 외삽된다 — `.frd` 의 STRESS · TOSTRAIN
        # 블록이 그것이다. 변형률은 **측정점에서 스트레인 게이지와 견주는 값**이다.
        "*EL FILE",
        "S, E, PEEQ" if plastic else "S, E",
        "*END STEP",
    ]
    plan.text = _finish(
        lines, rigid, shells, points=bool(plan.remote_points or plan.extra_nodes)
    )
    return plan


def _history_steps(
    timeline: history.History,
    loads: list[condition_model.Load],
    plan: Plan,
    *,
    geometric: bool,
    incremental: bool,
    average_force: float | None,
    plastic: bool,
    load: Any,
    offsets: Any,
) -> list[str]:
    """**하중 단계**(CompCore ② — `history`) — 단계마다 `*STEP`, 하중은 모두 총 시각 배율표
    (`*AMPLITUDE, TIME=TOTAL TIME`)를 따른다.

    단계마다 `*CLOAD, OP=NEW` · `*DLOAD, OP=NEW` 로 거둔 뒤 같은 하중을 배율표와 함께 다시
    쓴다 — 배율표가 값을 정하므로 이어진 하중이 단계 사이에서 어떻게 넘어가는지에 기대지
    않는다. 볼트는 첫 단계에서 조이고 둘째 단계부터 그 길이로 잠근다(`*BOUNDARY, FIXED` 는
    다음 단계로 넘어간다). 강제 변위는 모델 줄이라 첫 단계에서 오르고 유지한다(Ansys 와
    같다). 단계 끝마다 반력 · 볼트 힘 · 변위 · 응력을 찍는다(`plan.steps`)."""
    amplitudes: list[str] = []
    entries: list[tuple[list[str], history.Table, dict[str, list[float]]]] = []
    raw: list[tuple[list[float], list[Spin], list[str]]] = []
    for index, one in enumerate(loads, start=1):
        if one.kind == "bolt_pretension":
            continue  # 단면 · 조임 · 잠금은 위에서 세웠다(`_bolt_blocks`).
        rows, why = load(one)
        if why is not None:
            plan.refused.append(why)
            continue
        table = timeline.scale(one)
        if one.kind == "rotational_velocity":
            table = timeline.squared(table)  # ccx 의 원심력은 ω² 다
        name = f"H{index}"
        amplitudes += _amplitude_lines(name, table, total=True)
        pull = _gravity_of(rows) if one.kind in INERTIAL_LOADS else [0.0, 0.0, 0.0]
        spin = _spin_of(rows) if one.kind == "rotational_velocity" else None
        pushed = [] if one.kind in INERTIAL_LOADS or spin else rows
        raw.append((pull, [spin] if spin else [], pushed))
        entries.append(
            (
                _keyed(rows, [f"AMPLITUDE={name}"]),
                table,
                offsets(pull, [spin] if spin else [], pushed),
            )
        )
        plan.applied.append(f"{one.kind}:{one.region}")
        plan.load_rows += rows
    lines = list(amplitudes)
    start = 0.0
    for number, step in enumerate(timeline.steps, start=1):
        steps = history.increments(step, start, incremental=incremental)
        head = "*STEP, NLGEOM" if geometric else "*STEP"
        if steps.count:
            head += f", INC={steps.count}"
        data = [f"{steps.initial:.6g}", f"{steps.period:.6g}"]
        if steps.minimum is not None or steps.maximum is not None:
            data += [
                f"{steps.minimum:.6g}" if steps.minimum is not None else "",
                f"{steps.maximum:.6g}" if steps.maximum is not None else "",
            ]
        lines += [head, "*STATIC", ", ".join(data)]
        if incremental and average_force:
            lines[-2:-2] = [
                "*CONTROLS, PARAMETERS=FIELD",
                f"0.005, 0.01, , {average_force:.6g}, 0.02, 1e-5, 1e-3, 1e-8",
            ]
        if number == 1:
            lines += plan.bolt_rows
        else:
            lines += ["*CLOAD, OP=NEW", "*DLOAD, OP=NEW"]
            if number == 2:
                lines += plan.bolt_locks
        for rows, _table, _shift in entries:
            lines += rows
        for nset in plan.printed_sets:
            lines += [f"*NODE PRINT, NSET={nset}, TOTALS=ONLY, GLOBAL=YES", "RF"]
        if number == 1 and plan.bolt_rows:
            lines += _bolt_prints(plan, "A")
        lines += _bolt_prints(plan, "")
        lines += [
            "*NODE FILE",
            "U",
            "*EL FILE",
            "S, E, PEEQ" if plastic else "S, E",
            "*END STEP",
        ]
        shifted: dict[str, list[float]] = {}
        for (_rows, table, shift), (pull, spins, pushed) in zip(entries, raw, strict=True):
            factor = history.at(table, step.end_time)
            plan.pushes.append((shifted, factor, pull, spins, pushed))
            for region, vector in shift.items():
                total = shifted.setdefault(region, [0.0, 0.0, 0.0])
                for axis in range(3):
                    total[axis] += vector[axis] * factor
        plan.steps.append(
            {
                "name": step.name,
                "step": number,
                "time": step.end_time,
                "reaction_offsets": shifted,
            }
        )
        plan.reaction_offsets = shifted
        start = step.end_time
    return lines


def _bearing_shares(
    load: condition_model.Load,
    areas: dict[int, float],
    direction: tuple[float, float, float],
    nodes: dict[int, tuple[float, float, float]] | None,
    shapes: dict[str, dict[str, Any]] | None,
) -> tuple[dict[int, float], condition_model.Note | None]:
    """베어링 하중 — **구멍의 반쪽만** 받는다.

    핀이 밀면 구멍은 그 방향 쪽 반쪽에서만 눌린다. 면 전체에 고르게 걸면 합력은 같아도 반대쪽을
    당기는 모델이 되어, 구멍 주변 응력과 변형 모양이 달라진다. 그래서 분담 면적에 **반경 방향과
    하중 방향의 겹침**(cos)을 곱한다 — 고전적인 베어링 분포다.

    축은 CAD 지문의 `axis` 와 그 위의 점(`axis_at`)이다(선언이 정본). 없으면 거절한다 —
    짐작해서 반쪽을 고르면 그 결과는 오류 없이 그럴듯하게 나온다.
    """
    shape = (shapes or {}).get(load.region) or {}
    origin, axis = axis_point(shape), shape.get("axis")
    if nodes is None or not (origin is not None and isinstance(axis, list)):
        return {}, condition_model.Note(
            f"하중 「{load.name}」",
            f"영역 「{load.region}」 에 원통 축이 없습니다 — 베어링 하중은 축이 필요합니다.",
        )
    size = math.sqrt(sum(one * one for one in axis))
    if size == 0:
        return {}, condition_model.Note(f"하중 「{load.name}」", "축이 0 입니다.")
    unit_axis = [one / size for one in axis]
    pull = math.sqrt(sum(one * one for one in direction))
    if pull == 0:
        return {}, condition_model.Note(f"하중 「{load.name}」", "방향이 0 입니다.")
    unit_load = [one / pull for one in direction]
    shares: dict[int, float] = {}
    for node, area in areas.items():
        point = nodes.get(node)
        if point is None:
            continue
        offset = [point[index] - origin[index] for index in range(3)]
        along = sum(offset[index] * unit_axis[index] for index in range(3))
        radial = [offset[index] - along * unit_axis[index] for index in range(3)]
        length = math.sqrt(sum(one * one for one in radial))
        if length == 0:
            continue
        overlap = sum(radial[index] / length * unit_load[index] for index in range(3))
        if overlap > 0:
            shares[node] = area * overlap
    if not shares:
        return {}, condition_model.Note(
            f"하중 「{load.name}」", "하중 방향 쪽 반쪽에 절점이 없습니다."
        )
    return shares, None


def _head(
    nodes: dict[int, tuple[float, float, float]],
    solids: dict[int, list[tuple[int, list[int]]]],
    body_of: dict[str, int],
    materials: list[Material],
    plan: Plan,
    second_order: bool,
    rigid: tuple[RigidBody, ...] | list[RigidBody] = (),
    shells: tuple[ShellSection, ...] | list[ShellSection] = (),
    ties: Sequence[Tie | Slide | Lever] = (),
) -> list[str]:
    """절점 · 요소 · 물성 — 레시피가 달라도 같은 부분이다."""
    lines: list[str] = [
        "** SimEngBay 가 쓴 덱 — CalculiX. 단위: mm · tonne · N (MPa)",
        "*NODE, NSET=NALL",
    ]
    # **좌표는 고정 소수 여섯 자리다 — 자릿수를 늘리지 않는다.** ccx 는 한 칸을 20 자까지 읽어,
    # `.15g` 로 쓴 실험 덱의 `-8.31419632922542e-06`(21 자)이 잘려 요소가
    # 뒤집혔다(「nonpositive
    # jacobian」, 2026-11-16).
    for number, (x, y, z) in sorted(nodes.items()):
        lines.append(f"{number}, {x:.6f}, {y:.6f}, {z:.6f}")
    for name, entity in sorted(body_of.items(), key=lambda pair: pair[1]):
        # **바디마다 요소형을 절점 수로 고른다** — 바디별 요소 차수(`mesh.demote`)면 한 모델에
        # C3D10 과 C3D4 가 섞인다.
        first = solids[entity][0][1] if solids[entity] else []
        kind = "C3D10" if len(first) >= 10 or (not first and second_order) else "C3D4"
        lines.append(f"*ELEMENT, TYPE={kind}, ELSET=E{entity}")
        for number, ids in solids[entity]:
            lines.append(f"{number}, " + ", ".join(str(one) for one in ids))
        logger.info("바디 %s → 솔리드 %s (%s)", name, entity, kind)
    for one in materials:
        for body in one.bodies:
            found = body_of.get(body)
            if found is None:
                continue
            lines += _material_block(found, one)
            plan.applied.append(f"material:{body}")
    for held in rigid:
        x, y, z = held.point
        # 기준점 · 회전 절점은 **`NALL` 밖**에 둔다(`RigidBody` 참고).
        lines += [
            "*NODE",
            f"{held.ref}, {x:.6f}, {y:.6f}, {z:.6f}",
            f"{held.rot}, {x:.6f}, {y:.6f}, {z:.6f}",
        ]
        lines += _nset(held.name, set(held.nodes))
        lines.append(
            f"*RIGID BODY, NSET={held.name}, REF NODE={held.ref}, ROT NODE={held.rot}"
        )
        plan.applied.append(f"rigid:{held.part}")
        logger.info("강체 %s → 절점 %s · 기준점 %s", held.part, len(held.nodes), held.ref)
    for index, sheet in enumerate(shells, start=1):
        first = sheet.elements[0][1] if sheet.elements else []
        kind = "S6" if len(first) >= 6 or (not first and second_order) else "S3"
        lines.append(f"*ELEMENT, TYPE={kind}, ELSET={sheet.name}")
        for number, ids in sheet.elements:
            lines.append(f"{number}, " + ", ".join(str(one) for one in ids))
        material = f"MS{index}"
        lines += _material_lines(material, sheet.material)
        lines += [
            f"*SHELL SECTION, ELSET={sheet.name}, MATERIAL={material}",
            f"{sheet.thickness:.8g}",
        ]
        plan.applied.append(f"shell:{sheet.part}")
        logger.info(
            "쉘 %s → 요소 %s · 두께 %s mm", sheet.part, len(sheet.elements), sheet.thickness
        )
    for tie in ties:
        if isinstance(tie, Lever):
            # 식은 덱을 다 쓴 뒤 넣는다(`lever.apply`) — 적용 여부도 거기서 센다.
            continue
        if isinstance(tie, Slide):
            lines += tie.lines()
            plan.applied.append(f"{'tie' if tie.bonded else 'no_separation'}:{tie.contact}")
            continue
        if not tie.slave_nodes:
            # **종 절점이 없는 묶음은 걸지 않는다** — 걸면 「적용」 으로 적히는데 그 쌍의
            # 바디는 떨어진 채 풀린다(앞 접촉이 같은 종 면을 가져갔을 때, r2 의 질량이 떴다 —
            # 2026-11-20).
            # 까닭은 본딩이 적는다(`bonding._declared`).
            continue
        lines += _nset(f"{tie.name}S", set(tie.slave_nodes))
        lines += [f"*SURFACE, NAME={tie.name}S, TYPE=NODE", f"{tie.name}S"]
        # 면 정의는 `S1` 표기다(압력의 `P1` 과 같은 자리) — 섞으면 ccx 가 못 읽는다.
        lines.append(f"*SURFACE, NAME={tie.name}M, TYPE=ELEMENT")
        lines += [f"{element}, {face.replace('P', 'S')}" for element, face in tie.master_faces]
        lines += [
            # **옮기는 것이 ccx 의 기본이다** — ccx 2.21 은 `ADJUST=NO` 만 알아듣고
            # `ADJUST=YES` 는 「parameter not recognized」 로 건너뛴다(실측 2026-11-18). 옮길
            # 때는 아무것도 쓰지 않는다.
            f"*TIE, NAME={tie.name}, POSITION TOLERANCE={tie.tolerance:.6g}"
            + ("" if tie.adjust else ", ADJUST=NO"),
            f"{tie.name}S, {tie.name}M",
        ]
        plan.applied.append(f"tie:{tie.contact}")
    return lines


def _holds(
    held_nodes: dict[str, set[int]],
    given: condition_model.Conditions,
    plan: Plan,
    shapes: dict[str, dict[str, Any]] | None = None,
    rigid: tuple[RigidBody, ...] | list[RigidBody] = (),
    nodes: dict[int, tuple[float, float, float]] | None = None,
    centers: dict[str, tuple[float, float, float]] | None = None,
    length_mm: float = 1.0,
    springs: Springs | None = None,
    stress_mpa: float = 1.0,
    top_element: int = 0,
    *,
    penalty: float = 0.0,
    unilateral: bool = False,
) -> list[str]:
    """구속 — 레시피가 달라도 같은 부분이다.

    `shapes` 는 영역 이름 → **CAD 가 보낸 지문**이다(원통이면 `axis` · `axis_at`). 축은
    메시에서 되맞출 수도 있지만 **선언이 정본이다** — 그쪽이 사람이 의도한 축이다.

    **강체 파트의 면**이면 그 기준점을 묶는다 — 강체가 쥔 절점에 따로 `*BOUNDARY` 를 걸면
    두 번 묶여 ccx 가 거절한다. 그래서 고정 지지만 받는다(Ansys 와 같다 — 그쪽은 원격
    변위로 건다). 변형체 면이 강체와 맞닿은 절점도 강체가 쥐므로 빼고 건다.

    **강제 변위는 선언된 단위계의 길이로 온다**(`length_mm`) — SI 폴더의 0.001 은 1 mm 다.
    덱은 mm 라 옮겨 적는다. 회전(도)은 단위계와 상관없다.

    압축 전용 지지는 `penalty`(N/mm³ — 접촉 강성과 같은 값)로 받친다. `unilateral` 이면(정적)
    떨어질 수 있는 간극 요소, 아니면 닿은 채인 스프링이다.
    """
    lines: list[str] = []
    deferred: list[str] = []
    # **기운 좌표계의 성분**(전역 축과 나란하지 않은 것) — 끝에서 구속식으로 한꺼번에 쓴다.
    tilts: list[_Tilt] = []
    remote = _remote_points(held_nodes, given, rigid, nodes or {}, centers or {}, length_mm)
    # 원격점에 묶인 면의 절점도 그 묶음이 쥔다 — 다른 구속을 따로 걸면 두 번 묶인다.
    bound = _bound(rigid) | _bound(list(remote.values()))
    slanted = _slanted(given, held_nodes, bound)
    # 합친 강체(`join_rigid`)의 반력을 읽은 영역 — 둘이면 가를 수 없다.
    read_joined: dict[str, str] = {}
    for index, rule in enumerate(given.constraints):
        if rule.kind == "elastic_support":
            # **스프링은 자유도를 묶지 않는다** — 강체 · 원격점이 쥔 절점에도 그대로 붙는다.
            lines += _elastic(
                index,
                rule,
                (springs or {}).get(rule.region),
                nodes or {},
                plan,
                _top_node(nodes or {}, rigid, list(remote.values()), plan),
                top_element,
                stress_mpa / length_mm,
            )
            continue
        if rule.kind == "compression_only":
            lines += _compression(
                index,
                rule,
                (springs or {}).get(rule.region),
                nodes or {},
                plan,
                _top_node(nodes or {}, rigid, list(remote.values()), plan),
                top_element,
                penalty,
                unilateral=unilateral,
            )
            continue
        on_rigid = next(
            (body for body in rigid if (held_nodes.get(rule.region) or set()) <= body.nodes),
            None,
        )
        if index in remote:
            face = remote[index]
            if rule.location not in ("", *condition_model.REMOTE_LOCATIONS):
                plan.refused.append(
                    condition_model.Note(
                        f"구속 「{rule.name}」({rule.kind})",
                        f"모르는 원격점 자리입니다: {rule.location}",
                    )
                )
                continue
            rows, slopes, why = _rigid_hold(index, rule, face, length_mm, given.frames)
            if why is not None:
                plan.refused.append(why)
                continue
            x, y, z = face.point
            lines += [
                "*NODE",
                f"{face.ref}, {x:.6f}, {y:.6f}, {z:.6f}",
                f"{face.rot}, {x:.6f}, {y:.6f}, {z:.6f}",
            ]
            lines += _nset(face.name, set(face.nodes))
            lines.append(
                f"*RIGID BODY, NSET={face.name}, REF NODE={face.ref}, ROT NODE={face.rot}"
            )
            lines += rows
            tilts += slopes
            plan.remote_points += [face.ref, face.rot]
            # 반력은 묶인 면 절점의 합으로 읽는다(강체 파트와 같다).
            plan.reaction_sets[rule.region] = face.name
            plan.reaction_nodes[rule.region] = face.nodes
            plan.applied.append(f"{rule.kind}:{rule.region}")
            if rule.behavior != "rigid":
                plan.skipped.append(
                    condition_model.Note(
                        f"구속 「{rule.name}」({rule.kind})",
                        "면을 원격점에 **강체로** 묶어 풀었습니다 — CAD 는 변형체 거동을 "
                        "적었습니다(Ansys 는 그 면이 휘는 것을 허용합니다). 묶인 면 근처의 "
                        "응력은 조금 다를 수 있습니다.",
                    )
                )
            continue
        # **그룹이 강체 파트 여럿에 걸칠 수 있다** — 굽힘 시험의 「지지 롤러」 는 롤러 둘의
        # 면, 「로딩 노즈」 는 노즈 둘의 면이다(CompCore 시험 규격, 2026-10-07). 한 파트에
        # 다 들어야 강체 면으로 보던 때는 그 그룹이 변형체 길로 빠져, 고정 지지는 빈 절점
        # 집합에 걸리고 원격 변위는 「못 거는 구속」 이 됐다.
        members_here = held_nodes.get(rule.region) or set()
        owners = [body for body in rigid if members_here & body.nodes] if members_here else []
        if owners and members_here <= set().union(*(body.nodes for body in owners)):
            on_rigid = owners[0]
        if on_rigid is not None and members_here:
            spread = owners if len(owners) > 1 else [on_rigid]
            rows_all: list[str] = []
            slopes_all: list[_Tilt] = []
            failed: condition_model.Note | None = None
            for order, owner in enumerate(spread):
                rows, slopes, why = _rigid_hold(
                    index if len(spread) == 1 else f"{index}R{order}",
                    rule,
                    owner,
                    length_mm,
                    given.frames,
                )
                if why is not None:
                    failed = why
                    break
                rows_all += rows
                slopes_all += slopes
            if failed is not None:
                plan.refused.append(failed)
                continue
            lines += rows_all
            tilts += slopes_all
            # **반력은 강체 절점 전부의 합으로 읽는다.** 기준점에만 모이지 않는다 — 쉘이 강체에
            # 붙으면 ccx 가 그 몫을 강체 절점에 둔다(실측 2026-10-04: 기준점 0 · 강체 절점 합
            # 66.0 N). 솔리드만 있을 때는 두 합이 같다(66.0 · 66.0). 파트 여럿이면 그
            # 합이다.
            if on_rigid.joined and on_rigid.name in read_joined and len(spread) == 1:
                other = read_joined[on_rigid.name]
                plan.reaction_sets.pop(other, None)
                plan.reaction_nodes.pop(other, None)
                plan.skipped.append(
                    condition_model.Note(
                        f"구속 「{rule.name}」({rule.kind}) 반력",
                        f"「{other}」 과 함께 한 강체(「{on_rigid.part}」)에 걸려 두 구속의 "
                        "반력을 가를 수 없어 읽지 않았습니다 — 구속은 걸렸습니다.",
                    )
                )
            elif len(spread) == 1:
                if on_rigid.joined:
                    read_joined[on_rigid.name] = rule.region
                plan.reaction_sets[rule.region] = on_rigid.name
                plan.reaction_nodes[rule.region] = on_rigid.nodes
            else:
                every = f"HOLD{index}A"
                together = frozenset().union(*(body.nodes for body in spread))
                lines += _nset(every, set(together))
                plan.reaction_sets[rule.region] = every
                plan.reaction_nodes[rule.region] = together
            plan.applied.append(f"{rule.kind}:{rule.region}")
            continue
        if rule.kind not in SUPPORTED_CONSTRAINTS:
            plan.refused.append(
                condition_model.Note(
                    f"구속 「{rule.name}」({rule.kind})",
                    "CalculiX 경로가 아직 못 거는 구속입니다 — Ansys 로 돌리세요.",
                )
            )
            continue
        members = held_nodes.get(rule.region)
        if not members:
            plan.refused.append(
                condition_model.Note(
                    f"구속 「{rule.name}」", f"영역 「{rule.region}」 의 절점을 못 찾았습니다."
                )
            )
            continue
        members = members - bound
        name = f"HOLD{index}"
        if not members:
            # **그 면을 원격 변위가 강체로 다 묶었다** — 빈 집합에 걸면 구속이 조용히 빠지고,
            # 막을 것을 못 막은 모델이 쓰레기 변위로 끝까지 돈다(2026-11-01 「조건_반쪽구멍」:
            # 원통 지지가 빠져 판이 축 방향으로 떠 457만 mm). 묶음의 기준점에 옮겨 건다.
            holder = next(
                (
                    (spot, face)
                    for spot, face in remote.items()
                    if (held_nodes.get(rule.region) or set()) <= face.nodes
                ),
                None,
            )
            rows, why = (
                _on_remote(index, rule, holder[1], given.constraints[holder[0]], shapes)
                if holder is not None
                else (
                    [],
                    condition_model.Note(
                        f"구속 「{rule.name}」({rule.kind})",
                        f"영역 「{rule.region}」 의 절점을 다른 구속이 다 묶었습니다.",
                    ),
                )
            )
            if why is not None:
                plan.refused.append(why)
                continue
            # 기준점은 그 원격 변위 차례에 세운다 — 덱 끝에 둬야 앞에서 가리키지 않는다.
            deferred += rows
            plan.applied.append(f"{rule.kind}:{rule.region}")
            continue
        if rule.kind == "cylindrical":
            # 기운 변위 제어와 나눈 절점은 거기서 함께 푼다(`_tilted_lines`) — 국부 좌표계를
            # 세우면 그 절점의 구속식까지 국부로 읽힌다.
            members = members - slanted
            if not members:
                plan.applied.append(f"cylindrical:{rule.region}")
                continue
            rows, why, frame = _cylindrical(
                name, rule, members, (shapes or {}).get(rule.region)
            )
            if why is not None:
                plan.refused.append(why)
                continue
            lines += rows
            if frame is not None:
                for node in members:
                    plan.local_frames[node] = frame
            plan.applied.append(f"cylindrical:{rule.region}")
            continue
        if rule.kind == "displacement":
            plain, parts, why = _in_axes(rule, given.frames)
            if why is not None:
                plan.refused.append(why)
                continue
            if parts:
                lines += _nset(name, members)
                tilts += [
                    _Tilt(
                        rule,
                        frozenset(members),
                        [(axis, value * length_mm) for axis, value in one.rows],
                    )
                    for one in parts
                ]
                _slanted_reaction(plan, rule, name, members, parts, given, held_nodes, shapes)
                plan.applied.append(f"displacement:{rule.region}")
                continue
            rows, why = _displacement(name, plain, members, length_mm)
            if why is not None:
                plan.refused.append(why)
                continue
            lines += rows
            # **반력을 읽을 자리다** — 변위로 당겼으면 그만큼 버틴 힘이 답이다(`*NODE PRINT`).
            _hold_reaction(plan, plain, name, members)
            plan.applied.append(f"displacement:{rule.region}")
            continue
        if rule.kind == "frictionless":
            others = {
                node
                for other in given.constraints
                if other is not rule
                for node in held_nodes.get(other.region, set())
            }
            rows, why, inclined = _frictionless(
                name, rule, members, (shapes or {}).get(rule.region), others
            )
            if why is not None:
                plan.refused.append(why)
                continue
            lines += rows
            if inclined:
                plan.skipped.append(
                    condition_model.Note(
                        f"구속 「{rule.name}」({rule.kind}) 반력",
                        "기울어진 면이라 구속식으로 걸어 반력을 읽지 않았습니다 — 구속은 "
                        "걸렸습니다.",
                    )
                )
            else:
                # 전역 축 하나를 막으므로 반력 합도 전역 성분이다(법선 성분만 남는다).
                _hold_reaction(
                    plan,
                    rule,
                    name,
                    members,
                    ((shapes or {}).get(rule.region) or {}).get("normal"),
                )
            plan.applied.append(f"frictionless:{rule.region}")
            continue
        lines += _nset(name, members)
        lines += ["*BOUNDARY", f"{name}, 1, 3, 0.0"]
        if rule.region in given.shell_edges:
            # **쉘 모서리는 회전도 묶는다** — 이동만 묶으면 경첩이라 판이 돈다. 면은 절점이
            # 넓게 퍼져 이동만으로 회전이 막힌다. Mechanical 의 Fixed Support 도 같다.
            lines.append(f"{name}, 4, 6, 0.0")
        # **고정 지지도 반력을 읽는다** — 하중이 어디로 빠졌는지가 첫 검산이다(CompCore 손셈의
        # 반력과 견준다, 2026-10-16). 원통 지지는 국부 좌표계라 절점마다 축이 달라 합이 뜻이
        # 없다 — 읽지 않는다.
        _hold_reaction(plan, rule, name, members)
        plan.applied.append(f"{rule.kind}:{rule.region}")
    lines += deferred
    if tilts:
        lines += _tilted_lines(
            lines,
            tilts,
            _shared_supports(given, held_nodes, shapes, nodes or {}, slanted),
            nodes or {},
            plan,
            _top_node(nodes or {}, rigid, list(remote.values()), plan),
        )
    return lines


def _on_remote(
    index: int,
    rule: condition_model.Constraint,
    owner: RigidBody,
    remote: condition_model.Constraint,
    shapes: dict[str, dict[str, Any]] | None,
) -> tuple[list[str], condition_model.Note | None]:
    """원격 변위가 강체로 묶은 면의 다른 구속 → **그 묶음의 기준점 · 회전 절점**에 건다.

    고정 지지는 여섯 자유도를 다 막는다. 원통 지지는 기준점이 **원통 축 위**이고 축이 전역 축과
    나란할 때만 옮길 수 있다 — 강체 원통면의 반경 고정은 축에 수직인 이동과 기울기를, 축 고정은
    축 방향 이동과 기울기를, 접선 고정은 축 둘레 회전을 막는다. 기준점이 축 밖이면 같은 구속이
    아니다(Ansys 는 그 둘이 맞서 응력이 수백 MPa 로 오른다 — CompCore 「조건_반쪽구멍」 판정).
    """
    what = f"구속 「{rule.name}」({rule.kind})"
    held: list[tuple[int, int]] = []
    if rule.kind == "fixed_support":
        held = [(node, dof) for node in (owner.ref, owner.rot) for dof in (1, 2, 3)]
    elif rule.kind == "cylindrical":
        shape = (shapes or {}).get(rule.region) or {}
        origin, axis = axis_point(shape), shape.get("axis")
        if origin is None or not isinstance(axis, list):
            return [], condition_model.Note(
                what, f"영역 「{rule.region}」 에 원통 축이 없습니다."
            )
        size = math.sqrt(sum(float(one) ** 2 for one in axis)) or 1.0
        unit = [float(one) / size for one in axis]
        along = next((at for at in range(3) if abs(abs(unit[at]) - 1.0) < 1e-6), None)
        offset = [owner.point[at] - origin[at] for at in range(3)]
        lift = sum(offset[at] * unit[at] for at in range(3))
        away = math.sqrt(max(sum(one * one for one in offset) - lift * lift, 0.0))
        if along is None or away > 1e-2:
            why = (
                "원통 축이 전역 축과 나란하지 않아"
                if along is None
                else (f"원격점이 원통 축에서 {away:.3f} mm 비켜 있어")
            )
            return [], condition_model.Note(
                what,
                f"원격 변위 「{remote.name}」 가 그 면을 강체로 묶었는데, {why} 원통 지지를 "
                "그 묶음에 옮겨 걸 수 없습니다 — 원격점을 축 위의 좌표계 원점(`cs_origin`)에 "
                "두거나 솔버를 ansys 로 바꾸세요.",
            )
        across = [dof for dof in (1, 2, 3) if dof != along + 1]
        tilt = rule.radial == "fixed" or rule.axial == "fixed"
        held = [(owner.ref, dof) for dof in across if rule.radial == "fixed"]
        held += [(owner.ref, along + 1)] if rule.axial == "fixed" else []
        held += [(owner.rot, dof) for dof in across if tilt]
        held += [(owner.rot, along + 1)] if rule.tangential == "fixed" else []
        if not held:
            return [], condition_model.Note(
                what, "반경 · 접선 · 축이 모두 자유라 구속이 아닙니다."
            )
    else:
        return [], condition_model.Note(
            what,
            f"원격 변위 「{remote.name}」 가 그 면을 강체로 묶어 이 구속을 따로 걸 수 "
            "없습니다 — 솔버를 ansys 로 바꾸세요.",
        )
    return ["*BOUNDARY"] + [f"{node}, {dof}, {dof}, 0.0" for node, dof in held], None


def _top_node(
    nodes: dict[int, tuple[float, float, float]],
    rigid: tuple[RigidBody, ...] | list[RigidBody],
    remote: list[RigidBody],
    plan: Plan,
) -> int:
    """덱이 새로 세울 절점의 바로 앞 번호 — 메시 · 강체 기준점 · 원격점 · 이미 세운 것 다음."""
    return max(
        [
            max(nodes, default=0),
            *(one.rot for one in rigid),
            *(one.rot for one in remote),
            *plan.remote_points,
            *plan.extra_nodes,
        ]
    )


def _top_element(
    solids: dict[int, list[tuple[int, list[int]]]],
    shells: tuple[ShellSection, ...] | list[ShellSection] = (),
) -> int:
    """요소 번호의 끝 — 스프링 요소는 이 다음부터 쓴다."""
    numbers = [number for rows in solids.values() for number, _ in rows]
    numbers += [number for sheet in shells for number, _ in sheet.elements]
    return max(numbers, default=0)


def _elastic(
    index: int,
    rule: condition_model.Constraint,
    springs: dict[int, tuple[float, tuple[float, float, float]]] | None,
    nodes_of: dict[int, tuple[float, float, float]],
    plan: Plan,
    top_node: int,
    top_element: int,
    to_n_mm3: float,
) -> list[str]:
    """탄성 지지 — 면 절점마다 **법선 스프링 하나**(`SPRINGA`)를 땅 절점에 잇는다.

    강성은 기초 강성(응력/길이, `to_n_mm3` 로 N/mm³) x 그 절점이 맡은 넓이(mm²)다 — 합하면
    「면 전체를 단위 길이 누르는 데 드는 힘」 이 기초 강성 x 면적이 된다. **반력은 땅 절점의
    합**이다 — 지지가 몸에 준 힘이다.
    """
    what = f"구속 「{rule.name}」({rule.kind})"
    if rule.stiffness is None or rule.stiffness <= 0:
        plan.refused.append(condition_model.Note(what, "기초 강성이 없습니다."))
        return []
    return _to_ground(
        index, rule, springs, nodes_of, plan, top_node, top_element, rule.stiffness * to_n_mm3
    )


def _compression(
    index: int,
    rule: condition_model.Constraint,
    springs: dict[int, tuple[float, tuple[float, float, float]]] | None,
    nodes_of: dict[int, tuple[float, float, float]],
    plan: Plan,
    top_node: int,
    top_element: int,
    penalty: float,
    *,
    unilateral: bool,
) -> list[str]:
    """압축 전용 지지 — 면 절점마다 **바깥 법선 쪽으로만 받치는** 간극 요소(`GAPUNI`).

    Ansys 의 압축 전용 지지(움직이지 않는 강체 면과의 마찰 없는 접촉)와 같은 뜻이다 — 면 안으로
    미끄러지는 것은 막지 않고, 당기면 떨어진다. 강성은 접촉 쌍의 벌칙 강성(`penalty`, N/mm³) x
    맡은 넓이다. 선형 해석(`unilateral` 이 거짓)은 닿은 채로 푼다 — 그렇다고 적는다.
    """
    lines = _to_ground(
        index,
        rule,
        springs,
        nodes_of,
        plan,
        top_node,
        top_element,
        penalty,
        unilateral=unilateral,
    )
    if lines and not unilateral:
        plan.skipped.append(
            condition_model.Note(
                f"구속 「{rule.name}」({rule.kind})",
                "선형 해석이라 닿은 채로(법선만 받치는 마찰 없는 지지처럼) 풀었습니다 — "
                "떨어지는 것은 정적 해석에서만 풉니다(Ansys 도 처음 닿은 상태로 풉니다).",
            )
        )
    return lines


def _to_ground(
    index: int,
    rule: condition_model.Constraint,
    springs: dict[int, tuple[float, tuple[float, float, float]]] | None,
    nodes_of: dict[int, tuple[float, float, float]],
    plan: Plan,
    top_node: int,
    top_element: int,
    per_area: float,
    *,
    unilateral: bool = False,
) -> list[str]:
    """면 절점마다 요소 하나를 땅 절점에 잇는다 — 강성은 `per_area`(N/mm³) x 맡은 넓이.

    **스프링**(`SPRINGA`)은 두 절점을 잇는 선이 방향이라 땅 절점을 법선 쪽 1 mm 에 둔다.
    **간극**(`GAPUNI`, `unilateral`)은 방향을 따로 적고 땅 절점을 같은 자리에 둔다 — 떨어뜨려
    두고 방향을 비우면 ccx 가 수렴하지 못한다(실측 2.21). 간극은 「바깥 법선 · 면 절점의
    변위」 가 양수일 때(땅으로 밀 때) 닫힌다. ccx 는 강성 · 방향 하나를 요소 묶음에 주므로 같은
    강성(유효숫자 4자리) · 방향끼리 묶음을 나눈다 — 굽은 면의 간극은 절점마다 한 묶음이다.
    간극은 비선형이라 정적 단계가 증분으로 돈다(`write_static`). **반력은 땅 절점의 합**이다.
    """
    what = f"구속 「{rule.name}」({rule.kind})"
    if not springs:
        plan.refused.append(
            condition_model.Note(what, f"영역 「{rule.region}」 의 면을 못 찾았습니다.")
        )
        return []
    ground = f"GROUND{index}"
    nodes_rows = [f"*NODE, NSET={ground}"]
    groups: dict[tuple[float, tuple[float, ...]], list[tuple[int, int]]] = {}
    made: list[int] = []
    for offset, (node, (area, normal)) in enumerate(sorted(springs.items()), start=1):
        if area <= 0:
            continue
        number = top_node + offset
        made.append(number)
        shift = (0.0, 0.0, 0.0) if unilateral else normal
        x, y, z = (one + along for one, along in zip(nodes_of[node], shift, strict=True))
        nodes_rows.append(f"{number}, {x:.6f}, {y:.6f}, {z:.6f}")
        stiffness = float(f"{per_area * area:.4g}")
        direction = tuple(round(one, 6) for one in normal) if unilateral else ()
        groups.setdefault((stiffness, direction), []).append((node, number))
    if not made:
        plan.refused.append(condition_model.Note(what, "면적이 0 입니다."))
        return []
    lines = nodes_rows
    element = max(top_element, plan.last_element)
    kind, tag = ("GAPUNI", "GAP") if unilateral else ("SPRINGA", "SPRING")
    for group, ((stiffness, direction), pairs) in enumerate(sorted(groups.items()), start=1):
        name = f"{tag}{index}G{group}"
        lines.append(f"*ELEMENT, TYPE={kind}, ELSET={name}")
        for node, number in pairs:
            element += 1
            lines.append(f"{element}, {node}, {number}")
        if unilateral:
            # 틈 0 · 바깥 법선 · (안 쓰는 칸) · 닫혔을 때의 강성.
            nx, ny, nz = direction
            gap = f"0., {nx:.6f}, {ny:.6f}, {nz:.6f}, , {stiffness:.6e}"
            lines += [f"*GAP, ELSET={name}", gap]
            continue
        # **둘째 줄은 「비움」 이다** — 그런데 ccx 는 빈 줄을 건너뛰므로 칸 하나를 둔다.
        # 강성은 **소수점을 꼭 붙인다** — 「70」 처럼 적으면 ccx 가 자유도 번호로 읽고
        # 「SPRING1 이 없다」 며 멈춘다(실측 ccx 2.21).
        lines += [f"*SPRING, ELSET={name}", " ", f"{stiffness:.6e}"]
    lines += ["*BOUNDARY", f"{ground}, 1, 3, 0.0"]
    plan.extra_nodes += made
    plan.printed_sets[ground] = frozenset(made)
    plan.reaction_sets[rule.region] = ground
    plan.reaction_nodes[rule.region] = frozenset(made)
    plan.applied.append(f"{rule.kind}:{rule.region}")
    plan.last_element = element
    return lines


def _bolt_blocks(
    given: condition_model.Conditions,
    bolts: dict[str, BoltSection | str] | None,
    plan: Plan,
    nodes: dict[int, tuple[float, float, float]],
    rigid: tuple[RigidBody, ...] | list[RigidBody],
) -> list[str]:
    """볼트 예압 — 기준점 · 단면의 구속식은 모델 줄로 돌려주고, 조이는 줄 · 잠그는 줄은 `plan`
    에 둔다.

    기준점의 1번 자유도가 **조임량**이다(`BoltSection`) — 힘(`*CLOAD`)이면 그만큼 조이고, 길이
    (`*BOUNDARY`)면 그만큼 줄인다. 양수가 인장이다. 다음 단계에서 `*BOUNDARY, FIXED` 로 그
    자리를 잠그고 조인 힘을 거둔다(`*CLOAD, OP=NEW`) — 그 뒤로 볼트 힘은 다른 하중에 따라
    변한다.
    """
    model: list[str] = []
    forced = False
    # 앞 정적 케이스(판 2)의 볼트까지 — 단면은 모델 줄이라 처음부터 세운다.
    for load in given.all_loads:
        if load.kind != "bolt_pretension":
            continue
        what = f"하중 「{load.name}」({load.kind})"
        found = (bolts or {}).get(load.name)
        if found is None or isinstance(found, str):
            plan.refused.append(
                condition_model.Note(what, found or "볼트를 가를 단면을 못 세웠습니다.")
            )
            continue
        if load.preload is None:
            plan.refused.append(condition_model.Note(what, "예압이 없습니다."))
            continue
        unit = condition_model.preload_unit(load)
        forces = condition_model.PRELOAD_FORCE_UNITS
        lengths = condition_model.PRELOAD_LENGTH_UNITS
        if unit not in forces and unit not in lengths:
            plan.refused.append(
                condition_model.Note(
                    what, f"예압 단위 「{load.unit}」 를 모릅니다 — 힘(N · kN) · 길이(mm · m)."
                )
            )
            continue
        ref = _top_node(nodes, rigid, [], plan) + 1
        plan.extra_nodes.append(ref)
        x, y, z = found.point
        # **기준점의 변위가 조임량이고, 단면 앞쪽 절점의 내력 합이 볼트 힘이다.** 기준점은
        # 요소가 없어 ccx 가 반력을 0 으로 찍는다(실측 2.21, 2026-10-29 — 구속식으로 넘어간
        # 힘은 RF 에 안 든다). 앞쪽 절점은 갈라 새로 세운 것이라 앞쪽 볼트 요소만 쥔다.
        # 단계마다 다른 이름의 집합으로 찍어 ① 끝(조인 힘)과 끝(잠근 뒤)을 가른다
        # (`static_read._bolts`).
        tag = f"BOLT{len(plan.bolt_report) + 1}"
        front = {one for _, one in found.pairs}
        model += [
            "*NODE",
            f"{ref}, {x:.6f}, {y:.6f}, {z:.6f}",
            f"*NSET, NSET={tag}A",
            str(ref),
            f"*NSET, NSET={tag}",
            str(ref),
            *_nset(f"{tag}CUTA", front),
            *_nset(f"{tag}CUT", front),
            "*EQUATION",
        ]
        for behind, ahead in found.pairs:
            for dof, part in enumerate(found.axis, start=1):
                tie = f"{ahead}, {dof}, 1., {behind}, {dof}, -1."
                if abs(part) < 1e-12:
                    model += ["2", tie]
                else:
                    model += ["3", f"{tie}, {ref}, 1, {part:.8g}"]
        plan.bolt_report[load.name] = {
            "set": tag,
            "kind": "force" if unit in forces else "length",
            "preload": load.preload * (forces[unit] if unit in forces else lengths[unit]),
            "axis": list(found.axis),
        }
        if unit in forces:
            forced = True
            tighten = ["*CLOAD", f"{ref}, 1, {load.preload * forces[unit]:.8g}"]
        else:
            shorten = load.preload * lengths[unit]
            tighten = ["*BOUNDARY", f"{ref}, 1, 1, {shorten:.8g}"]
        plan.bolt_rows += tighten
        plan.bolt_locks += ["*BOUNDARY, FIXED", f"{ref}, 1, 1"]
        plan.bolt_tighten[load.name] = tighten
        plan.bolt_lock[load.name] = ["*BOUNDARY, FIXED", f"{ref}, 1, 1"]
        plan.applied.append(f"bolt_pretension:{load.region}")
    if forced:
        # 조인 힘을 거둔다 — 길이를 잠갔으니 그 힘은 이제 단면이 스스로 낸다.
        plan.bolt_locks.append("*CLOAD, OP=NEW")
    plan.bolt_model = model
    return model


def _static_head(
    nonlinear: bool,
    substeps: int | None,
    average_force: float | None,
    plastic: bool = False,
) -> list[str]:
    """정적 단계의 머리 — 비선형(접촉 · 큰 변형)이면 NLGEOM 과 증분으로, 소성만이면 NLGEOM 없이
    증분으로(`write_static` 과 같은 규칙 — 소성이 NLGEOM 을 켜면 대변형을 끈 봉이 현재 단면으로
    풀려 응력이 F/A0 보다 커진다)."""
    head = ["*STEP, NLGEOM" if nonlinear else "*STEP", "*STATIC"]
    if nonlinear or plastic:
        head.append(f"{1 / substeps:.6g}, 1.0" if substeps else "0.1, 1.0")
        if average_force:
            head[1:1] = [
                "*CONTROLS, PARAMETERS=FIELD",
                f"0.005, 0.01, , {average_force:.6g}, 0.02, 1e-5, 1e-3, 1e-8",
            ]
    return head


def _staged_steps(
    cases: list[condition_model.StaticCase],
    plan: Plan,
    *,
    nonlinear: bool,
    substeps: int | None,
    average_force: float | None,
    load: Any,
    offsets: Any,
    plastic: bool = False,
) -> list[str]:
    """**정적 다단** — 케이스마다 단계(새로 조이는 볼트가 있으면 「조임 → 잠그고 나머지」 둘).

    뒤 케이스는 앞 케이스의 끝 상태에서 시작하고 **하중은 이어지지 않는다**(CompCore 와 정함
    2026-11-26) — 케이스의 첫 단계가 `*CLOAD, OP=NEW` · `*DLOAD, OP=NEW` 로 앞 하중을 거두고 그
    케이스의 하중을 **중력까지 다시** 건다. 조인 볼트는 `*BOUNDARY, FIXED` 로 잠긴 채 이어진다
    (경계는 다음 단계로 넘어간다). 케이스의 끝 단계마다 반력 · 볼트 힘 · 변위 · 응력을 찍는다 —
    추출이 케이스마다 고른다(`plan.cases`). 단계의 길이는 1 이라 끝 단계의 차례가 곧 총
    시각이다.
    """
    lines: list[str] = []
    stage = 0
    for index, case in enumerate(cases):
        last = index == len(cases) - 1
        # 초기 부단계는 사슬 안에서 하나다(`cases.problem`) — 끝 케이스의 것(스펙이 덮을 수
        # 있다).
        head = _static_head(
            nonlinear, substeps or case.analysis.substeps, average_force, plastic
        )
        clear = ["*CLOAD, OP=NEW", "*DLOAD, OP=NEW"] if index else []
        gravity: list[str] = []
        main: list[str] = []
        pushed: list[str] = []
        pull = [0.0, 0.0, 0.0]
        spins: list[Spin] = []
        for one in case.loads:
            if one.kind == "bolt_pretension":
                continue
            rows, why = load(one)
            if why is not None:
                plan.refused.append(why)
                continue
            if one.kind == "standard_earth_gravity":
                gravity += rows
            else:
                main += rows
                pushed += rows
            plan.applied.append(f"{one.kind}:{one.region}")
            if one.kind in INERTIAL_LOADS:
                pull = [
                    mine + theirs for mine, theirs in zip(pull, _gravity_of(rows), strict=True)
                ]
            spin = _spin_of(rows) if one.kind == "rotational_velocity" else None
            if spin is not None:
                spins.append(spin)
        bolts = [one.name for one in case.loads if one.name in plan.bolt_tighten]
        bare = ["*STEP, NLGEOM", "*STATIC", "1.0, 1.0"]
        tighten = [row for name in bolts for row in plan.bolt_tighten[name]]
        locks = [row for name in bolts for row in plan.bolt_lock[name]]
        if bolts:
            plan.static_steps.append([*bare, *clear, *tighten, *gravity, "*END STEP"])
            plan.static_steps.append([*bare, *locks, "*CLOAD, OP=NEW", *main])
        else:
            plan.static_steps.append([*bare, *clear, *gravity, *main])
        plan.static_steps[-1] += [*(["*NODE FILE", "U"] if last else []), "*END STEP"]
        if bolts:
            # 그 케이스가 새로 조이는 볼트 — ① 조임(중력과 함께) → ② 잠그고 나머지.
            lines += [
                *head,
                *clear,
                *(row for name in bolts for row in plan.bolt_tighten[name]),
                *gravity,
                *_bolt_prints(plan, "A", bolts),
                "*END STEP",
            ]
            stage += 1
            lines += [
                *head,
                *(row for name in bolts for row in plan.bolt_lock[name]),
                "*CLOAD, OP=NEW",
                *main,
            ]
        else:
            lines += [*head, *clear, *gravity, *main]
        stage += 1
        for nset in plan.printed_sets:
            lines += [f"*NODE PRINT, NSET={nset}, TOTALS=ONLY, GLOBAL=YES", "RF"]
        lines += _bolt_prints(plan, "")
        lines += [
            "*NODE FILE",
            "U",
            "*EL FILE",
            "S, E, PEEQ" if plastic else "S, E",
            "*END STEP",
        ]
        shifted = offsets(pull, spins, pushed)
        plan.pushes.append((shifted, 1.0, pull, spins, pushed))
        plan.cases.append({"name": case.name, "step": stage, "reaction_offsets": shifted})
        if last:
            plan.reaction_offsets = shifted
            plan.load_rows = pushed
    return lines


def _case_offsets(
    plan: Plan,
    pull: list[float],
    spins: list[Spin],
    rows: list[str],
    nodes: dict[int, tuple[float, float, float]],
    solids: dict[int, list[tuple[int, list[int]]]],
    body_of: dict[str, int],
    materials: list[Material],
    shells: tuple[ShellSection, ...] | list[ShellSection],
) -> dict[str, list[float]]:
    """한 케이스의 반력에 더할 몫 — 그 케이스의 관성 하중 · 반력 절점에 직접 건
    하중(`write_static`
    의 마지막 단계와 같은 셈)."""
    if not plan.printed_sets:
        return {}
    inertia = (
        _inertia_offsets(
            plan.printed_sets, pull, nodes, solids, body_of, materials, shells, spins
        )
        if any(pull) or spins
        else {}
    )
    pushed = _load_offsets(plan.printed_sets, rows, nodes, solids, shells, plan.local_frames)
    zero = [0.0, 0.0, 0.0]
    out: dict[str, list[float]] = {}
    for region, names in plan.reaction_sets.items():
        row = names if isinstance(names, list) else [names, names, names]
        vector = [
            inertia.get(name, zero)[axis] + pushed.get(name, zero)[axis] if name else 0.0
            for axis, name in enumerate(row)
        ]
        if any(vector):
            out[region] = vector
    return out


#: 반력이 구속식을 타고 오는 종속 절점의 묶음 — 절점마다 힘을 찍는다.
SHARED_SET = "BONDRF"


def add_shares(
    plan: Plan,
    shares: dict[str, dict[int, list[list[float]]]],
    joined: set[int],
    nodes: dict[int, tuple[float, float, float]],
    solids: dict[int, list[tuple[int, list[int]]]],
    body_of: dict[str, int],
    materials: list[Material],
    shells: tuple[ShellSection, ...] | list[ShellSection],
) -> None:
    """**본딩의 구속식을 타고 온 힘을 반력에 넣는다**(`lever.Result.shares`). ccx 의 RF 는 그
    절점에 닿은 요소의 내력뿐이라, 접합면이 구속에 걸리면 상대 파트가 준 힘이 빠진다. 종속
    절점의 힘을 찍게 하고 추출이 식의 계수로 더한다 — 그 절점에 직접 걸린 하중의 몫도 같은
    계수로 넘긴다.

    접합면(`joined`)에 닿은 구속의 **막지 않은 축은 0** 이다 — 거기서 읽히는 힘은 구속이 버틴
    것이 아니라 본딩이 넘긴 것이다."""
    for region, (_, axes) in plan.reaction_holds.items():
        names = plan.reaction_sets.get(region)
        if names is None or not plan.reaction_nodes[region] & joined:
            continue
        row = names if isinstance(names, list) else [names, names, names]
        if all(axes):
            continue
        plan.reaction_sets[region] = [
            name if axis else None for name, axis in zip(row, axes, strict=True)
        ]
        for target, *_ in plan.pushes:
            if region in target:
                target[region] = [
                    value if axis else 0.0
                    for value, axis in zip(target[region], axes, strict=True)
                ]
    for region in [
        one
        for one in plan.reaction_sets
        if any(node in plan.tilted and node in joined for node in plan.reaction_nodes[one])
    ]:
        # 기운 구속식과 본딩 식이 한 절점에서 만나면 어느 쪽이 버틴 힘인지 가를 수 없다.
        del plan.reaction_sets[region]
        shares.pop(region, None)
        plan.skipped.append(
            condition_model.Note(
                f"영역 「{region}」 반력",
                "본딩한 면이나 그 모서리에 축이 전역과 다른 좌표계의 변위를 걸어 반력을 읽지 "
                "않았습니다 — 구속은 걸렸습니다.",
            )
        )
    if not shares or not plan.printed_sets:
        return
    carriers = sorted({node for rows in shares.values() for node in rows})
    single = {str(node): frozenset({node}) for node in carriers}
    zero = [0.0, 0.0, 0.0]
    for target, factor, pull, spins, rows in plan.pushes:
        inertia = (
            _inertia_offsets(single, pull, nodes, solids, body_of, materials, shells, spins)
            if any(pull) or spins
            else {}
        )
        pushed = _load_offsets(single, rows, nodes, solids, shells, plan.local_frames)
        for region, matrices in shares.items():
            total = list(target.get(region, zero))
            for node, matrix in matrices.items():
                mine, theirs = inertia.get(str(node), zero), pushed.get(str(node), zero)
                for axis in range(3):
                    total[axis] += factor * sum(
                        matrix[axis][j] * (mine[j] + theirs[j]) for j in range(3)
                    )
            if any(total):
                target[region] = total
    lines: list[str] = []
    printed = False
    for line in plan.text.split("\n"):
        if line.startswith("*STEP") and not any(
            one.startswith(f"*NSET, NSET={SHARED_SET}") for one in lines
        ):
            lines += _nset(SHARED_SET, set(carriers))
        printed = printed or line.endswith("TOTALS=ONLY, GLOBAL=YES")
        if line.startswith("*NODE FILE") and printed:
            lines += [f"*NODE PRINT, NSET={SHARED_SET}, GLOBAL=YES", "RF"]
            printed = False
        lines.append(line)
    plan.text = "\n".join(lines)
    plan.reaction_shares = {
        region: {str(node): matrix for node, matrix in matrices.items()}
        for region, matrices in shares.items()
    }


def _bolt_prints(plan: Plan, suffix: str, only: list[str] | None = None) -> list[str]:
    """단면 앞쪽 절점의 내력 합(볼트 힘) · 기준점의 변위(조임량)를 `.dat` 에 찍는 줄 —
    `suffix` 가 `A` 면 ① 의 집합이다(`Plan.bolt_report`). `only` 를 주면 그 볼트들만(정적
    다단에서 그 케이스가 새로 조이는 것 — 앞에서 조인 볼트의 「조인 힘」 을 덮지 않게)."""
    out: list[str] = []
    for name, row in plan.bolt_report.items():
        if only is not None and name not in only:
            continue
        out += [f"*NODE PRINT, NSET={row['set']}CUT{suffix}, TOTALS=ONLY", "RF"]
        out += [f"*NODE PRINT, NSET={row['set']}{suffix}", "U"]
    return out


def _hold_reaction(
    plan: Plan,
    rule: condition_model.Constraint,
    name: str,
    members: set[int],
    normal: list[float] | None = None,
    *,
    held: tuple[int, Axes] | None = None,
) -> None:
    """변형체 면 구속 하나를 반력 자리로 적는다 — 집합 `name` 은 부른 쪽이 이미 썼다. 같은
    영역에 구속이 둘이면 막는 축 · 절점을 합친다(겹친 절점은 `_separate_reactions` 가
    가른다)."""
    axes = held[1] if held is not None else held_axes(rule, normal)
    if axes is None:
        return
    rank = held[0] if held is not None else held_directions(rule)
    nodes = frozenset(members)
    plan.printed_sets[name] = nodes
    before = plan.reaction_holds.get(rule.region)
    if before is not None:
        rank = max(rank, before[0])
        axes = (axes[0] or before[1][0], axes[1] or before[1][1], axes[2] or before[1][2])
        nodes = nodes | plan.reaction_nodes[rule.region]
    else:
        plan.reaction_sets[rule.region] = name
    plan.reaction_holds[rule.region] = (rank, axes)
    plan.reaction_nodes[rule.region] = nodes


def _separate_reactions(plan: Plan) -> list[str]:
    """변형체 면 구속의 반력 절점을 **축마다 겹치지 않게** 가르고
    (`statics.separate_reactions`), 새로 필요한 집합을 세운다. 경계 조건의 집합은 그대로
    둔다. 강체 · 원격점 묶음은 건드리지 않는다 — 그 절점은 변형체 구속에서 이미
    뺐다(`bound`). 찍지 않을 집합은 지운다."""
    split = separate_reactions(
        [
            (region, rank, axes, plan.reaction_nodes[region])
            for region, (rank, axes) in plan.reaction_holds.items()
        ]
    )
    named = {nodes: name for name, nodes in plan.printed_sets.items()}
    lines: list[str] = []
    for region in plan.reaction_holds:
        base = str(plan.reaction_sets[region])
        own = split.get(region)
        if own is None:
            logger.info("반력 %s — 절점이 모두 다른 구속의 몫이라 읽지 않습니다", region)
            del plan.reaction_sets[region], plan.reaction_nodes[region]
            continue
        names: list[str | None] = []
        for nodes in own:
            if not nodes:
                names.append(None)
                continue
            name = named.get(nodes)
            if name is None:
                name = f"{base}R{sum(1 for one in plan.printed_sets if one.startswith(base))}"
                lines += _nset(name, set(nodes))
                plan.printed_sets[name] = nodes
                named[nodes] = name
            names.append(name)
        if names[0] is not None and names[0] == names[1] == names[2]:
            plan.reaction_sets[region] = names[0]
        else:
            plan.reaction_sets[region] = names
        if own != (plan.reaction_nodes[region],) * 3:
            logger.info(
                "반력 %s — 다른 구속과 나눈 절점은 축마다 그쪽 몫으로 뺐습니다", region
            )
    for region, value in plan.reaction_sets.items():
        if isinstance(value, str) and region not in plan.reaction_holds:
            plan.printed_sets.setdefault(value, plan.reaction_nodes[region])
    used = {
        one
        for value in plan.reaction_sets.values()
        for one in ([value] if isinstance(value, str) else value)
        if one
    }
    plan.printed_sets = {
        name: nodes for name, nodes in plan.printed_sets.items() if name in used
    }
    return lines


def _remote_points(
    held_nodes: dict[str, set[int]],
    given: condition_model.Conditions,
    rigid: tuple[RigidBody, ...] | list[RigidBody],
    nodes: dict[int, tuple[float, float, float]],
    centers: dict[str, tuple[float, float, float]] | None = None,
    length_mm: float = 1.0,
) -> dict[int, RigidBody]:
    """**변형체 면의 원격 변위** → 구속 번호마다 면을 원격점 하나에 묶는 묶음.

    `location: cs_origin` 이면 원격점은 그 좌표계의 원점이다(선언된 계의 길이 — `length_mm`).
    갈린 원통면 그룹이면 좌표계가 축 위(`axis_at`)에 서서, 핀을 축으로 돌리는 구속이 된다.

    그 밖에는 원격점을 그룹 중심에 둔다 — 회전이 거기를 지나는 축으로 돈다(비틀림 시험이 끝면
    중심을 축으로 돌린다). **중심은 CAD 가 잰 면적 중심이다**(`centers`, Ansys 의 원격점과 같은
    자리). 절점 평균은 메시가 고르지 않은 만큼 비켜나고, 축이 비켜나면 6도 돌릴 때 면이 옆으로
    밀려 옆 반력이 생긴다(실측 2026-10-08 비틀림, 요소 3 mm: 절점 평균 Fy 408 N · 면적 중심
    4 N — 순수 비틀림이라 0 언저리여야 한다). 지문이 없을 때만 절점 평균으로 둔다. 면은 그
    점에 **강체로** 묶는다(`*RIGID BODY`): 시편을 물리는 그립 · 누르는 노즈처럼 시험 기구는
    강체라 그 뜻에 맞는다. 강체 파트의 면이면 그 파트의 기준점을 쓰므로 여기서 만들지 않는다
    (`_rigid_hold`).

    기준점 번호는 메시 절점 · 강체 파트의 기준점 다음부터다. 두 원격 변위가 모서리 절점을
    나눠 가지면 먼저 온 쪽이 쥔다(한 절점이 두 묶음에 들면 ccx 가 거절한다).
    """
    if not nodes:
        return {}
    top = max([max(nodes), *(one.rot for one in rigid)])
    taken = _bound(rigid)
    made: dict[int, RigidBody] = {}
    for index, rule in enumerate(given.constraints):
        if rule.kind != "remote_displacement":
            continue
        members = held_nodes.get(rule.region) or set()
        if not members or any(members <= body.nodes for body in rigid):
            continue
        free = members - taken
        if not free:
            continue
        taken |= free
        point = _remote_point(rule, free, given, nodes, centers or {}, length_mm)
        made[index] = RigidBody(
            part=rule.region,
            name=f"REMOTE{len(made) + 1}",
            nodes=frozenset(free),
            ref=top + 2 * len(made) + 1,
            rot=top + 2 * len(made) + 2,
            point=point,
        )
    return made


def _remote_point(
    rule: condition_model.Constraint,
    members: set[int],
    given: condition_model.Conditions,
    nodes: dict[int, tuple[float, float, float]],
    centers: dict[str, tuple[float, float, float]],
    length_mm: float,
) -> tuple[float, float, float]:
    """원격점 자리(mm) — 좌표계 원점이거나 면적 중심(없으면 절점 평균, `_remote_points`)."""
    frame = next((one for one in given.frames if one.name == rule.cs), None)
    if rule.location == "cs_origin" and frame is not None:
        x, y, z = (one * length_mm for one in frame.origin)
        return (x, y, z)
    center = centers.get(rule.region)
    if center is not None:
        return center
    x, y, z = (sum(nodes[node][axis] for node in members) / len(members) for axis in range(3))
    return (x, y, z)


def _rigid_hold(
    index: int | str,
    rule: condition_model.Constraint,
    owner: RigidBody,
    length_mm: float = 1.0,
    frames: list[condition_model.Frame] | None = None,
) -> tuple[list[str], list[_Tilt], condition_model.Note | None]:
    """강체 파트 면의 구속 — **기준점 · 회전 절점**에 건다.

    고정 지지는 여섯 자유도를 다 막는다. 원격 변위는 성분마다(`None` 자유 · 0 고정 · 그 밖은
    그만큼) — 이동은 기준점, 회전은 회전 절점의 이동 자유도(라디안)다. 그 밖의 구속은 강체 면에
    뜻이 없어 막는다(Ansys 도 같다).

    좌표계의 축이 전역과 나란하면(원점만 옮긴 계) 성분이 전역 성분과 같다. 돌아간 계는
    전역으로 풀리는 성분만 여기서 걸고, 안 풀리는 것은 구속식 재료(`_Tilt`)로 돌려준다
    (`_in_axes`). 회전 절점의 자유도는 회전 벡터의 성분이라 이동과 똑같이 옮긴다.
    """
    what = f"구속 「{rule.name}」({rule.kind})"
    if rule.kind == "fixed_support":
        moves: tuple[float | None, ...] = (0.0, 0.0, 0.0)
        turns: tuple[float | None, ...] = (0.0, 0.0, 0.0)
        tilts: list[_Tilt] = []
    elif rule.kind == "remote_displacement":
        plain, slopes, why = _in_axes(rule, frames or [])
        if why is not None:
            return [], [], why
        moves, turns = plain.components[:3], plain.rotations[:3]
        tilts = [
            _Tilt(
                rule,
                frozenset({owner.rot if one.turning else owner.ref}),
                [
                    (axis, math.radians(value) if one.turning else value * length_mm)
                    for axis, value in one.rows
                ],
            )
            for one in slopes
        ]
    else:
        return (
            [],
            [],
            condition_model.Note(
                what,
                f"강체 파트 「{owner.part}」 의 면에는 고정 지지 · 원격 변위만 걸 수 있습니다 "
                "— 그 파트를 변형체로 두세요.",
            ),
        )
    held = [
        (owner.ref, dof, value * length_mm)
        for dof, value in enumerate(moves, start=1)
        if value is not None
    ] + [
        (owner.rot, dof, math.radians(value))
        for dof, value in enumerate(turns, start=1)
        if value is not None
    ]
    if not held:
        if tilts:
            return [], tilts, None
        return [], [], condition_model.Note(what, "여섯 성분이 모두 자유라 구속이 아닙니다.")
    name = f"HOLD{index}"
    lines = ["*NSET, NSET=" + name, str(owner.ref), "*BOUNDARY"]
    lines += [f"{node}, {dof}, {dof}, {value:.8g}" for node, dof, value in held]
    return lines, tilts, None


def _aligned(frame: condition_model.Frame) -> bool:
    """좌표계의 축이 전역 X · Y · Z 와 나란한가(원점만 옮긴 계)."""
    axes = (frame.x_axis, frame.y_axis, frame.z_axis)
    return all(abs(axis[index] - 1.0) < 1e-6 for index, axis in enumerate(axes))


#: 절점 자유도 셋에 건 식 하나 — (전역 방향 벡터, 값): 「벡터 · u = 값」.
Row = tuple[tuple[float, float, float], float]
#: 식을 정리할 때 0 으로 보는 계수 — 좌표계의 축은 여섯 자리쯤으로 온다. 이보다 작은 것을 축
#: 삼아 나누면 어긋난 반올림이 큰 변위가 된다(약 0.006°).
TILT_ZERO = 1e-4


@dataclass
class _Slope:
    """기운 좌표계의 이동 또는 회전 중 고정된 성분들 — 값은 선언한 단위(길이 · 도)다."""

    rows: list[Row]
    turning: bool = False


@dataclass
class _Tilt:
    """전역 성분으로 못 옮긴 구속 — 그 절점마다 `rows` 를 구속식으로 건다(덱 단위)."""

    rule: condition_model.Constraint
    nodes: frozenset[int]
    rows: list[Row]


def _reduce(
    rows: list[Row], known: dict[int, float] | None = None
) -> tuple[list[tuple[int, dict[int, float], float]], bool]:
    """한 절점의 식들을 **서로 다른 종속 자유도**의 식으로 정리한다 — (종속 자유도, {다른
    자유도: 계수}, 값)들과 「맞서나」. 「u종속 + Σ 계수 x u = 값」 이다.

    `known` 은 다른 구속이 이미 정한 자유도(1 · 2 · 3) → 값이다 — 종속으로 쓰지 않는다(ccx 는
    고정된 자유도를 종속으로 못 받는다). 정리하고 남은 것이 「0 = 값」 이면 두 구속이 맞서는
    것이고, 「0 = 0」 이면 이미 걸린 것이라 버린다. 축은 가장 큰 계수로 고른다(계수가 작은
    자유도로 나누면 오차가 커진다)."""
    known = known or {}
    work = [[*axis, value] for axis, value in rows]
    size = max([1.0e-9, *(abs(row[3]) for row in work), *(abs(one) for one in known.values())])
    pivots: list[tuple[int, int]] = []
    free = [dof for dof in range(3) if dof + 1 not in known]
    while True:
        left = [at for at in range(len(work)) if all(at != one for one, _ in pivots)]
        spare = [dof for dof in free if all(dof != one for _, one in pivots)]
        best = max(
            ((abs(work[at][dof]), at, dof) for at in left for dof in spare),
            default=(0.0, 0, 0),
        )
        if best[0] <= TILT_ZERO:
            break
        _, at, dof = best
        head = work[at][dof]
        work[at] = [one / head for one in work[at]]
        for other in range(len(work)):
            factor = work[other][dof]
            if other != at and factor:
                work[other] = [
                    mine - factor * theirs
                    for mine, theirs in zip(work[other], work[at], strict=True)
                ]
        pivots.append((at, dof))
    clash = any(
        abs(row[3] - sum(row[dof - 1] * value for dof, value in known.items()))
        > TILT_ZERO * size
        for at, row in enumerate(work)
        if all(at != one for one, _ in pivots)
    )
    solved = []
    for at, dof in sorted(pivots, key=lambda one: one[1]):
        others = {
            other + 1: work[at][other]
            for other in range(3)
            if other != dof
            and abs(work[at][other]) > 1e-9
            and known.get(other + 1, 1.0) != 0.0
        }
        solved.append((dof + 1, others, work[at][3]))
    return solved, clash


def _in_axes(
    rule: condition_model.Constraint, frames: list[condition_model.Frame]
) -> tuple[condition_model.Constraint, list[_Slope], condition_model.Note | None]:
    """좌표계의 성분을 **전역 성분으로** — 돌려주는 것: 전역 성분으로 적은 구속 · 전역으로 못
    옮긴 것 · 까닭.

    세 성분을 다 정했거나 정한 방향이 전역 축 위에 있으면 전역 성분과 꼭 같다. 자유 · 고정이
    섞인 기운 방향은 옮길 수 없다 — 절점마다 구속식 「축 · u = 값」 으로 건다(`_tilted_lines`).
    """
    if rule.cs in condition_model.GLOBAL_FRAMES:
        return rule, [], None
    frame = next((one for one in frames if one.name == rule.cs), None)
    if frame is None:
        return (
            rule,
            [],
            condition_model.Note(
                f"구속 「{rule.name}」({rule.kind})", f"좌표계 「{rule.cs}」 가 없습니다."
            ),
        )
    if _aligned(frame):
        return replace(rule, cs="global"), [], None
    axes = (frame.x_axis, frame.y_axis, frame.z_axis)
    slopes: list[_Slope] = []

    def moved(values: tuple[float | None, ...], turning: bool) -> tuple[float | None, ...]:
        rows: list[Row] = []
        for axis, value in zip(axes, values[:3], strict=False):
            size = math.sqrt(sum(one * one for one in axis)) or 1.0
            if value is not None:
                rows.append(((axis[0] / size, axis[1] / size, axis[2] / size), float(value)))
        solved, _ = _reduce(rows)
        if all(abs(one) <= TILT_ZERO for _, others, _ in solved for one in others.values()):
            found = {dof: value for dof, _, value in solved}
            return tuple(found.get(dof) for dof in (1, 2, 3))
        slopes.append(_Slope(rows, turning))
        return (None, None, None)

    components = moved(rule.components, False)
    rotations = (
        moved(rule.rotations, True) if rule.kind == "remote_displacement" else rule.rotations
    )
    return (
        replace(rule, cs="global", components=components, rotations=rotations),
        slopes,
        None,
    )


def _slanted(
    given: condition_model.Conditions, held_nodes: dict[str, set[int]], bound: set[int]
) -> set[int]:
    """기운 좌표계의 변위 제어가 구속식으로 쥐는 절점 전부(`_in_axes` 가 못 옮긴 것)."""
    out: set[int] = set()
    for rule in given.constraints:
        if rule.kind == "displacement" and _in_axes(rule, given.frames)[1]:
            out |= held_nodes.get(rule.region) or set()
    return out - bound


def _shared_supports(
    given: condition_model.Conditions,
    held_nodes: dict[str, set[int]],
    shapes: dict[str, dict[str, Any]] | None,
    nodes: dict[int, tuple[float, float, float]],
    slanted: set[int],
) -> dict[int, list[Row]]:
    """기운 변위 제어와 **모서리를 나누는** 기울어진 마찰 없는 지지 · 원통 지지의 식 — 그
    절점에서는 그 둘이 스스로 걸지 않으므로(`_frictionless` 는 다른 구속의 절점을 빼고, 원통
    지지는 `_holds` 가 뺀다) 여기서 함께 푼다."""
    out: dict[int, list[Row]] = {}
    for rule in given.constraints:
        shared = (held_nodes.get(rule.region) or set()) & slanted
        if not shared:
            continue
        shape = (shapes or {}).get(rule.region) or {}
        if rule.kind == "frictionless":
            normal = shape.get("normal")
            size = math.sqrt(sum(float(one) ** 2 for one in normal or [])) or 1.0
            unit = [float(one) / size for one in normal or []]
            if len(unit) == 3 and max(abs(one) for one in unit) < 0.999:
                for node in shared:
                    out.setdefault(node, []).append(((unit[0], unit[1], unit[2]), 0.0))
        elif rule.kind == "cylindrical":
            origin, axis = axis_point(shape), shape.get("axis")
            if origin is None or not isinstance(axis, list):
                continue
            for node in shared:
                basis = cylinder_basis(nodes, node, (origin, [float(one) for one in axis]))
                for hold, way in zip(
                    (rule.radial, rule.tangential, rule.axial), basis or (), strict=False
                ):
                    if hold == "fixed":
                        out.setdefault(node, []).append(((way[0], way[1], way[2]), 0.0))
    return out


def _slanted_reaction(
    plan: Plan,
    rule: condition_model.Constraint,
    name: str,
    members: set[int],
    slopes: list[_Slope],
    given: condition_model.Conditions,
    held_nodes: dict[str, set[int]],
    shapes: dict[str, dict[str, Any]] | None,
) -> None:
    """기운 변위 제어의 반력 자리. **구속식으로 걸어도 읽힌다** — ccx 의 절점 힘(RF)은 그
    절점에 닿은 요소의 내력 합이라 구속식의 종속 절점에서도 버틴 힘 그대로다(실측 2.21).

    모서리를 나눈 다른 구속과 힘이 섞이면 읽지 않는다 — 한 절점의 힘을 축마다 가르는
    규칙(`separate_reactions`)은 두 구속이 다른 전역 축을 막을 때만 맞다. 세 방향을 다 막는
    구속의 절점은 그쪽 몫으로 온전히 넘어가므로 괜찮다."""
    rows = [row for one in slopes for row in one.rows]
    axes: Axes = (
        any(abs(way[0]) > TILT_ZERO for way, _ in rows),
        any(abs(way[1]) > TILT_ZERO for way, _ in rows),
        any(abs(way[2]) > TILT_ZERO for way, _ in rows),
    )
    for other in given.constraints:
        if other is rule or not (held_nodes.get(other.region) or set()) & members:
            continue
        theirs: Axes | None
        if other.kind == "cylindrical":
            theirs = (True, True, True)
        else:
            plain, tilted, _ = _in_axes(other, given.frames)
            normal = ((shapes or {}).get(other.region) or {}).get("normal")
            theirs = (True, True, True) if tilted else held_axes(plain, normal)
            if not tilted and held_directions(plain) == 3:
                continue
        if theirs is not None and any(
            mine and other_ for mine, other_ in zip(axes, theirs, strict=True)
        ):
            plan.skipped.append(
                condition_model.Note(
                    f"구속 「{rule.name}」({rule.kind}) 반력",
                    f"「{other.name}」 과 모서리를 나누고 막는 방향이 서로 비스듬해 반력을 "
                    "가를 수 없어 읽지 않았습니다 — 구속은 걸렸습니다.",
                )
            )
            return
    _hold_reaction(plan, rule, name, members, held=(len(rows), axes))


def _tilted_lines(
    written: list[str],
    tilts: list[_Tilt],
    shared: dict[int, list[Row]],
    nodes: dict[int, tuple[float, float, float]],
    plan: Plan,
    top_node: int,
) -> list[str]:
    """기운 좌표계의 구속 → 절점마다 구속식(`*EQUATION`) 「축 · u = 값」.

    국부 좌표계(`*TRANSFORM`)를 세우지 않는다 — 그러면 그 절점의 하중 · 본딩 식까지 국부로
    읽힌다(`_frictionless` 와 같은 까닭). 0 이 아닌 값은 새 절점의 1번 자유도에 두고 식의
    끝항으로 뺀다 — 그 자유도가 단계를 따라 오르므로 강제 변위와 똑같이 증분된다.

    **한 절점의 구속을 모두 함께 푼다**(`_reduce`) — 이미 쓴 경계 조건(`written`)이 막은
    자유도는 종속으로 쓰지 않고, 이미 걸린 것과 같은 식은 버리고, 맞서면 막는다.
    """
    wanted: dict[int, list[Row]] = {}
    rule_of: dict[int, condition_model.Constraint] = {}
    for tilt in tilts:
        for node in tilt.nodes:
            wanted.setdefault(node, []).extend(tilt.rows)
            rule_of.setdefault(node, tilt.rule)
    plan.tilted.update({node: rule.name for node, rule in rule_of.items()})
    known = _written_holds(written, set(wanted))
    equations: list[str] = []
    carriers: dict[float, int] = {}
    for node in sorted(wanted):
        solved, clash = _reduce(wanted[node] + shared.get(node, []), known.get(node))
        if clash:
            rule = rule_of[node]
            plan.refused.append(
                condition_model.Note(
                    f"구속 「{rule.name}」({rule.kind})",
                    f"좌표계 「{rule.cs}」 의 성분이 같은 자리의 다른 구속과 맞섭니다 — 한 "
                    "점을 두 곳으로 움직이라는 조건입니다. 겹친 면이나 값을 고치세요.",
                )
            )
            return []
        for dof, others, value in solved:
            terms = [(node, dof, 1.0), *((node, at, one) for at, one in others.items())]
            if abs(value) > 1e-15:
                key = float(f"{value:.10g}")
                carrier = carriers.setdefault(key, top_node + len(carriers) + 1)
                terms.append((carrier, 1, -1.0))
            equations.append(str(len(terms)))
            equations.append(", ".join(f"{one}, {at}, {c:.10g}" for one, at, c in terms))
    if not equations:
        return []
    lines: list[str] = []
    if carriers:
        x, y, z = next(
            (nodes[node] for node in sorted(wanted) if node in nodes), (0.0, 0.0, 0.0)
        )
        lines += ["*NODE", *(f"{one}, {x:.6f}, {y:.6f}, {z:.6f}" for one in carriers.values())]
        plan.extra_nodes += carriers.values()
    lines += ["*EQUATION", *equations]
    if carriers:
        lines.append("*BOUNDARY")
        lines += [f"{one}, 1, 1, {value:.10g}" for value, one in carriers.items()]
    return lines


def _written_holds(lines: list[str], wanted: set[int]) -> dict[int, dict[int, float]]:
    """이미 쓴 `*BOUNDARY` 줄 → 절점마다 {자유도: 값}(`wanted` 의 절점만)."""
    sets: dict[str, set[int]] = {}
    found: dict[int, dict[int, float]] = {}
    block, name = "", ""
    for line in lines:
        if line.startswith("*"):
            block = line.split(",")[0].strip().upper()
            name = line.split("NSET=")[-1].split(",")[0].strip() if block == "*NSET" else ""
            continue
        parts = [one.strip() for one in line.split(",")]
        if block == "*NSET":
            sets.setdefault(name, set()).update(int(one) for one in parts if one.isdigit())
        elif block == "*BOUNDARY":
            members = {int(parts[0])} if parts[0].isdigit() else sets.get(parts[0], set())
            for node in members & wanted:
                for dof in range(int(parts[1]), int(parts[2]) + 1):
                    if dof <= 3:
                        found.setdefault(node, {})[dof] = float(parts[3])
    return found


def _displacement(
    name: str, rule: condition_model.Constraint, members: set[int], length_mm: float = 1.0
) -> tuple[list[str], condition_model.Note | None]:
    """변위 제어 — 성분마다 **정한 값만큼** 움직인다. `None` 은 자유다.

    힘이 아니라 변위로 당기는 까닭(CompCore 의 전단 이음 폴더): 이음이 미끄러져도 강체 운동이
    안 되어 정적 해석이 풀린다. 힘으로 당기면 미끄러지는 순간 붙잡을 것이 없다.

    전역 성분만 받는다 — 좌표계의 성분은 부른 쪽이 옮긴다(`_in_axes`). 못 옮기는 기운 성분은
    구속식으로 건다(`_tilted_lines`).
    """
    held = [
        (dof, value * length_mm)
        for dof, value in enumerate(rule.components[:3], start=1)
        if value is not None
    ]
    if not held:
        return [], condition_model.Note(
            f"구속 「{rule.name}」", "세 성분이 모두 자유라 구속이 아닙니다."
        )
    lines = _nset(name, members)
    lines.append("*BOUNDARY")
    lines += [f"{name}, {dof}, {dof}, {value:.8g}" for dof, value in held]
    return lines, None


def _frictionless(
    name: str,
    rule: condition_model.Constraint,
    members: set[int],
    shape: dict[str, Any] | None,
    others: set[int] | frozenset[int] = frozenset(),
) -> tuple[list[str], condition_model.Note | None, bool]:
    """마찰 없는 지지 — **면의 법선 방향만** 막는다. 면을 따라서는 자유롭게 미끄러진다.
    돌려주는 셋째 값은 「기울어진 면인가」 — 그때는 반력을 읽지 않는다.

    법선은 CAD 지문의 `normal` 이다(선언이 정본). 축에 나란한 면은 그 축 하나를 막는다.
    **기울어진 면은 절점마다 구속식 「n · u = 0」**(`*EQUATION`, 2026-11-16 — 전에는 「못 거는
    구속」 이었다). 국부 좌표계(`*TRANSFORM`)를 세우면 그 절점의 하중까지 국부로 읽혀 하중 길을
    함께 고쳐야 하는데(`Plan.local_frames`), 구속식은 하중을 건드리지 않는다. 모달의 대칭면 ·
    미끄럼 받침에 흔히 쓴다. 다른 구속에 묶인 절점(`others`, 모서리)은 이미 막혔으므로 뺀다 —
    ccx 는 고정된 자유도를 구속식의 종속으로 받지 않는다. 그 영역의 반력은 읽지 않는다 —
    읽을 수는 있다(ccx 의 RF 는 요소 내력의 합이라 구속식이 버틴 힘도 나온다, 실측 2026-12-25
    `_slanted_reaction`). 여기서는 아직 자리를 안 적는다.
    """
    normal = (shape or {}).get("normal")
    if not isinstance(normal, list) or len(normal) != 3:
        return (
            [],
            condition_model.Note(
                f"구속 「{rule.name}」",
                f"영역 「{rule.region}」 에 법선이 없습니다(평면이어야 합니다).",
            ),
            False,
        )
    size = math.sqrt(sum(float(one) ** 2 for one in normal))
    unit = [float(one) / size for one in normal] if size else [0.0, 0.0, 0.0]
    axis = max(range(3), key=lambda index: abs(unit[index]))
    if abs(unit[axis]) < 0.999:
        lines = ["*EQUATION"]
        for node in sorted(members - set(others)):
            terms = [(axis + 1, unit[axis])] + [
                (index + 1, unit[index])
                for index in range(3)
                if index != axis and abs(unit[index]) > 1e-12
            ]
            lines.append(str(len(terms)))
            lines.append(", ".join(f"{node}, {dof}, {value:.10g}" for dof, value in terms))
        return lines, None, True
    lines = _nset(name, members)
    lines += ["*BOUNDARY", f"{name}, {axis + 1}, {axis + 1}, 0.0"]
    return lines, None, False


def _cylindrical(
    name: str,
    rule: condition_model.Constraint,
    members: set[int],
    shape: dict[str, Any] | None,
) -> tuple[list[str], condition_model.Note | None, tuple[list[float], list[float]] | None]:
    """원통 지지 — 국부 좌표계를 세우고 방향마다 고정 · 자유를 건다.

    `*TRANSFORM, TYPE=C` 는 **축 위의 두 점**으로 계를 세운다. 그 계에서 자유도 1 이 반경,
    2 가 접선, 3 이 축이다(CalculiX 설명서). 셋 다 자유면 구속이 아니므로 거절한다 — 조용히
    넘기면 그 모델은 떠 있고, 0 Hz 모드가 줄줄이 나온다.
    """
    origin = axis_point(shape or {})
    axis = (shape or {}).get("axis")
    if not (origin is not None and isinstance(axis, list)):
        return (
            [],
            condition_model.Note(
                f"구속 「{rule.name}」",
                f"영역 「{rule.region}」 에 원통 축이 없습니다 — CAD 지문에 `axis` 가 "
                f"필요합니다.",
            ),
            None,
        )
    held = [
        index
        for index, hold in enumerate((rule.radial, rule.tangential, rule.axial), start=1)
        if hold == "fixed"
    ]
    if not held:
        return (
            [],
            condition_model.Note(
                f"구속 「{rule.name}」", "반경 · 접선 · 축이 모두 자유라 구속이 아닙니다."
            ),
            None,
        )
    second = [origin[index] + axis[index] for index in range(3)]
    lines = _nset(name, members)
    frame = (origin, [float(one) for one in axis])
    lines += [
        f"*TRANSFORM, NSET={name}, TYPE=C",
        ", ".join(f"{one:.6f}" for one in (*origin, *second)),
        "*BOUNDARY",
    ]
    # 자유도 번호가 **국부 계의 것**이다: 1 반경 · 2 접선 · 3 축.
    lines += [f"{name}, {dof}, {dof}, 0.0" for dof in held]
    return lines, None, frame


def write_harmonic(
    *,
    nodes: dict[int, tuple[float, float, float]],
    solids: dict[int, list[tuple[int, list[int]]]],
    body_of: dict[str, int],
    materials: list[Material],
    held_nodes: dict[str, set[int]],
    load_nodes: dict[str, set[int]],
    load_faces: dict[str, list[tuple[int, str]]],
    load_areas: dict[str, dict[int, float]],
    given: condition_model.Conditions,
    shapes: dict[str, dict[str, Any]] | None = None,
    plan_of: HarmonicPlan,
    modes: int,
    second_order: bool,
    rigid: tuple[RigidBody, ...] | list[RigidBody] = (),
    shells: tuple[ShellSection, ...] | list[ShellSection] = (),
    ties: Sequence[Tie | Slide | Lever] = (),
    centers: dict[str, tuple[float, float, float]] | None = None,
    length_mm: float = 1.0,
    springs: Springs | None = None,
    stress_mpa: float = 1.0,
    element_size_mm: float = 1.0,
) -> Plan:
    """조화 응답 덱 — **한 파일에 두 단계다.**

    Ansys 는 모달 덱과 조화 덱을 따로 내고 뒤 덱이 앞의 `file.db` 를 이어받는다. CalculiX 는
    `*FREQUENCY, STORAGE=YES` 로 모드를 남기고 **다음 단계**에서 그것을 쓰므로 파일이 하나다 —
    「앞 덱을 먼저 풀어야 한다」 는 함정이 아예 없다.

    **감쇠는 `*MODAL DAMPING` 한 줄이다.** Ansys 에서는 그 속성이 덱에 안 실려 `DMPRAT` 명령
    조각을 넣어야 했는데(실측 2026-10-02), 여기서는 자리가 깔끔하다. 감쇠가 없으면 공진에서
    응답이 끝없이 커지고, 그 큰 수는 그럴듯해 보인다.
    """
    plan = Plan()
    rigid = _seat_rigid(rigid, held_nodes, given, nodes, centers, length_mm, plan)
    lines = _head(nodes, solids, body_of, materials, plan, second_order, rigid, shells, ties)
    lines += _holds(
        held_nodes,
        given,
        plan,
        shapes,
        rigid,
        nodes,
        centers,
        length_mm,
        springs,
        stress_mpa,
        _top_element(solids, shells),
        penalty=contact_stiffness(materials, element_size_mm),
    )

    # ① 모드를 푸고 남긴다. **모드 형상 · 모드 응력도 적는다** — 추출이 잔여 벡터를 빼고
    # 응력을 중첩하는 재료다(`harmonic_read`).
    lines += [
        "*STEP",
        "*FREQUENCY, SOLVER=SPOOLES, STORAGE=YES",
        f"{modes}",
        "*NODE FILE",
        "U",
        "*EL FILE",
        "S",
        "*END STEP",
    ]

    # ② 그 모드로 주파수를 훑는다.
    lines += [
        "*STEP",
        "*MODAL DAMPING",
        f"1, {modes}, {plan_of.damping_ratio:.6g}",
        "*STEADY STATE DYNAMICS",
        # 범위 · 점 수 · 편향(1 = 고르게).
        #
        # **점 수의 뜻이 Ansys 와 다르다**: CalculiX 는 이 수를 **고유진동수 사이마다** 쓴다
        # (실측 2026-10-03: 90 을 주었더니 200~2000 Hz 에서 268점이 나왔다). 그래서 요청보다
        # 촘촘해지는데, 그 덕에 **봉우리가 점 사이로 빠져나갈 수 없다** — Ansys 쪽에서 2 kHz
        # 간격으로 훑다가 봉우리를 놓친 일이 여기서는 구조적으로 안 생긴다.
        f"{plan_of.low:.6g}, {plan_of.high:.6g}, {plan_of.intervals}, 1",
    ]
    applied_loads = 0
    amplitudes: list[list[str]] = []
    # 하중마다 배율 1 · 위상 0 의 줄 — 잔여 벡터 단계가 하나씩 건다(아래 ③).
    units: list[tuple[condition_model.Load, list[str]]] = []
    for load in given.loads:
        refusal = condition_model.HARMONIC_REFUSED.get(load.kind)
        if refusal is not None:
            # 조화가 받지 않는 하중(볼트 · 회전 속도 · 중력) — 조건 층이 작업을 만들 때 먼저
            # 막는다(`conditions.HARMONIC_REFUSED`). 여기는 그 길을 안 탄 덱의 마지막 둑.
            plan.refused.append(
                condition_model.Note(f"하중 「{load.name}」({load.kind})", refusal)
            )
            continue
        # **가진 프로파일**(CompCore 2026-11-17) — 주파수별 배율은 `*AMPLITUDE`(가로축이
        # 주파수,
        # 실측 2026-11-17: 200 · 296 · 499 Hz 에서 배율 0.571 · 0.640 · 0.785 그대로), 위상은
        # 실수부 cos φ · 허수부 sin φ(`LOAD CASE=2`, 실측: 같은 크기를 실수 · 허수로 나누면 √2
        # 배).
        if not condition_model.table_covers(load.frequency_table, plan_of.low, plan_of.high):
            table = load.frequency_table or ()
            plan.refused.append(
                condition_model.Note(
                    f"하중 「{load.name}」 의 주파수별 배율",
                    f"표({table[0][0]:g}~{table[-1][0]:g} Hz)가 해석 범위"
                    f"({plan_of.low:g}~{plan_of.high:g} Hz)를 다 덮지 않습니다 — 표 밖을"
                    " 어떻게"
                    " 읽을지 솔버마다 달라 걸지 않습니다.",
                )
            )
            continue
        keys = []
        if load.frequency_table:
            name = f"SEBAMP{len(amplitudes) + 1}"
            amplitudes.append(_amplitude_lines(name, load.frequency_table))
            keys.append(f"AMPLITUDE={name}")
        why = None
        for part, case in _phased(load):
            rows, why = _load_rows(
                part,
                load_faces,
                load_areas,
                load_nodes,
                nodes,
                shapes,
                plan.local_frames,
                _elsets(body_of, shells),
                given.frames,
                length_mm,
            )
            if why is not None:
                break
            lines += _keyed(rows, [*keys, *([case] if case else [])])
        if why is not None:
            plan.refused.append(why)
            continue
        plain, _ = _load_rows(
            replace(load, phase=None),
            load_faces,
            load_areas,
            load_nodes,
            nodes,
            shapes,
            plan.local_frames,
            _elsets(body_of, shells),
            given.frames,
            length_mm,
        )
        units.append((load, plain))
        plan.applied.append(f"{load.kind}:{load.region}")
        applied_loads += 1
    if amplitudes:
        # `*AMPLITUDE` 는 모델 줄이다 — 첫 단계 앞에 둔다.
        at = lines.index("*STEP")
        lines[at:at] = [row for block in amplitudes for row in block]
    if not applied_loads:
        plan.refused.append(
            condition_model.Note(
                "조화 응답", "흔드는 하중이 하나도 없습니다 — 응답이 전부 0 으로 나옵니다."
            )
        )
    for pair in given.contacts:
        if pair.kind in LINEARIZED_CONTACTS:
            plan.skipped.append(
                condition_model.Note(
                    f"접촉 「{pair.name}」({pair.kind})",
                    "맞닿은 면의 절점을 공유시켜 **붙은 것으로** 풀었습니다.",
                )
            )
            continue
        plan.refused.append(
            condition_model.Note(f"접촉 「{pair.name}」({pair.kind})", "모르는 접촉입니다.")
        )
    # 훑기 단계에는 응력을 안 적는다 — 앞 단계의 `*EL FILE` 이 이어져 주파수 점마다 모든 절점의
    # 응력이 실린다(실측 2026-11-18: `.frd` 1,000만 줄). 응력은 추출이 모드로 중첩한다.
    lines += ["*NODE FILE", "U", "*EL FILE, FREQUENCY=0", "S", "*END STEP"]
    # ③ **잔여 벡터** — 하중마다 (정적 단계, 거의 0 Hz 훑기 단계). 정적 해에서 모드들이 이미
    # 낸 정적 몫(거의 0 Hz 응답)을 뺀 것이 빠진 높은 모드의 몫이다. 준정적 부품(고유진동수 ≫
    # 범위)은 이것이 없으면 모드 수만큼 작게 나왔다(시험_진동_150Hz: 모드 20 · 40 개에
    # -29.5 · -13 %). 앞 단계의 하중은 지운다(`OP=NEW`).
    for load, plain in units:
        lines += [
            "*STEP",
            "*STATIC",
            "*CLOAD, OP=NEW",
            "*DLOAD, OP=NEW",
            *plain,
            "*NODE FILE",
            "U",
            "*EL FILE",
            "S",
            "*END STEP",
            "*STEP",
            "*MODAL DAMPING",
            f"1, {modes}, {plan_of.damping_ratio:.6g}",
            "*STEADY STATE DYNAMICS",
            f"{RESIDUAL_HZ:.6g}, {2 * RESIDUAL_HZ:.6g}, 2, 1",
            "*CLOAD, OP=NEW",
            "*DLOAD, OP=NEW",
            *plain,
            "*NODE FILE",
            "U",
            "*EL FILE, FREQUENCY=0",
            "S",
            "*END STEP",
        ]
        plan.harmonic_loads.append(
            {
                "name": load.name,
                "table": [list(one) for one in load.frequency_table or ()],
                "phase_deg": float(load.phase or 0.0),
            }
        )
    plan.text = _finish(
        lines, rigid, shells, points=bool(plan.remote_points or plan.extra_nodes)
    )
    return plan


#: 잔여 벡터의 「거의 0 Hz」 훑기 주파수 — 모드 응답 hₘ 가 정적 값과 (f / fₘ)² 만큼만 다르면
#: 된다. 고유진동수 1 Hz 인 모드도 10⁻⁶ 이다.
RESIDUAL_HZ = 1e-3


def _amplitude_lines(
    name: str, table: tuple[tuple[float, float], ...], *, total: bool = False
) -> list[str]:
    """`*AMPLITUDE` — 한 줄에 (주파수 · 시각, 배율) 넷까지(ccx 의 줄 길이). `total` 이면
    가로축이 총 시각이다(하중 단계, `history`)."""
    pairs = [f"{hz:.9g}, {factor:.9g}" for hz, factor in table]
    head = f"*AMPLITUDE, NAME={name}" + (", TIME=TOTAL TIME" if total else "")
    return [head] + [", ".join(pairs[at : at + 4]) for at in range(0, len(pairs), 4)]


def _phased(load: condition_model.Load) -> list[tuple[condition_model.Load, str]]:
    """위상(도) — 실수부 cos φ 와 허수부 sin φ(`LOAD CASE=2`)로 나눈 하중들. 0 이면 그대로
    하나.

    크기에 곱한다 — 음수가 되면 방향을 뒤집는다(관성 하중은 크기 대신 방향으로 부호를
    읽는다)."""
    phase = load.phase or 0.0
    if math.isclose(math.fmod(phase, 360.0), 0.0, abs_tol=1e-9):
        return [(load, "")]
    angle = math.radians(phase)
    out = []
    for factor, case in ((math.cos(angle), ""), (math.sin(angle), "LOAD CASE=2")):
        if abs(factor) < 1e-12:
            continue
        out.append((_scaled(load, factor), case))
    return out


def _scaled(load: condition_model.Load, factor: float) -> condition_model.Load:
    if load.magnitude is None:
        return load
    if factor < 0 and load.direction is not None:
        flipped = (-load.direction[0], -load.direction[1], -load.direction[2])
        return replace(load, magnitude=load.magnitude * -factor, direction=flipped)
    return replace(load, magnitude=load.magnitude * factor)


def _keyed(rows: list[str], keys: list[str]) -> list[str]:
    """`*CLOAD` · `*DLOAD` 줄에 매개변수(`AMPLITUDE=…` · `LOAD CASE=2`)를 붙인다."""
    if not keys:
        return rows
    tail = ", ".join(keys)
    return [
        f"{line}, {tail}" if line.upper().startswith(("*CLOAD", "*DLOAD")) else line
        for line in rows
    ]


def _load_rows(
    load: condition_model.Load,
    load_faces: dict[str, list[tuple[int, str]]],
    load_areas: dict[str, dict[int, float]],
    load_nodes: dict[str, set[int]],
    nodes: dict[int, tuple[float, float, float]] | None = None,
    shapes: dict[str, dict[str, Any]] | None = None,
    frames: dict[int, tuple[list[float], list[float]]] | None = None,
    elsets: list[str] | None = None,
    axes: list[condition_model.Frame] | None = None,
    length_mm: float = 1.0,
    *,
    rotators: dict[tuple[str, str], int] | None = None,
) -> tuple[list[str], condition_model.Note | None]:
    """하중 한 줄 뭉치 — 압력은 요소면, 힘 · 베어링 · 모멘트는 절점, 가속도 · 중력 · 원심력은
    요소 묶음 전부(`elsets`). 못 걸면 까닭을 돌려준다. `axes` 는 CAD 의 좌표계들(회전 축이
    그 원점을 지난다), `length_mm` 은 그 원점의 길이 단위다. `rotators` 에 있는 모멘트는 그
    면을 묶은 강체의 회전 절점에 건다(큰 변형 — `_moment_bodies`)."""
    if load.kind not in SUPPORTED_LOADS:
        return [], condition_model.Note(
            f"하중 「{load.name}」({load.kind})",
            "CalculiX 경로가 아직 못 거는 하중입니다 — Ansys 로 돌리세요.",
        )
    # **방향 성분은 그 좌표계의 것이다** — 전역으로 옮겨 두면 아래는 전역만 본다(Ansys 와 같은
    # `conditions.in_global`).
    moved = condition_model.in_global(load, axes or [])
    if isinstance(moved, str):
        return [], condition_model.Note(f"하중 「{load.name}」({load.kind})", moved)
    load = moved
    if load.kind in INERTIAL_LOADS:
        return _inertia_rows(load, elsets or [])
    if load.kind == "rotational_velocity":
        return _spin_rows(load, elsets or [], axes or [], length_mm)
    if load.kind == "bolt_pretension":
        # 볼트는 단계를 따로 세운다(`_bolt_blocks`) — 여기로 오면 그 길을 못 탄 것이다.
        return [], condition_model.Note(
            f"하중 「{load.name}」({load.kind})",
            "볼트 예압은 정적 · 선응력 모달에서만 겁니다.",
        )
    if load.magnitude is None:
        return [], condition_model.Note(f"하중 「{load.name}」", "크기가 없습니다.")
    rotator = (rotators or {}).get((load.name, load.region))
    if load.kind == "moment" and rotator is not None:
        return _rotator_rows(load, rotator)
    if load.kind == "moment":
        return _moment_rows(load, load_nodes, nodes, frames)
    if load.kind == "pressure":
        faces = load_faces.get(load.region) or []
        if not faces:
            return [], condition_model.Note(
                f"하중 「{load.name}」", f"영역 「{load.region}」 의 요소면을 못 찾았습니다."
            )
        value = (
            units.stress_from(load.magnitude, load.unit or "MPa") / units.STRESS_UNITS["mpa"]
        )
        return [
            "*DLOAD",
            *(
                # 쉘 요소는 면 하나다(`P`). 법선이 바깥 법선과 반대로 섰으면 부호를 뒤집는다.
                f"{element}, {SHELL_PRESSURE}, {-value:.8g}"
                if face == SHELL_PRESSURE_FLIPPED
                else f"{element}, {face}, {value:.8g}"
                for element, face in faces
            ),
        ], None

    areas = load_areas.get(load.region) or {}
    if not areas or not load_nodes.get(load.region):
        return [], condition_model.Note(
            f"하중 「{load.name}」", f"영역 「{load.region}」 의 절점을 못 찾았습니다."
        )
    direction = load.direction or (0.0, 0.0, -1.0)
    if load.kind == "bearing":
        areas, why = _bearing_shares(load, areas, direction, nodes, shapes)
        if why is not None:
            return [], why
    total = sum(areas.values())
    if total <= 0:
        return [], condition_model.Note(f"하중 「{load.name}」", "면적이 0 입니다.")
    rows = ["*CLOAD"]
    for node, share in sorted(areas.items()):
        portion = load.magnitude * share / total
        vector = [portion * component for component in direction[:3]]
        frame = (frames or {}).get(node)
        if frame is not None:
            # **그 절점은 국부 계로 읽힌다** — 전역 성분을 그대로 적으면 힘이 반경 · 접선 ·
            # 축으로 뒤바뀐다(`Plan.local_frames` 참고).
            vector = _to_local(vector, nodes, node, frame)
        for axis, component in enumerate(vector, start=1):
            if component:
                rows.append(f"{node}, {axis}, {component:.8g}")
    return rows, None


def _elsets(
    body_of: dict[str, int], shells: tuple[ShellSection, ...] | list[ShellSection] = ()
) -> list[str]:
    """요소 묶음 전부 — 솔리드(`E<번호>`) · 쉘. 몸 전체에 거는 하중(가속도 · 중력)이 쓴다."""
    return [f"E{entity}" for entity in sorted(set(body_of.values()))] + [
        sheet.name for sheet in shells
    ]


def _inertia_rows(
    load: condition_model.Load, elsets: list[str]
) -> tuple[list[str], condition_model.Note | None]:
    """가속도 · 중력 — 몸 전체의 관성력(`*DLOAD … GRAV`).

    **가속도는 관성으로 받는다**(Ansys 와 같다): +Z 로 가속하면 몸은 -Z 로 눌린다 — 「손잡이」
    시험의 「무게 4배」 가 +Z 가속도 4g 로 온다. **중력은 그 반대 부호다**(CompCore
    `해석-조건-설계.md` 4장): 방향이 곧 당기는 방향이고 크기는 표준 중력이다. ccx 의 `GRAV` 는
    「그 방향으로 그 크기의 가속도가 몸을 당긴다」 이므로 가속도는 방향을 뒤집어 넣는다.
    강체 파트의 요소도 넣는다 — 질량이 거기 있고, 묶음이 그 몫을 기준점으로 나른다.
    """
    what = f"하중 「{load.name}」({load.kind})"
    if not elsets:
        return [], condition_model.Note(what, "요소가 없습니다.")
    pull: tuple[float, ...]
    if load.kind == "standard_earth_gravity":
        size = STANDARD_GRAVITY
        pull = load.direction or (0.0, 0.0, -1.0)
    else:
        if load.magnitude is None or load.direction is None:
            return [], condition_model.Note(what, "크기 · 방향이 있어야 합니다.")
        scale = ACCELERATION_UNITS.get((load.unit or "mm/s^2").replace(" ", "").lower())
        if scale is None:
            return [], condition_model.Note(
                what, f"가속도 단위 「{load.unit}」 를 모릅니다 — mm/s^2 · m/s^2 · g."
            )
        size = load.magnitude * scale
        pull = tuple(-one for one in load.direction)
    length = math.sqrt(sum(one * one for one in pull))
    if length == 0 or size == 0:
        return [], condition_model.Note(what, "크기나 방향이 0 입니다.")
    if size < 0:
        size, pull = -size, tuple(-one for one in pull)
    unit = [one / length for one in pull]
    return [
        "*DLOAD",
        *(
            f"{elset}, GRAV, {size:.8g}, {unit[0]:.8g}, {unit[1]:.8g}, {unit[2]:.8g}"
            for elset in elsets
        ),
    ], None


def _gravity_of(rows: list[str]) -> list[float]:
    """`_inertia_rows` 가 쓴 첫 줄(`E1, GRAV, 크기, 방향 x, y, z`)의 **질량당 힘**(mm/s²).

    줄마다 같은 벡터다(요소 묶음만 다르다) — 첫 줄만 읽는다.
    """
    for row in rows:
        parts = [one.strip() for one in row.split(",")]
        if len(parts) == 6 and parts[1] == "GRAV":
            size = float(parts[2])
            return [size * float(one) for one in parts[3:6]]
    return [0.0, 0.0, 0.0]


def _spin_rows(
    load: condition_model.Load,
    elsets: list[str],
    axes: list[condition_model.Frame],
    length_mm: float,
) -> tuple[list[str], condition_model.Note | None]:
    """회전 속도 — 몸 전체의 원심력(`*DLOAD … CENTRIF, ω², 축 위의 점, 축 방향`).

    축은 `conditions.spin_axis` 가 푼다(Ansys 와 같은 축). ccx 는 ω²(rad²/s²)를 받는다 —
    mm · tonne · s 계에서 밀도 x ω² x 반지름이 곧 N/mm³ 이다. 강체 파트의 요소도 넣는다
    (가속도와 같다 — 질량이 거기 있다).
    """
    what = f"하중 「{load.name}」({load.kind})"
    if not elsets:
        return [], condition_model.Note(what, "요소가 없습니다.")
    spin = condition_model.spin_axis(load, axes)
    if isinstance(spin, str):
        return [], condition_model.Note(what, spin)
    point = [one * length_mm for one in spin.point]
    unit = spin.axis
    return [
        "*DLOAD",
        *(
            f"{elset}, CENTRIF, {spin.omega**2:.8g}, {point[0]:.6f}, {point[1]:.6f}, "
            f"{point[2]:.6f}, {unit[0]:.8g}, {unit[1]:.8g}, {unit[2]:.8g}"
            for elset in elsets
        ),
    ], None


#: 원심력 한 줄의 뜻 — (ω², 축 위의 점, 축 방향 단위 벡터).
Spin = tuple[float, list[float], list[float]]


def _spin_of(rows: list[str]) -> Spin | None:
    """`_spin_rows` 가 쓴 첫 줄(`E1, CENTRIF, ω², 점 x, y, z, 축 x, y, z`)을 되읽는다 — 반력
    보정이 쓴다(`_inertia_offsets`). 줄마다 같은 회전이다(요소 묶음만 다르다)."""
    for row in rows:
        parts = [one.strip() for one in row.split(",")]
        if len(parts) == 9 and parts[1] == "CENTRIF":
            values = [float(one) for one in parts[2:]]
            return values[0], values[1:4], values[4:7]
    return None


def _spin_pull(spins: list[Spin], at: tuple[float, float, float]) -> list[float]:
    """그 자리의 원심 가속도(mm/s²) — 축에서 바깥으로 ω² x 축까지의 거리."""
    out = [0.0, 0.0, 0.0]
    for square, point, axis in spins:
        offset = [at[i] - point[i] for i in range(3)]
        along = sum(offset[i] * axis[i] for i in range(3))
        for i in range(3):
            out[i] += square * (offset[i] - along * axis[i])
    return out


def _inertia_offsets(
    reaction_nodes: dict[str, frozenset[int]],
    pull: list[float],
    nodes: dict[int, tuple[float, float, float]],
    solids: dict[int, list[tuple[int, list[int]]]],
    body_of: dict[str, int],
    materials: list[Material],
    shells: tuple[ShellSection, ...] | list[ShellSection] = (),
    spins: list[Spin] | None = None,
) -> dict[str, list[float]]:
    """반력 영역 → **관성 하중이 그 절점에 얹은 몫의 반대**(N). 반력 합에 더한다.

    원심력(`spins`)은 절점마다 다르다 — 축까지의 거리에 비례한다(`_spin_pull`).

    ccx 의 RF 는 절점의 내력이다 — 그 절점에 직접 걸린 외력은 빠진다. 강체 파트를 고정하고
    중력을 걸면 그 파트의 무게가 전부 자기 절점에 얹혀 **반력이 0 으로 나온다**(실측
    2026-10-08: 강체 블록 + 쉘 브래킷에 1 g, 블록 바닥 0.238 N — 참값 약 5.3 N). Ansys 의
    반력은 그 몫까지 받친다. 그래서 그 몫(질량 x 가속도)을 셈해 되돌린다:
    참 반력 = RF - (그 절점에 얹힌 관성력).

    요소마다 ccx 가 나누는 대로 나눈다 — 일차 사면체는 꼭짓점마다 1/4, 이차 사면체는
    꼭짓점 -1/20 · 중간점 1/5(형상 함수의 적분), 일차 쉘 삼각형은 1/3, 이차는 중간점만 1/3.
    """
    density: dict[int, float] = {}
    for one in materials:
        for body in one.bodies:
            entity = body_of.get(body)
            if entity is not None:
                density[entity] = one.density_kg_m3 / units.DENSITY_UNITS["tonne/mm3"]
    carried: dict[int, float] = {}

    def add(node: int, mass: float) -> None:
        carried[node] = carried.get(node, 0.0) + mass

    for entity in set(body_of.values()):
        rho = density.get(entity)
        if not rho:
            continue
        for _, ids in solids.get(entity, []):
            a, b, c, d = (nodes[one] for one in ids[:4])
            volume = (
                abs(
                    _triple(
                        [b[i] - a[i] for i in range(3)],
                        [c[i] - a[i] for i in range(3)],
                        [d[i] - a[i] for i in range(3)],
                    )
                )
                / 6
            )
            mass = rho * volume
            if len(ids) >= 10:
                for node in ids[:4]:
                    add(node, -mass / 20)
                for node in ids[4:10]:
                    add(node, mass / 5)
            else:
                for node in ids[:4]:
                    add(node, mass / 4)
    for sheet in shells:
        rho = sheet.material.density_kg_m3 / units.DENSITY_UNITS["tonne/mm3"]
        for _, ids in sheet.elements:
            a, b, c = (nodes[one] for one in ids[:3])
            normal = _cross([b[i] - a[i] for i in range(3)], [c[i] - a[i] for i in range(3)])
            mass = rho * sheet.thickness * math.sqrt(sum(one * one for one in normal)) / 2
            for node in ids[3:6] if len(ids) >= 6 else ids[:3]:
                add(node, mass / 3)
    out: dict[str, list[float]] = {}
    for region, members in reaction_nodes.items():
        total = [0.0, 0.0, 0.0]
        for node in members:
            mass = carried.get(node, 0.0)
            if not mass:
                continue
            here = _spin_pull(spins, nodes[node]) if spins else [0.0, 0.0, 0.0]
            for axis in range(3):
                total[axis] += mass * (pull[axis] + here[axis])
        if any(total):
            out[region] = [-one for one in total]
    return out


#: C3D10 의 모서리 → 중간 절점 자리(0부터) — `TET_FACES` 의 면에서 중간 절점을 찾는다.
TET_MIDDLES = {(0, 1): 4, (1, 2): 5, (0, 2): 6, (0, 3): 7, (1, 3): 8, (2, 3): 9}


def _load_offsets(
    reaction_nodes: dict[str, frozenset[int]],
    rows: list[str],
    nodes: dict[int, tuple[float, float, float]],
    solids: dict[int, list[tuple[int, list[int]]]],
    shells: tuple[ShellSection, ...] | list[ShellSection] = (),
    frames: dict[int, tuple[list[float], list[float]]] | None = None,
) -> dict[str, list[float]]:
    """반력 영역 → **압력 · 힘이 그 절점에 직접 얹은 몫의 반대**(N). 반력 합에 더한다.

    관성 하중과 같은 까닭이다(`_inertia_offsets`) — ccx 의 RF 는 그 절점에 걸린 외력을 빼고
    낸다. 하중면이 구속면과 모서리를 나누면 그 모서리 절점에 걸린 압력이 반력에서 빠진다
    (실측 2026-10-16: CompCore 시트 외팔보 1.7945 N — 손셈 1.8 N, Ansys 는 그 몫까지 받친다).

    덱에 쓴 하중 줄을 그대로 읽는다 — `*CLOAD` 는 절점 성분 그대로, `*DLOAD` 압력은 ccx 가
    나누는 대로: 평평한 이차 삼각형은 중간 절점마다 넓이의 1/3(꼭짓점 0), 일차는 꼭짓점마다
    1/3. 솔리드 면은 바깥 법선의 반대로 밀고, 쉘(`P`)은 요소 법선 쪽으로 민다. 국부 좌표계가
    걸린 절점(원통 지지)의 `*CLOAD` 는 국부 성분이라 전역으로 되돌린다 — 반력은 전역으로
    찍는다(`GLOBAL=YES`).
    """
    elements: dict[int, list[int]] = {
        number: ids for rows_ in solids.values() for number, ids in rows_
    }
    elements.update({number: ids for sheet in shells for number, ids in sheet.elements})
    pushed: dict[int, list[float]] = {}

    def add(node: int, vector: list[float]) -> None:
        mine = pushed.setdefault(node, [0.0, 0.0, 0.0])
        for axis in range(3):
            mine[axis] += vector[axis]

    block = ""
    for row in rows:
        if row.startswith("*"):
            block = row.split(",")[0].strip().upper()
            continue
        parts = [one.strip() for one in row.split(",")]
        if block == "*CLOAD" and len(parts) == 3:
            node, axis = int(parts[0]), int(parts[1])
            if 1 <= axis <= 3:
                vector = [0.0, 0.0, 0.0]
                vector[axis - 1] = float(parts[2])
                frame = (frames or {}).get(node)
                # 국부 좌표계가 걸린 절점의 성분은 국부(반경 · 접선 · 축)다 — 전역으로
                # 되돌린다.
                add(node, _to_global(vector, nodes, node, frame) if frame else vector)
            continue
        if block != "*DLOAD" or len(parts) != 3:
            continue  # 관성(GRAV)은 줄이 길다 — `_inertia_offsets` 가 맡는다.
        ids = elements.get(int(parts[0]))
        label, value = parts[1].upper(), float(parts[2])
        if ids is None:
            continue
        if label == SHELL_PRESSURE:
            corners = (0, 1, 2)
            middles = list(ids[3:6]) if len(ids) >= 6 else []
            sign = 1.0  # 쉘 압력은 요소 법선 쪽으로 민다.
        elif label in TET_FACES:
            corners = TET_FACES[label]
            middles = (
                [ids[TET_MIDDLES[(min(pair), max(pair))]] for pair in face_edges(corners)]
                if len(ids) >= 10
                else []
            )
            sign = -1.0  # 솔리드 면 압력은 바깥 법선의 반대(안쪽)로 민다.
        else:
            continue
        a, b, c = (nodes[ids[one]] for one in corners)
        twice = _cross([b[i] - a[i] for i in range(3)], [c[i] - a[i] for i in range(3)])
        if label in TET_FACES:
            # 바깥 법선으로 세운다 — 남은 꼭짓점의 반대쪽이다.
            rest = nodes[ids[({0, 1, 2, 3} - set(corners)).pop()]]
            if sum(twice[i] * (rest[i] - a[i]) for i in range(3)) > 0:
                twice = [-one for one in twice]
        total = [sign * value * one / 2 for one in twice]
        share = [one / 3 for one in total]
        for node in middles or [ids[one] for one in corners]:
            add(node, share)
    out: dict[str, list[float]] = {}
    for region, members in reaction_nodes.items():
        carried = [
            sum(pushed.get(node, [0.0, 0.0, 0.0])[axis] for node in members)
            for axis in range(3)
        ]
        if any(carried):
            out[region] = [-one for one in carried]
    return out


def face_edges(corners: tuple[int, int, int]) -> list[tuple[int, int]]:
    return [(corners[0], corners[1]), (corners[1], corners[2]), (corners[2], corners[0])]


def _triple(first: list[float], second: list[float], third: list[float]) -> float:
    """스칼라 삼중곱 — 사면체 부피의 6배."""
    across = _cross(second, third)
    return sum(first[axis] * across[axis] for axis in range(3))


def _solve3(matrix: list[list[float]], vector: list[float]) -> list[float] | None:
    """3x3 연립방정식(크라머) — 거의 특이하면 `None`."""

    def det(m: list[list[float]]) -> float:
        return (
            m[0][0] * (m[1][1] * m[2][2] - m[1][2] * m[2][1])
            - m[0][1] * (m[1][0] * m[2][2] - m[1][2] * m[2][0])
            + m[0][2] * (m[1][0] * m[2][1] - m[1][1] * m[2][0])
        )

    whole = det(matrix)
    scale = (sum(matrix[index][index] for index in range(3)) / 3) ** 3
    if scale <= 0 or abs(whole) <= 1e-9 * scale:
        return None
    out: list[float] = []
    for column in range(3):
        swapped = [
            [vector[row] if index == column else matrix[row][index] for index in range(3)]
            for row in range(3)
        ]
        out.append(det(swapped) / whole)
    return out


def _moment_rows(
    load: condition_model.Load,
    load_nodes: dict[str, set[int]],
    nodes: dict[int, tuple[float, float, float]] | None,
    frames: dict[int, tuple[list[float], list[float]]] | None,
) -> tuple[list[str], condition_model.Note | None]:
    """모멘트 — 면 절점에 **강체 회전 꼴의 힘**으로 나눈다.

    절점마다 F = Ω x r(r 은 절점 중심에서의 자리)로 두고 Ω 를 I Ω = M 으로 푼다(I = Σ(|r|²1 -
    r rᵀ)). 그러면 힘의 합은 0(Σ r = 0)이고 모멘트의 합은 정확히 M 이다 — 면에 순수 모멘트만
    걸린다. Ansys 의 변형체 원격점(고른 무게)과 같은 분포다. 절점이 한 줄 위에 있으면(엣지)
    그 축의 모멘트를 나눌 수 없어 거절한다.
    """
    what = f"하중 「{load.name}」({load.kind})"
    members = sorted(load_nodes.get(load.region) or set())
    if not members or nodes is None:
        return [], condition_model.Note(
            f"하중 「{load.name}」", f"영역 「{load.region}」 의 절점을 못 찾았습니다."
        )
    moment = _moment_vector(load)
    if isinstance(moment, str):
        return [], condition_model.Note(what, moment)
    center = [sum(nodes[node][axis] for node in members) / len(members) for axis in range(3)]
    offsets = [[nodes[node][axis] - center[axis] for axis in range(3)] for node in members]
    inertia = [[0.0] * 3 for _ in range(3)]
    for r in offsets:
        squared = sum(one * one for one in r)
        for row in range(3):
            for column in range(3):
                inertia[row][column] += (squared if row == column else 0.0) - r[row] * r[
                    column
                ]
    spin = _solve3(inertia, moment)
    if spin is None:
        return [], condition_model.Note(
            what, "절점이 한 줄 위에 있어 모멘트를 나눌 수 없습니다 — 면에 거세요."
        )
    rows = ["*CLOAD"]
    for node, r in zip(members, offsets, strict=True):
        vector = [
            spin[1] * r[2] - spin[2] * r[1],
            spin[2] * r[0] - spin[0] * r[2],
            spin[0] * r[1] - spin[1] * r[0],
        ]
        frame = (frames or {}).get(node)
        if frame is not None:
            vector = _to_local(vector, nodes, node, frame)
        for axis, component in enumerate(vector, start=1):
            if component:
                rows.append(f"{node}, {axis}, {component:.8g}")
    return rows, None


def _moment_vector(load: condition_model.Load) -> list[float] | str:
    """모멘트(N·mm, 전역 성분) — 못 읽으면 까닭."""
    scale = MOMENT_UNITS.get((load.unit or "N*mm").replace(" ", "").lower())
    if scale is None:
        return f"모멘트 단위 「{load.unit}」 를 모릅니다 — N*mm · N*m."
    if load.direction is None or load.magnitude is None:
        return "크기 · 회전축이 있어야 합니다."
    length = math.sqrt(sum(one * one for one in load.direction))
    if length == 0:
        return "회전축이 0 입니다."
    return [load.magnitude * scale * one / length for one in load.direction]


def _rotator_rows(
    load: condition_model.Load, rotator: int
) -> tuple[list[str], condition_model.Note | None]:
    """강체 면의 회전 절점에 건 모멘트 — 회전 절점의 1 · 2 · 3 번 자유도가 X · Y · Z 축 둘레의
    모멘트다(`*RIGID BODY` 의 `ROT NODE`)."""
    moment = _moment_vector(load)
    if isinstance(moment, str):
        return [], condition_model.Note(f"하중 「{load.name}」({load.kind})", moment)
    rows = ["*CLOAD"]
    for axis, component in enumerate(moment, start=1):
        if component:
            rows.append(f"{rotator}, {axis}, {component:.8g}")
    return rows, None


#: 큰 변형의 면 모멘트를 강체 면으로 걸 때 — 모델링 요약 · 실패 문구의 말.
#: 작업 오류로 CompCore 화면 · DOE 결과에 실릴 수 있어 그쪽 문구 규칙(줄표 없음, 칸 이름표는
#: 작은 꺾쇠 따옴표)을 따른다.
MOMENT_RIGID_NOTE = (
    "\u2018대변형\u2019을 켠 정적의 면 모멘트는 면을 강체로 묶어 겁니다. 면이 약 40° 넘게 돌면"
    " CalculiX는 풀지 못합니다(ccx 2.21 강체 구속식의 한계). Ansys를 대상 솔버로 지정하십시오."
)


#: 강체 파트의 면에 건 모멘트(큰 변형) — 한계는 같고 묶는 일만 없다.
RIGID_PART_NOTE = (
    "강체 파트에 건 모멘트입니다. 파트가 약 40° 넘게 돌면 CalculiX는 풀지 못합니다"
    "(ccx 2.21 강체 구속식의 한계)."
)


def _moment_bodies(
    given: condition_model.Conditions,
    load_nodes: dict[str, set[int]],
    held_nodes: dict[str, set[int]],
    nodes: dict[int, tuple[float, float, float]],
    rigid: tuple[RigidBody, ...] | list[RigidBody],
    centers: dict[str, tuple[float, float, float]] | None,
    plan: Plan,
) -> list[str]:
    """**큰 변형의 면 모멘트 → 그 면을 강체로**(사용자 결정 2026-11-28) — 기준점 · 회전 절점을
    면적 중심에 세우고 면의 절점을 `*RIGID BODY` 로 묶는다. 모멘트는 회전 절점에 건다
    (`_rotator_rows`).

    고정 방향 힘 짝(`_moment_rows`)은 면이 돌면 모멘트가 M·cos θ 로 준다 — CompCore 「조건_띠_
    끝모멘트_대변형」(90°)에서 끝 ux 43.6 mm(엘라스티카 63.662). 분산 커플링(`*DISTRIBUTING`
    1-6)도 같았다. 강체 면은 약 42° 까지 엘라스티카와 0.1 % 안이고 그 뒤로는 반드시 멈춘다
    (회전각을 직접 줘도 — ccx 2.21 강체 구속식의 한계, 2026-11-28 실측). 조용히 틀리는 대신
    멈춘다. 하중면이 강체라 그 면 바로 근처 응력은 Ansys(변형체 원격점)와 조금 다르다.

    다른 구속 · 강체가 쥔 절점은 빼고 묶는다(한 절점을 두 번 묶으면 ccx 가 거절한다). 남는
    절점이 셋보다 적으면 힘 짝 그대로 둔다(그 까닭을 알린다)."""
    lines: list[str] = []
    taken = _bound(rigid) | {node for members in held_nodes.values() for node in members}
    for load in given.all_loads:
        if load.kind != "moment" or (load.name, load.region) in plan.moment_rotators:
            continue
        members = load_nodes.get(load.region) or set()
        owner = next((one for one in rigid if members and members <= one.nodes), None)
        if owner is not None:
            # **이미 강체다** — 그 강체의 회전 절점에 건다(면을 다시 묶지 않는다).
            plan.moment_rotators[(load.name, load.region)] = owner.rot
            plan.skipped.append(
                condition_model.Note(f"하중 「{load.name}」(moment)", RIGID_PART_NOTE)
            )
            continue
        free = members - taken
        if len(free) < 3:
            plan.skipped.append(
                condition_model.Note(
                    f"하중 「{load.name}」(moment)",
                    "면의 절점이 다른 구속에 묶여 강체 면을 세우지 못했습니다 — 고정 방향 힘"
                    " 짝으로 걸었습니다(면이 크게 돌면 모멘트가 M·cos θ 로 줍니다).",
                )
            )
            continue
        taken |= free
        point = (centers or {}).get(load.region) or tuple(
            sum(nodes[node][axis] for node in free) / len(free) for axis in range(3)
        )
        top = _top_node(nodes, rigid, [], plan)
        ref, rot = top + 1, top + 2
        name = f"MOMENT{len(plan.moment_rotators) + 1}"
        x, y, z = point
        lines += [
            "*NODE",
            f"{ref}, {x:.6f}, {y:.6f}, {z:.6f}",
            f"{rot}, {x:.6f}, {y:.6f}, {z:.6f}",
            *_nset(name, free),
            f"*RIGID BODY, NSET={name}, REF NODE={ref}, ROT NODE={rot}",
        ]
        plan.remote_points += [ref, rot]
        plan.moment_rotators[(load.name, load.region)] = rot
        plan.skipped.append(
            condition_model.Note(f"하중 「{load.name}」(moment)", MOMENT_RIGID_NOTE)
        )
    return lines


def cylinder_basis(
    nodes: dict[int, tuple[float, float, float]] | None,
    node: int,
    frame: tuple[list[float], list[float]],
) -> tuple[list[float], list[float], list[float]] | None:
    """그 절점에서 원통 국부계의 단위벡터(반경 · 접선 · 축). 못 세우면 `None`."""
    point = (nodes or {}).get(node)
    if point is None:
        return None
    origin, axis = frame
    size = math.sqrt(sum(one * one for one in axis))
    if size == 0:
        return None
    unit_axis = [one / size for one in axis]
    offset = [point[index] - origin[index] for index in range(3)]
    along = sum(offset[index] * unit_axis[index] for index in range(3))
    radial = [offset[index] - along * unit_axis[index] for index in range(3)]
    length = math.sqrt(sum(one * one for one in radial))
    if length == 0:
        return None
    unit_radial = [one / length for one in radial]
    return unit_radial, _cross(unit_axis, unit_radial), unit_axis


def _to_local(
    vector: list[float],
    nodes: dict[int, tuple[float, float, float]] | None,
    node: int,
    frame: tuple[list[float], list[float]],
) -> list[float]:
    """전역 성분 → 원통 국부 성분(반경 · 접선 · 축).

    **근사가 아니라 정확한 변환이다**: 세 단위벡터에 내사영한 것이 그 계의 성분이다. 절점
    좌표를 모르면(있을 수 없는 일이지만) 바꾸지 않고 둔다 — 틀린 변환보다 안 바꾸는 편이 덜
    위험하다.
    """
    basis = cylinder_basis(nodes, node, frame)
    if basis is None:
        return vector
    return [sum(vector[index] * one[index] for index in range(3)) for one in basis]


def _to_global(
    vector: list[float],
    nodes: dict[int, tuple[float, float, float]] | None,
    node: int,
    frame: tuple[list[float], list[float]],
) -> list[float]:
    """원통 국부 성분(반경 · 접선 · 축) → 전역 성분 — `_to_local` 의 역이다."""
    basis = cylinder_basis(nodes, node, frame)
    if basis is None:
        return vector
    return [sum(vector[k] * basis[k][index] for k in range(3)) for index in range(3)]


def _cross(first: list[float], second: list[float]) -> list[float]:
    return [
        first[1] * second[2] - first[2] * second[1],
        first[2] * second[0] - first[0] * second[2],
        first[0] * second[1] - first[1] * second[0],
    ]


#: **비선형으로 풀 접촉** — 이것들은 응답 도중 열리고 닫히고 미끄러진다.
NONLINEAR_CONTACTS = ("frictional", "frictionless", "rough")
#: 접촉 강성을 **재료와 요소 크기에서 끌어낸다** — `k = STIFFNESS_FACTOR x E / h`.
#:
#: `PRESSURE-OVERCLOSURE=LINEAR` 의 강성은 「파고든 깊이 1 mm 당 접촉 압력」 이다. 고정값을
#: 쓰면 안 된다: 1e4 N/mm³ 로 두었더니 압력 1.5 MPa 에서 면이 1.5e-4 mm 파고들어, 마찰 접촉이
#: 접착보다 **73% 더 무르게** 나왔다(실측 2026-10-03) — 물리가 아니라 **접촉 스프링의
#: 무름**이었다. 끌어낸 강성으로는 +2.7% 다. (Ansys 는 +17.5% — 법선 벌칙 강성의 기본값이
#: 다르다. 한때 「Ansys 는 0.2%」 로 적었는데, 그 값은 자동 접착 접촉에 덮인 것이었다.)
#:
#: 전단을 받는 이음에서는 이 값이 답을 좌우하지 않는다 — CompCore 의 전단 이음에서 미끄러지는
#: 점은 두 솔버가 μN 으로 맞았다(1,500 · 1,483 N). **붙어 있는** 점은 접선 벌칙 강성(아래
#: `*FRICTION` 의 둘째 칸)이 정하고, 거기서는 두 솔버가 갈린다.
#:
#: 요소 크기로 나누는 것은 차원 때문이다(E 는 N/mm², 강성은 N/mm³). 계수가 크면 수렴이
#: 어려워지므로 10 에서 시작한다.
STIFFNESS_FACTOR = 10.0
#: 절점-면 접촉이 떨어진 뒤 남기는 인장(ccx 의 sigma_inf) — 접촉 강성(N/mm³)에 곱하는
#: 길이(mm). 설명서는 「작게, 예상 최대 응력의 0.25 % 쯤」 이라 한다. 예상 응력을 모르므로
#: 강성에 견준다.
SEPARATION_TENSION = 1e-9


def contact_stiffness(materials: list[Material], element_size_mm: float) -> float:
    """그 모델에 맞는 접촉 강성(N/mm³). 가장 **단단한** 재료로 잡는다 — 무른 쪽으로 잡으면
    단단한 바디가 파고든다."""
    hardest = max((one.youngs_modulus_pa for one in materials), default=200e9)
    modulus_mpa = hardest / units.STRESS_UNITS["mpa"]
    return STIFFNESS_FACTOR * modulus_mpa / max(element_size_mm, 1e-6)


def contact_block(
    contacts: list[condition_model.Contact],
    faces: dict[str, list[tuple[int, str]]],
    plan: Plan,
    *,
    nonlinear: bool,
    stiffness: float,
    masters: set[str] | frozenset[str] = frozenset(),
    pairing: str = "SURFACE TO SURFACE",
) -> list[str]:
    """접촉 쌍 — `*SURFACE` 둘 + `*SURFACE INTERACTION` + `*CONTACT PAIR`.

    **CalculiX 의 접착은 `*TIE` 가 아니다**(그것은 주기 대칭이다). `*SURFACE BEHAVIOR,
    PRESSURE-OVERCLOSURE=TIED` 가 붙은 접촉이 접착이다. 마찰은 `LINEAR` + `*FRICTION` 이고,
    **비선형**이라 정적 단계가 증분으로 돈다.

    `nonlinear` 가 거짓이면 접착만 쓴다 — 모달 단독처럼 하중이 없는 해석에서는 마찰 접촉이
    정해지지 않으므로(열려 있는지 붙어 있는지 모른다) 붙은 것으로 푸는 쪽이 예측 가능하다.

    `*CONTACT PAIR` 의 둘째 줄은 **종속(slave) · 독립(master)** 차례다. 지금까지는 대상면을
    종속으로 적었다. `masters` 에 든 영역(**강체 파트의 면**)은 늘 독립 쪽에 둔다 — 강체의
    절점은 이미 `*RIGID BODY` 가 쥔 종속 자유도라, 그 면을 종속 면으로 두면 같은 자유도를 두 번
    묶는다.
    """
    lines: list[str] = []
    for index, pair in enumerate(contacts):
        source = faces.get(pair.source) or []
        target = faces.get(pair.target) or []
        if not source or not target:
            plan.refused.append(
                condition_model.Note(
                    f"접촉 「{pair.name}」",
                    f"면을 못 찾았습니다({pair.source} · {pair.target}) — 접합면이 "
                    f"양쪽으로 와야 합니다.",
                )
            )
            continue
        tied = pair.kind not in NONLINEAR_CONTACTS or not nonlinear
        name = f"C{index}"
        # **면 이름이 `S1` 이다** — 압력(`*DLOAD`)은 `P1` 을 쓰고 면 정의(`*SURFACE`)는 `S1` 을
        # 쓴다. 같은 자리를 가리키는 다른 표기이고, 섞으면 ccx 가 「*SURFACE 를 읽지
        # 못한다」 로 멈춘다(실측 2026-10-03).
        lines += [f"*SURFACE, NAME={name}S, TYPE=ELEMENT"]
        lines += [f"{element}, {face.replace('P', 'S')}" for element, face in source]
        lines += [f"*SURFACE, NAME={name}T, TYPE=ELEMENT"]
        lines += [f"{element}, {face.replace('P', 'S')}" for element, face in target]
        lines += [f"*SURFACE INTERACTION, NAME={name}I", "*SURFACE BEHAVIOR"]
        if tied:
            # 접착 — 면이 서로 붙어 떨어지지도 미끄러지지도 않는다.
            lines[-1] = "*SURFACE BEHAVIOR, PRESSURE-OVERCLOSURE=TIED"
            lines.append(f"{stiffness:g}")
        else:
            lines[-1] = "*SURFACE BEHAVIOR, PRESSURE-OVERCLOSURE=LINEAR"
            if pairing == "NODE TO SURFACE":
                # **절점-면은 떨어진 뒤의 인장(sigma_inf)을 꼭 준다** — 비우면 ccx 가 큰 값을
                # 써 면이 본딩처럼 붙는다(실측 2026-10-30: 볼트 힘 +10.6 N, 본딩 +12.5 ·
                # Ansys 마찰 +66.2 N). 0 이면 열리는 경계가 출렁여 수렴하지 못한다. K x 1e-9
                # mm(강성 1e6 이면 0.001 MPa)로 두면 Ansys 와 0.06 % 다. 면-면은 이 칸을 안
                # 쓴다.
                lines.append(f"{stiffness:g}, {stiffness * SEPARATION_TENSION:g}")
            else:
                lines.append(f"{stiffness:g}")
            if pair.kind == "frictional" and pair.friction:
                # 미끄러짐 강성은 마찰계수와 접촉 강성에서 잡는다(CalculiX 의 두 번째 칸).
                lines += ["*FRICTION", f"{pair.friction:g}, {stiffness / 10:g}"]
        slave, master = (
            (f"{name}S", f"{name}T") if pair.target in masters else (f"{name}T", f"{name}S")
        )
        lines += [
            f"*CONTACT PAIR, INTERACTION={name}I, TYPE={pairing}",
            f"{slave}, {master}",
        ]
        plan.applied.append(f"{'bonded' if tied else pair.kind}:{pair.source}↔{pair.target}")
        if tied and pair.kind in NONLINEAR_CONTACTS:
            plan.skipped.append(
                condition_model.Note(
                    f"접촉 「{pair.name}」({pair.kind})",
                    "하중이 없어 **붙은 것으로** 풀었습니다 — 마찰은 하중이 있어야 "
                    "뜻이 있습니다.",
                )
            )
    return lines
