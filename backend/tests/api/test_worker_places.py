"""워커마다 집을 풀 곳(ADR 0020) — **STE 만 집는 가벼운 워커를 따로 띄워도 줄이 맞게 도는가.**

STE 작업은 솔브 동안 워커 자리를 쥔 채 STE 잡을 기다린다(길면 8시간). 운영은 STE 만 집는
워커(`SIMULATION_PLACES=ste`)를 따로 띄우고 나머지를 `local` 로 둔다. 그러면 세 가지가 맞아야
한다 — ① 집기가 풀 곳을 거르면서 사람마다 번갈아 집는 차례 · STE 동시 한도를 그대로 지키고,
② 어느 풀 곳을 아무도 안 집으면 대기 까닭이 운영자가 할 일을 말하고, ③ 서버 화면이 워커마다
집는 풀 곳을 보인다. 비우면 지금처럼 둘 다 집는다.

시험 DB 는 스위트가 함께 쓴다 — 시험마다 대기 · 도는 작업을 치우고, 살아 있는 워커를 멈춘
것으로 두고(「아무도 없다」 에서) 출발한다.
"""

from __future__ import annotations

import io
import json
import threading
import time
import uuid
from collections.abc import Iterator
from datetime import timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.config import get_settings
from app.database import SessionLocal
from app.modules.simulations import services
from app.modules.simulations.models import RUNNING_STATUSES, Simulation, SimulationWorker
from tests.api.conftest import Signed, allow_ste

STEP = b"ISO-10303-21;\nHEADER;\nENDSEC;\nDATA;\nENDSEC;\nEND-ISO-10303-21;\n"
SPEC = {
    "recipe": "modal",
    "material": {
        "name": "SS400",
        "youngs_modulus_gpa": 200,
        "poisson_ratio": 0.3,
        "density_kg_m3": 7850,
    },
    "material_from": "spec",
    "mesh": {"element_size_mm": 5},
}


def _quiet(db: Session) -> None:
    """대기 · 도는 작업을 치우고 살아 있는 워커를 멈춘 것으로 — 남이 남긴 것이 셈에 섞이지
    않게."""
    db.rollback()
    for row in db.scalars(
        select(Simulation).where(Simulation.status.in_(("queued", *RUNNING_STATUSES)))
    ):
        row.status = "canceled"
    for worker in db.scalars(select(SimulationWorker)):
        worker.state = "stopped"
    db.commit()


@pytest.fixture
def member(member: Signed, db: Session) -> Signed:
    """이 파일의 사람은 STE 사용이 허용돼 있다(기본은 아무도 못 쓴다 — ADR 0019)."""
    return allow_ste(db, member)


@pytest.fixture
def admin(admin: Signed, db: Session) -> Signed:
    return allow_ste(db, admin)


@pytest.fixture(autouse=True)
def clean(db: Session, monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    settings = get_settings()
    monkeypatch.setattr(settings, "jobs_inline", False)
    monkeypatch.setattr(settings, "ste_base_url", "http://ste.test/ste")
    monkeypatch.setattr(settings, "ste_sso_secret", "ste-secret")
    _limits(monkeypatch)
    _quiet(db)
    yield
    _quiet(db)


def _limits(monkeypatch: pytest.MonkeyPatch, total: int = 0, per_user: int = 0) -> None:
    monkeypatch.setattr(get_settings(), "ste_solve_max_inflight", total)
    monkeypatch.setattr(get_settings(), "ste_solve_max_inflight_per_user", per_user)


def _queue(client: TestClient, who: Signed, *, on_ste: bool) -> uuid.UUID:
    spec: dict[str, Any] = {**SPEC, **({"solve_on": "ste"} if on_ste else {})}
    response = client.post(
        "/api/simulations",
        data={"spec": json.dumps(spec), "workspace_slug": who.workspace},
        files={"file": ("브래킷.step", io.BytesIO(STEP), "model/step")},
        headers=who.headers,
    )
    assert response.status_code == 201, response.text
    return uuid.UUID(response.json()["id"])


def _running(db: Session, job: uuid.UUID) -> None:
    row = db.get(Simulation, job)
    assert row is not None
    row.status = "solving"
    row.worker_id = "elsewhere:1"
    row.started_at = row.heartbeat_at = services._now()
    db.commit()


def _picked(db: Session, places: tuple[str, ...] | None) -> uuid.UUID | None:
    found = services.claim_next(db, "me:1", solvers=("calculix",), places=places)
    return found.id if found else None


def _worker(db: Session, places: list[str] | None, *, solvers: list[str] | None = None) -> str:
    """살아 있는 워커 하나 — 워커가 기동 때 적는 그대로(`beat`)."""
    worker_id = f"places-{uuid.uuid4().hex[:8]}:1"
    services.beat(
        db,
        worker_id,
        state="idle",
        executor="fake",
        solvers=["calculix"] if solvers is None else solvers,
        places=places,
        tools={"ccx": "/usr/bin/ccx", "gmsh": "/usr/bin/gmsh"},
    )
    return worker_id


def _queue_of(client: TestClient, who: Signed, job: uuid.UUID) -> dict[str, Any]:
    response = client.get(f"/api/simulations/{job}", headers=who.headers)
    assert response.status_code == 200, response.text
    queue = response.json()["queue"]
    assert queue is not None
    return dict(queue)


# --- ① 집기 ------------------------------------------------------------------------------


def test_이_서버만_집는_워커는_STE_작업을_건너뛴다(
    client: TestClient, db: Session, member: Signed
) -> None:
    ste = _queue(client, member, on_ste=True)
    local = _queue(client, member, on_ste=False)
    assert _picked(db, ("local",)) == local, "먼저 건 STE 작업을 건너뛴다"
    assert _picked(db, ("local",)) is None, "STE 작업은 남는다 — STE 를 집는 워커의 몫이다"
    row = db.get(Simulation, ste)
    assert row is not None
    db.refresh(row)
    assert row.status == "queued"


def test_STE_만_집는_워커는_이_서버_작업을_건너뛴다(
    client: TestClient, db: Session, member: Signed
) -> None:
    local = _queue(client, member, on_ste=False)
    ste = _queue(client, member, on_ste=True)
    assert _picked(db, ("ste",)) == ste, "먼저 건 이 서버 작업을 건너뛴다"
    assert _picked(db, ("ste",)) is None
    assert _picked(db, ("local",)) == local


def test_풀_곳을_비우면_둘_다_먼저_건_순서로_집는다(
    client: TestClient, db: Session, member: Signed
) -> None:
    """설정을 안 건드린 설치 · 옛 워커 — 지금과 같다."""
    first = _queue(client, member, on_ste=True)
    second = _queue(client, member, on_ste=False)
    third = _queue(client, member, on_ste=True)
    fourth = _queue(client, member, on_ste=False)
    assert _picked(db, None) == first
    assert _picked(db, None) == second
    # 둘 다 적어도 같다.
    assert _picked(db, ("local", "ste")) == third
    assert _picked(db, ("ste", "local")) == fourth


def test_풀_곳을_걸러도_사람마다_번갈아_집는다(
    client: TestClient, db: Session, member: Signed, admin: Signed
) -> None:
    """ADR 0011 — 지금 도는 작업이 적은 사람부터. 풀 곳 거르기가 그 차례를 흐트러뜨리지
    않는다."""
    _running(db, _queue(client, member, on_ste=True))
    mine = _queue(client, member, on_ste=True)
    theirs = _queue(client, admin, on_ste=True)
    _queue(client, admin, on_ste=False)  # 다른 풀 곳의 작업은 차례에 끼지 않는다
    assert _picked(db, ("ste",)) == theirs, "도는 STE 작업이 있는 사람이 뒤로 간다"
    assert _picked(db, ("ste",)) == mine


def test_모르는_풀_곳만_주면_아무것도_집지_않는다(
    client: TestClient, db: Session, member: Signed
) -> None:
    """워커는 이런 설정으로 뜨지 않지만(`check_places`) 집기도 어느 작업과도 맞추지 않는다."""
    _queue(client, member, on_ste=True)
    _queue(client, member, on_ste=False)
    assert _picked(db, ("stee",)) is None
    assert _picked(db, ()) is None
    # 모르는 이름이 섞이면 아는 이름만 본다.
    assert _picked(db, ("stee", "local")) is not None


# --- ① STE 동시 한도와 함께 --------------------------------------------------------------


def test_STE_만_집는_워커도_STE_한도를_지킨다(
    client: TestClient,
    db: Session,
    member: Signed,
    admin: Signed,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _limits(monkeypatch, total=1)
    _running(db, _queue(client, admin, on_ste=True))
    waiting = _queue(client, member, on_ste=True)
    local = _queue(client, member, on_ste=False)
    assert _picked(db, ("ste",)) is None, "한도가 찼고, 이 서버 작업은 집지 않는다"
    assert _picked(db, ("local",)) == local, "이 서버 작업은 한도와 상관없이 집힌다"
    assert _picked(db, ("ste",)) is None
    row = db.get(Simulation, waiting)
    assert row is not None
    db.refresh(row)
    assert row.status == "queued"


def test_STE_만_집는_워커도_사람별_한도를_지킨다(
    client: TestClient,
    db: Session,
    member: Signed,
    admin: Signed,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _limits(monkeypatch, per_user=1)
    _running(db, _queue(client, member, on_ste=True))
    _queue(client, member, on_ste=True)
    theirs = _queue(client, admin, on_ste=True)
    assert _picked(db, ("ste",)) == theirs
    assert _picked(db, ("ste",)) is None


def _claim_in_thread(
    places: tuple[str, ...], found: list[uuid.UUID | None]
) -> threading.Thread:
    def worker() -> None:
        session = SessionLocal()
        try:
            picked = services.claim_next(
                session,
                f"thread-{uuid.uuid4().hex[:6]}:1",
                solvers=("calculix",),
                places=places,
            )
            found.append(picked.id if picked else None)
        finally:
            session.close()

    thread = threading.Thread(target=worker)
    thread.start()
    return thread


def test_이_서버만_집는_워커는_STE_한도_잠금을_기다리지_않는다(
    client: TestClient, db: Session, member: Signed, monkeypatch: pytest.MonkeyPatch
) -> None:
    """이 서버 작업의 집기는 도는 STE 작업 수를 바꾸지 않는다 — 한도 잠금에 줄을 서면 STE
    워커들의 집기 뒤에서 매번 기다린다. STE 를 집는 워커는 그대로 한 줄로 선다."""
    _limits(monkeypatch, total=1)
    local = _queue(client, member, on_ste=False)
    ste = _queue(client, member, on_ste=True)

    holder = SessionLocal()
    holder.execute(
        text("SELECT pg_advisory_xact_lock(:key)"), {"key": services.STE_CLAIM_LOCK}
    )
    try:
        quick: list[uuid.UUID | None] = []
        _claim_in_thread(("local",), quick).join(timeout=10)
        assert quick == [local], "남이 한도 잠금을 쥐고 있어도 곧바로 집는다"

        waiting: list[uuid.UUID | None] = []
        thread = _claim_in_thread(("ste",), waiting)
        time.sleep(0.5)
        assert not waiting, "STE 를 집는 워커는 셈과 집기를 한 줄로 — 잠금을 기다린다"
    finally:
        holder.commit()
        holder.close()
    thread.join(timeout=10)
    assert waiting == [ste]


# --- ② 아무도 안 집는 풀 곳의 까닭 ----------------------------------------------------------


def test_STE_작업을_집는_워커가_없으면_대기_까닭이_운영자가_할_일을_말한다(
    client: TestClient, db: Session, member: Signed
) -> None:
    _worker(db, ["local"])
    ste = _queue(client, member, on_ste=True)
    local = _queue(client, member, on_ste=False)

    queue = _queue_of(client, member, ste)
    assert queue["held"] == services.PLACE_HELD["ste"]
    assert queue["held"].startswith("STE 작업을 집는 워커가 없습니다 — 운영자가")
    assert queue["held_by"] == "places"
    assert queue["workers_alive"] == 1, "솔버의 줄은 풀 곳을 따지지 않는다"
    assert _queue_of(client, member, local)["held"] is None

    # STE 를 집는 워커가 뜨면 까닭이 사라진다.
    _worker(db, ["ste"])
    again = _queue_of(client, member, ste)
    assert again["held"] is None and again["held_by"] is None


def test_이_서버_작업을_집는_워커가_없으면_같은_식으로_말한다(
    client: TestClient, db: Session, member: Signed
) -> None:
    _worker(db, ["ste"])
    local = _queue(client, member, on_ste=False)
    ste = _queue(client, member, on_ste=True)
    queue = _queue_of(client, member, local)
    assert queue["held"] == services.PLACE_HELD["local"]
    assert "지금 워커는 모두 STE 작업만 집습니다" in queue["held"]
    assert queue["held_by"] == "places"
    assert _queue_of(client, member, ste)["held"] is None

    # 비운 워커(둘 다)가 하나라도 있으면 그 풀 곳도 집힌다.
    _worker(db, [])
    assert _queue_of(client, member, local)["held"] is None


def test_멈춘_워커와_응답_없는_워커는_집는_워커로_세지_않는다(
    client: TestClient, db: Session, member: Signed
) -> None:
    """「살아 있음」 은 서버 화면과 같은 판정이다 — 멈춤이 아니고 마지막 신호가 2분 안."""
    _worker(db, ["local"])
    stopped = db.get(SimulationWorker, _worker(db, ["ste"]))
    lost = db.get(SimulationWorker, _worker(db, ["ste"]))
    assert stopped is not None and lost is not None
    stopped.state = "stopped"
    lost.last_seen_at = services._now() - services.WORKER_LOST_AFTER - timedelta(seconds=5)
    db.commit()

    ste = _queue(client, member, on_ste=True)
    assert _queue_of(client, member, ste)["held_by"] == "places"


def test_그_솔버를_집는_워커가_없으면_풀_곳_까닭은_말하지_않는다(
    client: TestClient, db: Session, member: Signed
) -> None:
    """솔버의 「집을 워커가 없다」(`workers_alive == 0`)가 먼저다 — 같은 일을 두 번 말하지
    않는다."""
    _worker(db, ["local"], solvers=["ansys"])
    ste = _queue(client, member, on_ste=True)
    queue = _queue_of(client, member, ste)
    assert queue["workers_alive"] == 0
    assert queue["held"] is None and queue["held_by"] is None


def test_워커를_모르는_설치는_풀_곳_까닭을_말하지_않는다(
    client: TestClient, db: Session, member: Signed, monkeypatch: pytest.MonkeyPatch
) -> None:
    """「모른다」 를 「없다」 로 말하지 않는다 — 요청 안에서 돌리는 설치 · 신호가 없는 설치."""
    _worker(db, ["local"])
    ste = _queue(client, member, on_ste=True)
    row = db.get(Simulation, ste)
    assert row is not None
    monkeypatch.setattr(get_settings(), "jobs_inline", True)
    assert services._living_workers(db) is None
    assert services._hold_of(db, row, None) == (None, None)


def test_풀_곳의_까닭이_STE_한도의_까닭보다_먼저다(
    client: TestClient,
    db: Session,
    member: Signed,
    admin: Signed,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """집을 워커가 없으면 한도는 따질 까닭이 없다 — 한도가 풀려도 안 움직인다."""
    _limits(monkeypatch, total=1)
    _worker(db, ["local"])
    _running(db, _queue(client, admin, on_ste=True))
    waiting = _queue(client, member, on_ste=True)
    assert _queue_of(client, member, waiting)["held_by"] == "places"

    _worker(db, ["ste"])
    queue = _queue_of(client, member, waiting)
    assert queue["held_by"] == "ste_limit"
    assert "이 서버 전체 1개" in queue["held"]


# --- ③ 서버 화면 ---------------------------------------------------------------------------


def test_워커_목록은_집는_풀_곳을_따로_싣고_도구에서는_뺀다(
    client: TestClient, db: Session, admin: Signed
) -> None:
    ste_only = _worker(db, ["ste"])
    both = _worker(db, None)
    # 풀 곳을 모르던 옛 워커의 줄 — `tools` 에 자리가 없다.
    old = _worker(db, ["local"])
    row = db.get(SimulationWorker, old)
    assert row is not None
    row.tools = {"ccx": "/usr/bin/ccx"}
    db.commit()

    body = client.get("/api/simulations/workers", headers=admin.headers).json()
    shown = {one["id"]: one for one in body["workers"]}
    assert shown[ste_only]["places"] == ["ste"]
    assert shown[both]["places"] == [], "비면 둘 다"
    assert shown[old]["places"] == [], "옛 워커는 둘 다 집었다"
    for one in (ste_only, both, old):
        assert "places" not in shown[one]["tools"], "도구 칸에 섞지 않는다"
        assert shown[one]["tools"]["ccx"] == "/usr/bin/ccx"


def test_풀_곳이_맞는_워커가_없는_대기를_서버_화면이_말한다(
    client: TestClient, db: Session, admin: Signed, member: Signed
) -> None:
    _worker(db, ["local"])
    _queue(client, member, on_ste=True)
    _queue(client, member, on_ste=True)
    _queue(client, member, on_ste=False)

    body = client.get("/api/simulations/workers", headers=admin.headers).json()
    assert body["place_gaps"] == [{"solver": "calculix", "place": "ste", "queued": 2}]

    _worker(db, ["ste"])
    body = client.get("/api/simulations/workers", headers=admin.headers).json()
    assert body["place_gaps"] == []


def test_워커가_하나도_살아_있지_않으면_풀_곳_줄은_비운다(
    client: TestClient, db: Session, admin: Signed, member: Signed
) -> None:
    """그때는 솔버의 「집을 워커가 없다」 가 말한다(`queues[].workers_alive == 0`)."""
    _queue(client, member, on_ste=True)
    body = client.get("/api/simulations/workers", headers=admin.headers).json()
    assert body["place_gaps"] == []
    assert (
        next(one for one in body["queues"] if one["solver"] == "calculix")["workers_alive"]
        == 0
    )


# --- ④ 거는 화면 · 서버 화면의 풀 곳마다 수 ---------------------------------------------


def _solver(body: list[dict[str, Any]] | dict[str, Any], name: str) -> dict[str, Any]:
    rows = body["queues"] if isinstance(body, dict) else body
    return dict(next(one for one in rows if one["solver"] == name))


def test_작업을_거는_화면은_풀_곳마다_집는_워커_수를_받는다(
    client: TestClient, db: Session, member: Signed
) -> None:
    """솔버를 집는 워커는 있어도 고른 풀 곳을 아무도 안 집으면 작업은 대기에 남는다 — 거는
    화면이 미리 말하려면 풀 곳마다의 수가 있어야 한다. 둘 다 집는 워커는 양쪽에 센다."""
    _worker(db, ["ste"])
    _worker(db, ["local"])
    _worker(db, None)
    _worker(db, ["local"], solvers=["ansys"])

    body = client.get("/api/simulations/solvers", headers=member.headers).json()
    calculix = _solver(body, "calculix")
    assert calculix["workers_alive"] == 3
    assert calculix["workers_by_place"] == {"local": 2, "ste": 2}
    assert _solver(body, "ansys")["workers_by_place"] == {"local": 1, "ste": 0}
    assert _solver(body, "exudyn")["workers_by_place"] == {"local": 0, "ste": 0}


def test_STE_만_집는_워커뿐이면_이_서버_자리는_0_이다(
    client: TestClient, db: Session, member: Signed
) -> None:
    _worker(db, ["ste"])
    _worker(db, ["ste"])
    calculix = _solver(
        client.get("/api/simulations/solvers", headers=member.headers).json(), "calculix"
    )
    assert calculix["workers_alive"] == 2
    assert calculix["workers_by_place"] == {"local": 0, "ste": 2}


def test_워커를_모르는_설치는_풀_곳마다의_수도_모른다(
    client: TestClient, db: Session, member: Signed, monkeypatch: pytest.MonkeyPatch
) -> None:
    """「모른다」(-1)를 「없다」(0)로 말하지 않는다 — `workers_alive` 와 같은 규칙."""
    _worker(db, ["ste"])
    monkeypatch.setattr(get_settings(), "jobs_inline", True)
    calculix = _solver(
        client.get("/api/simulations/solvers", headers=member.headers).json(), "calculix"
    )
    assert calculix["workers_alive"] == -1
    assert calculix["workers_by_place"] == {"local": -1, "ste": -1}


def test_서버_화면의_솔버_줄도_풀_곳마다_센다(
    client: TestClient, db: Session, admin: Signed
) -> None:
    """「CalculiX 워커가 하나뿐」 알림은 STE 전용 워커를 빼고 이 서버 자리로 센다."""
    _worker(db, ["ste"])
    _worker(db, ["ste"])
    _worker(db, ["local"])
    calculix = _solver(
        client.get("/api/simulations/workers", headers=admin.headers).json(), "calculix"
    )
    assert calculix["workers_alive"] == 3
    assert calculix["workers_by_place"] == {"local": 1, "ste": 2}
