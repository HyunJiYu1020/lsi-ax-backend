from datetime import date, datetime

from pydantic import BaseModel


class PlanVersionIn(BaseModel):
    year: int
    plan_no: str


class PlanVersionUpdate(BaseModel):
    """보낸 칸만 바꾼다(None = 그대로). 확정(is_confirmed)은 계정 확정에서 따라오므로 화면은
    보내지 않는다 — ★ 옮기기(is_final)와 비교 차수(compare_plan_no)만 보낸다."""

    is_confirmed: bool | None = None
    is_final: bool | None = None
    # 이 차수를 볼 때 "전실행"으로 맞대 볼 이전 차수. 빈 문자열이면 바로 앞 차수(기본값)로 돌린다.
    compare_plan_no: str | None = None


class PlanVersionOut(BaseModel):
    year: int
    plan_no: str
    is_confirmed: bool
    is_final: bool
    finalized_at: date | None = None
    reopened_at: date | None = None
    compare_plan_no: str | None = None


class PlanEntryIn(BaseModel):
    account_key: str
    scope_key: str
    year: int
    plan_no: str
    category_key: str
    month: int
    amount: float


class PlanEntryOut(PlanEntryIn):
    pass


class PlanAccountStatusUpdate(BaseModel):
    """경영계획 버전의 계정 확정 상태 변경. 속보·실적(VersionAccountStatusUpdate)과 같은 모양이다 —
    화면이 두 경로를 같은 코드로 부르기 때문에 필드가 어긋나면 안 된다."""

    status: str  # drafting | done
    note: str = ""


class PlanAccountStatusOut(BaseModel):
    account_key: str
    status: str
    confirmed_at: datetime | None = None
    note: str = ""
    # 속보 · 실적의 VersionAccountStatusOut과 같은 뜻 — 이 변경 뒤의 버전 상태(PUT 응답에만 있다).
    version_done: bool | None = None
    version_completed_on: date | None = None
    version_reopened_on: date | None = None
