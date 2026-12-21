"""묶음 한 판을 **통째로 되돌린다.**

## 왜 있나

백필은 한 번에 수만 줄을 넣는다. 그 판이 틀렸을 때(원천의 열을 잘못 맞췄다, 정제 규칙이
틀렸다) 되돌릴 길이 없었다 — 화면에서 객체를 하나씩 고치는 것뿐이고, 수만 줄에는 그 길이
없다. 그래서 넣으면서 적어 둔 기록(`journal`)을 거꾸로 읽어 그 판만 되돌린다.

## 무엇을 지키나

- **거꾸로 읽는다.** 뒤 단계가 앞 단계의 것을 가리킨다(관계가 객체를, 무덤이 합친 것을).
  선을 먼저 끊어야 그 객체를 지울 수 있다.
- **그 사이 남이 고친 것은 안 되돌린다.** 지금 값이 우리가 넣은 값과 다르면 그 줄은 건너뛰고
  이유를 적는다 — 남의 변경을 조용히 덮는 것이 되돌리지 않는 것보다 나쁘다.
- **밖에서 가리키는 것이 생겼으면 안 지운다.** 이 판이 만든 객체를 그 뒤에 누가 참조했으면,
  지우면 그 참조가 빈 칸이 된다. 그 줄은 건너뛰고 무엇이 걸렸는지 적는다.
- **계획이 먼저다.** 다른 모든 일괄 작업과 같은 모양(`bulk.Plan`)으로 「무엇이 되돌아가나」
  를 보여 주고, 사람이 누르면 적용한다.
- **적용은 전부 아니면 무다.** 오류 줄이 하나라도 있으면 앞 줄에서 바꾼 것까지 세이브포인트로
  되돌린다 — 예전에는 앞 줄의 지우기 · 되돌리기가 커밋되고 결과는 「적용 안 됨」 이라 말했다
  (`apply=true` 로 곧장 부르면 계획을 안 거친다, 2026-10-08).
- **끊었던 선을 다시 이을 때도 잇는 규칙을 지킨다**(관계 종류 · 허용 타입 · 개수 제약 ·
  순환). 그 사이 같은 선이 새로 이어졌으면 「그대로」 다 — 안 그러면 유일 제약에 걸려 그 판은
  영영 못 되돌린다.
- **합치기는 되돌리지 않는다.** 합치기는 참조를 옮긴 것이라 자동으로 풀면 어느 참조가
  원래 어느 쪽 것이었는지 알 수 없다 — 그 줄은 이유를 적고 사람에게 넘긴다.
- **덮어쓴 판을 되돌리면 「사람이 고친 칸」 표시도 돌린다** — 값만 돌리면 담당자의 값이
  돌아와도 표시가 없어, 다음 적재가 그 값을 알림 없이 다시 덮는다.
- **식별자를 되돌리면 식별자 이력(`previous_keys`)도 되돌린다** — 판이 쓴 식별자를 이력에
  붙이고 되돌릴 식별자는 뺀다(이력 되돌리기와 같다). 판이 옛 식별자를 남긴 별칭도 식별자가
  돌아갈 때 함께 뺀다. 안 그러면 새 식별자를 받아 간 쌍둥이 · 코어 구독이 같은 객체를 둘
  갖는다.
- **그 사이 다른 객체가 가져간 별칭은 빼고 되돌린다** — 되살리면 같은 별칭이 둘이 된다.
  남는 것이 없으면 그 줄은 「그대로」 다.
- **적용은 줄을 잠그고 다시 읽은 뒤 판정하고 쓴다**(`_get`) — 「그 사이 바뀌었나」 를 본 뒤
  쓰기까지의 몇 ms 틈에 커밋된 화면 저장을 판 전 값으로 덮지 않게. 판 행도 잠그고 「이미
  되돌렸나」 를 본다 — 같은 판의 적용 둘이 함께 돌아도 한 번만 되돌린다(SP ADR 0123 E9).
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from typing import Any

from sqlalchemy import and_, func, or_, select, text
from sqlalchemy.orm import Session

from app.modules.accounts.models import User
from app.modules.bundles import journal
from app.modules.bundles.models import BundleRun, BundleUndoEntry
from app.modules.objects import aliases, bulk, humanedits, lifecycle
from app.modules.objects import edges as edge_rule
from app.modules.objects import keys as key_history
from app.modules.objects import relations as rel
from app.modules.objects.models import ObjectInstance, ObjectLink, ObjectRef, ObjectRelation
from app.modules.objects.services import audit_state, properties_of
from app.modules.ontology import interfaces, managed
from app.modules.ontology.models import ObjectType, PropertyDef, RelationType
from app.modules.ontology.services import InvalidValue, check_value
from app.shared import audit
from app.shared.batches import chunks
from app.shared.errors import AppError, Forbidden, NotFound, code
from app.shared.permissions import require_owner_edit
from app.shared.text import compare_key

#: 한 질의에 담을 id 수 — 수만 개를 한 `IN` 에 넣으면 계획 수립이 먼저 느려진다.
CHUNK = 500

#: 적용이 줄(객체 · 선)을 읽을 때의 잠금 — `FOR NO KEY UPDATE`, 되돌림이 쓰는 UPDATE 가 어차피
#: 잡는 바로 그 잠금이다(SP ADR 0123 E9). 화면 고치기 · 이력 되돌리기(`FOR UPDATE`)와 다른
#: 쓰기는 이것을 기다리고, 그 객체를 가리키는 줄을 넣는 쪽(관계 · 별칭 · 지켜보기 — 외래키
#: 검사가 `FOR KEY SHARE` 를 잡는다)은 안 막는다. `FOR UPDATE` 면 수만 줄을 되돌리는 몇 분 동안
#: 그 객체들에 선 하나 못 잇는다. 계획은 아무것도 안 쓰므로 잠그지 않는다.
_ROW_LOCK: dict[str, Any] = {"key_share": True}


@dataclass
class Outcome:
    run: BundleRun
    plan: bulk.Plan
    applied: bool = False

    @property
    def ok(self) -> bool:
        return self.plan.ok


@dataclass
class _Context:
    """한 판을 되돌리는 동안 줄마다 다시 읽지 않을 것."""

    run: BundleRun
    now: datetime
    """이 트랜잭션의 `now()` — 이 되돌리기가 고친 행의 `updated_at` 이 이것이다."""
    types: dict[uuid.UUID, ObjectType]
    kinds: dict[str, RelationType]
    """관계 종류 — slug 로. 선을 다시 이을 때 규칙(허용 타입 · 개수 제약 · 순환)을 본다."""
    held: frozenset[tuple[str, uuid.UUID]] = frozenset()
    """적용이 줄을 돌기 전에 잠근 (관계 종류 slug, 제한 쪽 끝)(`_hold_counted_ends`)."""
    ends: interfaces.Ends | None = None
    """허용 타입 판정에 쓰는 정의 — 처음 쓸 때 한 번 읽는다(줄마다 읽으면 수만 번이다)."""
    keys: dict[uuid.UUID, str | None] = field(default_factory=dict)
    """앞 줄(객체의 고침 줄)이 되돌린 식별자 — 객체 id 로. 옛 식별자를 남긴 별칭 줄이
    「식별자가 옛 값으로 돌아갔나」 를 본다. 계획은 아무것도 안 바꾸므로 `row.key` 만 보면
    계획과 적용이 갈린다."""

    def ends_of(self, db: Session) -> interfaces.Ends:
        if self.ends is None:
            self.ends = interfaces.load_ends(db)
        return self.ends


def recent(db: Session, user: User, *, limit: int = 30) -> list[BundleRun]:
    """최근 판들 — 시스템 관리자는 전부, 나머지는 자기가 넣은 것."""
    stmt = select(BundleRun).order_by(BundleRun.at.desc(), BundleRun.id.desc()).limit(limit)
    if not user.is_system_admin:
        stmt = stmt.where(BundleRun.actor_id == user.id)
    return list(db.scalars(stmt))


def undo_counts(db: Session, run_ids: list[uuid.UUID]) -> dict[uuid.UUID, int]:
    """판마다 **되돌릴 줄이 몇 개 남았나** — 목록이 「되돌릴 수 있다」 를 말하는 근거.

    보관 기간이 지나면 줄을 지운다(판은 남는다) — 그때 「되돌리기」 를 내밀면 눌러 본 뒤에야
    안 된다는 것을 안다.
    """
    if not run_ids:
        return {}
    rows = db.execute(
        select(BundleUndoEntry.run_id, func.count())
        .where(BundleUndoEntry.run_id.in_(run_ids))
        .group_by(BundleUndoEntry.run_id)
    )
    return {run_id: int(count) for run_id, count in rows}


def find(db: Session, user: User, run_id: uuid.UUID) -> BundleRun:
    run = db.get(BundleRun, run_id)
    if run is None:
        raise NotFound(code("BUNDLES", 30), "그 판을 찾을 수 없습니다.")
    if not user.is_system_admin and run.actor_id != user.id:
        # 남의 판을 되돌리는 것은 남의 일을 지우는 것이다 — 그 판을 넣은 사람이나
        # 시스템 관리자가 한다.
        raise Forbidden(
            code("BUNDLES", 31), "그 판을 넣은 사람이나 시스템 관리자가 되돌립니다."
        )
    return run


def entries_of(db: Session, run: BundleRun) -> list[BundleUndoEntry]:
    """**거꾸로** — 넣은 차례의 반대로 되돌린다."""
    return list(
        db.scalars(
            select(BundleUndoEntry)
            .where(BundleUndoEntry.run_id == run.id)
            .order_by(BundleUndoEntry.seq.desc())
        )
    )


def run_undo(
    db: Session,
    user: User,
    run: BundleRun,
    *,
    apply: bool = False,
    on_progress: bulk.Progress = None,
) -> Outcome:
    """무엇이 되돌아가나 — `apply` 면 그대로 되돌린다. **커밋은 부르는 쪽이 한다.**"""
    out = Outcome(run=run, plan=bulk.Plan())
    # **판을 잠그고 다시 읽는다** — 「이미 되돌렸나」 를 잠금 아래에서 본다. 안 잠그면 워커가
    # 둘인 설치에서 같은 판의 적용 둘이 함께 「아직」 을 보고 둘 다 되돌렸다(SP ADR 0123 E9).
    # 같은 판의 둘째는 첫째가 끝날 때까지 기다렸다가 「이미 되돌린 판입니다」 를 본다(계획을
    # 확인한 적용이면 지문이 달라 JOBS-0020). 판 행은 이 되돌리기 말고는 아무도 안 고친다.
    db.refresh(run, with_for_update=True)
    if run.undone_at is not None:
        out.plan.errors.append(
            f"이미 되돌린 판입니다({run.undone_at:%Y-%m-%d %H:%M}). {run.undo_note}".strip()
        )
        return out
    entries = entries_of(db, run)
    if not entries:
        out.plan.errors.append(
            "되돌릴 기록이 없습니다 — 보관 기간이 지나 지웠거나, 아무것도 안 바뀐 판입니다."
        )
        return out

    types = {one.id: one for one in db.scalars(select(ObjectType))}
    # 먼저 선 · 별칭을 되돌리고(거꾸로 읽으므로 자연히 먼저 온다), 객체는 그 뒤다.
    doomed = {
        one.target_id
        for one in entries
        if one.table_name == "objects" and one.action == "create"
    }
    # **이 되돌리기가 먼저 끊을 선은 막는 것으로 세지 않는다.** 거꾸로 읽으므로 선이 먼저
    # 끊기는데, 계획은 아무것도 안 지우므로 그 선이 그대로 보인다 — 그러면 계획은 「관계가
    # 걸려 안 지웁니다」 라고 말하고, 적용은 지운다. 계획이 거짓말을 하는 자리다.
    cut = {
        one.target_id
        for one in entries
        if one.table_name in ("object_relations", "object_links") and one.action == "create"
    }
    total = len(entries)
    ctx = _Context(
        run=run,
        now=db.execute(select(func.now())).scalar_one(),
        types=types,
        kinds={one.slug: one for one in db.scalars(select(RelationType))},
    )
    if apply:
        # **개수 제약을 셀 끝과 이 판이 만들거나 고친 객체를 먼저, 한 id 차례로 잠근다**
        # (`_hold_counted_ends`, SP ADR 0123 N4 · E9) — 그 뒤 이 판이 이은 선의 줄을
        # 잠근다(`_hold_made_lines`). 관계 파일 적용 · 일괄 수정 · 병합도 객체 줄을 id 차례로
        # 한 번에, 선의 줄을 뒤에 잡는다 — 줄마다 잡으면 그 쓰기들과 서로 기다려 교착한다.
        # 세이브포인트 **밖에서** — 오류로 거두는 세이브포인트가 잠금까지 풀지 않게.
        ctx.held = _hold_counted_ends(db, entries, ctx)
        _hold_made_lines(db, entries)
    # **적용은 세이브포인트 안에서** — 줄마다 flush 하므로, 뒤 줄이 오류면 앞 줄이 이미 DB 에
    # 있다. 워커는 결과가 무엇이든 커밋하므로 여기서 거둬야 전부 아니면 무가 된다.
    savepoint = db.begin_nested() if apply else None
    for done, entry in enumerate(entries, start=1):
        if on_progress is not None and (done % 200 == 0 or done == total):
            on_progress("되돌리기", done, total)
        if entry.table_name == "object_relations":
            out.plan.rows.append(_relation(db, user, entry, done, ctx, cut=cut, apply=apply))
        elif entry.table_name == "object_links":
            out.plan.rows.append(_link(db, user, entry, done, ctx, apply=apply))
        elif entry.table_name == "object_aliases":
            out.plan.rows.append(_alias(db, user, entry, done, types, ctx, apply=apply))
        elif entry.table_name == "objects":
            out.plan.rows.append(
                _object(db, user, entry, done, types, ctx, doomed=doomed, cut=cut, apply=apply)
            )
        else:  # pragma: no cover - 표가 늘면 여기 온다
            out.plan.rows.append(
                bulk.RowPlan(
                    row=done,
                    action="error",
                    label=entry.label,
                    message=f"되돌릴 줄을 읽을 수 없습니다: {entry.table_name}",
                )
            )
    if savepoint is not None:
        if not out.plan.ok:
            # 오류 줄이 있으면 **아무것도 안 바꾼다** — 앞 줄에서 지운 객체 · 끊은 선까지
            # 되돌린다. 결과의 줄은 그대로 두어 무엇이 막았는지 읽게 한다.
            savepoint.rollback()
            return out
        savepoint.commit()
    if apply and out.plan.ok:
        run.undone_at = datetime.now(UTC)
        run.undone_by_id = user.id
        counts = out.plan.counts
        moved = counts.get("delete", 0) + counts.get("update", 0) + counts.get("create", 0)
        run.undo_note = f"되돌림 {moved}건 · 건너뜀 {counts.get('unchanged', 0)}건"[:500]
        audit.record(
            db,
            summary=True,
            action="bundle.undo",
            actor=user,
            target_table="bundle_runs",
            target_id=run.id,
            target_label=run.label or "묶음",
            changes={"counts": dict(counts), "ran_at": run.at.isoformat()},
            reason="묶음 한 판 되돌리기",
        )
        out.applied = True
    return out


def _hold_counted_ends(
    db: Session, entries: list[BundleUndoEntry], ctx: _Context
) -> frozenset[tuple[str, uuid.UUID]]:
    """적용이 줄을 돌기 전에 — 다시 이을 선(끊었던 선 · `delete` 줄)의 개수 제약을 셀 끝을 판
    전체에서 모아 **id 차례로 한 번에** 잠근다(`relations.hold_ends` — 관계 파일 적용의
    `bulk._hold_file_ends` 와 같은 꼴). 잠근 (관계 종류 slug, 끝)을 돌려준다. 안 잠그고 세던
    때는 그 틈에 화면이 같은 끝에 맺은 선과 서로 커밋 전 선을 못 보고 둘 다 넣어 「하나만」 이
    둘이 됐다(SP ADR 0123 N4).

    **이 판이 만들거나 고친 객체(객체 줄 · 별칭 줄의 객체)의 줄도 끝과 함께 한 id 차례로**
    잡는다(`also`) — `_object` · `_alias` 가 어차피 같은 잠금으로 쥘 줄이다. 그 줄들을 나중에
    줄마다(기록의 역순) 잡으면, 끝을 쥔 채 그 줄을 기다리는 동안 객체 줄을 id 차례로 한 번에
    잡는 다른 쓰기(관계 파일 적용 · 일괄 수정 · 병합)가 그 줄을 쥔 채 끝을 기다려 서로
    기다린다(SP ADR 0123 E9). 여기서 못 본 끝(그 사이 병합이 선의 끝을 옮겼다)은 세는 자리가
    따로 잠근다(`_hold_counted`)."""
    chosen: dict[tuple[str, uuid.UUID], RelationType] = {}
    for entry in entries:
        if entry.table_name != "object_relations" or entry.action != "delete":
            continue
        kind = ctx.kinds.get(str(entry.before.get("relation") or ""))
        if kind is None:
            continue
        try:
            src = uuid.UUID(str(entry.before.get("src")))
            dst = uuid.UUID(str(entry.before.get("dst")))
        except (TypeError, ValueError):
            continue  # 끝을 못 읽는 줄 — 다시 잇지 못한다(`_missing_end`)
        for end in rel.limited_ends(kind, src, dst):
            chosen.setdefault((kind.slug, end), kind)
    rows = {
        entry.target_id
        for entry in entries
        if entry.table_name in ("objects", "object_aliases")
    }
    rel.hold_ends(db, [(kind, end) for (_slug, end), kind in chosen.items()], also=rows)
    return frozenset(chosen)


def _hold_made_lines(db: Session, entries: list[BundleUndoEntry]) -> None:
    """이 판이 이었거나 고친 선의 줄(두 표)을 id 차례로 잠근다 — 객체 줄(`_hold_counted_ends`)
    뒤에. 줄마다 잡으면 그 사이 화면의 관계 수정이 껴, 다른 줄이 본 판정과 그 선의 줄이
    어긋난다(SP ADR 0123 E9)."""
    made: dict[str, set[uuid.UUID]] = {"object_relations": set(), "object_links": set()}
    for one in entries:
        if one.table_name in made and one.action in ("create", "update"):
            made[one.table_name].add(one.target_id)
    for model, table in ((ObjectRelation, "object_relations"), (ObjectLink, "object_links")):
        for part in chunks(sorted(made[table]), CHUNK):
            db.execute(
                select(model.id)
                .where(model.id.in_(part))
                .order_by(model.id)
                .with_for_update(**_ROW_LOCK)
            ).all()


def _hold_counted(
    db: Session, ctx: _Context, kind: RelationType, src_id: uuid.UUID, dst_id: uuid.UUID
) -> None:
    """다시 잇는 줄이 셀 끝 가운데 줄을 돌기 전에 못 잠근 것을 잠근다(`_hold_counted_ends` —
    그 사이 병합이 선의 끝을 옮겼다). 드물다."""
    missing = [
        end
        for end in rel.limited_ends(kind, src_id, dst_id)
        if (kind.slug, end) not in ctx.held
    ]
    if missing:
        rel.hold_ends(db, [(kind, end) for end in missing])


def _get[Row: (ObjectInstance, ObjectRelation, ObjectLink)](
    db: Session, model: type[Row], target_id: uuid.UUID, apply: bool
) -> Row | None:
    """줄 하나 — 적용이면 **잠그고 다시 읽는다**(`_ROW_LOCK` · `populate_existing`). 「그 사이
    바뀌었나」 를 본 뒤 칸을 통째로 쓰기까지의 틈에 커밋된 화면 저장을 판 전 값으로 덮지
    않게(SP ADR 0123 E9 — 화면 수정 · 이력 되돌리기와 같은 방식). 세션에 이미 실린 줄이어도
    잠근 뒤의 값으로 다시 채운다. 세션에 실린 변경을 먼저 쓴다 — 다시 채우기가 그것을 덮지
    않게. 계획은 아무것도 안 쓰므로 잠그지 않는다."""
    if not apply:
        return db.get(model, target_id)
    db.flush()
    return db.get(model, target_id, with_for_update=_ROW_LOCK, populate_existing=True)


# --- 줄마다 -----------------------------------------------------------------------


def _period_of(state: dict[str, Any]) -> tuple[date | None, date | None]:
    """되돌릴 기록의 유효 기간(ISO 글자) → 날짜. 없으면 (None, None) — 기간 없는 선."""
    found: list[date | None] = []
    for name in ("valid_from", "valid_to"):
        raw = state.get(name)
        found.append(date.fromisoformat(str(raw)) if raw else None)
    return found[0], found[1]


def _pin_of(state: dict[str, Any]) -> dict[str, Any]:
    """되돌릴 기록의 고정(ISO 글자) → 선의 두 칸. 없으면 둘 다 None — 계보 아닌 선 · 이 판 전의
    기록."""
    raw = state.get("pinned_at")
    return {
        "pinned_revision": state.get("pinned_revision") if raw else None,
        "pinned_at": datetime.fromisoformat(str(raw)) if raw else None,
    }


def _stale(current: dict[str, Any], after: dict[str, Any]) -> list[str]:
    """우리가 넣은 값과 **지금 값이 다른 칸** — 있으면 그 사이 남이 고친 것이다."""
    return [key for key, value in after.items() if current.get(key) != value]


def _object(
    db: Session,
    user: User,
    entry: BundleUndoEntry,
    index: int,
    types: dict[uuid.UUID, ObjectType],
    ctx: _Context,
    *,
    doomed: set[uuid.UUID],
    cut: set[uuid.UUID],
    apply: bool,
) -> bulk.RowPlan:
    # 적용이면 잠그고 다시 읽는다 — 읽은 값으로 「그 사이 바뀌었나」 를 보고 칸을 통째로 쓴다.
    row = _get(db, ObjectInstance, entry.target_id, apply)
    if row is None or row.deleted_at is not None:
        return bulk.RowPlan(
            row=index, action="unchanged", label=entry.label, message="이미 없습니다"
        )
    object_type = types.get(row.type_id)
    if object_type is None:  # pragma: no cover - 타입이 사라졌다
        return bulk.RowPlan(
            row=index, action="error", label=entry.label, message="타입이 없어졌습니다"
        )
    refused = _refusal(db, user, row, object_type, ctx)
    if refused:
        return bulk.RowPlan(row=index, action="error", label=entry.label, message=refused)
    if entry.action == "create":
        if (
            row.updated_at is not None
            and row.updated_at > ctx.run.at
            and row.updated_at != ctx.now
        ):
            # **만든 객체도 남이 고쳤으면 안 지운다** — 지우면 그 사람의 변경이 함께 사라진다.
            # 만든 줄에는 「넣은 값」 이 안 적혀 있어 칸마다 견줄 수 없고, 그 판보다 뒤에
            # 고쳐졌는지(`updated_at`)로 본다(2026-10-08). 이 되돌리기가 방금 앞 줄에서 고친
            # 것(`now()` 와 같다)은 남의 변경이 아니다 — 안 빼면 계획과 적용이 갈린다.
            return bulk.RowPlan(
                row=index,
                action="unchanged",
                label=entry.label,
                object_id=row.id,
                message="그 뒤에 고쳐져 안 지웁니다",
            )
        blocked = blockers(db, row, doomed, cut)
        if blocked:
            return bulk.RowPlan(
                row=index,
                action="unchanged",
                label=entry.label,
                object_id=row.id,
                message=f"그 뒤에 {blocked} 이 이것을 가리켜 안 지웁니다",
            )
        if apply:
            lifecycle._soft_delete(db, user, row, object_type, reason="묶음 한 판 되돌리기")
            db.flush()
        return bulk.RowPlan(
            row=index,
            action="delete",
            label=entry.label,
            object_id=row.id,
            message="이 판이 만든 객체입니다 — 지웁니다",
        )
    current = audit_state(row)
    stale = _stale(current, entry.after)
    if stale:
        return bulk.RowPlan(
            row=index,
            action="unchanged",
            label=entry.label,
            object_id=row.id,
            message=f"그 뒤에 {', '.join(stale)} 이(가) 바뀌어 안 되돌립니다",
        )
    wrong = _wrong_kind(db, row, entry.before.get("properties"))
    if wrong:
        return bulk.RowPlan(
            row=index,
            action="error",
            label=entry.label,
            object_id=row.id,
            message=(
                "그 뒤 속성 정의가 바뀌어(속성 종류 변경 등) 그때 값이 지금 정의에 맞지 "
                f"않습니다 — {wrong}"
            ),
        )
    restoring = {
        key: value for key, value in entry.before.items() if key != journal.HUMAN_EDITS
    }
    if "key" in restoring:
        ctx.keys[row.id] = _key_of(restoring["key"])
    # **판이 지운 「사람이 고친 칸」 표시도 돌린다**(`overwrite` 로 덮은 판) — 값만 돌리던 때는
    # 담당자의 값이 돌아와도 표시는 지워진 채라, 다음 적재(keep)가 그 값을 알림 없이 다시
    # 덮었다(SP ADR 0123 E5). 이 줄은 「그 사이 바뀌었나」 를 통과했으므로 표시가 있던 칸은
    # 모두 판 전 값으로 돌아간다. 표시한 때도 그때 그대로다 — 되돌리기를 사람의 새 수정으로
    # 적으면 판 전에 기계 값이던 칸까지 지키게 된다.
    marks = entry.before.get(journal.HUMAN_EDITS)
    marked = sorted(humanedits.returning(row, marks))
    if apply:
        before = audit_state(row)
        for key, value in restoring.items():
            _restore(row, key, value)
        humanedits.restore(row, marks)
        db.flush()
        audit.record(
            db,
            action="object.update",
            actor=user,
            target_table="objects",
            target_id=row.id,
            target_label=f"{object_type.slug}:{row.label}",
            workspace_id=row.owner_workspace_id,
            changes=audit.diff(before, audit_state(row)),
            reason="묶음 한 판 되돌리기",
        )
    return bulk.RowPlan(
        row=index,
        action="update",
        label=entry.label,
        object_id=row.id,
        changes=sorted(restoring),
        message=(
            f"넣기 전 값으로 되돌립니다 — 사람이 수정한 칸 표시도 복원합니다"
            f"({_marked_names(db, row, marked)})"
            if marked
            else "넣기 전 값으로 되돌립니다"
        ),
    )


def _marked_names(db: Session, row: ObjectInstance, names: list[str]) -> str:
    """다시 붙일 「사람이 고친 칸」 표시 — 계획의 줄에 실을 칸 이름(다섯까지)."""
    defs = (
        properties_of(db, row.type_id)
        if any(one.startswith(humanedits.PROP) for one in names)
        else []
    )
    shown = [humanedits.label_of(one, defs) for one in names[:5]]
    more = len(names) - len(shown)
    return " · ".join(shown) + (f" 외 {more}칸" if more else "")


def _key_of(value: Any) -> str | None:
    """적어 둔 식별자 — 비었으면 식별자가 없던 것이다."""
    return str(value) if value else None


def _refusal(
    db: Session, user: User, row: ObjectInstance, object_type: ObjectType, ctx: _Context
) -> str:
    """이 객체를 **지금** 고칠 수 있나 — 못 하면 그 까닭, 되면 빈 글자.

    판을 넣은 날의 권한이 아니라 지금의 권한이다(그 사이 부서를 옮겼을 수 있다). 허브가
    관리하게 된 타입은 그 허브의 판(`source`)만 되돌린다 — 아니면 다음 받기가 덮어쓴다.
    """
    refused = managed.objects_refusal(object_type, source=ctx.run.source, what="되돌리지")
    if refused:
        return refused
    try:
        require_owner_edit(
            db, user, row.owner_workspace_id, what="객체", code_value=code("OBJECTS", 12)
        )
    except AppError as denied:
        return denied.message
    return ""


def _wrong_kind(db: Session, row: ObjectInstance, properties: Any) -> str:
    """되돌릴 값이 **지금 속성 종류에 맞나** — 안 맞으면 그 까닭.

    그 뒤 속성 종류가 변경됐으면(ADR 0007) 옛 종류의 값이다. 되돌리기는 정의를 안 되돌리므로,
    검사 없이 넣으면 숫자 칸에 글이 들어간다. 값의 모양만 본다 — 그 사이 지워진 속성 · 필수가
    된 속성은 예전처럼 되돌리기를 막지 않는다.
    """
    if not isinstance(properties, dict):
        return ""
    for definition in properties_of(db, row.type_id):
        if definition.key not in properties:
            continue
        raw = properties[definition.key]
        items = raw if definition.multi and isinstance(raw, list) else [raw]
        try:
            for item in items:
                if item is not None and item != "":
                    check_value(definition, item)
        except InvalidValue as caught:
            return caught.message
    return ""


def _restore(row: ObjectInstance, key: str, value: Any) -> None:
    """`audit_state` 의 칸 하나를 되돌린다 — 그 표의 칸 이름과 같다."""
    if key == "owner_workspace_id":
        row.owner_workspace_id = uuid.UUID(str(value)) if value else None
        return
    if key == "properties":
        row.properties = dict(value or {})
        return
    if key in ("valid_from_year", "valid_to_year"):
        setattr(row, key, int(value) if value not in (None, "") else None)
        return
    if key == "key":
        # 식별자가 없던 객체는 빈 글자가 아니라 **없음(NULL)** 으로 — 빈 글자는 식별자 「」 가
        # 있는 것으로 읽혀, 그렇게 되돌린 객체끼리 같은 식별자가 됐다(SP ADR 0123 E2 의 한 줄).
        restored = _key_of(value)
        if row.key and restored and row.key != restored:
            # **식별자 이력도 되돌린다** — 판이 쓴 식별자(K1)를 이력에 붙이고 되돌릴
            # 식별자(K0)는 뺀다(이력 되돌리기와 같다). 식별자만 쓰던 때는 이력에 K1 이 없어,
            # 내보내기 · 코어 API 가 「K1 이 K0 로 바뀌었다」 를 못 알렸다 — K1 을 받아 간
            # 쌍둥이 · 코어 구독은 K0 를 처음 보는 것으로 여겨 같은 객체를 하나 더
            # 만들었다(SP ADR 0123 E4). 식별자를 없애는 되돌림은 붙이지 않는다 — 옛 식별자를
            # 적은 줄에는 받는 쪽이 새 식별자를 요구해(OBJECTS-90) 그 줄이 오류다.
            key_history.remember(row, row.key, restored)
        row.key = restored
        return
    if key in ("label", "description", "status"):
        setattr(row, key, value if value is not None else "")


def blockers(
    db: Session, row: ObjectInstance, doomed: set[uuid.UUID], cut: set[uuid.UUID]
) -> str:
    """이 객체를 **이 판 밖에서** 가리키는 것 — 있으면 사람이 읽는 한 줄. 원천이 무덤으로
    지울 때(`tombstones`, ADR 0090)도 같은 잣대다: 함께 지울 것(`doomed`) · 함께 끊을
    선(`cut`)은 빼고 센다.

    ⚠️ 줄마다 참조를 다 훑으면(`lifecycle.references_of`) 수만 줄에서 질의가 수만 번이다.
       여기서는 그 객체에 **아직 남아 있는 선**과 그 객체를 담은 칸만 본다 — 이 판이 만든
       선은 앞에서 이미 끊었으므로(거꾸로 읽는다), 남아 있으면 밖에서 온 것이다.
    """
    edges = [
        one
        for one in db.scalars(
            select(ObjectRelation.id).where(
                or_(
                    ObjectRelation.src_object_id == row.id,
                    ObjectRelation.dst_object_id == row.id,
                )
            )
        )
        if one not in cut
    ]
    if edges:
        return f"관계 {len(edges)}건"
    # 원 표와 잇는 선은 **양쪽을 다 본다** — 계정 → 과제처럼 원 표가 출발점이면 이 객체는
    # 도착점에 있다. 출발점만 보면 그 선이 이름 없이 남은 채로 지웠다(2026-10-08).
    links = [
        one
        for one in db.scalars(
            select(ObjectLink.id).where(
                or_(ObjectLink.src_id == row.id, ObjectLink.dst_id == row.id)
            )
        )
        if one not in cut
    ]
    if links:
        return f"관계 {len(links)}건"
    pointing = _pointing(db, row, doomed)
    if pointing:
        return f"다른 객체의 칸 {pointing}건"
    return ""


def _pointing(db: Session, row: ObjectInstance, doomed: set[uuid.UUID]) -> int:
    """이 객체를 **속성으로** 가리키는 객체 수 — 함께 지울 것은 뺀다."""
    object_type = db.get(ObjectType, row.type_id)
    if object_type is None:  # pragma: no cover
        return 0
    defs = list(
        db.scalars(
            select(PropertyDef).where(
                PropertyDef.owner_kind == "type",
                PropertyDef.data_type == "object_ref",
                # 이 타입이 구현한 인터페이스를 대상으로 둔 칸도 이것을 가리킬 수 있다.
                PropertyDef.ref_type_slug.in_(
                    interfaces.load_ends(db).reach_of(object_type.slug)
                ),
            )
        )
    )
    if not defs:
        return 0
    # 참조 색인으로(ADR 0010) — 예전에는 칸마다 가리키는 타입을 통째로 읽었다.
    found = db.scalars(
        select(ObjectRef.src_id).where(
            ObjectRef.dst_id == row.id,
            or_(
                *(
                    and_(ObjectRef.key == d.key, ObjectRef.src_type_id == d.owner_id)
                    for d in defs
                )
            ),
        )
    )
    return len({one for one in found if one not in doomed})


def _relation(
    db: Session,
    user: User,
    entry: BundleUndoEntry,
    index: int,
    ctx: _Context,
    *,
    cut: set[uuid.UUID],
    apply: bool,
) -> bulk.RowPlan:
    # 객체 줄과 같다 — 적용이면 잠그고 다시 읽어 「그 사이 바뀌었나」 를 본 뒤 쓴다(`_get`).
    edge = _get(db, ObjectRelation, entry.target_id, apply)
    if entry.action == "create":
        if edge is None:
            return bulk.RowPlan(
                row=index, action="unchanged", label=entry.label, message="이미 끊겼습니다"
            )
        refused = _edge_refusal(db, user, edge.src_object_id, edge.relation, ctx)
        if refused:
            return bulk.RowPlan(row=index, action="error", label=entry.label, message=refused)
        if apply:
            audit.record(
                db,
                action="object.relation.remove",
                actor=user,
                target_table="object_relations",
                target_id=edge.id,
                target_label=entry.label,
                changes={"reason": "묶음 한 판 되돌리기"},
                reason="묶음 한 판 되돌리기",
            )
            db.delete(edge)
            db.flush()
        return bulk.RowPlan(
            row=index,
            action="delete",
            label=entry.label,
            message="이 판이 이은 선입니다 — 끊습니다",
        )
    if entry.action == "delete":
        if edge is not None:
            return bulk.RowPlan(
                row=index,
                action="unchanged",
                label=entry.label,
                message="이미 이어져 있습니다",
            )
        gone = _missing_end(db, entry.before)
        if gone:
            return bulk.RowPlan(
                row=index,
                action="unchanged",
                label=entry.label,
                message=f"{gone} 이 지금 없어 다시 이을 수 없습니다",
            )
        src_id = uuid.UUID(str(entry.before["src"]))
        dst_id = uuid.UUID(str(entry.before["dst"]))
        slug = str(entry.before.get("relation") or "")
        # 끊은 선의 유효 기간(ADR 0039) — 이 판 전의 기록에는 없다(그때는 기간이 없었다).
        valid_from, valid_to = _period_of(entry.before)
        twin = edge_rule.find_overlap(
            db,
            src_id=src_id,
            dst_id=dst_id,
            relation=slug,
            valid_from=valid_from,
            valid_to=valid_to,
            skip=None,
        )
        if twin is not None:
            # 그 사이 **같은 선이 새 id 로** 이어졌다 — 다시 넣으면 유일 제약에 걸려 그 판
            # 전체가 영영 안 되돌려진다(2026-10-08). 바라는 상태가 이미 그렇다.
            return bulk.RowPlan(
                row=index,
                action="unchanged",
                label=entry.label,
                message="같은 선이 이미 이어져 있습니다",
            )
        kind = ctx.kinds.get(slug)
        if apply and kind is not None:
            # 셀 끝은 줄을 돌기 전에 잠갔다 — 그때 못 본 끝만 여기서(`_hold_counted`).
            _hold_counted(db, ctx, kind, src_id, dst_id)
        refused = _edge_refusal(db, user, src_id, slug, ctx) or _relink_refusal(
            db, ctx, slug, src_id, dst_id, cut, period=(valid_from, valid_to)
        )
        if refused:
            return bulk.RowPlan(row=index, action="error", label=entry.label, message=refused)
        if apply:
            made = ObjectRelation(
                id=uuid.uuid4(),
                src_object_id=src_id,
                dst_object_id=dst_id,
                relation=slug,
                properties=dict(entry.before.get("properties") or {}),
                evidence_note=str(entry.before.get("evidence_note") or ""),
                created_by_id=user.id,
                valid_from=valid_from,
                valid_to=valid_to,
                # 계보 선의 고정(ADR 0041) — 끊을 때의 기준을 그대로 되살린다(새로 박지
                # 않는다). 이 판 전의 기록 · 계보 아닌 선은 비어 트리거가 지금 값으로 박는다.
                **_pin_of(entry.before),
            )
            db.add(made)
            db.flush()
            audit.record(
                db,
                action="object.relation.add",
                actor=user,
                target_table="object_relations",
                target_id=made.id,
                target_label=entry.label,
                changes={"reason": "묶음 한 판 되돌리기"},
                reason="묶음 한 판 되돌리기",
            )
        return bulk.RowPlan(
            row=index,
            action="create",
            label=entry.label,
            message="이 판이 끊은 선입니다 — 다시 잇습니다",
        )
    if edge is None:
        return bulk.RowPlan(
            row=index, action="unchanged", label=entry.label, message="선이 이미 없습니다"
        )
    refused = _edge_refusal(db, user, edge.src_object_id, edge.relation, ctx)
    if refused:
        return bulk.RowPlan(row=index, action="error", label=entry.label, message=refused)
    current = {
        "properties": dict(edge.properties or {}),
        "evidence_note": edge.evidence_note or "",
        **bulk._period_state(edge.valid_from, edge.valid_to),
        **bulk._pin_state(edge.pinned_revision, edge.pinned_at),
    }
    stale = _stale(current, entry.after)
    if stale:
        return bulk.RowPlan(
            row=index,
            action="unchanged",
            label=entry.label,
            message=f"그 뒤에 {', '.join(stale)} 이(가) 바뀌어 안 되돌립니다",
        )
    # 기간도 되돌린다(ADR 0039) — 이 판이 기간을 고쳤으면 그 앞 기간으로. 그 사이 같은 선이
    # 그 기간에 이어졌으면 겹치므로 안 되돌린다.
    restore = (
        _period_of(entry.before)
        if "valid_from" in entry.before or "valid_to" in entry.before
        else (edge.valid_from, edge.valid_to)
    )
    if restore != (edge.valid_from, edge.valid_to) and edge_rule.find_overlap(
        db,
        src_id=edge.src_object_id,
        dst_id=edge.dst_object_id,
        relation=edge.relation,
        valid_from=restore[0],
        valid_to=restore[1],
        skip=edge.id,
    ):
        return bulk.RowPlan(
            row=index,
            action="error",
            label=entry.label,
            message="그 사이 같은 관계가 되돌릴 기간에 이어져 기간을 되돌리지 못합니다",
        )
    if apply:
        edge.properties = dict(entry.before.get("properties") or {})
        edge.evidence_note = str(entry.before.get("evidence_note") or "")
        edge.valid_from, edge.valid_to = restore
        if "pinned_at" in entry.before:
            # 이 판이 고정을 옮겼으면(허브가 다시 고정한 선) 그 앞 고정으로.
            pin = _pin_of(entry.before)
            edge.pinned_revision, edge.pinned_at = pin["pinned_revision"], pin["pinned_at"]
        db.flush()
        audit.record(
            db,
            action="object.relation.update",
            actor=user,
            target_table="object_relations",
            target_id=edge.id,
            target_label=entry.label,
            changes={
                "properties": {"before": current["properties"], "after": edge.properties}
            },
            reason="묶음 한 판 되돌리기",
        )
    return bulk.RowPlan(
        row=index, action="update", label=entry.label, message="넣기 전 값으로 되돌립니다"
    )


def _edge_refusal(db: Session, user: User, src_id: uuid.UUID, slug: str, ctx: _Context) -> str:
    """이 선을 **지금** 잇거나 끊을 수 있나 — 출발점을 고칠 수 있어야 하고(일괄 입력과 같은
    문턱), 허브가 관리하는 관계 종류는 그 허브의 판만 되돌린다."""
    kind = ctx.kinds.get(slug)
    if kind is not None:
        try:
            managed.require_relation_editable(kind, source=ctx.run.source)
        except AppError as refused:
            return refused.message
    src = db.get(ObjectInstance, src_id)
    if src is None:
        return ""
    try:
        require_owner_edit(
            db, user, src.owner_workspace_id, what="객체", code_value=code("OBJECTS", 27)
        )
    except AppError as denied:
        return denied.message
    return ""


def _relink_refusal(
    db: Session,
    ctx: _Context,
    slug: str,
    src_id: uuid.UUID,
    dst_id: uuid.UUID,
    cut: set[uuid.UUID],
    *,
    period: tuple[date | None, date | None] = (None, None),
) -> str:
    """끊었던 선을 **다시 이으면 잇는 규칙을 깨나** — 깨면 사람이 읽는 까닭.

    화면 · 일괄 입력이 지키는 셋(`objects/relations.py`)을 그대로 본다: 관계 종류가 있고 쓰는
    중인가, 양끝이 허용 타입인가, 개수 제약 · 순환을 안 깨나. 안 보면 「한 부품의 상위는
    하나」 인 관계에 둘째 상위가 조용히 들어간다(2026-10-08).

    **이 되돌리기가 끊을 선(`cut`)은 없는 것으로 친다** — 「파일대로 맞춤」 으로 상위를 옮긴
    판은 새 선을 이은 뒤 옛 선을 끊었고, 거꾸로 읽으면 옛 선을 먼저 되살린다. 그때 새 선은
    아직 있지만 곧 끊긴다.
    """
    kind = ctx.kinds.get(slug)
    if kind is None:
        return f"관계 종류 {slug} 이(가) 지금 없어 다시 이을 수 없습니다"
    if not kind.is_active:
        return f"{kind.label}은 비활성 관계 종류라 다시 잇지 않습니다"
    src = db.get(ObjectInstance, src_id)
    dst = db.get(ObjectInstance, dst_id)
    if src is None or dst is None:  # pragma: no cover - `_missing_end` 가 먼저 본다
        return "끝점이 없어 다시 이을 수 없습니다"
    slugs = {one.id: one.slug for one in ctx.types.values()}
    try:
        rel.require_end_types_allowed(
            db, kind, slugs.get(src.type_id, ""), slugs.get(dst.type_id, ""), ctx.ends_of(db)
        )
    except AppError as refused:
        return refused.message
    if kind.cardinality in ("one_to_one", "many_to_one") and _edges_from(
        db, kind.slug, src_id, cut, side="src", period=period
    ):
        return f"{kind.label}은 하나만 맺을 수 있는데 그 사이 다른 선이 이어졌습니다"
    if kind.cardinality in ("one_to_one", "one_to_many") and _edges_from(
        db, kind.slug, dst_id, cut, side="dst", period=period
    ):
        return f"{kind.label}의 도착 쪽은 하나만 받을 수 있는데 그 사이 다른 선이 이어졌습니다"
    if kind.acyclic and _closes_cycle(db, kind.slug, src_id, dst_id, cut):
        return f"다시 이으면 {kind.label}에 순환이 생깁니다 — 그 사이 돌아오는 길이 생겼습니다"
    return ""


def _edges_from(
    db: Session,
    slug: str,
    end: uuid.UUID,
    cut: set[uuid.UUID],
    *,
    side: str,
    period: tuple[date | None, date | None] = (None, None),
) -> bool:
    """그 끝에 이 관계의 선이 **이 되돌리기가 끊을 것 말고** 있나 — 두 표(`object_relations`
    · 원 표와 잇는 `object_links`)를 다 본다(`relations.require_cardinality` 와 같다). 유효
    기간이 있으면 그 기간과 겹치는 선만(ADR 0039)."""
    edge_end = ObjectRelation.src_object_id if side == "src" else ObjectRelation.dst_object_id
    link_end = ObjectLink.src_id if side == "src" else ObjectLink.dst_id
    found = [
        *db.scalars(
            select(ObjectRelation.id).where(
                ObjectRelation.relation == slug,
                edge_end == end,
                edge_rule.overlaps(ObjectRelation, *period),
            )
        ),
        *db.scalars(select(ObjectLink.id).where(ObjectLink.relation == slug, link_end == end)),
    ]
    return any(one not in cut for one in found)


def _closes_cycle(
    db: Session, slug: str, src_id: uuid.UUID, dst_id: uuid.UUID, cut: set[uuid.UUID]
) -> bool:
    """`src → dst` 를 이으면 순환인가 — `relations.require_no_cycle` 과 같은 훑기에서 이
    되돌리기가 끊을 선만 뺀다."""
    if src_id == dst_id:
        return True
    reachable = db.execute(
        text("""
            WITH RECURSIVE walk(id) AS (
                SELECT dst_object_id FROM object_relations
                 WHERE src_object_id = :dst AND relation = :rel
                   AND NOT (id = ANY(CAST(:cut AS uuid[])))
                UNION
                SELECT r.dst_object_id FROM object_relations r
                  JOIN walk w ON r.src_object_id = w.id
                 WHERE r.relation = :rel AND NOT (r.id = ANY(CAST(:cut AS uuid[])))
            )
            SELECT 1 FROM walk WHERE id = :src LIMIT 1
        """),
        {
            "dst": str(dst_id),
            "src": str(src_id),
            "rel": slug,
            "cut": [str(one) for one in cut],
        },
    ).scalar()
    return bool(reachable)


def _missing_end(db: Session, before: dict[str, Any]) -> str:
    """양끝이 지금도 있나 — 없으면 사람이 읽는 이름."""
    for name in ("src", "dst"):
        try:
            wanted = uuid.UUID(str(before.get(name)))
        except (TypeError, ValueError):
            return "끝점"
        found = db.get(ObjectInstance, wanted)
        if found is None or found.deleted_at is not None:
            return "출발점" if name == "src" else "도착점"
    return ""


def _link(
    db: Session, user: User, entry: BundleUndoEntry, index: int, ctx: _Context, *, apply: bool
) -> bulk.RowPlan:
    link = _get(db, ObjectLink, entry.target_id, apply)
    if link is None:
        return bulk.RowPlan(
            row=index, action="unchanged", label=entry.label, message="이미 끊겼습니다"
        )
    # 원 표 쪽 끝은 행이 없다 — `objects` 에 있는 끝의 부서로 본다(일괄 입력은 출발점이다).
    end = link.src_id if db.get(ObjectInstance, link.src_id) is not None else link.dst_id
    refused = _edge_refusal(db, user, end, link.relation, ctx)
    if refused:
        return bulk.RowPlan(row=index, action="error", label=entry.label, message=refused)
    if apply:
        db.delete(link)
        db.flush()
    return bulk.RowPlan(
        row=index,
        action="delete",
        label=entry.label,
        message="이 판이 이은 선입니다 — 끊습니다",
    )


def _alias(
    db: Session,
    user: User,
    entry: BundleUndoEntry,
    index: int,
    types: dict[uuid.UUID, ObjectType],
    ctx: _Context,
    *,
    apply: bool,
) -> bulk.RowPlan:
    row = _get(db, ObjectInstance, entry.target_id, apply)
    if row is None or row.deleted_at is not None:
        return bulk.RowPlan(
            row=index, action="unchanged", label=entry.label, message="객체가 이미 없습니다"
        )
    object_type = types.get(row.type_id)
    if object_type is None:  # pragma: no cover
        return bulk.RowPlan(
            row=index, action="error", label=entry.label, message="타입이 없어졌습니다"
        )
    refused = _refusal(db, user, row, object_type, ctx)
    if refused:
        return bulk.RowPlan(row=index, action="error", label=entry.label, message=refused)
    kept_key = entry.before.get("key")
    if kept_key and ctx.keys.get(row.id, row.key) != kept_key:
        # 옛 식별자를 남긴 별칭(일괄 입력의 `keep_old_key`)은 **식별자가 그 값으로 돌아갔을
        # 때만** 뺀다 — 식별자 줄이 안 되돌아갔으면(그 사이 바뀜) 객체는 아직 새 식별자이고,
        # 이 별칭이 옛 번호로 적힌 문서 · 사람의 기억을 잇는다. 같은 객체의 식별자 줄은 이
        # 줄보다 뒤에 적혀 먼저 되돌려진다(거꾸로 읽는다, SP ADR 0123 E4).
        return bulk.RowPlan(
            row=index,
            action="unchanged",
            label=entry.label,
            message=(
                f"식별자가 {kept_key} 로 되돌아가지 않아 옛 식별자를 남긴 별칭은 그대로 둡니다"
            ),
        )
    now = aliases.human_of(db, [row.id]).get(row.id, [])
    # **묶음으로 견준다** — 표의 차례(붙인 시각)와 파일의 차례가 다를 수 있다. 순서로 보면
    # 바뀐 것이 없는데도 「그 뒤에 바뀌었다」 가 되어 되돌리기가 늘 건너뛴다.
    if _names(now) != _names(entry.after.get("aliases") or []):
        return bulk.RowPlan(
            row=index,
            action="unchanged",
            label=entry.label,
            message="그 뒤에 별칭이 바뀌어 안 되돌립니다",
        )
    wanted = aliases.load(list(entry.before.get("aliases") or []))
    # **그 사이 다른 객체가 쓰게 된 별칭은 제외하고 되돌린다** — 판이 뺀 별칭을 그 뒤 검토함 ·
    # 다른 묶음이 다른 객체에 붙였으면, 되살리면 같은 별칭이 둘이 된다(타입 안에서 하나뿐).
    # 예전에는 계획이 그것을 안 보고 적용이 OBJECTS-80 으로 작업 전체를 실패시켜, 그 별칭을
    # 손으로 떼기 전에는 판을 영영 못 되돌렸다(SP ADR 0123 E8). 임자는 말하지 않는다 — 보는
    # 사람이 못 보는 객체일 수 있다.
    taken = _held_elsewhere(db, row, object_type, [one.value for one in wanted])
    held = ""
    if taken:
        skip = {compare_key(one) for one in taken}
        wanted = [one for one in wanted if compare_key(one.value) not in skip]
        held = f"그 사이 다른 객체가 사용하는 별칭 {len(taken)}개({_quoted(taken)})"
        if _names([one.value for one in wanted]) == _names(now):
            return bulk.RowPlan(
                row=index,
                action="unchanged",
                label=entry.label,
                message=f"되돌릴 것이 {held}뿐이라 그대로 둡니다",
            )
    if apply:
        try:
            # 겹침 오류는 보는 사람이 그 임자를 볼 수 있을 때만 이름으로 말한다(`viewer`).
            aliases.set_human(db, row, object_type, wanted, mode="replace", viewer=user)
        except AppError as caught:
            # 미리 본 뒤의 틈에 다른 객체가 가져갔다 — 작업 전체가 아니라 이 줄의 오류다
            # (세이브포인트가 앞 줄까지 거둔다). 별칭을 쓰기 전에 거절하므로 반쯤 쓴 것은 없다.
            return bulk.RowPlan(
                row=index, action="error", label=entry.label, message=caught.message
            )
        db.flush()
    return bulk.RowPlan(
        row=index,
        action="update",
        label=entry.label,
        message=(
            f"넣기 전 별칭으로 되돌립니다 — {held}는 제외합니다"
            if held
            else "넣기 전 별칭으로 되돌립니다"
        ),
    )


def _held_elsewhere(
    db: Session, row: ObjectInstance, object_type: ObjectType, values: list[str]
) -> list[str]:
    """되살릴 별칭 가운데 **지금 다른 객체가 쓰는 것** — 적은 차례대로. 겹침은 타입 전체에서
    본다(`aliases.require_free` 와 같은 `taken_by`)."""
    holders = aliases.taken_by(db, object_type, aliases.HUMAN, values)
    return [one for one in values if holders.get(compare_key(one)) not in (None, row.id)]


def _quoted(values: list[str], *, limit: int = 3) -> str:
    """「A」 · 「B」 · 「C」 외 n개 — 줄 하나에 실을 만큼만."""
    shown = " · ".join(f"「{one}」" for one in values[:limit])
    return f"{shown} 외 {len(values) - limit}개" if len(values) > limit else shown


def _names(values: list[Any]) -> set[str]:
    """별칭 값의 비교키 묶음 — 글자만 온 것도, `dump` 모양도 받는다."""
    out: set[str] = set()
    for one in values:
        text = one if isinstance(one, str) else str((one or {}).get("value") or "")
        if text.strip():
            out.add(compare_key(text))
    return out
