"""대한민국 육군 인사행정체계 v2 — 시드 데이터.

· 브랜드: 대한민국 육군 인사행정체계 (제3보병사단 · 군사경찰단 = 독립 최상위 부대)
· 계급: 대한민국 육군 공식 19단계 (이병 ~ 대장)
· 보직: 육군 공식 보직 21종 + 군수부대·육군본부 직책 9종(군수 · 육군 주임원사 · 참모차장 · 참모총장 · 국방부 차관 · 국방부 장관 · 국무총리 · 국군통수권자 · 무직책) = 30종 (소대 단계 제외)
· 편제: 육군본부 · 제3보병사단 → (사단 본부 · 제1대대 · 제2대대 → 중대)
        군사경찰단 → (본부 · 인사과 · 특수임무대 · 제1대대 · 제2대대 → 중대)
        군수부대 → (본부 · 제1대대 → 1중대 · 2중대)
· 인원: 초기 시드는 총관리자 玄雪 1명뿐 — 나머지는 Discord 로그인 후 계층형 전입 신청 → 승인으로 편입.
"""
from __future__ import annotations

# 시드/편제 버전 — 값이 바뀌면 init_db 가 시드 갱신을 수행한다.
SEED_VERSION = "2026-12-28.5"

BRAND = {
    "name": "대한민국 육군 인사행정체계",
    "short_name": "육군 인사행정체계",
    "name_en": "Republic of Korea Army · Integrated HR System",
    "abbr": "ROKA HR",
    "slogan": "강한 육군 · 신뢰받는 군사경찰",
    "established": "Est. 2026년 12월",
    "measured_at": "2026-12-27 KST",
    "status_note": "제3보병사단 · 군사경찰단 편제 기준",
    "disclaimer": "이 사이트는 Roblox 커뮤니티 군사 RP를 위한 비공식 인사행정 도구이며, 실제 대한민국 국방부·육군과 무관합니다.",
    "main_unit": "제3보병사단 · 군사경찰단",
}

# ── 대한민국 육군 공식 계급 19단계 (이병 ~ 대장) ─────────────────────────
# (계급, 계급군, 계급군 영문, 계급군 내 서열 1..n)
RANK_GROUPS = [
    ("병", "Enlisted", ["이병", "일병", "상병", "병장"]),
    ("부사관", "NCO", ["하사", "중사", "상사", "원사"]),
    ("준사관", "Warrant Officer", ["준위"]),
    ("위관", "Company Grade Officer", ["소위", "중위", "대위"]),
    ("영관", "Field Grade Officer", ["소령", "중령", "대령"]),
    ("장성", "General Officer", ["준장", "소장", "중장", "대장"]),
]

RANKS = []  # [(순번 1..19, 계급명, 계급군, 계급군 내 서열)]
for gi, (group, group_en, names) in enumerate(RANK_GROUPS, start=1):
    for li, name in enumerate(names, start=1):
        RANKS.append((len(RANKS) + 1, name, group, li))

RANK_LADDER = [r[1] for r in RANKS]

# ── 대한민국 육군 공식 보직 21종 + 직책 8종 (소대 단계 제외) ───────────────
# (id, 보직명, 분류, 적용 범위, 계급 참고, 정렬, 설명)
# scope: division(사단) · corps(군사경찰단) · logistics(군수부대) · hq(육군본부 최고지휘부) ·
#        staff(참모부) · battalion(대대) · company(중대) · detachment(특수임무대) ·
#        any(무직책 — 모든 부대 공통)
POSITIONS = [
    (1, "사단장", "지휘", "division", "소장 ~ 대장", 1, "제3보병사단장 — 사단 지휘"),
    (2, "부사단장", "지휘", "division", "준장 ~ 소장", 2, "사단장 보좌 · 사단장 부재 시 지휘"),
    (3, "참모장", "참모", "division", "대령", 3, "사단 참모부 총괄"),
    (4, "주임원사", "지휘", "division", "원사", 4, "사단 주임원사 — 부사관 총괄"),
    (5, "군사경찰단장", "지휘", "corps", "대령", 5, "군사경찰단장 — 군사경찰단 지휘"),
    (6, "부단장", "지휘", "corps", "중령 ~ 대령", 6, "군사경찰단장 보좌"),
    (7, "대대장", "지휘", "battalion", "중령", 7, "대대 지휘"),
    (8, "부대대장", "지휘", "battalion", "소령 ~ 중령", 8, "대대장 보좌"),
    (9, "중대장", "지휘", "company", "대위", 9, "중대 지휘"),
    (10, "부중대장", "지휘", "company", "중위 ~ 대위", 10, "중대장 보좌"),
    (11, "행보관", "지휘", "company", "상사 ~ 원사", 11, "중대 행정·보급·부사관 관리"),
    (14, "인사과장", "참모", "staff", "소령 ~ 중령", 12, "인사과 총괄 — 포인트·명부·진급 심사"),
    (15, "인사담당관", "참모", "staff", "대위 ~ 소령", 13, "포인트 지급·인원 명부 관리"),
    (16, "교관", "병과", "battalion", "중사 ~ 대위", 14, "교육·훈련 담당"),
    (17, "수사관", "병과", "battalion", "하사 ~ 준위", 15, "군사경찰 수사 담당"),
    (18, "특수임무대장", "지휘", "detachment", "소령 ~ 중령", 16, "특수임무대 지휘"),
    (19, "특수임무요원", "병과", "detachment", "하사 ~ 대위", 17, "특수임무 수행"),
    (20, "군사경찰", "병과", "company", "이병 ~ 원사", 18, "군사경찰(헌병) — 작전·경비·단속"),
    (21, "일반병", "병과", "company", "이병 ~ 병장", 19, "일반 병사"),
    (22, "대대 주임원사", "지휘", "battalion", "원사", 20, "대대 주임원사 — 대대 부사관 총괄"),
    (24, "작전장교", "참모", "battalion", "대위 ~ 소령", 21, "대대 작전·훈련 담당"),
    # ── 추가 직책 9종 (2026-12-28) ──
    (25, "군수", "병과", "logistics", "소위 ~ 대령", 22, "군수 — 보급·수송·정비 등 군수 지원 담당"),
    (26, "참모차장", "참모", "hq", "대장", 23, "참모차장 — 최고 지휘부 참모차장"),
    (27, "참모총장", "지휘", "hq", "대장", 24, "참모총장 — 육군참모총장"),
    (28, "국방부 차관", "지휘", "hq", "대장", 25, "국방부 차관"),
    (29, "국방부 장관", "지휘", "hq", "대장", 26, "국방부 장관"),
    (30, "국무총리", "지휘", "hq", "대장", 27, "국무총리"),
    (31, "국군통수권자", "지휘", "hq", "대장", 28, "국군통수권자"),
    (33, "육군 주임원사", "지휘", "hq", "원사", 29, "육군 주임원사 — 육군본부 부사관 총괄 (군수·최고지휘부와 동일한 총괄 권한)"),
    (32, "무직책", "기타", "any", "이병 ~ 대장", 30, "무직책 — 보직 없이 대기 (전 부대 선택·배치 가능)"),
]

POSITION_SCOPE_LABELS = {
    "division": "사단",
    "corps": "군사경찰단",
    "logistics": "군수부대",
    "hq": "육군본부 · 최고지휘부",
    "staff": "참모부(인사과)",
    "battalion": "대대",
    "detachment": "특수임무대",
    "company": "중대",
    "any": "전 부대 공통",
}

# 지휘부(공개 조직도 상단) 보직 ID
COMMAND_POSITION_IDS = [1, 2, 3, 4, 5, 6]

# 중대장(company_cmd)이 배정할 수 있는 보직 범위 (무직책 'any' 포함)
COMPANY_SCOPE_POSITIONS = ("company", "any")
# 대대장(battalion_cmd)이 배정할 수 있는 보직 범위
BATTALION_SCOPE_POSITIONS = ("battalion", "company", "staff", "detachment")
# 중대장이 변경할 수 있는 소속 부대 종류 (중대)
COMPANY_SCOPE_UNIT_KINDS = ("company",)

# ── 편제 (units) ─────────────────────────────────────────────────────────
# 제3보병사단과 군사경찰단은 대한민국 육군(루트) 산하의 독립 최상위 부대다.
# 소대(platoon) 단계는 두지 않는다: 부대 → 대대 → 중대.
# (id, slug, 이름, 영문, parent_id, kind, 정렬, 소개)
UNITS = [
    (1, "army", "대한민국 육군", "Republic of Korea Army", None, "root", 0,
     "대한민국 육군 공식 인사행정 편제"),
    (2, "army_hq", "육군본부", "Army Headquarters", 1, "headquarters", 1,
     "육군의 최상급 지휘부 — 육군 주임원사 · 참모차장 · 참모총장 · 국방부 차관 · 국방부 장관 · 국무총리 · 국군통수권자"),
    # ── 제3보병사단 (독립 최상위 부대) ──
    (3, "3div", "제3보병사단", "3rd Infantry Division", 1, "division", 2,
     "제3보병사단 — 사단장 · 부사단장 · 참모장 · 주임원사 · 제1대대 · 제2대대"),
    (4, "3div_hq", "제3보병사단 본부", "3rd Division Headquarters", 3, "command", 3,
     "사단장 · 부사단장 · 참모장 · 사단 주임원사"),
    (23, "3div_1bn", "제1대대", "3rd Division, 1st Battalion", 3, "battalion", 4,
     "대대장 · 부대대장 · 대대 주임원사 · 작전장교 · 교관"),
    (24, "3div_1bn_1co", "1중대", "1st Battalion, 1st Company", 23, "company", 5,
     "중대장 · 부중대장 · 행보관 · 일반병"),
    (25, "3div_1bn_2co", "2중대", "1st Battalion, 2nd Company", 23, "company", 6,
     "중대장 · 부중대장 · 행보관 · 일반병"),
    (26, "3div_2bn", "제2대대", "3rd Division, 2nd Battalion", 3, "battalion", 7,
     "대대장 · 부대대장 · 대대 주임원사 · 작전장교 · 교관"),
    (27, "3div_2bn_3co", "3중대", "2nd Battalion, 3rd Company", 26, "company", 8,
     "중대장 · 부중대장 · 행보관 · 일반병"),
    (28, "3div_2bn_4co", "4중대", "2nd Battalion, 4th Company", 26, "company", 9,
     "중대장 · 부중대장 · 행보관 · 일반병"),
    # ── 군사경찰단 (독립 최상위 부대) ──
    (5, "mp", "군사경찰단", "Military Police Group", 1, "corps", 10,
     "군사경찰단 — 군사경찰단장 · 부단장 · 본부 · 인사과 · 특수임무대 · 제1대대 · 제2대대"),
    (6, "mp_hq", "군사경찰단 본부", "MP Group Headquarters", 5, "command", 11,
     "군사경찰단장 · 부단장"),
    (7, "mp_hr", "인사과", "HR Section", 5, "staff", 12,
     "인사과장 · 인사담당관 — 포인트 지급 · 인원 명부 · 진급 심사"),
    (8, "mp_smu", "특수임무대", "Special Mission Unit", 5, "detachment", 13,
     "특수임무대장 · 특수임무요원"),
    (9, "mp_1bn", "제1대대", "1st Battalion", 5, "battalion", 14,
     "대대장 · 부대대장 · 대대 주임원사 · 수사관 · 교관"),
    (10, "mp_1bn_1co", "1중대", "1st Battalion, 1st Company", 9, "company", 15,
     "중대장 · 부중대장 · 행보관 · 군사경찰"),
    (13, "mp_1bn_2co", "2중대", "1st Battalion, 2nd Company", 9, "company", 16,
     "중대장 · 부중대장 · 행보관 · 군사경찰"),
    (16, "mp_2bn", "제2대대", "2nd Battalion", 5, "battalion", 17,
     "대대장 · 부대대장 · 대대 주임원사 · 수사관 · 교관"),
    (17, "mp_2bn_3co", "3중대", "2nd Battalion, 3rd Company", 16, "company", 18,
     "중대장 · 부중대장 · 행보관 · 군사경찰"),
    (20, "mp_2bn_4co", "4중대", "2nd Battalion, 4th Company", 16, "company", 19,
     "중대장 · 부중대장 · 행보관 · 군사경찰"),
    # ── 군수부대 (독립 최상위 부대) ──
    (29, "logistics", "군수부대", "Logistics Command", 1, "logistics", 20,
     "군수부대 — 군수부대 본부 · 제1대대(1중대 · 2중대)"),
    (30, "logistics_hq", "군수부대 본부", "Logistics Command Headquarters", 29, "command", 21,
     "군수 · 육군 주임원사 · 참모차장 · 참모총장 · 국방부 차관 · 국방부 장관 · 국무총리 · 국군통수권자"),
    (31, "logistics_1bn", "제1대대", "Logistics Command, 1st Battalion", 29, "battalion", 22,
     "대대장 · 부대대장 · 대대 주임원사 · 작전장교 · 교관 · 군수"),
    (32, "logistics_1bn_1co", "1중대", "1st Battalion, 1st Company", 31, "company", 23,
     "중대장 · 부중대장 · 행보관 · 군수 · 일반병 · 무직책"),
    (33, "logistics_1bn_2co", "2중대", "1st Battalion, 2nd Company", 31, "company", 24,
     "중대장 · 부중대장 · 행보관 · 군수 · 일반병 · 무직책"),
]

UNIT_KIND_LABELS = {
    "root": "육군",
    "headquarters": "육군본부",
    "division": "사단",
    "command": "지휘부",
    "corps": "군사경찰단",
    "logistics": "군수부대",
    "staff": "참모부",
    "detachment": "특수임무대",
    "battalion": "대대",
    "company": "중대",
}

# 신청 가능한 최상위 부대(보직군) 종류 — 대한민국 육군 직계 자식
# (육군본부=최고지휘부, 군수부대 포함)
SELECTABLE_TOP_KINDS = ("division", "corps", "logistics", "headquarters")
# 대대 단계로 취급하는 부대 종류 (대대·본부·참모부·특수임무대)
BATTALION_STEP_KINDS = ("battalion", "command", "staff", "detachment")

# ── 구 편제 → 신 편제 idempotent 마이그레이션 상수 ───────────────────────
# 구 시드의 소대(platoon) 부대 id → 소속 중대 id 로 흡수 후 삭제한다.
LEGACY_PLATOON_UNIT_PARENTS = {
    11: 10, 12: 10, 14: 13, 15: 13, 18: 17, 19: 17, 21: 20, 22: 20,
}
# 구 시드의 소대급 보직 id (소대장·분대장·부소대장) → 삭제
LEGACY_PLATOON_POSITION_IDS = (12, 13, 23)
# 삭제되는 보직을 쓰던 인원/신청의 대체 보직 (일반병)
FALLBACK_POSITION_ID = 21


def unit_position_scope(unit_kind: str, parent_kind: str | None = None) -> str | None:
    """부대 종류에 대응하는 배치 보직 scope.

    command(본부)는 상위 부대의 종류(사단 division / 군사경찰단 corps / 군수부대 logistics)를 따른다.
    육군본부(headquarters)는 최고지휘부 scope 'hq'.
    """
    if unit_kind in ("battalion", "company", "staff", "detachment"):
        return unit_kind
    if unit_kind == "command":
        if parent_kind in ("division", "corps", "logistics"):
            return parent_kind
        if parent_kind == "headquarters":
            return "hq"
        return None
    if unit_kind in ("division", "corps", "logistics"):
        return unit_kind
    if unit_kind == "headquarters":
        return "hq"
    return None


def allowed_position_scopes(scope: str | None, top_kind: str | None = None) -> set[str]:
    """부대 단계(scope)와 최상위 부대 종류로 그 부대에서 선택·신청·배치 가능한 보직 scope 집합.

    · any(무직책): 어느 부대에서든 선택 가능
    · logistics(군수): 군수부대 및 사단·군사경찰단 산하 모든 부대
    · hq(육군 주임원사·참모차장·참모총장·국방부 차관·국방부 장관·국무총리·국군통수권자): 육군본부 및 군수부대
    """
    scopes: set[str] = {"any"}
    if scope:
        scopes.add(scope)
    if scope == "logistics" or top_kind in ("division", "corps", "logistics"):
        scopes.add("logistics")
    if scope == "hq" or top_kind in ("headquarters", "logistics"):
        scopes.add("hq")
    return scopes


# ── 초기 시드 구성원 1명 — 총관리자 玄雪 (새루님) ──────────────────────
# 나머지 인원은 모두 Discord 로그인 → 전입 신청 → 승인으로 생성됩니다.
# (id, 표시명, 서버 표시명, 서버 태그, 디스코드 핸들, 인증 게시 닉네임, 인증 증거,
#  전입 시각, 계급, 보직 id, 소속 부대 id, 비고)
MEMBERS = [
    (1, "玄雪 (j.fxz)", "[중령] ggcro101", "明家", "j.fxz", None, None, "2026-12-27 16:23",
     "중령", 5, 6, "서버 Owner · 군사경찰단장(중령) · 총관리자 · Roblox ggcro101"),
]

# 신규 회원가입 기본 보직명
DEFAULT_ENLIST_POSITION = "일반병"
DEFAULT_ENLIST_RANK = "이병"

# ── 시드 공지 2건 ────────────────────────────────────────────────────────
NOTICES = [
    {
        "title": "대한민국 육군 인사행정체계(제3보병사단 · 군사경찰단) 운영 개시",
        "category": "육군 본부",
        "author": "육군 인사행정본부",
        "pinned": 1,
        "published": 1,
        "created_at": "2026-12-27T16:23:00+09:00",
        "body": (
            "2026년 12월 27일, 대한민국 육군 통합 인사행정체계가 제3보병사단과 군사경찰단의 "
            "독립 편제를 기준으로 운영을 개시합니다.\n\n"
            "· 공식 계급: 이병 ~ 대장 (19단계)\n"
            "· 공식 보직: 사단장 · 부사단장 · 참모장 · 주임원사 · 군사경찰단장 · 부단장 · 대대장 · 부대대장 · "
            "대대 주임원사 · 중대장 · 부중대장 · 행보관 · 인사과장 · 인사담당관 · 교관 · 수사관 · 작전장교 · "
            "특수임무대장 · 특수임무요원 · 군사경찰 · 일반병 · 군수 · 육군 주임원사 · 참모차장 · 참모총장 · 국방부 차관 · 국방부 장관 · 국무총리 · 국군통수권자 · 무직책 (30종 · 소대 단계 없음)\n"
            "· 편제: 대한민국 육군 → 육군본부 / 제3보병사단(사단 본부 · 제1대대 · 제2대대 → 중대) / "
            "군사경찰단(본부 · 인사과 · 특수임무대 · 제1대대 · 제2대대 → 중대) / "
            "군수부대(본부 · 제1대대 → 1중대 · 2중대)\n"
            "· 권한: 단원(member) · 인사과(hr) · 중대장(company_cmd) · 대대장(battalion_cmd) · 총관리자(admin) "
            "5단계로 서버에서 강제 검증\n\n"
            "모든 가입·로그인은 Discord OAuth2로 진행됩니다. Discord로 로그인한 뒤 "
            "부대(보직군) → 대대 → 중대 → 배치 보직 → 배치 계급 순서로 전입을 신청하면, "
            "소속 본부 승인권자의 승인으로 명부에 정식 편입되고 봇 개인 DM 알림을 받습니다."
        ),
    },
    {
        "title": "포인트·진급·행정결산 운영 규칙 안내",
        "category": "군사경찰단",
        "author": "육군 인사행정본부",
        "pinned": 0,
        "published": 1,
        "created_at": "2026-12-27T22:00:00+09:00",
        "body": (
            "인사행정체계 운영 규칙을 안내합니다.\n\n"
            "1. 가입·로그인 (Discord 전용)\n   · [Discord로 로그인] 후 약관에 동의하고, 부대(보직군) → 대대 → 중대 → "
            "배치 보직 → 배치 계급을 선택해 전입을 신청합니다.\n"
            "   · 승인되면 이병·단원(member) 권한으로 명부에 편입되며 모든 인사 알림은 봇 개인 DM으로 발송됩니다.\n\n"
            "2. 포인트 (인사과)\n   · 인사과(hr)가 지급·차감하며 일일 지급 한도는 없습니다. (모든 내역 서버 기록)\n\n"
            "3. 진급 (인사과 추천 → 대대장 최종 승인)\n   · 기간(월요일 00:00 ~ 일요일 24:00, KST)당 최대 2단계까지 진급할 수 있습니다.\n"
            "   · 단원이 진급을 신청하면 인사과가 검토·추천하고, 대대장 이상이 최종 승인/반려합니다.\n\n"
            "4. 전입 (전입 신청 → 소속 본부 승인)\n   · 중대는 해당 중대본부, 대대는 해당 대대본부, 사단·군사경찰단 직할은 단장·사단장급, 군수부대·육군본부·최고지휘부는 총괄만 승인합니다.\n   · 승인 시 신청한 부대·대대·중대·배치 보직·배치 계급으로 명부에 정식 편입됩니다.\n\n"
            "5. 휴가·전출 (중대장: 휴가 / 대대장: 전출)\n   · 휴가는 중대장 이상, 전출은 대대장 이상이 승인합니다.\n\n"
            "6. 행정결산 (매주 KST)\n   · 1차: 목요일 22:00 — 진급\n   · 2차: 일요일 22:00"
        ),
    },
]

# ── 역할 매핑 기본 티어 (admin 외 4개: hr · company_cmd · battalion_cmd) ──
ROLE_MAPPING_TIERS = ["hr", "company_cmd", "battalion_cmd", "admin"]
