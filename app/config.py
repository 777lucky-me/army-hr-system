"""환경 설정 로더 (.env + 환경변수) — 대한민국 육군 인사행정체계 v2.

외부 의존성 없이 .env 파일을 직접 읽어 os.environ 에 반영합니다.
이미 환경변수로 설정된 값이 있으면 그 값을 우선합니다.

5단계 RBAC 역할 매핑 환경변수
  DISCORD_ADMIN_ROLE_IDS        → 총관리자 / 사단장 (admin)
  DISCORD_BATTALION_CMD_ROLE_IDS → 대대장 (battalion_cmd)
  DISCORD_COMPANY_CMD_ROLE_IDS  → 중대장 (company_cmd)
  DISCORD_HR_ROLE_IDS           → 인사과 (hr)
"""
from __future__ import annotations

import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent


def _load_dotenv(path: Path) -> None:
    if not path.exists():
        return
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return
    for raw in lines:
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in ('"', "'"):
            value = value[1:-1]
        if key and key not in os.environ:
            os.environ[key] = value


_load_dotenv(BASE_DIR / ".env")

# 초기 총관리자 로컬 계정(玄雪 · ggcro101) 로그인용 PBKDF2 해시.
# ADMIN_PASSWORD_HASH(명시) · ADMIN_PASSWORD(평문 환경변수) 둘 다 없을 때만 폴백으로 쓴다.
# (평문 비밀번호는 코드·저장소·render.yaml 어디에도 두지 않는다.)
DEFAULT_ADMIN_PASSWORD_HASH = (
    "pbkdf2_sha256$200000$02ce0fbfab5fac7622fbd2b08a0f5a59$"
    "863728da5042ceb47b178e3137977fc097a9c7a2ce9f8c50164b1d633b6f21b2"
)


def _env(name: str, default: str = "") -> str:
    return (os.environ.get(name) or default).strip()


def _env_bool(name: str, default: bool | None = None) -> bool | None:
    raw = os.environ.get(name)
    if raw is None or raw.strip() == "":
        return default
    return raw.strip().lower() in ("1", "true", "yes", "on", "y")


def _id_list(name: str) -> list[str]:
    raw = _env(name)
    return [part.strip() for part in raw.split(",") if part.strip()]


class Settings:
    def __init__(self) -> None:
        self.BASE_DIR = BASE_DIR
        self.DISCORD_CLIENT_ID = _env("DISCORD_CLIENT_ID")
        self.DISCORD_CLIENT_SECRET = _env("DISCORD_CLIENT_SECRET")
        self.DISCORD_REDIRECT_URI = _env(
            "DISCORD_REDIRECT_URI", "http://localhost:8000/auth/discord/callback"
        )
        self.DISCORD_GUILD_ID = _env("DISCORD_GUILD_ID")
        self.DISCORD_OWNER_ID = _env("DISCORD_OWNER_ID")
        # ── 디스코드 봇 개인 DM 알림 (varok.io 스타일 임베드) ──
        # 봇 토큰은 Render Environment(DISCORD_BOT_TOKEN, sync:false)에서만 입력한다.
        # 비어 있으면 봇 알림은 조용히 꺼진 상태로 동작한다 (/healthz bot_notify_ready: false).
        self.DISCORD_BOT_TOKEN = _env("DISCORD_BOT_TOKEN")
        # 임베드 [바로가기](SITE_URL/hq) 링크에 쓰는 사이트 주소
        self.SITE_URL = (_env("SITE_URL", "https://army-hr-web.onrender.com") or "https://army-hr-web.onrender.com").rstrip("/")
        self.SESSION_SECRET = _env("SESSION_SECRET", "dev-insecure-session-secret-change-me")
        self.PORT = int(_env("PORT", "8000") or "8000")
        self.SESSION_COOKIE = _env("SESSION_COOKIE", "army_hr_session")
        db_path = _env("DB_PATH", "data/army_hr.db")
        path = Path(db_path)
        if not path.is_absolute():
            path = BASE_DIR / path
        self.DB_PATH = str(path)

        # ── 영구 저장소 — Neon Postgres (선택) ──
        # DATABASE_URL 이 비어 있지 않으면 Postgres(Neon) 를 쓰고, 비어 있으면 기존 SQLite(DB_PATH) 를 쓴다.
        # Render 무료 플랜은 슬립(spin-down) 시 로컬 SQLite 파일이 사라지므로 영구 보존에는 Neon 연결 문자열을 쓴다.
        # 실제 연결 문자열은 render.yaml·저장소에 평문으로 적지 않고 Render Environment 에서만 입력한다.
        #   예: postgresql://<user>:<password>@<host>/<db>?sslmode=require
        self.DATABASE_URL = _env("DATABASE_URL", "")

        # ── 5단계 역할 티어 ↔ 디스코드 길드 역할 ID 매핑 ──
        self.DISCORD_ADMIN_ROLE_IDS = _id_list("DISCORD_ADMIN_ROLE_IDS")
        self.DISCORD_BATTALION_CMD_ROLE_IDS = _id_list("DISCORD_BATTALION_CMD_ROLE_IDS")
        self.DISCORD_COMPANY_CMD_ROLE_IDS = _id_list("DISCORD_COMPANY_CMD_ROLE_IDS")
        self.DISCORD_HR_ROLE_IDS = _id_list("DISCORD_HR_ROLE_IDS")

        # DEMO_MODE: 기본 false (명시적으로 true 일 때만 데모 버튼·데모 로그인 허용)
        explicit_demo = _env_bool("DEMO_MODE", None)
        self.DEMO_MODE = bool(explicit_demo) if explicit_demo is not None else False

        # ── 총관리자 전용 로컬 계정(玄雪 · ggcro101) — 환경변수에서만 비밀번호를 받는다 ──
        # 비밀번호 평문은 코드·저장소·render.yaml 어디에도 하드코딩하지 않는다.
        #   ADMIN_LOGIN_ID       : 로그인 아이디 (기본 ggcro101)
        #   ADMIN_PASSWORD       : 운영(Render Environment)에서 입력하는 평문 비밀번호 → PBKDF2 해시로 저장
        #   ADMIN_PASSWORD_HASH  : 선택 — 미리 만든 PBKDF2 해시(pbkdf2_sha256$iter$salt$hash)로 직접 지정
        self.ADMIN_LOGIN_ID = _env("ADMIN_LOGIN_ID", "ggcro101") or "ggcro101"
        self.ADMIN_PASSWORD = os.environ.get("ADMIN_PASSWORD") or ""
        # 우선순위: ADMIN_PASSWORD_HASH(명시) > ADMIN_PASSWORD(평문 → 해시 저장) > 초기 기본 해시(DEFAULT_ADMIN_PASSWORD_HASH).
        # ADMIN_PASSWORD 가 설정돼 있으면 기본 해시가 이를 가리지 않도록, 명시 여부를 따로 보관한다.
        self.ADMIN_PASSWORD_HASH_EXPLICIT = _env("ADMIN_PASSWORD_HASH")
        self.ADMIN_PASSWORD_HASH = self.ADMIN_PASSWORD_HASH_EXPLICIT or DEFAULT_ADMIN_PASSWORD_HASH

        cookie_secure = _env_bool("COOKIE_SECURE", None)
        if cookie_secure is None:
            cookie_secure = self.DISCORD_REDIRECT_URI.startswith("https://")
        self.COOKIE_SECURE = bool(cookie_secure)

    @property
    def db_backend(self) -> str:
        """DATABASE_URL 이 설정되면 postgres, 비어 있으면 sqlite."""
        return "postgres" if self.DATABASE_URL else "sqlite"

    @property
    def oauth_ready(self) -> bool:
        return bool(self.DISCORD_CLIENT_ID and self.DISCORD_CLIENT_SECRET)

    @property
    def bot_notify_ready(self) -> bool:
        return bool(self.DISCORD_BOT_TOKEN)

    @property
    def session_secret_safe(self) -> bool:
        return self.SESSION_SECRET not in (
            "",
            "dev-insecure-session-secret-change-me",
        ) and len(self.SESSION_SECRET) >= 16

    def env_role_ids(self, tier: str) -> list[str]:
        return {
            "admin": self.DISCORD_ADMIN_ROLE_IDS,
            "battalion_cmd": self.DISCORD_BATTALION_CMD_ROLE_IDS,
            "company_cmd": self.DISCORD_COMPANY_CMD_ROLE_IDS,
            "hr": self.DISCORD_HR_ROLE_IDS,
        }.get(tier, [])


settings = Settings()
