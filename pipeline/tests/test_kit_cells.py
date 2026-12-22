"""엑셀 · CSV 셀 읽기와 정의 초안 — SP ADR 0123 K 의 키트 고침을 이 키트 판(SP v0.4.111)에 맞춰
옮긴 것. 값은 전부 지어낸 것이다.

이 판에는 표 모양(SP ADR 0117) · 숫자 대응(`number`) · 날짜 판정(SP ADR 0114)이 없다 —
그 위에 선 SP 의 시험은 이 판의 자리(조사 보고서 · 정의 초안 · 변환 보고서)로 옮겨 적었다.
"""

from __future__ import annotations

import json
import zipfile
from pathlib import Path
from typing import Any
from xml.sax.saxutils import escape

import pytest
import sp_profile
import sp_table
import sp_work

_NS = 'xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"'
_RNS = 'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"'

#: 셀 서식 차례 — 0 보통 · 1 「0.0" kg"」 · 2 백분율(10) · 3 날짜(14) · 4 「#,##0,"천원"」(끝
#: 쉼표 — 셀 값을 1000 으로 나눠 보인다) · 5 「#,##0,」(단위 없이 나눠 보인다) · 6 날짜와 시각
#: (`yyyy-mm-dd hh:mm`) · 시각만 — 7 h:mm(20) · 8 [h]:mm:ss(46, 경과 시간) · 9 사용자
#: 「hh:mm」 · 10 사용자 「[h]:mm」 · 11 한국어 판 h"시" mm"분"(32) · 12 h:mm:ss(21).
_STYLES = (
    f"<styleSheet {_NS}>"
    '<numFmts count="6"><numFmt numFmtId="164" formatCode="0.0&quot; kg&quot;"/>'
    '<numFmt numFmtId="165" formatCode="#,##0,&quot;천원&quot;"/>'
    '<numFmt numFmtId="166" formatCode="#,##0,"/>'
    '<numFmt numFmtId="167" formatCode="yyyy\\-mm\\-dd hh:mm"/>'
    '<numFmt numFmtId="168" formatCode="hh:mm"/>'
    '<numFmt numFmtId="169" formatCode="[h]:mm"/></numFmts>'
    '<cellXfs count="13"><xf numFmtId="0"/><xf numFmtId="164"/><xf numFmtId="10"/>'
    '<xf numFmtId="14"/><xf numFmtId="165"/><xf numFmtId="166"/><xf numFmtId="167"/>'
    '<xf numFmtId="20"/><xf numFmtId="46"/><xf numFmtId="168"/><xf numFmtId="169"/>'
    '<xf numFmtId="32"/><xf numFmtId="21"/>'
    "</cellXfs></styleSheet>"
)


class Error(str):
    """수식 오류 칸(`t="e"`) — 엑셀이 계산하지 못한 값(`#N/A` · `#REF!`)."""


Cell = str | tuple[str, int] | None
"""글(`Error` 면 수식 오류) · (숫자, 서식) · 빈 칸."""


def _book(path: Path, rows: list[list[Cell]]) -> Path:
    """시트 하나(「부품」)짜리 통합 문서 — 셀 서식은 `_STYLES` 의 차례."""
    lines = []
    for number, row in enumerate(rows, start=1):
        cells = []
        for column, cell in enumerate(row):
            ref = f"{chr(65 + column)}{number}"
            if cell is None:
                continue
            if isinstance(cell, Error):
                cells.append(
                    f'<c r="{ref}" t="e"><f>VLOOKUP(A{number},목록!A:B,2,0)</f>'
                    f"<v>{escape(cell)}</v></c>"
                )
            elif isinstance(cell, str):
                cells.append(f'<c r="{ref}" t="inlineStr"><is><t>{escape(cell)}</t></is></c>')
            else:
                value, style = cell
                cells.append(f'<c r="{ref}" s="{style}"><v>{value}</v></c>')
        lines.append(f'<row r="{number}">{"".join(cells)}</row>')
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr(
            "xl/workbook.xml",
            f'<workbook {_NS} {_RNS}><sheets><sheet name="부품" sheetId="1" r:id="rId1"/>'
            "</sheets></workbook>",
        )
        archive.writestr(
            "xl/_rels/workbook.xml.rels",
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/'
            'relationships"><Relationship Id="rId1" Target="worksheets/sheet1.xml" Type="x"/>'
            "</Relationships>",
        )
        archive.writestr("xl/styles.xml", _STYLES)
        archive.writestr(
            "xl/worksheets/sheet1.xml",
            f"<worksheet {_NS}><sheetData>{''.join(lines)}</sheetData></worksheet>",
        )
    return path


def _props(path: Path, *, slug: str = "part", **options: Any) -> dict[str, Any]:
    """조사 → 정의 초안 — 초안 전체(`_props` 는 열 이름 → 칸)."""
    result, _text = sp_profile.run(path, **options)
    found = sp_profile.draft(sp_table.read_table(path), result, slug=slug, **options)
    found["_props"] = {one["_column"]: one for one in found["types"][0]["properties"]}
    return found


def _convert(
    tmp_path: Path, source: str, rows_of: Any, key: str, fields: dict[str, Any]
) -> tuple[str, dict[str, dict[str, Any]]]:
    """작업 폴더에 원천 하나와 대응(타입 part)을 두고 옮긴다 → (보고서, 식별자 → 행)."""
    folder = tmp_path / "작업"
    sp_work.init(folder, title="원천")
    path = folder / sp_work.SOURCES / source
    rows_of(path)
    spec = {
        "format": "sp-table/1",
        "types": [{"type_slug": "part", "key": {"column": key}, "fields": fields}],
    }
    mapping = folder / sp_work.MAPPING / f"{Path(source).stem}.table.json"
    mapping.write_text(json.dumps(spec, ensure_ascii=False), encoding="utf-8")
    run = folder / "runs" / "2026-12-22-원천"
    _ok, report = sp_table.convert(mapping, path, run, root=folder)
    out: dict[str, dict[str, Any]] = {}
    for batch in sorted((run / "objects").glob("*.json")):
        for one in json.loads(batch.read_text(encoding="utf-8"))["rows"]:
            out[one["key"]] = one
    return report, out


# --------------------------------------------------------------------------
# K12 — 매크로 통합 문서
# --------------------------------------------------------------------------


def test_매크로_통합_문서도_엑셀_원천으로_할_일이_뜬다(tmp_path: Path) -> None:
    """`.xlsm` 이 「기타」 이던 때는 조사 · 대응 · 변환 할 일이 아예 뜨지 않았다(SP ADR 0123
    K12 — 안 쓴 열 기능은 이 판에 없어 `.xlsm` 만 옮겼다)."""
    folder = tmp_path / "작업"
    sp_work.init(folder, title="계획")
    (folder / sp_work.SOURCES / "계획.xlsm").write_bytes(b"PK")
    state = sp_work.status(folder)
    assert [(one["name"], one["kind"]) for one in state["sources"]] == [("계획.xlsm", "엑셀")]
    assert "계획.xlsm: 조사 — source_profile(다른 시트는 sheet)" in state["next"]


# --------------------------------------------------------------------------
# K10 — 아주 작은 수 · 이름 칸 후보
# --------------------------------------------------------------------------


def _materials(path: Path) -> Path:
    rows: list[list[Cell]] = [["재질코드", "재질명", "열팽창계수", "불량률"]]
    for n in range(1, 25):
        rows.append(
            [f"M-{n:03d}", f"재질 {n}", (f"{1.1 + n / 100:.3f}E-05", 0), (f"{n}E-06", 0)]
        )
    return _book(path, rows)


def test_엑셀의_아주_작은_수는_지수_없이_읽어_숫자로_초안하고_옮긴다(tmp_path: Path) -> None:
    path = _materials(tmp_path / "재질.xlsx")
    table = sp_table.read_table(path)
    assert table.rows[0][1]["열팽창계수"] == "0.0000111"
    assert table.rows[0][1]["불량률"] == "0.000001"
    props = _props(path, slug="mat", enum_limit=3)["_props"]
    # 예전에는 「1.11e-05」 로 읽어 글 칸이 되었다.
    assert props["열팽창계수"]["data_type"] == "number"
    assert props["불량률"]["data_type"] == "number"
    _report, objects = _convert(
        tmp_path, "재질.xlsx", _materials, "재질코드", {"cte": {"column": "열팽창계수"}}
    )
    # 이 판의 대응에는 숫자 바꾸기가 없다 — 지수 없는 글을 플랫폼이 숫자로 읽는다.
    assert objects["M-001"]["cte"] == "0.0000111" and objects["M-024"]["cte"] == "0.0000134"


def test_CSV_의_지수_표기도_숫자로_초안한다(tmp_path: Path) -> None:
    source = tmp_path / "재질.csv"
    lines = ["재질코드,열팽창계수"] + [f"M-{n},{1.1 + n / 100:.3f}E-05" for n in range(1, 25)]
    source.write_text("\n".join(lines), encoding="utf-8")
    found = _props(source, slug="mat", enum_limit=3)
    assert found["_props"]["열팽창계수"]["data_type"] == "number"
    # 이름 열이 없는 표 — 예전에는 그 숫자 열이 이름 칸이 되어 칸을 잃었다.
    assert found["_label_column"] is None


def test_이름_칸은_짧은_글_열에서만_고르고_주소_긴_글_열은_건너뛴다(tmp_path: Path) -> None:
    source = tmp_path / "문서.csv"
    lines = ["문서번호,링크,요약,비고"]
    for n in range(1, 31):
        summary = f"{n}번 문서는 " + "시험 조건과 판정 기준을 정리한 내용이다. " * 4
        lines.append(f"D-{n:03d},https://docs.example/d/{n},{summary},메모 {n}호")
    source.write_text("\n".join(lines), encoding="utf-8")
    found = _props(source, slug="doc", enum_limit=3)
    props = found["_props"]
    # 예전에는 종류가 같으면 앞 열인 「링크」 가 이름 칸이 되었다(객체 이름이 주소 · 긴 글).
    assert found["_label_column"] == "비고"
    assert props["링크"]["data_type"] == "url" and props["요약"]["data_type"] == "text_long"


def test_정의_초안은_열마다_값을_한_번만_훑는다(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """이름 칸 후보를 거르느라 칸 초안을 한 번 더 구하면 큰 표의 초안이 두 배 걸린다 — 날짜
    판정은 열마다 값 하나에 한 번이다."""
    source = tmp_path / "부품.csv"
    lines = ["품번,품명,비고,측정일시,중량"]
    for n in range(1, 31):
        lines.append(f"P-{n:03d},부품 {n}호,메모 {n},2026-03-{n:02d} 09:05:00,{n * 0.37:.2f}")
    source.write_text("\n".join(lines), encoding="utf-8")
    table = sp_table.read_table(source)
    result, _text = sp_profile.run(source, enum_limit=5)
    seen: list[str] = []
    real = sp_table._as_date

    def counted(text: str) -> str | None:
        seen.append(text)
        return real(text)

    monkeypatch.setattr(sp_table, "_as_date", counted)
    found = sp_profile.draft(table, result, slug="part", enum_limit=5)
    assert (found["_key_column"], found["_label_column"]) == ("품번", "품명")
    # 식별자 열 밖의 넷을 30행씩 — 두 번 훑으면 후보 넷을 한 번씩 더 훑어 210번이다.
    assert len(seen) == 4 * 30, len(seen)
