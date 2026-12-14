# 구조 결정 기록 — 무엇을 왜 이렇게 배치했나

지금 구조가 왜 이 모양인지, 그리고 아직 안 끝난 일과 안 정한 일이 무엇인지를 적는다. 날짜별 진행
기록과 이미 끝난 리팩토링의 경위는 git 이력에 있다.

- 실행 방법·시드·마이그레이션 → [README.md](./README.md)
- 엔드포인트별 설계 이유 → [API.md](./API.md)
- 프런트가 어디로 붙는지·무엇이 서버고 무엇이 브라우저인지 → [CONNECTIONS.md](./CONNECTIONS.md)
- 챗봇 조회를 축 · 값의 조합으로 여는 구조와 비용 기간 조회 규칙 → [QUERY.md](./QUERY.md)

---

## 1. 지금 구조

```
app/
├── shared/                    # 계정이 공유하는 것
│   ├── core/                  # 순수 로직 (anomaly · row_match · voucher_match · reason_translate
│   │                          #   periods · values · confirm_state · version_lock · reference · guidelines)
│   ├── models/  schemas/      # 전 계정 공용 테이블·스키마
│   ├── services/              # DB를 아는 공용 로직 (fx_rates · dashboard · version_sync)
│   └── endpoints/             # 계정 공용 API (accounts · fx · sheet · chat · versions · plan
│                              #   reference · guidelines · variance-reasons · cost)
├── accounts/overseas/         # 해외연구소 — 유일하게 깊게 구현된 계정
│   ├── cost_groups.py         # 이 계정의 비용 계정 트리(집계 그룹)
│   ├── endpoints/             # collect(취합) · aggregate(집계) · variance(증감) · close(결산)
│   │                          #   scenario · scenario_pick(시나리오) · cost_adjust(조정값) · lab_hr_metrics
│   └── services/              # versions · entries · aggregate · variance · variance_sim · labor_split
│                              #   labs · fxcalc · cp · cp_sheet · vendor · state · extra_rows · reason_rows
│                              #   scenarios · scenario_lock · cost_adjust · summary …
├── api/v1/router.py           # 라우터 묶음
├── db/                        # session · seed · models_registry
└── mcp_server.py              # 챗봇 도구 — 자기 REST API를 호출한다
alembic/versions/              # 0001_baseline(.py + .sql, 기준 스키마) → 0002_sync_comments(코멘트 동기화) → …
```

**스키마의 원본은 마이그레이션이다.** `0001_baseline.sql`이 테이블 · 제약 · 인덱스 · 코멘트 · 뷰 3개 ·
트리거 함수를 한 번에 만들고, 그 뒤 변경은 번호를 이어 쌓는다. 새 DB는 `alembic upgrade head` +
`python -m app.db.seed`로 만든다(README). `alembic check`가 코멘트까지 모델과 같은지 본다.

**표준 이름** — 기준연월은 `yyyymm`(정수 YYYYMM), 데이터 종류는 `version_type`(forecast | actual | plan),
버전 코드는 `version_code`(경영계획 차수 P00 · P01 …). 해외연구소 화면 API에서 경영계획 차수를 넘기는
파라미터만 `plan_version_code`다 — 속보 · 실적 화면에서는 '경영계획 대비'에 쓸 차수, 경영계획 화면
(`version_type=plan`)에서는 지금 보는 차수. 시나리오 코드는 `ORG`(원본) · `SV01` · `SV02` ….

**의존 방향은 한 방향이다**: `endpoints → services → shared/core · models`. endpoints끼리 서로
import하지 않는다 — 라우트 핸들러를 함수로 부르면 그 화면의 응답 모델 전체에 묶인다.

**계정이 10개 이상 늘어날 예정**이라 "이 파일이 공통인가 한 계정 것인가"를 **경로로** 구분한다.
`shared/`에 있으면 전 계정이 쓰는 것이고, `accounts/<계정>/`에 있으면 그 계정 것이다.

범용 개념 테이블(`row_aliases` · `text_translations` · `carry_defs` · `anomaly_rules` ·
`variance_reasons` · `variance_drivers`)은 계정별 접두사 대신 `account_key` 컬럼으로 구분한다.

## 2. 남은 일

**수식 백엔드 단일화 잔여** (서버 API가 없어서 브라우저가 아직 계산하는 자리)

- **외주용역 증감분석** — `ovFxSplit` · `ovOutsAnalysis`. 과제·업체 단위 증감이라 비용 본체로는
  낼 수 없다(`cost_entries`에 과제 칸이 없다). `overseas_vendor_rows` 범위 전용 API가 필요하다
- **증감사유 초안·AI 요약의 증감 문장** — `ovRsnDraft` · `ovRsnAi`가 `ovAnaEl` · `ovLaborSplit`로
  문장을 만든다. 표 숫자는 서버에서 오는데 문장은 브라우저가 만들어서, 둘이 어긋날 수 있다
- **취합 그리드의 소계·분기·연간** — `ovPartEl` · `ov17` · `ovPct17`. 이건 **저장 전 입력값**이라
  서버가 모른다. 옮기지 않는 게 맞고, 대조 하네스(`tests/overseas/js_formula_harness.mjs`)가
  이 넷을 백엔드와 계속 비교한다

**원칙 — 폴백을 두지 않는다.** 서버가 죽으면 숫자를 **안 보여준다**. 폴백을 두면 틀릴 수
있는 숫자가 조용히 그려지고 사용자는 그게 폴백인지 알 수 없다 — 숫자가 안 나오는 것보다 다른
숫자가 나오는 쪽이 위험하다.

**`PUT /state`에 남은 쓰기**: 비용 값 그리드 · 실적 스냅샷 · 증감사유 회신(`overseas_reason_rows`) ·
외주용역 · CP 계약 · 진행 단계. 업로드 한 번에 같이 들어오는 값이라 한 번에 저장한다. 해외연구소
증감사유(담당자가 쓰는 문장)는 `PUT /overseas/variance-reasons`로 따로 간다.

**확인이 필요한 동작 / 남은 일**

- **경영계획 버전의 확정 전 점검에서 증감사유를 셀지** — 경영계획 증감사유 · 외주용역 · 회신은 저장된다
  (`version_type=plan` · `yyyymm`=계획 연도*100+1 · `version_code`=차수). 다만 계획 차수에 연구소 증감사유 시트를
  받을지가 정해지지 않아, 확정 전 점검(core.js 계정 확정 경고)은 경영계획 버전의 사유 누락을 세지 않는다
- **`cost_entries` 202601 속보 5,460칸** — 2026 P02 경영계획 값과 전부 같고 한 시각(2026-11-25 15:46)에 쓰였다.
  경영계획 화면 [저장]이 지금 보는 계획 값을 계획 연도 1월 속보로도 저장하던 화면 오류로 들어간 값으로 보인다 지울지 정해야 한다
- **확정한 경영계획 차수에도 회신 · 외주용역 쓰기를 막지 않는다** — 화면이 업로드 반영 때 모든 자리를 다시 보내서,
  막으면 속보 화면 저장까지 실패한다
- **경영계획을 볼 때 `/overseas/state`** — 화면이 편성 월(ovM)을 같이 보낸다(연월 없이 부르면 DB 최신 속보 연월)
- **`verRole`의 브라우저 계산** — 전실행 · 전년은 서버가 준 `slots`로 읽는다. `verRole`의 계산은 slots가 없을 때
  대비로만 남아 있다 — 지워도 되는지 확인 필요
- **`app/db/seed_overseas_sheets.py`** — 값 `"cur"`가 CHECK에 걸려 돌지 않는다
- **`mst_change_logs.table_key`의 `close_dept_rule`** — 그 키로 이력을 쓰는 곳이 없다(전표 분류 조건은
  `close_account_criteria`이고 변경 이력을 남기지 않는다). 이력을 붙일지, 키를 뺄지 정해야 한다
- **남긴 옛 이름** — `mst_*`의 `basis_year`(월 없음) · `mst_fx_rates.kind`(환율 종류) · `/reference ?version=`의
  `"YYYY-MM-forecast"` 문자열 키는 그대로다
- **단위 의심 검사 보강** — 지금은 전 버전 대비 정확히 1000배 이상 · 1/1000 이하만 잡는다
  (`app/shared/core/anomaly.py` `unit_suspect`). 실제 값이 같이 줄면(900배) 놓치고, 신규 행은 검사 밖이다.
  "1000배 근처 + 여러 달 · 계정이 같은 배수" · "금액 행만 뛰고 인력 행은 그대로"로 실제 증가와 가른다
- **업로드 미리보기 검증 케이스별 테스트 데이터** — 케이스마다(신규 행 · 단위 의심 · 합계 불일치 · 빈칸 ·
  열 누락 · 코드 열 없는 파일 등) 연구소 전체를 담은 텍스트 파일을 만든다

**구조 부채**

- `endpoints/collect.py`가 1,700줄이 넘는다 — 취합·기준정보·행/열·이상감지가 한 파일에 있다.
  공유 부품은 뺐지만 엔드포인트 자체가 많다
- `app/mcp_server.py`가 1,900줄이 넘는다 — 도구가 늘어난 만큼 커졌다
- 범용 테이블은 **해외연구소 하나로만 검증된 상태**다. 두 번째 계정을 올릴 때 모양
  (matrix / line_items / monthly_total)이 안 맞으면 그때 고치는 걸 전제로 둔다

## 3. 아직 안 정한 것

- **인증 방식** — 로그인 수단이 정해지지 않았다. 사용자 테이블 · 등록자/수정자 칸은 없다 — 로그인을
  붙일 때 같이 만든다(테이블정의서 '감사 컬럼' 규칙 · 요구사항 CMN-033이 가리키는 자리)
- **다음에 구현할 계정** — 지금 있는 계정이 해외연구소뿐이라 정해지지 않은 게 정상이다
- **React(`frontend/`)의 수명** — 쓰지 않는다. 되살리려면 `calc.js`의 MARK UP 비율 분모를 먼저
  고쳐야 한다(개발비(매출)이 아니라 개발비로 나눈다)
- **ERP 연동** — 화면 문구·챗봇 프롬프트에 "I/F 연결 예정"으로만 나온다. 실적 1차는 사람이 올린
  엑셀이다
