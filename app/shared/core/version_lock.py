"""버전 잠금 — 두 가지 시점이 그 버전(달 · 속보/실적)의 값을 굳힌다.

1) **전실행 잠금(영구).** 어떤 버전에 엑셀 업로드를 반영하면 그 버전의 전실행이 잠긴다 — 속보 M을 올리면
   실적 M-1(1월은 전년 12월 실적), 실적 M을 올리면 속보 M. 잠긴 버전은 원본 값 · 추가 행/열 · 비고 · 증감사유 ·
   외주용역 같은 값을 더 고칠 수 없고, 잠금은 풀 수 없다. 업로드 전이면 전실행은 그대로 고칠 수 있다.
   왜: 이번 달 숫자는 전실행과 비교해서 보고된다. 비교 기준이 업로드 뒤에 바뀌면 이미 낸 증감이 소급해서 틀어진다.

2) **계정 확정 시점.** 계정을 확정하면 그때까지 있던 시나리오(원본 포함)가 잠긴다. 확정 뒤에 만든 시나리오는
   자유롭게 만들고 고치고 지울 수 있다(분석 › 증감분석 › 시뮬레이션용). 확정을 취소하면 이 잠금은 풀린다.
   전실행 잠금으로 잠긴 버전도 같은 규칙이다 — 잠긴 뒤에 만든 시나리오는 자유롭다.

개발 모드(settings.app_mode == "dev")에서는 1)을 쓰지 않는다 — 업로드해도 잠그지 않고, DB에 남은 잠금도 없는 것으로 본다.
2)는 모드와 상관없이 그대로다.

둘 다 version_account_status 한 줄(버전 × 계정)에 있다 — locked_at(전실행 잠금) · confirmed_at(계정 확정).
시나리오가 잠겼는지는 "그 시나리오를 만든 시각 ≤ 둘 중 늦은 시각"으로 정한다(scenario_cutoff).
"""

from datetime import datetime, timezone

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.shared.core.config import settings
from app.shared.core.periods import ym_month, ym_year
from app.shared.models.version import Version, VersionAccountStatus

VERSION_TYPE_LABEL = {"forecast": "속보", "actual": "실적"}


def version_label(yyyymm: int, version_type: str) -> str:
    """"26.10 실적" — 잠금 안내 문구에 쓴다."""
    return f"{ym_year(yyyymm) % 100:02d}.{ym_month(yyyymm):02d} {VERSION_TYPE_LABEL.get(version_type, version_type)}"


def prev_version(yyyymm: int, version_type: str) -> tuple[int, str] | None:
    """전실행 — 속보 M → 실적 M-1(1월은 전년 12월 실적), 실적 M → 속보 M. 경영계획은 없다."""
    y, m = ym_year(yyyymm), ym_month(yyyymm)
    if version_type == "forecast":
        y, m = (y - 1, 12) if m == 1 else (y, m - 1)
        return y * 100 + m, "actual"
    if version_type == "actual":
        return yyyymm, "forecast"
    return None


def _version(db: Session, yyyymm: int, version_type: str) -> Version | None:
    return db.scalar(
        select(Version).where(Version.yyyymm == yyyymm, Version.version_type == version_type)
    )


def upload_lock_on() -> bool:
    """전실행 잠금을 쓰는 모드인가(운영)."""
    return settings.app_mode == "prod"


def locked_at(row: VersionAccountStatus | None) -> datetime | None:
    """그 버전의 전실행 잠금 시각 — 개발 모드면 DB 값과 상관없이 None."""
    return row.locked_at if row is not None and upload_lock_on() else None


def _status(db: Session, yyyymm: int, version_type: str, account_key: str) -> VersionAccountStatus | None:
    v = _version(db, yyyymm, version_type)
    if v is None:
        return None
    return db.scalar(
        select(VersionAccountStatus).where(
            VersionAccountStatus.version_id == v.id, VersionAccountStatus.account_key == account_key
        )
    )


def lock_info(db: Session, yyyymm: int, version_type: str, account_key: str) -> dict:
    """화면이 그리는 잠금 상태 — locked(전실행 잠금 여부) · locked_note(무엇 때문에) · cutoff(이 시각까지 만든
    시나리오는 잠김, 없으면 None) · confirmed(계정 확정 여부)."""
    row = _status(db, yyyymm, version_type, account_key)
    confirmed = bool(row and row.status == "done" and row.confirmed_at)
    return {
        "locked": locked_at(row) is not None,
        "locked_at": locked_at(row),
        "locked_note": (row.locked_note if locked_at(row) else "") or "",
        "confirmed": confirmed,
        "cutoff": scenario_cutoff(db, yyyymm, version_type, account_key, row=row),
    }


def scenario_cutoff(
    db: Session, yyyymm: int, version_type: str, account_key: str, row: VersionAccountStatus | None = None
) -> datetime | None:
    """이 시각까지 만든 시나리오는 잠겼다 — 전실행 잠금 시각과 계정 확정 시각 중 늦은 쪽. 둘 다 없으면 None."""
    if row is None:
        row = _status(db, yyyymm, version_type, account_key)
    if row is None:
        return None
    marks = [locked_at(row)] + ([row.confirmed_at] if row.status == "done" else [])
    marks = [t for t in marks if t is not None]
    return max(marks) if marks else None


def check_version_writable(db: Session, yyyymm: int, version_type: str, account_key: str) -> None:
    """전실행 잠금으로 잠긴 버전이면 막는다(원본 값 · 추가 행/열 · 비고 · 증감사유 · 외주용역 쓰기)."""
    if version_type not in VERSION_TYPE_LABEL or not yyyymm:
        return
    row = _status(db, yyyymm, version_type, account_key)
    if locked_at(row) is not None:
        raise HTTPException(
            status_code=409,
            detail=(
                f"{version_label(yyyymm, version_type)}은(는) {row.locked_note or '다음 버전 업로드'}로 잠겨 고칠 수 없습니다. "
                "새 시나리오를 만들어 그 시나리오에서 고치세요."
            ),
        )


def lock_prev_of(db: Session, yyyymm: int, version_type: str, account_key: str) -> bool:
    """그 버전에 업로드를 반영했을 때 부른다 — 그 버전의 전실행을 잠근다(이미 잠겼으면 그대로). commit은 호출부.
    개발 모드면 잠그지 않는다.

    전실행 버전이 열린 적이 없으면(versions 행이 없으면) 잠글 값도 없으니 아무것도 하지 않는다."""
    if not upload_lock_on():
        return False
    prev = prev_version(yyyymm, version_type)
    if prev is None:
        return False
    v = _version(db, *prev)
    if v is None:
        return False
    row = db.scalar(
        select(VersionAccountStatus).where(
            VersionAccountStatus.version_id == v.id, VersionAccountStatus.account_key == account_key
        )
    )
    if row is None:
        row = VersionAccountStatus(version_id=v.id, account_key=account_key, status="drafting", note="")
        db.add(row)
    if row.locked_at is not None:
        return False
    row.locked_at = datetime.now(timezone.utc)
    row.locked_note = f"{version_label(yyyymm, version_type)} 업로드"
    return True
