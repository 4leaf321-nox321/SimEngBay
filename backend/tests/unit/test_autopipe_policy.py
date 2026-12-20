"""자동 파이프라인의 바뀔 수 있는 결정(`autopipe/policy.py`) — 판정 규칙 · 이름 · 키 꼴.

판정 규칙은 사용자 결정 D2(2026-12-19)다. 규칙을 바꾸면 이 시험이 먼저 말한다 — 엔진은 이
낱말로 다음 단계를 정한다.
"""

from __future__ import annotations

from typing import Any

import pytest

from app.config import Settings
from app.modules.autopipe import policy
from app.modules.autopipe.services import content_hash


@pytest.mark.parametrize(
    ("has_criteria", "feasible", "unsolved", "expected"),
    [
        # 기준이 없으면 무엇이 풀렸든 unknown — 지어내지 않는다.
        (False, 3, 0, "unknown"),
        (False, 0, 0, "unknown"),
        # 모든 기준을 만족하는 점이 하나라도 있으면 pass — 못 푼 점이 있어도.
        (True, 1, 0, "pass"),
        (True, 1, 5, "pass"),
        # 만족하는 점이 없고 모든 점이 풀렸으면 fail.
        (True, 0, 0, "fail"),
        # 만족하는 점이 없는데 못 푼 점이 있으면 unknown — 그 점이 만족할 수도 있다.
        (True, 0, 1, "unknown"),
    ],
)
def test_판정은_사용자_결정_D2_그대로(
    has_criteria: bool, feasible: int, unsolved: int, expected: str
) -> None:
    got = policy.verdict(has_criteria=has_criteria, feasible=feasible, unsolved=unsolved)
    assert got == expected
    assert got != "marginal"  # D2 — marginal 은 쓰지 않는다


def test_metric_이름은_열쇠를_안전한_꼴로_바꾸고_같은_열쇠는_늘_같은_이름이다() -> None:
    assert policy.metric_name("best", "mode:1") == "best_mode_1"
    assert policy.metric_name("best", "mass_kg") == "best_mass_kg"
    assert policy.metric_name("best", "probe-grms:tip") == "best_probe_grms_tip"
    # 글자가 빠지는 열쇠(한글 이름)는 해시 꼬리로 서로 갈린다.
    left = policy.metric_name("best", "probe:끝단")
    right = policy.metric_name("best", "probe:뿌리")
    assert left != right
    assert left.startswith("best_probe_") and left == policy.metric_name("best", "probe:끝단")
    for name in (left, right, policy.metric_name("best", "factor:두께")):
        assert all(char.isascii() and (char.isalnum() or char == "_") for char in name)
        assert name == name.lower()


def test_idem_key_는_64자_소문자_16진수만() -> None:
    assert policy.IDEM_KEY.fullmatch("a" * 64)
    assert not policy.IDEM_KEY.fullmatch("A" * 64)
    assert not policy.IDEM_KEY.fullmatch("a" * 63)
    assert not policy.IDEM_KEY.fullmatch("a" * 65)
    assert not policy.IDEM_KEY.fullmatch("g" * 64)


def _settings(**values: Any) -> Settings:
    return Settings(_env_file=None, **values)  # type: ignore[call-arg]


def test_서비스_계정은_설정의_이메일_하나다() -> None:
    settings = _settings(autopipe_service_email="  Auto-Pipeline@Example.Local ")
    assert policy.is_service_email("auto-pipeline@example.local", settings)
    assert policy.is_service_email("AUTO-PIPELINE@example.local ", settings)
    assert not policy.is_service_email("someone@example.local", settings)
    # 설정이 비면 아무도 서비스 계정이 아니다 — 빈 이메일도.
    empty = _settings(autopipe_service_email="")
    assert not policy.is_service_email("", empty)
    assert not policy.is_service_email(None, empty)
    # 서비스 계정의 범위는 자동 도구의 둘뿐 — `read` 도, 관리 범위도 없다.
    assert set(policy.SERVICE_SCOPES) == {policy.READ_SCOPE, policy.SUBMIT_SCOPE}
    assert policy.ADMIN_SCOPE not in policy.SERVICE_SCOPES


def test_profile_내용_해시는_정규_JSON_이다() -> None:
    """열쇠 차례 · 공백이 달라도 같은 내용이면 같은 해시 — 엔진의 입력 지문이 흔들리지 않게."""
    criteria = [
        {"column": "mode:1", "op": ">=", "value": 300.0, "unit": "Hz", "source": "규격"}
    ]
    one = content_hash({"recipe": "modal", "modes": 6}, criteria, {"column": "mass_kg"})
    two = content_hash({"modes": 6, "recipe": "modal"}, criteria, {"column": "mass_kg"})
    assert one == two and len(one) == 64
    changed = [{**criteria[0], "value": 310.0}]
    assert content_hash({"recipe": "modal", "modes": 6}, changed, {"column": "mass_kg"}) != one
    assert content_hash({"recipe": "modal", "modes": 6}, criteria, None) != one
