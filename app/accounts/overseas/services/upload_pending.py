"""챗봇이 [업로드 미리보기] 창을 다루는 규칙.

올린 파일은 [원본 저장]을 누르기 전까지 브라우저에만 있다. 그래서 화면(agChatCtx)이 대기 파일 요약을
'현재 화면' 정보의 upload_preview로 보내고, 도구는 그 요약으로 대상(파일 · 시트 · 행 · 연구소)을 가린다.
화면을 바꾸는 일은 도구 결과를 받은 브라우저가 한다 — 이 모듈은 대상을 정확히 짚어 돌려줄 뿐이다.

저장(save) · 버리기(discard)는 승인 뒤 브라우저가 먼저 실행하고 그 결과(upload_action)를 보낸다.
도구는 그 결과를 그대로 돌려주어, 저장이 막히거나 실패했을 때 모델이 '저장했다'고 말하지 않게 한다.

upload_preview 모양(브라우저 ovUpCtx가 만든다):
  files: [{file, lab_code, lab_name, lab_confirmed, sheets[], read,
           findings[{sheet, rule, label, message, row, months}], findings_total,
           calc[{card, sheet, cells, applied}],
           unmatched[{card, index, sheet, label, choices[], picked, auto, anchor}],
           missing_rows[], lost_sheets[], errors[], overwrite[], cards[]}]
  labs: [{code, name}] · anchors: [{key, label}] · follow · blocked · modal{open, file, sheet}
"""

from typing import Any

# 브라우저가 실행하는 도구. 이 도구들에는 화면 요약(preview)을 서버가 끼워 넣는다.
SCREEN_TOOLS = (
    "get_upload_preview", "show_upload_preview", "set_upload_lab", "pick_upload_row", "use_calc_values",
    "save_upload_originals", "discard_upload_file", "discard_all_upload_files",
)
# 저장되지 않는 화면 상태만 바꾸는 도구 — 창의 버튼을 누른 것과 같아서 승인 없이 실행한다.
SAFE_TOOLS = ("show_upload_preview", "set_upload_lab", "pick_upload_row", "use_calc_values")
# 승인 뒤 브라우저가 실행하고 결과를 돌려보내는 도구.
ACTION_TOOLS = ("save_upload_originals", "discard_upload_file", "discard_all_upload_files")

NO_FILES = (
    "올려 둔 업로드 파일이 없다(지금 보는 버전 기준). 파일은 사용자가 취합 화면에 끌어다 놓아야 한다 — "
    "챗봇은 파일을 올리지 못한다고 안내해라."
)


def _norm(s: Any) -> str:
    return "".join(str(s or "").split()).lower()


def files(preview: dict[str, Any] | None) -> list[dict[str, Any]]:
    return list((preview or {}).get("files") or [])


def find_file(preview: dict[str, Any] | None, name: str | None) -> dict[str, Any]:
    """파일 이름(일부 · 연구소 이름도 됨)으로 대기 파일 하나를 고른다. 비우면 하나뿐일 때만 그 파일."""
    fs = files(preview)
    if not fs:
        raise ValueError(NO_FILES)
    names = " · ".join(f["file"] for f in fs)
    if not str(name or "").strip():
        if len(fs) == 1:
            return fs[0]
        raise ValueError(f"대기 파일이 {len(fs)}개다({names}). 어느 파일인지 사용자에게 물어라.")
    want = _norm(name)
    exact = [f for f in fs if _norm(f["file"]) == want]
    if exact:
        return exact[0]
    hits = [
        f for f in fs
        if want in _norm(f["file"]) or want in (_norm(f.get("lab_code")), _norm(f.get("lab_name")))
    ]
    if len(hits) == 1:
        return hits[0]
    if not hits:
        raise ValueError(f"'{name}'에 맞는 대기 파일이 없다. 지금 올려 둔 파일: {names}.")
    raise ValueError(f"'{name}'에 맞는 파일이 여럿이다({' · '.join(f['file'] for f in hits)}). 어느 파일인지 물어라.")


# 화면에서 바꾸기만 한 답이라는 것을 결과마다 붙인다 — 모델이 '저장했다' · '매핑했다'고 말하지 않게.
UNSAVED = "화면의 답만 바꿨다(저장 안 함). [원본 저장]을 눌러야 반영된다 — '저장했다' · '매핑했다'고 말하지 마라."


def blockers(preview: dict[str, Any] | None) -> list[str]:
    """[원본 저장]을 막는 것 — 화면(ovApplyAll)이 거절하는 규칙과 같다. 계정 목록에 없는 행은 막지 않는다."""
    out = []
    if (preview or {}).get("blocked"):
        out.append(str(preview["blocked"]))
    for f in files(preview):
        if not f.get("lab_confirmed"):
            out.append(f"{f['file']}: 연구소 미확인([연구소] 칸에서 고르거나 맞다고 확인)")
        for c in f.get("calc") or []:
            if not c.get("applied"):
                out.append(f"{f['file']} {c['sheet']}: 소계 · 분기 · 연간 {c['cells']}칸이 계산값과 다름([계산값으로 반영] 필요)")
    return out


def summary(preview: dict[str, Any] | None, name: str | None = None) -> dict[str, Any]:
    fs = files(preview)
    if not fs:
        return {"files": [], "note": NO_FILES}
    picked = [find_file(preview, name)] if str(name or "").strip() else fs
    out: dict[str, Any] = {"files": picked, "save_blockers": blockers(preview)}
    for key in ("follow", "blocked", "modal"):
        if (preview or {}).get(key):
            out[key] = preview[key]
    return out


def show(preview: dict[str, Any] | None, name: str | None, sheet: str | None) -> dict[str, Any]:
    f = find_file(preview, name or ((preview or {}).get("modal") or {}).get("file"))
    sheets = f.get("sheets") or []
    if not str(sheet or "").strip():
        return {"file": f["file"], "sheet": sheets[0] if sheets else None, "note": "창을 띄웠다(저장 안 함)."}
    want = _norm(sheet)
    hit = next((s for s in sheets if _norm(s) == want), None) or next((s for s in sheets if want in _norm(s)), None)
    if hit is None:
        raise ValueError(f"{f['file']}에는 '{sheet}' 시트가 없다. 이 파일의 시트: {' · '.join(sheets)}.")
    return {"file": f["file"], "sheet": hit, "note": "창을 띄웠다(저장 안 함)."}


def set_lab(preview: dict[str, Any] | None, name: str | None, lab: str) -> dict[str, Any]:
    f = find_file(preview, name)
    want = _norm(lab)
    labs = (preview or {}).get("labs") or []
    hit = next((x for x in labs if want in (_norm(x.get("code")), _norm(x.get("name")))), None)
    if hit is None:
        raise ValueError(
            f"'{lab}' 연구소가 목록에 없다. 고를 수 있는 연구소: " + " · ".join(f"{x['name']}({x['code']})" for x in labs) + "."
        )
    return {
        "file": f["file"], "lab_code": hit["code"], "lab_name": hit["name"], "cards": f.get("cards") or [],
        "was": f.get("lab_code"), "confirmed_only": hit["code"] == f.get("lab_code"), "saved": False, "note": UNSAVED,
    }


def _anchor(preview: dict[str, Any] | None, key: str | None) -> str | None:
    if not str(key or "").strip():
        return None
    want = _norm(key)
    anchors = (preview or {}).get("anchors") or []
    hit = next((a for a in anchors if want in (_norm(a.get("key")), _norm(a.get("label")))), None)
    if hit is None:
        raise ValueError(
            f"'{key}'은(는) 새 행을 둘 수 있는 자리가 아니다. 자리: " + " · ".join(f"{a['label']}({a['key']})" for a in anchors) + "."
        )
    return hit["key"]


def pick_row(
    preview: dict[str, Any] | None, name: str | None, label: str, same_as: str | None, as_new: bool, anchor_key: str | None,
) -> dict[str, Any]:
    """계정 목록에 없는 행 하나에 답한다 — 같은 행(후보 중 하나)이거나 새 행(자리 선택).

    한 파일의 여러 시트(파트)에 같은 이름이 있으면 모두에 같은 답을 넣는다 — 파일 하나는 한 연구소다."""
    f = find_file(preview, name)
    want = _norm(label)
    rows = [u for u in f.get("unmatched") or [] if _norm(u.get("label")) == want]
    if not rows:
        have = " · ".join(sorted({u["label"] for u in f.get("unmatched") or []})) or "없음"
        raise ValueError(f"{f['file']}에 계정 목록에 없는 행 '{label}'이(가) 없다. 그런 행: {have}.")
    if all(u.get("auto") for u in rows):
        raise ValueError(
            f"'{label}'은(는) 전에 '{rows[0]['auto']}'와 같은 행이라고 답해 둔 이름이라 묻지 않고 합쳐진다. "
            "바꾸려면 행 이름 매핑(list_row_aliases → delete_row_alias)을 먼저 지워야 한다고 안내해라."
        )
    anchor = _anchor(preview, anchor_key)
    if not str(same_as or "").strip() and not as_new and anchor is None:
        raise ValueError("same_as(같은 행 이름) · as_new(새 행으로) · anchor_key(새 행 자리) 중 하나는 정해야 한다.")
    picks = []
    for u in rows:
        if u.get("auto"):
            continue
        choices = u.get("choices") or []
        if str(same_as or "").strip():
            ws = _norm(same_as)
            j = next((i for i, c in enumerate(choices) if _norm(c) == ws), None)
            if j is None:
                j = next((i for i, c in enumerate(choices) if ws in _norm(c)), None)
            if j is None:
                raise ValueError(
                    f"'{label}'({u.get('sheet')})의 같은 행 후보에 '{same_as}'가 없다. 후보: "
                    + (" · ".join(choices) or "없음 — 새 행으로만 들어간다(자리 anchor_key를 정해라)") + "."
                )
            if anchor is not None:
                raise ValueError("같은 행으로 합치는 행에는 자리(anchor_key)를 정하지 않는다 — 합칠 행의 자리를 따른다.")
            picks.append({"card": u["card"], "index": u["index"], "pick": j, "choice": choices[j]})
        else:
            picks.append({"card": u["card"], "index": u["index"], "pick": "new" if choices else None})
    return {
        "file": f["file"], "label": rows[0]["label"], "picks": picks, "anchor": anchor, "saved": False,
        "note": UNSAVED + " 같은 행 답은 [원본 저장] 때 매핑으로 저장돼 그다음 업로드부터 묻지 않는다.",
    }


def calc_cards(preview: dict[str, Any] | None, name: str | None) -> dict[str, Any]:
    fs = [find_file(preview, name)] if str(name or "").strip() else files(preview)
    if not fs:
        raise ValueError(NO_FILES)
    cards = [c for f in fs for c in f.get("calc") or [] if not c.get("applied")]
    if not cards:
        raise ValueError("소계 · 1Q~4Q · 연간 칸이 계산값과 다른 시트가 없다(이미 바꿨거나 원래 맞다). 할 일이 없다고 답해라.")
    return {
        "cards": [c["card"] for c in cards],
        "sheets": [f"{f['file']} {c['sheet']} {c['cells']}칸" for f in fs for c in f.get("calc") or [] if not c.get("applied")],
        "saved": False, "note": UNSAVED,
    }


def write_hint(name: str, args: dict[str, Any], preview: dict[str, Any] | None) -> str | None:
    """승인 카드를 띄우기 전에 대상이 없는 요청을 돌려보낸다. 나머지 검사는 실행할 때 화면이 한다."""
    try:
        if name in ("save_upload_originals", "discard_all_upload_files") and not files(preview):
            raise ValueError(NO_FILES)
        if name == "discard_upload_file":
            find_file(preview, args.get("file"))
    except ValueError as exc:
        return f"도구 실행 실패: {exc}"
    return None


def pin_file(name: str, args: dict[str, Any], preview: dict[str, Any] | None) -> dict[str, Any]:
    """버리기 승인 카드에 담는 file을 정확한 파일 이름으로 바꾼다 — 화면은 이름이 같은 파일만 버린다."""
    if name != "discard_upload_file":
        return args
    try:
        return {**args, "file": find_file(preview, args.get("file"))["file"]}
    except ValueError:
        return args


def write_note(name: str, args: dict[str, Any], preview: dict[str, Any] | None) -> str | None:
    """승인 카드 문장 — 화면의 [원본 저장] · [이 파일 버리기] · [전체 버리기]가 확인창에서 묻는 것과 같은 내용을 적는다."""
    fs = files(preview)
    if name == "save_upload_originals":
        lines = [f"올려 둔 파일 {len(fs)}개를 원본으로 저장합니다."]
        for f in fs:
            warn = list(f.get("overwrite") or [])
            if not f.get("lab_confirmed"):
                warn.append("연구소 미확인")
            if any(not c.get("applied") for c in f.get("calc") or []):
                warn.append("계산값 미반영")
            lines.append(f"· {f['file']} → {f.get('lab_name') or f.get('lab_code')}" + (f": {' · '.join(warn)}" if warn else ""))
        if (preview or {}).get("follow"):
            lines.append(preview["follow"])
        return "\n".join(lines)
    if name == "discard_upload_file":
        try:
            f = find_file(preview, args.get("file"))
        except ValueError:
            return None
        return f"{f['file']} — 이번 업로드분({' · '.join(f.get('sheets') or [])})을 모두 버립니다. 저장되지 않은 파일이라 되돌릴 수 없고, 다시 올려야 합니다."
    if name == "discard_all_upload_files":
        lines = [f"올려 둔 파일 {len(fs)}개를 모두 버립니다. 저장되지 않은 파일이라 되돌릴 수 없고, 다시 올려야 합니다."]
        lines += [f"· {f['file']}" for f in fs]
        return "\n".join(lines)
    return None


def outcome(name: str, result: dict[str, Any] | None) -> dict[str, Any]:
    """승인 뒤 브라우저가 실행한 결과. 받지 못했거나 실패면 오류로 돌려 모델이 완료라고 말하지 않게 한다."""
    if not result or result.get("tool") != name:
        raise ValueError("화면에서 실행 결과를 받지 못했다 — 실행됐는지 알 수 없다. 화면에서 직접 확인해 달라고 안내해라.")
    if not result.get("ok"):
        raise ValueError(f"화면에서 실행하지 못했다: {result.get('text') or '사유 없음'}. 이 사유를 그대로 전해라.")
    return result


def inject(name: str, args: dict[str, Any], context: dict[str, Any]) -> dict[str, Any]:
    """화면 요약과 실행 결과는 언제나 화면이 보낸 값으로 채운다 — 모델이 채운 값은 버린다."""
    if name not in SCREEN_TOOLS:
        return args
    out = {k: v for k, v in args.items() if k not in ("preview", "result")}
    out["preview"] = context.get("upload_preview")
    if name in ACTION_TOOLS:
        out["result"] = context.get("upload_action")
    return out
