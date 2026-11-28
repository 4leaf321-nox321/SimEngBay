"""DOE 폴더의 기준정보(`study.json` 의 `ontology`, CompCore 2026-10-26).

CompCore 가 대상 작업의 태그와 부품 · 지그의 기준정보 칸(「적용 모델」 …)을 폴더에 싣는다 —
해석 쪽이 「어느 모델의 부품 해석인가」 를 폴더만 보고 알게. 우리는 걸기 전(미리보기) · 목록 ·
비교 화면에 그대로 보이고, 우리 온톨로지(SP 코어 구독으로 받은 객체, ADR 0015)에 같은 타입 ·
식별자의 객체가 있으면 그 객체로 잇는다.
"""

from __future__ import annotations

import json
import shutil
import uuid
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.config import get_settings
from tests.api.conftest import Signed
from tests.api.test_ontology import _make_object, _make_type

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
DOE_FOLDER = (
    Path(__file__).resolve().parents[1] / "fixtures" / "doe" / "브래킷_두께훑기-3f9a2177"
)


def _ontology(vehicle_slug: str) -> dict[str, Any]:
    """CompCore 가 싣는 모양 — 「차종 X」 의 타입은 시험마다 새 slug 다(SP 시험의 규칙)."""
    made = json.loads(json.dumps(ONTOLOGY))
    made["links"][0]["type_slug"] = vehicle_slug
    return dict(made)


ONTOLOGY = {
    "tags": [
        {
            "object_id": "11111111-1111-1111-1111-111111111111",
            "key": "",
            "label": "시제품",
            "type_slug": "cc_tag",
            "type_label": "일반 태그",
        }
    ],
    "links": [
        {
            "on": {"kind": "part", "id": "p-1", "name": "브래킷"},
            "relation": "applies_to",
            "relation_label": "적용 모델",
            "object_id": "22222222-2222-2222-2222-222222222222",
            "key": "VM-001",
            "label": "차종 X",
            "type_slug": "vehicle_model",
            "type_label": "차종",
        }
    ],
}


@pytest.fixture(autouse=True)
def inline_jobs(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(get_settings(), "jobs_inline", True)


@pytest.fixture
def vehicle(client: TestClient, admin: Signed) -> Iterator[tuple[str, str]]:
    """우리 온톨로지에 「차종 X」 가 있다 — CompCore 가 이은 것과 같은 식별자. (slug, id)."""
    # 식별자로 잇는다 — SP 의 타입은 기본이 「식별자 안 씀」(`key_policy="none"`)이다.
    slug = _make_type(client, admin, "vehicle_model", label="차종", key_policy="required")
    made = _make_object(client, admin, slug, key="VM-001", label="차종 X")
    yield slug, str(made["id"])


def _folder(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, ontology: Any) -> Path:
    folder = tmp_path / DOE_FOLDER.name
    shutil.copytree(DOE_FOLDER, folder)
    study = json.loads((folder / "study.json").read_text(encoding="utf-8"))
    study["id"] = uuid.uuid4().hex
    if ontology is not None:
        study["ontology"] = ontology
    (folder / "study.json").write_text(json.dumps(study, ensure_ascii=False), encoding="utf-8")
    monkeypatch.setattr(get_settings(), "doe_roots", str(tmp_path))
    return folder


def test_기준정보를_미리보기_목록_비교에_싣고_우리_사본의_객체로_잇는다(
    client: TestClient,
    member: Signed,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    vehicle: tuple[str, str],
) -> None:
    slug, object_id = vehicle
    folder = _folder(tmp_path, monkeypatch, _ontology(slug))

    preview = client.get(
        "/api/simulations/doe/preview", params={"path": str(folder)}, headers=member.headers
    )
    assert preview.status_code == 200, preview.text
    shown = preview.json()["ontology"]
    # 「일반 태그」 는 CompCore 에만 있다 — 잇지 않는다. 「차종 X」 는 우리 사본에 있다.
    assert [(one["label"], one["known"]) for one in shown["tags"]] == [("시제품", False)]
    [link] = shown["links"]
    assert link["on"] == {"kind": "part", "id": "p-1", "name": "브래킷"}
    assert link["relation_label"] == "적용 모델"
    assert (link["label"], link["key"]) == ("차종 X", "VM-001")
    assert link["known"] is True
    # 화면은 그 객체를 `/o/<타입>/<우리 id>` 로 연다 — CompCore 의 id(`object_id`)가 아니다.
    assert link["local_id"] == object_id
    assert [one["local_id"] for one in shown["tags"]] == [""]

    request = {"path": str(folder), "spec": MODAL, "workspace_slug": member.workspace}
    made = client.post("/api/simulations/doe/import", json=request, headers=member.headers)
    assert made.status_code == 201, made.text
    study_id = made.json()["study_id"]

    detail = client.get(f"/api/simulations/studies/{study_id}", headers=member.headers)
    assert detail.json()["ontology"] == shown
    listed = client.get("/api/simulations/studies", headers=member.headers).json()
    row = next(one for one in listed if one["study_id"] == study_id)
    assert row["ontology"] == shown


def test_기준정보가_없는_옛_폴더는_빈_두_목록이다(
    client: TestClient, member: Signed, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    folder = _folder(tmp_path, monkeypatch, None)
    request = {"path": str(folder), "spec": MODAL, "workspace_slug": member.workspace}
    made = client.post("/api/simulations/doe/import", json=request, headers=member.headers)
    assert made.status_code == 201, made.text
    detail = client.get(
        f"/api/simulations/studies/{made.json()['study_id']}", headers=member.headers
    )
    assert detail.json()["ontology"] == {"tags": [], "links": []}
