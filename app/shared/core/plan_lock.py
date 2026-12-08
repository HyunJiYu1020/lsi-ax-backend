"""경영계획을 고칠 수 없는 두 경우.

1) 최종 확정 — ★(최종) 차수가 확정(완료)되면 그 차수 값은 고칠 수 없다. ★가 아닌 차수는 확정돼도 고칠 수 있고,
   ★ 차수도 작성 중이면 고칠 수 있다(그 해 첫 차수는 만들자마자 ★다). 고치려면 계정 확정을 취소한다.
2) 연도 마감 — 해가 바뀌면 지난해 경영계획은 고칠 수 없다(2027년이 되면 2026년 경영계획 전 차수).

막는 것: 차수 추가 · 삭제 · ★ 옮기기 · 비교 차수 지정 · 계정 확정/취소 · 금액 · 증감사유 · 외주용역 쓰기.
화면이 저장할 때 같이 실어 보내는 경영계획 값(PUT /overseas/state · 업로드 반영)은 막지 않고 건너뛴다 —
이번 달 속보를 저장하려는 것이지 지난해 계획을 고치려는 게 아니다.
"""

from datetime import date

from fastapi import HTTPException


def _today() -> date:
    return date.today()


def plan_year_closed(year: int) -> bool:
    return year < _today().year


def closed_note(year: int) -> str:
    return f"{year}년 경영계획은 {year + 1}년이 되어 마감됐습니다 — 고칠 수 없습니다."


def plan_version_locked(v) -> bool:
    """★이면서 확정된 차수 — 값을 고칠 수 없다(v는 is_final · is_confirmed를 가진 것)."""
    return bool(v.is_final and v.is_confirmed)


FINAL_LOCKED_NOTE = "최종(★)으로 확정된 차수는 고칠 수 없습니다. 고치려면 계정 확정을 취소하세요."


def check_plan_year_open(year: int) -> None:
    if plan_year_closed(year):
        raise HTTPException(status_code=409, detail=closed_note(year))
