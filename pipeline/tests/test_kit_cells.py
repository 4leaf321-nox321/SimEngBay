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


# --------------------------------------------------------------------------
# K13 — 시각만 든 엑셀 셀
# --------------------------------------------------------------------------


def test_시각만_보이는_엑셀_칸은_기준일을_붙이지_않고_시각으로_읽는다(tmp_path: Path) -> None:
    """**시각 서식을 날짜로 읽었다**(SP ADR 0123 K13) — 근무표에서 「09:30」 으로 보이는 셀이
    「1899-12-30 09:30:00」 으로, 30시간 경과([h]:mm:ss)가 「1899-12-31 06:00:00」 으로,
    사용자 서식 hh:mm 의 「17:45」 가 「0.739583333333333」 으로 실렸다. 글 칸이면 문제 없이
    그대로 저장됐다."""
    rows: list[list[Cell]] = [["사번", "시작", "작업시간", "종료", "누적", "점심", "퇴근"]]
    rows.append(
        [
            "E-1",
            ("0.395833333333333", 7),
            ("0.885416666666667", 8),
            ("0.739583333333333", 9),
            ("1.5", 10),
            ("0.5", 11),
            ("0.75", 12),
        ]
    )
    rows.append(
        [
            "E-2",
            ("0.396145833333333", 7),
            ("1.25", 8),
            ("45356.5451388889", 9),
            ("0.0625", 10),
            ("0.541666666666667", 11),
            ("0.999999999", 12),
        ]
    )
    table = sp_table.read_table(_book(tmp_path / "근무표.xlsx", rows))
    first, second = (row for _number, row in table.rows)
    assert (first["시작"], first["작업시간"], first["종료"]) == ("09:30", "21:15:00", "17:45")
    # 초가 있으면 초까지 · 경과 시간은 날로 넘기지 않고 시간 수로 · 날짜가 든 값은 날짜와
    # 시각으로.
    assert (second["시작"], second["작업시간"], second["종료"]) == (
        "09:30:27",
        "30:00:00",
        "2024-03-05 13:05:00",
    )
    assert (first["누적"], second["누적"]) == ("36:00", "01:30")
    assert (first["점심"], second["점심"]) == ("12:00", "13:00"), '한국어 판 h"시" mm"분"'
    assert (first["퇴근"], second["퇴근"]) == ("18:00:00", "00:00:00")

    # 조사도 날짜로 세지 않고(「1899」 가 없다), 초안은 글 칸으로 두되 이름 칸으로 고르지
    # 않는다.
    rows = [["사번", "시작"]]
    rows.extend([f"E-{n}", (str((8 * 60 + 15 * n) / 1440), 7)] for n in range(1, 13))
    path = _book(tmp_path / "근무표2.xlsx", rows)
    _result, text = sp_profile.run(path, enum_limit=3)
    assert "1899" not in text, text
    found = _props(path, slug="shift", enum_limit=3)
    assert found["_label_column"] is None
    assert found["_props"]["시작"]["data_type"] == "text"
    assert found["_props"]["시작"]["_why"].startswith("값 12개 중 12개가 시각(HH:MM)")


def test_100시간이_넘는_경과_시간도_시각으로_세고_이름_칸으로_고르지_않는다(
    tmp_path: Path,
) -> None:
    """시각만 적힌 값의 규칙이 날짜 뒤의 시각 규칙과 같은 이름이면 뒤의 것(시가 두 자리)이
    앞의 것을 덮어 「101:00:00」 을 시각으로 못 센다 — 이름 열이 없는 근무표에서 「누적근무」
    가 이름 칸이 되고 「12:99」 는 시각으로 센다(SP 고침의 검토)."""
    rows: list[list[Cell]] = [["사번", "누적근무"]]
    rows.extend([f"E-{n:03d}", (str((100 + n) / 24), 8)] for n in range(1, 25))
    path = _book(tmp_path / "누적.xlsx", rows)
    table = sp_table.read_table(path)
    assert (table.rows[0][1]["누적근무"], table.rows[-1][1]["누적근무"]) == (
        "101:00:00",
        "124:00:00",
    )
    assert sp_table.clock_of("101:00:00") and sp_table.clock_of("12345:30")
    assert not sp_table.clock_of("12:99") and not sp_table.clock_of("9:5")
    found = _props(path, slug="shift", enum_limit=3)
    assert found["_label_column"] is None
    assert found["_props"]["누적근무"]["data_type"] == "text"
    assert found["_props"]["누적근무"]["_why"].startswith("값 24개 중 24개가 시각(HH:MM)")


@pytest.mark.parametrize(
    ("code", "time", "seconds"),
    [
        ("hh:mm", "clock", False),
        ("h:mm:ss", "clock", True),
        ("mm:ss", "clock", True),
        ('h"시" mm"분"', "clock", False),
        ("[$-412]AM/PM h:mm", "clock", False),
        ("[h]:mm", "elapsed", False),
        ("[h]:mm:ss", "elapsed", True),
        ("[mm]:ss", "elapsed", True),
        ("yyyy-mm-dd hh:mm", "", False),
        ("mmm", "", False),
        ('0"시간"', "", False),
        ("#,##0_);(#,##0)", "", False),
    ],
)
def test_사용자_서식에서_시각만_보이는_것을_가린다(
    code: str, time: str, seconds: bool
) -> None:
    # 분(m)은 시 · 초 곁에서만 분이다 — 홀로면 달(`mmm` 은 달 이름). 연 · 일이 있으면 날짜다.
    style = sp_table._style_of(code)
    assert (style.time, style.seconds) == (time, seconds)
    assert style.date is (code == "yyyy-mm-dd hh:mm")


# --------------------------------------------------------------------------
# K4 — 수식 오류 칸(#N/A · #REF!)
# --------------------------------------------------------------------------


def _supplied(rows: int = 24) -> list[list[Cell]]:
    """공급사 · 재질이 다른 시트를 VLOOKUP 하는 표 — 못 찾은 행이 #N/A · #REF!."""
    suppliers: list[Cell] = ["대한정밀", "한빛금속", Error("#N/A")]
    materials: list[Cell] = ["AL6061", "SS400", "SUS304", Error("#REF!")]
    out: list[list[Cell]] = [["품번", "부품명", "공급사", "재질"]]
    for n in range(1, rows + 1):
        out.append([f"P-{n:03d}", f"부품 {n}호", suppliers[n % 3], materials[n % 4]])
    return out


#: `_supplied()` 의 수식 오류 — 공급사는 3행부터 세 행마다, 재질은 4행부터 네 행마다.
_ERRORS = {
    "count": 14,
    "kinds": {"#N/A": 8, "#REF!": 6},
    "columns": {
        "공급사": {"count": 8, "rows": [3, 6, 9, 12, 15, 18, 21, 24]},
        "재질": {"count": 6, "rows": [4, 8, 12, 16, 20, 24]},
    },
}


def test_수식_오류_칸은_빈칸으로_읽고_열과_행을_모은다(tmp_path: Path) -> None:
    """글처럼 읽던 때는 「#N/A」 가 글 칸에 그대로 실렸다(SP ADR 0123 K4 — 표 모양 기능이
    이 판에 없어 `Table.formula_errors` 와 보고서 줄로 알린다)."""
    rows = _supplied()
    # 수식을 아래로 끌어 둔 빈 행 — 오류뿐이라 빈 행으로 건너뛴다(값 행의 오류로 세지 않는다).
    rows.append([None, None, Error("#N/A"), Error("#N/A")])
    table = sp_table.read_table(_book(tmp_path / "부품.xlsx", rows))
    values = {row["품번"]: row for _number, row in table.rows}
    assert values["P-002"]["공급사"] == "" and values["P-003"]["재질"] == ""
    assert values["P-001"]["공급사"] == "한빛금속"
    assert len(table.rows) == 24 and table.blank_rows == 1
    assert table.formula_errors == _ERRORS
    line = sp_table.formula_error_line(table.formula_errors)
    assert (
        "수식 오류 값 14개(#N/A 8 · #REF! 6) — 공급사 8(3 · 6 · 9 · 12 · 15 · 18 · 21 · 24행)"
        " · 재질 6(4 · 8 · 12 · 16 · 20 · 24행)" in line
    ), line
    assert "빈칸으로 읽었다" in line and "사람에게 묻는다" in line


def test_조사_초안은_수식_오류를_고를_값에_넣지_않고_까닭을_남긴다(tmp_path: Path) -> None:
    path = _book(tmp_path / "부품.xlsx", _supplied())
    result, text = sp_profile.run(path, show_values=True, enum_limit=5)
    assert result["formula_errors"] == _ERRORS
    assert "## 0. 수식 오류(먼저 볼 것)" in text
    assert "수식 오류 값 14개(#N/A 8 · #REF! 6)" in text
    assert "수식 오류 값 14" in sp_profile.brief(result)
    found = _props(path, show_values=True, enum_limit=5)
    props = found["_props"]
    # 예전에는 ['#N/A', '대한정밀', '한빛금속'] · ['#REF!', 'AL6061', 'SS400', 'SUS304'].
    assert props["공급사"]["enum_options"] == ["대한정밀", "한빛금속"]
    assert props["재질"]["enum_options"] == ["AL6061", "SS400", "SUS304"]
    assert any("수식 오류 값(#N/A · #REF!)" in note for note in found["_notes"]), found[
        "_notes"
    ]


def test_수식_오류가_없으면_조사와_초안에_아무것도_더하지_않는다(tmp_path: Path) -> None:
    rows: list[list[Cell]] = [["품번", "공급사"]]
    rows += [[f"P-{n}", "대한정밀"] for n in range(1, 6)]
    path = _book(tmp_path / "부품.xlsx", rows)
    result, text = sp_profile.run(path, show_values=True)
    assert "formula_errors" not in result and "수식 오류" not in text
    assert "수식 오류" not in sp_profile.brief(result)
    assert not any("수식 오류" in note for note in _props(path)["_notes"])


def test_옮기기는_수식_오류를_글_칸에_싣지_않고_보고서_머리에_알린다(tmp_path: Path) -> None:
    report, rows = _convert(
        tmp_path,
        "부품.xlsx",
        lambda path: _book(path, _supplied()),
        "품번",
        {"supplier": {"column": "공급사"}, "material": {"column": "재질"}},
    )
    assert rows["P-002"].get("supplier") is None and rows["P-001"]["supplier"] == "한빛금속"
    assert rows["P-003"].get("material") is None
    assert not any("#" in str(one.get("supplier")) for one in rows.values())
    assert "표 모양(먼저 볼 것):" in report
    assert "수식 오류 값 14개(#N/A 8 · #REF! 6)" in report, report


def test_CSV_에_남은_엑셀_오류_글도_빈칸으로_읽고_알린다(tmp_path: Path) -> None:
    source = tmp_path / "부품.csv"
    lines = ["품번,공급사,비고"]
    lines += [f"P-{n},{'#N/A' if n % 3 == 0 else '대한정밀'},메모" for n in range(1, 10)]
    lines.append("P-10,대한정밀,#DIV/0!")
    source.write_text("\n".join(lines), encoding="utf-8")
    table = sp_table.read_table(source)
    values = {row["품번"]: row for _number, row in table.rows}
    assert values["P-3"]["공급사"] == "" and values["P-10"]["비고"] == ""
    assert table.formula_errors == {
        "count": 4,
        "kinds": {"#N/A": 3, "#DIV/0!": 1},
        "columns": {
            "공급사": {"count": 3, "rows": [4, 7, 10]},
            "비고": {"count": 1, "rows": [11]},
        },
    }


# --------------------------------------------------------------------------
# K2 일부 — % · 끝 쉼표 서식(셀 값과 보이는 값이 다르다)
# --------------------------------------------------------------------------


def _sales(path: Path) -> Path:
    """품질 · 재무 표 — 「불량률(%)」 은 % 서식(셀 0.011 → 1.1%), 「매출(천원)」 · 「매출2」 는
    `#,##0,"천원"`(셀 1234567 → 1,235천원), 「원가」 는 단위 없이 `#,##0,`, 「중량(kg)」 은
    셀 값 그대로 보이는 `0.0" kg"`."""
    rows: list[list[Cell]] = [
        ["품번", "부품명", "불량률(%)", "매출(천원)", "매출2", "원가", "중량(kg)"]
    ]
    for n in range(1, 25):
        rows.append(
            [
                f"P-{n:03d}",
                f"부품 {n}호",
                (f"{0.01 + n / 1000:.3f}", 2),
                (str(1234567 * n), 4),
                (str(2345678 + n), 4),
                (str(987654 + n), 5),
                (f"{1 + n / 10:.1f}", 1),
            ]
        )
    return _book(path, rows)


@pytest.mark.parametrize(
    ("code", "percent", "divisor"),
    [
        ('#,##0,"천원"', False, 1000),
        ('#,##0,,"백만원"', False, 1_000_000),
        ('#,##0,"천원";[빨강]-#,##0,"천원"', False, 1000),
        ("0.0,", False, 1000),
        ("[$-412]#,##0,", False, 1000),
        ('#,##0,"(단위:1000원)"', False, 1000),
        ("#,##0", False, 1),
        ("#,##0.00_);(#,##0.00)", False, 1),
        ('0.0" kg"', False, 1),
        ("0%", True, 1),
        ('0.0"%"', False, 1),
    ],
)
def test_표시_형식의_퍼센트와_끝_쉼표를_읽는다(code: str, percent: bool, divisor: int) -> None:
    # 예전에는 날짜 · 시각만 보아 % 와 끝 쉼표(1000 으로 나눠 보임)를 몰랐다.
    style = sp_table._style_of(code)
    assert (style.percent, style.divisor) == (percent, divisor)


def test_엑셀의_퍼센트와_끝_쉼표_서식_열을_센다(tmp_path: Path) -> None:
    table = sp_table.read_table(_sales(tmp_path / "실적.xlsx"))
    assert table.rows[0][1]["매출(천원)"] == "1234567", "셀에 저장된 값 그대로 읽는다"
    assert table.rows[0][1]["불량률(%)"] == "0.011"
    assert table.percent == ["불량률(%)"]
    assert table.format_divisors == {"매출(천원)": 1000, "매출2": 1000, "원가": 1000}


def test_정의_초안은_퍼센트와_끝_쉼표_서식_칸을_사람에게_묻는다(tmp_path: Path) -> None:
    """이 판은 배율(`number.scale`, SP ADR 0117)이 없어 단위 · 종류는 그대로 두고 근거에
    까닭을 적는다(SP ADR 0123 K2 일부) — 예전에는 아무 말 없이 머리글 단위를 붙여 1.1% 가
    0.011% 로, 1,235천원이 1,234,567천원으로 들어갈 초안이 나왔다."""
    found = _props(_sales(tmp_path / "실적.xlsx"), enum_limit=3, show_values=True)
    props = found["_props"]
    defect, sales, sales2, cost, weight = (
        props["불량률(%)"],
        props["매출(천원)"],
        props["매출2"],
        props["원가"],
        props["중량(kg)"],
    )
    assert defect["data_type"] == "number" and defect["unit"] == "%"
    assert "엑셀 표시 형식이 %" in defect["_why"] and "사람에게 묻는다" in defect["_why"]
    assert sales["unit"] == "천원" and "1,000 으로 나눠 보인다" in sales["_why"]
    assert "사람에게 묻는다" in sales["_why"]
    assert "unit" not in sales2 and "1,000 으로 나눠 보인다" in sales2["_why"]
    assert "unit" not in cost and "사람에게 묻는다" in cost["_why"]
    # 셀 값 그대로 보이는 서식은 묻지 않는다.
    assert weight["unit"] == "kg" and "사람에게" not in weight["_why"]
    assert not any("_number" in one for one in props.values()), "배율은 이 판에 없다"


def test_값에_단위가_붙은_열은_서식을_묻지_않는다() -> None:
    values = [f"{n}%" for n in range(1, 25)]
    one = sp_profile._guess("불량률", values, show_values=False, enum_limit=3, percent=True)
    assert one["data_type"] == "number" and "사람에게" not in one["_why"]
