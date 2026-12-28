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
  · 포인트 일일 지급 한도 없음(200P 초과·대량 지급 정상) · 진급 19계급 사다리 + 기간당 2단계 제한 + 인사과 추천 → 대대장 최종 승인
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
import threading
import time
import urllib.parse
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parent.parent
PASSED = 0
FAILED: list[str] = []

# DATABASE_URL 이 설정되어 있으면 Postgres(Neon) 모드로 검증한다.
# (테스트마다 격리된 스키마를 새로 만들어 실제 스키마·시드부터 전부 새로 시작한다)
PG_DSN = (os.environ.get("DATABASE_URL") or "").strip()
PG_MODE = bool(PG_DSN)
PG_SCHEMA_PREFIX = ""
PG_SCHEMAS: list[str] = []


def pg_connect(dsn: str):
    import psycopg2

    return psycopg2.connect(dsn, connect_timeout=20)


def pg_create_schema(schema: str) -> str:
    """base DATABASE_URL 에 search_path 옵션을 붙여 격리된 스키마용 DSN 을 돌려준다."""
    conn = pg_connect(PG_DSN)
    try:
        conn.autocommit = True
        with conn.cursor() as cur:
            cur.execute(f'CREATE SCHEMA IF NOT EXISTS "{schema}"')
    finally:
        conn.close()
    PG_SCHEMAS.append(schema)
    sep = "&" if "?" in PG_DSN else "?"
    return PG_DSN + sep + "options=" + urllib.parse.quote(f"-csearch_path={schema}", safe="")


def pg_drop_schemas() -> None:
    """테스트용으로 만든 격리 스키마를 정리한다 (실제 스키마·데이터는 건드리지 않음)."""
    if not PG_MODE or not PG_SCHEMAS:
        return
    try:
        conn = pg_connect(PG_DSN)
        try:
            conn.autocommit = True
            with conn.cursor() as cur:
                for schema in PG_SCHEMAS:
                    cur.execute(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE')
        finally:
            conn.close()
    except Exception:
        pass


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


OAUTH_CODES: dict = {}
OAUTH_IDS: dict = {}
_next_oauth_id = [910000000000000000]


class _RegResp:
    def __init__(self, status_code: int, data: dict, text: str = ""):
        self.status_code = status_code
        self._data = data or {}
        self.text = text or json.dumps(self._data, ensure_ascii=False)

    def json(self):
        return self._data


def _oauth_id(login_id: str) -> str:
    if login_id in OAUTH_IDS:
        return OAUTH_IDS[login_id]
    _next_oauth_id[0] += 1
    OAUTH_IDS[login_id] = str(_next_oauth_id[0])
    return OAUTH_IDS[login_id]


def discord_login(base: str, session: requests.Session, code: str, next_url: str = "/hq"):
    """Discord OAuth2 흐름 재현: /auth/discord 로 state 발급 → 가짜 Discord API 로 callback."""
    r = session.get(base + "/auth/discord", params={"next": next_url}, allow_redirects=False, timeout=10)
    loc = r.headers.get("location", "")
    state = urllib.parse.parse_qs(urllib.parse.urlparse(loc).query).get("state", [""])[0]
    r2 = session.get(base + "/auth/discord/callback", params={"code": code, "state": state},
                     allow_redirects=False, timeout=10)
    return r2


def register(base: str, login_id: str, display_name: str, password: str, unit_id: int,
             position_id: int | None = None, note: str | None = None,
             battalion: str | None = None, company: str | None = None, rank: str | None = None):
    """Discord 전용 가입 재현: Discord OAuth 로그인 → 약관 동의 → 계층형 전입 신청."""
    did = _oauth_id(login_id)
    code = f"code-{login_id}"
    OAUTH_CODES[code] = {"id": did, "username": login_id, "global_name": display_name, "avatar": None}
    s = requests.Session()
    r = discord_login(base, s, code, "/register")
    if r.status_code in (302, 307) and "/consent" in r.headers.get("location", ""):
        s.post(base + "/api/consent", json={"agree": True}, timeout=10)
    body = {"applicant_name": display_name, "desired_unit_id": unit_id}
    if position_id is not None:
        body["desired_position_id"] = position_id
    if battalion is not None:
        body["battalion"] = battalion
    if company is not None:
        body["company"] = company
    if rank is not None:
        body["desired_rank"] = rank
    if note:
        body["note"] = note
    re_ = s.post(base + "/api/hq/enlistments", json=body, timeout=10)
    user = None
    try:
        user = s.get(base + "/auth/me", timeout=10).json().get("user")
    except Exception:
        pass
    if re_.status_code == 200:
        j = re_.json()
        data = {
            "ok": True, "user": user, "member_id": j.get("member_id"),
            "enlistment_id": (j.get("enlistment") or {}).get("id"),
            "enlistment": j.get("enlistment"),
            "redirect": "/consent?next=/hq",
        }
        return s, _RegResp(200, data)
    try:
        data = re_.json()
    except ValueError:
        data = {}
    return s, _RegResp(re_.status_code, data, re_.text)


def login_discord_user(base: str, login_id: str, consent: bool = True) -> requests.Session:
    code = f"code-{login_id}"
    assert code in OAUTH_CODES, f"no oauth code for {login_id}"
    s = requests.Session()
    r = discord_login(base, s, code, "/hq")
    if consent and r.status_code in (302, 307) and "/consent" in r.headers.get("location", ""):
        s.post(base + "/api/consent", json={"agree": True}, timeout=10)
    return s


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
    for k in ["DEMO_MODE", "ADMIN_PASSWORD", "ADMIN_PASSWORD_HASH", "ADMIN_LOGIN_ID",
              "DISCORD_BOT_TOKEN", "SITE_URL", "DISCORD_DM_MOCK_FILE", "DISCORD_API_BASE", "DATABASE_URL"]:
        env.pop(k, None)
    env.update({
        "DB_PATH": str(db_path),
        "DATABASE_URL": pg_create_schema(f"{PG_SCHEMA_PREFIX}_{name}") if PG_MODE else "",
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


def read_dm_log(path: Path) -> list[dict]:
    """모의 DM 훅 파일(DISCORD_DM_MOCK_FILE) — JSONL 한 줄 = 발송 1건."""
    if not path.exists():
        return []
    out: list[dict] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            out.append(json.loads(line))
        except ValueError:
            pass
    return out


def wait_dm_log(path: Path, count: int, timeout: float = 5.0) -> list[dict]:
    deadline = time.time() + timeout
    while time.time() < deadline:
        items = read_dm_log(path)
        if len(items) >= count:
            return items
        time.sleep(0.05)
    return read_dm_log(path)


def main() -> int:
    global PG_SCHEMA_PREFIX
    tmpdir = Path(tempfile.mkdtemp(prefix="army_hr_test_"))
    db_path = tmpdir / "test_army_hr.db"
    port = free_port()
    base = f"http://127.0.0.1:{port}"

    # 가짜 Discord OAuth2 API 서버 (테스트 전용) — 실제 OAuth2 코드 경로를 그대로 통과한다.
    OAUTH_CODES.clear()
    OAUTH_IDS.clear()
    OAUTH_IDS.update({
        "soldier1": "900000000000000001", "soldier2": "900000000000000002",
        "hr1": "900000000000000003", "cc1": "900000000000000004", "bc1": "900000000000000005",
        "postpg": "900000000000000099",
    })

    class _FakeOAuth(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def _json(self, code, payload):
            raw = json.dumps(payload).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def do_POST(self):
            ln = int(self.headers.get("Content-Length") or 0)
            body = self.rfile.read(ln).decode("utf-8") if ln else ""
            if self.path.endswith("/oauth2/token"):
                q = urllib.parse.parse_qs(body)
                code = (q.get("code") or [""])[0]
                if code in OAUTH_CODES:
                    self._json(200, {"access_token": "tok:" + code, "token_type": "Bearer", "scope": "identify"})
                else:
                    self._json(400, {"error": "invalid_grant"})
            else:
                self._json(404, {"message": "Not Found"})

        def do_GET(self):
            if self.path.endswith("/users/@me"):
                auth = self.headers.get("Authorization", "")
                code = auth.replace("Bearer tok:", "") if auth.startswith("Bearer tok:") else ""
                if code in OAUTH_CODES:
                    self._json(200, OAUTH_CODES[code])
                else:
                    self._json(401, {"message": "401: Unauthorized"})
            else:
                self._json(404, {"message": "Not Found"})

    oauth_srv = ThreadingHTTPServer(("127.0.0.1", 0), _FakeOAuth)
    threading.Thread(target=oauth_srv.serve_forever, daemon=True).start()
    oauth_api = f"http://127.0.0.1:{oauth_srv.server_address[1]}/api/v10"

    main_dsn = ""
    if PG_MODE:
        PG_SCHEMA_PREFIX = f"army_hr_smoke_{os.getpid()}_{int(time.time()) % 1000000}"
        main_dsn = pg_create_schema(PG_SCHEMA_PREFIX)

    env = os.environ.copy()
    env.update({
        "DB_PATH": str(db_path),
        "DATABASE_URL": main_dsn,
        "DEMO_MODE": "true",
        "SESSION_SECRET": "test-secret-key-for-smoke-test-0123456789",
        "DISCORD_CLIENT_ID": "test-client-id",
        "DISCORD_CLIENT_SECRET": "test-client-secret",
        "DISCORD_GUILD_ID": "",
        "DISCORD_OWNER_ID": "",
        "DISCORD_REDIRECT_URI": f"{base}/auth/discord/callback",
        "DISCORD_ADMIN_ROLE_IDS": "",
        "DISCORD_BATTALION_CMD_ROLE_IDS": "",
        "DISCORD_COMPANY_CMD_ROLE_IDS": "",
        "DISCORD_HR_ROLE_IDS": "",
        "DISCORD_BOT_TOKEN": "",
        "SITE_URL": "",
        "DISCORD_DM_MOCK_FILE": "",
        "DISCORD_API_BASE": oauth_api,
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
        if PG_MODE:
            print(f"서버 기동 완료: {base}  (Postgres 모드 · 격리 스키마: {PG_SCHEMA_PREFIX})")
        else:
            print(f"서버 기동 완료: {base}  (임시 DB: {db_path})")

        # ══════════════════════════════════════════════════════════
        print("\n[1] 공개 페이지 · 공개 API (초기 시드 1명 · 19계급 · 21보직 · 제3보병사단/군사경찰단 분리 편제 · 소대 없음)")
        anon = requests.Session()
        r = anon.get(base + "/", timeout=10)
        check("GET / → 200 + 대한민국 육군 브랜드", r.status_code == 200 and "대한민국 육군" in r.text and "국제평화지원단" not in r.text)
        for path in ["/news", "/news/1", "/guide", "/org", "/units/army", "/units/3div", "/units/3div_1bn", "/units/3div_1bn_1co",
                     "/units/mp", "/units/mp_1bn", "/units/mp_1bn_1co", "/lookup", "/login", "/register", "/terms", "/terms?tab=privacy"]:
            rr = anon.get(base + path, timeout=10)
            check(f"GET {path} → 200", rr.status_code == 200, f"({rr.status_code})")
        reg_html = anon.get(base + "/register", timeout=10).text
        check("GET /register (비로그인): 로컬 아이디/비밀번호 가입 폼 제거 · Discord 로그인 CTA 카드만 표시",
              all(k in reg_html for k in ['id="registerDiscordBtn"', '/auth/discord', "Discord로 로그인"]) and
              all(k not in reg_html for k in ['id="regLoginId"', 'id="regPassword"', 'type="password"']))
        check("GET /register (비로그인): 계층형 선택 폼은 Discord 인증 후 열림", 'id="registerForm"' not in reg_html)
        r = anon.get(base + "/hq", allow_redirects=False, timeout=10)
        check("GET /hq (비로그인) → /login 리다이렉트", r.status_code in (302, 307) and "/login?next=/hq" in r.headers.get("location", ""), r.headers.get("location", ""))
        r = anon.get(base + "/auth/discord", allow_redirects=False, timeout=10)
        loc_disc = r.headers.get("location", "")
        check("GET /auth/discord → Discord OAuth2 authorize 리다이렉트 (client_id·state 포함)",
              r.status_code in (302, 307) and loc_disc.startswith("https://discord.com/oauth2/authorize") and "client_id=test-client-id" in loc_disc and "state=" in loc_disc, loc_disc[:160])
        login_html = anon.get(base + "/login", timeout=10).text
        check("로그인 페이지: 메인 UI는 'Discord로 로그인' 단일 버튼 중심 (lg-discord-main)",
              'id="discordLoginBtn"' in login_html and "Discord로 로그인" in login_html and "/auth/discord" in login_html and "lg-discord-main" in login_html)
        check("로그인 페이지: 관리자 비상 로컬 로그인은 접이식 details(lg-admin-emergency) 안에만 숨김",
              'id="adminEmergency"' in login_html and '<details class="lg-admin-emergency"' in login_html and 'id="localLoginForm"' in login_html)
        check("로그인 페이지(DEMO): 초기 시드 총관리자 1버튼만 (다른 역할 데모 버튼 없음)", login_html.count("data-demo-tier=") == 1 and 'data-demo-tier="admin"' in login_html)

        ov = anon.get(base + "/api/public/overview", timeout=10).json()
        st = ov["stats"]
        check("overview: 초기 구성원 = 시드 1명뿐 (전원 재적)", st["members"] == 1 and st["members_active"] == 1, str(st))
        check("overview: 공식 계급 19단계 · 6개 계급군", st["ranks_total"] == 19 and st["rank_groups"] == 6, str(st))
        check("overview: 공식 보직 30종(소대 단계 제외) · 충원 1 · 공석 29 · 충원율 3.3%",
              (st["positions_total"], st["positions_filled"], st["positions_vacant"], st["position_fill_rate"]) == (30, 1, 29, 3.3), str(st))
        check("overview: 편제 24개 부대 (대대 5 · 중대 10 · 특수임무대 1 · 참모부 1 · 소대 0)",
              st["units"] == 24 and st["kind_counts"] == {"battalion": 5, "company": 10, "detachment": 1, "staff": 1}, str(st.get("kind_counts")))
        check("overview: 지휘부 보직 6 (충원 1 = 군사경찰단장)", (st["command_positions"], st["command_filled"]) == (6, 1), str(st))
        check("overview: 군사경찰단은 독립 최상위 부대(제3보병사단과 분리) · 이름 '군사경찰단'",
              any(u["slug"] == "mp" and u["name"] == "군사경찰단" and u["parent_id"] == 1 and u["kind"] == "corps" for u in ov["units"])
              and any(u["slug"] == "3div" and u["name"] == "제3보병사단" and u["parent_id"] == 1 for u in ov["units"]))
        check("overview: 소대(platoon) 부대·'소대' 명칭 완전 제외", all(u["kind"] != "platoon" and "소대" not in u["name"] for u in ov["units"]))
        check("overview: 슬로건 · 대표 편제", ov["server"]["slogan"] == "강한 육군 · 신뢰받는 군사경찰" and ov["server"]["main_unit"] == "제3보병사단 · 군사경찰단")
        sch = ov["settlement"]["upcoming"]
        check("overview: 행정결산 upcoming 4건 · 목/일 22:00 (1차 진급)", len(sch) == 4 and sch[0]["is_first"] and sch[0]["weekday"] == "목" and sch[0]["time"] == "22:00" and sch[1]["weekday"] == "일" and not sch[1]["is_first"], json.dumps(sch[:2], ensure_ascii=False))
        check("overview: 규칙 일일 한도 없음(daily_point_limit null) · 2단계 · 19계급 사다리", ov["rules"]["daily_point_limit"] is None and ov["rules"]["promotion_max_steps_per_period"] == 2 and len(ov["rules"]["rank_ladder"]) == 19)

        meta = anon.get(base + "/api/public/meta", timeout=10).json()
        check("meta: 5단계 티어 · 권한 매트릭스 25종", len(meta["tiers"]) == 5 and len(meta["permission_matrix"]) == 25, f'{len(meta["tiers"])}/{len(meta["permission_matrix"])}')
        check("meta: 티어 라벨 = 단원·인사과·중대장·대대장·총관리자", [t["label"] for t in meta["tiers"]] == ["단원", "인사과", "중대장", "대대장", "총관리자"])
        check("meta: 보직 30 · 부대 25(root 포함) · 소대 없음", len(meta["positions"]) == 30 and len(meta["units"]) == 25
              and all(u["kind"] != "platoon" for u in meta["units"]))
        check("meta: 최상위 보직군(사단·군사경찰단) = 제3보병사단 · 군사경찰단 (parent=루트)",
              [u["name"] for u in meta["units"] if u["parent_id"] == 1 and u["kind"] in ("division", "corps")] == ["제3보병사단", "군사경찰단"])
        check("meta: 군사경찰·일반병 scope = company (소대 scope 없음)",
              all(p["scope"] == "company" for p in meta["positions"] if p["name"] in ("군사경찰", "일반병"))
              and all(p["scope"] != "platoon" for p in meta["positions"]))

        ranks = anon.get(base + "/api/public/ranks", timeout=10).json()
        check("ranks: 이병~대장 19단계 순서", ranks["total"] == 19 and ranks["ladder"][0] == "이병" and ranks["ladder"][-1] == "대장"
              and ranks["ladder"][4:8] == ["하사", "중사", "상사", "원사"] and ranks["ladder"][8] == "준위"
              and ranks["ladder"][9:12] == ["소위", "중위", "대위"] and ranks["ladder"][12:15] == ["소령", "중령", "대령"]
              and ranks["ladder"][15:19] == ["준장", "소장", "중장", "대장"], str(ranks["ladder"]))
        check("ranks: 계급군 6개 (병4·부사관4·준사관1·위관3·영관3·장성4)", [len(g["ranks"]) for g in ranks["groups"]] == [4, 4, 1, 3, 3, 4])

        positions = anon.get(base + "/api/public/positions", timeout=10).json()
        pos_names = [p["name"] for p in positions["items"]]
        need_pos = {"사단장", "부사단장", "참모장", "주임원사", "군사경찰단장", "부단장", "대대장", "부대대장", "대대 주임원사",
                    "중대장", "부중대장", "행보관", "인사과장", "인사담당관", "교관", "수사관",
                    "작전장교", "특수임무대장", "특수임무요원", "군사경찰", "일반병",
                    "군수", "육군 주임원사", "참모차장", "참모총장", "국방부 차관", "국방부 장관", "국무총리", "국군통수권자", "무직책"}
        check("positions: 공식 보직 21종 + 직책 9종 = 30종 모두 포함", positions["total"] == 30 and need_pos <= set(pos_names), f"missing={need_pos - set(pos_names)}")
        check("positions: 소대장·부소대장·분대장 등 소대급 보직 제외", not ({"소대장", "부소대장", "분대장"} & set(pos_names)) and not any(p["scope"] == "platoon" for p in positions["items"]))
        check("positions: 무직책 scope=any (전 부대 공통) · 군수 scope=logistics · 최고지휘 6종+육군 주임원사 scope=hq",
              [p["scope"] for p in positions["items"] if p["name"] == "무직책"] == ["any"]
              and [p["scope"] for p in positions["items"] if p["name"] == "군수"] == ["logistics"]
              and all(p["scope"] == "hq" for p in positions["items"] if p["name"] in ("참모차장", "참모총장", "국방부 차관", "국방부 장관", "국무총리", "국군통수권자", "육군 주임원사")))
        _p33 = [p for p in positions["items"] if p["name"] == "육군 주임원사"]
        check("positions: 육군 주임원사(id=33 · scope=hq · 원사) 신규 추가 · 메타 positions에 포함돼 육군본부 선택 시 드롭다운 노출",
              len(_p33) == 1 and _p33[0]["id"] == 33 and _p33[0]["scope"] == "hq" and _p33[0]["rank_hint"] == "원사"
              and any(p["id"] == 33 and p["scope"] == "hq" for p in meta["positions"]),
              json.dumps(_p33, ensure_ascii=False)[:260])
        check("positions: 최고지휘부 6종 공식 표기(참모차장·참모총장·국방부 차관·국방부 장관·국무총리·국군통수권자) · 구 짧은 표기 없음",
              not ({"총장", "차관", "장관", "총리", "국통"} & set(pos_names))
              and all(n in pos_names for n in ("참모차장", "참모총장", "국방부 차관", "국방부 장관", "국무총리", "국군통수권자")))
        check("positions: 충원 1 · 공석 29", (positions["summary"]["filled"], positions["summary"]["vacant"]) == (1, 29), str(positions["summary"]))
        p_mp = [p for p in positions["items"] if p["name"] == "군사경찰단장"][0]
        check("positions: 군사경찰단장 보유자 玄雪 (중령)", p_mp["filled"] and p_mp["holders"][0]["display_name"] == "玄雪 (j.fxz)" and p_mp["holders"][0]["rank"] == "중령", json.dumps(p_mp, ensure_ascii=False)[:300])
        check("positions: 사단장 공석", not [p for p in positions["items"] if p["name"] == "사단장"][0]["filled"])
        check("positions: 대대 주임원사(22)·작전장교(24) 유지 · 23번(부소대장) 제거", [p["name"] for p in positions["items"] if p["id"] in (22, 24)] == ["대대 주임원사", "작전장교"] and not [p for p in positions["items"] if p["id"] in (12, 13, 23)])

        units = anon.get(base + "/api/public/units", timeout=10).json()
        check("units: root 제외 24개 · 트리 루트=대한민국 육군", units["total"] == 24 and units["tree"]["slug"] == "army" and units["tree"]["name"] == "대한민국 육군", str(units["total"]))
        check("units: 대한민국 육군 하위 = 육군본부 · 제3보병사단 · 군사경찰단 · 군수부대 (독립 최상위)",
              [c["slug"] for c in units["tree"]["children"]] == ["army_hq", "3div", "mp", "logistics"], str([c["slug"] for c in units["tree"]["children"]]))
        ud = anon.get(base + "/api/public/units/mp", timeout=10).json()
        check("units/mp: 군사경찰단 독립 편제 · 상위=대한민국 육군 · 하위 5개 (본부·인사과·특수임무대·제1대대·제2대대)",
              ud["parent"]["slug"] == "army" and [c["slug"] for c in ud["children"]] == ["mp_hq", "mp_hr", "mp_smu", "mp_1bn", "mp_2bn"], str(ud.get("parent")))
        check("units/mp: 전체 인원 1명", ud["unit"]["total_count"] == 1, str(ud["unit"]["total_count"]))
        ud3 = anon.get(base + "/api/public/units/3div", timeout=10).json()
        check("units/3div: 제3보병사단 독립 편제 · 하위 (본부·제1대대·제2대대) · 군사경찰단 미포함",
              ud3["parent"]["slug"] == "army" and [c["slug"] for c in ud3["children"]] == ["3div_hq", "3div_1bn", "3div_2bn"]
              and all(c["slug"] != "mp" for c in ud3["children"]), str([c["slug"] for c in ud3["children"]]))
        ud1 = anon.get(base + "/api/public/units/mp_1bn", timeout=10).json()
        check("units/mp_1bn: 하위 중대 2개 (1중대·2중대)", [c["slug"] for c in ud1["children"]] == ["mp_1bn_1co", "mp_1bn_2co"])
        udc = anon.get(base + "/api/public/units/mp_1bn_1co", timeout=10).json()
        check("units/mp_1bn_1co: 중대 하위에 소대 없음 (children 0)", udc["children"] == [] and udc["unit"]["name"] == "1중대")
        ud31 = anon.get(base + "/api/public/units/3div_1bn_1co", timeout=10).json()
        check("units/3div_1bn_1co: 제3보병사단 제1대대 1중대 · 소대 없음", ud31["children"] == [] and [u["name"] for u in ud31["chain"]] == ["대한민국 육군", "제3보병사단", "제1대대", "1중대"])
        check("units/없는부대 → 404", anon.get(base + "/api/public/units/nope", timeout=10).status_code == 404)

        org = anon.get(base + "/api/public/org", timeout=10).json()
        cp = org["org"]["command_positions"]
        cmdr = [p for p in cp if p["position_id"] == 5][0]
        check("org: 군사경찰단장 보유자 玄雪", cmdr["filled"] and cmdr["holders"][0]["display_name"] == "玄雪 (j.fxz)", json.dumps(cmdr, ensure_ascii=False))
        check("org: 부단장 공석 · 보직 30종 반환 · 조직도에 소대 없음",
              not [p for p in cp if p["position_id"] == 6][0]["filled"] and len(org["positions"]) == 30
              and "소대" not in json.dumps(org["org"]["root"], ensure_ascii=False))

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
        check("lookup '玄雪': 소속 = 군사경찰단(독립 최상위) · 군사경찰단 본부 체인",
              [u["name"] for u in item.get("unit_chain", [])] == ["대한민국 육군", "군사경찰단", "군사경찰단 본부"], str(item.get("unit_chain")))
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
        print("\n[2] Discord 전용 가입·로그인 · 계층형 전입 신청 (부대→대대→중대→배치 보직→배치 계급) · 로컬 가입 차단")

        # (a) 로컬 회원가입 API 완전 차단
        r = anon.post(base + "/api/auth/register", json={"login_id": "soldier0", "display_name": "홍길동", "password": "pass1234", "desired_unit_id": 10, "desired_position_id": 20}, timeout=10)
        check("POST /api/auth/register (로컬 일반 가입) → 403 LOCAL_SIGNUP_DISABLED", r.status_code == 403 and err_code(r)[0] == "LOCAL_SIGNUP_DISABLED", f"{r.status_code} {r.text[:150]}")
        r = anon.post(base + "/api/auth/register", json={}, timeout=10)
        check("POST /api/auth/register 빈 본문도 → 403 LOCAL_SIGNUP_DISABLED", r.status_code == 403 and err_code(r)[0] == "LOCAL_SIGNUP_DISABLED")

        # (b) OAuth 콜백 오류 처리
        bad_s = requests.Session()
        r = bad_s.get(base + "/auth/discord/callback", params={"code": "x", "state": "wrong"}, allow_redirects=False, timeout=10)
        check("OAuth callback 잘못된 state → /login?error=invalid_state", r.status_code in (302, 307) and "/login?error=invalid_state" in r.headers.get("location", ""), r.headers.get("location", ""))
        r = bad_s.get(base + "/auth/discord/callback", params={"error": "access_denied"}, allow_redirects=False, timeout=10)
        check("OAuth callback 디스코드 거부 → /login?error=discord_denied", r.status_code in (302, 307) and "/login?error=discord_denied" in r.headers.get("location", ""))

        # (c) 신규 Discord 사용자: /auth/discord?next=/hq → callback → /consent?next=/register
        OAUTH_CODES["code-soldier1"] = {"id": OAUTH_IDS["soldier1"], "username": "soldier1", "global_name": "김군경", "avatar": None}
        member = requests.Session()
        r = discord_login(base, member, "code-soldier1", "/hq")
        loc = r.headers.get("location", "")
        check("Discord 신규 로그인 → 약관 동의(/consent?next=/register)로 안내",
              r.status_code in (302, 307) and "/consent?" in loc and "register" in loc, loc)
        me0 = member.get(base + "/auth/me", timeout=10).json()
        check("Discord 로그인 직후: 로그인됨 · 미동의 · member 권한 3종 · discord_id 숫자 ID · linked_member 미연결",
              me0["logged_in"] and not me0["consented"] and me0["user"]["permissions"] == ["enlistment.apply", "leave.apply", "promotion.apply"]
              and me0["user"]["discord_id"] == OAUTH_IDS["soldier1"] and me0["user"]["auth_type"] == "discord"
              and me0["user"]["linked_member_id"] is None, json.dumps(me0.get("user"), ensure_ascii=False)[:300])
        check("register: 세션 쿠키 army_hr_session 발급", "army_hr_session" in member.cookies.get_dict())
        r = member.get(base + "/hq", allow_redirects=False, timeout=10)
        check("GET /hq (미동의 · 완전 신규) → /consent?next=/register 리다이렉트",
              r.status_code in (302, 307) and "/consent?next=/register" in r.headers.get("location", ""), r.headers.get("location", ""))
        reg_disc_html = member.get(base + "/register", timeout=10).text
        check("Discord 로그인 후 /register: 계층형 전입 신청 폼 열림 (부대/대대/중대/배치 보직/배치 계급) + 로컬 가입 필드 없음",
              all(k in reg_disc_html for k in ['id="registerForm"', 'id="regUnit"', 'id="regBattalion"', 'id="regCompany"', 'id="regPosition"', 'id="regRank"'])
              and all(k not in reg_disc_html for k in ['id="regLoginId"', 'id="regPassword"', 'type="password"']), reg_disc_html[:200])
        check("공용 JS: 계층형 선택기 bindUnitHierarchy 존재 (소대 없이 부대→대대→중대→직책→계급)",
              "bindUnitHierarchy" in member.get(base + "/static/js/common.js", timeout=10).text and "company" in member.get(base + "/static/js/common.js", timeout=10).text)
        r = member.post(base + "/api/consent", json={"agree": False}, timeout=10)
        check("동의 거부 → 400 CONSENT_REQUIRED", r.status_code == 400 and err_code(r)[0] == "CONSENT_REQUIRED")
        r = member.post(base + "/api/consent", json={"agree": True}, timeout=10)
        check("동의 → 200 · consented_at 저장", r.status_code == 200 and r.json().get("consented_at"))
        # 동의 직후 — 아직 명부 미연결 · 대기 신청 없음 → /hq 대신 /register 로 즉시 안내
        r = member.get(base + "/hq", allow_redirects=False, timeout=10)
        check("동의 직후(명부 미연결 · 대기 신청 없음) GET /hq → /register 리다이렉트",
              r.status_code in (302, 307) and r.headers.get("location", "").endswith("/register"), r.headers.get("location", ""))
        r = member.get(base + "/login", allow_redirects=False, timeout=10)
        check("명부 미연결 신규 Discord 로그인 상태 GET /login → /register 리다이렉트",
              r.status_code in (302, 307) and r.headers.get("location", "").endswith("/register"), r.headers.get("location", ""))
        r = member.get(base + "/consent", allow_redirects=False, timeout=10)
        check("동의 페이지: 완전 신규 유저는 next_url=/register 로 안내",
              r.status_code == 200 and 'window.AHR_NEXT = "/register"' in r.text, str(r.status_code))

        # (d) 계층형 전입 신청 서버 검증
        r = member.post(base + "/api/hq/enlistments", json={"desired_unit_id": 1, "desired_position_id": 20}, timeout=10)
        check("전입 검증: 루트 부대 → 400 INVALID_UNIT", r.status_code == 400 and err_code(r)[0] == "INVALID_UNIT", r.text[:200])
        r = member.post(base + "/api/hq/enlistments", json={"desired_unit_id": 2, "desired_position_id": 20}, timeout=10)
        check("전입 검증: 육군본부에 일반병(company scope) → 400 POSITION_UNIT_MISMATCH", r.status_code == 400 and err_code(r)[0] == "POSITION_UNIT_MISMATCH", r.text[:200])
        r = member.post(base + "/api/hq/enlistments", json={"desired_unit_id": 999, "desired_position_id": 20}, timeout=10)
        check("전입 검증: 없는 부대 → 400 UNKNOWN_UNIT", r.status_code == 400 and err_code(r)[0] == "UNKNOWN_UNIT")
        r = member.post(base + "/api/hq/enlistments", json={"desired_unit_id": 10, "desired_position_id": 999}, timeout=10)
        check("전입 검증: 없는 배치 보직 → 400 UNKNOWN_POSITION", r.status_code == 400 and err_code(r)[0] == "UNKNOWN_POSITION")
        r = member.post(base + "/api/hq/enlistments", json={"desired_unit_id": 10, "desired_position_id": 1}, timeout=10)
        check("전입 검증: 중대(1중대)에 사단장(division) 배치 보직 → 400 POSITION_UNIT_MISMATCH", r.status_code == 400 and err_code(r)[0] == "POSITION_UNIT_MISMATCH", r.text[:200])
        r = member.post(base + "/api/hq/enlistments", json={"desired_unit_id": 10, "desired_position_id": 20, "battalion": "제2대대"}, timeout=10)
        check("전입 검증: 대대 불일치(제2대대) → 400 INVALID_UNIT_PATH", r.status_code == 400 and err_code(r)[0] == "INVALID_UNIT_PATH")
        r = member.post(base + "/api/hq/enlistments", json={"desired_unit_id": 10, "desired_position_id": 20, "company": "2중대"}, timeout=10)
        check("전입 검증: 중대 불일치(2중대) → 400 INVALID_UNIT_PATH", r.status_code == 400 and err_code(r)[0] == "INVALID_UNIT_PATH")
        r = member.post(base + "/api/hq/enlistments", json={"desired_unit_id": 10, "desired_position_id": 20, "desired_rank": "원수"}, timeout=10)
        check("전입 검증: 19계급 밖 배치 계급 → 400 INVALID_RANK", r.status_code == 400 and err_code(r)[0] == "INVALID_RANK")
        r = member.post(base + "/api/hq/enlistments", json={"desired_unit_id": 24, "desired_position_id": 1}, timeout=10)
        check("전입 검증: 제3보병사단 1중대에 사단장 → 400 POSITION_UNIT_MISMATCH", r.status_code == 400 and err_code(r)[0] == "POSITION_UNIT_MISMATCH")

        # (e) 단원 1: 김군경 — 군사경찰단 > 제1대대 > 1중대 > 군사경찰 > 이병
        member, r = register(base, "soldier1", "김군경", "pass1234", 10, 20, "3사단 군경으로 복무하겠습니다.", battalion="제1대대", company="1중대")
        d = r.json()
        check("register(Discord): 김군경 가입 → 200 · member 티어 · linked_member · 전입 신청 생성",
              r.status_code == 200 and d["user"]["tier"] == "member" and d["user"]["tier_label"] == "단원" and d["user"]["auth_type"] == "discord"
              and d["user"]["linked_member_id"] == d["member_id"] and d["enlistment_id"], json.dumps(d, ensure_ascii=False)[:300])
        soldier1_member_id = d["member_id"]
        soldier1_enl = d["enlistment_id"]
        it1 = d["enlistment"]
        check("register: 응답에 비밀번호·해시 미노출 · 계층 정보(부대·대대·중대·직책·계급)",
              "pass1234" not in json.dumps(d) and "password_hash" not in json.dumps(d)
              and it1.get("desired_top_unit_name") == "군사경찰단" and it1.get("desired_battalion") == "제1대대"
              and it1.get("desired_company") == "1중대" and it1.get("desired_unit_path") == "군사경찰단 · 제1대대 · 1중대"
              and it1.get("desired_position_name") == "군사경찰" and it1.get("desired_rank") == "이병", json.dumps(it1, ensure_ascii=False)[:300])
        hq_html = member.get(base + "/hq", timeout=10)
        check("GET /hq (동의 후 · 전입 대기) → 200 · 대시보드 · 미치환 Jinja 없음", hq_html.status_code == 200 and "인사행정 대시보드" in hq_html.text and "{{" not in hq_html.text and "{%" not in hq_html.text)
        check("전입 대기 단원 /hq: '전입 신청' 탭·전입 심사 패널·신청 폼 미렌더링 (승인권자 전용)",
              all(k not in hq_html.text for k in ['data-tab="enlistments"', 'id="panel-enlistments"', 'id="enlistForm"',
                                                 'id="enlistUnit"', 'id="enlistBattalion"', 'id="enlistCompany"', 'id="enlistPosition"',
                                                 'id="enlistRank"', '전입 심사']),
              "enlistments tab/form leaked to member")
        r = member.get(base + "/register", allow_redirects=False, timeout=10)
        check("전입 신청을 제출한(명부 연결된) 단원 GET /register → /hq 리다이렉트",
              r.status_code in (302, 307) and r.headers.get("location", "").endswith("/hq"), r.headers.get("location", ""))
        check("GET /consent (로그인 상태) → 200 · 동의 본문", member.get(base + "/consent", timeout=10).status_code == 200)

        mi = member.get(base + "/api/hq/me", timeout=10).json()
        sm = mi["self"]
        check("가입 직후: 내 정보 = 김군경 · 이병 · 전입 대기 · 부대/보직 미배속",
              mi["member"] and sm["display_name"] == "김군경" and sm["rank"] == "이병" and sm["status"] == "pending" and sm["unit"] is None and sm["position"] is None,
              json.dumps({k: sm.get(k) for k in ("display_name", "rank", "status", "unit", "position")}, ensure_ascii=False))
        check("내 정보(self.enlistments): 전입 대기 상태 · 승인권자 라벨 · 계층 정보 포함",
              bool(sm.get("enlistments")) and sm["enlistments"][0]["status"] == "pending"
              and sm["enlistments"][0].get("approver_label") == "군사경찰단 제1대대 1중대 본부"
              and sm["enlistments"][0].get("desired_top_unit_name") == "군사경찰단"
              and sm["enlistments"][0].get("desired_company") == "1중대",
              json.dumps((sm.get("enlistments") or [None])[0], ensure_ascii=False)[:300])
        enl = member.get(base + "/api/hq/enlistments", timeout=10).json()
        check("가입 직후: 전입 신청 1건 자동 등록 (군사경찰단 · 제1대대 · 1중대 · 군사경찰 · 이병)",
              enl["total"] == 1 and enl["can_review"] is False and enl["items"][0]["id"] == soldier1_enl and enl["items"][0]["status"] == "pending"
              and enl["items"][0]["desired_top_unit_name"] == "군사경찰단" and enl["items"][0]["desired_battalion"] == "제1대대"
              and enl["items"][0]["desired_company"] == "1중대" and enl["items"][0]["desired_unit_name"] == "1중대"
              and enl["items"][0]["desired_position_name"] == "군사경찰" and enl["items"][0]["desired_rank"] == "이병",
              json.dumps(enl["items"][:1], ensure_ascii=False)[:400])
        if PG_MODE:
            con = pg_connect(main_dsn)
            try:
                with con.cursor() as cur:
                    cur.execute("SELECT * FROM users WHERE username='soldier1'")
                    ucols = [c[0] for c in cur.description]
                    uvals = cur.fetchone()
                    urow = dict(zip(ucols, uvals)) if uvals else None
                    cur.execute("SELECT * FROM members WHERE id=%s", (soldier1_member_id,))
                    mcols = [c[0] for c in cur.description]
                    mvals = cur.fetchone()
                    mrow = dict(zip(mcols, mvals)) if mvals else None
                    cur.execute("SELECT * FROM enlistments WHERE id=%s", (soldier1_enl,))
                    ecols = [c[0] for c in cur.description]
                    evals = cur.fetchone()
                    erow = dict(zip(ecols, evals)) if evals else None
            finally:
                con.close()
        else:
            con = sqlite3.connect(str(db_path))
            con.row_factory = sqlite3.Row
            urow = con.execute("SELECT * FROM users WHERE username='soldier1'").fetchone()
            mrow = con.execute("SELECT * FROM members WHERE id=?", (soldier1_member_id,)).fetchone()
            erow = con.execute("SELECT * FROM enlistments WHERE id=?", (soldier1_enl,)).fetchone()
            con.close()
        check("DB: Discord 계정은 password_hash 없음 · auth_type='discord' · 숫자 discord_id",
              urow is not None and not urow["password_hash"] and urow["auth_type"] == "discord" and urow["discord_id"] == OAUTH_IDS["soldier1"])
        check("DB: members 행 = 이병 · pending · discord_id 숫자 ID", mrow is not None and mrow["rank"] == "이병" and mrow["status"] == "pending" and mrow["unit_id"] is None and mrow["discord_id"] == OAUTH_IDS["soldier1"])
        check("DB: enlistments 행에 battalion='제1대대' · company='1중대' 저장 (idempotent ALTER 컬럼)",
              erow is not None and erow["battalion"] == "제1대대" and erow["company"] == "1중대" and erow["desired_unit_id"] == 10, str(dict(erow) if erow is not None else None)[:300])

        # member(전입 대기) 서버단 검증
        r = member.post(base + "/api/hq/enlistments", json={"desired_unit_id": 13, "desired_position_id": 20}, timeout=10)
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

        # 단원 2: 박일병 (보직 미지정 → 기본 일반병 · 군사경찰단 제1대대 2중대)
        soldier2, r = register(base, "soldier2", "박일병", "pass1234", 13, None, "2중대 지원")
        d2 = r.json()
        soldier2_member_id = d2["member_id"]
        soldier2_enl = d2["enlistment_id"]
        check("register: 박일병(보직 미지정) 가입 → 200 · 기본 보직 '일반병' 자동 전입 신청",
              r.status_code == 200 and d2["enlistment_id"] and soldier2_member_id != soldier1_member_id)
        s2_session = soldier2
        e2 = s2_session.get(base + "/api/hq/enlistments", timeout=10).json()
        check("register: 보직 미지정 시 배치 보직 = 일반병 · 2중대 경로 저장",
              e2["items"][0]["desired_position_name"] == "일반병" and e2["items"][0]["desired_unit_name"] == "2중대"
              and e2["items"][0]["desired_battalion"] == "제1대대" and e2["items"][0]["desired_company"] == "2중대"
              and e2["items"][0]["desired_top_unit_name"] == "군사경찰단", json.dumps(e2["items"][:1], ensure_ascii=False)[:300])
        s2_session.post(base + "/api/consent", json={"agree": True}, timeout=10)

        # 같은 Discord 계정 중복 전입 신청
        dup_s = requests.Session()
        discord_login(base, dup_s, "code-soldier1", "/register")
        r = dup_s.post(base + "/api/hq/enlistments", json={"desired_unit_id": 10, "desired_position_id": 20}, timeout=10)
        check("같은 Discord 계정 중복 전입 신청 → 409 ENLISTMENT_PENDING", r.status_code == 409 and err_code(r)[0] == "ENLISTMENT_PENDING", r.text[:150])

        # 로컬 로그인: Discord 전용 계정은 비밀번호가 없어 401 / 관리자 비상 백엔드는 유지
        bad = requests.Session()
        r = bad.post(base + "/api/auth/login", json={"login_id": "soldier1", "password": "pass1234"}, timeout=10)
        check("로컬 로그인: Discord 전용 계정(비밀번호 없음) → 401 INVALID_CREDENTIALS", r.status_code == 401 and err_code(r)[0] == "INVALID_CREDENTIALS")
        r = bad.post(base + "/api/auth/login", json={"login_id": "nobody", "password": "pass1234"}, timeout=10)
        check("login: 없는 아이디 → 401 INVALID_CREDENTIALS", r.status_code == 401 and err_code(r)[0] == "INVALID_CREDENTIALS")
        re_s = login_discord_user(base, "soldier1")
        me_re = re_s.get(base + "/auth/me", timeout=10).json()
        check("Discord 재로그인 → 기존 계정·명부 연결 유지 (linked_member_id)", me_re["logged_in"] and me_re["user"]["linked_member_id"] == soldier1_member_id)
        check("Discord 재로그인 세션으로 summary 200", re_s.get(base + "/api/hq/summary", timeout=10).status_code == 200)
        check("logout → ok", re_s.post(base + "/auth/logout", timeout=10).json().get("ok") is True)
        check("로그아웃 후 summary → 401", re_s.get(base + "/api/hq/summary", timeout=10).status_code == 401)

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

        # 제3보병사단 계층형 신청 경로 검증 (본부/직할 + 대대/중대) 후 반려 (대기 0 유지)
        r = ad.post(base + "/api/hq/enlistments", json={"applicant_name": "계층검증", "desired_unit_id": 4, "desired_position_id": 1, "battalion": "제3보병사단 본부"}, timeout=10)
        d3a = r.json().get("enlistment") or {}
        check("계층형: 제3보병사단 → 본부/직할(제3보병사단 본부) → 사단장 배치 보직 → 200 (중대 없음)",
              r.status_code == 200 and d3a.get("desired_top_unit_name") == "제3보병사단" and d3a.get("desired_battalion") == "제3보병사단 본부"
              and d3a.get("desired_company") is None and d3a.get("desired_position_name") == "사단장", r.text[:300])
        if d3a.get("id"):
            rr = ad.post(base + f"/api/hq/enlistments/{d3a['id']}/reject", json={"note": "계층 검증 후 반려"}, timeout=10)
            check("계층형: 제3보병사단 본부 신청 반려 → 200", rr.status_code == 200 and rr.json()["enlistment"]["status"] == "rejected")
        r = ad.post(base + "/api/hq/enlistments", json={"applicant_name": "계층검증2", "desired_unit_id": 24, "desired_position_id": 21, "battalion": "제1대대", "company": "1중대"}, timeout=10)
        d3b = r.json().get("enlistment") or {}
        check("계층형: 제3보병사단 → 제1대대 → 1중대 → 일반병 → 200 (부대·대대·중대 경로 저장)",
              r.status_code == 200 and d3b.get("desired_top_unit_name") == "제3보병사단" and d3b.get("desired_battalion") == "제1대대"
              and d3b.get("desired_company") == "1중대" and d3b.get("desired_unit_path") == "제3보병사단 · 제1대대 · 1중대"
              and d3b.get("desired_unit_id") == 24, r.text[:300])
        if d3b.get("id"):
            rr = ad.post(base + f"/api/hq/enlistments/{d3b['id']}/reject", json={"note": "계층 검증 후 반려"}, timeout=10)
            check("계층형: 제3보병사단 1중대 신청 반려 → 200", rr.status_code == 200)

        # 최고지휘부(육군본부) · 군수부대 · 무직책 신청 검증 (후 반려로 대기 0 유지)
        r = ad.post(base + "/api/hq/enlistments", json={"applicant_name": "최고지휘검증", "desired_unit_id": 2, "desired_position_id": 31}, timeout=10)
        d4 = r.json().get("enlistment") or {}
        check("계층형: 육군본부 → 국군통수권자(hq) 배치 보직 → 200 (하위 대대 없음)",
              r.status_code == 200 and d4.get("desired_top_unit_name") == "육군본부" and d4.get("desired_unit_path") == "육군본부"
              and d4.get("desired_position_name") == "국군통수권자" and d4.get("desired_battalion") is None, r.text[:300])
        if d4.get("id"):
            rr = ad.post(base + f"/api/hq/enlistments/{d4['id']}/reject", json={"note": "계층 검증 후 반려"}, timeout=10)
            check("계층형: 육군본부 국군통수권자 신청 반려 → 200", rr.status_code == 200)
        r = ad.post(base + "/api/hq/enlistments", json={"applicant_name": "육주임검증", "desired_unit_id": 2, "desired_position_id": 33}, timeout=10)
        d4b = r.json().get("enlistment") or {}
        check("계층형: 육군본부 → 육군 주임원사(hq) 배치 보직 → 200 · 승인권자 라벨 '총괄(육군본부)' · admin_only",
              r.status_code == 200 and d4b.get("desired_top_unit_name") == "육군본부" and d4b.get("desired_unit_path") == "육군본부"
              and d4b.get("desired_position_name") == "육군 주임원사" and d4b.get("desired_battalion") is None
              and d4b.get("approver_label") == "총괄(육군본부)" and d4b.get("approver_admin_only") is True, r.text[:300])
        if d4b.get("id"):
            rr = ad.post(base + f"/api/hq/enlistments/{d4b['id']}/reject", json={"note": "계층 검증 후 반려"}, timeout=10)
            check("계층형: 육군본부 육군 주임원사 신청 반려 → 200", rr.status_code == 200)
        r = ad.post(base + "/api/hq/enlistments", json={"applicant_name": "군수검증", "desired_unit_id": 30, "desired_position_id": 25, "battalion": "군수부대 본부"}, timeout=10)
        d5 = r.json().get("enlistment") or {}
        check("계층형: 군수부대 → 군수부대 본부 → 군수(logistics) 배치 보직 → 200",
              r.status_code == 200 and d5.get("desired_top_unit_name") == "군수부대" and d5.get("desired_battalion") == "군수부대 본부"
              and d5.get("desired_position_name") == "군수" and d5.get("desired_unit_path") == "군수부대 · 군수부대 본부", r.text[:300])
        if d5.get("id"):
            rr = ad.post(base + f"/api/hq/enlistments/{d5['id']}/reject", json={"note": "계층 검증 후 반려"}, timeout=10)
            check("계층형: 군수부대 본부 군수 신청 반려 → 200", rr.status_code == 200)
        r = ad.post(base + "/api/hq/enlistments", json={"applicant_name": "무직책검증", "desired_unit_id": 32, "desired_position_id": 32, "battalion": "제1대대", "company": "1중대"}, timeout=10)
        d6 = r.json().get("enlistment") or {}
        check("계층형: 군수부대 → 제1대대 → 1중대 → 무직책(any) 배치 보직 → 200",
              r.status_code == 200 and d6.get("desired_top_unit_name") == "군수부대" and d6.get("desired_company") == "1중대"
              and d6.get("desired_position_name") == "무직책" and d6.get("desired_unit_path") == "군수부대 · 제1대대 · 1중대", r.text[:300])
        if d6.get("id"):
            rr = ad.post(base + f"/api/hq/enlistments/{d6['id']}/reject", json={"note": "계층 검증 후 반려"}, timeout=10)
            check("계층형: 군수부대 1중대 무직책 신청 반려 → 200", rr.status_code == 200)
        # 제3보병사단 1중대에서도 무직책(any)·군수(logistics) 선택 가능, 사단장(division)은 군수부대에서 불가
        r = ad.post(base + "/api/hq/enlistments", json={"applicant_name": "사단무직책", "desired_unit_id": 24, "desired_position_id": 32, "battalion": "제1대대", "company": "1중대"}, timeout=10)
        d7 = r.json().get("enlistment") or {}
        check("계층형: 제3보병사단 1중대 → 무직책(any) → 200", r.status_code == 200 and d7.get("desired_position_name") == "무직책", r.text[:200])
        if d7.get("id"):
            ad.post(base + f"/api/hq/enlistments/{d7['id']}/reject", json={"note": "계층 검증 후 반려"}, timeout=10)
        r = ad.post(base + "/api/hq/enlistments", json={"applicant_name": "군수부대사단장", "desired_unit_id": 30, "desired_position_id": 1}, timeout=10)
        check("계층형: 군수부대 본부에 사단장(division) → 400 POSITION_UNIT_MISMATCH", r.status_code == 400 and err_code(r)[0] == "POSITION_UNIT_MISMATCH", r.text[:200])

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
        check("users: 시드 총관리자 ggcro101 = admin · 玄雪 연결 · 비상 로컬 계정 · 비밀번호 해시 미노출",
              by_name.get("ggcro101", {}).get("tier") == "admin" and by_name.get("ggcro101", {}).get("linked_member_name", "").startswith("玄雪")
              and by_name.get("ggcro101", {}).get("auth_type") == "local" and "password_hash" not in by_name["ggcro101"])
        check("users: 신규 가입자는 Discord 계정 auth_type='discord' · password_hash 없음",
              all(by_name[n]["auth_type"] == "discord" for n in ["soldier1", "soldier2", "hr1", "cc1", "bc1"])
              and "pass1234" not in json.dumps(us) and "password_hash" not in json.dumps(us))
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

        # 소속본부별 승인 권한 준비: 총괄(admin)이 중대장(cc1 · 1중대)과 대대장(bc1 · 제1대대)의 전입을 먼저 승인해 소속·보직 확정
        r = ad.post(base + f"/api/hq/enlistments/{cc_enl}/approve", json={"note": "1중대장 배치"}, timeout=10)
        check("enlistments(준비): 총괄 승인(이중대 → 1중대 · 중대장) → 200 · active",
              r.status_code == 200 and r.json()["member"]["unit"]["slug"] == "mp_1bn_1co" and r.json()["member"]["position"]["name"] == "중대장" and r.json()["member"]["status"] == "active", r.text[:200])
        r = ad.post(base + f"/api/hq/enlistments/{bc_enl}/approve", json={"note": "1대대장 배치"}, timeout=10)
        check("enlistments(준비): 총괄 승인(최대대 → 제1대대 · 대대장) → 200 · active",
              r.status_code == 200 and r.json()["member"]["unit"]["slug"] == "mp_1bn" and r.json()["member"]["position"]["name"] == "대대장" and r.json()["member"]["status"] == "active", r.text[:200])

        # ══════════════════════════════════════════════════════════
        print("\n[4] company_cmd(중대장 · 이중대) — 전입 승인 → 정식 편입 · 휴가 승인 · 중대원 보직 변경 · 상벌 추천")
        cc = login_discord_user(base, "cc1")
        cc_me2 = cc.get(base + "/auth/me", timeout=10).json()["user"]
        check("company_cmd: 로컬 로그인 → company_cmd 권한 목록 확인 (소속 본부 포인트 지급·차감 포함)",
              {"enlistment.review", "leave.approve", "leave.view", "member.position.edit", "notice.write", "recommendation.create", "recommendation.view", "roster.view", "points.view", "points.grant"} <= set(cc_me2["permissions"])
              and not ({"transfer.approve", "promotion.approve", "promotion.review", "member.edit", "ban.manage", "notice.manage", "audit.view", "role.manage"} & set(cc_me2["permissions"])), str(cc_me2["permissions"]))
        cm = cc.get(base + "/api/hq/members", timeout=10).json()
        cm_by_id = {m["id"]: m for m in cm["items"]}
        check("company_cmd: 명부 조회 200 · 스쿠프 밖(玄雪) 포인트 필드 비노출 · 소속(1중대) 인원 포인트 필드 노출",
              cm["total"] == 6 and "points" not in cm["items"][0] and "points" in cm_by_id[cc_member_id],
              json.dumps({"out_pts": "points" in cm["items"][0], "in_pts": "points" in cm_by_id.get(cc_member_id, {})}, ensure_ascii=False))

        el = cc.get(base + "/api/hq/enlistments", timeout=10).json()
        pending_items = [x for x in el["items"] if x["status"] == "pending"]
        by_enl = {x["id"]: x for x in el["items"]}
        check("enlistments: 중대장 목록 → 대기 3건 · can_review=true (계층 정보 + 승인권자 라벨)",
              len(pending_items) == 3 and el["total"] >= 5 and el["can_review"] is True
              and any(x.get("desired_top_unit_name") == "군사경찰단" and x.get("desired_battalion") == "제1대대" and x.get("desired_company") == "1중대" for x in pending_items), str(el["total"]))
        check("enlistments: 항목별 승인권자·can_review — 1중대 신청 true · 2중대/인사과 false",
              by_enl[soldier1_enl]["can_review"] is True and by_enl[soldier1_enl]["approver_label"] == "군사경찰단 제1대대 1중대 본부"
              and by_enl[soldier2_enl]["can_review"] is False and "2중대 본부" in by_enl[soldier2_enl]["approver_label"]
              and by_enl[hr_enl]["can_review"] is False and by_enl[hr_enl]["approver_label"] == "군사경찰단장 / 총괄",
              json.dumps({k: (by_enl[k]["approver_label"], by_enl[k]["can_review"]) for k in (soldier1_enl, soldier2_enl, hr_enl)}, ensure_ascii=False))

        # 전입 승인: 김군경 → 군사경찰단 · 제1대대 · 1중대 · 군사경찰 · 이병 · 정식 편입(active)
        r = cc.post(base + f"/api/hq/enlistments/{soldier1_enl}/approve", json={"note": "1중대 배치"}, timeout=10)
        d = r.json()
        check("enlistments: 중대장 승인(김군경) → 200 · 1중대 · 군사경찰 · 이병 · active",
              r.status_code == 200 and d["enlistment"]["status"] == "approved" and d["new_member"] is False
              and d["member"]["id"] == soldier1_member_id and d["member"]["unit"]["slug"] == "mp_1bn_1co" and d["member"]["unit"]["name"] == "1중대"
              and d["member"]["position"]["name"] == "군사경찰" and d["member"]["rank"] == "이병" and d["member"]["status"] == "active"
              and [u["name"] for u in d["member"]["unit_chain"]] == ["대한민국 육군", "군사경찰단", "제1대대", "1중대"],
              json.dumps(d, ensure_ascii=False)[:400])
        m1 = cc.get(base + f"/api/hq/members/{soldier1_member_id}", timeout=10).json()["member"]
        check("enlistments: 승인 후 명부 반영 (status active · mp_1bn_1co · joined_at 기록)", m1["status"] == "active" and m1["unit"]["slug"] == "mp_1bn_1co" and m1["joined_at"])
        r = cc.post(base + f"/api/hq/enlistments/{soldier1_enl}/approve", json={}, timeout=10)
        check("enlistments: 이미 승인된 신청 재승인 → 409 INVALID_STATE", r.status_code == 409 and err_code(r)[0] == "INVALID_STATE")
        check("enlistments: 없는 신청 승인 → 404", cc.post(base + "/api/hq/enlistments/999/approve", json={}, timeout=10).status_code == 404)

        # 전입 반려/승인 권한 범위: 1중대장은 다른 중대(2중대)·참모부(인사과) 신청을 처리할 수 없다
        r = cc.post(base + f"/api/hq/enlistments/{soldier2_enl}/approve", json={}, timeout=10)
        c, dd = err_code(r)
        check("enlistments: 1중대장이 2중대 신청 승인 → 403 APPROVER_SCOPE_MISMATCH (2중대 본부)",
              r.status_code == 403 and c == "APPROVER_SCOPE_MISMATCH" and "2중대 본부" in (dd.get("error") or {}).get("message", ""), json.dumps(dd, ensure_ascii=False)[:240])
        r = cc.post(base + f"/api/hq/enlistments/{soldier2_enl}/reject", json={"note": "2중대 정원 마감"}, timeout=10)
        c, dd = err_code(r)
        check("enlistments: 1중대장이 2중대 신청 반려 → 403 APPROVER_SCOPE_MISMATCH",
              r.status_code == 403 and c == "APPROVER_SCOPE_MISMATCH", r.text[:200])
        m2row = cc.get(base + f"/api/hq/members/{soldier2_member_id}", timeout=10).json()["member"]
        check("enlistments: 범위 밖 반려 시도 후에도 박일병 전입 대기 유지", m2row["status"] == "pending" and m2row["unit"] is None)

        # 인사과 담당(정인사) — 참모부(staff)는 군사경찰단장 / 총괄만 승인 가능
        r = cc.post(base + f"/api/hq/enlistments/{hr_enl}/approve", json={"note": "인사과 배치"}, timeout=10)
        c, dd = err_code(r)
        check("enlistments: 1중대장이 인사과(참모부) 신청 승인 → 403 APPROVER_SCOPE_MISMATCH (군사경찰단장 / 총괄)",
              r.status_code == 403 and c == "APPROVER_SCOPE_MISMATCH" and (dd.get("error") or {}).get("required_approver") == "군사경찰단장 / 총괄", json.dumps(dd, ensure_ascii=False)[:240])
        r = ad.post(base + f"/api/hq/enlistments/{hr_enl}/approve", json={"note": "인사과 배치"}, timeout=10)
        check("enlistments: 총괄(admin) 승인(정인사 → 인사과 · 인사과장) → 200", r.status_code == 200 and r.json()["member"]["unit"]["slug"] == "mp_hr" and r.json()["member"]["position"]["name"] == "인사과장" and r.json()["member"]["status"] == "active", r.text[:200])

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
        r = member.post(base + f"/api/hq/leaves/{leave1}/release", json={}, timeout=10)
        check("leaves: 승인 대기 휴가 해제 시도 → 409 INVALID_STATE", r.status_code == 409 and err_code(r)[0] == "INVALID_STATE", r.text[:200])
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

        # ── 휴가 해제(복귀 처리) ──
        r = member.post(base + f"/api/hq/leaves/{leave1}/release", json={"note": "본인 조기 복귀"}, timeout=10)
        d = r.json() if r.status_code == 200 else {}
        check("leaves: 본인 조기 복귀(휴가 해제) → 200 · released · 라벨 복귀(해제) · 김군경 상태 active",
              r.status_code == 200 and d["leave"]["status"] == "released" and d["leave"]["status_label"] == "복귀(해제)"
              and d["leave"].get("released_by") == "김군경"
              and member.get(base + "/api/hq/me", timeout=10).json()["self"]["status"] == "active",
              json.dumps(d, ensure_ascii=False)[:300])
        r = member.post(base + f"/api/hq/leaves/{leave1}/release", json={}, timeout=10)
        check("leaves: 이미 해제된 휴가 재해제 → 409 INVALID_STATE", r.status_code == 409 and err_code(r)[0] == "INVALID_STATE", r.text[:200])
        lv_rel = cc.get(base + "/api/hq/leaves", params={"status": "released"}, timeout=10).json()
        check("leaves: GET /leaves?status=released 필터 · status_labels[released]='복귀(해제)'",
              lv_rel["total"] == 1 and lv_rel["items"][0]["id"] == leave1
              and lv_rel["status_labels"]["released"] == "복귀(해제)", json.dumps(lv_rel, ensure_ascii=False)[:300])
        r = hr_s.post(base + f"/api/hq/leaves/{leave1}/release", json={}, timeout=10)
        check("leaves: 타인(인사과 · 권한 없음)의 남의 휴가 해제 시도 → 403 PERMISSION_DENIED",
              r.status_code == 403 and err_code(r)[0] == "PERMISSION_DENIED", r.text[:200])
        # 복귀 후 재신청 → 중대장 승인 → 중대장(권한자) 해제 → 다시 신청·승인하여 기존 시나리오(휴가 상태) 유지
        r = member.post(base + "/api/hq/leaves", json={"type": "휴가", "start_date": "2027-01-06", "end_date": "2027-01-07", "reason": "재신청"}, timeout=10)
        leave1b = r.json().get("leave", {}).get("id")
        check("leaves: 복귀 후 휴가 재신청 → 200 pending", r.status_code == 200 and r.json()["leave"]["status"] == "pending", r.text[:200])
        r = cc.post(base + f"/api/hq/leaves/{leave1b}/approve", json={"note": "휴가 재승인"}, timeout=10)
        check("leaves: 중대장 재승인 → 200 · 상태 vacation", r.status_code == 200 and r.json()["leave"]["status"] == "approved"
              and cc.get(base + f"/api/hq/members/{soldier1_member_id}", timeout=10).json()["member"]["status"] == "vacation", r.text[:200])
        r = cc.post(base + f"/api/hq/leaves/{leave1b}/release", json={"note": "중대장 복귀 처리"}, timeout=10)
        check("leaves: 중대장(leave.approve 권한자) 휴가 해제 → 200 · released · 상태 active",
              r.status_code == 200 and r.json()["leave"]["status"] == "released"
              and cc.get(base + f"/api/hq/members/{soldier1_member_id}", timeout=10).json()["member"]["status"] == "active", r.text[:200])
        r = member.post(base + "/api/hq/leaves", json={"type": "휴가", "start_date": "2027-01-08", "end_date": "2027-01-09", "reason": "기존 시나리오 유지"}, timeout=10)
        leave1c = r.json().get("leave", {}).get("id")
        r = cc.post(base + f"/api/hq/leaves/{leave1c}/approve", json={"note": "휴가 승인"}, timeout=10)
        check("leaves: 시나리오 유지용 휴가 재승인 → 200 · 상태 vacation", r.status_code == 200 and r.json()["leave"]["status"] == "approved"
              and cc.get(base + f"/api/hq/members/{soldier1_member_id}", timeout=10).json()["member"]["status"] == "vacation", r.text[:200])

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
        r = cc.patch(base + f"/api/hq/members/{soldier1_member_id}/assignment", json={"position_id": 11, "unit_id": 13}, timeout=10)
        check("assignment: 중대장 → 김군경 행보관(중대) · 2중대 → 200", r.status_code == 200 and r.json()["member"]["position"]["name"] == "행보관" and r.json()["member"]["unit"]["id"] == 13, r.text[:300])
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
        r = cc.patch(base + f"/api/hq/members/{soldier1_member_id}/assignment", json={"position_id": 20, "unit_id": 10}, timeout=10)
        check("assignment: 중대장 → 김군경 군사경찰 · 1중대 원복 → 200", r.status_code == 200 and r.json()["member"]["position"]["name"] == "군사경찰" and r.json()["member"]["unit"]["id"] == 10)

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
        r = cc.post(base + "/api/hq/recommendations", json={"member_id": soldier1_member_id, "kind": "상", "reason": "훈련 우수", "detail": "중대 훈련 1위"}, timeout=10)
        rec1 = r.json().get("recommendation", {}).get("id")
        check("recommendations: 중대장 상 추천 → 200 pending", r.status_code == 200 and r.json()["recommendation"]["status"] == "pending" and r.json()["recommendation"]["kind"] == "상")
        r = cc.post(base + "/api/hq/recommendations", json={"member_id": soldier1_member_id, "kind": "중", "reason": "x"}, timeout=10)
        check("recommendations: 잘못된 구분 → 400 INVALID_KIND", r.status_code == 400 and err_code(r)[0] == "INVALID_KIND")
        r = cc.post(base + "/api/hq/recommendations", json={"member_id": soldier1_member_id, "kind": "벌", "reason": " "}, timeout=10)
        check("recommendations: 사유 공백 → 400 REASON_REQUIRED", r.status_code == 400 and err_code(r)[0] == "REASON_REQUIRED")
        check("recommendations: 중대장 심의 승인 → 403", cc.post(base + f"/api/hq/recommendations/{rec1}/approve", json={}, timeout=10).status_code == 403)

        r = cc.post(base + "/api/hq/points", json={"member_id": 1, "delta": 5, "reason": "범위 밖 지급 시도"}, timeout=10)
        check("company_cmd: 스쿠프 밖(玄雪 · 군사경찰단 본부) 포인트 지급 → 403 POINT_SCOPE_MISMATCH",
              r.status_code == 403 and err_code(r)[0] == "POINT_SCOPE_MISMATCH", r.text[:200])
        check("company_cmd: 명부 수정 → 403", cc.patch(base + f"/api/hq/members/{soldier1_member_id}", json={"note": "x"}, timeout=10).status_code == 403)
        check("company_cmd: 진급 승인 / 추천 → 403", cc.post(base + f"/api/hq/promotions/{promo1}/approve", json={}, timeout=10).status_code == 403 and cc.post(base + f"/api/hq/promotions/{promo1}/recommend", json={}, timeout=10).status_code == 403)
        check("company_cmd: 제명 → 403", cc.post(base + "/api/hq/bans", json={"member_id": 1, "reason": "x"}, timeout=10).status_code == 403)
        check("company_cmd: 감사/접속/사용자/역할 매핑 → 403", all(cc.get(base + p, timeout=10).status_code == 403 for p in ["/api/hq/audit_logs", "/api/hq/login_logs", "/api/hq/users", "/api/hq/role_mappings"]))

        # ══════════════════════════════════════════════════════════
        print("\n[5] battalion_cmd(대대장 · 최대대) — 산하 중대 전입 반려 · 진급 최종 승인 · 전출 · 중대장 임명 · 제명 · 공지 게시")
        bc = login_discord_user(base, "bc1")
        bc_me2 = bc.get(base + "/auth/me", timeout=10).json()["user"]
        check("battalion_cmd: 로컬 로그인 → 권한 목록 확인 (중대장 전체 + 전출·진급승인·제명·공지게시·상벌심의 + 소속 본부 포인트)",
              {"transfer.approve", "promotion.approve", "ban.manage", "recommendation.review", "notice.manage", "enlistment.review", "leave.approve", "member.position.edit", "points.view", "points.grant"} <= set(bc_me2["permissions"])
              and not ({"member.edit", "role.manage", "audit.view", "loginlog.view", "users.view"} & set(bc_me2["permissions"])), str(bc_me2["permissions"]))

        # 박일병(2중대) 전입 반려 — 1대대장은 산하 중대(1중대·2중대)를 승인·반려할 수 있다
        r = bc.post(base + f"/api/hq/enlistments/{soldier2_enl}/reject", json={"note": "2중대 정원 마감"}, timeout=10)
        check("enlistments: 대대장 반려(박일병 · 2중대) → 200 rejected", r.status_code == 200 and r.json()["enlistment"]["status"] == "rejected", r.text[:200])
        m2row = bc.get(base + f"/api/hq/members/{soldier2_member_id}", timeout=10).json()["member"]
        check("enlistments: 반려된 인원은 전입 대기 유지 (부대/보직 없음)", m2row["status"] == "pending" and m2row["unit"] is None)
        m2_enl_row = [x for x in bc.get(base + "/api/hq/enlistments", timeout=10).json()["items"] if x["id"] == soldier2_enl][0]
        check("enlistments: 반려 기록에 승인권자 라벨(군사경찰단 제1대대 2중대 본부) 포함",
              m2_enl_row["approver_label"] == "군사경찰단 제1대대 2중대 본부" and m2_enl_row["can_review"] is False, json.dumps(m2_enl_row, ensure_ascii=False)[:240])
        el = bc.get(base + "/api/hq/enlistments", timeout=10).json()
        check("enlistments: 처리 후 대기 0건 (승인 4 · 반려 1 · 계층검증 반려 2)", all(x["status"] != "pending" for x in el["items"]) and sum(1 for x in el["items"] if x["status"] == "approved") >= 4, str(el["total"]))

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
        r = bc.post(base + f"/api/hq/leaves/{leave2}/release", json={}, timeout=10)
        check("leaves: 전출 승인 건은 휴가 해제 대상 아님 → 400 NOT_LEAVE", r.status_code == 400 and err_code(r)[0] == "NOT_LEAVE", r.text[:200])
        r = hr_s.post(base + "/api/hq/leaves", json={"type": "휴가", "start_date": "2027-01-12", "end_date": "2027-01-13"}, timeout=10)
        check("leaves: 전출 인원 추가 신청 → 409 MEMBER_NOT_ACTIVE", r.status_code == 409 and err_code(r)[0] == "MEMBER_NOT_ACTIVE")

        # 보직 변경 (대대 범위: 중대장 임명 포함)
        r = bc.patch(base + f"/api/hq/members/{cc_member_id}/assignment", json={"position_id": 9, "unit_id": 10}, timeout=10)
        check("assignment: 대대장 → 이중대 중대장 복원(중대장 임명) → 200", r.status_code == 200 and r.json()["member"]["position"]["name"] == "중대장" and r.json()["member"]["unit"]["id"] == 10)
        r = bc.patch(base + f"/api/hq/members/{soldier1_member_id}/assignment", json={"position_id": 9, "unit_id": 13}, timeout=10)
        check("assignment: 대대장 → 김군경 2중대장 임명 → 200", r.status_code == 200 and r.json()["member"]["position"]["name"] == "중대장" and r.json()["member"]["unit"]["id"] == 13)
        check("assignment: 대대장 → 김군경 원복(군사경찰 · 1중대) → 200", bc.patch(base + f"/api/hq/members/{soldier1_member_id}/assignment", json={"position_id": 20, "unit_id": 10}, timeout=10).status_code == 200)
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

        r = bc.post(base + "/api/hq/points", json={"member_id": 1, "delta": 5, "reason": "범위 밖 지급 시도"}, timeout=10)
        check("battalion_cmd: 스쿠프 밖(玄雪 · 군사경찰단 본부) 포인트 지급 → 403 POINT_SCOPE_MISMATCH",
              r.status_code == 403 and err_code(r)[0] == "POINT_SCOPE_MISMATCH", r.text[:200])
        check("battalion_cmd: 명부 수정 → 403", bc.patch(base + f"/api/hq/members/{soldier1_member_id}", json={"note": "x"}, timeout=10).status_code == 403)
        check("battalion_cmd: 역할 매핑 / 감사 로그 / 접속 기록 / 사용자 → 403", all(bc.get(base + p, timeout=10).status_code == 403 for p in ["/api/hq/role_mappings", "/api/hq/audit_logs", "/api/hq/login_logs", "/api/hq/users"]))

        # ══════════════════════════════════════════════════════════
        print("\n[6] hr(인사과 · 정인사) — 포인트 일일 한도 없음 · 명부 수정 · 진급 검토/추천 (승인·전입승인은 403)")
        hr = login_discord_user(base, "hr1")
        me_hr = hr.get(base + "/auth/me", timeout=10).json()["user"]
        check("hr: 권한 목록 = 포인트·명부수정·진급추천·명부조회", set(me_hr["permissions"]) == {
            "enlistment.apply", "leave.apply", "promotion.apply", "roster.view", "member.edit",
            "points.view", "points.grant", "promotion.review", "settlement.view_all"}, str(me_hr["permissions"]))
        members = hr.get(base + "/api/hq/members", timeout=10).json()
        check("hr: members 6명 · 포인트 포함", members["total"] == 6 and "points" in members["items"][0], str(members["total"]))
        md = hr.get(base + "/api/hq/members/1", timeout=10).json()["member"]
        check("hr: members/1 상세 = 玄雪 · 중령 · 군사경찰단장 · 기간 0/2", md["rank"] == "중령" and md["position"]["name"] == "군사경찰단장" and md["period"]["steps_used"] == 0)
        check("hr: members/999 → 404", hr.get(base + "/api/hq/members/999", timeout=10).status_code == 404)

        r = hr.patch(base + f"/api/hq/members/{soldier2_member_id}", json={"note": "전입 반려 — 2중대 정원 마감", "server_tag": "ROKA"}, timeout=10)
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

        # 포인트 일일 지급 한도 없음 (김군경) — 200P 초과·대량 지급도 정상 200
        r = hr.post(base + "/api/hq/points", json={"member_id": soldier1_member_id, "delta": 150, "reason": "테스트 활동", "category": "활동"}, timeout=10)
        d = r.json()
        check("points: +150P 지급 → 200 · 오늘 150P · 한도 없음(daily_limit null)", r.status_code == 200 and d["summary"]["today_granted"] == 150 and d["summary"]["daily_limit"] is None and d["summary"]["remaining_today"] is None and d["summary"].get("unlimited") is True, json.dumps(d, ensure_ascii=False)[:200])
        r = hr.post(base + "/api/hq/points", json={"member_id": soldier1_member_id, "delta": 60, "reason": "200P 초과 지급", "category": "활동"}, timeout=10)
        d = r.json()
        check("points: +60P (200P 초과) → 200 정상 지급 · 오늘 210P", r.status_code == 200 and d["summary"]["today_granted"] == 210, json.dumps(d, ensure_ascii=False)[:200])
        r = hr.post(base + "/api/hq/points", json={"member_id": soldier1_member_id, "delta": 500, "reason": "한도 없음 확인 500P", "category": "훈련"}, timeout=10)
        d = r.json()
        check("points: +500P 대량 지급 → 200 · 오늘 710P", r.status_code == 200 and d["summary"]["today_granted"] == 710, json.dumps(d, ensure_ascii=False)[:200])
        r = hr.post(base + "/api/hq/points", json={"member_id": soldier1_member_id, "delta": 40, "reason": "추가 지급", "category": "활동"}, timeout=10)
        check("points: +40P 추가 지급 → 200 (한도 소진 없음) · 오늘 750P", r.status_code == 200 and r.json()["summary"]["today_granted"] == 750 and r.json()["summary"]["remaining_today"] is None)
        r = hr.post(base + "/api/hq/points", json={"member_id": soldier1_member_id, "delta": -30, "reason": "차감 테스트", "category": "활동"}, timeout=10)
        check("points: -30P 차감 → 200 · 분류 '차감' · 잔액 720P", r.status_code == 200 and r.json()["entry"]["category"] == "차감" and r.json()["summary"]["total"] == 720, json.dumps(r.json(), ensure_ascii=False)[:200])
        r = hr.post(base + "/api/hq/points", json={"member_id": soldier1_member_id, "delta": 100001, "reason": "안전 상한 초과", "category": "활동"}, timeout=10)
        check("points: 1회 100,001P → 400 INVALID_DELTA (안전 상한 100,000P)", r.status_code == 400 and err_code(r)[0] == "INVALID_DELTA")
        check("points: delta 0 → 400", hr.post(base + "/api/hq/points", json={"member_id": 1, "delta": 0, "reason": "0"}, timeout=10).status_code == 400)
        r = hr.post(base + "/api/hq/points", json={"member_id": 1, "delta": 10, "reason": " ", "category": "활동"}, timeout=10)
        check("points: 사유 공백 → 400 REASON_REQUIRED", r.status_code == 400 and err_code(r)[0] == "REASON_REQUIRED")
        r = hr.post(base + "/api/hq/points", json={"member_id": 1, "delta": 10, "reason": "분류 오류", "category": "없는분류"}, timeout=10)
        check("points: 잘못된 분류 → 400 INVALID_CATEGORY", r.status_code == 400 and err_code(r)[0] == "INVALID_CATEGORY")
        r = hr.post(base + "/api/hq/points", json={"member_id": 999, "delta": 10, "reason": "x"}, timeout=10)
        check("points: 없는 인원 → 404 MEMBER_NOT_FOUND", r.status_code == 404 and err_code(r)[0] == "MEMBER_NOT_FOUND")
        pl = hr.get(base + "/api/hq/points", params={"member_id": soldier1_member_id}, timeout=10).json()
        check("points 목록: 김군경 5건 · 오늘 750P · 잔액 720P · 일일 한도 null", pl["total"] == 5 and pl["summary"]["today_granted"] == 750 and pl["summary"]["total"] == 720 and pl["granted_today_total"] == 750 and pl["daily_limit"] is None and pl["summary"]["daily_limit"] is None, json.dumps(pl["summary"]))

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
        check("summary: 오늘 지급 포인트 750P · 보직 충원 5/30 (군사경찰단장·대대장·인사과장·중대장·군사경찰)",
              st["points_granted_today"] == 750 and st["positions_filled"] == 5 and st["positions_total"] == 30, json.dumps(st))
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
        need = {"auth.register", "auth.login.demo", "auth.consent", "user.tier.update", "role_mapping.update",
                "points.grant", "points.deduct", "promotion.request", "promotion.recommend", "promotion.approve", "promotion.reject",
                "enlistment.request", "enlistment.approve", "enlistment.reject", "leave.request", "leave.approve", "leave.release",
                "recommendation.create", "recommendation.approve", "recommendation.reject", "ban.create", "ban.release",
                "member.update", "member.assignment.update", "notice.create", "notice.update", "notice.delete"}
        missing = need - actions
        check("audit_logs: 주요 작업 28종 모두 기록", not missing, f"누락: {missing}")
        au_lr = ad.get(base + "/api/hq/audit_logs", params={"action": "leave.release"}, timeout=10).json()
        lr_modes = sorted(json.loads(a["detail"] or "{}").get("mode") for a in au_lr["items"])
        check("audit_logs: 휴가 해제 감사 — 본인 조기 복귀(self_early_return) · 권한자 해제(approver) 구분 기록",
              len(au_lr["items"]) == 2 and lr_modes == ["approver", "self_early_return"], json.dumps(au_lr["items"], ensure_ascii=False)[:300])
        au_f = ad.get(base + "/api/hq/audit_logs", params={"action": "promotion"}, timeout=10).json()
        check("audit_logs: action 필터 'promotion'", au_f["total"] >= 8 and all("promotion" in a["action"] for a in au_f["items"]))
        au_e = ad.get(base + "/api/hq/audit_logs", params={"action": "enlistment"}, timeout=10).json()
        check("audit_logs: 전입 승인 감사 기록에 부대·보직·계급 포함", any(a["action"] == "enlistment.approve" and "1중대" in (a["detail"] or "") and "군사경찰" in (a["detail"] or "") and "군사경찰단" in (a["detail"] or "") for a in au_e["items"]), json.dumps(au_e["items"][:1], ensure_ascii=False)[:300])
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
        check("admin: 포인트 지급 → 200 (오늘 합계 760P)", r.status_code == 200 and ad.get(base + "/api/hq/points", timeout=10).json()["granted_today_total"] == 760)
        check("admin: 명부 수정 → 200", ad.patch(base + f"/api/hq/members/{soldier1_member_id}", json={"note": "총관리자 메모"}, timeout=10).status_code == 200)
        check("admin: 보직 변경(전체 범위 · 전입 대기 인원 배정) → 200", ad.patch(base + f"/api/hq/members/{soldier2_member_id}/assignment", json={"position_id": 20, "unit_id": 13}, timeout=10).status_code == 200)
        check("admin: GET /hq → 200", ad.get(base + "/hq", timeout=10).status_code == 200)
        check("로그인 상태에서 GET /login → /hq 리다이렉트", ad.get(base + "/login", allow_redirects=False, timeout=10).status_code in (302, 307))

        # ── ZERO-LEAK UI: 역할별 /hq HTML 에 권한 없는 탭·패널이 아예 렌더링되지 않음 ──
        all_tabs = ["overview", "myinfo", "settlement", "enlistments", "promotions", "leaves", "members",
                    "points", "recommendations", "bans", "notices", "roles", "users", "audit", "loginlogs"]
        role_tabs = {
            "member": (member, ["myinfo", "promotions", "leaves"]),
            "hr": (hr, ["myinfo", "promotions", "leaves", "points", "members"]),
            "company_cmd": (cc, ["myinfo", "enlistments", "promotions", "leaves", "points", "members", "notices", "recommendations"]),
            "battalion_cmd": (bc, ["myinfo", "enlistments", "promotions", "leaves", "points", "members", "notices", "recommendations", "bans"]),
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
        # 승인 권한자(enlistment.review)의 '전입 심사' 탭 — 신청 작성 폼 없이 신청자 목록만 노출
        check("승인권자(company_cmd) /hq 전입 심사: 탭·패널·신청자 목록·상태 필터(대기/승인/반려) 노출 · #enlistForm 신청 폼 미노출",
              all(k in cc_html for k in ['data-tab="enlistments"', 'id="panel-enlistments"', 'id="enlistTable"',
                                        'id="enlFilterTabs"', 'data-enl-filter="pending"', 'data-enl-filter="approved"', 'data-enl-filter="rejected"'])
              and all(k not in cc_html for k in ['id="enlistForm"', 'id="enlistUnit"', 'id="enlistBattalion"', 'id="enlistCompany"',
                                                 'id="enlistPosition"', 'id="enlistRank"', 'id="enlistApproverHint"']),
              "approver enlistments panel mismatch")
        check("승인권자 없는 member/hr: data-tab=enlistments · panel-enlistments · enlistTable · enlistForm 모두 없음",
              all(k not in member_html and k not in hr_html for k in ['data-tab="enlistments"', 'id="panel-enlistments"', 'id="enlistTable"', 'id="enlistForm"']))
        bc_html = bc.get(base + "/hq", timeout=10).text
        check("ZERO-LEAK battalion_cmd: 역할·권한·감사 로그·접속 기록·사용자 계정 없음",
              all(w not in bc_html for w in ["역할·권한", "감사 로그", "접속 기록", "사용자 계정", "roleMappingRoot", "auditTable", "usersTable"]))
        admin_html = ad.get(base + "/hq", timeout=10).text
        check("ZERO-LEAK admin: 전체 15개 탭(역할·권한·사용자 계정·감사 로그·접속 기록 포함) + 비밀번호 변경 모달",
              all(f'data-tab="{t}"' in admin_html for t in all_tabs) and 'id="pwModal"' in admin_html and 'id="pwForm"' in admin_html)
        check("승인권자(battalion_cmd·admin)도 /hq 에 전입 신청 작성 폼(#enlistForm) 없음 · 전입 심사 목록만",
              all('id="enlistForm"' not in x and 'id="enlistTable"' in x for x in [bc_html, admin_html]))

        check("admin: logout → ok", ad.post(base + "/auth/logout", timeout=10).json().get("ok") is True)
        check("admin 로그아웃 후 audit_logs → 401", ad.get(base + "/api/hq/audit_logs", timeout=10).status_code == 401)

        # ══════════════════════════════════════════════════════════
        print("\n[8] 정적 자산 · 모션·사운드(fx.js) · 브랜딩 · Jinja 렌더 검증")
        for asset in ["/static/css/style.css", "/static/js/fx.js", "/static/js/common.js", "/static/js/hq.js",
                      "/static/js/home.js", "/static/js/login.js", "/static/js/register.js", "/static/js/org.js",
                      "/static/js/guide.js", "/static/js/lookup.js", "/static/js/news.js", "/static/js/unit.js",
                      "/static/js/consent.js", "/static/js/news_detail.js", "/static/img/favicon.svg", "/static/img/rokf-logo.jpg"]:
            check(f"GET {asset} → 200", anon.get(base + asset, timeout=10).status_code == 200)

        fx_js = anon.get(base + "/static/js/fx.js", timeout=10).text
        css = anon.get(base + "/static/css/style.css", timeout=10).text
        check("fx.js: Web Audio AudioContext 가드(window.AudioContext || webkitAudioContext + try/catch)", "window.AudioContext || window.webkitAudioContext" in fx_js and "try {" in fx_js)
        check("fx.js: 효과음 종류 (click·login·point·approve·reject·denied·error)", all(k in fx_js for k in ["click:", "login:", "point:", "approve:", "reject:", "denied:", "error:"]))
        check("fx.js: 음소거 토글 localStorage 'army-hr-sfx' 저장", "army-hr-sfx" in fx_js and "sfxToggle" in fx_js and "localStorage.setItem" in fx_js)
        check("fx.js: 승인 도장 스탬프 · 쉐이크 · 카운트업 · 스태거 · 펄스", all(k in fx_js for k in ["fx-stamp-overlay", "fx-stamp-seal", "fx-shake", "countUp", "stagger", "pulse"]))
        check("style.css: 스탬프 쾅 · 쉐이크 · 스태거 · 타이머 펄스 · 페이지 진입 키프레임", all(k in css for k in ["@keyframes fx-stamp-slam", "@keyframes fx-shake-kf", "@keyframes fx-stagger-in", "@keyframes fx-timer-pulse", "@keyframes fx-page-in"]))
        check("style.css: 5단계 티어 칩(tier-hr·company_cmd·battalion_cmd) · 계급장 뱃지", all(k in css for k in [".tier-hr", ".tier-company_cmd", ".tier-battalion_cmd", ".rank-badge", ".rank-insignia"]))
        check("style.css: @view-transition 크로스페이드 · 페이지 퇴장(fx-page-out) · 방향성 패널 전환 · 진행 바 · 모달 퇴장 키프레임",
              all(k in css for k in ["@view-transition", "@keyframes fx-page-out", "@keyframes fx-panel-in-left", "@keyframes fx-panel-in-right",
                                    "@keyframes fx-backdrop-out", "@keyframes fx-modal-out", "@keyframes fx-sheet-down", ".fx-progress", ".hq-nav-ind", ".m-tabbar__ind"]))
        check("fx.js: 내부 링크 퇴장 전환(fx-page-out) · bfcache pageshow 해제 · 진행 바 · hideOverlay · flash · prefers-reduced-motion",
              all(k in fx_js for k in ["fx-page-out", "pageshow", "fxProgress", "hideOverlay", "flash", "prefers-reduced-motion"]))
        base_html = anon.get(base + "/", timeout=10).text
        check("base.html: 상단 음소거 토글 버튼(id=sfxToggle) + fx.js 로드", 'id="sfxToggle"' in base_html and "/static/js/fx.js" in base_html)
        check("base.html: 대한민국 육군 인사행정체계 브랜드 + 비공식 고지", "대한민국 육군 인사행정체계" in base_html and "비공식 인사행정 도구" in base_html)
        check("ROKF 로고: base.html 시작 스플래시(#rokfSplash) · 헤더 로고 썸네일(.pubh__logo-img) · 파비콘 반영",
              all(k in base_html for k in ['id="rokfSplash"', '/static/img/rokf-logo.jpg', "rokf_splash_done",
                                           'class="pubh__logo-img"', 'rel="icon" type="image/jpeg"']))
        check("ROKF 로고: fx.js 세션당 1회 스플래시 제어(initSplash · rokf_splash_done · is-leaving)",
              all(k in fx_js for k in ["initSplash", "rokfSplash", "rokf_splash_done", "rokf-splash-on", "is-leaving"]))
        check("ROKF 로고: style.css 스플래시 키프레임(rokf-splash-in/pop/bar/out) + 로고 라운드 스타일",
              all(k in css for k in ["@keyframes rokf-splash-in", "@keyframes rokf-splash-pop", "@keyframes rokf-splash-bar",
                                     "@keyframes rokf-splash-out", ".rokf-splash__logo", ".lg-logo", ".reg-brand__logo", ".pubh__logo-img"]))
        lg_ro = anon.get(base + "/login", timeout=10).text
        rg_ro = anon.get(base + "/register", timeout=10).text
        check("ROKF 로고: 로그인 카드(.lg-logo) · 회원가입 Discord 카드(.reg-brand__logo)에 부대 로고 배지",
              'class="lg-logo"' in lg_ro and '/static/img/rokf-logo.jpg' in lg_ro
              and 'class="reg-brand__logo"' in rg_ro and '/static/img/rokf-logo.jpg' in rg_ro)
        check("공개 홈: 보직 30종 안내 · 제3보병사단/군사경찰단 분리 표기 · 구 브랜드 잔존 없음",
              "30종" in base_html and "제3보병사단" in base_html and "군사경찰단" in base_html and "제3보병사단 군사경찰단" not in base_html and "국제평화지원단" not in base_html)

        for path in ["/", "/news", "/news/1", "/guide", "/org", "/units/mp", "/units/3div", "/lookup", "/login", "/register", "/terms", "/terms?tab=privacy"]:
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
            check("DEMO_MODE=false /login: 메인 UI는 Discord 로그인 단일 버튼 + 관리자 비상 로그인은 접이식 details",
                  'id="discordLoginBtn"' in lg_html and "Discord로 로그인" in lg_html and 'id="adminEmergency"' in lg_html and '<details class="lg-admin-emergency"' in lg_html)
            r = a2.get(base2 + "/auth/discord", allow_redirects=False, timeout=10)
            check("OAuth 미설정 서버: GET /auth/discord → /login?notice=oauth 안내", r.status_code in (302, 307) and "/login?notice=oauth" in r.headers.get("location", ""), r.headers.get("location", ""))
            rg2 = a2.get(base2 + "/register", timeout=10).text
            check("OAuth 미설정 서버 /register(비로그인): Discord CTA 카드만 · 로컬 가입 폼 없음",
                  'id="registerDiscordBtn"' in rg2 and all(k not in rg2 for k in ['id="regLoginId"', 'id="regPassword"', 'type="password"']))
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

        # ── 총관리자(Owner) 디스코드 ID 자동 보완 + 자동 연결 ──
        OWNER_ID = "1467151865778012377"
        p5, base5, lf5, lp5 = start_aux_server(tmpdir, "aux_owner", {
            "ADMIN_PASSWORD": "OwnerAdmin!2026",
            "DISCORD_OWNER_ID": OWNER_ID,
            "DISCORD_CLIENT_ID": "test-client-id",
            "DISCORD_CLIENT_SECRET": "test-client-secret",
            "DISCORD_GUILD_ID": "",
            "DISCORD_API_BASE": oauth_api,
        })
        try:
            check("보조 서버④(OWNER ID · OAuth) 기동", wait_ready(base5, p5), lp5.read_text(encoding="utf-8")[-500:] if lp5.exists() else "")
            s5 = login_local(base5, "ggcro101", "OwnerAdmin!2026")
            m1o = s5.get(base5 + "/api/hq/members/1", timeout=10).json()["member"]
            check("OWNER 마이그레이션: members id=1 玄雪 discord_id 가 DISCORD_OWNER_ID 로 자동 채워짐", m1o.get("discord_id") == OWNER_ID, str(m1o.get("discord_id")))
            con5 = sqlite3.connect(str(tmpdir / "aux_owner.db"))
            con5.execute("UPDATE members SET discord_id=NULL WHERE id=1")
            con5.execute("DELETE FROM users WHERE discord_id=?", (OWNER_ID,))
            con5.commit()
            con5.close()
            OAUTH_CODES["code-owner"] = {"id": OWNER_ID, "username": "sae_ru", "global_name": "玄雪", "avatar": None}
            os5 = requests.Session()
            discord_login(base5, os5, "code-owner", "/hq")
            me5 = os5.get(base5 + "/auth/me", timeout=10).json()
            check("OWNER Discord 로그인: tier=admin · linked_member_id=1 자동 연결",
                  me5.get("logged_in") and me5["user"]["tier"] == "admin" and me5["user"]["linked_member_id"] == 1, json.dumps(me5.get("user"), ensure_ascii=False)[:300])
            m1o2 = os5.get(base5 + "/api/hq/members/1", timeout=10).json()["member"]
            check("OWNER Discord 로그인: members id=1 discord_id 가 비어 있으면 자동 채움", m1o2.get("discord_id") == OWNER_ID, str(m1o2.get("discord_id")))
            check("OWNER 봇 DM 대상: member id=1 디스코드 ID 확보 (진급 승인 등 DM 정상 발송 가능)", m1o2.get("discord_id") == OWNER_ID)
        finally:
            try:
                p5.send_signal(signal.SIGTERM); p5.wait(timeout=8)
            except Exception:
                try: p5.kill()
                except Exception: pass
            lf5.close()

        # ── 레거시 DB(SQLite) 마이그레이션 검증: 구 편제(소대 8·보직 24) → 신 편제(분리·소대 제거·계층 컬럼) ──
        legacy_db = tmpdir / "legacy.db"
        env_leg = os.environ.copy()
        for k in ["DATABASE_URL", "DEMO_MODE", "ADMIN_PASSWORD", "ADMIN_PASSWORD_HASH", "DISCORD_BOT_TOKEN", "DISCORD_API_BASE"]:
            env_leg.pop(k, None)
        env_leg.update({
            "DB_PATH": str(legacy_db),
            "SESSION_SECRET": "test-secret-key-for-smoke-test-0123456789",
            "DISCORD_OWNER_ID": OWNER_ID,
            "DISCORD_CLIENT_ID": "", "DISCORD_CLIENT_SECRET": "", "DISCORD_GUILD_ID": "",
        })
        subprocess.run([sys.executable, "-c", "from app.db import init_db; init_db()"], cwd=str(ROOT), env=env_leg, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        cl = sqlite3.connect(str(legacy_db))
        cl.execute("DELETE FROM units WHERE id BETWEEN 23 AND 28")
        cl.execute("ALTER TABLE enlistments DROP COLUMN battalion")
        cl.execute("ALTER TABLE enlistments DROP COLUMN company")
        cl.execute("UPDATE units SET name='제3보병사단 군사경찰단', parent_id=3, sort_order=4 WHERE id=5")
        for uid, slug, nm, par in [(11, "mp_1bn_1co_1pl", "1중대 1소대", 10), (12, "mp_1bn_1co_2pl", "1중대 2소대", 10),
                                   (14, "mp_1bn_2co_1pl", "2중대 1소대", 13), (15, "mp_1bn_2co_2pl", "2중대 2소대", 13),
                                   (18, "mp_2bn_3co_1pl", "3중대 1소대", 17), (19, "mp_2bn_3co_2pl", "3중대 2소대", 17),
                                   (21, "mp_2bn_4co_1pl", "4중대 1소대", 20), (22, "mp_2bn_4co_2pl", "4중대 2소대", 20)]:
            cl.execute("INSERT INTO units(id,slug,name,name_en,parent_id,kind,sort_order,description) VALUES(?,?,?,?,?,?,?,?)",
                       (uid, slug, nm, "platoon", par, "platoon", 30 + uid, ""))
        cl.executemany("INSERT INTO positions(id,name,category,scope,rank_hint,sort_order,description) VALUES(?,?,?,?,?,?,?)", [
            (12, "소대장", "지휘", "platoon", "소위 ~ 중위", 12, ""), (13, "분대장", "지휘", "platoon", "병장 ~ 중사", 13, ""),
            (23, "부소대장", "지휘", "platoon", "하사 ~ 소위", 23, ""),
        ])
        # 기존 라이브 DB에 육군 주임원사(id=33)가 없는 상태를 모사 → 재기동 시 멱등 추가 검증
        cl.execute("DELETE FROM positions WHERE id=33")
        cl.execute("UPDATE positions SET scope='platoon' WHERE id IN (20,21)")
        cl.execute("INSERT INTO members(id,display_name,discord_id,status,rank,position_id,unit_id,created_at) VALUES(2,'레거시소대원','local:legacy','active','이병',13,11,'2026-12-01T00:00:00+00:00')")
        cl.execute("INSERT INTO enlistments(id,applicant_discord_id,applicant_name,desired_unit_id,desired_position_id,desired_rank,status,created_at) VALUES(50,'local:legacy2','레거시신청',12,23,'이병','pending','2026-12-01T00:00:00+00:00')")
        cl.execute("UPDATE meta SET value='2026-12-28.1' WHERE key='seed_version'")
        cl.commit()
        cl.close()
        subprocess.run([sys.executable, "-c", "from app.db import init_db; init_db()"], cwd=str(ROOT), env=env_leg, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        cl = sqlite3.connect(str(legacy_db))
        cl.row_factory = sqlite3.Row
        u5 = cl.execute("SELECT * FROM units WHERE id=5").fetchone()
        pl_cnt = cl.execute("SELECT COUNT(*) c FROM units WHERE kind='platoon'").fetchone()["c"]
        pos_pl = cl.execute("SELECT COUNT(*) c FROM positions WHERE scope='platoon'").fetchone()["c"]
        pos_cnt = cl.execute("SELECT COUNT(*) c FROM positions").fetchone()["c"]
        cols_leg = [r["name"] for r in cl.execute("PRAGMA table_info(enlistments)").fetchall()]
        mem2 = cl.execute("SELECT * FROM members WHERE id=2").fetchone()
        enl50 = cl.execute("SELECT * FROM enlistments WHERE id=50").fetchone()
        m1_leg = cl.execute("SELECT * FROM members WHERE id=1").fetchone()
        p20_scope = cl.execute("SELECT scope FROM positions WHERE id=20").fetchone()["scope"]
        p33 = cl.execute("SELECT id, name, scope, sort_order FROM positions WHERE name='육군 주임원사'").fetchall()
        p33_cnt = cl.execute("SELECT COUNT(*) c FROM positions WHERE id=33").fetchone()["c"]
        p32 = cl.execute("SELECT sort_order FROM positions WHERE id=32").fetchone()["sort_order"]
        new3 = cl.execute("SELECT COUNT(*) c FROM units WHERE slug IN ('3div_1bn','3div_1bn_1co','3div_2bn_4co')").fetchone()["c"]
        cl.close()
        check("마이그레이션: 군사경찰단(id=5) '군사경찰단' · parent=대한민국 육군(1) · 독립 분리", u5["name"] == "군사경찰단" and u5["parent_id"] == 1)
        check("마이그레이션: 소대 부대 8개·소대 보직 3개 제거 · 보직 30종 · 군사경찰 scope=company", pl_cnt == 0 and pos_pl == 0 and pos_cnt == 30 and p20_scope == "company")
        check("마이그레이션(멱등): 기존 DB에 없던 육군 주임원사(id=33 · scope=hq · sort_order 29) 자동 추가 · 무직책(32) 정렬 30 · 중복 없음",
              len(p33) == 1 and p33_cnt == 1 and p33[0]["id"] == 33 and p33[0]["scope"] == "hq" and p33[0]["sort_order"] == 29 and p32 == 30,
              json.dumps([dict(r) for r in p33], ensure_ascii=False) + f" p32={p32}")
        check("마이그레이션: 제3보병사단 신규 대대·중대 편제 추가", new3 == 3)
        check("마이그레이션: 소대 소속 인원(2)·신청(50) → 상위 중대·기본 보직(일반병)으로 안전 흡수",
              mem2["unit_id"] == 10 and mem2["position_id"] == 21 and enl50["desired_unit_id"] == 10 and enl50["desired_position_id"] == 21,
              json.dumps({"mem2": [mem2["unit_id"], mem2["position_id"]], "enl50": [enl50["desired_unit_id"], enl50["desired_position_id"]]}))
        check("마이그레이션: enlistments battalion·company 컬럼 추가 + 기존 신청 백필(제1대대·1중대)",
              "battalion" in cols_leg and "company" in cols_leg and enl50["battalion"] == "제1대대" and enl50["company"] == "1중대", str(dict(enl50))[:200])
        check("마이그레이션: 玄雪(id=1) 소속·보직 유지 + DISCORD_OWNER_ID 로 discord_id 자동 채움",
              m1_leg["unit_id"] == 6 and m1_leg["position_id"] == 5 and m1_leg["discord_id"] == OWNER_ID)

        # ══════════════════════════════════════════════════════════
        print("\n[10] 디스코드 봇 개인 DM 알림 — varok.io 스타일 리치 임베드")
        # ── 10-1. 임베드 포맷 · 토큰 미설정 스킵 · 모의 훅 단위 검증 (인프로세스) ──
        sys.path.insert(0, str(ROOT))
        from app import discord_dm, rules as hr_rules  # noqa: E402

        check("임베드 색상 상수 = 초록 0x22735C · 빨강 0xB1412A · 황토 0x85580A · 슬레이트 0x1F4D6A",
              (discord_dm.COLOR_APPROVE, discord_dm.COLOR_REJECT, discord_dm.COLOR_REVIEW, discord_dm.COLOR_CHANGE)
              == (0x22735C, 0xB1412A, 0x85580A, 0x1F4D6A))
        fixed_now = datetime(2026, 12, 28, 12, 54, tzinfo=hr_rules.KST)
        emb = discord_dm.build_embed(
            header=discord_dm.HEADER_POINT_GRANT, title="+6P", color=discord_dm.COLOR_APPROVE,
            unit="군사경찰단", detail="활동 · 훈련 우수 · 누적 156P",
            actor_name="ekabs1192", actor_rank="상사", action="지급", link_label="내 포인트",
            site_url="https://army-hr-web.onrender.com", now=fixed_now,
        )
        emb_lines = emb["description"].split("\n")
        check("embed(varok): author 라벨 '포인트 지급' · title '+6P' · color 초록 0x22735C",
              "포인트 지급" in emb["author"]["name"] and emb["title"] == "+6P" and emb["color"] == 0x22735C,
              json.dumps(emb, ensure_ascii=False))
        check("embed(varok): description = 부대명 → 사유 → 구분선 → 처리자+계급+동작 · 시각 · 링크",
              emb_lines[0] == "군사경찰단" and "활동 · 훈련 우수 · 누적 156P" in emb_lines[1]
              and set(emb_lines[2]) == {"─"}
              and emb_lines[3] == "ekabs1192 상사 지급 · 오늘 12:54 · [내 포인트](https://army-hr-web.onrender.com/hq)",
              json.dumps(emb_lines, ensure_ascii=False))
        emb_approve = discord_dm.build_embed(
            header=discord_dm.HEADER_LEAVE, title="승인", color=discord_dm.COLOR_APPROVE,
            unit="군사경찰단", detail="2026-12-29 ~ 2026-12-30",
            actor_name="DUBU_273", actor_rank="대위", action="승인", link_label="내 휴가",
            site_url="https://army-hr-web.onrender.com", now=fixed_now,
        )
        check("embed(varok): 휴가 승인 — 휴가 라벨 · '승인' · 처리자 대위 승인 · [내 휴가](SITE_URL/hq)",
              "휴가" in emb_approve["author"]["name"] and emb_approve["title"] == "승인"
              and emb_approve["color"] == 0x22735C
              and "DUBU_273 대위 승인 · 오늘 12:54 · [내 휴가](https://army-hr-web.onrender.com/hq)" in emb_approve["description"])
        emb_reject = discord_dm.build_embed(
            header=discord_dm.HEADER_ENLISTMENT, title="반려", color=discord_dm.COLOR_REJECT,
            unit="군사경찰단", actor_name="최대대", actor_rank="대위", action="반려",
            link_label="내 전입", site_url=None, now=fixed_now,
        )
        check("embed(varok): 반려 — 빨강 0xB1412A · SITE_URL 기본값 army-hr-web.onrender.com",
              emb_reject["title"] == "반려" and emb_reject["color"] == 0xB1412A
              and "[내 전입](https://army-hr-web.onrender.com/hq)" in emb_reject["description"])
        emb_reco = discord_dm.build_embed(
            header=discord_dm.HEADER_RECOMMENDATION, title="표창 추천", color=discord_dm.COLOR_REVIEW,
            unit="x", actor_name="이중대", actor_rank="이병", action="추천", link_label="인사행정", now=fixed_now,
        )
        emb_assign = discord_dm.build_embed(
            header=discord_dm.HEADER_ASSIGNMENT, title="분대장", color=discord_dm.COLOR_CHANGE,
            unit="x", actor_name="a", actor_rank="대위", action="보직 변경", link_label="인사행정", now=fixed_now,
        )
        check("embed(varok): 추천=황토 0x85580A · 보직 변경=슬레이트 0x1F4D6A · 다른 날 시각 'MM/DD HH:MM'",
              emb_reco["color"] == 0x85580A and emb_assign["color"] == 0x1F4D6A
              and discord_dm.time_label("2026-12-27T09:05:00+09:00", fixed_now) == "12/27 09:05")

        class _NoTokenSettings:
            DISCORD_BOT_TOKEN = ""
            SITE_URL = ""

        class _TokenSettings:
            DISCORD_BOT_TOKEN = "test-bot-token"
            SITE_URL = "https://army-hr-web.onrender.com"

        sent_hooks: list[dict] = []
        no_token_result = discord_dm.send_user_dm(
            _NoTokenSettings(), "123456789012345678", emb, dispatch_fn=sent_hooks.append, background=False
        )
        check("DISCORD_BOT_TOKEN 미설정: 예외 없이 스킵(False) · 발송 훅 미호출",
              no_token_result is False and sent_hooks == [])
        check("local:* / demo-* 계정은 알림 대상에서 제외 · 숫자 디스코드 ID만 허용",
              discord_dm.is_notifiable_discord_id("local:soldier1") is False
              and discord_dm.is_notifiable_discord_id("demo-admin") is False
              and discord_dm.is_notifiable_discord_id("") is False
              and discord_dm.is_notifiable_discord_id("123456789012345678") is True)
        discord_dm.send_user_dm(
            _TokenSettings(), "123456789012345678", emb, dispatch_fn=sent_hooks.append, background=False
        )
        check("모의 발송 훅(dispatch_fn): 대상 discord_id + 임베드 그대로 전달",
              len(sent_hooks) == 1 and sent_hooks[0]["discord_id"] == "123456789012345678"
              and sent_hooks[0]["embed"] == emb)

        rt_yaml = (ROOT / "render.yaml").read_text(encoding="utf-8")
        check("render.yaml: DISCORD_BOT_TOKEN = sync:false (평문 없음) + SITE_URL 기본값",
              "- key: DISCORD_BOT_TOKEN\n        sync: false" in rt_yaml and "key: SITE_URL" in rt_yaml
              and "army-hr-web.onrender.com" in rt_yaml)
        env_example = (ROOT / ".env.example").read_text(encoding="utf-8")
        check(".env.example: DISCORD_BOT_TOKEN / SITE_URL 항목 기재",
              "DISCORD_BOT_TOKEN=" in env_example and "SITE_URL=https://army-hr-web.onrender.com" in env_example)
        hz_main = requests.get(base + "/healthz", timeout=10).json()
        check("/healthz(메인 서버 · 토큰 미설정): bot_notify_ready=false",
              hz_main.get("bot_notify_ready") is False and hz_main.get("status") == "ok", str(hz_main))

        # ── 10-2. Discord REST v10 호출 검증 (가짜 HTTP 서버) ──
        import threading as _threading  # noqa: E402

        fake_calls: list[tuple[str, str]] = []
        fake_mode = {"block": False}

        class _FakeDiscord(BaseHTTPRequestHandler):
            def log_message(self, *args):  # noqa: D401
                pass

            def do_POST(self):
                length = int(self.headers.get("Content-Length") or 0)
                if length:
                    self.rfile.read(length)
                fake_calls.append((self.path, self.headers.get("Authorization", "")))
                if self.path == "/users/@me/channels":
                    payload = json.dumps({"id": "999999999999999999"}).encode()
                    self.send_response(200)
                elif self.path.endswith("/messages"):
                    if fake_mode["block"]:
                        payload = json.dumps({"code": 50007, "message": "Cannot send messages to this user"}).encode()
                        self.send_response(403)
                    else:
                        payload = json.dumps({"id": "1"}).encode()
                        self.send_response(200)
                else:
                    payload = b"{}"
                    self.send_response(404)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)

        fake_srv = ThreadingHTTPServer(("127.0.0.1", 0), _FakeDiscord)
        _threading.Thread(target=fake_srv.serve_forever, daemon=True).start()
        try:
            discord_dm.clear_channel_cache()
            os.environ["DISCORD_API_BASE"] = f"http://127.0.0.1:{fake_srv.server_address[1]}"
            ok_real = discord_dm.send_user_dm(_TokenSettings(), "123456789012345678", emb, background=False)
            calls_first = list(fake_calls)
            ok_cached = discord_dm.send_user_dm(_TokenSettings(), "123456789012345678", emb, background=False)
            calls_cached = list(fake_calls)
            fake_mode["block"] = True
            blocked = discord_dm.send_user_dm(_TokenSettings(), "123456789012345678", emb, background=False)
            fake_mode["block"] = False
            ok_after_unblock = discord_dm.send_user_dm(_TokenSettings(), "123456789012345678", emb, background=False)
        finally:
            os.environ.pop("DISCORD_API_BASE", None)
            fake_srv.shutdown()
            fake_srv.server_close()
            discord_dm.clear_channel_cache()
        check("디스코드 REST v10: POST /users/@me/channels → /channels/{id}/messages · Authorization: Bot {토큰}",
              ok_real is True and calls_first == [("/users/@me/channels", "Bot test-bot-token"),
                                                   ("/channels/999999999999999999/messages", "Bot test-bot-token")],
              str(calls_first))
        check("채널 ID 메모리 캐시: 두 번째 발송은 채널 생성 없이 메시지 API만 호출",
              ok_cached is True and len(calls_cached) == 3
              and calls_cached[2] == ("/channels/999999999999999999/messages", "Bot test-bot-token"), str(calls_cached))
        check("유저 DM 차단(403) 시 예외 없이 False · 캐시 제거 후 재시도 성공",
              blocked is False and ok_after_unblock is True and len(fake_calls) >= 5,
              f"blocked={blocked} after={ok_after_unblock} calls={fake_calls[3:]}")
        os.environ["DISCORD_API_BASE"] = "http://127.0.0.1:1"
        try:
            net_fail = discord_dm.send_user_dm(_TokenSettings(), "123456789012345677", emb, background=False)
        finally:
            os.environ.pop("DISCORD_API_BASE", None)
        check("네트워크 오류에도 예외 없이 False 반환 (본 API 무영향)", net_fail is False)

        # ── 10-3. 토큰 + 모의 DM 파일 보조 서버: 전 인사 이벤트 E2E ──
        mock_file = tmpdir / "dm_mock.jsonl"
        DM_ADMIN_PW = "DmAdmin!2026"
        DMA, DMB, DMC = "100000000000000001", "100000000000000002", "100000000000000003"
        p4, base4, lf4, lp4 = start_aux_server(tmpdir, "aux_dm", {
            "ADMIN_PASSWORD": DM_ADMIN_PW,
            "DISCORD_BOT_TOKEN": "test-bot-token",
            "DISCORD_DM_MOCK_FILE": str(mock_file),
            "SITE_URL": "https://army-hr.example",
            "DISCORD_CLIENT_ID": "test-client-id",
            "DISCORD_CLIENT_SECRET": "test-client-secret",
            "DISCORD_GUILD_ID": "",
            "DISCORD_API_BASE": oauth_api,
        })
        try:
            check("보조 서버③(봇 토큰 + 모의 DM 훅) 기동", wait_ready(base4, p4),
                  lp4.read_text(encoding="utf-8")[-400:] if lp4.exists() else "")
            hz4 = requests.get(base4 + "/healthz", timeout=10).json()
            check("/healthz(토큰 설정): bot_notify_ready=true", hz4.get("bot_notify_ready") is True, str(hz4))

            dm_admin = login_local(base4, "ggcro101", DM_ADMIN_PW)
            OAUTH_IDS.update({"dma": DMA, "dmb": DMB, "dmc": DMC})
            dm_a_s, r = register(base4, "dma", "김디엠", "pass1234", 10, 20)
            ra = r.json(); a_mid, a_enl = ra["member_id"], ra["enlistment_id"]
            check("DM E2E: Discord 가입 dma → 김디엠 · 군사경찰단 제1대대 1중대 · 군사경찰 · 숫자 discord_id",
                  r.status_code == 200 and ra["user"]["discord_id"] == DMA and ra["enlistment"]["desired_battalion"] == "제1대대" and ra["enlistment"]["desired_company"] == "1중대", r.text[:200])
            dm_b_s, r = register(base4, "dmb", "박디엠", "pass1234", 13, None)
            rb = r.json(); b_mid, b_enl = rb["member_id"], rb["enlistment_id"]
            dm_c_s, r = register(base4, "dmc", "이디엠", "pass1234", 10, 20)
            rc = r.json(); c_mid, c_enl, c_uid = rc["member_id"], rc["enlistment_id"], rc["user"]["id"]

            for mid, did in [(a_mid, DMA), (b_mid, DMB), (c_mid, DMC)]:
                rr = dm_admin.patch(base4 + f"/api/hq/members/{mid}", json={"discord_id": did}, timeout=10)
                check(f"DM 테스트 준비: member #{mid} 디스코드 ID 연결 → 200", rr.status_code == 200, rr.text[:200])

            def dm_check(label: str, idx: int, *, did: str, color: int, header_kw: str, title: str,
                         must: tuple = (), link: str | None = None) -> dict:
                items = wait_dm_log(mock_file, idx + 1)
                if len(items) <= idx:
                    check(label, False, f"DM 로그 {len(items)}건 (기대 {idx + 1}건) — 스레드 발송 누락")
                    return {}
                item = items[idx]
                e = item.get("embed") or {}
                desc = e.get("description", "")
                ok = (
                    item.get("discord_id") == did
                    and e.get("color") == color
                    and header_kw in (e.get("author") or {}).get("name", "")
                    and e.get("title") == title
                    and all(k in desc for k in must)
                    and (link is None or f"]({link})" in desc)
                )
                check(label, ok, json.dumps(item, ensure_ascii=False)[:420])
                return item

            SITE = "https://army-hr.example/hq"
            # 0) 전입 승인 (A) — 초록
            r = dm_admin.post(base4 + f"/api/hq/enlistments/{a_enl}/approve", json={"note": "1중대 배치"}, timeout=10)
            check("DM E2E: 전입 승인 API → 200", r.status_code == 200, r.text[:200])
            dm_check("DM ① 전입 승인 → 김디엠 · 초록 · '승인' · 부대/대대/중대/보직/계급 · 玄雪 중령 승인 · [내 전입]", 0,
                     did=DMA, color=0x22735C, header_kw="전입 심사", title="승인",
                     must=("군사경찰단", "제1대대", "1중대", "군사경찰", "이병", "1중대 배치", "玄雪 중령 승인", "오늘 "),
                     link=SITE)
            # 1) 전입 반려 (B) — 빨강
            r = dm_admin.post(base4 + f"/api/hq/enlistments/{b_enl}/reject", json={"note": "정원 마감"}, timeout=10)
            check("DM E2E: 전입 반려 API → 200", r.status_code == 200, r.text[:200])
            dm_check("DM ② 전입 반려 → 박디엠 · 빨강 · '반려' · 반려 사유 · 玄雪 중령 반려 · [내 전입]", 1,
                     did=DMB, color=0xB1412A, header_kw="전입 심사", title="반려",
                     must=("군사경찰단", "제1대대", "2중대", "일반병", "이병", "정원 마감", "玄雪 중령 반려"), link=SITE)
            # 2) 전입 승인 (C)
            r = dm_admin.post(base4 + f"/api/hq/enlistments/{c_enl}/approve", json={"note": "1중대 배치"}, timeout=10)
            dm_check("DM ③ 전입 승인 → 이디엠 · 초록 · '승인'", 2,
                     did=DMC, color=0x22735C, header_kw="전입 심사", title="승인",
                     must=("군사경찰단", "1중대", "군사경찰", "이병"), link=SITE)
            # 3) 포인트 지급 (+6P)
            r = dm_admin.post(base4 + "/api/hq/points", json={"member_id": a_mid, "delta": 6, "reason": "훈련 우수", "category": "훈련"}, timeout=10)
            check("DM E2E: 포인트 +6P 지급 API → 200", r.status_code == 200, r.text[:200])
            it_p = dm_check("DM ④ 포인트 지급 +6P → 초록 · 사유 · 누적 6P · 玄雪 중령 지급 · [내 포인트]", 3,
                            did=DMA, color=0x22735C, header_kw="포인트 지급", title="+6P",
                            must=("군사경찰단", "훈련 우수", "누적 6P", "玄雪 중령 지급", "오늘 "),
                            link="https://army-hr.example/hq")
            p_lines = (it_p.get("embed") or {}).get("description", "").split("\n")
            check("실제 +6P 임베드: 부대명 → 사유 줄 → 구분선 → 처리자 계급 지급 · 시각 · [내 포인트] 링크",
                  len(p_lines) == 4 and p_lines[0] == "군사경찰단" and "훈련 우수" in p_lines[1]
                  and set(p_lines[2]) == {"─"}
                  and p_lines[3].startswith("玄雪 중령 지급 · 오늘 ")
                  and p_lines[3].endswith("[내 포인트](https://army-hr.example/hq)"), json.dumps(p_lines, ensure_ascii=False))
            # 4) 포인트 차감 (-4P)
            r = dm_admin.post(base4 + "/api/hq/points", json={"member_id": a_mid, "delta": -4, "reason": "지각", "category": "활동"}, timeout=10)
            dm_check("DM ⑤ 포인트 차감 -4P → 빨강 · 누적 2P · 玄雪 중령 차감 · [내 포인트]", 4,
                     did=DMA, color=0xB1412A, header_kw="포인트 차감", title="-4P",
                     must=("지각", "누적 2P", "玄雪 중령 차감"), link="https://army-hr.example/hq")

            # 5) 진급 신청 → 인사과 추천 → 대대장 최종 승인
            r = dm_a_s.post(base4 + "/api/hq/promotions", json={"to_rank": "일병", "reason": "성실 근무"}, timeout=10)
            promo_a = r.json().get("promotion", {}).get("id")
            check("DM E2E: 김디엠 진급 신청(이병→일병) → 200", r.status_code == 200 and promo_a, r.text[:200])
            r = dm_admin.post(base4 + f"/api/hq/promotions/{promo_a}/recommend", json={"note": "검토 완료"}, timeout=10)
            dm_check("DM ⑥ 진급 추천 → 황토 · '추천' · 이병 → 일병 · 玄雪 중령 추천 · [내 진급]", 5,
                     did=DMA, color=0x85580A, header_kw="진급", title="추천",
                     must=("이병 → 일병", "검토 완료", "玄雪 중령 추천"), link=SITE)
            r = dm_admin.post(base4 + f"/api/hq/promotions/{promo_a}/approve", json={"note": "최종 승인"}, timeout=10)
            check("DM E2E: 진급 최종 승인 API → 200", r.status_code == 200, r.text[:200])
            dm_check("DM ⑦ 진급 최종 승인 → 초록 · '일병 진급' · 玄雪 중령 승인 · [내 진급]", 6,
                     did=DMA, color=0x22735C, header_kw="진급", title="일병 진급",
                     must=("이병 → 일병", "최종 승인", "玄雪 중령 승인"), link=SITE)

            # 8) 보직·부대 변경 (슬레이트)
            r = dm_admin.patch(base4 + f"/api/hq/members/{a_mid}/assignment", json={"position_id": 11, "unit_id": 13}, timeout=10)
            check("DM E2E: 보직·부대 변경 API → 200", r.status_code == 200, r.text[:200])
            dm_check("DM ⑧ 보직 변경 → 슬레이트 · title '행보관' · 보직/소속 · 玄雪 중령 보직 변경 · [인사행정]", 7,
                     did=DMA, color=0x1F4D6A, header_kw="보직 변경", title="행보관",
                     must=("보직 행보관", "소속 2중대", "玄雪 중령 보직 변경"), link=SITE)

            # 9~12) 상벌 추천/승인/반려
            r = dm_admin.post(base4 + "/api/hq/recommendations", json={"member_id": a_mid, "kind": "상", "reason": "훈련 우수", "detail": "중대 훈련 1위"}, timeout=10)
            rec_a = r.json().get("recommendation", {}).get("id")
            dm_check("DM ⑨ 상벌 추천(상) → 황토 · '표창 추천' · 사유/상세 · 玄雪 중령 추천 · [인사행정]", 8,
                     did=DMA, color=0x85580A, header_kw="상벌", title="표창 추천",
                     must=("훈련 우수", "중대 훈련 1위", "玄雪 중령 추천"), link=SITE)
            r = dm_admin.post(base4 + f"/api/hq/recommendations/{rec_a}/approve", json={"note": "심의 승인"}, timeout=10)
            dm_check("DM ⑩ 상벌 승인 → 초록 · '표창 승인' · 玄雪 중령 승인 · [인사행정]", 9,
                     did=DMA, color=0x22735C, header_kw="상벌", title="표창 승인",
                     must=("훈련 우수", "심의 승인", "玄雪 중령 승인"), link=SITE)
            r = dm_admin.post(base4 + "/api/hq/recommendations", json={"member_id": a_mid, "kind": "벌", "reason": "지각"}, timeout=10)
            rec_b = r.json().get("recommendation", {}).get("id")
            dm_check("DM ⑪ 상벌 추천(벌) → 황토 · '징계 추천' · 지각", 10,
                     did=DMA, color=0x85580A, header_kw="상벌", title="징계 추천",
                     must=("지각", "玄雪 중령 추천"), link=SITE)
            r = dm_admin.post(base4 + f"/api/hq/recommendations/{rec_b}/reject", json={"note": "경고로 갈음"}, timeout=10)
            dm_check("DM ⑫ 상벌 반려 → 빨강 · '징계 반려' · 반려 사유 · [인사행정]", 11,
                     did=DMA, color=0xB1412A, header_kw="상벌", title="징계 반려",
                     must=("지각", "경고로 갈음", "玄雪 중령 반려"), link=SITE)

            # 13~14) 전출 신청 반려 → 재신청 승인 (A 전출)
            r = dm_a_s.post(base4 + "/api/hq/leaves", json={"type": "전출", "start_date": "2027-01-03", "reason": "타 부대 전출"}, timeout=10)
            tr1 = r.json().get("leave", {}).get("id")
            check("DM E2E: 전출 신청 → 200", r.status_code == 200 and tr1, r.text[:200])
            r = dm_admin.post(base4 + f"/api/hq/leaves/{tr1}/reject", json={"note": "인원 보충 후 재신청"}, timeout=10)
            dm_check("DM ⑬ 전출 반려 → 빨강 · '전출' · '반려' · 사유 · 玄雪 중령 반려 · [내 전출]", 12,
                     did=DMA, color=0xB1412A, header_kw="전출", title="반려",
                     must=("2027-01-03", "타 부대 전출", "인원 보충 후 재신청", "玄雪 중령 반려"), link=SITE)
            r = dm_a_s.post(base4 + "/api/hq/leaves", json={"type": "전출", "start_date": "2027-01-03", "reason": "타 부대 전출"}, timeout=10)
            tr2 = r.json().get("leave", {}).get("id")
            r = dm_admin.post(base4 + f"/api/hq/leaves/{tr2}/approve", json={"note": "전출 승인"}, timeout=10)
            check("DM E2E: 전출 승인 API → 200", r.status_code == 200, r.text[:200])
            dm_check("DM ⑭ 전출 승인 → 초록 · '전출' · '승인' · 玄雪 중령 승인 · [내 전출]", 13,
                     did=DMA, color=0x22735C, header_kw="전출", title="승인",
                     must=("2027-01-03", "타 부대 전출", "전출 승인", "玄雪 중령 승인"), link=SITE)

            # 15~16) 휴가 신청 반려 → 재신청 승인 (C 휴가)
            r = dm_c_s.post(base4 + "/api/hq/leaves", json={"type": "휴가", "start_date": "2027-01-05", "end_date": "2027-01-07"}, timeout=10)
            lv1 = r.json().get("leave", {}).get("id")
            check("DM E2E: 휴가 신청 → 200", r.status_code == 200 and lv1, r.text[:200])
            r = dm_admin.post(base4 + f"/api/hq/leaves/{lv1}/reject", json={"note": "일정 조정"}, timeout=10)
            dm_check("DM ⑮ 휴가 반려 → 빨강 · '휴가' · '반려' · 기간 · 玄雪 중령 반려 · [내 휴가]", 14,
                     did=DMC, color=0xB1412A, header_kw="휴가", title="반려",
                     must=("2027-01-05 ~ 2027-01-07", "일정 조정", "玄雪 중령 반려"), link=SITE)
            r = dm_c_s.post(base4 + "/api/hq/leaves", json={"type": "휴가", "start_date": "2027-01-05", "end_date": "2027-01-07"}, timeout=10)
            lv2 = r.json().get("leave", {}).get("id")
            r = dm_admin.post(base4 + f"/api/hq/leaves/{lv2}/approve", json={"note": "휴가 승인"}, timeout=10)
            check("DM E2E: 휴가 승인 API → 200", r.status_code == 200, r.text[:200])
            dm_check("DM ⑯ 휴가 승인 → 초록 · '휴가' · '승인' · 기간 · 玄雪 중령 승인 · [내 휴가]", 15,
                     did=DMC, color=0x22735C, header_kw="휴가", title="승인",
                     must=("2027-01-05 ~ 2027-01-07", "휴가 승인", "玄雪 중령 승인"), link=SITE)

            # 17~18) 제명 등록/해제 (C)
            r = dm_admin.post(base4 + "/api/hq/bans", json={"member_id": c_mid, "reason": "규정 위반", "detail": "테스트"}, timeout=10)
            ban_c = r.json().get("ban", {}).get("id")
            check("DM E2E: 제명 등록 API → 200", r.status_code == 200 and ban_c, r.text[:200])
            dm_check("DM ⑰ 제명 등록 → 빨강 · '제명 등록' · 사유 · 玄雪 중령 등록 · [인사행정]", 16,
                     did=DMC, color=0xB1412A, header_kw="제명", title="제명 등록",
                     must=("규정 위반", "玄雪 중령 등록"), link=SITE)
            r = dm_admin.post(base4 + f"/api/hq/bans/{ban_c}/release", json={"note": "재심 결과 해제"}, timeout=10)
            check("DM E2E: 제명 해제 API → 200", r.status_code == 200, r.text[:200])
            dm_check("DM ⑱ 제명 해제 → 초록 · '제명 해제' · 해제 사유 · 玄雪 중령 해제 · [인사행정]", 17,
                     did=DMC, color=0x22735C, header_kw="제명", title="제명 해제",
                     must=("재심 결과 해제", "玄雪 중령 해제"), link=SITE)

            # 19) 사용자 권한(티어) 변경 (C — local 계정이지만 연결된 명부의 디스코드 ID 로 발송)
            r = dm_admin.patch(base4 + f"/api/hq/users/{c_uid}/tier", json={"tier": "hr"}, timeout=10)
            check("DM E2E: 사용자 티어 변경 API → 200", r.status_code == 200 and r.json()["user"]["tier"] == "hr", r.text[:200])
            dm_check("DM ⑲ 권한 변경 → 초록 · '인사과 부여' · 단원 → 인사과 · 玄雪 중령 부여 · [인사행정]", 18,
                     did=DMC, color=0x22735C, header_kw="권한 변경", title="인사과 부여",
                     must=("단원 → 인사과", "玄雪 중령 부여"), link=SITE)

            # 전체 로그 점검
            all_dms = read_dm_log(mock_file)
            check("모의 DM 로그 = 19건 · 모든 대상이 숫자 디스코드 ID (local:* 계정 스킵 확인)",
                  len(all_dms) == 19 and all(x.get("discord_id") in (DMA, DMB, DMC) for x in all_dms)
                  and all((x.get("embed") or {}).get("footer") is None for x in all_dms),
                  f"count={len(all_dms)} ids={sorted({x.get('discord_id') for x in all_dms})}")
            colors_used = {(x.get("embed") or {}).get("color") for x in all_dms}
            check("4색 컬러바 모두 사용: 초록·빨강·황토·슬레이트",
                  colors_used == {0x22735C, 0xB1412A, 0x85580A, 0x1F4D6A}, str([hex(c) for c in colors_used if c is not None]))
            check("모든 임베드 공통: author 라벨 + title + description(부대명·구분선·시각·링크) 구조",
                  all(all(k in (x["embed"].get("description") or "") for k in ["─", "[내 포인트](https://army-hr.example/hq)"])
                      or "[내 휴가](https://army-hr.example/hq)" in x["embed"]["description"]
                      or "[내 전출](https://army-hr.example/hq)" in x["embed"]["description"]
                      or "[내 전입](https://army-hr.example/hq)" in x["embed"]["description"]
                      or "[내 진급](https://army-hr.example/hq)" in x["embed"]["description"]
                      or "[인사행정](https://army-hr.example/hq)" in x["embed"]["description"]
                      for x in all_dms))
        finally:
            try:
                p4.send_signal(signal.SIGTERM); p4.wait(timeout=8)
            except Exception:
                try: p4.kill()
                except Exception: pass
            lf4.close()

        # ══════════════════════════════════════════════════════════
        print("\n[10-B] 소속본부별 전입 승인 권한 매트릭스 — 중대/대대/단본부/군수/육군본부(최고지휘부)")
        p6, base6, lf6, lp6 = start_aux_server(tmpdir, "aux_scope", {
            "ADMIN_PASSWORD": DM_ADMIN_PW,
            "DISCORD_CLIENT_ID": "test-client-id",
            "DISCORD_CLIENT_SECRET": "test-client-secret",
            "DISCORD_API_BASE": oauth_api,
        })
        try:
            check("보조 서버④(소속본부 승인 권한) 기동", wait_ready(base6, p6),
                  lp6.read_text(encoding="utf-8")[-400:] if lp6.exists() else "")
            sc_admin = login_local(base6, "ggcro101", DM_ADMIN_PW)

            def sc_register(login_id, name, unit_id, position_id):
                sess, rr = register(base6, login_id, name, "pass1234", unit_id, position_id)
                jj = rr.json() if rr.status_code == 200 else {}
                return sess, jj.get("member_id"), jj.get("enlistment_id"), rr.status_code

            # 승인권자 계정 6명: 1중대장 · 2중대장 · 1대대장 · 2대대장 · 군사경찰단장 · 제3보병사단장
            s_1co, m_1co, e_1co, st_1co = sc_register("scope1co", "한일중", 10, 9)
            s_2co, m_2co, e_2co, st_2co = sc_register("scope2co", "두이중", 13, 9)
            s_1bn, m_1bn, e_1bn, st_1bn = sc_register("scope1bn", "최일대", 9, 7)
            s_2bn, m_2bn, e_2bn, st_2bn = sc_register("scope2bn", "박이대", 16, 7)
            s_mp, m_mp, e_mp, st_mp = sc_register("scopemp", "강단장", 6, 5)
            s_3d, m_3d, e_3d, st_3d = sc_register("scope3div", "윤사단", 4, 1)
            check("매트릭스 준비: 승인권자 6명 가입(1중대장·2중대장·1대대장·2대대장·군사경찰단장·제3보병사단장) → 200",
                  all(st == 200 for st in (st_1co, st_2co, st_1bn, st_2bn, st_mp, st_3d))
                  and all(x for x in (m_1co, m_2co, m_1bn, m_2bn, m_mp, m_3d)),
                  str((st_1co, st_2co, st_1bn, st_2bn, st_mp, st_3d)))
            for nm, eid in [("1중대장", e_1co), ("2중대장", e_2co), ("1대대장", e_1bn), ("2대대장", e_2bn), ("군사경찰단장", e_mp), ("제3보병사단장", e_3d)]:
                rr = sc_admin.post(base6 + f"/api/hq/enlistments/{eid}/approve", json={"note": nm + " 배치"}, timeout=10)
                check(f"매트릭스 준비: 총괄 승인({nm}) → 200", rr.status_code == 200, rr.text[:200])
            us6 = sc_admin.get(base6 + "/api/hq/users", timeout=10).json()
            uid_by6 = {u["username"]: u["id"] for u in us6["items"]}
            for uname, tier in [("scope1co", "company_cmd"), ("scope2co", "company_cmd"),
                                ("scope1bn", "battalion_cmd"), ("scope2bn", "battalion_cmd"),
                                ("scopemp", "battalion_cmd"), ("scope3div", "battalion_cmd")]:
                rr = sc_admin.patch(base6 + f"/api/hq/users/{uid_by6[uname]}/tier", json={"tier": tier}, timeout=10)
                check(f"매트릭스 준비: {uname} → {tier} → 200", rr.status_code == 200, rr.text[:200])

            # 신청자 10명 (각자 대기 전입 1건)
            _, _, a_2co, _ = sc_register("app2co", "공이중", 13, 20)        # 2중대
            _, _, a_2co2, _ = sc_register("app2co2", "육이중", 13, 20)      # 2중대 (상위 대대장 테스트)
            _, _, a_1co, _ = sc_register("app1co", "칠일중", 10, 20)        # 1중대
            _, _, a_1bn, _ = sc_register("app1bn", "팔일대", 9, 22)         # 제1대대 본부
            _, _, a_logu, _ = sc_register("applogu", "구군수", 32, 21)      # 군수부대 1중대
            _, _, a_logp, _ = sc_register("applogp", "군수직", 10, 25)      # 군사경찰단 1중대 · 군수 직책
            _, _, a_hq, _ = sc_register("apphq", "수권신청", 2, 31)           # 육군본부 · 국군통수권자
            _, _, a_mphq, _ = sc_register("appmphq", "단본부", 6, 6)        # 군사경찰단 본부 · 부단장
            _, _, a_3dhq, _ = sc_register("app3dhq", "사단본", 4, 2)        # 제3보병사단 본부 · 부사단장
            check("매트릭스 준비: 신청자 9명 전입 신청 → 200",
                  all(x for x in (a_2co, a_2co2, a_1co, a_1bn, a_logu, a_logp, a_hq, a_mphq, a_3dhq)),
                  str((a_2co, a_2co2, a_1co, a_1bn, a_logu, a_logp, a_hq, a_mphq, a_3dhq)))

            # 목록 응답의 승인권자 라벨 · 항목별 can_review
            el_1co = s_1co.get(base6 + "/api/hq/enlistments", timeout=10).json()
            rows_1co = {x["id"]: x for x in el_1co["items"]}
            check("매트릭스 라벨: 2중대='군사경찰단 제1대대 2중대 본부' · 1대대='군사경찰단 제1대대 본부' · 군수부대='총괄(군수)'",
                  rows_1co[a_2co]["approver_label"] == "군사경찰단 제1대대 2중대 본부"
                  and rows_1co[a_1bn]["approver_label"] == "군사경찰단 제1대대 본부"
                  and rows_1co[a_logu]["approver_label"] == "총괄(군수)"
                  and rows_1co[a_logp]["approver_label"] == "총괄(군수)",
                  json.dumps({k: rows_1co[k]["approver_label"] for k in (a_2co, a_1bn, a_logu, a_logp)}, ensure_ascii=False))
            check("매트릭스 라벨: 육군본부 국군통수권자='총괄(육군본부)' · 군사경찰단 본부='군사경찰단장 / 총괄' · 3사단 본부='제3보병사단장 / 총괄'",
                  rows_1co[a_hq]["approver_label"] == "총괄(육군본부)"
                  and rows_1co[a_mphq]["approver_label"] == "군사경찰단장 / 총괄"
                  and rows_1co[a_3dhq]["approver_label"] == "제3보병사단장 / 총괄",
                  json.dumps({k: rows_1co[k]["approver_label"] for k in (a_hq, a_mphq, a_3dhq)}, ensure_ascii=False))
            check("매트릭스 can_review(1중대장): 1중대 신청만 true · 2중대/1대대/군수/육군본부/단본부 모두 false",
                  rows_1co[a_1co]["can_review"] is True
                  and all(rows_1co[k]["can_review"] is False for k in (a_2co, a_2co2, a_1bn, a_logu, a_logp, a_hq, a_mphq, a_3dhq)),
                  json.dumps({k: rows_1co[k]["can_review"] for k in (a_1co, a_2co, a_1bn, a_logu, a_hq, a_mphq)}, ensure_ascii=False))
            el_1bn = s_1bn.get(base6 + "/api/hq/enlistments", timeout=10).json()
            rows_1bn = {x["id"]: x for x in el_1bn["items"]}
            check("매트릭스 can_review(1대대장): 1대대·1중대·2중대 true · 2대대/군수/육군본부/단본부/3사단 false",
                  rows_1bn[a_1bn]["can_review"] is True and rows_1bn[a_1co]["can_review"] is True and rows_1bn[a_2co]["can_review"] is True
                  and all(rows_1bn[k]["can_review"] is False for k in (a_logu, a_logp, a_hq, a_mphq, a_3dhq)),
                  json.dumps({k: rows_1bn[k]["can_review"] for k in (a_1bn, a_1co, a_2co, a_logu, a_hq)}, ensure_ascii=False))
            el_mp = s_mp.get(base6 + "/api/hq/enlistments", timeout=10).json()
            rows_mp = {x["id"]: x for x in el_mp["items"]}
            check("매트릭스 can_review(군사경찰단장): 산하 1대대·1중대·2중대·단본부 true · 군수/육군본부/3사단 false",
                  all(rows_mp[k]["can_review"] is True for k in (a_2co, a_1co, a_1bn, a_mphq))
                  and all(rows_mp[k]["can_review"] is False for k in (a_logu, a_logp, a_hq, a_3dhq)),
                  json.dumps({k: rows_mp[k]["can_review"] for k in (a_1bn, a_mphq, a_logu, a_hq, a_3dhq)}, ensure_ascii=False))
            el_ad = sc_admin.get(base6 + "/api/hq/enlistments", timeout=10).json()
            check("매트릭스 can_review(총괄 admin): 대기 전입 전부 true",
                  all(x["can_review"] is True for x in el_ad["items"] if x["status"] == "pending")
                  and len([x for x in el_ad["items"] if x["status"] == "pending"]) == 9,
                  str(len([x for x in el_ad["items"] if x["status"] == "pending"])))

            def sc_deny(label, sess, eid, must_in_msg=None):
                rr = sess.post(base6 + f"/api/hq/enlistments/{eid}/approve", json={}, timeout=10)
                c, dd = err_code(rr)
                err = (dd or {}).get("error") or {}
                ok = rr.status_code == 403 and c == "APPROVER_SCOPE_MISMATCH"
                if must_in_msg:
                    ok = ok and (must_in_msg in err.get("message", "") or must_in_msg in err.get("required_approver", ""))
                check(label, ok, json.dumps(dd, ensure_ascii=False)[:260])

            def sc_ok(label, sess, eid, note=""):
                rr = sess.post(base6 + f"/api/hq/enlistments/{eid}/approve", json={"note": note}, timeout=10)
                check(label, rr.status_code == 200 and (rr.json().get("enlistment") or {}).get("status") == "approved", rr.text[:240])

            # ① 2중대 신청 — 1중대장 403 / 2중대장 200
            sc_deny("① 2중대 신청을 1중대장이 승인 → 403 APPROVER_SCOPE_MISMATCH (2중대 본부)", s_1co, a_2co, "2중대 본부")
            r = s_1co.post(base6 + f"/api/hq/enlistments/{a_2co}/reject", json={}, timeout=10)
            check("① 2중대 신청을 1중대장이 반려 → 403 APPROVER_SCOPE_MISMATCH", r.status_code == 403 and err_code(r)[0] == "APPROVER_SCOPE_MISMATCH", r.text[:200])
            sc_deny("① 2중대 신청을 2대대장(다른 대대)이 승인 → 403", s_2bn, a_2co, "2중대 본부")
            sc_ok("① 2중대 신청을 2중대장이 승인 → 200", s_2co, a_2co, "2중대 배치")
            sc_ok("① 2중대 신청을 1대대장(상위 대대장)이 승인 → 200", s_1bn, a_2co2, "1대대 승인")
            # ② 1중대 신청 — 2중대장 403 / 1중대장 200
            sc_deny("② 1중대 신청을 2중대장이 승인 → 403 APPROVER_SCOPE_MISMATCH (1중대 본부)", s_2co, a_1co, "1중대 본부")
            sc_ok("② 1중대 신청을 1중대장이 승인 → 200", s_1co, a_1co, "1중대 배치")
            # ③ 제1대대 본부 신청 — 중대장·다른 대대장 403 / 1대대장 200
            sc_deny("③ 1대대 본부 신청을 1중대장이 승인 → 403", s_1co, a_1bn, "제1대대 본부")
            sc_deny("③ 1대대 본부 신청을 2중대장이 승인 → 403", s_2co, a_1bn, "제1대대 본부")
            sc_deny("③ 1대대 본부 신청을 2대대장(다른 대대)이 승인 → 403", s_2bn, a_1bn, "제1대대 본부")
            sc_ok("③ 1대대 본부 신청을 1대대장이 승인 → 200", s_1bn, a_1bn, "1대대 본부 배치")
            # ④ 군수부대 / 군수 직책 — 대대장 403 / 총괄(admin) 200
            sc_deny("④ 군수부대(군수부대 1중대) 신청을 1대대장이 승인 → 403 (총괄(군수))", s_1bn, a_logu, "총괄(군수)")
            sc_deny("④ 군수부대 신청을 1중대장이 승인 → 403", s_1co, a_logu, "총괄(군수)")
            sc_ok("④ 군수부대 신청을 총괄(admin)이 승인 → 200", sc_admin, a_logu, "군수부대 배치")
            sc_deny("④ 군수 직책(군사경찰단 1중대 · 군수) 신청을 1대대장이 승인 → 403 (총괄(군수))", s_1bn, a_logp, "총괄(군수)")
            sc_ok("④ 군수 직책 신청을 총괄(admin)이 승인 → 200", sc_admin, a_logp, "군수 직책 배치")
            # ⑤ 육군본부 · 국군통수권자(hq) — 중대장·대대장 403 / 총괄(admin) 200
            sc_deny("⑤ 국군통수권자(육군본부) 신청을 1중대장이 승인 → 403 (총괄(육군본부))", s_1co, a_hq, "총괄(육군본부)")
            sc_deny("⑤ 국군통수권자 신청을 1대대장이 승인 → 403", s_1bn, a_hq, "총괄(육군본부)")
            sc_ok("⑤ 국군통수권자 신청을 총괄(admin)이 승인 → 200", sc_admin, a_hq, "국군통수권자 배치")
            # ⑥ 단본부(군사경찰단 본부) — 중대장·대대장·타 사단장 403 / 군사경찰단장 200
            sc_deny("⑥ 군사경찰단 본부 신청을 1중대장이 승인 → 403 (군사경찰단장 / 총괄)", s_1co, a_mphq, "군사경찰단장 / 총괄")
            sc_deny("⑥ 군사경찰단 본부 신청을 1대대장이 승인 → 403", s_1bn, a_mphq, "군사경찰단장 / 총괄")
            sc_deny("⑥ 군사경찰단 본부 신청을 제3보병사단장(다른 최상위 부대)이 승인 → 403", s_3d, a_mphq, "군사경찰단장 / 총괄")
            sc_ok("⑥ 군사경찰단 본부 신청을 군사경찰단장이 승인 → 200", s_mp, a_mphq, "단 본부 배치")
            # ⑦ 제3보병사단 본부 — 군사경찰단장(다른 최상위 부대) 403 / 제3보병사단장 200
            sc_deny("⑦ 제3보병사단 본부 신청을 1대대장이 승인 → 403 (제3보병사단장 / 총괄)", s_1bn, a_3dhq, "제3보병사단장 / 총괄")
            sc_deny("⑦ 제3보병사단 본부 신청을 군사경찰단장(다른 최상위 부대)이 승인 → 403", s_mp, a_3dhq, "제3보병사단장 / 총괄")
            sc_ok("⑦ 제3보병사단 본부 신청을 제3보병사단장이 승인 → 200", s_3d, a_3dhq, "사단 본부 배치")

            # 승인 후 명부 반영 확인 (2중대 · 1대대 · 국군통수권자)
            aft = sc_admin.get(base6 + "/api/hq/members", timeout=10).json()
            m_aft = {m["id"]: m for m in aft["items"]}
            check("매트릭스 결과 반영: 2중대원 → mp_1bn_2co · 군사경찰 · active",
                  (m_aft[[m["id"] for m in aft["items"] if m["display_name"] == "공이중"][0]]["unit"] or {}).get("slug") == "mp_1bn_2co",
                  json.dumps([m for m in aft["items"] if m["display_name"] == "공이중"][:1], ensure_ascii=False)[:260])
            check("매트릭스 결과 반영: 국군통수권자 → army_hq · 국군통수권자",
                  any(m["display_name"] == "수권신청" and (m["unit"] or {}).get("slug") == "army_hq" and (m["position"] or {}).get("name") == "국군통수권자" for m in aft["items"]),
                  json.dumps([m for m in aft["items"] if m["display_name"] == "수권신청"][:1], ensure_ascii=False)[:260])

            # ── 최고지휘부(hq) 직책 = 군수와 동일한 총괄(admin) 실효 권한 · 표시는 실제 직책명 ──
            from app import rules as _hr_rules
            hq_names = ["참모차장", "참모총장", "국방부 차관", "국방부 장관", "국무총리", "국군통수권자"]
            check("rules.effective_tier: 최고지휘부 6종 직책 → member/hr/company_cmd/battalion_cmd 도 admin(전체 15탭 · 전체 25권한) · admin은 admin 유지 · 비HQ 직책은 원래 tier",
                  all(_hr_rules.effective_tier("member", "hq", n) == "admin" for n in hq_names)
                  and all(set(_hr_rules.permissions_for_effective("member", _hr_rules.effective_tier("member", "hq", n))) == set(_hr_rules.PERMISSION_LABELS.keys()) for n in hq_names)
                  and len(_hr_rules.tabs_for("member", "admin")) == 15
                  and _hr_rules.effective_tier("hr", "hq", "국방부 차관") == "admin"
                  and _hr_rules.effective_tier("company_cmd", "hq", "참모총장") == "admin"
                  and _hr_rules.effective_tier("battalion_cmd", "hq", "국무총리") == "admin"
                  and _hr_rules.effective_tier("admin", "hq", "국방부 차관") == "admin"
                  and _hr_rules.effective_tier("member", "company", "군사경찰") == "member"
                  and _hr_rules.effective_tier("member", None, None) == "member")

            s_dep, m_dep, e_dep, st_dep = sc_register("hqdep", "국차관", 2, 28)  # 육군본부 · 국방부 차관
            check("HQ준비: 국방부 차관(육군본부) 가입 → 200 · users.tier는 member 유지",
                  st_dep == 200 and m_dep and e_dep
                  and (s_dep.get(base6 + "/auth/me", timeout=10).json().get("user") or {}).get("tier") == "member",
                  f"status={st_dep}")
            me_dep0 = s_dep.get(base6 + "/auth/me", timeout=10).json()["user"]
            check("HQ준비: 전입 승인 전(보직 미부여)에는 공지 권한 없음 (notice.write 미보유 · effective_tier=member)",
                  "notice.write" not in me_dep0["permissions"] and me_dep0.get("effective_tier") == "member",
                  str(me_dep0.get("effective_tier")) + " " + str(me_dep0.get("permissions")))
            rr = sc_admin.post(base6 + f"/api/hq/enlistments/{e_dep}/approve", json={"note": "국방부 차관 배치"}, timeout=10)
            check("HQ준비: 총괄(admin) 승인(국차관 → 육군본부 · 국방부 차관) → 200", rr.status_code == 200, rr.text[:200])
            me_dep = s_dep.get(base6 + "/auth/me", timeout=10).json()["user"]
            check("HQ(국방부 차관): users.tier=member 유지 + effective_tier=admin · 전체 25개 권한 · effective_tier_label == '국방부 차관'",
                  me_dep.get("tier") == "member" and me_dep.get("effective_tier") == "admin"
                  and set(me_dep["permissions"]) == set(_hr_rules.PERMISSION_LABELS.keys())
                  and me_dep.get("effective_tier_label") == "국방부 차관",
                  json.dumps({"tier": me_dep.get("tier"), "eff": me_dep.get("effective_tier"),
                              "label": me_dep.get("effective_tier_label"), "perms": len(me_dep.get("permissions") or [])}, ensure_ascii=False)[:300])
            r_u = s_dep.get(base6 + "/api/hq/users", timeout=10)
            r_a = s_dep.get(base6 + "/api/hq/audit_logs", timeout=10)
            r_l = s_dep.get(base6 + "/api/hq/login_logs", timeout=10)
            r_m = s_dep.get(base6 + "/api/hq/role_mappings", timeout=10)
            check("HQ(국방부 차관): 총괄 전용 조회 — 사용자 계정·역할 매핑·감사 로그·접속 기록 → 200",
                  all(x.status_code == 200 for x in (r_u, r_a, r_l, r_m)),
                  f"users={r_u.status_code} role_mappings={r_m.status_code} audit={r_a.status_code} loginlogs={r_l.status_code}")
            r = s_dep.patch(base6 + f"/api/hq/members/{m_1co}/assignment", json={"position_id": 5}, timeout=10)
            check("HQ(국방부 차관): 총괄과 동일하게 군사경찰단장(corps) 보직 부여 → 200", r.status_code == 200, r.text[:200])
            sc_admin.patch(base6 + f"/api/hq/members/{m_1co}/assignment", json={"position_id": 9}, timeout=10)  # 원복
            dep_html = s_dep.get(base6 + "/hq", timeout=10).text
            check("HQ(국방부 차관): effective_tier_label == '국방부 차관' (대대장·총관리자 아님) · /hq 상단 칩·AHR_USER 에 '국방부 차관' 렌더",
                  me_dep.get("effective_tier_label") == "국방부 차관"
                  and 'class="tier-chip tier-admin">국방부 차관</span>' in dep_html
                  and 'effective_tier_label: "국방부 차관"' in dep_html
                  and 'tier-admin">총관리자</span>' not in dep_html
                  and 'tier-battalion_cmd">대대장</span>' not in dep_html,
                  json.dumps({"label": me_dep.get("effective_tier_label"), "eff": me_dep.get("effective_tier")}, ensure_ascii=False))
            check("HQ(국방부 차관): /hq 전체 15개 탭 노출(개요~역할·권한·사용자 계정·감사 로그·접속 기록) · 공지 관리 패널 렌더",
                  dep_html.count('data-tab="') == 15
                  and all(k in dep_html for k in ['data-tab="overview"', 'data-tab="notices"', 'id="panel-notices"', '공지 관리',
                                                   'data-tab="roles"', 'data-tab="users"', 'data-tab="audit"', 'data-tab="loginlogs"'])
                  and 'id="noticePublished"' in dep_html,
                  f"tabs={dep_html.count('data-tab=')}")
            r = s_dep.post(base6 + "/api/hq/notices", json={"title": "국방부 차관 공지", "body": "최고지휘부 직책 자동 공지 권한 검증", "category": "육군 본부", "published": True}, timeout=10)
            d_dep = r.json() if r.status_code == 200 else {}
            dep_notice_id = (d_dep.get("notice") or {}).get("id")
            check("HQ(국방부 차관): 공지 작성 + 즉시 게시(published=true) → 200",
                  r.status_code == 200 and (d_dep.get("notice") or {}).get("published") is True and dep_notice_id,
                  r.text[:240])
            r = s_dep.post(base6 + "/api/hq/notices", json={"title": "초안 공지", "body": "게시 흐름 검증", "category": "육군 본부"}, timeout=10)
            dep_draft_id = ((r.json() if r.status_code == 200 else {}).get("notice") or {}).get("id")
            r2 = s_dep.patch(base6 + f"/api/hq/notices/{dep_draft_id}", json={"published": True}, timeout=10) if dep_draft_id else None
            check("HQ(국방부 차관): 초안 작성 → 게시(PATCH published=true) → 200",
                  r.status_code == 200 and r2 is not None and r2.status_code == 200 and r2.json()["notice"]["published"] is True,
                  r.text[:160] + " / " + (r2.text[:160] if r2 is not None else "no draft"))
            lst = s_dep.get(base6 + "/api/hq/notices", timeout=10).json()
            check("HQ(국방부 차관): 공지 목록 200 · can_manage=true", lst.get("ok") is True and lst.get("can_manage") is True)
            if dep_draft_id:
                rd = s_dep.delete(base6 + f"/api/hq/notices/{dep_draft_id}", timeout=10)
                check("HQ(국방부 차관): 공지 삭제 → 200", rd.status_code == 200)
            # 전입 승인 — 군사경찰단 1중대(중대장 권한 구역) · 육군본부 국군통수권자(총괄 구역) 모두 200
            _, _, e_dep_app1, _ = sc_register("hqapp1", "차관승인일", 10, 20)   # 군사경찰단 1중대 · 군사경찰
            _, _, e_dep_app2, _ = sc_register("hqapp2", "차관승인이", 2, 31)    # 육군본부 · 국군통수권자
            dep_enl = s_dep.get(base6 + "/api/hq/enlistments", timeout=10).json()
            dep_rows = {x["id"]: x for x in dep_enl["items"]}
            check("HQ(국방부 차관): 전입 심사 목록 200 · 중대 신청·육군본부 신청 모두 can_review=true",
                  dep_enl.get("ok") is True and dep_rows[e_dep_app1]["can_review"] is True and dep_rows[e_dep_app2]["can_review"] is True,
                  json.dumps({str(e_dep_app1): dep_rows[e_dep_app1]["can_review"], str(e_dep_app2): dep_rows[e_dep_app2]["can_review"]}, ensure_ascii=False))
            r1 = s_dep.post(base6 + f"/api/hq/enlistments/{e_dep_app1}/approve", json={"note": "차관 승인"}, timeout=10)
            r2 = s_dep.post(base6 + f"/api/hq/enlistments/{e_dep_app2}/approve", json={"note": "차관 승인"}, timeout=10)
            check("HQ(국방부 차관): 전입 승인(군사경찰단 1중대 · 육군본부 국군통수권자) → 200",
                  r1.status_code == 200 and r2.status_code == 200,
                  f"1co={r1.status_code} {r1.text[:120]} / hq={r2.status_code} {r2.text[:120]}")
            rr = sc_admin.patch(base6 + f"/api/hq/members/{m_dep}/assignment", json={"position_id": 32}, timeout=10)
            me_dep2 = s_dep.get(base6 + "/auth/me", timeout=10).json()["user"]
            dep_html2 = s_dep.get(base6 + "/hq", timeout=10).text
            check("HQ(국방부 차관): 보직을 무직책으로 변경하면 권한 자동 해제 (effective_tier=member · 전체 권한 소멸 · admin 탭 미노출 · 표시는 '단원')",
                  rr.status_code == 200 and me_dep2.get("effective_tier") == "member"
                  and "notice.write" not in me_dep2["permissions"] and "users.view" not in me_dep2["permissions"]
                  and me_dep2.get("effective_tier_label") == "단원"
                  and 'data-tab="notices"' not in dep_html2 and 'data-tab="users"' not in dep_html2 and 'data-tab="roles"' not in dep_html2,
                  json.dumps({"eff": me_dep2.get("effective_tier"), "label": me_dep2.get("effective_tier_label"), "perms": len(me_dep2.get("permissions") or [])}, ensure_ascii=False)[:200])
            r = s_dep.post(base6 + "/api/hq/notices", json={"title": "해제 후 공지", "body": "권한 없음 검증", "category": "육군 본부"}, timeout=10)
            check("HQ(국방부 차관): 보직 변경 후 공지 작성 → 403", r.status_code == 403 and err_code(r)[0] == "PERMISSION_DENIED", r.text[:160])
            r = s_dep.get(base6 + "/api/hq/users", timeout=10)
            check("HQ(국방부 차관): 보직 변경 후 사용자 계정 조회 → 403", r.status_code == 403 and err_code(r)[0] == "PERMISSION_DENIED", r.text[:160])

            # ── 군수 직책 = 총괄(admin) 동일 실효 권한 ──────────────────────────────
            print("  -- 군수 직책 총괄(admin) 권한")
            check("rules: is_logistics_position — scope=logistics 또는 직책명 '군수'",
                  _hr_rules.is_logistics_position("logistics", None) is True
                  and _hr_rules.is_logistics_position("company", "군수") is True
                  and _hr_rules.is_logistics_position("company", "군사경찰") is False
                  and _hr_rules.is_logistics_position(None, None) is False)
            logi_tabs = _hr_rules.tabs_for("member", "admin")
            check("rules.effective_tier: 군수 직책(member/hr/company_cmd) → admin · 전체 15개 탭 · 전체 PERMISSION_LABELS",
                  _hr_rules.effective_tier("member", "logistics", "군수") == "admin"
                  and _hr_rules.effective_tier("member", "company", "군수") == "admin"
                  and _hr_rules.effective_tier("hr", "logistics", None) == "admin"
                  and _hr_rules.effective_tier("company_cmd", "logistics", "군수") == "admin"
                  and len(logi_tabs) == 15
                  and all(_hr_rules.TAB_LABELS[k] for k in _hr_rules.TAB_LABELS)
                  and set(_hr_rules.permissions_for_effective("member", "admin")) == set(_hr_rules.PERMISSION_LABELS.keys()))

            s_logi, m_logi, e_logi, st_logi = sc_register("logikor", "군수관", 30, 25)  # 군수부대 본부 · 군수
            check("군수준비: 군수 계정 가입(군수부대 본부 · 군수, users.tier=member) → 200",
                  st_logi == 200 and m_logi and e_logi
                  and (s_logi.get(base6 + "/auth/me", timeout=10).json().get("user") or {}).get("tier") == "member",
                  f"status={st_logi}")
            rr = sc_admin.post(base6 + f"/api/hq/enlistments/{e_logi}/approve", json={"note": "군수 배치"}, timeout=10)
            check("군수준비: 총괄(admin) 승인(군수부대 본부 · 군수) → 200", rr.status_code == 200, rr.text[:200])
            me_logi = s_logi.get(base6 + "/auth/me", timeout=10).json()["user"]
            logi_html = s_logi.get(base6 + "/hq", timeout=10).text
            check("군수(users.tier=member): effective_tier_label == '총괄(군수)' · /hq 상단 칩에 '총괄(군수)' 렌더",
                  me_logi.get("effective_tier_label") == "총괄(군수)"
                  and 'class="tier-chip tier-admin">총괄(군수)</span>' in logi_html
                  and 'effective_tier_label: "총괄(군수)"' in logi_html,
                  json.dumps({"label": me_logi.get("effective_tier_label")}, ensure_ascii=False))
            check("군수(users.tier=member): effective_tier=admin · 전체 15개 탭 노출(개요~접속 기록) · 전체 권한 보유",
                  me_logi.get("tier") == "member" and me_logi.get("effective_tier") == "admin"
                  and set(me_logi["permissions"]) == set(_hr_rules.PERMISSION_LABELS.keys())
                  and logi_html.count('data-tab="') == 15
                  and all(k in logi_html for k in ['data-tab="overview"', 'id="panel-overview"', 'data-tab="enlistments"',
                                                   'data-tab="notices"', 'data-tab="roles"', 'data-tab="users"',
                                                   'data-tab="audit"', 'data-tab="loginlogs"']),
                  json.dumps({"tier": me_logi.get("tier"), "eff": me_logi.get("effective_tier"),
                              "tabs": logi_html.count('data-tab="')}, ensure_ascii=False))

            # 총괄 전용 기능: 사용자 계정·감사 로그·접속 기록 조회
            r_u = s_logi.get(base6 + "/api/hq/users", timeout=10)
            r_a = s_logi.get(base6 + "/api/hq/audit_logs", timeout=10)
            r_l = s_logi.get(base6 + "/api/hq/login_logs", timeout=10)
            check("군수: 총괄 전용 조회 — 사용자 계정·감사 로그·접속 기록 → 200",
                  all(x.status_code == 200 for x in (r_u, r_a, r_l)),
                  f"users={r_u.status_code} audit={r_a.status_code} loginlogs={r_l.status_code}")

            # 군수부대 · 육군본부(총괄 전용 규칙) 전입 승인 + 해제 검증용 대기 신청 1건 추가
            _, _, e_logi_u, _ = sc_register("applogi1", "군수신청", 32, 21)   # 군수부대 1중대 · 일반병
            _, _, e_logi_hq, _ = sc_register("applogi2", "본부신청", 2, 31)   # 육군본부 · 국군통수권자
            _, _, e_logi_keep, _ = sc_register("applogi3", "잔류신청", 32, 21)  # 해제 후 403 검증용
            logi_enl = s_logi.get(base6 + "/api/hq/enlistments", timeout=10).json()
            logi_rows = {x["id"]: x for x in logi_enl["items"]}
            check("군수: 전입 심사 목록 — 군수부대·육군본부 신청 모두 can_review=true · 총괄(군수)/총괄(육군본부)",
                  logi_rows[e_logi_u]["can_review"] is True and logi_rows[e_logi_hq]["can_review"] is True
                  and logi_rows[e_logi_u]["approver_label"] == "총괄(군수)"
                  and logi_rows[e_logi_hq]["approver_label"] == "총괄(육군본부)",
                  json.dumps({k: (logi_rows[k]["can_review"], logi_rows[k]["approver_label"]) for k in (e_logi_u, e_logi_hq)}, ensure_ascii=False))
            r1 = s_logi.post(base6 + f"/api/hq/enlistments/{e_logi_u}/approve", json={"note": "군수 승인"}, timeout=10)
            check("군수: 군수부대 1중대 일반병 전입 승인 → 200",
                  r1.status_code == 200 and (r1.json().get("enlistment") or {}).get("status") == "approved", r1.text[:240])
            r2 = s_logi.post(base6 + f"/api/hq/enlistments/{e_logi_hq}/approve", json={"note": "본부 승인"}, timeout=10)
            check("군수: 육군본부 국군통수권자 전입 승인 → 200",
                  r2.status_code == 200 and (r2.json().get("enlistment") or {}).get("status") == "approved", r2.text[:240])

            # 공지 작성 + 즉시 게시(200) · 초안 게시(PATCH) 200
            r_n = s_logi.post(base6 + "/api/hq/notices", json={"title": "군수 공지", "body": "군수 직책 총괄 권한 검증", "category": "육군 본부", "published": True}, timeout=10)
            d_n = r_n.json() if r_n.status_code == 200 else {}
            logi_notice_id = (d_n.get("notice") or {}).get("id")
            check("군수: 공지 작성 + 즉시 게시(published=true) → 200",
                  r_n.status_code == 200 and (d_n.get("notice") or {}).get("published") is True and logi_notice_id,
                  r_n.text[:240])
            r_d = s_logi.post(base6 + "/api/hq/notices", json={"title": "군수 초안", "body": "게시 흐름 검증", "category": "육군 본부"}, timeout=10)
            logi_draft_id = ((r_d.json() if r_d.status_code == 200 else {}).get("notice") or {}).get("id")
            r_p = s_logi.patch(base6 + f"/api/hq/notices/{logi_draft_id}", json={"published": True}, timeout=10) if logi_draft_id else None
            check("군수: 공지 초안 작성 → 게시(PATCH published=true) → 200",
                  r_d.status_code == 200 and r_p is not None and r_p.status_code == 200 and r_p.json()["notice"]["published"] is True,
                  r_d.text[:160] + " / " + (r_p.text[:160] if r_p is not None else "no draft"))

            # 보직을 무직책으로 변경 → 자동 해제 (users.tier=member 유지 · effective_tier=member)
            rr = sc_admin.patch(base6 + f"/api/hq/members/{m_logi}/assignment", json={"position_id": 32}, timeout=10)
            me_logi2 = s_logi.get(base6 + "/auth/me", timeout=10).json()["user"]
            logi_html2 = s_logi.get(base6 + "/hq", timeout=10).text
            check("군수: 보직을 무직책으로 변경하면 자동 해제 (effective_tier=member · 전체 권한 소멸 · admin 탭 미노출)",
                  rr.status_code == 200 and me_logi2.get("tier") == "member" and me_logi2.get("effective_tier") == "member"
                  and set(me_logi2["permissions"]) == set(_hr_rules.permissions_for("member"))
                  and logi_html2.count('data-tab="') == 3
                  and all(k not in logi_html2 for k in ['data-tab="enlistments"', 'data-tab="notices"', 'data-tab="roles"',
                                                        'data-tab="users"', 'data-tab="audit"', 'data-tab="loginlogs"']),
                  json.dumps({"tier": me_logi2.get("tier"), "eff": me_logi2.get("effective_tier"),
                              "tabs": logi_html2.count('data-tab="'), "perms": me_logi2.get("permissions")}, ensure_ascii=False)[:300])
            r = s_logi.post(base6 + "/api/hq/notices", json={"title": "해제 후 군수 공지", "body": "권한 없음 검증", "category": "육군 본부"}, timeout=10)
            check("군수: 무직책 변경 후 공지 작성 → 403", r.status_code == 403 and err_code(r)[0] == "PERMISSION_DENIED", r.text[:160])
            r = s_logi.post(base6 + f"/api/hq/enlistments/{e_logi_keep}/approve", json={}, timeout=10)
            check("군수: 무직책 변경 후 전입 승인 → 403", r.status_code == 403 and err_code(r)[0] == "PERMISSION_DENIED", r.text[:160])

            # ── 육군 주임원사(육군본부 · scope hq) = 군수·최고지휘부와 동일한 총괄(admin) 실효 권한 ─────────
            print("  -- 육군 주임원사(육군본부) 총괄(admin) 권한")
            check("rules: 육군 주임원사 → POSITION_MIN_TIER admin · is_hq_position(scope hq) True · effective_tier(member/hr/battalion_cmd) admin",
                  _hr_rules.POSITION_MIN_TIER.get("육군 주임원사") == "admin"
                  and _hr_rules.is_hq_position("육군 주임원사", None) is True
                  and _hr_rules.is_hq_position("육군 주임원사", "hq") is True
                  and _hr_rules.effective_tier("member", "hq", "육군 주임원사") == "admin"
                  and _hr_rules.effective_tier("hr", "hq", "육군 주임원사") == "admin"
                  and _hr_rules.effective_tier("battalion_cmd", "hq", "육군 주임원사") == "admin",
                  f"min_tier={_hr_rules.POSITION_MIN_TIER.get('육군 주임원사')} eff={_hr_rules.effective_tier('member', 'hq', '육군 주임원사')}")
            _army_rule = _hr_rules.enlistment_approver_rule("headquarters", "headquarters", "hq", "육군 주임원사")
            check("rules.enlistment_approver_rule: 육군 주임원사 → scope admin · 라벨 '총괄(육군본부)' · admin_only",
                  _army_rule["scope"] == "admin" and _army_rule["label"] == "총괄(육군본부)" and _army_rule["admin_only"] is True,
                  json.dumps(_army_rule, ensure_ascii=False))

            s_army, m_army, e_army, st_army = sc_register("armycs", "육주임", 2, 33)  # 육군본부 · 육군 주임원사
            check("육군 주임원사 준비: 가입(육군본부 · 육군 주임원사, users.tier=member) → 200",
                  st_army == 200 and m_army and e_army
                  and (s_army.get(base6 + "/auth/me", timeout=10).json().get("user") or {}).get("tier") == "member",
                  f"status={st_army}")
            _, _, e_army_app, _ = sc_register("armyapp", "주임신청", 2, 33)      # 육군본부 · 육군 주임원사 (총괄 전용)
            _, _, e_army_co, _ = sc_register("armyco", "육주중대", 10, 20)       # 군사경찰단 1중대 · 군사경찰
            _, _, e_army_lg, _ = sc_register("armylg", "육주군수", 32, 21)       # 군수부대 1중대 · 일반병
            check("육군 주임원사 준비: 대기 전입 신청 3건(육군 주임원사 · 1중대 · 군수부대) → 200",
                  all(x for x in (e_army_app, e_army_co, e_army_lg)),
                  str((e_army_app, e_army_co, e_army_lg)))
            _army_enl = sc_admin.get(base6 + "/api/hq/enlistments", timeout=10).json()
            _army_rows = {x["id"]: x for x in _army_enl["items"]}
            check("매트릭스 라벨: 육군 주임원사 신청 = '총괄(육군본부)' · approver_scope=admin · approver_admin_only=True",
                  _army_rows[e_army_app]["approver_label"] == "총괄(육군본부)"
                  and _army_rows[e_army_app]["approver_scope"] == "admin"
                  and _army_rows[e_army_app]["approver_admin_only"] is True,
                  json.dumps({k: _army_rows[e_army_app].get(k) for k in ("approver_label", "approver_scope", "approver_admin_only")}, ensure_ascii=False))
            # 일반 중대장·대대장은 육군 주임원사 전입 승인 불가 → 403, 총괄만 200
            sc_deny("육군 주임원사(육군본부) 신청을 1대대장(battalion_cmd)이 승인 → 403 (총괄(육군본부))", s_1bn, e_army_app, "총괄(육군본부)")
            sc_deny("육군 주임원사 신청을 1중대장(company_cmd)이 승인 → 403 (총괄(육군본부))", s_1co, e_army_app, "총괄(육군본부)")
            rr = sc_admin.post(base6 + f"/api/hq/enlistments/{e_army}/approve", json={"note": "육군 주임원사 배치"}, timeout=10)
            check("육군 주임원사 준비: 총괄(admin) 승인(육군본부 · 육군 주임원사) → 200", rr.status_code == 200, rr.text[:200])
            me_army = s_army.get(base6 + "/auth/me", timeout=10).json()["user"]
            army_html = s_army.get(base6 + "/hq", timeout=10).text
            check("육군 주임원사(users.tier=member): effective_tier=admin · effective_tier_label='육군 주임원사' · 전체 25개 권한",
                  me_army.get("tier") == "member" and me_army.get("effective_tier") == "admin"
                  and me_army.get("effective_tier_label") == "육군 주임원사"
                  and set(me_army["permissions"]) == set(_hr_rules.PERMISSION_LABELS.keys()),
                  json.dumps({"tier": me_army.get("tier"), "eff": me_army.get("effective_tier"),
                              "label": me_army.get("effective_tier_label"), "perms": len(me_army.get("permissions") or [])}, ensure_ascii=False)[:300])
            check("육군 주임원사: /hq 상단 칩 '육군 주임원사'(tier-admin) · AHR_USER effective_tier_label · '단원'/'대대장' 표시 아님 · 전체 15개 탭 노출",
                  'class="tier-chip tier-admin">육군 주임원사</span>' in army_html
                  and 'effective_tier_label: "육군 주임원사"' in army_html
                  and 'tier-admin">총관리자</span>' not in army_html and 'tier-battalion_cmd">대대장</span>' not in army_html
                  and army_html.count('data-tab="') == 15
                  and all(k in army_html for k in ['data-tab="overview"', 'id="panel-overview"', 'data-tab="enlistments"',
                                                   'data-tab="notices"', 'data-tab="roles"', 'data-tab="users"',
                                                   'data-tab="audit"', 'data-tab="loginlogs"']),
                  json.dumps({"label": me_army.get("effective_tier_label"), "tabs": army_html.count('data-tab="')}, ensure_ascii=False))
            r_u = s_army.get(base6 + "/api/hq/users", timeout=10)
            r_a = s_army.get(base6 + "/api/hq/audit_logs", timeout=10)
            r_l = s_army.get(base6 + "/api/hq/login_logs", timeout=10)
            r_m = s_army.get(base6 + "/api/hq/role_mappings", timeout=10)
            check("육군 주임원사: 총괄 전용 조회 — 사용자 계정·역할 매핑·감사 로그·접속 기록 → 200",
                  all(x.status_code == 200 for x in (r_u, r_a, r_l, r_m)),
                  f"users={r_u.status_code} role_mappings={r_m.status_code} audit={r_a.status_code} loginlogs={r_l.status_code}")
            r = s_army.patch(base6 + f"/api/hq/members/{m_1co}/assignment", json={"position_id": 5}, timeout=10)
            check("육군 주임원사: 총괄과 동일하게 군사경찰단장(corps) 보직 부여 → 200", r.status_code == 200, r.text[:200])
            sc_admin.patch(base6 + f"/api/hq/members/{m_1co}/assignment", json={"position_id": 9}, timeout=10)  # 원복
            r_n = s_army.post(base6 + "/api/hq/notices", json={"title": "육군 주임원사 공지", "body": "육군본부 주임원사 총괄 권한 검증", "category": "육군 본부", "published": True}, timeout=10)
            d_n = r_n.json() if r_n.status_code == 200 else {}
            army_notice_id = (d_n.get("notice") or {}).get("id")
            check("육군 주임원사: 공지 작성 + 즉시 게시(published=true) → 200",
                  r_n.status_code == 200 and (d_n.get("notice") or {}).get("published") is True and army_notice_id,
                  r_n.text[:240])
            r_d = s_army.post(base6 + "/api/hq/notices", json={"title": "육군 주임원사 초안", "body": "게시 흐름 검증", "category": "육군 본부"}, timeout=10)
            army_draft_id = ((r_d.json() if r_d.status_code == 200 else {}).get("notice") or {}).get("id")
            r_p = s_army.patch(base6 + f"/api/hq/notices/{army_draft_id}", json={"published": True}, timeout=10) if army_draft_id else None
            check("육군 주임원사: 공지 초안 작성 → 게시(PATCH published=true) → 200",
                  r_d.status_code == 200 and r_p is not None and r_p.status_code == 200 and r_p.json()["notice"]["published"] is True,
                  r_d.text[:160] + " / " + (r_p.text[:160] if r_p is not None else "no draft"))
            if army_draft_id:
                r_del = s_army.delete(base6 + f"/api/hq/notices/{army_draft_id}", timeout=10)
                check("육군 주임원사: 공지 삭제 → 200", r_del.status_code == 200, r_del.text[:160])
            r1 = s_army.post(base6 + f"/api/hq/enlistments/{e_army_co}/approve", json={"note": "주임원사 승인"}, timeout=10)
            r2 = s_army.post(base6 + f"/api/hq/enlistments/{e_army_lg}/approve", json={"note": "주임원사 승인"}, timeout=10)
            r3 = s_army.post(base6 + f"/api/hq/enlistments/{e_army_app}/approve", json={"note": "주임원사 승인"}, timeout=10)
            check("육군 주임원사: 타 부대 전입 승인(군사경찰단 1중대 · 군수부대 1중대 · 육군본부 육군 주임원사) → 200",
                  all(x.status_code == 200 and (x.json().get("enlistment") or {}).get("status") == "approved" for x in (r1, r2, r3)),
                  f"co={r1.status_code} {r1.text[:100]} / lg={r2.status_code} {r2.text[:100]} / app={r3.status_code} {r3.text[:100]}")
            rr = sc_admin.patch(base6 + f"/api/hq/members/{m_army}/assignment", json={"position_id": 32}, timeout=10)
            me_army2 = s_army.get(base6 + "/auth/me", timeout=10).json()["user"]
            check("육군 주임원사: 보직을 무직책으로 변경하면 자동 해제 (effective_tier=member · label='단원' · 전체 권한 소멸)",
                  rr.status_code == 200 and me_army2.get("tier") == "member" and me_army2.get("effective_tier") == "member"
                  and me_army2.get("effective_tier_label") == "단원"
                  and set(me_army2["permissions"]) == set(_hr_rules.permissions_for("member")),
                  json.dumps({"eff": me_army2.get("effective_tier"), "label": me_army2.get("effective_tier_label"),
                              "perms": len(me_army2.get("permissions") or [])}, ensure_ascii=False)[:300])

            # ── 포인트 지급·조회 스코프 — 소속 본부(company_cmd·battalion_cmd)는 본인 부대 트리(산하 포함)만 ──
            print("  -- 소속 본부 포인트 지급·조회 스코프")
            check("rules.point_scope_mode: admin·hr=all · company_cmd·battalion_cmd=unit · 그 외=none",
                  _hr_rules.point_scope_mode("admin") == "all" and _hr_rules.point_scope_mode("hr") == "all"
                  and _hr_rules.point_scope_mode("battalion_cmd") == "unit" and _hr_rules.point_scope_mode("company_cmd") == "unit"
                  and _hr_rules.point_scope_mode("member") == "none" and _hr_rules.point_scope_mode(None) == "none")
            check("rules.point_scope_root: 대대장(대대)=본인 대대 · 군사경찰단장(본부)=상위 군사경찰단 · 사단장(본부)=상위 사단 · 육군본부=본인 부대",
                  _hr_rules.point_scope_root(9, "battalion", 5, "corps", "battalion_cmd") == 9
                  and _hr_rules.point_scope_root(6, "command", 5, "corps", "battalion_cmd") == 5
                  and _hr_rules.point_scope_root(4, "command", 3, "division", "battalion_cmd") == 3
                  and _hr_rules.point_scope_root(30, "command", 29, "logistics", "battalion_cmd") == 29
                  and _hr_rules.point_scope_root(2, "headquarters", 1, "root", "battalion_cmd") == 2
                  and _hr_rules.point_scope_root(6, "command", 5, "corps", "company_cmd") == 6)

            # 인사과(hr) 계정 — 군사경찰단 인사과 · 인사과장(users.tier=member · 보직으로 effective hr) → 전체 스코프
            s_pthr, m_pthr, e_pthr, st_pthr = sc_register("scopehr", "권인사", 7, 14)
            rr = sc_admin.post(base6 + f"/api/hq/enlistments/{e_pthr}/approve", json={"note": "인사과장 배치"}, timeout=10) if e_pthr else None
            check("포인트 스코프 준비: 인사과장(군사경찰단 인사과 · effective hr) 가입·승인 → 200",
                  st_pthr == 200 and rr is not None and rr.status_code == 200, f"status={st_pthr}")

            mem6 = sc_admin.get(base6 + "/api/hq/members", timeout=10).json()["items"]
            by6_name = {m["display_name"]: m for m in mem6}
            id_1co = by6_name["칠일중"]["id"]        # 군사경찰단 제1대대 1중대 (unit 10)
            id_2co = by6_name["공이중"]["id"]        # 군사경찰단 제1대대 2중대 (unit 13)
            id_1bn = by6_name["팔일대"]["id"]        # 군사경찰단 제1대대 본부 (unit 9)
            id_2bn = m_2bn                            # 군사경찰단 제2대대장 (unit 16)
            id_mphq = 1                               # 玄雪 · 군사경찰단 본부 (unit 6)
            id_logi = by6_name["군수신청"]["id"]      # 군수부대 1중대 (unit 32)
            id_army = by6_name["수권신청"]["id"]      # 육군본부 (unit 2)
            id_3dhq = by6_name["사단본"]["id"]        # 제3보병사단 본부 (unit 4)
            check("포인트 스코프 준비: 대상 인원 확인 (1중대·2중대·1대대 본부·2대대장·玄雪·군수부대·육군본부·3사단 본부)",
                  all([id_1co, id_2co, id_1bn, id_2bn, id_mphq, id_logi, id_army, id_3dhq]),
                  json.dumps({"1co": id_1co, "2co": id_2co, "1bn": id_1bn, "2bn": id_2bn, "logi": id_logi, "army": id_army, "3dhq": id_3dhq}, ensure_ascii=False))

            def pt_grant(sess, mid, delta, reason, category="활동"):
                return sess.post(base6 + "/api/hq/points",
                                 json={"member_id": mid, "delta": delta, "reason": reason, "category": category}, timeout=10)

            # ① 중대장(company_cmd · 1중대 한일중) — 소속 1중대원 200 · 타 부대 403
            r = pt_grant(s_1co, id_1co, 30, "1중대 훈련 참가")
            check("포인트 스코프: 1중대장 → 소속 1중대원 지급 → 200 · 잔액 30P",
                  r.status_code == 200 and (r.json().get("summary") or {}).get("total") == 30, r.text[:240])
            r_deny = pt_grant(s_1co, id_2co, 10, "타 중대원 지급 시도")
            r_deny2 = pt_grant(s_1co, id_1bn, -5, "상위 대대 본부원 차감 시도")
            r_deny3 = pt_grant(s_1co, id_mphq, 10, "군사경찰단 본부원 지급 시도")
            check("포인트 스코프: 1중대장 → 2중대원·제1대대 본부원·군사경찰단 본부(玄雪) 지급/차감 → 모두 403 POINT_SCOPE_MISMATCH",
                  all(x.status_code == 403 and err_code(x)[0] == "POINT_SCOPE_MISMATCH" for x in (r_deny, r_deny2, r_deny3))
                  and "소속 부대" in (err_code(r_deny)[1] or {}).get("error", {}).get("message", ""), r_deny.text[:200])
            lp_1co = s_1co.get(base6 + "/api/hq/points", timeout=10)
            d_1co = lp_1co.json() if lp_1co.status_code == 200 else {}
            check("포인트 스코프: 1중대장 GET /api/hq/points → 200 · 소속 1중대 내역만(1건) · 오늘 합계 30P · scope.all=false",
                  lp_1co.status_code == 200 and d_1co.get("total") == 1
                  and d_1co["items"][0]["member_id"] == id_1co and d_1co.get("granted_today_total") == 30
                  and d_1co.get("scope", {}).get("all") is False and d_1co.get("scope", {}).get("unit_ids") == [10],
                  json.dumps({"total": d_1co.get("total"), "today": d_1co.get("granted_today_total"), "scope": d_1co.get("scope")}, ensure_ascii=False))
            lp_out = s_1co.get(base6 + "/api/hq/points", params={"member_id": id_2co}, timeout=10)
            check("포인트 스코프: 1중대장 → 타 중대원 필터 조회 → 403 POINT_SCOPE_MISMATCH",
                  lp_out.status_code == 403 and err_code(lp_out)[0] == "POINT_SCOPE_MISMATCH", lp_out.text[:200])
            mlist_1co = {m["id"]: m for m in s_1co.get(base6 + "/api/hq/members", timeout=10).json()["items"]}
            mdetail_in = s_1co.get(base6 + f"/api/hq/members/{id_1co}", timeout=10).json()["member"]
            mdetail_out = s_1co.get(base6 + f"/api/hq/members/{id_2co}", timeout=10).json()["member"]
            check("포인트 스코프: 1중대장 명부 — 소속 1중대원 points·내역 노출 · 타 부대원 points 비노출·내역 비움",
                  "points" in mlist_1co[id_1co] and "points" not in mlist_1co[id_2co]
                  and "points" in mdetail_in and len(mdetail_in.get("points_ledger") or []) == 1
                  and "points" not in mdetail_out and mdetail_out.get("points_ledger") == [],
                  json.dumps({"in_pts": "points" in mlist_1co[id_1co], "out_pts": "points" in mlist_1co[id_2co]}, ensure_ascii=False))

            # ② 대대장(battalion_cmd · 제1대대 최일대) — 소속 대대 본부·산하 중대 200 · 타 대대/다른 최상위 부대 403
            r1 = pt_grant(s_1bn, id_1bn, 20, "대대 본부 지급")
            r2 = pt_grant(s_1bn, id_1co, 15, "산하 1중대원 지급")
            r3 = pt_grant(s_1bn, id_2co, 25, "산하 2중대원 지급")
            check("포인트 스코프: 1대대장 → 소속 대대 본부 · 산하 1중대 · 2중대원 지급 → 모두 200",
                  all(x.status_code == 200 for x in (r1, r2, r3))
                  and (r2.json().get("summary") or {}).get("total") == 45 and (r3.json().get("summary") or {}).get("total") == 25,
                  f"{r1.status_code}/{r2.status_code}/{r3.status_code} " + r2.text[:160])
            b1 = pt_grant(s_1bn, id_mphq, 10, "玄雪 지급 시도")
            b2 = pt_grant(s_1bn, id_2bn, 10, "타 대대(제2대대장) 지급 시도")
            b3 = pt_grant(s_1bn, id_army, 10, "육군본부 지급 시도")
            b4 = pt_grant(s_1bn, id_logi, 10, "군수부대 지급 시도")
            b5 = pt_grant(s_1bn, id_3dhq, 10, "제3보병사단 본부 지급 시도")
            check("포인트 스코프: 1대대장 → 타 대대·군사경찰단 본부(玄雪)·육군본부·군수부대·3사단 본부 지급 → 모두 403 POINT_SCOPE_MISMATCH",
                  all(x.status_code == 403 and err_code(x)[0] == "POINT_SCOPE_MISMATCH" for x in (b1, b2, b3, b4, b5)), b2.text[:200])
            lp_1bn = s_1bn.get(base6 + "/api/hq/points", timeout=10).json()
            check("포인트 스코프: 1대대장 GET /api/hq/points → 200 · 1대대 트리(본부·1중대·2중대) 내역 4건만 · 오늘 합계 90P",
                  lp_1bn.get("total") == 4 and all(x["member_id"] in {id_1bn, id_1co, id_2co} for x in lp_1bn.get("items", []))
                  and lp_1bn.get("granted_today_total") == 90
                  and lp_1bn.get("scope", {}).get("unit_ids") == [9, 10, 13],
                  json.dumps({"total": lp_1bn.get("total"), "today": lp_1bn.get("granted_today_total"), "scope": lp_1bn.get("scope")}, ensure_ascii=False))

            # ③ 제2대대장 — 1대대 1중대원 지급 시도 403
            r_2bn_deny = pt_grant(s_2bn, id_1co, 10, "타 대대(1대대 1중대) 지급 시도")
            check("포인트 스코프: 2대대장 → 1대대 1중대원 지급 → 403 POINT_SCOPE_MISMATCH",
                  r_2bn_deny.status_code == 403 and err_code(r_2bn_deny)[0] == "POINT_SCOPE_MISMATCH", r_2bn_deny.text[:200])

            # ④ 군사경찰단장(본부· battalion_cmd) — 상위 편성(군사경찰단) 전체가 스코프
            r1 = pt_grant(s_mp, id_mphq, 40, "단 본부 지급")
            r2 = pt_grant(s_mp, id_2bn, 10, "산하 제2대대장 지급")
            r3 = pt_grant(s_mp, m_pthr, 5, "산하 인사과장 지급")
            check("포인트 스코프: 군사경찰단장(본부) → 군사경찰단 트리 — 단 본부(玄雪)·산하 제2대대장·인사과장 지급 → 200",
                  all(x.status_code == 200 for x in (r1, r2, r3))
                  and (r1.json().get("summary") or {}).get("total") == 40 and (r2.json().get("summary") or {}).get("total") == 10,
                  f"{r1.status_code}/{r2.status_code}/{r3.status_code} " + r1.text[:160])
            d1 = pt_grant(s_mp, id_logi, 10, "군수부대 지급 시도")
            d2 = pt_grant(s_mp, id_army, 10, "육군본부 지급 시도")
            d3 = pt_grant(s_mp, id_3dhq, 10, "제3보병사단 본부 지급 시도")
            check("포인트 스코프: 군사경찰단장 → 군수부대·육군본부·3사단 본부 지급 → 모두 403 POINT_SCOPE_MISMATCH",
                  all(x.status_code == 403 and err_code(x)[0] == "POINT_SCOPE_MISMATCH" for x in (d1, d2, d3)), d1.text[:200])
            lp_mp = s_mp.get(base6 + "/api/hq/points", timeout=10).json()
            check("포인트 스코프: 군사경찰단장 GET /api/hq/points → 200 · 군사경찰단 트리만(scope.unit_ids = 군사경찰단 하위 전체)",
                  lp_mp.get("scope", {}).get("all") is False
                  and set(lp_mp.get("scope", {}).get("unit_ids", [])) == {5, 6, 7, 8, 9, 10, 13, 16, 17, 20}
                  and all(x["member_id"] not in (id_logi, id_army) for x in lp_mp.get("items", [])),
                  json.dumps(lp_mp.get("scope"), ensure_ascii=False))

            # ⑤ 사단장(본부· battalion_cmd) — 상위 편성(제3보병사단) 전체가 스코프
            r1 = pt_grant(s_3d, id_3dhq, 12, "사단 본부 지급")
            check("포인트 스코프: 사단장(본부) → 제3보병사단 본부원 지급 → 200",
                  r1.status_code == 200 and (r1.json().get("summary") or {}).get("total") == 12, r1.text[:200])
            r2 = pt_grant(s_3d, id_1co, 10, "군사경찰단 1중대원 지급 시도")
            r3 = pt_grant(s_3d, id_mphq, 10, "玄雪 지급 시도")
            check("포인트 스코프: 사단장 → 타 최상위 부대(군사경찰단 1중대·본부) 지급 → 모두 403 POINT_SCOPE_MISMATCH",
                  all(x.status_code == 403 and err_code(x)[0] == "POINT_SCOPE_MISMATCH" for x in (r2, r3)), r2.text[:200])
            lp_3d = s_3d.get(base6 + "/api/hq/points", timeout=10).json()
            check("포인트 스코프: 사단장 GET /api/hq/points → 200 · 제3보병사단 트리만(scope.unit_ids = 3사단 하위 전체)·1건",
                  set(lp_3d.get("scope", {}).get("unit_ids", [])) == {3, 4, 23, 24, 25, 26, 27, 28}
                  and lp_3d.get("total") == 1,
                  json.dumps(lp_3d.get("scope"), ensure_ascii=False))

            # ⑥ 인사과(hr) — 전체 스코프 · 전 부대 지급/조회 200
            h0 = s_pthr.get(base6 + "/api/hq/points", timeout=10).json()
            check("포인트 스코프: 인사과(hr · 보직 인사과장) GET /api/hq/points → 200 · scope.all=true · 전체 8건/157P",
                  h0.get("scope", {}).get("all") is True and h0.get("total") == 8 and h0.get("granted_today_total") == 157,
                  json.dumps({"scope": h0.get("scope"), "total": h0.get("total"), "today": h0.get("granted_today_total")}, ensure_ascii=False))
            h1 = pt_grant(s_pthr, id_1co, 5, "인사과 전 부대 지급 1")
            h2 = pt_grant(s_pthr, id_mphq, 5, "인사과 전 부대 지급 2")
            h3 = pt_grant(s_pthr, id_logi, 5, "인사과 전 부대 지급 3")
            check("포인트 스코프: 인사과(hr) → 타 부대(1중대·군사경찰단 본부·군수부대) 전부 지급 200",
                  all(x.status_code == 200 for x in (h1, h2, h3)), f"{h1.status_code}/{h2.status_code}/{h3.status_code}")

            # ⑦ 총관리자(admin) — 전체 스코프 유지
            a1 = pt_grant(sc_admin, id_logi, 10, "총관리자 군수부대 지급")
            a2 = pt_grant(sc_admin, id_1co, 7, "총관리자 1중대 지급")
            check("포인트 스코프: 총관리자(admin) → 군수부대·1중대 등 전체 인원 지급 → 200",
                  all(x.status_code == 200 for x in (a1, a2)), f"{a1.status_code}/{a2.status_code}")
            ad_lp = sc_admin.get(base6 + "/api/hq/points", timeout=10).json()
            check("포인트 스코프: 총관리자 GET /api/hq/points → scope.all=true · 전체 13건 · 오늘 합계 189P",
                  ad_lp.get("scope", {}).get("all") is True and ad_lp.get("total") == 13 and ad_lp.get("granted_today_total") == 189,
                  json.dumps({"scope": ad_lp.get("scope"), "total": ad_lp.get("total"), "today": ad_lp.get("granted_today_total")}, ensure_ascii=False))

            # ⑧ 단원(member) — 포인트 탭 미노출 · 포인트 API 403 유지
            s_pt_mem = login_discord_user(base6, "app1co")   # 칠일중 · 군사경찰 (member)
            mem_html6 = s_pt_mem.get(base6 + "/hq", timeout=10).text
            r_get = s_pt_mem.get(base6 + "/api/hq/points", timeout=10)
            r_post = pt_grant(s_pt_mem, id_1co, 5, "단원 지급 시도")
            check("포인트 스코프: member(칠일중) /hq 포인트 탭·패널 미노출 · GET/POST /api/hq/points → 403",
                  'data-tab="points"' not in mem_html6 and 'id="panel-points"' not in mem_html6
                  and r_get.status_code == 403 and r_post.status_code == 403,
                  f"get={r_get.status_code} post={r_post.status_code}")

            # ⑨ /hq HTML — 중대장·대대장 포인트 관리 탭·패널 렌더 · hq.js 스코프 필터 포함
            h_1co = s_1co.get(base6 + "/hq", timeout=10).text
            h_1bn = s_1bn.get(base6 + "/hq", timeout=10).text
            hq_js_src = requests.get(base6 + "/static/js/hq.js", timeout=10).text
            check("포인트 스코프 UI: 중대장·대대장 /hq 포인트 관리 탭·패널·지급 폼·필터 렌더 · overview/역할 탭 없음 · hq.js 스코프 필터 포함",
                  all(k in h_1co for k in ['data-tab="points"', 'id="panel-points"', 'id="pointsForm"', 'id="pointsMember"', 'id="pointsFilter"'])
                  and all(k in h_1bn for k in ['data-tab="points"', 'id="panel-points"', 'id="pointsForm"', 'id="pointsMember"', 'id="pointsFilter"'])
                  and 'data-tab="overview"' not in h_1co and 'data-tab="overview"' not in h_1bn
                  and 'data-tab="roles"' not in h_1co and 'data-tab="roles"' not in h_1bn
                  and all(k in hq_js_src for k in ["hasScopedPointGrant", "pointScopeUnitIds", "pointCandidateMembers", "point_scope"]),
                  "points tab/panel or hq.js scope filter missing")
        finally:
            try:
                p6.send_signal(signal.SIGTERM); p6.wait(timeout=8)
            except Exception:
                try: p6.kill()
                except Exception: pass
            lf6.close()

        # ══════════════════════════════════════════════════════════
        print("\n[10-C] 전 직책(30종) 실효 권한 매핑 — member + 대대장·중대장·인사과장 자동 승격 · 공지/전입 전수 점검")
        from app import rules as _pt_rules, seed_data as _pt_seed
        _pos_names = {p[1] for p in _pt_seed.POSITIONS}
        check("전 직책 매핑: POSITION_MIN_TIER 가 30종 보직명을 빠짐없이 매핑",
              len(_pos_names) == 30 and _pos_names <= set(_pt_rules.POSITION_MIN_TIER),
              f"missing={sorted(_pos_names - set(_pt_rules.POSITION_MIN_TIER))}")
        _bn_pos = ["사단장", "부사단장", "참모장", "주임원사", "군사경찰단장", "부단장", "특수임무대장", "대대장", "부대대장", "대대 주임원사"]
        _co_pos = ["중대장", "부중대장", "행보관"]
        _hr_pos = ["인사과장", "인사담당관"]
        _mem_pos = ["교관", "수사관", "특수임무요원", "군사경찰", "일반병", "작전장교", "무직책"]
        check("rules.effective_tier: member + 지휘부 10종 → battalion_cmd · 중대 3종 → company_cmd · 인사 2종 → hr · 병과·무직책 7종 → member",
              all(_pt_rules.effective_tier("member", "battalion", n) == "battalion_cmd" for n in _bn_pos)
              and all(_pt_rules.effective_tier("member", "company", n) == "company_cmd" for n in _co_pos)
              and all(_pt_rules.effective_tier("member", "staff", n) == "hr" for n in _hr_pos)
              and all(_pt_rules.effective_tier("member", "battalion", n) == "member" for n in _mem_pos)
              and all(_pt_rules.effective_tier("member", "hq", n) == "admin" for n in ["참모차장", "참모총장", "국방부 차관", "국방부 장관", "국무총리", "국군통수권자"])
              and _pt_rules.effective_tier("member", "hq", "육군 주임원사") == "admin"
              and _pt_rules.POSITION_MIN_TIER.get("육군 주임원사") == "admin"
              and _pt_rules.effective_tier("member", "logistics", "군수") == "admin")
        check("rules.effective_tier: max(DB tier, 보직 최소 티어) — DB tier 가 더 높으면 유지 · admin 항상 admin · 무직책 변경 시 member 복귀",
              _pt_rules.effective_tier("battalion_cmd", "company", "중대장") == "battalion_cmd"
              and _pt_rules.effective_tier("hr", "battalion", "대대장") == "battalion_cmd"
              and _pt_rules.effective_tier("company_cmd", "staff", "인사담당관") == "company_cmd"
              and _pt_rules.effective_tier("admin", "company", "일반병") == "admin"
              and _pt_rules.effective_tier("member", "company", "무직책") == "member"
              and _pt_rules.effective_tier("battalion_cmd", "any", "무직책") == "battalion_cmd")
        check("rules.can_approve_enlistment: effective_tier 기준 — member + 대대장(battalion_cmd)이 해당 대대/하위 중대 승인 · 타 대대 불가",
              _pt_rules.can_approve_enlistment("company", {"tier": "battalion_cmd", "effective_tier": "battalion_cmd", "position_name": "대대장", "in_target_top": True, "in_target_battalion": True, "in_target_company": True}) is True
              and _pt_rules.can_approve_enlistment("battalion", {"tier": "battalion_cmd", "effective_tier": "battalion_cmd", "position_name": "대대장", "in_target_top": True, "in_target_battalion": True, "in_target_company": False}) is True
              and _pt_rules.can_approve_enlistment("company", {"tier": "battalion_cmd", "effective_tier": "battalion_cmd", "position_name": "대대장", "in_target_top": True, "in_target_battalion": False, "in_target_company": False}) is False
              and _pt_rules.can_approve_enlistment("company", {"tier": "company_cmd", "effective_tier": "company_cmd", "position_name": "중대장", "in_target_top": True, "in_target_battalion": True, "in_target_company": False}) is False
              and _pt_rules.can_approve_enlistment("company", {"tier": "company_cmd", "effective_tier": "company_cmd", "position_name": "중대장", "in_target_top": True, "in_target_battalion": True, "in_target_company": True}) is True)

        p7, base7, lf7, lp7 = start_aux_server(tmpdir, "aux_pos_tier", {
            "ADMIN_PASSWORD": DM_ADMIN_PW,
            "DISCORD_CLIENT_ID": "test-client-id",
            "DISCORD_CLIENT_SECRET": "test-client-secret",
            "DISCORD_API_BASE": oauth_api,
        })
        try:
            check("보조 서버⑤(전 직책 실효 권한) 기동", wait_ready(base7, p7),
                  lp7.read_text(encoding="utf-8")[-400:] if lp7.exists() else "")
            pt_admin = login_local(base7, "ggcro101", DM_ADMIN_PW)

            def pt_register(login_id, name, unit_id, position_id):
                sess, rr = register(base7, login_id, name, "pass1234", unit_id, position_id)
                jj = rr.json() if rr.status_code == 200 else {}
                return sess, jj.get("member_id"), jj.get("enlistment_id"), rr.status_code

            # users.tier 는 member 그대로 — DB 티어를 건드리지 않고 보직(직책)만 부여한다
            s_bn, m_bn, e_bn, st_bn = pt_register("posbn", "관대대", 9, 7)        # 군사경찰단 제1대대 · 대대장
            s_co, m_co, e_co, st_co = pt_register("posco", "관중대", 10, 9)       # 군사경찰단 제1대대 1중대 · 중대장
            s_hr, m_hr, e_hr, st_hr = pt_register("poshr", "관인사", 7, 14)       # 군사경찰단 인사과 · 인사과장
            check("전 직책 준비: 대대장·중대장·인사과장 계정 가입(users.tier=member) → 200",
                  all(st == 200 for st in (st_bn, st_co, st_hr)) and all(x for x in (m_bn, m_co, m_hr)),
                  str((st_bn, st_co, st_hr)))
            for nm, eid in [("대대장", e_bn), ("중대장", e_co), ("인사과장", e_hr)]:
                rr = pt_admin.post(base7 + f"/api/hq/enlistments/{eid}/approve", json={"note": nm + " 배치"}, timeout=10)
                check(f"전 직책 준비: 총괄 승인({nm} · 보직만 부여 · DB tier member 유지) → 200", rr.status_code == 200, rr.text[:200])

            # 대기 전입 신청 6건 (승인 소진용)
            _, _, a_bn_co, _ = pt_register("ptbnco", "갑일중", 10, 20)        # 1대대 1중대 · 군사경찰
            _, _, a_bn_bn, _ = pt_register("ptbnbn", "갑일대", 9, 22)         # 1대대 · 대대 주임원사
            _, _, a_other_bn, _ = pt_register("ptothbn", "을이대", 17, 20)    # 2대대 3중대 · 군사경찰
            _, _, a_co_ok, _ = pt_register("ptcook", "병일중", 10, 20)        # 1대대 1중대 · 군사경찰
            _, _, a_other_co, _ = pt_register("ptothco", "정이중", 13, 20)    # 1대대 2중대 · 군사경찰
            _, _, a_keep, _ = pt_register("ptkeep", "무잔류", 10, 20)        # 무직책 변경 후 403 검증용
            check("전 직책 준비: (대기 전입 신청 6건 → 200",
                  all(x for x in (a_bn_co, a_bn_bn, a_other_bn, a_co_ok, a_other_co, a_keep)),
                  str((a_bn_co, a_bn_bn, a_other_bn, a_co_ok, a_other_co, a_keep)))

            # ── ① 대대장 (users.tier=member · 보직 대대장) ──
            me_bn = s_bn.get(base7 + "/auth/me", timeout=10).json()["user"]
            bn_html = s_bn.get(base7 + "/hq", timeout=10).text
            check("대대장(member): effective_tier=battalion_cmd · effective_tier_label='대대장' (단원 아님) · 권한 집합",
                  me_bn.get("tier") == "member" and me_bn.get("effective_tier") == "battalion_cmd"
                  and me_bn.get("effective_tier_label") == "대대장"
                  and {"notice.write", "notice.manage", "promotion.approve", "transfer.approve", "ban.manage", "enlistment.review", "leave.approve", "member.position.edit", "points.view", "points.grant"} <= set(me_bn["permissions"])
                  and not ({"member.edit", "role.manage", "audit.view", "users.view"} & set(me_bn["permissions"])),
                  json.dumps({"tier": me_bn.get("tier"), "eff": me_bn.get("effective_tier"), "label": me_bn.get("effective_tier_label"), "perms": len(me_bn.get("permissions") or [])}, ensure_ascii=False)[:300])
            check("대대장(member): /hq 상단 칩 '대대장'(tier-battalion_cmd) · '단원' 표시 없음 · 공지 관리 탭·패널·즉시 게시 체크박스 노출",
                  'class="tier-chip tier-battalion_cmd">대대장</span>' in bn_html
                  and 'effective_tier_label: "대대장"' in bn_html
                  and 'tier-member">단원</span>' not in bn_html
                  and all(k in bn_html for k in ['data-tab="notices"', 'id="panel-notices"', 'id="noticePublished"', '공지 관리']),
                  "chip/notices tab mismatch")
            pt_hq_js = requests.get(base7 + "/static/js/hq.js", timeout=10).text
            check("대대장(member): /hq 4단 표시 — 인원 명부(보직·소속·직책·계급) · 전입 목록(보직·소속·직책·계급) · 변경 모달 보직(최상위 부대)/소속/직책/계급 분리",
                  '<th>표시명</th><th>보직</th><th>소속</th><th>직책</th><th>계급</th>' in bn_html
                  and '<th>신청자</th><th>보직</th><th>소속</th><th>직책</th><th>계급</th>' in bn_html
                  and all(k in pt_hq_js for k in ['id="meFieldTop"', '보직 · 소속 · 직책 변경', '보직 (최상위 부대)', '>소속</label>', '>직책</label>', 'memberRoleLabels', 'enlistmentRoleLabels']),
                  "header/modal label mismatch")
            bn_me = s_bn.get(base7 + "/api/hq/me", timeout=10).json()["user"]
            check("대대장(member): /api/hq/me user — effective_tier=battalion_cmd · label='대대장'",
                  bn_me.get("effective_tier") == "battalion_cmd" and bn_me.get("effective_tier_label") == "대대장")
            nt_bn = s_bn.get(base7 + "/api/hq/notices", timeout=10)
            check("대대장(member): GET /api/hq/notices → 200 · can_manage=true",
                  nt_bn.status_code == 200 and nt_bn.json().get("can_manage") is True and nt_bn.json().get("ok") is True, nt_bn.text[:200])
            r = s_bn.post(base7 + "/api/hq/notices", json={"title": "대대장 즉시 공지", "body": "보직 대대장 자동 권한 검증", "category": "사단 공지", "published": True}, timeout=10)
            d_bn_n = r.json() if r.status_code == 200 else {}
            bn_notice_id = (d_bn_n.get("notice") or {}).get("id")
            check("대대장(member): POST /api/hq/notices 즉시 게시(published=true) → 200 · published=true",
                  r.status_code == 200 and (d_bn_n.get("notice") or {}).get("published") is True and bn_notice_id, r.text[:240])
            r = s_bn.patch(base7 + f"/api/hq/notices/{bn_notice_id}", json={"title": "대대장 공지 수정"}, timeout=10)
            check("대대장(member): PATCH /api/hq/notices/{id} → 200 · 제목 수정 반영",
                  r.status_code == 200 and r.json()["notice"]["title"] == "대대장 공지 수정", r.text[:200])
            r_d = s_bn.post(base7 + "/api/hq/notices", json={"title": "대대장 초안", "body": "초안→게시→삭제 검증", "category": "사단 공지"}, timeout=10)
            bn_draft_id = ((r_d.json() if r_d.status_code == 200 else {}).get("notice") or {}).get("id")
            r_p = s_bn.patch(base7 + f"/api/hq/notices/{bn_draft_id}", json={"published": True}, timeout=10) if bn_draft_id else None
            r_del = s_bn.delete(base7 + f"/api/hq/notices/{bn_draft_id}", timeout=10) if bn_draft_id else None
            r_del2 = s_bn.delete(base7 + f"/api/hq/notices/{bn_notice_id}", timeout=10)
            check("대대장(member): 초안 작성 → 게시(PATCH) → 삭제(DELETE) 모두 200",
                  r_d.status_code == 200 and (r_d.json().get("notice") or {}).get("published") is False
                  and r_p is not None and r_p.status_code == 200 and r_p.json()["notice"]["published"] is True
                  and r_del is not None and r_del.status_code == 200 and r_del2.status_code == 200,
                  (r_d.text[:120] + " / " + (r_p.text[:120] if r_p is not None else "") + " / " + (r_del.text[:120] if r_del is not None else "")))
            el_bn = s_bn.get(base7 + "/api/hq/enlistments", timeout=10).json()
            rows_bn = {x["id"]: x for x in el_bn["items"]}
            check("대대장(member): 전입 심사 목록 — 1대대·1중대 true · 2대대 false (can_review)",
                  rows_bn[a_bn_co]["can_review"] is True and rows_bn[a_bn_bn]["can_review"] is True and rows_bn[a_other_bn]["can_review"] is False,
                  json.dumps({k: rows_bn[k]["can_review"] for k in (a_bn_co, a_bn_bn, a_other_bn)}, ensure_ascii=False))
            r1 = s_bn.post(base7 + f"/api/hq/enlistments/{a_bn_co}/approve", json={"note": "대대장 승인"}, timeout=10)
            check("대대장(member): 하위 중대(1대대 1중대) 전입 승인 → 200",
                  r1.status_code == 200 and (r1.json().get("enlistment") or {}).get("status") == "approved", r1.text[:240])
            r2 = s_bn.post(base7 + f"/api/hq/enlistments/{a_bn_bn}/approve", json={"note": "대대장 승인"}, timeout=10)
            check("대대장(member): 해당 대대(제1대대) 전입 승인 → 200",
                  r2.status_code == 200 and (r2.json().get("enlistment") or {}).get("status") == "approved", r2.text[:240])
            r3 = s_bn.post(base7 + f"/api/hq/enlistments/{a_other_bn}/approve", json={}, timeout=10)
            check("대대장(member): 타 대대(2대대 3중대) 전입 승인 → 403 APPROVER_SCOPE_MISMATCH",
                  r3.status_code == 403 and err_code(r3)[0] == "APPROVER_SCOPE_MISMATCH", r3.text[:200])
            # 보직으로 승격된 대대장(member)의 포인트 스코프 — 산하 1중대원 200 · 타 부서(인사과) 403
            mem7 = {m["display_name"]: m for m in pt_admin.get(base7 + "/api/hq/members", timeout=10).json()["items"]}
            pt_bn_ok = s_bn.post(base7 + "/api/hq/points", json={"member_id": mem7["갑일중"]["id"], "delta": 10, "reason": "보직 대대장 산하 중대 지급", "category": "활동"}, timeout=10)
            pt_bn_no = s_bn.post(base7 + "/api/hq/points", json={"member_id": m_hr, "delta": 10, "reason": "보직 대대장 타 부서 지급 시도", "category": "활동"}, timeout=10)
            check("대대장(member · 보직): 포인트 지급 — 산하 1중대원 200 · 타 부서(인사과장 m_hr) 403 POINT_SCOPE_MISMATCH",
                  pt_bn_ok.status_code == 200 and pt_bn_no.status_code == 403 and err_code(pt_bn_no)[0] == "POINT_SCOPE_MISMATCH",
                  pt_bn_ok.text[:160] + " / " + pt_bn_no.text[:160])
            # 명부 API 의 4단 구성 데이터(보직·소속·직책·계급)
            mem_bn = s_bn.get(base7 + "/api/hq/members", timeout=10).json()
            row_bn = [x for x in mem_bn["items"] if x["id"] == m_bn][0]
            chain_bn = [u["name"] for u in (row_bn.get("unit_chain") or []) if u.get("kind") != "root"]
            check("대대장(member): 명부 API 4단 데이터 — 보직=군사경찰단(unit_chain[1]) · 소속=제1대대 · 직책=대대장 · 계급=이병",
                  chain_bn == ["군사경찰단", "제1대대"] and (row_bn.get("position") or {}).get("name") == "대대장" and row_bn.get("rank") == "이병",
                  json.dumps({"chain": chain_bn, "pos": (row_bn.get("position") or {}).get("name"), "rank": row_bn.get("rank")}, ensure_ascii=False))

            # ── ② 중대장 (users.tier=member · 보직 중대장) ──
            me_co = s_co.get(base7 + "/auth/me", timeout=10).json()["user"]
            co_html = s_co.get(base7 + "/hq", timeout=10).text
            check("중대장(member): effective_tier=company_cmd · effective_tier_label='중대장' · notice.write 있음 · notice.manage 없음",
                  me_co.get("tier") == "member" and me_co.get("effective_tier") == "company_cmd"
                  and me_co.get("effective_tier_label") == "중대장"
                  and "notice.write" in me_co["permissions"] and "notice.manage" not in me_co["permissions"]
                  and {"enlistment.review", "leave.approve", "member.position.edit"} <= set(me_co["permissions"]),
                  json.dumps({"eff": me_co.get("effective_tier"), "label": me_co.get("effective_tier_label"), "perms": me_co.get("permissions")}, ensure_ascii=False)[:300])
            check("중대장(member): /hq '중대 공지' 탭 · 즉시 게시 체크박스 없음 · 칩 '중대장'",
                  all(k in co_html for k in ['data-tab="notices"', 'id="panel-notices"', '중대 공지'])
                  and 'id="noticePublished"' not in co_html
                  and 'class="tier-chip tier-company_cmd">중대장</span>' in co_html,
                  "company notice tab mismatch")
            nt_co = s_co.get(base7 + "/api/hq/notices", timeout=10)
            check("중대장(member): GET /api/hq/notices → 200 · can_manage=false",
                  nt_co.status_code == 200 and nt_co.json().get("can_manage") is False and nt_co.json().get("ok") is True, nt_co.text[:200])
            r = s_co.post(base7 + "/api/hq/notices", json={"title": "1중대 공지", "body": "중대장 보직 자동 권한", "category": "중대 공지", "published": True}, timeout=10)
            d_co_n = r.json() if r.status_code == 200 else {}
            co_notice_id = (d_co_n.get("notice") or {}).get("id")
            check("중대장(member): POST /api/hq/notices → 200 · 초안 저장(published=false) + 안내문",
                  r.status_code == 200 and (d_co_n.get("notice") or {}).get("published") is False and d_co_n.get("published_note") and co_notice_id, r.text[:240])
            r_p = s_co.patch(base7 + f"/api/hq/notices/{co_notice_id}", json={"published": True}, timeout=10)
            r_del = s_co.delete(base7 + f"/api/hq/notices/{co_notice_id}", timeout=10)
            check("중대장(member): 게시(PATCH)·삭제(DELETE) → 403 PERMISSION_DENIED (notice.manage 없음)",
                  r_p.status_code == 403 and err_code(r_p)[0] == "PERMISSION_DENIED"
                  and r_del.status_code == 403 and err_code(r_del)[0] == "PERMISSION_DENIED",
                  f"patch={r_p.status_code} delete={r_del.status_code}")
            # 초안 정리는 admin
            pt_admin.delete(base7 + f"/api/hq/notices/{co_notice_id}", timeout=10)
            el_co = s_co.get(base7 + "/api/hq/enlistments", timeout=10).json()
            rows_co = {x["id"]: x for x in el_co["items"]}
            check("중대장(member): 전입 심사 목록 — 1중대 true · 2중대/1대대 false (can_review)",
                  rows_co[a_co_ok]["can_review"] is True and rows_co[a_other_co]["can_review"] is False and rows_co[a_bn_bn]["can_review"] is False,
                  json.dumps({k: rows_co[k]["can_review"] for k in (a_co_ok, a_other_co, a_bn_bn)}, ensure_ascii=False))
            r1 = s_co.post(base7 + f"/api/hq/enlistments/{a_co_ok}/approve", json={"note": "중대장 승인"}, timeout=10)
            check("중대장(member): 해당 중대(1중대) 전입 승인 → 200",
                  r1.status_code == 200 and (r1.json().get("enlistment") or {}).get("status") == "approved", r1.text[:240])
            r2 = s_co.post(base7 + f"/api/hq/enlistments/{a_other_co}/approve", json={}, timeout=10)
            check("중대장(member): 타 중대(2중대) 전입 승인 → 403 APPROVER_SCOPE_MISMATCH",
                  r2.status_code == 403 and err_code(r2)[0] == "APPROVER_SCOPE_MISMATCH", r2.text[:200])
            # 보직으로 승격된 중대장(member)의 포인트 스코프 — 소속 1중대원 200 · 타 부대(1대대 본부) 403
            pt_co_ok = s_co.post(base7 + "/api/hq/points", json={"member_id": mem7["갑일중"]["id"], "delta": 20, "reason": "보직 중대장 소속 중대 지급", "category": "활동"}, timeout=10)
            pt_co_no = s_co.post(base7 + "/api/hq/points", json={"member_id": mem7["갑일대"]["id"], "delta": 5, "reason": "보직 중대장 타 부대 지급 시도", "category": "활동"}, timeout=10)
            check("중대장(member · 보직): 포인트 지급 — 소속 1중대원 200 · 타 부대(1대대 본부 갑일대) 403 POINT_SCOPE_MISMATCH",
                  pt_co_ok.status_code == 200 and pt_co_no.status_code == 403 and err_code(pt_co_no)[0] == "POINT_SCOPE_MISMATCH",
                  pt_co_ok.text[:160] + " / " + pt_co_no.text[:160])

            # ── ③ 인사과장 (users.tier=member · 보직 인사과장) ──
            me_hr = s_hr.get(base7 + "/auth/me", timeout=10).json()["user"]
            hr_html = s_hr.get(base7 + "/hq", timeout=10).text
            check("인사과장(member): effective_tier=hr · effective_tier_label='인사과장' · 포인트 지급 권한",
                  me_hr.get("tier") == "member" and me_hr.get("effective_tier") == "hr"
                  and me_hr.get("effective_tier_label") == "인사과장"
                  and {"points.grant", "points.view", "member.edit", "roster.view", "promotion.review"} <= set(me_hr["permissions"])
                  and "notice.write" not in me_hr["permissions"] and "enlistment.review" not in me_hr["permissions"],
                  json.dumps({"eff": me_hr.get("effective_tier"), "label": me_hr.get("effective_tier_label"), "perms": me_hr.get("permissions")}, ensure_ascii=False)[:300])
            check("인사과장(member): /hq 포인트 관리 탭 · 공지 탭 없음 · 칩 '인사과장'",
                  all(k in hr_html for k in ['data-tab="points"', 'id="panel-points"'])
                  and 'data-tab="notices"' not in hr_html
                  and 'class="tier-chip tier-hr">인사과장</span>' in hr_html, "hr tabs/chip mismatch")
            r = s_hr.post(base7 + "/api/hq/points", json={"member_id": m_co, "delta": 25, "reason": "인사과장 보직 권한 검증", "category": "활동"}, timeout=10)
            check("인사과장(member): POST /api/hq/points → 200 · 25P 지급",
                  r.status_code == 200 and (r.json().get("summary") or {}).get("total") == 25, r.text[:240])
            check("인사과장(member): 공지 조회 → 403 (notice.write 없음)",
                  s_hr.get(base7 + "/api/hq/notices", timeout=10).status_code == 403)

            # ── ④ 보직을 무직책으로 변경 → 자동 복귀 (대대장 → 단원) ──
            rr = pt_admin.patch(base7 + f"/api/hq/members/{m_bn}/assignment", json={"position_id": 32}, timeout=10)
            me_bn2 = s_bn.get(base7 + "/auth/me", timeout=10).json()["user"]
            bn_html2 = s_bn.get(base7 + "/hq", timeout=10).text
            check("대대장 → 무직책 변경: effective_tier=member · label='단원' · 권한 member 복귀 · 공지 탭 미노출",
                  rr.status_code == 200 and me_bn2.get("tier") == "member" and me_bn2.get("effective_tier") == "member"
                  and me_bn2.get("effective_tier_label") == "단원"
                  and set(me_bn2["permissions"]) == set(_pt_rules.permissions_for("member"))
                  and bn_html2.count('data-tab="') == 3 and 'data-tab="notices"' not in bn_html2,
                  json.dumps({"eff": me_bn2.get("effective_tier"), "label": me_bn2.get("effective_tier_label"), "tabs": bn_html2.count('data-tab="')}, ensure_ascii=False)[:240])
            r = s_bn.post(base7 + "/api/hq/notices", json={"title": "해제 후 공지", "body": "권한 없음", "category": "사단 공지"}, timeout=10)
            check("대대장 → 무직책 변경 후 공지 작성 → 403 PERMISSION_DENIED",
                  r.status_code == 403 and err_code(r)[0] == "PERMISSION_DENIED", r.text[:160])
            r = s_bn.post(base7 + f"/api/hq/enlistments/{a_keep}/approve", json={}, timeout=10)
            check("대대장 → 무직책 변경 후 전입 승인 → 403", r.status_code == 403, r.text[:160])

            # ── ⑤ 기존 권한 회귀 없음: 총관리자(admin)·군수·국방부 차관 ──
            me_ad7 = pt_admin.get(base7 + "/auth/me", timeout=10).json()["user"]
            check("회귀 없음: 총관리자(admin) — tier=admin · label='총관리자' · 전체 25권한 · effective_tier=admin",
                  me_ad7.get("tier") == "admin" and me_ad7.get("effective_tier") == "admin"
                  and me_ad7.get("effective_tier_label") == "총관리자" and len(me_ad7.get("permissions") or []) == 25,
                  json.dumps({"tier": me_ad7.get("tier"), "eff": me_ad7.get("effective_tier"), "label": me_ad7.get("effective_tier_label")}, ensure_ascii=False))
            _, m_gun, e_gun, st_gun = pt_register("ptgunsu", "군수관", 30, 25)   # 군수부대 본부 · 군수
            pt_admin.post(base7 + f"/api/hq/enlistments/{e_gun}/approve", json={"note": "군수 배치"}, timeout=10)
            me_gun = [x for x in pt_admin.get(base7 + "/api/hq/members", timeout=10).json()["items"] if x["id"] == m_gun][0]
            s_gun = login_discord_user(base7, "ptgunsu")
            me_gun_u = s_gun.get(base7 + "/auth/me", timeout=10).json()["user"]
            check("회귀 없음: 군수(member) — effective_tier=admin · label='총괄(군수)' · 전체 25권한",
                  me_gun_u.get("effective_tier") == "admin" and me_gun_u.get("effective_tier_label") == "총괄(군수)"
                  and len(me_gun_u.get("permissions") or []) == 25 and st_gun == 200 and me_gun.get("position", {}).get("name") == "군수",
                  json.dumps({"eff": me_gun_u.get("effective_tier"), "label": me_gun_u.get("effective_tier_label")}, ensure_ascii=False))
            r_gn = s_gun.post(base7 + "/api/hq/notices", json={"title": "군수 공지", "body": "군수 총괄 권한 회귀 검증", "category": "육군 본부", "published": True}, timeout=10)
            check("회귀 없음: 군수 — 공지 작성+즉시 게시 → 200", r_gn.status_code == 200 and (r_gn.json().get("notice") or {}).get("published") is True, r_gn.text[:200])
            _, m_dep7, e_dep7, st_dep7 = pt_register("ptdep", "차관관", 2, 28)    # 육군본부 · 국방부 차관
            pt_admin.post(base7 + f"/api/hq/enlistments/{e_dep7}/approve", json={"note": "차관 배치"}, timeout=10)
            s_dep7 = login_discord_user(base7, "ptdep")
            me_dep7 = s_dep7.get(base7 + "/auth/me", timeout=10).json()["user"]
            check("회귀 없음: 국방부 차관(member) — effective_tier=admin · label='국방부 차관' · 전체 25권한",
                  me_dep7.get("effective_tier") == "admin" and me_dep7.get("effective_tier_label") == "국방부 차관"
                  and len(me_dep7.get("permissions") or []) == 25, json.dumps({"eff": me_dep7.get("effective_tier"), "label": me_dep7.get("effective_tier_label")}, ensure_ascii=False))
        finally:
            try:
                p7.send_signal(signal.SIGTERM); p7.wait(timeout=8)
            except Exception:
                try: p7.kill()
                except Exception: pass
            lf7.close()

        # ══════════════════════════════════════════════════════════
        if PG_MODE:
            print("\n[11] Postgres(Neon) 모드 — 영구 저장 · 서버 재시작 후 데이터 지속 · /api/public/overview 반영")
            # 11-1. 재시작 전 공개 overview — 회원가입·전입 승인·포인트·진급 승인·휴가·전출·상벌·제명·티어 변경 반영
            ov_pg = anon.get(base + "/api/public/overview", timeout=10).json()
            st_pg = ov_pg.get("stats", {})
            check("PG overview: 회원 6 · 재적 3 · 휴가 1 · 전출 1 · 제명 0",
                  (st_pg.get("members"), st_pg.get("members_active"), st_pg.get("members_vacation"),
                   st_pg.get("members_transferred"), st_pg.get("members_banned")) == (6, 3, 1, 1, 0), str(st_pg))
            check("PG overview: 보직 충원 5/21 · 유효 제명 0 · 공개 공지 3",
                  (st_pg.get("positions_filled"), st_pg.get("bans_active"), st_pg.get("notices")) == (5, 0, 3), str(st_pg))
            check("PG overview: 계급 분포에 승인된 진급 반영 (상병 1 · 준장 1)",
                  ov_pg.get("rank_distribution", {}).get("상병") == 1 and ov_pg.get("rank_distribution", {}).get("준장") == 1,
                  str(ov_pg.get("rank_distribution")))

            # 11-2. 서버 재시작 (연결 새로 맺기 — 같은 DATABASE_URL·같은 격리 스키마)
            try:
                proc.send_signal(signal.SIGTERM)
                proc.wait(timeout=8)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass
            log_file.close()
            port2 = free_port()
            base_restart = f"http://127.0.0.1:{port2}"
            env_restart = dict(env)
            env_restart["DISCORD_REDIRECT_URI"] = f"{base_restart}/auth/discord/callback"
            log_path2 = tmpdir / "server_restart.log"
            log_file2 = open(log_path2, "w", encoding="utf-8")
            proc2 = subprocess.Popen(
                [sys.executable, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", str(port2)],
                cwd=str(ROOT), env=env_restart, stdout=log_file2, stderr=subprocess.STDOUT,
            )
            restart_ok = wait_ready(base_restart, proc2)
            check("PG 재시작: 서버 재기동 성공 (동일 DATABASE_URL 로 새 연결)",
                  restart_ok, log_path2.read_text(encoding="utf-8")[-500:] if log_path2.exists() else "")
            proc, base, log_file, log_path = proc2, base_restart, log_file2, log_path2
            hz_pg = requests.get(base + "/healthz", timeout=10).json()
            check("PG /healthz: db_backend=postgres · db_ok=true · status=ok",
                  hz_pg.get("db_backend") == "postgres" and hz_pg.get("db_ok") is True and hz_pg.get("status") == "ok", str(hz_pg))

            # 11-3. 재시작 후 재로그인 — 회원가입·전입 승인·포인트·진급 승인·휴가·상벌 데이터 지속
            s_pg = login_discord_user(base, "soldier1")
            check("PG 재시작 후: Discord 계정 재로그인 → 김군경",
                  (s_pg.get(base + "/auth/me", timeout=10).json().get("user") or {}).get("display_name") == "김군경")
            me_pg = s_pg.get(base + "/api/hq/me", timeout=10).json()
            self_pg = me_pg.get("self") or {}
            check("PG 재시작 후: 전입 승인·진급 승인·휴가 상태 지속 (1중대 · 군사경찰 · 상병 · vacation)",
                  self_pg.get("rank") == "상병" and self_pg.get("status") == "vacation"
                  and (self_pg.get("unit") or {}).get("slug") == "mp_1bn_1co"
                  and (self_pg.get("position") or {}).get("name") == "군사경찰",
                  json.dumps(self_pg, ensure_ascii=False)[:300])
            pts_pg = self_pg.get("points") or {}
            ledger_pg = self_pg.get("points_ledger") or []
            check("PG 재시작 후: 포인트 원장 5건·잔액 720P 유지",
                  pts_pg.get("total") == 720 and pts_pg.get("today_granted") == 750 and len(ledger_pg) == 5,
                  json.dumps({"summary": pts_pg, "entries": len(ledger_pg)}, ensure_ascii=False))
            promos_pg = self_pg.get("promotions") or []
            leaves_pg = self_pg.get("leaves") or []
            recs_pg = self_pg.get("recommendations") or []
            enls_pg = self_pg.get("enlistments") or []
            check("PG 재시작 후: 진급 승인 2건(일병·상병) · 기간 사용 2/2 유지",
                  sum(1 for p in promos_pg if p.get("status") == "approved") == 2
                  and (self_pg.get("period") or {}).get("steps_used") == 2,
                  str([p.get("status") for p in promos_pg]))
            check("PG 재시작 후: 전입 승인·휴가 승인·상벌 승인 기록 유지",
                  any(e.get("status") == "approved" for e in enls_pg)
                  and any(lv.get("status") == "approved" and lv.get("type") == "휴가" for lv in leaves_pg)
                  and any(rc.get("status") == "approved" for rc in recs_pg),
                  json.dumps({"enl": [e.get("status") for e in enls_pg], "lv": [lv.get("status") for lv in leaves_pg], "rec": [rc.get("status") for rc in recs_pg]}, ensure_ascii=False))

            # 11-4. 총관리자로 전출·제명·상벌·티어 변경·명부 지속 확인
            adm_pg = requests.Session()
            r = adm_pg.post(base + "/auth/demo", json={"tier": "admin", "next": "/hq"}, timeout=10)
            if r.status_code == 200 and "/consent" in r.json().get("redirect", ""):
                adm_pg.post(base + "/api/consent", json={"agree": True}, timeout=10)
            check("PG 재시작 후: 총관리자 로그인 → 200", r.status_code == 200, r.text[:200])
            mos_pg = adm_pg.get(base + "/api/hq/members", timeout=10).json()
            by_id = {m["id"]: m for m in mos_pg.get("items", [])}
            m1_pg = by_id.get(soldier1_member_id, {})
            hr_pg = by_id.get(hr_member_id, {})
            s2_pg = by_id.get(soldier2_member_id, {})
            check("PG 재시작 후: 명부 6명 유지 · 정인사 전출 · 박일병 전입 대기",
                  mos_pg.get("total") == 6 and m1_pg.get("rank") == "상병" and m1_pg.get("status") == "vacation"
                  and hr_pg.get("status") == "transferred" and s2_pg.get("status") == "pending",
                  json.dumps({"total": mos_pg.get("total"), "hr": hr_pg.get("status"), "s2": s2_pg.get("status")}, ensure_ascii=False))
            us_pg = adm_pg.get(base + "/api/hq/users", timeout=10).json()
            tiers_pg = {u["username"]: u["tier"] for u in us_pg.get("items", [])}
            check("PG 재시작 후: 티어 변경 유지 (hr1=hr · cc1=company_cmd · bc1=battalion_cmd)",
                  tiers_pg.get("hr1") == "hr" and tiers_pg.get("cc1") == "company_cmd" and tiers_pg.get("bc1") == "battalion_cmd", str(tiers_pg))
            lv_admin = adm_pg.get(base + "/api/hq/leaves", timeout=10).json()
            lv_status = sorted((x.get("type"), x.get("status")) for x in lv_admin.get("items", []))
            check("PG 재시작 후: 휴가 승인(휴가/approved) · 전출 승인(전출/approved) 기록 유지",
                  ("휴가", "approved") in lv_status and ("전출", "approved") in lv_status, str(lv_status))
            rec_admin = adm_pg.get(base + "/api/hq/recommendations", timeout=10).json()
            rec_status = sorted(x.get("status") for x in rec_admin.get("items", []))
            check("PG 재시작 후: 상벌 심의(승인 1 · 반려 1) 유지",
                  rec_status.count("approved") == 1 and rec_status.count("rejected") == 1, str(rec_status))
            ban_admin = adm_pg.get(base + "/api/hq/bans", timeout=10).json()
            check("PG 재시작 후: 제명 기록 2건(모두 해제) 유지 · 유효 제명 0",
                  ban_admin.get("total") == 2 and all(b.get("status") == "released" for b in ban_admin.get("items", []))
                  and adm_pg.get(base + "/api/hq/summary", timeout=10).json().get("stats", {}).get("active_bans") == 0,
                  json.dumps({"total": ban_admin.get("total"), "statuses": [b.get("status") for b in ban_admin.get("items", [])]}, ensure_ascii=False))

            # 11-5. 재시작 후 새 쓰기 — 공지 INSERT(시퀀스 연속) → 공개 overview 반영 · 회원가입(시퀀스 연속)
            r = adm_pg.post(base + "/api/hq/notices", json={"title": "재시작 후 공지", "body": "Postgres 영구 저장 확인", "category": "사단 공지", "published": True}, timeout=10)
            nid_pg = (r.json().get("notice") or {}).get("id")
            check("PG 재시작 후: 새 공지 INSERT → 200 · 시퀀스 연속 id (>=4)",
                  r.status_code == 200 and isinstance(nid_pg, int) and nid_pg >= 4, r.text[:200])
            ov2 = anon.get(base + "/api/public/overview", timeout=10).json()
            check("PG 재시작 후: 새 공지가 /api/public/overview 에 반영 (공개 공지 4건 · 최신 목록)",
                  ov2.get("stats", {}).get("notices") == 4
                  and any(n.get("title") == "재시작 후 공지" for n in ov2.get("latest_notices", [])),
                  str(ov2.get("stats", {}).get("notices")))
            _, r = register(base, "postpg", "최포스트", "pass1234", 10, 20)
            d_post = r.json() if r.status_code == 200 else {}
            check("PG 재시작 후: 신규 회원가입 INSERT → 200 · 명부/전입 id 연속(> 6 / > 5)",
                  r.status_code == 200 and d_post.get("member_id", 0) > 6 and d_post.get("enlistment_id", 0) > 5, r.text[:200])

        # 검증 후 정리 상태 확인
        if PG_MODE:
            check("PG 모드: SQLite DB 파일 미생성 (DATABASE_URL 로 Postgres 사용 · db_backend=postgres)", not db_path.exists())
        else:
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
        pg_drop_schemas()
        try:
            oauth_srv.shutdown()
            oauth_srv.server_close()
        except Exception:
            pass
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
