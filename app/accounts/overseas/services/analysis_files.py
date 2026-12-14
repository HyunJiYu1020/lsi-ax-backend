"""가공 결과 파일 보관 — 코드 실행이 만든 파일을 잠깐 두고, 챗봇 답 아래의 받기 버튼이 가져간다(QUERY.md 9절).

파일은 한 번 받고 끝나는 것이라 DB에 넣지 않고 임시 폴더에 둔다. 실행마다 짐작할 수 없는 토큰 폴더를 하나 만들고,
하루가 지난 폴더는 다음 실행 때 지운다. 로그인이 없어 토큰이 곧 열쇠다.
"""

import re
import secrets
import shutil
import tempfile
import time
from pathlib import Path

from fastapi import HTTPException

KEEP_SECONDS = 24 * 60 * 60
_TOKEN = re.compile(r"^[A-Za-z0-9_-]{16,64}$")


def _base() -> Path:
    base = Path(tempfile.gettempdir()) / "slsi-analysis-files"
    base.mkdir(mode=0o700, exist_ok=True)
    return base


def _sweep(base: Path) -> None:
    cutoff = time.time() - KEEP_SECONDS
    for d in base.iterdir():
        if d.is_dir() and d.stat().st_mtime < cutoff:
            shutil.rmtree(d, ignore_errors=True)


def flat_name(name: str) -> str:
    """하위 폴더에 쓴 파일도 받을 수 있게 경로를 이름 하나로 편다(주소 한 칸에 들어가야 한다)."""
    return name.replace("/", "_").replace("\\", "_")


def store(files: dict[str, bytes]) -> str | None:
    """파일들을 새 토큰 폴더에 두고 토큰을 돌려준다. 파일이 없으면 None."""
    if not files:
        return None
    base = _base()
    _sweep(base)
    token = secrets.token_urlsafe(18)
    folder = base / token
    folder.mkdir(mode=0o700)
    for name, data in files.items():
        (folder / flat_name(name)).write_bytes(data)
    return token


def path_of(token: str, name: str) -> Path:
    if not _TOKEN.match(token) or name in ("", ".", "..") or "/" in name or "\\" in name:
        raise HTTPException(404, "파일을 찾을 수 없습니다.")
    p = _base() / token / name
    if not p.is_file():
        raise HTTPException(404, "파일이 지워졌습니다(가공 결과는 하루 동안만 보관합니다). 챗봇에 다시 요청하세요.")
    return p
