"""공개 API — /api/public/* (로그인 불필요)."""
from __future__ import annotations

from fastapi import APIRouter, Query

from . import repo, rules, seed_data
from .config import settings
from .db import db
from .errors import ApiError

router = APIRouter(prefix="/api/public", tags=["public"])


def _brand_info() -> dict:
    b = seed_data.BRAND
    return {
        "name": b["name"],
        "short_name": b["short_name"],
        "name_en": b["name_en"],
        "abbr": b["abbr"],
        "slogan": b["slogan"],
        "established": b["established"],
        "main_unit": b["main_unit"],
        "status_note": b["status_note"],
        "measured_at": b["measured_at"],
        "disclaimer": b["disclaimer"],
        "guild_id": settings.DISCORD_GUILD_ID,
    }


@router.get("/overview")
def overview():
    now = rules.now_utc()
    with db() as conn:
        ps = repo.position_summary(conn)
        tree = repo.org_tree(conn)
        s = tree["summary"]
        members_total = s["total_members"]
        members_active = conn.execute("SELECT COUNT(*) AS c FROM members WHERE status='active'").fetchone()["c"]
        members_vacation = conn.execute("SELECT COUNT(*) AS c FROM members WHERE status='vacation'").fetchone()["c"]
        members_transferred = conn.execute("SELECT COUNT(*) AS c FROM members WHERE status='transferred'").fetchone()["c"]
        members_banned = conn.execute("SELECT COUNT(*) AS c FROM members WHERE status='banned'").fetchone()["c"]
        notices_total = conn.execute("SELECT COUNT(*) AS c FROM notices WHERE published=1").fetchone()["c"]
        bans_active = conn.execute("SELECT COUNT(*) AS c FROM bans WHERE status='active'").fetchone()["c"]
        units = [repo.unit_payload(conn, u) for u in repo.unit_rows(conn) if u["kind"] != "root"]
        command_positions = tree["command_positions"]
        latest_notices = [
            {
                "id": r["id"],
                "title": r["title"],
                "category": r["category"],
                "author": r["author"],
                "pinned": bool(r["pinned"]),
                "created_at": r["created_at"],
                "created_at_kst": rules.format_kst(r["created_at"]),
            }
            for r in conn.execute(
                "SELECT id, title, category, author, pinned, created_at FROM notices "
                "WHERE published=1 ORDER BY pinned DESC, created_at DESC LIMIT 5"
            ).fetchall()
        ]
        rank_dist = {}
        for r in conn.execute("SELECT COALESCE(rank,'미부여') AS rk, COUNT(*) AS c FROM members GROUP BY rank").fetchall():
            rank_dist[r["rk"]] = r["c"]
    return {
        "ok": True,
        "server": _brand_info(),
        "stats": {
            "members": members_total,
            "members_active": members_active,
            "members_vacation": members_vacation,
            "members_transferred": members_transferred,
            "members_banned": members_banned,
            "ranks_total": len(rules.RANK_LADDER),
            "rank_groups": len(seed_data.RANK_GROUPS),
            "positions_total": ps["total"],
            "positions_filled": ps["filled"],
            "positions_vacant": ps["vacant"],
            "position_fill_rate": ps["fill_rate"],
            "units": s["unit_count"],
            "kind_counts": s["kind_counts"],
            "command_positions": len(command_positions),
            "command_filled": sum(1 for p in command_positions if p["filled"]),
            "unassigned_members": s["unassigned_members"],
            "notices": notices_total,
            "bans_active": bans_active,
        },
        "position_summary": ps,
        "command_positions": command_positions,
        "units": units,
        "latest_notices": latest_notices,
        "rank_distribution": rank_dist,
        "settlement": rules.settlement_status(now),
        "rules": rules.settlement_status(now)["rules"],
    }


@router.get("/meta")
def meta():
    """프론트엔드가 쓰는 브랜드·계급·보직·편제·권한 매트릭스 일괄 반환."""
    with db() as conn:
        units = [repo.unit_payload(conn, u) for u in repo.unit_rows(conn)]
        positions = [
            {
                "id": p["id"], "name": p["name"], "category": p["category"], "scope": p["scope"],
                "scope_label": seed_data.POSITION_SCOPE_LABELS.get(p["scope"], p["scope"]),
                "rank_hint": p["rank_hint"], "description": p["description"], "sort_order": p["sort_order"],
            }
            for p in conn.execute("SELECT * FROM positions ORDER BY sort_order, id").fetchall()
        ]
    return {
        "ok": True,
        "brand": _brand_info(),
        "ranks": rules.rank_payload(),
        "rank_ladder": rules.RANK_LADDER,
        "rank_groups": [{"group": g, "en": e, "ranks": r} for (g, e, r) in seed_data.RANK_GROUPS],
        "positions": positions,
        "units": [
            {"id": u["id"], "slug": u["slug"], "name": u["name"], "name_en": u["name_en"], "parent_id": u["parent_id"],
             "kind": u["kind"], "kind_label": u["kind_label"], "sort_order": u["sort_order"],
             "total_count": u["total_count"]}
            for u in units
        ],
        "tiers": [{"tier": t, "label": rules.TIER_LABELS[t], "description": rules.TIER_DESCRIPTIONS[t]} for t in rules.TIERS],
        "permission_matrix": rules.permission_matrix(),
        "rules": {
            "daily_point_limit": rules.DAILY_POINT_LIMIT,
            "promotion_max_steps_per_period": rules.PROMOTION_MAX_STEPS_PER_PERIOD,
            "point_categories": ["활동", "출석", "훈련", "표창", "근무", "기타"],
            "leave_types": ["휴가", "전출"],
            "notice_categories": ["육군 본부", "사단 공지", "군사경찰단", "중대 공지"],
            "recommendation_kinds": ["상", "벌"],
        },
    }


@router.get("/ranks")
def ranks():
    return {"ok": True, "total": len(rules.RANK_LADDER), "ladder": rules.RANK_LADDER, "items": rules.rank_payload(),
            "groups": [{"group": g, "en": e, "ranks": r} for (g, e, r) in seed_data.RANK_GROUPS]}


@router.get("/positions")
def positions():
    with db() as conn:
        holders = repo.position_holders(conn)
        items = []
        for p in conn.execute("SELECT * FROM positions ORDER BY sort_order, id").fetchall():
            hs = holders.get(p["id"], [])
            items.append({
                "id": p["id"], "name": p["name"], "category": p["category"], "scope": p["scope"],
                "scope_label": seed_data.POSITION_SCOPE_LABELS.get(p["scope"], p["scope"]),
                "rank_hint": p["rank_hint"], "description": p["description"], "sort_order": p["sort_order"],
                "holders": hs, "holder_count": len(hs), "filled": bool(hs),
            })
        summary = repo.position_summary(conn)
    return {"ok": True, "total": len(items), "items": items, "summary": summary}


@router.get("/units")
def units():
    with db() as conn:
        tree = repo.org_tree(conn)
        items = [repo.unit_payload(conn, u) for u in repo.unit_rows(conn) if u["kind"] != "root"]
    return {"ok": True, "total": len(items), "items": items, "tree": tree["root"]}


@router.get("/units/{slug}")
def unit_detail(slug: str):
    with db() as conn:
        row = conn.execute("SELECT * FROM units WHERE slug = ?", (slug,)).fetchone()
        if row is None:
            raise ApiError(404, "UNIT_NOT_FOUND", "해당 부대를 찾을 수 없습니다.")
        payload = repo.unit_payload(conn, row)
        parent = None
        if row["parent_id"] is not None:
            p = conn.execute("SELECT id, slug, name FROM units WHERE id = ?", (row["parent_id"],)).fetchone()
            parent = dict(p) if p else None
        children = [
            repo.unit_payload(conn, c)
            for c in conn.execute(
                "SELECT * FROM units WHERE parent_id = ? ORDER BY sort_order, id", (row["id"],)
            ).fetchall()
        ]
        chain = repo.unit_chain(conn, row["id"])
    return {"ok": True, "unit": payload, "parent": parent, "children": children, "chain": chain}


@router.get("/org")
def org():
    with db() as conn:
        tree = repo.org_tree(conn)
        holders = repo.position_holders(conn)
        positions = []
        for p in conn.execute("SELECT * FROM positions ORDER BY sort_order, id").fetchall():
            positions.append({
                "id": p["id"], "name": p["name"], "category": p["category"], "scope": p["scope"],
                "scope_label": seed_data.POSITION_SCOPE_LABELS.get(p["scope"], p["scope"]),
                "rank_hint": p["rank_hint"],
                "holders": holders.get(p["id"], []),
            })
    return {
        "ok": True, "org": tree, "positions": positions,
        "generated_at_kst": rules.to_kst(rules.now_utc()).strftime("%Y-%m-%d %H:%M KST"),
    }


@router.get("/news")
def news(q: str | None = Query(default=None), category: str | None = Query(default=None)):
    q = (q or "").strip()
    sql = "SELECT id, title, body, category, author, pinned, created_at, updated_at FROM notices WHERE published = 1"
    params: list = []
    if category and category != "전체":
        sql += " AND category = ?"
        params.append(category)
    if q:
        if len(q) < 2:
            raise ApiError(400, "QUERY_TOO_SHORT", "검색어를 2글자 이상 입력하십시오.")
        sql += " AND title LIKE ?"
        params.append(f"%{q}%")
    sql += " ORDER BY pinned DESC, created_at DESC"
    with db() as conn:
        rows = conn.execute(sql, tuple(params)).fetchall()
        categories = [
            r["category"] for r in conn.execute("SELECT DISTINCT category FROM notices WHERE published=1").fetchall()
        ]
    items = []
    for r in rows:
        excerpt = r["body"].replace("\n", " ").strip()
        items.append({
            "id": r["id"],
            "title": r["title"],
            "excerpt": excerpt[:110] + ("…" if len(excerpt) > 110 else ""),
            "category": r["category"],
            "author": r["author"],
            "pinned": bool(r["pinned"]),
            "created_at": r["created_at"],
            "created_at_kst": rules.format_kst(r["created_at"]),
        })
    return {"ok": True, "total": len(items), "items": items, "categories": categories}


@router.get("/news/{notice_id}")
def news_detail(notice_id: int):
    with db() as conn:
        r = conn.execute("SELECT * FROM notices WHERE id = ? AND published = 1", (notice_id,)).fetchone()
    if r is None:
        raise ApiError(404, "NOTICE_NOT_FOUND", "해당 소식을 찾을 수 없습니다.")
    return {
        "ok": True,
        "notice": {
            "id": r["id"],
            "title": r["title"],
            "body": r["body"],
            "category": r["category"],
            "author": r["author"],
            "pinned": bool(r["pinned"]),
            "created_at": r["created_at"],
            "created_at_kst": rules.format_kst(r["created_at"]),
            "updated_at_kst": rules.format_kst(r["updated_at"]),
        },
    }


@router.get("/lookup")
def lookup(q: str | None = Query(default=None), nickname: str | None = Query(default=None)):
    query = (q or nickname or "").strip()
    if len(query) < 2:
        raise ApiError(400, "QUERY_TOO_SHORT", "닉네임을 2글자 이상 입력하십시오.")
    like = f"%{query}%"
    with db() as conn:
        rows = conn.execute(
            "SELECT * FROM members WHERE display_name LIKE ? OR server_nickname LIKE ? OR server_tag LIKE ? "
            "OR verification_nickname LIKE ? OR discord_handle LIKE ? ORDER BY id LIMIT 30",
            (like, like, like, like, like),
        ).fetchall()
        items = [repo.member_public(conn, r) for r in rows]
    return {
        "ok": True,
        "query": query,
        "total": len(items),
        "items": items,
        "public_scope": "표시명 · 서버 태그 · 인증 닉네임 · 계급 · 보직 · 소속(편제) · 제명 여부만 공개합니다. 디스코드 ID·접속 기록·포인트 내역은 공개하지 않습니다.",
    }


@router.get("/bans")
def public_bans(q: str | None = Query(default=None)):
    q = (q or "").strip()
    sql = "SELECT id, name, reason, banned_at FROM bans WHERE status = 'active'"
    params: list = []
    if q:
        sql += " AND name LIKE ?"
        params.append(f"%{q}%")
    sql += " ORDER BY banned_at DESC"
    with db() as conn:
        rows = conn.execute(sql, tuple(params)).fetchall()
        total_all = conn.execute("SELECT COUNT(*) AS c FROM bans WHERE status='active'").fetchone()["c"]
    items = [
        {
            "id": r["id"],
            "name": r["name"],
            "reason": r["reason"],
            "banned_at": r["banned_at"],
            "banned_at_kst": rules.format_kst(r["banned_at"])[:10] if r["banned_at"] else None,
        }
        for r in rows
    ]
    return {
        "ok": True,
        "total": len(items),
        "total_active": total_all,
        "items": items,
        "notice": "공개 제명 현황입니다. 대대장 이상이 등록한 유효한 제명(블랙리스트) 기록만 표시됩니다.",
    }
