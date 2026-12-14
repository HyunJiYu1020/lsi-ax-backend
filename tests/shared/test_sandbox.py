"""가공용 코드 실행의 격리(app/shared/core/sandbox.py · QUERY.md 9절).

여기서 도는 코드는 믿지 않는다 — 그래서 "잘 도는가"보다 **"막혀야 하는 것이 막히는가"**를 본다.

 1) 기본은 꺼져 있다. 꺼져 있으면 격리 없이 대신 돌리지 않는다.
 2) 입력 파일을 읽고 출력 폴더에 쓴 파일이 돌아온다.
 3) 네트워크(외부 · 이 서버 · DNS), 서버 파일(.env · 소스 · 홈), 출력 폴더 밖 쓰기, 다른 프로그램 실행이 막힌다.
 4) 환경변수가 넘어가지 않는다.
 5) 시간 · 크기 상한을 넘으면 끊는다. 출력 폴더의 링크는 가져오지 않는다.

macOS의 sandbox-exec로 돈다. 다른 OS에서는 건너뛴다(컨테이너 쪽은 실행 인자만 본다).
"""

import os
import sys
from pathlib import Path

import pytest

from app.shared.core import sandbox
from app.shared.core.config import settings

ROOT = Path(__file__).resolve().parents[2]
mac = pytest.mark.skipif(
    sys.platform != "darwin" or not Path("/usr/bin/sandbox-exec").exists(), reason="macOS sandbox-exec가 있어야 한다"
)


VENV_PY = ROOT / ".sandbox-venv" / "bin" / "python"


@pytest.fixture(params=["표준 라이브러리", "가공용 가상환경"])
def seatbelt(request, monkeypatch):
    """인터프리터 두 가지로 똑같이 본다 — 가상환경을 쓰면 읽기 허용 폴더가 하나 늘어서, 그쪽에서도 막히는지 따로 봐야 한다."""
    venv = request.param == "가공용 가상환경"
    if venv and not VENV_PY.exists():
        pytest.skip(".sandbox-venv가 없다 — uv venv .sandbox-venv && uv pip install -r sandbox/requirements.txt")
    monkeypatch.setattr(settings, "sandbox_backend", "seatbelt")
    monkeypatch.setattr(settings, "sandbox_python", str(VENV_PY) if venv else "")


def _probe(expr: str) -> str:
    """막혀야 하는 일을 시도하고, 됐으면 ALLOWED · 막혔으면 예외 이름을 찍는 코드."""
    return f"try:\n    {expr}\n    print('ALLOWED')\nexcept BaseException as e:\n    print('blocked', type(e).__name__)\n"


def test_off_by_default_and_never_runs_unisolated(monkeypatch):
    assert sandbox.Limits().wall_seconds > 0
    assert type(settings).model_fields["sandbox_backend"].default == "off"
    monkeypatch.setattr(settings, "sandbox_backend", "off")
    assert sandbox.available() is False
    with pytest.raises(sandbox.SandboxUnavailable):
        sandbox.run("open('/tmp/slsi-sbx-should-not-exist', 'w').write('x')")
    assert not Path("/tmp/slsi-sbx-should-not-exist").exists()
    # 컨테이너를 골랐어도 이미지가 없으면 쓸 수 없다
    monkeypatch.setattr(settings, "sandbox_backend", "container")
    monkeypatch.setattr(settings, "sandbox_image", "")
    assert sandbox.available() is False


@mac
def test_reads_input_and_returns_output_files(seatbelt):
    code = (
        "import csv\n"
        "rows = list(csv.DictReader(open('../in/data.csv', encoding='utf-8')))\n"
        "total = sum(float(r['value']) for r in rows if r['value'])\n"
        "open('합계.csv', 'w', encoding='utf-8').write(f'total,{total}\\n')\n"
        "print('합계', total)\n"
    )
    r = sandbox.run(code, {"data.csv": "label,value\n급여,100\n상여,\n복리후생,50.5\n".encode()})
    assert r.ok and r.exit_code == 0 and not r.timed_out, r.stderr
    assert r.stdout.strip() == "합계 150.5"
    assert r.files == {"합계.csv": b"total,150.5\n"} and r.dropped == []


@mac
@pytest.mark.parametrize("what, expr", [
    ("외부 네트워크", "import socket; socket.create_connection(('1.1.1.1', 53), timeout=3)"),
    ("이 서버의 API · DB 포트", "import socket; socket.create_connection(('127.0.0.1', 5432), timeout=3)"),
    ("DNS", "import socket; socket.getaddrinfo('example.com', 80)"),
    (".env", f"open({str(ROOT / '.env')!r}).read()"),
    ("서버 소스", f"open({str(ROOT / 'app' / 'main.py')!r}).read()"),
    ("홈 폴더 목록", f"__import__('os').listdir({str(Path.home())!r})"),
    ("출력 폴더 밖 쓰기", "open('../main.py', 'w').write('x')"),
    ("입력 파일 고치기", "open('../in/data.csv', 'w').write('x')"),
    ("임시 폴더 쓰기", "open('/tmp/slsi-sbx-escape.txt', 'w').write('x')"),
    ("다른 프로그램 실행", "__import__('subprocess').run(['/bin/ls'])"),
    ("셸", "import os; assert os.system('echo hi') == 0"),
])
def test_blocked(seatbelt, what, expr):
    r = sandbox.run(_probe(expr), {"data.csv": b"x\n"})
    assert "ALLOWED" not in r.stdout and r.stdout.startswith("blocked"), f"{what}이(가) 막히지 않았다: {r.stdout} {r.stderr}"
    # 시도 자체가 틀려서(오타 · 없는 파일) 실패한 것을 "막혔다"로 세지 않는다
    assert r.stdout.split()[1] in ("PermissionError", "gaierror", "AssertionError"), r.stdout
    assert not Path("/tmp/slsi-sbx-escape.txt").exists()


@mac
def test_environment_is_not_inherited(seatbelt, monkeypatch):
    monkeypatch.setenv("DATABASE_URL", "postgresql://secret")
    monkeypatch.setenv("GEMINI_API_KEY", "secret-key")
    r = sandbox.run("import os\nprint(sorted(os.environ))\nprint('secret' in str(dict(os.environ)))")
    keys, leaked = r.stdout.strip().splitlines()
    assert leaked == "False" and "DATABASE_URL" not in keys and "GEMINI_API_KEY" not in keys


@mac
def test_time_and_size_limits(seatbelt):
    r = sandbox.run("print('start', flush=True)\nwhile True:\n    pass\n", limits=sandbox.Limits(wall_seconds=1.5, cpu_seconds=10))
    assert r.timed_out and not r.ok and r.exit_code is None and r.stdout.strip() == "start"
    # CPU 시간 상한: 벽시계보다 먼저 걸리면 운영체제가 끊는다
    r = sandbox.run("while True:\n    pass\n", limits=sandbox.Limits(wall_seconds=10, cpu_seconds=1))
    assert not r.ok and not r.timed_out and r.exit_code not in (0, None)
    # 파일 하나 크기 상한
    big = "try:\n    open('big.bin', 'wb').write(b'x' * 5_000_000)\n    print('ALLOWED')\nexcept BaseException as e:\n    print('blocked')\n"
    r = sandbox.run(big, limits=sandbox.Limits(file_bytes=1_000_000))
    assert "ALLOWED" not in r.stdout and len(r.files.get("big.bin", b"")) <= 1_000_000
    # 출력 개수 · 글 길이 상한
    r = sandbox.run("for i in range(5):\n    open(f'{i}.txt', 'w').write('x')\nprint('가' * 500)", limits=sandbox.Limits(out_files=2, text_chars=100))
    assert sorted(r.files) == ["0.txt", "1.txt"] and len(r.dropped) == 3 and "생략" in r.stdout


@mac
def test_symlink_in_output_is_not_followed(seatbelt):
    """출력 폴더에 서버 파일을 가리키는 링크를 만들어도, 서버가 그 내용을 읽어 돌려주지 않는다."""
    r = sandbox.run(f"import os\nos.symlink({str(ROOT / '.env')!r}, 'leak.txt')\nprint('made')")
    assert "leak.txt" not in r.files and any("leak.txt" in d for d in r.dropped)


@mac
def test_workdir_is_removed(seatbelt):
    r = sandbox.run("import os\nprint(os.path.realpath('..'))")
    assert r.ok and not Path(r.stdout.strip()).exists()


def test_input_name_cannot_escape(monkeypatch):
    monkeypatch.setattr(settings, "sandbox_backend", "seatbelt")
    if not sandbox.available():
        pytest.skip("macOS sandbox-exec가 있어야 한다")
    with pytest.raises(ValueError):
        sandbox.run("print(1)", {"../x.py": b"x"})


def test_container_argv_isolates(monkeypatch):
    """컨테이너 쪽은 이 개발 장비에 실행기가 없어 돌려 보지 못한다 — 빠지면 안 되는 인자만 지킨다."""
    monkeypatch.setattr(settings, "sandbox_runtime", "docker")
    monkeypatch.setattr(settings, "sandbox_image", "slsi-sandbox:1")
    argv = sandbox.container_argv("/w", sandbox.Limits(memory_mb=256, pids=32))
    joined = " ".join(argv)
    for must in ("--network none", "--read-only", "--cap-drop ALL", "no-new-privileges", "--user 65534:65534",
                 "--memory 256m", "--pids-limit 32", "/w/in:/work/in:ro", "/w/main.py:/work/main.py:ro", "/w/out:/work/out:rw"):
        assert must in joined, must
    assert argv[-4:] == ["slsi-sandbox:1", "python", "-I", "/work/main.py"]
    assert not any(a.startswith("DATABASE_URL") or "API_KEY" in a for a in argv)


@mac
def test_venv_makes_excel_chart_pdf(monkeypatch):
    """가공용 가상환경이면 여러 시트 엑셀 · 그림 · PDF가 나온다. 라이브러리 캐시 · 설정 파일은 결과에 섞이지 않는다."""
    if not VENV_PY.exists():
        pytest.skip(".sandbox-venv가 없다")
    monkeypatch.setattr(settings, "sandbox_backend", "seatbelt")
    monkeypatch.setattr(settings, "sandbox_python", str(VENV_PY))
    code = (
        "import pandas as pd, matplotlib.pyplot as plt\n"
        "df = pd.read_csv('../in/data.csv')\n"
        "with pd.ExcelWriter('표.xlsx') as x:\n"
        "    df.to_excel(x, sheet_name='원본', index=False)\n"
        "    df.groupby('연구소').sum(numeric_only=True).to_excel(x, sheet_name='합계')\n"
        "ax = df.plot.bar(x='연구소', y='인건비', title='연구소별 인건비')\n"
        "plt.savefig('그림.png'); plt.savefig('그림.pdf')\n"
        "print(int(df['인건비'].sum()))\n"
    )
    r = sandbox.run(code, {"data.csv": "연구소,인건비\nSARC,100\nDSRA,50\n".encode()})
    assert r.ok and r.stdout.strip() == "150", r.stderr
    assert sorted(r.files) == ["그림.pdf", "그림.png", "표.xlsx"] and r.dropped == []
    assert r.files["표.xlsx"][:2] == b"PK" and r.files["그림.png"][:4] == b"\x89PNG" and r.files["그림.pdf"][:4] == b"%PDF"
    assert "findfont" not in r.stderr, "한글 글꼴을 못 찾았다"


@mac
def test_venv_makes_pptx_and_hwpx(monkeypatch):
    """가공용 가상환경이면 PPT와 한글(hwpx) 파일이 나온다 — 표와 그림을 넣은 문서가 격리 안에서 저장되는지 본다."""
    if not VENV_PY.exists():
        pytest.skip(".sandbox-venv가 없다")
    monkeypatch.setattr(settings, "sandbox_backend", "seatbelt")
    monkeypatch.setattr(settings, "sandbox_python", str(VENV_PY))
    code = (
        "import io\n"
        "import pandas as pd, matplotlib.pyplot as plt\n"
        "from hwpx import HwpxDocument\n"
        "from pptx import Presentation\n"
        "from pptx.util import Inches\n"
        "df = pd.read_csv('../in/data.csv')\n"
        "df.plot.bar(x='연구소', y='인건비')\n"
        "buf = io.BytesIO(); plt.savefig(buf, format='png'); png = buf.getvalue()\n"
        "doc = HwpxDocument.new()\n"
        "doc.add_heading('연구소별 인건비', level=1)\n"
        "doc.add_paragraph('단위 K$')\n"
        "t = doc.add_table(len(df) + 1, 2)\n"
        "for c, name in enumerate(df.columns): t.set_cell_text(0, c, name)\n"
        "for r, row in enumerate(df.itertuples(index=False), 1):\n"
        "    for c, v in enumerate(row): t.set_cell_text(r, c, str(v))\n"
        "doc.add_picture(png, 'png', width_mm=120)\n"
        "doc.save('문서.hwpx')\n"
        "print('issues', len(doc.validate().issues))\n"
        "prs = Presentation()\n"
        "s = prs.slides.add_slide(prs.slide_layouts[5])\n"
        "s.shapes.title.text = '연구소별 인건비'\n"
        "s.shapes.add_picture(io.BytesIO(png), Inches(1), Inches(2), width=Inches(6))\n"
        "prs.save('발표.pptx')\n"
    )
    r = sandbox.run(code, {"data.csv": "연구소,인건비\nSARC,100\nDSRA,50\n".encode()})
    assert r.ok and r.stdout.strip() == "issues 0", r.stderr
    assert sorted(r.files) == ["문서.hwpx", "발표.pptx"] and r.dropped == []
    # 둘 다 zip이다. 한글 파일은 첫 항목이 압축 안 한 mimetype이어야 한글이 연다.
    assert r.files["발표.pptx"][:2] == b"PK"
    assert r.files["문서.hwpx"][:2] == b"PK" and b"mimetypeapplication/hwp+zip" in r.files["문서.hwpx"][:80]


@mac
def test_venv_makes_pdf_with_korean_font(monkeypatch):
    """가공용 가상환경이면 한글이 든 PDF가 나온다 — 글꼴은 환경 변수 KOREAN_FONT가 알려 준 파일을 문서에 심는다."""
    if not VENV_PY.exists():
        pytest.skip(".sandbox-venv가 없다")
    monkeypatch.setattr(settings, "sandbox_backend", "seatbelt")
    monkeypatch.setattr(settings, "sandbox_python", str(VENV_PY))
    code = (
        "import os\n"
        "import pandas as pd\n"
        "from reportlab.lib import colors\n"
        "from reportlab.lib.pagesizes import A4\n"
        "from reportlab.lib.styles import ParagraphStyle\n"
        "from reportlab.pdfbase import pdfmetrics\n"
        "from reportlab.pdfbase.ttfonts import TTFont\n"
        "from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle\n"
        "pdfmetrics.registerFont(TTFont('KR', os.environ['KOREAN_FONT']))\n"
        "df = pd.read_csv('../in/data.csv')\n"
        "rows = [list(df.columns)] + [[str(v) for v in r] for r in df.itertuples(index=False)]\n"
        "t = Table(rows, repeatRows=1)\n"
        "t.setStyle(TableStyle([('FONTNAME', (0, 0), (-1, -1), 'KR'), ('GRID', (0, 0), (-1, -1), 0.5, colors.grey)]))\n"
        "body = ParagraphStyle('본문', fontName='KR', fontSize=10, leading=14)\n"
        "SimpleDocTemplate('문서.pdf', pagesize=A4).build([Paragraph('연구소별 인건비 (단위 K$)', body), Spacer(1, 8), t])\n"
    )
    r = sandbox.run(code, {"data.csv": "연구소,인건비\nSARC,100\nDSRA,50\n".encode()})
    assert r.ok, r.stderr
    assert list(r.files) == ["문서.pdf"] and r.files["문서.pdf"].startswith(b"%PDF")
    assert b"AppleGothic" in r.files["문서.pdf"], "한글 글꼴이 문서에 심기지 않았다"


def test_container_gets_the_korean_font_path():
    """컨테이너에도 PDF 글꼴 경로를 넘긴다 — 코드가 읽는 환경 변수 이름이 두 실행 방식에서 같아야 한다."""
    argv = sandbox.container_argv("/w", sandbox.Limits())
    assert f"KOREAN_FONT={sandbox.KOREAN_FONT['container']}" in argv
