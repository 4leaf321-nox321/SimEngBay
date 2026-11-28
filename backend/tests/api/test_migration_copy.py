"""마이그레이션의 사본이 **모델로 선 것과 같은 글인가** — 함수 · 트리거.

시험은 모델(+ 모듈의 DDL — `objects/refindex.py` · `effectivity.py` · `pinning.py` …)로
스키마를 세우고, 운영은 마이그레이션으로 세운다. 사본이 어긋나도 시험은 다 통과하고, 그
어긋남은 운영에서만 드러난다 — 그것도 오류가 아니라 「관련 객체」 에서 조용히 빠지는
줄(참조 색인), 기간이 겹치는 선(유효 기간), 영영 낡지 않는 계보 선으로.

SP 는 이것을 마이그레이션마다(0049 · 0075 · 0086 · 0088) 글로 견줬다. SimEngBay 는 SP 의 마지막
판을 `0015_sp_ontology` 한 번에 들였고, 그 사본은 SP DB 에서 뽑은 `pg_get_functiondef` ·
`pg_get_triggerdef` 의 글이다(ADR 0015) — 그래서 **시험 DB 의 카탈로그에서 같은 함수로 뽑아**
견준다. 함수 · 트리거를 고치면 새 마이그레이션에 그 글을 싣고 `COPIES` 에 더한다(뒤가 앞을
덮는다).

0015 의 확장 통계(`STATISTICS`)는 마이그레이션에만 있다 — 큰 참조 색인의 계획을 고치는 것이라
모델에는 없다(SP 0062 와 같다).
"""

from __future__ import annotations

import importlib.util
import re
from pathlib import Path
from types import ModuleType

from sqlalchemy import text
from sqlalchemy.orm import Session

VERSIONS = Path(__file__).resolve().parents[2] / "migrations" / "versions"
#: 함수 · 트리거의 사본을 실은 마이그레이션 — 차례대로(뒤가 앞을 덮는다).
COPIES = ("0015_sp_ontology",)

_FUNCTION = re.compile(r"CREATE OR REPLACE FUNCTION public\.(\w+)\(")
_TRIGGER = re.compile(r"CREATE TRIGGER (\w+) ")


def _migration(name: str) -> ModuleType:
    spec = importlib.util.spec_from_file_location(name, VERSIONS / f"{name}.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _latest(attr: str, pattern: re.Pattern[str]) -> dict[str, str]:
    merged: dict[str, str] = {}
    for name in COPIES:
        for ddl in getattr(_migration(name), attr):
            found = pattern.match(ddl)
            assert found is not None, ddl[:80]
            merged[found.group(1)] = ddl
    return merged


def test_함수는_마이그레이션의_사본과_같은_글이다(db: Session) -> None:
    mine = {
        name: body
        for name, body in db.execute(
            text(
                "SELECT p.proname, pg_get_functiondef(p.oid) FROM pg_proc p"
                " JOIN pg_namespace n ON n.oid = p.pronamespace"
                " WHERE n.nspname = 'public' AND p.prokind = 'f'"
                # 확장(pg_trgm · btree_gist)이 public 에 둔 함수는 뺀다.
                " AND NOT EXISTS (SELECT 1 FROM pg_depend d"
                "                  WHERE d.objid = p.oid AND d.deptype = 'e')"
            )
        )
    }
    latest = _latest("FUNCTIONS", _FUNCTION)
    # 양쪽 다 — 모델에만 있으면 운영에 없는 함수, 마이그레이션에만 있으면 시험이 못 보는
    # 함수다.
    assert set(mine) == set(latest), set(mine) ^ set(latest)
    for name, body in mine.items():
        # `pg_get_functiondef` 는 끝에 줄바꿈을 붙인다 — 사본은 그것을 떼고 실었다.
        assert body.strip() == latest[name].strip(), name


def test_트리거는_마이그레이션의_사본과_같은_글이다(db: Session) -> None:
    mine = {
        name: body
        for name, body in db.execute(
            text(
                "SELECT t.tgname, pg_get_triggerdef(t.oid) FROM pg_trigger t"
                " JOIN pg_class c ON c.oid = t.tgrelid"
                " JOIN pg_namespace n ON n.oid = c.relnamespace"
                " WHERE n.nspname = 'public' AND NOT t.tgisinternal"
            )
        )
    }
    latest = _latest("TRIGGERS", _TRIGGER)
    assert set(mine) == set(latest), set(mine) ^ set(latest)
    for name, body in mine.items():
        assert body == latest[name], name
    # SP 0088 이 0086 의 트리거를 이름째 바꿨다 — 옛 이름이 다시 서면 둘이 함께 돈다.
    assert "object_relations_effectivity" not in mine
