"""서버 화면의 STE 「연결 점검」(`GET /server/ste-check`) — **사람 토큰 없이** 닿나 · 이 서버가
쓰는 창구가 있나 · 위임 비밀이 맞나 · client 이름을 쓸 수 있나를 본다(STE 의 `GET /api/health`
· `GET /openapi.json` · `POST /api/auth/sso/verify`).

전에는 비밀이 맞는지를 누군가 STE 로 작업을 걸어 `ste_auth` 로 실패해야 알았다. verify 는
사람 · 토큰을 안 건드리므로 관리자가 언제 눌러도 누구의 STE 토큰도 바뀌지 않는다.
"""

from __future__ import annotations

from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from app.config import get_settings
from app.core.calculix import ste
from tests.api.conftest import Signed
from tests.fake_ste import CLIENT, FakeSte


@pytest.fixture
def fake(monkeypatch: pytest.MonkeyPatch) -> FakeSte:
    made = FakeSte(secret="ste-secret")
    monkeypatch.setattr(ste, "TRANSPORT", httpx.MockTransport(made.handle))
    settings = get_settings()
    monkeypatch.setattr(settings, "ste_base_url", "http://ste.test/ste")
    monkeypatch.setattr(settings, "ste_sso_secret", "ste-secret")
    monkeypatch.setattr(settings, "ste_sso_client", CLIENT)
    monkeypatch.setattr(settings, "ste_ca_bundle", "")
    return made


def _check(client: TestClient, who: Signed) -> dict[str, object]:
    response = client.get("/api/server/ste-check", headers=who.headers)
    assert response.status_code == 200, response.text
    body: dict[str, object] = response.json()
    return body


def test_닿고_비밀이_맞으면_그렇다고_하고_누구의_토큰도_안_만든다(
    client: TestClient, admin: Signed, fake: FakeSte
) -> None:
    found = _check(client, admin)
    assert found["reachable"] is True
    assert found["secret"] == "ok"
    assert found["base_url"] == "http://ste.test/ste" and found["client"] == CLIENT
    assert found["contract"] == "ok" and "잡 취소" in str(found["contract_note"])
    assert found["client_note"] is None
    assert fake.mints == [] and fake.accounts == {}, "사람 · 토큰을 안 건드린다"
    assert [path for _, path, _ in fake.requests] == [
        "/ste/api/health",
        "/ste/openapi.json",
        "/ste/api/auth/sso/verify",
    ]
    assert "ste-secret" not in str(found), "비밀을 화면에 싣지 않는다"


def test_비밀이_틀리면_wrong(
    client: TestClient, admin: Signed, fake: FakeSte, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(get_settings(), "ste_sso_secret", "wrong-secret")
    found = _check(client, admin)
    assert found["reachable"] is True
    assert found["secret"] == "wrong"
    assert ste.SECRET_ENV in str(found["secret_note"])


def test_STE_위임이_꺼져_있으면_off(client: TestClient, admin: Signed, fake: FakeSte) -> None:
    fake.secret = ""
    assert _check(client, admin)["secret"] == "off"


def test_STE_가_아프면_닿지_않는다고_한다(
    client: TestClient, admin: Signed, fake: FakeSte
) -> None:
    fake.fault("health", 503)
    found = _check(client, admin)
    assert found["reachable"] is False
    assert "503" in str(found["reach_note"])
    assert found["secret"] == "ok", "위임 확인은 따로 본다"


def test_비밀이_없으면_닿나만_보고_missing(
    client: TestClient, admin: Signed, fake: FakeSte, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(get_settings(), "ste_sso_secret", "")
    found = _check(client, admin)
    assert found["reachable"] is True
    assert found["secret"] == "missing"
    assert [path for _, path, _ in fake.requests] == ["/ste/api/health", "/ste/openapi.json"]


def test_취소_길이_없는_판이면_창구가_빠졌다고_한다(
    client: TestClient, admin: Signed, fake: FakeSte
) -> None:
    assert fake.openapi is not None
    fake.openapi["paths"]["/api/jobs/{job_id}"].pop("delete")
    fake.openapi["paths"].pop("/api/apps/{app_id}")
    found = _check(client, admin)
    assert found["contract"] == "missing"
    note = str(found["contract_note"])
    assert "잡 취소(DELETE /api/jobs/{id})" in note and "앱 정보" in note
    assert "결과 목록" not in note
    assert found["secret"] == "ok", "비밀은 따로 본다"


def test_API_목록을_못_읽으면_모른다고_한다(
    client: TestClient, admin: Signed, fake: FakeSte
) -> None:
    fake.openapi = None
    found = _check(client, admin)
    assert found["contract"] == "unknown" and "404" in str(found["contract_note"])
    assert found["reachable"] is True


@pytest.mark.parametrize(
    ("name", "words"), [("hwax-portal", "다른 통로"), ("Sim Eng", "소문자")]
)
def test_client_이름을_STE_에_쓸_수_없으면_그렇다고_한다(
    client: TestClient,
    admin: Signed,
    fake: FakeSte,
    monkeypatch: pytest.MonkeyPatch,
    name: str,
    words: str,
) -> None:
    monkeypatch.setattr(get_settings(), "ste_sso_client", name)
    found = _check(client, admin)
    assert words in str(found["client_note"])
    assert ste.CLIENT_ENV in str(found["client_note"])
    assert fake.mints == []


def test_주소가_없으면_묻지_않는다(
    client: TestClient, admin: Signed, fake: FakeSte, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(get_settings(), "ste_base_url", "")
    found = _check(client, admin)
    assert found["reachable"] is None and found["base_url"] == ""
    assert found["contract"] == "unknown" and found["client_note"] is None
    assert fake.requests == []


def test_CA_파일을_못_읽으면_그렇다고_한다(
    client: TestClient,
    admin: Signed,
    fake: FakeSte,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    missing = tmp_path / "없는-ca.pem"
    monkeypatch.setattr(get_settings(), "ste_ca_bundle", str(missing))
    found = _check(client, admin)
    assert found["reachable"] is False
    assert ste.CA_BUNDLE_ENV in str(found["reach_note"])
    assert found["ca_bundle"] == str(missing)
    assert fake.requests == []


def test_시스템_관리자만(client: TestClient, member: Signed, fake: FakeSte) -> None:
    response = client.get("/api/server/ste-check", headers=member.headers)
    assert response.status_code == 403
    assert fake.requests == []
