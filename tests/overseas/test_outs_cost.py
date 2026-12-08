"""외주용역 시트 Total 줄(파일 값 그대로) ↔ 같은 파일 비용 시트 외주용역비 대조(outs_cost). 막지 않고 칸만 짚는다."""

from app.shared.core import anomaly


def _detect(total, cost_vals, **rule):
    rules = anomaly.merged_rules([])
    rules["outs_cost"].update(rule)
    return [
        f
        for f in anomaly.detect(
            vals={}, base_vals=None, sums=None, reasons=None, rules=rules,
            group_calc={}, label_of=lambda k: k, leaves_of=lambda k: [k],
            outs_file_total=total, cost_vals=cost_vals,
        )
        if f["rule"] == "outs_cost"
    ]


COST = {"outs": [1500.0] * 12}


def test_match_no_finding():
    assert _detect({"months": [1500.0] * 12, "periods": [4500.0] * 4 + [18000.0]}, COST) == []


def test_mismatch_marks_file_total_cells():
    months = [1500.0] * 12
    months[2] = 2500.0  # 3월만 고치고 분기·연간은 그대로 둔 파일
    f = _detect({"months": months, "periods": [4500.0] * 4 + [18000.0]}, COST)
    assert [x["month"] for x in f] == [3]
    assert f[0]["row_label"] == "Total" and f[0]["value"] == 2500.0 and f[0]["base"] == 1500.0


def test_period_cell_compared_with_cost_month_sum():
    f = _detect({"months": [1500.0] * 12, "periods": [9000.0, None, None, None, None]}, COST)
    assert [x["month"] for x in f] == [13]


def test_blank_cells_not_filled():
    assert _detect({"months": [None] * 12, "periods": []}, COST) == []


def test_within_tolerance():
    assert _detect({"months": [1800.0] + [1500.0] * 11, "periods": []}, COST) == []


def test_no_total_or_no_cost_skips():
    assert _detect(None, COST) == []
    assert _detect({"months": [0.0] * 12}, {"lbr": [1.0] * 12}) == []


def test_disabled():
    assert _detect({"months": [0.0] * 12}, COST, enabled=False) == []
