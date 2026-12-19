"""자동 파이프라인의 **바뀔 수 있는 결정**을 한 곳에(규격 00 의 6절 — 「답이 오기 전에는
권장안으로 만들되, 바꿀 수 있게 한 곳에 둔다」).

설치마다 다른 값(서비스 계정 이메일 · 전용 부서 slug)은 설정(`app/config.py` 의
`AUTOPIPE_*`)이고, 코드의 결정(판정 규칙 · 범위 · 칸 이름 · 낱말)은 여기다. 다른 곳은 이
이름들을 부를 뿐 값을 다시 적지 않는다 — 두 벌로 적으면 한쪽만 고쳐진다.

이 파일은 설정과 표준 라이브러리만 부른다 — 인증(`auth/delegation.py`)이 범위를 좁히려고 이것을
부르므로, 여기서 서비스 · 모델을 부르면 서로를 부르는 고리가 생긴다.
"""

from __future__ import annotations

import hashlib
import re
from typing import Literal

from app.config import Settings

# --- 서비스 계정과 범위(규격 3.5 — 필요한 범위만, 관리자 권한은 주지 않는다) -------------

#: 자동 파이프라인의 읽기 — `GET /api/autopipe/…` 와 읽기인 POST(`/api/autopipe/check`).
READ_SCOPE = "autopipe:read"
#: 자동 실행 내기 — `POST /api/autopipe/runs`.
SUBMIT_SCOPE = "autopipe:submit"
#: profile 관리(시스템 관리자) — 이름이 `:admin` 으로 끝나 게이트웨이 위임에는 **절대** 안
#: 실린다(`delegation._admin_like`).
ADMIN_SCOPE = "autopipe:admin"
#: 서비스 계정의 토큰이 받는 범위 **전부** — `read`(이 설치의 모든 읽기)도, 다른 쓰기도 없다.
SERVICE_SCOPES: tuple[str, ...] = (READ_SCOPE, SUBMIT_SCOPE)


def service_email(settings: Settings) -> str:
    """설정의 서비스 계정 이메일 — 로그인 아이디와 같은 모양(앞뒤 공백 뗌 · 소문자)."""
    return settings.autopipe_service_email.strip().lower()


def workspace_slug(settings: Settings) -> str:
    return settings.autopipe_workspace_slug.strip()


def is_service_email(email: str | None, settings: Settings) -> bool:
    wanted = service_email(settings)
    return bool(wanted) and (email or "").strip().lower() == wanted


# --- 앞 단계 봉투 · 결과 봉투의 낱말 ---------------------------------------------------------

#: 앞 단계(CompCore) 결과 봉투의 `artifacts[].kind` — 그 `location` 이 스터디 id 전체다.
UPSTREAM_STUDY_KIND = "compcore_study"
#: `missing[].name` · `inputs[].kind` — CompCore 스터디(폴더 내용 해시를 싣는다).
INPUT_STUDY_KIND = "compcore_study"
#: `inputs[].kind` — 이 앱의 profile(`<slug>@<판>`, 내용 해시).
INPUT_PROFILE_KIND = "simengbay_profile"
#: 결과 봉투의 `artifacts[].kind` — 이 앱의 스터디(`location` = 스터디 id).
RESULT_STUDY_KIND = "simengbay_study"
#: 결과 봉투의 `artifacts[].kind` — 사람이 여는 스터디 화면 주소.
RESULT_URL_KIND = "url"

#: CompCore 가 `study.json` 에 더할 예정인 자동 실행 칸(2026-12-19 CompCore 세션 —
#: **이름 확정 전**). `auto.subject.project` 가 있고 받은 `subject.project` 와 글자가
#: 다르면 `auto_check` 가 `input` 으로 막는다. 칸이 없으면 이 확인은 건너뛴다. 이름이
#: 바뀌면 여기만 고친다.
COMPCORE_AUTO_BLOCK = "auto"
COMPCORE_AUTO_SUBJECT = "subject"
COMPCORE_AUTO_PROJECT = "project"

# --- 상태 · 판정(계약 v1.3 §2) ----------------------------------------------------------

State = Literal["queued", "running", "done", "failed", "cancelled"]
Verdict = Literal["pass", "fail", "marginal", "unknown"]


def verdict(*, has_criteria: bool, feasible: int, unsolved: int) -> Verdict:
    """DOE 의 합부(사용자 결정 D2 — 2026-12-19, 규격 SB-AP5 의 권장안).

    - 기준이 없다 → `unknown`(지어내지 않는다)
    - 모든 기준을 만족하는 점이 **하나라도** 있다 → `pass`
    - 만족하는 점이 없고 **모든 점이 풀렸다** → `fail`
    - 만족하는 점이 없는데 **못 푼 점이 있다** → `unknown`(못 푼 점이 만족할 수도 있다)

    `marginal` 은 쓰지 않는다. **CompCore 가 형상을 못 만든 점은 대상이 아니다** — 설계점
    수(`points_total`)에도 「못 푼 점」 에도 들지 않는다(D2 의 풀이 2026-12-19 — 만들 수 없는
    형상은 채택할 수 없다. 규격의 예시도 CompCore 48점 중 1점 실패를 47 로 센다). 「못 푼 점」
    은 그 밖의 설계점 중 이 실행에서 `done` 이 아닌 점 전부다 — 해석이 실패 · 취소된 점, 형상은
    있는데 SimEngBay 쪽 사정으로 걸지 못한 점(물성 빠짐 · 중간면 · 남이 이미 건 점), 끝났지만
    기준 열의 값이 없는 점(`autopipe.services._unsolved`)."""
    if not has_criteria:
        return "unknown"
    if feasible > 0:
        return "pass"
    if unsolved == 0:
        return "fail"
    return "unknown"


# --- 결과 봉투의 모양 -------------------------------------------------------------------

#: 단위 없는 개수(계약 — 「단위 없는 개수는 "개"」).
COUNT_UNIT = "개"
#: 설계점 번호.
POINT_UNIT = "번"
#: 무차원 값(등가 소성 변형률 — 분석 표의 단위가 빈 글자인 열). 계약은 단위를 비우지
#: 못하게 한다.
DIMENSIONLESS_UNIT = "무차원"
#: 추천점이 있을 때 늘 싣는 말(규격 SB-AP5).
NOTE_RECOMMENDATION = "추천점은 계산 결과다. 채택은 사람이 정한다"
#: CompCore 가 형상을 못 만든 점의 notes 머리 — 「pNNNN 형상 생성 실패(CompCore): <까닭>」.
NOTE_CAD_FAILED = "형상 생성 실패(CompCore)"
#: 실행 기록의 걸지 못한 점(`AutoRun.skipped`)에서 형상 실패를 가르는 칸 — 결과 셈이 이것을
#: 보고 그 점을 대상에서 뺀다(`verdict`).
SKIPPED_CAD_FAILED = "cad_failed"
#: 스터디에 공진 요구가 저장돼 있을 때 — 자동 판정은 그것을 안 쓴다.
NOTE_FREQUENCY = (
    "자동 판정은 profile 기준만 썼다 — 이 스터디에 저장된 공진 요구(목표 주파수 · 회피 "
    "대역)는 판정에 들지 않았다"
)
#: 실패 · 걸지 못한 점의 까닭을 몇 줄까지 싣나 — 봉투는 100만 자를 넘으면 버려진다(계약 3.3).
MAX_POINT_NOTES = 20
#: 까닭 한 줄의 길이 상한(글자).
NOTE_CHARS = 300

#: STE 는 **건 사람 명의로만** 낸다(`calculix/ste.py` — AGENTS.md 「STE 에서 풀 때」) — 서비스
#: 계정으로는 못 내므로 막는다.
HUMAN_ONLY_SOLVE_ON = ("ste",)

#: `idem_key` — 엔진이 만드는 64자 소문자 16진수(계약 §2). `fullmatch` 로 본다.
IDEM_KEY = re.compile(r"[0-9a-f]{64}")

#: 가져오기를 도는 작업 종류(`jobs/kinds.py` 가 이 이름으로 등록한다) — 데이터 워커가 돈다.
IMPORT_JOB_KIND = "autopipe_import"

#: 결과 봉투의 metric 이름 — 영문 소문자 · 숫자 · 밑줄. 열쇠(`mode:1`)를 이 꼴로 바꾼다.
_UNSAFE = re.compile(r"[^a-z0-9_]+")


def metric_name(prefix: str, key: str) -> str:
    """`best_` + 열쇠를 안전한 꼴로 — `mode:1` → `best_mode_1`, `mass_kg` → `best_mass_kg`.

    한글 이름(`probe:끝단`)처럼 글자가 다 빠지면 서로 겹칠 수 있어 열쇠의 해시 앞 8자를 붙인다
    — 같은 열쇠는 늘 같은 이름이다."""
    cleaned = _UNSAFE.sub("_", key.lower()).strip("_")
    lossy = cleaned != key.lower().replace(":", "_").replace("-", "_")
    name = f"{prefix}_{cleaned}" if cleaned else prefix
    if lossy:
        name += "_" + hashlib.sha256(key.encode("utf-8")).hexdigest()[:8]
    return name
