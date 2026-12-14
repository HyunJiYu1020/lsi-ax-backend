"""한글 양식(.hwpx)의 자리 표시에 값을 넣어 새 문서로 저장한다.

양식에는 값이 들어갈 자리를 한글에서 글자로 적어 둔다.
 - {{이름}}      values["이름"]으로 바뀐다. 본문 문단과 표의 칸 어디에나 쓸 수 있다.
 - {{줄.이름}}   표의 한 줄에 적어 두면 그 줄이 rows 개수만큼 늘어나고, 줄마다 rows[i]["이름"]으로 바뀐다.

자리 표시가 하나라도 남으면 저장하지 않고 오류를 낸다 — 자리 표시가 찍힌 문서가 사용자에게 가면 안 된다.
"""

import re

from hwpx import HwpxDocument

_SLOT = re.compile(r"\{\{\s*([^{}]+?)\s*\}\}")
_ROW = "줄."
EMPTY = "–"  # 올라온 값이 없는 칸(None) — 0과 구분한다


def _text(value) -> str:
    return EMPTY if value is None else str(value)


def _replace(text: str, values: dict, missing: set, prefix: str = "") -> str:
    def one(m: re.Match) -> str:
        name = m.group(1)
        if prefix:
            if not name.startswith(prefix):
                return m.group(0)
            key = name[len(prefix):]
        else:
            if name.startswith(_ROW):
                return m.group(0)
            key = name
        if key not in values:
            missing.add(name)
            return m.group(0)
        return _text(values[key])

    return _SLOT.sub(one, text)


def _cells(table):
    for r in range(table.row_count):
        for c in range(table.column_count):
            yield r, c, table.cell(r, c)


def _row_slot_rows(table) -> list[int]:
    return sorted({r for r, _c, cell in _cells(table) if "{{" in cell.text and _ROW in cell.text})


def fill(template: str, out: str, values: dict, rows: list[dict] | None = None) -> None:
    """template을 읽어 자리 표시를 채운 문서를 out(.hwpx)에 저장한다.

    values: {{이름}} 자리에 넣을 값(이름 → 글 · 숫자). rows: {{줄.이름}} 줄에 넣을 값의 목록(줄마다 dict).
    숫자는 넘긴 그대로 글자로 바뀐다 — 자릿수 · 쉼표는 넘기기 전에 맞춰라. None은 '–'로 적는다."""
    doc = HwpxDocument.open(template)
    rows = list(rows or [])
    missing: set[str] = set()

    for table in doc.tables:
        slots = _row_slot_rows(table)
        if not slots:
            continue
        if len(slots) > 1:
            raise ValueError("양식의 표 하나에 {{줄.…}} 줄이 둘 이상이다 — 늘어나는 줄은 표마다 하나만 둔다.")
        at = slots[0]
        if not rows:
            raise ValueError("양식에 {{줄.…}} 줄이 있는데 rows가 비어 있다 — 표에 넣을 줄이 없으면 이 양식으로 만들 수 없다.")
        if len(rows) > 1:
            table.insert_rows(at, len(rows) - 1, side="below", copy_content=True)
        for i, row in enumerate(rows):
            for c in range(table.column_count):
                cell = table.cell(at + i, c)
                new = _replace(cell.text, row, missing, prefix=_ROW)
                if new != cell.text:
                    cell.set_text(new)

    for table in doc.tables:
        for _r, _c, cell in _cells(table):
            new = _replace(cell.text, values, missing)
            if new != cell.text:
                cell.set_text(new)
    for p in doc.paragraphs:
        if "{{" in p.text:
            p.text = _replace(p.text, values, missing)

    if missing:
        raise ValueError("양식의 자리에 넣을 값이 없다: " + ", ".join(sorted(missing)))
    doc.save(out)
