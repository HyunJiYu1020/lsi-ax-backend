from datetime import datetime

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    SmallInteger,
    String,
    Text,
    UniqueConstraint,
    false,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db.session import Base
from app.shared.models.common import (
    PLAN_VERSION_CODE_CHECK,
    PLAN_YYYYMM_CHECK,
    SCENARIO_CODE_CHECK,
    SCENARIO_ORIGIN,
    VERSION_CODE_COMMENT,
    YYYYMM_CHECK,
    scenario_fk,
)

# 인력 · 임금인상률 차수 — 시나리오(SV01 … SV99)와 같은 두 자리 모양.
HR_VERSION_CODE_CHECK = "version_code ~ '^V(0[1-9]|[1-9][0-9])$'"

# 증감사유 회신 · 외주용역 행의 버전 종류. 경영계획 행은 시나리오가 없어 늘 원본(ORG)이다 — 그 행이 FK로 가리키는
# cost_scenarios 줄도 연도마다 원본 한 줄뿐이다(CostScenario 설명 참고).
UPLOAD_VERSION_TYPE_CHECK = "version_type IN ('forecast', 'actual', 'plan')"
PLAN_ORIGIN_CHECK = "version_type <> 'plan' OR scenario_code = 'ORG'"

# 해외연구소 기준정보(연구소 · CP 계약)의 월별 이력 키. 값은 "이 값이 적용되기 시작한 편성 기준연월"이고,
# 어떤 달을 조회하면 yyyymm이 그 달 이하인 가장 최근 값을 쓴다. 0은 "처음부터"(이력이 생기기 전 값).
REF_EPOCH = 0
REF_YYYYMM_CHECK = f"yyyymm = 0 OR ({YYYYMM_CHECK})"
REF_YYYYMM_COMMENT = "이 값이 적용되기 시작하는 편성 기준연월 YYYYMM 정수. 0 = 처음부터(이력이 생기기 전부터 쓰던 값)"


class OverseasLab(Base):
    """연구소·파트의 식별 정보만 둔다(SARC는 CPU·GPU·TOTAL로 분리). 이름 · 통화 · 사용 여부 · 순서 ·
    메모 · 삭제 여부는 달마다 달라질 수 있어 overseas_lab_revisions에만 있다 — 값을 한 곳에만 두어야
    "지금 값"과 "그 달 값"이 어긋나지 않는다.
    cost_entries 등 공용 테이블의 scope_key("SARC:CPU" 등)가 이 테이블의 pk를 가리키지만, scope_key는
    계정마다 의미가 달라 DB가 FK로 강제하지 못해 애플리케이션이 이 테이블로 검증한다."""

    __tablename__ = "overseas_labs"
    __table_args__ = {
        "comment": "해외연구소·파트 식별 정보(SARC는 CPU·GPU·TOTAL로 분리). 이름 · 통화 등 속성은 "
        "overseas_lab_revisions에 달마다 있다."
    }

    id: Mapped[int] = mapped_column(primary_key=True)
    pk: Mapped[str] = mapped_column(
        String(20), unique=True, comment="연구소 식별 키 (\"SARC:CPU\", \"DSRA\", ...). cost_entries 등의 scope_key로 쓰인다"
    )
    lab_code: Mapped[str] = mapped_column(
        String(10), comment="연구소 코드 (\"SARC\"). 워크북 1개 = lab_code 1개 — 프론트 탭은 이 값으로 묶는다"
    )
    part_code: Mapped[str | None] = mapped_column(String(10), comment="파트 코드 (\"CPU\" | \"GPU\" | \"TOTAL\"), 없으면 NULL")


class OverseasLabRevision(Base):
    """연구소·파트 속성(이름·통화·사용여부·순서·메모·삭제)의 월별 값. 속성은 이 테이블에만 있다.

    어떤 달을 볼 때 yyyymm이 그 달 이하인 가장 최근 행의 값을 쓴다. 그 달 이하에 행이 없으면 그 달에는
    없던 연구소다. 연구소를 새로 만들면 만든 달(편성 기준월)에 첫 행이 생기고, 값을 바꾸면 바꾼 달에
    행이 생긴다(같은 달에 또 바꾸면 그 행을 덮는다 — 월 단위 최종값). 그래서 통화를 USD→ILS로 바꿔도
    지난 달 증감분석은 그 달 통화로 계산되고, 기준정보 화면의 년/월 필터로 그 달 값을 볼 수 있다.
    0은 "처음부터" — 이력을 쌓기 전부터 있던 연구소의 첫 값이다.

    연구소명(lab_name)과 파트명(name)은 따로 둔다. 파트가 나뉜 연구소(SARC)는 파트마다 행이 있고, 파트명만
    파트마다 다르고 연구소명 · 나머지 속성은 파트 전부에 같은 값을 넣는다. 파트가 없는 연구소는 name = lab_name이다.
    화면 · 보고서의 "SARC+ACL · CPU"는 둘을 이어 붙여 만든다(services/labs.LabView.name)."""

    __tablename__ = "overseas_lab_revisions"
    __table_args__ = (
        UniqueConstraint("lab_pk", "yyyymm", name="uq_overseas_lab_revisions_key"),
        CheckConstraint(REF_YYYYMM_CHECK, name="ck_overseas_lab_revisions_yyyymm"),
        {
            "comment": "연구소·파트 속성(이름·통화·사용여부·순서·메모·삭제)의 월별 값 — 속성은 이 테이블에만 있다. "
            "어떤 달을 볼 때 yyyymm이 그 달 이하인 가장 최근 행의 값을 쓰고, 그런 행이 없으면 그 달에는 없던 연구소다."
        },
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    lab_pk: Mapped[str] = mapped_column(
        String(20), ForeignKey("overseas_labs.pk", ondelete="CASCADE"),
        comment="연구소·파트 식별 키(overseas_labs.pk — 파트까지, 예 \"SARC:CPU\")",
    )
    yyyymm: Mapped[int] = mapped_column(Integer, comment=REF_YYYYMM_COMMENT)
    lab_name: Mapped[str] = mapped_column(String(50), comment="그 시점의 연구소명(예 \"SARC+ACL\"). 파트가 나뉜 연구소는 파트 전부에 같은 값")
    name: Mapped[str] = mapped_column(String(50), comment="그 시점의 파트명(예 \"CPU\" · \"GPU (ACL)\"). 파트가 없는 연구소는 연구소명과 같다")
    currency: Mapped[str] = mapped_column(String(3), comment="그 시점의 현지통화")
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, comment="그 시점의 사용 여부. false면 취합·집계표·증감분석에서 숨기지만 데이터는 보존")
    sort_order: Mapped[int] = mapped_column(SmallInteger, default=0, comment="그 시점의 표시 순서(lab_code 단위, 같은 lab_code의 파트들은 같은 값)")
    memo: Mapped[str] = mapped_column(Text, default="", server_default="", comment="그 시점의 메모(계산에 쓰이지 않음)")
    is_deleted: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false(), comment="그 시점에 삭제된 연구소인가")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), comment="이 이력이 기록된 시각")


class OverseasCategoryRevision(Base):
    """비용 계정(공통코드 OVERSEAS_CATEGORY)의 상위 계정 · 순서의 월별 값. 계층은 이 테이블에만 있다.

    어떤 달을 볼 때 yyyymm이 그 달 이하인 가장 최근 행을 쓴다(연구소 기준정보 overseas_lab_revisions와 같은 규칙).
    그 달 이하에 행이 없는 계정은 그 달에는 없던 계정이다. 상위 계정을 바꾸면 지금 편성 중인 달에 행이 생겨서,
    지난 달 화면 · 소계는 그 달 계층 그대로 남는다(같은 달에 또 바꾸면 그 행을 덮는다). 0은 "처음부터".
    이름 · 영문명 · 사용 여부는 공통코드에 그대로 있다 — 소계 숫자를 바꾸지 않으므로 달마다 갈라 둘 필요가 없다."""

    __tablename__ = "overseas_category_revisions"
    __table_args__ = (
        UniqueConstraint("code", "yyyymm", name="uq_overseas_category_revisions_key"),
        CheckConstraint(REF_YYYYMM_CHECK, name="ck_overseas_category_revisions_yyyymm"),
        {
            "comment": "비용 계정의 상위 계정 · 순서의 월별 값 — 계층은 이 테이블에만 있다. 어떤 달을 볼 때 yyyymm이 "
            "그 달 이하인 가장 최근 행을 쓰고, 그런 행이 없으면 그 달에는 없던 계정이다."
        },
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(
        String(40), comment="비용 계정 코드(common_codes.code, group_code='OVERSEAS_CATEGORY')"
    )
    yyyymm: Mapped[int] = mapped_column(Integer, comment=REF_YYYYMM_COMMENT)
    parent_code: Mapped[str | None] = mapped_column(
        String(40), comment="그 시점의 상위 계정 코드. NULL이면 최상위(개발비 합계 밖 참고 행 포함)"
    )
    sort_order: Mapped[int] = mapped_column(SmallInteger, default=0, comment="그 시점의 표시 순서(같은 상위 안에서의 순서)")
    is_removed: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default=false(), comment="이 달부터 계정을 뺐다([업로드 양식 관리] 행 삭제). 지난달은 그대로다"
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), comment="이 이력이 기록된 시각")


class OverseasCategorySetting(Base):
    """비용 계정별 1Q~4Q · 연간 집계 방식 — 월 합(sum)인가 월 평균(avg)인가. 모든 달 공통이고, 행이 없는 계정은 합이다.
    표(비용 · 집계 · 시나리오)와 업로드 검사(기간 합 불일치 · [계산값으로 반영])가 같이 쓴다."""

    __tablename__ = "overseas_category_settings"
    __table_args__ = (
        CheckConstraint("period_agg IN ('sum', 'avg')", name="ck_overseas_category_settings_period_agg"),
        {"comment": "비용 계정별 분기 · 연간 집계 방식(모든 달 공통). 행이 없는 계정은 합이다."},
    )

    code: Mapped[str] = mapped_column(
        String(40), primary_key=True, comment="비용 계정 코드(common_codes.code, group_code='OVERSEAS_CATEGORY')"
    )
    period_agg: Mapped[str] = mapped_column(
        String(3), default="sum", server_default="sum", comment="1Q~4Q · 연간을 내는 방식: sum(월 합) | avg(값이 있는 달의 평균)"
    )


class OverseasLabSheet(Base):
    """연구소(lab_code)별 워크북 시트 구성. 시트 수·이름이 연구소마다 다를 수 있어서
    (SARC+ACL만 비용 1개, 나머지는 비용·증감분석·외주용역비 내역 3개)
    고정 컬럼이 아니라 행으로 둔다 — 시트가 늘어나도 이 테이블에 행만 추가하면 된다."""

    __tablename__ = "overseas_lab_sheets"
    __table_args__ = (
        UniqueConstraint("lab_code", "sheet_key"),
        {"comment": "연구소(lab_code)별 워크북 시트 구성(비용|증감분석|외주용역비 내역 등). 시트가 늘어도 행만 추가하면 된다."},
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    lab_code: Mapped[str] = mapped_column(String(10), comment="overseas_labs.lab_code (파트 구분 없이 연구소 단위)")
    sheet_key: Mapped[str] = mapped_column(
        String(20), comment="시트 종류. common_codes(group_code='OVERSEAS_SHEET_TYPE')의 code 값 (cost|variance|vendor)"
    )
    sheet_order: Mapped[int] = mapped_column(SmallInteger, default=0, comment="그 연구소 안에서 시트 탭 표시 순서")


class OverseasReasonRow(Base):
    """증감사유 업로드 — 연구소×버전×비용항목×구간(연간 y | 월별 m) 하나당 1행. PLAN·전기·당기 값과
    그 차이(vs PLAN · vs 전기), 사유 텍스트를 담는다(덮어쓰기 upsert). lab_code는 파트 없는 연구소
    코드다 — 증감사유·외주용역은 SARC도 CPU+GPU를 합쳐 연구소 단위로만 올라온다.

    경영계획 버전에 올린 회신도 여기 담는다: version_type='plan', yyyymm = 계획 연도*100+1, version_code = 차수.
    같은 연도의 P00 · P02 회신과 그해 1월 속보 회신(version_code '')이 키(version_code)로 갈린다."""

    __tablename__ = "overseas_reason_rows"
    __table_args__ = (
        UniqueConstraint(
            "lab_code", "yyyymm", "version_code", "category_key", "block", "scenario_code", name="uq_overseas_reason_rows_key"
        ),
        CheckConstraint(YYYYMM_CHECK, name="ck_overseas_reason_rows_yyyymm_format"),
        CheckConstraint(SCENARIO_CODE_CHECK, name="ck_overseas_reason_rows_scenario_code"),
        CheckConstraint(UPLOAD_VERSION_TYPE_CHECK, name="ck_overseas_reason_rows_version_type"),
        CheckConstraint(PLAN_VERSION_CODE_CHECK, name="ck_overseas_reason_rows_version_code"),
        CheckConstraint(PLAN_YYYYMM_CHECK, name="ck_overseas_reason_rows_plan_yyyymm"),
        CheckConstraint(PLAN_ORIGIN_CHECK, name="ck_overseas_reason_rows_plan_origin"),
        scenario_fk("overseas_reason_rows"),
        {"comment": "해외연구소 증감사유 업로드(연구소×버전×기준월×비용항목×구간). PLAN·전기·당기 비교값과 사유 텍스트. "
                    "경영계획 회신은 version_type=plan, yyyymm=계획 연도*100+1, version_code=차수."},
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    lab_code: Mapped[str] = mapped_column(String(10), comment="연구소 코드(overseas_labs.lab_code, 파트 없이 — SARC는 CPU+GPU 합계)")
    version_type: Mapped[str] = mapped_column(String(10), comment="forecast(속보) | actual(실적) | plan(경영계획)")
    version_code: Mapped[str] = mapped_column(
        String(4), default="", server_default=text("''"), comment=VERSION_CODE_COMMENT
    )
    # 어느 달 회신인지. version_type(역할값)만으로는 월을 알 수 없어 읽는 쪽이 "DB의 가장 최근 속보월
    # 것"이라고 짐작하게 되고, 그러면 9월에 올린 증감사유가 10월 자료로 잡혀 9월 업로드 현황이
    # '미'로 남는다. 비용(cost_entries.yyyymm)과 같은 기준을 쓴다.
    # 기본값을 두지 않는다 — CHECK가 월 1~12를 요구해서 "비어 있는 값"이 애초에 저장될 수 없고,
    # 호출부(services/reason_rows.py)가 값이 없으면 400으로 멈춘다.
    yyyymm: Mapped[int] = mapped_column(
        Integer,
        comment="이 회신이 속한 편성 기준연월 YYYYMM 6자리 정수(cost_entries.yyyymm과 같은 기준). "
        "경영계획은 계획 연도*100+1",
    )
    category_key: Mapped[str] = mapped_column(String(40), comment="비용항목 키")
    block: Mapped[str] = mapped_column(String(1), comment="y(연간 블록) | m(월별 블록)")
    mon_label: Mapped[str] = mapped_column(String(10), default="", comment="월별 블록일 때의 월 라벨(파일 머리글 원문)")
    plan_value: Mapped[float] = mapped_column(Numeric(14, 2), default=0, comment="PLAN 값")
    prev_value: Mapped[float] = mapped_column(Numeric(14, 2), default=0, comment="전기 값")
    cur_value: Mapped[float] = mapped_column(Numeric(14, 2), default=0, comment="당기 값")
    diff_plan: Mapped[float] = mapped_column(Numeric(14, 2), default=0, comment="당기 - PLAN")
    diff_prev: Mapped[float] = mapped_column(Numeric(14, 2), default=0, comment="당기 - 전기")
    remark_plan: Mapped[str] = mapped_column(String(500), default="", comment="vs PLAN 사유")
    remark_prev: Mapped[str] = mapped_column(String(500), default="", comment="vs 전기 사유")
    prev_label: Mapped[str] = mapped_column(String(20), default="", comment="전기 열 머리글 원문(예: 'M2608A')")
    cur_label: Mapped[str] = mapped_column(String(20), default="", comment="당기 열 머리글 원문(예: 'M2609A')")
    source_file: Mapped[str] = mapped_column(String(255), default="", comment="업로드한 원본 파일명")
    # 어느 시나리오의 행인가 — cost_scenarios 한 줄을 (account_key, yyyymm, version_type, scenario_code)로 가리킨다(FK).
    # 읽을 때 기본은 원본만이다(app/db/session.py). 시나리오는 services/scenarios.py만 다룬다.
    account_key: Mapped[str] = mapped_column(
        String(32), default="overseas", server_default=text("'overseas'"),
        comment="accounts.key — 늘 overseas. cost_scenarios를 가리키는 FK의 한 칸",
    )
    scenario_code: Mapped[str] = mapped_column(
        String(10), default=SCENARIO_ORIGIN, server_default=text("'ORG'"),
        comment="ORG(원본 — 연구소가 올린 값) | SV01 · SV02 …(시나리오). cost_scenarios를 가리킨다",
    )
    uploaded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


# "처음부터" — CP 계약 이력이 생기기 전부터 쓰던 세트를 가리키는 yyyymm(연구소 이력과 같은 관례).
CP_EPOCH = REF_EPOCH


class OverseasCpRow(Base):
    """CP 계약 업로드 — POC(프로젝트) 헤더 값을 각 직급 행에 반복 저장하는 flat 방식.
    연 1회 전체를 올리는 파일이라 (연도 × 적용 시점)당 POC+직급 조합이 1행.

    왜 yyyymm이 있나: CP 계약액은 저장된 값이 아니라 **조회할 때마다 다시 계산되는** 값의
    재료다(services/aggregate.cp_quarter_amounts가 연 금액 ÷ 4를 3·6·9·12월에 넣는다). 그래서 이
    테이블에 "지금 값" 한 세트만 두면, 계약액을 고치는 순간 이미 마감해서 보고한 과거 버전의 분기
    정산액까지 소급해서 바뀐다. 공통 RULE("기준정보 변경은 변경한 버전부터 적용, 지난 버전 영향
    없음")을 지키려면 버전이 보는 시점의 세트를 읽어야 한다 — overseas_lab_revisions가 연구소
    기준정보에 하는 것과 같은 일이다.

    연구소와 다른 점은 "한 줄"이 아니라 "행 집합"이라는 것이다. CP는 연 1회 전체를 올리는 파일이라
    변경분만 남기는 것보다 그 시점의 세트를 통째로 한 벌 더 넣는 **스냅샷** 방식이 자연스럽다 —
    읽을 때는 yyyymm이 그 버전 시점 이하인 가장 최근 세트 하나를 통째로 쓴다. 같은 달에 다시 올리면
    그 달 세트를 덮는다."""

    __tablename__ = "overseas_cp_rows"
    __table_args__ = (
        UniqueConstraint("year", "yyyymm", "poc_type", "poc_proj", "title", name="uq_overseas_cp_rows_key"),
        CheckConstraint(REF_YYYYMM_CHECK, name="ck_overseas_cp_rows_yyyymm"),
        {
            "comment": "CP 계약 업로드(연간) 시점별 스냅샷. POC(프로젝트)×직급 하나당 1행, POC 헤더값은 "
            "각 행에 반복 저장. 어떤 버전을 볼 때 yyyymm이 그 버전 시점 이하인 가장 최근 "
            "세트를 통째로 쓴다 — 계약액을 고쳐도 지난 버전의 분기 정산액이 소급해서 바뀌지 않게 한다."
        },
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    year: Mapped[str] = mapped_column(String(4), comment="CP 계약 연도")
    yyyymm: Mapped[int] = mapped_column(Integer, default=REF_EPOCH, comment=REF_YYYYMM_COMMENT)
    poc_type: Mapped[str] = mapped_column(String(40), default="", comment="POC 구분(Type)")
    poc_proj: Mapped[str] = mapped_column(String(100), default="", comment="프로젝트명(Projects)")
    poc_desc: Mapped[str] = mapped_column(String(500), default="", comment="POC Description")
    title: Mapped[str] = mapped_column(String(100), comment="직급(Job Title)")
    dedicated: Mapped[float] = mapped_column(Numeric(10, 2), default=0, comment="전담(Dedicated) 인원")
    common: Mapped[float] = mapped_column(Numeric(10, 2), default=0, comment="공통(Common) 인원")
    man_month: Mapped[float] = mapped_column(Numeric(10, 2), default=0, comment="맨먼스(Man-month)")
    cost_year: Mapped[float] = mapped_column(Numeric(14, 2), default=0, comment="연간 비용(Cost Year)")
    poc_cost_sum: Mapped[float] = mapped_column(Numeric(14, 2), default=0, comment="POC 비용 합계(각 행에 반복 저장)")
    poc_mm_sum: Mapped[float] = mapped_column(Numeric(10, 2), default=0, comment="POC 맨먼스 합계(각 행에 반복 저장)")
    poc_direct: Mapped[float] = mapped_column(Numeric(14, 2), default=0, comment="POC Direct R&D(각 행에 반복 저장)")
    poc_ovh: Mapped[float] = mapped_column(Numeric(14, 2), default=0, comment="POC Overhead(각 행에 반복 저장)")
    poc_total: Mapped[float] = mapped_column(Numeric(14, 2), default=0, comment="POC Total(각 행에 반복 저장)")
    overhead_pct: Mapped[float | None] = mapped_column(
        Numeric(6, 2),
        nullable=True,
        comment="② Overhead 비중(%). 세트 전체에 하나라 각 행에 반복 저장. NULL = 계약서에 없음 — "
        "그때는 Overhead and markup을 다시 계산하지 않고 파일 값을 그대로 쓴다",
    )
    source_file: Mapped[str] = mapped_column(String(255), default="", comment="업로드한 원본 파일명")
    uploaded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class OverseasCpRate(Base):
    """CP 계약 ① 인건비 단가표 — 직급(CLs)별 Labor Cost와 P/M.

    overseas_cp_rows와 같은 (연도 × 적용 시점) 스냅샷이다. 단가표는 ③ 과제별 계약금액의 Cost Year
    (= Man Month × 그 직급 Labor Cost)를 계산하는 재료라, POC 세트와 다른 시점의 단가표를 섞어 쓰면
    계산이 어긋난다 — 그래서 같은 yyyymm으로 묶어 같이 바꾼다."""

    __tablename__ = "overseas_cp_rates"
    __table_args__ = (
        UniqueConstraint("year", "yyyymm", "cl", name="uq_overseas_cp_rates_key"),
        CheckConstraint(REF_YYYYMM_CHECK, name="ck_overseas_cp_rates_yyyymm"),
        {"comment": "CP 계약 ① 인건비 단가표(직급별 Labor Cost · P/M). overseas_cp_rows와 같은 연도 × 적용 시점 스냅샷"},
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    year: Mapped[str] = mapped_column(String(4), comment="CP 계약 연도")
    yyyymm: Mapped[int] = mapped_column(Integer, comment=REF_YYYYMM_COMMENT)
    row_no: Mapped[int] = mapped_column(SmallInteger, comment="계약서 표 안의 행 순서(1부터)")
    cl: Mapped[str] = mapped_column(String(40), comment="직급(CLs) — ③의 Job Title과 맞춰 Labor Cost를 찾는다")
    labor_cost: Mapped[float] = mapped_column(Numeric(14, 2), default=0, comment="Labor Cost($, 1 P/M 단가)")
    pm: Mapped[float] = mapped_column(Numeric(10, 2), default=0, comment="P/M")
    labor: Mapped[float] = mapped_column(Numeric(14, 2), default=0, comment="인건비($) = Labor Cost × P/M")
    uploaded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class OverseasVendorRow(Base):
    """외주용역 업로드 — 연구소×버전×행 하나당 1건(업체·과제·내용). 월별 금액은 이 테이블에 두지
    않고 overseas_vendor_row_details가 월 1행씩 담는다(cost_entries/cost_entry_details,
    management_plan_entries/management_plan_entry_details와 같은 마스터-디테일 구조).

    lab_code는 증감사유와 같이 파트 없는 연구소 코드다 — 외주용역 시트도 SARC는 CPU+GPU를 합쳐
    연구소 단위로만 올라온다. row_no는 업로드한 시트 안에서의 행 순서로, 같은 연구소·버전을 다시
    올리면 행 수 자체가 달라지므로 "연구소×버전 단위 전체 교체"로 저장한다.

    경영계획 버전에 올린 외주용역도 여기 담는다: version_type='plan', yyyymm = 계획 연도*100+1,
    version_code = 차수. 교체 단위는 (연구소, 기준월, 차수)라 P00을 다시 올려도 P02 행은 그대로다."""

    __tablename__ = "overseas_vendor_rows"
    __table_args__ = (
        UniqueConstraint("lab_code", "yyyymm", "version_code", "row_no", "scenario_code", name="uq_overseas_vendor_rows_key"),
        CheckConstraint(YYYYMM_CHECK, name="ck_overseas_vendor_rows_yyyymm_format"),
        CheckConstraint(SCENARIO_CODE_CHECK, name="ck_overseas_vendor_rows_scenario_code"),
        CheckConstraint(UPLOAD_VERSION_TYPE_CHECK, name="ck_overseas_vendor_rows_version_type"),
        CheckConstraint(PLAN_VERSION_CODE_CHECK, name="ck_overseas_vendor_rows_version_code"),
        CheckConstraint(PLAN_YYYYMM_CHECK, name="ck_overseas_vendor_rows_plan_yyyymm"),
        CheckConstraint(PLAN_ORIGIN_CHECK, name="ck_overseas_vendor_rows_plan_origin"),
        scenario_fk("overseas_vendor_rows"),
        {"comment": "해외연구소 외주용역 업로드(연구소×버전×기준월×행). 월별 금액은 overseas_vendor_row_details 참조. "
                    "경영계획 행은 version_type=plan, yyyymm=계획 연도*100+1, version_code=차수."},
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    lab_code: Mapped[str] = mapped_column(String(10), comment="연구소 코드(overseas_labs.lab_code, 파트 없이 — SARC는 CPU+GPU 합계)")
    version_type: Mapped[str] = mapped_column(String(10), comment="forecast(속보) | actual(실적) | plan(경영계획)")
    version_code: Mapped[str] = mapped_column(
        String(4), default="", server_default=text("''"), comment=VERSION_CODE_COMMENT
    )
    # 증감사유와 같은 이유로 둔 컬럼이다(OverseasReasonRow.yyyymm 주석 참고 — 기본값을 두지 않는
    # 이유도 같다).
    yyyymm: Mapped[int] = mapped_column(
        Integer,
        comment="이 회신이 속한 편성 기준연월 YYYYMM 6자리 정수(cost_entries.yyyymm과 같은 기준). "
        "경영계획은 계획 연도*100+1",
    )
    row_no: Mapped[int] = mapped_column(SmallInteger, comment="업로드한 시트 안에서의 행 순서(1부터)")
    category: Mapped[str] = mapped_column(String(50), default="", comment="Category(외주용역 구분)")
    project: Mapped[str] = mapped_column(String(100), default="", comment="Project name(과제명)")
    company: Mapped[str] = mapped_column(String(100), default="", comment="Company / Institution(업체·기관명)")
    description: Mapped[str] = mapped_column(String(500), default="", comment="Description / Purpose(내용·목적)")
    source_file: Mapped[str] = mapped_column(String(255), default="", comment="업로드한 원본 파일명")
    # 어느 시나리오의 행인가 — cost_scenarios 한 줄을 (account_key, yyyymm, version_type, scenario_code)로 가리킨다(FK).
    # 읽을 때 기본은 원본만이다(app/db/session.py). 시나리오는 services/scenarios.py만 다룬다.
    account_key: Mapped[str] = mapped_column(
        String(32), default="overseas", server_default=text("'overseas'"),
        comment="accounts.key — 늘 overseas. cost_scenarios를 가리키는 FK의 한 칸",
    )
    scenario_code: Mapped[str] = mapped_column(
        String(10), default=SCENARIO_ORIGIN, server_default=text("'ORG'"),
        comment="ORG(원본 — 연구소가 올린 값) | SV01 · SV02 …(시나리오). cost_scenarios를 가리킨다",
    )
    uploaded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class OverseasVendorRowDetail(Base):
    """외주용역 행의 월별 금액(월 1행). 외주용역 시트는 월 금액만 받고 분기·연간은 화면이 월 합으로
    계산하기 때문에 cost_entry_details의 period_type에 해당하는 구분을 두지 않는다 — 분기·연간
    원본 숫자를 따로 받게 되면 그때 같은 모양으로 컬럼을 늘리면 된다."""

    __tablename__ = "overseas_vendor_row_details"
    __table_args__ = (
        UniqueConstraint("vendor_row_id", "year", "month", name="uq_overseas_vendor_row_details_key"),
        CheckConstraint("month BETWEEN 1 AND 12", name="ck_overseas_vendor_row_details_month"),
        {"comment": "외주용역 행별 월 금액(월 1행). 마스터는 overseas_vendor_rows."},
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    vendor_row_id: Mapped[int] = mapped_column(
        ForeignKey("overseas_vendor_rows.id", ondelete="CASCADE"), comment="overseas_vendor_rows.id (행 삭제 시 월 금액도 같이 삭제)"
    )
    year: Mapped[int] = mapped_column(SmallInteger, comment="이 금액이 속한 연도")
    month: Mapped[int] = mapped_column(SmallInteger, comment="월(1~12)")
    amount: Mapped[float] = mapped_column(Numeric(14, 2), default=0, comment="금액")


class OverseasActualFirstRow(Base):
    """실적 1차 분석(ERP 약식) — 연구소 하나의 그 달 총액 한 줄.

    1차와 2차는 자료 출처가 다르다. 1차는 결산 초기에 ERP에서 약식으로 뽑은 연구소 총액뿐이고(계정
    상세도, 외주용역도 없다), 2차는 PL이 확정된 뒤의 계정별 상세다. 그래서 1차 값을 cost_entries에
    넣으면 안 된다 — 같은 (연구소·연월·실적) 자리를 2차가 덮어써서, 이미 보고한 1차 값이 사라진다.
    별도 테이블에 따로 담아야 1차 → 2차 변동을 나중에도 보여줄 수 있다.

    금액은 현지통화로 담는다 — ERP가 현지 법인 기준으로 주고, 화면이 "현지 → $ → 원화"로 환산하며
    환차를 현지→$ / $→원으로 가르기 때문이다. usd_amount는 ERP가 $ 환산액을 같이 준 경우에만 채우고,
    비어 있으면 화면·서버가 환율로 계산한다(둘이 다를 때 ERP가 준 값을 이기게 하려고 따로 둔다).

    누계(YTD)는 컬럼으로 두지 않는다 — 같은 연도의 1~기준월 행을 더하면 나오는 값이라, 따로 저장하면
    월 값을 고쳤을 때 누계만 옛 값으로 남는 사고가 난다."""

    __tablename__ = "overseas_actual_first_rows"
    __table_args__ = (
        UniqueConstraint("yyyymm", "lab_code", name="uq_overseas_actual_first_rows_key"),
        CheckConstraint(YYYYMM_CHECK, name="ck_overseas_actual_first_rows_yyyymm_format"),
        {
            "comment": "실적 1차 분석(ERP 약식)의 연구소별 그 달 총액 + 1차 사유. 2차(PL, cost_entries)와 "
            "별도로 저장해 이미 보고한 1차 값이 2차 업로드에 덮이지 않게 한다."
        },
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    yyyymm: Mapped[int] = mapped_column(Integer, comment="실적 대상 연월 YYYYMM 6자리 정수 (예: 202609)")
    lab_code: Mapped[str] = mapped_column(
        String(10), comment="연구소 코드(overseas_labs.lab_code, 파트 없이 — 1차는 연구소 총액만 올라온다)"
    )
    local_amount: Mapped[float] = mapped_column(
        Numeric(18, 2), default=0, comment="그 달 연구소 총액(현지통화). 통화는 그 시점 연구소 기준정보의 currency"
    )
    usd_amount: Mapped[float | None] = mapped_column(
        Numeric(18, 2), comment="ERP가 $ 환산액을 같이 준 경우의 값(K$). NULL이면 환율로 계산한다"
    )
    reason_text: Mapped[str] = mapped_column(
        Text, default="", comment="1차 사유. 2차 사유(variance_reasons)와 별도로 보관한다"
    )
    source_file: Mapped[str] = mapped_column(String(255), default="", comment="업로드한 ERP 약식 파일명")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), comment="처음 저장한 시각")
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), comment="마지막 갱신 시각"
    )




class OverseasCostHeader(Base):
    """연구소가 보낸 비용 시트의 **기간 열 머리글 원문**(1월…12월 · 1Q~4Q · 연간).

    왜 저장하나: 취합 › 비용 표는 연구소 파일 하나를 그대로 비춰 보는 자리다. 화면 코드가 만든
    글자("1월")만 쓰면, 연구소가 "'26.1월 실적" · "M2601A" · "202601"처럼 적어 보낼 때 담당자가
    보는 표와 연구소 보고서의 머리글이 달라져서, 어느 열이 파일의 어느 열인지 눈으로 맞춰야 한다. 증감사유(overseas_reason_rows)가 prev_label · cur_label · mon_label로 "파일
    머리글 원문"을 이미 저장하는 것과 같은 이유다.

    집계·증감분석 표에는 쓰지 않는다 — 18개 연구소를 합친 표라 파일마다 머리글이 다르면 어느
    것을 대표로 쓸지 정할 수 없고, 한 연구소가 머리글을 바꿔 보내면 합친 표의 머리글이 그 달에만
    바뀐다. 그 표들은 지금처럼 버전이 정하는 머리글을 쓴다(프론트 ovActualThru).

    lab_pk는 파트까지 포함한 연구소 키("SARC:CPU")다 — 증감사유·외주용역과 달리 비용 시트는
    파트 단위로 올라오고, 취합 화면도 파트별로 표를 그린다.

    업로드 한 번이 그 시트의 머리글 전체를 **교체**한다(외주용역 행과 같은 방식) — 파일마다 열
    구성 자체가 달라질 수 있어서 열별 upsert로는 지난 업로드의 열이 남는다.
    """

    __tablename__ = "overseas_cost_headers"
    __table_args__ = (
        UniqueConstraint("lab_pk", "version_type", "yyyymm", "col_key", name="uq_overseas_cost_headers_key"),
        CheckConstraint("version_type IN ('forecast', 'actual')", name="ck_overseas_cost_headers_version_type"),
        CheckConstraint(YYYYMM_CHECK, name="ck_overseas_cost_headers_yyyymm_format"),
        CheckConstraint(r"col_key ~ '^(m[1-9][0-9]?|q[1-4]|y)$'", name="ck_overseas_cost_headers_col_key"),
        {
            "comment": "연구소 비용 시트의 기간 열 머리글 원문(연구소×버전×기준월×열). 취합 비용 표가 "
            "코드가 만든 '1월' 대신 이 글자를 그대로 보여준다. 집계·증감분석 표는 쓰지 않는다."
        },
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    lab_pk: Mapped[str] = mapped_column(
        String(20), comment="연구소 식별 키(overseas_labs.pk — 파트까지, 예 \"SARC:CPU\")"
    )
    version_type: Mapped[str] = mapped_column(String(10), comment="forecast(속보) | actual(실적)")
    yyyymm: Mapped[int] = mapped_column(
        Integer, comment="이 파일이 속한 편성 기준연월 YYYYMM 6자리 정수(cost_entries.yyyymm과 같은 기준)"
    )
    col_key: Mapped[str] = mapped_column(
        String(10),
        comment='열 자리. "m1".."m12"는 월(기간을 12개월 너머로 받으면 "m13"…), "q1".."q4"는 분기, "y"는 연간',
    )
    label: Mapped[str] = mapped_column(String(100), comment="파일 머리글 글자 그대로(예 \"'26.1월 실적\")")
    source_file: Mapped[str] = mapped_column(String(255), default="", comment="이 머리글을 읽어 온 원본 파일명")
    uploaded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class OverseasLabHrMetric(Base):
    """연구소별 임금인상률 · 인력 기준값. 연구소 기준정보 화면의 [임금인상률] · [인력] 토글이 읽고 쓴다.

    두 자료를 한 테이블에 두고 category(common_codes OVERSEAS_LAB_HR_METRIC)로 가른다 — 모양이
    "버전 × 연구소 × (전년도 · 경영계획 · 당해년도)"로 같아서, 테이블을 나누면 화면·API를 두 벌 만들어야 한다.

    버전 정보(년 · 월 · 버전코드 · 버전명)는 행마다 같이 싣는다(별도 헤더 테이블 없음). 버전 하나 =
    (category, year, version_code)가 같은 행 묶음이고, 버전명을 고치면 그 묶음 전체를 같이 고친다.
    버전코드는 차수("V01", "V02" … "V99")다 — 구분 · 연도마다 따로 세고 해가 바뀌면 V01부터 다시 시작한다.
    화면에는 버전명만 보이고, 차수는 사람이 "올해 3차"라고 부를 때 쓰는 이름이다."""

    __tablename__ = "overseas_lab_hr_metrics"
    __table_args__ = (
        UniqueConstraint("category", "year", "version_code", "lab_name", name="uq_overseas_lab_hr_metrics_key"),
        CheckConstraint(YYYYMM_CHECK, name="ck_overseas_lab_hr_metrics_yyyymm"),
        CheckConstraint(HR_VERSION_CODE_CHECK, name="ck_overseas_lab_hr_metrics_version_code"),
        {
            "comment": "해외연구소 연구소별 임금인상률 · 인력 기준값(버전 × 연구소 1행). category로 "
            "임금인상률 | 인력을 가르고, 버전 정보(년 · 월 · 버전코드 · 버전명)는 행마다 같이 싣는다."
        },
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    year: Mapped[int] = mapped_column(SmallInteger, comment="기준 연도 (2026)")
    yyyymm: Mapped[int] = mapped_column(
        Integer, comment="이 버전이 저장된 편성 기준연월 YYYYMM 정수. 이 달에만 고칠 수 있다(지난 달 버전은 조회 전용)"
    )
    category: Mapped[str] = mapped_column(
        String(20), comment="구분. common_codes(group_code='OVERSEAS_LAB_HR_METRIC')의 code 값 (wage_rate | headcount)"
    )
    version_code: Mapped[str] = mapped_column(
        String(10), comment='차수 "V01", "V02" … "V99" 서버가 매긴다. 구분 · 연도마다 따로 세고 해가 바뀌면 V01부터 다시. (구분, 연도, 버전코드)가 같은 행들이 버전 하나다'
    )
    version_name: Mapped[str] = mapped_column(String(100), comment="버전명 (사용자 입력)")
    # 연구소는 연구소 목록(overseas_labs)과 맞춰 보지 않는다 — 엑셀에 적힌 이름을 그대로 둔다. 이 표는
    # 연구소 목록에 없는 단위(합쳐 부르는 이름 등)로도 올라오므로 코드로 묶으면 붙여넣기가 막힌다.
    lab_name: Mapped[str] = mapped_column(String(100), comment="연구소명 (엑셀에 적힌 그대로, 연구소 목록과 대조하지 않는다)")
    sort_order: Mapped[int] = mapped_column(SmallInteger, default=0, comment="버전 안에서의 행 순서 (붙여넣은 순서)")
    # 값 세 칸 — 화면 표 "연구소 | 전년도 | 경영계획 | 당해년도" 그대로. 임금인상률은 % 숫자(3.5 = 3.5%),
    # 인력은 명. 비어 있으면 NULL이다(0과 다르다 — 평균 · 합계에서 빠진다).
    prev_year: Mapped[float | None] = mapped_column(Numeric(18, 4), comment="전년도 값 (임금인상률 % | 인력 명). 빈칸은 NULL")
    plan: Mapped[float | None] = mapped_column(Numeric(18, 4), comment="경영계획 값 (임금인상률 % | 인력 명). 빈칸은 NULL")
    cur_year: Mapped[float | None] = mapped_column(Numeric(18, 4), comment="당해년도 값 (임금인상률 % | 인력 명). 빈칸은 NULL")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), comment="등록일시"
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), comment="수정일시"
    )


class OverseasExtraSheet(Base):
    """[업로드 양식 관리]의 [+ 시트 추가]로 만든 자유 양식 시트. 비용 · 증감사유 · 외주용역처럼 정해진
    칸이 없고, 머리글(columns)만 정해 양식에 시트로 붙인다. 올리면 연구소별로 시트를 원문 그대로 저장해
    취합 화면의 추가 탭에서 본다 — 집계 · 증감분석 계산에는 쓰지 않는다.

    시트는 만든 달(from_yyyymm)부터 그 뒤 달 양식에 붙는다. 삭제하면 지운 달(to_yyyymm)부터 빠지고
    지난달 양식 · 올린 값은 그대로 남는다(계정 계층과 같은 '편성 중인 달부터' 규칙)."""

    __tablename__ = "overseas_extra_sheets"
    __table_args__ = (
        CheckConstraint("from_yyyymm / 100 BETWEEN 2000 AND 2999 AND from_yyyymm % 100 BETWEEN 1 AND 12",
                        name="ck_overseas_extra_sheets_from_yyyymm"),
        CheckConstraint("to_yyyymm IS NULL OR to_yyyymm > from_yyyymm", name="ck_overseas_extra_sheets_to_yyyymm"),
        {"comment": "해외연구소 업로드 양식의 추가 시트(자유 양식). 값은 overseas_extra_sheet_data."},
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    sheet_name: Mapped[str] = mapped_column(String(31), comment="엑셀 시트명(31자까지). 업로드 때 이 이름으로 시트를 찾는다")
    columns: Mapped[list] = mapped_column(JSONB, default=list, comment="양식 머리글(문자열 배열)")
    sort_order: Mapped[int] = mapped_column(SmallInteger, default=0, comment="양식 · 탭 순서")
    from_yyyymm: Mapped[int] = mapped_column(Integer, comment="이 시트가 붙기 시작하는 편성 기준연월 YYYYMM(만든 달)")
    to_yyyymm: Mapped[int | None] = mapped_column(
        Integer, nullable=True, comment="이 달부터 빠진다(삭제한 달). NULL이면 계속 쓴다"
    )


class OverseasFormCol(Base):
    """[업로드 양식 관리] › [+ 열 추가]로 비용 시트 양식에 붙인 열 — 비고 오른쪽에 머리글로 나간다. 연구소가 채워
    올리면 업로드 추가 열(extra_cols)로 들어온다. 만든 달(from_yyyymm)부터 양식에 붙고, 지우면 지운 달(to_yyyymm)부터
    빠진다. 이미 올린 칸 값은 지우지 않는다."""

    __tablename__ = "overseas_form_cols"
    __table_args__ = (
        CheckConstraint("from_yyyymm / 100 BETWEEN 2000 AND 2999 AND from_yyyymm % 100 BETWEEN 1 AND 12",
                        name="ck_overseas_form_cols_from_yyyymm"),
        CheckConstraint("to_yyyymm IS NULL OR to_yyyymm > from_yyyymm", name="ck_overseas_form_cols_to_yyyymm"),
        {"comment": "해외연구소 비용 시트 양식에 붙인 열(비고 오른쪽). 값은 업로드 추가 열로 들어온다."},
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    label: Mapped[str] = mapped_column(String(60), comment="열 머리글. 업로드 때 이 글자로 열을 찾는다")
    sort_order: Mapped[int] = mapped_column(SmallInteger, default=0, comment="양식 열 순서")
    from_yyyymm: Mapped[int] = mapped_column(Integer, comment="이 열이 붙기 시작하는 편성 기준연월 YYYYMM(만든 달)")
    to_yyyymm: Mapped[int | None] = mapped_column(
        Integer, nullable=True, comment="이 달부터 빠진다(삭제한 달). NULL이면 계속 쓴다"
    )


class OverseasExtraSheetData(Base):
    """추가 시트에 연구소가 올린 값 — 시트 한 장을 원문 그대로(행 × 칸 문자열/숫자) 담는다.
    (시트, 연구소, 버전) 하나당 1건이고, 다시 올리면 통째로 바꾼다. 경영계획 자리는 외주용역과 같다
    (version_type=plan, yyyymm=계획 연도*100+1, version_code=차수)."""

    __tablename__ = "overseas_extra_sheet_data"
    __table_args__ = (
        UniqueConstraint("sheet_id", "lab_code", "version_type", "yyyymm", "version_code",
                         name="uq_overseas_extra_sheet_data_key"),
        CheckConstraint(YYYYMM_CHECK, name="ck_overseas_extra_sheet_data_yyyymm_format"),
        CheckConstraint(UPLOAD_VERSION_TYPE_CHECK, name="ck_overseas_extra_sheet_data_version_type"),
        CheckConstraint(PLAN_VERSION_CODE_CHECK, name="ck_overseas_extra_sheet_data_version_code"),
        CheckConstraint(PLAN_YYYYMM_CHECK, name="ck_overseas_extra_sheet_data_plan_yyyymm"),
        {"comment": "해외연구소 추가 시트 업로드 값(시트×연구소×버전, 원문 그대로)."},
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    sheet_id: Mapped[int] = mapped_column(
        ForeignKey("overseas_extra_sheets.id", ondelete="CASCADE"), comment="overseas_extra_sheets.id"
    )
    lab_code: Mapped[str] = mapped_column(String(10), comment="연구소 코드(overseas_labs.lab_code, 파트 없이)")
    version_type: Mapped[str] = mapped_column(String(10), comment="forecast(속보) | actual(실적) | plan(경영계획)")
    yyyymm: Mapped[int] = mapped_column(Integer, comment="편성 기준연월 YYYYMM. 경영계획은 계획 연도*100+1")
    version_code: Mapped[str] = mapped_column(
        String(4), default="", server_default=text("''"), comment=VERSION_CODE_COMMENT
    )
    grid: Mapped[list] = mapped_column(JSONB, default=list, comment="시트 원문(행 배열, 각 행은 칸 배열). 첫 줄이 머리글")
    source_file: Mapped[str] = mapped_column(String(255), default="", comment="업로드한 원본 파일명")
    uploaded_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), comment="마지막으로 올린 시각"
    )
