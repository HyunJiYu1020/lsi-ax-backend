"""버전 완료를 계정 확정에서 따라오게 한다 — 사람이 버전을 따로 확정하지 않는다.

규칙(속보 · 실적 · 경영계획 공통):
- 계정을 확정해서 **계정 전부**가 완료되면 → 버전 완료. 완료 일자 = 가장 늦게 확정된 계정의 날, 확정자 = 그 마지막 계정을
  확정한 사람.
- 완료된 계정을 하나라도 확정 취소하면(= 완료 후 수정) → 버전이 완료였으면 작성 중으로 돌리고
  완료 일자를 지운다. 대신 그 날을 reopened_at에 남긴다 — 다음 버전 화면이 "직전 버전 값 변경됨"을
  띄우는 근거다.

왜 "확정 취소"일 때만 작성 중으로 돌리나: 1~8월처럼 버전 단위로 이미 완료된 버전은 계정별 행이 없다.
그런 버전에서 계정 하나를 새로 확정했다고 "아직 다 안 끝났다"며 작성 중으로 내리면, 아무것도 안
바뀌었는데 완료가 풀린다. 완료를 푸는 건 완료된 것을 되돌렸을 때뿐이다.

화면을 열 때 다시 계산하지 않는 것도 같은 이유다 — 읽기만 했는데 상태가 바뀌면 안 된다.
"""

from dataclasses import dataclass
from datetime import date, datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.shared.models.account import Account
from app.shared.models.plan import ManagementPlanAccountStatus, ManagementPlanVersion
from app.shared.models.version import Version, VersionAccountStatus

DONE = "done"


@dataclass
class SyncResult:
    done: bool
    completed_on: date | None
    reopened_on: date | None


def _local_day(ts: datetime | None) -> date | None:
    # 확정 일시는 UTC로 저장된다. 완료 "일자"는 사람이 보는 날이라 서버 현지 시각의 날짜로 자른다.
    return ts.astimezone().date() if ts else None


def _all_done(db: Session, rows: list) -> tuple[bool, date | None]:
    keys = set(db.scalars(select(Account.key)))
    done = {r.account_key: r for r in rows if r.status == DONE}
    if not keys or not keys <= done.keys():
        return False, None
    days = [d for d in (_local_day(done[k].confirmed_at) for k in keys) if d]
    return True, (max(days) if days else date.today())


def sync_version(db: Session, v: Version, changed_status: str, by: str | None = None) -> SyncResult:
    """속보 · 실적 버전. changed_status는 방금 바뀐 계정의 새 상태(done | drafting)."""
    rows = list(db.scalars(select(VersionAccountStatus).where(VersionAccountStatus.version_id == v.id)))
    if changed_status == DONE:
        all_done, last_day = _all_done(db, rows)
        if all_done and v.status != DONE:
            v.status, v.confirmed_at, v.confirmed_by = DONE, last_day, by
    elif v.status == DONE:
        v.status, v.confirmed_at, v.confirmed_by, v.reopened_at = "drafting", None, None, date.today()
    return SyncResult(done=v.status == DONE, completed_on=v.confirmed_at, reopened_on=v.reopened_at)


def sync_plan_version(db: Session, v: ManagementPlanVersion, changed_status: str, by: str | None = None) -> SyncResult:
    """경영계획 버전. 버전 쪽 칸 이름만 다르고(is_confirmed · finalized_at) 규칙은 같다."""
    rows = list(
        db.scalars(
            select(ManagementPlanAccountStatus).where(
                ManagementPlanAccountStatus.year == v.year, ManagementPlanAccountStatus.version_code == v.version_code
            )
        )
    )
    if changed_status == DONE:
        all_done, last_day = _all_done(db, rows)
        if all_done and not v.is_confirmed:
            v.is_confirmed, v.finalized_at, v.finalized_by = True, last_day, by
    elif v.is_confirmed:
        v.is_confirmed, v.finalized_at, v.finalized_by, v.reopened_at = False, None, None, date.today()
    return SyncResult(done=v.is_confirmed, completed_on=v.finalized_at, reopened_on=v.reopened_at)
