"""화면(HTML) 라우트 — 서버 렌더링 셸 + /api/* 데이터로 프론트에서 채움."""
from __future__ import annotations

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse, RedirectResponse
from fastapi.templating import Jinja2Templates

from . import auth, rules, seed_data
from .config import settings
from .db import db

router = APIRouter()
templates = Jinja2Templates(directory=str(settings.BASE_DIR / "templates"))


def _ctx(request: Request, user: dict | None, active: str, title: str, **extra) -> dict:
    return {
        "request": request,
        "user": user,
        "active": active,
        "page_title": title,
        "site": seed_data.BRAND,
        "demo_mode": settings.DEMO_MODE,
        "oauth_ready": settings.oauth_ready,
        "consent_version": auth.CONSENT_VERSION,
        "year": 2026,
        "tier_labels": rules.TIER_LABELS,
        **extra,
    }


@router.get("/")
def page_home(request: Request, user: dict | None = Depends(auth.get_optional_user)):
    return templates.TemplateResponse(request, "index.html", _ctx(request, user, "home", "육군 소개"))


@router.get("/news")
def page_news(request: Request, user: dict | None = Depends(auth.get_optional_user)):
    return templates.TemplateResponse(request, "news.html", _ctx(request, user, "news", "육군 소식"))


@router.get("/news/{notice_id}")
def page_news_detail(notice_id: int, request: Request, user: dict | None = Depends(auth.get_optional_user)):
    return templates.TemplateResponse(
        request, "news_detail.html", _ctx(request, user, "news", "소식 상세", notice_id=notice_id)
    )


@router.get("/guide")
def page_guide(request: Request, user: dict | None = Depends(auth.get_optional_user)):
    return templates.TemplateResponse(request, "guide.html", _ctx(request, user, "guide", "부대 안내"))


@router.get("/org")
def page_org(request: Request, user: dict | None = Depends(auth.get_optional_user)):
    return templates.TemplateResponse(request, "org.html", _ctx(request, user, "org", "조직도"))


@router.get("/units/{slug}")
def page_unit(slug: str, request: Request, user: dict | None = Depends(auth.get_optional_user)):
    return templates.TemplateResponse(request, "unit.html", _ctx(request, user, "org", "부대 상세", slug=slug))


@router.get("/lookup")
def page_lookup(request: Request, user: dict | None = Depends(auth.get_optional_user)):
    return templates.TemplateResponse(request, "lookup.html", _ctx(request, user, "lookup", "공개 조회"))


@router.get("/login")
def page_login(request: Request, user: dict | None = Depends(auth.get_optional_user), next: str = "/hq",
               error: str | None = None, notice: str | None = None):
    if user and user.get("consented_at"):
        target = auth.clean_next(next, "/hq")
        if target in ("/hq", "/", ""):
            with db() as conn:
                if auth.needs_enlistment_registration(conn, user):
                    target = "/register"
        return RedirectResponse(target, status_code=302)
    demo_accounts = [
        {"tier": t, "label": rules.TIER_LABELS[t], "description": rules.TIER_DESCRIPTIONS[t],
         "blurb": auth.DEMO_ACCOUNTS[t]["blurb"], "icon": auth.DEMO_ACCOUNTS[t]["icon"]}
        for t in auth.DEMO_ACCOUNTS
    ] if settings.DEMO_MODE else []
    return templates.TemplateResponse(
        request, "login.html",
        _ctx(request, user, "login", "로그인", next_url=auth.clean_next(next, "/hq"), error=error, notice=notice,
             redirect_uri=settings.DISCORD_REDIRECT_URI, client_id=settings.DISCORD_CLIENT_ID,
             demo_accounts=demo_accounts),
    )


@router.get("/register")
def page_register(request: Request, user: dict | None = Depends(auth.get_optional_user), next: str = "/hq"):
    """Discord 전용 가입·전입 신청 페이지.

    · 비로그인: 로컬 가입 폼 없이 [Discord로 로그인] 안내 카드만 표시
    · Discord 로그인 후(명부 미연결 · 대기 신청 없음): 부대(보직군) → 대대 → 중대 → 배치 보직 → 배치 계급 계층형 전입 신청 폼
    · 이미 명부에 연결되었거나 대기 중인 전입 신청이 있는 사용자: /hq 로 안내
    """
    already_member = False
    pending_enlistment = False
    if user is not None:
        with db() as conn:
            already_member = auth.self_member_row(conn, user) is not None
            pending_enlistment = auth.has_pending_enlistment(conn, user)
        if (already_member or pending_enlistment) and user.get("consented_at"):
            target = auth.clean_next(next, "/hq")
            if target in ("/register", "/", ""):
                target = "/hq"
            return RedirectResponse(target, status_code=302)
    applied = already_member or pending_enlistment
    return templates.TemplateResponse(
        request, "register.html",
        _ctx(request, user, "login", "회원가입",
             next_url=auth.clean_next(next, "/register"),
             register_mode=("guest" if user is None else ("already" if applied else "discord")),
             already_member=applied),
    )


@router.get("/consent")
def page_consent(request: Request, user: dict | None = Depends(auth.get_optional_user), next: str = "/hq"):
    if not user:
        return RedirectResponse("/login?next=" + auth.clean_next(next, "/hq"), status_code=302)
    target = auth.clean_next(next, "/hq")
    # 완전 신규(명부 미연결 · 대기 신청 없음) 사용자는 동의 직후 곧바로 /register 로 이동한다.
    if target in ("/hq", "/", ""):
        with db() as conn:
            if auth.needs_enlistment_registration(conn, user):
                target = "/register"
    return templates.TemplateResponse(
        request, "consent.html",
        _ctx(request, user, "login", "이용약관 및 개인정보 동의", next_url=target),
    )


@router.get("/terms")
def page_terms(request: Request, user: dict | None = Depends(auth.get_optional_user), tab: str = "terms"):
    return templates.TemplateResponse(request, "terms.html", _ctx(request, user, "", "이용약관 및 개인정보처리방침", tab=tab))


@router.get("/hq")
def page_hq(request: Request, user: dict | None = Depends(auth.get_optional_user)):
    if not user:
        return RedirectResponse("/login?next=/hq", status_code=302)
    with db() as conn:
        needs_register = auth.needs_enlistment_registration(conn, user)
    if not user.get("consented_at"):
        # 완전 신규(명부 미연결 · 대기 신청 없음) 사용자는 약관 동의 직후 /register 로 이어지게 한다.
        return RedirectResponse("/consent?next=" + ("/register" if needs_register else "/hq"), status_code=302)
    if needs_register:
        return RedirectResponse("/register", status_code=302)
    # ZERO-LEAK UI: 역할(티어)에 허용된 탭만 서버 템플릿에서 렌더링한다.
    # (enlistments '전입 심사' 탭은 enlistment.review 권한이 있는 company_cmd·battalion_cmd·admin 전용)
    tabs = rules.tabs_for(user["tier"], user.get("effective_tier"))
    tab_keys = [t["key"] for t in tabs]
    default_tab = "overview" if "overview" in tab_keys else (tab_keys[0] if tab_keys else "myinfo")
    return templates.TemplateResponse(
        request, "hq.html",
        _ctx(request, user, "hq", "인사행정 대시보드",
             hq_tabs=tabs, tab_keys=tab_keys, default_tab=default_tab,
             is_local_account=(user.get("auth_type") == "local")),
    )


@router.get("/healthz")
def healthz():
    # 배포 검증용 가벼운 DB 확인 (Postgres/Neon 이면 db_backend=postgres · 연결되면 db_ok=true)
    db_ok = True
    try:
        from .db import db as _db

        with _db() as conn:
            conn.execute("SELECT 1").fetchone()
    except Exception:
        db_ok = False
    return JSONResponse({"status": "ok", "demo_mode": settings.DEMO_MODE, "oauth_ready": settings.oauth_ready,
                         "bot_notify_ready": bool(settings.DISCORD_BOT_TOKEN), "app": "army-hr-v2",
                         "db_backend": settings.db_backend, "db_ok": db_ok})
