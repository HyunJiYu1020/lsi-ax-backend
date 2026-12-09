"""이상 감지 기준: 검증 항목 목록을 테이블에 두고, 특정 계정 행 · 기간 열에만 거는 조건 행을 받는다.

Revision ID: 0021_anomaly_rule_scope
Revises: 0020_hr_metric_year_only
Create Date: 2026-12-08

- anomaly_rules: category_key(계정 행) · col_key(기간 열) · label · description · sheet 열 추가.
  대상이 빈 글자인 행이 그 항목의 기본 행(시트 전체)이고, 채워진 행이 조건 행이다.
- 해외연구소 검증 항목 16개를 기본 행으로 넣는다. 이미 있는 행은 값을 그대로 두고 이름 · 설명 · 시트와
  비어 있던 기준값만 채운다.
- anomaly_rule_logs: 어느 대상의 기준이 바뀌었는지(category_key · col_key) 같이 남긴다.
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0021_anomaly_rule_scope"
down_revision: Union[str, Sequence[str], None] = "0020_hr_metric_year_only"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

ACCOUNT = "overseas"
# (rule_key, label, description, sheet, enabled, pct, amount, ratio) — 금액 단위는 $.
SEED = [
    ("jump", "급변", "전실행 대비 {pct}% 이상 그리고 변동액 {amount} 이상", "비용", True, 10.0, 10000.0, None),
    ("sum_mismatch", "합계 불일치", "파일의 소계·합계 행과 하위 항목 합의 차이가 {amount} 초과", "비용", True, None, 500.0, None),
    ("missing_reason", "사유 누락", "급변으로 걸린 항목에 증감사유가 비어 있음", "증감분석", True, None, None, None),
    ("unit_suspect", "단위 의심", "한 칸에 {amount} 이상, 또는 전 버전 대비 {ratio}배·1/{ratio}", "비용", True, None, 20000000.0, 1000.0),
    ("missing_cell", "빈칸", "연구소가 숫자를 적지 않은 칸(0이 아니라 미제출)", "비용", True, None, None, None),
    ("period_mismatch", "기간 합 불일치", "월 1~12 합과 파일의 1Q~4Q·연간 칸 차이가 {amount} 초과", "비용 · 외주용역", True, None, 500.0, None),
    ("outs_cost", "외주용역 Total ≠ 비용 시트", "외주용역 시트 Total 줄과 같은 파일 비용 시트 외주용역비 차이가 {amount} 초과", "외주용역", True, None, 500.0, None),
    ("new_category", "전실행에 없던 값", "전실행에 값이 없던 계정에 값이 올라옴(금액 하한 없음)", "비용", True, None, None, None),
    ("analysis_prev", "증감분석 전실행 대조", "증감분석의 전실행 열과 본사 전실행 합계 차이가 {amount} 초과", "증감분석", True, None, 500.0, None),
    ("analysis_plan", "증감분석 경영계획 대조", "증감분석의 PLAN 열과 본사 경영계획 금액 차이가 {amount} 초과", "증감분석", True, None, 500.0, None),
    ("analysis_cur", "증감분석 당월 대조", "증감분석의 당월 열과 같은 파일 비용 시트 금액 차이가 {amount} 초과", "증감분석", True, None, 500.0, None),
    ("analysis_missing", "증감분석 당월 빈칸", "증감분석 당월 블록(PLAN·전실행·당월)에 빈칸이 있음", "증감분석", True, None, None, None),
    ("missing_column", "열 누락", "양식의 기간 열(1~12월 · 1Q~4Q · 연간) 중 파일에 없는 열", "비용", True, None, None, None),
    ("actual_changed", "실적 월 변경", "1월 ~ 전월(실적 월) 값이 전실행과 {amount} 넘게 다름", "비용", True, None, 1000.0, None),
    ("negative", "음수 값", "비용 입력 칸에 음수(영업외수지 제외)", "비용", True, None, None, None),
    ("outs_prev", "외주용역 건별 변동", "외주용역 건별 전실행 대비 {pct}% 이상 그리고 {amount} 이상 변동, 신규 · 종료 건", "외주용역", True, 10.0, 1000.0, None),
]

RULES_COMMENT_NEW = (
    "이상 감지 기준. 검증 항목마다 기본 행(시트 전체)이 하나씩 있고, 특정 계정 행 · 기간 열에만 "
    "다르게 거는 조건 행이 그 아래 붙는다. 금액 단위는 $(저장 단위와 같다)."
)
RULES_COMMENT_OLD = (
    "이상 감지 기준(급변·합계 불일치·사유 누락·단위 의심). 금액 단위는 $(저장 단위와 같다). "
    "행이 없으면 app/shared/core/anomaly.py의 기본값으로 동작한다."
)
RULE_KEY_NEW = (
    "검증 항목 키 — jump(급변) | sum_mismatch(합계 불일치) | missing_cell(빈칸) 등. "
    "판정 로직은 app/shared/core/anomaly.py에 이 키로 있다"
)
RULE_KEY_OLD = "jump(급변) | sum_mismatch(합계 불일치) | missing_reason(사유 누락) | unit_suspect(단위 의심)"
# (열, 타입, 새 설명, 옛 설명)
VALUE_COMMENTS = [
    ("enabled", sa.Boolean(), "사용 여부. false면 그 대상에는 이 기준을 검사하지 않는다",
     "사용 여부. false면 그 기준은 검사하지 않는다"),
    ("pct", sa.Numeric(6, 2), "비율 기준(%). 그 항목이 안 쓰면 NULL. 조건 행의 NULL은 더 넓은 대상의 값을 따른다",
     "비율 기준(%). 급변만 쓴다"),
    ("amount", sa.Numeric(14, 2),
     "금액 기준($). 급변=변동액 하한, 합계 불일치=허용 오차, 단위 의심=절대값 상한. 조건 행의 NULL은 더 넓은 대상의 값을 따른다",
     "금액 기준($). 급변=변동액 하한, 합계 불일치=허용 오차, 단위 의심=절대값 상한"),
    ("ratio", sa.Numeric(10, 2),
     "배수 기준. 단위 의심만 쓴다(전 버전 대비 N배·1/N). 조건 행의 NULL은 더 넓은 대상의 값을 따른다",
     "배수 기준. 단위 의심만 쓴다(전 버전 대비 N배·1/N)"),
]
LOG_VALUE_COMMENTS = [
    ("before", "바뀌기 전 값(enabled·pct·amount·ratio). 조건 행을 새로 추가했으면 NULL", "바뀌기 전 값(enabled·pct·amount·ratio)"),
    ("after", "바뀐 뒤 값. 조건 행을 지웠으면 NULL", "바뀐 뒤 값"),
]


def upgrade() -> None:
    op.add_column("anomaly_rules", sa.Column(
        "category_key", sa.String(40), nullable=False, server_default="",
        comment="이 기준을 거는 계정 행(비용항목 키 sal · travel ...). 빈 글자면 모든 행"))
    op.add_column("anomaly_rules", sa.Column(
        "col_key", sa.String(3), nullable=False, server_default="",
        comment="이 기준을 거는 기간 열(m1~m12 월 · q1~q4 분기 · y 연간). 빈 글자면 모든 열"))
    op.add_column("anomaly_rules", sa.Column(
        "label", sa.String(40), nullable=False, server_default="",
        comment="검증 항목 이름(화면 표시). 추가한 항목(조건 행)은 사용자가 붙인 이름 — 비어 있으면 기본 행 이름을 쓴다"))
    op.add_column("anomaly_rules", sa.Column(
        "description", sa.String(200), nullable=False, server_default="",
        comment="기준 설명 문장. {pct} · {amount} · {ratio} 자리에 지금 값이 들어간다. 기본 행만 채운다"))
    op.add_column("anomaly_rules", sa.Column(
        "sheet", sa.String(20), nullable=False, server_default="",
        comment="이 항목이 보는 시트(비용 · 증감분석 · 외주용역). 기본 행만 채운다"))
    op.drop_constraint("uq_anomaly_rules_key", "anomaly_rules", type_="unique")
    op.create_unique_constraint(
        "uq_anomaly_rules_key", "anomaly_rules", ["account_key", "rule_key", "category_key", "col_key"])
    op.create_table_comment("anomaly_rules", RULES_COMMENT_NEW, existing_comment=RULES_COMMENT_OLD)
    op.alter_column("anomaly_rules", "rule_key", existing_type=sa.String(20), existing_nullable=False,
                    comment=RULE_KEY_NEW, existing_comment=RULE_KEY_OLD)
    for col, typ, new, old in VALUE_COMMENTS:
        op.alter_column("anomaly_rules", col, existing_type=typ, existing_nullable=col != "enabled",
                        comment=new, existing_comment=old)

    op.add_column("anomaly_rule_logs", sa.Column(
        "category_key", sa.String(40), nullable=False, server_default="",
        comment="바뀐 기준의 계정 행(anomaly_rules.category_key). 빈 글자면 모든 행"))
    op.add_column("anomaly_rule_logs", sa.Column(
        "col_key", sa.String(3), nullable=False, server_default="",
        comment="바뀐 기준의 기간 열(anomaly_rules.col_key). 빈 글자면 모든 열"))
    for col, new, old in LOG_VALUE_COMMENTS:
        op.alter_column("anomaly_rule_logs", col, existing_type=postgresql.JSONB(), existing_nullable=True,
                        comment=new, existing_comment=old)

    bind = op.get_bind()
    for key, label, desc, sheet, enabled, pct, amount, ratio in SEED:
        params = dict(a=ACCOUNT, k=key, label=label, d=desc, sheet=sheet, en=enabled, pct=pct, amount=amount, ratio=ratio)
        # 이미 바꿔 둔 기준(행이 있는 항목)은 사용 여부와 값을 그대로 둔다 — 비어 있던 값만 채운다.
        done = bind.execute(sa.text(
            "UPDATE anomaly_rules SET label = :label, description = :d, sheet = :sheet, "
            "pct = COALESCE(pct, CAST(:pct AS numeric)), amount = COALESCE(amount, CAST(:amount AS numeric)), "
            "ratio = COALESCE(ratio, CAST(:ratio AS numeric)) "
            "WHERE account_key = :a AND rule_key = :k AND category_key = '' AND col_key = ''"), params)
        if not done.rowcount:
            bind.execute(sa.text(
                "INSERT INTO anomaly_rules (account_key, rule_key, label, description, sheet, enabled, pct, amount, ratio) "
                "VALUES (:a, :k, :label, :d, :sheet, :en, :pct, :amount, :ratio)"), params)


def downgrade() -> None:
    # 조건 행은 옛 구조에 담을 자리가 없다(항목당 한 행). 기본 행은 남긴다 — 값이 기본값과 같아 동작이 같다.
    op.execute("DELETE FROM anomaly_rules WHERE category_key <> '' OR col_key <> ''")
    for col, new, old in LOG_VALUE_COMMENTS:
        op.alter_column("anomaly_rule_logs", col, existing_type=postgresql.JSONB(), existing_nullable=True,
                        comment=old, existing_comment=new)
    op.drop_column("anomaly_rule_logs", "col_key")
    op.drop_column("anomaly_rule_logs", "category_key")
    for col, typ, new, old in VALUE_COMMENTS:
        op.alter_column("anomaly_rules", col, existing_type=typ, existing_nullable=col != "enabled",
                        comment=old, existing_comment=new)
    op.alter_column("anomaly_rules", "rule_key", existing_type=sa.String(20), existing_nullable=False,
                    comment=RULE_KEY_OLD, existing_comment=RULE_KEY_NEW)
    op.create_table_comment("anomaly_rules", RULES_COMMENT_OLD, existing_comment=RULES_COMMENT_NEW)
    op.drop_constraint("uq_anomaly_rules_key", "anomaly_rules", type_="unique")
    op.create_unique_constraint("uq_anomaly_rules_key", "anomaly_rules", ["account_key", "rule_key"])
    for col in ("sheet", "description", "label", "col_key", "category_key"):
        op.drop_column("anomaly_rules", col)
