"""자동 파이프라인(ADR 0018) — HWAX 포털의 엔진이 부르는 다섯과 profile 관리.

규격 02(SimEngBay)의 3절 시험 1~6 과 규격 00 의 7절 공통 시험 1~6 을 여기서 본다. 대부분은
**가짜 subject · 가짜 CompCore 봉투**(CompCore ADR 0016 의 모양 — artifacts 는
`compcore_study` 하나, inputs 는 `compcore_work` · `compcore_profile`)와 저장소의 DOE 폴더
픽스처를 쓰고, CompCore 의 공식 픽스처(`자동_형상DOE` — 실제 내보내기 폴더와 그때의 답)로
확인부터 결과까지 한 번 본다. 해석은 모의 실행기로 그 자리에서 끝나거나(`jobs_inline`), 시험이
점마다 끝을 손으로 적는다(시험에는 해석 워커가 없다).
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import threading
import uuid
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import event, func, select, update
from sqlalchemy.orm import Session

from app.config import get_settings
from app.database import SessionLocal, engine
from app.main import app as fastapi_app
from app.modules.accounts.models import User
from app.modules.audit.models import AccessLog, AuditEntry, RequestTiming
from app.modules.auth import delegation, security
from app.modules.auth.models import PersonalAccessToken
from app.modules.autopipe import policy
from app.modules.autopipe import services as autopipe
from app.modules.autopipe.models import AutoProfile, AutoProfileVersion, AutoRun
from app.modules.autopipe.schemas import AutoSubmitIn, AutoSubmitOut
from app.modules.jobs.models import Job
from app.modules.simulations import services as simulations_services
from app.modules.simulations.models import Simulation, StudyFrequencyRequirement
from app.modules.workspaces.models import Workspace, WorkspaceMember
from app.shared.request_timing import writer
from tests.api.conftest import Signed, _make_user, work_until

SECRET = "6a" * 32
#: 가짜 과제 — CompCore 세션과 같은 글자를 쓴다(2026-12-19). `refs` 는 글자까지 그대로
#: 돌아오는지 보려고.
SUBJECT: dict[str, Any] = {
    "project": "FAKE-TASK-001",
    "revision": "dv1",
    "refs": {"compcore": "fake-ref-1"},
}
DOE_FOLDER = (
    Path(__file__).resolve().parents[1] / "fixtures" / "doe" / "브래킷_두께훑기-3f9a2177"
)
MODAL: dict[str, Any] = {
    "recipe": "modal",
    "material": {
        "name": "SS400",
        "youngs_modulus_gpa": 200,
        "poisson_ratio": 0.3,
        "density_kg_m3": 7850,
    },
    "modes": 5,
    "mesh": {"element_size_mm": 5},
}
SOURCE = "시험 규격 SB-T-01 3.2"
#: 1차 고유진동수 150 Hz 이상 — 모의 실행기는 모드 형상이 없어 추적하지 않으므로 열은
#: `first_elastic_hz` 다(`mode:1` 이 아니다).
CRITERION: dict[str, Any] = {
    "column": "first_elastic_hz",
    "op": ">=",
    "value": 150,
    "unit": "Hz",
    "source": SOURCE,
}
OBJECTIVE: dict[str, Any] = {"column": "mass_kg", "goal": "min"}
ISO_UTC = re.compile(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ")


@dataclass(frozen=True)
class Auto:
    """시험 하나의 자동 파이프라인 설치 — 서비스 계정 · 전용 부서 · 그 계정의 토큰."""

    user_id: uuid.UUID
    email: str
    workspace_id: uuid.UUID
    slug: str
    token: str
    root: Path
    """DOE 공용 폴더(시험의 임시 폴더) — CompCore 가 내보낸 자리다."""

    @property
    def headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.token}"}


def _pat(db: Session, user_id: uuid.UUID, scopes: list[str]) -> str:
    """서비스 계정의 토큰 — 운영에서는 게이트웨이가 위임으로 받는다(그 길은 따로 본다).
    서비스 계정은 화면(세션)으로 못 쓰므로 토큰을 직접 넣는다."""
    raw, prefix, token_hash = security.new_pat()
    db.add(
        PersonalAccessToken(
            user_id=user_id,
            name=f"자동-{uuid.uuid4().hex[:6]}",
            prefix=prefix,
            token_hash=token_hash,
            scopes=scopes,
        )
    )
    db.commit()
    return raw


@pytest.fixture
def auto(db: Session, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Iterator[Auto]:
    """운영자가 미리 갖춘 설치 그대로 — 서비스 계정(관리자 아님 · 승인됨)이 전용 부서의
    구성원이고, 게이트웨이 위임이 켜져 있다(ADR 0018 의 운영 절차). 앱은 계정도 부서도 만들지
    않는다."""
    monkeypatch.setenv("HEAX_SSO_SECRET", SECRET)
    monkeypatch.setenv("HEAX_SSO_ALLOWED_IPS", "")
    monkeypatch.setenv("TRUST_PROXY", "false")
    monkeypatch.setenv("PORTAL_JWKS_URL", "")
    monkeypatch.setenv("PORTAL_LAUNCH_URL", "")
    get_settings.cache_clear()
    delegation.refusals.reset()
    settings = get_settings()
    root = tmp_path / "doe"
    root.mkdir()
    slug = f"autopipe-{uuid.uuid4().hex[:8]}"
    workspace = Workspace(slug=slug, name="자동 파이프라인")
    db.add(workspace)
    db.commit()
    db.refresh(workspace)
    user = _make_user(db, workspace, label="autopipe", is_system_admin=False, role="member")
    monkeypatch.setattr(settings, "jobs_inline", True)
    monkeypatch.setattr(settings, "doe_roots", str(root))
    monkeypatch.setattr(settings, "autopipe_service_email", user.email)
    monkeypatch.setattr(settings, "autopipe_workspace_slug", slug)
    monkeypatch.setattr(settings, "public_url", "")
    monkeypatch.setattr(settings, "mcp_public_url", "")
    token = _pat(db, user.id, list(policy.SERVICE_SCOPES))
    try:
        yield Auto(user.id, user.email, workspace.id, slug, token, root)
    finally:
        monkeypatch.undo()
        get_settings.cache_clear()
        delegation.refusals.reset()


def _study(
    auto: Auto, *, drop_failed: bool = False, project: str | None = None
) -> tuple[Path, str]:
    """CompCore 가 내보낸 스터디 폴더 하나 — 새 스터디 id 로. 픽스처의 4번 점은 CAD 가 못
    만든 점이다(`drop_failed` 면 그 줄을 뺀다 — 모든 점이 풀리는 스터디)."""
    study_id = uuid.uuid4().hex
    folder = auto.root / f"브래킷_두께훑기-{study_id[:8]}"
    shutil.copytree(DOE_FOLDER, folder)
    data = json.loads((folder / "study.json").read_text(encoding="utf-8"))
    data["id"] = study_id
    if project is not None:
        # CompCore 가 자동 실행이면 싣는 칸(CompCore ADR 0016 의 10, `policy.COMPCORE_AUTO_*`).
        data["auto"] = {
            "subject": {"project": project, "revision": "dv1"},
            "profile": "doe",
            "profile_version": 1,
        }
    (folder / "study.json").write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    if drop_failed:
        manifest = folder / "manifest.csv"
        lines = manifest.read_text(encoding="utf-8-sig").splitlines()
        manifest.write_text("\n".join(lines[:-1]) + "\n", encoding="utf-8")
    return folder, study_id


def _upstream(*study_ids: str) -> dict[str, Any]:
    """앞 단계(CompCore 형상 DOE)의 결과 봉투 — CompCore 세션이 정한 모양(가짜)."""
    return {
        "geometry": {
            "run_ref": "cc-run-1",
            "subject": SUBJECT,
            "profile": "doe",
            "app_version": "compcore-test",
            "verdict": "unknown",
            "metrics": [{"name": "points_total", "label": "설계점", "unit": "개", "value": 4}],
            "artifacts": [{"kind": "compcore_study", "location": one} for one in study_ids],
            "inputs": [
                {"kind": "compcore_work", "ref": "w-1@3", "sha256": "0" * 64},
                {"kind": "compcore_profile", "ref": "doe@1", "sha256": "1" * 64},
            ],
            "notes": [],
            "finished_at": "2026-12-19T01:02:03Z",
        }
    }


def _key() -> str:
    """엔진의 멱등 키 — 64자 소문자 16진수."""
    return hashlib.sha256(uuid.uuid4().bytes).hexdigest()


def _profile(
    client: TestClient,
    admin: Signed,
    *,
    spec: dict[str, Any] | None = None,
    criteria: list[dict[str, Any]] | None = None,
    objective: dict[str, Any] | None = OBJECTIVE,
    enable: bool = True,
) -> dict[str, Any]:
    slug = f"modal-{uuid.uuid4().hex[:8]}"
    made = client.post(
        "/api/autopipe/profiles",
        json={
            "slug": slug,
            "title": "모달 기본",
            "spec": spec or MODAL,
            "criteria": [CRITERION] if criteria is None else criteria,
            "objective": objective,
        },
        headers=admin.headers,
    )
    assert made.status_code == 201, made.text
    if enable:
        got = client.post(f"/api/autopipe/profiles/{slug}/enable", headers=admin.headers)
        assert got.status_code == 200, got.text
        return dict(got.json())
    return dict(made.json())


def _check(
    client: TestClient,
    headers: dict[str, str],
    slug: str,
    upstream: dict[str, Any] | None,
    subject: dict[str, Any] | None = None,
) -> dict[str, Any]:
    got = client.post(
        "/api/autopipe/check",
        json={
            "subject": SUBJECT if subject is None else subject,
            "profile": slug,
            "upstream": upstream,
        },
        headers=headers,
    )
    assert got.status_code == 200, got.text
    return dict(got.json())


def _missing(checked: dict[str, Any]) -> set[tuple[str, str]]:
    return {(one["kind"], one["name"]) for one in checked["missing"]}


def _submit(
    client: TestClient,
    auto: Auto,
    slug: str,
    study_id: str,
    key: str | None = None,
) -> dict[str, Any]:
    got = client.post(
        "/api/autopipe/runs",
        json={
            "subject": SUBJECT,
            "profile": slug,
            "idem_key": key or _key(),
            "upstream": _upstream(study_id),
        },
        headers=auto.headers,
    )
    assert got.status_code == 200, got.text
    return dict(got.json())


def _run(db: Session, run_ref: str) -> AutoRun:
    db.expire_all()
    run = db.get(AutoRun, uuid.UUID(run_ref))
    assert run is not None
    return run


def _imported(db: Session, run_ref: str) -> AutoRun:
    """가져오기 작업을 **이 프로세스에서** 끝까지 돌린다(데이터 워커의 자리)."""
    run = _run(db, run_ref)
    assert run.import_job_id is not None
    work_until(db, run.import_job_id)
    return _run(db, run_ref)


def _jobs(db: Session, run_ref: str) -> list[Simulation]:
    db.expire_all()
    return list(
        db.scalars(
            select(Simulation)
            .where(Simulation.source_meta[simulations_services.AUTO_RUN_KEY].astext == run_ref)
            .order_by(Simulation.created_at)
        )
    )


def _settle(db: Session, run_ref: str, points: dict[int, dict[str, Any]]) -> None:
    """점마다 작업의 끝을 손으로 적는다 — 시험에는 해석 워커가 없다. `hz` · `kg` 는 결과
    요약(1차 고유진동수 · 질량)이다."""
    db.expire_all()
    for job in _jobs(db, run_ref):
        wanted = points.get(int(job.source_meta["point"]))
        if wanted is None:
            continue
        status = str(wanted.get("status", "done"))
        job.status = status
        if "hz" in wanted or "kg" in wanted:
            job.summary = {
                **(job.summary or {}),
                "first_elastic_hz": wanted.get("hz"),
                "mass_kg": wanted.get("kg"),
            }
        if status == "failed":
            job.error_message = str(wanted.get("why", "솔버가 멈췄습니다"))
        if status in ("done", "failed", "canceled"):
            job.finished_at = datetime.now(UTC)
    db.commit()


def _status(client: TestClient, headers: dict[str, str], run_ref: str) -> dict[str, Any]:
    got = client.get(f"/api/autopipe/runs/{run_ref}/status", headers=headers)
    assert got.status_code == 200, got.text
    body = dict(got.json())
    assert "error" not in body
    return body


def _result(client: TestClient, headers: dict[str, str], run_ref: str) -> dict[str, Any]:
    got = client.get(f"/api/autopipe/runs/{run_ref}/result", headers=headers)
    assert got.status_code == 200, got.text
    body = dict(got.json())
    # 계약 4절 시험 3 · 4 — 성공에 error 칸이 없고, 판 · 단위가 비지 않는다.
    assert "error" not in body
    assert body["app_version"]
    assert all(one["unit"] for one in body["metrics"]), body["metrics"]
    assert ISO_UTC.fullmatch(body["finished_at"]), body["finished_at"]
    return body


# --- profile(SB-AP1) ---------------------------------------------------------------------


def test_profile_은_시스템_관리자만_만들고_출처_없는_기준은_받지_않는다(
    client: TestClient, admin: Signed, member: Signed, auto: Auto
) -> None:
    body = {"slug": f"p-{uuid.uuid4().hex[:8]}", "title": "모달", "spec": MODAL}
    # 기준의 출처가 없거나 비면 저장하지 않는다(규격 SB-AP1).
    for criterion in (
        {key: value for key, value in CRITERION.items() if key != "source"},
        {**CRITERION, "source": "   "},
    ):
        got = client.post(
            "/api/autopipe/profiles",
            json={**body, "criteria": [criterion]},
            headers=admin.headers,
        )
        assert got.status_code == 422, got.text
    # 열은 study_analyze 의 열쇠 · 단위는 그 열의 단위.
    for criterion, said in (
        ({**CRITERION, "column": "무게"}, "study_analyze 의 열이 아닙니다"),
        ({**CRITERION, "unit": "kHz"}, "단위는 Hz"),
        ({**CRITERION, "column": "first_elastic_hz>=1"}, ""),
    ):
        got = client.post(
            "/api/autopipe/profiles",
            json={**body, "criteria": [criterion]},
            headers=admin.headers,
        )
        assert got.status_code in (400, 422), got.text
        assert said in got.text
    # 시스템 관리자가 아니면 · 서비스 계정의 토큰이면(관리 범위가 없다) 못 만든다.
    got = client.post("/api/autopipe/profiles", json=body, headers=member.headers)
    assert got.status_code == 403
    got = client.post("/api/autopipe/profiles", json=body, headers=auto.headers)
    assert got.status_code == 403 and got.json()["error"]["code"].endswith("AUTH-0106")
    assert client.get("/api/autopipe/profiles", headers=member.headers).status_code == 403

    # 기준 없는 profile 도 된다(판정은 늘 unknown) — 만들면 꺼져 있다(D5).
    made = client.post("/api/autopipe/profiles", json=body, headers=admin.headers)
    assert made.status_code == 201, made.text
    assert made.json()["enabled"] is False and made.json()["version"] == 1
    assert made.json()["current"]["criteria"] == []
    again = client.post("/api/autopipe/profiles", json=body, headers=admin.headers)
    assert again.status_code == 409


def test_profile_을_고치면_새_판이고_제목_비용만_고치면_판은_그대로다(
    client: TestClient, admin: Signed, db: Session
) -> None:
    made = _profile(client, admin, enable=False)
    slug = made["slug"]
    first = made["current"]
    assert first["content_sha256"] == autopipe.content_hash(
        MODAL, [{**CRITERION, "value": 150.0}], OBJECTIVE
    )
    changed = client.patch(
        f"/api/autopipe/profiles/{slug}",
        json={"criteria": [{**CRITERION, "value": 160}]},
        headers=admin.headers,
    )
    assert changed.status_code == 200, changed.text
    assert changed.json()["version"] == 2
    assert changed.json()["current"]["content_sha256"] != first["content_sha256"]
    titled = client.patch(
        f"/api/autopipe/profiles/{slug}",
        json={"title": "모달 — 새 이름", "cost": {"minutes": 30}},
        headers=admin.headers,
    )
    assert titled.json()["version"] == 2 and titled.json()["title"] == "모달 — 새 이름"
    # 비용도 판을 올리지 않는다 — 판이 오르면 엔진의 입력 지문(`<slug>@<판>`)이 바뀌어 같은
    # 과제를 다시 돌린다.
    assert titled.json()["cost"] == {"minutes": 30}
    assert titled.json()["current"] == changed.json()["current"]
    # 옛 판은 남는다 — 이미 낸 실행이 그것을 가리킨다.
    profile = db.scalar(select(AutoProfile).where(AutoProfile.slug == slug))
    assert profile is not None
    versions = db.scalars(
        select(AutoProfileVersion.version).where(AutoProfileVersion.profile_id == profile.id)
    )
    assert sorted(versions) == [1, 2]
    audited = db.scalars(
        select(AuditEntry.action).where(AuditEntry.target_id == profile.id)
    ).all()
    # 만들기 · 새 판 · 제목과 비용 — 판을 올리지 않은 고침도 남는다.
    assert audited.count(autopipe.PROFILE_CHANGED) == 3


# --- auto_profiles ----------------------------------------------------------------------


def test_auto_profiles_는_켠_것만_싣고_서비스_신원의_조건을_따른다(
    client: TestClient, admin: Signed, auto: Auto, db: Session
) -> None:
    on = _profile(client, admin)
    off = _profile(client, admin, enable=False)
    got = client.get("/api/autopipe/catalog", headers=auto.headers)
    assert got.status_code == 200, got.text
    body = got.json()
    assert body["app_version"] and body["service_identity"] is True
    listed = {one["id"]: one for one in body["profiles"]}
    assert on["slug"] in listed and off["slug"] not in listed
    entry = listed[on["slug"]]
    assert entry["sync"] is False and entry["criteria_source"] == SOURCE
    assert entry["inputs"] == [{"kind": "compcore_study", "required": True}]
    assert client.get("/api/autopipe/setup", headers=admin.headers).json()["problems"] == []

    def identity() -> bool:
        return bool(
            client.get("/api/autopipe/catalog", headers=auto.headers).json()[
                "service_identity"
            ]
        )

    # 서비스 계정이 시스템 관리자면 — 거짓(규격 3.5).
    user = db.get(User, auto.user_id)
    assert user is not None
    user.is_system_admin = True
    db.commit()
    assert identity() is False
    user.is_system_admin = False
    db.commit()
    assert identity() is True
    # 전용 부서의 구성원이 아니면 — 거짓.
    member = db.scalar(
        select(WorkspaceMember).where(
            WorkspaceMember.workspace_id == auto.workspace_id,
            WorkspaceMember.user_id == auto.user_id,
        )
    )
    assert member is not None
    db.delete(member)
    db.commit()
    assert identity() is False
    setup = client.get("/api/autopipe/setup", headers=admin.headers).json()
    assert any("구성원이 아닙니다" in one for one in setup["problems"])
    db.add(
        WorkspaceMember(workspace_id=auto.workspace_id, user_id=auto.user_id, role="member")
    )
    db.commit()
    assert identity() is True
    # 게이트웨이 위임이 꺼지면 — 거짓(서비스 신원이 닿을 길이 없다).
    settings = get_settings()
    secret = settings.heax_sso_secret
    settings.heax_sso_secret = ""
    try:
        assert identity() is False
    finally:
        settings.heax_sso_secret = secret
    # 이메일 설정이 비면 — 아무도 서비스 계정이 아니다(기본 설치는 늘 거짓).
    settings.autopipe_service_email = ""
    assert (
        client.get("/api/autopipe/catalog", headers=admin.headers).json()["service_identity"]
        is False
    )


# --- auto_check(SB-AP2) -----------------------------------------------------------------


def _tree(*roots: Path) -> set[tuple[str, int, int]]:
    found: set[tuple[str, int, int]] = set()
    for root in roots:
        if not root.exists():
            continue
        for path in root.rglob("*"):
            stat = path.stat()
            found.add((str(path), stat.st_size, stat.st_mtime_ns))
    return found


_COUNTED = (
    AutoRun,
    AutoProfile,
    AutoProfileVersion,
    Simulation,
    Job,
    AuditEntry,
    AccessLog,
    RequestTiming,
)


def _counts(db: Session) -> dict[str, int]:
    db.expire_all()
    return {
        model.__tablename__: int(db.scalar(select(func.count()).select_from(model)) or 0)
        for model in _COUNTED
    }


def test_auto_check_은_입력을_돌려주고_아무것도_바꾸지_않는다(
    client: TestClient, admin: Signed, auto: Auto, db: Session
) -> None:
    """계약 4절 시험 2 — DB · 큐 · 파일을 하나도 바꾸지 않는다(감사 · 접근 로그 · 요청 시간
    기록까지). 토큰의 마지막 사용 시각(인증이 모든 요청에 적는다)만 뺀다."""
    profile = _profile(client, admin)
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
        by_service = _check(client, auto.headers, profile["slug"], _upstream(study_id))
        by_admin = _check(client, admin.headers, profile["slug"], _upstream(study_id))
        writer.flush()
    finally:
        event.remove(engine, "before_cursor_execute", seen)

    assert by_service == by_admin
    assert by_service["ready"] is True and by_service["missing"] == []
    assert by_service["inputs"] == [
        {"kind": "compcore_study", "ref": study_id, "sha256": autopipe.folder_hash(folder)},
        {
            "kind": policy.INPUT_PROFILE_KIND,
            "ref": f"{profile['slug']}@1",
            "sha256": profile["current"]["content_sha256"],
        },
    ]
    # 폴더 해시는 study.json + manifest.csv 의 바이트다(ADR 0018).
    digest = hashlib.sha256()
    for name in ("study.json", "manifest.csv"):
        digest.update(name.encode() + b"\0" + (folder / name).read_bytes() + b"\0")
    assert by_service["inputs"][0]["sha256"] == digest.hexdigest()

    # 엿보기가 실제로 문장을 보고 있다 — 토큰의 마지막 사용 시각은 늘 적힌다.
    assert any("personal_access_tokens" in one for one in writes), writes
    others = [one for one in writes if "personal_access_tokens" not in one]
    assert others == [], others
    assert _counts(db) == before
    assert _tree(auto.root, Path(os.environ["FILESTORE_DIR"])) == files


def test_auto_check_은_빠진_것을_계약의_낱말로_말한다(
    client: TestClient, admin: Signed, member: Signed, auto: Auto
) -> None:
    profile = _profile(client, admin)
    slug = profile["slug"]
    _folder, study_id = _study(auto)
    _other_folder, other_id = _study(auto)

    # 앞 단계 봉투에 스터디가 없다 · 둘이다 — input/compcore_study.
    assert _missing(_check(client, auto.headers, slug, None)) == {("input", "compcore_study")}
    two = _check(client, auto.headers, slug, _upstream(study_id, other_id))
    assert _missing(two) == {("input", "compcore_study")} and "둘 이상" in str(two)
    # 공유 폴더에 없는 스터디 — infra.
    gone = _check(client, auto.headers, slug, _upstream(uuid.uuid4().hex))
    assert _missing(gone) == {("infra", "doe_folder")}
    # 과제 key 를 모르면 지어내지 않는다(계약 4절 시험 5).
    unknown = _check(
        client,
        auto.headers,
        slug,
        _upstream(study_id),
        subject={"project": None, "revision": ""},
    )
    assert _missing(unknown) == {("project_key", "project")}
    assert unknown["ready"] is False
    # 개발 단계는 쓰지 않아 막지 않는다 — PLM 에 그 칸이 없다(2026-12-19).
    # null 이어도 걸 수 있다.
    no_stage = _check(
        client,
        auto.headers,
        slug,
        _upstream(study_id),
        subject={"project": SUBJECT["project"], "revision": None},
    )
    assert no_stage["ready"] is True and no_stage["missing"] == [], no_stage
    # 꺼진 · 없는 profile — input/profile.
    off = _profile(client, admin, enable=False)
    assert _missing(_check(client, auto.headers, off["slug"], _upstream(study_id))) == {
        ("input", "profile")
    }
    # 기준의 열이 이 스터디의 해석(모달)에서는 안 난다 — input/criteria.
    static_only = _profile(
        client,
        admin,
        criteria=[{**CRITERION, "column": "max_mpa", "op": "<=", "unit": "MPa"}],
    )
    wrong = _check(client, auto.headers, static_only["slug"], _upstream(study_id))
    assert _missing(wrong) == {("input", "criteria")} and "max_mpa" in str(wrong)
    # 사람(시스템 관리자가 아닌)은 확인할 수 없다 — permission.
    assert _missing(_check(client, member.headers, slug, _upstream(study_id))) == {
        ("permission", "service_account")
    }
    # 다 갖추면 ready.
    assert _check(client, auto.headers, slug, _upstream(study_id))["ready"] is True


def test_CompCore_가_적은_과제와_다르면_막는다(
    client: TestClient, admin: Signed, auto: Auto
) -> None:
    """CompCore 가 `study.json` 에 자동 실행의 과제를 적었고 받은 과제와 글자가 다르면 막는다
    (칸이 없으면 건너뛴다 — 위의 시험들)."""
    profile = _profile(client, admin)
    _folder, same = _study(auto, project="FAKE-TASK-001")
    _folder, other = _study(auto, project="FAKE-TASK-002")
    assert _check(client, auto.headers, profile["slug"], _upstream(same))["ready"] is True
    refused = _check(client, auto.headers, profile["slug"], _upstream(other))
    assert _missing(refused) == {("input", "compcore_study")}
    assert "FAKE-TASK-002" in str(refused)


def test_못_읽는_폴더는_infra(client: TestClient, admin: Signed, auto: Auto) -> None:
    profile = _profile(client, admin)
    folder, study_id = _study(auto)
    manifest = folder / "manifest.csv"
    manifest.chmod(0)
    try:
        if os.access(manifest, os.R_OK):  # pragma: no cover - 관리자 권한으로 돌면 읽힌다
            pytest.skip("이 계정은 권한을 지운 파일도 읽는다")
        got = _check(client, auto.headers, profile["slug"], _upstream(study_id))
    finally:
        manifest.chmod(0o644)
    assert _missing(got) == {("infra", "doe_folder")}


def test_남이_건_스터디는_받지_않는다(
    client: TestClient, admin: Signed, member: Signed, auto: Auto
) -> None:
    """남의 작업을 가져다 쓰지 않는다(규격 SB-AP2) — 사람이 먼저 건 스터디는 input."""
    profile = _profile(client, admin)
    folder, study_id = _study(auto)
    made = client.post(
        "/api/simulations/doe/import",
        json={"path": str(folder), "spec": MODAL, "workspace_slug": member.workspace},
        headers=member.headers,
    )
    assert made.status_code == 201, made.text
    taken = _check(client, auto.headers, profile["slug"], _upstream(study_id))
    assert _missing(taken) == {("input", "compcore_study")}
    assert "이미 해석을 건 스터디" in str(taken) and "member" in str(taken)


def test_STE_profile_은_서비스_계정의_STE_사용_허용을_확인에서_말한다(
    client: TestClient,
    admin: Signed,
    auto: Auto,
    db: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """2026-12-20 사용자 결정 — STE 는 시스템 관리자가 허용한 계정만 쓴다(서비스 계정도).
    **걸 때 실패하지 않고 확인에서 말한다** — 설정이 없으면 박스의 일(`infra`), 허용이 없으면
    시스템 관리자의 일(`permission`). 허용하면 빠진 것이 없다(전에는 STE 를 통째로 막았다)."""
    _folder, study_id = _study(auto)
    on_ste = _profile(client, admin, spec={**MODAL, "solver": "calculix", "solve_on": "ste"})
    settings = get_settings()

    monkeypatch.setattr(settings, "ste_sso_secret", "")
    got = _check(client, auto.headers, on_ste["slug"], _upstream(study_id))
    assert ("infra", "solve_on") in _missing(got)
    assert ("permission", "solve_on") not in _missing(got), "설정이 먼저다"

    monkeypatch.setattr(settings, "ste_base_url", "http://ste.test/ste")
    monkeypatch.setattr(settings, "ste_sso_secret", "ste-secret")
    got = _check(client, auto.headers, on_ste["slug"], _upstream(study_id))
    assert ("permission", "solve_on") in _missing(got)
    why = next(one["why"] for one in got["missing"] if one["name"] == "solve_on")
    assert "관리 › 계정" in why and "서비스 계정" in why
    assert [one["name"] for one in got["missing"]].count("solve_on") == 1, "한 번만 적는다"
    assert got["ready"] is False

    db.execute(update(User).where(User.id == auto.user_id).values(ste_allowed=True))
    db.commit()
    got = _check(client, auto.headers, on_ste["slug"], _upstream(study_id))
    assert not any(name == "solve_on" for _kind, name in _missing(got)), got["missing"]


def test_부서_밖의_서비스_계정은_permission(
    client: TestClient, admin: Signed, auto: Auto, db: Session
) -> None:
    _folder, study_id = _study(auto)
    plain = _profile(client, admin)
    db.query(WorkspaceMember).filter(
        WorkspaceMember.workspace_id == auto.workspace_id,
        WorkspaceMember.user_id == auto.user_id,
    ).delete()
    db.commit()
    got = _check(client, auto.headers, plain["slug"], _upstream(study_id))
    assert _missing(got) == {("permission", "service_account")}


# --- auto_submit(SB-AP3) ----------------------------------------------------------------


def test_같은_idem_key_는_실행_하나이고_작업은_서비스_계정_명의다(
    client: TestClient, admin: Signed, member: Signed, auto: Auto, db: Session
) -> None:
    """계약 4절 시험 1 — 같은 키로 다시 부르면 새로 내지 않고 같은 run_ref 를 created
    false 로."""
    profile = _profile(client, admin)
    _folder, study_id = _study(auto)
    key = _key()
    first = _submit(client, auto, profile["slug"], study_id, key)
    assert first["state"] == "queued" and first["created"] is True
    second = _submit(client, auto, profile["slug"], study_id, key)
    assert second["run_ref"] == first["run_ref"] and second["created"] is False
    assert (
        db.scalar(select(func.count()).select_from(AutoRun).where(AutoRun.idem_key == key))
        == 1
    )

    run = _imported(db, first["run_ref"])
    assert run.imported_at is not None
    assert run.subject == SUBJECT
    jobs = _jobs(db, first["run_ref"])
    assert sorted(int(one.source_meta["point"]) for one in jobs) == [1, 2, 3]
    for job in jobs:
        assert job.requested_by_id == auto.user_id
        assert job.owner_workspace_id == auto.workspace_id
    # 작업 응답에 자동 실행 표시 — 2단계 화면이 「자동」 배지를 단다.
    shown = client.get(f"/api/simulations/{jobs[0].id}", headers=admin.headers)
    assert shown.status_code == 200 and shown.json()["auto_run_id"] == first["run_ref"]

    # 다 끝난 뒤에 같은 키 — 그대로(가져오기를 다시 걸지 않는다).
    third = _submit(client, auto, profile["slug"], study_id, key)
    assert third == {"run_ref": first["run_ref"], "state": "done", "created": False}
    imports = db.scalar(
        select(func.count())
        .select_from(Job)
        .where(
            Job.kind == policy.IMPORT_JOB_KIND, Job.params["run_id"].astext == first["run_ref"]
        )
    )
    assert imports == 1 and len(_jobs(db, first["run_ref"])) == 3

    # 키의 꼴 · 부른 사람 · 입력 부족.
    bad = client.post(
        "/api/autopipe/runs",
        json={"subject": SUBJECT, "profile": profile["slug"], "idem_key": "A" * 64},
        headers=auto.headers,
    )
    assert bad.status_code == 400 and bad.json()["error"]["details"]["reason"] == "bad_request"
    human = client.post(
        "/api/autopipe/runs",
        json={"subject": SUBJECT, "profile": profile["slug"], "idem_key": _key()},
        headers=member.headers,
    )
    assert human.status_code == 403
    assert human.json()["error"]["details"]["reason"] == "permission"
    lacking = client.post(
        "/api/autopipe/runs",
        json={"subject": SUBJECT, "profile": profile["slug"], "idem_key": _key()},
        headers=auto.headers,
    )
    assert lacking.status_code == 409
    details = lacking.json()["error"]["details"]
    assert details["reason"] == "not_ready"
    assert {"kind": "input", "name": "compcore_study"}.items() <= details["missing"][0].items()


def test_같은_idem_key_가_동시에_두_번_와도_실행은_하나다(
    client: TestClient,
    admin: Signed,
    auto: Auto,
    db: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """둘 다 「없다」 를 본 뒤에 넣게 맞춘다 — 유일 색인이 하나만 남기고, 진 쪽은 이긴 줄을
    created false 로 돌려준다."""
    profile = _profile(client, admin)
    _folder, study_id = _study(auto)
    key = _key()
    real = autopipe._find_run
    gate = threading.Barrier(2, timeout=30)
    mine = threading.local()

    def racing(session: Session, idem_key: str) -> AutoRun | None:
        found = real(session, idem_key)
        if not getattr(mine, "waited", False):
            mine.waited = True
            gate.wait()
        return found

    monkeypatch.setattr(autopipe, "_find_run", racing)
    body = AutoSubmitIn(
        subject=SUBJECT, profile=profile["slug"], idem_key=key, upstream=_upstream(study_id)
    )
    answers: list[AutoSubmitOut] = []
    failures: list[BaseException] = []

    def call() -> None:
        with SessionLocal() as session:
            caller = session.get(User, auto.user_id)
            assert caller is not None
            try:
                answers.append(autopipe.submit(session, caller=caller, body=body))
            except BaseException as failure:  # 스레드의 실패를 시험으로 옮긴다
                failures.append(failure)

    threads = [threading.Thread(target=call) for _ in range(2)]
    for one in threads:
        one.start()
    for one in threads:
        one.join(60)
    assert failures == []
    assert sorted(one.created for one in answers) == [False, True]
    assert len({one.run_ref for one in answers}) == 1
    db.expire_all()
    assert (
        db.scalar(select(func.count()).select_from(AutoRun).where(AutoRun.idem_key == key))
        == 1
    )
    imports = db.scalar(
        select(func.count())
        .select_from(Job)
        .where(
            Job.kind == policy.IMPORT_JOB_KIND,
            Job.params["run_id"].astext == answers[0].run_ref,
        )
    )
    assert imports == 1


def test_가져오기가_끊겨도_같은_idem_key_로_이어_가고_작업은_겹치지_않는다(
    client: TestClient,
    admin: Signed,
    auto: Auto,
    db: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """규격 02 의 3절 시험 1 — 세 번째 점에서 가져오기가 멎었다. 같은 키로 다시 부르면 이어
    가고, 이 실행이 이미 건 점은 다시 걸지 않는다."""
    profile = _profile(client, admin)
    _folder, study_id = _study(auto)
    key = _key()
    first = _submit(client, auto, profile["slug"], study_id, key)
    ref = first["run_ref"]
    real_create = simulations_services.create
    made: list[uuid.UUID] = []

    def flaky(*args: Any, **kwargs: Any) -> Simulation:
        if len(made) == 2:
            raise RuntimeError("시험 — 세 번째 점에서 워커가 멎었다")
        simulation = real_create(*args, **kwargs)
        made.append(simulation.id)
        return simulation

    monkeypatch.setattr(simulations_services, "create", flaky)
    run = _imported(db, ref)
    assert run.imported_at is None and len(_jobs(db, ref)) == 2
    stopped = _status(client, auto.headers, ref)
    assert stopped["state"] == "failed" and "가져오기 실패" in stopped["detail"]

    monkeypatch.setattr(simulations_services, "create", real_create)
    again = _submit(client, auto, profile["slug"], study_id, key)
    assert again == {"run_ref": ref, "state": "queued", "created": False}
    run = _imported(db, ref)
    assert run.imported_at is not None
    numbers = [int(one.source_meta["point"]) for one in _jobs(db, ref)]
    assert sorted(numbers) == [1, 2, 3], numbers
    assert _status(client, auto.headers, ref)["state"] == "done"


def test_그_사이_남이_건_점은_이_실행의_것으로_세지_않는다(
    client: TestClient,
    admin: Signed,
    member: Signed,
    auto: Auto,
    db: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """「이미 가져온 점」 거절을 성공으로 보는 것은 그 점이 **이 실행의 것일 때만**이다 — 멎은
    사이 사람이 건 점은 걸지 못한 점으로 남는다. 형상은 있는데 SimEngBay 쪽 사정으로 못 건
    점이라 「못 푼 점」 이다 — 만족하는 점이 없으면 fail 이 아니라 unknown(사용자 결정 D2)."""
    profile = _profile(client, admin)
    folder, study_id = _study(auto)
    key = _key()
    ref = _submit(client, auto, profile["slug"], study_id, key)["run_ref"]
    real_create = simulations_services.create
    made: list[uuid.UUID] = []

    def flaky(*args: Any, **kwargs: Any) -> Simulation:
        if len(made) == 2:
            raise RuntimeError("시험 — 멎었다")
        simulation = real_create(*args, **kwargs)
        made.append(simulation.id)
        return simulation

    monkeypatch.setattr(simulations_services, "create", flaky)
    _imported(db, ref)
    monkeypatch.setattr(simulations_services, "create", real_create)
    # 멎은 사이 사람이 같은 폴더를 가져와 3번 점을 걸었다.
    human = client.post(
        "/api/simulations/doe/import",
        json={"path": str(folder), "spec": MODAL, "workspace_slug": member.workspace},
        headers=member.headers,
    )
    assert human.status_code == 201, human.text
    assert len(human.json()["created"]) == 1

    _submit(client, auto, profile["slug"], study_id, key)
    run = _imported(db, ref)
    assert sorted(int(one.source_meta["point"]) for one in _jobs(db, ref)) == [1, 2]
    assert sorted(int(one["number"]) for one in run.skipped) == [3, 4]
    # 형상 실패(4번)만 표시가 붙는다 — 남이 건 3번은 형상이 있는 점이다.
    flagged = {
        int(one["number"]): one.get(policy.SKIPPED_CAD_FAILED, False) for one in run.skipped
    }
    assert flagged == {3: False, 4: True}
    _settle(db, ref, {1: {"hz": 100.0, "kg": 0.1}, 2: {"hz": 120.0, "kg": 0.2}})
    result = _result(client, auto.headers, ref)
    assert any(one.startswith("p0003 걸지 못함") for one in result["notes"]), result["notes"]
    assert result["verdict"] == "unknown"
    metrics = {one["name"]: one["value"] for one in result["metrics"]}
    assert metrics == {"points_total": 3, "points_done": 2, "points_feasible": 0}
    assert any(
        "못 푼 점이 1개 있어 fail 로 정하지 않았습니다" in one for one in result["notes"]
    )


# --- auto_status(SB-AP4) ----------------------------------------------------------------


def test_상태는_이_실행의_작업만_세고_계약의_다섯_낱말로_답한다(
    client: TestClient,
    admin: Signed,
    member: Signed,
    auto: Auto,
    db: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """규격 SB-AP4 의 표 — 가져오는 중 · 대기 → queued, 하나라도 돌면 running, 모두 끝났고
    하나라도 done 이면 done, 모두 실패면 failed, 모두 취소면 cancelled(**canceled 는 내지
    않는다** — 규격 02 의 3절 시험 5)."""
    profile = _profile(client, admin)
    folder, study_id = _study(auto)
    ref = _submit(client, auto, profile["slug"], study_id)["run_ref"]
    waiting = _status(client, auto.headers, ref)
    assert waiting["state"] == "queued" and waiting["progress"] == 0.0
    assert ISO_UTC.fullmatch(waiting["updated_at"])

    monkeypatch.setattr(get_settings(), "jobs_inline", False)  # 해석은 대기로 남는다
    _imported(db, ref)
    assert _status(client, auto.headers, ref)["state"] == "queued"
    _settle(db, ref, {1: {"status": "solving"}})
    running = _status(client, auto.headers, ref)
    assert running["state"] == "running" and running["progress"] == 0.0
    _settle(db, ref, {1: {"status": "done", "hz": 160.0, "kg": 0.2}})
    assert _status(client, auto.headers, ref)["progress"] == pytest.approx(1 / 3, abs=1e-3)

    seen: set[str] = set()
    for statuses, expected in (
        (("canceled", "canceled", "canceled"), "cancelled"),
        (("failed", "failed", "canceled"), "failed"),
        (("done", "failed", "canceled"), "done"),
    ):
        _settle(db, ref, {n + 1: {"status": one} for n, one in enumerate(statuses)})
        got = _status(client, auto.headers, ref)
        assert got["state"] == expected, (statuses, got)
        assert got["progress"] == 1.0
        seen.add(got["state"])
    assert "canceled" not in seen
    _settle(db, ref, {1: {"status": "failed", "why": "메시를 만들지 못했습니다"}})
    _settle(db, ref, {2: {"status": "failed"}, 3: {"status": "failed"}})
    failed_detail = _status(client, auto.headers, ref)["detail"]
    assert "메시를 만들지 못했습니다" in failed_detail

    # 사람이 실패한 점을 다시 가져와도 이 실행의 상태에 섞이지 않는다(`RETRYABLE_BY_IMPORT`).
    _settle(db, ref, {1: {"status": "done", "hz": 160.0, "kg": 0.2}})
    human = client.post(
        "/api/simulations/doe/import",
        json={"path": str(folder), "spec": MODAL, "workspace_slug": admin.workspace},
        headers=admin.headers,
    )
    assert human.status_code == 201, human.text
    assert len(human.json()["created"]) == 2  # 실패한 2 · 3번 점
    assert len(_jobs(db, ref)) == 3
    assert _status(client, auto.headers, ref)["state"] == "done"
    # 읽기 도구는 서비스 계정과 시스템 관리자만 — 사람은 못 부른다.
    assert _status(client, admin.headers, ref)["state"] == "done"
    refused = client.get(f"/api/autopipe/runs/{ref}/status", headers=member.headers)
    assert refused.status_code == 403
    assert refused.json()["error"]["details"]["reason"] == "permission"
    nobody = client.get(f"/api/autopipe/runs/{uuid.uuid4()}/status", headers=auto.headers)
    assert nobody.status_code == 404
    assert nobody.json()["error"]["details"]["reason"] == "not_found"


def test_걸_점이_하나도_없던_실행은_done_이_아니다(
    client: TestClient, admin: Signed, member: Signed, auto: Auto, db: Session
) -> None:
    """빈 스터디를 done 으로 답하지 않는다(규격 SB-AP4) — 확인한 뒤 가져오기 전에 사람이 다
    걸었다."""
    profile = _profile(client, admin)
    folder, study_id = _study(auto)
    ref = _submit(client, auto, profile["slug"], study_id)["run_ref"]
    human = client.post(
        "/api/simulations/doe/import",
        json={"path": str(folder), "spec": MODAL, "workspace_slug": member.workspace},
        headers=member.headers,
    )
    assert human.status_code == 201, human.text
    run = _imported(db, ref)
    assert run.imported_at is not None and _jobs(db, ref) == []
    got = _status(client, auto.headers, ref)
    assert got["state"] == "failed" and "걸 수 있는 설계점이 없었습니다" in got["detail"]
    refused = client.get(f"/api/autopipe/runs/{ref}/result", headers=auto.headers)
    assert refused.status_code == 409
    assert refused.json()["error"]["details"] == {"reason": "not_done", "state": "failed"}


# --- auto_result(SB-AP5) · 게시(SB-AP6) ---------------------------------------------------


def test_결과는_study_analyze_와_같은_셈이고_끝나면_게시된다(
    client: TestClient,
    admin: Signed,
    member: Signed,
    auto: Auto,
    db: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """규격 02 의 3절 시험 6 — 추천점이 같은 조건의 study_analyze 와 같다. 실행이 끝나면 끝난
    작업이 게시되어 조직의 누구나 읽는다(사용자 결정 D3)."""
    monkeypatch.setattr(get_settings(), "public_url", "https://seb.test")
    profile = _profile(client, admin)
    slug = profile["slug"]
    folder, study_id = _study(auto)
    ref = _submit(client, auto, slug, study_id)["run_ref"]
    run = _imported(db, ref)
    # 모의 실행기로 그 자리에서 끝났다 → 가져오기의 끝에서 게시했다.
    assert run.finished_at is not None
    jobs = _jobs(db, ref)
    assert jobs and all(one.status == "done" and one.published_at for one in jobs)
    seen = client.get(f"/api/simulations/{jobs[0].id}", headers=member.headers)
    assert seen.status_code == 200 and seen.json()["auto_run_id"] == ref
    published = db.scalars(
        select(AuditEntry).where(AuditEntry.action == simulations_services.STUDY_PUBLISHED)
    ).all()
    assert any((one.changes or {}).get("auto_run") == ref for one in published)

    _settle(
        db,
        ref,
        {
            1: {"hz": 120.0, "kg": 0.2},
            2: {"hz": 180.0, "kg": 0.3},
            3: {"hz": 250.0, "kg": 0.5},
        },
    )
    assert _status(client, auto.headers, ref)["state"] == "done"
    result = _result(client, auto.headers, ref)
    assert result["run_ref"] == ref and result["subject"] == SUBJECT
    assert result["profile"] == slug and result["verdict"] == "pass"
    metrics = {one["name"]: one for one in result["metrics"]}
    # 4번 점은 CompCore 가 형상을 못 만든 점 — 해석 대상이 아니라 설계점 수에서 빠진다.
    assert metrics["points_total"] == {
        "name": "points_total",
        "label": "설계점",
        "unit": "개",
        "value": 3,
    }
    assert metrics["points_done"]["value"] == 3 and metrics["points_feasible"]["value"] == 2
    assert metrics["best_point"]["value"] == 2 and metrics["best_point"]["unit"] == "번"
    hz = metrics["best_first_elastic_hz"]
    assert (hz["value"], hz["unit"], hz["limit"]) == (180.0, "Hz", 150.0)
    assert hz["limit_source"] == SOURCE and hz["verdict"] == "pass"
    kg = metrics["best_mass_kg"]
    assert (kg["value"], kg["unit"]) == (0.3, "kg") and "limit" not in kg

    # 같은 조건의 study_analyze(화면의 「다변수」 탭과 같은 셈).
    analysis = client.get(
        f"/api/simulations/studies/{study_id}/analysis",
        params={"objective": "mass_kg", "goal": "min", "where": ["first_elastic_hz>=150.0"]},
        headers=admin.headers,
    )
    assert analysis.status_code == 200, analysis.text
    choice = analysis.json()["choice"]
    assert choice["best"]["number"] == metrics["best_point"]["value"]
    assert choice["feasible"] == metrics["points_feasible"]["value"]
    assert choice["best"]["values"]["mass_kg"] == kg["value"]
    assert choice["best"]["values"]["first_elastic_hz"] == hz["value"]

    assert result["artifacts"] == [
        {"kind": policy.RESULT_STUDY_KIND, "location": study_id},
        {"kind": "url", "location": f"https://seb.test/simulations/studies/{study_id}"},
    ]
    assert result["inputs"] == [
        {"kind": "compcore_study", "ref": study_id, "sha256": autopipe.folder_hash(folder)}
    ]
    notes = result["notes"]
    assert notes[0] == policy.NOTE_RECOMMENDATION
    assert f"p0004 {policy.NOTE_CAD_FAILED}: 형상 평가 실패: 벽이 판을 넘습니다" in notes
    assert any(f"profile {slug} 판 1" in one for one in notes)
    assert policy.NOTE_FREQUENCY not in notes
    assert len(json.dumps(result, ensure_ascii=False)) < 1_000_000

    # profile 을 고쳐도 이미 낸 실행은 옛 판으로 판정한다.
    changed = client.patch(
        f"/api/autopipe/profiles/{slug}",
        json={"criteria": [{**CRITERION, "value": 200}]},
        headers=admin.headers,
    )
    assert changed.json()["version"] == 2
    again = _result(client, auto.headers, ref)
    assert {one["name"]: one for one in again["metrics"]}["best_first_elastic_hz"][
        "limit"
    ] == 150
    assert any(f"profile {slug} 판 1" in one for one in again["notes"])


def test_모든_점이_풀리고_만족하는_점이_없으면_fail_추천점은_뺀다(
    client: TestClient, admin: Signed, auto: Auto, db: Session
) -> None:
    profile = _profile(client, admin, criteria=[{**CRITERION, "value": 1000}])
    _folder, study_id = _study(auto, drop_failed=True)
    ref = _submit(client, auto, profile["slug"], study_id)["run_ref"]
    _imported(db, ref)
    _settle(db, ref, {n: {"hz": 100.0 * n, "kg": 0.1 * n} for n in (1, 2, 3)})
    result = _result(client, auto.headers, ref)
    assert result["verdict"] == "fail"
    names = {one["name"] for one in result["metrics"]}
    assert names == {"points_total", "points_done", "points_feasible"}
    assert not any(one.startswith("best_") for one in names)
    assert "기준을 만족하는 점이 없어 추천점이 없습니다." in result["notes"]
    assert policy.NOTE_RECOMMENDATION not in result["notes"]


def test_형상을_못_만든_점은_대상에서_빠지고_나머지가_다_풀렸는데_만족하는_점이_없으면_fail(
    client: TestClient, admin: Signed, auto: Auto, db: Session
) -> None:
    """D2 의 풀이(2026-12-19) — CompCore 가 형상을 못 만든 점은 해석 대상이 아니다. 설계점
    수(`points_total`)에도 「못 푼 점」 에도 들지 않고 notes 에 「형상 생성 실패(CompCore)」
    로만 남는다(규격의 예시도 CompCore 48점 중 1점 실패를 47 로 센다)."""
    profile = _profile(client, admin, criteria=[{**CRITERION, "value": 1000}])
    _folder, study_id = _study(auto)  # 픽스처의 4번 점은 CAD 가 못 만든 점이다
    ref = _submit(client, auto, profile["slug"], study_id)["run_ref"]
    run = _imported(db, ref)
    assert [(one["number"], one.get(policy.SKIPPED_CAD_FAILED)) for one in run.skipped] == [
        (4, True)
    ]
    _settle(db, ref, {n: {"hz": 100.0 * n, "kg": 0.1 * n} for n in (1, 2, 3)})
    result = _result(client, auto.headers, ref)
    assert result["verdict"] == "fail"
    metrics = {one["name"]: one["value"] for one in result["metrics"]}
    assert metrics == {"points_total": 3, "points_done": 3, "points_feasible": 0}
    notes = result["notes"]
    assert f"p0004 {policy.NOTE_CAD_FAILED}: 형상 평가 실패: 벽이 판을 넘습니다" in notes
    assert not any("걸지 못함" in one or "fail 로 정하지 않았습니다" in one for one in notes)


def test_만족하는_점이_없는데_못_푼_점이_있으면_unknown_이고_실패는_notes_에(
    client: TestClient,
    admin: Signed,
    member: Signed,
    auto: Auto,
    db: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """규격 02 의 3절 시험 2 · 4 — 일부가 실패해도 스터디는 done 이고 까닭은 notes 에, 만족하는
    점이 없는데 못 푼 점이 있으면 unknown. 게시는 끝난 작업만, 데이터 워커의 차례에서 — 읽기
    도구는 쓰지 않는다."""
    profile = _profile(client, admin, criteria=[{**CRITERION, "value": 1000}])
    _folder, study_id = _study(auto, drop_failed=True)
    ref = _submit(client, auto, profile["slug"], study_id)["run_ref"]
    monkeypatch.setattr(get_settings(), "jobs_inline", False)
    run = _imported(db, ref)
    assert run.finished_at is None
    _settle(
        db,
        ref,
        {
            1: {"hz": 120.0, "kg": 0.2},
            2: {"hz": 180.0, "kg": 0.3},
            3: {"status": "failed", "why": "CalculiX 가 수렴하지 않았습니다"},
        },
    )
    status = _status(client, auto.headers, ref)
    assert status["state"] == "done" and status["progress"] == 1.0
    result = _result(client, auto.headers, ref)
    assert result["verdict"] == "unknown"
    assert any(
        one.startswith("p0003 해석 실패") and "수렴하지 않았습니다" in one
        for one in result["notes"]
    )
    assert any("fail 로 정하지 않았습니다" in one for one in result["notes"])
    # 읽기 도구(상태 · 결과)는 게시하지 않았다.
    jobs = _jobs(db, ref)
    assert all(one.published_at is None for one in jobs)
    assert _run(db, ref).finished_at is None
    hidden = client.get(f"/api/simulations/{jobs[0].id}", headers=member.headers)
    assert hidden.status_code != 200

    # 데이터 워커의 차례 — 끝난 작업만 게시하고 실행을 「끝남」 으로.
    with SessionLocal() as session:
        assert autopipe.finish_runs(session) >= 1
    jobs = _jobs(db, ref)
    published = {int(one.source_meta["point"]): one.published_at is not None for one in jobs}
    assert published == {1: True, 2: True, 3: False}
    assert _run(db, ref).finished_at is not None
    assert (
        client.get(f"/api/simulations/{jobs[0].id}", headers=member.headers).status_code == 200
    )


def test_기준이_없으면_unknown_이고_공진_요구는_판정에_안_든다(
    client: TestClient, admin: Signed, auto: Auto, db: Session
) -> None:
    """규격 02 의 3절 시험 3 — 기준 없는 profile 은 늘 unknown. 스터디에 공진 요구가 있으면
    「자동 판정은 profile 기준만 썼다」 를 싣는다. 공개 주소를 모르면 url 항목을 뺀다."""
    profile = _profile(client, admin, criteria=[], objective=None)
    _folder, study_id = _study(auto)
    ref = _submit(client, auto, profile["slug"], study_id)["run_ref"]
    _imported(db, ref)
    db.add(
        StudyFrequencyRequirement(
            study_id=study_id, rows=[{"kind": "target", "mode": 1, "target_hz": 200}]
        )
    )
    db.commit()
    result = _result(client, auto.headers, ref)
    assert result["verdict"] == "unknown"
    assert {one["name"] for one in result["metrics"]} == {"points_total", "points_done"}
    assert "profile 에 판정 기준이 없어 판정은 unknown 입니다." in result["notes"]
    assert policy.NOTE_FREQUENCY in result["notes"]
    assert result["artifacts"] == [{"kind": policy.RESULT_STUDY_KIND, "location": study_id}]


# --- 엔진에 답한 실행의 셈은 바뀌지 않는다 ----------------------------------------------
# 엔진은 끝 상태(done · failed · cancelled)를 받은 run_ref 를 다시 묻지 않는다 — 다시 돌릴 때는
# 규칙의 새 판 → 새 idem_key → 새 실행이다. 그 뒤에 이쪽의 셈이 바뀌면 둘의 기록이 갈린다.


def test_자동_실행의_작업은_그_자리에서_다시_걸지_않는다(
    client: TestClient,
    admin: Signed,
    auto: Auto,
    db: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """같은 줄을 다시 돌리면 실행의 표시가 남아 끝난 실행이 다시 「진행 중」 이 된다 — 409
    (SIMULATIONS-0049). 「이 서버에서 다시」(풀 곳 바꾸기)도 같은 길이다. 사람의 「DOE 다시
    가져오기」 는 표시 없는 새 작업이라 지금처럼 된다."""
    monkeypatch.setattr(get_settings(), "jobs_inline", False)  # 해석은 대기로 남는다
    profile = _profile(client, admin)
    folder, study_id = _study(auto)
    ref = _submit(client, auto, profile["slug"], study_id)["run_ref"]
    _imported(db, ref)
    _settle(
        db,
        ref,
        {
            1: {"hz": 160.0, "kg": 0.2},
            2: {"status": "failed", "why": "메시를 만들지 못했습니다"},
            3: {"hz": 170.0, "kg": 0.3},
        },
    )
    answered = _status(client, auto.headers, ref)
    assert answered["state"] == "done"
    result = _result(client, auto.headers, ref)
    failed = next(one for one in _jobs(db, ref) if one.status == "failed")

    for body in (None, {"solve_on": "local"}):
        refused = client.post(
            f"/api/simulations/{failed.id}/retry", json=body, headers=admin.headers
        )
        assert refused.status_code == 409, refused.text
        error = refused.json()["error"]
        assert error["code"].endswith("SIMULATIONS-0049")
        assert error["details"] == {"auto_run": ref}
        assert "DOE 를 다시 가져오면" in error["message"]
    db.expire_all()
    again = db.get(Simulation, failed.id)
    assert again is not None and again.status == "failed"
    assert _status(client, auto.headers, ref) == answered
    assert _result(client, auto.headers, ref) == result

    # 사람의 「DOE 다시 가져오기」 는 그대로 — 실패한 점을 표시 없는 새 작업으로 건다.
    human = client.post(
        "/api/simulations/doe/import",
        json={"path": str(folder), "spec": MODAL, "workspace_slug": admin.workspace},
        headers=admin.headers,
    )
    assert human.status_code == 201, human.text
    assert len(human.json()["created"]) == 1
    retaken = db.get(Simulation, uuid.UUID(human.json()["created"][0]))
    assert retaken is not None and simulations_services.auto_run_of(retaken) is None
    assert _status(client, auto.headers, ref) == answered
    assert _result(client, auto.headers, ref) == result


def test_모드_수를_바꿔_다시_건_새_작업은_사람의_것이고_실행의_답은_그대로다(
    client: TestClient, admin: Signed, auto: Auto, db: Session
) -> None:
    """「모드 수 바꿔 다시 걸기」 는 옛 작업의 표시를 옮기지 않는다 — 옮기면 그 실행이 새
    작업을 제 것으로 세어 엔진에 답한 끝 상태 · 결과가 바뀐다. 옛 작업은 실행에 그대로
    남는다."""
    profile = _profile(client, admin)
    _folder, study_id = _study(auto)
    ref = _submit(client, auto, profile["slug"], study_id)["run_ref"]
    _imported(db, ref)  # 모의 실행기로 그 자리에서 끝난다
    answered = _status(client, auto.headers, ref)
    assert answered["state"] == "done"
    result = _result(client, auto.headers, ref)
    before = {one.id for one in _jobs(db, ref)}

    made = client.post(
        f"/api/simulations/studies/{study_id}/rerun", json={"modes": 8}, headers=admin.headers
    )
    assert made.status_code == 201, made.text
    created = [uuid.UUID(one) for one in made.json()["created"]]
    assert len(created) == 3
    db.expire_all()
    for one in created:
        job = db.get(Simulation, one)
        assert job is not None and simulations_services.auto_run_of(job) is None
        assert job.requested_by_id != auto.user_id  # 다시 건 사람의 작업이다
    assert {one.id for one in _jobs(db, ref)} == before
    assert _status(client, auto.headers, ref) == answered
    assert _result(client, auto.headers, ref) == result


# --- CompCore 의 공식 픽스처 ---------------------------------------------------------------

#: CompCore 가 엔진의 차례를 끝까지 돌려 실제로 내보낸 폴더와 그때의 답(CompCore v0.39.0 의
#: `fixtures/simengbay/` — 시각을 UTC 로 고쳐 다시 뽑은 `419b84e`, 2026-12-20 —
#: README-조건픽스처.md 의 「자동_형상DOE」).
CC_AUTO_FOLDER = Path(__file__).resolve().parents[1] / "fixtures" / "doe" / "자동_형상DOE"
CC_AUTO_ANSWERS = CC_AUTO_FOLDER.parent / "자동_형상DOE_답"


def test_CompCore_가_실제로_낸_폴더와_봉투로_확인_제출_결과까지_간다(
    client: TestClient, admin: Signed, auto: Auto, db: Session
) -> None:
    """가짜 봉투가 아니라 CompCore 의 `auto_result` 가 실제로 낸 봉투를 앞 단계로 받는다.
    봉투의 `compcore_study` 위치(스터디 id)로 공유 폴더에서 폴더를 찾고, `study.json` 의
    `auto.subject.project` 를 받은 과제와 견주고, 끝나면 받은 subject 를 글자까지 그대로
    돌려준다(규격 00 의 3.1)."""
    envelope = json.loads((CC_AUTO_ANSWERS / "auto_result.json").read_text(encoding="utf-8"))
    study = json.loads((CC_AUTO_FOLDER / "study.json").read_text(encoding="utf-8"))
    study_id = study["id"]
    assert envelope["artifacts"] == [{"kind": "compcore_study", "location": study_id}]
    # CompCore 가 공유 폴더에 놓은 이름 그대로(notes 의 「공유 폴더: …」). 찾기는 이름이 아니라
    # id 로 한다 — 이름에 `·` · 공백 자리의 밑줄이 있어도 된다.
    shared = next(one for one in envelope["notes"] if one.startswith("공유 폴더: "))
    folder = auto.root / shared.removeprefix("공유 폴더: ")
    shutil.copytree(CC_AUTO_FOLDER, folder)
    # 엔진이 다음 단계에 넘길 subject — CompCore 가 `refs.compcore`(작업 id)를 더했다.
    subject = envelope["subject"]
    upstream = {"geometry": envelope}
    profile = _profile(
        client,
        admin,
        spec={"recipe": "static", "solver": "calculix"},
        criteria=[],
        objective=None,
    )
    slug = profile["slug"]

    checked = _check(client, auto.headers, slug, upstream, subject=subject)
    assert checked["ready"] is True and checked["missing"] == [], checked
    digest = hashlib.sha256()
    for name in ("study.json", "manifest.csv"):
        digest.update(name.encode() + b"\0" + (folder / name).read_bytes() + b"\0")
    study_input = {"kind": "compcore_study", "ref": study_id, "sha256": digest.hexdigest()}
    assert checked["inputs"][0] == study_input

    # CompCore 가 study.json 에 적은 과제와 다른 과제로 부르면 막는다.
    other = _check(
        client, auto.headers, slug, upstream, subject={**subject, "project": "OTHER-TASK-002"}
    )
    assert _missing(other) == {("input", "compcore_study")}
    assert "FAKE-TASK-001" in json.dumps(other["missing"], ensure_ascii=False)

    got = client.post(
        "/api/autopipe/runs",
        json={"subject": subject, "profile": slug, "idem_key": _key(), "upstream": upstream},
        headers=auto.headers,
    )
    assert got.status_code == 200, got.text
    ref = got.json()["run_ref"]
    _imported(db, ref)
    jobs = _jobs(db, ref)
    assert sorted(int(one.source_meta["point"]) for one in jobs) == [1, 2]
    assert all(one.requested_by_id == auto.user_id for one in jobs)
    assert _status(client, auto.headers, ref)["state"] == "done"
    result = _result(client, auto.headers, ref)
    assert result["subject"] == subject and result["profile"] == slug
    assert result["verdict"] == "unknown"
    values = {one["name"]: one["value"] for one in result["metrics"]}
    assert values == {"points_total": 2, "points_done": 2}
    assert result["inputs"] == [study_input]
    assert result["artifacts"] == [{"kind": policy.RESULT_STUDY_KIND, "location": study_id}]


# --- 서비스 계정의 위임 토큰(규격 00 의 7절 공통 시험 6) -------------------------------------


def _delegate(client: TestClient, email: str) -> str:
    got = client.post(
        "/api/auth/sso",
        headers={
            "X-Heax-Gateway-Secret": SECRET,
            "X-Heax-User-Email": email,
            "X-Hwax-Delegate-Email": email,
            "X-Heax-Client": "gateway",
        },
    )
    assert got.status_code == 200, got.text
    return str(got.json()["access_token"])


def test_서비스_계정의_위임_토큰은_자동_도구만_부른다(
    client: TestClient, admin: Signed, auto: Auto, db: Session
) -> None:
    """규격 00 의 7절 공통 시험 6 — 게이트웨이 서비스 계정 명의의 위임 토큰으로도 1~5 가
    성립하고(다섯이 다 된다), 다른 쓰기 · 읽기는 막힌다. 그 계정은 화면(세션)으로도 못 쓴다."""
    profile = _profile(client, admin)
    folder, study_id = _study(auto)
    token = _delegate(client, auto.email)
    held = db.scalar(
        select(PersonalAccessToken).where(
            PersonalAccessToken.user_id == auto.user_id,
            PersonalAccessToken.delegated_client == "gateway",
        )
    )
    assert held is not None and held.scopes == list(policy.SERVICE_SCOPES)
    headers = {"Authorization": f"Bearer {token}"}

    assert client.get("/api/autopipe/catalog", headers=headers).json()["service_identity"]
    # 2 — 확인은 아무것도 바꾸지 않는다. 5 — 모르는 과제는 지어내지 않고 missing 이다.
    writer.flush()
    before = _counts(db)
    assert _check(client, headers, profile["slug"], _upstream(study_id))["ready"] is True
    unknown = _check(
        client, headers, profile["slug"], _upstream(study_id), {**SUBJECT, "project": None}
    )
    writer.flush()
    assert _counts(db) == before
    assert _missing(unknown) == {("project_key", "project")}
    # 1 — 같은 키로 두 번 내도 실행은 하나다.
    submitted = {
        "subject": SUBJECT,
        "profile": profile["slug"],
        "idem_key": _key(),
        "upstream": _upstream(study_id),
    }
    made = client.post("/api/autopipe/runs", json=submitted, headers=headers)
    assert made.status_code == 200, made.text
    ref = made.json()["run_ref"]
    again = client.post("/api/autopipe/runs", json=submitted, headers=headers)
    assert again.json() == {**made.json(), "created": False, "state": again.json()["state"]}
    runs = select(func.count()).select_from(AutoRun).where(AutoRun.study_id == study_id)
    assert db.scalar(runs) == 1
    _imported(db, ref)
    assert _status(client, headers, ref)["state"] == "done"
    # 3 · 4 — 성공 답에 error 칸이 없고 app_version · 단위가 비지 않는다(`_result`).
    assert _result(client, headers, ref)["run_ref"] == ref

    # 다른 쓰기는 막힌다 — 해석을 직접 걸기 · 게시 · 토큰 만들기 · profile 관리.
    for method, path, body in (
        ("POST", "/api/simulations/doe/import", {"path": str(folder), "spec": MODAL}),
        ("POST", f"/api/simulations/studies/{study_id}/unpublish", None),
        ("POST", "/api/auth/tokens", {"name": "x", "scopes": ["read"]}),
        ("POST", f"/api/autopipe/profiles/{profile['slug']}/disable", None),
    ):
        got = client.request(method, path, json=body, headers=headers)
        assert got.status_code == 403, (path, got.text)
        assert got.json()["error"]["code"].rsplit("-", 1)[-1] in ("0105", "0106"), got.text
    # 읽기도 자동 도구 밖은 막힌다(`read` 가 없다).
    listed = client.get("/api/simulations/items", headers=headers)
    assert listed.status_code == 403 and listed.json()["error"]["code"].endswith("AUTH-0104")
    # 사람이 만든 토큰이 넓은 범위를 적었어도 서비스 계정이면 자동 도구의 범위로 잘린다.
    wide = _pat(db, auto.user_id, ["read", "simulations:write"])
    got = client.get("/api/simulations/items", headers={"Authorization": f"Bearer {wide}"})
    assert got.status_code == 403
    # 화면(세션)으로는 못 쓴다.
    login = client.post(
        "/api/auth/login", json={"email": auto.email, "password": "test-account-password"}
    )
    assert login.status_code == 200, login.text
    session = {"Authorization": f"Bearer {login.json()['access_token']}"}
    me = client.get("/api/auth/me", headers=session)
    assert me.status_code == 403 and me.json()["error"]["code"].endswith("AUTH-0109")


def test_사람의_위임_토큰으로는_자동_실행을_못_낸다(
    client: TestClient, admin: Signed, member: Signed, auto: Auto
) -> None:
    """사람의 위임 토큰은 지금처럼 읽기 + 쓰기 범위를 받는다(내기 범위 포함) — 내는 것은
    서비스가 서비스 계정인지 보고 막는다."""
    profile = _profile(client, admin)
    _folder, study_id = _study(auto)
    headers = {"Authorization": f"Bearer {_delegate(client, member.email)}"}
    got = client.post(
        "/api/autopipe/runs",
        json={
            "subject": SUBJECT,
            "profile": profile["slug"],
            "idem_key": _key(),
            "upstream": _upstream(study_id),
        },
        headers=headers,
    )
    assert got.status_code == 403 and got.json()["error"]["details"]["reason"] == "permission"
    checked = _check(client, headers, profile["slug"], _upstream(study_id))
    assert _missing(checked) == {("permission", "service_account")}


# --- MCP 도구 — 진짜 앱에 붙여(가짜 mcp, `test_mcp_tools.py` 와 같은 길)
# ----------------------


@pytest.fixture
def mcp_server() -> Iterator[Any]:
    from tests.api.test_mcp_tools import server

    server._TRANSPORT = httpx.ASGITransport(app=fastapi_app)
    try:
        yield server
    finally:
        server._TRANSPORT = None


def _tool(server: Any, token: str, name: str, **arguments: Any) -> Any:
    import asyncio
    from types import SimpleNamespace

    request = SimpleNamespace(headers={"authorization": f"Bearer {token}"})
    ctx = SimpleNamespace(request_context=SimpleNamespace(request=request))
    return asyncio.run(getattr(server, name)(ctx, **arguments))


def _failed(got: Any) -> dict[str, Any]:
    """`isError: true` 결과 — 글은 머리 없는 JSON 하나(계약 0.3)."""
    assert getattr(got, "isError", False) is True, got
    body: dict[str, Any] = json.loads(got.content[0].text)
    return body


def test_MCP_자동_도구가_진짜_앱에_붙어_계약의_꼴로_답한다(
    client: TestClient, admin: Signed, member: Signed, auto: Auto, db: Session, mcp_server: Any
) -> None:
    profile = _profile(client, admin)
    slug = profile["slug"]
    _folder, study_id = _study(auto)
    upstream = _upstream(study_id)

    catalog = _tool(mcp_server, auto.token, "auto_profiles")
    assert isinstance(catalog, dict) and "error" not in catalog and catalog["app_version"]
    checked = _tool(
        mcp_server, auto.token, "auto_check", subject=SUBJECT, profile=slug, upstream=upstream
    )
    assert checked["ready"] is True and "error" not in checked
    # 입력 부족은 not_ready + missing, 키의 꼴은 bad_request, 사람은 permission.
    lacking = _failed(
        _tool(
            mcp_server,
            auto.token,
            "auto_submit",
            subject=SUBJECT,
            profile=slug,
            idem_key=_key(),
        )
    )
    assert lacking["error"] == "not_ready" and lacking["detail"]
    assert lacking["missing"][0]["name"] == "compcore_study"
    bad = _failed(
        _tool(
            mcp_server,
            auto.token,
            "auto_submit",
            subject=SUBJECT,
            profile=slug,
            idem_key="xyz",
            upstream=upstream,
        )
    )
    assert bad["error"] == "bad_request"
    person = db.scalar(select(User.id).where(User.email == member.email))
    assert person is not None
    human_token = _pat(db, person, ["read"])
    human = _failed(
        _tool(
            mcp_server,
            human_token,
            "auto_submit",
            subject=SUBJECT,
            profile=slug,
            idem_key=_key(),
            upstream=upstream,
        )
    )
    assert human["error"] == "permission"

    made = _tool(
        mcp_server,
        auto.token,
        "auto_submit",
        subject=SUBJECT,
        profile=slug,
        idem_key=_key(),
        upstream=upstream,
    )
    assert made["created"] is True and made["state"] == "queued" and "error" not in made
    early = _failed(_tool(mcp_server, auto.token, "auto_result", run_ref=made["run_ref"]))
    assert early == {
        "error": "not_done",
        "detail": early["detail"],
        "state": "queued",
    }
    unknown = _failed(_tool(mcp_server, auto.token, "auto_status", run_ref=str(uuid.uuid4())))
    assert unknown["error"] == "not_found"

    _imported(db, made["run_ref"])
    status = _tool(mcp_server, auto.token, "auto_status", run_ref=made["run_ref"])
    assert status["state"] == "done" and "error" not in status
    result = _tool(mcp_server, auto.token, "auto_result", run_ref=made["run_ref"])
    assert result["run_ref"] == made["run_ref"] and "error" not in result
    assert all(one["unit"] for one in result["metrics"]) and result["app_version"]
