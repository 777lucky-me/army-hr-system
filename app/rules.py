"""인사행정 규칙 — 19계급 사다리, 5단계 RBAC 권한 매트릭스, 일일 200P 한도,
기간당 2단계 진급, 행정결산 일정 (KST 기준)."""
from __future__ import annotations

from datetime import date, datetime, time, timedelta, timezone

from . import seed_data

KST = timezone(timedelta(hours=9))

# 이용약관·개인정보 처리방침 동의서 버전 (auth · db 공용)
CONSENT_VERSION = "2.1"

# /hq 대시보드 — 5단계 역할별로 렌더링할 탭(Tab) 목록.
# 권한 없는 탭은 HTML 자체에서 렌더링하지 않는다 (ZERO-LEAK UI).
#   member        : 내 정보 + 본인 신청(전입·진급·휴가·전출)
#   hr            : + 포인트 관리 · 인원 명부 · 진급 검토
#   company_cmd   : + 전입 심사 · 휴가 관리 · 소속 중대 보직 · 중대 공지 · 상벌 추천
#   battalion_cmd : + 전출 승인 · 진급 최종 승인 · 중대장 임명/보직 · 제명 관리 · 상벌 심의 · 공지 관리
#   admin         : 전체 (역할·권한 · 사용자 계정 · 감사 로그 · 접속 기록 포함)
TIER_TABS: dict[str, list[str]] = {
    "member": ["myinfo", "enlistments", "promotions", "leaves"],
    "hr": ["myinfo", "enlistments", "promotions", "leaves", "points", "members"],
    "company_cmd": ["myinfo", "enlistments", "promotions", "leaves", "members", "recommendations", "notices"],
    "battalion_cmd": ["myinfo", "enlistments", "promotions", "leaves", "members", "recommendations", "bans", "notices"],
    "admin": ["overview", "myinfo", "settlement", "enlistments", "promotions", "leaves", "members",
              "points", "recommendations", "bans", "notices", "roles", "users", "audit", "loginlogs"],
}

# 탭별 기본 라벨 (역할에 따라 아래 TAB_LABEL_OVERRIDES 가 우선)
TAB_LABELS: dict[str, str] = {
    "overview": "개요",
    "myinfo": "내 정보",
    "settlement": "행정결산",
    "enlistments": "전입 신청",
    "promotions": "진급 신청",
    "leaves": "휴가·전출 신청",
    "members": "인원 명부",
    "points": "포인트 관리",
    "recommendations": "상벌 추천",
    "bans": "제명 관리",
    "notices": "공지 관리",
    "roles": "역할·권한",
    "users": "사용자 계정",
    "audit": "감사 로그",
    "loginlogs": "접속 기록",
}
TAB_LABEL_OVERRIDES: dict[str, dict[str, str]] = {
    "hr": {"promotions": "진급 검토"},
    "company_cmd": {"enlistments": "전입 심사", "leaves": "휴가 관리", "members": "소속 중대 보직",
                    "recommendations": "상벌 추천", "notices": "중대 공지"},
    "battalion_cmd": {"enlistments": "전입 심사", "promotions": "진급 최종 승인", "leaves": "휴가·전출 관리",
                      "members": "중대장 임명·보직", "recommendations": "상벌 심의", "notices": "공지 관리"},
    "admin": {"enlistments": "전입 심사", "promotions": "진급 관리", "leaves": "휴가·전출 관리"},
}
# 탭별 서버 권한(capability) — 참고·방어용 (탭 렌더링 자체는 TIER_TABS 로 이미 제한)
TAB_PERMS: dict[str, str] = {
    "overview": "",
    "myinfo": "",
    "settlement": "settlement.view_all",
    "enlistments": "enlistment.apply",
    "promotions": "promotion.apply",
    "leaves": "leave.apply",
    "members": "roster.view",
    "points": "points.view",
    "recommendations": "recommendation.view",
    "bans": "ban.manage",
    "notices": "notice.write",
    "roles": "role.manage",
    "users": "users.view",
    "audit": "audit.view",
    "loginlogs": "loginlog.view",
}


def tabs_for(tier: str) -> list[dict]:
    """해당 티어에 렌더링할 탭 목록 [{key, label, perm}] (서버 템플릿용)."""
    keys = TIER_TABS.get(tier, TIER_TABS["member"])
    overrides = TAB_LABEL_OVERRIDES.get(tier, {})
    out = []
    for key in keys:
        out.append({
            "key": key,
            "label": overrides.get(key, TAB_LABELS.get(key, key)),
            "perm": TAB_PERMS.get(key, ""),
        })
    return out


DAILY_POINT_LIMIT = 200
PROMOTION_MAX_STEPS_PER_PERIOD = 2

# 대한민국 육군 공식 계급 19단계
RANK_LADDER: list[str] = list(seed_data.RANK_LADDER)
RANK_SET = set(RANK_LADDER)
RANK_GROUP_OF = {name: group for (_i, name, group, _lvl) in seed_data.RANKS}
RANK_LEVEL_OF = {name: lvl for (_i, name, _group, lvl) in seed_data.RANKS}
RANK_INDEX_OF = {name: i for i, name in enumerate(RANK_LADDER)}

# ── 5단계 역할 티어 ──────────────────────────────────────────────────────
TIERS = ["member", "hr", "company_cmd", "battalion_cmd", "admin"]
TIER_LABELS = {
    "member": "단원",
    "hr": "인사과",
    "company_cmd": "중대장",
    "battalion_cmd": "대대장",
    "admin": "총관리자",
}
TIER_DESCRIPTIONS = {
    "member": "본인 정보 조회 · 전입 신청 · 휴가·전출 신청 · 진급 신청",
    "hr": "포인트 지급/차감(일일 200P 한도) · 포인트 내역 · 인원 명부 수정 · 진급 검토/추천",
    "company_cmd": "전입 승인/반려 · 휴가 승인/반려 · 소속 중대원 보직 변경 · 중대 공지 작성 · 상벌 추천",
    "battalion_cmd": "중대장 권한 전체 + 전출 승인/반려 · 진급 최종 승인/반려 · 중대장 임명/보직 변경 · 제명 등록/해제",
    "admin": "전체 권한 + 역할/권한 매핑 · 감사 로그 · 접속 기록 · 공지 게시/삭제",
}
# 상위 티어 판정 우선순위 (여러 역할 보유 시)
TIER_PRIORITY = ["admin", "battalion_cmd", "company_cmd", "hr", "member"]

# ── 세부 권한(capability) ────────────────────────────────────────────────
PERMISSION_LABELS = {
    "enlistment.apply": "전입 신청",
    "enlistment.review": "전입 승인/반려",
    "leave.apply": "휴가·전출 신청",
    "leave.view": "휴가·전출 조회",
    "leave.approve": "휴가 승인/반려",
    "transfer.approve": "전출 승인/반려",
    "promotion.apply": "진급 신청",
    "promotion.review": "진급 검토/추천",
    "promotion.approve": "진급 최종 승인/반려",
    "roster.view": "인원 명부 조회",
    "member.edit": "인원 명부 수정",
    "member.position.edit": "보직·부대 변경",
    "points.view": "포인트 내역 조회",
    "points.grant": "포인트 지급/차감",
    "recommendation.create": "상벌 추천",
    "recommendation.view": "상벌 추천 조회",
    "recommendation.review": "상벌 심의(승인/반려)",
    "ban.manage": "제명(블랙리스트) 등록/해제",
    "notice.write": "공지 작성",
    "notice.manage": "공지 게시/삭제",
    "role.manage": "역할/권한 매핑",
    "audit.view": "감사 로그",
    "loginlog.view": "접속 기록",
    "users.view": "사용자 권한 관리",
    "settlement.view_all": "전체 결산 현황 조회",
}
PERMISSION_ORDER = list(PERMISSION_LABELS.keys())

TIER_PERMISSIONS: dict[str, set[str]] = {
    "member": {
        "enlistment.apply", "leave.apply", "promotion.apply",
    },
    "hr": {
        "enlistment.apply", "leave.apply", "promotion.apply",
        "roster.view", "member.edit", "points.view", "points.grant",
        "promotion.review", "settlement.view_all",
    },
    "company_cmd": {
        "enlistment.apply", "leave.apply", "promotion.apply",
        "roster.view", "enlistment.review", "leave.view", "leave.approve",
        "member.position.edit", "notice.write", "recommendation.create",
        "recommendation.view", "settlement.view_all",
    },
    "battalion_cmd": {
        "enlistment.apply", "leave.apply", "promotion.apply",
        "roster.view", "enlistment.review", "leave.view", "leave.approve", "transfer.approve",
        "member.position.edit", "promotion.approve",
        "recommendation.create", "recommendation.view", "recommendation.review",
        "ban.manage", "notice.write", "notice.manage", "settlement.view_all",
    },
    "admin": set(PERMISSION_LABELS.keys()),
}


def permissions_for(tier: str) -> list[str]:
    perms = TIER_PERMISSIONS.get(tier, TIER_PERMISSIONS["member"])
    return [p for p in PERMISSION_ORDER if p in perms]


def has_permission(tier: str, perm: str) -> bool:
    return perm in TIER_PERMISSIONS.get(tier, TIER_PERMISSIONS["member"])


def permission_matrix() -> list[dict]:
    """UI·문서용 권한 매트릭스."""
    rows = []
    for perm in PERMISSION_ORDER:
        rows.append({
            "permission": perm,
            "label": PERMISSION_LABELS[perm],
            "tiers": {t: (perm in TIER_PERMISSIONS[t]) for t in TIERS},
        })
    return rows


# ── 행정결산 일정 ────────────────────────────────────────────────────────
SETTLEMENT_TIME = time(22, 0)
SETTLEMENT_1ST_WEEKDAY = 3  # 목요일 22:00 — 1차(진급)
SETTLEMENT_2ND_WEEKDAY = 6  # 일요일 22:00 — 2차
WEEKDAY_KR = ["월", "화", "수", "목", "금", "토", "일"]


def now_utc() -> datetime:
    return datetime.now(timezone.utc)


def to_kst(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(KST)


def iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).isoformat(timespec="seconds")


def kst_day_bounds_utc(now: datetime | None = None) -> tuple[str, str]:
    """KST 하루 [00:00, 다음날 00:00) 의 UTC ISO 문자열."""
    now = now or now_utc()
    k = to_kst(now)
    start = k.replace(hour=0, minute=0, second=0, microsecond=0)
    end = start + timedelta(days=1)
    return iso(start), iso(end)


def kst_today(now: datetime | None = None) -> date:
    return to_kst(now or now_utc()).date()


def week_period(day: date) -> tuple[date, date]:
    """그 날이 속한 월요일~일요일 (KST 기준)."""
    monday = day - timedelta(days=day.weekday())
    return monday, monday + timedelta(days=6)


def period_id(dt: datetime | None = None) -> str:
    """기간 ID — KST 기준 월요일~일요일 주 (ISO 연도-주차)."""
    k = to_kst(dt or now_utc())
    iso_year, iso_week, _ = k.isocalendar()
    return f"{iso_year}-W{iso_week:02d}"


def rank_steps(from_rank: str, to_rank: str) -> int | None:
    """19계급 사다리에서의 단계 차. 사다리에 없으면 None."""
    if from_rank not in RANK_INDEX_OF or to_rank not in RANK_INDEX_OF:
        return None
    return RANK_INDEX_OF[to_rank] - RANK_INDEX_OF[from_rank]


def rank_payload() -> list[dict]:
    return [
        {
            "order": order,
            "name": name,
            "group": group,
            "level": level,
            "index": RANK_INDEX_OF[name],
        }
        for (order, name, group, level) in seed_data.RANKS
    ]


def _settlement_on(day: date, weekday: int, label: str, order: int) -> dict:
    dt = datetime.combine(day, SETTLEMENT_TIME, tzinfo=KST)
    return {
        "at": dt.isoformat(timespec="seconds"),
        "date": dt.strftime("%Y-%m-%d"),
        "weekday": WEEKDAY_KR[dt.weekday()],
        "time": "22:00",
        "label": label,
        "order": order,
        "is_first": order == 1,
    }


def upcoming_settlements(now: datetime | None = None, count: int = 4) -> list[dict]:
    """지금 이후의 행정결산 일정 (목 22:00 1차 진급 · 일 22:00 2차, KST)."""
    now = now or now_utc()
    k = to_kst(now)
    results: list[dict] = []
    day = k.date()
    while len(results) < count:
        for weekday, label, order in (
            (SETTLEMENT_1ST_WEEKDAY, "행정결산 1차(진급)", 1),
            (SETTLEMENT_2ND_WEEKDAY, "행정결산 2차", 2),
        ):
            if day.weekday() != weekday:
                continue
            dt = datetime.combine(day, SETTLEMENT_TIME, tzinfo=KST)
            if dt <= k:
                continue
            item = _settlement_on(day, weekday, label, order)
            delta = dt - k
            total_sec = int(delta.total_seconds())
            item["in_seconds"] = total_sec
            item["d_day"] = (dt.date() - k.date()).days
            results.append(item)
            if len(results) >= count:
                break
        day = day + timedelta(days=1)
    return sorted(results, key=lambda x: x["at"])[:count]


def settlement_status(now: datetime | None = None) -> dict:
    """이번 주(월~일) 1차·2차 결산의 상태와 다음 결산."""
    now = now or now_utc()
    k = to_kst(now)
    today = k.date()
    monday, sunday = week_period(today)
    first_dt = datetime.combine(monday + timedelta(days=SETTLEMENT_1ST_WEEKDAY), SETTLEMENT_TIME, tzinfo=KST)
    second_dt = datetime.combine(sunday, SETTLEMENT_TIME, tzinfo=KST)

    def _state(dt: datetime) -> str:
        return "passed" if k >= dt else "upcoming"

    if k < first_dt:
        phase, phase_label = "before_first", "1차 결산 전"
    elif k < second_dt:
        phase, phase_label = "after_first", "1차 완료 · 2차 대기"
    else:
        phase, phase_label = "after_second", "2차 완료 (이번 주 결산 종료)"

    upcoming = upcoming_settlements(now, 4)
    return {
        "now_kst": k.isoformat(timespec="seconds"),
        "period_id": period_id(now),
        "period_start": monday.isoformat(),
        "period_end": sunday.isoformat(),
        "phase": phase,
        "phase_label": phase_label,
        "settlements": [
            {**_settlement_on(first_dt.date(), SETTLEMENT_1ST_WEEKDAY, "행정결산 1차(진급)", 1), "state": _state(first_dt)},
            {**_settlement_on(second_dt.date(), SETTLEMENT_2ND_WEEKDAY, "행정결산 2차", 2), "state": _state(second_dt)},
        ],
        "next_settlement": upcoming[0] if upcoming else None,
        "upcoming": upcoming,
        "rules": {
            "daily_point_limit": DAILY_POINT_LIMIT,
            "promotion_max_steps_per_period": PROMOTION_MAX_STEPS_PER_PERIOD,
            "rank_ladder": RANK_LADDER,
            "rank_groups": [{"group": g, "en": e, "ranks": r} for (g, e, r) in seed_data.RANK_GROUPS],
            "settlement_1st": "매주 목요일 22:00 KST — 1차(진급)",
            "settlement_2nd": "매주 일요일 22:00 KST — 2차",
            "period_boundary": "월요일 00:00 KST ~ 일요일 24:00 KST",
        },
    }


def format_kst(iso_str: str | None) -> str | None:
    if not iso_str:
        return None
    try:
        dt = datetime.fromisoformat(iso_str)
    except ValueError:
        return iso_str
    return to_kst(dt).strftime("%Y-%m-%d %H:%M")
