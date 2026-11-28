"""접근 로그가 무엇을 안 남기는가.

폴링 경로를 안 빼면 표가 그 한 줄로 차서 **조회할 수 없는 크기**가 된다. 반대로 너무 넓게
빼면 남아야 할 기록이 말없이 사라지고, 그 사실은 감사 기록이 필요한 날에야 드러난다.
"""

from __future__ import annotations

import app.main  # noqa: F401 — import 가 곧 조립이다(폴링 경로를 등록한다)
from app.shared import access_log


def test_폴링_경로만_비껴간다() -> None:
    """**「/status 로 끝나면 전부」 가 아니다** — 나중에 생기는 다른 `/status` 까지 삼킨다.

    SP 판(ADR 0015)은 폴링 경로를 **맞은 라우트의 틀**로 견준다(`register_polling_route`) —
    작업 id 가 든 주소를 글자 그대로 적을 수 없어서다."""
    skipped = access_log._SKIP_ROUTES
    assert "/api/simulations/{simulation_id}/status" in skipped
    # 서버 화면이 10초마다 묻는 워커 상태 — 하루 8,640 줄이 된다.
    assert "/api/simulations/workers" in skipped
    assert "/api/health" in access_log._SKIP
    assert "/api/server/status" not in skipped
    assert "/api/simulations" not in skipped
