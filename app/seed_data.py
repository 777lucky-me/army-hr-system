"""대한민국 육군 인사행정체계 v2 — 시드 데이터.

· 브랜드: 대한민국 육군 통합 인사행정체계 (제3보병사단 군사경찰단 = 3사단 군경 중심)
· 계급: 대한민국 육군 공식 19단계 (이병 ~ 대장)
· 보직: 육군 공식 보직 24종
· 편제: 육군본부 → 제3보병사단 → 제3보병사단 군사경찰단
        → (본부 · 인사과 · 특수임무대 · 제1대대 · 제2대대 → 중대 → 소대)
· 인원: 초기 시드는 총관리자 玄雪 1명뿐 — 나머지는 회원가입(/register) 후 전입 승인으로 편입.
"""
from __future__ import annotations

SEED_VERSION = "2026-12-28.1"

BRAND = {
    "name": "대한민국 육군 인사행정체계",
    "short_name": "육군 인사행정체계",
    "name_en": "Republic of Korea Army · Integrated HR System",
    "abbr": "ROKA HR",
    "slogan": "강한 육군 · 신뢰받는 군사경찰",
    "established": "Est. 2026년 12월",
    "measured_at": "2026-12-27 KST",
    "status_note": "제3보병사단 군사경찰단(3사단 군경) 공식 편제 기준",
    "disclaimer": "이 사이트는 Roblox 커뮤니티 군사 RP를 위한 비공식 인사행정 도구이며, 실제 대한민국 국방부·육군과 무관합니다.",
    "main_unit": "제3보병사단 군사경찰단",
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

# ── 대한민국 육군 공식 보직 21종 ─────────────────────────────────────────
# (id, 보직명, 분류, 적용 범위, 계급 참고, 정렬, 설명)
# scope: division(사단) · corps(단) · staff(참모부) · battalion(대대) · company(중대) · platoon(소대) · detachment(특수임무대)
POSITIONS = [
    (1, "사단장", "지휘", "division", "소장 ~ 대장", 1, "제3보병사단장 — 사단 지휘"),
    (2, "부사단장", "지휘", "division", "준장 ~ 소장", 2, "사단장 보좌 · 사단장 부재 시 지휘"),
    (3, "참모장", "참모", "division", "대령", 3, "사단 참모부 총괄"),
    (4, "주임원사", "지휘", "division", "원사", 4, "사단 주임원사 — 부사관 총괄"),
    (5, "군사경찰단장", "지휘", "corps", "대령", 5, "제3보병사단 군사경찰단장"),
    (6, "부단장", "지휘", "corps", "중령 ~ 대령", 6, "군사경찰단장 보좌"),
    (7, "대대장", "지휘", "battalion", "중령", 7, "대대 지휘"),
    (8, "부대대장", "지휘", "battalion", "소령 ~ 중령", 8, "대대장 보좌"),
    (9, "중대장", "지휘", "company", "대위", 9, "중대 지휘"),
    (10, "부중대장", "지휘", "company", "중위 ~ 대위", 10, "중대장 보좌"),
    (11, "행보관", "지휘", "company", "상사 ~ 원사", 11, "중대 행정·보급·부사관 관리"),
    (12, "소대장", "지휘", "platoon", "소위 ~ 중위", 12, "소대 지휘"),
    (13, "분대장", "지휘", "platoon", "병장 ~ 중사", 13, "분대 지휘"),
    (14, "인사과장", "참모", "staff", "소령 ~ 중령", 14, "인사과 총괄 — 포인트·명부·진급 심사"),
    (15, "인사담당관", "참모", "staff", "대위 ~ 소령", 15, "포인트 지급·인원 명부 관리"),
    (16, "교관", "병과", "battalion", "중사 ~ 대위", 16, "교육·훈련 담당"),
    (17, "수사관", "병과", "battalion", "하사 ~ 준위", 17, "군사경찰 수사 담당"),
    (18, "특수임무대장", "지휘", "detachment", "소령 ~ 중령", 18, "특수임무대 지휘"),
    (19, "특수임무요원", "병과", "detachment", "하사 ~ 대위", 19, "특수임무 수행"),
    (20, "군사경찰", "병과", "platoon", "이병 ~ 원사", 20, "군사경찰(헌병) — 작전·경비·단속"),
    (21, "일반병", "병과", "platoon", "이병 ~ 병장", 21, "일반 병사"),
    (22, "대대 주임원사", "지휘", "battalion", "원사", 22, "대대 주임원사 — 대대 부사관 총괄"),
    (23, "부소대장", "지휘", "platoon", "하사 ~ 소위", 23, "소대장 보좌"),
    (24, "작전장교", "참모", "battalion", "대위 ~ 소령", 24, "대대 작전·훈련 담당"),
]

POSITION_SCOPE_LABELS = {
    "division": "사단",
    "corps": "군사경찰단",
    "staff": "참모부(인사과)",
    "battalion": "대대",
    "detachment": "특수임무대",
    "company": "중대",
    "platoon": "소대",
}

# 지휘부(공개 조직도 상단) 보직 ID
COMMAND_POSITION_IDS = [1, 2, 3, 4, 5, 6]

# 중대장(company_cmd)이 배정할 수 있는 보직 범위
COMPANY_SCOPE_POSITIONS = ("company", "platoon")
# 대대장(battalion_cmd)이 배정할 수 있는 보직 범위
BATTALION_SCOPE_POSITIONS = ("battalion", "company", "platoon", "staff", "detachment")
# 중대장이 변경할 수 있는 소속 부대 종류 (중대·소대)
COMPANY_SCOPE_UNIT_KINDS = ("company", "platoon")

# ── 편제 (units) ─────────────────────────────────────────────────────────
# (id, slug, 이름, 영문, parent_id, kind, 정렬, 소개)
UNITS = [
    (1, "army", "대한민국 육군", "Republic of Korea Army", None, "root", 0,
     "대한민국 육군 공식 인사행정 편제"),
    (2, "army_hq", "육군본부", "Army Headquarters", 1, "headquarters", 1,
     "육군의 최상급 지휘부"),
    (3, "3div", "제3보병사단", "3rd Infantry Division", 1, "division", 2,
     "제3보병사단 — 사단장 · 부사단장 · 참모장 · 주임원사"),
    (4, "3div_hq", "제3보병사단 본부", "3rd Division Headquarters", 3, "command", 3,
     "사단장 · 부사단장 · 참모장 · 사단 주임원사"),
    (5, "mp", "제3보병사단 군사경찰단", "3rd Infantry Division Military Police Group", 3, "corps", 4,
     "3사단 군경 — 군사경찰단장 · 부단장 · 본부 · 인사과 · 특수임무대 · 제1대대 · 제2대대"),
    (6, "mp_hq", "군사경찰단 본부", "MP Group Headquarters", 5, "command", 5,
     "군사경찰단장 · 부단장 · 주임원사"),
    (7, "mp_hr", "인사과", "HR Section", 5, "staff", 6,
     "인사과장 · 인사담당관 — 포인트 지급 · 인원 명부 · 진급 심사"),
    (8, "mp_smu", "특수임무대", "Special Mission Unit", 5, "detachment", 7,
     "특수임무대장 · 특수임무요원"),
    (9, "mp_1bn", "제1대대", "1st Battalion", 5, "battalion", 8,
     "대대장 · 부대대장 · 주임원사 · 수사관 · 교관"),
    (10, "mp_1bn_1co", "제1대대 1중대", "1st Battalion, 1st Company", 9, "company", 9,
     "중대장 · 부중대장 · 행보관"),
    (11, "mp_1bn_1co_1pl", "1중대 1소대", "1st Company, 1st Platoon", 10, "platoon", 10,
     "소대장 · 분대장 · 군사경찰"),
    (12, "mp_1bn_1co_2pl", "1중대 2소대", "1st Company, 2nd Platoon", 10, "platoon", 11,
     "소대장 · 분대장 · 군사경찰"),
    (13, "mp_1bn_2co", "제1대대 2중대", "1st Battalion, 2nd Company", 9, "company", 12,
     "중대장 · 부중대장 · 행보관"),
    (14, "mp_1bn_2co_1pl", "2중대 1소대", "2nd Company, 1st Platoon", 13, "platoon", 13,
     "소대장 · 분대장 · 군사경찰"),
    (15, "mp_1bn_2co_2pl", "2중대 2소대", "2nd Company, 2nd Platoon", 13, "platoon", 14,
     "소대장 · 분대장 · 군사경찰"),
    (16, "mp_2bn", "제2대대", "2nd Battalion", 5, "battalion", 15,
     "대대장 · 부대대장 · 주임원사 · 수사관 · 교관"),
    (17, "mp_2bn_3co", "제2대대 3중대", "2nd Battalion, 3rd Company", 16, "company", 16,
     "중대장 · 부중대장 · 행보관"),
    (18, "mp_2bn_3co_1pl", "3중대 1소대", "3rd Company, 1st Platoon", 17, "platoon", 17,
     "소대장 · 분대장 · 군사경찰"),
    (19, "mp_2bn_3co_2pl", "3중대 2소대", "3rd Company, 2nd Platoon", 17, "platoon", 18,
     "소대장 · 분대장 · 군사경찰"),
    (20, "mp_2bn_4co", "제2대대 4중대", "2nd Battalion, 4th Company", 16, "company", 19,
     "중대장 · 부중대장 · 행보관"),
    (21, "mp_2bn_4co_1pl", "4중대 1소대", "4th Company, 1st Platoon", 20, "platoon", 20,
     "소대장 · 분대장 · 군사경찰"),
    (22, "mp_2bn_4co_2pl", "4중대 2소대", "4th Company, 2nd Platoon", 20, "platoon", 21,
     "소대장 · 분대장 · 군사경찰"),
]

UNIT_KIND_LABELS = {
    "root": "육군",
    "headquarters": "육군본부",
    "division": "사단",
    "command": "지휘부",
    "corps": "군사경찰단",
    "staff": "참모부",
    "detachment": "특수임무대",
    "battalion": "대대",
    "company": "중대",
    "platoon": "소대",
}

# ── 초기 시드 구성원 1명 — 총관리자 玄雪 (새루님) ──────────────────────
# 나머지 인원은 모두 회원가입(/register) → 전입 승인으로 생성됩니다.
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
        "title": "대한민국 육군 인사행정체계(제3보병사단 군사경찰단) 운영 개시",
        "category": "육군 본부",
        "author": "육군 인사행정본부",
        "pinned": 1,
        "published": 1,
        "created_at": "2026-12-27T16:23:00+09:00",
        "body": (
            "2026년 12월 27일, 대한민국 육군 통합 인사행정체계가 제3보병사단 군사경찰단(3사단 군경) 중심으로 "
            "운영을 개시합니다.\n\n"
            "· 공식 계급: 이병 ~ 대장 (19단계)\n"
            "· 공식 보직: 사단장 · 부사단장 · 참모장 · 주임원사 · 군사경찰단장 · 부단장 · 대대장 · 부대대장 · "
            "대대 주임원사 · 중대장 · 부중대장 · 행보관 · 소대장 · 부소대장 · 분대장 · 인사과장 · 인사담당관 · "
            "교관 · 수사관 · 작전장교 · 특수임무대장 · 특수임무요원 · 군사경찰 · 일반병 (24종)\n"
            "· 편제: 육군본부 → 제3보병사단 → 제3보병사단 군사경찰단 → 본부 · 인사과 · 특수임무대 · "
            "제1대대 · 제2대대 → 중대 → 소대\n"
            "· 권한: 단원(member) · 인사과(hr) · 중대장(company_cmd) · 대대장(battalion_cmd) · 총관리자(admin) "
            "5단계로 서버에서 강제 검증\n\n"
            "초기 명부에는 총관리자(玄雪) 1명만 등록되어 있습니다. [회원가입]으로 계정을 만들면 이병·단원 권한과 "
            "전입 신청이 자동 등록되고, 중대장 이상의 전입 승인으로 명부에 정식 편입됩니다."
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
            "1. 가입·로그인\n   · [회원가입]에서 아이디·표시 이름·비밀번호·희망 부대를 입력하면 이병·단원 권한 계정과 "
            "전입 신청이 자동 등록됩니다.\n"
            "   · 디스코드 OAuth2 로그인도 함께 지원합니다. 첫 로그인 시 이용약관·개인정보 수집·이용 동의가 필요합니다.\n\n"
            "2. 포인트 (인사과)\n   · 인사과(hr)가 지급·차감하며 1인 1일 최대 200P까지 지급할 수 있습니다. (서버 자동 검증)\n\n"
            "3. 진급 (인사과 추천 → 대대장 최종 승인)\n   · 기간(월요일 00:00 ~ 일요일 24:00, KST)당 최대 2단계까지 진급할 수 있습니다.\n"
            "   · 단원이 진급을 신청하면 인사과가 검토·추천하고, 대대장 이상이 최종 승인/반려합니다.\n\n"
            "4. 전입 (회원가입 자동 신청 → 중대장 이상 승인)\n   · 승인 시 희망 부대·보직·계급으로 명부에 정식 편입됩니다.\n\n"
            "5. 휴가·전출 (중대장: 휴가 / 대대장: 전출)\n   · 휴가는 중대장 이상, 전출은 대대장 이상이 승인합니다.\n\n"
            "6. 행정결산 (매주 KST)\n   · 1차: 목요일 22:00 — 진급\n   · 2차: 일요일 22:00"
        ),
    },
]

# ── 역할 매핑 기본 티어 (admin 외 4개: hr · company_cmd · battalion_cmd) ──
ROLE_MAPPING_TIERS = ["hr", "company_cmd", "battalion_cmd", "admin"]
