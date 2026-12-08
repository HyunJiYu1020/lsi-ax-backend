"""업로드 양식의 계정코드 열 — 지금 양식은 구분이 A열이고 계정코드는 맨 오른쪽 숨김 열이다.

파서는 머리글이 '계정코드'인 열을 찾아 그 값으로 계정을 고른다. 그래서
  - 연구소가 구분 · Cost Element 글자를 고쳐 적어도 코드만 남아 있으면 같은 계정으로 읽히고,
  - 코드가 A열에 있던 옛 양식(test_upload_validation_crosscheck의 HDR)도 그대로 읽히며,
  - 계정코드 열이 비고 오른쪽 '추가 열'이나 계정 목록에 없는 행으로 새지 않는다.
프런트를 베껴 적지 않고 js_upload_harness.mjs로 core.js를 실제 실행한다.
"""

from tests.overseas.test_upload_validation_crosscheck import (  # noqa: F401
    cost_card,
    lab_card,
    pytestmark,
    run_js,
)

MON = ["JAN", "FEB", "MAR", "APR", "MAY", "JUN", "JUL", "AUG", "SEP", "OCT", "NOV", "DEC"]
Q = ["1Q", "2Q", "3Q", "4Q", "'26"]
HDR = ["구분", "Cost Element"] + MON + Q + ["비고", "계정코드"]


def row(ko, en, vals, code, memo=""):
    return [ko, en] + vals + [""] * 5 + [memo, code]


def test_code_in_the_last_column_picks_the_account_even_when_names_are_rewritten():
    sheet = {"name": "Format", "aoa": [
        ["Expense Report (Unit : K$)"],
        HDR,
        row("급여 (연구소가 고친 이름)", "Payroll", [10] * 12, "sal"),
        row("상여금", "Incentive", [5] * 12, "bonus", memo="메모"),
        row("복지", "Benefits", [0] * 12, "welf"),
    ]}
    r = run_js([sheet])
    card = cost_card(r)
    vals = card["payload"]["vals"]
    assert vals["sal"] == [10_000] * 12
    assert vals["bonus"] == [5_000] * 12
    assert vals["welf"] == [0] * 12
    # 코드로 찾았으니 '계정 목록에 없는 행'이 생기지 않는다.
    assert card["unmatched"] == [], card["unmatched"]
    # 계정코드 머리글은 기간 열도 추가 열도 아니다.
    assert "계정코드" not in (card["hdr"] or {}).values(), card["hdr"]
    assert not card["errs"], card["errs"]


def test_rows_without_a_code_still_match_by_name():
    sheet = {"name": "Format", "aoa": [
        ["Expense Report (Unit : K$)"],
        HDR,
        row("(급여)", "Salaries & Wages", [10] * 12, ""),
        row("(상여)", "Bonus (MBO etc)", [5] * 12, ""),
        row("(복리후생)", "Welfare, Health Insurance", [0] * 12, ""),
    ]}
    vals = cost_card(run_js([sheet]))["payload"]["vals"]
    assert vals["sal"] == [10_000] * 12 and vals["bonus"] == [5_000] * 12


def test_analysis_sheet_reads_the_code_from_its_last_column():
    cost = {"name": "Format", "aoa": [
        ["Expense Report (Unit : K$)"],
        HDR,
        row("(급여)", "Salaries & Wages", [10] * 12, "sal"),
        row("(상여)", "Bonus (MBO etc)", [5] * 12, "bonus"),
        row("(복리후생)", "Welfare, Health Insurance", [0] * 12, "welf"),
    ]}
    rsn = {"name": "Analysis", "aoa": [
        ["Analysis (Unit : K$)"],
        ["구분", "Cost Element", "PLAN", "M2610A", "M2611A", "Difference(2026)", "", "", "",
         "PLAN", "M2610A", "M2611A", "Difference(NOV)", "", "", "", "계정코드"],
        ["", "", "2026", "2026", "2026", "vs Plan", "Remark", "vs M2610A", "Remark",
         "NOV.", "NOV.", "NOV.", "vs Plan", "Remark", "vs M2610A", "Remark", ""],
        ["급여(고친 이름)", "Payroll", 100, 99, 120, 20, "", 21, "사유", 10, 10, 10, 0, "", 0, "", "sal"],
        ["상여금", "Incentive", 50, 50, 60, 10, "", 10, "", 5, 5, 5, 0, "", 0, "", "bonus"],
    ]}
    payload = lab_card(run_js([cost, rsn]))["payload"]
    assert payload["analysis"]["sal"]["y"]["prev"] == 99_000
    assert payload["analysis"]["bonus"]["y"]["cur"] == 60_000
    # 계정코드 열이 마지막 블록의 Remark로 읽히지 않는다(값은 앞 칸까지다).
    assert payload["analysis"]["sal"]["m"]["cur"] == 10_000


def test_the_form_we_hand_out_has_the_code_in_its_last_column():
    r = run_js(None, file="해외연구소_업로드양식_202611.txt", lab="SIRC", form="txt")
    lines = r["form"]["text"].lstrip("﻿").split("\n")
    sal = next(x.split("\t") for x in lines if x.split("\t")[-1] == "sal")
    # A열이 구분(한글 이름)이고, 계정코드는 맨 끝이다.
    assert sal[0].strip() and sal[0].strip() != "sal", sal
    hdr = next(x.split("\t") for x in lines if x.split("\t")[-1] == "계정코드")
    assert hdr[0] == "" and "계정코드" not in hdr[:-1], hdr
    assert not [x for p in r["pends"] for x in p["errs"]], [p["errs"] for p in r["pends"]]
