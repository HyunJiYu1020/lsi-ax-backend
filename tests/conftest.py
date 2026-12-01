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
def saves_at_requested_month(monkeypatch):
    """기준정보 저장을 "요청한 달이 그때의 편성 기준월이었다"로 흉내 낸다.

    기준정보는 지금 편성 기준월에만 저장된다(services/labs.edit_month). 월별 이력이 맞게 쌓이고 읽히는지
    보려면 여러 달에 걸쳐 저장해야 하는데, 실제로는 그 달마다 편성 기준월이 바뀌어 있었을 것이다 —
    그 상황을 이 픽스처가 만든다. 잠금 규칙 자체는 test_ref_history.py가 픽스처 없이 본다."""
    from app.accounts.overseas.endpoints import collect
    from app.accounts.overseas.services import labs

    real = labs.edit_month

    def at_requested(db, requested=None):
        ym = labs.to_yyyymm(requested)
        return ym if ym is not None else real(db)

    monkeypatch.setattr(labs, "edit_month", at_requested)
    monkeypatch.setattr(collect, "edit_month", at_requested)
