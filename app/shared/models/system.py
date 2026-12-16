"""계정 데이터가 아닌 시스템 전반 공용 테이블: 공통코드, 에러 로그."""

from datetime import datetime

from sqlalchemy import (
    BigInteger,
    Boolean,
    DateTime,
    ForeignKey,
    Integer,
    SmallInteger,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db.session import Base


class CommonCodeGroup(Base):
    """공통코드 그룹 레지스트리. common_codes.group_code가 참조하는 "그룹 자체"의 목록이라,
    그룹코드 오타(예: "Version" vs "VERSION")를 DB가 바로 잡아준다."""

    __tablename__ = "common_code_groups"
    __table_args__ = {"comment": "공통코드 그룹: 공통코드 그룹 목록"}

    group_code: Mapped[str] = mapped_column(
        String(40), primary_key=True, comment="그룹 코드 (예: ACCOUNT_STATUS)"
    )
    name: Mapped[str] = mapped_column(String(100), comment="그룹명")
    description: Mapped[str | None] = mapped_column(Text, comment="설명")


class CommonCode(Base):
    """전사 공통코드. group_code(코드그룹) 안에 code(코드값)들이 속하는 구조 + 계층이 필요하면
    parent_code로 표현한다(같은 group_code 안의 다른 code를 가리킴). 19개 계정·화면이 공유한다."""

    __tablename__ = "common_codes"
    __table_args__ = (
        UniqueConstraint("group_code", "code"),
        {"comment": "공통코드: 공용 코드 목록"},
    )

    id: Mapped[int] = mapped_column(primary_key=True, comment="고유번호: 자동 증가 번호")
    group_code: Mapped[str] = mapped_column(
        String(40),
        ForeignKey("common_code_groups.group_code"),
        comment="그룹 코드 (예: ACCOUNT_STATUS)",
    )
    code: Mapped[str] = mapped_column(String(40), comment="코드")
    name: Mapped[str] = mapped_column(String(100), comment="코드명")
    parent_code: Mapped[str | None] = mapped_column(String(40), comment="상위 코드: 같은 그룹 안의 상위 코드")
    sort_order: Mapped[int] = mapped_column(SmallInteger, default=0, comment="표시 순서")
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, comment="사용 여부")
    description: Mapped[str | None] = mapped_column(Text, comment="설명")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), comment="등록 시각"
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), comment="수정 시각"
    )


class ErrorLog(Base):
    """API 서버 로그. 컬럼 이름·의미는 사내 표준 DDL(sait `error_log`)에 맞췄다 — 나중에 운영
    로그를 한 곳으로 모을 때 조회 쿼리·대시보드를 그대로 쓸 수 있어야 하기 때문이다. 테이블명만
    이 프로젝트 관례(복수형)를 따라 `error_logs`로 둔다.

    log4j 방식으로 적는다: 전역 예외 핸들러만이 아니라 `logger.warning()`/`logger.error()` 호출을
    DBLogHandler(shared/core/logging_db.py)가 가로채 저장한다. 그래서 미처리 500뿐 아니라
    **의도적으로 거절한 4xx도 남는다** — 500만 적으면 저장이 400으로 조용히 거부돼도
    로그에 아무 흔적도 남지 않는다."""

    __tablename__ = "error_logs"
    __table_args__ = {
        "comment": "서버 오류 로그: API 서버 경고·오류 기록"
    }

    log_id: Mapped[int] = mapped_column(BigInteger, primary_key=True, comment="고유번호: 자동 증가 번호")

    # --- 추적 정보: SSO 전까지 user_id·session_id는 비어 있다(컬럼만 미리 맞춰 둔다) ---
    trace_id: Mapped[str | None] = mapped_column(String(50), comment="요청 추적 번호: 요청별 생성 번호")
    user_id: Mapped[str | None] = mapped_column(
        String(50), comment="사용자 사번: 로그인 연동 전에는 빈칸"
    )
    session_id: Mapped[str | None] = mapped_column(String(100), comment="세션 번호: 로그인 연동 전에는 빈칸")

    # --- 시각 ---
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), comment="발생 시각")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), comment="등록 시각"
    )

    # --- 요청 ---
    client_ip: Mapped[str | None] = mapped_column(String(45), comment="접속 IP")
    user_agent: Mapped[str | None] = mapped_column(String(500), comment="브라우저 정보")
    api_url: Mapped[str | None] = mapped_column(String(500), comment="요청 주소")
    http_method: Mapped[str | None] = mapped_column(String(10), comment="요청 방식: GET, POST 등")
    params: Mapped[str | None] = mapped_column(
        Text, comment="요청 값: 오류 재현용 요청 값"
    )

    # --- 결과 ---
    log_level: Mapped[str] = mapped_column(String(20), comment="로그 등급: WARNING = 경고, ERROR = 오류, CRITICAL = 심각")
    http_status: Mapped[int | None] = mapped_column(Integer, comment="응답 코드 (예: 500)")
    error_code: Mapped[str | None] = mapped_column(
        String(50), comment="오류 종류: 프로그램 예외 이름"
    )
    error_message: Mapped[str | None] = mapped_column(String(1000), comment="오류 내용: 1,000자까지")
    stack_trace: Mapped[str | None] = mapped_column(Text, comment="오류 위치: 오류 발생 코드 위치(스택트레이스)")
    server_name: Mapped[str | None] = mapped_column(String(100), comment="서버 이름")
    response_time: Mapped[int | None] = mapped_column(Integer, comment="응답 시간(ms)")

    # --- 운영 ---
    process_status: Mapped[str | None] = mapped_column(
        String(20), server_default=text("'UNPROCESSED'"), comment="처리 상태: UNPROCESSED = 미처리"
    )
    handler: Mapped[str | None] = mapped_column(String(50), comment="기록한 위치: 로거 이름")
