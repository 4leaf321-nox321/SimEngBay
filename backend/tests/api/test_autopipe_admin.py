"""관리 › 자동 파이프라인의 창구 셋(ADR 0018 의 12) — 시스템 관리자만 부른다.

「자동 실행」 목록 · profile 「판 기록」 · 「이 과제로 확인」. 엔진은 이 창구들을 부르지
않는다 — 서비스 계정의 토큰으로도 막힌다. 「이 과제로 확인」 은 엔진의 `auto_check` 와 같은
판단이고 **DB · 큐 · 파일을 바꾸지 않는다**(같은 엿보기로 본다 — 폴링이 아니라 접근 로그 ·
요청 시간 기록에만 한 줄씩 남는다). DOE 목록 스터디 줄의 `auto_run_id` 도 여기서 본다.
"""

from __future__ import annotations

import os
import uuid
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import event, select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.database import engine
from app.modules.simulations.models import Simulation
from app.shared.request_timing import writer
from tests.api.conftest import Signed
from tests.api.test_autopipe import (
    CRITERION,
    MODAL,
    SUBJECT,
    Auto,
    _check,
    _counts,
    _imported,
    _key,
    _missing,
    _profile,
    _settle,
    _status,
    _study,
    _tree,
    _upstream,
    auto,  # noqa: F401 — 같은 설치(서비스 계정 · 전용 부서 · 공유 폴더)를 쓴다
)

RUNS = "/api/autopipe/admin/runs"
CHECK = "/api/autopipe/admin/check"


def _launch(
    client: TestClient,
    auto: Auto,  # noqa: F811
    slug: str,
    study_id: str,
    subject: dict[str, Any] | None = None,
) -> str:
    """엔진처럼 낸다 — 과제를 시험마다 달리 줄 수 있게(목록의 거르기를 보려고)."""
    got = client.post(
        "/api/autopipe/runs",
        json={
            "subject": SUBJECT if subject is None else subject,
            "profile": slug,
            "idem_key": _key(),
            "upstream": _upstream(study_id),
        },
        headers=auto.headers,
    )
    assert got.status_code == 200, got.text
    return str(got.json()["run_ref"])


def _runs(client: TestClient, admin: Signed, **params: Any) -> dict[str, Any]:
    got = client.get(RUNS, params=params, headers=admin.headers)
    assert got.status_code == 200, got.text
    return dict(got.json())


def _refs(page: dict[str, Any]) -> list[str]:
    return [one["run_ref"] for one in page["items"]]


def _trial(
    client: TestClient,
    admin: Signed,
    slug: str,
    study_id: str,
    project: str = str(SUBJECT["project"]),
) -> dict[str, Any]:
    got = client.post(
        CHECK,
        json={"project": project, "profile": slug, "study_id": study_id},
        headers=admin.headers,
    )
    assert got.status_code == 200, got.text
    return dict(got.json())


def _statements(call: Callable[[], Any], *tables: str) -> list[str]:
    """`call` 이 보낸 문장 중 `tables` 를 건드린 것 — 다른 자리(요청 시간 기록의 스레드 등)가
    아무 때나 보내는 문장에 셈이 흔들리지 않게 거른다."""
    seen: list[str] = []

    def spy(_conn: Any, _cursor: Any, statement: str, *_rest: Any) -> None:
        if any(name in statement for name in tables):
            seen.append(statement)

    event.listen(engine, "before_cursor_execute", spy)
    try:
        call()
    finally:
        event.remove(engine, "before_cursor_execute", spy)
    return seen


# --- 권한 -------------------------------------------------------------------------------


def test_관리_창구는_시스템_관리자만_부르고_서비스_계정의_토큰도_막힌다(
    client: TestClient,
    admin: Signed,
    member: Signed,
    auto: Auto,  # noqa: F811
) -> None:
    slug = _profile(client, admin)["slug"]
    _folder, study_id = _study(auto)
    body = {"project": SUBJECT["project"], "profile": slug, "study_id": study_id}
    for method, path, payload in (
        ("GET", RUNS, None),
        ("POST", CHECK, body),
        ("GET", f"/api/autopipe/profiles/{slug}/versions", None),
    ):
        for headers in (member.headers, auto.headers):
            refused = client.request(method, path, json=payload, headers=headers)
            assert refused.status_code == 403, (path, refused.text)
        allowed = client.request(method, path, json=payload, headers=admin.headers)
        assert allowed.status_code == 200, (path, allowed.text)
    gone = client.get("/api/autopipe/profiles/nobody-here/versions", headers=admin.headers)
    assert gone.status_code == 404, gone.text
    # 칸이 모자라거나 남으면 받지 않는다.
    for wrong in ({"project": "x", "profile": slug}, {**body, "subject": {}}):
        assert client.post(CHECK, json=wrong, headers=admin.headers).status_code == 422


# --- 「자동 실행」 목록 -----------------------------------------------------------------


def test_자동_실행_목록은_엔진이_받는_상태와_같은_셈이고_거르고_쪽을_나눈다(
    client: TestClient,
    admin: Signed,
    auto: Auto,  # noqa: F811
    db: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    slug = _profile(client, admin)["slug"]
    tag = uuid.uuid4().hex[:8]
    # ① 끝나고 게시된 실행 — 모의 실행기가 그 자리에서 푼다.
    _folder, done_study = _study(auto)
    done_ref = _launch(
        client, auto, slug, done_study, {"project": f"FAKE-ADM-{tag}", "revision": "dv1"}
    )
    _imported(db, done_ref)
    # ② 도는 중 — 해석은 대기로 남기고 끝을 손으로 적는다.
    monkeypatch.setattr(get_settings(), "jobs_inline", False)
    _folder, running_study = _study(auto)
    running_ref = _launch(client, auto, slug, running_study)
    _imported(db, running_ref)
    _settle(
        db,
        running_ref,
        {
            1: {"status": "done", "hz": 160.0, "kg": 0.2},
            2: {"status": "failed"},
            3: {"status": "solving"},
        },
    )
    # ③ 아직 가져오는 중 — 개발 단계를 모른다(null). **가져오기를 돌리지 않는다**(맨 나중에
    # 내야 한다 — 위의 가져오기가 큐의 앞에서 이것까지 집는다).
    _folder, waiting_study = _study(auto)
    waiting_ref = _launch(
        client, auto, slug, waiting_study, {"project": "FAKE-TASK-001", "revision": None}
    )

    page = _runs(client, admin, profile=slug)
    assert (page["total"], page["limit"], page["offset"]) == (3, 50, 0)
    assert _refs(page) == [waiting_ref, running_ref, done_ref]  # 새것부터
    rows = {one["run_ref"]: one for one in page["items"]}
    for ref, row in rows.items():
        engine_view = _status(client, auto.headers, ref)
        assert (row["state"], row["detail"]) == (engine_view["state"], engine_view["detail"])

    done = rows[done_ref]
    assert (done["project"], done["revision"]) == (f"FAKE-ADM-{tag}", "dv1")
    assert (done["profile"], done["profile_version"]) == (slug, 1)
    assert done["study_id"] == done_study
    assert done["state"] == "done"
    assert [done[f"points_{one}"] for one in ("total", "finished", "done", "failed")] == [
        3,
        3,
        3,
        0,
    ]
    assert done["points_skipped"] == 1  # 4번 점 — CompCore 가 형상을 못 만들었다
    assert done["points_published"] == 3
    assert done["finished_at"] and done["published_at"]

    running = rows[running_ref]
    assert running["state"] == "running"
    assert [running[f"points_{one}"] for one in ("total", "finished", "done", "failed")] == [
        3,
        2,
        1,
        1,
    ]
    assert running["finished_at"] is None and running["published_at"] is None
    assert running["points_published"] == 0

    waiting = rows[waiting_ref]
    assert waiting["state"] == "queued" and waiting["revision"] is None
    assert waiting["points_total"] == 0 and waiting["finished_at"] is None

    # 거르기 — 상태(저장하지 않아 셈한 뒤 자른다) · 과제 글자(대소문자 무시) · profile.
    assert _refs(_runs(client, admin, profile=slug, state="running")) == [running_ref]
    assert _refs(_runs(client, admin, profile=slug, state="queued")) == [waiting_ref]
    assert _runs(client, admin, profile=slug, state="cancelled")["total"] == 0
    assert _refs(_runs(client, admin, project=f"adm-{tag}")) == [done_ref]
    assert _runs(client, admin, profile=slug, project="%")["total"] == 0  # 글자 그대로 찾는다
    assert _runs(client, admin, profile=f"{slug}-x")["total"] == 0  # 식별자는 같은 글자만
    # 계약의 철자가 아닌 상태(`canceled`)는 받지 않는다.
    wrong = client.get(RUNS, params={"state": "canceled"}, headers=admin.headers)
    assert wrong.status_code == 422

    # 쪽 — 상태로 걸러도 같은 꼴이다.
    first = _runs(client, admin, profile=slug, limit=2)
    assert first["total"] == 3 and _refs(first) == [waiting_ref, running_ref]
    assert _refs(_runs(client, admin, profile=slug, limit=2, offset=2)) == [done_ref]
    assert _runs(client, admin, profile=slug, state="done", limit=1, offset=1) == {
        "items": [],
        "total": 1,
        "limit": 1,
        "offset": 1,
    }


def test_자동_실행_목록은_줄이_늘어도_질의_수가_같다(
    client: TestClient,
    admin: Signed,
    auto: Auto,  # noqa: F811
    db: Session,
) -> None:
    """한 쪽의 상태를 셀 때 실행마다 묻지 않는다 — 작업 · 가져오기 작업을 한 번씩 읽는다."""
    slug = _profile(client, admin)["slug"]
    for _ in range(2):
        _folder, study_id = _study(auto)
        _imported(db, _launch(client, auto, slug, study_id))
    _folder, study_id = _study(auto)
    _launch(client, auto, slug, study_id)  # 가져오는 중 — 가져오기 작업을 읽는 줄

    def listed(limit: int) -> Callable[[], Any]:
        return lambda: _runs(client, admin, profile=slug, limit=limit)

    tables = ("autopipe_runs", "autopipe_profile_versions", "simulations", "jobs")
    two = _statements(listed(2), *tables)  # 가져오는 중 하나 + 끝난 것 하나
    three = _statements(listed(3), *tables)  # 가져오는 중 하나 + 끝난 것 둘
    assert len(two) == len(three), (two, three)


# --- 판 기록 ----------------------------------------------------------------------------


def test_판_기록은_새_판부터_앞_판에서_바뀐_칸을_싣고_제목_비용은_판을_올리지_않는다(
    client: TestClient, admin: Signed
) -> None:
    made = _profile(client, admin, enable=False)
    slug = made["slug"]
    path = f"/api/autopipe/profiles/{slug}"
    for patch in (
        {"criteria": [{**CRITERION, "value": 160}]},
        {"title": "모달 — 새 이름", "cost": {"minutes": 30}},  # 판을 올리지 않는다
        {"spec": {**MODAL, "modes": 8}, "objective": None},
        {"criteria": [{**CRITERION, "value": 160}, {**CRITERION, "op": "<=", "value": 400}]},
    ):
        changed = client.patch(path, json=patch, headers=admin.headers)
        assert changed.status_code == 200, changed.text

    got = client.get(f"{path}/versions", headers=admin.headers)
    assert got.status_code == 200, got.text
    history = got.json()
    assert [one["version"] for one in history] == [4, 3, 2, 1]
    assert all(one["created_by_name"] == "admin" for one in history)
    assert len({one["content_sha256"] for one in history}) == 4
    newest, third, second, first = history
    assert first["changes"] == []
    assert first["content_sha256"] == made["current"]["content_sha256"]
    assert second["changes"] == [
        {"path": "criteria[0].value", "change": "changed", "before": 150.0, "after": 160.0}
    ]
    assert [(one["path"], one["change"]) for one in third["changes"]] == [
        ("spec.modes", "changed"),
        ("objective", "removed"),
    ]
    assert (third["changes"][0]["before"], third["changes"][0]["after"]) == (5, 8)
    assert third["changes"][1]["before"]["column"] == "mass_kg"
    assert third["objective"] is None and third["spec"]["modes"] == 8
    assert [(one["path"], one["change"]) for one in newest["changes"]] == [
        ("criteria[1]", "added")
    ]
    assert newest["changes"][0]["after"]["value"] == 400


# --- 「이 과제로 확인」 -----------------------------------------------------------------


def test_이_과제로_확인은_엔진의_확인과_같은_판단이고_아무것도_바꾸지_않는다(
    client: TestClient,
    admin: Signed,
    auto: Auto,  # noqa: F811
    db: Session,
) -> None:
    """`auto_check` 의 「쓰지 않음」 시험과 같게 본다 — DB · 큐 · 파일(감사까지). 다른 것은
    하나 — 폴링이 아니라 접근 로그 · 요청 시간 기록에 한 줄씩 남는다(다른 읽기 POST 와 같다).
    토큰의 마지막 사용 시각(엔진의 확인이 서비스 토큰으로 적는다)도 뺀다."""
    slug = _profile(client, admin)["slug"]
    folder, study_id = _study(auto)
    writer.flush()  # 앞의 요청들이 남긴 요청 시간 기록을 먼저 넣는다
    before = _counts(db)
    files = _tree(auto.root, Path(os.environ["FILESTORE_DIR"]))
    writes: list[str] = []

    def seen(_conn: Any, _cursor: Any, statement: str, *_rest: Any) -> None:
        head = statement.lstrip().split(None, 1)[0].upper()
        if head in ("INSERT", "UPDATE", "DELETE", "NOTIFY") or "pg_notify" in statement:
            writes.append(statement)

    event.listen(engine, "before_cursor_execute", seen)
    try:
        by_engine = _check(client, auto.headers, slug, _upstream(study_id))
        tried = _trial(client, admin, slug, study_id)
        writer.flush()
    finally:
        event.remove(engine, "before_cursor_execute", seen)

    assert tried["ready"] is True and tried["missing"] == []
    assert tried["inputs"] == by_engine["inputs"]  # 폴더 해시 · profile@판 — 엔진이 받을 것
    assert tried["profile_enabled"] is True
    assert (tried["service_email"], tried["service_ready"]) == (auto.email, True)
    assert tried["folder"] == folder.name
    assert (tried["planned"], tried["planned_points"]) == (3, 3)
    assert [(one["number"], one["cad_failed"]) for one in tried["skipped"]] == [(4, True)]
    assert "벽이 판을 넘습니다" in tried["skipped"][0]["reason"]

    # 엿보기가 실제로 문장을 보고 있다 — 토큰의 마지막 사용 시각은 늘 적힌다.
    assert any("personal_access_tokens" in one for one in writes), writes
    kept = ("personal_access_tokens", "access_logs", "request_timings")
    others = [one for one in writes if not any(name in one for name in kept)]
    assert others == [], others
    # 관리 화면의 확인만 한 줄씩 남는다 — 엔진의 확인은 폴링이라 안 남는다.
    after = _counts(db)
    logged = {name: after.pop(name) - before.pop(name) for name in kept[1:]}
    assert logged == {"access_logs": 1, "request_timings": 1}
    assert after == before
    assert _tree(auto.root, Path(os.environ["FILESTORE_DIR"])) == files


def test_이_과제로_확인은_꺼진_profile_도_판단하고_엔진에는_안_보인다고_표시한다(
    client: TestClient,
    admin: Signed,
    auto: Auto,  # noqa: F811
) -> None:
    off = _profile(client, admin, enable=False)
    _folder, study_id = _study(auto)
    # 엔진의 확인은 그 자리에서 멈춘다 — 꺼진 profile 은 엔진의 목록에도 없다.
    engine_view = _check(client, auto.headers, off["slug"], _upstream(study_id))
    assert _missing(engine_view) == {("input", "profile")}
    tried = _trial(client, admin, off["slug"], study_id)
    assert tried["profile_enabled"] is False
    assert tried["ready"] is True and tried["missing"] == []
    assert tried["inputs"][1]["ref"] == f"{off['slug']}@1"


def test_이_과제로_확인은_빠진_것을_엔진과_같은_낱말로_말한다(
    client: TestClient,
    admin: Signed,
    auto: Auto,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    slug = _profile(client, admin)["slug"]
    _folder, study_id = _study(auto)
    _folder, stamped = _study(auto, project="FAKE-TASK-002")

    # 없는 profile — 엔진과 같은 낱말(input/profile)이되 「없습니다」 로 말한다.
    nobody = _trial(client, admin, f"nobody-{uuid.uuid4().hex[:6]}", study_id)
    assert _missing(nobody) == {("input", "profile")} and nobody["profile_enabled"] is None
    assert "없습니다" in nobody["missing"][0]["why"]
    # CompCore 가 적은 과제와 다르다.
    other = _trial(client, admin, slug, stamped)
    assert _missing(other) == {("input", "compcore_study")} and other["ready"] is False
    assert "FAKE-TASK-002" in str(other)
    # 공유 폴더에 없는 스터디 — infra. 스터디 id 꼴이 아니면 input.
    assert _missing(_trial(client, admin, slug, uuid.uuid4().hex)) == {("infra", "doe_folder")}
    assert _missing(_trial(client, admin, slug, "../x")) == {("input", "compcore_study")}
    # 과제 key 가 빈칸이면 지어내지 않는다.
    blank = _trial(client, admin, slug, study_id, project="  ")
    assert _missing(blank) == {("project_key", "project")}
    # 기준의 열이 이 스터디의 해석(모달)에서는 안 난다.
    static_only = _profile(
        client,
        admin,
        criteria=[{**CRITERION, "column": "max_mpa", "op": "<=", "unit": "MPa"}],
    )
    assert _missing(_trial(client, admin, static_only["slug"], study_id)) == {
        ("input", "criteria")
    }
    # 서비스 계정이 설정되지 않았다 — 그대로 말하고 폴더는 보지 않는다.
    monkeypatch.setattr(get_settings(), "autopipe_service_email", "")
    unset = _trial(client, admin, slug, study_id)
    assert _missing(unset) == {("permission", "service_account")}
    assert (unset["service_email"], unset["service_ready"]) == ("", False)
    assert unset["folder"] is None and unset["planned"] is None and unset["skipped"] == []


# --- DOE 목록의 「자동」 ----------------------------------------------------------------


def test_DOE_목록의_스터디_줄은_그_DOE_를_건_자동_실행을_싣는다(
    client: TestClient,
    admin: Signed,
    member: Signed,
    auto: Auto,  # noqa: F811
    db: Session,
) -> None:
    slug = _profile(client, admin)["slug"]
    _folder, study_id = _study(auto)
    ref = _launch(client, auto, slug, study_id)
    _imported(db, ref)  # 끝나면 게시된다 — 조직의 누구나 목록에서 본다
    listed = client.get(
        "/api/simulations/studies", params={"scope": "published"}, headers=member.headers
    )
    assert listed.status_code == 200, listed.text
    summary = next(one for one in listed.json() if one["study_id"] == study_id)
    assert summary["auto_run_id"] == ref
    items = client.get(
        "/api/simulations/items",
        params={"kind": "doe", "scope": "published", "limit": 200},
        headers=member.headers,
    )
    assert items.status_code == 200, items.text
    row = next(one for one in items.json()["items"] if one["key"] == f"doe:{study_id}")
    assert row["study"]["auto_run_id"] == ref

    # 사람이 건 DOE — 표시를 손으로 붙였다 떼며 본다.
    folder, human_study = _study(auto)
    made = client.post(
        "/api/simulations/doe/import",
        json={"path": str(folder), "spec": MODAL, "workspace_slug": member.workspace},
        headers=member.headers,
    )
    assert made.status_code == 201, made.text

    def mine() -> dict[str, Any]:
        got = client.get(
            "/api/simulations/studies", params={"scope": "mine"}, headers=member.headers
        )
        assert got.status_code == 200, got.text
        return dict(next(one for one in got.json() if one["study_id"] == human_study))

    def marked(job: Simulation, run: uuid.UUID | None) -> None:
        meta = {key: value for key, value in job.source_meta.items() if key != "auto_run"}
        job.source_meta = meta if run is None else {**meta, "auto_run": str(run)}

    points = list(
        db.scalars(
            select(Simulation)
            .where(Simulation.source_meta["study_id"].astext == human_study)
            .order_by(Simulation.created_at)
        )
    )
    assert len(points) == 3
    tables = ("simulations", "autopipe_runs")
    assert mine()["auto_run_id"] is None
    plain = _statements(mine, *tables)

    run = uuid.uuid4()
    for one in points:
        marked(one, run)
    db.commit()
    assert mine()["auto_run_id"] == str(run)
    # 이미 읽은 점에서 센다 — 질의가 늘지 않는다.
    assert len(_statements(mine, *tables)) == len(plain)
    # 표시 없는 점(사람이 실패한 점을 다시 가져온 작업)은 보지 않는다.
    marked(points[0], None)
    db.commit()
    assert mine()["auto_run_id"] == str(run)
    # 두 실행이 섞이면 어느 실행의 DOE 라고 말할 수 없다.
    marked(points[1], uuid.uuid4())
    db.commit()
    assert mine()["auto_run_id"] is None
