"""비용 기간 조회 · 저장한 조회 — 취합 비용표를 여러 해 · 여러 연구소 · 고른 계정으로 한 번에 읽는다.

규칙(어느 해를 어느 버전에서 읽나 · 축과 값 · 크기 상한 · 저장하는 것)은 QUERY.md와 services/cost_query.py ·
services/saved_query.py에 있다."""

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import FileResponse
from sqlalchemy.orm import Session

from app.accounts.overseas.schemas import (
    CostAnalysisFile,
    CostAnalysisIn,
    CostAnalysisOut,
    CostMetricIn,
    CostMetricOut,
    CostQueryIn,
    CostQueryOut,
    SavedQueryIn,
    SavedQueryOut,
)
from app.accounts.overseas.services import analysis_files, cost_metric, cost_query, cost_sandbox, saved_query
from app.db.session import get_db
from app.shared.core import sandbox, skills

router = APIRouter()


@router.post("/overseas/cost-query", response_model=CostQueryOut)
def post_cost_query(body: CostQueryIn, db: Session = Depends(get_db)) -> CostQueryOut:
    """읽기 전용이다 — 조건(연구소 · 계정 목록)이 길어 본문으로 받느라 POST다."""
    out = cost_query.run(db, body)
    out.summary = saved_query.summary(body)
    return out


@router.post("/overseas/cost-metric", response_model=CostMetricOut)
def post_cost_metric(body: CostMetricIn, db: Session = Depends(get_db)) -> CostMetricOut:
    """표준 계산식(평균 · 인당 값 · 비중 · 증감률)을 조회 결과로 계산한다(읽기 전용). 기준(basis)은 사용자가 고른 것이다."""
    return cost_metric.run(db, body)


@router.get("/overseas/cost-queries", response_model=list[SavedQueryOut])
def list_cost_queries(db: Session = Depends(get_db)) -> list[SavedQueryOut]:
    """저장한 조회 목록(이름순)."""
    return saved_query.list_saved(db)


@router.post("/overseas/cost-queries", response_model=SavedQueryOut)
def save_cost_query(body: SavedQueryIn, db: Session = Depends(get_db)) -> SavedQueryOut:
    """조회 조건에 이름을 붙여 저장한다. 같은 이름이 있으면 409 — overwrite=true면 그 이름의 조건을 바꾼다."""
    return saved_query.save(db, body)


@router.delete("/overseas/cost-queries/{query_id}")
def delete_cost_query(query_id: int, db: Session = Depends(get_db)) -> dict:
    """저장한 조회 하나를 지운다 — 조건만 지워지고 비용 값은 그대로다."""
    return {"deleted": saved_query.delete(db, query_id)}


@router.post("/overseas/cost-analysis", response_model=CostAnalysisOut)
def post_cost_analysis(body: CostAnalysisIn, db: Session = Depends(get_db)) -> CostAnalysisOut:
    """조회 결과를 코드로 가공한다(읽기 전용). 코드는 격리된 프로세스에서 조회 결과 파일만 읽는다.
    코드 실행이 꺼져 있으면 503 — 격리 없이 대신 돌리지 않는다."""
    if not sandbox.available():
        raise HTTPException(503, "가공(코드 실행)이 이 서버에서 꺼져 있습니다.")
    extra = None
    if body.skill:
        try:
            extra = skills.input_files(body.skill)
        except KeyError:
            raise HTTPException(404, f"'{body.skill}' 스킬이 없습니다.")
        except ValueError as exc:
            raise HTTPException(400, str(exc))
    out = cost_query.run(db, body.query)
    if body.metric:
        # 평균 · 인당 값 · 비중 · 증감률은 서버가 계산해 파일로 넘긴다 — 코드는 그 값을 모양만 바꾼다.
        calc = cost_metric.run(db, CostMetricIn(**body.query.model_dump(), **body.metric.model_dump()))
        extra = {**(extra or {}), **cost_metric.files(calc)}
    r = cost_sandbox.run_on(out, body.code, extra=extra)
    token = analysis_files.store(r.files)
    return CostAnalysisOut(
        ok=r.ok, timed_out=r.timed_out, stdout=r.stdout, stderr=r.stderr, dropped=r.dropped,
        files=[CostAnalysisFile(name=analysis_files.flat_name(n), size=len(b), token=token) for n, b in r.files.items()],
        summary=saved_query.summary(body.query), sources=out.sources,
    )


@router.get("/overseas/cost-analysis/files/{token}/{name}")
def get_cost_analysis_file(token: str, name: str) -> FileResponse:
    return FileResponse(analysis_files.path_of(token, name), filename=name)
