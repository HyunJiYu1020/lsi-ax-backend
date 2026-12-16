"""실적결산 · 전표매핑 테이블 — ERP 전표를 받아(1단계 취합) 계정별 편성 양식에 붙이는(2단계 가공)
과정의 저장소.

왜 cost_entries로 안 되는가: cost_entries는 "어느 연구소 어느 달이 얼마"라는 **결과**만 담는다.
결산은 그 결과에 이르는 **근거**가 자료다 — 어떤 전표가 어느 연구소에 붙었고, 누가 AI 추천을
뒤집었고, 무엇을 왜 제외했는지가 남아야 "이 숫자가 왜 이렇게 됐나"를 되짚을 수 있다. 그래서 전표
원본(close_vouchers)과 매핑 판단(close_voucher_maps)을 따로 둔다. 매핑이 끝나면 합계만
cost_entries로 넘어가고, 근거는 여기 남는다.

전표는 **다시 온다**. ERP가 같은 달 전표를 재전송하면(전기 취소·추가 전표) 담당자가 지난번에
손으로 고친 매핑이 날아가면 안 된다 — 그래서 매핑을 전표 행과 같은 테이블에 두지 않고
(전표번호·라인) 키로 가리키는 별도 테이블에 둔다. 전표를 지우고 다시 넣어도 매핑은 그대로
붙는다(close_voucher_maps.voucher_no/line_no는 FK가 아니라 논리 키다).

해외연구소가 특별한 점: 다른 계정은 전표의 코스트센터가 곧 편성 단위(부서)지만, 해외연구소 전표는
**과제코드 단위**로 떨어진다. 과제는 연구소가 여러 개 걸릴 수도 있고 연구소 이름이 적요에만 있을
수도 있어서, 매핑 단위(scope_key)가 연구소(overseas_labs.pk)가 된다.
"""

from datetime import date, datetime

from sqlalchemy import (
    Boolean,
    false,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    SmallInteger,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db.session import Base
from app.shared.models.common import YYYYMM_CHECK


class CloseVoucher(Base):
    """ERP 전표 한 줄(전표번호×라인). 받은 모양 그대로 담고 고치지 않는다.

    금액을 여기서 조정하지 않는 게 중요하다 — 화면에서 "저장"하는 건 매핑(어디에 붙일지)이지
    금액이 아니다. 엑셀 다운로드가 원래 금액을 내려야 ERP와 맞춰볼 수 있다(공통 RULE: 원본 보관).

    account_key는 분류 **결과**다(부서코드 + 비용계정 → 19개 계정 중 하나). 빈 문자열이면 미분류이고,
    그건 오류가 아니라 "기준정보에 아직 없는 조합"이라는 뜻이다 — 화면이 알림으로 띄우고 담당자가
    전표 분류 조건(close_account_criteria)을 고치거나 직접 지정한다.
    """

    __tablename__ = "close_vouchers"
    __table_args__ = (
        UniqueConstraint("yyyymm", "voucher_no", "line_no", name="uq_close_vouchers_key"),
        Index("ix_close_vouchers_period_account", "yyyymm", "account_key"),
        CheckConstraint(YYYYMM_CHECK, name="ck_close_vouchers_yyyymm_format"),
        {
            "comment": "ERP 전표: ERP 전표 원본. 수신 값 수정 불가"
        },
    )

    id: Mapped[int] = mapped_column(primary_key=True, comment="고유번호: 자동 증가 번호")
    yyyymm: Mapped[int] = mapped_column(
        Integer, comment="결산 연월: 결산 귀속 월. 전기일과 별개 (예: 202609)"
    )
    voucher_no: Mapped[str] = mapped_column(String(20), comment="전표번호")
    line_no: Mapped[int] = mapped_column(SmallInteger, default=1, comment="전표 줄 번호: 전표 1건에 여러 줄 가능")
    posted_on: Mapped[date | None] = mapped_column(Date, comment="전기일: 결산 연월과 다를 수 있음")
    account_code: Mapped[str] = mapped_column(String(20), default="", comment="ERP 계정코드 (예: 53840100)")
    account_name: Mapped[str] = mapped_column(String(100), default="", comment="ERP 계정명")
    cost_center: Mapped[str] = mapped_column(String(20), default="", comment="부서코드: Cost Center")
    cost_center_name: Mapped[str] = mapped_column(String(100), default="", comment="부서명")
    project_code: Mapped[str] = mapped_column(
        String(40), default="", comment="과제코드: WBS"
    )
    vendor: Mapped[str] = mapped_column(String(100), default="", comment="거래처명")
    text: Mapped[str] = mapped_column(Text, default="", comment="적요")
    currency: Mapped[str] = mapped_column(String(3), default="KRW", comment="거래 통화")
    fc_amount: Mapped[float] = mapped_column(Numeric(18, 2), default=0, comment="거래통화 금액")
    krw_amount: Mapped[float] = mapped_column(Numeric(18, 0), default=0, comment="원화 금액: 집계 기준 금액")
    ref_no: Mapped[str] = mapped_column(String(40), default="", comment="품의번호")
    # ERP 전표 양식(v2)의 나머지 열. 서버에도 담아야 "User Name이 ~인 전표" 같은 분류 조건을
    # 서버가 볼 수 있다(브라우저에서만 걸리면 안 된다).
    # 전부 ERP가 주는 값 그대로이고 비어 올 수 있어 빈 문자열이 기본이다.
    samsung_doc_no: Mapped[str] = mapped_column(String(40), default="", comment="삼성 문서번호: Samsung Document Number")
    business: Mapped[str] = mapped_column(String(20), default="", comment="사업 구분: ERP의 Business 칸 (예: GE01)")
    doc_type: Mapped[str] = mapped_column(String(10), default="", comment="전표 유형: ERP의 Document type 칸 (예: BN)")
    job_category: Mapped[str] = mapped_column(String(20), default="", comment="직무 구분: ERP의 Job Category 칸 (예: AAA)")
    local_currency: Mapped[str] = mapped_column(String(3), default="", comment="현지 통화: 보통 KRW")
    user_name: Mapped[str] = mapped_column(String(60), default="", comment="전표 입력자")
    doc_date: Mapped[date | None] = mapped_column(Date, comment="전표일: 전기일과 다를 수 있음")
    functional_area: Mapped[str] = mapped_column(String(10), default="", comment="기능 영역: ERP의 Functional Area 칸 (예: 6000)")
    customer: Mapped[str] = mapped_column(String(100), default="", comment="고객: ERP의 Customer 칸. 거래처와 별개")
    ver: Mapped[str] = mapped_column(String(10), default="", comment="Ver: ERP의 Ver 칸")
    assignment: Mapped[str] = mapped_column(
        String(60), default="",
        comment="지정: ERP의 Assignment 칸",
        )
    account_key: Mapped[str] = mapped_column(
        String(32), default="", index=True, comment="분류된 비용계정: 빈칸은 미분류"
    )
    classify_by: Mapped[str] = mapped_column(
        String(10), default="", comment="분류 방법: rule = 부서+비용계정, account = 비용계정만, user = 직접 지정"
    )
    classify_note: Mapped[str] = mapped_column(String(200), default="", comment="분류 근거")
    source_file: Mapped[str] = mapped_column(String(255), default="", comment="파일명: ERP 직접 수신 시 'ERP I/F'")
    received_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), comment="받은 시각: 재수신 시 갱신"
    )


class CloseVoucherMap(Base):
    """전표 한 줄의 매핑 판단 — 어디에 붙일지, 제외할지, 다른 계정으로 이관할지.

    전표와 테이블을 가른 이유는 **재수신**이다. ERP가 같은 달을 다시 보내면 close_vouchers는 지우고
    다시 넣지만, 담당자가 고친 매핑은 그대로 남아야 한다(공통 RULE: 전표 재수신 시 기존 매핑 유지,
    신규만 매칭). 그래서 이 테이블은 전표 id가 아니라 (연월·전표번호·라인)을 키로 쓴다.

    decided_by가 셋인 이유: ai는 AI 1차 추천 그대로, rule은 담당자가 승인한 규칙(close_match_rules)이
    자동 적용된 것, user는 담당자가 직접 고른 것이다. AI 다시 매칭은 ai만 덮어쓰고 user는 건드리지
    않는다 — 사람이 판단한 걸 기계가 되돌리면 같은 수정을 매달 다시 해야 한다.

    excluded와 scope_key는 서로 배타적이다. 제외는 "이 전표는 해외연구소 실적이 아니다"라는 판단이라
    (NRE 공용 부서코드 중 적요에 CP가 없는 전표) 어느 연구소에도 붙지 않는다. 다만 지우지는 않는다 —
    제외분 합계를 보여줘야 전표 총액과 집계가 맞는지 확인할 수 있다.

    transferred_to는 "이 전표는 다른 계정 것"이라는 판단이다. 옮긴 쪽에는 '이관 보냄', 받은 쪽에는
    '이관 받음'으로 보여줘야 양쪽 담당자가 같은 전표를 두 번 세지 않는다.
    """

    __tablename__ = "close_voucher_maps"
    __table_args__ = (
        UniqueConstraint("yyyymm", "voucher_no", "line_no", name="uq_close_voucher_maps_key"),
        CheckConstraint(YYYYMM_CHECK, name="ck_close_voucher_maps_yyyymm_format"),
        CheckConstraint(
            "decided_by IN ('ai', 'rule', 'user')", name="ck_close_voucher_maps_decided_by"
        ),
        CheckConstraint(
            "confidence IN ('high', 'mid', 'low', '')", name="ck_close_voucher_maps_confidence"
        ),
        CheckConstraint("NOT (excluded AND scope_key <> '')", name="ck_close_voucher_maps_excluded_no_scope"),
        {
            "comment": "전표 매핑 결과: 전표 줄별 매핑 결과"
        },
    )

    id: Mapped[int] = mapped_column(primary_key=True, comment="고유번호: 자동 증가 번호")
    yyyymm: Mapped[int] = mapped_column(Integer, comment="결산 연월 (예: 202609)")
    voucher_no: Mapped[str] = mapped_column(String(20), comment="전표번호: close_vouchers와 같은 값")
    line_no: Mapped[int] = mapped_column(SmallInteger, default=1, comment="전표 줄 번호")
    account_key: Mapped[str] = mapped_column(String(32), default="", comment="비용계정: 이관한 전표는 이관받은 계정")
    scope_key: Mapped[str] = mapped_column(
        String(50),
        default="",
        comment="붙일 곳: 해외연구소는 연구소 코드, 부서별 계정은 부서코드. 빈칸은 미매핑",
    )
    decided_by: Mapped[str] = mapped_column(
        String(4), default="ai", comment="정한 주체: ai = AI 추천, rule = 규칙, user = 담당자"
    )
    confidence: Mapped[str] = mapped_column(
        String(4), default="", comment="AI 확신 정도: high, mid, low. 담당자 직접 선택 시 빈칸"
    )
    reason: Mapped[str] = mapped_column(String(200), default="", comment="매핑 근거")
    excluded: Mapped[bool] = mapped_column(
        Boolean, default=False, comment="제외 여부: true = 연구소 매핑 제외, 제외 합계에만 포함"
    )
    exclude_reason: Mapped[str] = mapped_column(String(200), default="", comment="제외 사유")
    transferred_to: Mapped[str] = mapped_column(
        String(32), default="", comment="넘긴 계정: 전표를 이관받은 계정"
    )
    transferred_from: Mapped[str] = mapped_column(
        String(32), default="", comment="넘겨준 계정: 전표를 이관한 원래 계정"
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), comment="수정 시각"
    )


class CloseMatchRule(Base):
    """담당자가 승인한 매칭 규칙 — "앞으로도 이렇게" 한 번 답하면 다음 달부터 자동 적용된다.

    왜 필요한가: 같은 거래처·같은 과제가 매달 똑같이 온다. AI가 매번 '중간' 신뢰도로 추천하고
    담당자가 매번 같은 연구소로 고치면, 그 수정은 담당자의 머릿속에만 남는다. 두 번 이상 같은 수정을
    하면 화면이 "앞으로 이렇게 할까요?"를 묻고, 승인한 것만 여기 남겨 다음부터는 rule로 자동 적용한다
    (carry_defs가 파생 행 유지를 한 번 묻고 남기는 것과 같은 방식).

    자동으로 규칙을 만들지 않는 이유: 한 달만 예외로 옮긴 전표(그 달에만 다른 연구소가 부담한 비용)도
    두 번 고치면 반복으로 보인다. 규칙이 되면 다음 달에 조용히 틀린 곳으로 붙어서, 틀렸다는 걸
    아무도 모른다.

    match_field가 여럿인 이유: 단서가 전표마다 다르다. 거래처가 분명한 전표는 vendor로, 연구소
    이름이 적요에만 있는 전표는 text로, 과제 단위로 딱 나뉘는 전표는 project로, 구분을 ERP 지정
    필드에만 적어 보내는 전표는 assignment로 걸어야 한다.

    비교 방법(match_op)을 따로 둔 이유: 같은 필드라도 걸고 싶은 방식이 다르다. "CP는 지정 필드가
    'CP-'로 시작하는 것"은 starts_with여야 하고, 'CP-2026-01'을 equals로 걸면 다음 과제번호에는
    안 걸린다. 반대로 contains로 걸면 'NON-CP-'까지 걸린다.

    거절(rejected)도 저장한다 — 담당자가 제안에 [닫기]를 누른 것도 판단이라서, 안 남기면 다음
    조회에 같은 제안이 다시 뜬다(row_aliases가 "별개 행이다"를 저장하는 것과 같은 이유).
    """

    __tablename__ = "close_match_rules"
    __table_args__ = (
        UniqueConstraint("account_key", "match_field", "match_value", name="uq_close_match_rules_key"),
        CheckConstraint(
        "match_field IN ('vendor', 'text', 'cost_center', 'project', 'assignment')",
        name="ck_close_match_rules_match_field",
        ),
        CheckConstraint(
        "match_op IN ('', 'equals', 'contains', 'starts_with')", name="ck_close_match_rules_match_op"
        ),
        {
            "comment": "전표 매핑 규칙: 담당자 승인 자동 매핑 규칙"
        },
    )

    id: Mapped[int] = mapped_column(primary_key=True, comment="고유번호: 자동 증가 번호")
    account_key: Mapped[str] = mapped_column(String(32), comment="비용계정: accounts의 계정 코드 (예: overseas = 해외연구소)")
    match_field: Mapped[str] = mapped_column(
        String(12),
        comment="비교할 전표 칸: vendor = 거래처, text = 적요, cost_center = 부서, project = 과제, assignment = 지정",
    )
    match_value: Mapped[str] = mapped_column(String(100), comment="비교할 값")
    match_op: Mapped[str] = mapped_column(
        String(12), default="",
        comment="비교 방법: equals = 같음, contains = 포함, starts_with = ~로 시작. 빈칸은 적요만 포함, 나머지는 같음",
        )
    scope_key: Mapped[str] = mapped_column(
        String(50), default="", comment="붙일 곳: 해외연구소는 연구소 코드 (예: SARC:CPU)"
    )
    excluded: Mapped[bool] = mapped_column(Boolean, default=False, comment="제외 규칙 여부: true = 조건에 맞는 전표 제외")
    hit_count: Mapped[int] = mapped_column(
        SmallInteger, default=0, comment="반복 수정 횟수: 규칙 생성 전 같은 수정의 반복 횟수"
    )
    note: Mapped[str] = mapped_column(String(200), default="", comment="규칙 설명")
    rejected: Mapped[bool] = mapped_column(
        Boolean, default=False,
        comment="거절 여부: true = 담당자가 거절한 제안. 적용·재제안 제외",
        )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), comment="등록 시각")



class CloseAccountStage(Base):
    """계정 하나의 그 달 결산 상태 — 매핑을 끝냈는지, 언제 끝냈는지.

    versions / version_account_status와 다른 층이다. 그쪽은 "편성 버전의 계정이 확정됐는지"를 담고,
    이쪽은 "결산 전표 매핑이 끝났는지"를 담는다. 대부분의 계정은 둘이 같이 끝나지만 **해외연구소는
    다르다** — 전표 매핑이 끝나도 그건 1차(ERP 약식)일 뿐이고, 계정 완료는 PL이 나온 뒤 실적
    시뮬레이션 화면의 [확정]으로만 된다. 그래서 여기서 '1차 완료'까지만 표시하고 계정 완료는
    건드리지 않는다(first_done_at이 그 1차 완료 시각이다).

    "1차 완료"의 진실은 mapping_done 하나다 — 같은 사실을 두 테이블이 나눠 들면 한쪽만 바뀌었을 때
    [1차 분석] 탭은 열렸는데 값이 없는 상태가 된다.
    """

    __tablename__ = "close_account_stages"
    __table_args__ = (
        UniqueConstraint("yyyymm", "account_key", name="uq_close_account_stages_key"),
        CheckConstraint(YYYYMM_CHECK, name="ck_close_account_stages_yyyymm_format"),
        {
            "comment": "계정별 결산 상태: 월별 계정 전표 매핑 상태"
        },
    )

    id: Mapped[int] = mapped_column(primary_key=True, comment="고유번호: 자동 증가 번호")
    yyyymm: Mapped[int] = mapped_column(Integer, comment="결산 연월 (예: 202609)")
    account_key: Mapped[str] = mapped_column(String(32), comment="비용계정: accounts의 계정 코드 (예: overseas = 해외연구소)")
    mapping_done: Mapped[bool] = mapped_column(
        Boolean, default=False, comment="매핑 완료 여부: 해외연구소는 1차 완료 여부"
    )
    first_done_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), comment="매핑 완료 시각: 완료 취소 시 빈칸"
    )
    note: Mapped[str] = mapped_column(String(200), default="", comment="완료 메모 (예: 미매핑 3건 남김)")
    first_locked: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default=false(),
        comment="1차 고정 여부: true = 1차 금액·사유 수정 불가",
    )
    first_locked_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), comment="1차 고정 시각: 고정 해제 시 빈칸"
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), comment="수정 시각"
    )


class CloseAccountCriterion(Base):
    """1단계 분류 조건 한 줄 — "어떤 전표가 이 계정인가".

    (부서코드 × 비용계정) 한 쌍짜리 표로 두지 않는 이유: 실제
    요구는 "Cost Center가 19개 중 하나" · "적요에 'CP'가 없음" · "Assignment가 'CP-'로 시작" 처럼
    값이 여러 개이고 비교 방식이 여러 가지이며, 둘 이상을 **동시에** 만족해야 하는 경우가 있다.

    2단이다: **group_no가 같은 줄끼리 AND, 다른 group_no끼리 OR.** 한 계정이 "코스트센터가 A..S 중
    하나이고 동시에 계정코드가 X"로도 갈리고, 그와 무관하게 "계정코드가 Y면 그냥 이 계정"으로도
    갈리기 때문이다. 한 단으로 두면 둘 중 하나를 포기해야 한다.

    match_values가 JSONB 배열인 이유: 값이 19개짜리 목록이다. 행으로 쪼개면 "이 19개는 한 조건"이라는
    사실이 사라져서 AND 묶음을 복원할 수 없다(sheet_rows.data · cost_entries.formula가 같은 이유로
    JSONB다). 긍정 연산자는 목록에 **하나라도** 맞으면 참(OR), 부정은 **전부** 아니어야 참이다 —
    부정을 값마다 적용하면 값이 둘 이상인 조건이 언제나 참이 된다(드모르간).

    ref_* 는 "무엇을 보고 값을 골랐는지"의 기록이고 매칭에는 쓰이지 않는다. 기준정보에서 골라 넣은
    뒤 그 기준정보가 바뀌어도 match_values는 그대로여서 지난 분류 기준이 소급해서 흔들리지 않는다 —
    버전 스냅샷(mst_cost_element_snapshots)과 같은 방침이다.
    """

    __tablename__ = "close_account_criteria"
    __table_args__ = (
        UniqueConstraint("account_key", "group_no", "seq", name="uq_close_account_criteria_key"),
        Index("ix_close_account_criteria_account", "account_key", "group_no", "seq"),
        CheckConstraint(
            "match_op IN ('equals', 'contains')", name="ck_close_account_criteria_match_op"
        ),
        CheckConstraint(
            "ref_filter_op IN ('', 'equals', 'contains')", name="ck_close_account_criteria_ref_filter_op"
        ),
        CheckConstraint("group_no >= 0 AND seq >= 0", name="ck_close_account_criteria_order"),
        {
            "comment": "전표 분류 조건: 전표의 비용계정 분류 조건"
        },
    )

    id: Mapped[int] = mapped_column(primary_key=True, comment="고유번호: 자동 증가 번호")
    account_key: Mapped[str] = mapped_column(
        String(32), ForeignKey("accounts.key"), comment="보낼 비용계정: 조건에 맞는 전표의 비용계정"
    )
    group_no: Mapped[int] = mapped_column(
        SmallInteger, default=0, comment="조건 묶음 번호: 같은 번호끼리 AND, 다른 번호끼리 OR"
    )
    seq: Mapped[int] = mapped_column(SmallInteger, default=0, comment="묶음 안 순서")
    voucher_field: Mapped[str] = mapped_column(
        String(20),
        comment="비교할 전표 칸: close_vouchers의 컬럼명 (예: cost_center)",
    )
    match_op: Mapped[str] = mapped_column(
        String(12), default="equals",
        comment="비교 방법: equals = 같음, contains = 포함",
    )
    negate: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default=false(),
        comment="반대로 적용: true = '같지 않음' 또는 '포함하지 않음'",
    )
    match_values: Mapped[list] = mapped_column(
        JSONB, default=list, comment="비교할 값 목록: 빈 목록은 조건 미적용"
    )
    ref_table: Mapped[str] = mapped_column(
        String(12), default="",
        comment="값을 고른 기준정보: acct = 비용계정, dept = 부서코드, prod = 제품정보, osDrop = PLM 과제. 빈칸은 직접 입력",
    )
    ref_filter_col: Mapped[str] = mapped_column(
        String(20), default="", comment="고를 때 거른 칸: 기준정보에서 값 선택 시 사용한 필터 칸"
    )
    ref_filter_text: Mapped[str] = mapped_column(String(100), default="", comment="고를 때 거른 글자 (예: 해외법인)")
    ref_filter_op: Mapped[str] = mapped_column(
        String(12), default="", comment="거른 방법: contains = 포함"
    )
    ref_filter_negate: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false(), comment="거르기 반대로 적용")
    note: Mapped[str] = mapped_column(String(200), default="", comment="조건 설명: 조건 설정 이유")
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), comment="수정 시각"
    )
