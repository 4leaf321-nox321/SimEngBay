"""다물체 동역학(`multibody`)을 받는 길(ADR 0017 의 M-1 · M-2 · M-5 · M-4a) — **미리 보기는
기구를 보이고, 작업은 Exudyn 으로(대조는 Mechanical 로) 건다.** 레시피 · 솔버 짝이 안 맞으면
만들기 전에 까닭으로 막는다(SIMULATIONS-47). Mechanical 대조가 아직 받지 않는 종류(원통
조인트 · 힘 요소 · 바디 외력 · 처음 속도 …)도 만들기 전에 막는다(SIMULATIONS-30, 사용자 결정
U2).

전에는 미리 보기가 `multibody` 를 모달로 폈다 — 진자가 조인트 · 구동 · 이력이 다 사라진 「구속
없는 강체 모달」 로 보였다(2026-12-18). 픽스처는 CompCore v0.37.0 의 「동역학_*」 셋이다.
시험은 가짜 실행기로 네 단계를 끝까지 밟는다 — 덱 · 추출은 진짜 것이고 풀이만 지어낸다
(`executors/fake.py`). Exudyn 으로 실제로 푸는 판정은 `tests/multibody/` 다.
"""

from __future__ import annotations

import io
import json
import shutil
import uuid
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.config import get_settings
from app.core.multibody import read as multibody_read
from app.shared.errors import code
from tests.api.conftest import Signed

DOE = Path(__file__).resolve().parents[1] / "fixtures" / "doe"
PENDULUM = DOE / "동역학_진자"
CRANK = DOE / "동역학_슬라이더크랭크"
SPRING = DOE / "동역학_스프링예하중"
CYLINDER = DOE / "동역학_원통구동둘"
STEP = b"ISO-10303-21;\nHEADER;\nENDSEC;\nDATA;\nENDSEC;\nEND-ISO-10303-21;\n"


@pytest.fixture(autouse=True)
def inline_jobs(monkeypatch: pytest.MonkeyPatch) -> None:
    """요청 안에서 돌린다 — 워커 프로세스를 시험에서 띄우지 않는다(`test_simulations` 와
    같다)."""
    monkeypatch.setattr(get_settings(), "jobs_inline", True)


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


def _fresh(source: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """폴더를 **새 스터디 id 로** 베낀다 — 시험 DB 는 돌 때마다 지우지 않으므로 같은 폴더를
    다시 가져오면 「이미 가져온 점」 이다."""
    folder = tmp_path / source.name
    shutil.copytree(source, folder)
    study = json.loads((folder / "study.json").read_text(encoding="utf-8"))
    study["id"] = uuid.uuid4().hex
    (folder / "study.json").write_text(json.dumps(study, ensure_ascii=False), encoding="utf-8")
    monkeypatch.setattr(get_settings(), "doe_roots", str(tmp_path))
    return folder


def _create(client: TestClient, member: Signed, spec: dict[str, Any], topology: bytes) -> Any:
    return client.post(
        "/api/simulations",
        data={"spec": json.dumps(spec), "workspace_slug": member.workspace},
        files={
            "file": ("진자.step", io.BytesIO(STEP), "model/step"),
            "topology": ("p0001.json", io.BytesIO(topology), "application/json"),
        },
        headers=member.headers,
    )


def test_미리보기는_진자를_기구로_편다(client: TestClient, member: Signed) -> None:
    raw = (PENDULUM / "points" / "p0001.json").read_bytes()
    # 모달을 물어도 사슬의 끝 케이스가 다물체면 다물체로 편다.
    for asked in ({}, {"recipe": "modal"}):
        body = _preview(client, member, raw, **asked)
        assert body["recipe"] == "multibody"
        assert body["case"] == "흔들기"
        assert body["suggested_recipe"] == "multibody"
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
        ]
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


def test_미리보기는_나머지_칸을_기구_줄로_보인다(client: TestClient, member: Signed) -> None:
    """M-4a — 힘 요소 · 바디 외력 · 처음 속도 · 미끄럼 구동도 줄 하나씩, 값은 내보내기 계의
    단위 그대로(구동은 SI 를 곁들인다)."""

    def lines(folder: str, kinds: set[str]) -> list[tuple[str, str, str]]:
        raw = (DOE / folder / "points" / "p0001.json").read_bytes()
        found = _preview(client, member, raw)["conditions"]["lines"]
        assert all(one["status"] == "applied" for one in found), found
        return [
            (one["label"], one["detail"], one["why"]) for one in found if one["kind"] in kinds
        ]

    assert lines("동역학_스프링예하중", {"force_element"}) == [
        (
            "스프링-댐퍼 「누름 스프링」",
            "바닥 → 「블록」 · 좌표계 「바닥끝」 → 「블록끝」 · 강성 0.4 N/mm"
            " · 감쇠 0.005 N.s/mm · 예하중 2 N",
            "",
        )
    ]
    assert lines("동역학_부싱", {"force_element"}) == [
        (
            "부싱 「고무」",
            "「팔」 → 「추」 · 좌표계 「부싱」 · 강성 (4, 1, 4) N/mm · 감쇠 (0.022, 0.011,"
            " 0.022) N.s/mm · 회전 강성 (2000, 2000, 2000) N*mm/rad · 회전 감쇠 (4, 4, 4)"
            " N*mm*s/rad",
            "",
        )
    ]
    assert lines("동역학_외부토크", {"body_load"}) == [
        (
            "외부 토크 「비틀기」",
            "2 N*mm · 파트 「막대」 · 좌표계 「토크축」 원점 · 방향 (0, 0, 1)(공간에 고정)",
            "",
        )
    ]
    assert lines("동역학_처음속도진자", {"initial"}) == [
        (
            "처음 속도 「전체」",
            "(500, 0, 0) mm/s · 파트 「막대」 · 조인트와 맞지 않는 성분은 덜어 냅니다",
            "",
        )
    ]
    assert lines("동역학_원통구동둘", {"joint", "driver"}) == [
        ("조인트 「원통」", "원통 · 바닥 → 「몸통」 · 좌표계 「원통축」", ""),
        ("구동 「돌림」", "각속도 6 rad/s · 조인트 「원통」 · 시간별 배율 2점", ""),
        ("구동 「올림」", "속도 200 mm/s (0.2 m/s) · 조인트 「원통」 · 시간별 배율 2점", ""),
    ]
    (angle,) = lines("동역학_회전각진자", {"driver"})
    assert angle[1] == "회전각 90 deg (1.5708 rad) · 조인트 「피벗」 · 시간별 배율 2점"
    assert "자리 구동의 시간 배율이 꺾이는 곳마다" in angle[2]


def test_Mechanical_대조가_받지_않는_종류는_만들기_전에_막는다(
    client: TestClient, member: Signed, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """사용자 결정 U2 — Mechanical 대조가 받지 않는 종류는 작업 만들기에서 까닭으로 막고, DOE
    가져오기는 **그 사슬만** 까닭과 함께 건너뛴다. M-4c 부터 Mechanical 대조도 계약 전부를
    받아 원통구동둘을 가져오면 두 사슬(「구동 둘」 의 미끄럼 속도 구동까지)이 다 만들어진다.
    막는 길은 받는 표를 M-4b 까지(회전 구동 셋, 힘 요소 · 처음 속도 없음)로 좁혀 본다 —
    「구동 둘」 은 건너뛰고 「돌리며 떨어뜨리기」(원통 + 각가속도)는 Mechanical 대조로
    만든다. Exudyn 으로는 다 걸린다."""
    folder = _fresh(CYLINDER, tmp_path / "wide", monkeypatch)
    assert _imported_solvers(
        client, member, folder, {"recipe": "multibody", "solver": "ansys"}
    ) == ["ansys", "ansys"]
    narrow = {
        **multibody_read.ANSYS_GROUPS,
        "drivers": multibody_read.ROTATION_DRIVERS,
        "force_elements": (),
    }
    monkeypatch.setitem(multibody_read.SOLVERS, "ansys", (narrow, ()))
    topology = (SPRING / "points" / "p0001.json").read_bytes()
    refused = _create(
        client, member, {"recipe": "multibody", "solver": "ansys", "case": "놓기"}, topology
    )
    assert refused.status_code == 400, refused.text
    error = refused.json()["error"]
    assert error["code"] == code("SIMULATIONS", 30)
    assert error["message"] == (
        "Mechanical 대조로는 걸 수 없는 조건이 있습니다: 스프링-댐퍼 「누름 스프링」 —"
        " 스프링-댐퍼은(는) Mechanical 대조가 아직 받지 않습니다. 솔버 \u2018exudyn\u2019"
        " 으로 푸십시오."
    )
    made = _create(client, member, {"recipe": "multibody", "case": "놓기"}, topology)
    assert made.status_code == 201, made.text
    assert (made.json()["spec"]["solver"], made.json()["status"]) == ("exudyn", "done")

    folder = _fresh(CYLINDER, tmp_path, monkeypatch)
    imported = client.post(
        "/api/simulations/doe/import",
        json={
            "path": str(folder),
            "spec": {"recipe": "multibody", "solver": "ansys"},
            "workspace_slug": member.workspace,
        },
        headers=member.headers,
    )
    assert imported.status_code == 201, imported.text
    body = imported.json()
    skipped = {one["case"]: one["skip_reason"] for one in body["skipped"]}
    assert skipped == {
        "구동 둘": (
            "Mechanical 대조로는 걸 수 없는 조건이 있습니다: 구동 「올림」 — 속도 구동은(는)"
            " Mechanical 대조가 아직 받지 않습니다. 솔버 \u2018exudyn\u2019 으로 푸십시오."
        )
    }
    (made_id,) = body["created"]
    job = client.get(f"/api/simulations/{made_id}", headers=member.headers).json()
    assert job["spec"]["solver"] == "ansys"
    # 같은 폴더를 Exudyn 으로 가져오면 케이스마다 작업 하나씩 끝까지 돈다.
    folder = _fresh(CYLINDER, tmp_path / "exudyn", monkeypatch)
    assert _imported_solvers(client, member, folder, {"recipe": "multibody"}) == [
        "exudyn",
        "exudyn",
    ]


def test_DOE_미리보기도_기구를_보인다(client: TestClient, member: Signed) -> None:
    got = client.get(f"/api/simulations/doe/preview?path={PENDULUM}", headers=member.headers)
    assert got.status_code == 200, got.text
    body = got.json()
    assert body["case"] == "흔들기"
    assert body["suggested_recipe"] == "multibody"
    kinds = [one["kind"] for one in body["conditions"]["lines"]]
    assert "joint" in kinds and "history" in kinds
    assert all(one["status"] != "refused" for one in body["conditions"]["lines"])


def test_DOE_를_가져오면_점마다_Exudyn_작업이_끝까지_돈다(
    client: TestClient, member: Signed, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """화면은 구조 해석의 스펙(모달 · CalculiX)을 그대로 보낼 수 있다 — **다물체 사슬은 그
    레시피가 받는 솔버로 좁힌다**(구조 해석 칸 · CalculiX · STE 는 버리고 Exudyn 으로)."""
    folder = _fresh(PENDULUM, tmp_path, monkeypatch)
    imported = client.post(
        "/api/simulations/doe/import",
        json={
            "path": str(folder),
            "spec": {
                "recipe": "modal",
                "solver": "calculix",
                "mesh": {"element_size_mm": 5},
                "solve_on": "ste",
            },
            "workspace_slug": member.workspace,
        },
        headers=member.headers,
    )
    assert imported.status_code == 201, imported.text
    body = imported.json()
    assert body["skipped"] == []
    assert len(body["created"]) == 2

    for job_id in body["created"]:
        job = client.get(f"/api/simulations/{job_id}", headers=member.headers).json()
        assert job["recipe"] == "multibody"
        assert job["spec"] == {"recipe": "multibody", "solver": "exudyn", "case": "흔들기"}
        assert job["status"] == "done", job
        assert job["source_meta"]["case"] == "흔들기"
        kinds = {one["kind"] for one in job["artifacts"]}
        assert {"mechanism", "histories", "result_json"} <= kinds
        modeling = next(one for one in job["stages"] if one["name"] == "modeling")
        assert "자유도 1" in modeling["detail"]
        assert (job["summary"]["dof"], job["summary"]["redundant"]) == (1, 0)

        result = client.get(f"/api/simulations/{job_id}/result", headers=member.headers)
        assert result.status_code == 200, result.text
        loaded = result.json()
        assert (loaded["recipe"], loaded["solver"]) == ("multibody", "exudyn")
        assert len(loaded["time"]) == 601
        assert [one["type"] for one in loaded["histories"]] == [
            "body_motion",
            "joint_reaction",
        ]
        # 가짜 실행기의 결과라고 적는다(화면이 알림을 띄운다).
        assert loaded["fake"] is True
        # 견줄 값 — 이력마다 크기의 시간 최대(M-3). 가짜 실행기는 제자리 이력이라 0 이다.
        # 구조 해석의 칸은 비어 있다.
        values = client.get(f"/api/simulations/{job_id}/values", headers=member.headers)
        assert values.status_code == 200, values.text
        shown = values.json()
        assert shown["joint_force_n"] == {"피벗": 0.0}
        assert shown["joint_moment_nmm"] == {"피벗": 0.0}
        assert shown["motion_displacement_mm"] == {"막대": 0.0}
        assert shown["driver_torque_nmm"] == {}
        assert shown["max_displacement_mm"] is None
        # 작업 화면이 함께 읽는 것들 — 실측 · 메시 수렴(다물체는 없다) · 파일 묶음도 500 이
        # 아니다.
        for path in ("/status", "/measurements", "/convergence", "/artifacts.zip"):
            got = client.get(f"/api/simulations/{job_id}{path}", headers=member.headers)
            assert got.status_code < 500, (path, got.status_code, got.text)

    # 스터디 화면들 — 다물체 점만 있는 스터디도 열리고, 점마다 견줄 값이 있다.
    listed = client.get("/api/simulations/studies", headers=member.headers)
    assert listed.status_code == 200, listed.text
    study = next(one for one in listed.json() if one["name"] == "동역학_진자")
    assert (study["points"], study["done"]) == (2, 2)
    study_id = study["study_id"]
    for path in ("", "/analysis", "/table", "/frequency", "/export.csv", "/measurements"):
        got = client.get(f"/api/simulations/studies/{study_id}{path}", headers=member.headers)
        assert got.status_code < 500, (path, got.status_code, got.text)
    detail = client.get(f"/api/simulations/studies/{study_id}", headers=member.headers)
    assert detail.status_code == 200, detail.text
    assert [one["joint_force_n"] for one in detail.json()["points"]] == [{"피벗": 0.0}] * 2
    columns = client.get(
        f"/api/simulations/studies/{study_id}/analysis", headers=member.headers
    ).json()["columns"]
    assert {"joint-force:피벗", "motion:막대"} <= {one["key"] for one in columns}
    exported = client.get(
        f"/api/simulations/studies/{study_id}/export.csv", headers=member.headers
    )
    assert "조인트 피벗 반력 최대 (N)" in exported.text


def test_다물체_작업을_만들고_솔버_짝이_틀리면_까닭으로_막는다(
    client: TestClient, member: Signed
) -> None:
    topology = (PENDULUM / "points" / "p0001.json").read_bytes()

    made = _create(client, member, {"recipe": "multibody", "case": "흔들기"}, topology)
    assert made.status_code == 201, made.text
    job = made.json()
    assert (job["recipe"], job["spec"]["solver"], job["status"]) == (
        "multibody",
        "exudyn",
        "done",
    )

    def refused(spec: dict[str, Any]) -> dict[str, Any]:
        response = _create(client, member, spec, topology)
        assert response.status_code == 400, response.text
        error: dict[str, Any] = response.json()["error"]
        return error

    calculix = refused({"recipe": "multibody", "solver": "calculix", "case": "흔들기"})
    assert calculix["code"] == code("SIMULATIONS", 47)
    assert calculix["message"] == (
        "\u2018calculix\u2019 는 다물체 동역학을 풀지 않습니다."
        " \u2018exudyn\u2019 을 고르십시오."
    )
    assert calculix["details"]["solvers"] == ["exudyn", "ansys"]
    # Mechanical 대조(M-5)는 걸린다 — Ansys 워커가 집는다(시험은 가짜 실행기라 끝까지 돈다).
    compared = _create(
        client, member, {"recipe": "multibody", "solver": "ansys", "case": "흔들기"}, topology
    )
    assert compared.status_code == 201, compared.text
    job = compared.json()
    assert (job["recipe"], job["spec"]["solver"], job["status"]) == (
        "multibody",
        "ansys",
        "done",
    )
    result = client.get(f"/api/simulations/{job['id']}/result", headers=member.headers).json()
    assert (result["recipe"], result["solver"]) == ("multibody", "ansys")
    # 구조 해석을 Exudyn 으로 — 레시피가 사슬과 달라도 솔버의 까닭이 먼저다.
    exudyn = refused({"recipe": "modal", "solver": "exudyn"})
    assert exudyn["code"] == code("SIMULATIONS", 47)
    assert "다물체 동역학만" in exudyn["message"]
    # 다물체 사슬을 구조 해석으로 걸면 — 레시피가 사슬과 다르다고 막는다(모달로 돌리지 않는다).
    mismatch = refused({"recipe": "modal", "case": "흔들기"})
    assert mismatch["code"] == code("SIMULATIONS", 46)
    assert "multibody" in mismatch["message"]
    # 모르는 솔버 이름은 스펙 검증이 무엇이 되는지 나열한다.
    unknown = refused({"recipe": "multibody", "solver": "adams", "case": "흔들기"})
    assert unknown["code"] == code("SIMULATIONS", 1)


def test_다물체는_메시_수렴을_점검하지_않는다(client: TestClient, member: Signed) -> None:
    topology = (PENDULUM / "points" / "p0001.json").read_bytes()
    job = _create(client, member, {"recipe": "multibody", "case": "흔들기"}, topology).json()
    asked = client.post(
        f"/api/simulations/{job['id']}/convergence",
        json={"ratios": [0.7, 0.5]},
        headers=member.headers,
    )
    assert asked.status_code == 400, asked.text
    assert asked.json()["error"]["code"] == code("SIMULATIONS", 23)
    assert "메시가 없어" in asked.json()["error"]["message"]


def test_사슬이_적은_대상_솔버로_못_풀면_그_점만_까닭으로_건너뛴다(
    client: TestClient, member: Signed, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """CAD 가 다물체 케이스의 대상 솔버를 `calculix` 로 적었다 — 스펙을 지으면 검증 오류가
    가져오기 전체를 멈춘다(앞 점은 이미 만들어졌다). 그 점만 까닭으로 건너뛴다."""
    folder = _fresh(PENDULUM, tmp_path, monkeypatch)
    point = folder / "points" / "p0002.json"
    raw = json.loads(point.read_text(encoding="utf-8"))
    raw["conditions"]["cases"][0]["target"]["solver"] = "calculix"
    point.write_text(json.dumps(raw, ensure_ascii=False), encoding="utf-8")
    imported = client.post(
        "/api/simulations/doe/import",
        json={
            "path": str(folder),
            "spec": {"recipe": "multibody"},
            "workspace_slug": member.workspace,
        },
        headers=member.headers,
    )
    assert imported.status_code == 201, imported.text
    body = imported.json()
    assert len(body["created"]) == 1
    assert [(one["number"], one["case"]) for one in body["skipped"]] == [(2, "흔들기")]
    assert body["skipped"][0]["skip_reason"] == (
        "케이스 「흔들기」: \u2018calculix\u2019 는 다물체 동역학을 풀지 않습니다. "
        "\u2018exudyn\u2019 을 고르십시오."
    )


def test_DOE_가져오기도_솔버_짝이_틀리면_만들기_전에_막는다(
    client: TestClient, member: Signed
) -> None:
    refused = client.post(
        "/api/simulations/doe/import",
        json={
            "path": str(PENDULUM),
            "spec": {"recipe": "multibody", "solver": "calculix"},
            "workspace_slug": member.workspace,
        },
        headers=member.headers,
    )
    assert refused.status_code == 400, refused.text
    assert refused.json()["error"]["code"] == code("SIMULATIONS", 47)


def _imported_solvers(
    client: TestClient, member: Signed, folder: Path, spec: dict[str, Any]
) -> list[str]:
    imported = client.post(
        "/api/simulations/doe/import",
        json={"path": str(folder), "spec": spec, "workspace_slug": member.workspace},
        headers=member.headers,
    )
    assert imported.status_code == 201, imported.text
    body = imported.json()
    assert body["skipped"] == []
    jobs = [
        client.get(f"/api/simulations/{one}", headers=member.headers).json()
        for one in body["created"]
    ]
    assert all(job["recipe"] == "multibody" for job in jobs)
    return [job["spec"]["solver"] for job in jobs]


def test_DOE_의_Mechanical_대조는_다물체로_고를_때만_건다(
    client: TestClient, member: Signed, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """**고른 솔버는 고른 레시피 갈래(구조 해석 · 다물체)의 것이다.** 다물체로 `ansys` 를
    고르면 Mechanical 대조로 건다(M-5). 구조 해석으로 `ansys` 를 고른 가져오기의 다물체 사슬은
    기본(Exudyn)으로 — 그 `ansys` 는 구조 해석의 솔버라, 다물체를 라이선스 하나로 몇 분씩 푸는
    대조로 바꾸지 않는다. 사슬이 대상 솔버를 적었으면 그것이 먼저다."""
    folder = _fresh(PENDULUM, tmp_path, monkeypatch)
    assert _imported_solvers(
        client, member, folder, {"recipe": "multibody", "solver": "ansys"}
    ) == ["ansys", "ansys"]

    folder = _fresh(PENDULUM, tmp_path / "structural", monkeypatch)
    structural = {"recipe": "modal", "solver": "ansys"}
    assert _imported_solvers(client, member, folder, structural) == ["exudyn", "exudyn"]

    # 사슬의 대상 솔버가 `ansys` 면 그대로(고른 솔버가 Exudyn 이어도).
    folder = _fresh(PENDULUM, tmp_path / "aimed", monkeypatch)
    point = folder / "points" / "p0002.json"
    raw = json.loads(point.read_text(encoding="utf-8"))
    raw["conditions"]["cases"][0]["target"]["solver"] = "ansys"
    point.write_text(json.dumps(raw, ensure_ascii=False), encoding="utf-8")
    assert _imported_solvers(client, member, folder, {"recipe": "multibody"}) == [
        "exudyn",
        "ansys",
    ]
