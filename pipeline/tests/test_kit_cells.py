"""엑셀 · CSV 셀 읽기와 정의 초안 — SP ADR 0123 K 의 키트 고침을 이 키트 판(SP v0.4.111)에 맞춰
옮긴 것. 값은 전부 지어낸 것이다.

이 판에는 표 모양(SP ADR 0117) · 숫자 대응(`number`) · 날짜 판정(SP ADR 0114)이 없다 —
그 위에 선 SP 의 시험은 이 판의 자리(조사 보고서 · 정의 초안 · 변환 보고서)로 옮겨 적었다.
"""

from __future__ import annotations

import json
import zipfile
from datetime import datetime, timedelta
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


# --------------------------------------------------------------------------
# K11 · N11 — 날짜와 시각
# --------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("2026-03-02 09:05:00", datetime(2026, 3, 2, 9, 5)),
        ("2026-03-02T09:05", datetime(2026, 3, 2, 9, 5)),
        ("2024.3.5 13:05", datetime(2024, 3, 5, 13, 5)),
        ("2024-03-05 9:05:30", datetime(2024, 3, 5, 9, 5, 30)),
        # 날짜 뒤의 시각은 초 아래도 받는다(플랫폼 `_TIME`).
        ("2024.3.5 13:05:30.25", datetime(2024, 3, 5, 13, 5, 30)),
        ("2024.3.5 101:00", None),
        (" 2026-03-02 09:05:00 ", datetime(2026, 3, 2, 9, 5)),
        ("2026-03-02", None),
        ("20260302", None),
        ("2026-03", None),
        # 쌍점 없는 ISO 날짜시각 — 플랫폼 표 추론(`fromisoformat`) · 기간 읽기가 시각으로
        # 받는다. 쌍점으로 가르면 키트만 못 읽는다(SP ADR 0123 N11).
        ("20260302T090500", datetime(2026, 3, 2, 9, 5)),
        ("2026-03-01T00", datetime(2026, 3, 1)),
        ("2026-03-01 09", datetime(2026, 3, 1, 9)),
        # 날짜 표기가 아닌 ISO 주 날짜도 플랫폼 표 추론은 날짜와 시각으로 본다.
        ("2026-W10-1", datetime(2026, 3, 2)),
        # 날짜 표기 + 빈칸 + 시각은 날짜 표기가 플랫폼과 같다(「20240305」 · 연월도).
        ("20240305 13:05", datetime(2024, 3, 5, 13, 5)),
        # 숫자만은 날짜 표기가 아니면 시각도 아니다(`fromisoformat` 도 거절한다).
        ("202603021234", None),
        ("12:30", None),
        ("2024.3.5 25:05", None),
        ("2026-03-02 오전 9:05", None),
        ("2024년 3월 5일 13:05", None),
        ("P-12:30", None),
    ],
)
def test_날짜와_시각은_플랫폼이_시각으로_읽는_모양만_센다(
    text: str, expected: datetime | None
) -> None:
    # 날짜만 · 시각만 · 없는 시각 · 「오전」 은 플랫폼도 날짜와 시각으로 받지 않는다.
    assert sp_table.moment_of(text) == expected


def test_정의_초안은_날짜와_시각_열을_datetime_으로_본다() -> None:
    values = [
        f"2026-03-{day:02d} {hour:02d}:05:00" for day in range(1, 11) for hour in (9, 14)
    ]
    one = sp_profile._guess("측정일시", values, show_values=False, enum_limit=20)
    # 예전에는 「글」 이었다 — 날짜 판정은 시각이 붙은 값을 날짜로 세지 않는다.
    assert one["data_type"] == "datetime"
    assert one["_why"] == "값 20개 중 20개가 날짜와 시각"
    # 엑셀의 0시 셀은 날짜만 나온다 — 섞여도 날짜와 시각이다.
    mixed = sp_profile._guess(
        "측정일시", values[:15] + ["2026-03-20"] * 5, show_values=False, enum_limit=20
    )
    assert mixed["data_type"] == "datetime"
    assert "날짜만 적힌 5개는 그날 0시로 본다" in mixed["_why"], mixed["_why"]


def test_정의_초안은_쌍점_없는_ISO_날짜시각_열도_datetime_으로_본다() -> None:
    """플랫폼 표 추론은 `fromisoformat` 으로 「20260302T090500」 을 날짜와 시각으로 읽는다 —
    쌍점이 있는 값만 세면 초안이 그 열을 글 칸으로 둔다(SP ADR 0123 N11)."""
    values = [f"202603{day:02d}T{hour:02d}0500" for day in range(1, 11) for hour in (9, 14)]
    one = sp_profile._guess("측정일시", values, show_values=False, enum_limit=20)
    assert one["data_type"] == "datetime", one
    assert one["_why"] == "값 20개 중 20개가 날짜와 시각"


def test_날짜_열에_시각이_붙은_값이_있으면_초안의_근거에_적는다() -> None:
    one = sp_profile._guess(
        "등록일",
        [f"2026-03-{day:02d}" for day in range(1, 20)] + ["2026-03-20 14:00:00"],
        show_values=False,
        enum_limit=20,
    )
    assert one["data_type"] == "date"
    assert "시각이 붙은 값 1개는 날짜 칸이 받지 않는다" in one["_why"], one["_why"]


def test_초안이_날짜와_시각인_칸을_다른_종류로_정의하면_옮기기_보고서가_알린다() -> None:
    why = "값 20개 중 20개가 날짜와 시각"
    draft = {
        "types": [
            {
                "properties": [
                    {"_column": "측정일시", "data_type": "datetime", "_why": why},
                    {"_column": "점검일시", "data_type": "datetime", "_why": why},
                    {
                        "_column": "등록일",
                        "data_type": "date",
                        "_why": "값 20개 중 20개가 날짜",
                    },
                ]
            }
        ]
    }
    ontology = {
        "types": [
            {
                "slug": "log",
                "properties": [
                    {"key": "measured_at", "data_type": "text"},
                    {"key": "checked_at", "data_type": "date"},
                    {"key": "registered", "data_type": "datetime"},
                ],
            }
        ]
    }
    fields = {
        "measured_at": {"column": "측정일시"},
        "checked_at": {"column": "점검일시"},
        "registered": {"column": "등록일"},
    }
    gaps = sp_table.draft_gaps(draft, ontology, [{"type_slug": "log", "fields": fields}])
    # 날짜를 날짜와 시각으로 넓힌 것(등록일)은 다르다고 하지 않는다.
    assert gaps == [
        f"- 「측정일시」 → log.measured_at: 초안은 날짜와 시각({why}) · 정의는 글",
        f"- 「점검일시」 → log.checked_at: 초안은 날짜와 시각({why}) · 정의는 날짜",
    ]


def test_엑셀의_날짜와_시각_열은_datetime_으로_초안하고_이름_칸으로_고르지_않는다(
    tmp_path: Path,
) -> None:
    base = datetime(1899, 12, 30)
    rows: list[list[Cell]] = [["측정번호", "측정일시", "온도"]]
    for n in range(1, 25):
        at = datetime(2026, 3, 2, 9, 5) + timedelta(hours=7 * n)
        serial = (at - base) / timedelta(days=1)
        rows.append([f"M-{n:03d}", (repr(serial), 6), (f"{20 + n / 10:.1f}", 0)])
    path = _book(tmp_path / "측정.xlsx", rows)
    assert sp_table.read_table(path).rows[0][1]["측정일시"] == "2026-03-02 16:05:00"
    found = _props(path, slug="measure", enum_limit=3)
    # 예전에는 이름 칸(「측정일시」)으로 골라 객체 이름이 「2026-03-02 16:05:00」 이 되었고,
    # 이름 열이 있으면 글 칸이었다 — 플랫폼 표 추론은 같은 값을 datetime 으로 본다.
    assert found["_key_column"] == "측정번호"
    assert found["_label_column"] is None
    assert found["_props"]["측정일시"]["data_type"] == "datetime"
    assert found["_props"]["측정일시"]["_why"] == "값 24개 중 24개가 날짜와 시각"
