"""자동 파이프라인 라우터(ADR 0018) — 엔진이 부르는 다섯(MCP `auto_*` 가 그대로 옮긴다)과
시스템 관리자의 profile 관리 · 관리 화면(`/admin/…` — 자동 실행 목록 · 「이 과제로 확인」).

범위(`app/main.py` 의 `_register_extensions`): 읽기는 `autopipe:read`(좁은 읽기)로도, 내기는
`autopipe:submit`, profile 관리는 `autopipe:admin`(게이트웨이 위임에는 안 실린다). 서비스
계정의 토큰은 앞의 둘만 받는다(`auth/delegation.py`). 관리 화면의 창구는 읽기지만 **시스템
관리자만** 부른다(`require_system_admin`) — 서비스 계정의 토큰은 범위를 지나도 거기서 막힌다.
엔진의 제출(`POST /runs`)과 헷갈리지 않게 관리 화면의 실행 목록은 `/admin/runs` 다.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.database import get_db
from app.modules.accounts.models import User
from app.modules.autopipe import policy, services
from app.modules.autopipe.schemas import (
    AutoAdminCheckIn,
    AutoAdminCheckOut,
    AutoCatalogOut,
    AutoCheckIn,
    AutoCheckOut,
    AutoProfileHistoryOut,
    AutoProfileIn,
    AutoProfileOut,
    AutoProfilePatch,
    AutoResultOut,
    AutoRunRowOut,
    AutoSetupOut,
    AutoStatusOut,
    AutoSubmitIn,
    AutoSubmitOut,
)
from app.shared.auth import current_user, require_system_admin
from app.shared.pagination import Page, clamp_limit

router = APIRouter(prefix="/autopipe", tags=["autopipe"])


# --- 엔진이 부르는 다섯(계약 v1.3 §2) ------------------------------------------------------


@router.get("/catalog", response_model=AutoCatalogOut)
def auto_profiles(
    _user: User = Depends(current_user), db: Session = Depends(get_db)
) -> AutoCatalogOut:
    """`auto_profiles` — 켠 profile 과 서비스 신원을 받을 수 있나."""
    return services.catalog(db)


@router.post("/check", response_model=AutoCheckOut)
def auto_check(
    body: AutoCheckIn, user: User = Depends(current_user), db: Session = Depends(get_db)
) -> AutoCheckOut:
    """`auto_check` — **읽기다**(POST 는 봉투를 싣느라). DB · 큐 · 파일을 바꾸지 않는다."""
    return services.check(db, caller=user, body=body)


@router.post("/runs", response_model=AutoSubmitOut)
def auto_submit(
    body: AutoSubmitIn, user: User = Depends(current_user), db: Session = Depends(get_db)
) -> AutoSubmitOut:
    """`auto_submit` — 새로 내도 같은 키로 다시 와도 200(`created` 가 가른다)."""
    return services.submit(db, caller=user, body=body)


@router.get(
    "/runs/{run_ref}/status", response_model=AutoStatusOut, response_model_exclude_none=True
)
def auto_status(
    run_ref: str, user: User = Depends(current_user), db: Session = Depends(get_db)
) -> AutoStatusOut:
    return services.status(db, caller=user, run_ref=run_ref)


@router.get(
    "/runs/{run_ref}/result", response_model=AutoResultOut, response_model_exclude_none=True
)
def auto_result(
    run_ref: str, user: User = Depends(current_user), db: Session = Depends(get_db)
) -> AutoResultOut:
    """`auto_result` — `done` 이 아니면 409(`not_done`)."""
    return services.result(db, caller=user, run_ref=run_ref)


# --- 시스템 관리자 -----------------------------------------------------------------------


@router.get("/setup", response_model=AutoSetupOut)
def autopipe_setup(
    _admin: User = Depends(require_system_admin), db: Session = Depends(get_db)
) -> AutoSetupOut:
    """서비스 신원을 받을 수 있나 — 빠진 것(계정 · 부서 · 구성원 · 위임)을 말한다."""
    return services.setup(db)


@router.get("/profiles", response_model=list[AutoProfileOut])
def list_profiles(
    _admin: User = Depends(require_system_admin), db: Session = Depends(get_db)
) -> list[AutoProfileOut]:
    return services.list_profiles(db)


@router.post("/profiles", response_model=AutoProfileOut, status_code=201)
def create_profile(
    body: AutoProfileIn,
    admin: User = Depends(require_system_admin),
    db: Session = Depends(get_db),
) -> AutoProfileOut:
    return services.create_profile(db, actor=admin, body=body)


@router.patch("/profiles/{slug}", response_model=AutoProfileOut)
def update_profile(
    slug: str,
    body: AutoProfilePatch,
    admin: User = Depends(require_system_admin),
    db: Session = Depends(get_db),
) -> AutoProfileOut:
    return services.update_profile(db, actor=admin, slug=slug, body=body)


@router.post("/profiles/{slug}/enable", response_model=AutoProfileOut)
def enable_profile(
    slug: str, admin: User = Depends(require_system_admin), db: Session = Depends(get_db)
) -> AutoProfileOut:
    return services.set_enabled(db, actor=admin, slug=slug, enabled=True)


@router.post("/profiles/{slug}/disable", response_model=AutoProfileOut)
def disable_profile(
    slug: str, admin: User = Depends(require_system_admin), db: Session = Depends(get_db)
) -> AutoProfileOut:
    return services.set_enabled(db, actor=admin, slug=slug, enabled=False)


@router.get("/profiles/{slug}/versions", response_model=list[AutoProfileHistoryOut])
def profile_versions(
    slug: str, _admin: User = Depends(require_system_admin), db: Session = Depends(get_db)
) -> list[AutoProfileHistoryOut]:
    """판 기록 — 새 판부터, 판마다 앞 판에서 바뀐 칸. 제목 · 비용은 판을 올리지 않아 없다."""
    return services.profile_versions(db, slug)


# --- 관리 화면(시스템 관리자) — 엔진은 부르지 않는다 ------------------------------------


@router.get("/admin/runs", response_model=Page[AutoRunRowOut])
def admin_runs(
    state: policy.State | None = None,
    profile: str | None = None,
    project: str | None = None,
    limit: int | None = None,
    offset: int = 0,
    _admin: User = Depends(require_system_admin),
    db: Session = Depends(get_db),
) -> Page[AutoRunRowOut]:
    """자동 실행 — 새것부터. 상태는 엔진이 받는 `auto_status` 와 같은 셈이다. `profile` 은
    식별자(같은 글자), `project` 는 과제코드에 든 글자(대소문자 무시). 판정은 싣지 않는다."""
    size = clamp_limit(limit)
    start = max(0, offset)
    rows, total = services.list_runs(
        db, state=state, profile=profile, project=project, limit=size, offset=start
    )
    return Page(items=rows, total=total, limit=size, offset=start)


@router.post("/admin/check", response_model=AutoAdminCheckOut)
def admin_check(
    body: AutoAdminCheckIn,
    admin: User = Depends(require_system_admin),
    db: Session = Depends(get_db),
) -> AutoAdminCheckOut:
    """「이 과제로 확인」 — 엔진의 `auto_check` 와 같은 판단을 서비스 계정 명의로 한다.
    **읽기다**(POST 는 칸을 싣느라) — DB · 큐 · 파일을 바꾸지 않는다. 비활성 profile 도
    본다."""
    return services.admin_check(db, caller=admin, body=body)
