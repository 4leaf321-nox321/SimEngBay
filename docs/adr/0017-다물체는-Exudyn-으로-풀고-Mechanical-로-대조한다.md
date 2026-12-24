# 0017. 다물체는 Exudyn 으로 풀고 Mechanical 로 대조한다 — CalculiX 에는 조인트가 없다

- 상태: 채택(대조 방식 「과도 구조 해석 + 조인트」 는 **라이선스를 확인한 뒤 확정**한다 — 결정 4. 이 PC 의
  2025 R2 Student 로는 M-5 에서 확인했다, 운영 라이선스 · 운영 워커의 확인이 남았다)
- 날짜: 2026-12-18
- 관련: CompCore ADR 0014(다물체 동역학 조건의 계약을 먼저 정한다) · CompCore `docs/동역학-조건-설계.md` ·
  [ADR 0010](0010-해석용-MCP.md)(레시피 스키마) · 설계 초안 `_handoff/multibody-design-draft-2026-12-18.md` ·
  `tests/fixtures/doe/README-조건픽스처.md` 「동역학_*」

## 결정

1. **레시피 `multibody`, 솔버 이름 `exudyn`** — 구조 해석의 둘(`calculix` · `ansys`)에 이어 세 번째 솔버다.
   스펙은 `MultibodySpec`(`app/core/spec.py`): `solver` 는 `exudyn`(기본) · `ansys`(대조), `solve_on` 은
   `local` 만, `case` 는 풀 케이스 이름. **물성 · 구속 · 메시 칸이 없다** — 질량 · 관성 · 조인트 · 구동이 모두 점
   파일에 있으므로 점 파일이 있어야 한다. 결과 도장 · 큐의 솔버별 집기 · 워커 · 능력표 · CompCore 의 대상
   솔버가 이 이름 하나로 간다.

2. **기본 해석기는 Exudyn, 판은 `exudyn==1.14.6` 으로 묶는다.** 올리는 것은 세 픽스처(「동역학_진자」 ·
   「동역학_슬라이더크랭크」 · 「동역학_비대칭회전체」)의 판정을 **다시 통과한 판에서만** 한다. 어댑터는 한
   파일에 가둔다(M-2) — 1.13.6 → 1.14.6 사이에도 설정 이름이 바뀌었다.

3. **수치 감쇠는 generalized-α ρ∞ = 0.8, 코드 상수다** — 서버 조정값(`KNOBS`)으로 두지 않는다. 같은 점은
   언제 풀어도 같은 답이어야 한다(재현성). 바꾸려면 코드와 이 ADR 을 함께 고친다.

4. **대조는 Ansys Mechanical 「과도 구조 해석 + 조인트」 로 권한다** — MAPDL 의 MPC184 조인트 · MASS21 강체,
   지금의 `.dat → MAPDL → 읽기` 길에 레시피 하나를 더하는 일이다. **라이선스를 확인한 뒤 확정한다**: 운영
   라이선스 서버의 기능 목록(`lmstat -a`)과, 운영 Ansys 워커에서 진자 하나를 그 방식으로 풀어 본 결과(M-5a 의
   탐색 스크립트 — MAPDL 출력 머리의 라이선스 줄)를 보고. 막히면 Mechanical 의 강체 동역학(Rigid Dynamics)으로
   간다. **Ansys Motion 은 쓰지 않는다.**

5. **1차로 받는 것은 세 픽스처가 쓰는 것뿐이었다** — 회전 · 미끄럼 조인트, 각속도 구동, 표준 중력, 이력 셋(조인트
   반력 · 구동 힘·토크 · 바디 운동). 계약에 있는 나머지(고정 · 원통 · 구면 조인트, 회전각 · 각가속도 · 미끄럼
   구동, 스프링-댐퍼 · 부싱, 바디 외력 · 외부 토크, 처음 속도)는 까닭과 함께 막았고, 항목마다 손셈 시험 하나를
   갖춘 뒤 받는다(M-4). **M-4a 부터 Exudyn 은 계약 전부를 받는다**(CompCore 픽스처 열, 아래 M-4a). **Mechanical
   대조는 M-4b 에서 조인트 다섯 · 회전 구동 셋(회전각 · 각속도 · 각가속도) · 바디 외력 · 외부 토크로, M-4c 에서
   미끄럼 구동 셋 · 스프링-댐퍼 · 부싱 · 처음 속도까지 넓혀 계약 전부를 받는다**(사용자 결정 U2, 2026-12-18, 아래
   M-4b · M-4c). 솔버가 받지 않는 종류를 쓴 케이스는 작업 만들기 · DOE 가져오기에서 「…은(는) Mechanical 대조가
   아직 받지 않습니다. 솔버 ‘exudyn’ 으로 푸십시오」 로 막는 길(`read.beyond`)은 그대로 둔다 — 지금은 막을 종류가
   없다. 받는 목록은 `app/core/multibody/read.py` 의 상수(`GROUPS` · `ANSYS_GROUPS`, 솔버 → 묶음은 `SOLVERS`)이고
   능력표(M-3)도 거기서 끌어간다.

6. **다물체 케이스는 혼자다**(CompCore ADR 0014 의 3) — 사슬에 들지 않고(앞 케이스도 뒤 케이스도 아니다), 한
   조건에 다른 종류의 케이스와 섞지 않는다. CompCore 가 저장에서 먼저 막지만 우리도 조용히 받지 않는다
   (`cases.MULTIBODY_CHAINED` · `MULTIBODY_MIXED`).

7. **결과의 틀과 시각은 CompCore ADR 0014 의 12 와 맞춘다**(2026-12-18, 우리 물음 a ~ d 의 답 — 우리 제안이
   그대로 받아들여졌고 b 만 새로 정해졌다). 풀이(M-2)가 따른다.
   - a. 조인트 반력: 조인트가 `action` 에 거는 힘 · 모멘트. 성분은 `base` 에 붙어 함께 도는 조인트 좌표계
     기준(Mechanical 의 Reference 틀) — `base` 가 `ground` 면 전역 틀과 같다.
   - b. 바디 외력 · 외부 토크: **따라 돌지 않는다**(non-follower). 방향은 그 좌표계의 처음 자세 성분으로 공간에
     고정, 거는 점(좌표계 원점)은 바디와 함께 움직인다 — Mechanical 원격 힘 · Exudyn `bodyFixed=False` 의
     기본과 같다. 따라 도는 힘은 필요해질 때 CompCore 가 칸을 더한다.
   - c. 바디 운동: 전역 성분 — 점의 처음 자리 기준 변위 · 속도 · 가속도, 바디의 각속도 · 각가속도(rad/s ·
     rad/s²). 좌표계를 비우면 무게중심이다.
   - d. 출력 시각: `output_count` = N 이면 t = k · `end_time` / N(k = 0 … N, 0 s 포함) — N + 1 점.
     `max_time_step` 이 비면 해석 쪽이 min(`end_time` / N, 1 ms) 로 정한다.

8. **풀 솔버가 붙기 전(M-1)에는 읽기만 했다.** `multibody` 는 `SPEC_MODELS` 에 있고 `RUNNABLE_RECIPES` 에는
   없었다. 미리 보기는 기구 줄(해석 설정 · 파트 질량 · 좌표계 · 조인트 · 구동 · 중력 · 이력)과 「다물체 동역학을
   풀 솔버가 아직 없습니다」 한 줄(막음)을 보이고, 작업 만들기는 SIMULATIONS-0002 로, DOE 가져오기는 점마다
   같은 까닭으로 건너뛰었다. **M-2 부터 건다**(아래 결과) — 능력표는 그대로다(M-3).

9. **레시피 · 솔버 짝은 만들기 전에 까닭으로 막는다**(M-2, SIMULATIONS-0047) — 다물체를 `calculix` 로, 구조 해석을
   `exudyn` 으로(다물체를 `ansys` 로 거는 것은 M-5 전까지 「아직」 으로 막았고, 이제는 Mechanical 대조다 — 결정 11). 짝의 정본은 `core/spec.py` 의
   `choices_of`(스펙 모델의 `Literal`)이고, 스펙 검증의 칸 나열 대신 무엇을 고르면 되는지를 말한다. DOE 가져오기는
   화면이 구조 해석의 스펙을 보내도 다물체 사슬을 그 레시피가 받는 솔버 · 풀 곳으로 좁히고, 사슬이 적은 대상
   솔버로 못 풀면 그 사슬만 까닭을 달아 건너뛴다.

10. **워커는 고정한 판일 때만 `exudyn` 을 집는다**(M-2) — 판은 단계 자식이 쓸 파이썬에서 `import exudyn` 으로
    잰다(휠 이름표만 보면 `libGL.so.1` 이 없어 import 가 죽는 이미지를 「있다」 고 읽는다). 다른 판이면 집지
    않고 경고한다 — 판정을 안 지난 판의 수가 같은 점의 다른 답으로 섞인다. 운영은 CalculiX 워커가 함께 집는다
    (`SIMULATION_SOLVERS=calculix,exudyn`), windows-bridge 도 Exudyn 은 WSL 의 파이썬으로 푼다.

11. **Mechanical 대조는 같은 덱을 「과도 구조 해석 + 강체 + 조인트(MPC184)」 로 풀고, 시간 이력은 MAPDL 안의
    POST26 이 CSV 로 낸다**(M-5 — 결정 4 를 이 PC 의 2025 R2 Student 로 확인했다, 세 픽스처가 손셈 판정 안이고
    Exudyn 과 2 % 안. 탐색은 M-5a 보고 `_handoff/multibody-mechanical-probe-2026-12-18/REPORT.md`, 아래 「탐색 n장」
    은 그 장). 모델링이 PyMechanical 임베디드로 강체 · 조인트 · 각속도 구동(시간 표) · 중력 · 해석 설정을
    짓고, `WriteInputFile` 이 쓴 입력 파일을 확인 · 고쳐 남긴다. 솔브는 MAPDL 배치(`-smp -np 1`)다. **DPF 로 읽지
    않는다** — DPF 0.16(서버 10.0)에 강체 절점의 회전 속도 · 회전 가속도(OMG · DMG) 연산자가 없다(실측). 조인트
    좌표계는 늘 우리 축을 `ReferenceCoordinateSystem` 으로 준다(자동 좌표계는 Z 가 뒤집힌다, 탐색). 미끄럼
    조인트는 Mechanical 의 X 로 미끄러져 좌표계를 (z, x, y) 로 세우고 성분을 되돌린다. 반력 = −SMISC 1..6(조인트가
    action 에 거는 힘), 구동 토크 = −SMISC 6. **모멘트는 action 쪽 조인트 점 둘레다**(CompCore ADR 0014 의 12,
    bbe5ee2 — 우리 물음 Q1, M-4a) — MPC184 가 그 점에서 재므로(실측: 바닥 미끄럼의 Z 모멘트가 0) 그대로 읽는다.
    Exudyn 은 base 쪽 점(marker 0)에서 재므로 어댑터가 옮긴다(아래 M-4a). M-5 에서는 두 솔버를 base 쪽 점으로
    맞췄다(`_gap` 옮기기 — M-4a 에서 없앴다). 운영 라이선스 서버의 확인(`lmstat -a`)은 남았다.

12. **질량 · 관성 · 무게중심은 점 파일 값으로 덮어쓴다**(M-5) — Mechanical 은 강체를 형상 x 기본 재료(구조용 강)
    밀도로 잰다(알루미늄 파트면 2.9 배 무겁다). 입력 파일의 강체 덩이(MASS21 `r,` · 주축 `local` · 질량 절점)를
    점 파일의 주관성 · 주축 · 무게중심으로 고치고(MASS21 은 곱관성을 못 받아 주축으로 돌린 절점 좌표계에 준다
    — Mechanical 이 쓰는 꼴 그대로), 풀이 로그의 질량 표로 덮어쓴 값인지 본다. 형상에서 잰 부피 · 무게중심 ·
    관성 반지름이 1 % 넘게 다르면 결과의 `warnings` 에 적는다 — 풀이는 점 파일 값이라 두 솔버의 입력이 같다.

13. **수치 감쇠는 같은 ρ∞ 의 HHT-α(α_m = 0)다**(M-5) — α_f = (1 − ρ∞)/(1 + ρ∞) = 1/9, γ = ½ + α_f,
    β = ¼(1 + α_f)². 명령 조각 `trnopt,full,,,,,hht` + `tintp,,β,γ,,,,,,,α_f,0` 이 Mechanical 의 `tintp,mosp` 를
    덮고, 풀이 로그가 되읽은 값(ALPHA · DELTA · ALPHAF · ALPHAM)이 다르면 멈춘다. Exudyn 과 같은 generalized-α
    값(α_m ≠ 0)은 MAPDL 에서 진폭이 더 준다(탐색 9장 — 감쇠가 α_f · Δt 에 비례). 걸음은 덱 간격 그대로(자동
    간격 끔). **진폭 감쇠는 고치지 않고 잰다** — 진자에서 주기당 약 0.3 %(Δt 1 ms — 3 s 에 0.9 · 1.4 %, Exudyn
    은 0.01 % 안), 주기는 그대로(+0.018 %). 일률 점검(1 %)이 그 크기를 보고, 긴 자유 운동을 견줄 때는 CAD 의
    「최대 시간 간격」 을 줄인다(감쇠가 Δt 에 비례한다).

14. **중복 구속은 풀어 짓는다**(M-5) — 과구속 기구(평면 크랭크를 3D 조인트로 — 중복 셋)를 그대로 지으면 MAPDL
    이 1.64 s 에 발산했다(탐색). 처음 자세의 평형 행렬(`checks.equilibrium`)에서 조인트를 덱 차례로, 한 조인트
    안에서는 모멘트를 힘보다 먼저 보며 **빼도 계수가 그대로인 성분**을 푼다 — 구동이 걸린 조인트는 건너뛰고,
    푼 수가 중복 구속 수가 되면 멈춘다(`ansys_map.releases`, 결정적). 계수가 그대로이니 남은 성분은 서로 독립이다.
    푼 조인트는 General 조인트로 짓고 결과의 `checks.released` 에 적는다 — 그 성분은 Exudyn 처럼
    `undetermined` 다. 크랭크는 「크랭크 핀」 의 힘 Z · 모멘트 X · Y 를 푼다(X · Y 이동만 묶는 General). 못 고르면
    (구동이 걸린 조인트끼리 겹치면) Mechanical 대조만 `mechanism_invalid` 로 막는다 — Exudyn 은 그대로 푼다.

15. **0 s 의 반력 · 구동 토크 · 가속도는 모름(null)이다**(M-5) — MAPDL 의 `OUTRES,…,-N` 은 첫 걸음 뒤 N 점이라
    0 s 가 없다. 자리 · 회전은 처음 자리, 속도 · 각속도는 0(정지에서 시작 — Mechanical 대조는 처음 속도를 받지
    않는다, 결정 5)으로
    채우고, 나머지는 `histories.npz` 에 NaN, `result.json` 에 null 이다. 일률 점검은 그 줄을 뺀다. Exudyn 결과는
    0 s 에도 값이 있다.

16. **DOE 가져오기에서 고른 솔버는 고른 레시피 갈래(구조 해석 · 다물체)의 것이다**(M-5) — 다물체로 `ansys` 를
    고르거나 사슬이 대상 솔버를 `ansys` 로 적으면 Mechanical 대조로 건다. 구조 해석으로 고른 `ansys` 는 다물체
    사슬을 Mechanical 대조로 바꾸지 않는다(그 사슬은 Exudyn) — 대조는 라이선스 하나를 점마다 몇 분씩 쥔다.

## 받지 않는 것

- **CalculiX 로 다물체를 풀지 않는다** — 고르면 만들기 전에 까닭으로 막는다(SIMULATIONS-0047, 결정 9).
- **Ansys Motion** — 운영 Windows 에만 있고 리눅스 워커의 길이 없다.
- **구조 해석으로 다물체 조건을 여는 것** — 전에는 미리 보기가 `multibody` 를 모달로 펴 「넘김」 만 적었다.
  이제 구조 조건 읽기는 `analysis.type = multibody` 를 **막는다**(`conditions.MULTIBODY_AS_STRUCTURAL`), 다물체에만
  있는 칸(`joints` · `force_elements` · `drivers` · `body_loads` · `histories`)이 구조 해석 조건에 차 있어도 막는다.
- 유연체(변형체) 파트(M-7, CompCore 4단계와 함께) · 시트 · 쉘 파트(강체 쉘이 없다).
- 면 구속 · 접촉 · 메시 힌트 — 다물체는 조인트로 잇고, 동역학 접촉은 구조 해석의 접촉과 뜻이 다르다(CompCore 도
  1차에서 뺐다). 파트 메시 설정은 답을 안 바꾸므로 「넘김」 이다.
- 판 1 다물체(케이스 없이 `analysis.type = multibody`) — 케이스(판 2)로만 받는다.
- 모르는 칸 · 모르는 종류 — 칸이 차 있는데 읽지 않으면 그것은 받지 않은 조건이다. 빈 값(`None` · 빈 글자 · 빈
  목록)은 「안 적음」 이다(CompCore 는 모든 칸을 기본값으로 채워 보낸다).
- 질량 · 관성이 없는 파트, 모르는 질량 단위 — 짐작하면 10³ 배 틀린 질량이 오류 없이 돈다.
- STE 풀이 — STE 로 보내는 것은 CalculiX 솔브 하나다.

## 배경

- **CalculiX 에는 조인트 · 구동이 없다.** 큰 회전을 하는 강체를 조인트로 잇고 시간 표로 구동하며 조인트 반력
  이력을 내는 풀이기가 아니다(구속식으로 흉내 내면 조인트 하나마다 우리가 풀이기를 짓는 셈이다). 구조 해석의
  「CalculiX 기본 + Ansys 대조」 와 같은 짝을 다물체에서 만들려면 오픈소스 다물체 해석기가 따로 있어야 한다.
- **Exudyn 의 성격**(설계 초안 5.1, 2026-12-18 실측): 오픈소스(EXUDYN General License — BSD-3 꼴, GPL 이 아니다),
  pip 휠(cp312 manylinux x86_64, 깔린 크기 약 60 MB), 의존은 numpy 하나, 「Production/Stable」, Python 3.10 ~ 3.15.
  격리 venv 에서 세 픽스처를 점 파일 JSON 만 읽어 지어 풀었다.
  - 진자: 주기가 손셈(0.716168 · 0.61632 s)과 +0.018 %, 3° 유한 진폭 보정 뒤 +0.0007 % · +0.0009 %.
  - 슬라이더크랭크: 피스톤 자리 오차 10⁻⁹ µm 아래, 토크 1 s 되풀이 10⁻⁵ %, τω = d(운동에너지)/dt 0.016 %.
  - 비대칭 회전체: 반력 F 0.0018 % · M 0.0014 %. **곱관성 부호를 뒤집어 넣으면 모멘트가 63 % 어긋난다.**
  - 같은 덱을 두 번 풀면 출력이 바이트까지 같다. 진자 3,000 걸음 0.25 s, 크랭크 4,400 걸음 0.39 s.
- **설정이 결과를 조용히 바꾼다**(CompCore 동역학 설계 14장 · 초안 5.3) — 그래서 고정하고 스스로 잰다.
  - 수치 감쇠 ρ∞ = 1.0 이면 크랭크의 **자리는 그대로 맞는데** 최대 토크 17배 · 되풀이 66 % · 일률 102 % 로 판정
    실패 → ρ∞ = 0.8 고정(결정 3), 작업마다 일률 점검(Σ 일률 = d(운동에너지)/dt, 1 % 넘으면 경고 — M-2).
  - 과구속(평면 기구를 3D 조인트로 지으면 중복 구속 셋) — `ignoreSingularJacobian` 을 늘 켜면 진짜로 모순된
    조인트까지 「풀린」 것처럼 지나간다 → 중복 구속이 **있을 때만** 켜고 그 수를 요약에 적고, 풀이 뒤 구속
    잔차를 잰다(M-2).
  - 반력의 축 · 부호 — Exudyn 기본 출력은 base 쪽 힘이고 편의 함수가 조인트 틀의 x · y 를 스스로 고른다(실측:
    축 Z 면 x = 전역 −Y) → 틀을 좌표계로 직접 세우고 결정 7 의 a 로 맞춘다, 회전체 픽스처를 CI 에 둔다.
  - 출발 충격(0 이 아닌 각속도에서 시작하는 구동) — 고치지 않고 알린다. 처음 속도를 우리가 넣으면 사람이 건
    조건이 바뀐다.
  - 시간 간격은 고정(재현성). 간격 수렴 점검은 메시 수렴처럼 작업 묶음으로 뒤에(M-6).
- **Project Chrono 가 다음 후보다** — Exudyn 이 손셈 판정을 설정으로도 못 맞추거나 접촉 · 큰 모델에서 멈출 때
  넘어간다. PyChrono 는 pip 휠이 아니라 conda 배포라 이미지에 넣는 일이 크다 — 그때 따로 판단한다. 모델링이
  쓰는 기구 덱(`mechanism.json`, SI)을 솔버 중립으로 두는 까닭이 이것이다(Mechanical 도 같은 덱에서 질량 ·
  좌표계 · 구동 표를 가져간다).
- **미리 보기의 버그**(2026-12-18 실측) — `multibody` 가 `RUNNABLE_RECIPES` 밖이라 미리 보기가 모달로 폈고
  (`services.py` 의 `wanted`), 진자가 조인트 · 구동 · 이력이 다 사라진 채 「이 작업은 modal 로 돕니다」 넘김 한
  줄과 중력 넘김만 남은 「구속 없는 강체 모달」 로 보였다. 막음이 0 이라 화면에서는 걸 수 있는 것처럼 보였다.

## 대안

- **`calculix` 아래 숨긴다** — 솔버를 하나 덜 늘린다. 그러나 CompCore 화면의 대상 솔버에 「CalculiX」 가 다물체를
  받는다고 거짓으로 뜨고, 결과 도장 · 워커 집기 · 능력표가 두 해석기를 가르지 못한다. 버렸다.
- **Ansys Motion 으로 대조** — 다물체 전용이지만 운영 Windows 에만 있고 리눅스 워커의 길이 없다. 버렸다.
- **Mechanical 강체 동역학을 기본 대조로** — 풀이기(`RBD`)는 있지만 결과가 Mechanical 세션 안의 프로브로만
  나와 모델링 · 풀기 · 추출을 한 단계로 묶어야 한다. 과도 구조 해석이 막힐 때의 대안으로 둔다(결정 4).
- **Chrono 를 기본으로** — conda 배포라 이미지 · CI 부담이 크고, Exudyn 이 세 픽스처를 이미 판정 안에서 푼다.
  다음 후보로 둔다.
- **ρ∞ 를 서버 조정값(`frozen`)으로** — 작업마다 `run_settings` 에 적혀 재현은 되지만, 운영자가 바꿀 수 있는
  값이면 「같은 점의 다른 답」 이 생긴다. 사용자 결정으로 코드 상수(결정 3).
- **계약 전체를 한 번에 받는다** — 손셈 시험이 없는 항목(원통 · 구면 · 스프링 …)을 받으면 그럴듯한 이력이 판정
  없이 나간다. 1차는 세 픽스처의 범위(결정 5), 나머지는 CompCore 가 항목마다 손셈 픽스처를 낸 뒤 받았다(M-4a).
- **미리 보기에서 모달로 편 채 「넘김」 으로 둔다** — 조용히 다른 해석으로 보이는 것이 지금의 버그다. 막는다.

## 결과

- **M-1 의 코드**: `app/core/spec.py`(`MultibodySpec`, 구조 해석 넷은 `StructuralSpec` — 모델링 · 추출이 받는
  것), `app/core/multibody/read.py`(점 파일 → 기구 · 막음 · 넘김 · 주의), `app/core/cases.py`(다물체 케이스의
  자리, 보기에 구동 · 바디 외력 · 이력을 올린다 — 구조 케이스의 보기는 바이트까지 그대로),
  `app/core/conditions.py`(구조 읽기가 다물체를 막는다), `services.py`(미리 보기의 레시피 · 기구 줄 · 거는 길의
  막기). 모델링 · 단계(`calculix.build` · `mechanical.build` · `run.run_stage` · 가짜 실행기)는 다물체 스펙을
  받으면 속성 오류 대신 같은 까닭(`multibody.NO_SOLVER_YET`)으로 멈춘다.
- **API 모양은 그대로다**(`openapi.json` 변화 없음). `GET /simulations/recipes` 가 `multibody`(`runnable: false`)를
  하나 더 낸다 — MCP 는 그 목록을 그대로 준다(ADR 0010). 조건 줄의 갈래(`kind`)에 `joint` · `driver` ·
  `history` · `force_element` · `body_load` · `initial` 이 더해지고, 반영 줄의 `why` 는 「주의 — …」 (막지 않는
  알림)일 수 있다.
- **새 오류 코드는 없다** — 작업 만들기는 SIMULATIONS-0002(문구가 다물체의 까닭), 레시피가 사슬과 다르면
  SIMULATIONS-0046. 단계 실패 코드 `mechanism_invalid` 는 M-2 에서 더한다.
- 세 픽스처를 `backend/tests/fixtures/doe/` 에 들였다(CompCore v0.37.0, 손셈 판정 포함). 판정 시험은 M-2
  (`tests/multibody/`), M-1 은 읽은 값으로 손셈의 입력을 다시 셈한다(`tests/unit/test_multibody_read.py`).

### M-2 — Exudyn 으로 푼다(2026-12-18)

- **코드**: `app/core/multibody/` 에 덱(`deck.py` — 점 파일 → 솔버 중립 `mechanism.json`, SI · 시각 계획 · 구동 각의
  적분), 어댑터(`exudyn_adapter.py` — **Exudyn 을 부르는 유일한 파일**, 조립 · 풀이를 따로 띄운 파이썬에서,
  `OPENBLAS_NUM_THREADS=1`), 이력(`histories.py` — `histories.npz`), 점검(`checks.py` — 중복 구속이 가린 반력 성분 ·
  일률 균형 · 구속 잔차), 추출(`extract.py` — `result.json`), 단계(`build.py`). `run.py` 는 다물체 가지를 맨 앞에
  둔다. 산출물 종류 `mechanism` · `histories`, 단계 실패 코드 `mechanism_invalid`(화면 이름표와 함께). 이미지
  (`apptainer.def` — `requirements-multibody.txt`, `libgl1` · `libx11-6`) · CI(「다물체 (Exudyn)」 단계 — 판을 찍는
  import 한 줄 뒤 `-m multibody`) · NOTICE(Exudyn 과 묶여 오는 라이브러리의 라이선스)를 더했다.
- **네 단계**: 형상 준비는 입력 형상이 있는지만 본다(메시가 없다). 모델링이 덱을 쓰고 Exudyn 으로 한 번 조립해 자유도 · 중복 구속 ·
  구속식 수를 요약에 적는다(중복 구속이 있을 때만 `ignoreSingularJacobian`). 솔브가 generalized-α(ρ∞ = 0.8)로 풀어
  `histories.npz` 를 남기고, 추출이 `result.json` 과 점검을 낸다 — 일률이 1 % 넘게 어긋나면 경고(`energy_warning` ·
  결과의 `warnings`), 조인트의 두 틀이 풀이 중 떨어지면(구속 잔차가 문턱을 넘으면) 결과를 쓰지 않고
  `mechanism_invalid` 로 멈춘다(조인트 이름과 크기를 메시지에). 같은 덱이면 세 파일이 바이트까지 같다.
- **M-1 의 까닭이 바뀌었다** — `NO_SOLVER_YET` 은 없어지고, 구조 해석 모델링이 다물체 스펙을 받으면
  `NOT_CALCULIX` · `ANSYS_LATER` 로 멈춘다. 파트나 조인트가 하나도 없는 기구는 읽기에서 막는다(`NO_BODIES` ·
  `NO_JOINTS`). 메시 수렴 점검은 SIMULATIONS-0023 으로 막는다(메시가 없다). 저장된 스펙의 Ansys 메우기
  (`parse_stored_spec`)는 구조 해석에만 — 칸이 없는 다물체 작업은 Exudyn 이다.
- **API 모양은 그대로다**(`openapi.json` 변화 없음). `GET /simulations/recipes` 의 `multibody` 가 `runnable: true` 가
  되고, 새 오류 코드는 SIMULATIONS-0047 하나다. **능력표는 그대로다**(M-3) — `exudyn` 장을 내지 않는다(시험이 본다).
  결과 화면은 점검 숫자 · 경고 · 이력 목록만 보이고(그림 · 비교 값은 M-3), 스터디 화면 · 견줄 값은 다물체 점을
  비운 채 연다(500 이 아니다 — 주파수 요구 조건만 SIMULATIONS-0040 으로 「모달 DOE 에만」).
- **판정**(`tests/multibody/`, Exudyn 1.14.6 · ρ∞ 0.8, 손셈은 CompCore README):

  | 픽스처 | 견준 것 | 손셈 대비 |
  | --- | --- | --- |
  | 진자 길이 200 · 150 | 주기 0.716296 · 0.616432 s | +0.0178 % · +0.0181 %(3° 유한 진폭 보정 +0.017 % 가 남는다), 일률 0.131 · 0.177 % |
  | 슬라이더크랭크 r 40 · 30 | 피스톤 자리 최대 오차 | 6.2e-5 % · 5.2e-5 % |
  | 〃 | 토크 1 s 되풀이 · τω − d(운동에너지)/dt | 0.0001 % · 0.016 % / 0.0003 % · 0.015 %, 자유도 0 · 중복 구속 3, 구속 잔차 1e-14 mm |
  | 비대칭 회전체 | 조인트 반력 M · F | 0.0017 % · 0.0022 %, 일률 0.0093 % |

  **음성 대조**: 곱관성(Ixz) 부호를 뒤집은 덱은 M 이 63 % 어긋나고(F 는 그대로), ρ∞ = 1 이면 토크 되풀이 66 % ·
  일률 102 % 로 경고가 선다 — 둘 다 1 % 문턱을 넘어 시험이 실패를 본다.
- **끝까지 돌려 봤다**(2026-12-18, 버리는 DB · 개발 서버 `run.py` · 진짜 Exudyn): 진자 DOE 두 점을 가져와 워커가
  네 단계를 다 돌렸다(둘 합쳐 약 4 s). 실행기 `local` 과 `windows-bridge`(Exudyn 은 이 기계에서) 둘 다 끝났고, 두
  실행기의 `mechanism.json` · `histories.npz` · `result.json` 이 바이트까지 같았다. API 로 받은 결과에서 잰 주기는
  0.716296 · 0.616432 s(+0.0178 % · +0.0181 %).

### M-3 — 능력표 · 결과 그림 · 견줄 값 · MCP 안내(2026-12-18)

- **능력표**(`app/core/capabilities.py`): `exudyn` 장이 선다 — 해석은 `multibody` 하나. 받는 종류는 `multibody.read`
  의 상수 그대로다(`GROUPS` — 기구 다섯 묶음 `joints` · `force_elements` · `drivers` · `body_loads` · `histories`,
  하중 `LOADS`, 초기조건 `INITIAL`). 칸은 `fields.analysis`(`ANALYSIS_FIELDS`) · `fields.loads`(`GRAVITY_KEYS`) ·
  받는 종류가 있는 묶음의 `fields.<묶음>`(`FIELDS` — 이력은 종류마다 읽는 칸을 합쳤다, CompCore 는 묶음 단위로
  거른다). 구속 · 접촉 · `follows` 는 빈 목록이고 재료 모델은 전부 싣는다 — 강체는 재료 모델을 읽지 않으므로 무엇이
  와도 답이 같다(CompCore 도 다물체의 재료는 거르지 않는다). **어느 솔버의 장에 싣나는 `MULTIBODY_SOLVERS`(솔버 →
  다섯 묶음) 한 줄이 정한다** — M-5 가 `ansys` 줄을 더하면 그 장에도 `multibody` 가 선다. 판(`version`)은 살아 있는
  워커가 잰 `tools.exudyn`. 구조 해석 장에는 다섯 묶음 칸을 싣지 않는다(`response_model_exclude_unset`). M-3 때의
  장(M-4a 에서 `exudyn` 장은 계약 전부로 넓혔다 — 지금 이 모양은 `ansys` 장이다):

  ```json
  {"multibody": {"constraints": [], "loads": ["standard_earth_gravity"], "contacts": [], "initial": [],
    "joints": ["revolute", "translational"], "force_elements": [], "drivers": ["angular_velocity"],
    "body_loads": [], "histories": ["joint_reaction", "driver_effort", "body_motion"],
    "fields": {"analysis": ["end_time", "output_count", "max_time_step"],
      "loads": ["name", "type", "cs", "direction"], "joints": ["name", "type", "base", "action", "cs"],
      "drivers": ["name", "joint", "kind", "value", "unit", "time_table", "curve"],
      "histories": ["type", "joint", "driver", "body", "at"]},
    "materials": ["linear_elastic", "bilinear_isotropic", "multilinear_isotropic"], "follows": []}}
  ```

- **CompCore 의 거르기로 확인했다**(CompCore 1de9439, 읽기만 — CompCore 시험은 시험 DB 를 지우므로 돌리지 않는다):
  이 장을 넣은 능력표로 `check_untargeted` · 대상 솔버 `exudyn` 의 `findings` 가 세 픽스처 모두 막힘 없음, 장이
  없으면(지금 운영) 「… 다물체 동역학(기구) 해석을 받는 솔버가 없습니다」 로 막힌다. 같은 판단을 흉내 낸 시험이
  `tests/unit/test_capabilities.py` 에 있다(픽스처의 점 파일마다). 장의 항목은 종류마다 점 파일을 지어 실제 기구
  읽기와 견준다 — 받는 종류는 읽히고, 뺀 종류는 그 줄 하나로 막힌다. 칸은 읽기가 실제로 본 열쇠와 같다.
- **견줄 값**(`core/values.py`, `ValuesOut` · `StudyPointOut` 의 칸 일곱 — 스터디 화면 · CSV · 분석 · MCP 가 같은 값):

  | 칸(분석 열) | 정의 | 단위 |
  | --- | --- | --- |
  | `joint_force_n`(`joint-force:<조인트>`) | 반력 힘 크기 \|(x, y, z)\| 의 시간 최대, 정해진 성분만 | N |
  | `joint_moment_nmm`(`joint-moment:<조인트>`) | 반력 모멘트 크기의 시간 최대, 정해진 성분만 | N·mm |
  | `driver_torque_nmm`(`driver-torque:<구동>`) | \|토크\| 의 시간 최대 | N·mm |
  | `driver_torque_rms_nmm`(`driver-torque-rms:<구동>`) | 토크의 RMS | N·mm |
  | `motion_displacement_mm`(`motion:<바디>`) | 처음 자리에서의 변위 크기의 시간 최대 | mm |
  | `motion_velocity_mm_s`(`motion-velocity:<바디>`) | 속도 크기의 시간 최대 | mm/s |
  | `motion_acceleration_mm_s2`(`motion-acceleration:<바디>`) | 가속도 크기의 시간 최대 | mm/s² |

  바디 운동의 이름은 바디, 점을 골랐으면 「바디 @ 좌표계」. **정해지지 않은 성분(`undetermined`)은 빼고 잰다** — 빼고
  남은 것이 내내 0 이면(조인트가 묶지 않는 자유 축뿐) 비운다. `undetermined` 가 없으면(가리지 못함 · 다른 솔버) 중복
  구속이 0 일 때만 재고 아니면 비운다. 구동 토크는 `undetermined` 가 참이면 비운다. 값이 없는 시각(`null`, M-5 의
  Mechanical 은 0 s 를 모른다)은 건너뛴다. 단위는 결과의 `units` 로 옮기고 모르면 비운다(구조 쪽과 같은 규칙). 힘
  구동은 칸을 따로 둘 때까지 싣지 않았다(M-4a 에서 `driver_force_n` · `driver_force_rms_n` 으로 더했다). 세 픽스처
  p0001(Exudyn 1.14.6): 진자 피벗 3.04655 N · 막대 변위
  9.5403 mm · 속도 41.8647 mm/s · 가속도 367.168 mm/s², 슬라이더크랭크 모터 토크 최대 16.9011 · RMS 4.86864 N·mm ·
  크랭크 핀 0.536194 N(모멘트는 x · y 가 정해지지 않고 z 는 자유라 비움) · 피스톤 변위 80 mm, 비대칭 회전체 회전
  0.120084 N · 11.4079 N·mm(구동 축의 Z 는 0 이라 굽힘 모멘트만).
- **설계 초안과 다르게 한 것**: 초안 2.5 의 「이력마다 최대 \|값\| · 최소 · 끝 값」 대신 크기의 최대(구동 토크는
  RMS 도)만 낸다 — 성분의 최소 · 끝 값은 조인트 좌표계의 부호에 매여 설계점끼리 견주는 뜻이 약하고 열만 세 배가
  된다(필요하면 더한다). 초안 4.1 의 재료 `["linear_elastic"]` 대신 전부(위). 그림은 다른 결과 화면(조화 · 랜덤)과
  같은 `shared/charts` 의 `Chart` 다(plotly 는 스터디 「다변수」 탭만 쓴다).
- **결과 화면**(`MultibodyResult.tsx`): 점검 띠 아래에서 이력을 골라 시간 축 꺾은선으로 그린다. 조인트 반력은 힘 ·
  모멘트를 갈라 `frame` · `base` · `on` 을 적고, 정해지지 않은 성분은 흐린 색과 까닭(중복 구속)으로, `driven_by` 면
  「Z 모멘트는 그 구동의 토크」 안내와 그 이력으로 가는 단추(이력이 없으면 없다고). 바디 운동은 변위 · 속도 ·
  가속도 · 각속도 · 각가속도. 단위는 `result.units`, `null` 시각은 선을 끊는다. 그림 옆 「크기 최대」 는 견줄 값과
  같은 규칙의 한 벌이다(`multibody.ts`). 결과 한눈은 자유도 · 일률 균형 · 구동 토크 최대 · 반력 최대, 목록 한 줄은
  「자유도 N · 일률 P %」.
- **MCP**: 안내서(`GUIDE_VERSION 2026-12-18`)의 overview · run(다물체 걸기) · conditions(기구 조건 표) · results(값과
  `result.json` 읽는 법 — 틀, `driven_by`, `undetermined`, `checks`, 단위) · compare(열), 도구 설명(`capabilities` ·
  `jobs_create` · `job_result` · `study_get` · `study_analyze`)과 첫 안내문. MCP 코드는 그대로다(ADR 0010).
- **API 모양**: `openapi.json` 이 바뀐다 — `AnalysisCapabilitiesOut` 에 선택 칸 다섯(다물체 장에만), `ValuesOut` ·
  `StudyPointOut` 에 칸 일곱. 새 오류 코드는 없다. 가짜 실행기의 다물체 결과에도 다른 레시피처럼 `fake: true`.
- **끝까지 돌려 봤다**(2026-12-18, 버리는 DB · 개발 서버 `run.py` 18762 · 실행기 `local` · 진짜 Exudyn): 진자 DOE 두
  점이 4.2 s 에 끝났고, `/values` · 스터디 점 · 분석 열(`joint-force:피벗` …) · 최적점(`joint-force:피벗` 최소 → 길이
  150) · CSV 머리줄(「조인트 피벗 반력 최대 (N)」 …)이 위의 정의대로 나왔다(p0001 3.04655 N, p0002 2.27513 N).
  능력표의 `exudyn` 판은 살아 있는 워커가 잰 1.14.6.
- **남은 것**: 운영 배포 뒤 CompCore 가 능력표를 다시 받아야(자동 갱신 또는 손으로) 다물체 DOE 막기가 풀린다 — 운영
  안내는 `_handoff/multibody-m3-2026-12-18/`(공지 · 운영 메모 초안, 저장소의 공지 씨앗에는 아직 넣지 않았다). 평면
  기구에서 이론상 0 인 성분은 셈 찌꺼기로 남는다(진자 피벗 모멘트 3.7e-18 · 8.0e-17 N·mm) — 견줄 값 · 분석 열에
  그대로 실린다. 문턱(솔버 허용오차)으로 0 을 적을지는 Mechanical 대조(M-5)의 찌꺼기를 보고 함께 정한다.

### M-5 — Mechanical 로 대조한다(2026-12-18)

- **코드**: `app/core/multibody/ansys_map.py`(대응 셈 — 좌표계의 회전 차례 · `LOCAL` 각 · 주축, 풀 성분, 짓는 계획,
  입력 파일 읽기 · 확인 · 고치기, 풀이 로그, POST26 CSV → 이력 — **Ansys 없이** 단위 시험
  `tests/unit/test_multibody_ansys_map.py`), `ansys_adapter.py`(Ansys 를 부르는 쪽 — 모델링 · 솔브). `run.py` 의
  다물체 가지가 `ansys` 의 모델링 · 솔브를 그쪽으로 보낸다(추출은 같다). `checks.py` 에서 평형 행렬 · 계수 ·
  자유도 셈을 꺼냈고(`equilibrium` · `rank_of` · `freedom`), 일률 점검 · 추출이 모르는 값(NaN → null)을 견딘다.
  모델링이 대응 파일 `ansys_map.json`(질량 절점 · 조인트 요소 번호, 주축, 성분 차례, 푼 성분, 경고)을 남기고
  솔브가 읽는다. 산출물은 구조 해석의 것(`dat` · `mechdb` · `solve_out` · `rst`)과 `mechanism` · `histories`.
- **실측으로 정한 것**: Mechanical 좌표계의 회전 변환은 움직이는 축으로 쌓인다 — 고정축 X → Y → Z 각을
  Z → Y → X 차례로 넣는다(X → Y → Z 로 넣으면 다른 축이 나왔다). MAPDL `LOCAL` 의 각은 R = Rz(θxy) · Rx(θyz) ·
  Ry(θzx) 다(Mechanical 이 쓴 `local` 줄로 확인). POST26 의 절점 값은 절점 좌표계(주축) 성분이라 전역으로
  돌린다. 한글 파트 이름은 입력 파일에 깨져 적혀 바디에 `SEB_B1` · 조인트에 APDL 이름 `seb_j1` 을 붙여 찾는다.
- **막음이 풀렸다**: `spec.NOT_YET` 이 비었고(틀은 남긴다), 구조 해석의 Mechanical 짓기가 다물체 스펙을 받으면
  `ANSYS_LATER` 대신 `NOT_STRUCTURAL` 로 멈춘다(`run._multibody` 가 먼저 가르므로 손으로 부를 때만). 새 작업 창의
  「Ansys Mechanical 대조 — 아직」 을 켰다 — 다물체의 솔버는 구조 해석의 것과 따로 고른다(기본 Exudyn). API
  모양은 그대로다(`openapi.json` 변화 없음), 새 오류 코드도 없다. 능력표의 `ansys` 장에도 `multibody` 가 선다(M-3 와
  합칠 때 `capabilities.MULTIBODY_SOLVERS` 에 한 줄) — 받는 종류는 그때 Exudyn 과 같았다(`read.py` 의 상수, 조건 읽기가
  하나다). M-4a 부터 솔버마다 다르다(`ANSYS_GROUPS` — 결정 5).
- **판정**(`tests/ansys/test_multibody_ansys.py`, `-m ansys` — 2025 R2 Student · HHT-α ρ∞ 0.8):

  | 픽스처 | 손셈 대비 | Exudyn 대비(가장 큰 곡선 차이) |
  | --- | --- | --- |
  | 진자 길이 200 · 150 | 주기 +0.0176 % · +0.0178 %, 피벗 반력의 온 주기 평균 = 무게 +0.0004 % · +0.0001 %, 일률 0.26 · 0.32 % | 1.40 % · 1.77 %(각가속도 — 진폭 감쇠, 결정 13) |
  | 슬라이더크랭크 r 40 · 30 | 피스톤 자리 6.2e-5 % · 5.2e-5 %, 토크 1 s 되풀이 0.0001 % · 0.0000 %, τω − d(운동에너지)/dt 0.115 % · 0.113 %, 자유도 0 · 중복 구속 3(크랭크 핀에서 셋을 풂) | 0.47 % · 0.47 %(크랭크 각가속도) |
  | 비대칭 회전체 | 조인트 반력 M 0.076 % · F 0.0025 %, 일률 0.15 % | 0.54 %(가속도) |

  Exudyn 곡선은 하나로 정해지지 않는 성분과 출발 · 구동 표 꺾인 점 뒤 40 걸음을 빼고 본다. 0 인 곡선(진자의 피벗
  모멘트 — 두 솔버 다 1e-15 · 1e-21 N·m)은 기구 크기(가장 큰 조인트 힘 x 가장 긴 팔)의 0.1 % 를 바닥으로
  견준다 — 가장 큰 |Exudyn| 에 견주면 수억 % 다. 구속 잔차는 위치 1e-10 mm · 각 1e-7 rad 아래다(각은 구동이
  걸린 크랭크 2.4e-8 · 회전체 6.8e-8 rad — 문턱 1 µrad 의 7 % 아래). 한 점은 짓기 약 1 분 · 풀기 1.5 ~ 3.5 분이다
  (MAPDL 88 ~ 197 s, Windows 디스크 — UNC 에서 풀면 MAPDL 이 네 배 느리다). 다섯 점 · 시험 열하나가 19 분이다.
- **끝까지 돌려 봤다**(2026-12-18, 버리는 DB · 개발 서버 `run.py` · `windows-bridge` · 진짜 Mechanical): 진자 DOE
  한 점을 다물체 + `ansys` 와 다물체 + `exudyn` 으로 가져와 둘 다 `done`(Mechanical 쪽 네 단계 약 3 분 — MAPDL 98 s).
  두 작업의 덱이 같고, 시험과 같은 잣대로 가장 큰 곡선 차이가 1.395 %(각가속도), API 로 받은 결과에서 잰 주기는
  0.716294 · 0.716296 s(손셈 +0.0176 % · +0.0178 %), 일률 0.26 % · 0.13 %. 이때 둘을 고쳤다 — Windows 파이썬이 쓴
  덱이 CRLF 라 같은 점의 덱이 솔버마다 바이트가 달랐고(덱 · 대응 파일을 늘 LF 로), MAPDL 의 솔버 시간
  (`solve/mapdl._elapsed`)이 2025 R2 가 먼저 적는 「라이선스 받는 시간」 줄을 집어 98 s 를 2 s 로 적었다(끝 머리의
  경과 시간으로 — 구조 해석의 「솔버 시간」 도 같은 탓으로 19 s 를 1.2 s 로 적고 있었다).
- **열린 것**: 운영 라이선스 확인(`lmstat -a`)과 운영 Ansys 워커에서 한 점. CompCore ADR 0014 의 12 a 는 조인트
  모멘트의 기준점을 적지 않았다 — 그때는 Exudyn 과 같게 base 쪽 점으로 옮겼다. action 쪽 점(action 이 실제로 받는
  하중 — 미끄러진 거리 x 힘의 지렛대가 붙지 않는다, MPC184 가 재는 점)을 CompCore 에 제안했고, **정해져(CompCore
  bbe5ee2) M-4a 에서 두 솔버를 함께 바꿨다**(아래). 몸체끼리 이은 미끄럼 조인트는 Mechanical 쪽 픽스처가 없어 실측하지
  못했다(Exudyn 쪽은 M-4a 의 도는 레일 손셈이 본다). 회전 벡터(POST26 `ROT`)를 회전 행렬로 바꾸는 것은 한 축
  회전에서만 확인했다(3D 움직임은 M-6).

### M-4a — 나머지 칸을 Exudyn 으로 받는다(2026-12-18)

- **정한 뜻**(CompCore bbe5ee2 — ADR 0014 의 12 · 13 과 동역학 설계 4장, 25a96b4 — 픽스처 열, 4b5392a — README 고침,
  셋 다 push 전 로컬 커밋, 읽기만 했다. 우리 물음 Q1 ~ Q9 의 답과 사용자 결정 U1 · U2):
  - Q1 미끄럼 · 원통 조인트의 반력 모멘트는 **action 쪽 조인트 점 둘레**다 — 미끄러진 거리 x 힘의 지렛대가 붙지 않는다.
  - Q2 자리 구동(회전각 · 변위)은 처음 자세에서 잰다 — 0 s 의 값(크기 x 배율)이 0 이 아니면 읽을 때 막는다
    (`POSITION_START`). 배율이 꺾이는 곳마다 충격이 나므로 막지 않고 알린다(`POSITION_KINKS`).
  - Q3 속도 · 가속도 구동은 처음 자세 · 정지에서 적분한다. 속도 구동이 0 이 아닌 값에서 시작하면 막지 않고 출발
    충격을 알린다(덱 · 결과의 `warnings`).
  - Q4 처음 속도는 그 그룹(또는 「전체」)의 파트 모두에 같은 전역 병진 속도, 각속도 0 이다. 조인트와 맞지 않는 성분은
    운동 에너지가 가장 작은 쪽으로 투영하고 알린다(`checks.initial_velocity`). 한 파트가 처음 속도 두 줄에 들면 막는다.
  - Q5 부싱은 작은 회전(Tait-Bryan)이다 — 상대 회전이 0.1 rad 를 넘으면 결과에 알림. Q6 스프링 힘 = k(L − L0) + c L̇ − P
    (늘이면 +, 예하중 양수는 밀어냄), 자유 길이가 비면 처음 거리. Q7 바디 외력 · 외부 토크의 방향은 단위 벡터로 바꿔
    크기를 곱한다, 0 벡터는 막는다. Q8 미끄럼 구동의 구동 이력은 힘이다(`quantity: "force"`, 단위 N).
  - U1 부싱 감쇠는 **base 가 바닥이 아닐 때만** 사용자 함수로 base 틀의 변형 빠르기(Δv − ω0 x Δp)에 건다 — 바닥이면
    Exudyn 내장 식이 같다. U2 이번에는 Exudyn 만 넓힌다(결정 5).
- **Exudyn 실측 다섯**(설계 보고 `_handoff/multibody-m4-design-2026-12-18/REPORT.md` 1장) — 고침이 여기서 나왔다:
  1. GenericJoint 의 이동 offset 은 세 축이 다 묶이면 전역 벡터, 하나라도 풀리면 조인트 틀 성분이다. 그래서 미끄럼
     구동은 z' 하나만 묶는 GenericJoint 를 따로 두고 offset (0, 0, s(t)) 를 준다. 한 객체에 넣고 전역 offset 을 돌려
     주면 자리는 맞는데 Jacobian 이 base 회전 의존을 몰라 도는 팔의 토크가 31 % 틀린다. `offsetUserFunction_t` 는
     구현되지 않아(주면 속도 수준 점검이 꺼진다) 주지 않는다 — 구동은 정지에서 출발한다.
  2. 반력의 틀 · 모멘트 점이 묶음마다 다르다 — 미끄럼 축이 풀린 묶음의 모멘트는 base 쪽 점 둘레, 미끄럼 · 원통 + 회전
     구동(`[1,1,0,1,1,1]`)의 힘은 action 틀 성분이다. 어댑터가 F = A0ᵀA1 F 로 돌리고 M = M_p0 − (p1 − p0) x F 로 옮긴다
     (`_to_contract`).
  3. `projectInitialVelocities` 가 처음 속도를 속도 구속 위로 최소 운동 에너지 투영한다(자리는 그대로). 끄면 첫 출력의
     ω 가 98 % 어긋나고 0 s 피벗 반력이 49.7 m g 로 튄다. 구동의 출발 충격은 투영이 못 지운다.
  4. 부싱(`ObjectConnectorRigidBodySpringDamper`)의 감쇠는 A0ᵀ(v1 − v0) 라 도는 base 위에서 접선으로 끌린다(손셈과
     15.9 %) — U1. 파이썬 콜백이라 느리고(2 s · 2000 걸음이 0.05 → 4.1 s) 「memory allocations」 경고가 뜬다.
  5. `ObjectConnectorSpringDamper` 의 `force` 는 당김이 + 라 force = −예하중이다. `LoadForceVector` ·
     `LoadTorqueVector` 의 `bodyFixed=False` 가 계약의 따라 돌지 않는 하중이다(결정 7 b).
- **코드**:
  - `read.py` — 계약 전부를 읽는다(조인트 다섯, 구동 여섯, 스프링-댐퍼 · 부싱, 바디 외력 · 외부 토크, 처음 속도).
    받는 목록은 솔버마다(`GROUPS` · `ANSYS_GROUPS` → `SOLVERS`)이고 `beyond(made, solver)` 가 그 솔버가 못 받는 줄을
    까닭과 함께 낸다. 원통 조인트는 회전 · 미끄럼 쪽마다 구동 하나(같은 쪽 둘은 막음). 조인트 없이 힘 요소로만 이은
    기구도 받는다(`NO_JOINTS` 는 이제 「조인트도 힘 요소도 없음」).
  - `deck.py` — 판 2(`simengbay.mechanism/2`): 조인트마다 구동 목록, 힘 요소 · 바디 하중 · 처음 속도(`initial.project`).
    `drive(구동, t)` 가 (자리, 빠르기)를 낸다 — 어댑터 · 점검이 같은 식을 쓴다.
  - `exudyn_adapter.py` — 고정 · 원통 · 구면은 GenericJoint 의 묶음, 미끄럼 구동은 따로 둔 z' 구속, 스프링 · 부싱 · 하중
    객체, 처음 속도 투영. 음성 대조만 고침 하나씩 끈다(`UNDO`).
  - `checks.py` — 일률에 스프링 · 부싱 · 바디 외력 · 외부 토크 항, 자리 구동의 꺾인 곳 뒤 100 걸음을 뺀다.
    `extract.py` — 반력의 `driven_by` 가 성분 → 구동 사전(예전 결과의 이름 글자 하나는 `moment.z`), 구동 이력의
    `quantity` · 단위, `checks.initial_velocity`, 부싱 · 스프링 알림.
  - `ansys_map.py` — base 쪽으로 옮기던 `_gap` 을 없앴다(Q1). Mechanical 이 못 받는 종류는 `build.make_deck(…, solver=)` ·
    `ansys_adapter.build` 가 `mechanism_invalid` 로 막는다(뒤 받침 — 앞에서 이미 막는다).
  - `services.py` — 작업 만들기(SIMULATIONS-0030, CAD 조건의 막음과 같은 코드) · DOE 가져오기(그 사슬 · 점만 까닭을
    달아 건너뜀)가 `beyond` 를 본다. 미리 보기에 힘 요소 · 바디 하중 · 처음 속도 줄.
  - 견줄 값 `driver_force_n` · `driver_force_rms_n`(분석 열 `driver-force:<구동>` · `driver-force-rms:<구동>`, N, CSV 머리줄
    「구동 X 힘 최대 (N)」) — 원통에 구동 둘이면 회전 쪽은 토크, 미끄럼 쪽은 힘에 든다. 화면 `multibody.ts` 가 같은 규칙.
  - 능력표 — `exudyn` 장은 계약 전부(`initial: ["velocity"]`, `fields.force_elements` · `body_loads` · `initial`), `ansys`
    장은 M-3 의 모양 그대로다.
  - 화면 — 결과 화면이 구동이 정한 성분마다 안내하고(원통의 둘), 구동 이력을 힘 · 토크로 가르고, 점검 띠에 「처음
    속도」. 결과 한눈은 회전 구동이 없을 때만 「구동 힘 최대」(토크와 견주지 않는다). MCP 안내서의 기구 조건 표 ·
    결과 읽기 · 열.
- **API 모양**: `openapi.json` 의 `ValuesOut` · `StudyPointOut` 에 칸 둘. 새 오류 코드는 없다.
- **판정**(`tests/multibody/test_mechanism_items.py`, `-m multibody`, Exudyn 1.14.6 · ρ∞ 0.8, 손셈은 픽스처 README 의
  「나머지 칸 열」 ④ ~ ⑬, 1 % — 꺾인 곳 뒤 0.1 s 와 가속도 구동의 처음 60 걸음은 뺀다):

  | 픽스처 | 견준 것 | 손셈 대비 | 일률 |
  | --- | --- | --- | --- |
  | 고정외팔 ④ | 반력 F · M | 0 · 0 % | 움직임 없음 |
  | 구면진자 ⑤ | 주기 · 한 주기 평균 F_y · 무게중심 X | 0.0006 % · 0.0002 % · 5e-17 mm | 0.131 % |
  | 원통구동둘 ⑥ 「구동 둘」 | 토크 · 힘 · 평면 안 F · M · 올라간 자리 | 0.0021 · 0 · 0.0015 · 0.0001 · 0.00003 % | 0.0004 % |
  | 〃 「돌리며 떨어뜨리기」 | 토크 · 평면 안 F · M · 낙하 · z' 힘 | 0.0049 · 0.0038 % · 1e-11 % · 0.0004 % · 0 | 8e-8 % |
  | 회전각진자 ⑦ | 토크 m g d sin θ · 0.5 s 토크 | 0.0015 % · 0 % | 0.0007 % |
  | 연직피스톤 ⑧ 가속도 · 속도 · 변위 | 구동 힘 · 자리 | 0.0011 · 0 · 0.0007 % / 자리 0.00013 % 아래 | 6e-5 · 5e-4 · 4e-4 % |
  | 스프링예하중 ⑨ | x(t) · 첫 꼭대기 · 정적 길이 | 0.0097 % · 0.0009 % · 0 % | 0.12 % |
  | 부싱 ⑩ | 반지름 늘음 · 정속 접선 늘음 · 정속 구동 토크 | 0.0004 % · 4.7e-6 mm · 2.6e-6 N·mm | 0.136 % |
  | 바디외력 ⑪ | ω_max · 주기 · 가장 큰 각 180° | 0.0021 % · 0.0006 % · 2e-6 % | 0.046 % |
  | 외부토크 ⑫ | ω = α t · θ(1) · 반력 | 0.0018 % · 0.0009 % · 1e-17 N | 0.004 % |
  | 처음속도진자 ⑬ | ω* · 0 s 빠르기 · 진폭 · 주기 · 0 s F_y | 0 · 0 · 0.0065 · 0.0009 · 0 % | 0.129 % |
  | 도는 레일(손으로 지은 SI 덱) | 미끄럼 구동 힘 −m r ω² · 접선 반력 2 m v ω · 팔 토크 dL/dt | 0.013 % · 0.108 % · 0.130 % | 0.020 % |

  ⑩ 의 반지름 늘음은 `histories.npz`(SI)로 잰다 — `result.json` 은 유효숫자 여섯 자리라 100 mm 자리에서 0.1 mm 늘음을
  0.67 % 로 거칠게 잰다(이번에는 정밀도를 바꾸지 않았다). 도는 레일은 공식 픽스처에 없는 고침(미끄럼 구동을 따로 둔
  z' 구속)을 보려고 시험 안에서 지었다.
- **음성 대조**(고침 하나씩 끔 — 모두 판정을 넘는다): 원통의 틀 · 점 고침 없이 → 평면 안 모멘트 58.5 % · 67.9 %(m e g
  에 견줌), 힘 200 % · 44 %. 예하중 부호 반대 → 정적 길이 35 mm(22.2 %). 부싱 내장 감쇠 → 정속 접선 늘음 0.008857 mm ·
  구동 토크 0.0035605 N·mm(README 의 0.0089 · 0.0036 — 처음 README 의 0.89 N·mm(끌림 x R)는 이 실측으로 CompCore 가
  4b5392a 에서 고쳤다). 외력이 따라 돌면 → 180° 를 넘어 가장 큰 각 3478 %. 토크 방향을 전역으로 → 돌지 않음(θ(1) 100 %).
  투영 없이 → 0 s 의 ω 0(100 %), 처음 0.03 s 의 피벗 반력 F_x ±615 N(약 200 m g). 구면을 회전 조인트로 → 흔들리지 않음.
  미끄럼 구동을 조인트 객체에 → 팔 토크 31.0 %.
- **Q1 로 바뀐 값**: 슬라이더크랭크 「미끄럼」 의 반력 모멘트 Y 최대(t ≥ 0.5 s)가 p0001 1.4928 → 0 · p0002 0.7893 → 0
  N·mm(X · Z 와 힘은 그대로 — 6.4926 · 1.5803 N·mm, 4.6294 · 0.9377 N·mm). Mechanical 쪽도 옮기기를 없애 두 솔버가 같다
  (`-m ansys tests/ansys/test_multibody_ansys.py` 11 통과, 17 분 17 초 — 「미끄럼」 의 모멘트 Y 를 견주는 곡선 포함).
- **열린 것**: M-4b — Mechanical 대조를 원통 · 구면 · 고정, 회전각 · 각가속도 · 미끄럼 구동, 스프링 · 부싱, 바디 하중, 처음
  속도로 넓히기(설계 보고 4장의 길, 각각 Exudyn 과의 곡선 대조). CompCore 커밋 셋이 push 되면 그 해시로 출처를 다시
  확인한다. `result.json` 정밀도(유효숫자 여섯 자리)는 작은 늘음을 재기에 거칠다 — 바꿀지는 따로 정한다.

### M-4b — Mechanical 대조를 넓힌다(2026-12-18)

- **받는 것**(사용자 결정 U2 의 둘째 걸음, `read.ANSYS_GROUPS`): 조인트 다섯(고정 · 회전 · 미끄럼 · 원통 · 구면), 회전
  구동 셋(회전각 · 각속도 · 각가속도 — 원통의 회전 쪽 포함), 바디 외력 · 외부 토크. **그대로 막는 것**(다음 단계):
  미끄럼 구동 셋(변위 · 속도 · 가속도 — 원통의 미끄럼 쪽 포함), 스프링-댐퍼 · 부싱, 처음 속도. 능력표 `ansys` 장 ·
  `beyond` · 작업 만들기 · DOE 가져오기는 상수를 따라온다 — 「원통구동둘」 은 「구동 둘」(미끄럼 속도 구동) 사슬만
  까닭을 달아 건너뛰고 「돌리며 떨어뜨리기」 는 Mechanical 대조로 만든다. API 모양 · 화면은 그대로다(능력표 `ansys`
  장에 `fields.body_loads` 가 선다).
- **실측**(2025 R2 Student · PyMechanical 0.13.3 — Mechanical 이 쓴 입력 파일과 풀이):
  1. **고정** — Mechanical 의 Fixed 조인트는 MPC184 가 아니다. 바닥과 이으면 원격 점의 `d,<원격 점>,all`, 파트끼리면
     접촉 요소(CONTA/TARGE170)의 강체 고리라 반력을 SMISC 로 읽을 요소가 없다(설계 보고 4장의 「KEYOPT(1) 13」 은
     맞지 않았다). **모두 묶은 General**(KEYOPT(1) 16, `secjoint,rdof,1,2,3,4,5,6`)은 MPC184 이고 APDL 이름 줄도
     그대로 적힌다 — 그것으로 짓는다.
  2. **원통** — KEYOPT(1) 11 · KEYOPT(4) 1(「Z Axis is revolute axis」), 풀린 자유도 UZ · ROTZ = 우리 z' 그대로(바꿈
     없음). 반력(−SMISC 1 ~ 6)은 **base 틀**(I 절점) 성분이고 모멘트는 **action 쪽 조인트 점** 둘레다 — 「돌리며
     떨어뜨리기」 에서 몸통이 0.5 rad 돌며 1224 mm 떨어지는 동안 평면 안 힘이 바닥 틀의 손셈과 0.0005 %, 평면 안
     모멘트가 1.3e-13 N·mm(손셈 0)였다. base 쪽 점(바닥에 선 조인트 원점)으로 옮기면 37.5 N·mm 다. 계약(Q1)과 같아
     옮기지 않는다.
  3. **구면** — KEYOPT(1) 15, 모멘트(SMISC 4 ~ 6)가 정확히 0.
  4. **회전 구동** — Joint Load 의 「Rotation」 · 「RotationalVelocity」 · 「RotationalAcceleration」 이 그 조인트
     type 만 고른 `esel` 사이에 `dj,all,rotz|omgz|dmgz,%표%` 로 적힌다(표 단위 `[rad]` · `[rad sec^-1]` · `[rad
     sec^-2]`). **풀린 자유도가 둘인 원통은 DOF 를 `KinematicDOF.RotationZ` 로 골라야** 줄이 적힌다 — 고르지 않으면
     `dj` 줄 없이, 곧 구동 없이 풀린다. 회전각은 처음 자세에서 잰 각 그대로다(바디의 각 − 구동 자리 2.7e-15 rad).
  5. **바디 외력 · 외부 토크** — Remote Force · Moment(성분 표, 거는 점 = 좌표계 원점)는 원격 점 절점 하나를 질량
     절점에 MPC 로 잇고(`en,<요소>,<질량 절점>,<원격 점>`) 그 절점에 전역 성분 `f,<원격 점>,fx|fy|fz` ·
     `mx|my|mz` 를 건다 — 절점 좌표계를 돌리지 않는다. **따라 돌지 않는다**(follower 아님): 바디외력의 가장 큰 각이
     180° 와 0.107 %(따라 돌면 180° 를 넘어 계속 빨라진다 — Exudyn 음성 대조 3478 %), 토크 좌표계를 Z 와 X 사이로
     기울인 외부 토크의 X 몫은 막대가 5.2 rad 도는 동안 반력 모멘트 −1.41421 ~ −1.41422 N·mm 그대로였다(따라
     돌면 XY 면에서 돈다). 반력 모멘트 Y 는 시간에 비례해 1 s 에 0.00163 N·mm(X 몫의 0.115 %) — X 몫 x α_f ω Δt
     (HHT-α 가 걸음 안의 α_f 자리에서 평형을 세운 몫)와 0.04 % 안에서 같다. Follower Load 를 켜도 성분 정의에서는
     입력 파일이 바이트까지 같았다(Mechanical 이 쓰지 않는다).
  6. **움직이지 않는 기구의 일률** — 고정외팔은 MAPDL 의 속도가 셈 찌꺼기(1e-31 m/s)라 일률 균형이 「100 %
     어긋남」 으로 나왔다. 파트가 모두 처음 자리(1 µm · 1 µrad 안)에 있으면 일률을 재지 않는다(`checks._still` —
     Exudyn 은 속도가 정확히 0 이라 전에도 재지 않았다).
- **결정**:
  - 고정 → 모두 묶은 General. 중복 구속의 `releases` 규칙(덱 차례, 구동이 걸린 조인트는 건너뛰고, 조인트 안에서
    모멘트 → 힘 차례로 빼도 계수가 그대로인 성분을 푼다)은 종류를 가리지 않아 그대로 둔다 — 진자에 피벗과 같은
    자리의 고정 「용접」 을 더하면 중복 5, 덱 차례로 피벗의 다섯을 다 풀어 **묶는 자유도 없는 General** 이 되고
    MAPDL 이 그대로 푼다. 용접 반력이 정적 평형(무게 · 그 모멘트)과 무게의 1.4e-8 · 1.2e-10 배 안, 다 푼 피벗의
    힘 7e-32 N, 막대는 처음 자리 그대로. 하나로 정해지지 않는 힘을 Exudyn 은 피벗에, Mechanical 은 용접에 싣는다
    (둘 다 `undetermined` 라 견주지 않는다).
  - 구동 표 = 값 x 배율, 바디 하중 표 = 전역 벡터 x 배율(토크는 N·mm) — 끝 시각까지 마지막 값으로 채운다. 바디
    하중의 Mechanical 이름은 `SEB_L<n>`.
  - 솔브 앞 입력 파일 확인(`check_input`)에 셋을 더했다: 회전축 조인트(회전 · 원통)의 KEYOPT(4) = 1, 구동마다 그
    조인트 type 의 `dj` 줄 하나(그 낱말), 하중마다 원격 점이 그 바디의 질량 절점에 이었는지 · 절점 좌표계를 돌리지
    않았는지 · 힘의 거는 점 · `f` 줄 셋. 어긋나면 `mechanism_invalid` 로 멈춘다.
  - 0 s 줄 — 반력 · 구동 토크 · 가속도는 MAPDL 이 풀지 않아 null(M-5 그대로, 각가속도 구동의 0 s 토크도 그렇다).
    바디 하중 이력(`load.<i>.vector`)은 우리가 건 값이라 0 s 도 적는다.
- **판정**(`tests/ansys/test_multibody_ansys.py`, `-m ansys` — 손셈은 픽스처 README 「나머지 칸 열」, 1 %):

  | 픽스처 | 손셈 대비(Mechanical) | Exudyn 대비(가장 큰 곡선 차이) | 일률 |
  | --- | --- | --- | --- |
  | 고정외팔 ④ | 반력 F · M 6e-15 % · 6e-15 %, 자유도 0 · 중복 0 | 3.1e-6 %(반력 힘) | 움직임 없음 |
  | 구면진자 ⑤ | 주기 0.0004 % · 한 주기 평균 F_y 0.0002 % · 무게중심 X 5e-17 mm · 모멘트 0 | 1.40 %(각가속도 — 진폭 감쇠) | 0.261 % |
  | 원통구동둘 ⑥ 「돌리며 떨어뜨리기」 | 토크 0.012 % · 평면 안 F 0.0005 % · 평면 안 M 2e-13 %(m e g 에 견줌) · 낙하 0.155 % · z' 힘 2e-26 N | 0.155 %(낙하 자리) | 1.5e-6 % |
  | 회전각진자 ⑦ | 토크 m g d sin θ 0.018 % · 0.5 s 토크 0.018 % · 각 = 구동 2.7e-15 rad | 0.079 %(가속도) | 0.0089 % |
  | 바디외력 ⑪ | ω_max 0.086 % · 주기 0.049 % · 가장 큰 각 180° 0.107 % | 2.95 %(거는 점 가속도 — 진폭 감쇠) | 0.316 % |
  | 외부토크 ⑫ | ω = α t 0.039 % · θ(1) 0.078 % · 반력 9e-18 N · 2e-25 N·mm | 0.52 %(회전) | 2e-11 % |
  | 〃 토크를 기울임(follower 실측) | θ(1) 0.078 % · 반력 모멘트 X 0.0005 % · Y 0.115 %(X 몫에 견줌) | 0.38 %(회전) | 2e-11 % |
  | 고리 속 고정(진자 + 용접, 시험 안에서 지음) | 자유도 0 · 중복 5 · 피벗 다섯 풂, 용접 반력 = 정적 평형 1.4e-8 · 1.2e-10 | 2.5e-6 %(용접 모멘트 Z) | 움직임 없음 |

  Exudyn 곡선의 잣대에 셋을 더했다(M-5 의 잣대는 그대로): **자리 구동의 꺾인 점 뒤 150 걸음**을 뺀다(손셈이 빼는 100
  걸음 뒤에도 Exudyn 각가속도의 울림이 1.2e-3 rad/s² 남는다 — 꺾임 정점 2.2e4 rad/s², MAPDL 은 6e-6), 0 인 곡선의
  바닥에 **걸린 바디 하중**(모멘트 ≥ 외부 토크 · 힘 ≥ 외력)과 **기구의 길이 L**(조인트–무게중심 팔과 파트의 회전
  반경 √(I/m) 가운데 가장 긴 것 — 모멘트 ≥ 힘 x L, 힘 ≥ 모멘트 / L, 각 ≥ 병진 / L, 병진 ≥ 각 x L)을 넣었다. 정속으로
  도는 파트의 각가속도(회전각진자), 외부토크의 반력 모멘트 · 기울인 토크의 반력 힘(CAD 의 무게중심이 축에서
  3.2e-19 m 벗어난 몫 — 1e-17 N)은 두 솔버 다 0 이어야 하는 찌꺼기라 가장 큰 |Exudyn| 에 견주면 99.5 % · 100 % ·
  763 % 가 나왔다. 각가속도 구동의 처음 60 걸음(README · 설계 5.3)과 0 s 줄은 그대로 뺀다.
- **음성 대조**: 원통의 모멘트를 base 쪽 점으로 옮기면 평면 안 모멘트 67.7 %(m e g 에 견줌). 토크 좌표계를 전역 축으로
  읽으면 Mechanical 도 돌지 않는다(θ(1) 100 %, 회전 조인트가 2 N·mm 를 받는다). **외력이 따라 도는 Mechanical 대조는
  넣지 않았다** — Mechanical 짓기는 Windows 의 다른 프로세스라 시험이 고침 하나를 끌 길(Exudyn 의 `UNDO`)이 없고
  제품 코드에 시험용 스위치를 두지 않았다. 성분 정의에서는 Follower Load 가 입력 파일에 닿지도 않는다. 판정
  (`measure_body_force`)이 따라 도는 힘을 가르는 것은 Exudyn 음성 대조(3478 %)가 보고, Mechanical 이 따라 돌지 않는
  것은 위의 가장 큰 각 · 기울인 토크가 직접 잰다.
- **열린 것**(Mechanical 대조의 다음 단계 — 받을 때의 위험):
  - **미끄럼 구동 셋** — Joint Load 의 Displacement · Velocity · Acceleration. 미끄럼 조인트는 Mechanical 의 X 로
    미끄러져(`SLIDE_ORDER`) 구동 DOF 이름(미끄럼 X, 원통 Z)과 구동 힘이 −SMISC 의 어느 성분 · 부호인지 실측해야 한다.
    계약은 속도 · 가속도 구동을 정지에서 적분하는데 MAPDL 의 미끄럼 속도 구동(`dj`)이 0 s 의 속도를 어떻게
    잡는지(출발 충격의 꼴)는 모른다 — 자리 구동처럼 꺾인 점 뒤 구간을 다시 재야 한다.
  - **스프링-댐퍼** — Mechanical Spring(설계 보고 4장: COMBIN14 또는 COMBI214)의 예하중 부호와 자유 길이(비면 처음
    거리)의 뜻이 계약(k(L − L0) + c L̇ − P, 늘이면 +, 예하중 양수는 밀어냄)과 같은지 모른다. 반대면 ⑨ 의 정적 길이가
    35 mm 로 간다(음성 대조 값). 두 끝이 다른 파트일 때 Mechanical 이 스프링을 어느 점에 거는지도 확인해야 한다.
  - **부싱** — Mechanical Bushing 의 강성 · 감쇠 행렬은 워크시트로 들어가 API 를 확인하지 않았다. MPC184 부싱의 상대
    회전 뜻(계약은 작은 회전 Tait-Bryan)과 감쇠의 틀(U1 — base 틀의 변형 빠르기)이 다르면 ⑩ 의 정속 접선 늘음 ·
    구동 토크가 0.0089 mm · 0.0036 N·mm 쪽으로 간다(Exudyn 내장 감쇠와 같은 꼴의 차이).
  - **처음 속도** — Initial Conditions 의 Velocity 는 투영이 없다. 조인트와 맞지 않는 성분이 0 s 에 충격이 된다
    (Exudyn 에서 투영을 끄면 피벗 반력 ±615 N, m g 의 약 200 배). 우리가 투영한 바디 속도(`initial.project`)를
    파트마다 넣고 각속도(ICROT)도 함께 넣는 길을 재야 한다. MAPDL 은 0 s 줄이 없어 0 s 값은 어차피 못 견준다.
  - 파트끼리 이은 고정 · 원통 · 구면(base 가 바닥이 아닌 것)은 Mechanical 로 풀어 보지 않았다 — 나머지 칸 열의
    픽스처가 모두 바닥에 잇는다(파트끼리 이은 회전 조인트의 틀은 M-5 의 크랭크가 본다).
- **시간**: 한 점이 짓기 약 1 분 · 풀기 1 ~ 2 분(Windows 디스크). M-5 의 열하나와 합쳐 `-m ansys
  tests/ansys/test_multibody_ansys.py` 스물하나가 32 분 57 초다(모두 지남).

### M-4c — Mechanical 대조의 나머지 칸(2026-12-18)

- **받는 것**(사용자 결정 U2 의 셋째 걸음, `read.ANSYS_GROUPS` · `ANSYS_INITIAL`): 미끄럼 구동 셋(변위 · 속도 · 가속도 —
  미끄럼 조인트와 원통의 미끄럼 쪽, 한 원통에 회전 · 미끄럼 구동 둘), 스프링-댐퍼, 부싱, 처음 속도. **이로써 Mechanical
  대조도 계약 전부를 받는다**(`ANSYS_GROUPS` = `GROUPS`, `ANSYS_INITIAL` = `INITIAL`) — 종류마다 실측으로 계약과 같은 뜻을
  지었고 밖에 둔 종류는 없다. 능력표 `ansys` 장이 `exudyn` 장과 같아지고(`fields.force_elements` · `fields.initial` 이
  선다), DOE 가져오기는 「원통구동둘」 의 두 사슬을 다 Mechanical 대조로 만든다. 막는 길(`beyond`)은 그대로 둔다 — 시험은
  받는 표를 M-4b 까지로 좁혀 그 길을 본다. API 모양 · 화면은 그대로다.
- **실측**(2025 R2 Student · PyMechanical 0.13.3 — Mechanical 이 쓴 입력 파일과 풀이):
  1. **미끄럼 구동** — Joint Load 의 「Displacement」 · 「Velocity」 · 「Acceleration」 이 그 조인트 type 만 고른 `esel`
     사이에 `dj,all,ux|velx|accx,%표%`(미끄럼 조인트 — Mechanical 의 X 가 우리 z', 표 단위 `[mm]` · `[mm sec^-1]` ·
     `[mm sec^-2]`)로 적힌다. 원통은 DOF 를 `KinematicDOF.ZDisplacement` 로 골라야 `dj,all,uz|velz|accz` 가 적힌다(회전
     쪽과 같다 — 고르지 않으면 줄이 없다). 한 원통에 둘을 걸면 Joint Load 둘이 DOF 를 하나씩 고른다(「구동 둘」:
     `omgz` · `velz`). **구동 힘은 미끄럼 조인트 −SMISC 1, 원통 −SMISC 3** 이고 부호가 손셈 m(a + g)(위로 +)와 같다.
     속도 · 가속도 구동은 **정지에서 출발한다** — 0 s 의 빠르기 0 에서 표를 적분한다(`deck.drive` 와 같다, 계약 Q3).
     가속도 구동의 0 s 표 값도 그대로 받는다(피스톤 「가속도」 의 처음 걸음부터 손셈 m(a + g)).
  2. **스프링-댐퍼** — Mechanical Spring(세로 · 선형, 두 끝 = 파트에 이은 원격 점 `en,<요소>,<질량 절점>,<원격 점>`, 바닥
     끝은 `d,<절점>,all`)은 COMBIN14(KEYOPT(3) 0, `r,<id>,K,C`)다. 예하중 「Length」 는 `rmod,<id>,6,ILEN`(자유 길이),
     「Load」 는 `rmod,<id>,7,IFORCE`. 출력은 SMISC 1 = k(L − ILEN)(당김 +, 걸음 끝), SMISC 2 = 0, NMISC 1 = 늘음,
     NMISC 2 = 빠르기 — **HHT-α 의 α_f 자리 값**(v − α_f Δt a, 7.6e-6 mm/s 안), NMISC 3 = c x NMISC 2, NMISC 4 = 0(단정도).
     계약(Q6: k(L − L0) + c L̇ − P, 예하중 양수는 밀어냄)은 **ILEN = L0 + P/k** 로 같은 뜻이다 — ⑨ 의 정적 길이 45 mm 가
     손셈 그대로다. k = 0 이면 Length 를 쓸 수 없어 **IFORCE = −P** 로 준다: k = 0 · IFORCE −2 로 블록이 밀려났다(0.5 s 에
     194.898 mm, 손셈 (P/c)(t − τ(1 − e^(−t/τ))) 194.976 mm, SMISC 1 = −2.0) — Mechanical 은 강성 0 을 받는다.
  3. **부싱** — Mechanical Bushing 은 다 푼 General MPC184(KEYOPT(1) 16, `secjoint,rdof` 여섯)에 TB,JOIN 의 STIFF · DAMP(21
     칸 아래 세모)로 적힌다. 워크시트는 `BushingWorksheet.SetBushingStiffnessPerUnitX(행, 값)` ·
     `…PerThetaUnitX` · `SetBushingDampingPer…` 로 넣는다(읽기는 행 ≥ 열만 된다). **회전 칸은 도 당 값**이다(rad 값 x
     π/180 — `PER_DEGREE`, TB,JOIN 이 rad 로 되읽는다). 출력: SMISC 31 ~ 36 = 상대 변위 · 회전(base 틀 — 우리 셈과 같다),
     **SMISC 43 ~ 48 = 탄성 힘 · 모멘트 K x 상대**(base 가 받는 쪽, Exudyn `ForceLocal` 과 같은 부호), SMISC 49 ~ 54 = 감쇠
     힘, SMISC 1 ~ 6 은 0(묶은 자유도가 없다 — 처음 이것을 읽어 요소 힘이 Exudyn 과 100 % 어긋났다). **감쇠는 객관이다** —
     정속에서 SMISC 49 · 50 이 7.9e-6 · 3.1e-9 N(내장 감쇠라면 0.00886 N). 사용자 결정 U1 과 같다.
  4. **처음 속도** — **Mechanical 에는 투영이 없다.** Initial Velocity 의 「Velocity」 는 `CMBLOCK,_ICNAME` 에
     `ic,<절점>,UX|UY|UZ`, 「Angular Velocity」 는 질량 절점의 `ic,<절점>,ROTX|ROTY|ROTZ` **만** 쓴다(무게중심 속도 ω x r 를
     쓰지 않는다). 처음속도진자에 Angular Velocity ω* 만 주면 첫 걸음들의 충격이 (0, ω*) 를 투영해 ω = I_c ω*/(I_c + m r²)
     = 1.117 rad/s 로 흔들린다 — θ_max 7.29°(손셈 25.85°, 71.8 %), 피벗 반력이 0.05 s 안에 269 N. 준 속도 그대로(+X
     500 mm/s, 「Velocity」 의 꼴)면 0.05 s 안에 피벗 반력 376 N(무게의 100 배쯤), 각속도가 6.65 · 2.54 · 4.49 rad/s 로
     출렁이고, 0.1 s 뒤는 투영한 풀이와 같다(θ_max 25.824° 그대로 — 충격이 하는 일도 질량 계량의 투영이다). MASS21 은
     ROTZ 처음 속도를 받는다.
  5. **MAPDL 의 출발** — 처음 가속도를 0 으로 두고 출발한다. 처음부터 미는 힘(⑨ 의 예하중)이면 첫 걸음에 (1 − γ)Δt a0
     만큼 빠르기를 잃는다: 0.001 s 의 빠르기가 24.69 대 Exudyn 30.6 mm/s. 그 몫이 ⑨ 의 x(t) 0.87 % 와 k = 0 블록의
     0.078 mm 다.
  6. **HHT-α 의 정속 구동 토크** — 정속으로 도는 기구는 τ = α_f Δt ω³ Σ m r² 의 구동 토크를 진다(평형을 걸음 안의 α_f
     자리에서 세워 원심력이 α_f Δt ω 만큼 뒤진 쪽을 향한다). ⑩ 은 3.1296e-5 N·m(= 0.0313 N·mm, 무게중심 반지름은 풀이의
     정속 평균)이고 Mechanical 이 −0.025 % 다(앞선 풀이 −0.033 % — 메시가 실행마다 조금 다르다). M-4b 의 기운 외부
     토크에서 본 몫(X 몫 x α_f ω Δt)과 같은 현상이다. README
     의 문턱(내장 감쇠 몫 0.0036 N·mm 의 1/100)은 이 몫의 1/870 이라 Mechanical 에 쓰지 못한다.
- **결정**:
  - 미끄럼 구동 → Joint Load(`DRIVE_CONDITIONS` · `DRIVE_AXES` — 원통은 DOF 를 고른다). 구동 힘 −SMISC 1 · −SMISC 3, 반력의
    그 성분은 0(0 s 도 — Exudyn 과 같다).
  - 스프링 → k > 0 이면 Length(ILEN = L0 + P/k), k = 0 이고 P ≠ 0 이면 Load(IFORCE = −P, `SPRING_LOAD_SIGN`). action 이
    바닥이면 두 끝을 바꿔 바닥을 Reference 로 둔다. 힘 이력은 SMISC 1 + c dL/dt(운동에서 잰 빠르기) — NMISC 3(α_f 자리)을
    더하면 Exudyn 과 힘 1.34 % · 일률 0.55 %, 운동에서 재면 1.62 % · 0.117 %(일률이 뜻을 가르는 잣대라 뒤엣것).
  - 부싱 → 다 푼 General + TB,JOIN(회전 칸 도 당). 힘 이력은 SMISC 43 ~ 48 + 운동에서 셈한 객관 감쇠(base 틀에서 본 변형
    빠르기 — 감쇠 출력 SMISC 49 ~ 54 와 0.1 % 안). 이력의 `velocity` 는 Exudyn `VelocityLocal` 과 같은 A0ᵀ(v1 − v0)(일률
    점검 `checks.supplied` 가 읽는다 — 객관 빠르기를 두면 34 % 어긋났다).
  - 처음 속도 → Exudyn 과 같은 투영(`ansys_map.project_velocities` — 운동 에너지가 가장 작은 쪽, 조인트 · 구동 축의 상대
    빠르기 0, 1e-12 아래 성분은 0)을 질량 절점의 `ic`(UX ~ UZ mm/s · ROTX ~ ROTZ rad/s, 절점 좌표계 = 주축이라 Rᵀ 로
    돌림)로 하중 덩이 첫머리(`/wb,load,start` 바로 뒤, PREP7)에 넣는다. Mechanical 의 Initial Velocity 는 쓰지 않는다.
    투영하지 않는 덱(`initial.project` false)은 준 속도 그대로 넣는다(시험의 음성 대조만).
  - 솔브 앞 입력 파일 확인(`check_input`)에 넷을 더했다: 미끄럼 구동의 `dj` 낱말, 스프링의 COMBIN14 · 실수 상수(K · C ·
    ILEN 또는 IFORCE) · 두 끝의 원격 점 · 바닥 끝 묶음, 부싱의 General · 다 푼 자유도 · TB,JOIN 21 칸, `ic` 하나하나.
    어긋나면 `mechanism_invalid` 로 풀기 전에 멈춘다.
  - 0 s 줄 — 속도는 넣은 처음 속도, 반력 · 구동 힘 · 가속도 · 스프링 · 부싱의 힘은 null(MAPDL 이 풀지 않는다).
- **판정**(`tests/ansys/test_multibody_ansys.py`, `-m ansys` — 손셈은 픽스처 README 「나머지 칸 열」, 1 %):

   | 픽스처 | 손셈 대비(Mechanical) | Exudyn 대비(가장 큰 곡선 차이) | 일률 |
   | --- | --- | --- | --- |
   | 연직피스톤 ⑧ 「가속도」 | 구동 힘 m(a + g) 0.0004 % · 자리 1e-14 % · 반력 2e-14 %(무게에 견줌) | 0.0049 %(가속도) | 1.1e-5 % |
   | 〃 「속도」 | 구동 힘 0 % · 자리 0.00013 % · 반력 1.5e-14 % | 0.40 %(가속도) | 1.5e-6 % |
   | 〃 「변위」 | 구동 힘 0 % · 자리 7e-15 % · 반력 1.2e-14 % | 3.3e-5 %(가속도 — 중력 바닥, 없으면 99.76 %) | 2.0e-5 % |
   | 원통구동둘 ⑥ 「구동 둘」 | 돌림 토크 0.083 % · 올림 힘 0 % · 평면 안 F 0.0020 % · 평면 안 M 9e-5 % · 올라간 자리 3e-5 % | 0.45 %(가속도) | 0.0014 % |
   | 스프링예하중 ⑨ 「놓기」 | x(t) 0.87 % · 첫 꼭대기 0.0002 % · 정적 길이 45 mm 0 % | 3.75 %(가속도 — MAPDL 의 출발) · 요소 힘 1.62 % | 0.117 % |
   | 〃 강성 0(시험 안에서 바꿈) | 0.5 s 의 자리 194.898 대 194.976 mm, 0.040 % | 3.66 %(가속도) · 요소 힘 1.59 % | 0.096 % |
   | 부싱 ⑩ 「돌리기」 | 반지름 늘음 0.0016 % · 접선 늘음 2.9e-5 mm · 구동 토크 0.0312884 N·mm(HHT 몫 0.0312964 에 −0.025 %) | 0.24 %(가속도) · 요소 힘 0.012 % | 0.29 % |
   | 처음속도진자 ⑬ 「밀어 놓기」 | θ_max 0.091 % · 주기 0.014 % · 0 s 의 ω* 3.92445 rad/s · 빠르기 357.696 mm/s = 넣은 값 | 0.88 %(각속도) | 0.28 % |
   | 파트끼리 고정 · 원통 · 구면(부싱 픽스처의 부싱을 조인트로 바꿈) | 정속 반력 x' = −m ω² R(팔 틀) 셋 다 0.00036 % · 모멘트 8e-11 · 5e-17 · 0 N·m · 자유도 0 · 2 · 3, 중복 0 | 0.31 %(구동 토크) | 0.15 % |

  Exudyn 곡선의 잣대에 하나를 더했다: **가속도의 바닥에 |g|**(중력이 걸린 기구 — 구동 힘이 무게를 받는다). 자리 구동
  피스톤(등속)은 가속도가 0 이라 두 솔버 다 찌꺼기(Exudyn 3.2e-9 · Mechanical 1.1e-10 m/s²)였고 가장 큰 |Exudyn| 에
  견주면 99.76 % 였다. 바닥만 올리므로 앞선 스물하나의 차이는 줄기만 한다(다시 돌려 확인 — 아래 「시간」).
- **음성 대조**: 처음 속도를 투영하지 않고 넣으면(모델링이 쓴 `ic` 를 준 값으로 바꿔 풀기) 0.05 s 안의 피벗 반력 376 N
  (투영 3.5 N), 각속도 출렁임. 예하중을 당김으로 읽은 점 파일(−2 N)이면 Mechanical 도 35 mm 로 간다(「정적 길이 45 mm」
  22.2 %). 미끄럼 구동 · 부싱에는 Mechanical 음성 대조를 두지 않았다 — Mechanical 짓기는 Windows 의 다른 프로세스라
  고침을 끌 길이 없고(M-4b 와 같다), Mechanical 의 부싱 감쇠는 객관뿐이라 내장 꼴을 지을 수 없다. 판정이 가르는 크기:
  내장 감쇠면 구동 토크에 0.0036 N·mm 가 얹혀 HHT 몫에 견줘 11.5 %, 접선 늘음 0.0089 mm(문턱의 100 배). 부싱 틀을 무시하고
  전역 축에 걸면 반지름 강성이 4 cos² 30° + sin² 30° = 3.25 N/mm 라 반지름 늘음이 23 % 어긋난다. 미끄럼 구동 힘의 성분이
  틀리면(0 에 가까운 성분) 손셈 m(a + g) 와 100 %, 부호가 틀리면 200 % 어긋난다.
- **두 솔버 공통 코드**: `read.py`(받는 표 — `ANSYS_GROUPS` · `ANSYS_INITIAL`, 주석), `capabilities.py`(머리말),
  `checks.py`(구속 잔차가 조인트 틀을 가장 가까운 회전으로 고쳐 잰다 — 아래 「파트끼리 이은 조인트」). `extract.py` ·
  `histories.py` · `deck.py` · `exudyn_adapter.py` 는 그대로다.
- **파트끼리 이은 조인트**(M-4b 의 열린 것): 부싱 픽스처의 부싱을 같은 틀의 고정 · 원통 · 구면(base 팔 → action 추)으로
  바꿔 Mechanical 로 풀었다 — 자유도 0 · 2 · 3 · 중복 0, 정속(0.6 s 뒤) 반력이 팔 틀에서
  x' = −m ω² R = −0.40192 N 과 셋 다 0.00036 %, 모멘트 8e-11 · 5e-17 · 0 N·m(문턱 1 % x m ω² R x R = 4e-4 N·m), Exudyn 과
  0.31 %(구동 토크), 일률 0.15 %. 잔차 각은 고정 2.1e-8 rad 다.
  처음 고정은 Exudyn 풀이가 추출에서 「조인트 「잇기」 의 두 틀이 풀이 중 떨어졌습니다(각 0.00118 rad)」 로 멈췄다(잔차는
  솔버와 상관없는 셈이고 0 s 의 두 틀이 덱의 축 그대로라 Mechanical 도 같다).
  CompCore 는 좌표계 축을 여섯 자리로 잘라 준다(`frames._row` 의 `round(·, 6)` — 30° 틀이 0.866025 · 0.5) — 그 틀은
  정규 직교에서 ε = 7e-7 어긋나고, 고정 · 미끄럼의 잔차 각 arccos((tr R - 1)/2) 가 그것을 √(2ε) = 0.00118 rad 로 키워 0 s
  부터 문턱(1e-6 rad)을 넘었다. 길이가 1 보다 짧게 잘린 틀(30°)이면 늘 그렇고, 길게 잘린 틀(45° 의 0.707107)은 clip 이
  가려 지나간다. 풀이는 맞았다(Exudyn 의 두 바디 상대 회전 4.7e-8 rad). `checks.residual` 이 틀을 극분해(SVD 의 U Vᵀ)로
  가장 가까운 회전으로 고쳐 잰다 — 고친 뒤 4.2e-8 rad. 덱의 축은 그대로 둔다(솔버 입력을 바꾸지 않는다).
- **열린 것**:
  - ~~파트끼리 이은 미끄럼 · action 이 바닥인 조인트~~ — v0.48.0 에서 풀었다(아래 「v0.48.0」). **action 이 바닥인
    부싱은 막은 채 둔다**(까닭도 거기). 덱의 좌표계 축을 짓는 때에 정규 직교로 고칠지(두 솔버 입력이 바뀐다)는
    따로 정한다 — 지금은 잔차만 고쳐 잰다.
  - 스프링 · 부싱의 감쇠 몫은 운동에서 셈한다 — MAPDL 의 감쇠 출력(α_f 자리)과 α_f Δt a 만큼 다르다(⑨ 의 힘 곡선
    1.6 %).
  - `result.json` 정밀도(M-4a 그대로).
- **시간**: `-m ansys tests/ansys/test_multibody_ansys.py` 서른하나(M-5 · M-4b 의 스물하나 + M-4c 의 열)가 54 분 14 초다 — 잣대를
  바꾼 뒤 스물하나도 그대로 지나갔다. 파트끼리 조인트 셋과 투영하지 않은 음성 대조(모델 파일의 줄 끝 CRLF 를 지키게
  고친 뒤 — 투영한 풀이도 다시 푼다)는 따로 14 분 36 초. 한 점이 짓기 약 1 분 · 풀기 1~3 분(Windows 디스크)이다.

### v0.48.0 — action 이 바닥인 조인트, 파트끼리 이은 미끄럼(2026-12-25, Mechanical 2025 R2 Student)

- **두 끝 바꾸기**: Mechanical 은 바닥을 Reference(I 절점)로만 짓고 요소를 `en,4,,5` 로 쓴다. base 파트를 Mobile 로 지은
  뒤 입력 파일의 그 줄을 `en,4,5,` 로 바꾼다(`ansys_map.patch`, 바꾸기 전에 바닥 → 파트 꼴인지 `check_input` 이 본다).
  MAPDL 은 J 가 바닥인 MPC184 를 받는다. 두 절점의 좌표계가 같아(`secjoint,,13,13`) 반력의 틀(base) · 모멘트의 점(action
  쪽) · 구동 값과 힘의 부호가 계약 그대로다. base 가 바닥인 덱의 입력 파일은 그대로다.
- **판정** — 픽스처의 base 와 action 을 바꿔 풀고, 손셈은 바닥이 받는 힘 F · 모멘트 M 을 파트가 받는 쪽으로 되돌려
  (F' = −F, M' = −M + (p_b − p_g) x F, 구동 부호 반대) 처음 손셈에 견줬다. 문턱은 전과 같이 1 % · 5 %.

  | 기구(두 끝을 바꿈) | 손셈 대비 가장 큰 차이 | Exudyn 대비 가장 큰 곡선 차이 | 일률 |
  | --- | --- | --- | --- |
  | 고정외팔 | 6e-15 % | 3.1e-6 % | - |
  | 구면진자 | 0.0004 % | 1.40 %(각가속도) | 0.261 % |
  | 회전각진자(각 구동) | 0.018 % | 0.079 %(가속도) | 0.0089 % |
  | 원통 「구동 둘」 | 0.083 %(돌림 토크) | 0.45 %(가속도) | 0.0014 % |
  | 원통 「돌리며 떨어뜨리기」 | 0.155 %(떨어진 자리) | 0.155 % | 1.5e-6 % |
  | 연직피스톤 가속도 · 속도 · 변위 구동 | 0.0004 · 0.0001 · 7e-15 % | 0.0049 · 0.40 · 3.3e-5 % | 2.0e-5 % 아래 |
  | 슬라이더크랭크(중복 구속 3 을 풀어 지음) | (Exudyn 에만 견줌) | 0.47 %(각가속도) | 0.052 % |
  | 파트끼리 미끄럼(축 연직, 8 rad/s 로 도는 팔에서 떨어짐) | 1 % 안(반력 −m r ω² · g t²/2) | 0.31 %(구동 토크) | 0.0042 % |
  | 파트끼리 미끄럼 구동(축 반지름, 50 mm/s) | 미는 힘 0.0004 % · 접선 2mvω 0.0009 % · 팔 토크 0.13 % | 0.25 %(구동 토크) | 0.12 % |

- **action 이 바닥인 부싱은 막은 채 둔다**(`read.GROUND_BASE_ONLY`). 같은 길로 지어 90° 들어 올리는 진자에 달아 풀었다
  (피벗에서 20 mm, 축마다 강성이 다르고 30° 돌린 틀): 부싱 힘 3.7e-5 % · 비틂 모멘트 4.6e-6 % 는 손셈과 같은데, 막대의
  구동 토크가 Exudyn 과 9.27 %, 우리 일률 점검이 4.86 % 갈린다. **도는 base 에 힘을 거는 점이 다르다** — Mechanical 은 힘을
  action 점(바닥 쪽) 둘레로 되돌려 주고(손셈 0.012 %), Exudyn 의 `RigidBodySpringDamper` 는 base 쪽 점에 그대로 건다(손셈
  0.0006 %). 두 점의 어긋남 Δ 와 힘 F 가 나란하지 않으면 Exudyn 쪽은 두 끝이 받는 힘의 모멘트 합이 Δ x F 만큼 0 이
  아니다. 어긋남이 작으면(고무 부싱의 보통 쓰임) 그 몫도 작다. 계약(CompCore ADR 0014 의 12)은 이 점을 정하지 않았다.
  **base 가 도는 파트인 파트끼리의 부싱에도 같은 갈림이 있다** — ⑩ 은 Δ 와 F 가 거의 나란해 드러나지 않았다. 어느 쪽을
  계약으로 삼을지 정해지면 연다.

## 단계

| 단계 | 무엇 | 끝의 기준 |
| --- | --- | --- |
| M-0 | 이 ADR · CompCore 에 계약 물음(a ~ d)과 9장 5단계 「Motion 대조 → Mechanical 대조」 | 사용자 결정 · CompCore 답(2026-12-18 받음, 결정 7) |
| M-1 | 받기 뼈대 — 스펙 · 조건 읽기 · 미리 보기의 기구 줄 · 픽스처 셋 | 미리 보기가 조인트 · 구동 · 이력을 보이고, 모르는 칸 · 종류가 까닭과 함께 막히고, 작업은 「풀 솔버가 아직 없음」 으로 막힌다 |
| M-2 | Exudyn 어댑터 · 단계 넷(모델링 = 기구 덱 `mechanism.json`, 메시 없음) · `result.json` · `mechanism_invalid` · 이미지 · CI · NOTICE | CI 에서 세 픽스처가 판정 안, 음성 대조 둘(곱관성 뒤집기 · ρ∞ = 1)이 실패. 개발 서버에서 진자 DOE 두 점이 끝까지 돈다 |
| M-3 | 능력표 `exudyn` 장(1차 범위), 결과 화면 · 비교 값 · MCP 안내 · 공지 | 운영 배포 뒤 CompCore 의 다물체 DOE 막기가 풀리고 운영에서 세 픽스처가 판정 안 |
| M-4a | 나머지 칸을 Exudyn 으로 — 고정 · 원통 · 구면, 각 · 각가속도 · 미끄럼 구동, 스프링 · 부싱, 바디 외력, 처음 속도 | 항목마다 손셈 시험 하나(CompCore 픽스처 열, 2026-12-18 끝) |
| M-4b | 같은 칸을 Mechanical 대조로 — 고정 · 구면 · 원통, 회전각 · 각가속도 구동, 바디 외력 · 외부 토크(2026-12-18) | 항목마다 손셈 1 % · Exudyn 과 곡선 대조 5 %(끝, 위 「M-4b」) |
| M-4c | Mechanical 대조의 나머지 — 미끄럼 구동 셋(원통의 구동 둘 포함), 스프링-댐퍼, 부싱, 처음 속도, 파트끼리 고정 · 원통 · 구면(2026-12-18) | 항목마다 손셈 1 % · Exudyn 과 곡선 대조 5 %, 음성 대조(끝, 위 「M-4c」) |
| M-5 | Mechanical 대조 — 5a 탐색 스크립트(API 이름 · Student 판 · 곱관성 전달 · MPC184 반력 틀 · 라이선스), 5b 다물체 build · 읽기 | 세 픽스처의 Mechanical 결과가 손셈 판정 안이고 Exudyn 과 5 % 안, `ansys` 장에 `multibody` |
| M-6 | 뒤로 — 3D 움직임 · 간격 수렴 점검 · 반력 이력 → 구조 하중 잇기 | 따로 정한다 |
| M-7 | 뒤로 — 유연체(CompCore 4단계와 함께) | CompCore 「동역학_유연링크」 판정 |

M-1 · M-2 는 개발 PC 하나로 끝난다(Ansys 불필요). M-4 와 M-5 는 순서를 바꿔도 된다.
