"""공용 조회·직렬화 헬퍼 (v2)."""
from __future__ import annotations

import json
import sqlite3
from typing import Any

from . import rules, seed_data

STATUS_LABELS = {
    "pending": "전입 대기",
    "active": "재적",
    "vacation": "휴가",
    "transferred": "전출",
    "banned": "제명",
}

VALID_UNIT_KINDS = ("root", "headquarters", "division", "command", "corps", "logistics", "staff", "detachment", "battalion", "company")


def rows_to_list(rows) -> list[dict]:
    return [dict(r) for r in rows]


# ── 계급·보직·부대 ───────────────────────────────────────────────────────
def rank_dict(rank: str | None) -> dict | None:
    if not rank:
        return None
    return {
        "name": rank,
        "group": rules.RANK_GROUP_OF.get(rank),
        "level": rules.RANK_LEVEL_OF.get(rank),
        "index": rules.RANK_INDEX_OF.get(rank),
    }


def position_of(conn: sqlite3.Connection, position_id: int | None) -> dict | None:
    if position_id is None:
        return None
    r = conn.execute("SELECT * FROM positions WHERE id = ?", (position_id,)).fetchone()
    if r is None:
        return None
    return {
        "id": r["id"],
        "name": r["name"],
        "category": r["category"],
        "scope": r["scope"],
        "scope_label": seed_data.POSITION_SCOPE_LABELS.get(r["scope"], r["scope"]),
        "rank_hint": r["rank_hint"],
        "description": r["description"],
    }


def unit_of(conn: sqlite3.Connection, unit_id: int | None) -> dict | None:
    if unit_id is None:
        return None
    r = conn.execute("SELECT * FROM units WHERE id = ?", (unit_id,)).fetchone()
    if r is None:
        return None
    return {
        "id": r["id"],
        "slug": r["slug"],
        "name": r["name"],
        "name_en": r["name_en"],
        "kind": r["kind"],
        "kind_label": seed_data.UNIT_KIND_LABELS.get(r["kind"], r["kind"]),
    }


def unit_chain(conn: sqlite3.Connection, unit_id: int | None) -> list[dict]:
    """루트 → 소속 부대 순서의 상위 부대 목록."""
    chain: list[dict] = []
    seen: set[int] = set()
    cur = unit_id
    while cur is not None and cur not in seen:
        seen.add(cur)
        row = conn.execute("SELECT id, slug, name, kind, parent_id FROM units WHERE id = ?", (cur,)).fetchone()
        if row is None:
            break
        chain.append({"id": row["id"], "slug": row["slug"], "name": row["name"], "kind": row["kind"]})
        cur = row["parent_id"]
    chain.reverse()
    return chain


def unit_rows(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    return conn.execute("SELECT * FROM units ORDER BY sort_order, id").fetchall()


def resolve_enlist_path(conn: sqlite3.Connection, unit_id: int | None) -> dict | None:
    """전입 신청용 계층 경로 해석 — 부대(보직군) → 대대 단계 → 중대 → 배치 보직 scope.

    · 최상위 부대는 대한민국 육군(root) 직계의 사단(division)/군사경찰단(corps)/군수부대(logistics)/육군본부(headquarters)만 허용한다.
    · 소대(platoon) 단계는 계층에 포함하지 않는다.
    · 반환: {top, battalion, company, unit, scope, scopes, path} (해석 불가면 None)
    """
    if unit_id is None:
        return None
    chain: list[sqlite3.Row] = []
    seen: set[int] = set()
    cur: int | None = int(unit_id)
    while cur is not None and cur not in seen:
        seen.add(cur)
        row = conn.execute("SELECT * FROM units WHERE id = ?", (cur,)).fetchone()
        if row is None:
            return None
        chain.append(row)
        cur = row["parent_id"]
    chain.reverse()
    if len(chain) < 2 or chain[0]["kind"] != "root":
        return None
    top = chain[1]
    if top["kind"] not in seed_data.SELECTABLE_TOP_KINDS:
        return None
    unit = chain[-1]
    if unit["kind"] not in ("division", "corps", "logistics", "headquarters", "command", "staff", "detachment", "battalion", "company"):
        return None
    battalion = next((r for r in chain if r["kind"] in seed_data.BATTALION_STEP_KINDS), None)
    company = next((r for r in chain if r["kind"] == "company"), None)
    if company is not None:
        scope = "company"
    elif battalion is not None:
        parent = next((r for r in chain if r["id"] == battalion["parent_id"]), None)
        scope = seed_data.unit_position_scope(battalion["kind"], parent["kind"] if parent is not None else None)
    else:
        scope = seed_data.unit_position_scope(unit["kind"], None)
    if scope is None:
        return None
    scopes = sorted(seed_data.allowed_position_scopes(scope, top["kind"]))
    parts = [top["name"]]
    if battalion is not None and battalion["id"] != top["id"]:
        parts.append(battalion["name"])
    if company is not None and company["id"] != (battalion["id"] if battalion is not None else None):
        parts.append(company["name"])
    return {
        "top": top,
        "battalion": battalion,
        "company": company,
        "unit": unit,
        "scope": scope,
        "scopes": scopes,
        "path": " · ".join(parts),
        "top_name": top["name"],
        "battalion_name": battalion["name"] if battalion is not None else None,
        "company_name": company["name"] if company is not None else None,
    }


def _children_map(conn: sqlite3.Connection) -> dict[int | None, list[sqlite3.Row]]:
    children: dict[int | None, list[sqlite3.Row]] = {}
    for u in unit_rows(conn):
        children.setdefault(u["parent_id"], []).append(u)
    return children


def subtree_ids(conn: sqlite3.Connection, unit_id: int) -> list[int]:
    children = _children_map(conn)
    out: list[int] = []
    stack = [unit_id]
    while stack:
        cur = stack.pop()
        out.append(cur)
        for ch in children.get(cur, []):
            stack.append(ch["id"])
    return out


def unit_direct_members(conn: sqlite3.Connection, unit_id: int) -> list[sqlite3.Row]:
    return conn.execute("SELECT * FROM members WHERE unit_id = ? ORDER BY id", (unit_id,)).fetchall()


def member_brief(conn: sqlite3.Connection, row: sqlite3.Row, with_points: bool = False) -> dict[str, Any]:
    pos = position_of(conn, row["position_id"])
    unit = unit_of(conn, row["unit_id"])
    data: dict[str, Any] = {
        "id": row["id"],
        "display_name": row["display_name"],
        "server_nickname": row["server_nickname"],
        "server_tag": row["server_tag"],
        "discord_handle": row["discord_handle"],
        "discord_id": row["discord_id"],
        "verification_nickname": row["verification_nickname"],
        "joined_at": row["joined_at"],
        "status": row["status"],
        "status_label": STATUS_LABELS.get(row["status"], row["status"]),
        "rank": row["rank"],
        "rank_info": rank_dict(row["rank"]),
        "position": pos,
        "unit": unit,
        "unit_chain": unit_chain(conn, row["unit_id"]),
        "unit_path": " › ".join(u["name"] for u in unit_chain(conn, row["unit_id"])) if row["unit_id"] else None,
    }
    if with_points:
        data["points"] = points_summary(conn, row["id"])
    return data


def member_full(conn: sqlite3.Connection, row: sqlite3.Row, now=None) -> dict:
    data = member_brief(conn, row, with_points=True)
    data["note"] = row["note"]
    data["verification_evidence"] = row["verification_evidence"]
    pid = rules.period_id(now)
    data["period"] = {
        "period_id": pid,
        "steps_used": period_steps_used(conn, row["id"], pid),
        "max_steps": rules.PROMOTION_MAX_STEPS_PER_PERIOD,
    }
    data["active_ban"] = None
    ban = conn.execute(
        "SELECT id, reason, detail, banned_at, banned_by FROM bans WHERE member_id=? AND status='active' ORDER BY id DESC LIMIT 1",
        (row["id"],),
    ).fetchone()
    if ban:
        data["active_ban"] = dict(ban)
    return data


def member_public(conn: sqlite3.Connection, row: sqlite3.Row) -> dict:
    ban = conn.execute(
        "SELECT id, reason, banned_at FROM bans WHERE status='active' AND "
        "(member_id = ? OR LOWER(name) = LOWER(?)) ORDER BY id DESC LIMIT 1",
        (row["id"], row["display_name"]),
    ).fetchone()
    pos = position_of(conn, row["position_id"])
    unit = unit_of(conn, row["unit_id"])
    return {
        "id": row["id"],
        "display_name": row["display_name"],
        "server_nickname": row["server_nickname"],
        "server_tag": row["server_tag"],
        "verification_nickname": row["verification_nickname"],
        "joined_at": row["joined_at"],
        "status": row["status"],
        "status_label": STATUS_LABELS.get(row["status"], row["status"]),
        "rank": row["rank"],
        "rank_info": rank_dict(row["rank"]),
        "position": ({"id": pos["id"], "name": pos["name"], "scope": pos["scope"]} if pos else None),
        "unit": unit,
        "unit_chain": unit_chain(conn, row["unit_id"]),
        "is_banned": bool(ban) or row["status"] == "banned",
        "ban": dict(ban) if ban else None,
    }


# ── 포인트 ────────────────────────────────────────────────────────────────
def points_summary(conn: sqlite3.Connection, member_id: int, now=None) -> dict:
    total = conn.execute(
        "SELECT COALESCE(SUM(delta),0) AS s FROM points_ledger WHERE member_id=?", (member_id,)
    ).fetchone()["s"]
    start_iso, end_iso = rules.kst_day_bounds_utc(now)
    today_granted = conn.execute(
        "SELECT COALESCE(SUM(delta),0) AS s FROM points_ledger "
        "WHERE member_id=? AND delta > 0 AND created_at >= ? AND created_at < ?",
        (member_id, start_iso, end_iso),
    ).fetchone()["s"]
    # 일일 지급 한도 없음 — today_granted 는 참고용 집계로 유지, daily_limit/remaining_today 는 null 호환
    return {
        "total": int(total),
        "today_granted": int(today_granted),
        "daily_limit": rules.DAILY_POINT_LIMIT,
        "remaining_today": None,
        "unlimited": rules.DAILY_POINT_LIMIT is None,
    }


def period_steps_used(
    conn: sqlite3.Connection, member_id: int, pid: str, exclude_id: int | None = None, include_pending: bool = True
) -> int:
    statuses = ("pending", "recommended", "approved") if include_pending else ("approved",)
    placeholders = ",".join("?" for _ in statuses)
    sql = (
        f"SELECT COALESCE(SUM(steps),0) AS s FROM promotions WHERE member_id=? AND period_id=? "
        f"AND status IN ({placeholders})"
    )
    params: list[Any] = [member_id, pid, *statuses]
    if exclude_id is not None:
        sql += " AND id != ?"
        params.append(exclude_id)
    return int(conn.execute(sql, tuple(params)).fetchone()["s"])


# ── 보직 현황 ─────────────────────────────────────────────────────────────
def position_holders(conn: sqlite3.Connection) -> dict[int, list[dict]]:
    rows = conn.execute(
        "SELECT m.id AS member_id, m.display_name, m.server_tag, m.rank, m.position_id, u.name AS unit_name "
        "FROM members m LEFT JOIN units u ON u.id = m.unit_id WHERE m.position_id IS NOT NULL ORDER BY m.id"
    ).fetchall()
    holders: dict[int, list[dict]] = {}
    for r in rows:
        holders.setdefault(r["position_id"], []).append({
            "id": r["member_id"],
            "display_name": r["display_name"],
            "server_tag": r["server_tag"],
            "rank": r["rank"],
            "rank_info": rank_dict(r["rank"]),
            "unit_name": r["unit_name"],
        })
    return holders


def position_summary(conn: sqlite3.Connection) -> dict:
    total = conn.execute("SELECT COUNT(*) AS c FROM positions").fetchone()["c"]
    holders = position_holders(conn)
    filled = sum(1 for pid in holders if holders[pid])
    return {
        "total": total,
        "filled": filled,
        "vacant": total - filled,
        "fill_rate": round(filled / total * 100, 1) if total else 0.0,
    }


def command_positions(conn: sqlite3.Connection) -> list[dict]:
    holders = position_holders(conn)
    out = []
    for pid in seed_data.COMMAND_POSITION_IDS:
        r = conn.execute("SELECT id, name, scope, rank_hint FROM positions WHERE id=?", (pid,)).fetchone()
        if not r:
            continue
        hs = holders.get(pid, [])
        out.append({
            "position_id": pid,
            "position_name": r["name"],
            "scope": r["scope"],
            "scope_label": seed_data.POSITION_SCOPE_LABELS.get(r["scope"], r["scope"]),
            "rank_hint": r["rank_hint"],
            "filled": bool(hs),
            "holders": hs,
        })
    return out


def unit_payload(conn: sqlite3.Connection, unit: sqlite3.Row) -> dict:
    direct = unit_direct_members(conn, unit["id"])
    sub_ids = subtree_ids(conn, unit["id"])
    placeholders = ",".join("?" for _ in sub_ids)
    total = int(conn.execute(f"SELECT COUNT(*) AS c FROM members WHERE unit_id IN ({placeholders})", tuple(sub_ids)).fetchone()["c"])
    members = []
    for m in direct:
        pos = position_of(conn, m["position_id"])
        members.append({
            "id": m["id"],
            "display_name": m["display_name"],
            "server_tag": m["server_tag"],
            "status": m["status"],
            "status_label": STATUS_LABELS.get(m["status"], m["status"]),
            "rank": m["rank"],
            "rank_info": rank_dict(m["rank"]),
            "position_name": pos["name"] if pos else None,
        })
    return {
        "id": unit["id"],
        "slug": unit["slug"],
        "name": unit["name"],
        "name_en": unit["name_en"],
        "parent_id": unit["parent_id"],
        "kind": unit["kind"],
        "kind_label": seed_data.UNIT_KIND_LABELS.get(unit["kind"], unit["kind"]),
        "sort_order": unit["sort_order"],
        "description": unit["description"],
        "member_count": len(members),
        "total_count": total,
        "members": members,
    }


def org_tree(conn: sqlite3.Connection) -> dict:
    """조직도 트리 — 대한민국 육군 → [육군본부, 제3보병사단 → 대대 → 중대, 군사경찰단 → 본부·인사과·특수임무대·대대 → 중대]."""
    units = [unit_payload(conn, u) for u in unit_rows(conn)]
    by_id = {u["id"]: {**u, "children": []} for u in units}
    root = None
    for u in units:
        node = by_id[u["id"]]
        if u["parent_id"] is None:
            root = node
        else:
            parent = by_id.get(u["parent_id"])
            if parent is not None:
                parent["children"].append(node)
    for node in by_id.values():
        node["children"].sort(key=lambda x: x["sort_order"])

    field_units = [u for u in units if u["kind"] != "root"]
    total_members = conn.execute("SELECT COUNT(*) AS c FROM members").fetchone()["c"]
    unassigned = conn.execute("SELECT COUNT(*) AS c FROM members WHERE unit_id IS NULL").fetchone()["c"]
    return {
        "root": root,
        "command_positions": command_positions(conn),
        "summary": {
            "total_members": total_members,
            "unit_count": len(field_units),
            "unassigned_members": unassigned,
            "position_summary": position_summary(conn),
            "kind_counts": {
                k: sum(1 for u in field_units if u["kind"] == k)
                for k in ("battalion", "company", "detachment", "staff")
            },
        },
    }


# ── 기록 직렬화 ───────────────────────────────────────────────────────────
def promotion_dict(r) -> dict:
    d = dict(r)
    d["created_at_kst"] = rules.format_kst(r["created_at"])
    d["recommended_at_kst"] = rules.format_kst(r["recommended_at"]) if "recommended_at" in d else None
    d["reviewed_at_kst"] = rules.format_kst(r["reviewed_at"])
    return d


def leave_dict(r) -> dict:
    d = dict(r)
    d["created_at_kst"] = rules.format_kst(r["created_at"])
    d["reviewed_at_kst"] = rules.format_kst(r["reviewed_at"])
    return d


def enlistment_dict(r) -> dict:
    d = dict(r)
    d["created_at_kst"] = rules.format_kst(r["created_at"])
    d["reviewed_at_kst"] = rules.format_kst(r["reviewed_at"])
    return d


def recommendation_dict(r) -> dict:
    d = dict(r)
    d["created_at_kst"] = rules.format_kst(r["created_at"])
    d["reviewed_at_kst"] = rules.format_kst(r["reviewed_at"])
    return d


# ── 로그 ─────────────────────────────────────────────────────────────────
def audit(
    conn: sqlite3.Connection,
    actor: dict | None,
    action: str,
    target_type: str | None = None,
    target_id: Any = None,
    detail: Any = None,
    ip: str | None = None,
) -> None:
    conn.execute(
        "INSERT INTO audit_logs(actor_discord_id, actor_name, actor_tier, action, target_type, target_id, detail, ip, created_at) "
        "VALUES(?,?,?,?,?,?,?,?,?)",
        (
            actor.get("discord_id") if actor else None,
            actor.get("display_name") if actor else "system",
            actor.get("tier") if actor else None,
            action,
            target_type,
            None if target_id is None else str(target_id),
            None if detail is None else (detail if isinstance(detail, str) else json.dumps(detail, ensure_ascii=False)),
            ip,
            rules.iso(rules.now_utc()),
        ),
    )


def login_log(
    conn: sqlite3.Connection,
    user: dict | None,
    action: str,
    ip: str | None = None,
    user_agent: str | None = None,
    detail: str | None = None,
) -> None:
    conn.execute(
        "INSERT INTO login_logs(user_id, discord_id, username, action, ip, user_agent, detail, created_at) "
        "VALUES(?,?,?,?,?,?,?,?)",
        (
            user.get("id") if user else None,
            user.get("discord_id") if user else None,
            user.get("username") if user else None,
            action,
            ip,
            (user_agent or "")[:300],
            detail,
            rules.iso(rules.now_utc()),
        ),
    )


def _member_position_for_user(conn: sqlite3.Connection, linked_member_id, discord_id: str | None):
    """로그인 사용자와 연결된 명부 인원의 보직(name·scope)을 조회한다 (auth.self_member_row 와 동일 우선순위)."""
    sql = (
        "SELECT m.id AS member_id, p.name AS position_name, p.scope AS position_scope "
        "FROM members m LEFT JOIN positions p ON p.id = m.position_id "
    )
    if linked_member_id:
        row = conn.execute(sql + "WHERE m.id = ?", (linked_member_id,)).fetchone()
        if row is not None:
            return row
    if discord_id:
        return conn.execute(sql + "WHERE m.discord_id = ?", (discord_id,)).fetchone()
    return None


def serialize_user(row: sqlite3.Row, conn: sqlite3.Connection | None = None) -> dict:
    try:
        guild_roles = json.loads(row["guild_roles"]) if row["guild_roles"] else []
    except ValueError:
        guild_roles = []
    display = row["global_name"] or row["guild_nick"] or row["username"]
    tier = row["tier"]
    linked_member_id = row["linked_member_id"] if "linked_member_id" in row.keys() else None
    discord_id = row["discord_id"]
    position_name = None
    position_scope = None
    if tier != "admin":
        if conn is None:
            from .db import db as _db
            with _db() as _conn:
                mrow = _member_position_for_user(_conn, linked_member_id, discord_id)
        else:
            mrow = _member_position_for_user(conn, linked_member_id, discord_id)
        if mrow is not None:
            position_name = mrow["position_name"]
            position_scope = mrow["position_scope"]
    effective_tier = rules.effective_tier(tier, position_scope, position_name)
    effective_tier_label = rules.TIER_LABELS.get(effective_tier, effective_tier)
    # 보직 기반 실효 표시명 — 계정 티어가 아닌 직책으로 승격된 경우 실제 직책명을 노출한다.
    #   · 최고지휘부·육군본부(hq) 직책 → effective_tier(admin) 대신 직책명(예: 국방부 차관, 육군 주임원사)
    #   · 군수 직책 → effective_tier(admin) 대신 '총괄(군수)'
    #   · 보직으로 실효 티어가 DB tier 보다 올라간 경우(대대장·부대대장·중대장·행보관·인사과장·군사경찰단장·사단장 등)
    #     → TIER_LABELS('대대장' 등) 대신 실제 직책명(position_name) 그대로 표시 (절대 '단원'으로 보이지 않게)
    #   · 실제 계정 티어 admin(玄雪)은 기존처럼 '총관리자' 유지
    if tier != "admin":
        if rules.is_logistics_position(position_scope, position_name):
            effective_tier_label = "총괄(군수)"
        elif rules.is_hq_position(position_name, position_scope):
            effective_tier_label = position_name or effective_tier_label
        elif (
            position_name
            and rules.TIER_RANK.get(effective_tier, 0) > rules.TIER_RANK.get(tier, 0)
        ):
            effective_tier_label = position_name
    return {
        "id": row["id"],
        "discord_id": discord_id,
        "username": row["username"],
        "global_name": row["global_name"],
        "guild_nick": row["guild_nick"],
        "display_name": display,
        "avatar": row["avatar"],
        "in_guild": bool(row["in_guild"]),
        "guild_roles": guild_roles,
        "tier": tier,
        "tier_label": rules.TIER_LABELS.get(tier, tier),
        "effective_tier": effective_tier,
        "effective_tier_label": effective_tier_label,
        "position_name": position_name,
        "position_scope": position_scope,
        "permissions": rules.permissions_for_effective(tier, effective_tier),
        "linked_member_id": linked_member_id,
        "consented_at": row["consented_at"],
        "consent_version": row["consent_version"],
        "is_demo": bool(row["is_demo"]),
        "auth_type": (row["auth_type"] if "auth_type" in row.keys() else "discord") or "discord",
        "created_at": row["created_at"],
        "last_login_at": row["last_login_at"],
    }
