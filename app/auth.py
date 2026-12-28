"""Discord OAuth2 연동 + 5단계 RBAC 세션 의존성."""
from __future__ import annotations

import json
import os
import secrets

import requests
from fastapi import Depends, Request

from . import repo, rules
from .config import settings
from .db import db
from .errors import ApiError
from .passwords import PBKDF2_ITERATIONS, hash_password, verify_password  # noqa: F401 (하위 호환 재노출)

DISCORD_API = "https://discord.com/api/v10"
DISCORD_AUTHORIZE = "https://discord.com/oauth2/authorize"


def discord_api_base() -> str:
    """Discord REST 베이스 URL — 테스트/모킹용 DISCORD_API_BASE 환경변수를 우선한다."""
    return (os.environ.get("DISCORD_API_BASE", "").strip() or DISCORD_API).rstrip("/")
OAUTH_SCOPES = "identify guilds.members.read"
CONSENT_VERSION = rules.CONSENT_VERSION


# ── 요청 정보 ────────────────────────────────────────────────────────────
def client_ip(request: Request) -> str:
    fwd = request.headers.get("x-forwarded-for")
    if fwd:
        return fwd.split(",")[0].strip()
    return request.client.host if request.client else "unknown"


def clean_next(next_url: str | None, default: str = "/hq") -> str:
    """오픈 리다이렉트 방지 — 사이트 내부 상대 경로만 허용."""
    if not next_url or not isinstance(next_url, str):
        return default
    if not next_url.startswith("/") or next_url.startswith("//") or "\\" in next_url:
        return default
    if "\r" in next_url or "\n" in next_url:
        return default
    return next_url


# ── 세션 사용자 ──────────────────────────────────────────────────────────
def _user_from_session(request: Request) -> dict | None:
    discord_id = request.session.get("discord_id")
    if not discord_id:
        return None
    with db() as conn:
        row = conn.execute("SELECT * FROM users WHERE discord_id = ?", (discord_id,)).fetchone()
        if row is None:
            request.session.pop("discord_id", None)
            return None
        return repo.serialize_user(row, conn)


def get_optional_user(request: Request) -> dict | None:
    return _user_from_session(request)


def require_user(user: dict | None = Depends(get_optional_user)) -> dict:
    if user is None:
        raise ApiError(401, "AUTH_REQUIRED", "로그인이 필요합니다.")
    return user


def require_perm(perm: str):
    """권한(capability) 기반 서버단 강제 검증 의존성."""

    def _dep(user: dict = Depends(require_user)) -> dict:
        if perm not in user.get("permissions", []):
            label = rules.PERMISSION_LABELS.get(perm, perm)
            need_tier = [t for t in rules.TIERS if rules.has_permission(t, perm)]
            raise ApiError(
                403,
                "PERMISSION_DENIED",
                f"'{label}' 권한이 필요합니다. (현재 권한: {user.get('tier_label', user.get('tier'))})",
                extra={
                    "required_permission": perm,
                    "required_tiers": need_tier,
                    "current_tier": user.get("tier"),
                },
            )
        return user

    return _dep


def require_tiers(*tiers: str):
    def _dep(user: dict = Depends(require_user)) -> dict:
        if (user.get("effective_tier") or user.get("tier")) not in tiers:
            raise ApiError(
                403,
                "PERMISSION_DENIED",
                "이 작업에 필요한 권한이 없습니다.",
                extra={"required_tiers": list(tiers), "current_tier": user.get("tier")},
            )
        return user

    return _dep


def self_member_row(conn, user: dict):
    """로그인 사용자와 연결된 명부 인원(본인)을 찾는다."""
    linked = user.get("linked_member_id")
    if linked:
        row = conn.execute("SELECT * FROM members WHERE id = ?", (linked,)).fetchone()
        if row is not None:
            return row
    if user.get("discord_id"):
        row = conn.execute("SELECT * FROM members WHERE discord_id = ?", (user["discord_id"],)).fetchone()
        if row is not None:
            return row
    return None


def has_pending_enlistment(conn, user: dict) -> bool:
    """처리 대기 중인 전입 신청이 이미 제출되어 있는지."""
    did = user.get("discord_id")
    if not did:
        return False
    row = conn.execute(
        "SELECT id FROM enlistments WHERE applicant_discord_id = ? AND status = 'pending'", (did,)
    ).fetchone()
    return row is not None


def needs_enlistment_registration(conn, user: dict) -> bool:
    """명부 미연결 + 대기 중 전입 신청도 없는 '완전 신규' Discord 로그인 사용자.

    이런 사용자는 /hq 대신 곧바로 계층형 전입 신청 페이지(/register)로 안내한다.
    전입 신청을 제출해 대기 중(pending)이거나 이미 명부에 연결된 사용자는 False.
    """
    if self_member_row(conn, user) is not None:
        return False
    return not has_pending_enlistment(conn, user)


# ── Discord OAuth2 ───────────────────────────────────────────────────────
def new_state() -> str:
    return secrets.token_urlsafe(24)


def build_authorize_url(state: str) -> str:
    params = {
        "client_id": settings.DISCORD_CLIENT_ID,
        "response_type": "code",
        "redirect_uri": settings.DISCORD_REDIRECT_URI,
        "scope": OAUTH_SCOPES,
        "state": state,
        "prompt": "consent",
    }
    return DISCORD_AUTHORIZE + "?" + "&".join(f"{k}={requests.utils.quote(str(v), safe='')}" for k, v in params.items())


def exchange_code(code: str) -> dict:
    resp = requests.post(
        f"{discord_api_base()}/oauth2/token",
        data={
            "client_id": settings.DISCORD_CLIENT_ID,
            "client_secret": settings.DISCORD_CLIENT_SECRET,
            "grant_type": "authorization_code",
            "code": code,
            "redirect_uri": settings.DISCORD_REDIRECT_URI,
        },
        headers={"Content-Type": "application/x-www-form-urlencoded"},
        timeout=15,
    )
    if resp.status_code != 200:
        raise ApiError(502, "DISCORD_TOKEN_FAILED", f"디스코드 토큰 교환에 실패했습니다. ({resp.status_code})")
    data = resp.json()
    token = data.get("access_token")
    if not token:
        raise ApiError(502, "DISCORD_TOKEN_FAILED", "디스코드 액세스 토큰이 응답에 없습니다.")
    return {"access_token": token, "scope": data.get("scope", "")}


def fetch_me(access_token: str) -> dict:
    resp = requests.get(
        f"{discord_api_base()}/users/@me",
        headers={"Authorization": f"Bearer {access_token}"},
        timeout=15,
    )
    if resp.status_code != 200:
        raise ApiError(502, "DISCORD_ME_FAILED", f"디스코드 사용자 정보를 가져오지 못했습니다. ({resp.status_code})")
    return resp.json()


def fetch_guild_member(access_token: str, guild_id: str) -> dict | None:
    """`/users/@me/guilds/{guild.id}/member` — 길드에 없으면 None."""
    resp = requests.get(
        f"{discord_api_base()}/users/@me/guilds/{guild_id}/member",
        headers={"Authorization": f"Bearer {access_token}"},
        timeout=15,
    )
    if resp.status_code == 200:
        return resp.json()
    if resp.status_code in (403, 404):
        return None
    raise ApiError(502, "DISCORD_GUILD_FAILED", f"디스코드 서버 멤버십 확인에 실패했습니다. ({resp.status_code})")


def role_ids_for_tier(conn, tier: str) -> set[str]:
    """DB role_mappings + 환경변수 DISCORD_*_ROLE_IDS 합집합."""
    ids = set(str(x) for x in settings.env_role_ids(tier))
    for r in conn.execute("SELECT discord_role_id FROM role_mappings WHERE tier = ?", (tier,)).fetchall():
        ids.add(str(r["discord_role_id"]))
    return ids


def resolve_tier(conn, discord_id: str, guild_role_ids: list[str], in_guild: bool) -> str:
    """5단계 권한 판정 — 운영자 ID > 총관리자 > 대대장 > 중대장 > 인사과 > 단원."""
    if settings.DISCORD_OWNER_ID and str(discord_id) == str(settings.DISCORD_OWNER_ID):
        return "admin"
    role_set = set(str(r) for r in guild_role_ids)
    for tier in rules.TIER_PRIORITY:
        if tier == "member":
            continue
        if role_set & role_ids_for_tier(conn, tier):
            return tier
    return "member"


def upsert_user(
    conn,
    *,
    discord_id: str,
    username: str,
    global_name: str | None,
    avatar: str | None,
    guild_nick: str | None,
    in_guild: bool,
    guild_roles: list[str],
    tier: str,
    is_demo: bool = False,
    linked_member_id: int | None = None,
) -> dict:
    now = rules.iso(rules.now_utc())
    row = conn.execute("SELECT * FROM users WHERE discord_id = ?", (discord_id,)).fetchone()
    if row is None:
        conn.execute(
            "INSERT INTO users(discord_id, username, global_name, avatar, guild_nick, in_guild, guild_roles, tier, "
            "linked_member_id, is_demo, created_at, last_login_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                discord_id, username, global_name, avatar, guild_nick, 1 if in_guild else 0,
                json.dumps(guild_roles), tier, linked_member_id, 1 if is_demo else 0, now, now,
            ),
        )
    else:
        conn.execute(
            "UPDATE users SET username=?, global_name=?, avatar=?, guild_nick=?, in_guild=?, guild_roles=?, "
            "tier=?, linked_member_id=?, last_login_at=? WHERE discord_id=?",
            (
                username, global_name, avatar, guild_nick, 1 if in_guild else 0,
                json.dumps(guild_roles), tier,
                linked_member_id if linked_member_id is not None else row["linked_member_id"],
                now, discord_id,
            ),
        )
    row = conn.execute("SELECT * FROM users WHERE discord_id = ?", (discord_id,)).fetchone()
    return repo.serialize_user(row, conn)


# ── 로컬 계정 비밀번호 해시 (PBKDF2-HMAC-SHA256 + 랜덤 솔트) ─────────────
# 구현은 app/passwords.py 에 있으며, 위에서 hash_password / verify_password 를 재노출한다.


# ── DEMO 로그인 (초기 시드 1명: 총관리자 玄雪) ──────────────────────────
# 나머지 역할은 회원가입(/register) → 총관리자 권한 부여로 실제 계정을 만들어 사용합니다.
DEMO_ACCOUNTS = {
    "admin": {
        "discord_id": "demo-admin",
        "username": "demo_admin",
        "global_name": "玄雪 (데모 총관리자)",
        "guild_nick": "玄雪",
        "tier": "admin",
        "linked_member_id": 1,
        "blurb": "초기 시드 유일 인원 · 전체 권한 · 역할/권한 매핑 · 감사 로그 · 접속 기록",
        "icon": "★",
    },
}


def demo_login(request: Request, tier: str = "admin", next_url: str | None = None) -> dict:
    if not settings.DEMO_MODE:
        raise ApiError(403, "DEMO_DISABLED", "DEMO_MODE가 꺼져 있어 데모 로그인을 사용할 수 없습니다.")
    if tier not in DEMO_ACCOUNTS:
        raise ApiError(400, "INVALID_TIER", "데모 로그인은 총관리자(admin)만 지원합니다. 다른 역할은 회원가입 후 권한을 부여받으세요.")
    acc = DEMO_ACCOUNTS[tier]
    ip, ua = client_ip(request), request.headers.get("user-agent", "")
    with db() as conn:
        user = upsert_user(
            conn,
            discord_id=acc["discord_id"],
            username=acc["username"],
            global_name=acc["global_name"],
            avatar=None,
            guild_nick=acc["guild_nick"],
            in_guild=True,
            guild_roles=[],
            tier=acc["tier"],
            is_demo=True,
            linked_member_id=acc["linked_member_id"],
        )
        repo.login_log(conn, user, "login", ip, ua, detail=f"DEMO_MODE 데모 로그인 · {tier}")
        repo.audit(conn, user, "auth.login.demo", "user", user["id"], {"tier": tier}, ip)
    request.session["discord_id"] = acc["discord_id"]
    target = clean_next(next_url, "/hq")
    if not user["consented_at"]:
        target = "/consent?next=" + requests.utils.quote(target, safe="")
    return {"user": user, "redirect": target}
