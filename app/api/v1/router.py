"""API 라우터 등록 — 공통 엔드포인트와 계정별 엔드포인트를 한곳에서 모은다.

계정을 추가할 때는 app/accounts/<계정>/endpoints/를 만들고 여기에 한 블록을 더하면 된다.
"""

from fastapi import APIRouter, Depends

from app.accounts.overseas.endpoints._month import overseas_month

from app.accounts.overseas.endpoints import aggregate as overseas_aggregate
from app.accounts.overseas.endpoints import categories as overseas_categories
from app.accounts.overseas.endpoints import extra_sheets as overseas_extra_sheets
from app.accounts.overseas.endpoints import form_cols as overseas_form_cols
from app.accounts.overseas.endpoints import outs_rows as overseas_outs_rows
from app.accounts.overseas.endpoints import agg_manual as overseas_agg_manual
from app.accounts.overseas.endpoints import close as overseas_close
from app.accounts.overseas.endpoints import collect as overseas_collect
from app.accounts.overseas.endpoints import lab_hr_metrics as overseas_lab_hr_metrics
from app.accounts.overseas.endpoints import scenario as overseas_scenario
from app.accounts.overseas.endpoints import cost_adjust as overseas_cost_adjust
from app.accounts.overseas.endpoints import cost_query as overseas_cost_query
from app.accounts.overseas.endpoints import variance as overseas_variance
from app.shared.endpoints import (
    account,
    chat,
    cost,
    fx,
    guideline,
    health,
    plan,
    reason,
    reference,
    sheet,
    skill,
    system,
    version,
)

api_router = APIRouter()

# ---------- 전 계정 공용 ----------
api_router.include_router(health.router, tags=["health"])
api_router.include_router(account.router, tags=["accounts"])
api_router.include_router(fx.router, tags=["fx"])
api_router.include_router(plan.router, tags=["management-plan"])
api_router.include_router(version.router, tags=["version"])
api_router.include_router(reference.router, tags=["reference"])
api_router.include_router(sheet.router, tags=["sheet-rows"])
api_router.include_router(reason.router, tags=["variance-reasons"])
api_router.include_router(cost.router, tags=["cost-entries"])
api_router.include_router(system.router, tags=["system"])
api_router.include_router(guideline.router, tags=["guidelines"])
api_router.include_router(skill.router, tags=["skills"])
api_router.include_router(chat.router, tags=["chat"])

# ---------- 해외연구소 계정 ----------
# 요청마다 보는 달의 계정 계층을 고른다(계층은 달마다 다를 수 있다 — _month.py).
_OV = [Depends(overseas_month)]
# 모듈들이 같은 "/overseas/..." 경로 공간을 쓰면서 화면 단위로만 파일을 가른다.
api_router.include_router(overseas_collect.router, tags=["overseas"], dependencies=_OV)     # 취합·기준정보·행/열
api_router.include_router(overseas_lab_hr_metrics.router, tags=["overseas"], dependencies=_OV)  # 기준정보 임금인상률·인력
api_router.include_router(overseas_categories.router, tags=["overseas"], dependencies=_OV)  # 업로드 양식 관리
api_router.include_router(overseas_extra_sheets.router, tags=["overseas"], dependencies=_OV)  # 업로드 양식 추가 시트
api_router.include_router(overseas_form_cols.router, tags=["overseas"], dependencies=_OV)  # 업로드 양식 추가 열
api_router.include_router(overseas_outs_rows.router, tags=["overseas"], dependencies=_OV)  # 외주용역 시트 양식 줄
api_router.include_router(overseas_agg_manual.router, tags=["overseas"], dependencies=_OV)  # 집계표 직접 입력 행 · 열
api_router.include_router(overseas_scenario.router, tags=["overseas"], dependencies=_OV)    # 취합 시뮬레이션 버전
api_router.include_router(overseas_cost_adjust.router, tags=["overseas"], dependencies=_OV)  # 편성표 원본 · 조정 · 최종
api_router.include_router(overseas_cost_query.router, tags=["overseas"], dependencies=_OV)    # 비용 기간 조회
api_router.include_router(overseas_variance.router, tags=["overseas"], dependencies=_OV)    # 증감분석
api_router.include_router(overseas_aggregate.router, tags=["overseas"], dependencies=_OV)   # 집계·확정 사전점검
# 실적결산 · 전표매핑만 "/close/..."를 따로 쓴다 — ERP 전표는 여러 계정이 같이 쓸 자리다.
api_router.include_router(overseas_close.router, tags=["close"], dependencies=_OV)
