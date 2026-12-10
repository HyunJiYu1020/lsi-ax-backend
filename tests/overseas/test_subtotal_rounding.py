"""소계 = 하위 원값의 합을 소수 다섯째 자리에서 반올림 · 집계 ④ 직접 입력 행은 자리 계정을 품은 소계에 더한다."""

from decimal import ROUND_HALF_UP, Decimal

from app.accounts.overseas.endpoints.aggregate import _add_manual
from app.accounts.overseas.services.aggregate import group_tree
from app.accounts.overseas.services.subtotals import _Q, _add


def test_sum_first_then_round_to_four_places():
    """하나씩 반올림해서 더하면 0.0002, 다 더한 뒤 반올림하면 0.0001 — 합 먼저다."""
    acc: list = []
    for v in (0.00004, 0.00004, 0.00004):
        _add(acc, [v])
    assert acc[0].quantize(_Q, rounding=ROUND_HALF_UP) == Decimal("0.0001")


def test_blank_month_stays_blank():
    acc: list = []
    _add(acc, [None, 1.5])
    assert acc == [None, Decimal("1.5")]


def _row(key, months, fmt="usd"):
    return {"key": key, "format": fmt, "values": list(months) + [None] * 5}


def test_manual_row_adds_to_every_subtotal_above_its_anchor():
    leaf = next(k for k in group_tree("labor") if k != "labor")
    rows = [_row("tot", [100.0] * 12), _row("labor", [40.0] * 12), _row("outs", [5.0] * 12), _row("pct", [None] * 12, "pct")]
    _add_manual(rows, {leaf: [1.0] + [None] * 11})
    by = {r["key"]: r["values"] for r in rows}
    assert by["tot"][0] == 101.0 and by["labor"][0] == 41.0
    assert by["tot"][1] == 100.0  # 안 적은 달은 그대로
    assert by["outs"][0] == 5.0  # 자리 밖 소계는 그대로
    assert by["tot"][16] == 1201.0  # 연간도 다시 접는다
