from datetime import datetime

from sqlalchemy import (
    DateTime,
    String,
    Text,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db.session import Base


class Account(Base):
    """19개 비용계정 레지스트리 — "우리가 편성·결산하는 단위"의 주인이다.

    ERP 비용계정 마스터(mst_cost_elements)와 테이블을 가른 이유: 입자가 다르다. 감가상각비 1계정에
    ERP 코드가 9개 붙고(같은 코드가 두 줄 있기도 하다), 그쪽은 연 단위로 통째로 교체되는데 이쪽의
    status·owner는 연도와 무관하게 이어져야 한다. 둘을 잇는 건 mst_cost_elements.account_key
    한 컬럼이고, 이 테이블의 key는 FK 10여 곳의 앵커라 연도가 키에 들어오면 안 된다."""

    __tablename__ = "accounts"
    __table_args__ = {
        "comment": "19개 비용계정 레지스트리. 전용 화면이 없는 계정은 이 테이블의 상태·메모만으로 "
        "'준비 중' 스텁을 보여준다."
    }

    id: Mapped[int] = mapped_column(primary_key=True)
    key: Mapped[str] = mapped_column(
        # unique=True만 둔다 — Postgres는 유니크 제약에 인덱스를 딸려 만들므로 index=True는 중복이고,
        # 둘을 같이 주면 SQLAlchemy가 제약 대신 유니크 "인덱스"를 선언해 DB(제약)와 어긋난다
        # (alembic이 매번 제약을 지우고 인덱스를 만드는 diff를 냈다).
        String(32), unique=True, comment="계정 코드 (overseas, dep, outsource 등). 프론트 라우팅에 쓰임"
    )
    name: Mapped[str] = mapped_column(String(100), comment="계정명 (한글)")
    close_scope_kind: Mapped[str] = mapped_column(
        String(10), default="",
        comment="실적결산 2단계 매핑 단위: ctr(계약·과제별) | dept(부서별) | lab(연구소별). "
        "빈 문자열이면 전표매핑을 하지 않는 계정",
    )
    close_mapping_form: Mapped[str] = mapped_column(
        String(60), default="",
        comment='매핑 양식 표시 이름("연구소별 (과제코드 → 연구소)"). 1단계 계정별 요약 표의 한 열',
    )
    status: Mapped[str] = mapped_column(
        String(20),
        default="drafting",
        comment="편성 진행 상태. common_codes(group_code='ACCOUNT_STATUS')의 code 값 "
        "(drafting|drafted|not_submitted|submitted|reviewed|rejected)",
    )
    owner: Mapped[str] = mapped_column(
        String(60),
        default="",
        comment="편성 주체(담당 조직·담당자). 전체 현황판에서 '누가 편성하는 계정인가'를 보여주는 값이라 "
        "브라우저에 두면 사람마다 다르게 보인다. 빈 문자열이면 아직 안 정해진 것",
    )
    memo: Mapped[str | None] = mapped_column(Text, comment="비고 메모")
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), comment="status · memo 마지막 수정 시각"
    )

