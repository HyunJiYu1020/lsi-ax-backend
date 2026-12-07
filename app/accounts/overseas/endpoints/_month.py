"""해외연구소 요청마다 "보는 달"의 계정 계층을 고른다.

계정 계층(상위 계정 · 순서)은 달마다 다를 수 있다(cost_groups). 요청이 가리키는 편성 기준월을 찾아
cost_groups.use_month로 정해 두면, 그 요청 안에서 GROUP_CALC · VARIANCE_ROWS 등이 그 달 계층을 쓴다.

달은 쿼리의 yyyymm → as_of → JSON 본문의 yyyymm 순으로 찾는다. 없으면 기본 트리(지금 편성 중인 달)다.
async 의존성이라 여기서 정한 값이 sync 엔드포인트(스레드풀, 컨텍스트 복사)까지 그대로 간다.
"""

from fastapi import Request

from app.accounts.overseas import cost_groups


def _as_month(v: object) -> int | None:
    try:
        n = int(str(v))
    except (TypeError, ValueError):
        return None
    return n if 200001 <= n <= 299912 and 1 <= n % 100 <= 12 else None


async def overseas_month(request: Request) -> None:
    q = request.query_params
    ym = _as_month(q.get("yyyymm")) or _as_month(q.get("as_of"))
    if ym is None and request.method in ("POST", "PUT", "PATCH") and "json" in request.headers.get("content-type", ""):
        try:
            body = await request.json()
        except Exception:  # noqa: BLE001 — 본문이 깨졌으면 엔드포인트가 422로 알린다
            body = None
        if isinstance(body, dict):
            ym = _as_month(body.get("yyyymm"))
    cost_groups.use_month(ym)
