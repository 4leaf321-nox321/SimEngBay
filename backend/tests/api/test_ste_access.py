"""STE 사용 허용(2026-12-20 사용자 결정) — **시스템 관리자가 사람마다 정하고, 모든 길이 한
곳에서 막고, 해제하면 이 서버가 받은 토큰을 거둔다**.

STE 는 위임 비밀을 쥔 쪽이 준 아무 이메일에 계정을 만들어 주고 「누가 쓰나」 를 부르는 쪽에
맡긴다 — 그래서 이 서버가 거른다. 기본은 아무도 못 쓴다(`users.ste_allowed`, 0017).

- 바꾸는 사람: 시스템 관리자만(`POST /accounts/{id}/ste`, 감사 `account.ste_changed`).
- 막는 곳: `simulations.services.require_ste` 하나 — 작업 만들기 · 재시도 · 풀 곳 바꾸기 ·
  DOE 가져오기 · 토큰(MCP)으로 온 같은 길. 워커는 솔브 직전에 다시 본다(`ste_not_allowed`).
- 거두기(R9): 해제 · 정지 · 삭제 뒤 그 사람의 **도는 STE 잡이 없어지면** STE 의
  `/api/auth/sso/revoke` 로 이 client 의 토큰만(통로 전부를 끊는 머리는 보내지 않는다).
"""

from __future__ import annotations

import io
import json
import shutil
import uuid
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.core.calculix import ste
from app.core.stages import StageContext, StageResult
from app.modules.accounts.models import User
from app.modules.audit.models import AuditEntry
from app.modules.auth import security
from app.modules.auth.models import PersonalAccessToken
from app.modules.simulations import services
from app.modules.simulations.models import Simulation
from app.shared import audit
from tests.api.conftest import Signed, allow_ste
from tests.fake_ste import CLIENT, FakeSte

STEP = b"ISO-10303-21;\nHEADER;\nENDSEC;\nDATA;\nENDSEC;\nEND-ISO-10303-21;\n"
MODAL: dict[str, Any] = {
    "recipe": "modal",
    "material": {
        "name": "SS400",
        "youngs_modulus_gpa": 200,
        "poisson_ratio": 0.3,
        "density_kg_m3": 7850,
    },
    "material_from": "spec",
    "mesh": {"element_size_mm": 5},
    "solver": "calculix",
}
ON_STE: dict[str, Any] = {**MODAL, "solve_on": "ste"}
DOE = Path(__file__).resolve().parents[1] / "fixtures" / "doe" / "브래킷_두께훑기-3f9a2177"
NOT_ALLOWED = "SIMULATIONS-0048"


@pytest.fixture(autouse=True)
def fake(db: Session, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Iterator[FakeSte]:
    made = FakeSte(secret="ste-secret")
    monkeypatch.setattr(ste, "TRANSPORT", httpx.MockTransport(made.handle))
    settings = get_settings()
    monkeypatch.setattr(settings, "jobs_inline", False)
    monkeypatch.setattr(settings, "ste_base_url", "http://ste.test/ste")
    monkeypatch.setattr(settings, "ste_sso_secret", "ste-secret")
    monkeypatch.setattr(settings, "ste_token_dir", str(tmp_path / "tokens"))
    services._probes.clear()
    services._fingerprints.clear()
    yield made
    services._probes.clear()
    services._fingerprints.clear()
    db.rollback()
    for row in db.scalars(select(Simulation).where(Simulation.status == "queued")):
        row.status = "canceled"
    db.commit()


def _user(db: Session, who: Signed) -> User:
    db.expire_all()
    found = db.scalar(select(User).where(User.email == who.email))
    assert found is not None
    return found


def _set(client: TestClient, admin: Signed, db: Session, who: Signed, allowed: bool) -> Any:
    return client.post(
        f"/api/accounts/{_user(db, who).id}/ste",
        json={"ste_allowed": allowed},
        headers=admin.headers,
    )


def _queue(
    client: TestClient,
    who: Signed,
    spec: dict[str, Any],
    headers: dict[str, str] | None = None,
) -> Any:
    return client.post(
        "/api/simulations",
        data={"spec": json.dumps(spec), "workspace_slug": who.workspace},
        files={"file": ("브래킷.step", io.BytesIO(STEP), "model/step")},
        headers=headers or who.headers,
    )


def _made(client: TestClient, db: Session, who: Signed, spec: dict[str, Any]) -> Simulation:
    response = _queue(client, who, spec)
    assert response.status_code == 201, response.text
    row = db.get(Simulation, uuid.UUID(response.json()["id"]))
    assert row is not None
    return row


def _code(response: Any) -> str:
    return str(response.json()["error"]["code"])


def _audits(db: Session, action: str, target: uuid.UUID) -> list[AuditEntry]:
    db.expire_all()
    return list(
        db.scalars(
            select(AuditEntry)
            .where(AuditEntry.action == action, AuditEntry.target_id == target)
            .order_by(AuditEntry.created_at)
        )
    )


def _mint_as_worker(db: Session, email: str) -> None:
    """워커가 솔브에서 하는 것처럼 그 사람 명의로 토큰을 받아 이 기계에 나눠 둔다."""
    config = services.ste_config(db)
    assert config is not None
    with ste.http_client(config) as http:
        session = ste.SteSession(config, email, http=http, tokens=ste.Tokens(config, http))
        assert session.call("GET", ste.ENDPOINTS["me"], what="me").status_code == 200


def _cached(tmp_path: Path) -> list[Path]:
    return sorted((tmp_path / "tokens").glob("*.json"))


class _Worker:
    """네 단계를 흉내 낸다 — 솔브 단계에서 그 사람 명의로 토큰을 받고(자식의 일) `during`
    을 부른다(그 잡이 STE 에서 도는 동안 관리자가 한 일)."""

    name = "ste-like"

    def __init__(self, db: Session, during: Callable[[], None] | None = None) -> None:
        self.db = db
        self.during = during
        self.stages: list[str] = []

    def run(self, ctx: StageContext, should_cancel: Any = None) -> StageResult:
        self.stages.append(ctx.stage)
        if ctx.stage == "solving":
            assert ctx.requester_email
            _mint_as_worker(self.db, ctx.requester_email)
            if self.during is not None:
                self.during()
        return StageResult(detail=ctx.stage)


# --- 시스템 관리자가 정한다 ------------------------------------------------------------


def test_시스템_관리자만_허용하고_바뀐_것만_감사에_남긴다(
    client: TestClient, db: Session, admin: Signed, member: Signed
) -> None:
    target = _user(db, member).id
    before = client.get("/api/accounts/summary", headers=admin.headers).json()["ste_allowed"]

    refused = client.post(
        f"/api/accounts/{target}/ste", json={"ste_allowed": True}, headers=member.headers
    )
    assert refused.status_code == 403

    granted = _set(client, admin, db, member, True)
    assert granted.status_code == 200, granted.text
    assert granted.json()["ste_allowed"] is True
    again = _set(client, admin, db, member, True)
    assert again.status_code == 200
    entries = _audits(db, audit.ACCOUNT_STE_CHANGED, target)
    assert len(entries) == 1, "바뀌지 않은 두 번째는 남기지 않는다"
    assert entries[0].changes == {"ste_allowed": {"before": False, "after": True}}
    assert entries[0].actor_id == _user(db, admin).id

    after = client.get("/api/accounts/summary", headers=admin.headers).json()["ste_allowed"]
    assert after - before == 1
    listed = client.get("/api/accounts", params={"limit": 100}, headers=admin.headers).json()
    rows = {row["email"]: row for row in listed["items"]}
    if member.email in rows:  # 시험 DB 는 함께 쓴다 — 앞 쪽에 들었을 때만
        assert rows[member.email]["ste_allowed"] is True


def test_정지된_계정은_칸이_켜져_있어도_세지_않고_지운_계정에는_허용하지_않는다(
    client: TestClient, db: Session, admin: Signed, member: Signed
) -> None:
    assert _set(client, admin, db, member, True).status_code == 200
    before = client.get("/api/accounts/summary", headers=admin.headers).json()["ste_allowed"]
    target = _user(db, member).id
    assert (
        client.post(f"/api/accounts/{target}/suspend", headers=admin.headers).status_code
        == 200
    )
    after = client.get("/api/accounts/summary", headers=admin.headers).json()["ste_allowed"]
    assert before - after == 1

    assert client.delete(f"/api/accounts/{target}", headers=admin.headers).status_code == 200
    gone = _set(client, admin, db, member, True)
    assert gone.status_code == 409
    assert _code(gone).endswith("ACCOUNTS-0013")


# --- 모든 길이 한 곳에서 막는다 --------------------------------------------------------


def test_허용되지_않은_사람의_STE_작업은_만들지_않고_토큰도_받지_않는다(
    client: TestClient, member: Signed, fake: FakeSte, monkeypatch: pytest.MonkeyPatch
) -> None:
    refused = _queue(client, member, ON_STE)
    assert refused.status_code == 403, refused.text
    assert _code(refused).endswith(NOT_ALLOWED)
    assert "시스템 관리자가 STE 사용을 허용한 사람만" in refused.json()["error"]["message"]
    assert not fake.mints, "허용이 없는 사람 명의로는 지문도 묻지 않는다(토큰을 받는다)"

    monkeypatch.setattr(get_settings(), "ste_sso_secret", "")
    unconfigured = _queue(client, member, ON_STE)
    assert unconfigured.status_code == 400, "설정이 먼저다 — 허용해도 풀 수 없다"
    assert _code(unconfigured).endswith("SIMULATIONS-0041")


def test_허용된_사람은_STE_로_건다(
    client: TestClient, db: Session, member: Signed, fake: FakeSte
) -> None:
    allow_ste(db, member)
    made = _made(client, db, member, ON_STE)
    assert made.spec["solve_on"] == "ste"


def test_해제된_사람은_그대로_다시_걸_수_없고_이_서버로는_다시_건다(
    client: TestClient, db: Session, admin: Signed, member: Signed
) -> None:
    allow_ste(db, member)
    job = _made(client, db, member, ON_STE)
    job.status = "failed"
    db.commit()
    assert _set(client, admin, db, member, False).status_code == 200

    again = client.post(f"/api/simulations/{job.id}/retry", headers=member.headers)
    assert again.status_code == 403, again.text
    assert _code(again).endswith(NOT_ALLOWED)

    local = client.post(
        f"/api/simulations/{job.id}/retry", json={"solve_on": "local"}, headers=member.headers
    )
    assert local.status_code == 200, local.text
    assert "solve_on" not in local.json()["spec"]


def test_풀_곳을_STE_로_바꿀_때는_건_사람의_허용을_본다(
    client: TestClient, db: Session, admin: Signed, member: Signed
) -> None:
    """STE 잡은 건 사람 명의로 나간다 — 남의 작업을 다시 거는 관리자가 허용돼 있어도 건
    사람이 허용되지 않았으면 막는다."""
    allow_ste(db, admin)
    job = _made(client, db, member, MODAL)
    job.status = "failed"
    db.commit()
    for who in (member, admin):
        moved = client.post(
            f"/api/simulations/{job.id}/retry", json={"solve_on": "ste"}, headers=who.headers
        )
        assert moved.status_code == 403, moved.text
        assert _code(moved).endswith(NOT_ALLOWED)


def test_DOE_가져오기와_토큰_MCP_길도_같은_곳에서_막고_하나도_만들지_않는다(
    client: TestClient,
    db: Session,
    member: Signed,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    root = tmp_path / "doe"
    folder = root / DOE.name
    shutil.copytree(DOE, folder)
    study = json.loads((folder / "study.json").read_text(encoding="utf-8"))
    study["id"] = uuid.uuid4().hex
    (folder / "study.json").write_text(json.dumps(study, ensure_ascii=False), encoding="utf-8")
    monkeypatch.setattr(get_settings(), "doe_roots", str(root))
    user = _user(db, member)
    raw, prefix, token_hash = security.new_pat()
    db.add(
        PersonalAccessToken(
            user_id=user.id,
            name=f"mcp-{uuid.uuid4().hex[:6]}",
            prefix=prefix,
            token_hash=token_hash,
            scopes=["read", "simulations:write"],
        )
    )
    db.commit()
    body = {"path": str(folder), "spec": ON_STE, "workspace_slug": member.workspace}

    for headers in (member.headers, {"Authorization": f"Bearer {raw}"}):
        refused = client.post("/api/simulations/doe/import", json=body, headers=headers)
        assert refused.status_code == 403, refused.text
        assert _code(refused).endswith(NOT_ALLOWED)
    by_token = _queue(client, member, ON_STE, headers={"Authorization": f"Bearer {raw}"})
    assert by_token.status_code == 403 and _code(by_token).endswith(NOT_ALLOWED)
    made = db.scalars(
        select(Simulation.id).where(Simulation.source_meta["study_id"].astext == study["id"])
    ).all()
    assert made == [], "반만 가져온 DOE 가 남지 않는다"

    allow_ste(db, member)
    imported = client.post("/api/simulations/doe/import", json=body, headers=member.headers)
    assert imported.status_code == 201, imported.text
    for job_id in imported.json()["created"]:
        row = db.get(Simulation, uuid.UUID(job_id))
        assert row is not None and row.spec["solve_on"] == "ste"


def test_풀_곳_고르기는_허용되지_않은_사람에게_STE_를_묻지_않는다(
    client: TestClient, db: Session, member: Signed, fake: FakeSte
) -> None:
    got = client.get("/api/simulations/solve-places", headers=member.headers)
    assert got.status_code == 200, got.text
    place = {row["place"]: row for row in got.json()}["ste"]
    assert place["allowed"] is False and place["available"] is False
    assert "관리 › 계정" in place["reason"]
    assert not fake.requests and not fake.mints, "STE 에 아무것도 묻지 않는다"

    allow_ste(db, member)
    services._probes.clear()
    place = {
        row["place"]: row
        for row in client.get("/api/simulations/solve-places", headers=member.headers).json()
    }["ste"]
    assert place["allowed"] is True and place["available"] is True


# --- 워커는 솔브 직전에 다시 본다 ------------------------------------------------------


def test_대기_중에_해제되면_솔브_직전에_멈추고_이_서버로_몰래_풀지_않는다(
    client: TestClient, db: Session, admin: Signed, member: Signed, fake: FakeSte
) -> None:
    allow_ste(db, member)
    job = _made(client, db, member, ON_STE)
    assert _set(client, admin, db, member, False).status_code == 200
    fake.mints.clear()
    worker = _Worker(db)

    services.execute(db, job, worker_id="me:1", executor=worker)

    db.expire_all()
    after = db.get(Simulation, job.id)
    assert after is not None
    assert after.status == "failed" and after.error_code == "ste_not_allowed"
    assert "solving" not in worker.stages, "솔브를 돌리지 않는다 — 이 서버에서도"
    stages = {one["name"]: one for one in after.stages}
    assert stages["solving"]["status"] == "failed"
    assert stages["extracting"]["status"] == "skipped"
    assert "몰래 풀지 않습니다" in (after.error_message or "")
    assert not fake.mints, "토큰도 받지 않는다"
    assert not [one for one in fake.requests if "/api/jobs" in one[1]], "STE 에 내지 않는다"


# --- 거두기(R9) ---------------------------------------------------------------------


def test_도는_STE_잡이_없으면_해제하는_자리에서_이_client_의_토큰만_거둔다(
    client: TestClient,
    db: Session,
    admin: Signed,
    member: Signed,
    fake: FakeSte,
    tmp_path: Path,
) -> None:
    allow_ste(db, member)
    _mint_as_worker(db, member.email)
    fake.active[(member.email, "hwax-portal")] = "portal-token"
    fake.tokens["portal-token"] = (member.email, "hwax-portal")
    assert _cached(tmp_path), "이 기계에 나눠 둔 토큰이 있다"

    assert _set(client, admin, db, member, False).status_code == 200

    assert fake.revokes == [(member.email, CLIENT, False)], "통로 전부를 끊지 않는다"
    assert (member.email, CLIENT) not in fake.active
    assert (member.email, "hwax-portal") in fake.active, "포털 토큰은 그대로"
    assert not _cached(tmp_path), "이 기계에 나눠 둔 것도 지운다"
    [entry] = _audits(db, services.STE_REVOKE, _user(db, member).id)
    assert entry.changes == {"client": CLIENT, "revoked": 1}
    assert entry.actor_id == _user(db, admin).id

    assert _set(client, admin, db, member, False).status_code == 200, "멱등"
    assert fake.revokes[-1] == (member.email, CLIENT, False)


def test_도는_STE_잡이_있으면_끝까지_두고_마지막_잡이_끝날_때_거둔다(
    client: TestClient,
    db: Session,
    admin: Signed,
    member: Signed,
    fake: FakeSte,
    tmp_path: Path,
) -> None:
    allow_ste(db, member)
    first = _made(client, db, member, ON_STE)
    other = _made(client, db, member, ON_STE)
    # 다른 워커에서 도는 STE 잡 — 솔브 단계가 돌고 있다.
    other.status = "solving"
    other.stages = [
        {**one, "status": "running"} if one["name"] == "solving" else one
        for one in services._initial_stages()
    ]
    db.commit()
    seen: list[list[tuple[str, str, bool]]] = []

    def revoke_while_running() -> None:
        assert _set(client, admin, db, member, False).status_code == 200
        seen.append(list(fake.revokes))

    services.execute(db, first, worker_id="me:1", executor=_Worker(db, revoke_while_running))

    assert seen == [[]], "도는 동안은 거두지 않는다"
    db.expire_all()
    done = db.get(Simulation, first.id)
    assert done is not None and done.status == "done", "이미 도는 잡은 끝까지"
    assert fake.revokes == [], "다른 STE 잡이 아직 돈다"
    assert _cached(tmp_path)

    finished = db.get(Simulation, other.id)
    assert finished is not None
    finished.status = "done"
    finished.stages = [
        {**one, "status": "done"} if one["name"] == "solving" else one
        for one in finished.stages
    ]
    db.commit()
    assert services.settle_ste_access(db, _user(db, member).id) == "revoked"
    assert fake.revokes == [(member.email, CLIENT, False)]
    assert not _cached(tmp_path)


def test_한_잡뿐이면_그_잡이_끝날_때_거두고_다시_허용하면_거두지_않는다(
    client: TestClient,
    db: Session,
    admin: Signed,
    member: Signed,
    fake: FakeSte,
) -> None:
    allow_ste(db, member)
    job = _made(client, db, member, ON_STE)

    def revoke_while_running() -> None:
        assert _set(client, admin, db, member, False).status_code == 200
        assert fake.revokes == []

    services.execute(db, job, worker_id="me:1", executor=_Worker(db, revoke_while_running))
    assert fake.revokes == [(member.email, CLIENT, False)], "마지막 잡이 끝났다"
    [entry] = _audits(db, services.STE_REVOKE, _user(db, member).id)
    assert entry.actor_id is None and (entry.changes or {})["revoked"] == 1

    fake.revokes.clear()
    allow_ste(db, member)
    job = _made(client, db, member, ON_STE)

    def revoke_and_restore() -> None:
        assert _set(client, admin, db, member, False).status_code == 200
        assert _set(client, admin, db, member, True).status_code == 200

    services.execute(db, job, worker_id="me:1", executor=_Worker(db, revoke_and_restore))
    assert fake.revokes == [], "끝나기 전에 다시 허용했다"


@pytest.mark.parametrize("how", ["suspend", "delete"])
def test_정지_삭제도_토큰을_거둔다(
    client: TestClient,
    db: Session,
    admin: Signed,
    member: Signed,
    fake: FakeSte,
    tmp_path: Path,
    how: str,
) -> None:
    allow_ste(db, member)
    _mint_as_worker(db, member.email)
    target = _user(db, member).id
    if how == "suspend":
        done = client.post(f"/api/accounts/{target}/suspend", headers=admin.headers)
    else:
        done = client.delete(f"/api/accounts/{target}", headers=admin.headers)
    assert done.status_code == 200, done.text
    assert fake.revokes == [(member.email, CLIENT, False)]
    assert not _cached(tmp_path)


def test_STE_가_안_닿아도_관리자의_해제는_막지_않고_감사에_까닭을_남긴다(
    client: TestClient,
    db: Session,
    admin: Signed,
    member: Signed,
    fake: FakeSte,
    tmp_path: Path,
) -> None:
    allow_ste(db, member)
    _mint_as_worker(db, member.email)
    fake.fault("revoke", 503)

    done = _set(client, admin, db, member, False)
    assert done.status_code == 200, done.text
    assert done.json()["ste_allowed"] is False
    assert not _cached(tmp_path), "STE 가 안 닿아도 이 기계는 그 토큰을 더 쓰지 않는다"
    [entry] = _audits(db, services.STE_REVOKE, _user(db, member).id)
    assert "503" in str((entry.changes or {}).get("error"))

    # 다시 해제하면 다시 해 본다(멱등) — 이번에는 닿는다.
    assert _set(client, admin, db, member, False).status_code == 200
    assert fake.revokes == [(member.email, CLIENT, False)]


def test_솔브_직전에_거절한_잡이_여럿이어도_감사를_쌓지_않는다(
    client: TestClient, db: Session, admin: Signed, member: Signed, fake: FakeSte
) -> None:
    """DOE 의 점마다 솔브 직전에 거절된다 — 거둘 것이 없으면 감사에 같은 줄을 쌓지 않는다."""
    allow_ste(db, member)
    jobs = [_made(client, db, member, ON_STE) for _ in range(3)]
    assert _set(client, admin, db, member, False).status_code == 200
    target = _user(db, member).id
    assert len(_audits(db, services.STE_REVOKE, target)) == 1, "관리자가 한 것"

    for job in jobs:
        services.execute(db, job, worker_id="me:1", executor=_Worker(db))
    assert len(_audits(db, services.STE_REVOKE, target)) == 1
