"""대한민국 육군 인사행정체계 (ROKA HR v2) — FastAPI 진입점.

실행:  python -m uvicorn app.main:app --host 0.0.0.0 --port 8000
"""
from __future__ import annotations

from contextlib import asynccontextmanager
from urllib.parse import urlparse

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.sessions import SessionMiddleware

from . import routes_auth, routes_hq, routes_pages, routes_public
from .config import settings
from .db import init_db
from .errors import ApiError


@asynccontextmanager
async def lifespan(app: FastAPI):
    init_db()
    yield


app = FastAPI(
    title="대한민국 육군 인사행정체계 (ROKA HR v2)",
    description="제3보병사단 · 군사경찰단 독립 편제 기반 육군 통합 인사행정 포털 API · Discord 전용 로그인 · 계층형 전입 신청",
    version="2.0.0",
    lifespan=lifespan,
)

# 세션 쿠키: HttpOnly + SameSite=Lax (starlette SessionMiddleware가 서명 쿠키로 발급)
app.add_middleware(
    SessionMiddleware,
    secret_key=settings.SESSION_SECRET,
    session_cookie=settings.SESSION_COOKIE,
    max_age=60 * 60 * 24 * 7,
    same_site="lax",
    https_only=settings.COOKIE_SECURE,
)


@app.middleware("http")
async def same_origin_guard(request: Request, call_next):
    """상태 변경 요청(POST/PUT/PATCH/DELETE)에 Origin 헤더가 있으면 같은 출처인지 확인 (CSRF 보조)."""
    if request.method in ("POST", "PUT", "PATCH", "DELETE"):
        origin = request.headers.get("origin")
        if origin:
            host = request.headers.get("x-forwarded-host") or request.headers.get("host")
            if urlparse(origin).netloc != host:
                return JSONResponse(
                    {"ok": False, "error": {"code": "CSRF_ORIGIN_MISMATCH", "message": "허용되지 않은 출처의 요청입니다."}},
                    status_code=403,
                )
    return await call_next(request)


@app.exception_handler(ApiError)
async def api_error_handler(request: Request, exc: ApiError):
    payload = {"ok": False, "error": {"code": exc.code, "message": exc.message, **exc.extra}}
    return JSONResponse(payload, status_code=exc.status)


@app.exception_handler(RequestValidationError)
async def validation_error_handler(request: Request, exc: RequestValidationError):
    fields = []
    for err in exc.errors():
        loc = ".".join(str(x) for x in err.get("loc", []) if x not in ("body", "query", "path"))
        fields.append({"field": loc, "message": err.get("msg", "invalid")})
    return JSONResponse(
        {"ok": False, "error": {"code": "VALIDATION_ERROR", "message": "입력값이 올바르지 않습니다.", "fields": fields}},
        status_code=422,
    )


app.mount("/static", StaticFiles(directory=str(settings.BASE_DIR / "static")), name="static")

app.include_router(routes_auth.router)
app.include_router(routes_public.router)
app.include_router(routes_hq.router)
app.include_router(routes_pages.router)
