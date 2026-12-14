"""표준 계산식 — 평균 · 인당 값 · 비중 · 증감률을 비용 기간 조회 결과로 서버가 계산한다(QUERY.md 11절).

같은 말이 여러 식으로 읽히는 계산(평균 = 월평균 · 연평균, 인당 = 평균 인원 · 연말 인원 …)은 식을 서버가 정해 두고,
어느 식인지(basis)는 사용자가 고른다. 모델은 식을 쓰지 않는다 — 계산 종류와 사용자가 고른 기준만 넘긴다.

바탕 숫자는 전부 cost_query.run이 낸 값이다(화면과 같은 함수). 이 모듈은 그 값을 더하고 나누기만 한다.
빈칸(None)은 0이 아니다: 평균에서는 빼고 세지 않으며, 비교할 값이 없으면 계산하지 않고 이유를 적는다 —
다른 달 · 다른 버전 값으로 대신 채우지 않는다.
"""

import csv
import io
import json
import re
from dataclasses import dataclass

from fastapi import HTTPException
from sqlalchemy.orm import Session

from app.accounts.overseas.schemas import (
    CostMetricCell,
    CostMetricIn,
    CostMetricOut,
    CostMetricRow,
    CostQueryIn,
    CostQueryOut,
    CostQuerySeries,
)
from app.accounts.overseas.services import cost_query, saved_query
from app.accounts.overseas.services.labs import ALL_SCOPE
from app.shared.core.periods import ym_year


@dataclass(frozen=True)
class Basis:
    key: str
    label: str  # 사용자에게 보일 이름
    formula: str  # 식을 말로 푼 글 — 답과 근거에 그대로 싣는다
    said: tuple[str, ...]  # 사용자가 이 기준을 말했다고 볼 낱말(빈칸 뗀 글에서 찾는다)


@dataclass(frozen=True)
class Metric:
    key: str
    label: str
    bases: tuple[Basis, ...]


METRICS: dict[str, Metric] = {
    m.key: m
    for m in (
        Metric("average", "평균", (
            Basis("month", "월평균", "값이 있는 달의 값을 모두 더해 그 달 수로 나눈다", ("월평균", "달평균", "월별평균")),
            Basis("year", "연평균", "값이 있는 해의 연간 값을 모두 더해 그 해 수로 나눈다", ("연평균", "년평균", "연간평균")),
        )),
        Metric("per_head", "인당 값", (
            Basis("avg_hc", "평균 인원 기준", "그 해 금액 합계 ÷ 그 해 월평균 인원", ("평균인원",)),
            Basis("last_hc", "연말 인원 기준", "그 해 금액 합계 ÷ 그 해에서 값이 있는 마지막 달의 인원", ("연말", "말인원", "마지막달")),
        )),
        Metric("share", "비중", (
            Basis("labs", "연구소 비중", "그 연구소의 값 ÷ 전체 연구소 합계 × 100", ("연구소비중", "연구소별비중", "연구소중")),
            Basis("A", "개발비 중 비중", "그 계정의 값 ÷ 같은 범위의 개발비 × 100", ("개발비중", "개발비에서", "개발비대비")),
            Basis("tot", "개발비(매출) 중 비중", "그 계정의 값 ÷ 같은 범위의 개발비(매출) × 100", ("매출",)),
        )),
        Metric("change", "증감률", (
            Basis("prev_year", "전년 대비", "(그 해 연간 값 − 전년 연간 값) ÷ |전년 연간 값| × 100", ("전년", "작년대비", "지난해대비")),
            Basis("prev_month", "전월 대비", "(그 달 값 − 전월 값) ÷ |전월 값| × 100", ("전월", "지난달대비", "전달대비")),
        )),
    )
}

# 물을 글의 머리말 — 대화에서 "이 계산의 기준을 이미 물었다"를 가리는 표지다(chat.py). 도구 결과가 JSON으로
# 오가며 한글이 이스케이프될 수 있어 영문으로 둔다.
ASK_TAG = "[basis-ask:{metric}]"


def options(metric: str, from_year: int | None, to_year: int | None, split: str, labs: list[str] | None) -> list[Basis]:
    """이 조건에서 고를 수 있는 기준. 하나뿐이면 묻지 않는다."""
    m = METRICS.get(metric)
    if m is None:
        raise HTTPException(400, f"알 수 없는 계산입니다: {metric}. average · per_head · share · change 중 하나입니다.")
    one_year = from_year is None or to_year is None or from_year == to_year
    one_scope = split == "sum" and not [x for x in labs or [] if x != ALL_SCOPE]
    out = []
    for b in m.bases:
        if metric == "average" and b.key == "year" and one_year:
            continue  # 한 해뿐이면 연평균은 그 해 값 그대로다
        if metric == "share" and b.key == "labs" and one_scope:
            continue  # 전체 합계 한 줄만 보면 연구소 비중이 없다
        out.append(b)
    return out


# 사용자가 범위(전체 합 · 연구소별 · 특정 연구소)를 말했다고 볼 낱말(빈칸 뗀 글에서 찾는다). 연구소 코드(SARC · CP)는
# 영문 대문자 두 자 이상으로 가린다.
SCOPE_WORDS = ("전체", "합계", "총합", "모든연구소", "연구소별", "연구소마다", "각연구소", "연구소들", "파트별", "파트마다")
SCOPE_CODE = re.compile(r"[A-Z]{2,}")


def scope_said(text: str) -> bool:
    return any(w in text for w in SCOPE_WORDS) or bool(SCOPE_CODE.search(text))


def ask_text(metric: str, opts: list[Basis], ask_scope: bool = False) -> str:
    """사용자에게 물으라는 글 — 계산 기준(보기는 서버가 정한 것 그대로)과 범위. 둘 다면 한 번에 묻게 한다."""
    m = METRICS[metric]
    parts = [
        f"{ASK_TAG.format(metric=metric)} 계산하지 않았다. 아래를 사용자에게 물어라 — 네가 고르지 마라. "
        "다른 도구로 대신 계산하지도 마라. 둘 다 있으면 한 번에 같이 물어라."
    ]
    redo = []
    if opts:
        lines = "\n".join(f"  {i}) {b.label} — {b.formula}" for i, b in enumerate(opts, 1))
        parts.append(f"■ 계산 기준 — '{m.label}'은 식이 여러 가지다. 이 보기를 번호와 뜻 그대로 보여 줘라:\n{lines}")
        redo.append("basis(" + " · ".join(f"{i}번 = '{b.key}'" for i, b in enumerate(opts, 1)) + ")")
    if ask_scope:
        parts.append("■ 범위 — '전체 연구소 합으로 볼까요, 연구소별로 볼까요? 특정 연구소만 보려면 이름을 알려 주세요.'")
        redo.append("범위(전체 합 = split='sum' · 연구소별 = split='lab' · 특정 연구소 = labs)")
    parts.append(
        f"사용자가 답하면 {' · '.join(redo)}를 넣어 다시 불러라. basis · split 같은 영문 이름은 사용자에게 보이지 마라."
    )
    return "\n".join(parts)


def said(metric: str, basis: str, text: str) -> bool:
    """사용자 글(빈칸 뗀 것)에 이 기준을 고른 말이 있나."""
    b = next((x for x in METRICS[metric].bases if x.key == basis), None)
    return b is not None and any(w in text for w in (b.label.replace(" ", ""), *b.said))


def _spec(body: CostMetricIn, **over) -> CostQueryIn:
    base = body.model_dump(exclude={"metric", "basis", "sort", "by_year"})
    return CostQueryIn(**{**base, **over})


def _by(out: CostQueryOut) -> dict[tuple[str, str], CostQuerySeries]:
    return {(s.scope, s.key): s for s in out.series}


def _r(v: float | None, digits: int = 2) -> float | None:
    return None if v is None else round(v, digits)


def _year_span(body: CostMetricIn) -> tuple[int, int]:
    lo = body.from_year or body.to_year or ym_year(body.yyyymm)
    hi = body.to_year or body.from_year or ym_year(body.yyyymm)
    return lo, hi


def _average(db: Session, body: CostMetricIn, basis: str) -> tuple[CostQueryOut, list[CostMetricRow]]:
    out = cost_query.run(db, _spec(body, grain="month" if basis == "month" else "year"))
    lo, hi = _year_span(body)
    unit = "달" if basis == "month" else "해"
    rows = []
    for s in out.series:
        groups: dict[str, list[tuple[str, float | None]]] = {}
        for p, v in zip(out.periods, s.values):
            groups.setdefault(str(p.year) if body.by_year else (f"{lo}~{hi}" if lo != hi else str(lo)), []).append((p.label, v))
        cells = []
        for name, items in groups.items():
            filled = [(lb, v) for lb, v in items if v is not None]
            blank = [lb for lb, v in items if v is None]
            total = sum(v for _lb, v in filled)
            note = ""
            if not filled:
                note = "값이 있는 칸이 없어 평균을 내지 않았다."
            elif blank:
                note = f"값이 없는 {unit} {len(blank)}개는 뺐다({_short(blank)})."
            cells.append(CostMetricCell(
                period=name, value=_r(total / len(filled)) if filled else None,
                inputs={"합계": _r(total) if filled else None, f"{unit} 수": len(filled)}, note=note,
            ))
        rows.append(_row(s, cells, s.format))
    return out, rows


def _short(labels: list[str]) -> str:
    return " · ".join(labels) if len(labels) <= 6 else f"{labels[0]} ~ {labels[-1]} 사이 {len(labels)}개"


def _row(s: CostQuerySeries, cells: list[CostMetricCell], fmt: str) -> CostMetricRow:
    return CostMetricRow(scope=s.scope, lab=s.scope_label, key=s.key, label=s.label, format=fmt, cells=cells)


def _amount_rows(out: CostQueryOut, what: str) -> list[CostQuerySeries]:
    rows = [s for s in out.series if s.format == "usd"]
    if not rows:
        raise HTTPException(400, f"{what}은 금액 계정으로 계산합니다. categories에 금액 계정(예: labor)을 넣어 주세요.")
    return rows


def _per_head(db: Session, body: CostMetricIn, basis: str) -> tuple[CostQueryOut, list[CostMetricRow]]:
    out = cost_query.run(db, _spec(body, grain="year"))
    # 인원: 평균 인원은 조회의 연간 값(서버가 낸 월평균)이고, 연말 인원은 그 해에서 값이 있는 마지막 달이다.
    hc = cost_query.run(db, _spec(body, grain="year" if basis == "avg_hc" else "month", categories=["hc"]))
    heads: dict[tuple[str, int], tuple[float | None, str]] = {}
    for s in hc.series:
        for p, v in zip(hc.periods, s.values):
            if basis == "avg_hc" or v is not None:
                heads[(s.scope, p.year)] = (v, p.label)
    rows = []
    for s in _amount_rows(out, "인당 값"):
        cells = []
        for p, v in zip(out.periods, s.values):
            n, at = heads.get((s.scope, p.year), (None, ""))
            inputs = {"금액": _r(v), "인원": _r(n)}
            if basis == "last_hc" and n is not None:
                inputs["인원 기준 달"] = at
            note = ""
            if v is None:
                note = "금액이 없어 계산하지 않았다."
            elif not n:
                note = "인원 값이 없거나 0이라 계산하지 않았다."
            cells.append(CostMetricCell(period=p.key, value=_r(v / n) if v is not None and n else None, inputs=inputs, note=note))
        rows.append(_row(s, cells, "usd"))
    return out, rows


def _share(db: Session, body: CostMetricIn, basis: str) -> tuple[CostQueryOut, list[CostMetricRow]]:
    out = cost_query.run(db, _spec(body, grain="year"))
    if basis == "labs":
        whole_of = _by(cost_query.run(db, _spec(body, grain="year", labs=[ALL_SCOPE], split="sum")))
        whole_name = cost_query.ALL_LABEL
    else:
        whole_of = _by(cost_query.run(db, _spec(body, grain="year", categories=[basis])))
        whole_name = "개발비" if basis == "A" else "개발비(매출)"
    rows = []
    for s in _amount_rows(out, "비중"):
        if basis == "labs" and s.scope == ALL_SCOPE:
            continue  # 전체 합계 줄은 자기 자신이 분모다
        whole = whole_of.get((ALL_SCOPE, s.key) if basis == "labs" else (s.scope, "k:" + basis))
        cells = []
        for i, (p, v) in enumerate(zip(out.periods, s.values)):
            w = whole.values[i] if whole is not None else None
            note = ""
            if v is None:
                note = "값이 없어 계산하지 않았다."
            elif not w:
                note = f"{whole_name} 값이 없거나 0이라 계산하지 않았다."
            cells.append(CostMetricCell(
                period=p.key, value=_r(v / w * 100) if v is not None and w else None,
                inputs={"값": _r(v), whole_name: _r(w)}, note=note,
            ))
        rows.append(_row(s, cells, "pct"))
    if not rows:
        raise HTTPException(400, "연구소 비중은 연구소를 나눠 봐야 합니다. split='lab'(또는 'part')이나 labs를 넣어 주세요.")
    return out, rows


def _change(db: Session, body: CostMetricIn, basis: str) -> tuple[CostQueryOut, list[CostMetricRow]]:
    lo, hi = _year_span(body)
    # 첫 해 · 첫 달의 비교 대상이 필요해 한 해 앞부터 읽는다. 그 해 버전이 없으면 그 칸은 비교하지 않는다.
    out = cost_query.run(db, _spec(body, grain="year" if basis == "prev_year" else "month", from_year=lo - 1, to_year=hi))
    before_name = "전년" if basis == "prev_year" else "전월"
    rows = []
    for s in out.series:
        cells = []
        for i, (p, v) in enumerate(zip(out.periods, s.values)):
            if p.year < lo:
                continue
            prev = s.values[i - 1] if i > 0 else None
            note = ""
            if v is None:
                note = "값이 없어 계산하지 않았다."
            elif prev is None:
                note = f"{before_name} 값이 없어 계산하지 않았다."
            elif prev == 0:
                note = f"{before_name} 값이 0이라 증감률을 낼 수 없다."
            both = v is not None and prev is not None
            cells.append(CostMetricCell(
                period=p.key, value=_r((v - prev) / abs(prev) * 100) if both and prev else None,
                inputs={before_name: _r(prev), "값": _r(v), "증감": _r(v - prev) if both else None}, note=note,
            ))
        rows.append(_row(s, cells, "pct"))
    return out, rows


_CALC = {"average": _average, "per_head": _per_head, "share": _share, "change": _change}


def run(db: Session, body: CostMetricIn) -> CostMetricOut:
    if body.version_types:
        raise HTTPException(400, "버전마다 펼친 조회에는 계산식을 쓸 수 없습니다. 해마다 버전 하나로 읽는 조회로 다시 요청해 주세요.")
    if not body.categories:
        raise HTTPException(400, "계산할 계정을 categories에 넣어 주세요(예: labor). 표의 모든 줄을 한꺼번에 계산하지 않습니다.")
    opts = options(body.metric, body.from_year, body.to_year, body.split, body.labs)
    basis = next((b for b in opts if b.key == body.basis), None)
    if basis is None:
        names = " · ".join(f"{b.key}({b.label})" for b in opts)
        raise HTTPException(400, f"이 조건에서 고를 수 있는 기준은 {names}입니다.")
    out, rows = _CALC[body.metric](db, body, basis.key)
    if body.sort:
        # 마지막 기간의 값으로 줄을 세운다. 값이 없는 줄은 맨 뒤다.
        def last(r: CostMetricRow) -> tuple[int, float]:
            v = r.cells[-1].value if r.cells else None
            return (1, 0.0) if v is None else (0, -v if body.sort == "desc" else v)

        rows = sorted(rows, key=last)
    unit = {"usd": "$ (K$ 아님)", "hc": "명", "pct": "%"}
    return CostMetricOut(
        metric=body.metric, metric_label=METRICS[body.metric].label, basis=basis.key, basis_label=basis.label,
        formula=basis.formula, unit=" · ".join(sorted({unit.get(r.format, r.format) for r in rows})),
        summary=f"{saved_query.summary(_spec(body, grain=out.grain))} → {METRICS[body.metric].label}({basis.label})",
        sources=out.sources, rows=rows,
    )


def files(out: CostMetricOut) -> dict[str, bytes]:
    """가공 코드에 넘길 파일 — 서버가 계산한 값을 그대로 쓴다(코드가 같은 계산을 다시 하지 않게)."""
    names: list[str] = []
    for r in out.rows:
        for c in r.cells:
            names += [k for k in c.inputs if k not in names]
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["scope", "lab", "key", "label", "format", "period", "value", *names, "note"])
    for r in out.rows:
        for c in r.cells:
            w.writerow([
                r.scope, r.lab, r.key, r.label, r.format, c.period, "" if c.value is None else c.value,
                *("" if c.inputs.get(k) is None else c.inputs[k] for k in names), c.note,
            ])
    return {
        "metric.csv": buf.getvalue().encode("utf-8"),
        "metric.json": json.dumps(out.model_dump(mode="json"), ensure_ascii=False).encode("utf-8"),
    }
