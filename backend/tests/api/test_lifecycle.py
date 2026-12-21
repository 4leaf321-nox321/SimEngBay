"""지우기와 합치기.

**누르기 전에 무엇이 걸렸는지 말하나, 고른 대로 하나, 옛 링크가 새 것으로 가나.**
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.modules.objects.models import ObjectInstance, ObjectLink
from app.modules.workspaces.models import Workspace
from tests.api.conftest import Signed
from tests.api.test_ontology import (
    _link,
    _make_object,
    _make_property,
    _make_relation,
    _make_type,
)


def _world(client: TestClient, admin: Signed) -> dict[str, Any]:
    """공급사 ACME 를 부품 둘이 속성으로 가리키고, 관계 하나가 걸려 있다."""
    vendor = _make_type(client, admin, label="공급사", key_policy="optional")
    part = _make_type(client, admin, label="부품", key_policy="required")
    _make_property(
        client,
        admin,
        part,
        key="vendor",
        label="공급사",
        data_type="object_ref",
        ref_type_slug=vendor,
    )
    _make_property(
        client,
        admin,
        part,
        key="vendors",
        label="공급사들",
        data_type="object_ref",
        ref_type_slug=vendor,
        multi=True,
    )
    kind = _make_relation(
        client,
        admin,
        "supplied_by",
        label="공급받음",
        src_type_slugs=[part],
        dst_type_slugs=[vendor],
    )
    acme = _make_object(client, admin, vendor, label="ACME")
    other = _make_object(client, admin, vendor, label="OTHER")
    bolt = _make_object(
        client, admin, part, key="P-1", label="볼트", properties={"vendor": acme["id"]}
    )
    nut = _make_object(
        client,
        admin,
        part,
        key="P-2",
        label="너트",
        properties={"vendors": [acme["id"], other["id"]]},
    )
    assert _link(client, admin, part, bolt["id"], kind, acme["id"]).status_code == 201
    return {
        "vendor": vendor,
        "part": part,
        "kind": kind,
        "acme": acme,
        "other": other,
        "bolt": bolt,
        "nut": nut,
    }


def test_지우기_전에_가리키는_것을_말한다(client: TestClient, admin: Signed) -> None:
    w = _world(client, admin)
    refs = client.get(
        f"/api/objects/{w['vendor']}/{w['acme']['id']}/references", headers=admin.headers
    ).json()
    assert refs["total"] == 3
    assert {(one["label"], one["property_label"]) for one in refs["property_refs"]} == {
        ("볼트", "공급사"),
        ("너트", "공급사들"),
    }
    assert [one["other_label"] for one in refs["relations"]] == ["볼트"]


def test_기본은_막고_무엇이_걸렸는지_말한다(client: TestClient, admin: Signed) -> None:
    w = _world(client, admin)
    response = client.delete(
        f"/api/objects/{w['vendor']}/{w['acme']['id']}", headers=admin.headers
    )
    assert response.status_code == 409
    body = response.json()["error"]
    assert body["details"] == {"property_refs": 2, "relations": 1}
    # 안 지워졌다.
    assert (
        client.get(
            f"/api/objects/{w['vendor']}/{w['acme']['id']}", headers=admin.headers
        ).status_code
        == 200
    )
    # 걸린 것이 없는 것은 그냥 지워진다.
    lonely = _make_object(client, admin, w["vendor"], label="아무도 안 가리킴")
    assert (
        client.delete(
            f"/api/objects/{w['vendor']}/{lonely['id']}", headers=admin.headers
        ).status_code
        == 204
    )


def test_비우고_지우면_가리키던_칸이_비고_기록이_남는다(
    client: TestClient, admin: Signed
) -> None:
    w = _world(client, admin)
    response = client.delete(
        f"/api/objects/{w['vendor']}/{w['acme']['id']}",
        params={"mode": "detach"},
        headers=admin.headers,
    )
    assert response.status_code == 204
    bolt = client.get(
        f"/api/objects/{w['part']}/{w['bolt']['id']}", headers=admin.headers
    ).json()
    assert "vendor" not in bolt["object"]["properties"]
    assert bolt["related"] == []
    nut = client.get(
        f"/api/objects/{w['part']}/{w['nut']['id']}", headers=admin.headers
    ).json()
    # 다중값은 그 하나만 빠진다.
    assert nut["object"]["properties"]["vendors"] == [w["other"]["id"]]
    # 가리키던 객체마다 「왜 이 칸이 비었지」 의 답이 남는다.
    log = client.get(
        "/api/audit/entries",
        params={"action": "object.update", "limit": 200},
        headers=admin.headers,
    ).json()
    assert any(
        one["target_id"] == w["bolt"]["id"] and "참조를 비움" in (one.get("reason") or "")
        for one in log["items"]
    )


def test_합치면_참조와_관계가_옮겨_가고_옛_링크가_새_것으로_간다(
    client: TestClient, admin: Signed
) -> None:
    w = _world(client, admin)
    result = client.post(
        f"/api/objects/{w['vendor']}/{w['acme']['id']}/merge",
        json={"into": w["other"]["id"]},
        headers=admin.headers,
    )
    assert result.status_code == 200, result.text
    assert result.json()["property_refs"] == 2
    assert result.json()["relations_moved"] == 1

    bolt = client.get(
        f"/api/objects/{w['part']}/{w['bolt']['id']}", headers=admin.headers
    ).json()
    assert bolt["object"]["properties"]["vendor"] == w["other"]["id"]
    assert bolt["object"]["ref_labels"][w["other"]["id"]] == "OTHER"
    # 관계 줄 하나와 참조 칸(vendor) 하나 — 둘 다 이긴 쪽을 가리킨다. 참조 칸도 관련 객체다.
    assert {one["object_id"] for one in bolt["related"]} == {w["other"]["id"]}
    assert sorted(one["stored_as"] for one in bolt["related"]) == ["field", "relation"]
    nut = client.get(
        f"/api/objects/{w['part']}/{w['nut']['id']}", headers=admin.headers
    ).json()
    # 다중값에 이긴 쪽이 이미 있었으니 겹치지 않고 하나.
    assert nut["object"]["properties"]["vendors"] == [w["other"]["id"]]

    # 옛 주소 — 어디로 갔는지 말한다.
    gone = client.get(f"/api/objects/{w['vendor']}/{w['acme']['id']}", headers=admin.headers)
    assert gone.status_code == 404
    assert gone.json()["error"]["details"]["merged_into"] == w["other"]["id"]
    assert (
        client.get(f"/api/objects/{w['vendor']}", headers=admin.headers).json()["total"] == 1
    )


def test_다른_타입이나_자기_자신에는_못_합친다(client: TestClient, admin: Signed) -> None:
    w = _world(client, admin)
    same = client.post(
        f"/api/objects/{w['vendor']}/{w['acme']['id']}/merge",
        json={"into": w["acme"]["id"]},
        headers=admin.headers,
    )
    assert same.status_code == 409
    cross = client.post(
        f"/api/objects/{w['vendor']}/{w['acme']['id']}/merge",
        json={"into": w["bolt"]["id"]},
        headers=admin.headers,
    )
    assert cross.status_code == 404  # 부품은 공급사 타입에서 안 보인다 — 없는 것과 같은 말


def test_지워진_것을_가리키는_참조는_지워졌다고_적힌다(
    client: TestClient, admin: Signed, db: Session
) -> None:
    """이름만 보이면 살아 있는 줄 안다.

    API 로는 이 상태를 못 만든다(막히니까) — 옛 데이터나 DB 직접 조작으로만 생긴다.
    그래서 여기서는 DB 를 직접 만진다.
    """
    vendor = _make_type(client, admin, label="공급사", key_policy="optional")
    part = _make_type(client, admin, label="부품", key_policy="required")
    _make_property(
        client,
        admin,
        part,
        key="vendor",
        label="공급사",
        data_type="object_ref",
        ref_type_slug=vendor,
    )
    acme = _make_object(client, admin, vendor, label="ACME")
    bolt = _make_object(
        client, admin, part, key="P-1", label="볼트", properties={"vendor": acme["id"]}
    )
    db.execute(
        update(ObjectInstance)
        .where(ObjectInstance.id == uuid.UUID(acme["id"]))
        .values(deleted_at=datetime.now(UTC))
    )
    db.commit()
    profile = client.get(f"/api/objects/{part}/{bolt['id']}", headers=admin.headers).json()
    assert profile["object"]["ref_labels"][acme["id"]] == "ACME (지워짐)"


@pytest.mark.usefixtures("department_scope")
def test_남의_부서가_가리키면_수만_말한다(
    client: TestClient, admin: Signed, member: Signed
) -> None:
    """안 말하면 「아무것도 안 걸렸다」 로 읽고 지운다. 무엇인지는 안 말한다."""
    vendor = _make_type(client, admin, label="공급사", key_policy="optional")
    part = _make_type(client, admin, label="부품", key_policy="required")
    _make_property(
        client,
        admin,
        part,
        key="vendor",
        label="공급사",
        data_type="object_ref",
        ref_type_slug=vendor,
    )
    slug = f"other-{_make_object.__name__[:0]}{admin.workspace[-4:]}x"
    made = client.post(
        "/api/workspaces", json={"slug": slug, "name": "남"}, headers=admin.headers
    )
    assert made.status_code == 201, made.text
    acme = _make_object(client, admin, vendor, label="ACME")  # 전역
    _make_object(
        client,
        admin,
        part,
        key="P-9",
        label="남의 부품",
        properties={"vendor": acme["id"]},
        workspace_slug=slug,
    )

    refs = client.get(
        f"/api/objects/{vendor}/{acme['id']}/references", headers=member.headers
    ).json()
    assert refs["property_refs"] == []
    assert refs["hidden_property_refs"] == 1
    assert refs["total"] == 1


def test_합칠_때도_관계_종류의_규칙을_지킨다(client: TestClient, admin: Signed) -> None:
    """many_to_one 인 관계를 옮기다 이긴 쪽에 둘이 되면 버린다 — 직접 이을 때 거절당할
    선이다."""
    part = _make_type(client, admin, label="부품", key_policy="required")
    vendor = _make_type(client, admin, label="공급사", key_policy="optional")
    kind = _make_relation(
        client,
        admin,
        "supplied_by",
        label="공급받음",
        src_type_slugs=[part],
        dst_type_slugs=[vendor],
        cardinality="many_to_one",
    )
    bolt = _make_object(client, admin, part, key="P-1", label="볼트")
    acme = _make_object(client, admin, vendor, label="ACME")
    other = _make_object(client, admin, vendor, label="OTHER")
    # 볼트 → ACME 하나. 그리고 너트 → OTHER.
    assert _link(client, admin, part, bolt["id"], kind, acme["id"]).status_code == 201
    nut = _make_object(client, admin, part, key="P-2", label="너트")
    assert _link(client, admin, part, nut["id"], kind, other["id"]).status_code == 201
    # 너트를 볼트에 합치면 볼트 → OTHER 선이 생겨야 하는데, 볼트는 이미 공급사가 하나라
    # 못 갖는다.
    result = client.post(
        f"/api/objects/{part}/{nut['id']}/merge",
        json={"into": bolt["id"]},
        headers=admin.headers,
    ).json()
    assert result["relations_moved"] == 0 and result["relations_dropped"] == 1
    profile = client.get(f"/api/objects/{part}/{bolt['id']}", headers=admin.headers).json()
    assert [one["object_label"] for one in profile["related"]] == ["ACME"]


# --- 병합이 원 표와 이은 선을 옮길 때(SP ADR 0123 N4) -----------------------------------


def _dept_link(
    client: TestClient, admin: Signed, db: Session, cardinality: str, *, from_dept: bool
) -> dict[str, Any]:
    """부품과 부서(원 표)를 잇는 관계 — 진 쪽 「옛 볼트」 가 대상 부서와 이어져 있다.

    `from_dept` 면 부서 → 부품이다. 화면은 부품에서 부서로만 잇지만, 타입을 원 표로 승격하면
    (`ontology/promotion.py`) 그 타입에서 나가던 선이 이렇게 남는다 — 그 모양으로 직접
    넣는다."""
    dept = _make_type(
        client, admin, "dept", label="부서", kind_class="system", system_source="workspace"
    )
    part = _make_type(client, admin, label="부품", key_policy="optional")
    src_types, dst_types = ([dept], [part]) if from_dept else ([part], [dept])
    kind = _make_relation(
        client,
        admin,
        "headed",
        label="대표 부품",
        cardinality=cardinality,
        src_type_slugs=src_types,
        dst_type_slugs=dst_types,
    )
    loser = _make_object(client, admin, part, label="옛 볼트")
    target = _make_object(client, admin, part, label="볼트")
    place = Workspace(slug=f"team-{uuid.uuid4().hex[:8]}", name="대상 부서")
    db.add(place)
    db.commit()
    if from_dept:
        db.add(
            ObjectLink(
                src_type=dept,
                src_id=place.id,
                dst_type=part,
                dst_id=uuid.UUID(loser["id"]),
                relation=kind,
            )
        )
        db.commit()
    else:
        made = _link(client, admin, part, loser["id"], kind, str(place.id))
        assert made.status_code == 201, made.text
    return {
        "part": part,
        "kind": kind,
        "loser": loser,
        "target": target,
        "place": str(place.id),
    }


def _dept_links(db: Session, kind: str) -> list[tuple[str, str]]:
    """그 관계의 원 표 선마다 (출발, 도착)."""
    found = [
        (str(src), str(dst))
        for src, dst in db.execute(
            select(ObjectLink.src_id, ObjectLink.dst_id).where(ObjectLink.relation == kind)
        )
    ]
    db.rollback()
    return sorted(found)


def _merge(client: TestClient, admin: Signed, w: dict[str, Any]) -> dict[str, Any]:
    merged = client.post(
        f"/api/objects/{w['part']}/{w['loser']['id']}/merge",
        json={"into": w["target"]["id"]},
        headers=admin.headers,
    )
    assert merged.status_code == 200, merged.text
    return dict(merged.json())


@pytest.mark.parametrize(
    ("cardinality", "from_dept"),
    [
        # 부서 쪽이 하나만인 종류 — 옮기는 선 자신이 부서 끝에서 세어져 버려졌다.
        ("one_to_many", False),
        ("one_to_one", False),
        ("many_to_one", True),
        ("one_to_one", True),
        # 부서 쪽이 여럿이어도 되는 종류 — 예전에도 옮겼다.
        ("many_to_one", False),
        ("many_to_many", False),
        ("one_to_many", True),
    ],
)
def test_병합은_원_표와_이은_선을_그_선_자신을_세지_않고_옮긴다(
    client: TestClient, admin: Signed, db: Session, cardinality: str, from_dept: bool
) -> None:
    """진 쪽이 부서와 이어져 있으면 그 선을 이긴 쪽으로 옮긴다. 예전에는 개수 검사가 아직 진
    쪽에 걸린 그 선 자신을 부서 끝에서 세어(원 표 선에는 `skip` 이 없었다) 부서 쪽이 하나만인
    종류(부품 → 부서 `one_to_many` · `one_to_one`, 부서 → 부품 `many_to_one` · `one_to_one`)의
    선을 다른 선이 없는데도 버렸다 — moved 0 · dropped 1. 병합은 되돌릴 수 없어 그 선은 조용히
    사라졌다."""
    w = _dept_link(client, admin, db, cardinality, from_dept=from_dept)

    body = _merge(client, admin, w)

    assert (body["relations_moved"], body["relations_dropped"]) == (1, 0), body
    wanted = (w["place"], w["target"]["id"]) if from_dept else (w["target"]["id"], w["place"])
    assert _dept_links(db, w["kind"]) == [wanted]


def test_병합은_이긴_쪽이_같은_부서와_이미_이어져_있으면_원_표_선을_버린다(
    client: TestClient, admin: Signed, db: Session
) -> None:
    """같은 선이 이긴 쪽에 이미 있으면 옮기지 않고 버린다 — 두 겹으로 남기면 복제다."""
    w = _dept_link(client, admin, db, "many_to_one", from_dept=False)
    again = _link(client, admin, w["part"], w["target"]["id"], w["kind"], w["place"])
    assert again.status_code == 201, again.text

    body = _merge(client, admin, w)

    assert (body["relations_moved"], body["relations_dropped"]) == (0, 1), body
    assert _dept_links(db, w["kind"]) == [(w["target"]["id"], w["place"])]


def test_병합은_원_표_선을_옮겨_이긴_쪽이_하나만을_어기면_버린다(
    client: TestClient, admin: Signed, db: Session
) -> None:
    """옮기는 선 자신만 빼고 센다 — 이긴 쪽이 이미 다른 부서의 대표 부품이면(`one_to_one`)
    옮기면 이긴 쪽에 둘이 되므로 여전히 버린다."""
    w = _dept_link(client, admin, db, "one_to_one", from_dept=False)
    elsewhere = Workspace(slug=f"team-{uuid.uuid4().hex[:8]}", name="다른 부서")
    db.add(elsewhere)
    db.commit()
    taken = _link(client, admin, w["part"], w["target"]["id"], w["kind"], str(elsewhere.id))
    assert taken.status_code == 201, taken.text

    body = _merge(client, admin, w)

    assert (body["relations_moved"], body["relations_dropped"]) == (0, 1), body
    assert _dept_links(db, w["kind"]) == [(w["target"]["id"], str(elsewhere.id))]
