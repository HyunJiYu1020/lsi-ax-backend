"""스킬 조회 — 스킬 폴더(app/shared/core/skills.py)의 목록과 설명서를 읽는다. 읽기만 있다.

스킬을 넣고 고치는 일은 서버의 스킬 폴더에 파일을 두는 것으로 한다(API로 올리는 길은 두지 않는다 — 스킬은 모델에게
내리는 지시이자 실행되는 코드다)."""

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from app.shared.core import skills

router = APIRouter()


class SkillOut(BaseModel):
    slug: str
    name: str
    description: str
    screens: list[str]
    files: list[str]


class SkillGuideOut(SkillOut):
    guide: str


def _out(s: skills.Skill) -> dict:
    return {"slug": s.slug, "name": s.name, "description": s.description, "screens": list(s.screens), "files": list(s.files)}


@router.get("/skills", response_model=list[SkillOut])
def list_skills(screen: str | None = None) -> list[dict]:
    """스킬 목록. screen을 주면 그 화면에 보이는 것만."""
    found = skills.all_skills() if screen is None else skills.for_screen(screen)
    return [_out(s) for s in found]


@router.get("/skills/{slug}", response_model=SkillGuideOut)
def get_skill(slug: str) -> dict:
    s = skills.get(slug)
    if s is None:
        raise HTTPException(404, f"'{slug}' 스킬이 없습니다.")
    return {**_out(s), "guide": s.guide}
