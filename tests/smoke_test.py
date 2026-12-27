#!/usr/bin/env python3
"""대한민국 육군 인사행정체계 v2 (ROKA HR) — 실제 서버 기동 E2E 스모크 테스트.

흐름
  초기 시드 = 총관리자 玄雪 1명뿐 → 자체 회원가입(/register · POST /api/auth/register)으로
  단원·인사과·중대장·대대장 계정을 실제로 만들고 → 총관리자가 권한(티어)을 부여 →
  전입 승인 → 5단계 RBAC 전 엔드포인트 검증.

검증 범위
  · 공개 페이지·공개 API (브랜딩 · 19계급 · 24보직 · 3사단 군경 편제 · 초기 1명)
  · 자체 회원가입(비밀번호 PBKDF2 해시 저장 · 이병·member 계정 · 전입 자동 등록) + 자체 로그인
  · DEMO 총관리자(초기 시드 1명) 로그인 + 약관 동의 + 세션 쿠키 + CSRF Origin 가드
  · 5단계 RBAC 서버단 강제 검증 (member / hr / company_cmd / battalion_cmd / admin)
  · 전입 신청 → 중대장 승인 → 명부 정식 편입 + 감사 로그
  · 포인트 일일 200P 한도 · 진급 19계급 사다리 + 기간당 2단계 제한 + 인사과 추천 → 대대장 최종 승인
  · 휴가(중대장) · 전출(대대장) · 상벌 추천/심의 · 제명 · 공지 · 역할/권한 매핑 · 감사/접속 로그
  · 모션·사운드 자산(fx.js AudioContext 가드 · 음소거 토글 · 스탬프/쉐이크 키프레임)
종료 시 서버 프로세스와 임시 파일을 정리합니다.

실행:  python3 tests/smoke_test.py
"""
from __future__ import annotations

import json
import os
import shutil
import signal
import socket
import sqlite3
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parent.parent
PASSED = 0
FAILED: list[str] = []


def check(name: str, cond: bool, detail: str = "") -> None:
    global PASSED
    if cond:
        PASSED += 1
        print(f"  PASS  {name}")
    else:
        FAILED.append(name)
        print(f"  FAIL  {name}  {detail}")


def free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def err_code(resp: requests.Response):
    try:
        data = resp.json()
        return (data.get("error") or {}).get("code"), data
    except ValueError:
        return None, None


def wait_ready(base: str, proc: subprocess.Popen, timeout: float = 25.0) -> bool:
    deadline = time.time() + timeout
    while time.time() < deadline:
        if proc.poll() is not None:
            return False
        try:
            r = requests.get(base + "/healthz", timeout=1.5)
            if r.status_code == 200:
                return True
        except requests.RequestException:
            pass
        time.sleep(0.25)
    return False


def register(base: str, login_id: str, display_name: str, password: str, unit_id: int,
             position_id: int | None = None, note: str | None = None) -> tuple[requests.Session, requests.Response]:
    s = requests.Session()
    body = {"login_id": login_id, "display_name": display_name, "password": password, "desired_unit_id": unit_id}
    if position_id is not None:
        body["desired_position_id"] = position_id
    if note:
        body["note"] = note
    r = s.post(base + "/api/auth/register", json=body, timeout=10)
    return s, r


def login_local(base: str, login_id: str, password: str, consent: bool = True) -> requests.Session:
    s = requests.Session()
    r = s.post(base + "/api/auth/login", json={"login_id": login_id, "password": password}, timeout=10)
    assert r.status_code == 200, f"local login {login_id} failed: {r.status_code} {r.text[:200]}"
    if consent and "/consent" in r.json().get("redirect", ""):
        rc = s.post(base + "/api/consent", json={"agree": True}, timeout=10)
        assert rc.status_code == 200, f"consent {login_id} failed: {rc.status_code}"
    return s


def start_aux_server(tmpdir: Path, name: str, env_overrides: dict):
    """보조 검증용 서버 기동 (기본 DEMO_MODE·ADMIN_PASSWORD 없음 상태에서 오버라이드)."""
    port = free_port()
    base = f"http://127.0.0.1:{port}"
    db_path = tmpdir / f"{name}.db"
    env = os.environ.copy()
    for k in ["DEMO_MODE", "ADMIN_PASSWORD", "ADMIN_PASSWORD_HASH", "ADMIN_LOGIN_ID"]:
        env.pop(k, None)
    env.update({
        "DB_PATH": str(db_path),
        "SESSION_SECRET": "test-secret-key-for-smoke-test-0123456789",
        "DISCORD_CLIENT_ID": "",
        "DISCORD_CLIENT_SECRET": "",
        "DISCORD_GUILD_ID": "",
        "DISCORD_OWNER_ID": "",
        "DISCORD_REDIRECT_URI": f"{base}/auth/discord/callback",
        "DISCORD_ADMIN_ROLE_IDS": "",
        "DISCORD_BATTALION_CMD_ROLE_IDS": "",
        "DISCORD_COMPANY_CMD_ROLE_IDS": "",
        "DISCORD_HR_ROLE_IDS": "",
        "PYTHONUNBUFFERED": "1",
    })
    env.update(env_overrides)
    log_path = tmpdir / f"{name}.log"
    log_file = open(log_path, "w", encoding="utf-8")
    proc = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", str(port)],
        cwd=str(ROOT), env=env, stdout=log_file, stderr=subprocess.STDOUT,
    )
    return proc, base, log_file, log_path


def main() -> int:
    tmpdir = Path(tempfile.mkdtemp(prefix="army_hr_test_"))
    db_path = tmpdir / "test_army_hr.db"
    port = free_port()
    base = f"http://127.0.0.1:{port}"

    env = os.environ.copy()
    env.update({
        "DB_PATH": str(db_path),
        "DEMO_MODE": "true",
        "SESSION_SECRET": "test-secret-key-for-smoke-test-0123456789",
        "DISCORD_CLIENT_ID": "",
        "DISCORD_CLIENT_SECRET": "",
        "DISCORD_GUILD_ID": "",
        "DISCORD_OWNER_ID": "",
        "DISCORD_REDIRECT_URI": f"{base}/auth/discord/callback",
        "DISCORD_ADMIN_ROLE_IDS": "",
        "DISCORD_BATTALION_CMD_ROLE_IDS": "",
        "DISCORD_COMPANY_CMD_ROLE_IDS": "",
        "DISCORD_HR_ROLE_IDS": "",
        "PYTHONUNBUFFERED": "1",
    })
    log_path = tmpdir / "server.log"
    log_file = open(log_path, "w", encoding="utf-8")
    proc = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", str(port)],
        cwd=str(ROOT),
        env=env,
        stdout=log_file,
        stderr=subprocess.STDOUT,
    )
    exit_code = 0
    try:
        if not wait_ready(base, proc):
            log_file.flush()
            print("서버 기동 실패:\n" + log_path.read_text(encoding="utf-8")[-3000:])
            return 1
        print(f"서버 기동 완료: {base}  (임시 DB: {db_path})")

        # ══════════════════════════════════════════════════════════
        print("\n[1] 공개 페이지 · 공개 API (초기 시드 1명 · 19계급 · 24보직 · 3사단 군경 편제)")
        anon = requests.Session()
        r = anon.get(base + "/", timeout=10)
        check("GET / → 200 + 대한민국 육군 브랜드", r.status_code == 200 and "대한민국 육군" in r.text and "국제평화지원단" not in r.text)
        for path in ["/news", "/news/1", "/guide", "/org", "/units/army", "/units/3div", "/units/mp",
                     "/units/mp_1bn", "/units/mp_1bn_1co_1pl", "/lookup", "/login", "/register", "/terms", "/terms?tab=privacy"]:
            rr = anon.get(base + path, timeout=10)
            check(f"GET {path} → 200", rr.status_code == 200, f"({rr.status_code})")
        reg_html = anon.get(base + "/register", timeout=10).text
        check("GET /register: 회원가입 양식(아이디·표시 이름·비밀번호·희망 부대)", all(k in reg_html for k in ['id="regLoginId"', 'id="regDisplayName"', 'id="regPassword"', 'id="regUnit"', 'id="regPosition"']))
        r = anon.get(base + "/hq", allow_redirects=False, timeout=10)
        check("GET /hq (비로그인) → /login 리다이렉트", r.status_code in (302, 307) and "/login?next=/hq" in r.headers.get("location", ""), r.headers.get("location", ""))
        r = anon.get(base + "/auth/discord", allow_redirects=False, timeout=10)
        check("GET /auth/discord (OAuth 미설정·DEMO) → /login?notice=demo", r.status_code in (302, 307) and "/login?notice=demo" in r.headers.get("location", ""))
        login_html = anon.get(base + "/login", timeout=10).text
        check("로그인 페이지: 자체 로그인 폼 + 회원가입 버튼 + 디스코드 로그인 병행", all(k in login_html for k in ['id="localLoginForm"', 'id="loginId"', 'id="loginPassword"', 'href="/register', '/auth/discord', "회원가입"]))
        check("로그인 페이지(DEMO): 초기 시드 총관리자 1버튼만 (다른 역할 데모 버튼 없음)", login_html.count("data-demo-tier=") == 1 and 'data-demo-tier="admin"' in login_html)

        ov = anon.get(base + "/api/public/overview", timeout=10).json()
        st = ov["stats"]
        check("overview: 초기 구성원 = 시드 1명뿐 (전원 재적)", st["members"] == 1 and st["members_active"] == 1, str(st))
        check("overview: 공식 계급 19단계 · 6개 계급군", st["ranks_total"] == 19 and st["rank_groups"] == 6, str(st))
        check("overview: 공식 보직 24종 · 충원 1 · 공석 23 · 충원율 4.2%",
              (st["positions_total"], st["positions_filled"], st["positions_vacant"], st["position_fill_rate"]) == (24, 1, 23, 4.2), str(st))
        check("overview: 편제 21개 부대 (대대 2 · 중대 4 · 소대 8 · 특수임무대 1 · 참모부 1)",
              st["units"] == 21 and st["kind_counts"] == {"battalion": 2, "company": 4, "platoon": 8, "detachment": 1, "staff": 1}, str(st.get("kind_counts")))
        check("overview: 지휘부 보직 6 (충원 1 = 군사경찰단장)", (st["command_positions"], st["command_filled"]) == (6, 1), str(st))
        check("overview: 편제 부대 표본 = 제3보병사단 군사경찰단", any(u["slug"] == "mp" and u["name"] == "제3보병사단 군사경찰단" for u in ov["units"]))
        check("overview: 슬로건 · 대표 편제", ov["server"]["slogan"] == "강한 육군 · 신뢰받는 군사경찰" and ov["server"]["main_unit"] == "제3보병사단 군사경찰단")
        sch = ov["settlement"]["upcoming"]
        check("overview: 행정결산 upcoming 4건 · 목/일 22:00 (1차 진급)", len(sch) == 4 and sch[0]["is_first"] and sch[0]["weekday"] == "목" and sch[0]["time"] == "22:00" and sch[1]["weekday"] == "일" and not sch[1]["is_first"], json.dumps(sch[:2], ensure_ascii=False))
        check("overview: 규칙 200P · 2단계 · 19계급 사다리", ov["rules"]["daily_point_limit"] == 200 and ov["rules"]["promotion_max_steps_per_period"] == 2 and len(ov["rules"]["rank_ladder"]) == 19)

        meta = anon.get(base + "/api/public/meta", timeout=10).json()
        check("meta: 5단계 티어 · 권한 매트릭스 25종", len(meta["tiers"]) == 5 and len(meta["permission_matrix"]) == 25, f'{len(meta["tiers"])}/{len(meta["permission_matrix"])}')
        check("meta: 티어 라벨 = 단원·인사과·중대장·대대장·총관리자", [t["label"] for t in meta["tiers"]] == ["단원", "인사과", "중대장", "대대장", "총관리자"])
        check("meta: 보직 24 · 부대 22(root 포함)", len(meta["positions"]) == 24 and len(meta["units"]) == 22)

        ranks = anon.get(base + "/api/public/ranks", timeout=10).json()
        check("ranks: 이병~대장 19단계 순서", ranks["total"] == 19 and ranks["ladder"][0] == "이병" and ranks["ladder"][-1] == "대장"
              and ranks["ladder"][4:8] == ["하사", "중사", "상사", "원사"] and ranks["ladder"][8] == "준위"
              and ranks["ladder"][9:12] == ["소위", "중위", "대위"] and ranks["ladder"][12:15] == ["소령", "중령", "대령"]
              and ranks["ladder"][15:19] == ["준장", "소장", "중장", "대장"], str(ranks["ladder"]))
        check("ranks: 계급군 6개 (병4·부사관4·준사관1·위관3·영관3·장성4)", [len(g["ranks"]) for g in ranks["groups"]] == [4, 4, 1, 3, 3, 4])

        positions = anon.get(base + "/api/public/positions", timeout=10).json()
        pos_names = [p["name"] for p in positions["items"]]
        need_pos = {"사단장", "부사단장", "참모장", "주임원사", "군사경찰단장", "부단장", "대대장", "부대대장", "대대 주임원사",
                    "중대장", "부중대장", "행보관", "소대장", "부소대장", "분대장", "인사과장", "인사담당관", "교관", "수사관",
                    "작전장교", "특수임무대장", "특수임무요원", "군사경찰", "일반병"}
        check("positions: 공식 보직 24종 모두 포함", positions["total"] == 24 and need_pos <= set(pos_names), f"missing={need_pos - set(pos_names)}")
        check("positions: 충원 1 · 공석 23", (positions["summary"]["filled"], positions["summary"]["vacant"]) == (1, 23), str(positions["summary"]))
        p_mp = [p for p in positions["items"] if p["name"] == "군사경찰단장"][0]
        check("positions: 군사경찰단장 보유자 玄雪 (중령)", p_mp["filled"] and p_mp["holders"][0]["display_name"] == "玄雪 (j.fxz)" and p_mp["holders"][0]["rank"] == "중령", json.dumps(p_mp, ensure_ascii=False)[:300])
        check("positions: 사단장 공석", not [p for p in positions["items"] if p["name"] == "사단장"][0]["filled"])
        check("positions: 대대 주임원사·부소대장·작전장교 = 22~24번", [p["name"] for p in positions["items"] if p["id"] in (22, 23, 24)] == ["대대 주임원사", "부소대장", "작전장교"])

        units = anon.get(base + "/api/public/units", timeout=10).json()
        check("units: root 제외 21개 · 트리 루트=대한민국 육군", units["total"] == 21 and units["tree"]["slug"] == "army" and units["tree"]["name"] == "대한민국 육군", str(units["total"]))
        check("units: 대한민국 육군 하위 = 육군본부 · 제3보병사단", [c["slug"] for c in units["tree"]["children"]] == ["army_hq", "3div"], str([c["slug"] for c in units["tree"]["children"]]))
        ud = anon.get(base + "/api/public/units/mp", timeout=10).json()
        check("units/mp: 하위 5개 (본부·인사과·특수임무대·제1대대·제2대대)", [c["slug"] for c in ud["children"]] == ["mp_hq", "mp_hr", "mp_smu", "mp_1bn", "mp_2bn"], str([c["slug"] for c in ud["children"]]))
        check("units/mp: 전체 인원 1명", ud["unit"]["total_count"] == 1, str(ud["unit"]["total_count"]))
        ud1 = anon.get(base + "/api/public/units/mp_1bn", timeout=10).json()
        check("units/mp_1bn: 하위 중대 2개 (1중대·2중대)", [c["slug"] for c in ud1["children"]] == ["mp_1bn_1co", "mp_1bn_2co"])
        udc = anon.get(base + "/api/public/units/mp_1bn_1co", timeout=10).json()
        check("units/mp_1bn_1co: 하위 소대 2개", [c["kind"] for c in udc["children"]] == ["platoon", "platoon"])
        check("units/없는부대 → 404", anon.get(base + "/api/public/units/nope", timeout=10).status_code == 404)

        org = anon.get(base + "/api/public/org", timeout=10).json()
        cp = org["org"]["command_positions"]
        cmdr = [p for p in cp if p["position_id"] == 5][0]
        check("org: 군사경찰단장 보유자 玄雪", cmdr["filled"] and cmdr["holders"][0]["display_name"] == "玄雪 (j.fxz)", json.dumps(cmdr, ensure_ascii=False))
        check("org: 부단장 공석 · 보직 24종 반환", not [p for p in cp if p["position_id"] == 6][0]["filled"] and len(org["positions"]) == 24)

        news = anon.get(base + "/api/public/news", timeout=10).json()
        check("news: 공개 공지 2건", news["total"] == 2, str(news["total"]))
        news_q = anon.get(base + "/api/public/news", params={"q": "행정결산"}, timeout=10).json()
        check("news: 제목 검색 '행정결산' → 1건", news_q["total"] == 1)
        rq = anon.get(base + "/api/public/news", params={"q": "행"}, timeout=10)
        check("news: 검색어 1글자 → 400 QUERY_TOO_SHORT", rq.status_code == 400 and err_code(rq)[0] == "QUERY_TOO_SHORT")
        check("news/1 상세 → 본문 있음", len(anon.get(base + "/api/public/news/1", timeout=10).json()["notice"]["body"]) > 30)
        check("news/9999 → 404", anon.get(base + "/api/public/news/9999", timeout=10).status_code == 404)

        lk = anon.get(base + "/api/public/lookup", params={"q": "玄雪"}, timeout=10).json()
        item = lk["items"][0] if lk["items"] else {}
        check("lookup '玄雪' → 1명 · 중령 · 군사경찰단장", lk["total"] == 1 and item.get("rank") == "중령" and (item.get("position") or {}).get("name") == "군사경찰단장", json.dumps(item, ensure_ascii=False)[:300])
        check("lookup '玄雪': 소속 = 3사단 군사경찰단(본부) 체인", [u["name"] for u in item.get("unit_chain", [])] == ["대한민국 육군", "제3보병사단", "제3보병사단 군사경찰단", "군사경찰단 본부"], str(item.get("unit_chain")))
        check("lookup '玄雪': 제명 아님 · 디스코드 ID 비공개", item.get("is_banned") is False and "discord_id" not in item and "discord_handle" not in item)
        check("lookup 서버 닉네임 'ggcro101' → 1명", anon.get(base + "/api/public/lookup", params={"q": "ggcro101"}, timeout=10).json()["total"] == 1)
        rq = anon.get(base + "/api/public/lookup", params={"q": "玄"}, timeout=10)
        check("lookup 1글자 → 400 QUERY_TOO_SHORT", rq.status_code == 400 and err_code(rq)[0] == "QUERY_TOO_SHORT")
        check("lookup 공백만 → 400", anon.get(base + "/api/public/lookup", params={"q": "   "}, timeout=10).status_code == 400)
        bans_pub = anon.get(base + "/api/public/bans", timeout=10).json()
        check("bans 공개: 초기 0건", bans_pub["total"] == 0 and bans_pub["total_active"] == 0)
        r = anon.get(base + "/api/hq/summary", timeout=10)
        check("GET /api/hq/summary (비로그인) → 401 AUTH_REQUIRED", r.status_code == 401 and err_code(r)[0] == "AUTH_REQUIRED")

        # ══════════════════════════════════════════════════════════
        print("\n[2] 자체 회원가입 (이병·member 계정 + 전입 신청 자동 등록) · 자체 로그인 · member 검증")
        # 유효성 검사
        _, r = register(base, "ab", "짧은아이디", "pass1234", 11)
        check("register: 아이디 2자 → 400 INVALID_LOGIN_ID", r.status_code == 400 and err_code(r)[0] == "INVALID_LOGIN_ID")
        _, r = register(base, "한글아이디", "한글", "pass1234", 11)
        check("register: 한글 아이디 → 400 INVALID_LOGIN_ID", r.status_code == 400 and err_code(r)[0] == "INVALID_LOGIN_ID")
        _, r = register(base, "soldier0", "", "pass1234", 11)
        check("register: 표시 이름 공백 → 400 DISPLAY_NAME_REQUIRED", r.status_code == 400 and err_code(r)[0] == "DISPLAY_NAME_REQUIRED")
        _, r = register(base, "soldier0", "홍길동", "123", 11)
        check("register: 비밀번호 3자 → 400 WEAK_PASSWORD", r.status_code == 400 and err_code(r)[0] == "WEAK_PASSWORD")
        _, r = register(base, "soldier0", "홍길동", "pass1234", 1)
        check("register: 루트 부대 → 400 INVALID_UNIT", r.status_code == 400 and err_code(r)[0] == "INVALID_UNIT")
        _, r = register(base, "soldier0", "홍길동", "pass1234", 999)
        check("register: 없는 부대 → 400 UNKNOWN_UNIT", r.status_code == 400 and err_code(r)[0] == "UNKNOWN_UNIT")
        _, r = register(base, "soldier0", "홍길동", "pass1234", 11, 999)
        check("register: 없는 보직 → 400 UNKNOWN_POSITION", r.status_code == 400 and err_code(r)[0] == "UNKNOWN_POSITION")

        # 단원 1: 김군경 (1중대 1소대 · 군사경찰)
        member, r = register(base, "soldier1", "김군경", "pass1234", 11, 20, "3사단 군경으로 복무하겠습니다.")
        d = r.json()
        check("register: 김군경 가입 → 200 · member 티어 · 이병 · /consent 리다이렉트",
              r.status_code == 200 and d["user"]["tier"] == "member" and d["user"]["tier_label"] == "단원" and d["user"]["auth_type"] == "local"
              and d["user"]["linked_member_id"] == d["member_id"] and d["redirect"].startswith("/consent"), json.dumps(d, ensure_ascii=False)[:300])
        soldier1_member_id = d["member_id"]
        soldier1_enl = d["enlistment_id"]
        check("register: 세션 쿠키 army_hr_session 발급", "army_hr_session" in member.cookies.get_dict())
        check("register: 응답에 비밀번호·해시 미노출", "pass1234" not in json.dumps(d) and "password_hash" not in json.dumps(d))
        me = member.get(base + "/auth/me", timeout=10).json()
        check("auth/me: 로그인됨 · 미동의 · member 권한 3종", me["logged_in"] and not me["consented"] and me["user"]["permissions"] == ["enlistment.apply", "leave.apply", "promotion.apply"], str(me["user"]["permissions"]))
        r = member.get(base + "/hq", allow_redirects=False, timeout=10)
        check("GET /hq (미동의) → /consent 리다이렉트", r.status_code in (302, 307) and "/consent?next=/hq" in r.headers.get("location", ""), r.headers.get("location", ""))
        r = member.post(base + "/api/consent", json={"agree": False}, timeout=10)
        check("동의 거부 → 400 CONSENT_REQUIRED", r.status_code == 400 and err_code(r)[0] == "CONSENT_REQUIRED")
        r = member.post(base + "/api/consent", json={"agree": True}, timeout=10)
        check("동의 → 200 · consented_at 저장", r.status_code == 200 and r.json().get("consented_at"))
        hq_html = member.get(base + "/hq", timeout=10)
        check("GET /hq (동의 후) → 200 · 대시보드 · 미치환 Jinja 없음", hq_html.status_code == 200 and "인사행정 대시보드" in hq_html.text and "{{" not in hq_html.text and "{%" not in hq_html.text)
        check("GET /consent (로그인 상태) → 200 · 동의 본문", member.get(base + "/consent", timeout=10).status_code == 200)

        # 가입 → 이병·전입 대기 명부 + 전입 신청 자동 등록 + 비밀번호 해시 저장 확인
        mi = member.get(base + "/api/hq/me", timeout=10).json()
        sm = mi["self"]
        check("가입 직후: 내 정보 = 김군경 · 이병 · 전입 대기 · 부대/보직 미배속",
              mi["member"] and sm["display_name"] == "김군경" and sm["rank"] == "이병" and sm["status"] == "pending" and sm["unit"] is None and sm["position"] is None,
              json.dumps({k: sm.get(k) for k in ("display_name", "rank", "status", "unit", "position")}, ensure_ascii=False))
        enl = member.get(base + "/api/hq/enlistments", timeout=10).json()
        check("가입 직후: 전입 신청 1건 자동 등록 (1중대 1소대 · 군사경찰 · 이병)",
              enl["total"] == 1 and enl["can_review"] is False and enl["items"][0]["id"] == soldier1_enl and enl["items"][0]["status"] == "pending"
              and enl["items"][0]["desired_unit_name"] == "1중대 1소대" and enl["items"][0]["desired_position_name"] == "군사경찰" and enl["items"][0]["desired_rank"] == "이병",
              json.dumps(enl["items"][:1], ensure_ascii=False)[:300])
        con = sqlite3.connect(str(db_path))
        con.row_factory = sqlite3.Row
        urow = con.execute("SELECT * FROM users WHERE username='soldier1'").fetchone()
        mrow = con.execute("SELECT * FROM members WHERE id=?", (soldier1_member_id,)).fetchone()
        con.close()
        check("DB: 비밀번호는 PBKDF2 해시로만 저장 (원문 미보관)",
              urow is not None and urow["password_hash"].startswith("pbkdf2_sha256$200000$") and "pass1234" not in urow["password_hash"] and urow["auth_type"] == "local")
        check("DB: members 행 = 이병 · pending · rank '이병'", mrow is not None and mrow["rank"] == "이병" and mrow["status"] == "pending" and mrow["unit_id"] is None)

        # member(전입 대기) 서버단 검증
        r = member.post(base + "/api/hq/enlistments", json={"desired_unit_id": 12, "desired_position_id": 20}, timeout=10)
        check("member: 전입 중복 신청 → 409 ENLISTMENT_PENDING", r.status_code == 409 and err_code(r)[0] == "ENLISTMENT_PENDING")
        r = member.post(base + "/api/hq/leaves", json={"type": "휴가", "start_date": "2026-12-29", "end_date": "2026-12-30"}, timeout=10)
        check("member: 전입 대기 중 휴가 신청 → 409 MEMBER_NOT_ACTIVE", r.status_code == 409 and err_code(r)[0] == "MEMBER_NOT_ACTIVE")
        r = member.post(base + "/api/hq/promotions", json={"to_rank": "일병"}, timeout=10)
        check("member: 전입 대기 중 진급 신청 → 409 MEMBER_NOT_ACTIVE", r.status_code == 409 and err_code(r)[0] == "MEMBER_NOT_ACTIVE")
        check("member: summary 200", member.get(base + "/api/hq/summary", timeout=10).status_code == 200)
        r = member.get(base + "/api/hq/members", timeout=10)
        c, dd = err_code(r)
        check("member: 인원 명부 → 403 PERMISSION_DENIED (roster.view)", r.status_code == 403 and c == "PERMISSION_DENIED" and dd["error"].get("required_permission") == "roster.view", json.dumps(dd, ensure_ascii=False)[:200])
        check("member: 포인트 조회/지급 → 403", member.get(base + "/api/hq/points", timeout=10).status_code == 403 and member.post(base + "/api/hq/points", json={"member_id": 1, "delta": 10, "reason": "x"}, timeout=10).status_code == 403)
        check("member: 감사 로그 / 접속 기록 / 사용자 / 역할 매핑 → 403",
              all(member.get(base + p, timeout=10).status_code == 403 for p in ["/api/hq/audit_logs", "/api/hq/login_logs", "/api/hq/users", "/api/hq/role_mappings"])
              and member.put(base + "/api/hq/role_mappings", json={"tier": "hr", "role_ids": ["123456"]}, timeout=10).status_code == 403)
        check("member: 제명 · 상벌 · 공지 관리 → 403",
              all(member.get(base + p, timeout=10).status_code == 403 for p in ["/api/hq/bans", "/api/hq/recommendations", "/api/hq/notices"])
              and member.post(base + "/api/hq/bans", json={"member_id": 1, "reason": "x"}, timeout=10).status_code == 403
              and member.post(base + "/api/hq/recommendations", json={"member_id": 1, "kind": "상", "reason": "x"}, timeout=10).status_code == 403)
        check("member: 명부 수정 / 보직 변경 → 403",
              member.patch(base + f"/api/hq/members/{soldier1_member_id}", json={"note": "x"}, timeout=10).status_code == 403
              and member.patch(base + f"/api/hq/members/{soldier1_member_id}/assignment", json={"position_id": 20}, timeout=10).status_code == 403)
        sc = member.get(base + "/api/hq/settlement/current", timeout=10).json()
        check("member: settlement/current → 인원별 표 숨김", sc["ok"] and sc["members"] == [] and "phase" in sc["settlement"])

        # 단원 2: 박일병 (보직 미지정 → 기본 일반병 자동)
        soldier2, r = register(base, "soldier2", "박일병", "pass1234", 12, None, "2소대 지원")
        d2 = r.json()
        soldier2_member_id = d2["member_id"]
        soldier2_enl = d2["enlistment_id"]
        check("register: 박일병(보직 미지정) 가입 → 200 · 기본 보직 '일반병' 자동 전입 신청",
              r.status_code == 200 and d2["enlistment_id"] and soldier2_member_id != soldier1_member_id)
        s2_session = soldier2
        e2 = s2_session.get(base + "/api/hq/enlistments", timeout=10).json()
        check("register: 보직 미지정 시 희망 보직 = 일반병", e2["items"][0]["desired_position_name"] == "일반병" and e2["items"][0]["desired_unit_name"] == "1중대 2소대", json.dumps(e2["items"][:1], ensure_ascii=False)[:200])
        s2_session.post(base + "/api/consent", json={"agree": True}, timeout=10)

        # 중복 아이디
        _, r = register(base, "soldier1", "중복", "pass1234", 11)
        check("register: 중복 아이디 → 409 LOGIN_ID_TAKEN", r.status_code == 409 and err_code(r)[0] == "LOGIN_ID_TAKEN")

        # 자체 로그인
        bad = requests.Session()
        r = bad.post(base + "/api/auth/login", json={"login_id": "soldier1", "password": "wrongpass"}, timeout=10)
        check("login: 틀린 비밀번호 → 401 INVALID_CREDENTIALS", r.status_code == 401 and err_code(r)[0] == "INVALID_CREDENTIALS")
        r = bad.post(base + "/api/auth/login", json={"login_id": "nobody", "password": "pass1234"}, timeout=10)
        check("login: 없는 아이디 → 401 INVALID_CREDENTIALS", r.status_code == 401 and err_code(r)[0] == "INVALID_CREDENTIALS")
        r = bad.post(base + "/api/auth/login", json={"login_id": "soldier1", "password": "pass1234"}, timeout=10)
        check("login: 아이디·비밀번호 일치 → 200 · 이미 동의했으면 /hq", r.status_code == 200 and r.json()["user"]["display_name"] == "김군경" and r.json()["redirect"] == "/hq", r.text[:200])
        check("login: 로그인 세션으로 summary 200", bad.get(base + "/api/hq/summary", timeout=10).status_code == 200)
        check("logout → ok", bad.post(base + "/auth/logout", timeout=10).json().get("ok") is True)
        check("로그아웃 후 summary → 401", bad.get(base + "/api/hq/summary", timeout=10).status_code == 401)

        # 나머지 역할 계정 3개도 회원가입으로 생성 (초기 티어는 모두 member)
        hr_s, r = register(base, "hr1", "정인사", "pass1234", 7, 14, "인사과 지원")
        check("register: 정인사(인사과 희망) 가입 → 200 · tier member", r.status_code == 200 and r.json()["user"]["tier"] == "member")
        hr_member_id = r.json()["member_id"]
        hr_enl = r.json()["enlistment_id"]
        hr_s.post(base + "/api/consent", json={"agree": True}, timeout=10)

        cc_s, r = register(base, "cc1", "이중대", "pass1234", 10, 9, "1중대장 지원")
        check("register: 이중대(중대장 희망) 가입 → 200 · tier member", r.status_code == 200 and r.json()["user"]["tier"] == "member")
        cc_member_id = r.json()["member_id"]
        cc_enl = r.json()["enlistment_id"]
        cc_s.post(base + "/api/consent", json={"agree": True}, timeout=10)

        bc_s, r = register(base, "bc1", "최대대", "pass1234", 9, 7, "1대대장 지원")
        check("register: 최대대(대대장 희망) 가입 → 200 · tier member", r.status_code == 200 and r.json()["user"]["tier"] == "member")
        bc_member_id = r.json()["member_id"]
        bc_enl = r.json()["enlistment_id"]
        bc_s.post(base + "/api/consent", json={"agree": True}, timeout=10)

        # ══════════════════════════════════════════════════════════
        print("\n[3] admin(총관리자 · 초기 시드 玄雪 1명) — DEMO 로그인 · 권한 부여 · 역할 매핑")
        ad = requests.Session()
        r = ad.post(base + "/auth/demo", json={"tier": "admin", "next": "/hq"}, timeout=10)
        d = r.json()
        check("POST /auth/demo(admin) → 200 · 총관리자 · /consent 리다이렉트", r.status_code == 200 and d["user"]["tier"] == "admin" and d["user"]["tier_label"] == "총관리자" and d["redirect"].startswith("/consent"))
        r = ad.post(base + "/auth/demo", json={"tier": "hr"}, timeout=10)
        check("POST /auth/demo(hr) → 400 INVALID_TIER (데모는 총관리자만)", r.status_code == 400 and err_code(r)[0] == "INVALID_TIER")
        ad.post(base + "/api/consent", json={"agree": True}, timeout=10)
        me_ad = ad.get(base + "/auth/me", timeout=10).json()["user"]
        check("admin: 전체 25개 권한 보유 · linked_member=1(玄雪)", len(me_ad["permissions"]) == 25 and me_ad["linked_member_id"] == 1, str(len(me_ad["permissions"])))

        sm = ad.get(base + "/api/hq/summary", timeout=10).json()
        check("summary: 총 인원 6 (시드 1 + 회원가입 5) · 전입 대기 5 · 재적 1",
              (sm["stats"]["members_total"], sm["stats"]["members_pending"], sm["stats"]["members_active"]) == (6, 5, 1), json.dumps(sm["stats"]))
        check("summary: 대기 전입 5건 (회원가입 자동 등록)", sm["stats"]["pending_enlistments"] == 5, str(sm["stats"]["pending_enlistments"]))
        mos = ad.get(base + "/api/hq/members", timeout=10).json()
        check("members: 6명 · 1번 玄雪 = 중령 · 군사경찰단장 · active", mos["total"] == 6 and mos["items"][0]["display_name"] == "玄雪 (j.fxz)" and mos["items"][0]["rank"] == "중령" and mos["items"][0]["position"]["name"] == "군사경찰단장" and mos["items"][0]["status"] == "active")
        check("members: 회원가입 인원 5명 모두 pending · 이병 · 무보직", all(m["status"] == "pending" and m["rank"] == "이병" and m["position"] is None for m in mos["items"][1:]))

        us = ad.get(base + "/api/hq/users", timeout=10).json()
        check("users: 7계정 (demo-admin + 시드 총관리자 ggcro101 + 로컬 5) · 전원 동의", us["total"] == 7 and all(u["consented_at"] for u in us["items"]), str(us["total"]))
        by_name = {u["username"]: u for u in us["items"]}
        check("users: 시드 총관리자 ggcro101 = admin · 玄雪 연결 · 로컬 계정 · 비밀번호 해시 미노출",
              by_name.get("ggcro101", {}).get("tier") == "admin" and by_name.get("ggcro101", {}).get("linked_member_name", "").startswith("玄雪")
              and by_name.get("ggcro101", {}).get("auth_type") == "local" and "password_hash" not in by_name["ggcro101"])
        check("users: 로컬 계정 auth_type='local' · password_hash 미노출", by_name["hr1"]["auth_type"] == "local" and "password_hash" not in by_name["hr1"] and "pass1234" not in json.dumps(us))
        check("users: 가입 직후 전원 member 티어", all(by_name[n]["tier"] == "member" for n in ["soldier1", "soldier2", "hr1", "cc1", "bc1"]))

        # 총관리자가 회원가입 계정에 역할(티어) 부여
        r = ad.patch(base + f"/api/hq/users/{by_name['hr1']['id']}/tier", json={"tier": "hr"}, timeout=10)
        check("users: 정인사 → hr(인사과) 부여 → 200", r.status_code == 200 and r.json()["user"]["tier"] == "hr")
        r = ad.patch(base + f"/api/hq/users/{by_name['cc1']['id']}/tier", json={"tier": "company_cmd"}, timeout=10)
        check("users: 이중대 → company_cmd(중대장) 부여 → 200", r.status_code == 200 and r.json()["user"]["tier"] == "company_cmd")
        r = ad.patch(base + f"/api/hq/users/{by_name['bc1']['id']}/tier", json={"tier": "battalion_cmd"}, timeout=10)
        check("users: 최대대 → battalion_cmd(대대장) 부여 → 200", r.status_code == 200 and r.json()["user"]["tier"] == "battalion_cmd")
        r = ad.patch(base + f"/api/hq/users/{by_name['hr1']['id']}/tier", json={"tier": "원수"}, timeout=10)
        check("users: 잘못된 티어 → 400 INVALID_TIER", r.status_code == 400 and err_code(r)[0] == "INVALID_TIER")
        check("users: 없는 사용자 → 404 USER_NOT_FOUND", ad.patch(base + "/api/hq/users/99999/tier", json={"tier": "hr"}, timeout=10).status_code == 404)
        # 부여된 권한은 이후 로그인 요청에 즉시 반영
        hr_me = hr_s.get(base + "/auth/me", timeout=10).json()["user"]
        check("users: 티어 변경이 기존 세션에도 즉시 반영 (hr1 → hr 권한)", "points.grant" in hr_me["permissions"] and "roster.view" in hr_me["permissions"], str(hr_me["permissions"]))
        cc_me = cc_s.get(base + "/auth/me", timeout=10).json()["user"]
        check("users: cc1 → company_cmd 권한 반영 (전입승인·휴가승인·보직변경)", {"enlistment.review", "leave.approve", "member.position.edit"} <= set(cc_me["permissions"]))
        bc_me = bc_s.get(base + "/auth/me", timeout=10).json()["user"]
        check("users: bc1 → battalion_cmd 권한 반영 (전출·진급승인·제명)", {"transfer.approve", "promotion.approve", "ban.manage", "notice.manage"} <= set(bc_me["permissions"]))

        # 역할/권한 매핑 (Discord Role ID)
        rm = ad.get(base + "/api/hq/role_mappings", timeout=10).json()
        check("role_mappings: 4개 매핑 티어(hr·company_cmd·battalion_cmd·admin)", [t["tier"] for t in rm["tiers"]] == ["hr", "company_cmd", "battalion_cmd", "admin"])
        r = ad.put(base + "/api/hq/role_mappings", json={"tier": "hr", "role_ids": ["111111111111111111", "222222222222222222", " 111111111111111111 "]}, timeout=10)
        check("role_mappings: hr 매핑 저장 → 200 · 중복 제거 2개", r.status_code == 200 and r.json()["role_ids"] == ["111111111111111111", "222222222222222222"], r.text[:200])
        rm2 = ad.get(base + "/api/hq/role_mappings", timeout=10).json()
        hr_map = [t for t in rm2["tiers"] if t["tier"] == "hr"][0]
        check("role_mappings: 저장 결과 조회 반영", [m["discord_role_id"] for m in hr_map["mappings"]] == ["111111111111111111", "222222222222222222"])
        r = ad.put(base + "/api/hq/role_mappings", json={"tier": "hr", "role_ids": ["abc"]}, timeout=10)
        check("role_mappings: 잘못된 역할 ID → 400 INVALID_ROLE_ID", r.status_code == 400 and err_code(r)[0] == "INVALID_ROLE_ID")
        r = ad.put(base + "/api/hq/role_mappings", json={"tier": "member", "role_ids": ["123456"]}, timeout=10)
        check("role_mappings: member 티어 매핑 불가 → 400 INVALID_TIER", r.status_code == 400 and err_code(r)[0] == "INVALID_TIER")

        # ══════════════════════════════════════════════════════════
        print("\n[4] company_cmd(중대장 · 이중대) — 전입 승인 → 정식 편입 · 휴가 승인 · 중대원 보직 변경 · 상벌 추천")
        cc = login_local(base, "cc1", "pass1234")
        cc_me2 = cc.get(base + "/auth/me", timeout=10).json()["user"]
        check("company_cmd: 로컬 로그인 → company_cmd 권한 목록 확인",
              {"enlistment.review", "leave.approve", "leave.view", "member.position.edit", "notice.write", "recommendation.create", "recommendation.view", "roster.view"} <= set(cc_me2["permissions"])
              and not ({"transfer.approve", "promotion.approve", "promotion.review", "points.grant", "member.edit", "ban.manage", "notice.manage", "audit.view", "role.manage"} & set(cc_me2["permissions"])), str(cc_me2["permissions"]))
        cm = cc.get(base + "/api/hq/members", timeout=10).json()
        check("company_cmd: 명부 조회 200 · 포인트 필드 비노출", cm["total"] == 6 and "points" not in cm["items"][0])

        el = cc.get(base + "/api/hq/enlistments", timeout=10).json()
        check("enlistments: 중대장 목록 → 대기 5건 · can_review=true", el["total"] == 5 and all(x["status"] == "pending" for x in el["items"]) and el["can_review"] is True, str(el["total"]))

        # 전입 승인: 김군경 → 1중대 1소대 · 군사경찰 · 이병 · 정식 편입(active)
        r = cc.post(base + f"/api/hq/enlistments/{soldier1_enl}/approve", json={"note": "1중대 1소대 배치"}, timeout=10)
        d = r.json()
        check("enlistments: 중대장 승인(김군경) → 200 · 1중대 1소대 · 군사경찰 · 이병 · active",
              r.status_code == 200 and d["enlistment"]["status"] == "approved" and d["new_member"] is False
              and d["member"]["id"] == soldier1_member_id and d["member"]["unit"]["slug"] == "mp_1bn_1co_1pl"
              and d["member"]["position"]["name"] == "군사경찰" and d["member"]["rank"] == "이병" and d["member"]["status"] == "active",
              json.dumps(d, ensure_ascii=False)[:400])
        m1 = cc.get(base + f"/api/hq/members/{soldier1_member_id}", timeout=10).json()["member"]
        check("enlistments: 승인 후 명부 반영 (status active · joined_at 기록)", m1["status"] == "active" and m1["unit"]["slug"] == "mp_1bn_1co_1pl" and m1["joined_at"])
        r = cc.post(base + f"/api/hq/enlistments/{soldier1_enl}/approve", json={}, timeout=10)
        check("enlistments: 이미 승인된 신청 재승인 → 409 INVALID_STATE", r.status_code == 409 and err_code(r)[0] == "INVALID_STATE")
        check("enlistments: 없는 신청 승인 → 404", cc.post(base + "/api/hq/enlistments/999/approve", json={}, timeout=10).status_code == 404)

        # 전입 반려: 박일병
        r = cc.post(base + f"/api/hq/enlistments/{soldier2_enl}/reject", json={"note": "2소대 정원 마감"}, timeout=10)
        check("enlistments: 중대장 반려(박일병) → 200 rejected", r.status_code == 200 and r.json()["enlistment"]["status"] == "rejected")
        m2row = cc.get(base + f"/api/hq/members/{soldier2_member_id}", timeout=10).json()["member"]
        check("enlistments: 반려된 인원은 전입 대기 유지 (부대/보직 없음)", m2row["status"] == "pending" and m2row["unit"] is None)

        # 인사과 담당(정인사)의 전입도 중대장이 승인
        r = cc.post(base + f"/api/hq/enlistments/{hr_enl}/approve", json={"note": "인사과 배치"}, timeout=10)
        check("enlistments: 중대장 승인(정인사 → 인사과 · 인사과장) → 200", r.status_code == 200 and r.json()["member"]["unit"]["slug"] == "mp_hr" and r.json()["member"]["position"]["name"] == "인사과장" and r.json()["member"]["status"] == "active")

        # 정식 편입된 김군경 이제 신청 가능: 휴가 · 진급
        r = member.post(base + "/api/hq/leaves", json={"type": "휴가", "start_date": "2026-12-29", "end_date": "2026-12-30", "reason": "개인 사정"}, timeout=10)
        d = r.json()
        leave1 = d.get("leave", {}).get("id")
        check("leaves: 편입 후 단원 본인 휴가 신청 → 200 pending", r.status_code == 200 and d["leave"]["status"] == "pending" and d["leave"]["member_id"] == soldier1_member_id, json.dumps(d, ensure_ascii=False)[:200])
        r = member.post(base + "/api/hq/leaves", json={"type": "휴가", "start_date": "2027-01-05", "end_date": "2027-01-06"}, timeout=10)
        check("leaves: 중복 대기 → 409 LEAVE_PENDING", r.status_code == 409 and err_code(r)[0] == "LEAVE_PENDING")
        r = member.post(base + "/api/hq/leaves", json={"member_id": 1, "type": "휴가", "start_date": "2027-01-05", "end_date": "2027-01-06"}, timeout=10)
        check("leaves: 타인 지정 → 403 SELF_ONLY", r.status_code == 403 and err_code(r)[0] == "SELF_ONLY")
        r = member.post(base + "/api/hq/leaves", json={"type": "휴가", "start_date": "2027-01-05"}, timeout=10)
        check("leaves: 휴가 종료일 누락 → 400 END_DATE_REQUIRED", r.status_code == 400 and err_code(r)[0] == "END_DATE_REQUIRED")
        r = member.post(base + "/api/hq/leaves", json={"type": "휴가", "start_date": "2027-01-05", "end_date": "2027-01-02"}, timeout=10)
        check("leaves: 종료일<시작일 → 400 INVALID_RANGE", r.status_code == 400 and err_code(r)[0] == "INVALID_RANGE")
        r = member.post(base + "/api/hq/leaves", json={"type": "병가", "start_date": "2027-01-02"}, timeout=10)
        check("leaves: 알 수 없는 구분 → 400 INVALID_TYPE", r.status_code == 400 and err_code(r)[0] == "INVALID_TYPE")
        lv = member.get(base + "/api/hq/leaves", timeout=10).json()
        check("leaves: 단원은 본인 신청만 조회 (1건 · 승인 권한 없음)", lv["total"] == 1 and lv["can_approve_leave"] is False and lv["can_approve_transfer"] is False)

        r = member.post(base + "/api/hq/promotions", json={"member_id": 1, "to_rank": "대령"}, timeout=10)
        check("promotions: 타인 지정 → 403 SELF_ONLY", r.status_code == 403 and err_code(r)[0] == "SELF_ONLY")
        r = member.post(base + "/api/hq/promotions", json={"to_rank": "일병", "reason": "성실 근무"}, timeout=10)
        d = r.json()
        promo1 = d.get("promotion", {}).get("id")
        check("promotions: 단원 본인 진급 신청 (이병→일병 1단계) → 200 pending", r.status_code == 200 and d["promotion"]["from_rank"] == "이병" and d["promotion"]["status"] == "pending" and d["promotion"]["steps"] == 1 and d["period_steps_used"] == 1, json.dumps(d, ensure_ascii=False)[:300])
        r = member.post(base + "/api/hq/promotions", json={"to_rank": "상병"}, timeout=10)
        check("promotions: 중복 대기 → 409 PROMOTION_PENDING", r.status_code == 409 and err_code(r)[0] == "PROMOTION_PENDING")
        r = member.post(base + "/api/hq/promotions", json={"to_rank": "영관"}, timeout=10)
        check("promotions: 19계급 밖 계급 → 400 INVALID_RANK", r.status_code == 400 and err_code(r)[0] == "INVALID_RANK")
        check("member: 전입 승인 → 403", member.post(base + f"/api/hq/enlistments/{soldier1_enl}/approve", json={}, timeout=10).status_code == 403)
        check("member: 휴가 승인 → 403", member.post(base + f"/api/hq/leaves/{leave1}/approve", json={}, timeout=10).status_code == 403)
        check("member: 진급 추천 → 403", member.post(base + f"/api/hq/promotions/{promo1}/recommend", json={}, timeout=10).status_code == 403)
        check("member: 진급 최종 승인 → 403", member.post(base + f"/api/hq/promotions/{promo1}/approve", json={}, timeout=10).status_code == 403)
        r = member.post(base + "/api/hq/points", json={"member_id": soldier1_member_id, "delta": 10, "reason": "x"}, headers={"Origin": "http://evil.example"}, timeout=10)
        check("CSRF: 다른 Origin POST → 403 CSRF_ORIGIN_MISMATCH", r.status_code == 403 and err_code(r)[0] == "CSRF_ORIGIN_MISMATCH")
        check("member: 공지 작성 → 403", member.post(base + "/api/hq/notices", json={"title": "x", "body": "y"}, timeout=10).status_code == 403)

        # 중대장: 휴가 승인
        lv = cc.get(base + "/api/hq/leaves", timeout=10).json()
        check("leaves: 중대장 목록 1건 · can_approve_leave=true · can_approve_transfer=false", lv["total"] == 1 and lv["can_approve_leave"] is True and lv["can_approve_transfer"] is False)
        r = cc.post(base + f"/api/hq/leaves/{leave1}/approve", json={"note": "휴가 승인"}, timeout=10)
        check("leaves: 중대장 휴가 승인 → 200 · 김군경 상태 vacation", r.status_code == 200 and r.json()["leave"]["status"] == "approved" and cc.get(base + f"/api/hq/members/{soldier1_member_id}", timeout=10).json()["member"]["status"] == "vacation")
        r = cc.post(base + f"/api/hq/leaves/{leave1}/approve", json={}, timeout=10)
        check("leaves: 이미 승인된 휴가 재승인 → 409 INVALID_STATE", r.status_code == 409 and err_code(r)[0] == "INVALID_STATE")
        r = member.post(base + "/api/hq/leaves", json={"type": "휴가", "start_date": "2027-01-10", "end_date": "2027-01-11"}, timeout=10)
        check("leaves: 휴가 중 인원 추가 신청 → 409 MEMBER_NOT_ACTIVE", r.status_code == 409 and err_code(r)[0] == "MEMBER_NOT_ACTIVE")

        # 인사과 담당(정인사)이 본인 전출 신청 → 중대장은 전출 승인/반려 불가
        r = hr_s.post(base + "/api/hq/leaves", json={"type": "전출", "start_date": "2027-01-05", "reason": "타 부대 전출"}, timeout=10)
        leave2 = r.json().get("leave", {}).get("id")
        check("leaves: 정인사 본인 전출 신청 → 200 · 종료일 없음", r.status_code == 200 and r.json()["leave"]["end_date"] is None and r.json()["leave"]["member_id"] == hr_member_id)
        r = cc.post(base + f"/api/hq/leaves/{leave2}/approve", json={}, timeout=10)
        c, dd = err_code(r)
        check("leaves: 중대장 전출 승인 → 403 PERMISSION_DENIED (transfer.approve)", r.status_code == 403 and c == "PERMISSION_DENIED" and dd["error"].get("required_permission") == "transfer.approve", json.dumps(dd, ensure_ascii=False)[:200])
        check("leaves: 중대장 전출 반려 → 403", cc.post(base + f"/api/hq/leaves/{leave2}/reject", json={}, timeout=10).status_code == 403)

        # 보직·소속 부대 변경 (중대 범위)
        r = cc.patch(base + f"/api/hq/members/{soldier1_member_id}/assignment", json={"position_id": 13, "unit_id": 12}, timeout=10)
        check("assignment: 중대장 → 김군경 분대장(소대) · 1중대 2소대 → 200", r.status_code == 200 and r.json()["member"]["position"]["name"] == "분대장" and r.json()["member"]["unit"]["id"] == 12, r.text[:300])
        r = cc.patch(base + f"/api/hq/members/{soldier1_member_id}/assignment", json={"position_id": 9}, timeout=10)
        check("assignment: 중대장 → 김군경 중대장(company) → 200", r.status_code == 200 and r.json()["member"]["position"]["name"] == "중대장")
        r = cc.patch(base + f"/api/hq/members/{soldier1_member_id}/assignment", json={"position_id": 1}, timeout=10)
        check("assignment: 중대장 → 사단장(division) 부여 → 403 PERMISSION_DENIED", r.status_code == 403 and err_code(r)[0] == "PERMISSION_DENIED")
        r = cc.patch(base + f"/api/hq/members/{soldier1_member_id}/assignment", json={"unit_id": 9}, timeout=10)
        check("assignment: 중대장 → 대대(battalion) 부대 지정 → 403", r.status_code == 403 and err_code(r)[0] == "PERMISSION_DENIED")
        r = cc.patch(base + "/api/hq/members/1/assignment", json={"position_id": 20}, timeout=10)
        check("assignment: 중대장 → 군사경찰단장(玄雪) 보직 변경 → 403 (중대 이상 보직자)", r.status_code == 403 and err_code(r)[0] == "PERMISSION_DENIED")
        r = cc.patch(base + f"/api/hq/members/{cc_member_id}/assignment", json={"position_id": 10}, timeout=10)
        check("assignment: 중대장 → 이중대 부중대장 변경 → 200", r.status_code == 200 and r.json()["member"]["position"]["name"] == "부중대장")
        r = cc.patch(base + f"/api/hq/members/{soldier1_member_id}/assignment", json={}, timeout=10)
        check("assignment: 빈 본문 → 400 NO_CHANGES", r.status_code == 400 and err_code(r)[0] == "NO_CHANGES")
        r = cc.patch(base + f"/api/hq/members/{soldier1_member_id}/assignment", json={"position_id": 999}, timeout=10)
        check("assignment: 없는 보직 → 400 UNKNOWN_POSITION", r.status_code == 400 and err_code(r)[0] == "UNKNOWN_POSITION")
        r = cc.patch(base + f"/api/hq/members/{soldier1_member_id}/assignment", json={"position_id": 20, "unit_id": 11}, timeout=10)
        check("assignment: 중대장 → 김군경 군사경찰 · 1중대 1소대 원복 → 200", r.status_code == 200 and r.json()["member"]["position"]["name"] == "군사경찰" and r.json()["member"]["unit"]["id"] == 11)

        # 중대 공지 (초안으로 저장)
        r = cc.post(base + "/api/hq/notices", json={"title": "1중대 주간 훈련 안내", "body": "주간 훈련 일정을 안내합니다.", "category": "중대 공지", "published": True}, timeout=10)
        d = r.json()
        draft_id = d.get("notice", {}).get("id")
        check("notices: 중대장 작성 → 초안 저장(published=false) + 안내문", r.status_code == 200 and d["notice"]["published"] is False and d.get("published_note"), json.dumps(d, ensure_ascii=False)[:200])
        check("공개 news: 초안은 노출 안 됨 (2건 유지)", anon.get(base + "/api/public/news", timeout=10).json()["total"] == 2)
        r = cc.post(base + "/api/hq/notices", json={"title": "분류 오류", "body": "본문", "category": "없는분류"}, timeout=10)
        check("notices: 잘못된 분류 → 400 INVALID_CATEGORY", r.status_code == 400 and err_code(r)[0] == "INVALID_CATEGORY")
        check("notices: 중대장 게시(PATCH) → 403 (notice.manage 없음)", cc.patch(base + f"/api/hq/notices/{draft_id}", json={"published": True}, timeout=10).status_code == 403)

        # 상벌 추천 (중대장) → 심의는 대대장
        r = cc.post(base + "/api/hq/recommendations", json={"member_id": soldier1_member_id, "kind": "상", "reason": "훈련 우수", "detail": "소대 훈련 1위"}, timeout=10)
        rec1 = r.json().get("recommendation", {}).get("id")
        check("recommendations: 중대장 상 추천 → 200 pending", r.status_code == 200 and r.json()["recommendation"]["status"] == "pending" and r.json()["recommendation"]["kind"] == "상")
        r = cc.post(base + "/api/hq/recommendations", json={"member_id": soldier1_member_id, "kind": "중", "reason": "x"}, timeout=10)
        check("recommendations: 잘못된 구분 → 400 INVALID_KIND", r.status_code == 400 and err_code(r)[0] == "INVALID_KIND")
        r = cc.post(base + "/api/hq/recommendations", json={"member_id": soldier1_member_id, "kind": "벌", "reason": " "}, timeout=10)
        check("recommendations: 사유 공백 → 400 REASON_REQUIRED", r.status_code == 400 and err_code(r)[0] == "REASON_REQUIRED")
        check("recommendations: 중대장 심의 승인 → 403", cc.post(base + f"/api/hq/recommendations/{rec1}/approve", json={}, timeout=10).status_code == 403)

        check("company_cmd: 포인트 지급 → 403", cc.post(base + "/api/hq/points", json={"member_id": soldier1_member_id, "delta": 5, "reason": "x"}, timeout=10).status_code == 403)
        check("company_cmd: 명부 수정 → 403", cc.patch(base + f"/api/hq/members/{soldier1_member_id}", json={"note": "x"}, timeout=10).status_code == 403)
        check("company_cmd: 진급 승인 / 추천 → 403", cc.post(base + f"/api/hq/promotions/{promo1}/approve", json={}, timeout=10).status_code == 403 and cc.post(base + f"/api/hq/promotions/{promo1}/recommend", json={}, timeout=10).status_code == 403)
        check("company_cmd: 제명 → 403", cc.post(base + "/api/hq/bans", json={"member_id": 1, "reason": "x"}, timeout=10).status_code == 403)
        check("company_cmd: 감사/접속/사용자/역할 매핑 → 403", all(cc.get(base + p, timeout=10).status_code == 403 for p in ["/api/hq/audit_logs", "/api/hq/login_logs", "/api/hq/users", "/api/hq/role_mappings"]))

        # ══════════════════════════════════════════════════════════
        print("\n[5] battalion_cmd(대대장 · 최대대) — 전입 승인 · 진급 최종 승인 · 전출 · 중대장 임명 · 제명 · 공지 게시")
        bc = login_local(base, "bc1", "pass1234")
        bc_me2 = bc.get(base + "/auth/me", timeout=10).json()["user"]
        check("battalion_cmd: 로컬 로그인 → 권한 목록 확인 (중대장 전체 + 전출·진급승인·제명·공지게시·상벌심의)",
              {"transfer.approve", "promotion.approve", "ban.manage", "recommendation.review", "notice.manage", "enlistment.review", "leave.approve", "member.position.edit"} <= set(bc_me2["permissions"])
              and not ({"points.grant", "member.edit", "role.manage", "audit.view", "loginlog.view", "users.view"} & set(bc_me2["permissions"])), str(bc_me2["permissions"]))

        # 남은 전입 2건(이중대 · 최대대) 대대장 승인
        r = bc.post(base + f"/api/hq/enlistments/{cc_enl}/approve", json={"note": "1중대장 배치"}, timeout=10)
        check("enlistments: 대대장 승인(이중대 → 1중대 · 중대장) → 200 · active", r.status_code == 200 and r.json()["member"]["unit"]["slug"] == "mp_1bn_1co" and r.json()["member"]["position"]["name"] == "중대장" and r.json()["member"]["status"] == "active")
        r = bc.post(base + f"/api/hq/enlistments/{bc_enl}/approve", json={"note": "1대대장 배치"}, timeout=10)
        check("enlistments: 대대장 승인(최대대 → 제1대대 · 대대장) → 200 · active", r.status_code == 200 and r.json()["member"]["unit"]["slug"] == "mp_1bn" and r.json()["member"]["position"]["name"] == "대대장")
        el = bc.get(base + "/api/hq/enlistments", timeout=10).json()
        check("enlistments: 처리 후 대기 0건 (승인 4 · 반려 1)", el["total"] == 5 and all(x["status"] != "pending" for x in el["items"]))

        # 진급 검토/추천 (인사과 정인사) → 대대장 최종 승인
        r = hr_s.post(base + f"/api/hq/promotions/{promo1}/recommend", json={"note": "검토 완료 · 추천"}, timeout=10)
        check("hr: 진급 추천 → 200 status recommended · recommended_by=정인사", r.status_code == 200 and r.json()["promotion"]["status"] == "recommended" and r.json()["promotion"]["recommended_by"] == "정인사", json.dumps(r.json(), ensure_ascii=False)[:200])
        r = hr_s.post(base + f"/api/hq/promotions/{promo1}/recommend", json={}, timeout=10)
        check("hr: 이미 추천된 신청 재추천 → 409 INVALID_STATE", r.status_code == 409 and err_code(r)[0] == "INVALID_STATE")
        r = hr_s.post(base + f"/api/hq/promotions/{promo1}/approve", json={}, timeout=10)
        c, dd = err_code(r)
        check("hr: 진급 최종 승인 → 403 PERMISSION_DENIED (promotion.approve)", r.status_code == 403 and c == "PERMISSION_DENIED" and dd["error"].get("required_permission") == "promotion.approve", json.dumps(dd, ensure_ascii=False)[:200])
        check("hr: 진급 반려 → 403", hr_s.post(base + f"/api/hq/promotions/{promo1}/reject", json={}, timeout=10).status_code == 403)
        r = bc.post(base + f"/api/hq/promotions/{promo1}/approve", json={"note": "최종 승인"}, timeout=10)
        check("promotions: 대대장 최종 승인 (추천된 #1) → 200 approved", r.status_code == 200 and r.json()["promotion"]["status"] == "approved" and r.json()["promotion"]["reviewed_by"] == "최대대")
        m1 = bc.get(base + f"/api/hq/members/{soldier1_member_id}", timeout=10).json()["member"]
        check("promotions: 승인 반영 → 김군경 계급 일병 · 기간 1/2", m1["rank"] == "일병" and m1["period"]["steps_used"] == 1, json.dumps({"rank": m1["rank"], "period": m1["period"]}, ensure_ascii=False))
        r = bc.post(base + f"/api/hq/promotions/{promo1}/approve", json={}, timeout=10)
        check("promotions: 이미 승인된 신청 재승인 → 409 INVALID_STATE", r.status_code == 409 and err_code(r)[0] == "INVALID_STATE")
        r = bc.post(base + "/api/hq/promotions/99999/approve", json={}, timeout=10)
        check("promotions: 없는 신청 → 404 PROMOTION_NOT_FOUND", r.status_code == 404 and err_code(r)[0] == "PROMOTION_NOT_FOUND")

        # 대대장 전출 승인 (정인사)
        r = bc.post(base + f"/api/hq/leaves/{leave2}/approve", json={"note": "전출 승인"}, timeout=10)
        check("leaves: 대대장 전출 승인 → 200 · 정인사 상태 transferred", r.status_code == 200 and r.json()["leave"]["status"] == "approved" and bc.get(base + f"/api/hq/members/{hr_member_id}", timeout=10).json()["member"]["status"] == "transferred")
        r = hr_s.post(base + "/api/hq/leaves", json={"type": "휴가", "start_date": "2027-01-12", "end_date": "2027-01-13"}, timeout=10)
        check("leaves: 전출 인원 추가 신청 → 409 MEMBER_NOT_ACTIVE", r.status_code == 409 and err_code(r)[0] == "MEMBER_NOT_ACTIVE")

        # 보직 변경 (대대 범위: 중대장 임명 포함)
        r = bc.patch(base + f"/api/hq/members/{cc_member_id}/assignment", json={"position_id": 9, "unit_id": 10}, timeout=10)
        check("assignment: 대대장 → 이중대 중대장 복원(중대장 임명) → 200", r.status_code == 200 and r.json()["member"]["position"]["name"] == "중대장" and r.json()["member"]["unit"]["id"] == 10)
        r = bc.patch(base + f"/api/hq/members/{soldier1_member_id}/assignment", json={"position_id": 9, "unit_id": 13}, timeout=10)
        check("assignment: 대대장 → 김군경 2중대장 임명 → 200", r.status_code == 200 and r.json()["member"]["position"]["name"] == "중대장" and r.json()["member"]["unit"]["id"] == 13)
        check("assignment: 대대장 → 김군경 원복(군사경찰 · 1중대 1소대) → 200", bc.patch(base + f"/api/hq/members/{soldier1_member_id}/assignment", json={"position_id": 20, "unit_id": 11}, timeout=10).status_code == 200)
        r = bc.patch(base + f"/api/hq/members/{cc_member_id}/assignment", json={"position_id": 5}, timeout=10)
        check("assignment: 대대장 → 군사경찰단장(corps) 부여 → 403", r.status_code == 403 and err_code(r)[0] == "PERMISSION_DENIED")
        r = bc.patch(base + "/api/hq/members/1/assignment", json={"position_id": 20}, timeout=10)
        check("assignment: 대대장 → 玄雪(군사경찰단장) 보직 변경 → 403", r.status_code == 403 and err_code(r)[0] == "PERMISSION_DENIED")

        # 상벌 심의
        r = bc.post(base + f"/api/hq/recommendations/{rec1}/approve", json={"note": "심의 승인"}, timeout=10)
        check("recommendations: 대대장 심의 승인 (#1) → 200 approved", r.status_code == 200 and r.json()["recommendation"]["status"] == "approved" and r.json()["recommendation"]["reviewed_by"] == "최대대")
        r = cc.post(base + "/api/hq/recommendations", json={"member_id": soldier1_member_id, "kind": "벌", "reason": "지각"}, timeout=10)
        rec2 = r.json().get("recommendation", {}).get("id")
        r = bc.post(base + f"/api/hq/recommendations/{rec2}/reject", json={"note": "경고로 갈음"}, timeout=10)
        check("recommendations: 대대장 심의 반려 (#2) → 200 rejected", r.status_code == 200 and r.json()["recommendation"]["status"] == "rejected")
        check("recommendations: 이미 처리된 심의 재처리 → 409 INVALID_STATE", bc.post(base + f"/api/hq/recommendations/{rec1}/approve", json={}, timeout=10).status_code == 409)

        # 제명 · 공개 반영 · 해제
        r = bc.post(base + "/api/hq/bans", json={"member_id": cc_member_id, "reason": "규정 위반", "detail": "테스트 제명"}, timeout=10)
        ban1 = r.json().get("ban", {}).get("id")
        check("bans: 대대장 제명 등록 → 200 active · 이중대 상태 banned", r.status_code == 200 and r.json()["ban"]["status"] == "active" and bc.get(base + f"/api/hq/members/{cc_member_id}", timeout=10).json()["member"]["status"] == "banned")
        pub_bans = anon.get(base + "/api/public/bans", timeout=10).json()
        check("bans 공개: 1건 노출 (이중대 · 규정 위반)", pub_bans["total_active"] == 1 and pub_bans["items"][0]["name"] == "이중대" and pub_bans["items"][0]["reason"] == "규정 위반", json.dumps(pub_bans, ensure_ascii=False)[:200])
        lk_ban = anon.get(base + "/api/public/lookup", params={"q": "이중대"}, timeout=10).json()
        check("lookup 공개: 제명 여부 true", lk_ban["total"] == 1 and lk_ban["items"][0]["is_banned"] is True)
        r = bc.post(base + "/api/hq/bans", json={"member_id": cc_member_id, "reason": "중복"}, timeout=10)
        check("bans: 같은 인원 중복 제명 → 409 BAN_EXISTS", r.status_code == 409 and err_code(r)[0] == "BAN_EXISTS")
        r = bc.post(base + "/api/hq/bans", json={"name": "외부인 테스트", "discord_handle": "outsider#0000", "reason": "무단 침입"}, timeout=10)
        ext_ban = r.json().get("ban", {}).get("id")
        check("bans: 구성원 외 이름으로 제명 등록 → 200", r.status_code == 200 and r.json()["ban"]["member_id"] is None)
        check("bans 공개: 2건", anon.get(base + "/api/public/bans", timeout=10).json()["total_active"] == 2)
        check("bans: 제명 해제(외부인) → 200 released", bc.post(base + f"/api/hq/bans/{ext_ban}/release", json={"note": "오인 등록"}, timeout=10).json()["ban"]["status"] == "released")
        r = bc.post(base + "/api/hq/bans", json={"reason": "x"}, timeout=10)
        check("bans: 대상 없음 → 400 NAME_REQUIRED", r.status_code == 400 and err_code(r)[0] == "NAME_REQUIRED")
        r = bc.post(base + f"/api/hq/bans/{ban1}/release", json={"note": "재심 결과 해제"}, timeout=10)
        check("bans: 제명 해제(이중대) → 200 · 상태 active 복귀", r.status_code == 200 and bc.get(base + f"/api/hq/members/{cc_member_id}", timeout=10).json()["member"]["status"] == "active")
        r = bc.post(base + f"/api/hq/bans/{ban1}/release", json={}, timeout=10)
        check("bans: 이미 해제된 제명 재해제 → 409 INVALID_STATE", r.status_code == 409 and err_code(r)[0] == "INVALID_STATE")
        check("bans 공개: 해제 후 0건", anon.get(base + "/api/public/bans", timeout=10).json()["total_active"] == 0)

        # 공지 게시/삭제
        nt = bc.get(base + "/api/hq/notices", timeout=10).json()
        check("notices: 대대장 목록 3건(시드 2 + 중대 초안 1) · can_manage=true", nt["total"] == 3 and nt["can_manage"] is True, str(nt["total"]))
        r = bc.patch(base + f"/api/hq/notices/{draft_id}", json={"published": True}, timeout=10)
        check("notices: 대대장 초안 게시(PATCH) → 200", r.status_code == 200 and r.json()["notice"]["published"] is True)
        check("공개 news: 게시 후 3건", anon.get(base + "/api/public/news", timeout=10).json()["total"] == 3)
        r = bc.post(base + "/api/hq/notices", json={"title": "대대 지휘방침", "body": "제1대대 지휘방침입니다.", "category": "사단 공지", "published": True}, timeout=10)
        nid = r.json()["notice"]["id"]
        check("notices: 대대장 즉시 게시 공지 → 200 · published=true", r.status_code == 200 and r.json()["notice"]["published"] is True)
        check("공개 news: 4건", anon.get(base + "/api/public/news", timeout=10).json()["total"] == 4)
        r = bc.patch(base + f"/api/hq/notices/{nid}", json={"category": "없는분류"}, timeout=10)
        check("notices: PATCH 잘못된 분류 → 400", r.status_code == 400)
        r = bc.delete(base + f"/api/hq/notices/{nid}", timeout=10)
        check("notices: 공지 삭제 → 200 · 공개 404", r.status_code == 200 and anon.get(base + f"/api/public/news/{nid}", timeout=10).status_code == 404)
        check("notices: 없는 공지 삭제 → 404", bc.delete(base + "/api/hq/notices/99999", timeout=10).status_code == 404)

        check("battalion_cmd: 포인트 지급 → 403", bc.post(base + "/api/hq/points", json={"member_id": soldier1_member_id, "delta": 5, "reason": "x"}, timeout=10).status_code == 403)
        check("battalion_cmd: 명부 수정 → 403", bc.patch(base + f"/api/hq/members/{soldier1_member_id}", json={"note": "x"}, timeout=10).status_code == 403)
        check("battalion_cmd: 역할 매핑 / 감사 로그 / 접속 기록 / 사용자 → 403", all(bc.get(base + p, timeout=10).status_code == 403 for p in ["/api/hq/role_mappings", "/api/hq/audit_logs", "/api/hq/login_logs", "/api/hq/users"]))

        # ══════════════════════════════════════════════════════════
        print("\n[6] hr(인사과 · 정인사) — 포인트 200P 한도 · 명부 수정 · 진급 검토/추천 (승인·전입승인은 403)")
        hr = login_local(base, "hr1", "pass1234")
        me_hr = hr.get(base + "/auth/me", timeout=10).json()["user"]
        check("hr: 권한 목록 = 포인트·명부수정·진급추천·명부조회", set(me_hr["permissions"]) == {
            "enlistment.apply", "leave.apply", "promotion.apply", "roster.view", "member.edit",
            "points.view", "points.grant", "promotion.review", "settlement.view_all"}, str(me_hr["permissions"]))
        members = hr.get(base + "/api/hq/members", timeout=10).json()
        check("hr: members 6명 · 포인트 포함", members["total"] == 6 and "points" in members["items"][0], str(members["total"]))
        md = hr.get(base + "/api/hq/members/1", timeout=10).json()["member"]
        check("hr: members/1 상세 = 玄雪 · 중령 · 군사경찰단장 · 기간 0/2", md["rank"] == "중령" and md["position"]["name"] == "군사경찰단장" and md["period"]["steps_used"] == 0)
        check("hr: members/999 → 404", hr.get(base + "/api/hq/members/999", timeout=10).status_code == 404)

        r = hr.patch(base + f"/api/hq/members/{soldier2_member_id}", json={"note": "전입 반려 — 2소대 정원 마감", "server_tag": "ROKA"}, timeout=10)
        check("hr: PATCH member (박일병 명부 수정) → 200", r.status_code == 200 and r.json()["member"]["note"].startswith("전입 반려") and r.json()["member"]["server_tag"] == "ROKA")
        r = hr.patch(base + f"/api/hq/members/{soldier2_member_id}", json={"rank": "일병"}, timeout=10)
        check("hr: 계급 수정(이병→일병) → 200", r.status_code == 200 and r.json()["member"]["rank"] == "일병")
        check("hr: 계급 원복(이병) → 200", hr.patch(base + f"/api/hq/members/{soldier2_member_id}", json={"rank": "이병"}, timeout=10).status_code == 200)
        r = hr.patch(base + f"/api/hq/members/{soldier2_member_id}", json={"rank": "원수"}, timeout=10)
        check("hr: 잘못된 계급 → 400 INVALID_RANK", r.status_code == 400 and err_code(r)[0] == "INVALID_RANK")
        r = hr.patch(base + f"/api/hq/members/{soldier2_member_id}", json={}, timeout=10)
        check("hr: 빈 본문 → 400 NO_CHANGES", r.status_code == 400 and err_code(r)[0] == "NO_CHANGES")
        r = hr.patch(base + f"/api/hq/members/{soldier1_member_id}/assignment", json={"position_id": 20}, timeout=10)
        check("hr: 보직 변경 → 403 PERMISSION_DENIED (member.position.edit)", r.status_code == 403 and err_code(r)[0] == "PERMISSION_DENIED")

        # 포인트 일일 200P 한도 (김군경)
        r = hr.post(base + "/api/hq/points", json={"member_id": soldier1_member_id, "delta": 150, "reason": "테스트 활동", "category": "활동"}, timeout=10)
        d = r.json()
        check("points: +150P 지급 → 200 · 잔여 50P", r.status_code == 200 and d["summary"]["today_granted"] == 150 and d["summary"]["remaining_today"] == 50, json.dumps(d, ensure_ascii=False)[:200])
        r = hr.post(base + "/api/hq/points", json={"member_id": soldier1_member_id, "delta": 60, "reason": "한도 초과 시도", "category": "활동"}, timeout=10)
        code, data = err_code(r)
        check("points: +60P → 409 DAILY_POINT_LIMIT_EXCEEDED (200P 한도)", r.status_code == 409 and code == "DAILY_POINT_LIMIT_EXCEEDED" and data["error"]["today_granted"] == 150 and data["error"]["remaining_today"] == 50, json.dumps(data, ensure_ascii=False))
        r = hr.post(base + "/api/hq/points", json={"member_id": soldier1_member_id, "delta": 50, "reason": "한도 정확히 채움", "category": "훈련"}, timeout=10)
        check("points: +50P → 200 (정확히 200P)", r.status_code == 200 and r.json()["summary"]["today_granted"] == 200 and r.json()["summary"]["remaining_today"] == 0)
        r = hr.post(base + "/api/hq/points", json={"member_id": soldier1_member_id, "delta": 1, "reason": "초과", "category": "활동"}, timeout=10)
        check("points: +1P → 409 (한도 소진)", r.status_code == 409 and err_code(r)[0] == "DAILY_POINT_LIMIT_EXCEEDED")
        r = hr.post(base + "/api/hq/points", json={"member_id": soldier1_member_id, "delta": -30, "reason": "차감 테스트", "category": "활동"}, timeout=10)
        check("points: -30P 차감 → 200 · 분류 '차감' · 잔액 170P", r.status_code == 200 and r.json()["entry"]["category"] == "차감" and r.json()["summary"]["total"] == 170, json.dumps(r.json(), ensure_ascii=False)[:200])
        r = hr.post(base + "/api/hq/points", json={"member_id": soldier1_member_id, "delta": 201, "reason": "일회 초과", "category": "활동"}, timeout=10)
        check("points: 1회 201P → 400 INVALID_DELTA", r.status_code == 400 and err_code(r)[0] == "INVALID_DELTA")
        check("points: delta 0 → 400", hr.post(base + "/api/hq/points", json={"member_id": 1, "delta": 0, "reason": "0"}, timeout=10).status_code == 400)
        r = hr.post(base + "/api/hq/points", json={"member_id": 1, "delta": 10, "reason": " ", "category": "활동"}, timeout=10)
        check("points: 사유 공백 → 400 REASON_REQUIRED", r.status_code == 400 and err_code(r)[0] == "REASON_REQUIRED")
        r = hr.post(base + "/api/hq/points", json={"member_id": 1, "delta": 10, "reason": "분류 오류", "category": "없는분류"}, timeout=10)
        check("points: 잘못된 분류 → 400 INVALID_CATEGORY", r.status_code == 400 and err_code(r)[0] == "INVALID_CATEGORY")
        r = hr.post(base + "/api/hq/points", json={"member_id": 999, "delta": 10, "reason": "x"}, timeout=10)
        check("points: 없는 인원 → 404 MEMBER_NOT_FOUND", r.status_code == 404 and err_code(r)[0] == "MEMBER_NOT_FOUND")
        pl = hr.get(base + "/api/hq/points", params={"member_id": soldier1_member_id}, timeout=10).json()
        check("points 목록: 김군경 3건 · 오늘 200P · 잔액 170P", pl["total"] == 3 and pl["summary"]["today_granted"] == 200 and pl["summary"]["total"] == 170 and pl["granted_today_total"] == 200, json.dumps(pl["summary"]))

        # 진급 목록 (hr · 전체 조회)
        plist = hr.get(base + "/api/hq/promotions", timeout=10).json()
        check("hr: 진급 목록 전체 조회 (1건 approved · period_id · 19계급)", plist["total"] == 1 and plist["items"][0]["status"] == "approved" and plist["period_id"].count("-W") == 1 and len(plist["rank_ladder"]) == 19)
        check("hr: 추천된 신청은 추천자·추천 메모가 기록됨", plist["items"][0]["recommended_by"] == "정인사" and plist["items"][0]["recommend_note"] == "검토 완료 · 추천")

        # hr 대리 진급 신청 검증 (김군경 일병 → 1/2 사용)
        r = hr.post(base + "/api/hq/promotions", json={"member_id": soldier1_member_id, "to_rank": "상병", "reason": "1단계 추가"}, timeout=10)
        d = r.json()
        prom_y = d.get("promotion", {}).get("id")
        check("promotions: 김군경 일병→상병 신청 → 200 (사용 2/2 · 잔여 0)", r.status_code == 200 and d["promotion"]["steps"] == 1 and d["period_steps_used"] == 2 and d["period_steps_remaining"] == 0, json.dumps(d, ensure_ascii=False)[:200])
        r = hr.post(base + "/api/hq/promotions", json={"member_id": soldier1_member_id, "to_rank": "상병"}, timeout=10)
        check("promotions: 대기 중 중복 → 409 PROMOTION_PENDING", r.status_code == 409 and err_code(r)[0] == "PROMOTION_PENDING")
        r = hr.post(base + "/api/hq/promotions", json={"member_id": soldier1_member_id, "to_rank": "병장"}, timeout=10)
        check("promotions: 대기 중 재신청 → 409 PROMOTION_PENDING (대기 검사 우선)", r.status_code == 409 and err_code(r)[0] == "PROMOTION_PENDING", r.text[:200])
        r = hr.post(base + "/api/hq/promotions", json={"member_id": soldier2_member_id, "to_rank": "일병"}, timeout=10)
        check("promotions: 전입 대기 인원(박일병) → 409 MEMBER_NOT_ACTIVE", r.status_code == 409 and err_code(r)[0] == "MEMBER_NOT_ACTIVE")
        r = hr.post(base + "/api/hq/promotions", json={"member_id": hr_member_id, "to_rank": "일병"}, timeout=10)
        check("promotions: 전출 인원(정인사) → 409 MEMBER_NOT_ACTIVE", r.status_code == 409 and err_code(r)[0] == "MEMBER_NOT_ACTIVE")
        r = hr.post(base + "/api/hq/promotions", json={"member_id": 999, "to_rank": "일병"}, timeout=10)
        check("promotions: 없는 인원 → 404 MEMBER_NOT_FOUND", r.status_code == 404 and err_code(r)[0] == "MEMBER_NOT_FOUND")

        check("hr: 전입 승인 → 403 PERMISSION_DENIED (enlistment.review)", err_code(hr.post(base + f"/api/hq/enlistments/{cc_enl}/approve", json={}, timeout=10))[0] == "PERMISSION_DENIED")
        check("hr: 휴가 승인 → 403", hr.post(base + f"/api/hq/leaves/{leave1}/approve", json={}, timeout=10).status_code == 403)
        check("hr: 제명 조회 → 403", hr.get(base + "/api/hq/bans", timeout=10).status_code == 403)
        check("hr: 공지 조회 → 403 (notice.write 없음)", hr.get(base + "/api/hq/notices", timeout=10).status_code == 403)
        check("hr: 상벌 추천 → 403", hr.post(base + "/api/hq/recommendations", json={"member_id": soldier1_member_id, "kind": "상", "reason": "x"}, timeout=10).status_code == 403)
        check("hr: 감사 로그 / 역할 매핑 / 사용자 → 403", all(hr.get(base + p, timeout=10).status_code == 403 for p in ["/api/hq/audit_logs", "/api/hq/login_logs", "/api/hq/users", "/api/hq/role_mappings"]))

        # 반려로 한도 회복 + 2단계 점프 + 3단계 거부 + 추천→승인 사이클
        r = bc.post(base + f"/api/hq/promotions/{prom_y}/reject", json={"note": "기간 내 조정"}, timeout=10)
        check("promotions: 대대장 반려 (#y) → 200 rejected", r.status_code == 200 and r.json()["promotion"]["status"] == "rejected")
        r = hr.post(base + "/api/hq/promotions", json={"member_id": soldier1_member_id, "to_rank": "병장", "reason": "2단계 점프 시도"}, timeout=10)
        check("promotions: 반려 후에도 사용 1 + 2단계 요청 = 한도 초과 → 409 PROMOTION_STEP_LIMIT", r.status_code == 409 and err_code(r)[0] == "PROMOTION_STEP_LIMIT", r.text[:200])
        # 일병→상병 재신청 → 승인
        r = hr.post(base + "/api/hq/promotions", json={"member_id": soldier1_member_id, "to_rank": "상병", "reason": "1단계 재신청"}, timeout=10)
        d = r.json()
        prom_y2 = d.get("promotion", {}).get("id")
        check("promotions: 반려 후 한도 회복 → 김군경 일병→상병 재신청 200 (사용 2/2)", r.status_code == 200 and d["period_steps_used"] == 2 and d["period_steps_remaining"] == 0, json.dumps(d, ensure_ascii=False)[:200])
        check("promotions: 대대장 승인 (#y2) → 200 · 김군경 상병", bc.post(base + f"/api/hq/promotions/{prom_y2}/approve", json={}, timeout=10).status_code == 200 and bc.get(base + f"/api/hq/members/{soldier1_member_id}", timeout=10).json()["member"]["rank"] == "상병")
        r = hr.post(base + "/api/hq/promotions", json={"member_id": soldier1_member_id, "to_rank": "병장"}, timeout=10)
        c, dd = err_code(r)
        check("promotions: 기간당 2단계 초과 → 409 PROMOTION_STEP_LIMIT (used 2 + 요청 1)", r.status_code == 409 and c == "PROMOTION_STEP_LIMIT" and dd["error"]["used"] == 2 and dd["error"]["max_steps"] == 2 and dd["error"]["requested_steps"] == 1, json.dumps(dd, ensure_ascii=False))
        r = hr.post(base + "/api/hq/promotions", json={"member_id": soldier1_member_id, "to_rank": "일병"}, timeout=10)
        check("promotions: 역순 계급 → 400 INVALID_RANK_ORDER", r.status_code == 400 and err_code(r)[0] == "INVALID_RANK_ORDER")

        # 2단계 점프: 이중대(이병) → 상병
        r = hr.post(base + "/api/hq/promotions", json={"member_id": cc_member_id, "to_rank": "상병", "reason": "2단계 점프"}, timeout=10)
        d = r.json()
        prom_w = d.get("promotion", {}).get("id")
        check("promotions: 이중대 이병→상병 (2단계) → 200 · 잔여 0", r.status_code == 200 and d["promotion"]["steps"] == 2 and d["period_steps_remaining"] == 0, json.dumps(d, ensure_ascii=False)[:200])
        r = hr.post(base + "/api/hq/promotions", json={"member_id": cc_member_id, "to_rank": "병장"}, timeout=10)
        check("promotions: 3단계 점프는 400 TOO_MANY_STEPS", r.status_code == 400 and err_code(r)[0] == "TOO_MANY_STEPS")
        r = hr.post(base + "/api/hq/promotions", json={"member_id": cc_member_id, "from_rank": "일병", "to_rank": "일병"}, timeout=10)
        check("promotions: 시작 계급 불일치 → 409 RANK_MISMATCH", r.status_code == 409 and err_code(r)[0] == "RANK_MISMATCH")
        r = hr.post(base + "/api/hq/promotions", json={"member_id": cc_member_id, "to_rank": "원수"}, timeout=10)
        check("promotions: 19계급 밖(to 원수) → 400 INVALID_RANK", r.status_code == 400 and err_code(r)[0] == "INVALID_RANK")
        check("promotions: 대대장 반려 (#w) → 200", bc.post(base + f"/api/hq/promotions/{prom_w}/reject", json={"note": "다음 기간으로"}, timeout=10).status_code == 200)

        # 玄雪(중령) 진급: 인사과 신청 → 대대장 승인 → 기간 한도 검증
        r = hr.post(base + "/api/hq/promotions", json={"member_id": 1, "to_rank": "대령", "reason": "지휘 유공"}, timeout=10)
        prom_x = r.json().get("promotion", {}).get("id")
        check("promotions: 玄雪 중령→대령 신청 → 200", r.status_code == 200 and r.json()["promotion"]["steps"] == 1)
        r = bc.post(base + f"/api/hq/promotions/{prom_x}/approve", json={"note": "최종 승인"}, timeout=10)
        check("promotions: 대대장 최종 승인 (玄雪 → 대령) → 200 · 반영", r.status_code == 200 and ad.get(base + "/api/hq/members/1", timeout=10).json()["member"]["rank"] == "대령")
        r = hr.post(base + "/api/hq/promotions", json={"member_id": 1, "to_rank": "소장", "reason": "2단계 시도"}, timeout=10)
        c, dd = err_code(r)
        check("promotions: 한도 초과 (사용 1 + 요청 2) → 409 PROMOTION_STEP_LIMIT", r.status_code == 409 and c == "PROMOTION_STEP_LIMIT" and dd["error"]["used"] == 1 and dd["error"]["requested_steps"] == 2, json.dumps(dd, ensure_ascii=False))
        r = hr.post(base + "/api/hq/promotions", json={"member_id": 1, "to_rank": "준장", "reason": "1단계"}, timeout=10)
        d = r.json()
        prom_x2 = d.get("promotion", {}).get("id")
        check("promotions: 玄雪 대령→준장 신청 → 200 (사용 2/2)", r.status_code == 200 and d["period_steps_used"] == 2 and d["period_steps_remaining"] == 0)
        check("promotions: 대대장 승인 (玄雪 → 준장) → 200", bc.post(base + f"/api/hq/promotions/{prom_x2}/approve", json={}, timeout=10).status_code == 200 and ad.get(base + "/api/hq/members/1", timeout=10).json()["member"]["rank"] == "준장")
        r = hr.post(base + "/api/hq/promotions", json={"member_id": 1, "to_rank": "소장"}, timeout=10)
        check("promotions: 玄雪 준장→소장 → 409 PROMOTION_STEP_LIMIT (기간 소진)", r.status_code == 409 and err_code(r)[0] == "PROMOTION_STEP_LIMIT")
        # 계급 미부여 인원
        check("hr: 박일병 계급 해제 → 200", hr.patch(base + f"/api/hq/members/{soldier2_member_id}", json={"rank": None}, timeout=10).status_code == 200)
        r = hr.post(base + "/api/hq/promotions", json={"member_id": soldier2_member_id, "to_rank": "일병"}, timeout=10)
        check("promotions: 계급 미부여 인원 → 409 RANK_NOT_SET", r.status_code == 409 and err_code(r)[0] == "RANK_NOT_SET")
        check("hr: 박일병 계급 복원(이병) → 200", hr.patch(base + f"/api/hq/members/{soldier2_member_id}", json={"rank": "이병"}, timeout=10).status_code == 200)
        r = hr.post(base + "/api/hq/promotions", json={"member_id": soldier2_member_id, "to_rank": "일병"}, timeout=10)
        check("promotions: 전입 대기 인원 → 409 MEMBER_NOT_ACTIVE", r.status_code == 409 and err_code(r)[0] == "MEMBER_NOT_ACTIVE")

        # ══════════════════════════════════════════════════════════
        print("\n[7] admin(총관리자) — 전체 권한 · 결산 · 감사/접속 로그 · 사용자 · 최종 확인")
        sm = ad.get(base + "/api/hq/summary", timeout=10).json()
        st = sm["stats"]
        check("summary: 총 인원 6 · 전입 대기 1(박일병) · 재적 3 · 휴가 1(김군경) · 전출 1(정인사) · 제명 0",
              (st["members_total"], st["members_pending"], st["members_active"], st["members_vacation"], st["members_transferred"], st["members_banned"]) == (6, 1, 3, 1, 1, 0), json.dumps(st))
        check("summary: 대기 전입 0 · 대기 진급 0 · 대기 휴가 0 · 대기 상벌 0 · 유효 제명 0",
              (st["pending_enlistments"], st["pending_promotions"], st["pending_leaves"], st["pending_recommendations"], st["active_bans"]) == (0, 0, 0, 0, 0), json.dumps(st))
        check("summary: 오늘 지급 포인트 200P · 보직 충원 5/24 (군사경찰단장·대대장·인사과장·중대장·군사경찰)",
              st["points_granted_today"] == 200 and st["positions_filled"] == 5, json.dumps(st))
        check("summary: 최근 감사 로그 포함", len(sm["recent_audit"]) > 0)

        sc = ad.get(base + "/api/hq/settlement/current", timeout=10).json()
        r1 = [m for m in sc["members"] if m["member_id"] == 1][0]
        r2 = [m for m in sc["members"] if m["member_id"] == soldier1_member_id][0]
        check("settlement: 인원 6명", len(sc["members"]) == 6)
        check("settlement: 玄雪 기간 승인 2 · 사용 2/2 · 잔여 0", r1["steps_approved"] == 2 and r1["steps_used"] == 2 and r1["steps_remaining"] == 0, json.dumps(r1, ensure_ascii=False))
        check("settlement: 김군경 기간 승인 2(일병·상병 각 1단계) · 사용 2/2 · 잔여 0", r2["steps_approved"] == 2 and r2["steps_used"] == 2 and r2["steps_remaining"] == 0, json.dumps(r2, ensure_ascii=False))
        check("settlement: 1차/2차 state 값 유효", all(s["state"] in ("passed", "upcoming") for s in sc["settlement"]["settlements"]))

        au = ad.get(base + "/api/hq/audit_logs", params={"limit": 400}, timeout=10).json()
        actions = {a["action"] for a in au["items"]}
        need = {"auth.register", "auth.login.local", "auth.login.demo", "auth.consent", "user.tier.update", "role_mapping.update",
                "points.grant", "points.deduct", "promotion.request", "promotion.recommend", "promotion.approve", "promotion.reject",
                "enlistment.request", "enlistment.approve", "enlistment.reject", "leave.request", "leave.approve",
                "recommendation.create", "recommendation.approve", "recommendation.reject", "ban.create", "ban.release",
                "member.update", "member.assignment.update", "notice.create", "notice.update", "notice.delete"}
        missing = need - actions
        check("audit_logs: 주요 작업 27종 모두 기록", not missing, f"누락: {missing}")
        au_f = ad.get(base + "/api/hq/audit_logs", params={"action": "promotion"}, timeout=10).json()
        check("audit_logs: action 필터 'promotion'", au_f["total"] >= 8 and all("promotion" in a["action"] for a in au_f["items"]))
        au_e = ad.get(base + "/api/hq/audit_logs", params={"action": "enlistment"}, timeout=10).json()
        check("audit_logs: 전입 승인 감사 기록에 부대·보직·계급 포함", any(a["action"] == "enlistment.approve" and "1중대 1소대" in (a["detail"] or "") and "군사경찰" in (a["detail"] or "") for a in au_e["items"]), json.dumps(au_e["items"][:1], ensure_ascii=False)[:300])
        au_r = ad.get(base + "/api/hq/audit_logs", params={"action": "auth.register"}, timeout=10).json()
        check("audit_logs: 회원가입 5건 기록", len(au_r["items"]) == 5 and all(x["action"] == "auth.register" for x in au_r["items"]), str(len(au_r["items"])))

        ll = ad.get(base + "/api/hq/login_logs", timeout=10).json()
        ll_actions = {x["action"] for x in ll["items"]}
        check("login_logs: register·login·consent·login_failed·logout 기록", {"register", "login", "consent", "login_failed"} <= ll_actions and ll["total"] >= 10, str(ll_actions))
        check("login_logs: IP·기기(User-Agent) 저장", any(x["ip"] for x in ll["items"]) and any(x["user_agent"] for x in ll["items"]))

        us = ad.get(base + "/api/hq/users", timeout=10).json()
        tiers = {u["username"]: u["tier"] for u in us["items"]}
        check("users: 7계정 티어 = admin 2(玄雪 demo_admin·ggcro101) · hr 1 · company_cmd 1 · battalion_cmd 1 · member 2",
              us["total"] == 7 and tiers == {"demo_admin": "admin", "ggcro101": "admin", "soldier1": "member", "soldier2": "member", "hr1": "hr", "cc1": "company_cmd", "bc1": "battalion_cmd"}, str(tiers))

        # 총관리자 전체 권한 실증
        r = ad.post(base + "/api/hq/points", json={"member_id": soldier2_member_id, "delta": 10, "reason": "총관리자 테스트", "category": "근무"}, timeout=10)
        check("admin: 포인트 지급 → 200 (오늘 합계 210P)", r.status_code == 200 and ad.get(base + "/api/hq/points", timeout=10).json()["granted_today_total"] == 210)
        check("admin: 명부 수정 → 200", ad.patch(base + f"/api/hq/members/{soldier1_member_id}", json={"note": "총관리자 메모"}, timeout=10).status_code == 200)
        check("admin: 보직 변경(전체 범위 · 전입 대기 인원 배정) → 200", ad.patch(base + f"/api/hq/members/{soldier2_member_id}/assignment", json={"position_id": 20, "unit_id": 12}, timeout=10).status_code == 200)
        check("admin: GET /hq → 200", ad.get(base + "/hq", timeout=10).status_code == 200)
        check("로그인 상태에서 GET /login → /hq 리다이렉트", ad.get(base + "/login", allow_redirects=False, timeout=10).status_code in (302, 307))

        # ── ZERO-LEAK UI: 역할별 /hq HTML 에 권한 없는 탭·패널이 아예 렌더링되지 않음 ──
        all_tabs = ["overview", "myinfo", "settlement", "enlistments", "promotions", "leaves", "members",
                    "points", "recommendations", "bans", "notices", "roles", "users", "audit", "loginlogs"]
        role_tabs = {
            "member": (member, ["myinfo", "enlistments", "promotions", "leaves"]),
            "hr": (hr, ["myinfo", "enlistments", "promotions", "leaves", "points", "members"]),
            "company_cmd": (cc, ["myinfo", "enlistments", "promotions", "leaves", "members", "notices", "recommendations"]),
            "battalion_cmd": (bc, ["myinfo", "enlistments", "promotions", "leaves", "members", "notices", "recommendations", "bans"]),
            "admin": (ad, all_tabs),
        }
        for tier_name, (sess, allowed) in role_tabs.items():
            resp = sess.get(base + "/hq", timeout=10)
            html = resp.text
            forbidden = [t for t in all_tabs if t not in allowed]
            ok_allowed = all((f'data-tab="{t}"' in html and f'id="panel-{t}"' in html) for t in allowed)
            ok_forbidden = all((f'data-tab="{t}"' not in html and f'id="panel-{t}"' not in html) for t in forbidden)
            check(f"ZERO-LEAK {tier_name}: /hq 200 · 허용 탭 {len(allowed)}개만 렌더 · 금지 탭 {len(forbidden)}개 없음",
                  resp.status_code == 200 and ok_allowed and ok_forbidden,
                  f"allowed={ok_allowed} forbidden={ok_forbidden}")
            no_lock = all(k not in html for k in ["lock-chip", "🔒", "권한 필요", "권한 없음"])
            check(f"ZERO-LEAK {tier_name}: 자물쇠·'권한 필요' 표시 없음", no_lock)
        member_html = member.get(base + "/hq", timeout=10).text
        check("ZERO-LEAK member: 관리 메뉴명(포인트 관리·인원 명부·역할·권한·감사 로그·접속 기록·사용자 계정·제명 관리·공지 관리) 없음",
              all(w not in member_html for w in ["포인트 관리", "인원 명부", "역할·권한", "감사 로그", "접속 기록", "사용자 계정", "제명 관리", "공지 관리", "전입 심사", "진급 검토"]))
        hr_html = hr.get(base + "/hq", timeout=10).text
        check("ZERO-LEAK hr: 전입 심사·휴가 승인·전출 승인·제명·공지·감사·역할·사용자 계정 없음",
              all(w not in hr_html for w in ["전입 심사", "휴가 관리", "전출 승인", "제명 관리", "공지 관리", "감사 로그", "역할·권한", "사용자 계정", "접속 기록"]))
        cc_html = cc.get(base + "/hq", timeout=10).text
        check("ZERO-LEAK company_cmd: 전출 승인·진급 최종 승인·제명·감사·역할·사용자 계정 없음",
              all(w not in cc_html for w in ["진급 최종 승인", "제명 관리", "감사 로그", "역할·권한", "사용자 계정", "접속 기록"]))
        bc_html = bc.get(base + "/hq", timeout=10).text
        check("ZERO-LEAK battalion_cmd: 역할·권한·감사 로그·접속 기록·사용자 계정 없음",
              all(w not in bc_html for w in ["역할·권한", "감사 로그", "접속 기록", "사용자 계정", "roleMappingRoot", "auditTable", "usersTable"]))
        admin_html = ad.get(base + "/hq", timeout=10).text
        check("ZERO-LEAK admin: 전체 15개 탭(역할·권한·사용자 계정·감사 로그·접속 기록 포함) + 비밀번호 변경 모달",
              all(f'data-tab="{t}"' in admin_html for t in all_tabs) and 'id="pwModal"' in admin_html and 'id="pwForm"' in admin_html)

        check("admin: logout → ok", ad.post(base + "/auth/logout", timeout=10).json().get("ok") is True)
        check("admin 로그아웃 후 audit_logs → 401", ad.get(base + "/api/hq/audit_logs", timeout=10).status_code == 401)

        # ══════════════════════════════════════════════════════════
        print("\n[8] 정적 자산 · 모션·사운드(fx.js) · 브랜딩 · Jinja 렌더 검증")
        for asset in ["/static/css/style.css", "/static/js/fx.js", "/static/js/common.js", "/static/js/hq.js",
                      "/static/js/home.js", "/static/js/login.js", "/static/js/register.js", "/static/js/org.js",
                      "/static/js/guide.js", "/static/js/lookup.js", "/static/js/news.js", "/static/js/unit.js",
                      "/static/js/consent.js", "/static/js/news_detail.js", "/static/img/favicon.svg"]:
            check(f"GET {asset} → 200", anon.get(base + asset, timeout=10).status_code == 200)

        fx_js = anon.get(base + "/static/js/fx.js", timeout=10).text
        css = anon.get(base + "/static/css/style.css", timeout=10).text
        check("fx.js: Web Audio AudioContext 가드(window.AudioContext || webkitAudioContext + try/catch)", "window.AudioContext || window.webkitAudioContext" in fx_js and "try {" in fx_js)
        check("fx.js: 효과음 종류 (click·login·point·approve·reject·denied·error)", all(k in fx_js for k in ["click:", "login:", "point:", "approve:", "reject:", "denied:", "error:"]))
        check("fx.js: 음소거 토글 localStorage 'army-hr-sfx' 저장", "army-hr-sfx" in fx_js and "sfxToggle" in fx_js and "localStorage.setItem" in fx_js)
        check("fx.js: 승인 도장 스탬프 · 쉐이크 · 카운트업 · 스태거 · 펄스", all(k in fx_js for k in ["fx-stamp-overlay", "fx-stamp-seal", "fx-shake", "countUp", "stagger", "pulse"]))
        check("style.css: 스탬프 쾅 · 쉐이크 · 스태거 · 타이머 펄스 · 페이지 진입 키프레임", all(k in css for k in ["@keyframes fx-stamp-slam", "@keyframes fx-shake-kf", "@keyframes fx-stagger-in", "@keyframes fx-timer-pulse", "@keyframes fx-page-in"]))
        check("style.css: 5단계 티어 칩(tier-hr·company_cmd·battalion_cmd) · 계급장 뱃지", all(k in css for k in [".tier-hr", ".tier-company_cmd", ".tier-battalion_cmd", ".rank-badge", ".rank-insignia"]))
        base_html = anon.get(base + "/", timeout=10).text
        check("base.html: 상단 음소거 토글 버튼(id=sfxToggle) + fx.js 로드", 'id="sfxToggle"' in base_html and "/static/js/fx.js" in base_html)
        check("base.html: 대한민국 육군 인사행정체계 브랜드 + 비공식 고지", "대한민국 육군 인사행정체계" in base_html and "비공식 인사행정 도구" in base_html)
        check("공개 홈: 보직 24종 안내 · 구 브랜드(국제평화지원단) 잔존 없음", "24종" in base_html and "국제평화지원단" not in base_html)

        for path in ["/", "/news", "/news/1", "/guide", "/org", "/units/mp", "/lookup", "/login", "/register", "/terms", "/terms?tab=privacy"]:
            page = anon.get(base + path, timeout=10).text
            check(f"렌더된 {path}: 미치환 Jinja 없음 · 외부 CDN 없음", "{{" not in page and "{%" not in page and "http://" not in page and "https://" not in page)
        for path in ["/", "/guide", "/lookup", "/login", "/register"]:
            page = anon.get(base + path, timeout=10).text
            check(f"{path}: 국제평화지원단(구 브랜드) 잔존 없음", "국제평화지원단" not in page)

        # ══════════════════════════════════════════════════════════
        print("\n[9] 보안 업데이트 — DEMO_MODE 기본 false · ADMIN_PASSWORD 로컬 총관리자 · 비밀번호 변경")
        ADMIN_PW = "SmokeAdmin!2026"
        NEW_PW = "ChangedAdmin!2026"
        p2, base2, lf2, lp2 = start_aux_server(tmpdir, "aux_admin", {"ADMIN_PASSWORD": ADMIN_PW})
        try:
            check("보조 서버①(ADMIN_PASSWORD, DEMO_MODE 미지정) 기동", wait_ready(base2, p2), lp2.read_text(encoding="utf-8")[-500:] if lp2.exists() else "")
            a2 = requests.Session()
            hz = a2.get(base2 + "/healthz", timeout=10).json()
            check("DEMO_MODE 기본값 false (환경변수 미지정 시)", hz.get("demo_mode") is False, str(hz))
            lg_html = a2.get(base2 + "/login", timeout=10).text
            check("DEMO_MODE=false /login: 데모 버튼·DEMO 문구 없음", "data-demo-tier" not in lg_html and "DEMO" not in lg_html and "데모 총관리자" not in lg_html)
            r = a2.post(base2 + "/api/auth/demo", json={"tier": "admin"}, timeout=10)
            check("DEMO_MODE=false POST /api/auth/demo → 403 DEMO_DISABLED", r.status_code == 403 and err_code(r)[0] == "DEMO_DISABLED", str(r.status_code))
            r = a2.post(base2 + "/auth/demo", json={"tier": "admin"}, timeout=10)
            check("DEMO_MODE=false POST /auth/demo → 403 DEMO_DISABLED", r.status_code == 403 and err_code(r)[0] == "DEMO_DISABLED", str(r.status_code))
            r = a2.post(base2 + "/api/auth/login", json={"login_id": "ggcro101", "password": "wrong-password"}, timeout=10)
            check("ADMIN 로그인: 틀린 비밀번호 → 401 INVALID_CREDENTIALS", r.status_code == 401 and err_code(r)[0] == "INVALID_CREDENTIALS", str(r.status_code))
            s2 = requests.Session()
            r = s2.post(base2 + "/api/auth/login", json={"login_id": "ggcro101", "password": ADMIN_PW}, timeout=10)
            dj = r.json() if r.status_code == 200 else {}
            check("ADMIN 로그인: ADMIN_LOGIN_ID=ggcro101 + ADMIN_PASSWORD → 200 · admin · 25권한 · 玄雪 연결 · 동의 완료",
                  r.status_code == 200 and dj.get("user", {}).get("tier") == "admin" and len(dj.get("user", {}).get("permissions", [])) == 25
                  and dj.get("user", {}).get("linked_member_id") == 1 and dj.get("user", {}).get("display_name") == "玄雪"
                  and dj.get("redirect") == "/hq", r.text[:300])
            adm_html = s2.get(base2 + "/hq", timeout=10)
            check("ADMIN /hq: admin 전체 메뉴(역할·권한·사용자 계정·감사 로그·접속 기록) 렌더", adm_html.status_code == 200 and all(f'data-tab="{t}"' in adm_html.text for t in ["roles", "users", "audit", "loginlogs", "overview"]))
            check("ADMIN 전 권한 동작: 사용자 목록 200 · 감사 로그 200 · 역할 매핑 200",
                  s2.get(base2 + "/api/hq/users", timeout=10).status_code == 200 and s2.get(base2 + "/api/hq/audit_logs", timeout=10).status_code == 200
                  and s2.get(base2 + "/api/hq/role_mappings", timeout=10).status_code == 200)
            r = s2.post(base2 + "/api/auth/change-password", json={"current_password": "wrong", "new_password": NEW_PW}, timeout=10)
            check("change-password: 현재 비밀번호 틀림 → 401 INVALID_CURRENT_PASSWORD", r.status_code == 401 and err_code(r)[0] == "INVALID_CURRENT_PASSWORD", str(r.status_code))
            r = s2.post(base2 + "/api/auth/change-password", json={"current_password": ADMIN_PW, "new_password": "12345"}, timeout=10)
            check("change-password: 새 비밀번호 5자 → 400 WEAK_PASSWORD", r.status_code == 400 and err_code(r)[0] == "WEAK_PASSWORD", str(r.status_code))
            r = s2.post(base2 + "/api/auth/change-password", json={"current_password": ADMIN_PW, "new_password": NEW_PW}, timeout=10)
            check("change-password: 현재 비밀번호 확인 후 변경 → 200", r.status_code == 200 and r.json().get("ok") is True, r.text[:200])
            r = requests.post(base2 + "/api/auth/login", json={"login_id": "ggcro101", "password": ADMIN_PW}, timeout=10)
            check("change-password 후: 구 비밀번호 로그인 → 401", r.status_code == 401 and err_code(r)[0] == "INVALID_CREDENTIALS", str(r.status_code))
            s3 = requests.Session()
            r = s3.post(base2 + "/api/auth/login", json={"login_id": "ggcro101", "password": NEW_PW}, timeout=10)
            check("change-password 후: 새 비밀번호 로그인 → 200 · admin", r.status_code == 200 and r.json().get("user", {}).get("tier") == "admin", r.text[:200])
            check("change-password 감사 로그 auth.password_change 기록",
                  any(x["action"] == "auth.password_change" for x in s3.get(base2 + "/api/hq/audit_logs?action=password", timeout=10).json().get("items", [])))
        finally:
            try:
                p2.send_signal(signal.SIGTERM); p2.wait(timeout=8)
            except Exception:
                try: p2.kill()
                except Exception: pass
            lf2.close()

        p3, base3, lf3, lp3 = start_aux_server(tmpdir, "aux_locked", {})
        try:
            check("보조 서버②(ADMIN_PASSWORD·DEMO_MODE 모두 없음) 기동", wait_ready(base3, p3))
            r = requests.post(base3 + "/api/auth/login", json={"login_id": "ggcro101", "password": ""}, timeout=10)
            check("ADMIN_PASSWORD 미설정: 잠긴 ggcro101 계정 → 빈 비밀번호 401 (누구도 못 들어감)", r.status_code == 401, str(r.status_code))
            r = requests.post(base3 + "/api/auth/login", json={"login_id": "ggcro101", "password": "ggcro101"}, timeout=10)
            check("ADMIN_PASSWORD 미설정: 추측 비밀번호 401", r.status_code == 401, str(r.status_code))
            lf3.flush()
            check("ADMIN_PASSWORD 미설정: 서버 콘솔 경고 로그 출력", "[army-hr] 경고" in lp3.read_text(encoding="utf-8"))
            check("DEMO_MODE 미지정: /login 데모 버튼 없음", "data-demo-tier" not in requests.get(base3 + "/login", timeout=10).text)
        finally:
            try:
                p3.send_signal(signal.SIGTERM); p3.wait(timeout=8)
            except Exception:
                try: p3.kill()
                except Exception: pass
            lf3.close()

        # 검증 후 정리 상태 확인
        check("임시 DB 파일이 프로젝트 밖(temp)에 생성됨", db_path.exists() and str(db_path).startswith(str(tmpdir)))
        check("프로젝트 폴더에 data/ DB 잔여물 없음", not (ROOT / "data").exists() or not list((ROOT / "data").glob("*.db")))

    finally:
        try:
            proc.send_signal(signal.SIGTERM)
            try:
                proc.wait(timeout=8)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=5)
        except Exception:
            pass
        log_file.close()
        if proc.poll() is None:
            FAILED.append("서버 프로세스 종료 실패")
        shutil.rmtree(tmpdir, ignore_errors=True)

    print("\n" + "=" * 60)
    total = PASSED + len(FAILED)
    print(f"결과: {PASSED}/{total} 통과 · 실패 {len(FAILED)}건")
    if FAILED:
        print("실패 항목:")
        for f in FAILED:
            print("  -", f)
        exit_code = 1
    else:
        print("모든 테스트 통과 · 서버 프로세스 정상 종료 · 임시 DB 정리 완료")
    return exit_code


if __name__ == "__main__":
    sys.exit(main())
