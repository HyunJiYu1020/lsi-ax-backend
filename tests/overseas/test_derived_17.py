"""파생 행 · 집계 직접 입력 행의 17칸(월 12 + 1Q~4Q + 연간)은 서버가 계산한다."""

import pytest

from app.accounts.overseas.endpoints.agg_manual import AggManual, _with17
from app.accounts.overseas.services.extra_rows import derived_17, eval_row_formula

MAT = {
    "sal": [float(100 * (j + 1)) for j in range(12)],
    "hc": [float(10 if j < 6 else 20) for j in range(12)],
    "misc": [float(1000) for _ in range(12)],
}


def test_div_quarters_divide_segment_sums_not_add_ratios():
    f = {"op": "div_elementwise", "operands": ["sal", "hc"]}
    v, basis = eval_row_formula(MAT, f)
    out = derived_17(v, basis, f)
    assert len(out) == 17
    assert out[:12] == pytest.approx(v[:12])
    assert out[12] == pytest.approx((100 + 200 + 300) / 30)  # 1Q = 분자 합 ÷ 분모 합
    assert out[16] == pytest.approx(sum(MAT["sal"]) / sum(MAT["hc"]))


def test_share_quarters_use_segment_sums():
    f = {"op": "share_elementwise", "operands": ["sal"], "base": "misc"}
    v, basis = eval_row_formula(MAT, f)
    out = derived_17(v, basis, f)
    assert out[13] == pytest.approx((400 + 500 + 600) / 3000 * 100)
    assert out[16] == pytest.approx(basis["annual"]["result"])


def test_sum_rows_add_months_and_period_avg_is_honoured():
    f = {"op": "sum_elementwise", "operands": ["sal", "hc"]}
    v, basis = eval_row_formula(MAT, f)
    assert derived_17(v, basis, f)[16] == pytest.approx(sum(v[:12]))
    avg = derived_17(v, basis, {**f, "period": "avg"})
    assert avg[12] == pytest.approx(sum(v[:3]) / 3)


def test_manual_rows_sum_only_written_months_and_blank_stays_blank():
    doc = _with17(AggManual.model_validate({"rows": [
        {"id": "a", "label": "A", "v": [1, None, 2] + [None] * 9},
        {"id": "b", "label": "B", "v": [None] * 12},
    ]}))
    a, b = doc.rows
    assert a.values[12] == 3 and a.values[13] is None and a.values[16] == 3
    assert b.values == [None] * 17


def test_manual_row_values_are_not_stored():
    from app.accounts.overseas.endpoints.agg_manual import _NO17
    doc = _with17(AggManual.model_validate({"rows": [{"id": "a", "label": "A", "v": [1] + [None] * 11}]}))
    assert "values" not in doc.model_dump(exclude=_NO17)["rows"][0]
