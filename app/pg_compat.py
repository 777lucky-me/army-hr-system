"""PostgreSQL(Neon) 연결을 sqlite3 스타일로 감싸는 얇은 호환 래퍼.

앱 코드 전체는 sqlite3 스타일(`?` 자리표시자 · `conn.executescript(SCHEMA)` ·
`cur.lastrowid` · `row["col"]`/`dict(row)` · `INSERT OR IGNORE` · `LIKE` 검색)로
작성되어 있다. `DATABASE_URL` 이 설정되면 이 모듈이 psycopg2 연결을 감싸서
아래 SQLite 문법을 PostgreSQL 로 변환한다.

  · `?` 자리표시자 → `%s` (문자열 리터럴 안의 `?` 는 건드리지 않음)
  · `%` → `%%` (psycopg2 파라미터 보간용 — 파라미터가 있을 때 문자열 리터럴 안까지)
  · `INSERT OR IGNORE INTO` → `INSERT INTO ... ON CONFLICT DO NOTHING`
  · `LIKE` → `ILIKE` (SQLite LIKE 는 ASCII 대소문자를 무시)
  · INSERT 후 lastrowid → `RETURNING id` 로 id 회수 (id 컬럼이 있는 테이블만)
  · executescript(SCHEMA): `INTEGER PRIMARY KEY [AUTOINCREMENT]` → `SERIAL PRIMARY KEY`,
    `PRAGMA` 무시, FK 의존성에 맞춰 CREATE TABLE 위상 정렬 후 인덱스 생성
  · Row: `row["col"]` / `row[0]` / `keys()` / `dict(row)` / 값 순회 / `len()` 지원

연결 풀링 없이 호출마다 connect/close 하는 기존 구조를 그대로 유지한다.
"""
from __future__ import annotations

import re
from typing import Any, Iterable, Sequence

import psycopg2

# Neon 은 유휴(idle) 후 첫 연결이 몇 초 걸릴 수 있어 여유를 둔다.
PG_CONNECT_TIMEOUT = 20

# id 컬럼(SERIAL)이 있는 테이블 — INSERT 시 `RETURNING id` 를 붙여 cursor.lastrowid 로 노출한다.
# (`meta` 는 key/value 만 있고 id 컬럼이 없으므로 제외)
ID_TABLES = frozenset({
    "units",
    "positions",
    "members",
    "notices",
    "points_ledger",
    "promotions",
    "leaves",
    "enlistments",
    "recommendations",
    "bans",
    "audit_logs",
    "users",
    "login_logs",
    "role_mappings",
})


# ── Row: sqlite3.Row 호환 매핑 ────────────────────────────────────────────
class Row:
    """sqlite3.Row 처럼 문자열/정수 인덱스, keys(), 값 순회, dict(row) 를 지원."""

    __slots__ = ("_keys", "_values", "_index")

    def __init__(self, keys: Sequence[str], values: Sequence[Any]) -> None:
        self._keys = tuple(keys)
        self._values = tuple(values)
        index: dict[str, int] = {}
        for i, key in enumerate(self._keys):
            # 이름이 겹치면 sqlite3.Row 처럼 첫 번째 컬럼을 쓴다.
            index.setdefault(key, i)
        self._index = index

    def keys(self) -> list[str]:
        return list(self._keys)

    def values(self) -> list[Any]:
        return list(self._values)

    def items(self) -> list[tuple[str, Any]]:
        return list(zip(self._keys, self._values))

    def get(self, key: str, default: Any = None) -> Any:
        idx = self._index.get(key)
        return self._values[idx] if idx is not None else default

    def __getitem__(self, key):
        if isinstance(key, str):
            idx = self._index.get(key)
            if idx is None:
                raise IndexError(f"No item with key {key!r}")
            return self._values[idx]
        return self._values[key]

    def __iter__(self):
        return iter(self._values)

    def __len__(self) -> int:
        return len(self._values)

    def __contains__(self, value: Any) -> bool:
        return value in self._values

    def __eq__(self, other: Any) -> bool:
        if isinstance(other, Row):
            return self._keys == other._keys and self._values == other._values
        if isinstance(other, (tuple, list)):
            return list(self._values) == list(other)
        return NotImplemented

    def __repr__(self) -> str:
        return f"Row({dict(zip(self._keys, self._values))!r})"


# ── SQL 변환: SQLite → PostgreSQL ─────────────────────────────────────────
_INSERT_OR_IGNORE_RE = re.compile(r"\bINSERT\s+OR\s+IGNORE\s+INTO\b", re.IGNORECASE)
_LIKE_RE = re.compile(r"\bLIKE\b", re.IGNORECASE)
_INSERT_TARGET_RE = re.compile(r"^\s*INSERT\s+INTO\s+([A-Za-z_][A-Za-z0-9_]*)", re.IGNORECASE)


def _split_literals(sql: str) -> list[tuple[bool, str]]:
    """SQL 을 (코드 여부, 조각) 목록으로 나눈다. `'...'` 문자열 리터럴은 통째로 보존한다."""
    parts: list[tuple[bool, str]] = []
    buf: list[str] = []
    i, n = 0, len(sql)
    while i < n:
        ch = sql[i]
        if ch == "'":
            if buf:
                parts.append((True, "".join(buf)))
                buf = []
            j = i + 1
            while j < n:
                if sql[j] == "'":
                    if j + 1 < n and sql[j + 1] == "'":  # '' 이스케이프
                        j += 2
                        continue
                    j += 1
                    break
                j += 1
            parts.append((False, sql[i:j]))
            i = j
            continue
        buf.append(ch)
        i += 1
    if buf:
        parts.append((True, "".join(buf)))
    return parts


def _translate(sql: str, has_params: bool) -> tuple[str, bool]:
    """SQLite SQL → PostgreSQL SQL. 반환: (변환된 SQL, INSERT OR IGNORE 여부)."""
    ignore_conflict = bool(_INSERT_OR_IGNORE_RE.search(sql))
    out: list[str] = []
    for is_code, seg in _split_literals(sql):
        if is_code:
            seg = _INSERT_OR_IGNORE_RE.sub("INSERT INTO", seg)
            seg = _LIKE_RE.sub("ILIKE", seg)
            if has_params:
                # psycopg2 는 파라미터가 있으면 쿼리 전체에서 % 를 보간하므로 먼저 %% 로 바꾸고,
                # 그다음 ? 자리표시자를 %s 로 바꾼다(방금 넣은 % 는 건드리지 않음).
                seg = seg.replace("%", "%%").replace("?", "%s")
            else:
                seg = seg.replace("?", "%s")
            out.append(seg)
        else:
            # 문자열 리터럴 안의 % 도 파라미터 보간 시에는 %% 여야 한다.
            out.append(seg.replace("%", "%%") if has_params else seg)
    return "".join(out), ignore_conflict


def _prepare(sql: str, has_params: bool) -> tuple[str, bool]:
    """실행 직전 SQL 변환. INSERT 면 ON CONFLICT/RETURNING id 보정."""
    translated, ignore_conflict = _translate(sql, has_params)
    returns_id = False
    if translated.lstrip()[:6].upper() == "INSERT":
        body = translated.rstrip()
        if ignore_conflict and "ON CONFLICT" not in body.upper():
            body += " ON CONFLICT DO NOTHING"
        m = _INSERT_TARGET_RE.match(body)
        table = m.group(1).lower() if m else ""
        if table in ID_TABLES and "RETURNING" not in body.upper():
            body += " RETURNING id"
            returns_id = True
        translated = body
    return translated, returns_id


# ── 스키마 스크립트 변환 (executescript) ─────────────────────────────────
_AUTOINC_PK_RE = re.compile(r"\bINTEGER\s+PRIMARY\s+KEY\s+AUTOINCREMENT\b", re.IGNORECASE)
_INT_PK_RE = re.compile(r"\bINTEGER\s+PRIMARY\s+KEY\b", re.IGNORECASE)
_AUTOINCREMENT_RE = re.compile(r"\bAUTOINCREMENT\b", re.IGNORECASE)
_PRAGMA_RE = re.compile(r"^\s*PRAGMA\b", re.IGNORECASE)
_CREATE_TABLE_RE = re.compile(r"^\s*CREATE\s+TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?([A-Za-z_][A-Za-z0-9_]*)", re.IGNORECASE)
_REFERENCES_RE = re.compile(r"\bREFERENCES\s+([A-Za-z_][A-Za-z0-9_]*)", re.IGNORECASE)


def _split_statements(script: str) -> list[str]:
    stmts: list[str] = []
    buf: list[str] = []
    i, n = 0, len(script)
    in_sq = False
    while i < n:
        ch = script[i]
        if in_sq:
            buf.append(ch)
            if ch == "'":
                if i + 1 < n and script[i + 1] == "'":
                    buf.append("'")
                    i += 2
                    continue
                in_sq = False
            i += 1
            continue
        if ch == "'":
            in_sq = True
            buf.append(ch)
        elif ch == ";":
            stmt = "".join(buf).strip()
            if stmt:
                stmts.append(stmt)
            buf = []
        else:
            buf.append(ch)
        i += 1
    tail = "".join(buf).strip()
    if tail:
        stmts.append(tail)
    return stmts


def _convert_schema(sql: str) -> list[str]:
    """SQLite SCHEMA 스크립트 → PostgreSQL 실행 순서(테이블 FK 위상 정렬 → 인덱스) 목록."""
    tables: list[tuple[str, str, list[str]]] = []  # (table name, stmt, 참조 테이블 목록)
    others: list[str] = []
    for raw in _split_statements(sql):
        if _PRAGMA_RE.match(raw):
            continue
        stmt = _AUTOINC_PK_RE.sub("SERIAL PRIMARY KEY", raw)
        stmt = _INT_PK_RE.sub("SERIAL PRIMARY KEY", stmt)
        stmt = _AUTOINCREMENT_RE.sub("", stmt).strip()
        m = _CREATE_TABLE_RE.match(stmt)
        if m:
            name = m.group(1).lower()
            refs = [r.lower() for r in _REFERENCES_RE.findall(stmt)]
            tables.append((name, stmt, refs))
        else:
            others.append(stmt)

    by_name = {name: (name, stmt, refs) for name, stmt, refs in tables}
    ordered: list[str] = []
    visited: set[str] = set()
    visiting: set[str] = set()

    def visit(name: str) -> None:
        if name in visited or name not in by_name:
            return
        if name in visiting:  # 순환 FK 방어
            return
        visiting.add(name)
        _, stmt, refs = by_name[name]
        for ref in refs:
            if ref != name:  # units.parent_id 같은 자기 참조는 무시
                visit(ref)
        visiting.discard(name)
        visited.add(name)
        ordered.append(stmt)

    for name, _, _ in tables:
        visit(name)
    return ordered + others


# ── Cursor / Connection 래퍼 ─────────────────────────────────────────────
class PgCursor:
    def __init__(self, cur) -> None:
        self._cur = cur
        self._lastrowid: int | None = None

    @property
    def lastrowid(self) -> int | None:
        return self._lastrowid

    @property
    def rowcount(self) -> int:
        return self._cur.rowcount

    @property
    def description(self):
        return self._cur.description

    def execute(self, sql: str, params: Sequence[Any] | None = None) -> "PgCursor":
        self._lastrowid = None
        prepared, returns_id = _prepare(sql, params is not None)
        if params is None:
            self._cur.execute(prepared)
        else:
            self._cur.execute(prepared, tuple(params))
        if returns_id:
            row = self._cur.fetchone()
            if row is not None:
                self._lastrowid = row[0]
        return self

    def executemany(self, sql: str, seq: Iterable[Sequence[Any]]) -> "PgCursor":
        prepared, _ = _prepare(sql, True)
        self._cur.executemany(prepared, [tuple(p) for p in seq])
        return self

    def _row(self, values):
        if values is None:
            return None
        cols = [d[0] for d in (self._cur.description or [])]
        return Row(cols, values)

    def fetchone(self):
        if self._cur.description is None:
            return None
        return self._row(self._cur.fetchone())

    def fetchall(self) -> list[Row]:
        if self._cur.description is None:
            return []
        return [self._row(v) for v in self._cur.fetchall()]

    def __iter__(self):
        return iter(self.fetchall())

    def close(self) -> None:
        self._cur.close()

    def __enter__(self) -> "PgCursor":
        return self

    def __exit__(self, exc_type, exc, tb) -> bool:
        self.close()
        return False


class PgConnection:
    """psycopg2 연결을 sqlite3.Connection 처럼 감싼다 (autocommit=False 트랜잭션)."""

    def __init__(self, dsn: str) -> None:
        self._conn = psycopg2.connect(dsn, connect_timeout=PG_CONNECT_TIMEOUT)
        self._conn.autocommit = False

    def cursor(self) -> PgCursor:
        return PgCursor(self._conn.cursor())

    def execute(self, sql: str, params: Sequence[Any] | None = None) -> PgCursor:
        return self.cursor().execute(sql, params)

    def executescript(self, script: str) -> None:
        # sqlite3.Connection.executescript 처럼 보류 트랜잭션을 먼저 커밋한 뒤 실행한다.
        self._conn.commit()
        cur = self._conn.cursor()
        try:
            for stmt in _convert_schema(script):
                cur.execute(stmt)
            self._conn.commit()
        except Exception:
            self._conn.rollback()
            raise
        finally:
            cur.close()

    def commit(self) -> None:
        self._conn.commit()

    def rollback(self) -> None:
        self._conn.rollback()

    def close(self) -> None:
        try:
            self._conn.close()
        except Exception:
            pass

    def __enter__(self) -> "PgConnection":
        return self

    def __exit__(self, exc_type, exc, tb) -> bool:
        if exc_type is None:
            self.commit()
        else:
            self.rollback()
        return False


def connect(dsn: str) -> PgConnection:
    """DATABASE_URL(PostgreSQL DSN) 로 새 연결을 맺는다. 호출마다 connect/close."""
    dsn = (dsn or "").strip()
    # Heroku/Railway 스타일 `postgres://` 도 psycopg2 가 받는 `postgresql://` 로 맞춘다.
    if dsn.startswith("postgres://"):
        dsn = "postgresql://" + dsn[len("postgres://"):]
    return PgConnection(dsn)


def sync_sequences(conn: PgConnection) -> None:
    """명시적 id 시드 INSERT 이후 SERIAL 시퀀스를 현재 MAX(id)+1 로 맞춘다.

    SQLite 는 INTEGER PRIMARY KEY 에 id 를 직접 넣어도 다음 자동 id 가 max+1 이지만
    PostgreSQL SERIAL 시퀀스는 별도라서, 시드 후 동기화하지 않으면 새 INSERT 가
    기존 id 와 충돌한다. (is_called=false → 다음 nextval 이 그 값)
    """
    cur = conn.cursor()
    try:
        for table in sorted(ID_TABLES):
            cur.execute(
                f"SELECT setval(pg_get_serial_sequence(?, 'id'), COALESCE(MAX(id), 0) + 1, false) FROM {table}",
                (table,),
            ).fetchone()
    finally:
        cur.close()
