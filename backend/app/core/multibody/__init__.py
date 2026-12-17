"""다물체 동역학(`multibody`, CompCore ③) — 강체를 조인트로 이은 기구를 시간에 따라 푼다.

결정은 ADR 0017(`docs/adr/0017-다물체는-Exudyn-으로-풀고-Mechanical-로-대조한다.md`) —
기본 해석기는 Exudyn(솔버 이름 `exudyn`), 대조는 Ansys Mechanical 「과도 구조 해석 +
조인트」. CalculiX 는 조인트 · 구동이 없어 다물체를 풀지 않는다.

지금(M-1) 있는 것은 **조건 읽기 · 검사**(`read.py`)뿐이다 — 미리 보기가 기구 줄을 보이고,
받지 않는 칸 · 종류는 까닭과 함께 막는다. 기구 덱 · Exudyn 어댑터 · 단계는 M-2 에서 이
꾸러미에 붙는다.
"""
