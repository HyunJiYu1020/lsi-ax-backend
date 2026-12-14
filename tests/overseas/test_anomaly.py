"""업로드 값 이상 감지 — 기준 4개와 "기준을 바꾸면 경고가 바뀐다"는 계약.

이 기능의 핵심은 두 가지다: ① 경고가 과하지 않아야 한다(금액 작은 항목이 비율만으로 걸리면
담당자가 목록을 안 읽는다), ② 기준은 저장돼서 창을 새로 열어도 유지돼야 한다. 그래서 테스트도
"걸리는가"만 보지 않고 "안 걸려야 할 것이 안 걸리는가"와 "바꾼 기준이 남는가"를 같이 본다.
"""

from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from app.accounts.overseas.endpoints import collect as ov
from app.shared.core import anomaly
from app.accounts.overseas.cost_groups import GROUP_CALC, category_label, resolve_leaves
from app.accounts.overseas.schemas import AnomalyRuleIn, AnomalyScanIn
# 실제 호출부(anomaly_rules)가 넘기는 값을 그대로 쓴다 — 여기서 {"hc"}를 베껴 적으면
# 호출부가 안 넘기게 바뀌어도 이 파일만 통과한다.
from app.accounts.overseas.services.anomaly_rules import COUNT_KEYS

# 검사 기준월. 비교 상대(전실행)는 서버가 이 달에서 푼다 — 데이터가 없으면 앞 버전으로 물러나므로,
# "비교할 게 없다"를 보려면 그 앞에 어떤 데이터도 없는 달이어야 한다(2001년 1월). 2099년으로 두면
# 물러나다 지금 DB의 실제 실적을 집어 와서 급변이 걸린다.
YM, VER = 200101, "forecast"

# 저장·검사 단위는 $다. 이 파일의 금액은 "몇 K$인가"로
# 읽는 게 업무에 가까워서, 숫자는 K$로 적고 K를 곱해 $로 넘긴다. 인력(명)·비율(%)에는 곱하지 않는다.
K = 1000


def _detect(vals, base=None, sums=None, reasons=None, periods=None, outs_rows=None,
            analysis=None, basis_month=None, abases=None, sum_periods=None, avg_keys=None, rows=None, **over):
    rules = anomaly.merged_rules(rows or [], over or None)
    return anomaly.detect(
        vals=vals, base_vals=base, sums=sums, reasons=reasons, rules=rules,
        group_calc=GROUP_CALC, label_of=category_label, leaves_of=resolve_leaves,
        periods=periods, outs_rows=outs_rows, analysis=analysis, basis_month=basis_month,
        analysis_bases=abases, count_keys=COUNT_KEYS, sum_periods=sum_periods, avg_keys=avg_keys,
    )


def _rules(db):
    """검증 항목의 기본 줄(시트 전체 기준)만 — 조건 줄은 같은 rule_key로 뒤에 이어 온다."""
    return {r.rule_key: r for r in ov.list_anomaly_rules(db=db) if not (r.category_key or r.col_key)}


def _cond(rule_key, category_key="", col_key="", enabled=True, pct=None, amount=None, ratio=None):
    """조건 행(특정 계정 행 · 기간 열에 건 기준) 한 줄 — anomaly_rules 행과 같은 모양."""
    return SimpleNamespace(id=None, rule_key=rule_key, category_key=category_key, col_key=col_key,
                           enabled=enabled, pct=pct, amount=amount, ratio=ratio)


# ---------- 판정 규칙 (DB 없이) ----------


def test_jump_needs_either_pct_or_amount():
    """급변은 비율 또는 금액 중 하나만 넘어도 걸린다 — 작은 계정의 큰 비율도, 큰 계정의 작은 비율도 본다.
    둘 다 못 미치면 안 걸린다."""
    small = _detect({"oth": [1 * K] * 12}, {"oth": [0.5 * K] * 12})  # +100%, 변동액 $6K — 비율로 걸린다
    assert [f["rule"] for f in small if f["rule"] == "jump"] == ["jump"]

    wide = _detect({"sal": [1010 * K] * 12}, {"sal": [1000 * K] * 12})  # +1%, 변동액 $120K — 금액으로 걸린다
    assert [f["rule"] for f in wide if f["rule"] == "jump"] == ["jump"]

    quiet = _detect({"oth": [10.5 * K] * 12}, {"oth": [10 * K] * 12})  # +5%, 변동액 $6K — 둘 다 못 미친다
    assert [f["rule"] for f in quiet] == []

    big = _detect({"travel": [12 * K] * 12}, {"travel": [10 * K] * 12})  # +20%, 변동액 $24K
    jump = [f for f in big if f["rule"] == "jump"]
    assert len(jump) == 1 and "+20.0%" in jump[0]["message"]

    flat = _detect({"sal": [1000 * K] * 12}, {"sal": [1000 * K] * 12})  # 금액은 크지만 변동 없음
    assert [f for f in flat if f["rule"] == "jump"] == []


def test_hc_jump_flags_each_month_by_headcount():
    """인력 증감은 월 칸마다 전실행 인원과 맞댄다 — 10% 또는 1명 이상 차이 난 달만, 한 건으로 묶어 그 달 칸을 짚는다.
    인력 행은 금액 급변으로는 보지 않는다."""
    base = [10] * 12
    cur = [10] * 12
    cur[2], cur[6] = 12, 9  # 3월 +2명(20%), 7월 -1명(10%)
    f = _detect({"hc": cur}, {"hc": base})
    hit = [x for x in f if x["rule"] == "hc_jump"]
    assert len(hit) == 1 and hit[0]["months"] == [3, 7] and hit[0]["month"] == 3
    assert "3월 10명 → 12명 (+2명)" in hit[0]["message"] and "7월 10명 → 9명 (-1명)" in hit[0]["message"]
    assert not [x for x in f if x["rule"] == "jump"]


def test_hc_jump_needs_either_pct_or_count():
    """100명 중 1명(1%)은 인원 기준(1명)으로 걸리고, 기준을 바꾸면 따라간다."""
    cur = [100] * 12
    cur[0] = 101
    hc = lambda **over: [x["months"] for x in _detect({"hc": cur}, {"hc": [100] * 12}, **over) if x["rule"] == "hc_jump"]
    assert hc() == [[1]]
    assert hc(hc_jump={"amount": 2.0}) == []  # 1% · 1명 — 10% · 2명 둘 다 못 미친다
    assert hc(hc_jump={"pct": 1.0, "amount": 2.0}) == [[1]]  # 비율로 걸린다


def test_hc_jump_month_condition_and_blank():
    """빈칸(미제출)은 비교하지 않고, 12월 열에만 끈 조건이 있으면 그 달은 건너뛴다."""
    cur = [None] + [20] * 11
    f = _detect({"hc": cur}, {"hc": [10] * 12}, rows=[_cond("hc_jump", col_key="m12", enabled=False)])
    hit = next(x for x in f if x["rule"] == "hc_jump")
    assert hit["months"] == list(range(2, 12))


def test_hc_jump_rule_shows_count_unit():
    out = next(r for r in anomaly_rules_list() if r.rule_key == "hc_jump")
    assert out.amount_unit == "명" and out.desc == "월 인원이 전실행 대비 10% 이상 또는 1명 이상 차이"
    assert next(r for r in anomaly_rules_list() if r.rule_key == "jump").amount_unit == "$"


def anomaly_rules_list():
    from app.accounts.overseas.services.anomaly_rules import rules_list
    return rules_list(anomaly.merged_rules([]))


def test_jump_reports_the_month_that_drove_it():
    """어느 달이 변동을 끌었는지 집어 준다 — 화면이 그 칸부터 표시하게 하려는 값이다."""
    vals = {"travel": [10 * K] * 11 + [60 * K]}
    jump = [f for f in _detect(vals, {"travel": [10 * K] * 12}) if f["rule"] == "jump"][0]
    assert jump["month"] == 12


def test_new_item_without_base_is_reported_as_new():
    """전실행에 없던 항목은 비율을 낼 수 없다 — 0으로 나누지 말고 "전실행 0"으로 알린다.

    문구에 "신규"를 쓰지 않는다: 화면의 '신규'는 계정 자체가 없던 것(계정 목록에 없는 이름으로 온
    행 · 양식 밖 열)만 가리키고, 이쪽은 계정 행은 있었고 금액만 0이던 자리라 이상값으로 센다."""
    f = [x for x in _detect({"cons": [5 * K] * 12}, {"travel": [1 * K] * 12}) if x["rule"] == "jump"]
    assert len(f) == 1 and "전실행 0" in f[0]["message"] and "신규" not in f[0]["message"]
    assert f[0].get("rate") is None and f[0].get("base") == 0


def test_new_item_without_base_marks_the_month_cells_not_the_row():
    """전실행에 없던 항목도 문제는 행이 아니라 값이다 — 값이 든 달(1~12월) 칸을 짚는다.
    0으로 적은 달은 짚지 않는다(그 달은 전실행과 같다)."""
    vals = {"cons": [0, 0] + [5 * K] * 10}
    out = _detect(vals, {"travel": [1 * K] * 12}, reasons={})
    jump = next(f for f in out if f["rule"] == "jump")
    miss = next(f for f in out if f["rule"] == "missing_reason")
    assert jump["months"] == list(range(3, 13)) and jump["month"] == 3
    assert miss["months"] == jump["months"] and miss["month"] == jump["month"]


def test_sum_mismatch_allows_rounding():
    """소계와 하위 합의 차이가 허용 오차 안이면 안 걸린다(연구소가 반올림해서 보낸다)."""
    leaves = {"sal": [100 * K] * 12, "bonus": [10 * K] * 12, "welf": [5 * K] * 12}  # 합 1,380K$

    ok = _detect(leaves, sums={"labor": [115 * K] * 12})  # 1,380K$ — 정확히 일치
    assert [f for f in ok if f["rule"] == "sum_mismatch"] == []

    rounding = _detect(leaves, sums={"labor": [115.02 * K] * 12})  # 차이 0.24K$ → 오차 안
    assert [f for f in rounding if f["rule"] == "sum_mismatch"] == []

    bad = _detect(leaves, sums={"labor": [200 * K] * 12})
    f = [x for x in bad if x["rule"] == "sum_mismatch"]
    assert len(f) == 1 and f[0]["category_key"] == "labor"
    # 비교한 값이 12개월 합이니 연간 칸(17)을 가리킨다. month가 없으면 화면이 행 전체를
    # 테두리로 그리는데, 그 표시는 "행이 통째로 새것"(신규)일 때만 쓰기로 한 자리다.
    assert f[0]["month"] == 17


def test_sum_mismatch_marks_each_wrong_cell():
    """소계는 칸마다 맞대 본다 — 미리보기가 어긋난 칸만 칠하고 [계산값으로 반영]이 그 칸만 바꾼다.
    연간 합이 맞아도 두 달이 서로 바뀌어 온 소계는 걸린다. 분기 · 연간 칸(sum_periods)도 같이 본다."""
    leaves = {"sal": [100 * K] * 12, "bonus": [10 * K] * 12, "welf": [5 * K] * 12}  # 월 115K$
    swapped = [115 * K] * 12
    swapped[2], swapped[3] = 105 * K, 125 * K  # 3 · 4월이 엇갈림, 합계는 같다
    f = [x for x in _detect(leaves, sums={"labor": swapped}) if x["rule"] == "sum_mismatch"]
    assert len(f) == 1 and f[0]["months"] == [3, 4] and f[0]["month"] == 3

    per = _detect(leaves, sums={"labor": [None] * 12},
                  sum_periods={"labor": [345 * K, 345 * K, 300 * K, 345 * K, 1380 * K]})
    g = [x for x in per if x["rule"] == "sum_mismatch"]
    assert len(g) == 1 and g[0]["months"] == [15], "3Q 칸만 어긋났다"


def test_missing_reason_follows_the_jump_rule():
    """사유 누락은 급변에 종속이다 — 급변으로 안 걸린 항목은 사유가 없어도 묻지 않는다."""
    vals, base = {"travel": [12 * K] * 12}, {"travel": [10 * K] * 12}

    assert any(f["rule"] == "missing_reason" for f in _detect(vals, base, reasons={}))
    assert not any(f["rule"] == "missing_reason" for f in _detect(vals, base, reasons={"travel": "채용 지연"}))
    # 급변 기준을 올려서 그 항목이 안 걸리면 사유 누락도 같이 사라진다.
    assert not any(f["rule"] == "missing_reason" for f in _detect(vals, base, reasons={}, jump={"pct": 50, "amount": 30 * K}))


def test_missing_reason_marks_the_same_cell_as_the_jump():
    """사유 누락은 급변이 찍은 **그 칸**에 붙는다 — 행 전체가 아니다.

    화면은 month도 months도 없는 급변을 행 테두리로 그린다(core.js ovModFlags). 칸을 짚을 수
    있는 지적까지 행으로 그리면 담당자가 어디를 고쳐야 하는지 알 수 없다(빈 양식을 그대로
    올렸을 때 사유 누락이 행을 통째로 칠하면 신규 행처럼 보인다).
    """
    vals, base = {"travel": [10 * K] * 11 + [60 * K]}, {"travel": [10 * K] * 12}
    out = _detect(vals, base, reasons={})
    jump = next(f for f in out if f["rule"] == "jump")
    miss = next(f for f in out if f["rule"] == "missing_reason")
    assert miss["month"] == jump["month"] == 12

    # 전실행에 값이 없던 항목도 행 전체가 아니라 값이 든 달 칸이다.
    # new_category는 여기 없다: 급변이 같은 사실을 이미 올렸으면 빠진다
    # (test_new_value_in_an_old_account_is_reported_once_as_a_jump).
    new = _detect({"cons": [5 * K] * 12}, {"travel": [1 * K] * 12}, reasons={})
    assert [f["rule"] for f in new if f["month"] is None and not f.get("months")] == []


def test_only_new_rows_are_marked_row_wide():
    """빈 양식을 그대로 올린 파일 — 행 전체 표시가 하나도 나오면 안 된다.

    모든 계정이 빈칸이면 빈칸(칸 단위)과 급변(그 칸)만 떠야 한다. 실제로 이 파일에서 사유 누락
    29건이 행 전체로 그려져 "새로 추가된 행이 29개"처럼 보였다.
    """
    leaves = ["sal", "bonus", "welf", "travel", "misc", "tax", "nonop", "B", "swl", "outs"]
    blank = {k: [None] * 12 for k in leaves}
    base = {k: [10 * K] * 12 for k in leaves}

    out = _detect(blank, base, reasons={})
    assert out, "빈 양식인데 아무것도 안 걸렸다"
    row_wide = [f for f in out if f["month"] is None and not f["months"]]
    assert row_wide == [], [f["rule"] for f in row_wide]


def test_unit_suspect_catches_won_sized_values_and_1000x():
    """단위를 틀려 적어 온 값(절대값이 너무 큼)과 전 버전 대비 1000배를 잡는다.

    연구소 양식은 K$인데 거기에 $ 원본이나 원 단위를 적어 보내면 정확히 1000배로 들어온다 —
    업로드가 그 셀을 또 ×1000해서 저장하므로 반영 전에 잡아야 한다(화면 업로드 미리보기)."""
    assert any(f["rule"] == "unit_suspect" for f in _detect({"sal": [2_000_000 * K] * 12}))
    # K$ 칸에 90,000(= 정상 최대의 90배)이 들어온 경우 — 담당자가 실제로 겪는 모양이다.
    assert any(f["rule"] == "unit_suspect" for f in _detect({"sal": [90_000 * K] * 12}))
    assert any(f["rule"] == "unit_suspect" for f in _detect({"sal": [100_000 * K] * 12}, {"sal": [100 * K] * 12}))
    # 정상 범위는 안 걸린다.
    assert not any(f["rule"] == "unit_suspect" for f in _detect({"sal": [120 * K] * 12}, {"sal": [100 * K] * 12}))
    # 한 칸 실측 최대(1,000K$)의 몇 배까지는 봐준다 — 연구소가 커지는 것만으로 경고가 뜨면 안 된다.
    assert not any(f["rule"] == "unit_suspect" for f in _detect({"sal": [5_000 * K] * 12}))


def test_disabled_rule_is_not_checked():
    """꺼 둔 기준("사유 누락은 안 알려줘")은 검사하지 않는다."""
    vals, base = {"travel": [12 * K] * 12}, {"travel": [10 * K] * 12}
    out = _detect(vals, base, reasons={}, missing_reason={"enabled": False})
    assert not any(f["rule"] == "missing_reason" for f in out)
    assert any(f["rule"] == "jump" for f in out)  # 다른 기준은 그대로 돈다


# ---------- 기준 저장 (DB) ----------


def test_rules_have_defaults_and_readable_desc(db):
    """기준 4개가 기본값으로 나오고, 지금 값이 들어간 설명 문장을 같이 준다
    (화면·챗봇이 숫자를 따로 조립하면 두 곳이 다르게 적는다)."""
    r = _rules(db)
    assert set(r) == set(anomaly.RULE_KEYS)
    assert r["jump"].pct == 10 and r["jump"].amount == 10 * K   # $10,000 = 10K$
    # 설명 문장은 화면과 같은 K$로 적는다 — 저장값($)을 그대로 적으면 표의 숫자와 달라 보인다.
    assert "10%" in r["jump"].desc and "$10K" in r["jump"].desc


def test_chat_change_is_saved_and_only_touches_what_was_sent(db):
    """"50% 넘는것만 알려줘"는 비율만 바꾼다 — 금액 하한까지 초기화되면 경고 범위가 엉뚱해진다.
    저장되므로 다시 조회해도(= 창을 새로 열어도) 50%가 그대로 있다."""
    ov.upsert_anomaly_rule(AnomalyRuleIn(rule_key="급변", pct=50, source="chat", note="50% 넘는것만 알려줘"), db=db)

    r = _rules(db)["jump"]
    assert r.pct == 50 and r.amount == 10 * K  # 금액 하한은 건드리지 않았다
    assert "50%" in r.desc

    hist = ov.list_anomaly_rule_history(db=db)
    assert hist[0].rule_key == "jump" and hist[0].source == "chat"
    assert hist[0].before["pct"] == 10 and hist[0].after["pct"] == 50
    assert "50%" in hist[0].note


def test_reset_restores_defaults(db):
    """"기준 원래대로"는 기본값으로 되돌린다."""
    ov.upsert_anomaly_rule(AnomalyRuleIn(rule_key="jump", pct=50, amount=100 * K), db=db)
    ov.upsert_anomaly_rule(AnomalyRuleIn(rule_key="jump", reset=True), db=db)

    r = _rules(db)["jump"]
    assert (r.pct, r.amount) == (10, 10 * K)
    assert ov.list_anomaly_rule_history(db=db)[0].source == "reset"


def test_bad_rule_changes_are_rejected(db):
    """없는 기준, 음수 금액, 1 이하 배수는 막는다."""
    for body in [
        AnomalyRuleIn(rule_key="없는기준", pct=50),
        AnomalyRuleIn(rule_key="jump", pct=0),
        AnomalyRuleIn(rule_key="jump", amount=-1),
        AnomalyRuleIn(rule_key="unit_suspect", ratio=1),
    ]:
        with pytest.raises(HTTPException) as e:
            ov.upsert_anomaly_rule(body, db=db)
        assert e.value.status_code == 400


# ---------- 검사 엔드포인트 ----------


def _scan(db, **kw):
    base = dict(lab_pk="DSRA", version_type=VER, yyyymm=YM, vals={"travel": [12 * K] * 12}, reasons={"travel": "사유 있음"})
    return ov.scan_anomalies(AnomalyScanIn(**(base | kw)), db=db)


def test_scan_says_what_it_could_not_check(db):
    """비교할 전실행이 없으면 급변을 검사할 수 없다 — 조용히 빠지면 "이상 없음"으로 읽히므로
    skipped로 분명히 돌려준다."""
    r = _scan(db)
    assert r.findings == [] and r.counts == {}
    assert any("급변" in s for s in r.skipped)
    assert any("합계 불일치" in s for s in r.skipped)  # 파일에 소계 행이 없을 때도 알린다


def test_scan_resolves_the_analysis_bases_itself(db):
    """증감분석을 같이 보내면 서버가 비교 기준을 **직접 푼다** — 전실행(직전 버전) · 경영계획
    (적용 차수). 화면이 "기준월 - 1"로 추측해 보내면 1월 속보(전년 12월 실적)에서 틀린다
    (API.md "비교 기준을 화면이 추측하면 안 된다").

    기준이 없는 DB에서는 지어내지 않고 skipped로 밝힌다 — 조용히 빠지면 "대조 이상 없음"이 된다.
    """
    r = _scan(db, analysis={"travel": {"y": {"plan": 1 * K, "prev": 1 * K, "cur": 1 * K}, "m": {}}},
              basis_month=11)
    # 비용 시트 값을 같이 안 보냈으니 당월 열 대조는 못 한다 — 그 사실이 문장으로 남는다.
    assert any("당월 대조" in s and "비용 시트" in s for s in r.skipped), r.skipped
    # 경영계획·전실행도 이 DB에 없으면 그 이유가 같이 남는다(있으면 대조가 돌아 findings로 나온다).
    assert any("경영계획 대조" in s for s in r.skipped) or any(
        f.rule == "analysis_plan" for f in r.findings
    ), r.skipped
    assert any("전실행 대조" in s for s in r.skipped) or any(
        f.rule == "analysis_prev" for f in r.findings
    ), r.skipped


def test_scan_compares_the_analysis_current_column_with_the_uploaded_cost_sheet(db):
    """당월 열은 같은 파일로 온 비용 시트(cost_vals)와 맞댄다 — 저장된 값이 아니다(반영 전이다)."""
    r = _scan(
        db,
        analysis={"travel": {"y": {"cur": 999 * K}, "m": {"cur": 1 * K}}},
        cost_vals={"travel": [1 * K] * 12},   # 연간 12K$ · 11월 1K$
        basis_month=11,
    )
    hit = [f for f in r.findings if f.rule == "analysis_cur"]
    assert [(f.block, f.fields) for f in hit] == [("y", ["cur"])], "연간만 어긋난 파일인데 짚은 칸이 다르다"
    assert not any("당월 대조" in s for s in r.skipped), "비용 값을 보냈는데 건너뛴 것으로 적었다"


def test_scan_overrides_do_not_save(db):
    """"이번만 50%로 봐줘"는 그 조회에만 적용되고 저장되지 않는다."""
    before = _rules(db)["jump"].pct
    r = _scan(db, overrides={"jump": {"pct": 50}})

    assert [x.pct for x in r.rules if x.rule_key == "jump"] == [50]  # 이번 결과엔 50이 적용됐다
    assert _rules(db)["jump"].pct == before  # 저장된 기준은 그대로


def test_scan_compares_jump_with_the_prev_version_the_server_resolves(db):
    """급변의 비교 상대는 **전실행**(직전 버전)이고 서버가 푼다 — 문구가 "전실행 대비"다.

    - 속보의 전실행 = 전월 실적. 전월 **속보**와 비교하면 안 된다(경고 문구가 "전실행 대비"다).
    - 실적의 전실행 = **같은 달** 속보. 전월 실적이 아니다(확정 전 이상 건수가 그렇게 셌다).
    데이터는 이 테스트 안에서만 만들고 롤백된다(2098-12 · 2099-01, 실제 행과 겹치지 않는 달).
    """
    from app.accounts.overseas.services.entries import bulk_upsert_cost_entries

    bulk_upsert_cost_entries(db, [
        ("DSRA", "actual", "travel", 209812, [12 * K] * 12),    # 전월 실적 — 이번 값과 같다
        ("DSRA", "forecast", "travel", 209812, [1 * K] * 12),   # 전월 속보 — 12배 차이
        ("DSRA", "forecast", "travel", 209901, [1 * K] * 12),   # 같은 달 속보 — 12배 차이
    ])
    db.flush()

    fc = _scan(db, yyyymm=209901, version_type="forecast")
    assert fc.base_label == "98.12 실적", fc.base_label
    assert not any(s.startswith("급변") for s in fc.skipped), fc.skipped
    assert [f for f in fc.findings if f.rule == "jump"] == [], "속보가 전월 속보와 비교됐다"

    ac = _scan(db, yyyymm=209901, version_type="actual")
    assert ac.base_label == "99.01 속보", ac.base_label
    assert [f for f in ac.findings if f.rule == "jump"], "실적이 같은 달 속보와 비교되지 않았다"


def test_scan_ignores_a_base_the_caller_sends(db):
    """base_yyyymm · base_version은 보내도 무시된다
    (비교 상대를 두 곳에서 정하면 또 갈린다)."""
    r = ov.scan_anomalies(AnomalyScanIn(**{
        "lab_pk": "DSRA", "version_type": VER, "yyyymm": YM, "vals": {"travel": [12 * K] * 12},
        "base_yyyymm": 202609, "base_version": "forecast",
    }), db=db)
    assert r.base_label == "" and any(s.startswith("급변") for s in r.skipped), r


def test_scan_rejects_unknown_lab_or_version(db):
    """없는 연구소·버전으로는 검사하지 않는다(조용히 빈 결과를 주면 이상 없음으로 읽힌다)."""
    with pytest.raises(HTTPException):
        _scan(db, lab_pk="NOPE")
    with pytest.raises(HTTPException):
        _scan(db, version_type="made_up")


# ---------- 2026-11 추가: 빈칸 · 기간 합 · 신규 계정 · 증감분석 대조 ----------


def test_blank_cell_is_not_zero():
    """빈칸(null)과 0은 다른 상태다 — 0은 "그 달에 안 썼다"는 보고이고 빈칸은 "아직 안 냈다"다.
    0을 빈칸으로 잡으면 연구소가 0으로 보고한 달마다 경고가 떠서 목록이 무용해진다."""
    blank = _detect({"sal": [10 * K, None] + [10 * K] * 10})
    hit = [f for f in blank if f["rule"] == "missing_cell"]
    assert len(hit) == 1 and hit[0]["months"] == [2] and "2월" in hit[0]["message"]

    zeros = _detect({"sal": [0] * 12})
    assert [f for f in zeros if f["rule"] == "missing_cell"] == []


def test_blank_row_is_not_a_jump():
    """월 칸을 하나도 안 적은 행은 급변이 아니다 — 빈칸을 0으로 세면 "전실행 대비 -100%"로 걸려서
    전실행이 가장 컸던 달 한 칸만 이상값 색이 되고, 빈 시트가 계정마다 다른 자리에 얼룩진다.
    그 행은 빈칸으로만 알린다. 0으로 보고한 행은 금액이 준 것이라 그대로 급변이다."""
    base = {"sal": [100 * K] * 12}
    blank = _detect({"sal": [None] * 12}, base)
    assert [f["rule"] for f in blank] == ["missing_cell"]

    zeros = _detect({"sal": [0] * 12}, base)
    assert [f["rule"] for f in zeros] == ["jump", "missing_reason"]


def test_blank_cells_are_one_finding_per_category():
    """칸이 여러 개 비어도 계정당 한 줄로 묶는다(칸은 months로 다 넘긴다) — 36계정 × 12달을
    건별로 올리면 목록이 수백 줄이 되어 아무도 안 읽는다."""
    hit = [f for f in _detect({"sal": [None] * 12}) if f["rule"] == "missing_cell"]
    assert len(hit) == 1 and hit[0]["months"] == list(range(1, 13))
    assert "외 6칸" in hit[0]["message"]  # 메시지는 앞 6칸만 적고 나머지는 개수로 줄인다


def test_period_mismatch_checks_quarters_and_year():
    """월 합과 파일의 1Q~4Q·연간 칸을 대조한다. 칸 번호는 13~16=1Q~4Q, 17=연간 —
    화면 17칸 표(월 12 + 분기 4 + 연간)의 위치를 그대로 쓴다."""
    vals = {"sal": [10 * K] * 12}  # 분기 30 · 연간 120이 맞다(K$)
    ok = _detect(vals, periods={"sal": [30 * K, 30 * K, 30 * K, 30 * K, 120 * K]})
    assert [f for f in ok if f["rule"] == "period_mismatch"] == []

    bad = _detect(vals, periods={"sal": [30 * K, 30 * K, 30 * K, 30 * K, 999 * K]})
    hit = [f for f in bad if f["rule"] == "period_mismatch"]
    assert len(hit) == 1 and hit[0]["month"] == 17 and "연간" in hit[0]["message"]

    rounding = _detect(vals, periods={"sal": [30.3 * K, None, None, None, None]})  # 반올림 차이는 통과
    assert [f for f in rounding if f["rule"] == "period_mismatch"] == []


def test_period_mismatch_year_cell_is_one_years_worth():
    """기간을 늘려 받은 파일(24·36개월)의 연간 칸은 **1년치**(1~12월)와 대조한다.

    양식의 1Q~4Q·연간 칸은 한 벌뿐이라 2년치 월 열이 와도 1년치를 가리킨다. 월 배열 전체를
    더해서 비교하면 분기 넷은 다 맞는데 연간 칸만 2배로 어긋나 보인다 — 월 500씩 24칸 ·
    분기 1500 · 연간 6000인 파일에서 연간만 이상값으로 칠해진다.
    """
    vals = {"sal": [500] * 24}
    periods = {"sal": [1500, 1500, 1500, 1500, 6000]}
    assert [f for f in _detect(vals, periods=periods) if f["rule"] == "period_mismatch"] == []

    # 1년치 합과 진짜로 어긋나면 그대로 걸린다(2년치 합과 우연히 같은 값도 걸러야 한다).
    hit = [f for f in _detect(vals, periods={"sal": [1500, 1500, 1500, 1500, 12000]})
           if f["rule"] == "period_mismatch"]
    assert len(hit) == 1 and hit[0]["month"] == 17


def test_period_mismatch_skips_blank_period_cells():
    """연구소가 분기 칸을 아예 안 적었으면 기간 불일치로 올리지 않는다 — 그건 빈칸(missing_cell)이
    잡을 일이고, 여기서 또 올리면 같은 칸이 두 번 걸린다."""
    hit = _detect({"sal": [10 * K] * 12}, periods={"sal": [None, None, None, None, None]})
    assert [f for f in hit if f["rule"] == "period_mismatch"] == []


def test_period_mismatch_covers_outsourcing_rows():
    """외주용역은 계정이 아니라 업체 행이라, 행 이름으로 가리킨다."""
    rows = [{"label": "ACME Design", "months": [1 * K] * 12, "periods": [3 * K, 3 * K, 3 * K, 3 * K, 13 * K]}]
    hit = [f for f in _detect({}, outs_rows=rows) if f["rule"] == "period_mismatch"]
    assert len(hit) == 1
    assert hit[0]["row_label"] == "ACME Design" and hit[0]["category_key"] == "outs"


def test_new_category_has_no_amount_floor():
    """급변의 "신규"와 달리 금액 하한이 없다 — 금액이 작아도 계정이 하나 는 건 양식이 바뀌었다는
    신호라 담당자가 알아야 한다. 전실행이 없으면(비교 불가) 올리지 않는다."""
    tiny = _detect({"oth": [0.1 * K] * 12}, {"sal": [10 * K] * 12})
    assert [f["rule"] for f in tiny if f["rule"] == "jump"] == []  # 금액이 작아 급변은 안 걸린다
    hit = [f for f in tiny if f["rule"] == "new_category"]
    assert len(hit) == 1 and hit[0]["month"] is None  # 행 전체 표시

    no_base = _detect({"oth": [0.1 * K] * 12})
    assert [f for f in no_base if f["rule"] == "new_category"] == []


def test_analysis_prev_column_must_match_our_base():
    """증감분석의 전실행 열은 연구소가 전월 파일을 보고 옮겨 적는 칸이라, 본사 값과 어긋나면
    비교 기준 자체가 다른 것이다.

    비교 상대는 **전실행(직전 버전)**이다 — 급변(base_vals)과 같은 버전이지만 연구소 단위(파트 합)로
    읽어서 analysis_bases로 따로 받는다(서버가 resolve_bases로 풀어 넣는다).
    """
    prev = {"sal": [10 * K] * 12}  # 본사 전실행 합계 120K$
    same = _detect({}, analysis={"sal": {"y": {"prev": 120 * K}, "m": {}}}, abases={"prev": prev})
    assert [f for f in same if f["rule"] == "analysis_prev"] == []

    diff = _detect({}, analysis={"sal": {"y": {"prev": 99 * K}, "m": {}}}, abases={"prev": prev})
    hit = [f for f in diff if f["rule"] == "analysis_prev"]
    assert len(hit) == 1 and "99" in hit[0]["message"] and "120" in hit[0]["message"]
    # 칸을 짚어야 그 칸만 칠린다(화면 ovModFlags의 ablk) — 블록 세 칸을 다 칠하면 고칠 자리가 가려진다.
    assert hit[0]["block"] == "y" and hit[0]["fields"] == ["prev"]

    # 연구소는 K$를 소수 한 자리까지 적어 보내고 우리 합계는 $ 원본이라, 제대로 옮겨 적어도
    # 수백 달러가 남는다. 그 반올림까지 걸리면 모든 계정이 "전실행 불일치"가 된다.
    rounded = {"sal": [10 * K + 37.31] * 12}          # 본사 합계 $120,447.72
    ok = _detect({}, analysis={"sal": {"y": {"prev": 120.4 * K}, "m": {}}}, abases={"prev": rounded})
    assert [f for f in ok if f["rule"] == "analysis_prev"] == []

    # 비교 상대를 안 주면 그 대조는 아예 안 돈다 — 서버가 skipped로 밝힌다(여기서 지어내지 않는다).
    assert [f for f in _detect({}, analysis={"sal": {"y": {"prev": 99 * K}, "m": {}}})
            if f["rule"] == "analysis_prev"] == []


def test_analysis_three_columns_are_checked_in_both_blocks():
    """증감분석 세 열을 각자의 상대와 맞대본다 — PLAN은 경영계획, 전실행 열은 직전 버전,
    당월 열은 **같은 파일로 온 비용 시트**다. 왼쪽 덩어리(연간)는 12개월 합, 오른쪽(당월)은
    기준월 한 칸이 기준이다.

    한 열·한 블록만 보면 PLAN을 지난 차수 값으로 적어 보내거나 당월 열이 비용 시트와 다른
    파일도 "이상 없음"으로 통과한다 — 같은 파일 안에서 두 시트가 서로 다른 금액을 말하는데
    어느 쪽을 저장해도 틀린 보고가 된다.
    """
    abases = {
        "plan": {"sal": [10 * K] * 12},   # 경영계획: 연간 120K$ · 11월 10K$
        "prev": {"sal": [20 * K] * 12},   # 전실행:   연간 240K$ · 11월 20K$
        "cur": {"sal": [30 * K] * 12},    # 비용 시트: 연간 360K$ · 11월 30K$
    }
    good = {"sal": {
        "y": {"plan": 120 * K, "prev": 240 * K, "cur": 360 * K},
        "m": {"plan": 10 * K, "prev": 20 * K, "cur": 30 * K},
    }}
    assert [f for f in _detect({}, analysis=good, basis_month=11, abases=abases)
            if f["rule"].startswith("analysis_") and f["rule"] != "analysis_missing"] == []

    bad = {"sal": {
        "y": {"plan": 111 * K, "prev": 240 * K, "cur": 999 * K},
        "m": {"plan": 10 * K, "prev": 77 * K, "cur": 30 * K},
    }}
    hit = {(f["rule"], f["block"]): f for f in _detect({}, analysis=bad, basis_month=11, abases=abases)
           if f["rule"] in ("analysis_plan", "analysis_prev", "analysis_cur")}
    assert set(hit) == {("analysis_plan", "y"), ("analysis_cur", "y"), ("analysis_prev", "m")}
    assert hit[("analysis_prev", "m")]["fields"] == ["prev"]
    # 당월 블록 지적은 몇 월인지를 문장에 적는다 — "당월"로만 적으면 지난 파일을 다시 볼 때 못 읽는다.
    assert "11월" in hit[("analysis_prev", "m")]["message"]


def test_analysis_subtotal_rows_compare_against_their_leaves():
    """소계·합계 행은 하위 계정 합과 맞대본다 — 본사는 소계를 저장하지 않는다(sum_mismatch와 같은
    사정). 그냥 찾으면 전부 "본사에 없음"이 되어, 소계 행을 적어 보낸 파일이 통째로 걸렸다."""
    leaves = {k: [1 * K] * 12 for k in resolve_leaves("lab")}
    n = len(resolve_leaves("lab"))
    ok = _detect({}, analysis={"lab": {"y": {"plan": n * 12 * K}, "m": {}}}, abases={"plan": leaves})
    assert [f for f in ok if f["rule"] == "analysis_plan"] == []

    bad = _detect({}, analysis={"lab": {"y": {"plan": 1 * K}, "m": {}}}, abases={"plan": leaves})
    assert [f["rule"] for f in bad if f["rule"] == "analysis_plan"] == ["analysis_plan"]


def test_analysis_plan_treats_a_missing_account_as_zero():
    """경영계획에 없는 계정은 "0으로 편성한 것"이다 — 거기에 금액을 적어 보냈으면 불일치다.
    전실행·비용 시트 열은 반대로 건너뛴다: 그 사실을 다른 기준이 이미 짚는다(전실행에 없던 값 ·
    비용 카드의 "파일에 이 행이 없습니다")."""
    a = {"travel": {"y": {"plan": 50 * K, "prev": 50 * K, "cur": 50 * K}, "m": {}}}
    got = {f["rule"] for f in _detect({}, analysis=a, abases={"plan": {}, "prev": {}, "cur": {}})}
    assert "analysis_plan" in got
    assert "analysis_prev" not in got and "analysis_cur" not in got


def test_analysis_current_block_blanks_are_reported():
    """당월 블록은 그 달 보고의 본문이라 비면 읽을 게 없다. 연간 블록 빈칸은 여기서 안 본다."""
    hit = [
        f for f in _detect({}, analysis={"sal": {"y": {"prev": None}, "m": {"plan": 10 * K, "prev": None, "cur": 12 * K}}})
        if f["rule"] == "analysis_missing"
    ]
    assert len(hit) == 1 and "prev" in hit[0]["message"] and hit[0]["block"] == "m"


def test_new_rules_can_be_turned_off_like_the_old_ones():
    """새 기준도 기존 기준과 같은 스위치를 탄다 — 챗봇에서 끄면 그 검사만 빠진다."""
    off = _detect(
        {"sal": [None] * 12}, {"oth": [1 * K] * 12},
        missing_cell={"enabled": False}, new_category={"enabled": False},
    )
    assert [f["rule"] for f in off if f["rule"] in ("missing_cell", "new_category")] == []


def test_scan_reports_checks_it_skipped_for_missing_input(db):
    """입력이 없어서 못 한 검사는 "이상 없음"과 구분되게 밝힌다."""
    r = _scan(db)
    assert any("기간 합" in s for s in r.skipped)
    assert any("증감분석" in s for s in r.skipped)
    # "신규 계정"이 아니라 "전실행에 없던 값"이다 — 신규는 공통코드(사용 중)에 없는 이름으로 온
    # 행의 몫이고(화면 ovRowKey · row_alias), 이 기준은 계정은 있고 값이 새로 생긴 경우다.
    assert any("전실행에 없던 값" in s for s in r.skipped)


def test_headcount_period_cells_are_checked_in_people_not_dollars():
    """인력(명) 행의 분기 칸도 걸린다 — 금액 허용값($500)이 명수를 묻어 버리면 안 된다.

    왜 필요한가: 인력을 월 100명씩 적고 1Q~4Q 칸에 300(평균이 아니라 합)을 적어 보낸 파일에서, 금액
    허용값을 쓰면 차이 200이 허용값 500 안이라 분기 넷이 조용히 통과한다. 같은 어긋남인데 칸에
    따라 걸리고 안 걸리면 담당자는 분기 칸을 "맞는 값"으로 읽는다. 값은 파일에 적혀 온 그대로
    보여 주고(화면이 그 값을 그린다) 어긋난 칸만 짚는 것이 이 검사의 몫이다.
    """
    # 인력의 분기 · 연간 칸은 월 평균이다(양식 · 미리보기 표와 같은 규칙) — 평균으로 적어 온 칸은 맞는 값이다.
    ok = _detect({"hc": [52, 52, 53] + [55] * 9}, periods={"hc": [52.3, 55, 55, 55, 54.6]})
    assert not [f for f in ok if f["rule"] == "period_mismatch"], "월 평균으로 적은 인력 분기 칸은 맞다"

    hc = _detect({"hc": [100] * 12}, periods={"hc": [300, 300, 300, 300, 1200]})
    pm = [f for f in hc if f["rule"] == "period_mismatch"]
    assert [f["month"] for f in pm] == [13, 14, 15, 16, 17], (
        "분기 1Q~4Q(13~16)와 연간(17)이 모두 걸려야 한다: " + str([(f["month"], f["message"]) for f in pm])
    )
    assert "100명" in pm[0]["message"] and "$" not in pm[0]["message"], (
        "명수를 금액으로 적으면(100명 → $0.1K) 경고를 읽을 수 없다: " + pm[0]["message"]
    )

    # 금액 행의 허용값은 그대로다 — 반올림 차이($0.4K)로 경고가 늘어나면 아무도 안 읽는다.
    sal = _detect({"sal": [100 * K] * 12}, periods={"sal": [300 * K + 400, 300 * K, 300 * K, 300 * K, 1200 * K]})
    assert not [f for f in sal if f["rule"] == "period_mismatch"]


def test_empty_subtotal_row_is_not_a_sum_mismatch():
    """연구소가 소계 행을 비워 보냈으면 합계 불일치가 아니다 — 빈칸은 0이 아니다.

    왜 필요한가: 소계 칸이 전부 빈 파일에서 "파일의 합계 $0.0K ≠ 하위 항목 합 $6,000K"가 소계
    행마다 떴다(개발비 · 인원성경비 · 자산성경비 … 9줄). 소계를 비워 보내는 건 정상이고 화면은
    하위 합으로 계산해 그린다 — 틀린 값을 보낸 게 아닌데 "이상값"으로 칠하면, 담당자는 진짜
    틀린 줄을 찾으려고 9줄을 하나씩 열어 보게 된다.
    """
    leaves = {"dep": [100 * K] * 12, "amort": [100 * K] * 12, "rent": [100 * K] * 12,
              "repair": [100 * K] * 12, "ins": [100 * K] * 12}
    blank = _detect(leaves, sums={"asset": [None] * 12})
    assert not [f for f in blank if f["rule"] == "sum_mismatch"], (
        "빈 소계 행을 0으로 읽고 합계 불일치를 올렸다: "
        + str([f["message"] for f in blank if f["rule"] == "sum_mismatch"])
    )

    # 한 달이라도 적어 왔으면 그 값이 연구소의 보고다 — 그때는 그대로 검사한다.
    partial = _detect(leaves, sums={"asset": [9 * K] + [None] * 11})
    assert [f for f in partial if f["rule"] == "sum_mismatch"], "적어 온 소계는 검사해야 한다"


def test_new_value_in_an_old_account_is_reported_once_as_a_jump():
    """전실행에 0이던 계정에 값이 생기면 **급변 한 줄**이다 — 같은 사실을 두 번 올리지 않는다.

    왜 필요한가: 두 지적은 등급이 달라서(급변=튀는 값 주황, 이쪽=빈칸 파랑) 한 행에 같이 붙으면
    미리보기에서 주황 줄 + 파란 칸이 되고, 파란 칸의 범례("… 새 행")만 본 담당자는 **계정 매칭이
    안 된 새 행**으로 읽는다 — 실제로는 그 계정에 제대로 붙은 행이다.
    """
    base = {"eda": [0] * 12}
    big = _detect({"eda": [100 * K] * 12}, base)
    rules = [f["rule"] for f in big]
    assert "jump" in rules, "전실행 0 → $1,200K는 급변이다"
    assert "new_category" not in rules, (
        "급변이 이미 말한 것을 전실행에 없던 값이 또 올렸다: "
        + str([f["message"] for f in big if f["rule"] == "new_category"])
    )

    # 급변의 금액 하한에 못 미치는 소액은 여전히 이쪽이 맡는다 — 숨기지는 않는다.
    small = _detect({"eda": [1] * 12}, base)
    assert [f["rule"] for f in small if f["rule"] in ("jump", "new_category")] == ["new_category"]


# ---------- 실적 월 변경 · 음수 · 외주용역 건별 (목업 v3 261206 검증 항목) ----------


def test_actual_changed_only_past_months():
    """1월 ~ 기준월 전달만 전실행과 맞댄다. 기준월 이후(전망 달)는 바뀌는 게 정상이라 보지 않는다."""
    base = {"sal": [100 * K] * 12}
    cur = {"sal": [100 * K, 103 * K] + [100 * K] * 8 + [150 * K] * 2}  # 2월 실적 수정 · 11~12월 전망 변경
    hit = [f for f in _detect(cur, base, basis_month=9) if f["rule"] == "actual_changed"]
    assert len(hit) == 1 and hit[0]["months"] == [2] and "2월" in hit[0]["message"]
    # 반올림 차이(허용값 이하)는 넘긴다
    tiny = {"sal": [100 * K + 400] + [100 * K] * 11}
    assert [f for f in _detect(tiny, base, basis_month=9) if f["rule"] == "actual_changed"] == []
    # 기준월을 모르면 지어내지 않는다
    assert [f for f in _detect(cur, base) if f["rule"] == "actual_changed"] == []


def test_negative_skips_nonop():
    """음수는 비용 입력 칸만 본다 — 영업외수지는 수익이 크면 음수가 정상이다."""
    got = _detect({"travel": [1 * K, -2 * K] + [1 * K] * 10, "nonop": [-5 * K] * 12})
    neg = [f for f in got if f["rule"] == "negative"]
    assert [(f["category_key"], f["months"]) for f in neg] == [("travel", [2])]


def _outs(project, company, desc, months):
    return {"label": f"{company} · {project} · {desc}", "project": project, "company": company,
            "description": desc, "months": months, "periods": []}


def test_outs_prev_change_new_ended():
    """외주용역은 건(과제 · 업체 · 내용) 단위로 전실행과 맞댄다 — 변동 · 신규 · 종료를 각각 알린다."""
    base = [
        {"key": ("P1", "V1", "D1"), "label": "V1 · P1 · D1", "months": [10 * K] * 12},
        {"key": ("P2", "V2", "D2"), "label": "V2 · P2 · D2", "months": [5 * K] * 12},
        {"key": ("P3", "V3", "D3"), "label": "V3 · P3 · D3", "months": [1 * K] * 12},
    ]
    rows = [
        _outs("P1", "V1", "D1", [12 * K] * 12),   # +20%, $24K → 변동
        _outs("P2", "V2", "D2", [5 * K] * 12),    # 같음
        _outs("P4", "V4", "D4", [0.1 * K] * 12),  # 신규 (금액 하한 없음)
    ]
    rules = anomaly.merged_rules([])
    got = [f for f in anomaly.detect(
        vals={}, base_vals=None, sums=None, reasons=None, rules=rules, group_calc=GROUP_CALC,
        label_of=category_label, leaves_of=resolve_leaves, outs_rows=rows, base_outs_rows=base,
    ) if f["rule"] == "outs_prev"]
    assert sorted((f["kind"], f["row_label"].split(" · ")[0]) for f in got) == [
        ("change", "V1"), ("ended", "V3"), ("new", "V4"),
    ]
    # 비교할 전실행 목록이 없으면(None) 전부 신규로 올리지 않는다
    none = anomaly.detect(
        vals={}, base_vals=None, sums=None, reasons=None, rules=rules, group_calc=GROUP_CALC,
        label_of=category_label, leaves_of=resolve_leaves, outs_rows=rows, base_outs_rows=None,
    )
    assert [f for f in none if f["rule"] == "outs_prev"] == []


def test_next_year_sheet_is_compared_with_next_year_of_the_base(db):
    """27년 시트(year_offset=1)는 전실행의 27년 값과 비교한다 — 26년 값과 비교하면 모든 칸이 급변으로 걸린다.
    실적 달이 없으므로 실적 월 변경 검사는 건너뛴다(건너뛴 이유는 skipped에 남는다)."""
    from app.accounts.overseas.schemas import AnomalyScanIn
    from app.accounts.overseas.services import anomaly_rules as ar

    seen = {}

    def fake_base(db_, lab_pk, vt, ym, wide):
        return {"travel": [10 * K] * 12 + [50 * K] * 12}

    orig = ar.base_months
    ar.base_months = fake_base
    try:
        class P:
            has_data, resolved_label, fallback_note = True, "26.10 실적", ""
            version_type, yyyymm, version_code = "actual", 202610, ""
        orig_rb = ar.resolved_bases
        ar.resolved_bases = lambda db_, body: {"prev": P()}
        try:
            body = AnomalyScanIn(lab_pk="SIRC", version_type="forecast", yyyymm=202611,
                                 vals={"travel": [50 * K] * 12}, basis_month=11, year_offset=1)
            out = ar.scan(db, body)
            seen["jump"] = [f for f in out.findings if f.rule == "jump"]
            seen["skipped"] = out.skipped
        finally:
            ar.resolved_bases = orig_rb
    finally:
        ar.base_months = orig
    assert not seen["jump"], "27년 값(50)을 전실행 26년 값(10)과 비교했다"
    assert any("다음 해 시트에는 실적 달이 없습니다" in s for s in seen["skipped"])


def test_period_check_follows_the_account_setting():
    """[업로드 양식 관리]에서 평균으로 고른 계정은 분기 · 연간 칸을 월 평균과 맞대고, 합으로 고른 인력은 월 합과 맞댄다."""
    K = 1000
    vals = {"sal": [100 * K] * 12, "hc": [10] * 12}
    per = {"sal": [100 * K] * 4 + [100 * K], "hc": [30, 30, 30, 30, 120]}
    got = _detect(vals, periods=per, avg_keys={"sal"})
    assert not [f for f in got if f["rule"] == "period_mismatch"]
    # 같은 파일을 기본 설정(인력만 평균)으로 보면 둘 다 어긋난다
    got = _detect(vals, periods=per)
    assert {f["category_key"] for f in got if f["rule"] == "period_mismatch"} == {"sal", "hc"}


# ---------- 행 · 열 조건 ----------


def test_row_condition_overrides_the_sheet_wide_rule_for_that_account_only():
    """"급여는 5% 넘으면 알려줘" — 급여 행만 5%로 보고 나머지는 전체 기준(10%) 그대로다.
    조건이 안 정한 금액 기준은 전체 기준 것을 물려받는다."""
    vals = {"sal": [10.7 * K] * 12, "travel": [10.7 * K] * 12}       # 둘 다 +7%, 변동액 $8.4K
    base = {"sal": [10 * K] * 12, "travel": [10 * K] * 12}
    assert [f for f in _detect(vals, base) if f["rule"] == "jump"] == []

    hit = [f["category_key"] for f in _detect(vals, base, rows=[_cond("jump", "sal", pct=5)]) if f["rule"] == "jump"]
    assert hit == ["sal"]

    # +7%, 변동액 $84K — 조건의 비율(50%)에는 못 미치지만 물려받은 금액 기준($10K)을 넘는다
    big = {"sal": [107 * K] * 12}
    assert [f["category_key"] for f in _detect(big, {"sal": [100 * K] * 12}, rows=[_cond("jump", "sal", pct=50)])
            if f["rule"] == "jump"] == ["sal"]


def test_column_condition_turns_a_check_off_for_that_column_only():
    """"12월은 빈칸 안 알려줘도 돼" — 12월 칸만 빈칸 검사에서 빠진다."""
    vals = {"sal": [10 * K] * 10 + [None, None]}
    off_dec = [_cond("missing_cell", col_key="m12", enabled=False)]
    hit = [f for f in _detect(vals, rows=off_dec) if f["rule"] == "missing_cell"]
    assert len(hit) == 1 and hit[0]["months"] == [11]


def test_the_narrower_condition_wins():
    """한 칸에 조건이 여럿 걸리면 좁은 대상이 이긴다 — 행+열 > 행 > 열 > 전체."""
    vals = {"sal": [None] * 12, "bonus": [None] * 12}
    rows = [
        _cond("missing_cell", col_key="m12", enabled=False),               # 12월 열은 안 본다
        _cond("missing_cell", "sal", enabled=True),                        # 그래도 급여 행은 본다
        _cond("missing_cell", "sal", "m1", enabled=False),                 # 급여 1월만은 안 본다
    ]
    hit = {f["category_key"]: f["months"] for f in _detect(vals, rows=rows) if f["rule"] == "missing_cell"}
    assert hit == {"sal": list(range(2, 13)), "bonus": list(range(1, 12))}


def test_a_rule_turned_off_sheet_wide_still_runs_where_a_condition_turns_it_on():
    """전체는 꺼 두고 특정 행에만 켠 항목 — 그 행은 검사한다."""
    vals = {"sal": [-1 * K] + [10 * K] * 11, "travel": [-1 * K] + [10 * K] * 11}
    hit = [f["category_key"] for f in _detect(vals, rows=[_cond("negative", "sal")], negative={"enabled": False})
           if f["rule"] == "negative"]
    assert hit == ["sal"]


def test_period_columns_can_carry_their_own_tolerance():
    """연간 열만 허용 오차를 넓힌다 — 분기 칸은 전체 기준(0.5K$) 그대로 걸린다."""
    vals = {"sal": [10 * K] * 12}
    periods = {"sal": [32 * K, 30 * K, 30 * K, 30 * K, 122 * K]}        # 1Q · 연간이 2K$씩 어긋난다
    wide_year = [_cond("period_mismatch", col_key="y", amount=5 * K)]
    hit = [f["month"] for f in _detect(vals, periods=periods, rows=wide_year) if f["rule"] == "period_mismatch"]
    assert hit == [13]


def test_condition_rows_are_listed_under_their_item_and_can_be_deleted(db):
    """조건 줄은 그 항목의 기본 줄 바로 뒤에 온다. 추가 · 수정 · 삭제가 이력에 대상과 함께 남는다."""
    n_base = len(ov.list_anomaly_rules(db=db))
    out = ov.upsert_anomaly_rule(AnomalyRuleIn(rule_key="jump", category_key="sal", pct=5), db=db)
    assert len(out) == n_base + 1
    i = next(i for i, r in enumerate(out) if r.rule_key == "jump" and not r.category_key)
    cond = out[i + 1]
    assert (cond.rule_key, cond.category_key, cond.target) == ("jump", "sal", "급여 행")
    assert cond.pct == 5 and cond.amount == out[i].amount            # 안 정한 금액은 기본 줄 값을 따른다
    assert "5%" in cond.desc and cond.id
    assert out[i].row_kind == "leaf" and out[i].col_opts == []        # 급변은 행만 고를 수 있다
    assert _rules(db)["jump"].pct == out[i].pct                       # 기본 줄은 그대로다

    hist = ov.list_anomaly_rule_history(db=db)[0]
    assert (hist.category_key, hist.target, hist.before) == ("sal", "급여 행", None) and hist.after["pct"] == 5

    ov.upsert_anomaly_rule(AnomalyRuleIn(rule_key="jump", category_key="sal", enabled=False), db=db)
    assert len(ov.list_anomaly_rules(db=db)) == n_base + 1            # 같은 대상은 한 줄 — 새로 생기지 않는다

    out = ov.delete_anomaly_rule(cond.id, db=db)
    assert len(out) == n_base
    assert ov.list_anomaly_rule_history(db=db)[0].after is None


def test_an_added_item_can_carry_its_own_name(db):
    """추가한 항목은 이름을 붙일 수 있다 — 안 붙이면 검사 종류 이름으로 보인다.
    한 번에 이름 · 대상 · 값을 다 보내 만든다. 기본 항목의 이름은 바꾸지 못한다."""
    out = ov.upsert_anomaly_rule(
        AnomalyRuleIn(rule_key="jump", category_key="sal", label="급여 급변", pct=5, amount=20 * K, enabled=True), db=db)
    item = next(r for r in out if r.category_key == "sal")
    assert (item.label, item.target, item.sheet, item.pct, item.amount) == ("급여 급변", "급여 행", "비용", 5, 20 * K)
    assert _rules(db)["jump"].label == "급변"

    out = ov.upsert_anomaly_rule(AnomalyRuleIn(rule_key="jump", category_key="travel", pct=7), db=db)
    assert next(r for r in out if r.category_key == "travel").label == "급변"

    with pytest.raises(HTTPException) as e:
        ov.upsert_anomaly_rule(AnomalyRuleIn(rule_key="jump", label="내 급변"), db=db)
    assert e.value.status_code == 400


def test_approval_sentence_says_add_or_change_in_screen_words(db):
    """챗봇 승인 카드의 문장 — 새 줄이 생기면 '추가', 있던 줄이면 '바꿉니다'라고 하고, 계정 키(sal) · 인자 이름
    (pct) 대신 화면 말(급여 행 · 5%)로 적는다. 문장을 만든다고 저장되지는 않는다."""
    from app.accounts.overseas.services import anomaly_rules as svc

    n = len(ov.list_anomaly_rules(db=db))
    add = svc.change_note(db, AnomalyRuleIn(rule_key="jump", category_key="sal", pct=5))
    assert add.startswith("검증 항목을 추가합니다 — 급변 · 급여 행: 전실행 대비 5% 이상 또는 변동액 $10K 이상")
    assert "sal" not in add and "pct" not in add
    assert len(ov.list_anomaly_rules(db=db)) == n

    ov.upsert_anomaly_rule(AnomalyRuleIn(rule_key="jump", category_key="sal", pct=5), db=db)
    again = svc.change_note(db, AnomalyRuleIn(rule_key="jump", category_key="sal", pct=7))
    assert again == ("검증 항목 기준을 바꿉니다 — 급변 · 급여 행: 전실행 대비 5% 이상 또는 변동액 $10K 이상"
                     " → 전실행 대비 7% 이상 또는 변동액 $10K 이상")
    assert svc.change_note(db, AnomalyRuleIn(rule_key="jump", category_key="sal", pct=5)).startswith("바뀌는 것이 없습니다")
    assert svc.change_note(db, AnomalyRuleIn(rule_key="jump", category_key="sal", enabled=False)) == "검증 항목을 끕니다 — 급변 · 급여 행"

    # 기본 항목(전체)
    assert svc.change_note(db, AnomalyRuleIn(rule_key="급변", pct=50)) == (
        "검증 항목 기준을 바꿉니다 — 급변 · 전체: 전실행 대비 10% 이상 또는 변동액 $10K 이상"
        " → 전실행 대비 50% 이상 또는 변동액 $10K 이상")
    assert svc.change_note(db, AnomalyRuleIn(rule_key="missing_reason", enabled=False)) == "검증 항목을 끕니다 — 사유 누락 · 전체"
    assert svc.change_note(db, AnomalyRuleIn(rule_key="jump", reset=True)).startswith("검증 항목을 기본값으로 되돌립니다 — 급변 · 전체")
    # 열에 거는 항목 · 끈 채로 추가 · 이름 붙여 추가
    off = svc.change_note(db, AnomalyRuleIn(rule_key="missing_cell", col_key="m12", enabled=False))
    assert off.startswith("검증 항목을 추가합니다 — 빈칸 · 12월 열: 이 대상은 검사하지 않음")
    assert svc.change_note(db, AnomalyRuleIn(rule_key="jump", category_key="travel", label="출장 급변", pct=30)).startswith(
        "검증 항목을 추가합니다 — 출장 급변 · ")
    # 읽을 수 없는 요청은 문장을 만들지 않는다(거절은 저장 단계가 한다)
    assert svc.change_note(db, AnomalyRuleIn(rule_key="nope", pct=5)) is None
    assert svc.change_note(db, AnomalyRuleIn(rule_key="jump", category_key="없는계정", pct=5)) is None


def test_a_save_that_changes_nothing_is_bounced():
    """"12월은 빈칸 안 알려줘도 돼"에 모델이 끄기를 빼먹고 대상만 보내면, 승인받기 전에 돌려보내 다시 부르게 한다 —
    그대로 저장되면 효과 없는 줄만 생긴다. 값이나 사용 여부가 있으면 통과한다."""
    from app.shared.endpoints.chat import _anomaly_empty_hint as hint

    assert "enabled=false" in hint("set_anomaly_rule", {"rule_key": "missing_cell", "col_key": "m12", "note": "12월은 빈칸 안 알려줘도 돼"})
    assert hint("set_anomaly_rule", {"rule_key": "missing_cell", "col_key": "m12", "enabled": False}) is None
    assert hint("set_anomaly_rule", {"rule_key": "jump", "category_key": "sal", "pct": 5}) is None
    assert hint("set_anomaly_rule", {"rule_key": "jump", "reset": True}) is None
    assert hint("delete_anomaly_rule_target", {"rule_id": 1}) is None


def test_a_period_the_user_named_must_not_be_dropped():
    """"12월은 빈칸 안 알려줘도 돼"에 모델이 12월 열을 빼고 끄기만 보내면 빈칸 검사 전체가 꺼진다 — 승인 전에 돌려보낸다.
    열을 넣었거나 기간을 말하지 않았으면 통과한다. 그 열에 못 거는 검사(급변)는 저장하지 말고 물으라고 한다."""
    from app.shared.endpoints.chat import _anomaly_period_hint as hint

    said = "12월은 빈칸 안 알려줘도 돼"
    assert "col_key=m12" in hint("set_anomaly_rule", {"rule_key": "missing_cell", "enabled": False, "note": said})
    assert hint("set_anomaly_rule", {"rule_key": "missing_cell", "col_key": "m12", "enabled": False, "note": said}) is None
    assert hint("set_anomaly_rule", {"rule_key": "missing_cell", "enabled": False, "note": "빈칸은 안 알려줘도 돼"}) is None
    assert "col_key=q3" in hint("set_anomaly_rule", {"rule_key": "빈칸", "enabled": False, "note": "3분기는 빈칸 빼줘"})
    assert "col_key=y" in hint("set_anomaly_rule", {"rule_key": "period_mismatch", "amount": 1, "note": "연간 합은 1K까지 봐줘"})
    cannot = hint("set_anomaly_rule", {"rule_key": "jump", "pct": 20, "note": "12월은 급변 20% 넘을 때만 알려줘"})
    assert "걸 수 없는 검사" in cannot and "물어라" in cannot
    assert hint("set_anomaly_rule", {"rule_key": "jump", "pct": 20, "note": "급변은 20% 넘을 때만 알려줘"}) is None
    assert hint("set_anomaly_rule", {"rule_key": "jump", "pct": 20, "note": "2026년 기준 120% 넘으면"}) is None


def test_a_target_the_check_cannot_take_is_bounced_before_approval():
    """급변을 12월 열에, 합계 불일치를 입력 계정에 거는 요청은 승인 카드를 띄우기 전에 돌려보낸다 —
    저장 단계에서야 거절되면 사용자는 "추가합니다"에 승인을 누른 뒤 실패를 본다."""
    from app.shared.endpoints.chat import _anomaly_target_hint as hint

    assert "걸 수 없습니다" in hint("set_anomaly_rule", {"rule_key": "jump", "col_key": "m12", "pct": 20})
    assert "소계·합계 행에 겁니다" in hint("set_anomaly_rule", {"rule_key": "sum_mismatch", "category_key": "sal", "amount": 1})
    assert hint("set_anomaly_rule", {"rule_key": "jump", "category_key": "sal", "pct": 5}) is None
    assert hint("set_anomaly_rule", {"rule_key": "missing_cell", "col_key": "m12", "enabled": False}) is None
    assert hint("set_anomaly_rule", {"rule_key": "jump", "pct": 50}) is None


def test_adding_an_item_with_nothing_to_apply_is_rejected(db):
    """대상만 있고 기준값도 사용 여부도 없는 추가는 받지 않는다 — 전체 기준과 똑같은 줄이 하나 더 생길 뿐이다."""
    n = len(ov.list_anomaly_rules(db=db))
    with pytest.raises(HTTPException) as e:
        ov.upsert_anomaly_rule(AnomalyRuleIn(rule_key="missing_cell", col_key="m12"), db=db)
    assert e.value.status_code == 400
    assert len(ov.list_anomaly_rules(db=db)) == n
    out = ov.upsert_anomaly_rule(AnomalyRuleIn(rule_key="missing_cell", col_key="m12", enabled=False), db=db)
    assert [(r.target, r.enabled) for r in out if r.col_key == "m12"] == [("12월 열", False)]


def test_delete_sentence_names_the_row_not_its_id(db):
    """삭제 승인 문장은 번호가 아니라 어느 줄인지(이름 · 대상 · 기준)를 말한다. 기본 항목 · 없는 번호는 문장이 없다."""
    from app.accounts.overseas.services import anomaly_rules as svc

    out = ov.upsert_anomaly_rule(AnomalyRuleIn(rule_key="jump", category_key="sal", pct=5), db=db)
    rid = next(r.id for r in out if r.category_key == "sal")
    note = svc.delete_note(db, rid)
    assert note.startswith("검증 항목을 삭제합니다 — 급변 · 급여 행: 전실행 대비 5% 이상")
    assert str(rid) not in note
    assert svc.delete_note(db, _rules(db)["jump"].id) is None
    assert svc.delete_note(db, 10**9) is None
    assert any(r.id == rid for r in ov.list_anomaly_rules(db=db))


def test_tool_result_tells_added_from_changed():
    """챗봇 도구 결과 — 저장 전후 목록을 견줘 '추가했습니다' · '변경했습니다' · '바뀐 것이 없습니다'를 가린다.
    기본 기준을 바꿔서 따라 바뀐 다른 줄은 이 요청의 결과로 치지 않는다."""
    from app.mcp_server import _anomaly_change_result as res

    def row(rk, cat="", col="", pct=10, **kw):
        return dict({"id": None, "rule_key": rk, "category_key": cat, "col_key": col, "label": "급변",
                     "target": "급여 행" if cat else "전체", "desc": f"{pct}%", "enabled": True, "pct": pct}, **kw)

    base, sal5, sal7 = row("jump"), row("jump", "sal", pct=5, id=3), row("jump", "sal", pct=7, id=3)
    added = res([base], [base, sal5], "sal", "")
    assert added["result"] == "검증 항목을 추가했습니다" and added["item"]["target"] == "급여 행"
    changed = res([base, sal5], [base, sal7], "sal", "")
    assert changed["result"] == "검증 항목 기준을 변경했습니다"
    assert (changed["before"]["desc"], changed["item"]["desc"]) == ("5%", "7%")
    assert res([base, sal5], [base, sal5], "sal", "")["result"].startswith("바뀐 것이 없습니다")
    base50 = row("jump", pct=50)
    assert res([base, sal5], [base50, sal5], "", "")["item"]["target"] == "전체"


def test_base_items_cannot_be_deleted_and_bad_targets_are_rejected(db):
    """기본 검증 항목은 지우지 못한다(끄기만). 그 항목이 못 거는 대상은 받지 않는다."""
    base_id = _rules(db)["jump"].id
    assert base_id
    with pytest.raises(HTTPException) as e:
        ov.delete_anomaly_rule(base_id, db=db)
    assert e.value.status_code == 400

    for body in [
        AnomalyRuleIn(rule_key="jump", col_key="m12", pct=5),                  # 급변은 연간 합으로 봐서 열이 없다
        AnomalyRuleIn(rule_key="jump", category_key="labor", pct=5),           # 소계 행에는 급변을 걸지 않는다
        AnomalyRuleIn(rule_key="sum_mismatch", category_key="sal", amount=1),  # 합계 불일치는 소계 행에 건다
        AnomalyRuleIn(rule_key="period_mismatch", col_key="m3", amount=1),     # 기간 합은 분기 · 연간 열만
        AnomalyRuleIn(rule_key="missing_column", category_key="sal", enabled=False),
        AnomalyRuleIn(rule_key="missing_cell", category_key="없는계정", enabled=False),
        AnomalyRuleIn(rule_key="missing_cell", category_key="sal", amount=1),  # 빈칸은 금액 기준이 없다
        AnomalyRuleIn(rule_key="jump", category_key="sal", reset=True),
    ]:
        with pytest.raises(HTTPException) as e:
            ov.upsert_anomaly_rule(body, db=db)
        assert e.value.status_code == 400, body


def test_scan_applies_saved_conditions(db):
    """저장한 조건이 검사에 실제로 걸린다 — 12월 빈칸 조건을 끄면 그 칸이 findings에서 빠진다."""
    vals = {"travel": [12 * K] * 11 + [None]}
    before = [f for f in _scan(db, vals=vals).findings if f.rule == "missing_cell"]
    assert before and before[0].months == [12]

    ov.upsert_anomaly_rule(AnomalyRuleIn(rule_key="missing_cell", col_key="m12", enabled=False), db=db)
    assert [f for f in _scan(db, vals=vals).findings if f.rule == "missing_cell"] == []
