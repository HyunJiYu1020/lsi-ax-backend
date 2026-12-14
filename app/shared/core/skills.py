"""스킬 — 설명서(SKILL.md)와 그 일에 쓰는 양식 · 코드 파일을 폴더 하나로 묶어 둔 것.

새 문서 종류나 작업 절차를 코드 수정 없이 늘리려고 둔다: `skills/<폴더>/`를 하나 더 넣으면 다음 요청부터 챗봇이 쓴다.

 - 목록만 먼저: 시스템 프롬프트에는 스킬마다 이름과 한 줄 설명만 싣는다(전부 실으면 프롬프트가 길어진다).
 - 필요할 때 읽기: 요청이 그 스킬에 맞으면 모델이 load_skill로 설명서를 읽는다.
 - 파일은 가공용 코드 실행에만: 스킬의 양식 · 코드 파일은 run_cost_analysis가 조회 결과와 같이 `../in/`에 넣어 준다.

스킬 폴더의 내용은 모델에게 내리는 지시이고 격리된 곳에서 실행되는 코드다. 그래서 서버에 배포하는 사람만 넣는다 —
화면이나 API로 올리는 길은 두지 않는다.

SKILL.md 머리말(`---` 사이, `키: 값` 한 줄씩):
  name        화면에 보일 이름
  description 언제 쓰는지 한 줄(이 문장으로 모델이 고른다)
  screens     보일 화면(쉼표로 여럿 — '취합' · '집계' 등 화면 이름). 비우면 가공 도구가 있는 화면 전부.
"""

import re
from dataclasses import dataclass
from pathlib import Path

from app.shared.core.config import settings

GUIDE_FILE = "SKILL.md"
# 가공용 코드 실행이 조회 결과로 쓰는 이름 — 스킬 파일이 이 이름을 쓰면 조회 결과를 덮는다.
RESERVED_FILES = frozenset({"data.csv", "data.json"})
MAX_FILES_BYTES = 10 * 1024 * 1024
_SLUG = re.compile(r"^[a-z0-9][a-z0-9-]{0,49}$")


@dataclass(frozen=True)
class Skill:
    slug: str  # 폴더 이름 — 모델이 load_skill · run_cost_analysis에 넘기는 값
    name: str
    description: str
    screens: tuple[str, ...]
    guide: str  # 머리말을 뺀 설명서 본문
    files: tuple[str, ...]  # 설명서를 뺀 파일 이름(양식 · 코드)


def _root() -> Path:
    p = Path(settings.skills_dir)
    return p if p.is_absolute() else Path(__file__).resolve().parents[3] / p


def _parse(text: str) -> tuple[dict[str, str], str]:
    """머리말(`---` 두 줄 사이의 `키: 값`)과 본문을 나눈다. 머리말이 없으면 전부 본문이다."""
    if not text.startswith("---"):
        return {}, text.strip()
    head, sep, body = text[3:].partition("\n---")
    if not sep:
        return {}, text.strip()
    meta: dict[str, str] = {}
    for line in head.splitlines():
        key, colon, value = line.partition(":")
        if colon and key.strip():
            meta[key.strip()] = value.strip()
    return meta, body.strip()


def _read(folder: Path) -> Skill | None:
    """폴더 하나를 스킬로 읽는다. 설명서가 없거나 이름 · 설명이 비면 스킬이 아니다(목록에 싣지 않는다)."""
    guide = folder / GUIDE_FILE
    if not _SLUG.match(folder.name) or not guide.is_file():
        return None
    meta, body = _parse(guide.read_text(encoding="utf-8"))
    if not meta.get("name") or not meta.get("description") or not body:
        return None
    files = tuple(sorted(
        p.name for p in folder.iterdir()
        if p.is_file() and not p.is_symlink() and p.name != GUIDE_FILE and not p.name.startswith(".")
    ))
    screens = tuple(s.strip() for s in meta.get("screens", "").split(",") if s.strip())
    return Skill(folder.name, meta["name"], meta["description"], screens, body, files)


def all_skills() -> list[Skill]:
    """스킬 폴더를 매번 다시 읽는다 — 폴더를 넣거나 고치면 서버를 다시 띄우지 않아도 다음 요청부터 반영된다."""
    root = _root()
    if not root.is_dir():
        return []
    found = (_read(p) for p in sorted(root.iterdir()) if p.is_dir() and not p.is_symlink())
    return [s for s in found if s is not None]


def for_screen(screen: str | None) -> list[Skill]:
    """그 화면에 보일 스킬. 화면을 가릴 수 없으면(None) 화면을 정하지 않은 스킬만 준다."""
    return [s for s in all_skills() if not s.screens or (screen is not None and screen in s.screens)]


def get(slug: str) -> Skill | None:
    if not _SLUG.match(slug or ""):
        return None
    folder = _root() / slug
    return _read(folder) if folder.is_dir() and not folder.is_symlink() else None


def input_files(slug: str) -> dict[str, bytes]:
    """가공용 코드 실행에 넘길 스킬 파일(이름 → 내용). 조회 결과와 같은 폴더(`../in/`)에 놓인다."""
    skill = get(slug)
    if skill is None:
        raise KeyError(slug)
    clash = RESERVED_FILES.intersection(skill.files)
    if clash:
        raise ValueError(f"스킬 '{slug}'의 파일 이름이 조회 결과 파일과 겹친다: {', '.join(sorted(clash))}")
    out = {name: (_root() / slug / name).read_bytes() for name in skill.files}
    if sum(len(b) for b in out.values()) > MAX_FILES_BYTES:
        raise ValueError(f"스킬 '{slug}'의 파일이 {MAX_FILES_BYTES // 1024 // 1024}MB를 넘는다.")
    return out


def prompt_block(skills: list[Skill]) -> str:
    """시스템 프롬프트에 싣는 스킬 목록. 설명서 본문은 싣지 않는다."""
    if not skills:
        return ""
    lines = "\n".join(f"- {s.slug}: {s.name} — {s.description}" for s in skills)
    return (
        "쓸 수 있는 스킬(정해진 양식 · 절차가 있는 일):\n"
        f"{lines}\n"
        "사용자의 요청이 위 스킬 가운데 하나에 맞으면, 먼저 load_skill로 그 스킬의 설명서를 읽고 설명서대로 해라 — "
        "설명서를 읽지 않고 짐작으로 하지 마라. 맞는 스킬이 없으면 스킬 없이 평소대로 답해라.\n"
    )
