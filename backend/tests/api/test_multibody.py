"""다물체 동역학(`multibody`)을 받는 첫 판(ADR 0017 의 M-1) — **미리 보기는 기구를 보이고, 거는
길은 「풀 솔버가 아직 없음」 으로 막는다.**

전에는 미리 보기가 `multibody` 를 모달로 폈다 — 진자가 조인트 · 구동 · 이력이 다 사라진 「구속
없는 강체 모달」 로 보였다(2026-12-18). 픽스처는 CompCore v0.37.0 의 「동역학_*」 셋이다.
"""

from __future__ import annotations

import io
import json
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from app.core.multibody.read import NO_SOLVER_YET
from app.shared.errors import code
from tests.api.conftest import Signed

DOE = Path(__file__).resolve().parents[1] / "fixtures" / "doe"
PENDULUM = DOE / "동역학_진자"
CRANK = DOE / "동역학_슬라이더크랭크"
STEP = b"ISO-10303-21;\nHEADER;\nENDSEC;\nDATA;\nENDSEC;\nEND-ISO-10303-21;\n"


def _preview(client: TestClient, member: Signed, raw: bytes, **data: str) -> dict[str, Any]:
    got = client.post(
        "/api/simulations/conditions/preview",
        data=data,
        files={"file": ("p0001.json", raw, "application/json")},
        headers=member.headers,
    )
    assert got.status_code == 200, got.text
    body: dict[str, Any] = got.json()
    return body


def test_미리보기는_진자를_기구로_펴고_솔버가_없다고_막는다(
    client: TestClient, member: Signed
) -> None:
    raw = (PENDULUM / "points" / "p0001.json").read_bytes()
    # 모달을 물어도 사슬의 끝 케이스가 다물체면 다물체로 편다.
    for asked in ({}, {"recipe": "modal"}):
        body = _preview(client, member, raw, **asked)
        assert body["recipe"] == "multibody"
        assert body["case"] == "흔들기"
        assert body["suggested_recipe"] is None
        assert [(one["name"], one["kind"], one["problem"]) for one in body["cases"]] == [
            ("흔들기", "multibody", "")
        ]
        lines = [
            (one["kind"], one["label"], one["detail"], one["status"])
            for one in body["conditions"]["lines"]
        ]
        assert lines == [
            (
                "analysis",
                "다물체 동역학 「흔들기」",
                "종료 시간 3 s · 결과 저장 600회 · 최대 시간 간격 0.001 s",
                "applied",
            ),
            (
                "body",
                "파트 「막대」",
                "강체 · 질량 0.3101 kg · 무게중심 (4.7702, -91.0205, 5) mm",
                "applied",
            ),
            ("frame", "좌표계 「피벗」", "원점 (0, 0, 5) mm · Z 축 (0, 0, 1)", "applied"),
            (
                "joint",
                "조인트 「피벗」",
                "회전 · 바닥 → 「막대」 · 좌표계 「피벗」",
                "applied",
            ),
            ("load", "하중 「중력」", "표준 중력 9.80665 m/s² · 방향 (0, -1, 0)", "applied"),
            (
                "history",
                "바디 운동 「막대」",
                "무게중심의 변위 · 속도 · 가속도 · 각속도 · 각가속도",
                "applied",
            ),
            ("history", "조인트 반력 「피벗」", "힘 · 모멘트", "applied"),
            ("analysis", "다물체 동역학 솔버", "", "refused"),
        ]
        assert body["conditions"]["lines"][-1]["why"] == NO_SOLVER_YET
        # 모달로 펴던 때의 흔적이 없다.
        assert not any("로 돕니다" in one["why"] for one in body["conditions"]["lines"])


def test_미리보기는_크랭크의_구동을_rpm_과_rad_s_로_보인다(
    client: TestClient, member: Signed
) -> None:
    body = _preview(client, member, (CRANK / "points" / "p0001.json").read_bytes())
    drivers = [one for one in body["conditions"]["lines"] if one["kind"] == "driver"]
    assert [(one["label"], one["detail"]) for one in drivers] == [
        (
            "구동 「모터」",
            "각속도 60 rpm (6.28319 rad/s) · 조인트 「크랭크 축」 · 시간별 배율 2점",
        )
    ]
    joints = [one["detail"] for one in body["conditions"]["lines"] if one["kind"] == "joint"]
    assert joints[-1] == "미끄럼 · 바닥 → 「피스톤」 · 좌표계 「미끄럼축」"


def test_DOE_미리보기도_기구를_보인다(client: TestClient, member: Signed) -> None:
    got = client.get(f"/api/simulations/doe/preview?path={PENDULUM}", headers=member.headers)
    assert got.status_code == 200, got.text
    body = got.json()
    assert body["case"] == "흔들기"
    assert body["suggested_recipe"] is None
    kinds = [one["kind"] for one in body["conditions"]["lines"]]
    assert "joint" in kinds and "history" in kinds
    assert body["conditions"]["lines"][-1]["why"] == NO_SOLVER_YET


def test_DOE_가져오기는_점마다_솔버가_없다는_까닭으로_건너뛴다(
    client: TestClient, member: Signed
) -> None:
    for recipe in ("modal", "multibody"):
        imported = client.post(
            "/api/simulations/doe/import",
            json={
                "path": str(PENDULUM),
                "spec": {"recipe": recipe},
                "workspace_slug": member.workspace,
            },
            headers=member.headers,
        )
        assert imported.status_code == 201, imported.text
        body = imported.json()
        assert body["created"] == []
        assert [(one["number"], one["case"]) for one in body["skipped"]] == [
            (1, "흔들기"),
            (2, "흔들기"),
        ]
        assert {one["skip_reason"] for one in body["skipped"]} == {NO_SOLVER_YET}


def test_다물체_작업은_만들지_않는다(client: TestClient, member: Signed) -> None:
    topology = (PENDULUM / "points" / "p0001.json").read_bytes()

    def create(spec: dict[str, Any]) -> dict[str, Any]:
        response = client.post(
            "/api/simulations",
            data={"spec": json.dumps(spec), "workspace_slug": member.workspace},
            files={
                "file": ("진자.step", io.BytesIO(STEP), "model/step"),
                "topology": ("p0001.json", io.BytesIO(topology), "application/json"),
            },
            headers=member.headers,
        )
        assert response.status_code == 400, response.text
        error: dict[str, Any] = response.json()["error"]
        return error

    refused = create({"recipe": "multibody", "case": "흔들기"})
    assert refused["code"] == code("SIMULATIONS", 2)
    assert refused["message"] == NO_SOLVER_YET
    # 다물체 사슬을 구조 해석으로 걸면 — 레시피가 사슬과 다르다고 막는다(모달로 돌리지 않는다).
    mismatch = create({"recipe": "modal", "case": "흔들기"})
    assert mismatch["code"] == code("SIMULATIONS", 46)
    assert "multibody" in mismatch["message"]
