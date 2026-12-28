"""인사행정 규칙 — 19계급 사다리, 5단계 RBAC 권한 매트릭스, 포인트 지급(일일 한도 없음),
기간당 2단계 진급, 행정결산 일정 (KST 기준)."""
from __future__ import annotations

from datetime import date, datetime, time, timedelta, timezone

from . import seed_data

KST = timezone(timedelta(hours=9))

# 이용약관·개인정보 처리방침 동의서 버전 (auth · db 공용)
CONSENT_VERSION = "2.1"

# /hq 대시보드 — 5단계 역할별로 렌더링할 탭(Tab) 목록.
# 권한 없는 탭은 HTML 자체에서 렌더링하지 않는다 (ZERO-LEAK UI).
#   member        : 내 정보 + 본인 신청(진급·휴가·전출) — 전입 신청은 Discord 로그인 직후 /register 에서 1회 제출
#   hr            : + 포인트 관리 · 인원 명부 · 진급 검토
#   company_cmd   : + 전입 심사 · 휴가 관리 · 소속 중대 보직 · 소속 부대 포인트 지급/차감(본인 중대 트리) · 중대 공지 · 상벌 추천
#   battalion_cmd : + 전출 승인 · 진급 최종 승인 · 중대장 임명/보직 · 제명 관리 · 소속 부대 포인트 지급/차감(본인 대대 트리) · 상벌 심의 · 공지 관리
#   admin         : 전체 (역할·권한 · 사용자 계정 · 감사 로그 · 접속 기록 포함)
# 'enlistments'(전입 심사) 탭은 승인 권한(enlistment.review)을 가진 티어(company_cmd·battalion_cmd·admin)에만 노출한다.
TIER_TABS: dict[str, list[str]] = {
    "member": ["myinfo", "promotions", "leaves"],
    "hr": ["myinfo", "promotions", "leaves", "points", "members"],
    "company_cmd": ["myinfo", "enlistments", "promotions", "leaves", "points", "members", "recommendations", "notices"],
    "battalion_cmd": ["myinfo", "enlistments", "promotions", "leaves", "points", "members", "recommendations", "bans", "notices"],
    "admin": ["overview", "myinfo", "settlement", "enlistments", "promotions", "leaves", "members",
              "points", "recommendations", "bans", "notices", "roles", "users", "audit", "loginlogs"],
}

# 탭별 기본 라벨 (역할에 따라 아래 TAB_LABEL_OVERRIDES 가 우선)
TAB_LABELS: dict[str, str] = {
    "overview": "개요",
    "myinfo": "내 정보",
    "settlement": "행정결산",
    "enlistments": "전입 심사",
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
# 탭별 서버 권한(capability) — 탭 렌더링 자체를 이 권한으로도 한 번 더 제한한다 (ZERO-LEAK).
TAB_PERMS: dict[str, str] = {
    "overview": "",
    "myinfo": "",
    "settlement": "settlement.view_all",
    "enlistments": "enlistment.review",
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


def tabs_for(tier: str, effective_tier: str | None = None) -> list[dict]:
    """해당 티어에 렌더링할 탭 목록 [{key, label, perm}] (서버 템플릿용).

    탭에 요구 권한(TAB_PERMS)이 있는데 해당 티어에 그 권한이 없으면 아예 내보내지 않는다.
    예) 전입 심사(enlistments)는 enlistment.review 권한이 있는 company_cmd·battalion_cmd·admin 전용.

    effective_tier 가 기본 tier 와 다르면(최고지휘부 직책 등) 두 티어의 권한·탭을 합집합으로 계산한다.
    """
    eff = effective_tier or tier
    tiers: list[str] = []
    for t in (eff, tier):
        if t and t not in tiers:
            tiers.append(t)
    perms: set[str] = set()
    for t in tiers:
        perms |= TIER_PERMISSIONS.get(t, TIER_PERMISSIONS["member"])
    out: list[dict] = []
    seen: set[str] = set()
    for t in tiers:
        keys = TIER_TABS.get(t, TIER_TABS["member"])
        overrides = TAB_LABEL_OVERRIDES.get(t, {})
        for key in keys:
            if key in seen:
                continue
            perm = TAB_PERMS.get(key, "")
            if perm and perm not in perms:
                continue
            seen.add(key)
            out.append({
                "key": key,
                "label": overrides.get(key, TAB_LABELS.get(key, key)),
                "perm": perm,
            })
    return out


# 일일 포인트 지급 한도 없음 (무제한). 1회 입력 안전 상한만 routes_hq.create_point 에서 검사한다.
DAILY_POINT_LIMIT = None
POINT_MAX_PER_GRANT = 100000  # 악의적/오타 방지용 1회 안전 상한

# ── 포인트 지급·조회 스코프 (소속 본부) ──────────────────────────────────
#   · admin · hr      : 전체 인원 대상
#   · company_cmd     : 본인 소속 부대(중대) 및 하위 부대 트리 인원만
#   · battalion_cmd   : 본인 소속 부대(대대) 및 하위 부대 트리 인원만
#     (단, 소속 부대가 지휘부(command — 사단 본부·군사경찰단 본부·군수부대 본부)이면
#      상위 편성(사단·군사경찰단·군수부대) 전체를 지휘 범위로 본다 — 예: 군사경찰단장 → 군사경찰단 전체)
#   · 그 외(단원 등)     : 대상 없음
POINT_FULL_SCOPE_TIERS = ("admin", "hr")
POINT_SCOPED_TIERS = ("company_cmd", "battalion_cmd")
POINT_COMMAND_HQ_PARENT_KINDS = ("division", "corps", "logistics")


def point_scope_mode(effective_tier: str | None) -> str:
    """포인트 권한 스코프 모드 — 'all'(전체) · 'unit'(소속 부대 트리) · 'none'(대상 없음)."""
    if effective_tier in POINT_FULL_SCOPE_TIERS:
        return "all"
    if effective_tier in POINT_SCOPED_TIERS:
        return "unit"
    return "none"


def point_scope_root(
    unit_id: int,
    unit_kind: str | None,
    parent_id: int | None,
    parent_kind: str | None,
    effective_tier: str | None,
) -> int:
    """포인트 지급·조회 스코프의 기준 부대 id — 이 부대의 subtree 전체가 스코프가 된다.

    battalion_cmd 이면서 소속 부대가 지휘부(command)이고 상위 편성이 사단·군사경찰단·군수부대이면
    상위 편성 전체를 지휘 범위로 본다. 그 밖에는 본인 소속 부대 그대로다.
    """
    if (
        effective_tier == "battalion_cmd"
        and unit_kind == "command"
        and parent_id is not None
        and parent_kind in POINT_COMMAND_HQ_PARENT_KINDS
    ):
        return int(parent_id)
    return int(unit_id)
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
    "member": "본인 정보 조회 · 휴가·전출 신청 · 진급 신청 (가입·전입 신청은 Discord 로그인 직후 전입 신청 페이지에서)",
    "hr": "포인트 지급/차감(일일 한도 없음) · 포인트 내역 · 인원 명부 수정 · 진급 검토/추천",
    "company_cmd": "소속 중대 전입 승인/반려 · 휴가 승인/반려 · 소속 중대원 보직 변경 · 소속 중대(산하 포함) 포인트 지급/차감 · 중대 공지 작성 · 상벌 추천",
    "battalion_cmd": "중대장 권한 전체 + 소속 대대 전입 승인/반려 · 전출 승인/반려 · 진급 최종 승인/반려 · 중대장 임명/보직 변경 · 소속 대대(산하 포함) 포인트 지급/차감 · 제명 등록/해제",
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
        "points.view", "points.grant",  # 소속 부대(중대) 트리 인원에 한정 — routes_hq._point_scope_unit_ids
        "member.position.edit", "notice.write", "recommendation.create",
        "recommendation.view", "settlement.view_all",
    },
    "battalion_cmd": {
        "enlistment.apply", "leave.apply", "promotion.apply",
        "roster.view", "enlistment.review", "leave.view", "leave.approve", "transfer.approve",
        "points.view", "points.grant",  # 소속 부대(대대) 트리 인원에 한정 — routes_hq._point_scope_unit_ids
        "member.position.edit", "promotion.approve",
        "recommendation.create", "recommendation.view", "recommendation.review",
        "ban.manage", "notice.write", "notice.manage", "settlement.view_all",
    },
    "admin": set(PERMISSION_LABELS.keys()),
}


def permissions_for(tier: str) -> list[str]:
    perms = TIER_PERMISSIONS.get(tier, TIER_PERMISSIONS["member"])
    return [p for p in PERMISSION_ORDER if p in perms]


def permissions_for_effective(tier: str, effective_tier: str | None = None) -> list[str]:
    """기본 tier + 실효 effective_tier 의 권한 합집합 (최고지휘부 직책 자동 권한 포함)."""
    perms: set[str] = set()
    for t in (tier, effective_tier or tier):
        perms |= TIER_PERMISSIONS.get(t, TIER_PERMISSIONS["member"])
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


# ── 전입 승인 권한 (소속본부 · 계급 체계별 승인권자) ──────────────────────
# 최고지휘부(hq) 직책 공식 표기 — 국방부·대통령실 계통은 정식 명칭으로 판정한다.
HQ_POSITION_NAMES = {"참모차장", "참모총장", "국방부 차관", "국방부 장관", "국무총리", "국군통수권자"}
# 육군본부(hq scope) 직책 — 최고지휘부 6종 외에 육군 주임원사도 같은 총괄(admin) 규칙을 따른다.
ARMY_HQ_POSITION_NAMES = {"육군 주임원사"}
# DB 동기화 전 데이터(짧은 표기) 하위 호환
HQ_POSITION_ALIASES = {"총장", "차관", "장관", "총리", "국통"}
LOGISTICS_POSITION_NAMES = {"군수"}

# 단장/사단장급 — 사단·군사경찰단 최상위 지휘부 판정 직책
TOP_COMMANDER_POSITION_NAMES = {"군사경찰단장", "부단장", "사단장", "부사단장", "참모장"}
# 대대 본부 판정 직책
BATTALION_COMMANDER_POSITION_NAMES = {"대대장", "부대대장"}
# 중대 본부 판정 직책
COMPANY_COMMANDER_POSITION_NAMES = {"중대장", "부중대장"}


def enlistment_approver_rule(
    unit_kind: str | None,
    top_kind: str | None,
    pos_scope: str | None,
    pos_name: str | None = None,
    *,
    top_name: str | None = None,
    battalion_name: str | None = None,
    company_name: str | None = None,
) -> dict:
    """전입 신청 1건의 승인권자 판정 규칙.

    반환 키
      · scope      : "admin" | "top" | "battalion" | "company"
      · label      : 승인권자 표시 라벨 (예: "총괄(군수)", "군사경찰단장 / 총괄", "제1대대 본부")
      · reason     : 권한 부족 시 반환할 한국어 사유
      · admin_only : 총괄(admin)만 승인 가능한지 여부

    규칙
      1) 군수 직책(logistics) 또는 군수부대(logistics) 전체 → 총괄(admin)만
      2) 육군본부(headquarters) 또는 최고지휘부·육군본부 직책(hq — 육군 주임원사 포함) → 총괄(admin)만
      3) 사단·군사경찰단 직할(division/corps/command/staff/detachment) → 단장·사단장급 또는 총괄(admin)
      4) 대대(battalion) → 해당 대대장(또는 상위 단장/총괄)
      5) 중대(company) → 해당 중대장/중대본부(또는 상위 대대장/단장/총괄)
    """
    if top_kind == "logistics" or pos_scope == "logistics" or pos_name in LOGISTICS_POSITION_NAMES:
        label = "총괄(군수)"
        return {
            "scope": "admin",
            "label": label,
            "reason": f"이 전입 신청은 {label}만 승인·반려할 수 있습니다.",
            "admin_only": True,
        }
    if (
        top_kind == "headquarters"
        or pos_scope == "hq"
        or pos_name in HQ_POSITION_NAMES
        or pos_name in HQ_POSITION_ALIASES
        or pos_name in ARMY_HQ_POSITION_NAMES
    ):
        label = "총괄(육군본부)"
        return {
            "scope": "admin",
            "label": label,
            "reason": f"이 전입 신청은 {label}만 승인·반려할 수 있습니다.",
            "admin_only": True,
        }
    if unit_kind == "company":
        base = " ".join(x for x in (top_name, battalion_name, company_name) if x) or "중대"
        label = f"{base} 본부"
        return {
            "scope": "company",
            "label": label,
            "reason": f"이 전입 신청은 {label} 이상만 승인·반려할 수 있습니다.",
            "admin_only": False,
        }
    if unit_kind == "battalion":
        base = " ".join(x for x in (top_name, battalion_name) if x) or "대대"
        label = f"{base} 본부"
        return {
            "scope": "battalion",
            "label": label,
            "reason": f"이 전입 신청은 {label} 이상만 승인·반려할 수 있습니다.",
            "admin_only": False,
        }
    if unit_kind in ("division", "corps", "command", "staff", "detachment"):
        commander = f"{top_name}장" if top_name else "단장"
        label = f"{commander} / 총괄"
        return {
            "scope": "top",
            "label": label,
            "reason": f"이 전입 신청은 {label}만 승인·반려할 수 있습니다.",
            "admin_only": False,
        }
    # 알 수 없는 부대 종류 — 안전하게 총괄만
    return {
        "scope": "admin",
        "label": "총괄",
        "reason": "이 전입 신청은 총괄만 승인·반려할 수 있습니다.",
        "admin_only": True,
    }


# 티어 서열 — effective_tier 계산용
TIER_RANK = {"member": 0, "hr": 1, "company_cmd": 2, "battalion_cmd": 3, "admin": 4}
# 최고지휘부(hq) 직책 자동 실효 티어 — 군수와 동일하게 총괄(admin) 전체 권한
HQ_AUTO_MIN_TIER = "admin"

# ── 전체 30종 보직 → 최소 실효 티어 매핑 ────────────────────────────────
# DB users.tier 가 낮아도(예: member) 명부 보직에 따라 최소 이 티어의 권한을 자동 부여한다.
#   · effective_tier(tier, scope, name) = max(DB tier, 이 매핑의 최소 티어)  (DB tier == 'admin' 은 항상 'admin')
#   · DB tier 가 더 높으면 DB tier 유지 · 보직이 바뀌면 자동 해제(DB users.tier 컬럼은 변경하지 않음)
#   · admin         : 군수(logistics scope 포함) · 최고지휘부 6종(정식 명칭 + 별칭) · 육군 주임원사(hq)
#   · battalion_cmd : 사단장·부사단장·참모장·주임원사·군사경찰단장·부단장·특수임무대장·대대장·부대대장·대대 주임원사
#   · company_cmd   : 중대장·부중대장·행보관
#   · hr            : 인사과장·인사담당관
#   · member        : 교관·수사관·특수임무요원·군사경찰·일반병·작전장교·무직책
POSITION_MIN_TIER: dict[str, str] = {
    # admin — 최고지휘부(hq) 직책 6종 + 하위 호환 별칭 + 군수 + 육군 주임원사(육군본부 hq · 군수와 동일 권한)
    **{n: "admin" for n in HQ_POSITION_NAMES},
    **{n: "admin" for n in HQ_POSITION_ALIASES},
    **{n: "admin" for n in LOGISTICS_POSITION_NAMES},
    "육군 주임원사": "admin",
    # battalion_cmd — 공지 작성·게시·삭제 · 진급 최종 승인 · 휴가/전출 승인 · 전입 심사 · 보직 변경 · 상벌 심의 · 제명 관리 · 인원 명부
    "사단장": "battalion_cmd",
    "부사단장": "battalion_cmd",
    "참모장": "battalion_cmd",
    "주임원사": "battalion_cmd",
    "군사경찰단장": "battalion_cmd",
    "부단장": "battalion_cmd",
    "특수임무대장": "battalion_cmd",
    "대대장": "battalion_cmd",
    "부대대장": "battalion_cmd",
    "대대 주임원사": "battalion_cmd",
    # company_cmd — 중대 공지 작성 · 전입 심사 · 휴가 승인 · 소속 중대 보직 · 상벌 추천 · 인원 명부
    "중대장": "company_cmd",
    "부중대장": "company_cmd",
    "행보관": "company_cmd",
    # hr — 포인트 지급/차감 · 인원 명부 수정 · 진급 검토/추천
    "인사과장": "hr",
    "인사담당관": "hr",
    # member — 지휘·인사 권한이 없는 병과·참모·요원·병사·무직책
    "교관": "member",
    "수사관": "member",
    "특수임무요원": "member",
    "군사경찰": "member",
    "일반병": "member",
    "작전장교": "member",
    "무직책": "member",
}


def is_hq_position(position_name: str | None = None, position_scope: str | None = None) -> bool:
    """최고지휘부·육군본부(hq) 직책 여부 — 참모차장·참모총장·국방부 차관·국방부 장관·국무총리·국군통수권자·육군 주임원사(scope=hq)."""
    return (
        position_scope == "hq"
        or position_name in HQ_POSITION_NAMES
        or position_name in HQ_POSITION_ALIASES
        or position_name in ARMY_HQ_POSITION_NAMES
    )


def is_logistics_position(position_scope: str | None = None, position_name: str | None = None) -> bool:
    """군수 직책 여부 — scope == 'logistics' 또는 직책명 '군수'."""
    return position_scope == "logistics" or position_name in LOGISTICS_POSITION_NAMES


def position_min_tier(position_scope: str | None = None, position_name: str | None = None) -> str:
    """보직(명부 직책)에 따른 최소 실효 티어 — 매핑에 없으면 'member'."""
    if is_logistics_position(position_scope, position_name) or is_hq_position(position_name, position_scope):
        return "admin"
    if position_name and position_name in POSITION_MIN_TIER:
        return POSITION_MIN_TIER[position_name]
    return "member"


def effective_tier(tier: str, position_scope: str | None = None, position_name: str | None = None) -> str:
    """DB users.tier + 연결 명부 보직 → 실효 티어 (권한·탭 계산용 · DB 컬럼은 변경하지 않음).

    항상 max(DB users.tier, POSITION_MIN_TIER[보직]) 을 반환한다 (DB tier == 'admin' 은 항상 'admin').
    · 군수 직책(logistics scope 또는 직책명 '군수')은 users.tier 가 무엇이든 admin 과 동일한
      실효 권한(effective_tier = 'admin', 전체 15개 탭 · 전체 PERMISSION_LABELS)을 부여한다.
      보직이 바뀌면 자동 해제.
    · 최고지휘부(hq) 직책(참모차장·참모총장·국방부 차관·국방부 장관·국무총리·국군통수권자)과
      육군본부 육군 주임원사(scope=hq)도 군수와 동일하게 effective_tier = 'admin' (전체 15개 탭 · 전체 25개 권한)을 부여한다.
      보직이 바뀌면 자동 해제(DB users.tier 가 admin 이 아닌 한).
    · 지휘부 보직(대대장·부대대장·사단장·군사경찰단장 등)은 battalion_cmd, 중대장·부중대장·행보관은
      company_cmd, 인사과장·인사담당관은 hr 최소 권한을 자동 부여한다. DB tier 가 더 높으면 DB tier 유지.
    """
    if tier == "admin":
        return tier
    if is_logistics_position(position_scope, position_name):
        return "admin"
    if is_hq_position(position_name, position_scope):
        return "admin"
    min_tier = position_min_tier(position_scope, position_name)
    if TIER_RANK.get(min_tier, 0) > TIER_RANK.get(tier, 0):
        return min_tier
    return tier


def can_approve_enlistment(rule_scope: str, approver: dict) -> bool:
    """판정 규칙(scope)과 승인자 컨텍스트로 해당 전입 신청의 승인·반려 가능 여부.

    approver 컨텍스트
      · is_admin             : tier == 'admin' 또는 effective_tier == 'admin' (군수 직책 포함)
      · effective_tier       : 승인자 실효 티어 (선택 · 'admin' 이면 총괄과 동일)
      · tier                 : 승인자 계정 티어
      · position_name        : 승인자 명부 보직명 (없으면 None)
      · in_target_top        : 승인자 소속 부대가 신청 부대의 최상위 부대 산하인지
      · in_target_battalion  : 승인자 소속 부대가 신청 대대(산하 포함)인지
      · in_target_company    : 승인자 소속 부대가 신청 중대인지

    군수 직책(position_name == '군수')은 effective_tier 와 무관하게 총괄(admin)과 동일하게 판정한다.
    """
    if approver.get("is_admin") or approver.get("effective_tier") == "admin":
        return True
    if is_logistics_position(None, approver.get("position_name")):
        return True
    if rule_scope == "admin":
        return False
    if not approver.get("in_target_top"):
        return False
    position_name = approver.get("position_name")
    # raw tier 가 아니라 실효 티어(effective_tier) 기준으로 판정한다 — 보직으로 승격된 대대장·중대장도 일관되게 처리.
    tier = approver.get("effective_tier") or approver.get("tier")
    is_top_cmd = position_name in TOP_COMMANDER_POSITION_NAMES
    in_battalion = bool(approver.get("in_target_battalion"))
    in_company = bool(approver.get("in_target_company"))
    is_battalion_cmd = in_battalion and (
        position_name in BATTALION_COMMANDER_POSITION_NAMES or tier == "battalion_cmd"
    )
    if rule_scope == "top":
        return is_top_cmd
    if rule_scope == "battalion":
        return is_top_cmd or is_battalion_cmd
    if rule_scope == "company":
        is_company_cmd = in_company and (
            position_name in COMPANY_COMMANDER_POSITION_NAMES or tier == "company_cmd"
        )
        return is_top_cmd or is_battalion_cmd or is_company_cmd
    return False
