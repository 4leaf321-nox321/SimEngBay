"""엑셀 · CSV 셀 읽기와 정의 초안 — SP ADR 0123 K 의 키트 고침을 이 키트 판(SP v0.4.111)에 맞춰
옮긴 것. 값은 전부 지어낸 것이다.
"""

from __future__ import annotations

from pathlib import Path

import sp_work


def test_매크로_통합_문서도_엑셀_원천으로_할_일이_뜬다(tmp_path: Path) -> None:
    """`.xlsm` 이 「기타」 이던 때는 조사 · 대응 · 변환 할 일이 아예 뜨지 않았다(SP ADR 0123
    K12 — 안 쓴 열 기능은 이 판에 없어 `.xlsm` 만 옮겼다)."""
    folder = tmp_path / "작업"
    sp_work.init(folder, title="계획")
    (folder / sp_work.SOURCES / "계획.xlsm").write_bytes(b"PK")
    state = sp_work.status(folder)
    assert [(one["name"], one["kind"]) for one in state["sources"]] == [("계획.xlsm", "엑셀")]
    assert "계획.xlsm: 조사 — source_profile(다른 시트는 sheet)" in state["next"]
