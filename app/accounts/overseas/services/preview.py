"""업로드 미리보기 표 — 반영 전 파일 값으로 [반영] 뒤의 비용 표와 같은 17칸을 만든다.

반영 전이라 값이 DB에 없다. 그래서 cost-adjust 표(DB 행 위에 계산)를 쓰지 못하고, 업로드 검사
(POST /overseas/anomaly-scan)가 받은 같은 값으로 여기서 계산해 돌려준다. 규칙:
- 리프 줄: 월은 파일 값 그대로(빈칸은 None — "안 냈다"와 "0으로 냈다"를 가린다). 분기 · 연간은 파일에 적혀
  왔으면 그 값, 없으면 월 합. 평균 계정은 파일 값을 쓰지 않고 늘 월 평균이다.
- 소계 줄: 월은 파일에 적혀 온 소계 값, 없으면 하위 리프 합. 분기 · 연간은 그 월의 합(파일의 소계 분기 칸은
  검증 몫이지 표 값이 아니다).
- 분기 · 연간은 계정마다 고른 방식이다(cost_groups.PERIOD_AVG — 인력 등 평균 계정은 월 평균, 나머지는 월 합).
- 비율(pct): MARK UP(B) ÷ 개발비(매출)(tot) × 100, 칸마다 — 비용 표(pl_rows)와 같은 규칙. 파일의 % 줄은 쓰지 않는다.

computed_table은 파일의 소계 · 분기 · 연간 칸을 쓰지 않고 전부 계산한 17칸이다 — 미리보기의
[계산값으로 반영]이 어긋난 칸을 이 값으로 바꾼다(반영 뒤 비용 표가 그리는 값과 같다)."""

from app.accounts.overseas import cost_groups
from app.accounts.overseas.cost_groups import CATEGORY_LABELS, GROUP_CALC, resolve_leaves
from app.accounts.overseas.services.aggregate import pct_17

QUARTERS = ((0, 1, 2), (3, 4, 5), (6, 7, 8), (9, 10, 11))


def _cell(v) -> float | None:
    return None if v is None else float(v)


def _period(ms: list[float | None], avg: bool) -> float | None:
    got = [x for x in ms if x is not None]
    if not got:
        return None
    return sum(got) / len(got) if avg else sum(got)


def _row17(months: list[float | None], per: list[float | None] | None, avg: bool) -> list[float | None]:
    out = list(months[:12]) + [None] * (12 - len(months[:12]))
    for q, ix in enumerate(QUARTERS):
        p = per[q] if per and len(per) > q else None
        out.append(_cell(p) if p is not None else _period([out[i] for i in ix], avg))
    y = per[4] if per and len(per) > 4 else None
    out.append(_cell(y) if y is not None else _period(out[:12], avg))
    return out


def _put_pct(out: dict[str, list[float | None]]) -> None:
    if "pct" in CATEGORY_LABELS and "B" in out and "tot" in out:
        out["pct"] = pct_17(out["B"], out["tot"])


def preview_table(
    vals: dict[str, list[float | None]],
    sums: dict[str, list[float | None]] | None,
    periods: dict[str, list[float | None]] | None,
) -> tuple[dict[str, list[float | None]], list[str]]:
    sums, periods = sums or {}, periods or {}
    out: dict[str, list[float | None]] = {}
    calc: list[str] = []
    for k in CATEGORY_LABELS:
        if k == "pct":
            continue
        if k in GROUP_CALC:
            said = sums.get(k) or []
            leaves = [vals.get(x) or [] for x in resolve_leaves(k)]
            months = []
            for i in range(12):
                if i < len(said) and said[i] is not None:
                    months.append(float(said[i]))
                    continue
                got = [float(a[i]) for a in leaves if i < len(a) and a[i] is not None]
                months.append(sum(got) if got else None)
            if not any(x is not None for x in said):
                calc.append(k)
            out[k] = _row17(months, None, k in cost_groups.PERIOD_AVG)
        else:
            months = [_cell(x) for x in (vals.get(k) or [None] * 12)]
            avg = k in cost_groups.PERIOD_AVG
            out[k] = _row17(months, None if avg else periods.get(k), avg)
    _put_pct(out)
    return out, calc


def computed_table(vals: dict[str, list[float | None]]) -> dict[str, list[float | None]]:
    out: dict[str, list[float | None]] = {}
    for k in CATEGORY_LABELS:
        if k == "pct":
            continue
        if k in GROUP_CALC:
            leaves = [vals.get(x) or [] for x in resolve_leaves(k)]
            months = []
            for i in range(12):
                got = [float(a[i]) for a in leaves if i < len(a) and a[i] is not None]
                months.append(sum(got) if got else None)
            out[k] = _row17(months, None, k in cost_groups.PERIOD_AVG)
        else:
            out[k] = _row17([_cell(x) for x in (vals.get(k) or [None] * 12)], None, k in cost_groups.PERIOD_AVG)
    _put_pct(out)
    return out


def preview_extra(rows) -> dict[str, list[float | None]]:
    return {r.label: _row17([_cell(x) for x in (r.v or [])], r.per, False) for r in rows or []}
