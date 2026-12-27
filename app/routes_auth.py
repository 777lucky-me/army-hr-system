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
    login_id: str
    display_name: str
    password: str
    desired_unit_id: int
    desired_position_id: int | None = None
    note: str | None = None


class LoginBody(BaseModel):
    login_id: str
    password: str


class ChangePasswordBody(BaseModel):
    current_password: str | None = None
    new_password: str


# ── 자체 회원가입 (아이디·표시 이름·비밀번호·희망 부대) ─────────────────
@router.post("/api/auth/register")
def register(request: Request, body: RegisterBody):
    login_id = body.login_id.strip()
    display_name = body.display_name.strip()
    if not LOGIN_ID_RE.match(login_id):
        raise ApiError(400, "INVALID_LOGIN_ID", "아이디는 영문·숫자·밑줄(_) 3~20자로 입력하십시오.")
    if not display_name or len(display_name) > 60:
        raise ApiError(400, "DISPLAY_NAME_REQUIRED", "표시 이름은 1~60자로 입력하십시오.")
    if len(body.password) < 6 or len(body.password) > 128:
        raise ApiError(400, "WEAK_PASSWORD", "비밀번호는 6자 이상 128자 이하로 입력하십시오.")
    ip, ua = auth.client_ip(request), request.headers.get("user-agent", "")
    now_dt = rules.now_utc()
    now = rules.iso(now_dt)
    local_discord_id = "local:" + login_id
    with db() as conn:
        dup = conn.execute(
            "SELECT id FROM users WHERE discord_id = ? OR (auth_type = 'local' AND lower(username) = lower(?))",
            (local_discord_id, login_id),
        ).fetchone()
        if dup is not None:
            raise ApiError(409, "LOGIN_ID_TAKEN", "이미 사용 중인 아이디입니다.")
        unit = conn.execute("SELECT * FROM units WHERE id = ?", (body.desired_unit_id,)).fetchone()
        if unit is None:
            raise ApiError(400, "UNKNOWN_UNIT", "존재하지 않는 희망 부대입니다.")
        if unit["kind"] == "root":
            raise ApiError(400, "INVALID_UNIT", "최상위 루트 부대에는 전입할 수 없습니다.")
        if body.desired_position_id is not None:
            pos = conn.execute("SELECT * FROM positions WHERE id = ?", (body.desired_position_id,)).fetchone()
            if pos is None:
                raise ApiError(400, "UNKNOWN_POSITION", "존재하지 않는 희망 보직입니다.")
        else:
            pos = conn.execute("SELECT * FROM positions WHERE name = ?", (seed_data.DEFAULT_ENLIST_POSITION,)).fetchone()
            if pos is None:
                pos = conn.execute("SELECT * FROM positions ORDER BY sort_order DESC LIMIT 1").fetchone()
        rank = seed_data.DEFAULT_ENLIST_RANK

        # 1) 명부 인원 — 이병, 전입 대기 상태
        cur = conn.execute(
            "INSERT INTO members(display_name, discord_id, joined_at, status, rank, position_id, unit_id, note, created_at) "
            "VALUES(?,?,?,?,?,?,?,?,?)",
            (display_name, local_discord_id, None, "pending", rank, None, None, "회원가입 — 전입 승인 대기", now),
        )
        member_id = cur.lastrowid
        # 2) 로컬 계정 — member 티어 + PBKDF2 해시
        cur = conn.execute(
            "INSERT INTO users(discord_id, username, global_name, guild_nick, in_guild, guild_roles, tier, linked_member_id, "
            "auth_type, password_hash, is_demo, created_at, last_login_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (local_discord_id, login_id, display_name, display_name, 1, "[]", "member", member_id,
             "local", auth.hash_password(body.password), 0, now, now),
        )
        user_id = cur.lastrowid
        # 3) 전입 신청 자동 등록
        cur = conn.execute(
            "INSERT INTO enlistments(applicant_user_id, applicant_discord_id, applicant_name, discord_handle, "
            "desired_unit_id, desired_position_id, desired_rank, note, status, created_at) VALUES(?,?,?,?,?,?,?,?, 'pending', ?)",
            (user_id, local_discord_id, display_name, None, unit["id"], pos["id"], rank,
             (body.note or "").strip() or "회원가입 자동 전입 신청", now),
        )
        enlistment_id = cur.lastrowid
        user = repo.serialize_user(conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone())
        repo.login_log(conn, user, "register", ip, ua, detail=f"로컬 회원가입 · {login_id}")
        repo.audit(conn, user, "auth.register", "user", user_id,
                   {"login_id": login_id, "member_id": member_id, "unit": unit["name"], "position": pos["name"]}, ip)
        repo.audit(conn, user, "enlistment.request", "enlistment", enlistment_id,
                   {"applicant": display_name, "unit": unit["name"], "position": pos["name"], "rank": rank, "source": "register"}, ip)
    request.session["discord_id"] = local_discord_id
    return {"ok": True, "user": user, "member_id": member_id, "enlistment_id": enlistment_id,
            "redirect": "/consent?next=/hq"}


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
        failed_user = repo.serialize_user(row) if row is not None else None
    if not ok:
        with db() as conn2:
            repo.login_log(conn2, failed_user, "login_failed", ip, ua, detail=f"로컬 로그인 실패 · {login_id}")
        raise ApiError(401, "INVALID_CREDENTIALS", "아이디 또는 비밀번호가 올바르지 않습니다.")
    with db() as conn:
        conn.execute("UPDATE users SET last_login_at = ? WHERE id = ?", (rules.iso(rules.now_utc()), row["id"]))
        user = repo.serialize_user(conn.execute("SELECT * FROM users WHERE id = ?", (row["id"],)).fetchone())
        repo.login_log(conn, user, "login", ip, ua, detail="로컬 로그인")
        repo.audit(conn, user, "auth.login.local", "user", user["id"], {"login_id": login_id}, ip)
    request.session["discord_id"] = user["discord_id"]
    target = "/hq" if user["consented_at"] else "/consent?next=/hq"
    return {"ok": True, "user": user, "redirect": target}


@router.get("/auth/discord")
def discord_login(request: Request, next: str = "/hq"):
    if not settings.oauth_ready:
        if settings.DEMO_MODE:
            return RedirectResponse("/login?notice=demo", status_code=302)
        raise ApiError(
            503,
            "OAUTH_NOT_CONFIGURED",
            "DISCORD_CLIENT_ID / DISCORD_CLIENT_SECRET 이 설정되지 않았습니다. .env 를 확인하세요.",
        )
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
    with db() as conn:
        tier = auth.resolve_tier(conn, str(me.get("id")), guild_roles, in_guild)
        user = auth.upsert_user(
            conn,
            discord_id=str(me.get("id")),
            username=me.get("username") or "unknown",
            global_name=me.get("global_name"),
            avatar=me.get("avatar"),
            guild_nick=guild_nick,
            in_guild=in_guild,
            guild_roles=guild_roles,
            tier=tier,
            is_demo=False,
        )
        repo.login_log(conn, user, "login", ip, ua, detail=f"Discord OAuth2 · in_guild={in_guild} · tier={tier}")
        repo.audit(conn, user, "auth.login.discord", "user", user["id"], {"in_guild": in_guild, "tier": tier}, ip)
    request.session["discord_id"] = user["discord_id"]
    if not user["consented_at"]:
        import urllib.parse

        return RedirectResponse("/consent?next=" + urllib.parse.quote(next_url, safe=""), status_code=302)
    return RedirectResponse(next_url, status_code=302)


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
