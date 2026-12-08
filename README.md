# S.LSI 예산관리 플랫폼 · 백엔드

FastAPI 기반 API 서버. 해외연구소 편성 1개 계정 + 전사 공통 환율·경영계획 버전이 실제로 DB와
연결돼 있고, 나머지 18개 비용계정은 테이블만 설계해둔 "준비 중" 상태. 프론트가 뭘 실제로 부르는지는
[CONNECTIONS.md](./CONNECTIONS.md), 엔드포인트별 설계 이유는 [API.md](./API.md) 참고.

## 로컬 실행

```bash
uv sync                  # 의존성 설치
cp .env.example .env     # 환경변수 (DB 없이도 기본값으로 기동은 됨)
uv run alembic upgrade head   # 빈 DB에 스키마 전체를 만든다 (아래 참고)
uv run python -m app.db.seed  # 19개 계정 · 해외연구소 기준정보 · 공통코드 등 초기 데이터
uv run uvicorn app.main:app --reload
```

- http://localhost:8000/docs — Swagger UI (API 문서, 바로 테스트 가능)
- http://localhost:8000/api/v1/health — 헬스체크

## DB 마이그레이션 (Alembic)

실제 DB(Postgres)가 떠있어야 동작합니다 (`docker compose up db` 또는 로컬 Postgres).

스키마의 원본은 `alembic/versions/`다.

- `0001_baseline.py` + `0001_baseline.sql` — 기준 스키마 전체(테이블 · 제약 · 인덱스 · 코멘트 · 뷰 3개
  `v_*_final` · 트리거 함수 `ensure_origin_scenario`). `.sql`은 `pg_dump --schema-only` 결과에서 SET · 소유자
  줄을 뺀 것이다.
- `0002_sync_comments.py` + `.sql` — 테이블 · 컬럼 코멘트를 모델(`comment=`)의 글자와 같게 맞춘다.
- 그 뒤 변경은 `0003_…`부터 하나씩 쌓는다. downgrade는 `raise NotImplementedError("… slsi.dump로 복원")`.

새 DB 만들기:

```bash
createdb -h localhost -U postgres -O slsi slsi   # 빈 DB (slsi 계정에는 CREATEDB 권한이 없다)
uv run alembic upgrade head                  # 0001 → … → 최신(head)
uv run python -m app.db.seed                 # 초기 데이터
uv run alembic check                         # 모델과 DB가 같으면 "No new upgrade operations detected."
```

새 마이그레이션:

```bash
uv run alembic revision -m "메시지"   # 보통 수동으로 작성(autogenerate보다 직접 작성하는 쪽을 택함)
uv run alembic upgrade head
```

## 시드 데이터 (`app/db/seed.py`)

스키마가 아니라 데이터(행)만 채우는 스크립트라 Alembic과 분리했다. 19개 비용계정 레지스트리, 해외연구소
13개 파트, 공통코드(계정 상태 · 버전 상태 · 해외연구소 비용항목 · 시트 종류 · 환산 환율 기준 등)를 심는다. 재실행해도 안전(이미 있으면 건너뜀).

```bash
uv run python -m app.db.seed
```

해외연구소 편성의 "증감사유 · 외주용역" 시트는 화면 확인용 예시 데이터를 따로 만든다 — 비용 시트
(`cost_entries`)의 금액에서 사유 문장과 외주용역 상세(업체·과제별 월 금액)를 만들어 채우므로,
비용 데이터가 먼저 들어 있어야 한다. 재실행하면 같은 값으로 다시 채운다(결정적).

```bash
uv run python -m app.db.seed_overseas_sheets
```

## 버전 값 체계 (주의)

같은 "버전"인데 테이블마다 값이 다르다 — 섞어 쓰면 조회가 비게 된다.

- `cost_entries` · `extra_cols`: `forecast`(속보) | `actual`(실적) + `yyyymm`(편성 기준 연월, `202609` 같은 6자리 정수)
- 같은 회차 안의 시나리오: `cost_scenarios` 한 줄 = 시나리오 하나(`ORG` 원본 | `SV01` · `SV02` …, 이름, 최종 `is_final` — 달마다 하나).
  `cost_entries` · `cost_adjustments` · `overseas_reason_rows` · `overseas_vendor_rows`가 (계정 · 연월 · 속보/실적 · `scenario_code`)로
  그 줄을 가리킨다(FK). 자세한 규칙은 API.md의 "시나리오 — cost_scenarios" 절
- `cost_adjustments` · `overseas_reason_rows` · `overseas_vendor_rows` · `overseas_cost_headers` · `fx_applied_rates` ·
  `variance_reasons` · `variance_drivers`도 같은 `version_type` + `yyyymm`
- `versions`: `yyyymm` + `version_type`(forecast | actual) — 속보 · 실적 버전 한 줄
- 경영계획: `management_plan_versions`의 `year` + `version_code`(차수 `P00` · `P01` …). 속보 · 실적 화면 API에서
  경영계획 차수를 넘기는 파라미터는 `plan_version_code`다 — 속보 · 실적 화면에서는 '경영계획 대비'에 쓸 차수,
  경영계획 화면(`version_type=plan`)에서는 지금 보는 차수
- 증감사유(`variance_reasons`) · 외주용역(`overseas_vendor_rows`) · 연구소 증감사유 회신(`overseas_reason_rows`)은
  경영계획 행도 담는다: `version_type=plan`, `yyyymm`=계획 연도*100+1(2027년 계획 → 202701), `version_code`=차수.
  속보 · 실적 행의 `version_code`는 빈 문자열. 경영계획은 시나리오가 없어 `cost_scenarios`에 연도마다 원본(ORG) 한 줄만 둔다
- `sheet_rows`: `cur`(당월 속보) | `prev`(전실행) | `prior`(전년 실적) | `plan`(경영계획) — 화면 자리

프론트는 화면 상태로 `cur/prev/prior/plan`을 쓰고, 비용 API를 부를 때만 `ovVerApi`/`ovYyyymmApi`로
`forecast|actual` + `yyyymm`으로 바꿔 보낸다. 챗봇도 같은 규칙을 프롬프트로 지시받는다.

`yyyymm`은 **6자리 정수**다(`202609` — 문자열 `"202609"`가 아니다). 자리수가 고정이라 크기 비교가
곧 날짜순 비교이고(`max(yyyymm)`이 최신 달), 연·월 분해는 `/ 100`과 `% 100`이다 — 파이썬
(`app/shared/core/periods.py`의 `ym_year`·`ym_month`)과 DB CHECK 제약(`YYYYMM_CHECK`)이 같은 식을 쓴다.
"이 달부터 적용"하는 이력 테이블(`overseas_lab_revisions` · `overseas_cp_rows` · `overseas_cp_rates`)만 `0` = 처음부터를 받는다.
저장할 때 적용 시작 달은 서버가 늘 편성 기준월로 정한다(요청에 받지 않는다).

## 모든 테이블의 공통 칸

모든 테이블에 `created_at` · `updated_at`이 있다(`app/db/session.AuditColumns`, 모델 공통 부모). DB가 채운다.
등록자 · 수정자 칸은 없다 — 로그인이 붙을 때 사용자 테이블과 같이 만든다.

## Docker로 전체(API + Postgres) 띄우기

프로젝트 루트에서:

```bash
docker compose up --build
```

## 구성

경로가 **공통인가 한 계정 전용인가**를 말해 준다. 계정이 10개 이상 추가될 예정이라, 파일을 열어
보지 않고 그걸 알 수 있어야 해서 이렇게 갈랐다. 의존 방향은 한쪽이다 — `accounts` → `shared`.

```
app/
├── shared/                     전 계정 공용
│   ├── core/                   순수 로직 — DB도 HTTP도 모른다
│   │   periods values config enums logging_db
│   │   anomaly(이상 감지) row_match(행 이름 매칭) confirm_state(확정 되돌리기)
│   │   voucher_match(전표 매핑) reason_translate(번역) chat_prompts
│   │   guidelines(업무 지침) reference(기준정보 버전 규칙) version_lock(버전 잠금)
│   ├── models/                 common(19계정 공유 비용 · 시나리오 · 조정) generic(범용:
│   │                           row_aliases·carry_defs·anomaly_rules·variance_* 등)
│   │                           close(실적결산) fx account plan version system
│   │                           reference(기준정보: 비용계정·자산Class·부서코드·PLM과제·제품정보
│   │                           + 변경 이력 mst_change_logs/rows)
│   ├── schemas/                close cost fx account plan version system reference guideline sheet reason
│   ├── services/               fx_rates(적용 환율 계산) dashboard(전체 현황) version_sync
│   └── endpoints/              cost fx account plan version system health chat reason(공용 증감사유)
│                               reference(기준정보) guideline(업무 지침) sheet(구조 미정 시트)
│
├── accounts/
│   └── overseas/               해외연구소 전용
│       ├── endpoints/          collect(취합·기준정보·행/열) variance(증감분석)
│       │                       aggregate(집계·확정 사전점검) close(실적결산)
│       │                       scenario · scenario_pick(시나리오) cost_adjust(조정값)
│       │                       lab_hr_metrics(임금인상률 · 인력)
│       ├── services/           labs entries(+분기·연간 재계산) fxcalc aggregate summary
│       │                       extra_rows state variance variance_sim vendor cp cp_sheet
│       │                       reason_rows scenarios scenario_lock cost_adjust versions …
│       ├── models.py  schemas.py
│       └── cost_groups.py      이 계정의 비용 계정 트리(집계 그룹 정의)
│
├── api/v1/router.py            라우터 등록 (공통 + 계정별)
├── db/                         session(engine·Base) seed seed_reference seed_overseas_sheets
│                               models_registry(alembic autogenerate용 모델 일괄 import)
├── main.py                     FastAPI 앱, CORS, 전역 예외 핸들러(500 → error_logs)
└── mcp_server.py               MCP 도구 세트 — 외부 MCP 클라이언트와 chat.py 양쪽에서 재사용
```

레이어 규칙: `endpoints`는 HTTP 입출력만(파라미터 검증 → services 호출 → 응답 변환),
`services`는 DB를 알지만 HTTP를 모르고, `core`는 둘 다 모르는 순수 함수다. 엔드포인트끼리는
서로 import하지 않는다 — 공유가 필요하면 services로 올린다.

계정을 추가할 때: `app/accounts/<계정>/`과 `tests/<계정>/` 두 폴더를 만들고,
`app/db/models_registry.py`에 그 계정 models를 한 줄 추가한다(빠뜨리면 alembic이 그 테이블을
"삭제됨"으로 보고 drop 마이그레이션을 만든다).

- `alembic/` — DB 마이그레이션. `alembic check`로 모델과 DB(코멘트 포함)가 어긋났는지 본다(지금은 깨끗)
- `tests/` — `shared/`와 `overseas/`로 같이 갈려 있다. `tests/README.md` 참고

## 참고

- 인증(JWT 등)은 아직 미구현 — 로그인/SSO 여부가 정해지면 미들웨어 레이어로 추가 예정. 없어도 되는 구조로 잡혀있어서, 필요 없으면 안 넣고 가도 됨.
- Dockerfile은 `python:3.12-slim`(Debian 기반) 베이스를 씀 — Python 앱 컨테이너의 표준 관례이며, 배포 호스트(Ubuntu)와는 무관하게 Docker 컨테이너는 어떤 베이스 이미지든 Ubuntu 호스트 위에서 동일하게 동작함.
- 스키마는 `alembic/versions/0001_baseline.sql`(+ 그 뒤 마이그레이션)과 DB(`\d <table>`)가 기준이다.
