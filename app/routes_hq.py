"""인사행정 API — /api/hq/* (세션 로그인 + 5단계 RBAC 서버단 강제 검증).

역할 티어 5단계
  member        : 본인 정보 조회 · 전입 신청 · 휴가·전출 신청 · 진급 신청
  hr (인사과)   : + 인원 명부 조회/수정 · 포인트 지급/차감(일일 한도 없음) · 포인트 내역 · 진급 검토/추천
  company_cmd   : + 전입 승인/반려 · 휴가 승인/반려 · 소속 중대원 보직 변경 · 소속 중대(산하 포함) 포인트 지급/차감 · 공지(중대 공지) 작성 · 상벌 추천
  battalion_cmd : 중대장 권한 전체 + 전출 승인/반려 · 진급 최종 승인/반려 · 중대장 임명/보직 변경 · 소속 대대(산하 포함) 포인트 지급/차감 · 제명 · 상벌 심의 · 공지 게시
  admin         : 전체 권한 + 역할/권한 매핑 · 감사 로그 · 접속 기록 · 사용자 권한 관리
"""
from __future__ import annotations

from datetime import datetime
from typing import Any

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel

from . import auth, discord_dm, repo, rules, seed_data
from .config import settings
from .db import db
from .errors import ApiError

router = APIRouter(prefix="/api/hq", tags=["hq"])

POINT_CATEGORIES = ["활동", "출석", "훈련", "표창", "근무", "기타"]
LEAVE_TYPES = ["휴가", "전출"]
LEAVE_STATUS_LABELS = {"pending": "검토 대기", "approved": "승인", "rejected": "반려", "released": "복귀(해제)"}
NOTICE_CATEGORIES = ["육군 본부", "사단 공지", "군사경찰단", "중대 공지"]
RECOMMENDATION_KINDS = ["상", "벌"]


def _ip(request: Request) -> str:
    return auth.client_ip(request)


def _member_or_404(conn, member_id: int):
    row = conn.execute("SELECT * FROM members WHERE id = ?", (member_id,)).fetchone()
    if row is None:
        raise ApiError(404, "MEMBER_NOT_FOUND", "해당 인원을 찾을 수 없습니다.")
    return row


def _parse_date(value: str, field: str):
    try:
        return datetime.strptime(value, "%Y-%m-%d").date()
    except (ValueError, TypeError):
        raise ApiError(400, "INVALID_DATE", f"{field}은(는) YYYY-MM-DD 형식이어야 합니다.")


def _can(user: dict, perm: str) -> bool:
    return perm in user.get("permissions", [])


def _notify(fn) -> None:
    """인사 이벤트 디스코드 봇 DM 알림 훅.

    · DISCORD_BOT_TOKEN 미설정 시 아무 일도 하지 않는다.
    · 알림 조회·발송 중 어떤 예외가 나도 본 API 응답에는 영향을 주지 않는다.
    """
    if not discord_dm.bot_ready(settings):
        return
    try:
        with db() as nconn:
            fn(nconn)
    except Exception as exc:  # noqa: BLE001
        discord_dm.log(f"알림 훅 예외: {exc}")


def _require_self_scope(user: dict, member_id: int | None, conn) -> int:
    """본인만 가능한 요청에서 대상 member_id 를 확정한다 (타인 지정 시 403)."""
    own = auth.self_member_row(conn, user)
    can_other = _can(user, "roster.view")
    if member_id is None:
        if own is None:
            raise ApiError(409, "SELF_MEMBER_NOT_FOUND", "명부에 연결된 본인 인원이 없습니다. 먼저 전입 신청을 하거나 관리자에게 문의하세요.")
        return own["id"]
    if can_other:
        _member_or_404(conn, member_id)
        return member_id
    if own is None or own["id"] != member_id:
        raise ApiError(403, "SELF_ONLY", "본인에 대해서만 신청할 수 있습니다.")
    return member_id


def _point_scope_unit_ids(conn, user: dict) -> set[int] | None:
    """포인트 지급·조회 가능 부대 id 집합 (소속 본부 스코프).

    · None  : 전체 인원 대상 — 총관리자(admin)·인사과(hr)
    · set() : 대상 없음 — 소속 부대가 없는 특수 케이스(500 없이 차단)
    · set   : 본인 소속 부대 트리(본인 부대 + 하위 부대)만 — company_cmd·battalion_cmd
      (대대장 이상이 사단 본부·군사경찰단 본부·군수부대 본부 등 지휘부에 있으면 상위 편성 전체)
    """
    eff_tier = user.get("effective_tier") or user.get("tier")
    mode = rules.point_scope_mode(eff_tier)
    if mode == "all":
        return None
    if mode != "unit":
        return set()
    member = auth.self_member_row(conn, user)
    if member is None or member["unit_id"] is None:
        return set()
    row = conn.execute(
        "SELECT id, kind, parent_id FROM units WHERE id = ?", (int(member["unit_id"]),)
    ).fetchone()
    if row is None:
        return set()
    parent_kind = None
    if row["parent_id"] is not None:
        parent = conn.execute("SELECT kind FROM units WHERE id = ?", (row["parent_id"],)).fetchone()
        parent_kind = parent["kind"] if parent is not None else None
    root_id = rules.point_scope_root(
        int(row["id"]), row["kind"], row["parent_id"], parent_kind, eff_tier
    )
    return set(repo.subtree_ids(conn, root_id))


def _in_point_scope(scope_ids: set[int] | None, member_row) -> bool:
    """대상 인원이 포인트 스코프 안에 있는지 (scope_ids None = 전체)."""
    if scope_ids is None:
        return True
    return member_row["unit_id"] is not None and int(member_row["unit_id"]) in scope_ids


def _point_scope_error(verb: str = "지급·차감") -> ApiError:
    return ApiError(
        403,
        "POINT_SCOPE_MISMATCH",
        f"소속 부대(본인 부대 및 하위 부대) 인원에게만 포인트를 {verb}할 수 있습니다.",
    )


# ════════════════════════════════════════════════════════════════════════
# 요약 · 결산 · 내 정보 · 권한
# ════════════════════════════════════════════════════════════════════════
def _audit_dict(r) -> dict:
    return {
        "id": r["id"],
        "actor_discord_id": r["actor_discord_id"],
        "actor_name": r["actor_name"],
        "actor_tier": r["actor_tier"] if "actor_tier" in r.keys() else None,
        "action": r["action"],
        "target_type": r["target_type"],
        "target_id": r["target_id"],
        "detail": r["detail"],
        "ip": r["ip"],
        "created_at": r["created_at"],
        "created_at_kst": rules.format_kst(r["created_at"]),
    }


@router.get("/summary")
def summary(user: dict = Depends(auth.require_user)):
    now = rules.now_utc()
    start_iso, end_iso = rules.kst_day_bounds_utc(now)
    with db() as conn:
        def count(sql: str, params: tuple = ()) -> int:
            return int(conn.execute(sql, params).fetchone()["c"])

        stats = {
            "members_total": count("SELECT COUNT(*) AS c FROM members"),
            "members_pending": count("SELECT COUNT(*) AS c FROM members WHERE status='pending'"),
            "members_active": count("SELECT COUNT(*) AS c FROM members WHERE status='active'"),
            "members_vacation": count("SELECT COUNT(*) AS c FROM members WHERE status='vacation'"),
            "members_transferred": count("SELECT COUNT(*) AS c FROM members WHERE status='transferred'"),
            "members_banned": count("SELECT COUNT(*) AS c FROM members WHERE status='banned'"),
            "pending_enlistments": count("SELECT COUNT(*) AS c FROM enlistments WHERE status='pending'"),
            "pending_promotions": count("SELECT COUNT(*) AS c FROM promotions WHERE status IN ('pending','recommended')"),
            "pending_leaves": count("SELECT COUNT(*) AS c FROM leaves WHERE status='pending'"),
            "pending_recommendations": count("SELECT COUNT(*) AS c FROM recommendations WHERE status='pending'"),
            "active_bans": count("SELECT COUNT(*) AS c FROM bans WHERE status='active'"),
            "notices_total": count("SELECT COUNT(*) AS c FROM notices"),
            "notices_draft": count("SELECT COUNT(*) AS c FROM notices WHERE published=0"),
            "users_total": count("SELECT COUNT(*) AS c FROM users"),
            "logins_today": count(
                "SELECT COUNT(*) AS c FROM login_logs WHERE action='login' AND created_at >= ? AND created_at < ?",
                (start_iso, end_iso),
            ),
            "points_granted_today": int(
                conn.execute(
                    "SELECT COALESCE(SUM(delta),0) AS s FROM points_ledger WHERE delta > 0 AND created_at >= ? AND created_at < ?",
                    (start_iso, end_iso),
                ).fetchone()["s"]
            ),
            "points_entries_today": count(
                "SELECT COUNT(*) AS c FROM points_ledger WHERE created_at >= ? AND created_at < ?",
                (start_iso, end_iso),
            ),
            "positions_total": count("SELECT COUNT(*) AS c FROM positions"),
            "positions_filled": len([1 for pid, hs in repo.position_holders(conn).items() if hs]),
        }
        recent_audit: list[dict] = []
        if _can(user, "roster.view"):
            rows = conn.execute("SELECT * FROM audit_logs ORDER BY id DESC LIMIT 6").fetchall()
            recent_audit = [_audit_dict(r) for r in rows]
    return {
        "ok": True,
        "me": user,
        "stats": stats,
        "settlement": rules.settlement_status(now),
        "daily_point_limit": rules.DAILY_POINT_LIMIT,
        "recent_audit": recent_audit,
    }


@router.get("/settlement/current")
def settlement_current(user: dict = Depends(auth.require_user)):
    now = rules.now_utc()
    status = rules.settlement_status(now)
    pid = status["period_id"]
    k_now = rules.to_kst(now)
    monday, sunday = rules.week_period(k_now.date())
    from datetime import datetime as dt, time as dtime, timedelta as td

    period_start = rules.iso(dt.combine(monday, dtime(0, 0), tzinfo=rules.KST))
    period_end = rules.iso(dt.combine(sunday + td(days=1), dtime(0, 0), tzinfo=rules.KST))

    members_payload: list[dict] = []
    totals = {"points_granted": 0, "steps_used": 0, "steps_approved": 0, "steps_pending": 0, "pending_requests": 0}
    view_all = _can(user, "settlement.view_all")
    with db() as conn:
        rows = conn.execute("SELECT * FROM members ORDER BY id").fetchall()
        for m in rows:
            pts = int(
                conn.execute(
                    "SELECT COALESCE(SUM(delta),0) AS s FROM points_ledger WHERE member_id=? AND delta>0 "
                    "AND created_at >= ? AND created_at < ?",
                    (m["id"], period_start, period_end),
                ).fetchone()["s"]
            )
            approved = repo.period_steps_used(conn, m["id"], pid, include_pending=False)
            total_used = repo.period_steps_used(conn, m["id"], pid)
            pending = total_used - approved
            pending_count = int(
                conn.execute(
                    "SELECT COUNT(*) AS c FROM promotions WHERE member_id=? AND period_id=? AND status IN ('pending','recommended')",
                    (m["id"], pid),
                ).fetchone()["c"]
            )
            totals["points_granted"] += pts
            totals["steps_used"] += total_used
            totals["steps_approved"] += approved
            totals["steps_pending"] += pending
            totals["pending_requests"] += pending_count
            if view_all:
                pos = repo.position_of(conn, m["position_id"])
                unit = repo.unit_of(conn, m["unit_id"])
                members_payload.append({
                    "member_id": m["id"],
                    "display_name": m["display_name"],
                    "server_tag": m["server_tag"],
                    "rank": m["rank"],
                    "position_name": pos["name"] if pos else None,
                    "unit_name": unit["name"] if unit else None,
                    "status": m["status"],
                    "points_granted": pts,
                    "steps_approved": approved,
                    "steps_pending": pending,
                    "steps_used": total_used,
                    "max_steps": rules.PROMOTION_MAX_STEPS_PER_PERIOD,
                    "steps_remaining": max(0, rules.PROMOTION_MAX_STEPS_PER_PERIOD - total_used),
                    "pending_requests": pending_count,
                })
    return {
        "ok": True,
        "settlement": status,
        "period": {
            "period_id": pid,
            "start": period_start,
            "end": period_end,
            "start_kst": rules.format_kst(period_start),
            "end_kst": rules.format_kst(period_end),
            "totals": totals,
        },
        "members": members_payload,
    }


@router.get("/permissions")
def permissions(user: dict = Depends(auth.require_user)):
    return {
        "ok": True,
        "tiers": [{"tier": t, "label": rules.TIER_LABELS[t], "description": rules.TIER_DESCRIPTIONS[t]} for t in rules.TIERS],
        "matrix": rules.permission_matrix(),
        "my_tier": user["tier"],
        "my_effective_tier": user.get("effective_tier") or user["tier"],
        "my_permissions": user["permissions"],
    }


@router.get("/me")
def my_info(user: dict = Depends(auth.require_user)):
    with db() as conn:
        row = auth.self_member_row(conn, user)
        point_scope_ids = _point_scope_unit_ids(conn, user)
        payload = None
        if row is not None:
            payload = repo.member_full(conn, row)
            payload["points_ledger"] = [
                _point_dict(p)
                for p in conn.execute(
                    "SELECT * FROM points_ledger WHERE member_id=? ORDER BY id DESC LIMIT 10", (row["id"],)
                ).fetchall()
            ]
            payload["promotions"] = [
                _promotion_dict(p)
                for p in conn.execute("SELECT * FROM promotions WHERE member_id=? ORDER BY id DESC LIMIT 10", (row["id"],)).fetchall()
            ]
            payload["leaves"] = [
                _leave_dict(l)
                for l in conn.execute("SELECT * FROM leaves WHERE member_id=? ORDER BY id DESC LIMIT 10", (row["id"],)).fetchall()
            ]
            payload["enlistments"] = [
                _enlistment_with_names(conn, e)
                for e in conn.execute(
                    "SELECT * FROM enlistments WHERE applicant_discord_id=? ORDER BY id DESC LIMIT 10", (user["discord_id"],)
                ).fetchall()
            ]
            payload["recommendations"] = [
                _recommendation_dict(r)
                for r in conn.execute("SELECT * FROM recommendations WHERE member_id=? ORDER BY id DESC LIMIT 10", (row["id"],)).fetchall()
            ]
        else:
            payload = {
                "enlistments": [
                    _enlistment_with_names(conn, e)
                    for e in conn.execute(
                        "SELECT * FROM enlistments WHERE applicant_discord_id=? ORDER BY id DESC LIMIT 10", (user["discord_id"],)
                    ).fetchall()
                ],
            }
    point_scope = {
        "all": point_scope_ids is None,
        "unit_ids": sorted(point_scope_ids) if point_scope_ids is not None else [],
    }
    return {"ok": True, "user": user, "member": row is not None, "self": payload, "point_scope": point_scope}


# ════════════════════════════════════════════════════════════════════════
# 인원 · 보직
# ════════════════════════════════════════════════════════════════════════
@router.get("/members")
def list_members(
    q: str | None = Query(default=None),
    status: str | None = Query(default=None),
    unit_id: int | None = Query(default=None),
    user: dict = Depends(auth.require_perm("roster.view")),
):
    with db() as conn:
        sql = "SELECT * FROM members"
        where: list[str] = []
        params: list[Any] = []
        if q:
            like = f"%{q.strip()}%"
            where.append(
                "(display_name LIKE ? OR server_nickname LIKE ? OR server_tag LIKE ? OR verification_nickname LIKE ? OR discord_handle LIKE ?)"
            )
            params.extend([like, like, like, like, like])
        if status:
            where.append("status = ?")
            params.append(status)
        if unit_id is not None:
            ids = repo.subtree_ids(conn, unit_id)
            placeholders = ",".join("?" for _ in ids)
            where.append(f"unit_id IN ({placeholders})")
            params.extend(ids)
        if where:
            sql += " WHERE " + " AND ".join(where)
        sql += " ORDER BY id"
        rows = conn.execute(sql, tuple(params)).fetchall()
        can_points = _can(user, "points.view")
        scope_ids = _point_scope_unit_ids(conn, user) if can_points else set()
        items = []
        for r in rows:
            # 포인트 스코프 밖 인원에게는 포인트 합계를 노출하지 않는다 (소속 본부는 본인 부대 트리만)
            with_points = can_points and _in_point_scope(scope_ids, r)
            item = repo.member_brief(conn, r, with_points=with_points)
            item["note"] = r["note"]
            item["period_steps_used"] = repo.period_steps_used(conn, r["id"], rules.period_id())
            items.append(item)
    return {"ok": True, "total": len(items), "items": items}


@router.get("/members/{member_id}")
def member_detail(member_id: int, user: dict = Depends(auth.require_perm("roster.view"))):
    with db() as conn:
        row = _member_or_404(conn, member_id)
        data = repo.member_full(conn, row)
        can_points = _can(user, "points.view")
        scope_ids = _point_scope_unit_ids(conn, user) if can_points else set()
        if can_points and _in_point_scope(scope_ids, row):
            data["points_ledger"] = [
                _point_dict(p)
                for p in conn.execute(
                    "SELECT * FROM points_ledger WHERE member_id=? ORDER BY id DESC LIMIT 10", (member_id,)
                ).fetchall()
            ]
        else:
            data.pop("points", None)
            data["points_ledger"] = []
        data["promotions"] = [
            _promotion_dict(p)
            for p in conn.execute("SELECT * FROM promotions WHERE member_id=? ORDER BY id DESC LIMIT 20", (member_id,)).fetchall()
        ]
        data["leaves"] = [
            _leave_dict(l)
            for l in conn.execute("SELECT * FROM leaves WHERE member_id=? ORDER BY id DESC LIMIT 20", (member_id,)).fetchall()
        ]
        data["enlistments"] = [
            _enlistment_dict(e)
            for e in conn.execute("SELECT * FROM enlistments WHERE created_member_id=? OR applicant_discord_id=(SELECT discord_id FROM members WHERE id=?) ORDER BY id DESC LIMIT 20", (member_id, member_id)).fetchall()
        ]
        data["recommendations"] = [
            _recommendation_dict(r)
            for r in conn.execute("SELECT * FROM recommendations WHERE member_id=? ORDER BY id DESC LIMIT 20", (member_id,)).fetchall()
        ]
        data["bans"] = [
            dict(b) for b in conn.execute("SELECT * FROM bans WHERE member_id=? ORDER BY id DESC", (member_id,)).fetchall()
        ]
    return {"ok": True, "member": data}


class MemberPatch(BaseModel):
    display_name: str | None = None
    server_tag: str | None = None
    discord_handle: str | None = None
    discord_id: str | None = None
    verification_nickname: str | None = None
    verification_evidence: str | None = None
    joined_at: str | None = None
    note: str | None = None
    rank: str | None = None


@router.patch("/members/{member_id}")
def update_member(member_id: int, body: MemberPatch, request: Request, user: dict = Depends(auth.require_perm("member.edit"))):
    fields = body.model_dump(exclude_unset=True)
    if not fields:
        raise ApiError(400, "NO_CHANGES", "수정할 항목이 없습니다.")
    allowed = {"display_name", "server_tag", "discord_handle", "discord_id", "verification_nickname",
               "verification_evidence", "joined_at", "note", "rank"}
    fields = {k: (v.strip() if isinstance(v, str) else v) or None for k, v in fields.items() if k in allowed}
    if "display_name" in fields and not fields["display_name"]:
        raise ApiError(400, "DISPLAY_NAME_REQUIRED", "표시명은 비울 수 없습니다.")
    if "rank" in fields and fields["rank"] is not None and fields["rank"] not in rules.RANK_SET:
        raise ApiError(400, "INVALID_RANK", "계급은 대한민국 육군 공식 19계급(이병~대장) 중 하나여야 합니다.")
    with db() as conn:
        row = _member_or_404(conn, member_id)
        before = {k: row[k] for k in fields}
        set_sql = ", ".join(f"{k} = ?" for k in fields)
        conn.execute(f"UPDATE members SET {set_sql} WHERE id = ?", (*fields.values(), member_id))
        repo.audit(conn, user, "member.update", "member", member_id, {"before": before, "after": fields}, _ip(request))
        updated = repo.member_full(conn, _member_or_404(conn, member_id))
    return {"ok": True, "member": updated}


class AssignmentBody(BaseModel):
    position_id: int | None = None
    unit_id: int | None = None


@router.patch("/members/{member_id}/assignment")
def update_assignment(member_id: int, body: AssignmentBody, request: Request, user: dict = Depends(auth.require_perm("member.position.edit"))):
    """보직·소속 부대 변경.
    company_cmd : 현재 중대 소속 인원 + 중대급 보직(군사경찰·일반병·중대장·부중대장·행보관)만.
    battalion_cmd : 사단·군사경찰단 보직을 제외한 모든 보직 (중대장 임명·보직 변경 포함).
    admin : 전체.
    """
    fields = body.model_dump(exclude_unset=True)
    if not fields:
        raise ApiError(400, "NO_CHANGES", "변경할 보직 또는 부대가 없습니다.")
    tier = user.get("effective_tier") or user["tier"]  # 실효 티어 반영 (군수 · 최고지휘부 직책 = admin)
    with db() as conn:
        row = _member_or_404(conn, member_id)
        cur_pos = repo.position_of(conn, row["position_id"])
        cur_unit = conn.execute("SELECT * FROM units WHERE id = ?", (row["unit_id"],)).fetchone() if row["unit_id"] else None
        new_pos = None
        new_unit = None
        if "position_id" in fields:
            if fields["position_id"] is None:
                if tier != "admin":
                    raise ApiError(403, "PERMISSION_DENIED", "보직 해제는 총관리자만 할 수 있습니다.")
            else:
                new_pos = conn.execute("SELECT * FROM positions WHERE id = ?", (fields["position_id"],)).fetchone()
                if new_pos is None:
                    raise ApiError(400, "UNKNOWN_POSITION", "존재하지 않는 보직입니다.")
        if "unit_id" in fields:
            if fields["unit_id"] is None:
                if tier != "admin":
                    raise ApiError(403, "PERMISSION_DENIED", "소속 부대 해제는 총관리자만 할 수 있습니다.")
            else:
                new_unit = conn.execute("SELECT * FROM units WHERE id = ?", (fields["unit_id"],)).fetchone()
                if new_unit is None:
                    raise ApiError(400, "UNKNOWN_UNIT", "존재하지 않는 부대입니다.")
                if new_unit["kind"] == "root":
                    raise ApiError(400, "INVALID_UNIT", "최상위 루트 부대에는 배속할 수 없습니다.")

        if tier == "company_cmd":
            if cur_pos is not None and cur_pos["scope"] not in seed_data.COMPANY_SCOPE_POSITIONS:
                raise ApiError(403, "PERMISSION_DENIED", "중대장은 중대급 보직자만 변경할 수 있습니다. (대상: 중대장 이상 보직)")
            if cur_unit is not None and cur_unit["kind"] not in seed_data.COMPANY_SCOPE_UNIT_KINDS:
                raise ApiError(403, "PERMISSION_DENIED", "중대장은 중대 소속 인원만 변경할 수 있습니다.")
            if new_pos is not None and new_pos["scope"] not in seed_data.COMPANY_SCOPE_POSITIONS:
                raise ApiError(403, "PERMISSION_DENIED", "중대장은 중대급 보직만 부여할 수 있습니다.")
            if new_unit is not None and new_unit["kind"] not in seed_data.COMPANY_SCOPE_UNIT_KINDS:
                raise ApiError(403, "PERMISSION_DENIED", "중대장은 중대 부대만 지정할 수 있습니다.")
        elif tier == "battalion_cmd":
            if cur_pos is not None and cur_pos["scope"] in ("division", "corps", "hq"):
                raise ApiError(403, "PERMISSION_DENIED", "대대장은 사단·군사경찰단·최고지휘부 보직자를 변경할 수 없습니다.")
            if new_pos is not None and new_pos["scope"] in ("division", "corps", "hq"):
                raise ApiError(403, "PERMISSION_DENIED", "대대장은 사단·군사경찰단·최고지휘부 보직을 부여할 수 없습니다.")

        updates: dict[str, Any] = {}
        if "position_id" in fields:
            updates["position_id"] = fields["position_id"]
        if "unit_id" in fields:
            updates["unit_id"] = fields["unit_id"]
        before = {"position_id": row["position_id"], "unit_id": row["unit_id"]}
        set_sql = ", ".join(f"{k} = ?" for k in updates)
        conn.execute(f"UPDATE members SET {set_sql} WHERE id = ?", (*updates.values(), member_id))
        repo.audit(
            conn, user, "member.assignment.update", "member", member_id,
            {"member": row["display_name"], "before": before, "after": updates,
             "position": new_pos["name"] if new_pos is not None else None,
             "unit": new_unit["name"] if new_unit is not None else None},
            _ip(request),
        )
        updated = repo.member_full(conn, _member_or_404(conn, member_id))
    # ── 봇 DM: 보직·부대 변경 (varok.io 스타일, 슬레이트) ──
    new_pos_name = (updated.get("position") or {}).get("name")
    new_unit_name = (updated.get("unit") or {}).get("name")
    parts: list[str] = []
    if "position_id" in fields:
        parts.append(f"보직 {new_pos_name}" if new_pos_name else "보직 해제")
    if "unit_id" in fields:
        parts.append(f"소속 {new_unit_name}" if new_unit_name else "소속 해제")
    if "position_id" in fields:
        assign_title = new_pos_name or "보직 해제"
    else:
        assign_title = new_unit_name or "부대 해제"
    assign_detail = " · ".join(parts)
    _notify(lambda nconn: discord_dm.send_member_dm(
        nconn, settings, member_id,
        header=discord_dm.HEADER_ASSIGNMENT, title=assign_title, color=discord_dm.COLOR_CHANGE,
        detail=assign_detail, actor=user, action="보직 변경", link_label="인사행정",
    ))
    return {"ok": True, "member": updated}


# ════════════════════════════════════════════════════════════════════════
# 포인트 (인사과 · 일일 지급 한도 없음)
# ════════════════════════════════════════════════════════════════════════
def _point_dict(r) -> dict:
    d = dict(r)
    d["created_at_kst"] = rules.format_kst(r["created_at"])
    return d


@router.get("/points")
def list_points(
    member_id: int | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    user: dict = Depends(auth.require_perm("points.view")),
):
    with db() as conn:
        # 소속 본부(company_cmd·battalion_cmd)는 본인 부대 트리 인원 내역만 조회한다 (admin·hr = None 전체)
        scope_ids = _point_scope_unit_ids(conn, user)
        if member_id is not None:
            target = _member_or_404(conn, member_id)
            if not _in_point_scope(scope_ids, target):
                raise _point_scope_error("조회")
        sql = (
            "SELECT p.*, m.display_name, m.server_tag FROM points_ledger p "
            "JOIN members m ON m.id = p.member_id"
        )
        where: list[str] = []
        params: list[Any] = []
        if member_id is not None:
            where.append("p.member_id = ?")
            params.append(member_id)
        if scope_ids is not None:
            if not scope_ids:
                where.append("1 = 0")
            else:
                ph = ",".join("?" for _ in sorted(scope_ids))
                where.append(f"m.unit_id IN ({ph})")
                params.extend(sorted(scope_ids))
        if where:
            sql += " WHERE " + " AND ".join(where)
        sql += " ORDER BY p.id DESC LIMIT ?"
        params.append(limit)
        rows = conn.execute(sql, tuple(params)).fetchall()
        items = []
        for r in rows:
            d = _point_dict(r)
            d["member_name"] = r["display_name"]
            d["member_tag"] = r["server_tag"]
            items.append(d)
        start_iso, end_iso = rules.kst_day_bounds_utc()
        today_sql = (
            "SELECT COALESCE(SUM(delta),0) AS s FROM points_ledger "
            "WHERE delta>0 AND created_at >= ? AND created_at < ?"
        )
        today_params: list[Any] = [start_iso, end_iso]
        if scope_ids is not None:
            if not scope_ids:
                today_sql += " AND 1 = 0"
            else:
                ph = ",".join("?" for _ in sorted(scope_ids))
                today_sql += f" AND member_id IN (SELECT id FROM members WHERE unit_id IN ({ph}))"
                today_params.extend(sorted(scope_ids))
        today_total = int(conn.execute(today_sql, tuple(today_params)).fetchone()["s"])
        summary = None
        if member_id is not None:
            summary = repo.points_summary(conn, member_id)
    return {
        "ok": True,
        "total": len(items),
        "items": items,
        "summary": summary,
        "daily_limit": rules.DAILY_POINT_LIMIT,
        "granted_today_total": today_total,
        "scope": {
            "all": scope_ids is None,
            "unit_ids": sorted(scope_ids) if scope_ids is not None else [],
        },
    }


class PointBody(BaseModel):
    member_id: int
    delta: int
    reason: str
    category: str = "활동"


@router.post("/points")
def create_point(body: PointBody, request: Request, user: dict = Depends(auth.require_perm("points.grant"))):
    reason = body.reason.strip()
    if not reason:
        raise ApiError(400, "REASON_REQUIRED", "지급·차감 사유를 입력하십시오.")
    if len(reason) > 200:
        raise ApiError(400, "REASON_TOO_LONG", "사유는 200자 이내로 입력하십시오.")
    if body.delta == 0:
        raise ApiError(400, "INVALID_DELTA", "포인트 증감 값은 0일 수 없습니다.")
    # 일일 지급 한도는 없음 — 악의적/오타 방지용 1회 안전 상한만 유지
    if body.delta > rules.POINT_MAX_PER_GRANT:
        raise ApiError(400, "INVALID_DELTA", f"한 번에 지급할 수 있는 최대 포인트는 {rules.POINT_MAX_PER_GRANT}P 입니다.")
    if body.delta < -10000:
        raise ApiError(400, "INVALID_DELTA", "차감 값이 너무 큽니다.")
    category = body.category if body.delta > 0 else "차감"
    if body.delta > 0 and category not in POINT_CATEGORIES:
        raise ApiError(400, "INVALID_CATEGORY", f"분류는 {', '.join(POINT_CATEGORIES)} 중 하나여야 합니다.")

    now = rules.now_utc()
    with db() as conn:
        row = _member_or_404(conn, body.member_id)
        # 소속 본부(company_cmd·battalion_cmd)는 본인 부대 트리(본인 부대 + 하위 부대) 인원에게만 지급·차감 가능
        scope_ids = _point_scope_unit_ids(conn, user)
        if not _in_point_scope(scope_ids, row):
            raise _point_scope_error("지급·차감")
        cur = conn.execute(
            "INSERT INTO points_ledger(member_id, delta, reason, category, granted_by, created_at) VALUES(?,?,?,?,?,?)",
            (body.member_id, body.delta, reason, category, user["display_name"], rules.iso(now)),
        )
        entry_id = cur.lastrowid
        after = repo.points_summary(conn, body.member_id, now)
        repo.audit(
            conn, user, "points.grant" if body.delta > 0 else "points.deduct", "member", body.member_id,
            {"entry_id": entry_id, "delta": body.delta, "reason": reason, "category": category,
             "member": row["display_name"], "today_granted": after["today_granted"]},
            _ip(request),
        )
        entry = conn.execute(
            "SELECT p.*, m.display_name AS member_name FROM points_ledger p JOIN members m ON m.id=p.member_id WHERE p.id=?",
            (entry_id,),
        ).fetchone()
    # ── 봇 DM: 포인트 지급(초록 +NP) / 차감(빨강 -NP) ──
    if body.delta > 0:
        _notify(lambda nconn: discord_dm.send_member_dm(
            nconn, settings, body.member_id,
            header=discord_dm.HEADER_POINT_GRANT, title=f"+{body.delta}P", color=discord_dm.COLOR_APPROVE,
            detail=f"{category} · {reason} · 누적 {after['total']}P",
            actor=user, action="지급", link_label="내 포인트",
        ))
    else:
        _notify(lambda nconn: discord_dm.send_member_dm(
            nconn, settings, body.member_id,
            header=discord_dm.HEADER_POINT_DEDUCT, title=f"{body.delta}P", color=discord_dm.COLOR_REJECT,
            detail=f"{reason} · 누적 {after['total']}P",
            actor=user, action="차감", link_label="내 포인트",
        ))
    return {"ok": True, "entry": _point_dict(entry), "summary": after}


# ════════════════════════════════════════════════════════════════════════
# 진급 (단원 신청 → 인사과 검토/추천 → 대대장 최종 승인)
# ════════════════════════════════════════════════════════════════════════
def _promotion_dict(r) -> dict:
    d = dict(r)
    d["created_at_kst"] = rules.format_kst(r["created_at"])
    d["recommended_at_kst"] = rules.format_kst(r["recommended_at"]) if r["recommended_at"] else None
    d["reviewed_at_kst"] = rules.format_kst(r["reviewed_at"])
    return d


@router.get("/promotions")
def list_promotions(status: str | None = Query(default=None), user: dict = Depends(auth.require_user)):
    with db() as conn:
        sql = "SELECT p.*, m.display_name, m.server_tag, m.rank AS member_rank FROM promotions p JOIN members m ON m.id=p.member_id"
        params: list[Any] = []
        where: list[str] = []
        if status:
            where.append("p.status = ?")
            params.append(status)
        if not (_can(user, "promotion.review") or _can(user, "promotion.approve")):
            own = auth.self_member_row(conn, user)
            if own is None:
                return {"ok": True, "total": 0, "items": [], "period_id": rules.period_id(),
                        "max_steps": rules.PROMOTION_MAX_STEPS_PER_PERIOD, "rank_ladder": rules.RANK_LADDER}
            where.append("p.member_id = ?")
            params.append(own["id"])
        if where:
            sql += " WHERE " + " AND ".join(where)
        sql += " ORDER BY p.id DESC LIMIT 200"
        rows = conn.execute(sql, tuple(params)).fetchall()
        items = []
        for r in rows:
            d = _promotion_dict(r)
            d["member_name"] = r["display_name"]
            d["member_tag"] = r["server_tag"]
            d["member_rank"] = r["member_rank"]
            items.append(d)
    return {"ok": True, "total": len(items), "items": items, "period_id": rules.period_id(),
            "max_steps": rules.PROMOTION_MAX_STEPS_PER_PERIOD, "rank_ladder": rules.RANK_LADDER}


class PromotionBody(BaseModel):
    member_id: int | None = None
    from_rank: str | None = None
    to_rank: str
    reason: str | None = None


@router.post("/promotions")
def request_promotion(body: PromotionBody, request: Request, user: dict = Depends(auth.require_perm("promotion.apply"))):
    if body.to_rank not in rules.RANK_SET:
        raise ApiError(400, "INVALID_RANK", "진급 후 계급은 대한민국 육군 공식 19계급(이병~대장) 중 하나여야 합니다.")
    now = rules.now_utc()
    pid = rules.period_id(now)
    with db() as conn:
        member_id = _require_self_scope(user, body.member_id, conn)
        row = _member_or_404(conn, member_id)
        current_rank = row["rank"]
        if not current_rank:
            raise ApiError(409, "RANK_NOT_SET", f"{row['display_name']} 님은 아직 계급이 부여되지 않아 진급 신청을 할 수 없습니다.")
        if body.from_rank and body.from_rank != current_rank:
            raise ApiError(409, "RANK_MISMATCH", f"현재 계급({current_rank})과 신청 시작 계급({body.from_rank})이 다릅니다.")
        from_rank = current_rank
        steps = rules.rank_steps(from_rank, body.to_rank)
        if steps is None or steps <= 0:
            raise ApiError(400, "INVALID_RANK_ORDER", "진급 후 계급은 현재 계급보다 높아야 합니다.")
        if steps > rules.PROMOTION_MAX_STEPS_PER_PERIOD:
            raise ApiError(400, "TOO_MANY_STEPS", f"한 번에 최대 {rules.PROMOTION_MAX_STEPS_PER_PERIOD}단계까지만 진급할 수 있습니다.")
        if row["status"] in ("banned", "transferred", "pending"):
            label = repo.STATUS_LABELS[row["status"]]
            extra_msg = " 전입 승인 후 진급할 수 있습니다." if row["status"] == "pending" else ""
            raise ApiError(409, "MEMBER_NOT_ACTIVE", f"{row['display_name']} 님은 현재 '{label}' 상태라 진급할 수 없습니다.{extra_msg}")
        pending = conn.execute(
            "SELECT id FROM promotions WHERE member_id=? AND status IN ('pending','recommended')", (member_id,)
        ).fetchone()
        if pending:
            raise ApiError(409, "PROMOTION_PENDING", "이미 처리 대기 중인 진급 신청이 있습니다.")
        used = repo.period_steps_used(conn, member_id, pid)
        if used + steps > rules.PROMOTION_MAX_STEPS_PER_PERIOD:
            raise ApiError(
                409,
                "PROMOTION_STEP_LIMIT",
                f"기간({pid})당 최대 {rules.PROMOTION_MAX_STEPS_PER_PERIOD}단계까지 진급할 수 있습니다. "
                f"이미 {used}단계 사용 · 요청 {steps}단계",
                extra={"period_id": pid, "used": used, "max_steps": rules.PROMOTION_MAX_STEPS_PER_PERIOD, "requested_steps": steps},
            )
        cur = conn.execute(
            "INSERT INTO promotions(member_id, from_rank, to_rank, steps, period_id, reason, status, requested_by, created_at) "
            "VALUES(?,?,?,?,?,?, 'pending', ?, ?)",
            (member_id, from_rank, body.to_rank, steps, pid, (body.reason or "").strip() or None,
             user["display_name"], rules.iso(now)),
        )
        promo_id = cur.lastrowid
        repo.audit(conn, user, "promotion.request", "promotion", promo_id,
                   {"member": row["display_name"], "from": from_rank, "to": body.to_rank, "steps": steps, "period": pid},
                   _ip(request))
        r = conn.execute(
            "SELECT p.*, m.display_name AS member_name FROM promotions p JOIN members m ON m.id=p.member_id WHERE p.id=?",
            (promo_id,),
        ).fetchone()
    return {"ok": True, "promotion": _promotion_dict(r), "period_steps_used": used + steps,
            "period_steps_remaining": rules.PROMOTION_MAX_STEPS_PER_PERIOD - (used + steps)}


class ReviewBody(BaseModel):
    note: str | None = None


@router.post("/promotions/{promo_id}/recommend")
def recommend_promotion(promo_id: int, body: ReviewBody, request: Request, user: dict = Depends(auth.require_perm("promotion.review"))):
    """인사과 검토/추천 — 최종 승인 권한은 대대장 이상."""
    now = rules.iso(rules.now_utc())
    with db() as conn:
        r = conn.execute("SELECT * FROM promotions WHERE id=?", (promo_id,)).fetchone()
        if r is None:
            raise ApiError(404, "PROMOTION_NOT_FOUND", "해당 진급 신청을 찾을 수 없습니다.")
        if r["status"] != "pending":
            raise ApiError(409, "INVALID_STATE", f"검토 대기 중인 신청만 추천할 수 있습니다. (상태: {r['status']})")
        conn.execute(
            "UPDATE promotions SET status='recommended', recommended_by=?, recommended_at=?, recommend_note=? WHERE id=?",
            (user["display_name"], now, (body.note or "").strip() or None, promo_id),
        )
        m = _member_or_404(conn, r["member_id"])
        repo.audit(conn, user, "promotion.recommend", "promotion", promo_id,
                   {"member": m["display_name"], "from": r["from_rank"], "to": r["to_rank"], "note": body.note},
                   _ip(request))
        updated = conn.execute(
            "SELECT p.*, m.display_name AS member_name FROM promotions p JOIN members m ON m.id=p.member_id WHERE p.id=?",
            (promo_id,),
        ).fetchone()
    # ── 봇 DM: 진급 검토/추천 (황토) ──
    _promo_member_id = r["member_id"]
    _promo_detail = f"{r['from_rank']} → {r['to_rank']}" + (
        f" · {(body.note or '').strip()}" if (body.note or "").strip() else ""
    )
    _notify(lambda nconn: discord_dm.send_member_dm(
        nconn, settings, _promo_member_id,
        header=discord_dm.HEADER_PROMOTION, title="추천", color=discord_dm.COLOR_REVIEW,
        detail=_promo_detail, actor=user, action="추천", link_label="내 진급",
    ))
    return {"ok": True, "promotion": _promotion_dict(updated)}


@router.post("/promotions/{promo_id}/approve")
def approve_promotion(promo_id: int, body: ReviewBody, request: Request, user: dict = Depends(auth.require_perm("promotion.approve"))):
    now = rules.iso(rules.now_utc())
    with db() as conn:
        r = conn.execute("SELECT * FROM promotions WHERE id=?", (promo_id,)).fetchone()
        if r is None:
            raise ApiError(404, "PROMOTION_NOT_FOUND", "해당 진급 신청을 찾을 수 없습니다.")
        if r["status"] not in ("pending", "recommended"):
            raise ApiError(409, "INVALID_STATE", f"이미 처리된 진급 신청입니다. (상태: {r['status']})")
        m = _member_or_404(conn, r["member_id"])
        was_recommended = r["status"] == "recommended"
        conn.execute(
            "UPDATE promotions SET status='approved', reviewed_by=?, reviewed_at=?, review_note=? WHERE id=?",
            (user["display_name"], now, (body.note or "").strip() or None, promo_id),
        )
        conn.execute("UPDATE members SET rank=? WHERE id=?", (r["to_rank"], r["member_id"]))
        repo.audit(conn, user, "promotion.approve", "promotion", promo_id,
                   {"member": m["display_name"], "from": r["from_rank"], "to": r["to_rank"], "steps": r["steps"],
                    "recommended": was_recommended, "note": body.note},
                   _ip(request))
        updated = conn.execute(
            "SELECT p.*, m.display_name AS member_name FROM promotions p JOIN members m ON m.id=p.member_id WHERE p.id=?",
            (promo_id,),
        ).fetchone()
    # ── 봇 DM: 진급 최종 승인 (초록, {계급} 진급) ──
    _promo_member_id = r["member_id"]
    _promo_to_rank = r["to_rank"]
    _promo_detail = f"{r['from_rank']} → {r['to_rank']}" + (
        f" · {(body.note or '').strip()}" if (body.note or "").strip() else ""
    )
    _notify(lambda nconn: discord_dm.send_member_dm(
        nconn, settings, _promo_member_id,
        header=discord_dm.HEADER_PROMOTION, title=f"{_promo_to_rank} 진급", color=discord_dm.COLOR_APPROVE,
        detail=_promo_detail, actor=user, action="승인", link_label="내 진급",
    ))
    return {"ok": True, "promotion": _promotion_dict(updated)}


@router.post("/promotions/{promo_id}/reject")
def reject_promotion(promo_id: int, body: ReviewBody, request: Request, user: dict = Depends(auth.require_perm("promotion.approve"))):
    now = rules.iso(rules.now_utc())
    with db() as conn:
        r = conn.execute("SELECT * FROM promotions WHERE id=?", (promo_id,)).fetchone()
        if r is None:
            raise ApiError(404, "PROMOTION_NOT_FOUND", "해당 진급 신청을 찾을 수 없습니다.")
        if r["status"] not in ("pending", "recommended"):
            raise ApiError(409, "INVALID_STATE", f"이미 처리된 진급 신청입니다. (상태: {r['status']})")
        m = _member_or_404(conn, r["member_id"])
        conn.execute(
            "UPDATE promotions SET status='rejected', reviewed_by=?, reviewed_at=?, review_note=? WHERE id=?",
            (user["display_name"], now, (body.note or "").strip() or None, promo_id),
        )
        repo.audit(conn, user, "promotion.reject", "promotion", promo_id,
                   {"member": m["display_name"], "from": r["from_rank"], "to": r["to_rank"], "note": body.note}, _ip(request))
        updated = conn.execute(
            "SELECT p.*, m.display_name AS member_name FROM promotions p JOIN members m ON m.id=p.member_id WHERE p.id=?",
            (promo_id,),
        ).fetchone()
    # ── 봇 DM: 진급 반려 (빨강) ──
    _promo_member_id = r["member_id"]
    _promo_detail = f"{r['from_rank']} → {r['to_rank']}" + (
        f" · {(body.note or '').strip()}" if (body.note or "").strip() else ""
    )
    _notify(lambda nconn: discord_dm.send_member_dm(
        nconn, settings, _promo_member_id,
        header=discord_dm.HEADER_PROMOTION, title="반려", color=discord_dm.COLOR_REJECT,
        detail=_promo_detail, actor=user, action="반려", link_label="내 진급",
    ))
    return {"ok": True, "promotion": _promotion_dict(updated)}


# ════════════════════════════════════════════════════════════════════════
# 전입 (신청 → 소속본부 승인권자 승인·반려 → 명부 자동 편입)
#   · 중대: 해당 중대본부(또는 상위 대대장·단장) · 대대: 해당 대대본부(또는 상위 단장)
#   · 사단·군사경찰단 직할(본부·참모부·특수임무대): 단장·사단장급 또는 총괄
#   · 군수부대·군수 직책·육군본부·최고지휘부·육군 주임원사(hq): 총괄(admin)만
# ════════════════════════════════════════════════════════════════════════
def _enlistment_dict(r) -> dict:
    d = dict(r)
    d["created_at_kst"] = rules.format_kst(r["created_at"])
    d["reviewed_at_kst"] = rules.format_kst(r["reviewed_at"])
    return d


def _row_get(r, key, default=None):
    try:
        return r[key]
    except (KeyError, IndexError, TypeError):
        return default


def _enlistment_approver_info(conn, unit_id, position_id, path=None, pos=None) -> dict:
    """전입 신청 대상(부대·보직)에 대한 승인권자 판정 규칙."""
    if path is None:
        path = repo.resolve_enlist_path(conn, unit_id)
    if pos is None and position_id is not None:
        pos = conn.execute("SELECT id, name, scope FROM positions WHERE id=?", (position_id,)).fetchone()
    return rules.enlistment_approver_rule(
        unit_kind=path["unit"]["kind"] if path else None,
        top_kind=path["top"]["kind"] if path else None,
        pos_scope=pos["scope"] if pos is not None else None,
        pos_name=pos["name"] if pos is not None else None,
        top_name=path["top_name"] if path else None,
        battalion_name=path["battalion_name"] if path else None,
        company_name=path["company_name"] if path else None,
    )


def _approver_context(conn, user: dict) -> dict | None:
    """로그인 사용자의 전입 승인 권한 판정 컨텍스트 (enlistment.review 권한 없으면 None)."""
    if not _can(user, "enlistment.review"):
        return None
    tier = user.get("tier")
    eff_tier = user.get("effective_tier") or tier
    ctx = {
        # 군수 · 최고지휘부 직책은 effective_tier == 'admin' → 총괄(admin)과 동일하게 전입 승인
        "is_admin": tier == "admin" or eff_tier == "admin",
        "tier": eff_tier,
        "effective_tier": eff_tier,
        "member_id": None,
        "unit_id": None,
        "unit_chain_ids": set(),
        "position_name": None,
    }
    member = auth.self_member_row(conn, user)
    if member is not None:
        ctx["member_id"] = member["id"]
        if member["unit_id"] is not None:
            ctx["unit_id"] = member["unit_id"]
            ctx["unit_chain_ids"] = {u["id"] for u in repo.unit_chain(conn, member["unit_id"])}
        if member["position_id"]:
            prow = conn.execute("SELECT name FROM positions WHERE id=?", (member["position_id"],)).fetchone()
            ctx["position_name"] = prow["name"] if prow is not None else None
    return ctx


def _enlistment_can_approve(ctx: dict | None, rule_scope: str, path: dict | None) -> bool:
    """해당 승인 컨텍스트가 이 전입 신청을 승인·반려할 수 있는지."""
    if ctx is None:
        return False
    if ctx.get("is_admin"):
        return True
    if rule_scope == "admin" or path is None:
        return False
    chain = ctx.get("unit_chain_ids") or set()
    top_id = path["top"]["id"]
    battalion = path.get("battalion")
    company = path.get("company")
    approver = {
        "is_admin": False,
        "tier": ctx.get("tier"),
        "effective_tier": ctx.get("effective_tier") or ctx.get("tier"),
        "position_name": ctx.get("position_name"),
        "in_target_top": top_id in chain,
        "in_target_battalion": battalion is not None and battalion["id"] in chain,
        "in_target_company": company is not None and company["id"] in chain,
    }
    return rules.can_approve_enlistment(rule_scope, approver)


def _enlistment_with_names(conn, r) -> dict:
    d = _enlistment_dict(r)
    unit = conn.execute("SELECT id, name FROM units WHERE id=?", (r["desired_unit_id"],)).fetchone() if r["desired_unit_id"] else None
    pos = conn.execute("SELECT id, name, scope FROM positions WHERE id=?", (r["desired_position_id"],)).fetchone() if r["desired_position_id"] else None
    path = repo.resolve_enlist_path(conn, r["desired_unit_id"])
    d["desired_unit_name"] = unit["name"] if unit else None
    d["desired_position_name"] = pos["name"] if pos else None
    d["desired_rank_info"] = repo.rank_dict(r["desired_rank"])
    # 계층형 신청 정보: 부대(보직군) · 대대 · 중대 · 직책 · 배치 계급
    d["desired_top_unit_id"] = path["top"]["id"] if path else None
    d["desired_top_unit_name"] = path["top_name"] if path else None
    d["desired_battalion"] = _row_get(r, "battalion") or (path["battalion_name"] if path else None)
    d["desired_company"] = _row_get(r, "company") or (path["company_name"] if path else None)
    d["desired_unit_path"] = path["path"] if path else (unit["name"] if unit else None)
    # 승인권자 판정 (소속본부·계급 체계별)
    approver_rule = _enlistment_approver_info(conn, r["desired_unit_id"], r["desired_position_id"], path=path, pos=pos)
    d["approver_label"] = approver_rule["label"]
    d["approver_scope"] = approver_rule["scope"]
    d["approver_reason"] = approver_rule["reason"]
    d["approver_admin_only"] = approver_rule["admin_only"]
    if r["created_member_id"]:
        m = conn.execute("SELECT display_name FROM members WHERE id=?", (r["created_member_id"],)).fetchone()
        d["created_member_name"] = m["display_name"] if m else None
    return d


def _enlist_detail_line(payload: dict) -> str:
    """DM·감사 로그용 한 줄: 부대 · 대대 · 중대 · 직책 · 배치 계급."""
    parts = [
        payload.get("desired_top_unit_name") or payload.get("desired_unit_name") or "",
        payload.get("desired_battalion") or "",
        payload.get("desired_company") or "",
        payload.get("desired_position_name") or "",
        payload.get("desired_rank") or "",
    ]
    out: list[str] = []
    for p in parts:
        if p and p not in out:
            out.append(p)
    return " · ".join(out)


def _validate_enlist_selection(conn, desired_unit_id, desired_position_id, desired_rank, battalion=None, company=None):
    """계층형 전입 선택 검증 — 부대(보직군) → 대대 → 중대 → 배치 보직 → 배치 계급.

    · unit 은 대한민국 육군 직계의 제3보병사단/군사경찰단/군수부대/육군본부 산하 부대여야 한다.
    · 보직 scope 가 선택한 부대에서 허용하는 scope 집합(path['scopes'])에 포함되어야 한다.
    · 무직책(any)은 모든 부대, 군수(logistics)는 군수부대·단 산하 모든 부대,
      최고지휘부·육군본부(hq: 육군 주임원사·참모차장·참모총장·국방부 차관·국방부 장관·국무총리·국군통수권자)는 육군본부·군수부대에서 선택할 수 있다.
    · battalion/company 문자열을 보냈으면 실제 편제 경로와 일치해야 한다.
    """
    unit = conn.execute("SELECT * FROM units WHERE id = ?", (desired_unit_id,)).fetchone()
    if unit is None:
        raise ApiError(400, "UNKNOWN_UNIT", "존재하지 않는 부대입니다.")
    path = repo.resolve_enlist_path(conn, desired_unit_id)
    if path is None:
        raise ApiError(400, "INVALID_UNIT", "제3보병사단 · 군사경찰단 · 군수부대 · 육군본부 산하의 부대·대대·중대만 선택할 수 있습니다.")
    if battalion is not None:
        sent = (battalion or "").strip()
        expected = path["battalion_name"] or ""
        if sent != expected:
            raise ApiError(400, "INVALID_UNIT_PATH", "선택한 부대의 대대 정보가 편제와 일치하지 않습니다.")
    if company is not None:
        sent_c = (company or "").strip()
        expected_c = path["company_name"] or ""
        if sent_c != expected_c:
            raise ApiError(400, "INVALID_UNIT_PATH", "선택한 부대의 중대 정보가 편제와 일치하지 않습니다.")
    if desired_position_id is not None:
        pos = conn.execute("SELECT * FROM positions WHERE id = ?", (desired_position_id,)).fetchone()
        if pos is None:
            raise ApiError(400, "UNKNOWN_POSITION", "존재하지 않는 배치 보직입니다.")
    else:
        pos = conn.execute("SELECT * FROM positions WHERE name = ?", (seed_data.DEFAULT_ENLIST_POSITION,)).fetchone()
        if pos is None:
            pos = conn.execute("SELECT * FROM positions ORDER BY sort_order DESC LIMIT 1").fetchone()
    if pos is None:
        raise ApiError(400, "UNKNOWN_POSITION", "배치 보직을 선택하십시오.")
    if pos["scope"] not in path["scopes"]:
        raise ApiError(
            400,
            "POSITION_UNIT_MISMATCH",
            "선택한 부대·대대·중대에 배치할 수 없는 보직입니다. 부대 단계에 맞는 직책을 선택하십시오.",
            extra={"unit_scope": path["scope"], "unit_scopes": path["scopes"], "position_scope": pos["scope"]},
        )
    rank = (desired_rank or "").strip() or seed_data.DEFAULT_ENLIST_RANK
    if rank not in rules.RANK_SET:
        raise ApiError(400, "INVALID_RANK", "배치 계급은 대한민국 육군 공식 19계급(이병~대장) 중 하나여야 합니다.")
    return unit, pos, rank, path


@router.get("/enlistments")
def list_enlistments(status: str | None = Query(default=None), user: dict = Depends(auth.require_user)):
    with db() as conn:
        sql = "SELECT * FROM enlistments"
        where: list[str] = []
        params: list[Any] = []
        if status:
            where.append("status = ?")
            params.append(status)
        if not _can(user, "enlistment.review"):
            where.append("applicant_discord_id = ?")
            params.append(user["discord_id"])
        if where:
            sql += " WHERE " + " AND ".join(where)
        sql += " ORDER BY id DESC LIMIT 200"
        rows = conn.execute(sql, tuple(params)).fetchall()
        ctx = _approver_context(conn, user)
        items = []
        for r in rows:
            item = _enlistment_with_names(conn, r)
            path = repo.resolve_enlist_path(conn, r["desired_unit_id"])
            item["can_review"] = bool(
                r["status"] == "pending" and _enlistment_can_approve(ctx, item["approver_scope"], path)
            )
            items.append(item)
    return {"ok": True, "total": len(items), "items": items, "can_review": _can(user, "enlistment.review")}


class EnlistmentBody(BaseModel):
    applicant_name: str | None = None
    discord_handle: str | None = None
    desired_unit_id: int
    desired_position_id: int | None = None
    desired_rank: str | None = None
    battalion: str | None = None
    company: str | None = None
    note: str | None = None


@router.post("/enlistments")
def create_enlistment(body: EnlistmentBody, request: Request, user: dict = Depends(auth.require_perm("enlistment.apply"))):
    """계층형 전입 신청 — 부대(보직군) → 대대 → 중대 → 배치 보직 → 배치 계급."""
    name = (body.applicant_name or "").strip() or user["display_name"]
    if len(name) > 60:
        raise ApiError(400, "NAME_TOO_LONG", "이름은 60자 이내로 입력하십시오.")
    now = rules.now_utc()
    with db() as conn:
        unit, pos, rank, path = _validate_enlist_selection(
            conn, body.desired_unit_id, body.desired_position_id, body.desired_rank,
            battalion=body.battalion, company=body.company,
        )
        pending = conn.execute(
            "SELECT id FROM enlistments WHERE applicant_discord_id=? AND status='pending'", (user["discord_id"],)
        ).fetchone()
        if pending:
            raise ApiError(409, "ENLISTMENT_PENDING", "이미 처리 대기 중인 전입 신청이 있습니다.")
        handle = (body.discord_handle or "").strip() or (user.get("username") or None)
        # Discord 신규 사용자: 전입 대기 명부 행을 만들고 계정과 연결한다(승인 시 그 행을 정식 편입).
        linked_row = auth.self_member_row(conn, user)
        member_id = linked_row["id"] if linked_row is not None else None
        if linked_row is None:
            cur_m = conn.execute(
                "INSERT INTO members(display_name, server_nickname, discord_handle, discord_id, joined_at, status, rank, "
                "position_id, unit_id, note, created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                (name, None, handle, user["discord_id"], None, "pending", seed_data.DEFAULT_ENLIST_RANK,
                 None, None, "입대 — 전입 승인 대기", rules.iso(now)),
            )
            member_id = cur_m.lastrowid
            conn.execute("UPDATE users SET linked_member_id = ? WHERE id = ?", (member_id, user["id"]))
            user = {**user, "linked_member_id": member_id}
        cur = conn.execute(
            "INSERT INTO enlistments(applicant_user_id, applicant_discord_id, applicant_name, discord_handle, "
            "desired_unit_id, battalion, company, desired_position_id, desired_rank, note, status, created_at) "
            "VALUES(?,?,?,?,?,?,?,?,?,?, 'pending', ?)",
            (user["id"], user["discord_id"], name, handle,
             unit["id"], path["battalion_name"], path["company_name"], pos["id"], rank,
             (body.note or "").strip() or "전입 신청", rules.iso(now)),
        )
        eid = cur.lastrowid
        repo.audit(conn, user, "enlistment.request", "enlistment", eid,
                   {"applicant": name, "unit": path["path"], "top_unit": path["top_name"],
                    "battalion": path["battalion_name"], "company": path["company_name"],
                    "position": pos["name"], "rank": rank, "member_id": member_id}, _ip(request))
        r = conn.execute("SELECT * FROM enlistments WHERE id=?", (eid,)).fetchone()
        d = _enlistment_with_names(conn, r)
    return {"ok": True, "enlistment": d, "member_id": member_id}


class EnlistmentReviewBody(BaseModel):
    note: str | None = None
    unit_id: int | None = None
    position_id: int | None = None
    rank: str | None = None


@router.post("/enlistments/{enlistment_id}/approve")
def approve_enlistment(enlistment_id: int, body: EnlistmentReviewBody, request: Request,
                       user: dict = Depends(auth.require_perm("enlistment.review"))):
    """전입 승인 — 승인 시 해당 부대·보직·계급으로 명부에 자동 편입 + 감사 로그."""
    now_dt = rules.now_utc()
    now = rules.iso(now_dt)
    now_kst_str = rules.to_kst(now_dt).strftime("%Y-%m-%d %H:%M")
    with db() as conn:
        e = conn.execute("SELECT * FROM enlistments WHERE id=?", (enlistment_id,)).fetchone()
        if e is None:
            raise ApiError(404, "ENLISTMENT_NOT_FOUND", "해당 전입 신청을 찾을 수 없습니다.")
        if e["status"] != "pending":
            raise ApiError(409, "INVALID_STATE", f"이미 처리된 전입 신청입니다. (상태: {e['status']})")
        # 승인 권한 범위 검사 — 소속본부·계급 체계에 맞는 승인권자만 승인/반려 가능
        ctx = _approver_context(conn, user)
        desired_path = repo.resolve_enlist_path(conn, e["desired_unit_id"])
        desired_rule = _enlistment_approver_info(conn, e["desired_unit_id"], e["desired_position_id"], path=desired_path)
        if not _enlistment_can_approve(ctx, desired_rule["scope"], desired_path):
            raise ApiError(
                403, "APPROVER_SCOPE_MISMATCH", desired_rule["reason"],
                extra={"required_approver": desired_rule["label"], "approver_scope": desired_rule["scope"],
                       "current_tier": user.get("effective_tier") or user.get("tier")},
            )
        # 승인 시 부대·보직을 다른 대상으로 바꿔 배정하는 경우에도 최종 배정 대상의 승인 권한이 필요하다.
        if body.unit_id is not None or body.position_id is not None:
            final_unit_id = body.unit_id if body.unit_id is not None else e["desired_unit_id"]
            final_pos_id = body.position_id if body.position_id is not None else e["desired_position_id"]
            final_path = repo.resolve_enlist_path(conn, final_unit_id)
            final_rule = _enlistment_approver_info(conn, final_unit_id, final_pos_id, path=final_path)
            if not _enlistment_can_approve(ctx, final_rule["scope"], final_path):
                raise ApiError(
                    403, "APPROVER_SCOPE_MISMATCH", final_rule["reason"],
                    extra={"required_approver": final_rule["label"], "approver_scope": final_rule["scope"],
                           "current_tier": user.get("effective_tier") or user.get("tier")},
                )
        unit_id = body.unit_id if body.unit_id is not None else e["desired_unit_id"]
        position_id = body.position_id if body.position_id is not None else e["desired_position_id"]
        rank = (body.rank or e["desired_rank"] or "이병").strip()
        if rank not in rules.RANK_SET:
            raise ApiError(400, "INVALID_RANK", "계급은 대한민국 육군 공식 19계급(이병~대장) 중 하나여야 합니다.")
        unit = conn.execute("SELECT * FROM units WHERE id=?", (unit_id,)).fetchone() if unit_id else None
        if unit is None or unit["kind"] == "root":
            raise ApiError(400, "UNKNOWN_UNIT", "유효한 소속 부대가 필요합니다.")
        pos = conn.execute("SELECT * FROM positions WHERE id=?", (position_id,)).fetchone() if position_id else None
        if pos is None:
            raise ApiError(400, "UNKNOWN_POSITION", "유효한 보직이 필요합니다.")

        # 이미 명부에 연결된 인원이 있으면 그 인원을 재편입, 없으면 신규 생성
        existing = None
        if e["applicant_user_id"] is not None:
            u = conn.execute("SELECT * FROM users WHERE id=?", (e["applicant_user_id"],)).fetchone()
            if u is not None and u["linked_member_id"]:
                existing = conn.execute("SELECT * FROM members WHERE id=?", (u["linked_member_id"],)).fetchone()
        if existing is None and e["applicant_discord_id"]:
            existing = conn.execute("SELECT * FROM members WHERE discord_id=?", (e["applicant_discord_id"],)).fetchone()

        if existing is not None:
            member_id = existing["id"]
            conn.execute(
                "UPDATE members SET unit_id=?, position_id=?, rank=?, joined_at=COALESCE(joined_at, ?), "
                "discord_id=COALESCE(discord_id, ?), status = CASE WHEN status='banned' THEN status ELSE 'active' END "
                "WHERE id=?",
                (unit_id, position_id, rank, now_kst_str, e["applicant_discord_id"], member_id),
            )
            created = False
            action = "enlistment.approve"
        else:
            cur = conn.execute(
                "INSERT INTO members(display_name, discord_handle, discord_id, joined_at, status, rank, position_id, unit_id, note, created_at) "
                "VALUES(?,?,?,?,?,?,?,?,?,?)",
                (e["applicant_name"], e["discord_handle"], e["applicant_discord_id"], now_kst_str, "active",
                 rank, position_id, unit_id, f"전입 승인 #{enlistment_id}", now),
            )
            member_id = cur.lastrowid
            created = True
            action = "enlistment.approve"

        if e["applicant_user_id"] is not None:
            conn.execute("UPDATE users SET linked_member_id=? WHERE id=?", (member_id, e["applicant_user_id"]))
        conn.execute(
            "UPDATE enlistments SET status='approved', reviewed_by=?, reviewed_at=?, review_note=?, created_member_id=? WHERE id=?",
            (user["display_name"], now, (body.note or "").strip() or None, member_id, enlistment_id),
        )
        _path = repo.resolve_enlist_path(conn, unit_id)
        repo.audit(
            conn, user, action, "enlistment", enlistment_id,
            {"enlistment_id": enlistment_id, "member_id": member_id, "member": e["applicant_name"],
             "unit": _path["path"] if _path else unit["name"],
             "top_unit": _path["top_name"] if _path else unit["name"],
             "battalion": _path["battalion_name"] if _path else None,
             "company": _path["company_name"] if _path else None,
             "position": pos["name"], "rank": rank, "new_member": created,
             "note": body.note},
            _ip(request),
        )
        r = conn.execute("SELECT * FROM enlistments WHERE id=?", (enlistment_id,)).fetchone()
        m = _member_or_404(conn, member_id)
        payload = _enlistment_with_names(conn, r)
        payload["created_member_id"] = member_id
        member_payload = repo.member_brief(conn, m)
    # ── 봇 DM: 전입 승인 (초록, 부대·대대·중대·보직·계급) ──
    _enl_note = (body.note or "").strip()
    _enl_detail = _enlist_detail_line(payload) + (f" · {_enl_note}" if _enl_note else "")
    _notify(lambda nconn: discord_dm.send_enlistment_dm(
        nconn, settings, payload,
        title="승인", color=discord_dm.COLOR_APPROVE, detail=_enl_detail,
        actor=user, action="승인", link_label="내 전입",
    ))
    return {"ok": True, "enlistment": payload, "member": member_payload, "new_member": created}


@router.post("/enlistments/{enlistment_id}/reject")
def reject_enlistment(enlistment_id: int, body: ReviewBody, request: Request,
                      user: dict = Depends(auth.require_perm("enlistment.review"))):
    now = rules.iso(rules.now_utc())
    with db() as conn:
        e = conn.execute("SELECT * FROM enlistments WHERE id=?", (enlistment_id,)).fetchone()
        if e is None:
            raise ApiError(404, "ENLISTMENT_NOT_FOUND", "해당 전입 신청을 찾을 수 없습니다.")
        if e["status"] != "pending":
            raise ApiError(409, "INVALID_STATE", f"이미 처리된 전입 신청입니다. (상태: {e['status']})")
        ctx = _approver_context(conn, user)
        desired_path = repo.resolve_enlist_path(conn, e["desired_unit_id"])
        desired_rule = _enlistment_approver_info(conn, e["desired_unit_id"], e["desired_position_id"], path=desired_path)
        if not _enlistment_can_approve(ctx, desired_rule["scope"], desired_path):
            raise ApiError(
                403, "APPROVER_SCOPE_MISMATCH", desired_rule["reason"],
                extra={"required_approver": desired_rule["label"], "approver_scope": desired_rule["scope"],
                       "current_tier": user.get("effective_tier") or user.get("tier")},
            )
        conn.execute(
            "UPDATE enlistments SET status='rejected', reviewed_by=?, reviewed_at=?, review_note=? WHERE id=?",
            (user["display_name"], now, (body.note or "").strip() or None, enlistment_id),
        )
        repo.audit(conn, user, "enlistment.reject", "enlistment", enlistment_id,
                   {"applicant": e["applicant_name"], "note": body.note}, _ip(request))
        r = conn.execute("SELECT * FROM enlistments WHERE id=?", (enlistment_id,)).fetchone()
        payload = _enlistment_with_names(conn, r)
    # ── 봇 DM: 전입 반려 (빨강) ──
    _enl_note = (body.note or "").strip()
    _enl_detail = _enlist_detail_line(payload)
    if _enl_note:
        _enl_detail = f"{_enl_detail} · {_enl_note}" if _enl_detail else _enl_note
    _notify(lambda nconn: discord_dm.send_enlistment_dm(
        nconn, settings, payload,
        title="반려", color=discord_dm.COLOR_REJECT, detail=_enl_detail,
        actor=user, action="반려", link_label="내 전입",
    ))
    return {"ok": True, "enlistment": payload}


# ════════════════════════════════════════════════════════════════════════
# 휴가 · 전출 (중대장: 휴가 / 대대장: 전출)
# ════════════════════════════════════════════════════════════════════════
def _leave_dict(r) -> dict:
    d = dict(r)
    d["created_at_kst"] = rules.format_kst(r["created_at"])
    d["reviewed_at_kst"] = rules.format_kst(r["reviewed_at"])
    d["status_label"] = LEAVE_STATUS_LABELS.get(d.get("status"), d.get("status"))
    if d.get("status") == "released":
        d["released_by"] = r["reviewed_by"]
        d["released_at_kst"] = rules.format_kst(r["reviewed_at"])
    return d


@router.get("/leaves")
def list_leaves(status: str | None = Query(default=None), user: dict = Depends(auth.require_user)):
    with db() as conn:
        own = auth.self_member_row(conn, user)
        self_member_id = own["id"] if own is not None else None
        sql = "SELECT l.*, m.display_name, m.server_tag FROM leaves l JOIN members m ON m.id=l.member_id"
        where: list[str] = []
        params: list[Any] = []
        if status:
            where.append("l.status = ?")
            params.append(status)
        if not _can(user, "leave.view"):
            if own is None:
                return {"ok": True, "total": 0, "items": [], "leave_types": LEAVE_TYPES,
                        "status_labels": LEAVE_STATUS_LABELS, "self_member_id": None,
                        "can_approve_leave": _can(user, "leave.approve"), "can_approve_transfer": _can(user, "transfer.approve")}
            where.append("l.member_id = ?")
            params.append(own["id"])
        elif not _can(user, "transfer.approve"):
            # 중대장(휴가 관리): 전출 승인 권한이 없으므로 전출 신청은 목록에서도 제외한다.
            where.append("l.type != ?")
            params.append("전출")
        if where:
            sql += " WHERE " + " AND ".join(where)
        sql += " ORDER BY l.id DESC LIMIT 200"
        rows = conn.execute(sql, tuple(params)).fetchall()
        items = []
        for r in rows:
            d = _leave_dict(r)
            d["member_name"] = r["display_name"]
            d["member_tag"] = r["server_tag"]
            items.append(d)
    return {"ok": True, "total": len(items), "items": items, "leave_types": LEAVE_TYPES,
            "status_labels": LEAVE_STATUS_LABELS, "self_member_id": self_member_id,
            "can_approve_leave": _can(user, "leave.approve"), "can_approve_transfer": _can(user, "transfer.approve")}


class LeaveBody(BaseModel):
    member_id: int | None = None
    type: str
    start_date: str
    end_date: str | None = None
    reason: str | None = None


@router.post("/leaves")
def request_leave(body: LeaveBody, request: Request, user: dict = Depends(auth.require_perm("leave.apply"))):
    if body.type not in LEAVE_TYPES:
        raise ApiError(400, "INVALID_TYPE", "구분은 '휴가' 또는 '전출'이어야 합니다.")
    start = _parse_date(body.start_date, "시작일")
    end = None
    if body.type == "휴가":
        if not body.end_date:
            raise ApiError(400, "END_DATE_REQUIRED", "휴가는 종료일이 필요합니다.")
        end = _parse_date(body.end_date, "종료일")
        if end < start:
            raise ApiError(400, "INVALID_RANGE", "종료일은 시작일과 같거나 이후여야 합니다.")
    now = rules.now_utc()
    with db() as conn:
        member_id = _require_self_scope(user, body.member_id, conn)
        row = _member_or_404(conn, member_id)
        if row["status"] != "active":
            raise ApiError(409, "MEMBER_NOT_ACTIVE", f"{row['display_name']} 님은 현재 '{repo.STATUS_LABELS[row['status']]}' 상태라 신청할 수 없습니다.")
        pending = conn.execute("SELECT id FROM leaves WHERE member_id=? AND status='pending'", (member_id,)).fetchone()
        if pending:
            raise ApiError(409, "LEAVE_PENDING", "이미 처리 대기 중인 휴가·전출 신청이 있습니다.")
        cur = conn.execute(
            "INSERT INTO leaves(member_id, type, start_date, end_date, reason, status, requested_by, created_at) "
            "VALUES(?,?,?,?,?, 'pending', ?, ?)",
            (member_id, body.type, start.isoformat(), end.isoformat() if end else None,
             (body.reason or "").strip() or None, user["display_name"], rules.iso(now)),
        )
        leave_id = cur.lastrowid
        repo.audit(conn, user, "leave.request", "leave", leave_id,
                   {"member": row["display_name"], "type": body.type, "start": start.isoformat(),
                    "end": end.isoformat() if end else None}, _ip(request))
        r = conn.execute(
            "SELECT l.*, m.display_name AS member_name FROM leaves l JOIN members m ON m.id=l.member_id WHERE l.id=?",
            (leave_id,),
        ).fetchone()
    return {"ok": True, "leave": _leave_dict(r)}


def _leave_review_guard(user: dict, r):
    if r["type"] == "전출" and not _can(user, "transfer.approve"):
        raise ApiError(
            403, "PERMISSION_DENIED",
            "전출 승인/반려는 대대장 이상만 할 수 있습니다.",
            extra={"required_permission": "transfer.approve", "current_tier": user.get("effective_tier") or user["tier"]},
        )


@router.post("/leaves/{leave_id}/approve")
def approve_leave(leave_id: int, body: ReviewBody, request: Request, user: dict = Depends(auth.require_perm("leave.approve"))):
    now = rules.iso(rules.now_utc())
    with db() as conn:
        r = conn.execute("SELECT * FROM leaves WHERE id=?", (leave_id,)).fetchone()
        if r is None:
            raise ApiError(404, "LEAVE_NOT_FOUND", "해당 휴가·전출 신청을 찾을 수 없습니다.")
        _leave_review_guard(user, r)
        if r["status"] != "pending":
            raise ApiError(409, "INVALID_STATE", f"이미 처리된 신청입니다. (상태: {r['status']})")
        m = _member_or_404(conn, r["member_id"])
        conn.execute(
            "UPDATE leaves SET status='approved', reviewed_by=?, reviewed_at=?, review_note=? WHERE id=?",
            (user["display_name"], now, (body.note or "").strip() or None, leave_id),
        )
        new_status = "vacation" if r["type"] == "휴가" else "transferred"
        conn.execute("UPDATE members SET status=? WHERE id=?", (new_status, r["member_id"]))
        repo.audit(conn, user, "leave.approve", "leave", leave_id,
                   {"member": m["display_name"], "type": r["type"], "start": r["start_date"], "end": r["end_date"],
                    "member_status": new_status, "note": body.note}, _ip(request))
        updated = conn.execute(
            "SELECT l.*, m.display_name AS member_name FROM leaves l JOIN members m ON m.id=l.member_id WHERE l.id=?",
            (leave_id,),
        ).fetchone()
    # ── 봇 DM: 휴가/전출 승인 (초록) ──
    _leave_is_transfer = r["type"] == "전출"
    _leave_header = discord_dm.HEADER_TRANSFER if _leave_is_transfer else discord_dm.HEADER_LEAVE
    _leave_link = "내 전출" if _leave_is_transfer else "내 휴가"
    _leave_note = (body.note or "").strip()
    if _leave_is_transfer:
        _leave_detail = " · ".join(x for x in [r["start_date"], (r["reason"] or "").strip(), _leave_note] if x)
    else:
        _leave_detail = f"{r['start_date']} ~ {r['end_date']}" + (f" · {_leave_note}" if _leave_note else "")
    _leave_member_id = r["member_id"]
    _notify(lambda nconn: discord_dm.send_member_dm(
        nconn, settings, _leave_member_id,
        header=_leave_header, title="승인", color=discord_dm.COLOR_APPROVE,
        detail=_leave_detail, actor=user, action="승인", link_label=_leave_link,
    ))
    return {"ok": True, "leave": _leave_dict(updated)}


@router.post("/leaves/{leave_id}/reject")
def reject_leave(leave_id: int, body: ReviewBody, request: Request, user: dict = Depends(auth.require_perm("leave.approve"))):
    now = rules.iso(rules.now_utc())
    with db() as conn:
        r = conn.execute("SELECT * FROM leaves WHERE id=?", (leave_id,)).fetchone()
        if r is None:
            raise ApiError(404, "LEAVE_NOT_FOUND", "해당 휴가·전출 신청을 찾을 수 없습니다.")
        _leave_review_guard(user, r)
        if r["status"] != "pending":
            raise ApiError(409, "INVALID_STATE", f"이미 처리된 신청입니다. (상태: {r['status']})")
        m = _member_or_404(conn, r["member_id"])
        conn.execute(
            "UPDATE leaves SET status='rejected', reviewed_by=?, reviewed_at=?, review_note=? WHERE id=?",
            (user["display_name"], now, (body.note or "").strip() or None, leave_id),
        )
        repo.audit(conn, user, "leave.reject", "leave", leave_id, {"member": m["display_name"], "note": body.note}, _ip(request))
        updated = conn.execute(
            "SELECT l.*, m.display_name AS member_name FROM leaves l JOIN members m ON m.id=l.member_id WHERE l.id=?",
            (leave_id,),
        ).fetchone()
    # ── 봇 DM: 휴가/전출 반려 (빨강) ──
    _leave_is_transfer = r["type"] == "전출"
    _leave_header = discord_dm.HEADER_TRANSFER if _leave_is_transfer else discord_dm.HEADER_LEAVE
    _leave_link = "내 전출" if _leave_is_transfer else "내 휴가"
    _leave_note = (body.note or "").strip()
    if _leave_is_transfer:
        _leave_detail = " · ".join(x for x in [r["start_date"], (r["reason"] or "").strip(), _leave_note] if x)
    else:
        _leave_detail = f"{r['start_date']} ~ {r['end_date']}" + (f" · {_leave_note}" if _leave_note else "")
    _leave_member_id = r["member_id"]
    _notify(lambda nconn: discord_dm.send_member_dm(
        nconn, settings, _leave_member_id,
        header=_leave_header, title="반려", color=discord_dm.COLOR_REJECT,
        detail=_leave_detail, actor=user, action="반려", link_label=_leave_link,
    ))
    return {"ok": True, "leave": _leave_dict(updated)}


@router.post("/leaves/{leave_id}/release")
def release_leave(leave_id: int, body: ReviewBody, request: Request, user: dict = Depends(auth.require_user)):
    """승인된 휴가 해제(복귀 처리).

    · `leave.approve` 권한자(중대장 이상 · 단장 · 총괄 · 군수 · 최고지휘부) → 휴가 해제
    · 본인 휴가 건 → 본인 조기 복귀 허용 (권한 없어도 본인 것만)
    · 감사 로그에는 mode(self_early_return / approver) 로 구분 기록
    · members.status 가 'vacation' 이면 정상 복무 상태 'active'(재적)로 복구
    · 전출(type='전출')은 해제 대상이 아니다.
    """
    now = rules.iso(rules.now_utc())
    with db() as conn:
        r = conn.execute("SELECT * FROM leaves WHERE id=?", (leave_id,)).fetchone()
        if r is None:
            raise ApiError(404, "LEAVE_NOT_FOUND", "해당 휴가·전출 신청을 찾을 수 없습니다.")
        if r["type"] != "휴가":
            raise ApiError(400, "NOT_LEAVE", "전출 신청은 휴가 해제(복귀) 대상이 아닙니다.")
        is_approver = _can(user, "leave.approve")
        own = auth.self_member_row(conn, user)
        is_self = own is not None and own["id"] == r["member_id"]
        if not is_approver and not is_self:
            raise ApiError(
                403, "PERMISSION_DENIED",
                "본인 휴가 또는 휴가 승인 권한자만 휴가를 해제할 수 있습니다.",
                extra={"required_permission": "leave.approve", "current_tier": user.get("effective_tier") or user["tier"]},
            )
        if r["status"] != "approved":
            raise ApiError(409, "INVALID_STATE", f"승인된 휴가만 해제할 수 있습니다. (상태: {LEAVE_STATUS_LABELS.get(r['status'], r['status'])})")
        m = _member_or_404(conn, r["member_id"])
        if is_self and not is_approver and m["status"] != "vacation":
            raise ApiError(409, "INVALID_STATE", "현재 휴가 중인 상태가 아닙니다.")
        note = (body.note or "").strip() or None
        conn.execute(
            "UPDATE leaves SET status='released', reviewed_by=?, reviewed_at=?, review_note=? WHERE id=?",
            (user["display_name"], now, note, leave_id),
        )
        # 복무 상태 복구 — 현재 'vacation' 이고 다른 승인된 휴가가 남아 있지 않을 때만 'active'(재적)로
        other = conn.execute(
            "SELECT id FROM leaves WHERE member_id=? AND type='휴가' AND status='approved' AND id != ?",
            (r["member_id"], leave_id),
        ).fetchone()
        restored = False
        if m["status"] == "vacation" and not other:
            conn.execute("UPDATE members SET status='active' WHERE id=?", (r["member_id"],))
            restored = True
        mode = "approver" if is_approver else "self_early_return"
        repo.audit(conn, user, "leave.release", "leave", leave_id,
                   {"member": m["display_name"], "type": r["type"], "start": r["start_date"], "end": r["end_date"],
                    "mode": mode, "by_self": mode == "self_early_return",
                    "member_status": "active" if restored else m["status"], "note": note}, _ip(request))
        updated = conn.execute(
            "SELECT l.*, m.display_name AS member_name FROM leaves l JOIN members m ON m.id=l.member_id WHERE l.id=?",
            (leave_id,),
        ).fetchone()
    # ── 봇 DM: 휴가 해제(복귀 처리) (초록) ──
    _release_detail = f"{r['start_date']} ~ {r['end_date']}" + (f" · {note}" if note else "")
    _release_title = "휴가 해제" if mode == "approver" else "조기 복귀"
    _release_action = "해제" if mode == "approver" else "조기 복귀"
    _leave_member_id = r["member_id"]
    _notify(lambda nconn: discord_dm.send_member_dm(
        nconn, settings, _leave_member_id,
        header=discord_dm.HEADER_LEAVE, title=_release_title, color=discord_dm.COLOR_APPROVE,
        detail=_release_detail, actor=user, action=_release_action, link_label="내 휴가",
    ))
    return {"ok": True, "leave": _leave_dict(updated)}


# ════════════════════════════════════════════════════════════════════════
# 상벌 추천 (중대장 추천 → 대대장 심의)
# ════════════════════════════════════════════════════════════════════════
def _recommendation_dict(r) -> dict:
    d = dict(r)
    d["created_at_kst"] = rules.format_kst(r["created_at"])
    d["reviewed_at_kst"] = rules.format_kst(r["reviewed_at"])
    return d


@router.get("/recommendations")
def list_recommendations(status: str | None = Query(default=None), user: dict = Depends(auth.require_perm("recommendation.view"))):
    with db() as conn:
        sql = "SELECT r.*, m.display_name, m.server_tag, m.rank AS member_rank FROM recommendations r JOIN members m ON m.id=r.member_id"
        params: list[Any] = []
        if status:
            sql += " WHERE r.status = ?"
            params.append(status)
        sql += " ORDER BY r.id DESC LIMIT 200"
        rows = conn.execute(sql, tuple(params)).fetchall()
        items = []
        for r in rows:
            d = _recommendation_dict(r)
            d["member_name"] = r["display_name"]
            d["member_tag"] = r["server_tag"]
            d["member_rank"] = r["member_rank"]
            items.append(d)
    return {"ok": True, "total": len(items), "items": items, "kinds": RECOMMENDATION_KINDS,
            "can_review": _can(user, "recommendation.review")}


class RecommendationBody(BaseModel):
    member_id: int
    kind: str
    reason: str
    detail: str | None = None


@router.post("/recommendations")
def create_recommendation(body: RecommendationBody, request: Request, user: dict = Depends(auth.require_perm("recommendation.create"))):
    reason = body.reason.strip()
    if not reason:
        raise ApiError(400, "REASON_REQUIRED", "상벌 추천 사유를 입력하십시오.")
    if body.kind not in RECOMMENDATION_KINDS:
        raise ApiError(400, "INVALID_KIND", "구분은 '상' 또는 '벌'이어야 합니다.")
    now = rules.iso(rules.now_utc())
    with db() as conn:
        m = _member_or_404(conn, body.member_id)
        cur = conn.execute(
            "INSERT INTO recommendations(member_id, kind, reason, detail, recommended_by, status, created_at) "
            "VALUES(?,?,?,?,?, 'pending', ?)",
            (body.member_id, body.kind, reason, (body.detail or "").strip() or None, user["display_name"], now),
        )
        rid = cur.lastrowid
        repo.audit(conn, user, "recommendation.create", "recommendation", rid,
                   {"member": m["display_name"], "kind": body.kind, "reason": reason}, _ip(request))
        r = conn.execute(
            "SELECT r.*, m.display_name AS member_name FROM recommendations r JOIN members m ON m.id=r.member_id WHERE r.id=?",
            (rid,),
        ).fetchone()
    # ── 봇 DM: 상벌 추천 (황토, 표창/징계 추천) ──
    _rec_label = "표창" if body.kind == "상" else "징계"
    _rec_detail = reason + (f" · {(body.detail or '').strip()}" if (body.detail or "").strip() else "")
    _rec_member_id = body.member_id
    _notify(lambda nconn: discord_dm.send_member_dm(
        nconn, settings, _rec_member_id,
        header=discord_dm.HEADER_RECOMMENDATION, title=f"{_rec_label} 추천", color=discord_dm.COLOR_REVIEW,
        detail=_rec_detail, actor=user, action="추천", link_label="인사행정",
    ))
    return {"ok": True, "recommendation": _recommendation_dict(r)}


@router.post("/recommendations/{rec_id}/approve")
def approve_recommendation(rec_id: int, body: ReviewBody, request: Request, user: dict = Depends(auth.require_perm("recommendation.review"))):
    now = rules.iso(rules.now_utc())
    with db() as conn:
        r = conn.execute("SELECT * FROM recommendations WHERE id=?", (rec_id,)).fetchone()
        if r is None:
            raise ApiError(404, "RECOMMENDATION_NOT_FOUND", "해당 상벌 추천을 찾을 수 없습니다.")
        if r["status"] != "pending":
            raise ApiError(409, "INVALID_STATE", f"이미 처리된 상벌 추천입니다. (상태: {r['status']})")
        conn.execute(
            "UPDATE recommendations SET status='approved', reviewed_by=?, reviewed_at=?, review_note=? WHERE id=?",
            (user["display_name"], now, (body.note or "").strip() or None, rec_id),
        )
        m = _member_or_404(conn, r["member_id"])
        repo.audit(conn, user, "recommendation.approve", "recommendation", rec_id,
                   {"member": m["display_name"], "kind": r["kind"], "reason": r["reason"], "note": body.note}, _ip(request))
        updated = conn.execute(
            "SELECT r.*, m.display_name AS member_name FROM recommendations r JOIN members m ON m.id=r.member_id WHERE r.id=?",
            (rec_id,),
        ).fetchone()
    # ── 봇 DM: 상벌 승인 (초록) ──
    _rec_label = "표창" if r["kind"] == "상" else "징계"
    _rec_detail = (r["reason"] or "").strip() + (
        f" · {(body.note or '').strip()}" if (body.note or "").strip() else ""
    )
    _rec_member_id = r["member_id"]
    _notify(lambda nconn: discord_dm.send_member_dm(
        nconn, settings, _rec_member_id,
        header=discord_dm.HEADER_RECOMMENDATION, title=f"{_rec_label} 승인", color=discord_dm.COLOR_APPROVE,
        detail=_rec_detail, actor=user, action="승인", link_label="인사행정",
    ))
    return {"ok": True, "recommendation": _recommendation_dict(updated)}


@router.post("/recommendations/{rec_id}/reject")
def reject_recommendation(rec_id: int, body: ReviewBody, request: Request, user: dict = Depends(auth.require_perm("recommendation.review"))):
    now = rules.iso(rules.now_utc())
    with db() as conn:
        r = conn.execute("SELECT * FROM recommendations WHERE id=?", (rec_id,)).fetchone()
        if r is None:
            raise ApiError(404, "RECOMMENDATION_NOT_FOUND", "해당 상벌 추천을 찾을 수 없습니다.")
        if r["status"] != "pending":
            raise ApiError(409, "INVALID_STATE", f"이미 처리된 상벌 추천입니다. (상태: {r['status']})")
        conn.execute(
            "UPDATE recommendations SET status='rejected', reviewed_by=?, reviewed_at=?, review_note=? WHERE id=?",
            (user["display_name"], now, (body.note or "").strip() or None, rec_id),
        )
        m = _member_or_404(conn, r["member_id"])
        repo.audit(conn, user, "recommendation.reject", "recommendation", rec_id,
                   {"member": m["display_name"], "kind": r["kind"], "note": body.note}, _ip(request))
        updated = conn.execute(
            "SELECT r.*, m.display_name AS member_name FROM recommendations r JOIN members m ON m.id=r.member_id WHERE r.id=?",
            (rec_id,),
        ).fetchone()
    # ── 봇 DM: 상벌 반려 (빨강) ──
    _rec_label = "표창" if r["kind"] == "상" else "징계"
    _rec_detail = (r["reason"] or "").strip() + (
        f" · {(body.note or '').strip()}" if (body.note or "").strip() else ""
    )
    _rec_member_id = r["member_id"]
    _notify(lambda nconn: discord_dm.send_member_dm(
        nconn, settings, _rec_member_id,
        header=discord_dm.HEADER_RECOMMENDATION, title=f"{_rec_label} 반려", color=discord_dm.COLOR_REJECT,
        detail=_rec_detail, actor=user, action="반려", link_label="인사행정",
    ))
    return {"ok": True, "recommendation": _recommendation_dict(updated)}


# ════════════════════════════════════════════════════════════════════════
# 제명 · 블랙리스트 (대대장 이상)
# ════════════════════════════════════════════════════════════════════════
@router.get("/bans")
def list_bans(status: str | None = Query(default=None), user: dict = Depends(auth.require_perm("ban.manage"))):
    with db() as conn:
        sql = "SELECT b.*, m.display_name AS member_name FROM bans b LEFT JOIN members m ON m.id=b.member_id"
        params: list[Any] = []
        if status:
            sql += " WHERE b.status = ?"
            params.append(status)
        sql += " ORDER BY b.id DESC LIMIT 200"
        rows = conn.execute(sql, tuple(params)).fetchall()
        items = []
        for r in rows:
            d = dict(r)
            d["banned_at_kst"] = rules.format_kst(r["banned_at"])
            d["released_at_kst"] = rules.format_kst(r["released_at"])
            items.append(d)
    return {"ok": True, "total": len(items), "items": items}


class BanBody(BaseModel):
    member_id: int | None = None
    name: str | None = None
    discord_handle: str | None = None
    reason: str
    detail: str | None = None


@router.post("/bans")
def create_ban(body: BanBody, request: Request, user: dict = Depends(auth.require_perm("ban.manage"))):
    reason = body.reason.strip()
    if not reason:
        raise ApiError(400, "REASON_REQUIRED", "제명 사유를 입력하십시오.")
    now = rules.iso(rules.now_utc())
    with db() as conn:
        member = None
        if body.member_id is not None:
            member = _member_or_404(conn, body.member_id)
        name = (body.name or "").strip() or (member["display_name"] if member else "")
        if not name:
            raise ApiError(400, "NAME_REQUIRED", "제명 대상 이름 또는 인원을 지정하십시오.")
        handle = (body.discord_handle or "").strip() or (member["discord_handle"] if member else None)
        active = conn.execute("SELECT id FROM bans WHERE status='active' AND LOWER(name)=LOWER(?)", (name,)).fetchone()
        if active:
            raise ApiError(409, "BAN_EXISTS", f"'{name}' 님은 이미 유효한 제명 기록이 있습니다.")
        cur = conn.execute(
            "INSERT INTO bans(member_id, name, discord_handle, reason, detail, status, banned_by, banned_at) "
            "VALUES(?,?,?,?,?, 'active', ?, ?)",
            (member["id"] if member else None, name, handle, reason, (body.detail or "").strip() or None,
             user["display_name"], now),
        )
        ban_id = cur.lastrowid
        if member:
            conn.execute("UPDATE members SET status='banned' WHERE id=?", (member["id"],))
        repo.audit(conn, user, "ban.create", "ban", ban_id,
                   {"member": name, "reason": reason, "member_id": member["id"] if member else None}, _ip(request))
        r = conn.execute("SELECT * FROM bans WHERE id=?", (ban_id,)).fetchone()
        d = dict(r)
        d["banned_at_kst"] = rules.format_kst(r["banned_at"])
    # ── 봇 DM: 제명 등록 (빨강) ──
    _ban_member_id = member["id"] if member else None
    _notify(lambda nconn: discord_dm.send_member_dm(
        nconn, settings, _ban_member_id,
        header=discord_dm.HEADER_BAN, title="제명 등록", color=discord_dm.COLOR_REJECT,
        detail=reason, actor=user, action="등록", link_label="인사행정",
    ))
    return {"ok": True, "ban": d}


@router.post("/bans/{ban_id}/release")
def release_ban(ban_id: int, body: ReviewBody, request: Request, user: dict = Depends(auth.require_perm("ban.manage"))):
    now = rules.iso(rules.now_utc())
    with db() as conn:
        r = conn.execute("SELECT * FROM bans WHERE id=?", (ban_id,)).fetchone()
        if r is None:
            raise ApiError(404, "BAN_NOT_FOUND", "해당 제명 기록을 찾을 수 없습니다.")
        if r["status"] != "active":
            raise ApiError(409, "INVALID_STATE", "이미 해제된 제명 기록입니다.")
        conn.execute(
            "UPDATE bans SET status='released', released_by=?, released_at=?, release_note=? WHERE id=?",
            (user["display_name"], now, (body.note or "").strip() or None, ban_id),
        )
        if r["member_id"] is not None:
            other = conn.execute(
                "SELECT id FROM bans WHERE member_id=? AND status='active' AND id != ?", (r["member_id"], ban_id)
            ).fetchone()
            if not other:
                conn.execute("UPDATE members SET status='active' WHERE id=? AND status='banned'", (r["member_id"],))
        repo.audit(conn, user, "ban.release", "ban", ban_id, {"member": r["name"], "note": body.note}, _ip(request))
        updated = conn.execute("SELECT * FROM bans WHERE id=?", (ban_id,)).fetchone()
        d = dict(updated)
        d["banned_at_kst"] = rules.format_kst(updated["banned_at"])
        d["released_at_kst"] = rules.format_kst(updated["released_at"])
    # ── 봇 DM: 제명 해제 (초록) ──
    _ban_member_id = r["member_id"]
    _ban_detail = (body.note or "").strip() or (r["reason"] or "").strip()
    _notify(lambda nconn: discord_dm.send_member_dm(
        nconn, settings, _ban_member_id,
        header=discord_dm.HEADER_BAN, title="제명 해제", color=discord_dm.COLOR_APPROVE,
        detail=_ban_detail, actor=user, action="해제", link_label="인사행정",
    ))
    return {"ok": True, "ban": d}


# ════════════════════════════════════════════════════════════════════════
# 공지 (중대장 이상 작성 · 대대장 이상 게시/삭제)
# ════════════════════════════════════════════════════════════════════════
@router.get("/notices")
def list_notices_all(user: dict = Depends(auth.require_perm("notice.write"))):
    with db() as conn:
        rows = conn.execute("SELECT * FROM notices ORDER BY pinned DESC, id DESC").fetchall()
    items = []
    for r in rows:
        d = dict(r)
        d["pinned"] = bool(r["pinned"])
        d["published"] = bool(r["published"])
        d["created_at_kst"] = rules.format_kst(r["created_at"])
        d["updated_at_kst"] = rules.format_kst(r["updated_at"])
        items.append(d)
    return {"ok": True, "total": len(items), "items": items, "categories": NOTICE_CATEGORIES,
            "can_manage": _can(user, "notice.manage")}


class NoticeBody(BaseModel):
    title: str
    body: str
    category: str = "중대 공지"
    pinned: bool = False
    published: bool = False


@router.post("/notices")
def create_notice(body: NoticeBody, request: Request, user: dict = Depends(auth.require_perm("notice.write"))):
    title, text = body.title.strip(), body.body.strip()
    if not title or not text:
        raise ApiError(400, "TITLE_BODY_REQUIRED", "제목과 본문을 모두 입력하십시오.")
    if body.category not in NOTICE_CATEGORIES:
        raise ApiError(400, "INVALID_CATEGORY", f"분류는 {', '.join(NOTICE_CATEGORIES)} 중 하나여야 합니다.")
    can_publish = _can(user, "notice.manage")
    published = bool(body.published) and can_publish
    now = rules.iso(rules.now_utc())
    with db() as conn:
        cur = conn.execute(
            "INSERT INTO notices(title, body, category, author, published, pinned, created_at) VALUES(?,?,?,?,?,?,?)",
            (title, text, body.category, user["display_name"], 1 if published else 0, 1 if body.pinned else 0, now),
        )
        nid = cur.lastrowid
        repo.audit(conn, user, "notice.create", "notice", nid, {"title": title, "category": body.category, "published": published}, _ip(request))
        r = conn.execute("SELECT * FROM notices WHERE id=?", (nid,)).fetchone()
    d = dict(r)
    d["pinned"] = bool(r["pinned"])
    d["published"] = bool(r["published"])
    d["created_at_kst"] = rules.format_kst(r["created_at"])
    return {"ok": True, "notice": d,
            "published_note": None if can_publish else "작성한 공지는 초안으로 저장됩니다. 게시는 대대장 이상이 승인합니다."}


class NoticePatch(BaseModel):
    title: str | None = None
    body: str | None = None
    category: str | None = None
    pinned: bool | None = None
    published: bool | None = None


@router.patch("/notices/{notice_id}")
def update_notice(notice_id: int, body: NoticePatch, request: Request, user: dict = Depends(auth.require_perm("notice.manage"))):
    fields = body.model_dump(exclude_unset=True)
    if not fields:
        raise ApiError(400, "NO_CHANGES", "수정할 항목이 없습니다.")
    if "category" in fields and fields["category"] not in NOTICE_CATEGORIES:
        raise ApiError(400, "INVALID_CATEGORY", f"분류는 {', '.join(NOTICE_CATEGORIES)} 중 하나여야 합니다.")
    with db() as conn:
        r = conn.execute("SELECT * FROM notices WHERE id=?", (notice_id,)).fetchone()
        if r is None:
            raise ApiError(404, "NOTICE_NOT_FOUND", "해당 공지를 찾을 수 없습니다.")
        sets, params = [], []
        for k, v in fields.items():
            if k in ("title", "body") and isinstance(v, str):
                v = v.strip()
                if not v:
                    raise ApiError(400, "EMPTY_FIELD", "제목과 본문은 비울 수 없습니다.")
            if k in ("pinned", "published"):
                v = 1 if v else 0
            sets.append(f"{k} = ?")
            params.append(v)
        sets.append("updated_at = ?")
        params.append(rules.iso(rules.now_utc()))
        params.append(notice_id)
        conn.execute(f"UPDATE notices SET {', '.join(sets)} WHERE id = ?", tuple(params))
        repo.audit(conn, user, "notice.update", "notice", notice_id, fields, _ip(request))
        r = conn.execute("SELECT * FROM notices WHERE id=?", (notice_id,)).fetchone()
    d = dict(r)
    d["pinned"] = bool(r["pinned"])
    d["published"] = bool(r["published"])
    d["created_at_kst"] = rules.format_kst(r["created_at"])
    return {"ok": True, "notice": d}


@router.delete("/notices/{notice_id}")
def delete_notice(notice_id: int, request: Request, user: dict = Depends(auth.require_perm("notice.manage"))):
    with db() as conn:
        r = conn.execute("SELECT * FROM notices WHERE id=?", (notice_id,)).fetchone()
        if r is None:
            raise ApiError(404, "NOTICE_NOT_FOUND", "해당 공지를 찾을 수 없습니다.")
        conn.execute("DELETE FROM notices WHERE id=?", (notice_id,))
        repo.audit(conn, user, "notice.delete", "notice", notice_id, {"title": r["title"]}, _ip(request))
    return {"ok": True, "deleted": notice_id}


# ════════════════════════════════════════════════════════════════════════
# 감사 로그 · 접속 기록 · 사용자 · 역할/권한 매핑 (총관리자)
# ════════════════════════════════════════════════════════════════════════
@router.get("/audit_logs")
def audit_logs(
    limit: int = Query(default=100, ge=1, le=500),
    action: str | None = Query(default=None),
    user: dict = Depends(auth.require_perm("audit.view")),
):
    with db() as conn:
        sql = "SELECT * FROM audit_logs"
        params: list[Any] = []
        if action:
            sql += " WHERE action LIKE ?"
            params.append(f"%{action}%")
        sql += " ORDER BY id DESC LIMIT ?"
        params.append(limit)
        rows = conn.execute(sql, tuple(params)).fetchall()
        total = conn.execute("SELECT COUNT(*) AS c FROM audit_logs").fetchone()["c"]
    return {"ok": True, "total": total, "items": [_audit_dict(r) for r in rows]}


@router.get("/login_logs")
def login_logs(
    limit: int = Query(default=100, ge=1, le=500),
    user: dict = Depends(auth.require_perm("loginlog.view")),
):
    with db() as conn:
        rows = conn.execute("SELECT * FROM login_logs ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
        total = conn.execute("SELECT COUNT(*) AS c FROM login_logs").fetchone()["c"]
    items = []
    for r in rows:
        d = dict(r)
        d["created_at_kst"] = rules.format_kst(r["created_at"])
        items.append(d)
    return {"ok": True, "total": total, "items": items}


@router.get("/users")
def list_users(user: dict = Depends(auth.require_perm("users.view"))):
    with db() as conn:
        rows = conn.execute("SELECT * FROM users ORDER BY id DESC LIMIT 200").fetchall()
        items = []
        for r in rows:
            d = repo.serialize_user(r, conn)
            d["consented_at_kst"] = rules.format_kst(r["consented_at"])
            d["last_login_at_kst"] = rules.format_kst(r["last_login_at"])
            lm = None
            if r["linked_member_id"]:
                m = conn.execute("SELECT display_name FROM members WHERE id=?", (r["linked_member_id"],)).fetchone()
                lm = m["display_name"] if m else None
            d["linked_member_name"] = lm
            items.append(d)
    return {"ok": True, "total": len(items), "items": items, "tiers": rules.TIERS}


class UserTierBody(BaseModel):
    tier: str


@router.patch("/users/{user_id}/tier")
def set_user_tier(user_id: int, body: UserTierBody, request: Request, user: dict = Depends(auth.require_perm("role.manage"))):
    if body.tier not in rules.TIERS:
        raise ApiError(400, "INVALID_TIER", f"역할은 {', '.join(rules.TIERS)} 중 하나여야 합니다.")
    with db() as conn:
        row = conn.execute("SELECT * FROM users WHERE id=?", (user_id,)).fetchone()
        if row is None:
            raise ApiError(404, "USER_NOT_FOUND", "해당 사용자를 찾을 수 없습니다.")
        before = row["tier"]
        conn.execute("UPDATE users SET tier=? WHERE id=?", (body.tier, user_id))
        repo.audit(conn, user, "user.tier.update", "user", user_id,
                   {"username": row["username"], "before": before, "after": body.tier}, _ip(request))
        updated = repo.serialize_user(conn.execute("SELECT * FROM users WHERE id=?", (user_id,)).fetchone(), conn)
    # ── 봇 DM: 사용자 권한(티어) 변경 (초록, {새 권한} 부여) ──
    _tier_title = f"{rules.TIER_LABELS[body.tier]} 부여"
    _tier_detail = f"{rules.TIER_LABELS[before]} → {rules.TIER_LABELS[body.tier]}"
    _tier_user = dict(row)
    _notify(lambda nconn: discord_dm.send_account_dm(
        nconn, settings, _tier_user,
        header=discord_dm.HEADER_TIER, title=_tier_title, color=discord_dm.COLOR_APPROVE,
        detail=_tier_detail, actor=user, action="부여", link_label="인사행정",
    ))
    return {"ok": True, "user": updated}


@router.get("/role_mappings")
def get_role_mappings(user: dict = Depends(auth.require_perm("role.manage"))):
    with db() as conn:
        out = []
        for tier in seed_data.ROLE_MAPPING_TIERS:
            rows = conn.execute("SELECT * FROM role_mappings WHERE tier=? ORDER BY id", (tier,)).fetchall()
            out.append({
                "tier": tier,
                "label": rules.TIER_LABELS[tier],
                "description": rules.TIER_DESCRIPTIONS[tier],
                "env_role_ids": settings_env_role_ids(tier),
                "mappings": [
                    {"id": r["id"], "discord_role_id": r["discord_role_id"], "label": r["label"],
                     "created_at_kst": rules.format_kst(r["created_at"])}
                    for r in rows
                ],
            })
    return {"ok": True, "tiers": out, "owner_configured": bool(_owner_id_for_display()),
            "role_permission_matrix": rules.permission_matrix(), "permission_labels": rules.PERMISSION_LABELS}


def settings_env_role_ids(tier: str) -> list[str]:
    from .config import settings

    return settings.env_role_ids(tier)


def _owner_id_for_display() -> str:
    from .config import settings

    return settings.DISCORD_OWNER_ID


class RoleMappingBody(BaseModel):
    tier: str
    role_ids: list[str]


@router.put("/role_mappings")
def put_role_mapping(body: RoleMappingBody, request: Request, user: dict = Depends(auth.require_perm("role.manage"))):
    if body.tier not in seed_data.ROLE_MAPPING_TIERS:
        raise ApiError(400, "INVALID_TIER", f"역할 매핑 대상은 {', '.join(seed_data.ROLE_MAPPING_TIERS)} 중 하나여야 합니다.")
    ids = []
    for raw in body.role_ids:
        s = str(raw).strip()
        if not s:
            continue
        if not s.isdigit() or len(s) < 5:
            raise ApiError(400, "INVALID_ROLE_ID", "디스코드 역할 ID는 숫자(5자리 이상)여야 합니다.")
        if s not in ids:
            ids.append(s)
    now = rules.iso(rules.now_utc())
    with db() as conn:
        before = [r["discord_role_id"] for r in conn.execute("SELECT discord_role_id FROM role_mappings WHERE tier=?", (body.tier,)).fetchall()]
        conn.execute("DELETE FROM role_mappings WHERE tier=?", (body.tier,))
        for rid in ids:
            conn.execute(
                "INSERT INTO role_mappings(tier, discord_role_id, label, created_at) VALUES(?,?,?,?)",
                (body.tier, rid, "ADMIN", now),
            )
        repo.audit(conn, user, "role_mapping.update", "role_mapping", body.tier, {"before": before, "after": ids}, _ip(request))
        rows = conn.execute("SELECT * FROM role_mappings WHERE tier=? ORDER BY id", (body.tier,)).fetchall()
    return {"ok": True, "tier": body.tier, "role_ids": [r["discord_role_id"] for r in rows]}
