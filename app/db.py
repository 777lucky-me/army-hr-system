"""DB 연결·스키마·초기 시드 (v2).

DATABASE_URL 이 설정되면 PostgreSQL(Neon) — app.pg_compat 래퍼로 sqlite3 스타일 그대로 사용,
비어 있으면 기존처럼 SQLite(DB_PATH) 를 쓴다.
"""
from __future__ import annotations

import sqlite3
import sys
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path

from . import passwords, rules, seed_data
from .config import settings

KST = timezone(timedelta(hours=9))


def utc_iso(dt: datetime | None = None) -> str:
    dt = dt or datetime.now(timezone.utc)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc).isoformat(timespec="seconds")


def now_utc_iso() -> str:
    return utc_iso()


SCHEMA = """
CREATE TABLE IF NOT EXISTS units (
  id INTEGER PRIMARY KEY,
  slug TEXT UNIQUE NOT NULL,
  name TEXT NOT NULL,
  name_en TEXT,
  parent_id INTEGER REFERENCES units(id),
  kind TEXT NOT NULL,
  sort_order INTEGER NOT NULL DEFAULT 0,
  description TEXT
);
CREATE TABLE IF NOT EXISTS positions (
  id INTEGER PRIMARY KEY,
  name TEXT NOT NULL UNIQUE,
  category TEXT NOT NULL,
  scope TEXT NOT NULL,
  rank_hint TEXT,
  sort_order INTEGER NOT NULL DEFAULT 0,
  description TEXT
);
CREATE TABLE IF NOT EXISTS members (
  id INTEGER PRIMARY KEY,
  display_name TEXT NOT NULL,
  server_nickname TEXT,
  server_tag TEXT,
  discord_handle TEXT,
  discord_id TEXT,
  verification_nickname TEXT,
  verification_evidence TEXT,
  joined_at TEXT,
  status TEXT NOT NULL DEFAULT 'active',
  rank TEXT,
  position_id INTEGER REFERENCES positions(id),
  unit_id INTEGER REFERENCES units(id),
  note TEXT,
  created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS notices (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  title TEXT NOT NULL,
  body TEXT NOT NULL,
  category TEXT NOT NULL DEFAULT '육군 본부',
  author TEXT NOT NULL,
  published INTEGER NOT NULL DEFAULT 1,
  pinned INTEGER NOT NULL DEFAULT 0,
  created_at TEXT NOT NULL,
  updated_at TEXT
);
CREATE TABLE IF NOT EXISTS points_ledger (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  member_id INTEGER NOT NULL REFERENCES members(id),
  delta INTEGER NOT NULL,
  reason TEXT NOT NULL,
  category TEXT NOT NULL DEFAULT '활동',
  granted_by TEXT NOT NULL,
  created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_points_member_time ON points_ledger(member_id, created_at);
CREATE TABLE IF NOT EXISTS promotions (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  member_id INTEGER NOT NULL REFERENCES members(id),
  from_rank TEXT NOT NULL,
  to_rank TEXT NOT NULL,
  steps INTEGER NOT NULL,
  period_id TEXT NOT NULL,
  reason TEXT,
  status TEXT NOT NULL DEFAULT 'pending',
  requested_by TEXT NOT NULL,
  created_at TEXT NOT NULL,
  recommended_by TEXT,
  recommended_at TEXT,
  recommend_note TEXT,
  reviewed_by TEXT,
  reviewed_at TEXT,
  review_note TEXT
);
CREATE INDEX IF NOT EXISTS idx_promo_member_period ON promotions(member_id, period_id);
CREATE TABLE IF NOT EXISTS leaves (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  member_id INTEGER NOT NULL REFERENCES members(id),
  type TEXT NOT NULL,
  start_date TEXT NOT NULL,
  end_date TEXT,
  reason TEXT,
  status TEXT NOT NULL DEFAULT 'pending',
  requested_by TEXT NOT NULL,
  created_at TEXT NOT NULL,
  reviewed_by TEXT,
  reviewed_at TEXT,
  review_note TEXT
);
CREATE TABLE IF NOT EXISTS enlistments (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  applicant_user_id INTEGER REFERENCES users(id),
  applicant_discord_id TEXT,
  applicant_name TEXT NOT NULL,
  discord_handle TEXT,
  desired_unit_id INTEGER REFERENCES units(id),
  battalion TEXT,
  company TEXT,
  desired_position_id INTEGER REFERENCES positions(id),
  desired_rank TEXT,
  note TEXT,
  status TEXT NOT NULL DEFAULT 'pending',
  reviewed_by TEXT,
  reviewed_at TEXT,
  review_note TEXT,
  created_member_id INTEGER,
  created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS recommendations (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  member_id INTEGER NOT NULL REFERENCES members(id),
  kind TEXT NOT NULL,
  reason TEXT NOT NULL,
  detail TEXT,
  recommended_by TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'pending',
  reviewed_by TEXT,
  reviewed_at TEXT,
  review_note TEXT,
  created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS bans (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  member_id INTEGER REFERENCES members(id),
  name TEXT NOT NULL,
  discord_handle TEXT,
  reason TEXT NOT NULL,
  detail TEXT,
  status TEXT NOT NULL DEFAULT 'active',
  banned_by TEXT NOT NULL,
  banned_at TEXT NOT NULL,
  released_by TEXT,
  released_at TEXT,
  release_note TEXT
);
CREATE TABLE IF NOT EXISTS audit_logs (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  actor_discord_id TEXT,
  actor_name TEXT,
  actor_tier TEXT,
  action TEXT NOT NULL,
  target_type TEXT,
  target_id TEXT,
  detail TEXT,
  ip TEXT,
  created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_audit_time ON audit_logs(created_at);
CREATE TABLE IF NOT EXISTS users (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  discord_id TEXT UNIQUE NOT NULL,
  username TEXT NOT NULL,
  global_name TEXT,
  avatar TEXT,
  guild_nick TEXT,
  in_guild INTEGER NOT NULL DEFAULT 0,
  guild_roles TEXT,
  tier TEXT NOT NULL DEFAULT 'member',
  linked_member_id INTEGER REFERENCES members(id),
  auth_type TEXT NOT NULL DEFAULT 'discord',
  password_hash TEXT,
  consented_at TEXT,
  consent_version TEXT,
  is_demo INTEGER NOT NULL DEFAULT 0,
  created_at TEXT NOT NULL,
  last_login_at TEXT
);
CREATE TABLE IF NOT EXISTS login_logs (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  user_id INTEGER REFERENCES users(id),
  discord_id TEXT,
  username TEXT,
  action TEXT NOT NULL,
  ip TEXT,
  user_agent TEXT,
  detail TEXT,
  created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_login_time ON login_logs(created_at);
CREATE TABLE IF NOT EXISTS role_mappings (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  tier TEXT NOT NULL,
  discord_role_id TEXT NOT NULL,
  label TEXT,
  created_at TEXT NOT NULL,
  UNIQUE(tier, discord_role_id)
);
CREATE TABLE IF NOT EXISTS meta (
  key TEXT PRIMARY KEY,
  value TEXT
);
"""


def is_postgres() -> bool:
    return settings.db_backend == "postgres"


def connect():
    """DB 연결 — DATABASE_URL 이 있으면 Postgres(pg_compat 래퍼), 없으면 SQLite."""
    if is_postgres():
        from . import pg_compat

        return pg_compat.connect(settings.DATABASE_URL)
    conn = sqlite3.connect(settings.DB_PATH, timeout=15)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


@contextmanager
def db():
    conn = connect()
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def init_db() -> None:
    """스키마 생성 + idempotent 편제/컬럼 마이그레이션 + 최초 시드 + 환경변수 역할 매핑 동기화."""
    if not is_postgres():
        Path(settings.DB_PATH).parent.mkdir(parents=True, exist_ok=True)
    conn = connect()
    try:
        conn.executescript(SCHEMA)
        # 기존 라이브 DB(SQLite·PostgreSQL) 호환: 새 컬럼 추가는 매 기동마다 존재 여부를 확인해 멱등 처리.
        _migrate_columns(conn)
        # 편제/보직은 기동마다 시드 기준으로 멱등 동기화한다(제3보병사단 · 군사경찰단 분리, 소대 제거).
        _sync_org(conn)
        row = conn.execute("SELECT value FROM meta WHERE key='seed_version'").fetchone()
        if row is None or row["value"] != seed_data.SEED_VERSION:
            _seed(conn)
            conn.execute(
                "INSERT INTO meta(key, value) VALUES('seed_version', ?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (seed_data.SEED_VERSION,),
            )
        _sync_owner_member_discord(conn)
        _sync_env_role_mappings(conn)
        _sync_admin_account(conn)
        if is_postgres():
            # 명시적 id 시드 후 SERIAL 시퀀스를 MAX(id)+1 로 맞춘다(새 INSERT id 충돌 방지).
            from . import pg_compat

            pg_compat.sync_sequences(conn)
        conn.commit()
    finally:
        conn.close()


# ── 기존 라이브 DB 호환 마이그레이션 (멱등) ───────────────────────────────
def _table_columns(conn, table: str) -> set[str]:
    if is_postgres():
        rows = conn.execute(
            "SELECT column_name FROM information_schema.columns "
            "WHERE table_name = ? AND table_schema = current_schema()",
            (table,),
        ).fetchall()
        return {str(r["column_name"]) for r in rows}
    rows = conn.execute(f"PRAGMA table_info({table})").fetchall()
    return {str(r["name"]) for r in rows}


def _migrate_columns(conn) -> None:
    """enlistments 계층 컬럼(battalion · company)을 기존 DB에도 안전하게 추가한다."""
    cols = _table_columns(conn, "enlistments")
    if "battalion" not in cols:
        conn.execute("ALTER TABLE enlistments ADD COLUMN battalion TEXT")
    if "company" not in cols:
        conn.execute("ALTER TABLE enlistments ADD COLUMN company TEXT")


def _unit_chain_rows(conn, unit_id: int):
    """루트 → 해당 부대 순서의 units 행 목록."""
    chain = []
    seen: set[int] = set()
    cur = unit_id
    while cur is not None and cur not in seen:
        seen.add(cur)
        row = conn.execute("SELECT * FROM units WHERE id = ?", (cur,)).fetchone()
        if row is None:
            break
        chain.append(row)
        cur = row["parent_id"]
    chain.reverse()
    return chain


def _derive_enlist_path(conn, unit_id):
    """부대 id → {top, battalion, company} 이름(없으면 None). 잘못된 편제면 None."""
    if unit_id is None:
        return None
    chain = _unit_chain_rows(conn, int(unit_id))
    if len(chain) < 2 or chain[0]["kind"] != "root":
        return None
    top = chain[1] if chain[1]["kind"] in seed_data.SELECTABLE_TOP_KINDS else None
    bat = next((r for r in chain if r["kind"] in seed_data.BATTALION_STEP_KINDS), None)
    com = next((r for r in chain if r["kind"] == "company"), None)
    return {
        "top": top["name"] if top is not None else None,
        "battalion": bat["name"] if bat is not None else None,
        "company": com["name"] if com is not None else None,
    }


def _sync_org(conn) -> None:
    """seed_data 기준으로 보직·편제를 멱등 업서트하고, 구 소대(platoon) 편제를 안전하게 제거한다.

    · 제3보병사단(id=3)과 군사경찰단(id=5)을 대한민국 육군(id=1) 직계 독립 부대로 분리
    · 소대(platoon) 부대·보직 제거: 소속 인원/전입 신청은 상위 중대·기본 보직으로 흡수
    · 기존 members(玄雪 id=1 포함)·users·외래키는 그대로 보존
    """
    # 1) 보직 업서트
    for rid, name, category, scope, rank_hint, sort_order, desc in seed_data.POSITIONS:
        exists = conn.execute("SELECT id FROM positions WHERE id = ?", (rid,)).fetchone()
        if exists is None:
            conn.execute(
                "INSERT INTO positions(id, name, category, scope, rank_hint, sort_order, description) "
                "VALUES(?,?,?,?,?,?,?)",
                (rid, name, category, scope, rank_hint, sort_order, desc),
            )
        else:
            conn.execute(
                "UPDATE positions SET name=?, category=?, scope=?, rank_hint=?, sort_order=?, description=? WHERE id=?",
                (name, category, scope, rank_hint, sort_order, desc, rid),
            )
    # 2) 부대 업서트 (제3보병사단 · 군사경찰단 독립 최상위 + 대대·중대 편제)
    for uid, slug, name, name_en, parent, kind, sort_order, desc in seed_data.UNITS:
        exists = conn.execute("SELECT id FROM units WHERE id = ?", (uid,)).fetchone()
        if exists is None:
            conn.execute(
                "INSERT INTO units(id, slug, name, name_en, parent_id, kind, sort_order, description) "
                "VALUES(?,?,?,?,?,?,?,?)",
                (uid, slug, name, name_en, parent, kind, sort_order, desc),
            )
        else:
            conn.execute(
                "UPDATE units SET slug=?, name=?, name_en=?, parent_id=?, kind=?, sort_order=?, description=? "
                "WHERE id=?",
                (slug, name, name_en, parent, kind, sort_order, desc, uid),
            )
    # 3) 구 소대(platoon) 부대 제거 — 인원/전입 신청은 소속 중대로 흡수
    for old_id, new_id in seed_data.LEGACY_PLATOON_UNIT_PARENTS.items():
        conn.execute("UPDATE members SET unit_id = ? WHERE unit_id = ?", (new_id, old_id))
        conn.execute("UPDATE enlistments SET desired_unit_id = ? WHERE desired_unit_id = ?", (new_id, old_id))
        conn.execute("DELETE FROM units WHERE id = ?", (old_id,))
    # 4) 구 소대급 보직 제거 — 사용 중인 인원/신청은 기본 보직(일반병)으로 흡수
    for pid in seed_data.LEGACY_PLATOON_POSITION_IDS:
        conn.execute("UPDATE members SET position_id = ? WHERE position_id = ?", (seed_data.FALLBACK_POSITION_ID, pid))
        conn.execute("UPDATE enlistments SET desired_position_id = ? WHERE desired_position_id = ?", (seed_data.FALLBACK_POSITION_ID, pid))
        conn.execute("DELETE FROM positions WHERE id = ?", (pid,))
    # 5) 기존 전입 신청의 계층 컬럼(battalion · company) 백필(비어 있을 때만)
    rows = conn.execute("SELECT id, desired_unit_id, battalion, company FROM enlistments").fetchall()
    for r in rows:
        if r["desired_unit_id"] is None:
            continue
        path = _derive_enlist_path(conn, r["desired_unit_id"])
        if path is None:
            continue
        bat = r["battalion"] or path["battalion"]
        com = r["company"] or path["company"]
        if bat != r["battalion"] or com != r["company"]:
            conn.execute("UPDATE enlistments SET battalion=?, company=? WHERE id=?", (bat, com, r["id"]))


def _sync_owner_member_discord(conn) -> None:
    """DISCORD_OWNER_ID(실제 숫자 ID)로 총관리자 玄雪(member id=1)의 디스코드 ID를 자동 보완.

    · 비어 있거나 local:* 일 때만, 다른 멤버가 같은 디스코드 ID 를 쓰고 있지 않을 때만 채운다.
    · 봇 DM(진급 승인·포인트 등)이 玄雪 본인에게도 도달하도록 한다.
    """
    owner_id = (settings.DISCORD_OWNER_ID or "").strip()
    if not owner_id:
        return
    row = conn.execute("SELECT id, discord_id FROM members WHERE id = 1").fetchone()
    if row is None:
        return
    current = (row["discord_id"] or "").strip()
    if current == owner_id:
        return
    if current and not current.startswith("local:"):
        return
    other = conn.execute("SELECT id FROM members WHERE discord_id = ? AND id != 1", (owner_id,)).fetchone()
    if other is not None:
        return
    conn.execute("UPDATE members SET discord_id = ? WHERE id = 1", (owner_id,))


def _env_admin_hash_explicit() -> str:
    """환경변수 ADMIN_PASSWORD_HASH 로 명시 지정한 해시(기본 해시 폴백과 구분)."""
    return getattr(settings, "ADMIN_PASSWORD_HASH_EXPLICIT", "") or ""


def _sync_admin_account(conn) -> None:
    """총관리자 전용 로컬 계정(玄雪 · j.fxz)을 환경변수 설정으로 생성·동기화한다.

    · ADMIN_LOGIN_ID (기본 ggcro101) / ADMIN_PASSWORD / ADMIN_PASSWORD_HASH
    · member 玄雪 계정(id=1)에 연결된 admin 티어 로컬 계정, 약관 동의 자동 완료
    · 비밀번호 평문은 절대 코드에 저장하지 않으며, 해시(pbkdf2_sha256$)만 DB에 저장
    · 우선순위: ADMIN_PASSWORD_HASH(명시) > ADMIN_PASSWORD > 초기 기본 해시(DEFAULT_ADMIN_PASSWORD_HASH)
      (환경변수 둘 다 없으면 저장된 해시가 있을 때 유지하고, 없을 때만 기본 해시로 폴백 + 경고)
    """
    login_id = (settings.ADMIN_LOGIN_ID or "ggcro101").strip()
    env_pw = settings.ADMIN_PASSWORD or ""
    explicit_hash = (_env_admin_hash_explicit() or "").strip()
    fallback_hash = (settings.ADMIN_PASSWORD_HASH or "").strip()

    member = conn.execute(
        "SELECT id FROM members WHERE discord_handle = 'j.fxz' OR display_name LIKE '玄雪%' ORDER BY id LIMIT 1"
    ).fetchone()
    member_id = member["id"] if member is not None else 1

    now = now_utc_iso()
    local_discord_id = "local:" + login_id
    row = conn.execute("SELECT * FROM users WHERE discord_id = ?", (local_discord_id,)).fetchone()
    stored_hash = row["password_hash"] if row is not None else None

    desired_hash: str | None = stored_hash
    fp_row = conn.execute("SELECT value FROM meta WHERE key = 'admin_password_fp'").fetchone()
    prev_fp = fp_row["value"] if fp_row is not None else None
    new_fp: str | None = None

    if explicit_hash:
        if passwords.is_valid_hash(explicit_hash):
            desired_hash = explicit_hash
        else:
            print("[army-hr] 경고: ADMIN_PASSWORD_HASH 형식이 올바르지 않습니다 "
                  "(pbkdf2_sha256$iter$salt$hash 형식이어야 함) — 무시합니다.", file=sys.stderr)
    elif env_pw:
        fp = passwords.password_fingerprint(env_pw)
        if stored_hash is None or prev_fp != fp:
            desired_hash = passwords.hash_password(env_pw)
            new_fp = fp
        else:
            # 환경변수 비밀번호가 그대로면, 화면에서 변경한 비밀번호를 유지한다.
            desired_hash = stored_hash
    else:
        # ADMIN_PASSWORD / ADMIN_PASSWORD_HASH 미지정 → 저장된 해시(화면에서 바꾼 비번 포함)가 있으면
        # 그대로 두고, 없으면 초기 기본 해시(DEFAULT_ADMIN_PASSWORD_HASH)로 폴백한다.
        if not stored_hash and passwords.is_valid_hash(fallback_hash):
            desired_hash = fallback_hash
        print("[army-hr] 경고: ADMIN_PASSWORD / ADMIN_PASSWORD_HASH 가 설정되지 않아 "
              f"초기 기본 해시로 총관리자 로컬 계정({login_id})을 유지합니다. "
              "Render → Environment 에 ADMIN_PASSWORD 를 설정하십시오.", file=sys.stderr)

    if row is None:
        conn.execute(
            "INSERT INTO users(discord_id, username, global_name, avatar, guild_nick, in_guild, guild_roles, tier, "
            "linked_member_id, auth_type, password_hash, consented_at, consent_version, is_demo, created_at, last_login_at) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                local_discord_id, login_id, "玄雪", None, "玄雪", 1, "[]", "admin",
                member_id, "local", desired_hash, now, rules.CONSENT_VERSION, 0, now, None,
            ),
        )
    else:
        consent_at = row["consented_at"] or now
        conn.execute(
            "UPDATE users SET username=?, global_name=?, guild_nick=?, in_guild=1, tier='admin', linked_member_id=?, "
            "auth_type='local', password_hash=?, consented_at=?, consent_version=?, is_demo=0 WHERE id=?",
            (login_id, "玄雪", "玄雪", member_id, desired_hash, consent_at, rules.CONSENT_VERSION, row["id"]),
        )
        # 같은 아이디로 잘못 만들어진 중복 로컬 계정이 있으면 정리(이 계정으로 통일)
        conn.execute(
            "DELETE FROM users WHERE id != ? AND auth_type='local' AND lower(username) = lower(?)",
            (row["id"], login_id),
        )
    if new_fp:
        conn.execute(
            "INSERT INTO meta(key, value) VALUES('admin_password_fp', ?) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            (new_fp,),
        )


def _sync_env_role_mappings(conn: sqlite3.Connection) -> None:
    """환경변수의 DISCORD_*_ROLE_IDS 를 role_mappings 에 반영(이미 있으면 유지)."""
    now = now_utc_iso()
    for tier in seed_data.ROLE_MAPPING_TIERS:
        for rid in settings.env_role_ids(tier):
            conn.execute(
                "INSERT OR IGNORE INTO role_mappings(tier, discord_role_id, label, created_at) VALUES(?,?,?,?)",
                (tier, str(rid), "ENV", now),
            )


def _seed(conn: sqlite3.Connection) -> None:
    """초기 시드(구성원 玄雪 1명 · 공지 2건). 보직·편제는 _sync_org 가 항상 멱등 동기화한다."""
    now = now_utc_iso()
    for (mid, display_name, nickname, tag, handle, verif, evidence, joined,
         rank, position_id, unit_id, note) in seed_data.MEMBERS:
        conn.execute(
            "INSERT OR IGNORE INTO members(id, display_name, server_nickname, server_tag, discord_handle, "
            "verification_nickname, verification_evidence, joined_at, status, rank, position_id, unit_id, note, created_at) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (mid, display_name, nickname, tag, handle, verif, evidence, joined,
             "active", rank, position_id, unit_id, note, now),
        )
    existing = conn.execute("SELECT COUNT(*) AS c FROM notices").fetchone()["c"]
    if existing == 0:
        for n in seed_data.NOTICES:
            conn.execute(
                "INSERT INTO notices(title, body, category, author, published, pinned, created_at) "
                "VALUES(?,?,?,?,?,?,?)",
                (n["title"], n["body"], n["category"], n["author"], n["published"], n["pinned"], n["created_at"]),
            )
