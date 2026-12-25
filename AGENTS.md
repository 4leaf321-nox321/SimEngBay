# 개발 지침

이 저장소에서 코드를 고칠 때 지키는 규칙.

**이 파일이 정본이다.** `CLAUDE.md` 는 이 파일을 가리키기만 한다 — 두 벌로 두면
한쪽만 고쳐지고, 그때부터 사람마다 다른 규칙을 따르게 된다.

## 이 저장소가 무엇인가

**SimEngBay — CAD 형상 · 물성 · 경계조건을 받아 FE 모델(기본 CalculiX · 또는 Ansys
Mechanical, 다물체 동역학은 Exudyn)을 자동으로 만들고, 솔버에 넘긴 뒤 결과를 추출해 돌려주는 플랫폼.**

[StandardPlatform](../StandardPlatform) 을 포크했다([ADR 0005](docs/adr/0005-StandardPlatform-을-포크한다.md)).
가져온 것은 도메인이 무엇이든 매번 다시 만들게 되는 것들이다:

    로그인 · 세션 · 가입 승인 · 계정 · 개인 액세스 토큰(PAT)
    부서(조직도) · 권한 두 축 · 사이드바 · 공지 · 알림 · 감사 · 접근 로그 · 첨부 · 서버 상태
    Apptainer 배포 · 백업 · 이중화 스크립트

**가져오지 않은 것**: 온톨로지 · 객체 · 지식 그래프 · RDF · 검색 · 웹훅 · 데이터 소스 · MCP
서버 · 정제 파이프라인. 이 플랫폼의 도메인은 「해석 작업(job)」 이고 그것은 정의를 데이터로
얹는 온톨로지 모델과 맞지 않는다.

공통 틀 위에 **해석 작업(job)의 뼈대**가 올라가 있다(로드맵 1단계) — 형상을 올려 작업을 걸면
워커가 네 단계(형상 준비 · 모델링 · 솔버 · 추출)를 돌리고 산출물을 남긴다. 단계를 **어디서**
돌리는지는 실행기(`SIMULATION_EXECUTOR`)가 정하고, 지금 있는 것은 `fake` 하나다 —
PyMechanical · DPF 는 1.5단계부터다. 무엇을 어떤 순서로 만드는지는
[docs/로드맵.md](docs/로드맵.md), 실행 단위는 [docs/해석-연동-계획.md](docs/해석-연동-계획.md) 에 있다.

## 층

    backend/app/modules    API. 모듈 하나가 표 · 스키마 · 서비스 · 라우트를 갖는다.
    backend/app/shared     인증 · 오류 · 권한 · 로그 · 파일 저장소 — 모듈이 함께 쓰는 것.
    backend/app/extensions 설치가 `.env` 의 EXTENSIONS 로 켜는 확장 모듈(본보기 `sample`).
    frontend/src/modules   화면. 모듈 이름은 백엔드와 같다.

    backend/app/core       해석 코어 — 스펙 · 단계 · 실행기. 웹 · DB 를 모른다.
    backend/app/worker.py  DB 큐에서 작업을 집어 core 를 돌리는 프로세스.

**`core` 는 `fastapi` · `sqlalchemy` · `app.modules` · `app.shared` 를 import 하지 않는다.**
그래야 스크립트와 단위 시험이 서버 없이 코어만 돌린다 — 모델링 스크립트를 고칠 때마다 DB 를
띄우면 아무도 안 고친다. AutoJigGenerator 의 `app/core` 가 같은 규칙으로 되어 있다.

## 도메인을 얹는 자리

공통 틀에는 도메인을 모르는 화면이 있고, 그것은 **레지스트리**로 채워진다. `shared` 가
도메인 모델을 import 하면 방향이 거꾸로 서고, 그때 import 순서 하나로 서버가 안 뜬다 —
그래서 **도메인이 등록하고 공통이 부른다.**

| 화면 | 등록 지점 |
| --- | --- |
| 홈의 「남은 일」 | `extensions.register_maintenance` |
| 서버 화면의 「쌓인 것」 | `extensions.register_stats` |
| 부서 삭제 확인 | `extensions.register_workspace_reference` |
| 부서 통폐합 때 옮길 자료 | `extensions.register_workspace_content` |
| 계정 정지 · 삭제 · STE 해제 뒤 바깥 자격 거두기 | `extensions.register_access_reduced` |
| 기계 자격(PAT)의 쓰기 경로 | `scopes.register_write_scope` |
| 위험한 쓰기는 토큰이면 시스템 관리자만(AUTH-0111, SP ADR 0105 §1.2) | `scopes.register_token_admin_only` |
| 첨부를 읽을 때 붙은 자료를 지금 볼 수 있나(SP ADR 0123 A2) | `extensions.register_attachment_reader` |

첨부는 등록이 필요 없다 — `owner_table`·`owner_id` 로 **느슨하게 가리키므로** 도메인이
무엇이든 `AttachmentList` 를 한 줄 끼우면 된다. 그 자료의 소유 부서를 `workspace_slug` 로
함께 준다: 안 주면 전역이 되고, 전역은 시스템 관리자만 만진다.

등록은 **`app/main.py` 의 `_register_extensions()` 한 곳**에서 한다. 라우터도 같은 파일의
`_api_router()` 에서만 모은다. 조립 지점이 하나여야 "이게 왜 안 뜨지" 를 물을 자리가 생긴다.

**등록하지 않으면 안 뜬다.** 특히 부서 참조가 그렇다 — 안 걸면 부서를 지울 때 그 표는
목록에 안 나타나고, 사람은 아무것도 안 걸린 줄 안다.

## 화면 용어

화면에 쓰는 말은 [docs/용어.md](docs/용어.md) 가 정본이다 — **명사형 이름, 공식 동사**(수정 · 삭제 ·
추가 · 선택 · 클릭 · 업로드 · 다운로드 · 표시 · 게시 · 해제). 「고치다 · 지우다 · 넣다 · 누르다 · 걸다」 같은
구어는 화면 문구에 쓰지 않는다(코드 주석은 예외). 새 문구를 적을 때 표에 없는 개념이면 표에 먼저 더한다.

## 이름과 식별자

- 기본 이름은 `backend/app/branding.py` · `frontend/src/shared/branding.ts` 의 **한 쌍**이다
  (`SimEngBay` · `simengbay` · `SEB`). 설치는 `.env` 의 `APP_SLUG` · `APP_NAME` ·
  `APP_TAGLINE` · `EXTENSIONS` 로 덮을 수 있다. 코드는 `get_settings().app_name` 으로 읽고
  화면은 서버가 심는 `<meta name="app-*">` 로 받는다 — `branding` 에서 이름을 import 하지
  않는다(`config.py` 만 예외). 구조 시험이 막는다.
- **DB 이름·refresh 쿠키 이름·PAT 표식은 따로 적지 않는다.** 셋 다 `APP_SLUG` 에서
  나온다. 따로 적으면 언젠가 하나가 안 바뀌고, **안 바뀐 하나는 전부 조용한 사고로
  나타난다**: 같은 DB 를 보면 오류 없이 남의 `users` 표를 읽고, 같은 쿠키 이름이면
  번갈아 로그아웃되고, 같은 토큰 표식이면 「형식은 맞는데 인증이 안 되는」 상태가 오타와
  구별되지 않는다. **설치 뒤에는 바꾸지 않는다.**
- **포트는 8070 (개발 8071 · 8072 예약 · Vite 5240).** 플랫폼마다 10씩 벌린다 — MatNexus 8010,
  TestScope 8020, CrossAXTF 8030, StandardPlatform 8040, PartTrace(예약) 8050, AutoJigGenerator
  8060. 정본 표는 `StandardPlatform/docs/새-플랫폼-만들기.md` 3.6 이고 이 플랫폼도 거기 적혀
  있다. 겹치면 개발 백엔드를 내린 순간 프론트 프록시가 옆 플랫폼의 설치본에 붙고, 화면은
  그 사실을 아무 데도 말하지 않는다. Apptainer 는 호스트 네트워크라 포트 매핑으로 덮을 자리가 없다.
- 오류 코드는 `errors.code("MODULE", n)` 로만 만든다(`SEB-AUTH-0001`). 손으로 이으면 시험이 잡는다.

`tests/unit/test_branding.py` 가 위를 검사한다.

## 구조

- **모듈 이름은 백엔드와 프론트가 같다.** `app/modules/<name>` <-> `frontend/src/modules/<name>`.
  예외는 `tests/architecture/test_boundaries.py` 에 **사유와 함께** 적는다.
- **모듈끼리 라우터를 직접 부르지 않는다.** 조립 지점은 `app/main.py` 하나다.
  모델은 서로를 참조해도 된다(FK 는 본질적으로 그렇다). 로직 공유는 `shared` 를 거친다.
- **`shared` 는 도메인 라우터를 모른다.** 방향은 shared -> 모듈 한 쪽이다.
- **코어(`modules` · `shared`)는 확장(`app/extensions`)을 import 하지 않는다.** 끈 인스턴스에서
  코어가 안 뜨게 되고, 그것은 확장을 켠 개발 PC 에서는 안 드러난다.
- 권한 판정은 `shared/permissions.py` 한 곳에서 한다. 각 쿼리에 흩뿌리면 "목록에는 보이는데
  상세는 403" 같은 어긋남이 생기고, 그때 어느 쪽이 맞는지 알 방법이 없다.

## 권한의 두 축

**시스템 역할과 부서 역할은 다른 축이다.** 섞으면 화면이 설명할 수 없게 된다.

    is_system_admin  전사. 계정·부서 자체를 만들고 지운다
    부서 manager     그 부서 안에서만. 멤버와 그 부서 소유 자료를 관리한다

부서가 소유하는 표에는 `owner_workspace_id`(nullable) 한 칸을 둔다. **NULL 은 전역**이고 —
여러 부서가 함께 쓰므로 고치는 것은 시스템 관리자뿐이다. 그러면 `visible_owner_clause` ·
`resolve_owner_workspace` · `require_owner_edit` 가 그대로 붙는다.

**보이는 것과 고칠 수 있는 것은 다른 축이다.** 해석 작업은 **건 사람의 것**이다(2026-10-20 —
CompCore 의 「내 작업 · 등록」 과 같은 꼴). 보는 것은 건 사람 · 시스템 관리자, 그리고 **게시한
것은 누구나**(`Simulation.published_at`) — 부서 관리자도 게시 전의 부서원 작업은 못 본다. 바꾸는
것(재시도 · 취소 · 정리 · 게시 · 실측 · 수렴 점검)은 건 사람이나 시스템 관리자뿐이고, 남의 게시
결과는 읽기만 한다. 「우리 조직에 이 형상의 모달 해석이 있나」 는 게시된 결과로 답하고, DOE
가져오기는 남의 게시 전 작업과 겹치면 누구 것인지 말하고 막는다(같은 해석을 두 번 안 돌린다).
작업의 `owner_workspace_id` 는 목록 · 통계의 꼬리표로 남는다(ADR 0008). **예외 하나** — 자동
파이프라인의 서비스 계정이 건 작업은 그 실행이 끝나면 끝난 것이 저절로 게시된다(ADR 0018).

## 데이터

- 새 ORM 모델을 만들면 **`app/all_models.py` 에 import 를 추가**한다. 빠뜨리면
  autogenerate 가 **기존 표를 지우는** 마이그레이션을 만든다. `tests/architecture` 가 검사한다.
- 지우지 않는다. 계정은 `deleted_at` 만 채우고, 부서는 `is_active=false` 로 보관한다.
  해석 작업도 행은 `deleted_at` 만 채운다 — 그것으로 만든 보고서 · 감사 기록이 그 id 를 가리킨다
  (작업 폴더는 사람이 지울 때 지운다 — 아래 「해석」).
- 삭제·이관 기능을 만들기 전에 **무엇이 그것을 가리키는지 보여 주는 자리**를 먼저
  둔다(`workspaces` 의 `references`). 누르기 전에 아는 것이 이 저장소의 무늬다.
- **행은 마이그레이션에 넣지 않는다.** 첫 부서·관리자는 설치 시드(`scripts/seed_install.py`)가
  심는다. 마이그레이션에 넣으면 모델로 표를 만드는 시험이 그 행을 못 받는다.
- 마이그레이션은 `0001_initial` 하나에서 시작한다 — StandardPlatform 의 사슬을 잇지 않았다.
  다음 것부터 `alembic revision --autogenerate` 로 만들고 **그 자리에서** `upgrade head` · `check`.

## API

- 성공 응답은 리소스 그대로, 오류만 봉투(`{"error": {code, message, request_id, details}}`).
- **오류 본문을 라우트에서 직접 만들지 않는다.** `AppError` 계열을 raise 한다 —
  응답을 만드는 경로가 곧 로그를 남기는 경로여야 한다.
- **부분 수정에서 "안 보낸 것" 과 "비운 것" 을 구별한다**(`model_dump(exclude_unset=True)`).
- 목록 엔드포인트에는 서버가 상한을 강제한다(`shared/pagination.py`).
- 스키마를 바꿨으면 `python scripts/export_openapi.py` 와 `npm run api:types` 를 함께 돌린다.
  **프론트 타입을 손으로 적지 않는다** — 어긋난 날 화면은 아무 말도 안 하고 undefined 를 그린다.
- **생성 파일은 빌드가 만든다.** `schema.d.ts` 는 `.gitignore` 에 있으므로 **깨끗한 체크아웃에는
  없다** — `npm run build` 앞의 `prebuild` 가 `api:types` 를 부른다. 이 자리가 없던 동안 CI 는
  **23번 내리 빨간불이었다**(프론트 빌드 · 번들 빌드 두 단계, 2026-09-22 ~ 29). 내 PC 에는 그
  파일이 이미 있어서 로컬만 보면 멀쩡해 보인다 — 그것이 이 함정의 전부다.
- **솔버가 셋이다.** 구조 해석 넷은 `spec.solver` 가 `calculix`(기본, 2026-10-08 — 그 전에는 `ansys`) ·
  `ansys` 를 가른다. 칸이 없는 옛 작업은 Ansys 다(`solver_of`). 단계 분기는
  `app/core/run.py` 한 곳에 있고, CalculiX 쪽은 `app/core/calculix/` 가 Ansys 쪽과 **역할이
  일대일로** 맞는다(build · solve · read). 조건 읽기 · 물성 · 바디 짝짓기 · 영역 매칭은 **둘이
  같은 코드를 쓴다** — 그래서 교차 검증이 뜻을 가진다(`tests/opensolver`). 다물체 동역학은 세 번째
  솔버 `exudyn`(칸이 없으면 이것)으로 따로 간다(ADR 0017, `app/core/multibody/`) — 구조 해석 넷의 모델링 ·
  추출은 `StructuralSpec` 만 받는다. **레시피 · 솔버 짝은 `core/spec.py` 의 `choices_of` 가 정본이다** — 안
  맞는 짝(다물체를 CalculiX 로 · 구조 해석을 Exudyn 으로)은 만들기 전에 까닭으로 막는다(SIMULATIONS-0047).
  다물체를 Ansys 로 거는 것은 Mechanical 대조다(ADR 0017 의 M-5 — Ansys 워커가 집는다). 대조도 M-4c 부터
  계약 전부를 받는다(M-4b 조인트 다섯 · 회전 구동 셋 · 바디 외력 · 외부 토크, M-4c 미끄럼 구동 · 힘 요소 · 처음
  속도). 솔버가 받지 않는 종류를 쓴 케이스는 만들기 전에 막는 길(`multibody.beyond`, SIMULATIONS-0030 — M-4a)은
  그대로다 — DOE 는 그 사슬만 까닭을 달아 건너뛰고, 화면이 구조 해석의 스펙을 보내도 다물체 사슬은 그 레시피가
  받는 솔버로 좁힌다 — **고른 솔버는 고른 레시피 갈래의 것이라** 구조 해석으로 고른 Ansys 가 다물체 사슬을
  Mechanical 대조로 바꾸지 않는다(`services._doe_cases`, 사슬이 적은 대상 솔버는 그대로).
- **gmsh · CalculiX 는 `import` 하지 않는다 — `subprocess` 로만 부른다.** 둘 다 GPL 이라 같은
  프로세스에 올리면 한 프로그램이 되고, 그러면 사외 납품 때 우리 코드까지 걸린다. 사내 사용만
  하는 지금은 의무가 없지만, **그때 아무것도 안 고치려면** 경계가 파일(`.geo` · `.msh` ·
  `.inp` · `.frd`)이어야 한다. 비용이 0 인 보험이고, 재현 · 디버깅에도 그 편이 낫다.
- **못 거는 조건은 까닭을 달아 거절한다.** 솔버마다 능력이 다르므로 능력표를 코드 위에 두고
  (`app/core/calculix/deck.py`), 거기 없는 것은 **멈춘다.** 조용히 빼면 구속 없는 해석이 끝까지
  돌고 0 Hz 여섯 개가 나오는데, 그 그림은 「해석이 됐다」 처럼 보인다.
- **CalculiX 는 면 · 바디를 형상으로 잰다**(`mesh.measure` — gmsh 의 `Mass` · `CenterOfMass`). 메시로
  재면 작은 면 · 작은 파트가 어긋난다(지름 1 mm 원이 13% 작게 — 짝짓기 허용오차는 5%). 메시가 쓰는 것과
  **같은 머리**(읽기 · 지우기 · 쪼개기)를 지나야 번호가 같다.
- **CalculiX 의 본딩은 바디를 따로 메시하고 구속식으로 묶는다**(`calculix/bonding.py`, 2026-11-16) —
  선언한 접촉이 있으면 그 쌍만(Ansys 경로와 같다), 없으면 맞닿은 바디를 찾아서. 묶음을 고칠 때 둘을
  지킨다: **강체는 주(master) 쪽**(종 절점은 그 강체에 넣는다), **구속에 걸린 식을 빼지 않는다**
  (2026-12-25) — 종 절점이 구속에 걸리면 주 면의 자유도를 종속으로 돌려 쓰고(`lever._turned`), 주 면의 구속
  절점은 종에서 넘어온 힘을 반력(RF)에 안 넣으므로 그 몫을 식의 계수로 더한다(`deck.add_shares`). 식을 빼면
  두 파트가 말없이 떨어지고(반력 322 N 자리에서 0), 요소면을 빼면 대칭면 모델의 이음이 무르다(1000 → 944 N).
- **본딩은 간극을 둔 채 lever 식으로 묶는다**(`calculix/lever.py`, 2026-11-20 — `CALCULIX_BONDING` 의 기본
  `lever`) — 종 절점을 **옮기지 않고** u종 = Σ N u주 + θ x d(θ = ½ ∇ x u, d 는 종 절점에서 주 면 위 가장
  가까운 점까지의 간극)를 x · y · z 셋으로 쓴다. 강체 운동을 그대로 만족한다. 앞의 두 방식이 다르게 틀렸다:
  v0.28 `ADJUST=NO` 는 병진만 묶어 회전을 잡았고(가짜 회전 강성 · 주파수 높음 · 64쌍 조립의 자유-자유 강체
  모드 3개), v0.30 `*TIE`(옮김)는 종 절점을 옮겨 얇은 요소를 뒤집고(「nonpositive jacobian」) 간극 부피만큼
  질량을 늘렸다. 식은 **덱을 다 쓴 뒤** 그 덱의 구속을 읽고 넣는다 — 고정 자유도 · 다른 구속의 종속은 종속으로
  안 쓰고, 종속이 우변에 나오면 대입하고, 쓴 뒤 강체 운동 여섯 · 종속 겹침을 재 `ties.json` 에 남긴다.
  **투영이 주 면 안에 들 때만 묶는다**(간극이 법선에서 45° 안 — ccx `*TIE` · Ansys 와 같다). 옛 방식은
  `CALCULIX_BONDING=tie`(v0.30 의 옮김) · `shared`(쪼개 절점 공유)로 남아 있다(견줄 때).
- **한 종 면을 두 접촉이 쓰면 절점마다 가까운 주 면의 접촉에 준다**(`bonding._share_slaves`, 2026-11-20) —
  전에는 앞 접촉이 그 면의 절점을 다 가져가 뒤 접촉은 0개인데도 「적용」 으로 적혔고 그 바디가 떴다(r2 의
  질량). 종 절점이 하나도 안 남은 접촉은 걸지 않고 `bond_warning` 으로 알린다.
- **단위가 어긋난 것을 요약에서 가린다**(CalculiX, 2026-11-17 — 운영에서 1차 탄성 1000배 · 질량 mg).
  고유진동수는 √(E/ρ) / 길이라 셋 중 하나가 10³ · 10⁶ 배 어긋나면 **오류 없이** 그럴듯하게 틀린다. 덱을 쓰면
  `deck_materials`(덱의 `*MATERIAL` 을 되읽은 E · 밀도와 바디), 덱 첫 단계에 `*EL PRINT … EMAS`(`deck._finish`)
  를 찍게 해 솔브가 `solver_mass_kg` 와 `mass_warning`(형상 부피 x 밀도와 5 % 넘게 다름), 모델링이
  `size_warning`(gmsh 가 STEP 을 읽어 잰 부피 vs CompCore `bodies[].volume`, 1 % — 바디별 짝이 없으면 전체로)
  을 낸다. 화면은 두 경고를 작업 상세 맨 위 띠로 보인다. 여러 바디면 크기가 어긋날 때 짝짓기부터 멈춘다.
- **0 Hz 모드는 구속이 있어도 강체 모드로 센다**(`app/core/modes/rigid.py`, 두 솔버 공통, 2026-11-16) —
  「1차 탄성」 · 설계점 비교 · 모드 추적이 0 Hz 를 탄성 모드로 읽으면 안 된다. 구속이 있는데 강체 모드가
  있으면 움직인 바디와 까닭(모델링이 남긴 `boundary.json` 의 `connections`)을 경고로 단다. 묶지 않은
  것(맞닿았는데 접촉이 없는 쌍 · 미끄럼 접촉)도 조용히 두지 않는다. **자유-자유에서 1 Hz 를 넘었어도 모양이
  강체 운동이면(강체 맞춤의 남은 몫 < 2 %) 강체로 센다**(`held_rigid`, CalculiX, 2026-11-17) — 구속식이 잡아
  올라온 회전이다. 그대로 두면 「1차 탄성 2.6 Hz」 다. 강체로 세고 까닭을 경고로 단다(안전망 — 아래 둘을 고친
  뒤로는 픽스처에서 안 선다).
- **쉘 ↔ 솔리드 본딩은 `*TIE` 가 아니라 `*EQUATION`**(`deck.Slide.bonded`, 2026-11-17) — ccx 는 쉘을 펼친
  3D 절점(중간면 ± 두께/2)에 `*TIE` 를 걸어 두께만큼 떨어진 절점까지 솔리드 면에 묶고, 그것이 강체 회전을
  잡았다(셸모델_시트받침조립 자유-자유 2.62 · 5.04 · 12.8 Hz, `ADJUST` 로도 안 풀림). 구속식은 원래 쉘 절점
  (펼친 절점의 평균 = 중간면)에 걸려 강체 운동과 맞는다 — 쉘 절점을 솔리드 면에 투영한 자리의 형상함수로
  x · y · z 를 묶는다(분리 없음의 법선 구속식과 같은 재료, `bonding.slide_rows`). **중간면이 면에서 떨어져
  있으면 간극을 둔 채 묶는다**(`deck.Lever`, 2026-12-25) — 병진만 묶으면 2 mm 보에 덧댄 1 mm 판이 1573 Hz
  자리에서 1250 Hz 였다. 쉘끼리도 간격을 두고 묶는다(`bonding.sheet_equations`). T 자(모서리-면)는 막는다.
- **STE 에서 풀 때 ccx 한 번이 STE 잡 한 번이다**(`calculix/ste.py`, 스펙 `solve_on: ste`, 2026-11-24) — 판정 ·
  재시도 · 모드 찾기는 로컬과 같은 `solve()` 코드가 하고 `SteCcx` 는 결과 파일을 같은 이름으로 내려놓기만 한다.
  **건 사람 명의로만** 낸다(`requested_by` → `--requester-email`, 비밀은 환경으로) — 못 받으면 `ste_auth` 로 끝내고
  **로컬로 물러서지 않는다.** 토큰은 `/dev/shm` 의 사람별 파일로 워커끼리 나눠 쓴다(STE 가 같은 사람 · client 의 직전
  토큰을 지운다). **STE 계약은 STE 소스로 맞췄다**(SmartTwinExplorer 5ec328e · KooSolverContainer a6a1536,
  2026-12-19 — `ste.py` 머리글): 인자는 `ncpu` 하나(모르는 키는 STE 가 조용히 버린다 — 메모리는 청할 수 없어
  `STE_MEM_GB_MAX` 는 가정이다, 시간 한도는 앱에 고정된 8시간), 취소는 `DELETE /api/jobs/{id}`(끝난 잡에 부르면
  CANCELLED 로 덮어써서 먼저 묻는다), ccx 로그는 `ccx.log`, 끝 모양 → 판정은 `SteCcx._outcome`. 계약을 고치면
  `ENDPOINTS` · `_submit_form` · `_outcome` 과 가짜 STE(`tests/fake_ste.py` — 소스의 모양 그대로)를 함께 고친다.
- **STE 를 쓸 수 있는 사람은 시스템 관리자가 사람마다 정한다**(ADR 0019, 2026-12-20 사용자 결정) — STE 는 위임으로
  온 이메일을 거르지 않고(처음 보면 active 계정, 토큰에 만료 없음) 위임 비밀은 포털과 같은 하나라, 이 서버가 거른다.
  `users.ste_allowed`(기본 꺼짐 — 시스템 관리자도 켜야 쓴다, 서비스 계정도 같다), 관리 › 계정 「STE 허용 · STE 허용
  해제」(감사 `account.ste_changed`). **막는 곳은 `simulations.services.require_ste` 하나**다 — 설정(0041) → 허용
  (0048) → 지문(0044). STE 로 거는 새 길을 만들면 이것을 지나게 한다(`create` 를 지나면 저절로 된다). 재시도는 **건
  사람**의 허용을 본다. 워커는 솔브 직전에 다시 보고 `ste_not_allowed` 로 끝낸다(몰래 이 서버로 풀지 않는다).
  해제 · 정지 · 삭제 뒤 그 사람의 도는 STE 잡이 없어지면 우리 client 의 토큰을 STE 에서 회수한다(`settle_ste_access`
  — `X-Heax-Revoke-All` 은 보내지 않는다, 최선 노력 · 멱등, 감사 `ste.revoke`).
- **풀 곳은 사람이 고르고, 못 고르면 까닭을 그대로 보인다**(요청서 E-2, 2026-11-25) — `solve-places` 는 그 사람
  명의로 STE 를 물어 본 답이다(거절이면 STE 의 문장). STE 가 안 돼 실패하면 몰래 이 서버로 풀지 않는다 — 사람이
  「이 서버에서 다시 풀기」(`retry` 의 `solve_on`)를 누른다. 풀 곳을 바꾸면 작업 폴더의 `spec.json` 도 같이 바꾼다
  (자식은 그것을 읽는다).
- **STE 잡은 자식이 아니라 워커가 닫는다**(요청서 E-4, 2026-11-26) — 자식은 SIGTERM 에 바로 죽어 낸 잡의 「끝」 을
  못 적는다. 워커가 단계를 적기 전에(취소 · 실패 · 예외 모두) 장부(`.ste-jobs.jsonl`)에서 끝이 없는 잡을 찾아 **낸
  사람 명의로** STE 에서 취소하고 `CANCELLED` 를 본 뒤에 「취소」 로 둔다(`ste.close_open`, 60초까지). 죽은 워커의
  작업은 `requeue_stale` 이 기다리지 않고 취소만 청한다. 자식이 잡을 낸 뒤 장부에 적기 전에 죽은 한 번은 못 닫는다.
- **STE 동시 한도는 집을 때 센다**(E-6, `ste_solve_max_inflight` · `…_per_user`, 서버 화면, 기본 4 · 2 — 2026-12-20
  사용자 결정, 0 = 없음) — 도는 STE
  작업(메시부터 결과까지)을 세어 찬 STE 작업만 건너뛰고 다른 작업은 집는다. 셈과 집기를 `pg_advisory_xact_lock` 으로
  한 줄로 세운다(SKIP LOCKED 만으로는 워커 둘이 같은 빈자리를 본다). 대기 화면에 까닭(`QueueOut.held`).
- **워커마다 집을 풀 곳을 정한다**([ADR 0020](docs/adr/0020-워커마다-집을-풀-곳을-정한다.md), 2026-12-20) — STE 작업은
  솔브 동안 워커 자리를 쥔 채 STE 잡을 기다리므로(길면 8시간) 운영은 STE 만 집는 워커를 따로 띄운다.
  `SIMULATION_PLACES`(`worker-N.env` — `local` · `ste`, **비우면 둘 다**, 아는 이름이 없으면 워커가 뜨지 않는다)를
  `claim_next(places=)` 가 `STE_ROW` 로 거른다 — STE 작업을 가르는 조건은 이것 하나다(한도 · 집기 · 대기 까닭이
  같은 것을 쓴다). STE 를 안 집는 워커는 한도 잠금을 잡지 않는다. 풀 곳은 칸을 두지 않고 워커 줄의
  `tools["places"]` 에 싣고(마이그레이션 없음) 화면 · API 는 `places` 로 따로 보인다(`services.places_of`). 그 솔버를
  집는 살아 있는 워커는 있는데 그 풀 곳을 아무도 안 집으면 `QueueOut.held`(`held_by: places`) · `WorkersOut.place_gaps`
  가 운영자가 할 일을 말한다 — 판정은 `_place_stranded` 하나, 「살아 있음」 은 서버 화면과 같은 `_alive`.
  `deploy.sh` 의 권장 워커 수는 `SIMULATION_PLACES=ste` 만 적힌 워커를 세지 않는다(`ste_only_workers`).
- **ccx 지문이 다르면 STE 를 못 고른다**(E-5) — 이 서버 쪽은 CalculiX 워커가 기동 때 잰 `tools.ccx_sha256`, STE
  쪽은 앱 정보 메타(`ENDPOINTS["app"]` — 하루 한 번)나 마지막 STE 잡의 지문. 한쪽을 모르면 막지 않는다. **실제 STE
  는 지문을 어디에도 싣지 않는다** — 늘 모름이라 막지 않고(정책은 사용자 결정 거리), 잡마다 STE 의 ccx 판 글자
  (`ccx_version`)만 남긴다.
  고르기 · 작업 만들기 · DOE 가져오기 · 「STE 로 다시」 가 같은 검사(SIMULATIONS-0044)다. 잡마다 `ccx_matches_local`.
- **E-7 회귀는 `scripts/ste_regression.py`** — 픽스처의 덱을 한 번 만들어 둘로 뜨고 솔브 · 추출만 이 서버와 STE 로
  따로 푼다. `--fake` 는 틀 점검(늘 같아야 한다), 진짜 STE 는 `--email`(그 사람 명의).
- **해석 케이스(판 2)는 작업마다 사슬 하나의 v1 보기로 편다**(`app/core/cases.py`, 2026-11-27) — 사슬 하나 = 작업 하나,
  끝 케이스의 해석 종류가 레시피, 스펙 · `source_meta` 의 `case` 가 끝 케이스의 이름이다(마이그레이션 없음). 작업에는 보기
  (`conditions.case` 가 든 판 1)를 담아 그 뒤로 조건을 읽는 자리는 v1 그대로다 — **날 v2 를 읽지 않는다**(조건 읽기는
  「케이스를 골라 읽는다」 로 막고, 모델링의 `contract.require` 도 멈춘다). 점 파일이 들어오는 문(작업 만들기 ·
  DOE 가져오기 · 미리 보기)에서 `services.case_view` · `_doe_cases` · `picked_view` 로 편다. v1 으로 정확히 접히는
  사슬(정적 → 모달 · 랜덤, 볼트만 조이는 「예압」 → 외력)은 보기 안에서 v1 길로 풀고(덱 뼈대가 v1 과 같다 — 시험),
  못 접는 사슬은 보기의 `stages`(앞 정적 케이스들)로 **정적 다단**을 푼다 — 아래. DOE 는 (점, 케이스)마다
  작업 하나 — 케이스가 비어 있는 옛 작업은 사슬이 하나뿐인 점이면 그 사슬이다. 대상 솔버가 적힌 사슬은 그 솔버로
  가져오고(한 번에 섞여도 된다), 작업 하나를 만들 때는 스펙의 솔버와 다르면 막는다(SIMULATIONS-0046).
- **정적 다단은 케이스마다 단계, 하중은 이어지지 않는다**(`calculix.deck._staged_steps` · `mechanical.build._apply_staged`,
  2026-11-27) — CalculiX 는 케이스의 첫 `*STEP` 에서 `*CLOAD, OP=NEW` · `*DLOAD, OP=NEW` 로 앞 하중을 거두고 그 케이스의
  하중을 **중력까지 다시** 건다(조인 볼트는 `*BOUNDARY, FIXED` 로 잠긴 채 이어진다). Ansys 는 하중을 자기 단계에서만
  켜고(`SetActivateAtLoadStep`), 볼트는 조이는 단계 앞에서 Open · 그 단계에서 예압 · 뒤로 Lock, **중력은 하나만**(단계마다
  못 끈다 — 정적끼리 같으므로 맞다). 다단인지는 **`stages` 가 있느냐**다(모달 끝은 앞 정적 하나여도 다단 — 정적
  케이스 수로 가르면 「큰 변형 정적 → 모달」 이 선응력 없이 풀린다), 하중 자리는 앞 정적의 것까지(`all_loads`) 짝짓는다.
  새로 조이는 볼트가 있는 케이스는 「조임 → 잠그고 나머지」 두 단계. 큰 변형 · 초기
  부단계는 사슬에 하나(다르면 막는다). 결과는 케이스마다 끝 상태(`result.json` 의 `cases` — 끝 단계 = 총 시각, 두 솔버가
  `boundary.json` 의 `cases` 로 고른다). 케이스가 하나면 지금의 길 그대로다(v1 덱이 안 바뀐다). 스터디는 한 케이스씩
  견준다(`_study_points(case=…)`, 비우면 첫 사슬).
- **하중 단계 · 하중 이력은 총 시각 위의 배율표 하나로 푼다**(`app/core/history.py`, CompCore ②, 2026-11-28) — 케이스
  하나의 정적에서만(`analysis.load_steps`, 하중의 `time_table` · `active_steps` · `bolt_steps`). 배율이 없는 하중은 첫 단계에서
  오르고 유지, 적용 단계는 단계 끝마다 1 · 0 인 표, 시간별 배율은 그대로(회전 속도는 ω 에 — ccx 는 제곱한 표), 볼트는 첫
  단계에서 조이고 뒤로 잠근다, 중력은 모든 단계. CalculiX 는 `*AMPLITUDE, TIME=TOTAL TIME` 을 하중마다 달고 **단계마다
  `OP=NEW` 로 거둔 뒤 다시 쓴다**(이어진 하중이 단계 사이에서 넘어가는 방식에 기대지 않는다), Ansys 는 크기의 Tabular
  Data(시각 → 값)와 단계마다 끝 시각 · 부단계(`_timed_steps`). 결과는 단계 끝마다(`result.json` 의 `steps`, 반력 보정도
  배율을 곱해 단계마다). 앞 케이스가 있는 사슬에서는 막는다(`cases.problem`) — ② 칸이 없으면 덱이 한 글자도 안 바뀐다.
- **소성은 정적에서만, 증분으로 푼다**(`materials.Plastic`, 2026-11-28) — 이선형(`bilinear_isotropic`: 항복 · 전체 변형률
  기준 접선 계수)과 다선형(`multilinear_isotropic`: [진소성변형률, 진응력] 표)을 `stress_unit` 으로 읽고, 틀린 표 · 모르는
  모델은 막는다. CalculiX 는 `*PLASTIC`(**응력이 먼저**, 이선형은 둘째 행을 ε_p 10 에), Ansys 는 바디 명령 조각에
  `TB,BISO` · `TB,PLAS,…,MISO` — Mechanical 은 그 `TB` 를 모르므로 부단계를 우리가 건다. 기하 비선형은 큰 변형이 정한다
  (소성만으로 NLGEOM 을 켜지 않는다 — 정적 다단의 단계 머리도 같다, `deck._static_head`). 표 끝 뒤는 **두 솔버 다
  평평**(실측). 소성 재료의 「정적 → 정적」 사슬은 받고 ε_p 가 이어진다(두 솔버 다 사슬이 해석 하나다). 모드 · 주파수 해석은 탄성으로 풀고 알린다
  (`materials.elastic_only`), 소성 정적 → 모달 · 랜덤 사슬은 막는다. 출력에 등가 소성 변형률(ccx PEEQ · Ansys EPPL).
  표가 MatNexus 카드에서 왔으면(`plastic.card`) **해석은 늘 물성의 E** 로 풀고, 카드 E 가 5 % 넘게 다르면 요약
  `material_warning` 에 사실만 적는다(막지 않는다 — 사용자 결정 2026-11-28, 문구는 CompCore 와 정함).
- **스펙의 새 칸은 기본값이면 저장하지 않고, 옛 워커가 말없이 틀리게 풀 작업에는 일부러 칸을 남긴다**
  (`services._stored_spec` · `_with_needs`) — 무중단 갱신(B 먼저 그다음 A) 중 새 서버가 만든 작업을 옛 워커가 집는다.
  스펙은 모르는 칸을 거절하므로(`extra="forbid"`) 빈 칸이 남으면 판 1 작업까지 막히고, 거꾸로 소성 · 하중 이력 작업은
  옛 워커가 모르는 조건 칸을 버리고 탄성으로 정상처럼 끝낸다 — 그래서 정적의 `needs`(`plastic` · `load_history`)를
  그때만 적어 옛 워커가 크게 실패하게 한다(2026-11-28, v0.37.0 워커 대비).
- **CalculiX 의 큰 변형 면 모멘트는 그 면을 강체로 묶는다**(`calculix.deck._moment_bodies`, 사용자 결정 2026-11-28) —
  고정 방향 힘 짝 · `*DISTRIBUTING` 은 면이 돌면 M·cos θ 로 조용히 준다. 강체 면은 약 42° 까지 엘라스티카와 0.15 %
  안이고 그 뒤로는 반드시 멈춘다(ccx 2.21 의 강체 구속식) — 실패 문구가 Ansys 를 고르라고 말한다. 큰 변형이 아니면
  지금의 힘 짝 그대로다. 작업 오류 문구는 CompCore 화면에도 실리므로 그쪽 규칙(줄표 없음 · 칸 이름표 ‘’)을 따른다.
- **CalculiX 의 면 힘은 일관 하중으로 나눈다**(`mesh.tributary_areas`, 2026-11-28) — 2차 삼각형은 꼭짓점 0 · 중간 절점
  1/3. 여섯 절점에 고르게 나누면 꼭짓점이 과하게 당겨져 하중면 바로 아래가 솟고, 소성이면 그 자리가 크게 항복한다.
- **모르는 조건 판은 읽지 않고 막는다**(`app/core/contract.py`, 2026-11-25) — CompCore 의 v2(`cases[]`)가 오면 구속 0 ·
  하중 0 · modal 로 조용히 읽혔다. `schema_version` · `version` 이 1 이 아니거나 `cases` 가 있으면 폴더의 설계점 · 작업
  만들기(SIMULATIONS-0043) · 두 솔버의 모델링 · 조건 읽기가 막는다. 「CAD 조건 사용」 을 꺼도 막는다 — 같은 블록의 물성 ·
  단위 · 기준 온도를 읽는다. 읽는 판은 1 · 2(판 2 는 위의 케이스 보기)이고 판 3 부터 막는다.
- **CompCore 가 잘못 걸렸다고 판정한 접촉은 걸지 않는다**(`quality.misplaced_contacts`, `conditions.misplaced`,
  2026-11-26) — 면 지문은 딴 면과도 맞아 우리 짝짓기로는 못 가린다. 실린 것은 판정 값과 상관없이 「막음」 이다(이름이 안 맞아도).
  「CAD 조건 사용」 을 끈 작업은 그 접촉을 안 쓰므로 막지 않는다(선언이 없으니 맞닿은 바디를 메시에서 찾아 묶는다).
- **능력표는 받는 코드에서 만든다**(`app/core/capabilities.py`, `GET /api/simulations/capabilities` · MCP `capabilities`,
  2026-11-27) — CompCore 가 복사본을 두고 케이스의 대상 솔버로 거른다. 손으로 적지 않는다: 구속 · 하중 · 접촉은 솔버의
  표(`calculix.deck.SUPPORTED_*` · `mechanical.build.SUPPORTED_*`), 해석마다 갈리는 것은 그 규칙의 상수
  (`conditions.PRESTRESS_RECIPES` · `HARMONIC_REFUSED_LOADS` · `ANALYSIS_FIELDS` · `LOAD_FIELDS`, `mechanical.build.PRESTRESS_RECIPES` ·
  `HARMONIC_REFUSED_LOADS`)에서 끌어온다. **받는 것을 바꾸면 그 상수를 바꾼다** — `tests/unit/test_capabilities.py` 가
  종류마다 점 파일을 지어 실제 조건 읽기 · 만들 때 점검과 견주므로, 막는 줄만 고치고 상수를 두면 그 시험이 깨진다.
  솔버만 막는 종류는 모델링이 아니라 만들 때 막는다(`deck.unsupported` · `mechanical.build.unsupported`). `fields.*` 는
  「그 묶음의 읽는 칸 전부」 라 시험이 읽힌 칸을 센다 — 칸을 새로 읽으면 그 목록에 더한다. 응답은 늘 배열이다.
- **조화 응답은 선응력을 받지 않는다**(두 솔버, 2026-11-27) — 전에는 말없이 무시했다. `analysis.prestressed` 나 초기조건
  `prestress` 가 실리면 만들 때 막는다(모달로 적은 점을 조화로 돌려도). **조화가 받지 않는 하중**(`conditions.HARMONIC_REFUSED`)
  — 볼트 · 회전 속도(가진이 아니다) · 중력(Mechanical 은 「invalid object」 로 못 풀고, CalculiX 는 1 g 가진으로 흔들어
  「중력이 걸린 채」 로 읽혔다 — 사용자가 두 솔버 모두 막기로 정함) — 도 만들 때 막는다. 1 g 로 흔들려면 가속도 하중이다.
- **CalculiX 고유치 덱은 SPOOLES 를 한 스레드로 푼다**(`calculix/solve.EIGEN_ENV`, 2026-11-17) — 같은
  모달 덱을 4 스레드로 12번 풀었더니 6번 고유치가 어긋났다(최대 3%, 가짜 0 Hz 모드까지). SPOOLES 만 한
  스레드면(`CCX_NPROC_EQUATION_SOLVER=1`, 조립 · 응력은 그대로 여러 스레드) 12번 모두 같았고 시간도 거의
  같았다. 「돌릴 때마다 판정이 바뀐다」 를 보면 이것부터 의심한다.
- **모달의 찾을 주파수 범위 — CalculiX 에는 범위를 주지 않는다**(`app/core/modes/search.py`) — ccx 의
  `*FREQUENCY` 범위 칸은 낮은 것부터 N 개를 구해 거를 뿐이고 그때 유효질량 표가 **걸러지기 전 차례로**
  찍혀 모드와 어긋난다. 그래서 범위 없이 풀고, 범위 안이 모자라면 모드를 늘려 다시 풀고(솔브), 읽을 때
  거른다(추출 — 표 · 형상은 전체 차례 `number` 로 찾는다). Ansys 는 `LimitSearchToRange` 로 범위 안만
  찾는다. 뜻은 둘 다 「범위 안을 최대 `modes` 개 · 탄성 차수는 그 안에서 1 부터」, CAD 범위(모달로 적은
  것만)가 스펙보다 먼저다.
- **랜덤 진동은 모달 하나 + 모드 중첩으로 푼다**(`app/core/random_vibration.py` · `calculix/random_read.py`,
  2026-11-17) — 덱은 모달 덱 그대로(조화 단계 없음), 응답은 추출이 `.dat` 참여계수 · `.frd` 모드 형상 ·
  PSD 로 셈한다. 조화 응답 덱을 PSD 방향마다 푸는 길은 주파수 점마다 모든 절점을 `.frd` 에 적어 큰 모델에서
  수 GB 가 된다. 이 셈은 같은 모드의 `*STEADY STATE DYNAMICS` 와 측정점 변위가 상대 2x10⁻⁵ 안에서 같다
  (opensolver 시험이 사인 스윕과 견준다). 지킬 것:
  - PSD 는 로그-로그 · **표 밖 0**, 가진이 여럿이면 무관하게 더한다. 측정점 가속도는 **절대**(기저 더함),
    변위는 지지부 기준. 결과 값은 모두 1σ — 화면은 3σ 를 함께 적는다.
  - PSD 하중은 `Conditions.psd` 에 따로 둔다(`loads` 가 아니다 — `prestressed` 판정이 `loads` 를 본다).
    선응력을 켜면 다른 하중은 앞 정적 단계로 간다(선응력 모달 길).
  - **CAD 의 `frequency_range` 는 모드를 찾을 범위다**(모달과 같다 — `modes.search`, CompCore 계약
    2026-11-17). **가진 대역은 늘 PSD 표**다 — 그 범위로 PSD 를 자르지 않는다.
  - **잔여 벡터를 더한다** — 덱이 고유치 단계 뒤에 가진 방향마다 1 g 정적 단계를 붙이고(`.frd` 의 마지막
    변위 블록들, `boundary.json` 의 `residual_steps`), 추출이 모드들이 이미 낸 정적 몫을 뺀 나머지를
    주파수와 무관한 「모드」 로 끼운다(`with_residual`). 준정적 부품(고유진동수 ≫ 대역)은 이것이 없으면
    모드 수에 따라 ±20 % 출렁였다(시험_랜덤진동). 선응력 · 비선형 접촉이면 붙이지 않는다.
  - 모드가 모자란지는 **가장 높은 모드 ≥ 대역 위끝 x 1.5** 로 본다. 유효질량 합은 쓰지 않는다 — 고정된
    무거운 바디가 분모에 들어 늘 모자라 보인다(조건_랜덤진동 96 %).
  - 절점 장에서 모드를 거를 때는 **대각값 x 형상 크기²** 로 본다 — 질량 정규화 모드 형상과 mm 인 잔여
    벡터를 대각값만으로 견주면 진짜 모드가 다 빠진다.
  - **Ansys 는 Mechanical 의 Random Vibration 으로 푼다**(2026-11-18, `mechanical.build._add_random` ·
    `dpf/random.py`) — 앞 모달 + PSD G 가속도(축만, 「gravity gravity Hz^-1」), 감쇠는 명령 조각 `DMPRAT`.
    지킬 것: 덱의 `resume` · `modd` 를 현재 폴더로(경로를 쓰지 않는다 — 한글 폴더 이름이면 MAPDL 이 못
    찾는다), `PSDUNIT` 의 g 를 표준 중력으로 고쳐 쓴다
    (`localized_random_deck` — Mechanical 은 386.4 in/s² = 9,814.56 mm/s² 를 쓴다). 솔브는 **공유 메모리
    (`-smp`) · 다른 실행 이름(`-j psd`)** — 분산이면 모달이 `file0.rst` 로 나뉘어 못 찾고, 같은 이름이면 PSD
    실행이 모달의 `file.rst` 를 덮는다. `psd.rst` 집합 2 = 1σ 변위(상대), 4 = 1σ 가속도(절대). CalculiX 셈과
    기둥 끝 0.12 % · 1σ 변위 0.43 % 안(조건_랜덤진동). 잔여 벡터 · 상당응력 1σ 는 Ansys 경로에 없다.
  - **상당응력 1σ 는 Segalman**(√E[σᵥ²] = √Σ Rₘₖ Q(ψₘ, ψₖ), `superposition.von_mises_rms`) — 모드 응력 +
    잔여 응력(정적 응력 - 모드의 정적 몫)을 변위와 같은 결합 행렬로. 절점마다 K² 라 상한(Q 노름 삼각
    부등식)으로 후보를 거른다(`random_vibration.stress_sigma`). 덱은 고유치 · 잔여 정적 단계에 `*EL FILE S`.
- **DPF 의 배열은 복사해서 받는다**(`np.array(x.scoping.ids, copy=True)`, 2026-11-18) — `field.scoping` ·
  `mesh.nodes.coordinates_field` 는 부를 때마다 새 임시 객체이고 `np.asarray` 는 그 메모리를 그대로 본다. 줄이 끝나
  임시가 풀리면 배열은 풀린 메모리를 가리켜 Windows 워커가 access violation 으로 죽었다(종료 코드 5, 파이썬 오류
  없음 — 「구속이 여럿이어도 원격 변위의 반력」 정적 추출이 늘 그랬다). `-X faulthandler` 로 자리를 찾는다.
- **CalculiX 조화 응답도 잔여 벡터를 더한다**(`calculix/harmonic_read.py`, 2026-11-18) — 덱이 하중마다
  정적 단계 · 거의 0 Hz 훑기 단계를 붙이고(`deck.write_harmonic`), 추출이 0 Hz 응답에서 모드 계수를 최소제곱
  으로 되찾아(`superposition.modal_coefficients` — 하중을 절점 힘으로 옮길 필요가 없다) 잔여 = 정적 - Σ cφ
  를 주파수마다 배율 · 위상을 곱해 더한다. 준정적 판(시험_진동_150Hz)의 150 Hz 응답이 모드 20 개에 -29.5 %
  였던 것이 1 g 정적 해와 같다. **봉우리 상당응력**은 모드 응력 x 모드 좌표 + 잔여 응력의 위상 최대다.
  지킬 것: 블록은 **단계 번호**(`frd.Block.stage` — `1PSTEP` 의 마지막 수)로 가른다. 훑기 단계는
  `*EL FILE, FREQUENCY=0` — 안 끄면 앞 단계의 응력 출력이 이어져 `.frd` 가 1,000만 줄이 된다.
- **주파수 요구 판정은 서버 한 곳에서 셈한다**(`app/modules/simulations/frequency.py`, 2026-11-16) —
  화면의 「주파수 요구」 탭은 입력을 고칠 때마다 저장하지 않은 요구로 `POST …/frequency/check` 를 불러
  미리 보고, MCP `study_frequency` 도 같은 셈을 받는다. 다변수 탭처럼 화면에 같은 셈을 한 벌 더 두지
  않는다. 판정 이름(적합 · 대역 침범 · 목표 이탈 · 부적합 · 판정 보류)은 플랫폼의 정식 용어다.
- **MCP 결과 화면(MCP Apps 패널)은 웹 화면 부품을 그대로 쓴다**(`frontend/src/panels`, 2026-11-17) — 결과
  도구 여섯이 `_meta.ui.resourceUri` 로 `ui://<slug>/<화면>` 을 달고, HWAX 챗 · Claude 가 격리 창에 띄운다.
  패널은 서버에 직접 못 닿아(CSP) API 클라이언트의 길(`setTransport`)만 MCP 도구 `panel_data` 로 바꾼다 —
  그러니 **패널용 그림을 따로 그리지 않는다**(두 벌이면 어긋난다). 화면을 고치면 패널도 따라 바뀐다.
  - `npm run build:panels` 가 화면마다 HTML 한 장(JS · CSS · 글꼴 인라인)을 굽고 **2 MiB(HWAX 상한)를 넘으면
    실패한다** — 다변수(plotly 2D 묶음)가 그 근처다. 3D 형상 뷰어(vtk.js)는 `MeshNote` 로, plotly 는
    `plotly.js-cartesian-dist-min` 으로 바꿔 끼운다(`__PLOT_KIT__`).
  - `panel_data` 는 **읽기만** 한다 — `/simulations` 아래 GET 과 판정 미리 보기 POST 만 연다. 패널에서 고치는
    단추는 숨긴다(`readOnly` · `previewOnly` · 사람 정보 없는 `NoUserProvider`).
  - 확인은 HWAX 포털과 같은 호스트(srcdoc · `sandbox=allow-scripts` · CSP · 같은 JSON-RPC)에 띄워 본다 —
    vitest 는 다리 · 요청 길만 본다.
- **CompCore 시험 규격 폴더(`tests/fixtures/doe/시험규격/`, CompCore 6500479)는 CalculiX 로 끝까지
  풀린다**(`tests/opensolver/test_test_standards.py` 가 대표를 돈다) — 조건 하나를 고칠 때 그것이 깨지면
  시험 규격 하나가 다시 막힌 것이다.
- **프런트엔드에는 포맷터가 없다 — `prettier` 를 돌리지 않는다.** 설정 파일이 없으므로 기본값이
  적용되고, 그러면 저장소의 스타일(홑따옴표 · 세미콜론 없음)이 **파일째 뒤집힌다** — 한 줄 고치려
  다 300줄 diff 를 만든다(2026-10-02 실측). 손으로 주변 코드에 맞춘다. 검사는 `npm run lint`
  (oxlint)뿐이다.
- **폴링 경로를 만들면 `shared/access_log.py` 의 `_SKIP` 에 더한다.** 작업 상태 폴링이
  곧 생긴다 — 안 더하면 접근 로그가 그 한 줄로 가득 찬다.
- **기계가 쓰는 경로는 `scopes.register_write_scope` 로 연다.** 스크립트 · AI 도구가 PAT 로
  붙는다. 안 열면 PAT 로는 못 고친다 — 「모르는 것은 막는다」 가 맞는 기본값이다.

## 프론트

- 스타일은 Tailwind 유틸리티로 컴포넌트에 붙인다. 전역 CSS 클래스를 새로 만들지 않는다.
- API 절대주소를 코드에 넣지 않는다. 항상 상대경로 `/api`.
- **사이드바(`shared/layout/navigation.ts`)가 화면 목록의 정본이다.** 아직 없는 화면은
  `pending` 으로 두면 라우터가 stub 을 만든다. `routes/router.test.tsx` 가 어긋남을 잡는다.
- **역할 판정은 `shared/auth/roles.ts` 한 곳에서.** 표시일 뿐 권한이 아니다 — 권한은 서버가 판정한다.
- **상태의 말과 색은 `StatusBadge` 가 정한다.** 작업 상태(대기 · 모델링 · 솔버 · 추출 · 완료 ·
  실패)도 여기서 정한다 — 화면마다 색을 고르면 같은 「실패」 가 목록과 상세에서 다른 색이 된다.
- **그림은 `shared/charts` 가 그린다.** recharts·plotly 를 화면에서 직접 import 하지 않는다.
  흔한 넷(막대 · 꺾은선 · 영역 · 원)은 `Chart`, 가로축이 **수치**인 줄기 그림은 `Spectrum`,
  무거운 것(히트맵 · 3차원)은 `LazyPlot` 이며 후자는 **쓰는 화면에서만 받는다.**
- **가로축에 무엇을 둘지가 그림의 물음을 정한다.** 모드 번호를 축에 두면 막대는 늘 단조 증가하는
  계단이고 그 물음에는 표가 더 잘 답한다 — 주파수를 축에 둬야 「어느 대역에 무엇이 있나」 를
  묻는 그림이 된다(`Spectrum`). 새 그림을 붙일 때 먼저 물음을 적어 본다.
- **3D 뷰어가 생기면 `shared/viewer` 에 두고 `lazy()` 로 받는다.** three · vtk.js 한 덩어리가
  수백 KB 다 — 결과를 안 보는 화면까지 매번 받을 이유가 없다(AutoJigGenerator 와 같은 규칙).
- **빈 목록은 이유를 말한다**(`EmptyState`). **되돌릴 수 없는 일은 무엇이 사라지는지 적는다**
  (`ConfirmDialog`). **`window.prompt` 를 쓰지 않는다.**
- **고를 것이 스물을 넘으면 `<Select>` 를 쓰지 않는다**(`SearchablePicker`).
- **목록에는 쪽 넘기기를 붙인다**(`Pagination`). 서버가 상한을 강제하므로 없으면 50건이
  넘는 순간 나머지를 볼 방법이 없다.
- **본문은 오류 경계 안에 있다**(`ErrorBoundary`, AppShell 이 두른다). 사이드바까지 감싸지
  않는 이유는 나갈 길은 살아 있어야 해서다.
- 내려받기는 `downloadFile` 로 — access 토큰이 메모리에만 있어서 `<a href>` 에는 안 실린다.
- **공통 틀의 타입(`shared/api/types.ts`)도 생성 타입의 별칭이다.** 이름만 화면이 쓰던 그대로
  두었다 — 새 타입을 거기 손으로 적지 않는다.

## 스크립트와 배포

배포는 리눅스 · Apptainer 단일 이미지다([ADR 0004](docs/adr/0004-리눅스-Apptainer-배포.md)).
`deploy/` 는 **산출물이 아니라 정본**이다 — `.gitignore` 로 덮지 않는다.

- 셸 스크립트는 `#!/usr/bin/env bash` + `set -euo pipefail` 로 시작한다.
- **실행 비트를 지킨다.** Windows 쪽(`\\wsl.localhost\...`)에서 고치면 모드가 644 로 떨어지고,
  **다음 배포에서** `Permission denied` 로 죽는다. `tests/architecture/test_deploy.py` 가 검사한다.
- **줄바꿈은 `.gitattributes` 가 정한다.** CRLF 셸 스크립트는 리눅스에서
  `bad interpreter: /usr/bin/env bash^M` 로 죽는데 눈으로 보면 멀쩡하다. 같은 시험이 검사한다.
- **릴리스는 태그에서 나온다**(`.github/workflows/release.yml`). 검증(`ci.yml`)을 통과해야 게시된다.
- **판마다 업데이트 안내를 싣는다** — `backend/seeds/notices/<태그 커밋 날짜>-v<판>.md` 하나를 **버전 커밋에
  함께** 넣는다(2026-11-28, CompCore · MatNexus 와 같은 길). 배포가 마이그레이션 뒤 공지 **초안**으로 넣고
  (`scripts/import_notices.py`, `deploy.sh` 의 `run_notices` — 실패해도 배포는 계속), 시스템 관리자가 공지
  화면에서 읽고 발행한다(배포 안내는 그 판의 날짜에 선다 — 일괄 발행은 배포 안내 초안만, 손 글 초안은 하나씩). 첫 줄은 `# vX.Y.Z 업데이트 — <요약>`, 본문은
  「■ 새로 생긴 것 · ■ 바뀐 것 · ■ 확인해 주십시오」 머리와 「- 」 목록, 화면에 보이는 말로(해시 · 시험 · CI ·
  파일 경로 같은 안쪽 말은 뺀다 — `**굵게**` · `` `코드` `` 만 화면이 그린다). 운영 메모(갱신 순서 · 다시 돌릴
  작업 · 앞 판과 달라진 동작)는 「확인해 주십시오」 에 넣는다. 같은 키는 두 번 안 들어오고(`notice_seed_keys`),
  지운 초안도 되살아나지 않는다. CI 에서 게시되지 못한 태그는 이은 패치의 글에 합친다. `test_notice_seeds.py`
  가 지금 판(`pyproject.toml`)의 안내가 있는지 본다.
- **번들에 담기는 것은 `build_bundle.sh` 가 정본이다.** `README_OPERATOR.md` 가 번들 안에서
  시키는 명령은 번들 안에 있어야 한다.
- **문서 · 안내 문구에서 env 는 `sudo` 뒤에 쓴다** — `sudo X=… ./deploy.sh`. `X=… sudo ./deploy.sh` 는
  우분투 기본 sudo(`env_reset`)가 값을 **조용히 버려** 그 명령이 아무 일도 안 한 것이 된다(24.04 운영
  서버에서 확인, 2026-10-05).
- **배포 자산에 제품 이름을 박지 않는다.** 번들은 `branding.py` 의 기본값만 `BUILD_INFO` 에
  들고, 실제 이름 · 포트 · 확장은 설치가 `deploy.sh` 에 env 로 준다.
- **`apptainer exec` 는 `/opt/app/backend` 로 옮긴 뒤 띄운다**(`sh -c 'cd /opt/app/backend && exec …'`).
  `run` 과 달리 이미지의 %runscript 를 거치지 않아 호스트의 작업 폴더에서 시작하고, 그러면
  `python -m app.…` 이 `app` 을 못 찾는다 — v0.5.0 첫 운영 설치에서 워커가 10초마다 다시 떴다.
  `test_deploy.py` 가 유닛 템플릿과 `in_container` 를 검사한다.
- **배포가 env 로 받는 값은 `instance_save` 로 기억하고 `instance_conf_get` 으로 되읽는다**
  (env > `/etc/platform-instances/<slug>.conf` > 기본값). 유닛을 그리는 값(`DOE_ROOT_HOST_DIR` ·
  `ANSYS_HOST_DIR` · `WORKER_COUNT` 등)을 기억하지 않으면 그것을 빠뜨린 `update` 가 bind 를
  **조용히** 뺀다(v0.4.0 까지 실제로 그랬다). 새 값을 더하면 두 곳을 함께 고치고, 그 값이 `.env` 의
  경로와 짝이면 `sync_env_paths` 에도 둔다. `test_deploy.py` 의 「기억한다」 시험이 지킨다.
- `deploy.sh` 에는 MCP 서버 · 동기화 타이머 자리가 남아 있다 — 번들에 `mcp_server/` 나
  `sync.*.template` 이 없으면 **건너뛴다.** 나중에 AI 가 해석을 거는 MCP 서버를 두게 되면
  그 자리를 그대로 쓴다(StandardPlatform 의 `mcp_server/` 가 본보기).
- **해석 조정값은 서버 화면에서 고친다 — 재시작 없이, 결과를 바꾸는 값은 작업을 만들 때 고정**
  (`app/modules/server/runtime.py` 의 `KNOBS`, `runtime_settings` 표, 2026-11-25). 읽는 순서는 서버 설정 →
  환경 · `.env` → 기본값. 결과를 바꾸는 값(`frozen` — 본딩 · 선형 솔버 · 허용오차 · 스레드 · STE 잡 메모리 가정)은
  `create` 가 작업의 `run_settings` 에 적는다: 다시 돌리기는 같은 행이라 그대로, 메시 점검 · 모드 바꿔 다시
  돌리기는 원래 작업의 것, DOE 가져오기는 한 번 잰 것을 모든 점에. STE 연결(주소 · 앱 · 폴링)은 단계 시작 때
  지금 값. 기계마다 다른 자리(`CCX_BIN` · `GMSH_BIN` · `OPENSOLVER_LD_PATH`)와 STE 비밀은 화면에 두지 않는다
  (`machine_env` · `ste_env`, `.env`).
- **코어는 설정을 모르고 환경 변수만 읽는다** — 넘기는 길은 셋: 작업의 단계 설정(`services.stage_env` →
  `StageContext.env`, **프로세스 환경을 이긴다** — 워커 하나의 환경이 같은 작업을 다르게 풀면 안 된다), 기계 자리
  (`machine_env` → 실행기 `extra_env`, 프로세스 환경이 이긴다), STE 비밀(`ste_env` — STE 로 푸는 솔브 단계에만).
  워커의 도구 점검도 같은 환경으로 본다. 코어가 새 이름을 읽기 시작하면 셋 중 하나에 더한다 — 구조 시험
  (「코어가 읽는 환경 이름은…」)이 빠진 것을 잡는다.
- `.env` 는 **BOM 없이** 저장한다. BOM 이 붙으면 **첫 줄 키만 조용히 무시된다.**
- **`.env` 를 이미지에 굽지 않는다.** bind-mount 로 넣는다.
- **이미지 루트는 읽기 전용이다.** 앱이 쓰는 곳은 `/data/filestore` 와 `/data/logs` 뿐이다.
  해석 작업 폴더(`.mechdb` · `.dat` · `.rst` · 추출 결과)도 `settings.filestore_dir` 아래에 둔다 —
  이미지 안 절대경로를 잡으면 `[Errno 30] Read-only file system` 이 나는데 **그 메시지는
  무엇을 고쳐야 하는지 말해 주지 않는다.**
- **Ansys 는 이미지에 넣지 않는다.** 모델링 워커는 호스트(또는 공유 파일시스템)의
  `/ansys_inc` 를 bind 해서 쓴다([로드맵](docs/로드맵.md)). 이미지에 구우면 수십 GB 가 되고
  버전을 올릴 때마다 다시 굽는다.
- **`pkill -f` 는 자기 명령줄에도 걸린다.** `pkill -f '[u]vicorn'` 처럼 패턴을 비껴 쓴다.

## 해석 작업

- **DB 가 큐다.** `queued` 행을 워커(`python -m app.worker`)가 `FOR UPDATE SKIP LOCKED` 로 집어
  간다. 큐 서버를 두지 않는 이유는 설치 · 백업 · 장애 지점이 하나 더 생기기 때문이다.
  **워커 수 = Mechanical 라이선스 수**(1.5단계부터). 개발은 `run.py` 가 하나를 자식으로 띄우고,
  `JOBS_INLINE=1` 이면 요청 안에서 돈다 — **두 길이 같은 `services.execute` 를 지난다.**
- **단계를 어디서 돌리는지는 실행기가 정한다**(`app/core/executors`, `SIMULATION_EXECUTOR`).
  셋이다: `fake`(시험 · CI — 모양만 맞는 산출물) · `local`(이 기계의 파이썬) ·
  `windows-bridge`(WSL 의 워커가 Windows 파이썬을 부른다 — 개발 PC 의 Ansys 가 거기 있다.
  [계획서 3.1](docs/해석-연동-계획.md)). **실행기는 워커가 기동할 때 한 번 고른다** — 작업을
  집고 나서 죽으면 사람은 설정 오타를 작업 실패로 읽는다.
- **단계는 자식 프로세스에서 돈다**(`app/core/run.py`). 임베디드 Mechanical 은 프로세스당
  하나고 그 프로세스의 .NET 런타임을 붙들기 때문이다 — 워커 안에서 직접 띄우면 작업 하나의
  상태가 다음으로 새고, Mechanical 이 죽을 때 워커가 함께 죽는다. 주고받는 것은 **파일 하나**
  (`.stage-<단계>.json`)다: 자식은 다른 OS 의 다른 파이썬일 수 있고 stdout 은 Ansys 가 제 로그로
  채운다. **부모는 종료 코드가 아니라 그 파일을 믿는다.**
- **Ansys 가 필요한 시험은 표시를 단다**(`@pytest.mark.ansys`, `tests/ansys/`). 기본 실행에서
  빠진다 — 없는 것을 이유로 빨간 줄이 서면 사람은 곧 전체 결과를 안 읽는다. 돌리려면
  `ANSYS_TEST_EXECUTOR=windows-bridge ANSYS_TEST_PYTHON=… ANSYS_TEST_WORK_DIR=… .venv/bin/python -m pytest -m
  ansys` — `SIMULATION_EXECUTOR` 이 아니다(`tests/conftest.py` 가 `fake` 로 못 박는다, `tests/ansys/test_pipeline.py`
  머리말). 작업 폴더는 Windows 디스크로 — UNC(`\\wsl.localhost`)에서 풀면 MAPDL 이 네 배 느리다.
- **워커의 파이썬 의존성은 `requirements-worker.txt` 다.** API 이미지에 PyMechanical · DPF 를
  넣지 않는다 — 수백 MB 가 늘고, Ansys 없는 기계(프론트 개발 · CI)에서 설치가 실패한다.
  **다물체(Exudyn)는 `requirements-multibody.txt` 다** — 이미지에는 들어 있고(`apptainer.def`), 개발 venv
  에는 손으로 깐다. 워커는 단계 자식의 파이썬으로 import 해 판을 재고(`toolcheck.exudyn_version`), 그 판이
  `exudyn_adapter.PINNED` 와 **같을 때만** `exudyn` 을 집는다 — 다른 판이 푼 수는 판정을 안 지났다. 운영은
  CalculiX 워커가 다물체도 집는다(`SIMULATION_SOLVERS=calculix,exudyn`, `deploy/README_OPERATOR.md`).
- **실패는 코드로 적는다**(`app/core/stages.py` 의 `FailureCode`). 메시지로만 남기면 워커마다
  다른 문장이 되고, 그때 「라이선스로 몇 건 실패했나」 를 셀 수 없다. **코드를 더하면 화면의
  이름표도 더한다** — `tests/architecture/test_simulation_labels.py` 가 빠진 것을 잡는다.
- **결과 숫자는 유효숫자로 남긴다**(`core/numbers.py` 의 `significant`, 6자리). `round(x, 4)`
  같은 소수 자리 자르기는 단위 · 크기에 따라 값을 0 으로 만든다 — kg 으로 적은 0.029 g 이 0 이
  됐다(2026-10-23 운영). 화면도 질량 · 변위 · 응력처럼 크기가 몇 자리씩 바뀌는 값은 `toFixed`
  로 적지 않는다(`format.ts` 의 `shownValue` · `shownMass`).
- **작업 폴더는 `WORK_DIR` 아래고 DB 에는 상대 경로만 둔다.** 절대경로를 넣으면 서버를 옮기는
  날 전부 틀린 값이 된다(첨부와 같은 규칙).
- **결과는 사람이 지울 때만 지운다**(`DELETE /simulations/{id}` · `/studies/{id}`). 행은
  `deleted_at` 만 채우고 작업 폴더를 지운다 — **폴더는 커밋한 뒤에** 지운다(먼저 지우고 커밋이
  실패하면 행은 살아 있는데 파일이 없다). **도는 작업은 지우지 않는다**(SIMULATIONS-0035) — 워커가
  쓰는 폴더를 지우게 된다. 행을 잠그고 다시 읽은 상태로 판정한다(대기 중이던 것을 워커가 막 집었을
  수 있다). 메시 수렴 수준 · 실측 · 설계점의 앞선 시도도 함께 내린다.
  중간 파일(`.mechdb` · `.rst` · 솔버 scratch)은 사람이 누르면 지운다(`core/cleanup.py`) —
  그때 **그 파일의 행도 함께 지운다.** 「DB 에는 있는데 파일이 없는」 상태는 내려받기에서 403 으로
  나타나고, 그것은 백업이 잘못된 것과 구별되지 않는다.
- **서버의 파일을 읽는 기능에는 뿌리를 둔다.** 새 해석 작업의 CAD 폴더 탐색은 `DOE_ROOTS` 아래만 본다
  (데이터 소스 폴더와 같은 규칙) — 경로를 글자로 받으면 그 칸이 서버의 모든 폴더를 여는 문이
  된다. 뿌리 안인지는 **`resolve()` 로 푼 다음에** 견준다. `..` 과 심볼릭 링크는 풀기 전에는
  안 보인다.
- **설계점을 견줄 때 모드를 순번으로 잇지 않는다.** 치수가 바뀌면 모드 순서가 뒤바뀐다
  (mode crossing — 실측: 2차와 4차가 자리를 바꿨다). 모드를 잇는 정본은 주파수가 아니라
  **형상**이고, 그 열쇠가 `result.json` 의 `signature` 다(`core/modes`). **못 이으면 잇지
  않는다** — 억지로 이은 선은 없는 그림보다 나쁘다.
- **`result.json` 이 결과의 정본이다.** 모드 목록 · 단위계 · 참여계수를 표로 옮겨 담지 않는다 —
  두 벌이 되면 언젠가 갈리고, **갈린 쪽을 화면이 그린다.** DB 에는 요약 몇 칸만 둔다(목록에서
  거르고 정렬하는 데 필요한 것). 화면은 `GET /simulations/{id}/result` 로 파일을 읽는다.
- **화면은 CAD 점 파일을 따로 해석하지 않는다** — 올리는 즉시 서버가 읽는다
  (`POST /simulations/conditions/preview` · DOE 는 `doe/preview?recipe=`). 작업을 거는 길과 같은
  코드라, 화면에 보인 조건 줄(반영 · 넘김 · 막음)이 실제로 걸리는 것이다. 브라우저가 따로 읽던
  때에는 물성 칸이 늘 쓰이는 것처럼 보였다(실제로는 CAD 물성이 이겼다).
- **물성은 CompCore 가 파트마다 정한다** — 화면에는 물성 칸이 없다(새 작업 · DOE 둘 다). 한 벌을
  STEP 의 모든 파트에 붙이는 것은 조립품에서 뜻이 없고 결과가 CompCore 의 정의로 거슬러 올라가지
  않아서 없앴다. 그래서 **점 파일이 있어야 실행한다** — 화면은 「파트 → 재료」 표를 보이고, 스펙에
  `material` 을 싣지 않는다(서버 스펙에는 시험 · 스크립트용 선택 칸으로 남아 있다). 파트에 붙는 규칙은
  `app/core/materials.py` 의 `assigned` 하나다 — Ansys · CalculiX 모델링과 미리보기 · 작업
  만들기가 같은 것을 부른다. **재료가 빠진 파트**는 사람이 준 한 벌로 메우지 않고 작업을 만들 때
  거절한다(DOE 는 그 점만 까닭을 달아 건너뛴다). 결과의 `material` 은 스펙이 아니라 모델링이
  `boundary.json` 에 남긴 **실제로 붙인 이름**이다(`app/core/boundary.py`).
- **파트 이름은 받은 그대로 견준다 — 앞뒤 공백도 이름이다.** CompCore v0.30.0 부터 바디 이름이 STEP
  그대로다(공백 · 점 · 괄호 · 작은따옴표, 예: `볼트 M6 (A'급)`). 앞뒤 공백은 다음 버전부터 지우지만
  저장된 이름은 그대로 남고, 다섯 자리(`bodies[].name` · `materials[].apply_to` · `body_settings[].name` ·
  `midsurface.bodies[].name` · 면 지문의 `body`)에 **같은 글자로** 나간다. 한쪽만 `strip()` 하면 쉘 파트 ·
  뺀 파트 · 파트의 면을 못 찾는다(2026-11-18, 고치기 전 실측). `strip()` 은 「비었나」 를 볼 때만 쓴다.
  이름은 솔버의 세트 · 파일 이름에 넣지 않는다 — CalculiX 덱의 이름은 번호로 만들고(`E{n}` · `M{n}` ·
  `BOND{n}`), Mechanical 객체에는 그룹 · 하중 · 접촉 이름만 붙는다.
- **파트별 설정(`body_settings`)은 파트를 메시 전에 안다** — 강체 · 해석 제외 · 파트 메시는 바디 짝짓기
  (`bodies.place_settings`, 부피 · 무게중심)로 해석 쪽 바디에 붙는다. Ansys 는 형상을 읽은 직후에 걸고(캐시
  열쇠에 설정이 들어간다), CalculiX 는 gmsh 에게 형상만 읽혀(`-0`) 부피를 재고(`mesh.probe_volumes`) 짝지은
  뒤 메시한다 — **뺄 파트가 메시가 안 나오는 부품일 때가 많기 때문이다.** Mechanical 은 강체 질량을
  Engineering Data 로 계산하므로 물성 조각에서 `MASS21` 실상수를 밀도 비만큼 고친다(`_rigid_mass`). 강체
  면의 고정 지지는 Ansys 에서 원격 변위로 건다(고정 지지는 `UnderDefined`), 강체는 접촉의 대상면이어야 한다.
  **쉘**은 중간면(`input_mid.step`, CAD 의 `pNNNN_mid.step`)과 `midsurface.bodies[]` 의 두께로 푼다 — 쉘
  파트의 영역은 지문의 `mid` 로 짝짓고(`conditions.shell_view`, 앞뒤가 없어 법선은 양쪽을 받는다), 압력은
  원래 겉면의 바깥 법선(`outer_normal`)으로 미는 쪽을 정한다. CalculiX 는 쉘을 두께 방향으로 펼쳐 풀므로
  `OUTPUT=3D` 로 내고 읽을 때 원래 쉘 절점으로 접는다(`frd.fold_shells` — `2D` 는 응력이 중간면 값이라
  굽힘이 빠진다). 중간면이 없거나 CompCore 가 못 만들었으면 `refused` 다 — 솔리드로 풀지 않는다.
  **쉘의 두께 쪽 면은 중간면의 모서리다**(`mid[].edge` — 중점 · 길이로 짝짓는다, 2026-12-25) — 고정 지지 ·
  변위 · 힘만 받고(`conditions.EDGE_CONSTRAINTS` · `EDGE_LOADS`), 고정 지지는 회전까지 묶는다(이동만 묶으면
  경첩이라 큰 변위로 말없이 풀린다). 메시 힌트는 「국부 메시」(「전체」 · 면 · 엣지)이고
  바디 그룹에 건 옛 힌트는 파트 메시로 옮겨 읽는다(`conditions._legacy_body_hint`).
- **작업을 만드는 창은 하나다 — 설계 하나든 DOE 든 「새 해석 작업」** (`NewSimulationDialog.tsx`, 옛
  「DOE 가져오기」 를 합쳤다 — 다른 것이 고르는 점의 수뿐이었다). 기본은 CAD 폴더에서 고르기 — 짝이 맞아야
  하는 파일(STEP · 점 파일 · 중간면)을 사람이 따로 고르게 하지 않는다. 체크는 실행할 점, 행은 볼 점이고,
  작업은 한 길(`doe/import` 의 `numbers`)로 만든다. 탐색기(`FolderBrowser.tsx`)는 CAD 폴더에 **들어가지
  않고 고른다**. 설계 하나(`study.json` 의 `factors: []`)로 만든 작업은 출처가 `design` 이라 스터디가
  아니다. 업로드는 공용 폴더에 없는 파일용이다.
- **작업 창의 칸과 스펙은 한 곳에서** — `SpecFields.tsx`(해석 종류 · 메시 · 조화) · `SolverSelect.tsx` ·
  `spec.ts`(`buildSpec`). 창이 둘이던 때 DOE 창은 재료 이름만 받고 영률 · 밀도를 강으로 못 박아 보냈다.
- **결과에서 견줄 값은 `app/core/values.py` 가 꺼낸다** — 스터디 비교 · CSV · 메시 수렴 · 실측
  맞추기가 같은 값을 **mm · MPa · N · Hz 로 맞춰** 본다. Ansys 는 DPF 가 읽은 계 그대로(SI 면 m ·
  Pa), CalculiX 는 늘 mm · MPa 다 — 견주는 자리마다 단위를 맞추면 언젠가 하나가 안 맞고, 그때
  1000배 차이가 숫자로만 보인다.
- **사용자에게 로컬 파일을 내려받거나 올리게 하지 않는다** — 회사 PC 는 로컬에 저장한 파일에 DRM 이
  걸려 다른 프로그램에서 안 열린다(2026-10-05). 표는 **화면에 두고 엑셀과는 클립보드로**(`shared/lib/
  clipboard.ts` 의 `copyText` · `parseGrid` — 엑셀이 복사하는 모양은 탭으로 가른 줄) 주고받는다.
  실측 표가 그 꼴이다(`MeasurementEntry` — 표를 JSON 으로 보낸다).
- **실측은 측정점 이름으로 잇고 읽을 때 견준다**([ADR 0007](docs/adr/0007-실측은-측정점-이름으로-잇고-읽을-때-견준다.md)).
  견준 값을 저장하지 않는다 — 결과가 다시 돌면 옛 결과와 견준 수가 남는다. 실측 공진과 모드를
  억지로 짝짓지 않는다(센서 자리에서 안 움직이는 모드는 후보에서 뺀다).
- **메시 수렴은 작업 묶음이다**([ADR 0006](docs/adr/0006-메시-수렴은-작업-묶음으로.md)) — 크기마다
  작업 하나(`source_kind = "mesh_check"`). 판정(GCI)은 읽을 때 한다.
- **HWAX 포털의 네 창구는 세 플랫폼이 같은 계약이다**([ADR 0009](docs/adr/0009-HWAX-포털에-붙이기.md)) —
  `portal-callback` · `sso` · `sso/verify` · `sso/revoke`. `auth/portal.py` · `auth/delegation.py` 와 그 시험은
  Standard Platform 에서 옮긴 것이라 **이름까지 그쪽과 맞춰 둔다** — 그쪽이 고치면 diff 하나로 따라간다.
  다른 것은 ADR 0009 의 「우리 쪽에서 다른 것」 에 적는다.
- **솔버를 띄우는 자식은 그룹째 멈춘다**([ADR 0012](docs/adr/0012-해석-워커는-한-묶음으로-자원을-나눠-쓴다.md)) —
  단계 실행기는 새 세션으로 띄우고 취소 · 시간 초과는 프로세스 그룹에 보낸다. 자식만 멈추면 그것이 띄운
  gmsh · ccx 가 고아로 남아 메모리를 먹는다(운영에서 겪었다). 워커는 `<slug>-workers.slice` 안에서 돈다.
- **해석 워커는 멈출 때 도는 작업을 다시 대기로 돌린다**([ADR 0016](docs/adr/0016-해석-워커는-멈출-때-도는-작업을-다시-대기로-돌린다.md)) —
  유닛은 `KillMode=mixed`(TERM 은 워커 본체에만 — 기본값이면 솔버까지 받아 해석이 실패한다), 워커는 TERM 이면
  단계를 그룹째 멈추고 `queued` 로(시도로 세지 않는다). **단계 동안 작업 세션은 트랜잭션을 쥐지 않는다** —
  취소 확인은 짧게 따로 연 세션으로(`services._poll_stop`). 갱신은 도는 해석을 먼저 묻는다(`UPDATE_RUNNING`).
- **다물체는 Exudyn 으로 풀고 Mechanical 로 대조한다**([ADR 0017](docs/adr/0017-다물체는-Exudyn-으로-풀고-Mechanical-로-대조한다.md))
  — 레시피 `multibody` · 솔버 `exudyn`(`==1.14.6`, 올리는 것은 세 픽스처 판정을 다시 지난 판만) · 수치 감쇠
  ρ∞ = 0.8 코드 상수. 조건은 `app/core/multibody/read.py` 가 읽고(구조 조건 읽기와 섞지 않는다), Exudyn 은 계약
  전부를 받는다(M-4a — 조인트 다섯 · 구동 여섯 · 스프링 · 부싱 · 바디 외력 · 외부 토크 · 처음 속도). 모르는 칸 ·
  종류, 파트가 없거나 조인트도 힘 요소도 없는 기구, 0 s 에 0 이 아닌 자리 구동은 까닭과 함께 막는다. **받는
  종류는 솔버마다다** — `read.py` 의 `GROUPS`(exudyn) · `ANSYS_GROUPS`(Mechanical 대조 — M-4c 부터 둘이 같다),
  `SOLVERS` 가 잇고 `beyond` 가 그 솔버가 못 받는 줄을 낸다(Mechanical 대조는 종류와 따로 action 이 바닥인
  부싱도 — `GROUND_BASE_ONLY`. 조인트는 입력 파일에서 두 절점을 바꿔 받는다, `ansys_map.patch`). 덱은 판 2(`simengbay.mechanism/2`). **미리 보기는
  그 종류로 편다** — 모달로 펴면 조인트가 사라진 「구속 없는 강체」 로 보인다(`services._preview_recipe`). 결과의 틀 · 시각은
  CompCore ADR 0014 의 12. **네 단계**: 모델링이 점 파일을 솔버 중립 덱 `mechanism.json`(SI)으로 펴고 Exudyn
  으로 한 번 조립해 자유도 · 중복 구속을 요약에 적는다 → 솔브가 `histories.npz` 를 남긴다 → 추출이 `result.json`
  과 점검(자유도 · 중복 구속 · 걸음 · 일률 균형 — 1 % 넘으면 경고 · 구속 잔차 — 넘으면 `mechanism_invalid`)을
  낸다. **점 파일의 좌표계 축은 여섯 자리라 정규 직교가 아니다**(30° 가 0.866025 · 0.5) — 틀끼리의 각을 잴 때는
  가장 가까운 회전으로 고쳐 잰다(`checks._rotation`, 안 그러면 붙어 있는 고정이 0.00118 rad, M-4c). **Exudyn 은 어댑터 한 파일(`multibody/exudyn_adapter.py`)에서만, 함수 안에서 부른다**
  (`test_boundaries`) — 덱 · 이력 · 점검 · 추출은 솔버 중립이라 Mechanical 대조가 같은 덱을 읽는다. **Mechanical
  대조**(솔버 `ansys`, M-5)는 `multibody/ansys_adapter.py`(Ansys 를 부르는 쪽)와 `ansys_map.py`(대응 셈 — Ansys
  없이 단위 시험)다: 같은 덱으로 강체 · 조인트를 짓고, 입력 파일의 질량 · 관성을 점 파일 값으로 고치고, 같은 ρ∞ 의
  HHT-α(α_m = 0)로 풀어 POST26 CSV 를 같은 꼴의 이력으로 옮긴다. 중복 구속은 풀어 짓고(`releases` — 결과의
  `checks.released`), MAPDL 이 풀지 않는 0 s 의 반력 · 구동 토크 · 가속도는 모름(null)이다. 고정은 모두 묶은
  General(Mechanical 의 Fixed 는 반력 요소가 없다), 바디 하중은 Remote Force · Moment(따라 돌지 않는다 —
  M-4b 실측)로 짓는다. 미끄럼 구동은 Joint Load(미끄럼 조인트는 Mechanical 의 X, 원통은 DOF 를 고른다 — 구동 힘
  −SMISC 1 · −SMISC 3), 스프링은 COMBIN14(예하중은 자유 길이 L0 + P/k, 강성이 없으면 힘 −P), 부싱은 다 푼
  General + TB,JOIN(회전 칸은 도 당), 처음 속도는 **우리가 투영한 값을 질량 절점의 `ic` 로** 넣는다(Mechanical 에는
  투영이 없다 — M-4c 실측). 정속으로 도는 기구는 HHT-α 때문에 α_f Δt ω³ Σ m r² 의 구동 토크를 진다. 단계
  자식은 `OPENBLAS_NUM_THREADS=1` 이고 **같은 덱이면 바이트까지 같은 결과**다. windows-bridge 도 Exudyn 은 이
  기계의 파이썬으로 푼다(`_here`). 판정 시험은 `tests/multibody/`(`-m multibody`) — 진자 주기 · 슬라이더 크랭크 ·
  회전축, 나머지 칸 열 개(`test_mechanism_items.py` — CompCore 픽스처 ④ ~ ⑬)를 손 계산과 1 % 로 견주고, 음성
  대조(ρ∞ = 1 · 관성 곱을 뒤집은 덱 · 어댑터의 고침 하나씩 끈 풀이 `exudyn_adapter.UNDO`)가 그 문턱을 넘는 것까지
  본다. **미끄럼 · 원통 조인트의 반력 모멘트는 action 쪽 조인트 점 둘레**다(CompCore ADR 0014 의 12) — Exudyn 은
  base 쪽 점에서 재므로 어댑터가 옮기고(`_to_contract`), MPC184 는 그 점에서 재므로 Mechanical 쪽은 그대로 읽는다.
- **다물체의 능력표 · 견줄 값은 기구 읽기 · 결과 파일에서 끌어온다**(ADR 0017 M-3) — 능력표의 `multibody` 장은
  `multibody.read` 의 `GROUPS` · `FIELDS` 를 그대로 싣고, 어느 솔버의 장에 싣나는 `capabilities.MULTIBODY_SOLVERS`
  (솔버 → 다섯 묶음 — `read.SOLVERS` 와 같다) 한 줄이 정한다. 견줄 값(`core/values.py`)은 이력마다 한 수다 —
  반력 · 운동은 크기의 시간 최대, 구동은 최대 · RMS(회전 구동은 토크 `driver_torque_nmm`, 미끄럼 구동은 힘
  `driver_force_n` — 이력의 `quantity`). 정해지지 않은 성분(`undetermined`)은 빼고 재고, 가리지 못했으면(목록이 없는데
  중복 구속이 있거나 모름) 그 조인트를 비운다. 값이 없는 시각(`null`)은 건너뛴다. **같은 규칙이 결과 화면에 한 벌
  더 있다**(`frontend/src/modules/simulations/multibody.ts` — 그림의 「크기 최대」) — 한쪽을 고치면 다른 쪽도.
- **해석 큐는 사람마다 번갈아 집는다**([ADR 0011](docs/adr/0011-해석-작업은-사람마다-번갈아-집는다.md)) —
  `claim_next` 의 순서(같은 솔버 안에서 도는 작업이 적은 사람 → 오래 못 받은 사람 → 먼저 건 것)를
  `created_at` 하나로 되돌리지 않는다. 대기 중인 작업의 줄(`SimulationOut.queue`)도 같은 규칙으로 센다.
- **자동 파이프라인은 `autopipe` 가 `simulations` 를 부른다**([ADR 0018](docs/adr/0018-자동-파이프라인-연결.md))
  — 반대 방향은 없다(작업이 끝 상태가 되는 자리에서 autopipe 를 부르지 않는다 — 게시는 데이터 워커의 차례
  `finish_runs` 와 가져오기 작업의 끝에서). 확인 · 가져오기 · 분석은 사람이 쓰는 함수 그대로다(`plan_doe` 는
  `import_doe` 와 같은 `_doe_targets` 를 지난다, 결과의 숫자는 `study_analyze` 와 같은 `analyze`) — 한쪽만 고치면
  「확인에서는 된다던 점이 빠지고」 화면과 자동 결과가 갈린다. **읽기 셋(`auto_check` · `auto_status` ·
  `auto_result`)은 아무것도 쓰지 않는다**(계약 — 시험이 SQL 문장 · 줄 수 · 파일을 견준다). 관리 화면의
  「자동 실행」 · 「이 과제로 확인」 은 같은 셈(`_state_of`) · 같은 판단(`_examine`)을 지난다 — 화면용으로 한 벌 더
  두지 않는다. **엔진에 끝 상태를 답한 실행의 셈은 바꾸지 않는다** — 자동 작업은 그 자리에서 다시 실행하지
  않고(SIMULATIONS-0049), 작업을 새로 만드는 길은 `source_meta.auto_run` 을 옮기지 않는다(ADR 0018 의 13).
  바뀔 수 있는 결정은 `autopipe/policy.py` 한 곳, 설치마다 다른 값은 `AUTOPIPE_*`. 서비스 계정
  (`AUTOPIPE_SERVICE_EMAIL`)의 토큰은 어느 것이든 `autopipe:read` · `autopipe:submit` 만 받고(`delegation.clamped`)
  세션은 막힌다(AUTH-109) — 새 창구를 그 계정에 열려면 이 둘 아래에 둔다. STE 로 푸는 profile 은 그 계정에도 STE
  사용 허용이 있어야 한다(ADR 0019 — `auto_check` 가 작업을 걸 때와 같은 판정 `ste_refusal` 로 `permission` /
  `solve_on` 을 말한다).
- **MCP 에 규칙을 두지 않는다**([ADR 0010](docs/adr/0010-해석용-MCP.md)) — 권한 · 범위 · 검증은 백엔드가
  하고 MCP 는 사용자의 토큰을 넘길 뿐이다. 해석 종류 · 칸은 `recipes` 스키마, 결과는
  `/simulations/{id}/values`(서버가 단위를 맞춘다) — 레시피를 더해도 `mcp_server/` 는 그대로여야 한다.
  도구를 더하거나 이름을 바꾸면 안내문 · `guide/GUIDE.md` · 위험 도구 목록(요청서 7절)이 같이 — 시험이
  견준다. `mcp` 는 백엔드 venv 에 깔지 않는다(`mcp_server/venv`).
- **MCP 도구 인자는 주소를 바꾸지 못한다**(v0.40.1, Standard Platform ADR 0102 §5 와 같은 규칙). 도구는
  `@tool(...)` 로 붙이고(`@mcp.tool` 을 바로 쓰지 않는다 — 막힌 요청을 보통 오류로 돌리는 자리다), 인자는
  경로에 `_seg(…)` 로 넣고, 쿼리는 `params=` 로 준다. 모든 요청은 `_GuardedClient` 를 지나 `..` · `#` ·
  `?` · `\` · `%2f` 꼴을 보내기 전에 막는다 — 고치기 전에는 `job_publish("<id>/cancel#")` 가 위험 도구
  `job_cancel` 을 불렀다(게이트웨이는 도구 **이름**으로 막는다).
- **온톨로지 도구(`mcp_server/ontology.py`)는 손으로 고치지 않는다** — `mcp_server/port_from_sp.py` 가 SP 의 판
  (`python3 mcp_server/port_from_sp.py ../StandardPlatform <판>`, 지금 v0.4.111 `f530538`)에서 그 파일 · 안내서의 표시
  사이 · 시험 셋(`mcp_server/tests/test_ontology_sp.py`, `backend/tests/api/test_mcp_ontology*.py`)을 다시 만든다.
  생성기는 끝에서 그 생성물에 ruff(`check --fix` · `format`)를 스스로 돌린다 — `backend/.venv/bin/ruff`, 없으면 PATH 의
  `ruff`(둘 다 없으면 돌릴 명령을 말하고 멈춘다). 그래야 CI 의 ruff 를 지나고 다시 만들어도 바이트까지 같다.
  SP 판을 바꿀 때는 백엔드도 같은 판이어야 한다. 그 판 뒤의 SP 고침 가운데 백엔드도 받은 것은 생성기의
  「SP 판 뒤의 고침」 바꿔 쓰기로 싣는다(SP ADR 0123 B6 · G12 — `object_update` 의 `clear` · 별칭, 시험은
  `mcp_server/tests/test_ontology_after_sp.py`). 겹치는 이름은 SimEngBay 것이 이긴다 — SP 의 데이터 작업은
  `task_*`, SP 의 서버 상태는 `platform_status`. 위험 도구는 둘을 합쳐 게이트웨이에 요청하고(요청서 7절), MCP 로
  시스템 관리자만 쓰게 좁히는 것(`_admin_only`)은 온톨로지 쪽만이다.
- **워커는 15초마다 신호를 적는다**(`simulation_workers`). 집는 솔버 · 집는 풀 곳 · 깔린 도구는 **워커가
  적은 값이 정본**이다 — 워커마다 `worker-<N>.env` · 이미지가 다르므로 API 프로세스의 설정이나 `PATH`
  는 그 워커의 사실이 아니다. 신호가 2분 끊기면 서버가 「응답 없음」 으로 판정하고 그 워커의 작업을
  곧바로 되살린다(신호를 안 적는 옛 워커는 3시간 규칙).
- **모의 실행기는 세 레시피 모두 진짜와 같은 모양을 낸다**(측정점 · 반력 · 곡선 · 변형률, 요소
  크기에 따라 움직이는 절점 수와 값). 추출기의 열쇠를 바꾸면 `executors/fake.py` 도 같이 바꾼다 —
  어긋나면 fake 로 본 화면과 진짜로 본 화면이 갈린다. 다물체는 덱 · 추출이 진짜 것이고 풀이만
  지어낸다(제자리 이력) — Exudyn 없이 API 시험이 네 단계를 끝까지 밟는다.
- **모드 형상(VTP)의 배열 이름은 두 언어에 걸친 계약이다**(`displacement` · `magnitude`).
  PyVista 가 쓰고 vtk.js 가 읽는데, 한쪽이 바꾸면 화면은 **빈 상자**를 그리고 오류는 안 난다 —
  `frontend/src/shared/viewer/MeshViewer.test.ts` 가 진짜 산출물 한 장으로 그것을 지킨다.

## 검증

고치고 나서 이것을 돌린다.

**마이그레이션을 만들었으면 그 자리에서 개발 DB 에 올린다**(`alembic upgrade head`).
**명령 사슬에 끼워 두지 말 것** — 앞 단계가 실패하면 조용히 안 돈다. **`| tail` 도 같은
함정이다**: 파이프의 종료 코드는 마지막 명령(tail)의 것이라, `mypy | tail -1` 은 mypy 가 죽어도
0 으로 끝난다. CompCore 가 그 길로 깨진 태그를 두 번 올렸다(2026-10-03 — `set -e` 가 못 잡았다).
결과를 요약해 보려면 `set -o pipefail` 을 켜거나, 종료 코드를 따로 보거나, 끝줄의 **글**을 읽는다
(「Success」 · 「passed」) — 줄 수가 아니라.

```bash
cd backend
.venv/bin/ruff format . --config pyproject.toml
.venv/bin/ruff check . --config pyproject.toml
.venv/bin/mypy
.venv/bin/python -m pytest -n 8 -m "not opensolver and not ansys and not multibody"  # 작업자마다 DB(<이름>_gwN_test)
.venv/bin/python -m pytest -m "opensolver and not ansys"            # gmsh · CalculiX — 한 줄로
.venv/bin/python -m pytest -m multibody                             # Exudyn — requirements-multibody.txt
.venv/bin/python -m alembic check
cd ../frontend && npm run build && npm test && npm run lint
```

`alembic check` 가 여기 있는 이유: **시험은 모델로 표를 만들기 때문에** 마이그레이션이
모델과 어긋난 것을 못 잡는다 — 그 어긋남은 배포하고 나서 500 으로 드러난다.

**다물체 판정 시험은 Exudyn 이 없으면 건너뛴다**(`importorskip`) — 개발 venv 에
`pip install -r requirements-multibody.txt` 를 해 두고, 끝줄의 글을 읽는다(「passed」 옆에 「skipped」 가
있으면 안 돈 것이다). CI 는 판을 찍는 import 한 줄을 먼저 둬서 안 깔리면 거기서 빨개진다.

테스트는 개발 `.env` 의 접속 정보에서 `<이름>_test` 를 파생해 쓴다.
**개발 DB 를 건드리는 테스트는 쓰지 않는다.**

**시험이 도는 조건은 그 기계의 `.env` 가 아니라 `tests/conftest.py` 가 정한다.** 실행기도
같다 — 개발 `.env` 에 `SIMULATION_EXECUTOR=windows-bridge` 를 적어 두면(진짜 Ansys 로 돌리려고
그렇게 한다) 시험이 그것을 따라가 **작업 하나에 1분씩 걸리거나 Ansys 없는 기계에서 통째로
빨개진다.** 실측으로 겪었다. 새 설정을 더할 때 「시험이 이걸 따라가면 곤란한가」 를 묻는다.

**시험 DB 는 스위트 하나를 통째로 함께 쓴다.** 필요한 상태를 그 시험이 직접 만든다.
남이 남긴 줄이 있을 수 있다 — 수는 **차이로** 보고(`maintenance_counts`), 「DB 전체에서 하나를
집는」 것(`claim_next`)을 보는 시험은 대기열을 비우고 시작한다(`only_mine_queued`). 한 줄로 돌
때는 차례가 늘 같아 이런 기댐이 안 드러났다 — 작업자 여럿이 시험을 그때그때 나눠 갖자
드러났다(2026-11-29).

**시험은 작업자 여럿으로 돈다**(pytest-xdist, `-n 8`). SP 의 시험을 들인 뒤(ADR 0015) 시험이
2,950 개를 넘고, 시험마다 정리하지 않아(SP 그대로) DB 전체를 훑는 시험 — 홈 「남은 일」 의 객체
품질(사람마다 60초 캐시인데 시험은 시험마다 새 관리자라 매번 센다) · 계보 · 훑기 — 이 쌓인
타입 · 속성 정의만큼 느려진다. 한 줄로는 몇 시간이고, 작업자 수는 CPU 보다 작업자 DB 하나에
쌓이는 양이 정한다(4 코어로 묶어 `-n 4` 8분 54초 · `-n 8` 4분 40초, 2026-11-29). **xdist 는
이것을 덮을 뿐 고치지 않는다** — 한 시험이 한 줄에서만 수십 초면 제곱 읽기를 먼저 의심한다
(인터페이스 고를 값 이름 바꾸기가 타입마다 인터페이스 전부를 다시 읽어 174초였다 → 2초).
**두 스위트를 함께 띄우지 않는다**(작업자 DB 이름이 같다). Ansys 시험(`-m ansys`)은 한 줄로.
**작업자 DB 는 `scripts/drop_test_worker_dbs.py` 로만 지운다** — 이 계정이 주인이고 이름이 개발 DB 로
시작하는 것만 고른다. 이 PC 의 PostgreSQL 에는 다른 프로젝트의 `<그쪽>_gw<N>_test` 도 있어, 이름 꼬리로만
고르면 그쪽 것까지 잡힌다(2026-11-29 — 주인이 달라 멈췄다).

## 문서

- 판단이 갈렸던 결정은 `docs/adr/NNNN-제목.md` 에 남긴다 — 결정·배경·대안·결과.
- 실측으로 드러난 함정은 **근거와 함께** 적는다. "이렇게 하세요" 보다 "이렇게 안
  하면 이런 일이 났다" 가 다음 사람에게 유용하다.
- StandardPlatform 에서 물려받은 문서(`docs/이중화-배포-설계.md` 등)에 MCP · 웹훅 · 데이터
  소스가 나오면 그 부분은 이 플랫폼에 없는 것이다 — 그 문서는 결정의 기록이라 고쳐 쓰지 않는다.
