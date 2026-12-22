"""부서 삭제 확인이 **지우면 잃는 것 · DB 가 막는 것을 빠짐없이** 보인다(SP ADR 0123 G6 · F11).

SP 5ebbc1e 의 시험을 CompCore fe6ac3b 처럼 옮겼다 — 저장한 분석 · 남긴 결과 · 데이터 규칙 ·
디지털 트윈 표는 이 플랫폼에 없다. **실측(`simulation_measurements`)은 SimEngBay 몫**이다.

- **홈의 지표 · 부서와 함께 쓰는 저장된 뷰**는 외래키가 CASCADE 라 DB 가 막지 않고 부서와 함께
  지운다. 등록이 없던 때 확인 창은 「지워도 잃는 자료가 없습니다」 를 말했고 그것들이 말없이
  사라졌다. 이제 막는 참조로 서고, 자료 이동으로 넘긴 뒤에 지운다.
- **데이터 소스**는 외래키가 RESTRICT 라 DB 가 거부한다 — 등록이 없던 때 확인 창은 괜찮다고
  하고 삭제는 500 이었다(첫 동기화 전 · 자료 이동에서 데이터 소스만 빼고 옮긴 부서).
- **실측**은 외래키가 RESTRICT 다 — 작업만 자료 이동으로 넘긴 부서는 실측에 붙들려, 확인 창은
  괜찮다고 하고 삭제는 500 이었다. 이제 막는 줄로 서고 자료 이동의 「실측」 으로 넘긴다.
- 등록이 빠진 표가 또 생겨도 **500 이 아니라 409** 다 — 아무것도 지우지 않고 어느 표가
  막았는지 말한다.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app.database import Base
from app.modules.accounts.models import User
from app.modules.audit.models import AuditEntry
from app.modules.datasources.models import DataSource
from app.modules.metrics.models import HomeMetric, MetricDef
from app.modules.objects.models import SavedView
from app.modules.ontology.models import ObjectType
from app.modules.simulations.models import SimulationMeasurement
from app.modules.workspaces.models import Workspace
from app.shared import extensions
from app.shared.errors import code
from tests.api.conftest import Signed
from tests.api.test_ontology import _make_type
from tests.api.test_workspace_reassign_job import _space, reassign


def _references(client: TestClient, admin: Signed, slug: str) -> dict[str, dict[str, Any]]:
    got = client.get(f"/api/workspaces/{slug}/references", headers=admin.headers)
    assert got.status_code == 200, got.text
    return {one["table"]: one for one in got.json() if one["count"]}


def _lines(rows: dict[str, dict[str, Any]]) -> dict[str, tuple[str, int, bool]]:
    return {
        table: (one["label"], one["count"], one["blocks_delete"])
        for table, one in rows.items()
    }


def _type_id(client: TestClient, admin: Signed, db: Session, label: str) -> uuid.UUID:
    slug = _make_type(client, admin, label=label, key_policy="optional")
    found = db.scalar(select(ObjectType.id).where(ObjectType.slug == slug))
    assert found is not None
    return found


@pytest.fixture
def planning(client: TestClient, admin: Signed, db: Session) -> Iterator[dict[str, Any]]:
    """경영기획팀 — 자기 객체 없이 지표만 보는 부서. 홈의 지표 하나, 저장된 뷰 하나.

    지표는 **비활성**으로 둔다 — 시험 DB 를 함께 쓰는 다른 시험의 계산에 끼지 않게. 끝나면
    지표 · 뷰를 지운다(홈의 지표는 CASCADE 로 함께)."""
    space = _space(client, admin, db, "경영기획팀")
    type_id = _type_id(client, admin, db, "월 판매")
    me = db.scalars(select(User).where(User.email == admin.email)).one()
    metric = MetricDef(
        slug=f"plan_{uuid.uuid4().hex[:8]}",
        label="월 인입률",
        source_type_id=type_id,
        is_active=False,
    )
    db.add(metric)
    db.flush()
    db.add(
        HomeMetric(
            workspace_id=space.id, metric_id=metric.id, home_order=1, created_by_id=me.id
        )
    )
    view = SavedView(
        type_id=type_id,
        name="영남 공급사",
        owner_user_id=me.id,
        workspace_id=space.id,
        query={},
    )
    db.add(view)
    db.commit()
    yield {"space": space, "view": view.id, "metric": metric.id}
    db.rollback()
    db.execute(delete(SavedView).where(SavedView.id == view.id))
    db.execute(delete(MetricDef).where(MetricDef.id == metric.id))
    db.commit()


def test_홈의_지표와_함께_쓰는_저장된_뷰가_부서_삭제를_막는다(
    client: TestClient, admin: Signed, db: Session, planning: dict[str, Any]
) -> None:
    """확인 창이 「멤버 1건」(막지 않음)만 보이던 부서 — 실제로는 홈의 지표와 저장된 뷰가 함께
    사라졌다. 이제 둘이 막는 참조로 서고, 자료 이동으로 넘기면 비어 지울 수 있다(넘긴 것은
    남는다)."""
    space: Workspace = planning["space"]
    assert _lines(_references(client, admin, space.slug)) == {
        "workspace_members": ("멤버", 1, False),
        "home_metrics": ("홈의 지표", 1, True),
        "saved_views": ("저장된 뷰", 1, True),
    }

    refused = client.delete(f"/api/workspaces/{space.slug}", headers=admin.headers)
    assert refused.status_code == 409, refused.text
    error = refused.json()["error"]
    assert error["code"] == code("WORKSPACES", 6)
    for told in ("홈의 지표 1건", "저장된 뷰 1건"):
        assert told in error["message"], error["message"]
    db.expire_all()
    assert db.get(Workspace, space.id) is not None

    # 자료 이동으로 넘기면 목록이 비고, 그때 지운다 — 뷰 · 홈의 지표는 받은 부서에 남는다.
    target = _space(client, admin, db, "전략팀")
    done = reassign(
        client, admin, space.slug, target.slug, ["members", "saved_views", "home_metrics"]
    )
    assert done["moved"] == {"members": 1, "saved_views": 1, "home_metrics": 1}
    assert _references(client, admin, space.slug) == {}
    removed = client.delete(f"/api/workspaces/{space.slug}", headers=admin.headers)
    assert removed.status_code == 204, removed.text
    db.expire_all()
    view = db.get(SavedView, planning["view"])
    assert view is not None and view.workspace_id == target.id
    pin = db.scalar(select(HomeMetric).where(HomeMetric.metric_id == planning["metric"]))
    assert pin is not None and pin.workspace_id == target.id


@pytest.fixture
def qa_space(client: TestClient, admin: Signed, db: Session) -> Iterator[dict[str, Any]]:
    """잘못 만든 부서 qa-tmp 에 데이터 소스 하나 — 아직 동기화 전이라 객체가 없다. 정기 실행에
    끼지 않게 비활성으로 두고, 끝나면 남아 있으면 지운다."""
    space = _space(client, admin, db, "QA 임시")
    source = DataSource(
        slug=f"qa_{uuid.uuid4().hex[:8]}",
        name="QA 임시 소스",
        entity_set="Rows",
        type_id=_type_id(client, admin, db, "QA 기록"),
        workspace_id=space.id,
        mapping={},
        is_active=False,
    )
    db.add(source)
    db.commit()
    yield {"space": space, "source": source.slug}
    db.rollback()
    db.execute(delete(DataSource).where(DataSource.slug == source.slug))
    db.commit()


def test_데이터_소스가_있는_부서는_삭제_확인에_뜨고_서버도_409_로_막는다(
    client: TestClient, admin: Signed, db: Session, qa_space: dict[str, Any]
) -> None:
    """확인 창은 「지워도 잃는 자료가 없습니다」 를 말하고 삭제는 500 이던 부서 — 이제 확인
    창에 「데이터 소스 1건」 이 막는 줄로 서고, 삭제는 그 까닭을 단 409 다."""
    space: Workspace = qa_space["space"]
    rows = _references(client, admin, space.slug)
    assert _lines(rows)["data_sources"] == ("데이터 소스", 1, True)

    refused = client.delete(f"/api/workspaces/{space.slug}", headers=admin.headers)
    assert refused.status_code == 409, refused.text
    error = refused.json()["error"]
    assert error["code"] == code("WORKSPACES", 6)
    assert "데이터 소스 1건" in error["message"], error["message"]

    # 정리하면 지울 수 있다 — 남은 것은 막지 않는 멤버뿐이다.
    gone = client.delete(f"/api/datasources/{qa_space['source']}", headers=admin.headers)
    assert gone.status_code == 204, gone.text
    assert _lines(_references(client, admin, space.slug)) == {
        "workspace_members": ("멤버", 1, False)
    }
    removed = client.delete(f"/api/workspaces/{space.slug}", headers=admin.headers)
    assert removed.status_code == 204, removed.text


def test_자료_이동으로_비지_않는_줄은_정리하는_길을_함께_준다(
    client: TestClient, admin: Signed, qa_space: dict[str, Any]
) -> None:
    """확인 창은 늘 「자료 이동으로 넘기면 이 목록이 비고, 그때 지울 수 있습니다」 라고 했는데
    하위 부서 · 관계 · 참조 칸(`test_system_types.py`)은 자료 이동이 옮기지 않는다 — 안내대로
    자료 이동을 마쳐도 삭제는 다시 409 였다(SP ADR 0123 N10). 그런 줄은 정리하는 길(`how`)을
    함께 주고, 자료 이동으로 비는 줄(데이터 소스)은 비워 둔다."""
    space: Workspace = qa_space["space"]
    child = client.post(
        "/api/workspaces",
        json={
            "slug": f"ws-{uuid.uuid4().hex[:8]}",
            "name": "QA 임시 하위",
            "parent_slug": space.slug,
        },
        headers=admin.headers,
    )
    assert child.status_code == 201, child.text
    try:
        rows = _references(client, admin, space.slug)
        assert _lines(rows)["workspaces"] == ("하위 부서", 1, True)
        assert "하위 부서를 다른 상위 부서로 옮기거나" in rows["workspaces"]["how"], rows
        assert rows["data_sources"]["how"] == "", rows["data_sources"]
        assert rows["workspace_members"]["how"] == "", rows["workspace_members"]
    finally:
        gone = client.delete(f"/api/workspaces/{child.json()['slug']}", headers=admin.headers)
        assert gone.status_code == 204, gone.text


def test_부서를_가리키는_외래키는_모두_삭제_확인에_선다(
    client: TestClient, db: Session
) -> None:
    """등록은 표마다 사람이 하는 일이라 빠진다 — 데이터 소스(RESTRICT → 500)와 홈의 지표 ·
    저장된 뷰(CASCADE → 말없이 사라짐)가 그랬다. 부서를 가리키는 외래키 중 부서와 함께
    지워지거나 삭제를 막는 것(SET NULL 이 아닌 것)은 삭제 확인의 어느 줄로든 서야 한다. 새
    표가 빠지면 여기서 떨어진다."""
    del client  # 앱을 띄워야 등록이 찬다(`main._register_extensions`).
    pointing = {
        foreign.parent.table.name
        for table in Base.metadata.tables.values()
        for foreign in table.foreign_keys
        if foreign.column.table.name == "workspaces"
        and (foreign.ondelete or "NO ACTION").upper() != "SET NULL"
    }
    listed = {
        one.table for provider in extensions._references for one in provider(db, uuid.uuid4())
    }
    # 부서 모듈 자신이 세는 것(`workspaces.services.references`) — 멤버 · 하위 부서.
    own = {"workspace_members", "workspaces"}
    assert pointing - own - listed == set()


def test_등록이_빠진_표가_막아도_500_이_아니라_409_이고_아무것도_지우지_않는다(
    client: TestClient,
    admin: Signed,
    db: Session,
    qa_space: dict[str, Any],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """등록은 표마다 사람이 하는 일이라 또 빠질 수 있다. 데이터 소스의 등록을 빼 그때를 흉내
    내면 — 확인 창은 막는 것이 없다고 하지만, 삭제는 DB 의 거절을 409 로 바꿔 어느 표가
    막았는지 말하고 부서 · 소스 · 감사 기록은 그대로다(예전에는 500 「서버 오류」)."""
    space: Workspace = qa_space["space"]
    monkeypatch.setattr(
        extensions,
        "_references",
        [
            one
            for one in extensions._references
            if getattr(one, "__module__", "") != "app.modules.datasources.services"
        ],
    )
    assert "data_sources" not in _references(client, admin, space.slug)

    refused = client.delete(f"/api/workspaces/{space.slug}", headers=admin.headers)
    assert refused.status_code == 409, refused.text
    error = refused.json()["error"]
    assert error["code"] == code("WORKSPACES", 18)
    assert error["details"]["table"] == "data_sources"
    assert (
        "data_sources" in error["message"]
        and "아무것도 삭제하지 않았습니다" in error["message"]
    )

    db.expire_all()
    assert db.get(Workspace, space.id) is not None
    assert db.scalar(select(DataSource.id).where(DataSource.slug == qa_space["source"]))
    assert not list(
        db.scalars(
            select(AuditEntry).where(
                AuditEntry.action == "workspace.deleted", AuditEntry.target_id == space.id
            )
        )
    )


@pytest.fixture
def measured_space(client: TestClient, admin: Signed, db: Session) -> Iterator[dict[str, Any]]:
    """시험실 — 스터디에 붙인 실측 하나(지운 것)만 남은 부서. 작업은 이미 자료 이동으로
    넘겼다. 실측은 지워도 행이 남는다(`deleted_at`) — 외래키는 그대로 붙든다."""
    space = _space(client, admin, db, "시험실")
    me = db.scalars(select(User).where(User.email == admin.email)).one()
    row = SimulationMeasurement(
        study_id=f"study-{uuid.uuid4().hex[:8]}",
        owner_workspace_id=space.id,
        label="1차 타격 시험",
        rows=[],
        created_by_id=me.id,
        deleted_at=func.now(),
    )
    db.add(row)
    db.commit()
    yield {"space": space, "measurement": row.id}
    db.rollback()
    db.execute(delete(SimulationMeasurement).where(SimulationMeasurement.id == row.id))
    db.commit()


def test_실측이_남은_부서는_삭제_확인에_뜨고_자료_이동으로_넘기면_지운다(
    client: TestClient, admin: Signed, db: Session, measured_space: dict[str, Any]
) -> None:
    """실측(외래키 RESTRICT)이 삭제 확인에 없던 때 — 작업만 넘긴 부서의 확인 창은 「지워도
    잃는 자료가 없습니다」 였고 삭제는 500 이었다. 이제 막는 줄로 서고(지운 실측도 센다),
    자료 이동의 「실측」 으로 넘기면 비어 지울 수 있다(실측은 받은 부서에 남는다)."""
    space: Workspace = measured_space["space"]
    assert _lines(_references(client, admin, space.slug)) == {
        "workspace_members": ("멤버", 1, False),
        "simulation_measurements": ("실측", 1, True),
    }
    refused = client.delete(f"/api/workspaces/{space.slug}", headers=admin.headers)
    assert refused.status_code == 409, refused.text
    error = refused.json()["error"]
    assert error["code"] == code("WORKSPACES", 6)
    assert "실측 1건" in error["message"], error["message"]

    target = _space(client, admin, db, "시험센터")
    kinds = {
        one["kind"]: one["count"]
        for one in client.get(
            f"/api/workspaces/{space.slug}/contents", headers=admin.headers
        ).json()
    }
    assert kinds["simulation_measurements"] == 1
    done = reassign(
        client, admin, space.slug, target.slug, ["members", "simulation_measurements"]
    )
    assert done["moved"] == {"members": 1, "simulation_measurements": 1}
    assert _references(client, admin, space.slug) == {}
    removed = client.delete(f"/api/workspaces/{space.slug}", headers=admin.headers)
    assert removed.status_code == 204, removed.text
    db.expire_all()
    moved = db.get(SimulationMeasurement, measured_space["measurement"])
    assert moved is not None and moved.owner_workspace_id == target.id
