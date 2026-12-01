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


class CloseVoucher(Base):
    """ERP 전표 한 줄(전표번호×라인). 받은 모양 그대로 담고 고치지 않는다.

    금액을 여기서 조정하지 않는 게 중요하다 — 화면에서 "저장"하는 건 매핑(어디에 붙일지)이지
    금액이 아니다. 엑셀 다운로드가 원래 금액을 내려야 ERP와 맞춰볼 수 있다(공통 RULE: 원본 보관).

    account_key는 분류 **결과**다(부서코드 + 비용계정 → 19개 계정 중 하나). 빈 문자열이면 미분류이고,
    그건 오류가 아니라 "기준정보에 아직 없는 조합"이라는 뜻이다 — 화면이 알림으로 띄우고 담당자가
    기준정보(close_dept_rules)를 고치거나 직접 지정한다.
    """

    __tablename__ = "close_vouchers"
    __table_args__ = (
        UniqueConstraint("basis_year", "basis_month", "voucher_no", "line_no", name="uq_close_vouchers_key"),
        Index("ix_close_vouchers_period_account", "basis_year", "basis_month", "account_key"),
        CheckConstraint("basis_month BETWEEN 1 AND 12", name="ck_close_vouchers_basis_month"),
        {
            "comment": "실적결산 ERP 전표 라인(연월×전표번호×라인). 받은 값은 고치지 않고, 분류 결과"
            "(account_key)만 채운다. 매핑 판단은 close_voucher_maps에 따로 둔다."
        },
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    basis_year: Mapped[int] = mapped_column(SmallInteger, comment="결산 대상 연도(전기일이 아니라 결산 귀속 연도)")
    basis_month: Mapped[int] = mapped_column(SmallInteger, comment="결산 대상 월(1~12)")
    voucher_no: Mapped[str] = mapped_column(String(20), comment="ERP 전표번호")
    line_no: Mapped[int] = mapped_column(SmallInteger, default=1, comment="전표 안의 라인 번호(한 전표가 여러 줄로 온다)")
    posted_on: Mapped[date | None] = mapped_column(Date, comment="전기일. 결산 귀속월과 다를 수 있어 따로 담는다")
    account_code: Mapped[str] = mapped_column(String(20), default="", comment="ERP 비용계정 코드(53840100 등)")
    account_name: Mapped[str] = mapped_column(String(100), default="", comment="ERP 비용계정명")
    cost_center: Mapped[str] = mapped_column(String(20), default="", comment="코스트센터(부서코드)")
    cost_center_name: Mapped[str] = mapped_column(String(100), default="", comment="부서명")
    project_code: Mapped[str] = mapped_column(
        String(40), default="", comment="과제코드(WBS). 해외연구소 전표는 이 단위로 떨어져서 연구소 매핑의 주 단서다"
    )
    vendor: Mapped[str] = mapped_column(String(100), default="", comment="거래처명. AI 매칭의 가장 강한 단서")
    text: Mapped[str] = mapped_column(Text, default="", comment="적요. 연구소 이름·CP 표시가 여기만 있는 전표가 있다")
    currency: Mapped[str] = mapped_column(String(3), default="KRW", comment="거래 통화")
    fc_amount: Mapped[float] = mapped_column(Numeric(18, 2), default=0, comment="거래통화 금액(원본)")
    krw_amount: Mapped[float] = mapped_column(Numeric(18, 0), default=0, comment="원화 금액(원본). 집계·다운로드가 쓰는 값")
    ref_no: Mapped[str] = mapped_column(String(40), default="", comment="품의번호")
    # ERP 전표 양식(v2)의 나머지 열. 서버에도 담아야 "User Name이 ~인 전표" 같은 분류 조건을
    # 서버가 볼 수 있다(브라우저에서만 걸리면 안 된다).
    # 전부 ERP가 주는 값 그대로이고 비어 올 수 있어 빈 문자열이 기본이다.
    samsung_doc_no: Mapped[str] = mapped_column(String(40), default="", comment="Samsung Document Number")
    business: Mapped[str] = mapped_column(String(20), default="", comment="Business(GE01 등)")
    doc_type: Mapped[str] = mapped_column(String(10), default="", comment="Document type(BN 등)")
    job_category: Mapped[str] = mapped_column(String(20), default="", comment="Job Category(AAA 등)")
    local_currency: Mapped[str] = mapped_column(String(3), default="", comment="Local Currency(보통 KRW)")
    user_name: Mapped[str] = mapped_column(String(60), default="", comment="User Name(전표 입력자)")
    doc_date: Mapped[date | None] = mapped_column(Date, comment="Document Date. 전기일(posted_on)과 다를 수 있다")
    functional_area: Mapped[str] = mapped_column(String(10), default="", comment="Functional Area(6000 등)")
    customer: Mapped[str] = mapped_column(String(100), default="", comment="Customer(거래처와 별개 칸)")
    ver: Mapped[str] = mapped_column(String(10), default="", comment="Ver")
    assignment: Mapped[str] = mapped_column(
        String(60), default="",
        comment='ERP 지정(Assignment) 필드. 연구소·CP 구분을 여기에만 적어 보내는 전표가 있어 '
        '매칭 규칙의 단서로 쓴다(close_match_rules.match_field="assignment"). ERP가 안 주면 빈 문자열',
        )
    account_key: Mapped[str] = mapped_column(
        String(32), default="", index=True, comment="자동 분류된 19개 계정 key(overseas 등). 빈 문자열이면 미분류"
    )
    classify_by: Mapped[str] = mapped_column(
        String(10), default="", comment="분류 근거: rule(부서코드+비용계정 기준정보) | account(비용계정만) | user(직접 지정)"
    )
    classify_note: Mapped[str] = mapped_column(String(200), default="", comment="분류 근거 설명(화면에 그대로 보여준다)")
    source_file: Mapped[str] = mapped_column(String(255), default="", comment="업로드 파일명. ERP I/F로 받으면 'ERP I/F'")
    received_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), comment="이 전표를 받은 시각(재수신하면 갱신된다)"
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
        UniqueConstraint("basis_year", "basis_month", "voucher_no", "line_no", name="uq_close_voucher_maps_key"),
        CheckConstraint(
            "decided_by IN ('ai', 'rule', 'user')", name="ck_close_voucher_maps_decided_by"
        ),
        CheckConstraint(
            "confidence IN ('high', 'mid', 'low', '')", name="ck_close_voucher_maps_confidence"
        ),
        CheckConstraint("NOT (excluded AND scope_key <> '')", name="ck_close_voucher_maps_excluded_no_scope"),
        {
            "comment": "전표 한 줄의 매핑 판단(붙일 곳·제외·이관). 전표와 테이블을 갈라 ERP 재수신에도 "
            "담당자 수정이 살아남게 한다 — 키가 전표 id가 아니라 (연월·전표번호·라인)이다."
        },
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    basis_year: Mapped[int] = mapped_column(SmallInteger, comment="결산 대상 연도")
    basis_month: Mapped[int] = mapped_column(SmallInteger, comment="결산 대상 월(1~12)")
    voucher_no: Mapped[str] = mapped_column(String(20), comment="ERP 전표번호(close_vouchers와 같은 값, FK는 아니다)")
    line_no: Mapped[int] = mapped_column(SmallInteger, default=1, comment="전표 라인 번호")
    account_key: Mapped[str] = mapped_column(String(32), default="", comment="이 매핑이 속한 계정 key(이관 후에는 받은 계정)")
    scope_key: Mapped[str] = mapped_column(
        String(50),
        default="",
        comment="붙일 곳. 해외연구소는 overseas_labs.pk(\"SARC:CPU\"), 부서별 계정은 코스트센터. 빈 문자열이면 미매핑",
    )
    decided_by: Mapped[str] = mapped_column(
        String(4), default="ai", comment="ai(AI 1차) | rule(승인된 규칙 자동 적용) | user(담당자 직접)"
    )
    confidence: Mapped[str] = mapped_column(
        String(4), default="", comment="AI 신뢰도 high|mid|low. 담당자가 고른 뒤에는 빈 문자열(신뢰도 개념이 없다)"
    )
    reason: Mapped[str] = mapped_column(String(200), default="", comment="판단 근거 한 줄(화면 'AI 추천 · 근거' 칸)")
    excluded: Mapped[bool] = mapped_column(
        Boolean, default=False, comment="제외 여부. True면 어느 연구소에도 붙지 않지만 제외분 합계로는 보여준다"
    )
    exclude_reason: Mapped[str] = mapped_column(String(200), default="", comment="제외 사유(NRE 공용 · 적요에 CP 없음 등)")
    transferred_to: Mapped[str] = mapped_column(
        String(32), default="", comment="이관 보낸 대상 계정 key. 채워져 있으면 이 계정 집계에서 빠진다"
    )
    transferred_from: Mapped[str] = mapped_column(
        String(32), default="", comment="이관 받은 원래 계정 key. 채워져 있으면 '이관 받음'으로 표시한다"
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), comment="마지막으로 고친 시각"
    )


class CloseMatchRule(Base):
    """담당자가 승인한 매칭 규칙 — "앞으로도 이렇게" 한 번 답하면 다음 달부터 자동 적용된다.

    왜 필요한가: 같은 거래처·같은 과제가 매달 똑같이 온다. AI가 매번 '중간' 신뢰도로 추천하고
    담당자가 매번 같은 연구소로 고치면, 그 수정은 담당자의 머릿속에만 남는다. 두 번 이상 같은 수정을
    하면 화면이 "앞으로 이렇게 할까요?"를 묻고, 승인한 것만 여기 남겨 다음부터는 rule로 자동 적용한다
    (overseas_carry_defs가 파생 행 유지를 한 번 묻고 남기는 것과 같은 방식).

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
            "comment": "담당자가 승인한 전표→편성항목 매칭 규칙. 반복 수정을 감지해 물어보고, 승인한 "
            "것만 남겨 다음 달부터 자동 적용한다(승인 없이 자동 생성하지 않는다)."
        },
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    account_key: Mapped[str] = mapped_column(String(32), comment="이 규칙이 적용되는 계정 key(overseas 등)")
    match_field: Mapped[str] = mapped_column(
        String(12),
        comment="무엇으로 거는지: vendor(거래처) | text(적요) | cost_center(코스트센터) | "
        "project(과제코드) | assignment(ERP 지정 필드)",
    )
    match_value: Mapped[str] = mapped_column(String(100), comment="비교할 값")
    match_op: Mapped[str] = mapped_column(
        String(12), default="",
        comment="비교 방법: equals(같음) | contains(포함) | starts_with(~로 시작). 빈 문자열이면 "
        "필드별 기본값(text는 contains, 나머지는 equals) — 이 컬럼이 생기기 전 규칙이 그 동작이라 "
        "빈 값을 그대로 두고 해석한다(일괄 백필하면 기존 적요 규칙이 '같음'으로 바뀌어 다 어긋난다)",
        )
    scope_key: Mapped[str] = mapped_column(
        String(50), default="", comment="붙일 곳(연구소 pk 등). excluded가 True면 빈 문자열"
    )
    excluded: Mapped[bool] = mapped_column(Boolean, default=False, comment="True면 '이 조건은 제외한다'는 규칙")
    hit_count: Mapped[int] = mapped_column(
        SmallInteger, default=0, comment="규칙을 만들게 한 반복 수정 횟수(화면에 '3번 같은 수정'으로 보여준다)"
    )
    note: Mapped[str] = mapped_column(String(200), default="", comment="규칙 설명. 나중에 왜 만든 규칙인지 알아보려면 필요하다")
    rejected: Mapped[bool] = mapped_column(
        Boolean, default=False,
        comment="True면 담당자가 이 규칙 제안에 [닫기]를 눌렀다는 뜻 — 규칙으로 쓰지 않고(매칭에서 "
        "건너뛴다) 같은 제안을 다시 띄우지 않기 위해 남긴다. row_aliases의 "
        "target_kind='distinct'와 같은 이유다: '아니다'도 사람이 판단한 결과라 안 남기면 매달 다시 묻는다",
        )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), comment="승인한 시각")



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
        UniqueConstraint("basis_year", "basis_month", "account_key", name="uq_close_account_stages_key"),
        {
            "comment": "계정별 결산 전표매핑 상태. 해외연구소는 여기서 '1차 완료'까지만 하고 계정 완료는 "
            "실적 시뮬레이션 [확정]으로만 된다(versions 쪽과 다른 층)."
        },
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    basis_year: Mapped[int] = mapped_column(SmallInteger, comment="결산 대상 연도")
    basis_month: Mapped[int] = mapped_column(SmallInteger, comment="결산 대상 월(1~12)")
    account_key: Mapped[str] = mapped_column(String(32), comment="계정 key")
    mapping_done: Mapped[bool] = mapped_column(
        Boolean, default=False, comment="전표 매핑을 끝냈는지. 해외연구소는 이게 곧 '1차 완료'다"
    )
    first_done_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), comment="매핑 완료(해외연구소는 1차 완료) 시각. 되돌리면 NULL로 지운다"
    )
    note: Mapped[str] = mapped_column(String(200), default="", comment="완료 당시 메모(미매핑 n건 남김 등)")
    first_locked: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default=false(),
        comment="True면 [1차 고정] — 1차 값·사유 쓰기를 거부한다(해제해야 수정 가능). "
        "versions.status와 무관하다: 1차 고정과 버전 확정은 다른 층의 결정이라 1차를 고정해도 "
        "버전은 작성중 그대로다(2차 작업이 남아 있다)",
    )
    first_locked_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), comment="[1차 고정]을 누른 시각. 해제하면 NULL로 지운다"
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), comment="마지막으로 고친 시각"
    )


class CloseAccountCriterion(Base):
    """1단계 분류 조건 한 줄 — "어떤 전표가 이 계정인가".

    close_dept_rules와 가른 이유: 그쪽은 (부서코드 × 비용계정) **한 쌍**밖에 못 담는다. 그런데 실제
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
            "comment": "1단계 전표 분류 조건. group_no가 같으면 AND, 다르면 OR. 값은 JSONB 배열이고 "
            "부정(negate)은 목록 전체에 한 번 적용된다(드모르간)."
        },
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    account_key: Mapped[str] = mapped_column(
        String(32), ForeignKey("accounts.key"), comment="이 조건에 맞으면 가는 계정(accounts.key)"
    )
    group_no: Mapped[int] = mapped_column(
        SmallInteger, default=0, comment="조건 번호. **같은 번호끼리 AND, 다른 번호끼리 OR**"
    )
    seq: Mapped[int] = mapped_column(SmallInteger, default=0, comment="조건 안 줄 순서(화면 표시 순서)")
    voucher_field: Mapped[str] = mapped_column(
        String(20),
        comment="맞댈 전표 열 — close_vouchers의 컬럼명(cost_center · account_code · text · assignment …). "
        "화면 약어가 아니라 서버 컬럼명을 담는다: DB가 프론트 줄임말을 알 이유가 없다",
    )
    match_op: Mapped[str] = mapped_column(
        String(12), default="equals",
        comment="비교 방식: equals(같음) | contains(포함). negate와 조합해 화면 연산자 4종이 된다. "
        "코스트센터·계정코드는 코드 목록이라 equals가 기본이고(포함으로 보면 짧은 코드가 긴 코드에 "
        "걸린다), 직접 입력하는 적요·거래처는 contains가 기본이다",
    )
    negate: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default=false(),
        comment="True면 뜻이 뒤집힌다 — 화면 연산자 '포함하지 않음'이 이것이다. **부정은 값 목록 "
        "전체에 한 번만 적용된다**(드모르간): 값마다 뒤집으면 값이 둘 이상인 부정 조건이 언제나 참이 된다",
    )
    match_values: Mapped[list] = mapped_column(
        JSONB, default=list, comment='맞댈 값 목록(["C10I3810", …] 또는 ["해외법인", "CP"]). 비면 이 줄은 적용되지 않는다'
    )
    ref_table: Mapped[str] = mapped_column(
        String(12), default="",
        comment="값을 골라온 기준정보 표(acct | dept | prod | osDrop). 빈 문자열이면 직접 입력한 글자다. "
        "매칭에는 쓰이지 않는 '출처 기록'이다",
    )
    ref_filter_col: Mapped[str] = mapped_column(
        String(20), default="", comment='기준정보에서 행을 거른 컬럼("team" = 팀실 小). 빈 문자열이면 매칭 컬럼 자체'
    )
    ref_filter_text: Mapped[str] = mapped_column(String(100), default="", comment='거를 때 쓴 글자("해외법인")')
    ref_filter_op: Mapped[str] = mapped_column(
        String(12), default="", comment="거를 때 쓴 비교 방식('contains' 또는 빈 문자열)"
    )
    ref_filter_negate: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    note: Mapped[str] = mapped_column(String(200), default="", comment="조건 설명(왜 이렇게 걸었는지)")
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), comment="마지막으로 고친 시각"
    )
