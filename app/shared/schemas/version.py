from datetime import date, datetime

from pydantic import BaseModel


class VersionIn(BaseModel):
    yyyymm: int  # 대상 연월 YYYYMM (202611)
    version_type: str  # forecast | actual


class VersionStatusUpdate(BaseModel):
    status: str  # drafting | done


class VersionOut(BaseModel):
    yyyymm: int
    version_type: str
    status: str
    confirmed_at: date | None = None
    confirmed_by: str | None = None
    # 완료됐다가 작성 중으로 돌아간 날. 다음 버전 화면이 "직전 버전 값 변경됨"을 띄우는 근거다.
    reopened_at: date | None = None


class VersionAccountStatusUpdate(BaseModel):
    """계정 확정 상태 변경. note는 "무엇을 알고도 확정했는지"를 남기는 칸이다
    (예: "미업로드 2개 포함 확정"). 작성중(drafting)으로 되돌리면 서버가 확정 일시와 함께 비운다."""

    status: str  # drafting | done
    note: str = ""
    # 확정자. 로그인이 생기면 서버가 세션에서 채운다 — 그 전까지는 화면이 보내지 않아 NULL이다.
    confirmed_by: str | None = None


class VersionAccountStatusOut(BaseModel):
    account_key: str
    status: str
    # 공통코드(VERSION_ACCOUNT_STATUS)의 name. 화면이 'not_started' 같은 내부 코드를 직접 한글로
    # 옮기지 않게 서버가 풀어서 내려준다 — 계정 상태(ACCOUNT_STATUS)와 같은 방식이다.
    # 라벨을 화면에 박아 두면 공통코드 이름을 고쳐도 화면만 옛 글자를 계속 쓴다.
    status_label: str = ""
    # 완료로 바꾼 시각. 작성중이면 null — 화면은 "완료 · 11.15"처럼 상태 옆에 붙여 쓴다.
    confirmed_at: datetime | None = None
    confirmed_by: str | None = None
    note: str = ""
    # 이 변경으로 버전 상태가 어떻게 됐는지(services/version_sync). 버전 완료는 계정 확정에서 따라오므로
    # 화면이 버전 목록을 다시 받지 않고도 달력 칸을 고칠 수 있게 같이 싣는다. 조회(GET)에는 없다.
    version_done: bool | None = None
    version_completed_on: date | None = None
    version_reopened_on: date | None = None
