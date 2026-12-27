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
        self.SESSION_SECRET = _env("SESSION_SECRET", "dev-insecure-session-secret-change-me")
        self.PORT = int(_env("PORT", "8000") or "8000")
        self.SESSION_COOKIE = _env("SESSION_COOKIE", "army_hr_session")
        db_path = _env("DB_PATH", "data/army_hr.db")
        path = Path(db_path)
        if not path.is_absolute():
            path = BASE_DIR / path
        self.DB_PATH = str(path)

        # ── 5단계 역할 티어 ↔ 디스코드 길드 역할 ID 매핑 ──
        self.DISCORD_ADMIN_ROLE_IDS = _id_list("DISCORD_ADMIN_ROLE_IDS")
        self.DISCORD_BATTALION_CMD_ROLE_IDS = _id_list("DISCORD_BATTALION_CMD_ROLE_IDS")
        self.DISCORD_COMPANY_CMD_ROLE_IDS = _id_list("DISCORD_COMPANY_CMD_ROLE_IDS")
        self.DISCORD_HR_ROLE_IDS = _id_list("DISCORD_HR_ROLE_IDS")

        # DEMO_MODE: 명시값 우선, 비어 있으면 OAuth 자격증명이 없을 때만 자동 true
        explicit_demo = _env_bool("DEMO_MODE", None)
        oauth_ready = bool(self.DISCORD_CLIENT_ID and self.DISCORD_CLIENT_SECRET)
        if explicit_demo is None:
            self.DEMO_MODE = not oauth_ready
        else:
            self.DEMO_MODE = bool(explicit_demo)

        cookie_secure = _env_bool("COOKIE_SECURE", None)
        if cookie_secure is None:
            cookie_secure = self.DISCORD_REDIRECT_URI.startswith("https://")
        self.COOKIE_SECURE = bool(cookie_secure)

    @property
    def oauth_ready(self) -> bool:
        return bool(self.DISCORD_CLIENT_ID and self.DISCORD_CLIENT_SECRET)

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
