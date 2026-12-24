"""본딩 — **바디를 따로 메시하고 구속식으로 묶는다**(2026-11-16 · lever 식 2026-11-20).

## 왜 절점 공유를 버렸나

전에는 맞닿은 면을 쪼개(`BooleanFragments`) 절점을 공유시키는 것이 본딩의 전부였다. 운영에서
네 가지가 막혔다:

- CAD 가 넣은 본딩 접촉 쌍이 쓰이지 않았다 — 맞닿은 면은 선언과 상관없이 **전부** 붙었다.
- 형상이 정확히 맞닿아야 했다 — 미세 간극이 있으면 바디가 떨어졌다(Workbench 처럼 pinball 안의
  면을 묶거나 초기 간극을 무시하는 처리가 없었다).
- 접합면 양쪽 메시가 묶였다 — 작은 연결 바디가 있으면 이웃 바디의 접합부도 같이 촘촘해져야 해서
  파트별 메시를 독립적으로 정할 수 없었다.
- 정식 본딩(MPC)은 Ansys 경로에만 있었다.

`*TIE` 는 종 절점을 주 요소면에 구속식으로 묶는다 — 메시가 맞지 않아도 되고, 정적과 고유치에
같이 쓴다(접촉 쌍은 고유치에 안 들어간다). 기둥(3 mm) · 판(5 mm) 따로 메시한 2차 모델이 절점
공유와 정적 최대 변위 0.12 %, 1 ~ 3차 주파수 0.06 % 안에서 같았다(ccx 2.21, 2026-11-16).

## 무엇을 묶나 — Ansys 경로와 같다

- CAD 가 접촉을 선언했으면 **선언한 쌍만** 묶는다. Ansys 경로는 그때 Mechanical 의 자동 접촉을
  지운다(`mechanical/build.py`) — 같은 폴더를 두 솔버로 풀면 같은 쌍이 붙어야 한다.
- 선언이 없으면 **맞닿은 바디를 찾아 묶는다**(Mechanical 의 자동 접촉) — 검색 반경 안의 절점만.
- 검색 반경은 pinball 이 오면 그것, 아니면 선언한 쌍은 요소 크기의 절반(그 두 면 사이에서만
  찾으므로 넉넉해도 엉뚱한 면에 안 붙는다), 자동은 형상 맞춤 허용오차와 요소 크기의 2 % 중 큰
  것 — CompCore 가 그 두 바디 사이의 틈을 알렸으면 그 0.4 배 아래(설계 틈새를 묶지 않는다).
- **기본은 간극을 둔 채 lever 식**(`lever.py`, 2026-11-20) — 종 절점을 옮기지 않고 u종 =
  Σ N·u주 + θ x δ 로 묶어 강체 운동을 그대로 만족한다. ccx 의 `*TIE` 구속식은 u종 = Σ N·u주
  라, 종 절점이 주 면에서 δ 떨어져 있으면 강체 회전 ω 에서 ω x δ 만큼 어긋나 **회전 강체 모드를
  잡는다**(v0.28 `ADJUST=NO` — 자유-자유 「조건_볼트예압_판본딩」 의 회전 셋이 0.23 · 0.30 ·
  0.30 Hz, 64쌍 조립은 1 Hz 를 넘어 강체 모드가 3개로 셌다). v0.30 은 그래서 종 절점을 주 면
  위로 옮겼는데(ccx 의 기본 — ccx 2.21 은 `ADJUST=YES` 를 모르는 값으로 건너뛴다), 간극이 0.005
  mm 를 넘는 쌍에서 얇은 요소가 뒤집혀(「nonpositive jacobian」) 멈추고 간극 부피만큼 질량이
  늘었다. Mechanical 의 본딩(MPC)처럼 간극을 둔 채 강체 운동에 맞는 식을 세우는 길이 lever 다.
  옮기는 `*TIE` 는 `CALCULIX_BONDING=tie` 로 남아 있다(견줄 때).
- **강체가 낀 묶음은 `*TIE` 를 쓰지 않고 상대 절점을 그 강체에 넣는다** — 강체 표면에 묶으면
  구속이 사슬이 되어 ccx 가 기준점 반력에 그 몫을 안 넣었다(쉘 묶음과 같은 까닭,
  `build._ties`).
- **본딩한 강체끼리는 한 강체로 합친다**(`_join_bonded`, 2026-12-25) — 붙은 강체 둘은 같은
  움직임이라 강체 하나와 똑같다. 마찰 · 무마찰 · 분리 없음 · rough 는 강체끼리 풀 것이 없어
  그대로 막는다.
- **구속된 절점이 주(master) 면에 있으면 종에서 넘어온 힘이 그 반력(RF)에 안 들어간다**(강체
  묶음의 「구속 사슬」 과 같다). 바닥까지 뚫린 나사 구멍을 주로 두었더니 볼트 조립의 바닥
  반력이 600 N 이 아니라 428 N 이었다(2026-11-16). 그 몫은 식의 계수로 되돌린다
  (`lever.Result.shares`, 2026-12-25). 전에는 구속 절점이 든 주 요소면을 뺐는데, 대칭면이
  접합선을 가로지르면 그 자리의 종 절점이 안 묶여 이음이 물러졌다(반력 1000 → 944 N, 모서리
  응력 10 → 19.5 MPa). 구속 절점이 적은 쪽을 주로 고르는 것은 그대로다.
- **접합면에 구속이 걸리면 늘 lever 다**(`_held`) — `CALCULIX_BONDING=tie` 라도. 종 쪽의 구속
  절점은 `*TIE` 가 묶지 않아 그 면을 당기거나 고정하면 상대 파트가 떨어졌다.
- 한 절점은 한 묶음의 종이다 — **한 종 면이 두 접촉에 걸리면 절점마다 가까운 주 면의 접촉에**
  준다(`_share_slaves`, 2026-11-20). 전에는 먼저 묶인 접촉이 그 면의 절점을 다 가져가 뒤 접촉은
  0개인데도 「적용」 으로 적혔고 그 바디가 떴다(r2 의 질량). 종 절점이 안 남은 접촉은 걸지 않고
  알린다(`Bonding.empty` → `bond_warning`).

## 묶지 않은 것도 말한다(2026-11-16, CompCore 의 조립 점검)

- 선언이 있을 때 **맞닿았는데 접촉이 없는 바디 쌍**은 떨어진 채로 풀린다(Ansys 와 같다).
  묶지는 않고 자리와 함께 알린다(요약 `unbonded_touching`). 쌍은 CompCore 가 잰 목록
  (`quality.touching` — `app/core/touching.py`, 두 솔버 공통)으로 고른다. 그 목록이 없는 옛 점
  파일이면 메시에서 잰다(`Bonding.untied` — 자동 묶음과 같은 반경, 쉘이 낀 쌍은 못 잰다).
- 미끄럼으로 푼 접촉(분리 없음 · 모달의 마찰 없음)은 면 방향을 잡지 않는다 — 그 접촉으로만
  이어진 바디는 0 Hz 모드가 나온다. 그렇다고 적는다(`SLIDING_NOTE`).
- 둘 다 `boundary.json` 의 `connections` 에 남는다 — 추출이 0 Hz 모드의 까닭을 짚는다
  (`modes.rigid`).
"""

from __future__ import annotations

import json
import logging
import math
import os
import re
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

from app.core import conditions as condition_model
from app.core import touching
from app.core.calculix import deck as deck_writer
from app.core.calculix.mesh import element_faces
from app.core.regions import match_regions

logger = logging.getLogger(__name__)

#: 본딩 방식 — `lever`(따로 메시하고 간극을 둔 채 구속식, 기본 — `lever.py`) · `tie`(따로
#: 메시하고 `*TIE` 로 종 절점을 주 면 위로 옮긴다, v0.30) · `shared`(옛 방식: 쪼개 절점 공유).
BONDING_ENV = "CALCULIX_BONDING"
BONDING_MODES = ("lever", "tie", "shared")
#: 묶음마다 종 절점 · 반경 — 모델링이 쓰고 솔브가 ccx 로그와 맞대어 쌍마다 몇 개가 묶였나 센다.
TIES_NAME = "ties.json"
#: 선언한 본딩의 기본 검색 반경 = 요소 크기 x 이것(pinball 이 없을 때).
PINBALL_RATIO = 0.5
#: 자동 묶음의 검색 반경 = max(형상 맞춤 허용오차, 요소 크기 x 이것). 1차 요소의 곡면 접합부는
#: 평평한 삼각형이라 종 절점이 처짐만큼 떨어져 보인다(R4 · 요소 1 mm 면 0.03 mm) — 그보다 커야
#: 하고, 설계 틈새(핸드폰 부품 0.05 ~ 0.2 mm)보다 작아야 한다. CompCore 가 그 두 바디의 틈을
#: 알렸으면 그보다 작게 줄인다(`GAP_SHARE`).
AUTO_RATIO = 0.02
#: 쉘 절점이 상대 쉘의 삼각형 밖으로 이만큼(크기에 견줌) 넘게 비켜나면 겹친 자리가 아니다.
SHEET_ASIDE = 0.02
#: 두 쉘의 면이 이 각(도) 안에서 나란해야 겹친 자리다 — 모서리가 닿은 T 자를 거른다.
SHEET_TILT = 20.0
#: CompCore 가 알린 틈이 있으면 자동 묶음의 반경을 그 틈 x 이것 아래로 — 후보는 두 배 반경에서
#: 고르므로(`_automatic`) 그래도 틈보다 작다.
GAP_SHARE = 0.4
#: 미끄럼으로 푼 접촉의 말 — 모달 · 조화, 정적.
SLIDING_NOTE = {
    True: (
        "법선으로만 묶어 **면 방향으로 미끄러지게** 풀었습니다(Ansys 도 선형 해석에서 "
        "같습니다) — 이 접촉으로만 이어진 바디는 미끄러지는 방향이 0 Hz 모드로 나옵니다."
    ),
    False: (
        "법선으로만 묶어 **면 방향으로 미끄러지게** 풀었습니다 — 이 접촉으로만 이어진 바디는 "
        "그 방향을 다른 구속이 잡아야 풀립니다."
    ),
}


def bonding_mode() -> str:
    """`lever` · `tie` · `shared`. 모르는 값은 `lever` 다(2026-11-20 — 전에는 `tie`)."""
    mode = os.environ.get(BONDING_ENV, "").strip().lower()
    return mode if mode in BONDING_MODES else "lever"


def separate_meshes() -> bool:
    """바디를 따로 메시하나 — `lever` · `tie`. `shared` 만 쪼개 절점을 공유시킨다."""
    return bonding_mode() != "shared"


@dataclass
class Bonding:
    """묶은 것 — 덱에 넘길 묶음, 고친 강체, 처리한 접촉, 사람에게 할 말."""

    ties: list[deck_writer.Tie | deck_writer.Slide | deck_writer.Lever] = field(
        default_factory=list
    )
    rigid: list[deck_writer.RigidBody] = field(default_factory=list)
    handled: set[str] = field(default_factory=set)
    """`*TIE` · 강체로 처리한 접촉 이름 — 덱의 접촉 쌍에서 뺀다."""
    dropped: set[str] = field(default_factory=set)
    """거절한 접촉 이름 — 이것도 덱에서 뺀다(안 빼면 덱이 「붙었다」 고 적는다)."""
    notes: list[condition_model.Note] = field(default_factory=list)
    refused: list[condition_model.Note] = field(default_factory=list)
    applied: list[str] = field(default_factory=list)
    """강체에 넣은 묶음 · 자동 묶음의 이름(`*TIE` 는 덱이 적는다)."""
    untied: list[dict[str, Any]] = field(default_factory=list)
    """맞닿았는데 접촉이 없는 바디 쌍 — `{a, b, nodes, at}`(선언이 있을 때만 잰다)."""
    sliding: list[dict[str, Any]] = field(default_factory=list)
    """미끄럼으로 푼 접촉 — `{contact, kind, bodies}`."""
    held_rows: list[tuple[int, dict[tuple[int, int], float]]] = field(default_factory=list)
    """미끄럼 묶음의 종 절점 중 구속에 걸린 것의 식 — `lever.apply` 가 함께 푼다."""
    empty: list[str] = field(default_factory=list)
    """종 절점이 하나도 안 남아 **걸지 않은** 접촉 — 요약의 `bond_warning` 에 든다."""


def bond(
    topology: dict[str, Any],
    contacts: list[condition_model.Contact],
    mesh: Any,
    rigid: list[deck_writer.RigidBody],
    body_of: dict[str, int],
    *,
    declared: bool,
    nonlinear: bool,
    modal: bool,
    size: float,
    length_mm: float,
    tolerance: float,
    taken: set[int] | None = None,
    held: set[int] | None = None,
    find_untied: bool = True,
) -> Bonding:
    """선언한 접촉(`declared`) 또는 맞닿은 바디(선언이 없을 때)를 묶는다.

    `nonlinear` 면 마찰 · 무마찰 · rough 는 묶지 않는다 — 정적의 비선형 접촉 쌍으로 건다
    (`deck.contact_block`). `modal` 은 붙인 까닭을 고유치에 맞게 적으려고 받는다.
    `find_untied` 면 선언이 있을 때 접촉 없이 맞닿은 쌍을 메시에서 잰다 — CompCore 가 그 목록을
    보냈으면(`touching.uncovered`) 끈다.
    """
    made = Bonding(rigid=list(rigid))
    used = set(taken or set())
    for one in made.rigid:
        used |= one.nodes
    faces_of = _boundary_faces(mesh)
    fixed = set(held or set())
    if declared:
        _declared(
            topology,
            contacts,
            mesh,
            made,
            used,
            nonlinear,
            modal,
            size,
            length_mm,
            tolerance,
            fixed,
        )
        if find_untied and len(faces_of) > 1:
            made.untied = untied_pairs(
                topology,
                contacts,
                mesh,
                faces_of,
                body_of,
                made.rigid,
                max(tolerance, AUTO_RATIO * size),
                _reported_gaps(topology),
            )
    elif len(faces_of) > 1:
        _automatic(
            mesh,
            faces_of,
            body_of,
            made,
            used,
            max(tolerance, AUTO_RATIO * size),
            _reported_gaps(topology),
            fixed,
        )
    return made


def _reported_gaps(topology: dict[str, Any]) -> dict[frozenset[str], float]:
    """CompCore 가 잰 바디끼리의 **틈**(`quality.contacts`) — 바디 이름 쌍 → 가장 작은 틈(mm).
    그 틈은 설계한 것이다(「CAD 가 남긴 틈」 보다 크다) — 자동 묶음이 닫으면 안 된다."""
    found: dict[frozenset[str], float] = {}
    for row in ((topology or {}).get("quality") or {}).get("contacts") or []:
        if not isinstance(row, dict) or row.get("kind") != "gap":
            continue
        try:
            size = float(row["size"])
        except (KeyError, TypeError, ValueError):
            continue
        key = frozenset({str(row.get("a")), str(row.get("b"))})
        found[key] = min(size, found.get(key, size))
    return found


@dataclass
class _Pairing:
    """선언한 접촉 하나를 어떻게 묶을지 — 종 · 주 면, 강체, 반경(묶기 전)."""

    index: int
    pair: condition_model.Contact
    what: str
    slave_side: list[int]
    master_side: list[int]
    owner: int | None
    radius: float


def _declared(
    topology: dict[str, Any],
    contacts: list[condition_model.Contact],
    mesh: Any,
    made: Bonding,
    used: set[int],
    nonlinear: bool,
    modal: bool,
    size: float,
    length_mm: float,
    tolerance: float,
    fixed: set[int],
) -> None:
    pairs = [
        one
        for one in contacts
        if not (nonlinear and one.kind in deck_writer.NONLINEAR_CONTACTS)
    ]
    if not pairs:
        return
    wanted = sorted({one.source for one in pairs} | {one.target for one in pairs})
    found = match_regions(topology, mesh.faces, wanted_regions=wanted)
    lookup = element_faces(mesh)
    lever_mode = bonding_mode() == "lever"
    plans: list[_Pairing] = []
    _join_bonded(pairs, found.faces, mesh, made, size, length_mm, tolerance)
    for index, pair in enumerate(pairs, start=1):
        if pair.name in made.handled:
            continue  # 강체끼리의 본딩 — 위에서 한 강체로 합쳤다.
        what = f"접촉 「{pair.name}」({pair.kind})"
        if pair.kind not in deck_writer.LINEARIZED_CONTACTS:
            made.refused.append(condition_model.Note(what, "모르는 접촉입니다."))
            made.dropped.add(pair.name)
            continue
        source = found.faces.get(pair.source) or []
        target = found.faces.get(pair.target) or []
        if not source or not target:
            made.refused.append(
                condition_model.Note(
                    what,
                    f"면을 못 찾았습니다({pair.source} · {pair.target}) — 접합면이 양쪽으로 "
                    "와야 합니다.",
                )
            )
            made.dropped.add(pair.name)
            continue
        slave_side, master_side = source, target
        owners = [_rigid_owner(made.rigid, mesh, side) for side in (source, target)]
        if owners[0] is not None and owners[1] is not None:
            if owners[0] == owners[1]:
                # 다른 본딩이 이미 한 강체로 합쳤다 — 이 접촉은 할 일이 없다.
                made.notes.append(
                    condition_model.Note(
                        what,
                        "두 파트가 다른 본딩으로 이미 한 강체라 이 접촉은 답을 바꾸지 "
                        "않습니다.",
                    )
                )
                made.handled.add(pair.name)
                continue
            made.refused.append(
                condition_model.Note(
                    what,
                    f"맞닿은 두 면 사이가 {_reach(pair, size, length_mm, tolerance):.4g} mm "
                    "보다 멀어 두 강체를 합치지 않았습니다 — 형상이나 핀볼을 확인하세요."
                    if pair.kind == "bonded"
                    else "강체 파트끼리는 본딩만 받습니다 — 둘 다 변형하지 않아 미끄러짐 · "
                    "벌어짐을 풀 수 없습니다. 본딩으로 바꾸거나 한쪽을 변형체로 두세요.",
                )
            )
            made.dropped.add(pair.name)
            continue
        if owners[0] is not None:
            # **강체는 주(master) 쪽이다** — 그 절점은 이미 `*RIGID BODY` 의 종이다.
            slave_side, master_side = target, source
        elif owners[1] is None and _fixed_count(mesh, source, fixed) < _fixed_count(
            mesh, target, fixed
        ):
            # **구속 절점이 적은 쪽이 주다** — 주 면의 구속 절점은 반력에서 종의 몫을 잃는다.
            slave_side, master_side = target, source
        radius = _reach(pair, size, length_mm, tolerance)
        owner = owners[0] if owners[0] is not None else owners[1]
        plans.append(_Pairing(index, pair, what, slave_side, master_side, owner, radius))

    # **종 절점을 접촉에 나눈다** — 한 종 면이 두 접촉에 걸리면 절점마다 가까운 주 면의 접촉
    # 하나에(2026-11-20). 전에는 앞 접촉이 그 면의 절점을 다 가져가 뒤 접촉은 0개인데도
    # 「적용」 으로 적혔고, 그 접촉으로만 이어진 바디는 떠서 질량이 떴다(r2).
    assigned = _share_slaves(mesh, plans, used)
    for plan in plans:
        pair, what, owner, radius = plan.pair, plan.what, plan.owner, plan.radius
        slaves = assigned[plan.index]
        if not slaves:
            made.notes.append(
                condition_model.Note(
                    what,
                    "묶을 종 절점이 없어 **걸지 않았습니다** — 그 종 면의 절점은 다른 "
                    "접촉의 주 면에 더 가깝거나 이미 다른 구속에 묶였습니다. 이 접촉으로만 "
                    "이어진 바디는 떨어진 채 풀립니다.",
                )
            )
            made.empty.append(pair.name)
            made.dropped.add(pair.name)
            continue
        if owner is not None:
            held = made.rigid[owner]
            made.rigid[owner] = replace(held, nodes=held.nodes | frozenset(slaves))
            made.applied.append(f"bonded:{pair.source}↔{pair.target}")
            logger.info(
                "접촉 %s → 절점 %s 를 강체 %s 에 넣었습니다", pair.name, len(slaves), held.part
            )
        elif _sliding(pair, modal):
            rings = [
                ring for face in plan.master_side for ring in mesh.face_rings.get(face, [])
            ]
            every = slide_rows(mesh.nodes, slaves, rings, radius)
            rows = [row for row in every if row[0] not in fixed]
            made.ties.append(
                deck_writer.Slide(
                    contact=pair.name,
                    name=f"SLIDE{plan.index}",
                    rows=tuple(rows),
                    tolerance=radius,
                )
            )
            made.held_rows += slide_equations(
                [row for row in every if row[0] in fixed], bonded=False
            )
            slaves = {row[0] for row in every}
            made.sliding.append(
                {
                    "contact": pair.name,
                    "kind": pair.kind,
                    "bodies": touching.contact_bodies(topology, pair),
                }
            )
            logger.info(
                "접촉 %s → 법선 구속식 %s 개(떨어지지 않고 미끄러짐) · 반경 %.4g mm",
                pair.name,
                len(rows),
                radius,
            )
        else:
            triangles = [
                triangle
                for face in plan.master_side
                for triangle in mesh.face_triangles.get(face, [])
            ]
            masters = [
                hit for one in triangles if (hit := lookup.get(frozenset(one))) is not None
            ]
            if lever_mode or _held(triangles, slaves, fixed):
                # **간극을 둔 채 구속식으로** — 식은 덱을 다 쓴 뒤 넣는다(`lever.apply`).
                made.ties.append(
                    deck_writer.Lever(
                        contact=pair.name,
                        name=f"BOND{plan.index}",
                        slave_nodes=frozenset(slaves),
                        master_faces=masters,
                        tolerance=radius,
                    )
                )
            else:
                made.ties.append(
                    deck_writer.Tie(
                        contact=pair.name,
                        name=f"BOND{plan.index}",
                        slave_nodes=frozenset(slaves),
                        master_faces=masters,
                        tolerance=radius,
                        # `tie` 는 옮긴다 — 안 옮기면 회전 강체 모드를 잡는다(맨 위
                        # 「본딩 `*TIE` 는 늘 주 면 위로 옮긴다」).
                        adjust=True,
                    )
                )
            logger.info(
                "접촉 %s → %s 종 절점 %s · 주 요소면 %s · 반경 %.4g mm",
                pair.name,
                "lever" if lever_mode else "TIE",
                len(slaves),
                len(masters),
                radius,
            )
        used |= slaves
        made.handled.add(pair.name)
        note = _linearized(pair, modal, sliding=owner is None and _sliding(pair, modal))
        if note is not None:
            made.notes.append(condition_model.Note(what, note))


def _reach(
    pair: condition_model.Contact, size: float, length_mm: float, tolerance: float
) -> float:
    """선언한 접촉의 검색 반경(mm) — pinball, 없으면 요소 크기의 절반."""
    if pair.pinball is not None and pair.pinball > 0:
        return pair.pinball * length_mm
    return max(PINBALL_RATIO * size, tolerance)


def _join_bonded(
    pairs: list[condition_model.Contact],
    faces: dict[str, list[int]],
    mesh: Any,
    made: Bonding,
    size: float,
    length_mm: float,
    tolerance: float,
) -> None:
    """**강체끼리의 본딩 → 한 강체**(`deck.join_rigid`). 이어진 것이 여럿이면 차례로 합쳐
    하나가 된다. 두 면이 검색 반경 안에서 만나지 않으면 합치지 않는다(부른 쪽이 막는다)."""
    for pair in pairs:
        if pair.kind != "bonded":
            continue
        ends = (faces.get(pair.source) or [], faces.get(pair.target) or [])
        owners = [_rigid_owner(made.rigid, mesh, side) for side in ends]
        first, second = owners
        if first is None or second is None or first == second:
            continue
        members: set[int] = set()
        for face in ends[0]:
            members |= mesh.face_nodes.get(face, set())
        near = near_nodes(
            mesh.nodes,
            members,
            [one for face in ends[1] for one in mesh.face_triangles.get(face, [])],
            _reach(pair, size, length_mm, tolerance),
        )
        if not near:
            continue
        _merge(made, first, second)
        made.applied.append(f"bonded:{pair.source}↔{pair.target}")
        made.handled.add(pair.name)
        logger.info("접촉 %s → 두 강체를 하나로 합쳤습니다", pair.name)


def _merge(made: Bonding, first: int, second: int) -> None:
    """강체 묶음 둘을 앞자리에 합친다 — 뒤의 것은 뺀다(차례가 하나씩 당겨진다)."""
    keep, drop = sorted((first, second))
    made.rigid[keep] = deck_writer.join_rigid(made.rigid[keep], made.rigid[drop])
    del made.rigid[drop]


def _share_slaves(mesh: Any, plans: list[_Pairing], used: set[int]) -> dict[int, set[int]]:
    """종 절점을 접촉에 나눈다 — **한 절점은 가장 가까운 주 면의 접촉 하나에만**.

    한 접촉의 종 면에만 든 절점은 그 접촉의 것이다. 두 접촉 이상의 종 면에 든 절점은 주
    면까지의 거리(그 접촉의 반경 안)가 가장 짧은 접촉에 — 어느 주 면에도 반경 안에 없으면 먼저
    선언한 접촉에(그 접촉이 「반경 밖이라 안 묶임」 으로 센다)."""
    members: dict[int, set[int]] = {}
    owners: dict[int, list[int]] = defaultdict(list)
    for plan in plans:
        nodes: set[int] = set()
        for face in plan.slave_side:
            nodes |= mesh.face_nodes.get(face, set())
        nodes -= used
        members[plan.index] = nodes
        for node in nodes:
            owners[node].append(plan.index)
    shared = {node for node, ids in owners.items() if len(ids) > 1}
    if not shared:
        return members
    distance: dict[int, dict[int, float]] = {}
    for plan in plans:
        wanted = members[plan.index] & shared
        if not wanted:
            continue
        triangles = [
            triangle
            for face in plan.master_side
            for triangle in mesh.face_triangles.get(face, [])
        ]
        distance[plan.index] = near_distances(mesh.nodes, wanted, triangles, plan.radius)
    out: dict[int, set[int]] = {plan.index: set() for plan in plans}
    for node, ids in owners.items():
        best = min(
            ids, key=lambda one: (distance.get(one, {}).get(node, math.inf), ids.index(one))
        )
        out[best].add(node)
    moved = {plan.index: len(members[plan.index]) - len(out[plan.index]) for plan in plans}
    for plan in plans:
        if moved[plan.index]:
            logger.info(
                "접촉 %s — 종 절점 %s 개는 다른 접촉의 주 면이 더 가까워 그쪽에 묶습니다",
                plan.pair.name,
                moved[plan.index],
            )
    return out


def _sliding(pair: condition_model.Contact, modal: bool) -> bool:
    """법선으로만 묶나(떨어지지 않고 미끄러진다) — no separation 은 늘, 무마찰은 모달 ·
    조화에서(Ansys 가 선형 해석에서 무마찰을 no separation 으로 푼다).

    ⚠️ **마찰은 미끄러지게 하지 않는다.** 「조건_조건훑기」 의 마찰 블록을 미끄러지게 했더니
    0 Hz 모드가 셋(판 위에서 블록이 미끄러진다) 나왔는데 Ansys 는 26,472.8 Hz 였다 — Ansys
    는 닫힌 마찰 접촉을 **붙여** 풀고, 벌칙 강성만큼 물러 접착(27,940.6)보다 5.3% 낮을
    뿐이다(2026-11-16). rough 도 미끄러지지 않는다."""
    return pair.kind == "no_separation" or (modal and pair.kind == "frictionless")


def _linearized(
    pair: condition_model.Contact, modal: bool, *, sliding: bool = False
) -> str | None:
    """본딩이 아닌 접촉을 풀었을 때의 말 — 무엇이 Ansys 와 다른가. 같으면 말하지 않는다.

    - 미끄러짐으로 푼 무마찰 · no separation 은 Ansys 와 같지만 **그렇다고 적는다** — 그
      접촉으로만 이어진 바디는 0 Hz 모드가 나온다(마찰에는 말이 있는데 미끄럼에는 없었다 —
      CompCore 의 조립 점검, 2026-11-16). 모달의 rough(미끄러지지 않는다)는 Ansys 와 같다.
    - 모달의 마찰은 붙여 푼다 — Ansys 도 붙여 풀지만 벌칙 강성만큼 물러 조금 낮다.
    - 강체와의 접촉이라 강체에 넣었으면 미끄러지지 못한다.
    - 하중도 강제 변위도 없는 정적의 마찰 · 무마찰 · rough 는 붙은 것으로 풀었다. 힘으로
      밀거나 변위로 당기면 접촉 쌍으로 푼다(`build` 의 `use_contact`).
    """
    if pair.kind == "bonded":
        return None
    if sliding:
        return SLIDING_NOTE[modal]
    if _sliding(pair, modal):
        return "강체 파트와의 접촉이라 강체에 붙여 **미끄러짐 없이** 풀었습니다."
    if pair.kind == "rough" and modal:
        return None
    if pair.kind == "frictional" and modal:
        return (
            "면을 묶어 **붙은 것으로** 풀었습니다 — Ansys 도 모달에서 닫힌 마찰 접촉을 붙여 "
            "풀지만 접촉의 벌칙 강성만큼 물러 주파수가 조금 낮게 나옵니다(실측 5.3%)."
        )
    if pair.kind in deck_writer.NONLINEAR_CONTACTS:
        return "하중이 없는 정적이라 면을 묶어 **붙은 것으로** 풀었습니다."
    return None


def _fixed_count(mesh: Any, faces: list[int], fixed: set[int]) -> int:
    members: set[int] = set()
    for face in faces:
        members |= mesh.face_nodes.get(face, set())
    return len(members & fixed)


def _held(triangles: list[tuple[int, int, int]], slaves: set[int], fixed: set[int]) -> bool:
    """접합면이나 그 모서리에 구속이 걸렸나 — 그러면 `CALCULIX_BONDING=tie` 라도 lever 로
    묶는다. `*TIE` 는 쥔 종 절점을 통째로 안 묶고, 주 면으로 돌릴 길도 없다."""
    return bool(fixed & slaves) or any(fixed.intersection(one) for one in triangles)


def slide_equations(
    rows: Sequence[tuple[int, tuple[float, float, float], tuple[tuple[int, float], ...]]],
    *,
    bonded: bool,
) -> list[tuple[int, dict[tuple[int, int], float]]]:
    """`deck.Slide` 의 줄 → (종 절점, 식 Σ c u = 0) — 구속에 걸린 종 절점은 `lever.apply` 가
    덱의 구속과 함께 푼다."""
    out: list[tuple[int, dict[tuple[int, int], float]]] = []
    for slave, normal, masters in rows:
        ways = [(1.0, 0.0, 0.0), (0.0, 1.0, 0.0), (0.0, 0.0, 1.0)] if bonded else [normal]
        for way in ways:
            equation = {
                (node, axis + 1): sign * way[axis]
                for node, sign in ((slave, 1.0), *((one, -w) for one, w in masters))
                for axis in range(3)
                if abs(sign * way[axis]) > 1e-12
            }
            out.append((slave, equation))
    return out


def _rigid_owner(
    rigid: list[deck_writer.RigidBody], mesh: Any, faces: list[int]
) -> int | None:
    """그 면들이 강체 파트의 것이면 그 강체의 차례."""
    members: set[int] = set()
    for face in faces:
        members |= mesh.face_nodes.get(face, set())
    if not members:
        return None
    return next((at for at, one in enumerate(rigid) if members <= one.nodes), None)


def _boundary_faces(mesh: Any) -> dict[int, list[int]]:
    """솔리드 → 그 솔리드의 겉면들(쉘 중간면은 뺀다). 면의 첫 삼각형이 든 요소로 가린다."""
    lookup = element_faces(mesh)
    solid_of = {number: solid for solid, rows in mesh.solids.items() for number, _ in rows}
    shells = set(getattr(mesh, "shells", {}) or {})
    found: dict[int, list[int]] = defaultdict(list)
    for face in mesh.faces:
        if face.id in shells:
            continue
        triangles = mesh.face_triangles.get(face.id) or []
        if not triangles:
            continue
        hit = lookup.get(frozenset(triangles[0]))
        if hit is not None and hit[0] in solid_of:
            found[solid_of[hit[0]]].append(face.id)
    return dict(found)


def _automatic(
    mesh: Any,
    faces_of: dict[int, list[int]],
    body_of: dict[str, int],
    made: Bonding,
    used: set[int],
    radius: float,
    gaps: dict[frozenset[str], float] | None = None,
    fixed: set[int] | None = None,
) -> None:
    """**선언이 없으면 맞닿은 바디를 묶는다** — 상자가 닿는 쌍마다, 상대 겉면에서 `radius`
    안에 든 절점만. 촘촘한 쪽을 종으로 둔다(ccx 의 권고). 강체가 끼면 그 강체에 넣는다.

    정확한 거리는 ccx 가 잰다(`*TIE` 의 POSITION TOLERANCE — 2차 면에 투영한다). 여기서는
    평평한 삼각형으로 두 배 반경 안의 후보만 고른다 — 맞닿았는지 알고, 덱을 작게 두려고."""
    name_of = {entity: name for name, entity in body_of.items()}
    lookup = element_faces(mesh)
    surface = _surfaces(mesh, faces_of)
    boxes = {solid: _box(mesh.nodes, data[0]) for solid, data in surface.items()}
    solids = sorted(surface)
    count = 0
    for at, first in enumerate(solids):
        for second in solids[at + 1 :]:
            names = (name_of.get(first, str(first)), name_of.get(second, str(second)))
            reach_here = radius
            if gaps and frozenset(names) in gaps:
                reach_here = min(radius, GAP_SHARE * gaps[frozenset(names)])
            if not _meet(boxes[first], boxes[second], 2 * reach_here):
                continue
            owners = {
                solid: next(
                    (i for i, one in enumerate(made.rigid) if surface[solid][0] <= one.nodes),
                    None,
                )
                for solid in (first, second)
            }
            if owners[first] is not None and owners[first] == owners[second]:
                continue  # 이미 한 강체다.
            both_rigid = owners[first] is not None and owners[second] is not None
            # 구속 절점이 많은 쪽이 종(주 면의 구속 절점은 반력에서 종의 몫을 잃는다), 같으면
            # 촘촘한 쪽(넓이당 절점이 많은 쪽)이 종 — 강체는 늘 주.
            held_here = {
                solid: len(surface[solid][0] & (fixed or set())) for solid in (first, second)
            }
            slave, master = (
                (first, second)
                if (held_here[first], surface[first][2])
                >= (held_here[second], surface[second][2])
                else (second, first)
            )
            if owners[slave] is not None:
                slave, master = master, slave
            near_box = _grow(boxes[master], 2 * reach_here)
            candidates = {
                n
                for n in (surface[slave][0] if both_rigid else surface[slave][0] - used)
                if _inside(mesh.nodes[n], near_box)
            }
            reach = _grow(boxes[slave], 2 * reach_here)
            triangles = [
                one
                for one in surface[master][1]
                if any(_inside(mesh.nodes[n], reach) for n in one)
            ]
            near = near_nodes(mesh.nodes, candidates, triangles, 2 * reach_here)
            if not near:
                continue
            label = f"auto:{name_of.get(slave, slave)}↔{name_of.get(master, master)}"
            owner, other = owners[master], owners[slave]
            if owner is not None and other is not None:
                _merge(made, owner, other)
                made.applied.append(label)
            elif owner is not None:
                held = made.rigid[owner]
                made.rigid[owner] = replace(held, nodes=held.nodes | frozenset(near))
                made.applied.append(label)
            else:
                count += 1
                faces = [
                    hit for one in triangles if (hit := lookup.get(frozenset(one))) is not None
                ]
                made.ties.append(
                    deck_writer.Lever(
                        contact=label,
                        name=f"AUTO{count}",
                        slave_nodes=frozenset(near),
                        master_faces=faces,
                        tolerance=reach_here,
                    )
                    if bonding_mode() == "lever" or _held(triangles, near, fixed or set())
                    else deck_writer.Tie(
                        contact=label,
                        name=f"AUTO{count}",
                        slave_nodes=frozenset(near),
                        master_faces=faces,
                        tolerance=reach_here,
                        adjust=True,
                    )
                )
            used |= near
            logger.info("자동 묶음 %s — 절점 %s · 반경 %.4g mm", label, len(near), reach_here)


Surface = tuple[set[int], list[tuple[int, int, int]], float]


def _surfaces(mesh: Any, faces_of: dict[int, list[int]]) -> dict[int, Surface]:
    """솔리드마다 겉면 — (절점, 삼각형, 넓이당 절점 수)."""
    surface: dict[int, Surface] = {}
    for solid, faces in faces_of.items():
        nodes: set[int] = set()
        triangles: list[tuple[int, int, int]] = []
        for face in faces:
            nodes |= mesh.face_nodes.get(face, set())
            triangles += mesh.face_triangles.get(face, [])
        area = sum(_area(*(mesh.nodes[one] for one in triangle)) for triangle in triangles)
        surface[solid] = (nodes, triangles, len(nodes) / area if area > 0 else 0.0)
    return surface


def untied_pairs(
    topology: dict[str, Any],
    contacts: list[condition_model.Contact],
    mesh: Any,
    faces_of: dict[int, list[int]],
    body_of: dict[str, int],
    rigid: list[deck_writer.RigidBody],
    radius: float,
    gaps: dict[frozenset[str], float] | None = None,
) -> list[dict[str, Any]]:
    """**맞닿았는데 접촉이 없는 바디 쌍** — 접촉을 선언했으면 나머지는 떨어진 채로 풀린다
    (Ansys 경로도 선언한 쌍만 붙인다). 부품이 수십 개인 조립에서 한 쌍을 빠뜨리기 쉽고,
    빠뜨리면 그 바디가 떠서 모달이 0 Hz 를 낸다 — 그런데 아무도 말하지 않았다(CompCore 의 조립
    점검, 2026-11-16). 묶지는 않고 쌍마다 `{a, b, nodes, at}` 로 알린다.

    맞닿음은 자동 묶음과 같은 반경으로 잰다(`_automatic` — 선언이 없었으면 묶였을 쌍이다).
    선언한 접촉은 종류와 상관없이 그 두 바디를 덮는다. 한 강체로 합친 바디끼리는 세지 않는다.
    """
    solid_of = {face: solid for solid, faces in faces_of.items() for face in faces}
    wanted = sorted({one.source for one in contacts} | {one.target for one in contacts})
    found = match_regions(topology, mesh.faces, wanted_regions=wanted) if wanted else None
    covered: set[frozenset[int]] = set()
    for pair in contacts:
        ends = [
            {solid_of[face] for face in (found.faces.get(side) or []) if face in solid_of}
            if found is not None
            else set()
            for side in (pair.source, pair.target)
        ]
        covered |= {frozenset({a, b}) for a in ends[0] for b in ends[1] if a != b}
    name_of = {entity: name for name, entity in body_of.items()}
    surface = _surfaces(mesh, faces_of)
    boxes = {solid: _box(mesh.nodes, data[0]) for solid, data in surface.items() if data[0]}
    rigid_of = {
        solid: at
        for solid, data in surface.items()
        for at, one in enumerate(rigid)
        if data[0] and data[0] <= one.nodes
    }
    made: list[dict[str, Any]] = []
    solids = sorted(boxes)
    for at, first in enumerate(solids):
        for second in solids[at + 1 :]:
            if frozenset({first, second}) in covered:
                continue
            if first in rigid_of and rigid_of[first] == rigid_of.get(second):
                continue
            names = (name_of.get(first, str(first)), name_of.get(second, str(second)))
            reach = radius
            if gaps and frozenset(names) in gaps:
                reach = min(radius, GAP_SHARE * gaps[frozenset(names)])
            if not _meet(boxes[first], boxes[second], 2 * reach):
                continue
            # 절점이 적은 쪽에서 잰다 — 셈이 가볍다.
            slave, master = (
                (first, second)
                if len(surface[first][0]) <= len(surface[second][0])
                else (second, first)
            )
            near_box = _grow(boxes[master], 2 * reach)
            candidates = {n for n in surface[slave][0] if _inside(mesh.nodes[n], near_box)}
            grown = _grow(boxes[slave], 2 * reach)
            triangles = [
                one
                for one in surface[master][1]
                if any(_inside(mesh.nodes[n], grown) for n in one)
            ]
            near = near_nodes(mesh.nodes, candidates, triangles, 2 * reach)
            if not near:
                continue
            points = [mesh.nodes[n] for n in near]
            centre = [round(sum(p[k] for p in points) / len(points), 3) for k in range(3)]
            made.append({"a": names[0], "b": names[1], "nodes": len(near), "at": centre})
            logger.warning(
                "바디 %s ↔ %s 가 맞닿았는데(절점 %s · 자리 %s mm) 접촉이 없습니다 — "
                "떨어진 채로 풉니다",
                names[0],
                names[1],
                len(near),
                centre,
            )
    return made


def write_ties(
    workdir: Path,
    ties: Sequence[deck_writer.Tie | deck_writer.Slide | deck_writer.Lever],
    rigid: list[str],
    *,
    levers: Sequence[dict[str, Any]] = (),
    empty: Sequence[str] = (),
    check: dict[str, Any] | None = None,
) -> None:
    """묶음을 적어 둔다 — 솔브가 ccx 로그에서 「묶이지 않은 절점」 을 세어 쌍마다 보고한다
    (`connection_report`). 강체에 넣은 묶음은 ccx 가 안 보므로 이름만. **lever 묶음은 ccx 가
    아니라 lever 단계가 센다**(`levers` — 묶인 수 · 반경 밖 · 가장 큰 간극). `empty` 는 종
    절점이 안 남아 걸지 않은 접촉, `check` 는 lever 식의 검사(강체 잔차 · 종속 겹침)."""
    counted = {str(row.get("name")): row for row in levers}
    rows: list[dict[str, Any]] = []
    for one in ties:
        row: dict[str, Any] = {
            "name": one.name,
            "contact": one.contact,
            "radius": one.tolerance,
            "slaves": sorted(one.slave_nodes),
        }
        if isinstance(one, deck_writer.Lever):
            row["method"] = "lever"
            lever_row = counted.get(one.name) or {}
            for key in ("tied", "far", "max_gap_mm"):
                row[key] = lever_row.get(key, 0)
        rows.append(row)
    payload: dict[str, Any] = {"ties": rows, "rigid": rigid, "empty": list(empty)}
    if check:
        payload["lever"] = check
    (workdir / TIES_NAME).write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")


#: ccx 가 반경 밖의 종 절점에 찍는 말 — `no tied MPC generated for node N … too far away`.
_FAR = re.compile(r"no tied MPC\s+generated for node\s+(\d+)")


def connection_report(workdir: Path, log: str) -> dict[str, str]:
    """**쌍마다 몇 절점이 묶였나** — `ties.json` 과 ccx 로그(반경 밖이라 안 묶인 절점)를
    맞댄다.

    요약 칸 둘: `bonded_pairs`(「쌍 묶인/종 절점 · 반경」) · 한 절점도 안 묶인 쌍이 있으면
    `bond_warning` — 그 쌍의 바디는 떨어진 채 풀렸다(모달이면 강체 모드가 나온다).
    """
    path = workdir / TIES_NAME
    if not path.is_file():
        return {}
    try:
        saved = json.loads(path.read_text(encoding="utf-8"))
    except ValueError:
        return {}
    far = {int(one) for one in _FAR.findall(log)}
    shown: list[str] = []
    empty: list[str] = [str(one) for one in saved.get("empty") or []]
    for row in saved.get("ties") or []:
        slaves = set(row.get("slaves") or [])
        if not slaves:
            empty.append(str(row.get("contact")))
            continue
        radius = float(row.get("radius") or 0)
        if row.get("method") == "lever":
            # lever 묶음은 ccx 가 아니라 lever 단계가 셌다 — 간극은 옮기지 않고 둔 거리다.
            tied = int(row.get("tied") or 0)
            gap = float(row.get("max_gap_mm") or 0)
            shown.append(
                f"{row.get('contact')} {tied}/{len(slaves)} 절점(lever · 반경 {radius:.3g} mm"
                f" · 간극 최대 {gap:.3g} mm)"
            )
        else:
            tied = len(slaves - far)
            shown.append(
                f"{row.get('contact')} {tied}/{len(slaves)} 절점(반경 {radius:.3g} mm)"
            )
        if tied == 0:
            empty.append(str(row.get("contact")))
    shown += [f"{one} → 강체에 넣음" for one in saved.get("rigid") or []]
    found: dict[str, str] = {}
    if shown:
        found["bonded_pairs"] = " · ".join(shown)
    check = saved.get("lever") or {}
    if check.get("rigid_failed") or check.get("overlaps"):
        residual = float(check.get("rigid_residual") or 0)
        found["lever_check"] = (
            f"lever 식 {check.get('equations', 0)}개 중 강체 운동을 어긴 식 "
            f"{check.get('rigid_failed', 0)}개(잔차 최대 {residual:.3g}) · "
            f"종속 겹침 {check.get('overlaps', 0)}곳 — 그 자리에서 가짜 강성이나 ccx 의 "
            "거절이 날 수 있습니다."
        )
    if empty:
        found["bond_warning"] = (
            f"{', '.join(empty)} 는 한 절점도 묶이지 않았습니다 — 반경 안에 상대 면이 없거나 "
            "종 면이 비었습니다. 그 바디는 떨어진 채 풀렸습니다(pinball 을 넓히거나 형상 · "
            "영역을 보세요)."
        )
    return found


def slide_rows(
    nodes: dict[int, tuple[float, float, float]],
    slaves: set[int],
    rings: list[list[int]],
    radius: float,
) -> list[tuple[int, tuple[float, float, float], tuple[tuple[int, float], ...]]]:
    """종 절점마다 **가장 가까운 주 면 요소**에 투영해 법선 구속식의 재료를 만든다 — (종, 단위
    법선, ((주 절점, 형상함수 값), …)). 반경 밖의 종은 뺀다. 2차 면(6 절점)이면 2차 형상함수,
    1차(3 절점)면 1차 — 주 면의 변위장과 같은 함수로 잇는다."""
    if not slaves or not rings:
        return []
    corners = [tuple(nodes[n] for n in ring[:3]) for ring in rings]
    edges = [math.dist(one[0], one[1]) for one in corners[: min(len(corners), 500)]]
    cell = max(radius, sum(edges) / len(edges), 1e-9)
    grid: dict[tuple[int, int, int], list[int]] = defaultdict(list)
    for index, points in enumerate(corners):
        low = [math.floor((min(p[a] for p in points) - radius) / cell) for a in range(3)]
        high = [math.floor((max(p[a] for p in points) + radius) / cell) for a in range(3)]
        for i in range(low[0], high[0] + 1):
            for j in range(low[1], high[1] + 1):
                for k in range(low[2], high[2] + 1):
                    grid[(i, j, k)].append(index)
    rows: list[tuple[int, tuple[float, float, float], tuple[tuple[int, float], ...]]] = []
    for node in sorted(slaves):
        point = nodes[node]
        key = (
            math.floor(point[0] / cell),
            math.floor(point[1] / cell),
            math.floor(point[2] / cell),
        )
        best: tuple[float, int, tuple[float, float, float]] | None = None
        for index in grid.get(key, ()):
            gap, weights = _closest(point, *corners[index])
            if gap <= radius and (best is None or gap < best[0]):
                best = (gap, index, weights)
        if best is None:
            continue
        _, index, (la, lb, lc) = best
        ring = rings[index]
        a, b, c = corners[index]
        u = (b[0] - a[0], b[1] - a[1], b[2] - a[2])
        v = (c[0] - a[0], c[1] - a[1], c[2] - a[2])
        normal = (
            u[1] * v[2] - u[2] * v[1],
            u[2] * v[0] - u[0] * v[2],
            u[0] * v[1] - u[1] * v[0],
        )
        size = math.sqrt(sum(one * one for one in normal))
        if size == 0:
            continue
        unit = (normal[0] / size, normal[1] / size, normal[2] / size)
        shape: tuple[float, ...]
        if len(ring) >= 6:
            shape = (
                la * (2 * la - 1),
                lb * (2 * lb - 1),
                lc * (2 * lc - 1),
                4 * la * lb,
                4 * lb * lc,
                4 * lc * la,
            )
        else:
            shape = (la, lb, lc)
        rows.append((node, unit, tuple(zip(ring[: len(shape)], shape, strict=True))))
    return rows


def widest_gap(
    nodes: dict[int, tuple[float, float, float]],
    rows: list[tuple[int, tuple[float, float, float], tuple[tuple[int, float], ...]]],
) -> float:
    """`slide_rows` 의 종 절점이 투영한 자리에서 **가장 멀리 떨어진 거리**(mm)."""
    return max(
        (
            math.dist(
                nodes[node],
                [sum(weight * nodes[one][k] for one, weight in masters) for k in range(3)],
            )
            for node, _, masters in rows
        ),
        default=0.0,
    )


def sheet_equations(
    nodes: dict[int, tuple[float, float, float]],
    slaves: set[int],
    slave_rings: list[list[int]],
    rings: list[list[int]],
    radius: float,
    *,
    sliding: bool,
) -> list[tuple[int, dict[tuple[int, int], float]]]:
    """쉘끼리의 묶음 — 종 절점마다 **두 중간면의 간격 d 를 둔 채** 묶는 식(Σ c u = 0).

    주 쪽 중간면의 자리 x_p 에서 법선이 도는 만큼 간격이 옆으로 옮겨 간다:

        u종 = Σ N_a u_a - d Σ ∇N_a (n · u_a)

    (n 은 주 면의 법선, ∇ 는 면을 따른 기울기 — 얇은 판의 법선은 면과 함께 돈다.) 강체 운동을
    그대로 만족하고, 겹친 판 둘이 두께가 합쳐진 판처럼 휜다. 병진만 묶으면(d 를 버리면) 두 판이
    서로 미끄러져 두 장을 포갠 만큼만 단단하다. `sliding` 이면 법선 성분만 묶는다.

    **주 면 위에 곧게 내려앉고, 제 면이 주 면과 나란한 절점만** 묶는다 — 겹친 자리 밖과 면에
    선 판의 모서리는 뺀다."""
    facing: dict[int, list[tuple[float, float, float]]] = {}
    for ring in slave_rings:
        a, b, c = (nodes[one] for one in ring[:3])
        for node in ring:
            facing.setdefault(node, []).append(_unit_normal(a, b, c))
    parallel = math.cos(math.radians(SHEET_TILT))
    out: list[tuple[int, dict[tuple[int, int], float]]] = []
    by_ring = {tuple(ring[:3]): ring for ring in rings}
    for node, _, masters in slide_rows(nodes, slaves, rings, radius):
        ring = by_ring[tuple(one for one, _ in masters[:3])]
        found = _on_sheet(nodes, nodes[node], ring)
        if found is None:
            continue
        values, slopes, normal, gap = found
        if not any(
            abs(sum(p * q for p, q in zip(one, normal, strict=True))) >= parallel
            for one in facing.get(node, [])
        ):
            continue
        ways = [normal] if sliding else [(1.0, 0.0, 0.0), (0.0, 1.0, 0.0), (0.0, 0.0, 1.0)]
        for way in ways:
            equation: dict[tuple[int, int], float] = {}
            for axis in range(3):
                if abs(way[axis]) > 1e-12:
                    equation[(node, axis + 1)] = way[axis]
            for master, value, slope in zip(ring, values, slopes, strict=False):
                tilt = gap * sum(way[k] * slope[k] for k in range(3))
                for axis in range(3):
                    weight = -value * way[axis] + tilt * normal[axis]
                    if abs(weight) > 1e-12:
                        equation[(master, axis + 1)] = weight
            out.append((node, equation))
    return out


def _unit_normal(
    a: tuple[float, float, float], b: tuple[float, float, float], c: tuple[float, float, float]
) -> tuple[float, float, float]:
    """삼각형의 단위 법선(넓이가 0 이면 0)."""
    u = [b[k] - a[k] for k in range(3)]
    v = [c[k] - a[k] for k in range(3)]
    cross = (u[1] * v[2] - u[2] * v[1], u[2] * v[0] - u[0] * v[2], u[0] * v[1] - u[1] * v[0])
    size = math.sqrt(sum(one * one for one in cross)) or 1.0
    return (cross[0] / size, cross[1] / size, cross[2] / size)


def _on_sheet(
    nodes: dict[int, tuple[float, float, float]],
    point: tuple[float, float, float],
    ring: list[int],
) -> tuple[list[float], list[list[float]], tuple[float, float, float], float] | None:
    """점을 삼각형 쉘(꼭짓점 셋 · 중간 절점 셋)에 내린 자리 — (형상함수, 면을 따른 기울기, 단위
    법선, 법선 쪽 간격). 그 삼각형 밖으로 비켜나면 `None`."""
    a, b, c = (nodes[one] for one in ring[:3])
    _, (la, lb, lc) = _closest(point, a, b, c)
    u = [b[k] - a[k] for k in range(3)]
    v = [c[k] - a[k] for k in range(3)]
    if len(ring) >= 6:
        values = [
            la * (2 * la - 1),
            lb * (2 * lb - 1),
            lc * (2 * lc - 1),
            4 * la * lb,
            4 * lb * lc,
            4 * lc * la,
        ]
        first = [1 - 4 * la, 4 * lb - 1, 0.0, 4 * (la - lb), 4 * lc, -4 * lc]
        second = [1 - 4 * la, 0.0, 4 * lc - 1, -4 * lb, 4 * lb, 4 * (la - lc)]
        spots = [nodes[one] for one in ring[:6]]
        u = [sum(w * p[k] for w, p in zip(first, spots, strict=True)) for k in range(3)]
        v = [sum(w * p[k] for w, p in zip(second, spots, strict=True)) for k in range(3)]
    else:
        values, first, second = [la, lb, lc], [-1.0, 1.0, 0.0], [-1.0, 0.0, 1.0]
        spots = [a, b, c]
    here = [sum(w * p[k] for w, p in zip(values, spots, strict=True)) for k in range(3)]
    cross = [
        u[1] * v[2] - u[2] * v[1],
        u[2] * v[0] - u[0] * v[2],
        u[0] * v[1] - u[1] * v[0],
    ]
    area = math.sqrt(sum(one * one for one in cross))
    if area == 0:
        return None
    normal = (cross[0] / area, cross[1] / area, cross[2] / area)
    away = [point[k] - here[k] for k in range(3)]
    gap = sum(away[k] * normal[k] for k in range(3))
    aside = math.sqrt(sum((away[k] - gap * normal[k]) ** 2 for k in range(3)))
    if aside > SHEET_ASIDE * math.sqrt(area):
        return None
    # 면의 기울기 — 접선 u · v 의 쌍대 벡터로(∇N = N,1 u* + N,2 v*).
    uu, uv, vv = (
        sum(p * q for p, q in zip(one, two, strict=True))
        for one, two in ((u, u), (u, v), (v, v))
    )
    det = uu * vv - uv * uv
    along = [(vv * u[k] - uv * v[k]) / det for k in range(3)]
    across = [(uu * v[k] - uv * u[k]) / det for k in range(3)]
    slopes = [
        [p * along[k] + q * across[k] for k in range(3)]
        for p, q in zip(first, second, strict=True)
    ]
    return values, slopes, normal, gap


def near_nodes(
    nodes: dict[int, tuple[float, float, float]],
    candidates: set[int],
    triangles: list[tuple[int, int, int]],
    radius: float,
) -> set[int]:
    """`candidates` 중 삼각형들에서 `radius` 안에 든 절점 — 격자로 가려 가까운 것만 잰다."""
    return set(near_distances(nodes, candidates, triangles, radius))


def near_distances(
    nodes: dict[int, tuple[float, float, float]],
    candidates: set[int],
    triangles: list[tuple[int, int, int]],
    radius: float,
) -> dict[int, float]:
    """`candidates` 중 삼각형들에서 `radius` 안에 든 절점 → 가장 가까운 삼각형까지의 거리."""
    if not candidates or not triangles:
        return {}
    edges = [
        math.dist(nodes[one[0]], nodes[one[1]])
        for one in triangles[: min(len(triangles), 500)]
    ]
    cell = max(radius, sum(edges) / len(edges), 1e-9)
    grid: dict[tuple[int, int, int], list[int]] = defaultdict(list)
    corners = [tuple(nodes[n] for n in one) for one in triangles]
    for index, points in enumerate(corners):
        low = [math.floor((min(p[a] for p in points) - radius) / cell) for a in range(3)]
        high = [math.floor((max(p[a] for p in points) + radius) / cell) for a in range(3)]
        for i in range(low[0], high[0] + 1):
            for j in range(low[1], high[1] + 1):
                for k in range(low[2], high[2] + 1):
                    grid[(i, j, k)].append(index)
    found: dict[int, float] = {}
    for node in candidates:
        point = nodes[node]
        key = (
            math.floor(point[0] / cell),
            math.floor(point[1] / cell),
            math.floor(point[2] / cell),
        )
        for index in grid.get(key, ()):
            gap = _distance(point, *corners[index])
            if gap <= radius and gap < found.get(node, math.inf):
                found[node] = gap
    return found


def _distance(
    p: tuple[float, float, float],
    a: tuple[float, float, float],
    b: tuple[float, float, float],
    c: tuple[float, float, float],
) -> float:
    """점과 삼각형의 거리."""
    return _closest(p, a, b, c)[0]


def _closest(
    p: tuple[float, float, float],
    a: tuple[float, float, float],
    b: tuple[float, float, float],
    c: tuple[float, float, float],
) -> tuple[float, tuple[float, float, float]]:
    """점과 삼각형 위의 가장 가까운 점 — (거리, 그 점의 무게중심 좌표(a · b · c 몫)).
    Ericson, Real-Time Collision Detection 의 영역 판정."""

    def sub(u: tuple[float, ...], v: tuple[float, ...]) -> tuple[float, float, float]:
        return (u[0] - v[0], u[1] - v[1], u[2] - v[2])

    def dot(u: tuple[float, ...], v: tuple[float, ...]) -> float:
        return u[0] * v[0] + u[1] * v[1] + u[2] * v[2]

    def at(weights: tuple[float, float, float]) -> tuple[float, tuple[float, float, float]]:
        point = tuple(
            weights[0] * a[k] + weights[1] * b[k] + weights[2] * c[k] for k in range(3)
        )
        return math.dist(p, point), weights

    ab, ac, ap = sub(b, a), sub(c, a), sub(p, a)
    d1, d2 = dot(ab, ap), dot(ac, ap)
    if d1 <= 0 and d2 <= 0:
        return at((1.0, 0.0, 0.0))
    bp = sub(p, b)
    d3, d4 = dot(ab, bp), dot(ac, bp)
    if d3 >= 0 and d4 <= d3:
        return at((0.0, 1.0, 0.0))
    vc = d1 * d4 - d3 * d2
    if vc <= 0 and d1 >= 0 and d3 <= 0:
        t = d1 / (d1 - d3)
        return at((1 - t, t, 0.0))
    cp = sub(p, c)
    d5, d6 = dot(ab, cp), dot(ac, cp)
    if d6 >= 0 and d5 <= d6:
        return at((0.0, 0.0, 1.0))
    vb = d5 * d2 - d1 * d6
    if vb <= 0 and d2 >= 0 and d6 <= 0:
        t = d2 / (d2 - d6)
        return at((1 - t, 0.0, t))
    va = d3 * d6 - d5 * d4
    if va <= 0 and (d4 - d3) >= 0 and (d5 - d6) >= 0:
        t = (d4 - d3) / ((d4 - d3) + (d5 - d6))
        return at((0.0, 1 - t, t))
    total = va + vb + vc
    v, w = vb / total, vc / total
    return at((1 - v - w, v, w))


def _area(
    a: tuple[float, float, float], b: tuple[float, float, float], c: tuple[float, float, float]
) -> float:
    u = (b[0] - a[0], b[1] - a[1], b[2] - a[2])
    v = (c[0] - a[0], c[1] - a[1], c[2] - a[2])
    cross = (u[1] * v[2] - u[2] * v[1], u[2] * v[0] - u[0] * v[2], u[0] * v[1] - u[1] * v[0])
    return math.sqrt(sum(one * one for one in cross)) / 2


Box = tuple[float, float, float, float, float, float]


def _box(nodes: dict[int, tuple[float, float, float]], members: set[int]) -> Box:
    points = [nodes[one] for one in members]
    return (
        min(p[0] for p in points),
        min(p[1] for p in points),
        min(p[2] for p in points),
        max(p[0] for p in points),
        max(p[1] for p in points),
        max(p[2] for p in points),
    )


def _grow(box: Box, by: float) -> Box:
    return (box[0] - by, box[1] - by, box[2] - by, box[3] + by, box[4] + by, box[5] + by)


def _meet(first: Box, second: Box, margin: float) -> bool:
    return all(
        first[axis] - margin <= second[axis + 3] and second[axis] - margin <= first[axis + 3]
        for axis in range(3)
    )


def _inside(point: tuple[float, float, float], box: Box) -> bool:
    return all(box[axis] <= point[axis] <= box[axis + 3] for axis in range(3))
