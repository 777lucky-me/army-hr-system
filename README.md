# 🎖️ 대한민국 육군 인사행정체계 (ROKA HR v2)

> **제3보병사단 군사경찰단(3사단 군경)** 공식 편제 기반 육군 통합 인사행정 포털 — 독립 웹 풀소스
>
> Python **FastAPI** + **SQLite / PostgreSQL(Neon)** + **Jinja2** · 외부 CDN 0 · 모션/사운드 내장 · 5단계 RBAC 서버단 강제 검증

> ⚠️ 이 사이트는 Roblox 커뮤니티 군사 RP를 위한 **비공식 인사행정 도구**이며, 실제 대한민국 국방부·육군과 무관합니다.

---

## ✨ 핵심 구성 (v1 → v2 업그레이드)

| 구분 | 내용 |
|---|---|
| **브랜딩** | `국제평화지원단(IPSG)` → **대한민국 육군 인사행정체계** |
| **대표 편제** | 육군본부 → 제3보병사단 → **제3보병사단 군사경찰단(3사단 군경)** → 본부 · 인사과 · 특수임무대 · 제1대대 · 제2대대 → 중대 → 소대 (총 21개 부대) |
| **계급** | 대한민국 육군 **공식 19단계** — 이병·일병·상병·병장 / 하사·중사·상사·원사 / 준위 / 소위·중위·대위 / 소령·중령·대령 / 준장·소장·중장·대장 (계급장 SVG 뱃지) |
| **보직** | 육군 **공식 보직 30종** — 사단장·부사단장·참모장·주임원사·군사경찰단장·부단장·대대장·부대대장·대대 주임원사·중대장·부중대장·행보관·인사과장·인사담당관·교관·수사관·작전장교·특수임무대장·특수임무요원·군사경찰·일반병·군수·육군 주임원사·참모차장·참모총장·국방부 차관·국방부 장관·국무총리·국군통수권자·무직책 (소대 단계 없음) |
| **인원** | 초기 시드 = **총관리자 玄雪(중령 · 군사경찰단장) 1명뿐** — 나머지는 **자체 회원가입(/register)** → 전입 승인으로 편입 (처음부터 다 있지 않음) |
| **가입·로그인** | **자체 회원가입**(`/register` · `POST /api/auth/register`: 아이디·표시 이름·비밀번호·희망 부대 → **이병·member 계정 + 전입 신청 자동 등록**, 비밀번호 PBKDF2-HMAC-SHA256 해시) + **자체 로그인**(`POST /api/auth/login`) + **Discord OAuth2** 병행 (+ `DEMO_MODE=false` 기본(운영) · `DEMO_MODE=true` 시에만 개발용 초기 시드 총관리자 1버튼) |
| **권한** | **5단계 RBAC**: `member` · `hr` · `company_cmd` · `battalion_cmd` · `admin` — **모든 API에서 서버단 강제 검증** |
| **전입 워크플로우** | `POST /api/hq/enlistments` (단원 신청) → `POST /api/hq/enlistments/{id}/approve\|reject` (**소속 본부 승인권자**: 중대=해당 중대본부, 대대=해당 대대본부, 사단·군사경찰단 직할=단장·사단장급, 군수부대·육군본부·최고지휘부=총괄) → 승인 시 해당 부대·보직·계급으로 **명부 자동 편입 + 감사 로그** |
| **모션·사운드** | 승인 도장(스탬프) 쾅 오버레이 · 반려 쉐이크 · 카드 스태거 · 숫자 카운트업 · 결산 타이머 펄스 · 토스트 · Web Audio 효과음 + 상단 음소거 토글 |
| **규칙** | 포인트 **일일 지급 한도 없음**(1회 100,000P 안전 상한) 서버 검증 · 진급 **기간당 2단계** 제한 · 행정결산 목 22:00(1차) / 일 22:00(2차) KST |

---

## 🚀 5분 배포 가이드

### 1) 로컬 실행 (체험 · DEMO)

```bash
cd army-hr-v2
python3 -m venv .venv && source .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -r requirements.txt

cp .env.example .env
# 로컬 체험: .env 에 ADMIN_PASSWORD=원하는비밀번호 를 넣고 ggcro101 로 로그인하거나,
# 개발용 데모 버튼이 필요하면 DEMO_MODE=true 로 두십시오 (운영 기본 false).

python3 -m uvicorn app.main:app --host 0.0.0.0 --port 8000
```

→ http://localhost:8000/login
- **회원가입**으로 계정을 만들면 이병·단원(member) 권한과 전입 신청이 자동 등록됩니다.
- **DEMO 총관리자(玄雪)** 버튼으로 바로 들어가 [역할·권한]에서 가입 계정에 인사과(hr)·중대장(company_cmd)·대대장(battalion_cmd) 권한을 부여하고 [전입]에서 승인하면 명부에 정식 편입됩니다.

### 2) Discord OAuth2 앱 만들기 (5분)

1. https://discord.com/developers/applications → **New Application**
2. **General Information → Application ID** = `DISCORD_CLIENT_ID`
3. **OAuth2 → Client Secret → Reset Secret** = `DISCORD_CLIENT_SECRET`
4. **OAuth2 → Redirects** 에 아래 주소를 **정확히** 등록
   - 로컬: `http://localhost:8000/auth/discord/callback`
   - 운영: `https://내도메인/auth/discord/callback`
5. OAuth2 URL Generator → Scopes **`identify`**, **`guilds.members.read`**
6. 디스코드 서버 **설정 → 연동(Integrations)** 에서 해당 앱을 서버에 연결(권한 `guilds.members.read`가 필요합니다)

### 3) `.env` 채우기 — 필수 5개 + 역할 매핑 4개

```dotenv
# [필수 1] Discord OAuth2
DISCORD_CLIENT_ID=
DISCORD_CLIENT_SECRET=
DISCORD_REDIRECT_URI=https://내도메인/auth/discord/callback

# [필수 2] 운영 디스코드 서버 ID (길드 멤버십 확인)
DISCORD_GUILD_ID=

# [필수 3] 총관리자(항상 admin) 디스코드 사용자 ID
DISCORD_OWNER_ID=

# [필수 4] 세션 서명 비밀키 (32자 이상 랜덤)
SESSION_SECRET=          # python3 -c "import secrets; print(secrets.token_urlsafe(48))"

# [필수 5] DEMO_MODE — 기본 false (운영에서는 그대로 false)
DEMO_MODE=false

# ── 총관리자 전용 로컬 계정 (玄雪 · j.fxz · ggcro101) ──
# ADMIN_PASSWORD 는 Render → Environment 에서만 입력 (저장소·render.yaml 에 평문 금지)
ADMIN_LOGIN_ID=ggcro101
ADMIN_PASSWORD=여기에_운영_비밀번호
# (선택) ADMIN_PASSWORD_HASH=pbkdf2_sha256$iterations$salt$hash

# [역할 매핑] 5단계 RBAC ↔ 디스코드 길드 역할 ID (쉼표로 구분)
DISCORD_ADMIN_ROLE_IDS=          # 총관리자 / 사단장 (admin)
DISCORD_BATTALION_CMD_ROLE_IDS=  # 대대장 (battalion_cmd)
DISCORD_COMPANY_CMD_ROLE_IDS=    # 중대장 (company_cmd)
DISCORD_HR_ROLE_IDS=             # 인사과 (hr)
```

> 디스코드 역할 ID는 **서버 설정 → 역할 → 우클릭 "역할 ID 복사"** (개발자 모드 ON).
> 여러 역할을 가진 구성원은 **admin > battalion_cmd > company_cmd > hr > member** 우선순위로 판정됩니다.
> 역할 ID는 로그인 후 **[인사행정 → 역할·권한]** 화면(총관리자)에서도 저장·수정할 수 있으며, `.env` 값과 **합집합**으로 적용됩니다.

### 4) 배포 (택 1)

| 호스팅 | 방법 |
|---|---|
| **Render** | 저장소에 `render.yaml` 포함 → New → Blueprint → Environment 값 입력 (필수 5 + 역할 4 + `DATABASE_URL`) · 영구 저장은 아래 **Neon Postgres** 권장(무료 플랜은 슬립 시 SQLite 초기화) |
| **Railway / Fly.io** | `Procfile` 그대로 인식 (`uvicorn app.main:app --host 0.0.0.0 --port $PORT`) · Volume 마운트 후 `DB_PATH=/data/army_hr.db` (또는 `DATABASE_URL` 로 Neon) |
| **VPS (Ubuntu)** | 아래 예시 |

```bash
# VPS 예시
git clone <repo> /opt/army-hr && cd /opt/army-hr
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
cp .env.example .env && nano .env          # 필수값·역할 ID 입력

# systemd
sudo tee /etc/systemd/system/army-hr.service >/dev/null <<'EOF'
[Unit]
Description=ROKA HR v2
After=network.target
[Service]
WorkingDirectory=/opt/army-hr
EnvironmentFile=/opt/army-hr/.env
ExecStart=/opt/army-hr/.venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8000
Restart=always
[Install]
WantedBy=multi-user.target
EOF
sudo systemctl enable --now army-hr

# nginx 역프록시 (HTTPS는 certbot)
# proxy_pass http://127.0.0.1:8000;
```

> HTTPS 도메인을 쓰면 `COOKIE_SECURE` 가 자동으로 `true` 가 됩니다. 첫 로그인 후 `/healthz` 로 상태 확인 (`"db_backend": "sqlite"|"postgres"`, `"db_ok": true|false`).

### 5) Neon Postgres 영구 저장 (`DATABASE_URL`) — Render 무료 플랜 슬립 대비

Render 무료 인스턴스는 15분 idle 후 슬립(spin-down)되며 로컬 디스크의 SQLite 파일(`DB_PATH`)이 초기화됩니다.
`DATABASE_URL` 환경변수를 설정하면 데이터를 **Neon Postgres**에 영구 저장합니다. **비워 두면 기존처럼 SQLite를 씁니다.**

1. https://neon.tech → 프로젝트 생성 → **Connection string** 복사
   - 예: `postgresql://<user>:<password>@<host>/<db>?sslmode=require`
   - Render에서는 **pooler 호스트**(`ep-...-pooler.<region>.aws.neon.tech`) 사용을 권장합니다(서버리스 다중 연결 대비).
   - Neon이 준 쿼리 파라미터(`sslmode`·`channel_binding` 등)는 **변환·제거하지 말고 그대로** 넣으세요(psycopg2/libpq가 그대로 사용).
2. Render → 서비스 → **Environment** → `DATABASE_URL` 값에 연결 문자열 입력 (`render.yaml` 에 `sync: false` 로 등록되어 있어 평문·실제 URL은 저장소에 두지 않습니다).
3. 저장 → 재배포. 첫 기동 시 `init_db()` 가 테이블·시드를 자동 생성합니다(여러 번 호출해도 안전).
4. 확인: `GET /healthz` → `"db_backend": "postgres"`, `"db_ok": true`.
5. 로컬 개발: `.env` 에 `DATABASE_URL=` (비움) → SQLite, 또는 Neon 연결 문자열 지정 → Postgres.

> ⚠️ `DATABASE_URL` 실제 값은 `render.yaml`·`.env.example`·저장소·압축 파일 어디에도 적지 마세요.
> `requirements.txt` 에 `psycopg2-binary` 가 포함되어 있습니다. 연결은 요청마다 connect/close(풀링 없음)이며 연결 타임아웃 20초로 Neon 콜드 스타트에 여유를 둡니다.
> 앱 코드는 sqlite3 스타일 그대로 작성되어 있고, Postgres 모드에서는 `app/pg_compat.py` 가 `?`→`%s`, `INSERT OR IGNORE`→`ON CONFLICT DO NOTHING`, `LIKE`→`ILIKE`, `lastrowid`→`RETURNING id`, `SCHEMA` 의 `SERIAL`·FK 순서를 자동 변환합니다.

---

## 🛡️ 5단계 RBAC 권한 매트릭스 (서버 강제 검증)

| 세부 권한 | `member` 단원 | `hr` 인사과 | `company_cmd` 중대장 | `battalion_cmd` 대대장 | `admin` 총관리자 |
|---|:-:|:-:|:-:|:-:|:-:|
| `enlistment.apply` 전입 신청 | ● | ● | ● | ● | ● |
| `enlistment.review` 전입 승인/반려 | | | ● | ● | ● |
| `leave.apply` 휴가·전출 신청 | ● | ● | ● | ● | ● |
| `leave.view` 휴가·전출 조회 | | | ● | ● | ● |
| `leave.approve` 휴가 승인/반려 | | | ● | ● | ● |
| `transfer.approve` **전출** 승인/반려 | | | | ● | ● |
| `promotion.apply` 진급 신청 | ● | ● | ● | ● | ● |
| `promotion.review` 진급 **검토/추천** | | ● | | | ● |
| `promotion.approve` 진급 **최종 승인/반려** | | | | ● | ● |
| `roster.view` 인원 명부 조회 | | ● | ● | ● | ● |
| `member.edit` 인원 명부 수정 | | ● | | | ● |
| `member.position.edit` 보직·부대 변경 | | | ● (중대·소대 범위) | ● (사단·단 제외) | ● |
| `points.view` 포인트 내역 | | ● | ● (소속 부대 트리) | ● (소속 부대 트리) | ● |
| `points.grant` **포인트 지급/차감 (일일 한도 없음)** | | ● | ● (소속 부대 트리) | ● (소속 부대 트리) | ● |
| `recommendation.create` 상벌 추천 | | | ● | ● | ● |
| `recommendation.view` 상벌 추천 조회 | | | ● | ● | ● |
| `recommendation.review` 상벌 심의 | | | | ● | ● |
| `ban.manage` 제명(블랙리스트) 등록/해제 | | | | ● | ● |
| `notice.write` 공지 작성(중대 공지는 초안) | | | ● | ● | ● |
| `notice.manage` 공지 게시/삭제 | | | | ● | ● |
| `role.manage` 역할/권한 매핑 | | | | | ● |
| `audit.view` 감사 로그 | | | | | ● |
| `loginlog.view` 접속 기록 | | | | | ● |
| `users.view` 사용자 권한 관리 | | | | | ● |
| `settlement.view_all` 전체 결산 현황 | | ● | ● | ● | ● |

- 권한 없는 요청은 **`403 PERMISSION_DENIED`** (＋ `required_permission`, `required_tiers`) 로 거부됩니다.
- **포인트 지급·조회 스코프 (소속 본부)** — `admin`·`hr` 는 전체 인원, `company_cmd`·`battalion_cmd` 는 **본인 소속 부대 트리(본인 부대 + 하위 부대) 인원만** 지급·차감·조회할 수 있습니다. 범위 밖 인원을 지정하면 **`403 POINT_SCOPE_MISMATCH`**. 소속 부대가 지휘부(사단 본부·군사경찰단 본부·군수부대 본부)인 대대장 이상은 상위 편성 전체(예: 군사경찰단장 → 군사경찰단 전체)가 스코프입니다. 포인트 탭 드롭다운도 같은 스코프로 필터되며, `/api/hq/members` 의 `points` 필드도 스코프 안 인원에게만 노출됩니다. 소속 부대가 없는 경우에도 500 없이 차단됩니다.
- **전 직책(30종) 실효 티어 자동 매핑** — DB `users.tier` 가 낮아도(예: `member`) 명부 보직에 따라 `effective_tier = max(DB tier, POSITION_MIN_TIER[보직])` 로 자동 부여됩니다 (보직이 바뀌면 자동 해제 · DB `users.tier` 컬럼은 변경하지 않음):
  - `admin`: `군수` · `육군 주임원사`(육군본부 · scope `hq`, 군수와 동일한 총괄 15탭·25권한) · 최고지휘부 6종(`참모차장`·`참모총장`·`국방부 차관`·`국방부 장관`·`국무총리`·`국군통수권자`)
  - `battalion_cmd`: `사단장`·`부사단장`·`참모장`·`주임원사`·`군사경찰단장`·`부단장`·`특수임무대장`·`대대장`·`부대대장`·`대대 주임원사`
  - `company_cmd`: `중대장`·`부중대장`·`행보관`
  - `hr`: `인사과장`·`인사담당관`
  - `member`: `교관`·`수사관`·`특수임무요원`·`군사경찰`·`일반병`·`작전장교`·`무직책`
- **4단 표시 체계**: `보직`(최상위 부대: 육군본부·제3보병사단·군사경찰단·군수부대) · `소속`(제1대대·1중대·인사과·특수임무대·본부) · `직책`(대대장·중대장·행보관·인사과장·군수·일반병·무직책 등) · `계급`(이병~대장). 표시 라벨 `effective_tier_label` 은 보직으로 티어가 승격되면 직책명(예: `대대장`, `인사과장`)을 그대로 표시합니다.
- **보직 변경 범위**:
  - `company_cmd` → 현재 중대·소대 소속 인원에게 **중대/소대급 보직**(중대장·부중대장·행보관·소대장·분대장·군사경찰·일반병)만, 부대도 **중대/소대**만.
  - `battalion_cmd` → **사단·군사경찰단 보직 제외** 전체 (중대장 임명 포함).
  - `admin` → 전체.
- **진급 흐름**: `단원 신청` → `인사과(hr) 검토·추천` → `대대장(battalion_cmd) 최종 승인/반려` (대대장은 추천 없이도 바로 승인 가능)
- **휴가/전출**: 단원 신청 → **휴가는 중대장 이상**, **전출은 대대장 이상** 승인/반려
- **휴가 해제(복귀 처리)**: 승인된 휴가는 `leave.approve` 권한자 또는 **본인**이 해제 가능(`POST /api/hq/leaves/{id}/release`). `leaves.status` → `released`(라벨 `복귀(해제)`), 휴가 중(`vacation`)이던 `members.status` → `active`(재적) 복구, 감사 로그 `leave.release` 에 `mode`(`approver` / `self_early_return`) 구분 기록, 본인에게 DM 발송. 전출(`전출`)은 해제 대상이 아님(`400 NOT_LEAVE`)

---

## 🔌 API 요약

### 공개 (`/api/public/*`, 로그인 불필요)
| 메서드 | 경로 | 설명 |
|---|---|---|
| GET | `/api/public/overview` | 브랜드·통계(19계급·30보직·24부대·초기 시드 1명)·지휘부 현황·결산 일정 |
| GET | `/api/public/meta` | 계급 19 · 보직 30 · 편제 · 5단계 권한 매트릭스 일괄 |
| GET | `/api/public/ranks` · `/positions` | 19계급 사다리 / 30보직 + 보유자 |
| GET | `/api/public/units` · `/units/{slug}` | 편제 트리 / 부대 상세 |
| GET | `/api/public/org` | 조직도 트리 + 지휘부 보직 |
| GET | `/api/public/news` · `/news/{id}` | 공개 공지(제목 검색 2글자 이상) |
| GET | `/api/public/lookup?q=` | 공개 조회 (계급·보직·소속·제명 여부) |
| GET | `/api/public/bans` | 공개 제명 현황 |

### 인증 (`/auth/*`, `/api/consent`)
`POST /api/auth/register` (자체 회원가입 — 이병·member + 전입 자동 등록) · `POST /api/auth/login` (아이디·비밀번호) · `GET /auth/discord` → `GET /auth/discord/callback` (Discord OAuth2) · `POST /api/auth/change-password` (본인 비밀번호 변경: 현재 비밀번호 + 새 비밀번호 6자+) · `POST /auth/demo` · `POST /api/auth/demo` (DEMO_MODE=true 일 때만 · 기본 403) · `POST /auth/logout` · `GET /auth/me` · `POST /api/consent`

### 인사행정 (`/api/hq/*`, 세션 로그인 + 권한 검증)
| 메서드 | 경로 | 필요 권한 | 설명 |
|---|---|---|---|
| GET | `/api/hq/summary` | 로그인 | 대시보드 통계 · 결산 · 최근 감사 |
| GET | `/api/hq/me` | 로그인 | 본인 명부 정보 · 포인트 · 진급/휴가/전입 기록 |
| GET | `/api/hq/permissions` | 로그인 | 권한 매트릭스 |
| GET | `/api/hq/settlement/current` | 로그인 | 이번 주 결산 현황 (전체 표는 `settlement.view_all`) |
| GET | `/api/hq/members` · `/members/{id}` | `roster.view` | 인원 명부 / 상세 |
| PATCH | `/api/hq/members/{id}` | `member.edit` | 명부 수정 (표시명·태그·핸들·인증·전입일·메모·계급) |
| PATCH | `/api/hq/members/{id}/assignment` | `member.position.edit` | 보직·소속 부대 변경 (범위 제한) |
| GET / POST | `/api/hq/points` | `points.view` / `points.grant` | 포인트 내역 / 지급·차감 (**일일 한도 없음** · 1회 100,000P 안전 상한) |
| GET | `/api/hq/promotions` | 로그인 | 진급 목록 (단원은 본인 것만) |
| POST | `/api/hq/promotions` | `promotion.apply` | 진급 신청 (단원은 본인만, 19계급·2단계 제한) |
| POST | `/api/hq/promotions/{id}/recommend` | `promotion.review` | 인사과 검토·추천 |
| POST | `/api/hq/promotions/{id}/approve` · `/reject` | `promotion.approve` | 대대장 최종 승인/반려 |
| GET / POST | `/api/hq/enlistments` | 로그인 / `enlistment.apply` | 전입 신청 목록 / 신청 |
| POST | `/api/hq/enlistments/{id}/approve` · `/reject` | `enlistment.review` | 전입 승인/반려 — 소속 본부별 승인 권한 검사(403 `APPROVER_SCOPE_MISMATCH`) (**승인 시 명부 자동 편입 + 감사 로그**) |
| GET / POST | `/api/hq/leaves` | 로그인 / `leave.apply` | 휴가·전출 목록(`status` 필터 · `released` 지원) / 신청 |
| POST | `/api/hq/leaves/{id}/approve` · `/reject` | `leave.approve` (+ 전출은 `transfer.approve`) | 휴가/전출 승인·반려 |
| POST | `/api/hq/leaves/{id}/release` | `leave.approve` 또는 본인 | 승인된 휴가 해제(복귀 처리) — 본인은 조기 복귀만 |
| GET / POST | `/api/hq/recommendations` | `recommendation.view` / `.create` | 상벌 추천 |
| POST | `/api/hq/recommendations/{id}/approve` · `/reject` | `recommendation.review` | 상벌 심의 |
| GET / POST | `/api/hq/bans` · `/{id}/release` | `ban.manage` | 제명 등록/해제 |
| GET / POST | `/api/hq/notices` | `notice.write` | 공지 목록/작성 (중대장은 초안) |
| PATCH / DELETE | `/api/hq/notices/{id}` | `notice.manage` | 공지 게시/삭제 |
| GET / PUT | `/api/hq/role_mappings` | `role.manage` | 디스코드 역할 ID ↔ 티어 매핑 |
| GET | `/api/hq/users` · PATCH `/users/{id}/tier` | `users.view` / `role.manage` | 사용자 목록 / 티어 변경 |
| GET | `/api/hq/audit_logs` · `/login_logs` | `audit.view` / `loginlog.view` | 감사 로그 / 접속 기록 |

---

## 🎬 모션 · 사운드 (`static/js/fx.js` + `static/css/style.css`)

- **승인 도장(스탬프)**: 전입·휴가·진급·추천·상벌·제명·해제 승인 시 화면 중앙에 붉은 결재 도장이 **쾅** 찍히는 오버레이 (`Fx.stamp(title, sub)`)
- **반려**: 도장 반려 + 흔들림(`Fx.shake` / `.fx-shake`) + 저음 경고음
- **카드 스태거 등장** (`Fx.stagger`), **페이지 진입 페이드** (`Fx.pageIn`), **숫자 카운트업** (`Fx.countUp`), **결산 타이머 펄스**(1시간 미만 시 `is-urgent`), **토스트 슬라이드**
- **Web Audio 효과음**: 클릭 · 로그인 · 포인트 챠링 · 도장 쾅+팡파레 · 반려 · 권한 거부 · 오류
  - `AudioContext` 가드: `window.AudioContext || window.webkitAudioContext` + 전부 `try/catch` → 미지원·차단 브라우저에서도 예외 0
  - 상단 **🔊/🔇 음소거 토글** → `localStorage['army-hr-sfx']` 저장
  - `prefers-reduced-motion` 존중 · 외부 CDN/네트워크 호출 0

---

## 🧪 테스트

```bash
python3 tests/smoke_test.py
```

임시 SQLite DB로 uvicorn을 로컬 기동하여 **439개 항목**을 검증하고 종료 시 서버 프로세스·임시 DB를 정리합니다.

**Postgres(Neon) 모드 검증** — 같은 테스트가 `DATABASE_URL` 설정 시 Postgres로도 동작합니다(격리 스키마를 새로 만들어 테스트 후 정리 — 실제 스키마·데이터는 건드리지 않음):

```bash
DATABASE_URL="postgresql://<user>:<password>@<host>/<db>?sslmode=require" python3 tests/smoke_test.py
```

- Postgres 모드에서는 기존 439개 + **19개(재시작 지속성·`/api/public/overview` 반영·`/healthz db_backend`)** = **458개**를 검증합니다.
- 서버를 종료·재기동(새 연결)한 뒤에도 회원가입·전입 승인·포인트·진급 승인·휴가·전출·상벌·제명·티어 변경 데이터가 유지되는지, 새 INSERT의 id 시퀀스가 연속인지 확인합니다.

- 공개 페이지·공개 API (브랜딩, 19계급, 24보직, 3사단 군경 편제, 초기 시드 1명, 룩업, 제명)
- **자체 회원가입**(5계정 생성 · 비밀번호 PBKDF2 해시 저장 확인 · 이병·member · 전입 자동 등록) + **자체 로그인** + DEMO 총관리자 + 약관 동의 + 세션 쿠키 + CSRF Origin
- 총관리자 티어 부여(hr1→hr, cc1→company_cmd, bc1→battalion_cmd) → 전입 승인으로 정식 편입
- **5단계 RBAC**: `member`/`hr`/`company_cmd`/`battalion_cmd`/`admin`별 허용·403 검증 (예: `hr` 포인트 OK / 전입승인 403, `company_cmd` 전입승인 OK / 진급 최종승인 403, `battalion_cmd` 진급·전출·제명 OK / 전입승인·포인트 200·범위 밖 403) · 소속 본부 포인트 스코프 매트릭스(중대장=소속 중대 200·타 부대 403, 대대장=소속 대대/산하 중대 200·타 대대/군본부/군수부대 403, 군사경찰단장·사단장=상위 편성 전체, hr·admin=전체)
- 전입 신청 → 중대장 승인 → 명부 자동 편입 + 감사 로그
- 포인트 일일 지급 한도 없음 (150 → +60 200 → +500 200 → +40 200 → -30 차감 · 1회 100,001P 400 안전 상한)
- 진급 19계급 사다리 · 2단계 점프 · 3단계 400 · 기간당 2단계 409 · 인사과 추천 → 대대장 최종 승인
- 휴가(중대장)·전출(대대장) · 상벌 추천/심의 · 제명 · 공지 · 역할/권한 매핑 · 감사/접속 로그
- fx.js AudioContext 가드·음소거 토글·스탬프/쉐이크/카운트업 키프레임, 외부 CDN 0, 미치환 Jinja 0

---

## 📁 폴더 구조

```
army-hr-v2/
├─ app/
│  ├─ main.py            # FastAPI 진입점 (세션 쿠키 army_hr_session · CSRF Origin 가드)
│  ├─ config.py          # .env 로더 · 4개 DISCORD_*_ROLE_IDS · DATABASE_URL(db_backend)
│  ├─ seed_data.py       # 대한민국 육군 편제 21 · 보직 24 · 19계급 · 초기 시드 1명(玄雪) · 공지
│  ├─ rules.py           # 19계급 사다리 · 5단계 RBAC 매트릭스 · 포인트(일일 한도 없음) · 2단계 · 결산
│  ├─ db.py              # DB 연결(SQLite/Postgres 분기) + 스키마 + 시드 + 역할 매핑 동기화
│  ├─ pg_compat.py       # Postgres(Neon) psycopg2 → sqlite3 스타일 호환 래퍼 (?→%s · RETURNING id · ILIKE · SERIAL 스키마 변환)
│  ├─ auth.py            # Discord OAuth2 · PBKDF2 해시 · 티어 판정 · require_perm · DEMO 총관리자
│  ├─ repo.py            # 직렬화 · 조직도 · 보직 현황 · 로그
│  ├─ routes_public.py   # /api/public/*
│  ├─ routes_auth.py     # /auth/* · /api/consent
│  ├─ routes_hq.py       # /api/hq/* (RBAC)
│  ├─ routes_pages.py    # HTML 화면 라우트 · /healthz (db_backend · db_ok)
├─ templates/            # base · index · news · guide · org · unit · lookup · login · register · consent · terms · hq
├─ static/
│  ├─ css/style.css      # 라이트/다크 · 반응형 · 모션(@keyframes) · 계급장/보직/티어 뱃지
│  ├─ js/fx.js           # 사운드(Web Audio) + 모션 엔진
│  ├─ js/common.js       # 테마 · API 래퍼 · 계급장 SVG 뱃지 · 카운트다운
│  ├─ js/hq.js           # 인사행정 대시보드 (14개 탭 · 5단계 권한 UI)
│  └─ js/{home,login,register,org,unit,lookup,news,news_detail,guide,consent}.js
├─ tests/smoke_test.py   # 실제 서버 기동 E2E 스모크 테스트
├─ .env.example · render.yaml · Procfile · requirements.txt · .gitignore
└─ README.md
```

## 🗄️ DB 테이블

`units` · `positions` · `members` · `notices` · `points_ledger` · `promotions` · `leaves` · **`enlistments`** · **`recommendations`** · `bans` · `audit_logs` · `users` · `login_logs` · **`role_mappings`** · `meta`

- 저장소: `DATABASE_URL` 이 있으면 **PostgreSQL(Neon)**, 없으면 **SQLite(`DB_PATH`)** — 테이블 구조·동작 동일
- Postgres 모드에서 `AUTOINCREMENT` 테이블은 `SERIAL PRIMARY KEY` 로 생성되며, 시드 후 시퀀스를 `MAX(id)+1` 로 동기화합니다.

## 🤖 디스코드 봇 개인 DM 알림 (varok.io 스타일 임베드)

`DISCORD_BOT_TOKEN` 을 설정하면 모든 주요 인사 이벤트가 **대상자 본인에게 디스코드 봇 개인 DM**으로 발송됩니다.
(백그라운드 데몬 스레드 발송 — 본 API 응답 지연 없음. 토큰 미설정·`local:*` 계정·`discord_id` 미연결·DM 차단(403)·네트워크 오류는 모두 조용히 스킵)

| 이벤트 | 헤더 | 타이틀 | 색상 |
|---|---|---|---|
| 포인트 지급 / 차감 | 💰 포인트 지급 / 📉 포인트 차감 | `+6P` / `-10P` | 초록 `#22735C` / 빨강 `#B1412A` |
| 전입 승인 / 반려 | 📋 전입 심사 | `승인` / `반려` | 초록 / 빨강 |
| 휴가·전출 승인 / 반려 / 해제(복귀) | 🪖 휴가 / 🪖 전출 | `승인` / `반려` / `휴가 해제`(본인 조기 복귀는 `조기 복귀`) | 초록 / 빨강 / 초록 |
| 진급 추천 / 최종 승인 / 반려 | 🎖️ 진급 | `추천` / `{계급} 진급` / `반려` | 황토 `#85580A` / 초록 / 빨강 |
| 보직·부대 변경 | 🔀 보직 변경 | `{보직명}` | 슬레이트 `#1F4D6A` |
| 상벌 추천 / 승인 / 반려 | 🏅 상벌 | `표창 추천` / `표창 승인` / `징계 반려` | 황토 / 초록 / 빨강 |
| 제명 등록 / 해제 | 🚫 제명 | `제명 등록` / `제명 해제` | 빨강 / 초록 |
| 사용자 권한(티어) 변경 | 🔑 권한 변경 | `{새 권한} 부여` (예: `인사과 부여`) | 초록 |

임베드 구조: **author** 작은 구분 라벨 → **title** 핵심 결과 → **description** `소속 부대명(예: 제3보병사단 군사경찰단)` / 사유 1줄 / 구분선 / `{처리자 표시명} {처리자 계급} {동작} · 오늘 HH:MM · [내 포인트]({SITE_URL}/hq)`

- 환경변수: `DISCORD_BOT_TOKEN`(Render `sync:false` — 평문 금지), `SITE_URL`(기본 `https://army-hr-web.onrender.com`)
- 상태 확인: `GET /healthz` → `"bot_notify_ready": true|false`
- 봇 요구사항: 같은 디스코드 서버에 봇이 있고, 사용자가 봇의 DM을 받도록 열어 두어야 함
- 테스트·모킹: `DISCORD_DM_MOCK_FILE=<path>`(JSONL 기록) · `DISCORD_API_BASE=<url>` · `discord_dm.set_dispatcher(fn)` / `dispatch_fn=`

## ⚠️ 운영 체크리스트

- [ ] `DEMO_MODE=false` (기본값 — 데모 버튼·`/auth/demo`·`/api/auth/demo` 차단)
- [ ] `ADMIN_PASSWORD` 입력 (총관리자 玄雪 · ggcro101 로그인 — 미설정 시 계정 잠김)
- [ ] `SESSION_SECRET` 32자 이상 랜덤
- [ ] `DISCORD_BOT_TOKEN` 입력 (Render Environment, `sync:false`) · `SITE_URL` 확인 — `/healthz` 의 `bot_notify_ready` 확인
- [ ] `DISCORD_OWNER_ID` 본인 디스코드 ID
- [ ] Discord Developer Portal Redirect URL에 운영 도메인 등록
- [ ] `DISCORD_ADMIN_ROLE_IDS` · `DISCORD_BATTALION_CMD_ROLE_IDS` · `DISCORD_COMPANY_CMD_ROLE_IDS` · `DISCORD_HR_ROLE_IDS` 입력 (또는 [역할·권한] 화면에서 저장)
- [ ] `DATABASE_URL` 입력 (Neon 연결 문자열 — Render Environment, `sync:false`; 비우면 SQLite) → `/healthz` 의 `db_backend`·`db_ok` 확인
- [ ] `.env` 는 절대 커밋·압축 배포 금지 (실제 DB 연결 문자열·비밀번호 포함)
- [ ] 봇/앱을 서버에 연동해 `guilds.members.read`로 역할 확인
- [ ] SQLite 사용 시 DB 파일(`DB_PATH`) 백업 및 영속 디스크 마운트
