"""비용 기간 조회 결과를 가공용 코드 실행에 넘긴다(QUERY.md 9절).

코드가 받는 것은 조회 결과 파일뿐이다 — DB도 API도 닿지 않는다. 그래서 가공 결과의 숫자는 전부 화면과 같은 함수가
만든 값에서 나오고, 코드가 틀리면 틀리는 것은 가공(합치기 · 나누기 · 모양)뿐이다.
"""

import csv
import io
import json

from sqlalchemy.orm import Session

from app.accounts.overseas.schemas import CostQueryIn, CostQueryOut
from app.accounts.overseas.services import cost_query
from app.shared.core import sandbox

# 코드에 알려 주는 입력 파일 설명 — 도구 설명과 실패 안내가 같은 문장을 쓴다.
INPUT_GUIDE = (
    "입력은 ../in/data.csv(한 줄 = 줄 × 기간: scope, lab, key, label, format, period, year, value)와 "
    "../in/data.json(조회 결과 전체: sources · periods · series)이다. year는 정수(2025), period는 글자('2025' · '2025-Q1' · "
    "'2025-01'), key는 'k:labor' · 'k:hc'처럼 'k:'가 붙은 계정 키다. value가 빈칸이면 올라온 값이 없는 칸이다(0이 아니다). "
    "format: usd = $ · hc = 명 · pct = %. 결과 파일은 현재 폴더에 쓰고, 사용자에게 보일 글은 print 한다."
)

# 한글 파일을 쓰는 라이브러리는 모델이 쓰임새를 잘 모른다 — 이름을 지어내 부르지 않게 쓰는 함수만 적어 준다.
HWPX_GUIDE = (
    "한글 파일은 .hwpx로 만든다(.hwp는 못 만든다): from hwpx import HwpxDocument → doc = HwpxDocument.new() · "
    "doc.add_heading(글, level=1) · doc.add_paragraph(글) · t = doc.add_table(줄 수, 칸 수) 뒤 t.set_cell_text(줄, 칸, 글)"
    "(줄 · 칸은 0부터, 글은 문자열) · doc.add_picture(png 바이트, 'png', width_mm=150) · doc.save('이름.hwpx'). "
    "PPT는 python-pptx(from pptx import Presentation)로 만든다."
)
# PDF는 글꼴을 등록하지 않으면 한글이 네모로 찍힌다 — 글꼴 등록부터 표까지 그대로 따라 쓸 수 있게 적어 준다.
PDF_GUIDE = (
    "PDF는 reportlab으로 만든다(.pdf): import os · from reportlab.pdfbase import pdfmetrics · "
    "from reportlab.pdfbase.ttfonts import TTFont · pdfmetrics.registerFont(TTFont('KR', os.environ['KOREAN_FONT'])) "
    "(글꼴 경로는 이 환경 변수뿐이다 — 다른 경로를 짐작하지 마라) · from reportlab.platypus import SimpleDocTemplate, "
    "Paragraph, Spacer, Table, TableStyle · from reportlab.lib.styles import ParagraphStyle · "
    "from reportlab.lib import colors · from reportlab.lib.pagesizes import A4, landscape · "
    "글은 Paragraph(글, ParagraphStyle('본문', fontName='KR', fontSize=10, leading=14)) · "
    "표는 Table(줄 목록, repeatRows=1) 뒤 setStyle(TableStyle([('FONTNAME', (0,0), (-1,-1), 'KR'), "
    "('GRID', (0,0), (-1,-1), 0.5, colors.grey), ('ALIGN', (1,1), (-1,-1), 'RIGHT')])) — 칸 값은 문자열로 넣는다 · "
    "SimpleDocTemplate('이름.pdf', pagesize=A4).build([…]). 열이 많으면 pagesize=landscape(A4)로 눕힌다. "
    "글과 표에 fontName='KR'을 빼먹으면 한글이 깨진다."
)


def dataset(out: CostQueryOut) -> dict[str, bytes]:
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["scope", "lab", "key", "label", "format", "period", "year", "value"])
    for s in out.series:
        for p, v in zip(out.periods, s.values):
            w.writerow([s.scope, s.scope_label, s.key, s.label, s.format, p.key, p.year, "" if v is None else v])
    return {
        "data.csv": buf.getvalue().encode("utf-8"),
        "data.json": json.dumps(out.model_dump(mode="json"), ensure_ascii=False).encode("utf-8"),
    }


def run(
    db: Session, body: CostQueryIn, code: str, limits: sandbox.Limits = sandbox.Limits(),
    extra: dict[str, bytes] | None = None,
) -> sandbox.SandboxResult:
    """조회를 서버에서 실행하고 그 결과만 들려 보낸다. 꺼져 있으면 SandboxUnavailable."""
    return run_on(cost_query.run(db, body), code, limits, extra)


def run_on(
    out: CostQueryOut, code: str, limits: sandbox.Limits = sandbox.Limits(), extra: dict[str, bytes] | None = None,
) -> sandbox.SandboxResult:
    """extra는 스킬의 양식 · 코드 파일이다(서버에 배포된 파일 — skills.py). 조회 결과 파일은 extra가 덮지 못한다."""
    if not sandbox.available():
        raise sandbox.SandboxUnavailable(f"코드 실행이 꺼져 있거나 쓸 수 없다(SANDBOX_BACKEND={sandbox.backend()}).")
    return sandbox.run(code, {**(extra or {}), **dataset(out)}, limits)
