"""스킬 폴더 읽기(app/shared/core/skills.py) — 목록 · 화면별 고르기 · 설명서 · 가공용 입력 파일.

스킬은 모델에게 내리는 지시이자 실행되는 코드라, "읽히는가"와 함께 **"읽히면 안 되는 것이 안 읽히는가"**를 본다.
"""

import asyncio
from pathlib import Path

import httpx
import pytest

from app.main import app
from app.shared.core import skills
from app.shared.core.chat_prompts import build_system_prompt, screen_id
from app.shared.core.config import settings
from app.shared.endpoints import chat

GUIDE = "---\nname: 시험 스킬\ndescription: 시험할 때만 쓴다\nscreens: 취합, 집계\n---\n설명서 본문\n"


@pytest.fixture
def root(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "skills_dir", str(tmp_path))
    return tmp_path


def _make(root: Path, slug: str, guide: str = GUIDE, files: dict[str, bytes] | None = None) -> Path:
    folder = root / slug
    folder.mkdir()
    (folder / skills.GUIDE_FILE).write_text(guide, encoding="utf-8")
    for name, data in (files or {}).items():
        (folder / name).write_bytes(data)
    return folder


def test_reads_folder_as_skill(root):
    _make(root, "form-a", files={"양식.hwpx": b"PK", "fill.py": b"x = 1\n", ".DS_Store": b""})
    (s,) = skills.all_skills()
    assert (s.slug, s.name, s.description) == ("form-a", "시험 스킬", "시험할 때만 쓴다")
    assert s.screens == ("취합", "집계") and s.guide == "설명서 본문"
    # 설명서와 숨김 파일은 딸린 파일이 아니다
    assert s.files == ("fill.py", "양식.hwpx")
    assert skills.input_files("form-a") == {"fill.py": b"x = 1\n", "양식.hwpx": b"PK"}


def test_folder_change_shows_without_restart(root):
    assert skills.all_skills() == []
    _make(root, "later")
    assert [s.slug for s in skills.all_skills()] == ["later"]


@pytest.mark.parametrize("slug, guide", [
    ("no-name", "---\ndescription: 설명만\n---\n본문\n"),
    ("no-desc", "---\nname: 이름만\n---\n본문\n"),
    ("no-body", "---\nname: 이름\ndescription: 설명\n---\n"),
    ("no-head", "머리말 없는 글\n"),
    ("Bad_Name", GUIDE),
])
def test_incomplete_folder_is_not_a_skill(root, slug, guide):
    _make(root, slug, guide)
    assert skills.all_skills() == [] and skills.get(slug) is None


def test_screen_filter(root):
    _make(root, "only-collect")
    _make(root, "everywhere", "---\nname: 어디서나\ndescription: 화면을 정하지 않았다\n---\n본문\n")
    assert [s.slug for s in skills.for_screen("취합")] == ["everywhere", "only-collect"]
    assert [s.slug for s in skills.for_screen("증감분석")] == ["everywhere"]
    # 화면을 가릴 수 없으면 화면을 정한 스킬은 주지 않는다
    assert [s.slug for s in skills.for_screen(None)] == ["everywhere"]
    assert screen_id({"key": "overseas", "step": "취합"}) == "취합" and screen_id({"key": "ref:fx"}) == "ref:fx"
    assert screen_id({"key": "없는화면"}) is None


def test_get_cannot_leave_the_folder(root):
    _make(root, "inside")
    (root.parent / "outside").mkdir(exist_ok=True)
    for bad in ("../outside", "inside/..", "", ".", "inside/../inside", "/etc"):
        assert skills.get(bad) is None, bad
        with pytest.raises(KeyError):
            skills.input_files(bad)


def test_links_are_not_read(root, tmp_path_factory):
    secret = tmp_path_factory.mktemp("secret") / "env"
    secret.write_text("DATABASE_URL=...")
    folder = _make(root, "linked")
    (folder / "leak.txt").symlink_to(secret)
    assert skills.get("linked").files == () and skills.input_files("linked") == {}
    # 폴더째 링크한 스킬도 읽지 않는다
    (root / "linked-folder").symlink_to(folder)
    assert [s.slug for s in skills.all_skills()] == ["linked"]


def test_skill_file_cannot_replace_query_result(root):
    _make(root, "clash", files={"data.csv": b"lab,value\nSARC,999\n"})
    with pytest.raises(ValueError, match="data.csv"):
        skills.input_files("clash")


def test_too_large_files_are_refused(root, monkeypatch):
    _make(root, "big", files={"a.bin": b"x" * 600, "b.bin": b"x" * 600})
    monkeypatch.setattr(skills, "MAX_FILES_BYTES", 1000)
    with pytest.raises(ValueError, match="넘는다"):
        skills.input_files("big")


def test_prompt_lists_names_only(root):
    _make(root, "form-a")
    block = skills.prompt_block(skills.for_screen("취합"))
    assert "- form-a: 시험 스킬 — 시험할 때만 쓴다" in block and "load_skill" in block
    assert "설명서 본문" not in block
    prompt = build_system_prompt({"key": "overseas", "step": "취합"}, skills=block)
    assert block in prompt
    assert skills.prompt_block([]) == "" and "스킬" not in build_system_prompt({"key": "overseas", "step": "취합"})


def test_reader_tool_is_offered_only_when_a_skill_shows(root):
    names = lambda ctx: {t.name for t in asyncio.run(chat._screen_mcp_tools(ctx))}  # noqa: E731
    collect = {"key": "overseas", "step": "취합"}
    assert "load_skill" not in names(collect)
    _make(root, "only-collect")
    assert "load_skill" in names(collect)
    assert "load_skill" not in names({"key": "overseas", "ana": 1})
    # 설명서를 읽는 것은 데이터를 바꾸지 않는다 — 승인 카드 없이 바로 돈다
    assert chat._is_write_tool("load_skill", {"name": "only-collect"}) is False


def test_api_reads_and_has_no_write(root):
    _make(root, "form-a", files={"fill.py": b""})
    http = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t/api/v1")
    listed = asyncio.run(http.get("/skills", params={"screen": "취합"})).json()
    assert [(s["slug"], s["files"]) for s in listed] == [("form-a", ["fill.py"])] and "guide" not in listed[0]
    assert asyncio.run(http.get("/skills", params={"screen": "증감분석"})).json() == []
    one = asyncio.run(http.get("/skills/form-a")).json()
    assert one["guide"] == "설명서 본문" and one["name"] == "시험 스킬"
    assert asyncio.run(http.get("/skills/none")).status_code == 404
    for method in ("post", "put", "delete"):
        assert asyncio.run(getattr(http, method)("/skills/form-a")).status_code == 405, method


def test_shipped_skills_are_readable():
    """저장소에 들어 있는 스킬이 전부 읽히는지 — 머리말을 빠뜨리면 목록에서 조용히 사라진다."""
    root = Path(__file__).resolve().parents[2] / "skills"
    folders = sorted(p.name for p in root.iterdir() if p.is_dir())
    assert folders and [s.slug for s in skills.all_skills()] == folders
    for s in skills.all_skills():
        skills.input_files(s.slug)
