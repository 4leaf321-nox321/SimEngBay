"""시험 작업자 DB(`<개발 DB>_gw<N>_test`)를 지운다 — `pytest -n 8` 뒤에.

    backend/.venv/bin/python scripts/drop_test_worker_dbs.py     # backend/.env 의 DATABASE_URL
    DATABASE_URL=… backend/.venv/bin/python scripts/drop_test_worker_dbs.py

**이 접속 계정이 주인이고 이름이 개발 DB 로 시작하는 것만** 지운다. 이 PC 의 PostgreSQL 에는
다른 프로젝트의 작업자 DB(`<그쪽>_gw<N>_test`)도 있다 — 2026-11-29 에 `_gw[0-9]+_test$` 로만
골랐다가 그쪽 것까지 잡혔다(주인이 달라 첫 대상에서 멈춰 지운 것은 없었다). 개발 DB ·
`<개발 DB>_test` · `<개발 DB>_template` 은 건드리지 않는다.
"""

from __future__ import annotations

import os
import re
import sys
from pathlib import Path

import psycopg
from sqlalchemy.engine import make_url

ENV_FILE = Path(__file__).resolve().parents[1] / "backend" / ".env"


def _database_url() -> str:
    given = os.environ.get("DATABASE_URL", "").strip()
    if given:
        return given
    if not ENV_FILE.is_file():
        sys.exit(f"DATABASE_URL 도 {ENV_FILE} 도 없습니다")
    lines = [one for one in ENV_FILE.read_text(encoding="utf-8-sig").splitlines()]
    found = [one.split("=", 1)[1].strip() for one in lines if one.startswith("DATABASE_URL=")]
    if not found:
        sys.exit(f"{ENV_FILE} 에 DATABASE_URL 이 없습니다")
    return found[-1]


def main() -> int:
    url = make_url(_database_url())
    stem = url.database or ""
    if not re.fullmatch(r"[A-Za-z0-9_]+", stem):
        sys.exit(f"개발 DB 이름을 읽지 못했습니다: {stem!r}")
    dsn = url.set(drivername="postgresql", database="postgres").render_as_string(
        hide_password=False
    )
    with psycopg.connect(dsn, autocommit=True) as conn:
        names = [
            row[0]
            for row in conn.execute(
                "SELECT d.datname FROM pg_database d JOIN pg_roles r ON r.oid = d.datdba "
                "WHERE r.rolname = current_user AND d.datname ~ %s",
                (f"^{stem}_gw[0-9]+_test$",),
            )
        ]
        for name in names:
            conn.execute(f'DROP DATABASE "{name}"')
    print("지움:", ", ".join(sorted(names)) or "없음")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
