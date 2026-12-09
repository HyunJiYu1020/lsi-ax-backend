"""챗봇이 [업로드 미리보기] 창을 다룬다.

대기 파일은 브라우저에만 있어서 화면이 요약(upload_preview)을 보내고, 도구는 그걸로 대상을 짚는다.
답 고르기 · 탭 열기 · 계산값은 승인 없이, 원본 저장 · 버리기는 승인 뒤 화면이 실행한 결과로 답한다.
"""

import asyncio
import json

import pytest

from app.accounts.overseas.services import upload_pending as up
from app.shared.core.chat_prompts import build_system_prompt, screen_tools
from app.shared.endpoints.chat import _is_write_tool, _tool_result_text, _write_block_hint

PREVIEW = {
    "files": [
        {
            "file": "SARC_2611.xlsx", "lab_code": "SARC", "lab_name": "SARC", "lab_confirmed": True,
            "sheets": ["CPU", "GPU", "증감분석"], "findings": [], "findings_total": 0,
            "calc": [{"card": "c1", "sheet": "CPU", "cells": 3, "applied": False}],
            "unmatched": [
                {"card": "c1", "index": 0, "sheet": "CPU", "label": "Cloud fee", "choices": ["전산비", "통신비"],
                 "picked": None, "auto": None, "anchor": None},
                {"card": "c2", "index": 2, "sheet": "GPU", "label": "Cloud fee", "choices": ["전산비"],
                 "picked": None, "auto": None, "anchor": None},
                {"card": "c1", "index": 1, "sheet": "CPU", "label": "Misc X", "choices": [],
                 "picked": None, "auto": None, "anchor": "기타경비"},
                {"card": "c1", "index": 3, "sheet": "CPU", "label": "Old", "choices": [],
                 "picked": None, "auto": "출장비", "anchor": None},
            ],
            "overwrite": ["이상값 2건"], "cards": ["c1", "c2", "c3"],
        },
        {
            "file": "upload.xlsx", "lab_code": "SRA", "lab_name": "SRA", "lab_confirmed": False,
            "sheets": ["비용"], "calc": [], "unmatched": [], "cards": ["d1"],
        },
    ],
    "labs": [{"code": "SARC", "name": "SARC"}, {"code": "SRA", "name": "SRA(러시아)"}],
    "anchors": [{"key": "__none__", "label": "합산 제외"}, {"key": "it", "label": "전산비"}, {"key": "misc", "label": "기타경비"}],
    "modal": {"open": False},
}
CHUI = {"key": "overseas", "step": "취합", "upload_preview": PREVIEW}


def test_file_by_lab_name_or_part_of_the_name():
    assert up.find_file(PREVIEW, "sarc")["file"] == "SARC_2611.xlsx"
    assert up.find_file(PREVIEW, "upload")["file"] == "upload.xlsx"
    with pytest.raises(ValueError, match="2개"):
        up.find_file(PREVIEW, None)  # 둘이면 묻는다
    with pytest.raises(ValueError, match="없다"):
        up.find_file(PREVIEW, "SRB")


def test_no_files_says_so_instead_of_nothing_found():
    assert up.summary(None)["files"] == []
    assert "끌어다" in up.summary({"files": []})["note"]


def test_sheet_tab_must_exist():
    assert up.show(PREVIEW, "SARC", "증감")["sheet"] == "증감분석"
    with pytest.raises(ValueError, match="CPU · GPU · 증감분석"):
        up.show(PREVIEW, "SARC", "외주용역")


def test_lab_by_name_and_confirm_only():
    got = up.set_lab(PREVIEW, "upload", "sra(러시아)")
    assert (got["lab_code"], got["cards"], got["confirmed_only"]) == ("SRA", ["d1"], True)
    with pytest.raises(ValueError, match="목록에 없다"):
        up.set_lab(PREVIEW, "upload", "NOPE")


def test_same_row_answer_goes_to_every_sheet_with_that_name():
    got = up.pick_row(PREVIEW, "SARC", "cloud fee", "전산비", False, None)
    assert [(p["card"], p["index"], p["pick"]) for p in got["picks"]] == [("c1", 0, 0), ("c2", 2, 0)]


def test_same_row_must_be_a_listed_choice():
    with pytest.raises(ValueError, match="후보"):
        up.pick_row(PREVIEW, "SARC", "Cloud fee", "급여", False, None)


def test_new_row_with_place():
    got = up.pick_row(PREVIEW, "SARC", "Cloud fee", None, True, "전산비")
    assert got["anchor"] == "it" and {p["pick"] for p in got["picks"]} == {"new"}
    # 후보가 없는 행은 자리만 정한다.
    got = up.pick_row(PREVIEW, "SARC", "Misc X", None, False, "합산 제외")
    assert got["anchor"] == "__none__" and got["picks"][0]["pick"] is None
    with pytest.raises(ValueError, match="자리가 아니다"):
        up.pick_row(PREVIEW, "SARC", "Misc X", None, True, "어딘가")


def test_answered_before_is_not_reasked():
    with pytest.raises(ValueError, match="delete_row_alias"):
        up.pick_row(PREVIEW, "SARC", "Old", None, True, None)


def test_calc_values_only_where_needed():
    assert up.calc_cards(PREVIEW, None)["cards"] == ["c1"]
    with pytest.raises(ValueError, match="할 일이 없다"):
        up.calc_cards(PREVIEW, "upload")


def test_screen_answers_need_no_approval_but_save_and_discard_do():
    for name in up.SAFE_TOOLS + ("get_upload_preview",):
        assert not _is_write_tool(name, {})
    for name in up.ACTION_TOOLS:
        assert _is_write_tool(name, {})


def test_save_card_lists_each_file_warning():
    note = up.write_note("save_upload_originals", {}, PREVIEW)
    assert "파일 2개" in note and "이상값 2건" in note and "연구소 미확인" in note and "계산값 미반영" in note


def test_nothing_to_save_is_stopped_before_the_card():
    assert "끌어다" in _write_block_hint("save_upload_originals", {}, {**CHUI, "upload_preview": None}, db=object())
    assert _write_block_hint("save_upload_originals", {}, CHUI, db=object()) is None
    assert "없다" in _write_block_hint("discard_upload_file", {"file": "zzz"}, CHUI, db=object())


def test_discard_all_card_lists_every_file():
    note = up.write_note("discard_all_upload_files", {}, PREVIEW)
    assert "파일 2개를 모두 버립니다" in note and "SARC_2611.xlsx" in note
    assert "끌어다" in _write_block_hint("discard_all_upload_files", {}, {**CHUI, "upload_preview": None}, db=object())


def test_discard_card_carries_the_exact_file_name():
    assert up.pin_file("discard_upload_file", {"file": "sarc"}, PREVIEW)["file"] == "SARC_2611.xlsx"


def test_save_answers_with_what_the_screen_did():
    ok = {"tool": "save_upload_originals", "ok": True, "text": ""}
    text, err = asyncio.run(_tool_result_text("save_upload_originals", {}, {**CHUI, "upload_action": ok}))
    assert not err and json.loads(text)["ok"] is True
    bad = {"tool": "save_upload_originals", "ok": False, "text": "연구소를 확인하지 않은 파일이 있습니다"}
    text, err = asyncio.run(_tool_result_text("save_upload_originals", {}, {**CHUI, "upload_action": bad}))
    assert err and "연구소를 확인하지 않은" in text
    text, err = asyncio.run(_tool_result_text("save_upload_originals", {}, CHUI))
    assert err and "받지 못했다" in text


def test_model_cannot_fill_the_screen_summary():
    got = up.inject("set_upload_lab", {"lab": "SRA", "preview": {"files": []}}, CHUI)
    assert got["preview"] is PREVIEW


def test_tools_on_collect_screen_only():
    assert "pick_upload_row" in screen_tools({"key": "overseas", "step": "취합"})
    assert "pick_upload_row" not in screen_tools({"key": "overseas", "step": "집계"})


def test_summary_stays_out_of_the_prompt():
    prompt = build_system_prompt({**CHUI, "upload_pending": "대기 파일 2개"})
    assert "대기 파일 2개" in prompt and "SARC_2611.xlsx" not in prompt


def test_only_lab_and_calc_block_saving():
    """계정 목록에 없는 행은 저장을 막지 않는다 — 답하지 않으면 새 행으로 들어간다."""
    got = up.blockers(PREVIEW)
    assert len(got) == 2 and any("연구소 미확인" in b for b in got) and any("계산값" in b for b in got)
    assert not any("Cloud fee" in b for b in got)
    assert up.summary(PREVIEW)["save_blockers"] == got
