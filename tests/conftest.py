import pytest
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.db.session import engine


@pytest.fixture
def db():
    """실제 로컬 DB에 붙여서 테스트하고, 끝나면 롤백해서 변경사항을 남기지 않는다.
    DB에 연결할 수 없으면(로컬 Postgres가 안 떠 있으면) 테스트를 스킵한다.

    세션을 그냥 만들어 쓰면 안 된다 — 엔드포인트 함수는 대부분 내부에서 db.commit()을 하는데,
    그게 진짜 COMMIT이면 테스트가 끝나고 롤백해도 이미 늦어서 개발용 DB에 테스트 데이터가 그대로
    남는다. 그래서 바깥 트랜잭션을 직접 열고
    세션을 거기에 SAVEPOINT로 붙인다 — 이러면 엔드포인트의 commit()은 SAVEPOINT 해제로만 끝나고,
    마지막에 바깥 트랜잭션을 롤백하면 테스트가 만든 모든 변경이 사라진다.
    """
    try:
        connection = engine.connect()
    except Exception as e:
        pytest.skip(f"DB에 연결할 수 없어 스킵합니다: {e}")

    # SELECT 1을 먼저 쏘면 커넥션이 알아서 트랜잭션을 열어버려서(autobegin) 아래 begin()이 실패한다 —
    # 그래서 바깥 트랜잭션을 먼저 열고 그 안에서 연결을 확인한다.
    transaction = connection.begin()
    try:
        connection.execute(text("SELECT 1"))
    except Exception as e:
        transaction.rollback()
        connection.close()
        pytest.skip(f"DB에 연결할 수 없어 스킵합니다: {e}")

    session = Session(bind=connection, join_transaction_mode="create_savepoint")
    try:
        yield session
    finally:
        session.close()
        transaction.rollback()
        connection.close()


@pytest.fixture
def editing_month(monkeypatch):
    """기준정보 저장을 "그때의 편성 기준월이 이 달이었다"로 흉내 낸다 — editing_month(202609) 뒤의 저장은
    202609에 들어간다.

    기준정보는 지금 편성 기준월에만 저장된다(services/labs.edit_month — 몇 월부터인지는 받지 않는다). 월별
    이력이 맞게 쌓이고 읽히는지 보려면 여러 달에 걸쳐 저장해야 하는데, 실제로는 그 달마다 편성 기준월이
    바뀌어 있었을 것이다 — 그 상황을 이 픽스처가 만든다. 부르기 전까지는 실제 편성 기준월이다."""
    from app.accounts.overseas.endpoints import collect, lab_hr_metrics
    from app.accounts.overseas.services import cp_sheet, labs, row_merge

    box: dict[str, int | None] = {"ym": None}
    real = labs.current_basis_yyyymm

    def fake(db):
        return box["ym"] if box["ym"] is not None else real(db)

    # edit_month · 기준정보 화면의 "수정 가능한 달" 판정이 모두 이 함수를 거친다(이름으로 가져다 쓴 모듈도 같이).
    for mod in (labs, collect, lab_hr_metrics, cp_sheet, row_merge):
        monkeypatch.setattr(mod, "current_basis_yyyymm", fake)

    def set_month(ym: int) -> None:
        box["ym"] = ym

    return set_month


@pytest.fixture(autouse=True)
def _category_tree_isolation():
    """계정 계층 트리는 프로세스 전역 캐시다(cost_groups). 테스트가 롤백되는 세션으로 계정을 저장하면 그 트리가
    다음 테스트까지 남으므로, 테스트마다 기본 트리 · 달별 캐시 · 보는 달 · 분기 평균 계정을 원래대로 돌린다."""
    from app.accounts.overseas import cost_groups

    base, defs, avg = cost_groups._BASE, cost_groups.COST_GROUP_DEFS, set(cost_groups.PERIOD_AVG)
    token = cost_groups._ACTIVE_MONTH.set(None)
    cost_groups.invalidate()
    yield
    cost_groups._BASE, cost_groups.COST_GROUP_DEFS = base, defs
    cost_groups.PERIOD_AVG = avg
    cost_groups.invalidate()
    cost_groups._ACTIVE_MONTH.reset(token)
