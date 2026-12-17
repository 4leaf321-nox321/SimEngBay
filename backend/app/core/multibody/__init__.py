"""다물체 동역학(`multibody`, CompCore ③) — 강체를 조인트로 이은 기구를 시간에 따라 푼다.

결정은 ADR 0017(`docs/adr/0017-다물체는-Exudyn-으로-풀고-Mechanical-로-대조한다.md`) —
기본 해석기는 Exudyn(솔버 이름 `exudyn`), 대조는 Ansys Mechanical 「과도 구조 해석 +
조인트」. CalculiX 는 조인트 · 구동이 없어 다물체를 풀지 않는다.

조건 읽기 · 검사(`read.py`, M-1) → 기구 덱(`deck.py` · `build.py`) → 풀이(Exudyn 은
`exudyn_adapter.py`, M-2 · Mechanical 대조는 `ansys_adapter.py` · `ansys_map.py`, M-5) → 같은
꼴의 시간 이력(`histories.py`) → 점검 · 추출(`checks.py` · `extract.py`). 덱 · 이력 · 추출이
솔버 중립이라 두 솔버가 같은 덱을 풀고 같은 `result.json` 을 남긴다.
"""
