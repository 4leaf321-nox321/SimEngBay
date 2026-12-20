"""HWAX 자동 파이프라인의 해석 단계(ADR 0018) — 자동 profile · 자동 실행 기록 ·
`auto_*` 도구의 뒤.

포털의 엔진이 정해진 이름의 MCP 도구 다섯(`auto_profiles` · `auto_check` · `auto_submit` ·
`auto_status` · `auto_result`)을 서비스 계정으로 부른다. CompCore 가 만든 스터디를 받아
설계점마다 해석을 걸고, 스터디가 다 끝나면 profile 의 기준으로 판정해 요약 봉투를 돌려준다.

부르는 방향은 **`autopipe → simulations` 하나**다 — 해석 모듈은 이 모듈의 표를 모르고, 작업에는
「어느 자동 실행의 것인가」 표시(`simulations.services.AUTO_RUN_KEY`)만 남는다. 바뀔 수 있는
결정(서비스 계정 · 전용 부서 · 판정 규칙 · 칸 이름)은 `policy.py` 와 설정(`app/config.py`) 두
곳에만 둔다(규격 00 의 6절).
"""
