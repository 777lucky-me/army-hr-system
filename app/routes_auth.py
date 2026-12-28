"""인증 라우트 — 자체 회원가입/로그인 · Discord OAuth2 · DEMO 로그인 · 동의 · 로그아웃."""
from __future__ import annotations

import re

from fastapi import APIRouter, Depends, Request
from fastapi.responses import RedirectResponse
from pydantic import BaseModel

from . import auth, repo, rules, seed_data
from .config import settings
from .db import db
from .errors import ApiError

router = APIRouter()

LOGIN_ID_RE = re.compile(r"^[A-Za-z0-9_]{3,20}$")


class ConsentBody(BaseModel):
    agree: bool = False


class DemoBody(BaseModel):
    tier: str = "admin"
    next: str | None = None


class RegisterBody(BaseModel):
    """구 로컬 회원가입 요청 형식(하위 호환용) — 현재는 Discord 전용 가입으로 차단된다."""
    login_id: str | None = None
    display_name: str | None = None
    password: str | None = None
    desired_unit_id: int | None = None
    desired_position_id: int | None = None
    battalion: str | None = None
    company: str | None = None
    note: str | None = None


class LoginBody(BaseModel):
    login_id: str
    password: str


class ChangePasswordBody(BaseModel):
    current_password: str | None = None
    new_password: str


# ── 일반 회원가입 차단 — Discord 전용 가입/로그인 ─────────────────────────
# 모든 가입·전입 신청은 Discord OAuth2 로그인 후 /api/hq/enlistments 로만 진행한다.
# (기존 ggcro101 총관리자 비상 로컬 로그인 /api/auth/login 과 기존 로컬 계정 로그인은 유지)
@router.post("/api/auth/register")
def register(request: Request, body: RegisterBody | None = None):
    raise ApiError(
        403,
        "LOCAL_SIGNUP_DISABLED",
        "일반 회원가입은 Discord 로그인으로만 가능합니다. [Discord로 로그인] 후 부대·대대·중대·배치 보직·배치 계급을 선택해 전입 신청을 제출하십시오.",
    )


# ── 자체 로그인 (아이디 + 비밀번호) ─────────────────────────────────────
@router.post("/api/auth/login")
def local_login(request: Request, body: LoginBody):
    login_id = body.login_id.strip()
    ip, ua = auth.client_ip(request), request.headers.get("user-agent", "")
    with db() as conn:
        row = conn.execute("SELECT * FROM users WHERE discord_id = ?", ("local:" + login_id,)).fetchone()
        if row is None:
            row = conn.execute(
                "SELECT * FROM users WHERE auth_type = 'local' AND lower(username) = lower(?)", (login_id,)
            ).fetchone()
        ok = row is not None and auth.verify_password(body.password, row["password_hash"] if row else None)
        failed_user = repo.serialize_user(row, conn) if row is not None else None
    if not ok:
        with db() as conn2:
            repo.login_log(conn2, failed_user, "login_failed", ip, ua, detail=f"로컬 로그인 실패 · {login_id}")
        raise ApiError(401, "INVALID_CREDENTIALS", "아이디 또는 비밀번호가 올바르지 않습니다.")
    with db() as conn:
        conn.execute("UPDATE users SET last_login_at = ? WHERE id = ?", (rules.iso(rules.now_utc()), row["id"]))
        user = repo.serialize_user(conn.execute("SELECT * FROM users WHERE id = ?", (row["id"],)).fetchone(), conn)
        repo.login_log(conn, user, "login", ip, ua, detail="로컬 로그인")
        repo.audit(conn, user, "auth.login.local", "user", user["id"], {"login_id": login_id}, ip)
    request.session["discord_id"] = user["discord_id"]
    target = "/hq" if user["consented_at"] else "/consent?next=/hq"
    return {"ok": True, "user": user, "redirect": target}


@router.get("/auth/discord")
def discord_login(request: Request, next: str = "/hq"):
    if not settings.oauth_ready:
        return RedirectResponse("/login?notice=oauth", status_code=302)
    state = auth.new_state()
    request.session["oauth_state"] = state
    request.session["oauth_next"] = auth.clean_next(next, "/hq")
    return RedirectResponse(auth.build_authorize_url(state), status_code=302)


@router.get("/auth/discord/callback")
def discord_callback(request: Request, code: str | None = None, state: str | None = None, error: str | None = None):
    if error:
        return RedirectResponse("/login?error=discord_denied", status_code=302)
    expected = request.session.pop("oauth_state", None)
    next_url = auth.clean_next(request.session.pop("oauth_next", "/hq"), "/hq")
    if not code or not state or not expected or state != expected:
        return RedirectResponse("/login?error=invalid_state", status_code=302)

    ip, ua = auth.client_ip(request), request.headers.get("user-agent", "")
    try:
        token = auth.exchange_code(code)["access_token"]
        me = auth.fetch_me(token)
        member = auth.fetch_guild_member(token, settings.DISCORD_GUILD_ID) if settings.DISCORD_GUILD_ID else None
    except ApiError as exc:
        return RedirectResponse(f"/login?error={exc.code.lower()}", status_code=302)
    except Exception:
        return RedirectResponse("/login?error=oauth_failed", status_code=302)

    in_guild = member is not None if settings.DISCORD_GUILD_ID else True
    guild_roles = [str(r) for r in (member or {}).get("roles", [])]
    guild_nick = (member or {}).get("nick")
    discord_id = str(me.get("id"))
    with db() as conn:
        tier = auth.resolve_tier(conn, discord_id, guild_roles, in_guild)
        # 총관리자가 앱에서 부여한 티어(인사과·중대장·대대장 등)는 Discord 역할이 낮게 잡혀도 유지한다.
        prev = conn.execute("SELECT tier FROM users WHERE discord_id = ?", (discord_id,)).fetchone()
        is_new_user = prev is None
        if prev is not None and prev["tier"] != "member":
            prio = {t: i for i, t in enumerate(rules.TIER_PRIORITY)}
            if prio.get(tier, 99) > prio.get(prev["tier"], 99):
                tier = prev["tier"]
        user = auth.upsert_user(
            conn,
            discord_id=discord_id,
            username=me.get("username") or "unknown",
            global_name=me.get("global_name"),
            avatar=me.get("avatar"),
            guild_nick=guild_nick,
            in_guild=in_guild,
            guild_roles=guild_roles,
            tier=tier,
            is_demo=False,
        )
        # 총관리자(Owner) Discord 로그인: linked_member_id 가 비어 있으면 玄雪(member id=1) 자동 연결,
        # members.discord_id 가 비어 있으면 Owner ID 로 보완한다(봇 DM 도달 보장).
        if settings.DISCORD_OWNER_ID and discord_id == str(settings.DISCORD_OWNER_ID):
            owner = conn.execute("SELECT id, discord_id FROM members WHERE id = 1").fetchone()
            if owner is not None:
                if not user.get("linked_member_id"):
                    conn.execute("UPDATE users SET linked_member_id = 1 WHERE discord_id = ?", (discord_id,))
                cur_did = (owner["discord_id"] or "").strip()
                if not cur_did or cur_did.startswith("local:"):
                    clash = conn.execute("SELECT id FROM members WHERE discord_id = ? AND id != 1", (discord_id,)).fetchone()
                    if clash is None:
                        conn.execute("UPDATE members SET discord_id = ? WHERE id = 1", (discord_id,))
                user = repo.serialize_user(
                    conn.execute("SELECT * FROM users WHERE discord_id = ?", (discord_id,)).fetchone(), conn
                )
        linked = auth.self_member_row(conn, user)
        pending_enlistment = auth.has_pending_enlistment(conn, user)
        if is_new_user:
            # Discord OAuth2 최초 가입 — 가입 이력·감사 로그 기록
            repo.login_log(conn, user, "register", ip, ua, detail=f"Discord OAuth2 최초 가입 · username={user['username']} · tier={tier}")
            repo.audit(conn, user, "auth.register", "user", user["id"],
                       {"discord_id": discord_id, "username": user["username"], "via": "discord", "tier": tier}, ip)
        else:
            repo.login_log(conn, user, "login", ip, ua, detail=f"Discord OAuth2 · in_guild={in_guild} · tier={tier}")
            repo.audit(conn, user, "auth.login.discord", "user", user["id"], {"in_guild": in_guild, "tier": tier}, ip)
    request.session["discord_id"] = user["discord_id"]
    # 아직 명부에 연결되지 않았고 대기 중인 전입 신청도 없는 '완전 신규' Discord 사용자는
    # 곧바로 계층형 전입 신청 페이지(/register)로 안내한다. (약관 미동의 시 /consent?next=/register)
    target = next_url
    if linked is None and not pending_enlistment and target in ("/hq", "/", ""):
        target = "/register"
    if not user["consented_at"]:
        import urllib.parse

        return RedirectResponse("/consent?next=" + urllib.parse.quote(target, safe=""), status_code=302)
    return RedirectResponse(target, status_code=302)


@router.post("/auth/demo")
def demo_login(request: Request, body: DemoBody):
    result = auth.demo_login(request, body.tier, body.next)
    return {"ok": True, "user": result["user"], "redirect": result["redirect"]}


@router.post("/api/auth/demo")
def demo_login_api(request: Request, body: DemoBody):
    """DEMO_MODE=true 일 때만 허용되는 데모 로그인 (/auth/demo 와 동일 · 기본 false → 403)."""
    result = auth.demo_login(request, body.tier, body.next)
    return {"ok": True, "user": result["user"], "redirect": result["redirect"]}


# ── 본인 비밀번호 변경 (로그인한 본인만 · 현재 비밀번호 확인) ─────────────
@router.post("/api/auth/change-password")
def change_password(request: Request, body: ChangePasswordBody, user: dict = Depends(auth.require_user)):
    new_pw = body.new_password or ""
    if len(new_pw) < 6 or len(new_pw) > 128:
        raise ApiError(400, "WEAK_PASSWORD", "새 비밀번호는 6자 이상 128자 이하로 입력하십시오.")
    ip, ua = auth.client_ip(request), request.headers.get("user-agent", "")
    with db() as conn:
        row = conn.execute("SELECT * FROM users WHERE discord_id = ?", (user["discord_id"],)).fetchone()
        if row is None:
            raise ApiError(401, "AUTH_REQUIRED", "로그인이 필요합니다.")
        has_hash = bool(row["password_hash"])
        if has_hash:
            current = body.current_password or ""
            if not current or not auth.verify_password(current, row["password_hash"]):
                raise ApiError(401, "INVALID_CURRENT_PASSWORD", "현재 비밀번호가 올바르지 않습니다.")
        elif row["auth_type"] == "discord" and not row["password_hash"]:
            # 디스코드 OAuth 전용 계정: 세션으로 본인 확인됐으므로 최초 로컬 비밀번호 설정에 사용할 수 있다.
            pass
        new_hash = auth.hash_password(new_pw)
        conn.execute("UPDATE users SET password_hash = ? WHERE id = ?", (new_hash, row["id"]))
        repo.login_log(conn, user, "password_change", ip, ua, detail="본인 비밀번호 변경")
        repo.audit(conn, user, "auth.password_change", "user", user["id"], {"changed": not has_hash and "set" or "changed"}, ip)
    return {"ok": True, "changed": True}


@router.post("/auth/logout")
def logout(request: Request):
    user = auth.get_optional_user(request)
    if user:
        with db() as conn:
            repo.login_log(conn, user, "logout", auth.client_ip(request), request.headers.get("user-agent", ""))
            repo.audit(conn, user, "auth.logout", "user", user["id"], None, auth.client_ip(request))
    request.session.clear()
    return {"ok": True}


@router.get("/auth/me")
def me(request: Request):
    user = auth.get_optional_user(request)
    return {
        "ok": True,
        "logged_in": user is not None,
        "user": user,
        "consented": bool(user and user["consented_at"]),
        "demo_mode": settings.DEMO_MODE,
        "oauth_ready": settings.oauth_ready,
        "tiers": [{"tier": t, "label": rules.TIER_LABELS[t], "description": rules.TIER_DESCRIPTIONS[t]} for t in rules.TIERS],
    }


@router.post("/api/consent")
def consent(request: Request, body: ConsentBody, user: dict = Depends(auth.require_user)):
    if not body.agree:
        raise ApiError(400, "CONSENT_REQUIRED", "이용약관 및 개인정보 수집·이용에 동의해야 로그인할 수 있습니다.")
    now = rules.iso(rules.now_utc())
    with db() as conn:
        conn.execute(
            "UPDATE users SET consented_at = ?, consent_version = ? WHERE discord_id = ?",
            (now, auth.CONSENT_VERSION, user["discord_id"]),
        )
        repo.login_log(conn, user, "consent", auth.client_ip(request), request.headers.get("user-agent", ""),
                       detail=f"약관 동의 v{auth.CONSENT_VERSION}")
        repo.audit(conn, user, "auth.consent", "user", user["id"], {"version": auth.CONSENT_VERSION}, auth.client_ip(request))
    return {"ok": True, "consented_at": now, "consent_version": auth.CONSENT_VERSION}
