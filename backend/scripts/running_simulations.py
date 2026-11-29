"""도는 해석 작업 — `deploy.sh update` 가 서비스를 내리기 **전에** 묻는다.

    python scripts/running_simulations.py

첫 줄은 기계가 읽는 셈(`running=<도는 수> queued=<대기 수>`), 그 뒤는 사람이 읽는 목록
(도는 것마다 한 줄). 갱신은 해석 워커를 다시 띄운다 — 도는 해석이 있으면 사람이 고른다:
끝날 때까지 기다림 · 지금 멈추고 다시 대기 · 그만(`deploy.sh` 의 `update_running_solves`).

**모델이 아니라 SQL 로 읽는다** — 이것은 **새 이미지**로 **지금(옛 판의) DB** 를 읽는다.
모델이 그사이 더한 칸을 고르면 옛 DB 에서 「칸이 없다」 로 멈춘다. 고르는 칸(id · recipe ·
status · spec · started_at · worker_id · deleted_at)은 첫 판부터 있다.
"""

from __future__ import annotations

import sys
from pathlib import Path

from sqlalchemy import bindparam, create_engine, text

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.config import get_settings

#: 도는 상태 — `simulations/models.py` 의 RUNNING_STATUSES 와 같다(모델을 들이지 않는다).
RUNNING = ("fetching", "modeling", "solving", "extracting")

RUNNING_SQL = text(
    "SELECT id, recipe, status, spec->>'solve_on' AS solve_on, started_at, worker_id "
    "FROM simulations WHERE status IN :running AND deleted_at IS NULL "
    "ORDER BY started_at NULLS LAST"
).bindparams(bindparam("running", expanding=True))
QUEUED_SQL = text(
    "SELECT count(*) FROM simulations WHERE status = 'queued' AND deleted_at IS NULL"
)


def main() -> int:
    engine = create_engine(str(get_settings().database_url))
    with engine.connect() as conn:
        running = conn.execute(RUNNING_SQL, {"running": list(RUNNING)}).all()
        queued = conn.execute(QUEUED_SQL).scalar_one()
    print(f"running={len(running)} queued={queued}")
    for row in running:
        where = "STE" if row.solve_on == "ste" else "이 서버"
        started = row.started_at.strftime("%Y-%m-%d %H:%M") if row.started_at else "모름"
        who = row.worker_id or "워커 모름"
        print(f"  - {str(row.id)[:8]} {row.recipe} · {row.status} 단계 · {where}", end="")
        print(f" · 시작 {started} ({who})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
