"""디스코드 봇 개인 DM 알림 (varok.io 스타일 리치 임베드).

· Discord REST API v10
    POST /users/@me/channels            {"recipient_id": discord_id} → channel_id
    POST /channels/{channel_id}/messages {"embeds": [embed]}
    Authorization: Bot {DISCORD_BOT_TOKEN}
· 발송은 백그라운드 데몬 스레드(threading.Thread(daemon=True))에서 처리하므로
  본 API 응답 속도에 영향을 주지 않는다.
· DISCORD_BOT_TOKEN 미설정 · local:* 계정 · discord_id 미연결 · 네트워크 오류 ·
  DM 차단(403/50007) 등은 모두 조용히 로그만 남기고 본 요청은 정상 처리된다.
· 테스트/모킹
    - discord_dm.set_dispatcher(fn) 또는 send_*/notify_* 의 dispatch_fn 인자
    - 환경변수 DISCORD_DM_MOCK_FILE=<path> → 실제 Discord 호출 대신 JSONL 로 기록
    - 환경변수 DISCORD_API_BASE=<url>         → Discord REST 베이스 URL 오버라이드
"""
from __future__ import annotations

import json
import os
import sys
import threading
from datetime import datetime
from typing import Any, Callable

import requests

from . import rules

DISCORD_API = "https://discord.com/api/v10"
DEFAULT_SITE_URL = "https://army-hr-web.onrender.com"

# ── varok.io 스타일 좌측 컬러바 색상 ─────────────────────────────────────
COLOR_APPROVE = 0x22735C  # 승인 / 지급 / 해제 / 권한 부여
COLOR_REJECT = 0xB1412A  # 반려 / 차감 / 제명
COLOR_REVIEW = 0x85580A  # 검토 / 추천 / 대기
COLOR_CHANGE = 0x1F4D6A  # 일반 변경 / 보직

COLORS = {
    "approve": COLOR_APPROVE,
    "reject": COLOR_REJECT,
    "review": COLOR_REVIEW,
    "change": COLOR_CHANGE,
}

DIVIDER = "─" * 26

# 자주 쓰는 헤더 라벨 (varok.io 스타일: 작은 아이콘 + 구분 라벨)
HEADER_POINT_GRANT = "💰 포인트 지급"
HEADER_POINT_DEDUCT = "📉 포인트 차감"
HEADER_LEAVE = "🪖 휴가"
HEADER_TRANSFER = "🪖 전출"
HEADER_ENLISTMENT = "📋 전입 심사"
HEADER_PROMOTION = "🎖️ 진급"
HEADER_ASSIGNMENT = "🔀 보직 변경"
HEADER_RECOMMENDATION = "🏅 상벌"
HEADER_BAN = "🚫 제명"
HEADER_TIER = "🔑 권한 변경"

# discord_id → DM channel_id 캐시 (프로세스 메모리)
_channel_cache: dict[str, str] = {}
_channel_lock = threading.Lock()

_dispatch_override: Callable[[dict], Any] | None = None
_mock_lock = threading.Lock()
_pending_lock = threading.Lock()
_pending_threads: list[threading.Thread] = []
_warned_no_token = False
_warn_lock = threading.Lock()


def log(message: str) -> None:
    print(f"[army-hr:discord-dm] {message}", file=sys.stderr)


def _warn_no_token_once() -> None:
    global _warned_no_token
    with _warn_lock:
        if _warned_no_token:
            return
        _warned_no_token = True
    log("skip: DISCORD_BOT_TOKEN 미설정 — 봇 DM 알림이 꺼져 있습니다.")


# ── 설정/대상 판별 ───────────────────────────────────────────────────────
def bot_ready(settings_obj=None) -> bool:
    if settings_obj is None:
        from .config import settings as settings_obj  # noqa: PLC0415
    return bool((getattr(settings_obj, "DISCORD_BOT_TOKEN", "") or "").strip())


def is_notifiable_discord_id(discord_id) -> bool:
    """실제 디스코드 계정 ID(숫자)·local:* · demo-* 계정 여부 판별."""
    s = str(discord_id or "").strip()
    return bool(s) and not s.startswith("local:") and s.isdigit() and len(s) >= 5


def _row_get(obj, key: str, default=None):
    if obj is None:
        return default
    if isinstance(obj, dict):
        return obj.get(key, default)
    try:
        if key in obj.keys():
            return obj[key]
    except Exception:  # noqa: BLE001
        pass
    return default


# ── 임베드 조립 ──────────────────────────────────────────────────────────
def time_label(at: str | datetime | None = None, now: datetime | None = None) -> str:
    """varok.io 스타일 시각 표시 — 오늘은 '오늘 HH:MM', 다른 날은 'MM/DD HH:MM'."""
    now_k = rules.to_kst(now or rules.now_utc())
    if at is None:
        k = now_k
    elif isinstance(at, str):
        try:
            k = rules.to_kst(datetime.fromisoformat(at))
        except ValueError:
            k = now_k
    elif isinstance(at, datetime):
        k = rules.to_kst(at)
    else:
        k = now_k
    if k.date() == now_k.date():
        return f"오늘 {k.strftime('%H:%M')}"
    if k.year == now_k.year:
        return k.strftime("%m/%d %H:%M")
    return k.strftime("%Y-%m-%d %H:%M")


def build_embed(
    *,
    header: str,
    title: str,
    color: int = COLOR_CHANGE,
    unit: str | None = None,
    detail: str | None = None,
    actor_name: str | None = None,
    actor_rank: str | None = None,
    action: str | None = None,
    link_label: str | None = None,
    site_url: str | None = None,
    at: str | datetime | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """varok.io 스타일 임베드 1건을 조립한다.

    author   : 작은 구분 라벨 (예: 💰 포인트 지급)
    title    : 핵심 결과 (예: +6P · 승인 · 반려 · 상병 진급)
    description:
        소속 부대명
        짧은 사유/내용 (선택)
        ──────────────────────────
        {처리자 표시명} {처리자 계급} {동작} · {오늘 HH:MM} · [바로가기](SITE_URL/hq)
    """
    lines: list[str] = []
    if unit:
        lines.append(str(unit).strip())
    if detail:
        lines.append(str(detail).strip()[:300])

    meta: list[str] = []
    who = " ".join(x for x in [(actor_name or "").strip(), (actor_rank or "").strip()] if x)
    head = " ".join(x for x in [who, (action or "").strip()] if x)
    if head:
        meta.append(head)
    meta.append(time_label(at, now))
    if link_label:
        base = (site_url or DEFAULT_SITE_URL).rstrip("/")
        meta.append(f"[{link_label}]({base}/hq)")

    if meta:
        if lines:
            lines.append(DIVIDER)
        lines.append(" · ".join(meta))

    description = "\n".join(lines)
    if len(description) > 4000:
        description = description[:3997] + "…"

    return {
        "author": {"name": str(header)[:256]},
        "title": str(title)[:256],
        "description": description,
        "color": int(color),
    }


# ── 처리자(actor) · 소속 부대 조회 ──────────────────────────────────────
def actor_fields(conn, actor: dict | str | None) -> tuple[str | None, str | None]:
    """처리자(로그인 사용자 dict)에서 (표시명, 계급)을 구한다.

    계급은 처리자와 연결된 명부 인원(members.rank)에서 조회한다.
    """
    if actor is None:
        return None, None
    if isinstance(actor, str):
        return actor, None
    if not isinstance(actor, dict):
        return None, None
    name = (
        actor.get("display_name")
        or actor.get("global_name")
        or actor.get("guild_nick")
        or actor.get("username")
        or actor.get("name")
    )
    rank = actor.get("rank")
    if not rank and conn is not None:
        row = None
        linked = actor.get("linked_member_id")
        if linked:
            row = conn.execute("SELECT rank FROM members WHERE id=?", (linked,)).fetchone()
        if row is None and actor.get("discord_id"):
            row = conn.execute("SELECT rank FROM members WHERE discord_id=?", (actor["discord_id"],)).fetchone()
        if row is not None:
            rank = row["rank"]
    return name, (rank or None)


def unit_banner(conn, unit_id: int | None) -> str | None:
    """임베드 description 첫 줄에 표시할 소속 최상위 부대명 (예: 제3보병사단 · 군사경찰단).

    편제를 거슬러 올라가 대한민국 육군(root) 직계의 사단(division)/군사경찰단(corps) 이름을 사용한다.
    없으면 루트를 제외한 최상위 부대명을 사용한다.
    """
    if unit_id is None or conn is None:
        return None
    chain: list[Any] = []
    seen: set[int] = set()
    cur: int | None = int(unit_id)
    while cur is not None and cur not in seen:
        seen.add(cur)
        row = conn.execute("SELECT id, name, kind, parent_id FROM units WHERE id=?", (cur,)).fetchone()
        if row is None:
            break
        chain.append(row)
        cur = row["parent_id"]
    if not chain:
        return None
    # chain 은 해당 부대 → 상위 → ... → 루트 순서. 사단/군사경찰단 중 루트에 가장 가까운 것.
    tops = [r for r in chain if r["kind"] in ("division", "corps", "logistics", "headquarters")]
    if tops:
        return tops[-1]["name"]
    non_root = [r for r in chain if r["kind"] != "root"]
    if non_root:
        return non_root[-1]["name"]
    return chain[0]["name"]


def _member_row(conn, member_id: int | None):
    if conn is None or member_id is None:
        return None
    return conn.execute("SELECT * FROM members WHERE id=?", (int(member_id),)).fetchone()


def resolve_member_discord_id(conn, member_id: int | None) -> str | None:
    """명부 인원의 디스코드 ID — 명부에 없으면 연결된 계정(users)의 디스코드 ID로 보완."""
    row = _member_row(conn, member_id)
    if row is None:
        return None
    did = row["discord_id"]
    if is_notifiable_discord_id(did):
        return str(did)
    if conn is not None:
        others = conn.execute(
            "SELECT discord_id FROM users WHERE linked_member_id=? ORDER BY id", (int(member_id),)
        ).fetchall()
        for u in others:
            if is_notifiable_discord_id(u["discord_id"]):
                return str(u["discord_id"])
    return str(did) if did else None


def resolve_user_discord_id(conn, user_row) -> str | None:
    """계정(users)의 디스코드 ID — local:* 이면 연결된 명부 인원의 디스코드 ID로 보완."""
    if user_row is None:
        return None
    did = _row_get(user_row, "discord_id")
    if is_notifiable_discord_id(did):
        return str(did)
    linked = _row_get(user_row, "linked_member_id")
    if linked and conn is not None:
        m = _member_row(conn, linked)
        if m is not None and is_notifiable_discord_id(m["discord_id"]):
            return str(m["discord_id"])
    return str(did) if did else None


def resolve_enlistment_member_id(conn, enlistment) -> int | None:
    """전입 신청 → 알림 대상 명부 인원 id."""
    if enlistment is None:
        return None
    created = _row_get(enlistment, "created_member_id")
    if created:
        return int(created)
    user_id = _row_get(enlistment, "applicant_user_id")
    if user_id:
        u = conn.execute("SELECT linked_member_id FROM users WHERE id=?", (int(user_id),)).fetchone()
        if u is not None and u["linked_member_id"]:
            return int(u["linked_member_id"])
    applicant_did = _row_get(enlistment, "applicant_discord_id")
    if applicant_did:
        m = conn.execute("SELECT id FROM members WHERE discord_id=?", (str(applicant_did),)).fetchone()
        if m is not None:
            return int(m["id"])
    return None


# ── 전송 (REST / 모의 훅) ────────────────────────────────────────────────
def set_dispatcher(fn: Callable[[dict], Any] | None) -> None:
    """테스트용 전역 발송 훅. fn({"discord_id": ..., "embed": ...}) 형태로 호출된다."""
    global _dispatch_override
    _dispatch_override = fn


def clear_channel_cache() -> None:
    with _channel_lock:
        _channel_cache.clear()


def _cache_get(discord_id: str) -> str | None:
    with _channel_lock:
        return _channel_cache.get(discord_id)


def _cache_set(discord_id: str, channel_id: str) -> None:
    with _channel_lock:
        _channel_cache[discord_id] = channel_id


def _cache_drop(discord_id: str) -> None:
    with _channel_lock:
        _channel_cache.pop(discord_id, None)


def _discord_api_base() -> str:
    return (os.environ.get("DISCORD_API_BASE", "").strip() or DISCORD_API).rstrip("/")


def _post_discord(token: str, discord_id: str, embed: dict) -> bool:
    """Discord REST API v10 으로 DM 1건 발송 (실패 시 조용히 로그만 남김)."""
    base = _discord_api_base()
    headers = {"Authorization": f"Bot {token}", "Content-Type": "application/json"}

    def _create_channel() -> str | None:
        try:
            resp = requests.post(
                f"{base}/users/@me/channels", headers=headers, json={"recipient_id": discord_id}, timeout=8
            )
        except requests.RequestException as exc:
            log(f"DM 채널 생성 네트워크 오류: {exc}")
            return None
        if resp.status_code not in (200, 201):
            log(f"DM 채널 생성 실패 ({resp.status_code}): {resp.text[:160]}")
            return None
        try:
            cid = str(resp.json().get("id") or "")
        except ValueError:
            cid = ""
        if not cid:
            log("DM 채널 응답에 id 없음")
            return None
        _cache_set(discord_id, cid)
        return cid

    def _send_message(channel_id: str):
        try:
            return requests.post(
                f"{base}/channels/{channel_id}/messages",
                headers=headers,
                json={"embeds": [embed]},
                timeout=8,
            )
        except requests.RequestException as exc:
            log(f"DM 전송 네트워크 오류: {exc}")
            return None

    try:
        channel_id = _cache_get(discord_id) or _create_channel()
        if not channel_id:
            return False
        resp = _send_message(channel_id)
        if resp is None:
            return False
        if resp.status_code == 404:
            # 캐시된 채널이 만료/삭제됨 → 새 채널로 한 번 더 시도
            _cache_drop(discord_id)
            channel_id = _create_channel()
            if not channel_id:
                return False
            resp = _send_message(channel_id)
            if resp is None:
                return False
        if resp.status_code in (200, 201):
            return True
        if resp.status_code == 403:
            # 50007: Cannot send messages to this user (DM 차단) 등
            _cache_drop(discord_id)
            log(f"DM 차단/권한 없음 (403) — discord_id={discord_id}")
        elif resp.status_code == 429:
            log("DM 전송 레이트 리밋 (429) — 잠시 후 재시도 필요")
        else:
            log(f"DM 전송 실패 ({resp.status_code}): {resp.text[:160]}")
        return False
    except Exception as exc:  # noqa: BLE001 — 알림 실패가 본 요청을 막지 않는다
        log(f"DM 전송 예외: {exc}")
        return False


def _deliver(settings_obj, discord_id, embed: dict, dispatch_fn: Callable[[dict], Any] | None = None) -> bool:
    did = str(discord_id or "").strip()
    if not bot_ready(settings_obj):
        _warn_no_token_once()
        return False
    if not is_notifiable_discord_id(did):
        log(f"skip: 알림 대상 디스코드 ID 없음/로컬 계정 ({did or 'empty'})")
        return False
    if not isinstance(embed, dict) or not embed.get("title"):
        log("skip: 임베드 없음")
        return False

    fn = dispatch_fn or _dispatch_override
    if fn is not None:
        try:
            fn({"discord_id": did, "embed": embed})
            return True
        except Exception as exc:  # noqa: BLE001
            log(f"모의 발송 훅 오류: {exc}")
            return False

    mock_file = os.environ.get("DISCORD_DM_MOCK_FILE", "").strip()
    if mock_file:
        payload = {"discord_id": did, "embed": embed, "at": rules.iso(rules.now_utc())}
        try:
            with _mock_lock, open(mock_file, "a", encoding="utf-8") as fh:
                fh.write(json.dumps(payload, ensure_ascii=False) + "\n")
            return True
        except OSError as exc:
            log(f"모의 파일 기록 실패: {exc}")
            return False

    token = str(getattr(settings_obj, "DISCORD_BOT_TOKEN", "") or "").strip()
    return _post_discord(token, did, embed)


def _dispatch_async(settings_obj, discord_id, embed: dict, dispatch_fn=None) -> bool:
    if not bot_ready(settings_obj):
        _warn_no_token_once()
        return False
    if not is_notifiable_discord_id(discord_id):
        log(f"skip: 알림 대상 디스코드 ID 없음/로컬 계정 ({discord_id or 'empty'})")
        return False

    def _run() -> None:
        try:
            _deliver(settings_obj, discord_id, embed, dispatch_fn=dispatch_fn)
        except Exception as exc:  # noqa: BLE001
            log(f"DM 발송 스레드 예외: {exc}")

    thread = threading.Thread(target=_run, name="discord-dm", daemon=True)
    with _pending_lock:
        _pending_threads[:] = [t for t in _pending_threads if t.is_alive()]
        _pending_threads.append(thread)
    thread.start()
    return True


def wait_pending(timeout: float = 3.0) -> None:
    """테스트용 — 진행 중인 백그라운드 발송 스레드가 끝날 때까지 기다린다."""
    deadline = rules.now_utc().timestamp() + timeout
    while True:
        with _pending_lock:
            alive = [t for t in _pending_threads if t.is_alive()]
        if not alive:
            return
        remaining = deadline - rules.now_utc().timestamp()
        if remaining <= 0:
            return
        alive[0].join(timeout=min(0.2, max(0.01, remaining)))


# ── 공개 발송 API ────────────────────────────────────────────────────────
def send_user_dm(
    settings_obj,
    discord_id,
    embed: dict | None = None,
    *,
    dispatch_fn: Callable[[dict], Any] | None = None,
    background: bool = True,
) -> bool:
    """디스코드 사용자 1명에게 임베드 DM 1건을 보낸다.

    기본(background=True)은 데몬 스레드로 비동기 발송하며, 토큰 미설정·local:* 계정·
    잘못된 ID 는 예외 없이 False 를 반환하고 스킵한다.
    """
    if embed is None:
        return False
    if background:
        return _dispatch_async(settings_obj, discord_id, embed, dispatch_fn=dispatch_fn)
    return _deliver(settings_obj, discord_id, embed, dispatch_fn=dispatch_fn)


def send_member_dm(
    conn,
    settings_obj,
    member_id: int | None,
    *,
    embed: dict | None = None,
    header: str | None = None,
    title: str | None = None,
    color: int = COLOR_CHANGE,
    unit: str | None = None,
    detail: str | None = None,
    actor: dict | str | None = None,
    action: str | None = None,
    link_label: str | None = None,
    site_url: str | None = None,
    at: str | datetime | None = None,
    now: datetime | None = None,
    dispatch_fn: Callable[[dict], Any] | None = None,
    background: bool = True,
) -> bool:
    """명부 인원(members.id)에게 varok.io 스타일 임베드 DM 을 보낸다.

    · discord_id 가 local:* 이거나 미연결이면 조용히 스킵한다.
    · 지원자(처리자) 계급은 명부(members.rank)에서 조회한다.
    · unit 을 생략하면 해당 인원의 편제에서 군사경찰단급 부대명을 자동으로 채운다.
    """
    if not bot_ready(settings_obj):
        _warn_no_token_once()
        return False
    if conn is None or member_id is None:
        return False
    row = _member_row(conn, member_id)
    if row is None:
        log(f"skip: member #{member_id} 없음")
        return False
    discord_id = resolve_member_discord_id(conn, member_id)
    if embed is None:
        actor_name, actor_rank = actor_fields(conn, actor)
        if unit is None:
            unit = unit_banner(conn, row["unit_id"] if "unit_id" in row.keys() else None)
        embed = build_embed(
            header=header or "",
            title=title or "",
            color=color,
            unit=unit,
            detail=detail,
            actor_name=actor_name,
            actor_rank=actor_rank,
            action=action,
            link_label=link_label,
            site_url=site_url or site_url_of(settings_obj),
            at=at,
            now=now,
        )
    return send_user_dm(settings_obj, discord_id, embed, dispatch_fn=dispatch_fn, background=background)


def site_url_of(settings_obj) -> str:
    """Settings.SITE_URL — 비어 있으면 기본 운영 주소."""
    url = (getattr(settings_obj, "SITE_URL", "") or "").strip() if settings_obj is not None else ""
    return (url or DEFAULT_SITE_URL).rstrip("/")


def send_account_dm(
    conn,
    settings_obj,
    user_row,
    *,
    header: str,
    title: str,
    color: int = COLOR_CHANGE,
    detail: str | None = None,
    actor: dict | str | None = None,
    action: str | None = None,
    link_label: str | None = None,
    now: datetime | None = None,
    dispatch_fn: Callable[[dict], Any] | None = None,
    background: bool = True,
) -> bool:
    """계정(users 행)에게 DM — local:* 계정이면 연결된 명부 인원의 디스코드 ID로 보완."""
    if not bot_ready(settings_obj):
        _warn_no_token_once()
        return False
    if conn is None or user_row is None:
        return False
    discord_id = resolve_user_discord_id(conn, user_row)
    if not is_notifiable_discord_id(discord_id):
        log(f"skip: 알림 대상 계정 디스코드 ID 없음/로컬 계정 ({discord_id or 'empty'})")
        return False
    linked = _row_get(user_row, "linked_member_id")
    unit = None
    if linked:
        m = _member_row(conn, linked)
        if m is not None:
            unit = unit_banner(conn, m["unit_id"] if "unit_id" in m.keys() else None)
    actor_name, actor_rank = actor_fields(conn, actor)
    embed = build_embed(
        header=header,
        title=title,
        color=color,
        unit=unit,
        detail=detail,
        actor_name=actor_name,
        actor_rank=actor_rank,
        action=action,
        link_label=link_label,
        site_url=site_url_of(settings_obj),
        now=now,
    )
    return send_user_dm(settings_obj, discord_id, embed, dispatch_fn=dispatch_fn, background=background)


def send_enlistment_dm(
    conn,
    settings_obj,
    enlistment,
    *,
    header: str = HEADER_ENLISTMENT,
    title: str,
    color: int = COLOR_CHANGE,
    detail: str | None = None,
    actor: dict | str | None = None,
    action: str | None = None,
    link_label: str = "내 전입",
    now: datetime | None = None,
    dispatch_fn: Callable[[dict], Any] | None = None,
    background: bool = True,
) -> bool:
    """전입 신청 건의 대상자(지원자)에게 DM — 명부 인원이 있으면 명부로, 없으면 디스코드 ID 로."""
    if not bot_ready(settings_obj):
        _warn_no_token_once()
        return False
    if conn is None or enlistment is None:
        return False
    member_id = resolve_enlistment_member_id(conn, enlistment)
    banner = None
    if member_id is not None:
        m = _member_row(conn, member_id)
        if m is not None:
            banner = unit_banner(conn, m["unit_id"] if "unit_id" in m.keys() else None)
    if not banner:
        banner = unit_banner(conn, _row_get(enlistment, "desired_unit_id"))

    if member_id is not None:
        return send_member_dm(
            conn, settings_obj, member_id,
            header=header, title=title, color=color, unit=banner, detail=detail,
            actor=actor, action=action, link_label=link_label, now=now,
            dispatch_fn=dispatch_fn, background=background,
        )

    discord_id = _row_get(enlistment, "applicant_discord_id")
    if not is_notifiable_discord_id(discord_id):
        log(f"skip: 전입 신청자 디스코드 ID 없음/로컬 계정 ({discord_id or 'empty'})")
        return False
    actor_name, actor_rank = actor_fields(conn, actor)
    embed = build_embed(
        header=header, title=title, color=color, unit=banner, detail=detail,
        actor_name=actor_name, actor_rank=actor_rank, action=action, link_label=link_label,
        site_url=site_url_of(settings_obj), now=now,
    )
    return send_user_dm(settings_obj, discord_id, embed, dispatch_fn=dispatch_fn, background=background)
