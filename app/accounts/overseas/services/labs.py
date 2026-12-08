"""해외연구소 기준정보(연구소 목록·시점 이력) 조회.

연구소 목록과 "그 버전 시점의 통화"는 네 화면이 똑같이 읽어야 하는 공용 기준정보다.

ACCOUNT_KEY도 같이 둔다 — cost_entries 같은 공용 테이블의 계정 구분 값이고, 네 엔드포인트가
전부 쓰는 상수다.
"""

import re
from dataclasses import dataclass
from datetime import datetime, timezone

from fastapi import HTTPException
from sqlalchemy import delete, func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from app.accounts.overseas import cost_groups
from app.accounts.overseas.models import REF_EPOCH, OverseasLab, OverseasLabRevision
from app.shared.core.enums import CodeGroup
from app.shared.models.account import Account
from app.shared.models.common import CostEntry
from app.shared.models.system import CommonCode

# cost_entries 등 공용 테이블은 account_key로 계정을 구분한다. 이 계정은 해외연구소 고정.
ACCOUNT_KEY = "overseas"

# 집계 화면의 파생 행이 쓰는 "전체 연구소 합산" 범위. cost_entries.scope_code 주석에 이미 적혀 있는
# 관례("없는 계정은 상수 ALL")를 그대로 쓴다 — 연구소 하나가 아니라 전체를 가리키는 행이라는 뜻이다.
# 비율 파생 행(인당인건비 등)은 연구소별로 계산해서 더하면 뜻이 없어지므로, 집계에서는 재료를 전체
# 합산한 뒤 계산해야 해서 이 범위가 필요하다.
ALL_SCOPE = "ALL"


def overseas_account(db: Session) -> Account:
    acct = db.scalar(select(Account).where(Account.key == ACCOUNT_KEY))
    if not acct:
        raise HTTPException(status_code=500, detail="overseas 계정이 시드되지 않았습니다 (app.db.seed 먼저 실행하세요).")
    return acct


def all_labs(db: Session) -> list[OverseasLab]:
    """연구소·파트 식별 행(pk · lab_code · part_code) 전부 — 지금은 삭제된 연구소도 들어 있다.
    "그 pk가 실재하나" · "그 연구소의 파트가 무엇인가"처럼 달과 무관한 질문에만 쓴다. 이름 · 통화 ·
    사용 여부 · 삭제 여부처럼 달마다 다른 값은 lab_views(db, 그 달)로 읽는다."""
    return list(db.scalars(select(OverseasLab).order_by(OverseasLab.id)))


# ---------- 연구소 기준정보를 "그 버전 시점"으로 읽기 ----------
# 공통 RULE: 기준정보 변경은 변경한 달(편성 기준월)부터 적용하고 지난 달은 영향받지 않는다.
# 연구소 속성은 overseas_lab_revisions에만 있다 — 어떤 달이든 "그 달 이하 가장 최근 행"으로 읽는다.
# 통화를 USD→ILS로 바꿔도 이미 마감한 달의 환차 분해는 그 달 통화 그대로다.



def to_yyyymm(value: int | str | None) -> int | None:
    """조회 시점을 YYYYMM 정수로. 202611 · "202611"을 받는다(0 = 처음부터)."""
    if value is None or value == "":
        return None
    if isinstance(value, int):
        return value
    text_value = str(value).strip()
    if re.fullmatch(r"\d{1,6}", text_value):
        return int(text_value)
    raise HTTPException(400, f"조회 연월은 YYYYMM(예: 202611)이어야 한다: {value!r}")


def ym_label(yyyymm: int) -> str:
    """사람이 읽는 연월 — 0은 "처음부터"."""
    return "처음부터" if yyyymm == REF_EPOCH else f"{yyyymm // 100}.{yyyymm % 100:02d}"


@dataclass(frozen=True)
class LabView:
    """as_of 시점으로 읽은 연구소·파트 하나(식별 정보 + 그 달 속성)."""

    pk: str
    lab_code: str
    part_code: str | None
    lab_name: str  # 연구소명("SARC+ACL")
    part_name: str | None  # 파트명("CPU"). 파트가 없는 연구소는 None
    sort_order: int
    currency: str
    is_active: bool
    memo: str = ""
    is_deleted: bool = False

    @property
    def name(self) -> str:
        """화면 · 보고서에 쓰는 이름 — 파트가 있으면 "SARC+ACL · CPU", 없으면 연구소명."""
        return f"{self.lab_name} · {self.part_name}" if self.part_name else self.lab_name


def lab_views(db: Session, as_of: int | str, include_deleted: bool = False) -> list[LabView]:
    """as_of(YYYYMM) 시점의 연구소 목록 — 표시 순서(sort_order, pk)대로.

    그 시점 값 = yyyymm이 as_of 이하인 이력 중 가장 최근 행. 그런 행이 없는 연구소는 그 달에 없던
    연구소라 빠진다. 그 시점에 삭제된 연구소도 빠진다(include_deleted면 넣는다 — 저장할 때 지운 연구소를
    되살리는 경로만 쓴다). 달은 늘 받는다: "지금 값"이라는 것이 따로 없고, 지금 편성 기준월도 한 달이다."""
    ym = to_yyyymm(as_of)
    if ym is None:
        raise HTTPException(400, "연구소 기준정보는 조회 연월(as_of, YYYYMM)을 줘야 한다.")
    at: dict[str, OverseasLabRevision] = {}
    for rev in db.scalars(
        select(OverseasLabRevision)
        .where(OverseasLabRevision.yyyymm <= ym)
        .order_by(OverseasLabRevision.lab_pk, OverseasLabRevision.yyyymm)
    ):
        at[rev.lab_pk] = rev  # 정렬돼 있으므로 마지막으로 덮어쓴 것이 가장 최근 이력

    out: list[LabView] = []
    for lab in all_labs(db):
        rev = at.get(lab.pk)
        if rev is None or (rev.is_deleted and not include_deleted):
            continue
        out.append(
            LabView(
                pk=lab.pk, lab_code=lab.lab_code, part_code=lab.part_code,
                lab_name=rev.lab_name, part_name=rev.name if lab.part_code else None, sort_order=rev.sort_order, currency=rev.currency,
                is_active=rev.is_active, memo=rev.memo or "", is_deleted=rev.is_deleted,
            )
        )
    out.sort(key=lambda v: (v.sort_order, v.pk))
    return out


def current_labs(db: Session, include_deleted: bool = False) -> list[LabView]:
    """지금 편성 기준월의 연구소 목록 — 저장 · 검증처럼 "지금 고치는 달"이 기준인 서버 내부 경로용."""
    return lab_views(db, edit_month(db), include_deleted=include_deleted)


def is_summable(lab: LabView) -> bool:
    """합산에 넣는 연구소인가. 합계 시트(part_code="TOTAL")는 다른 행을 더해 만든 값이라 뺀다 —
    넣으면 SARC가 CPU+GPU+TOTAL로 두 번 세어져 금액이 정확히 두 배가 된다
    (tests/overseas/test_total_slot.py). 집계표(versions.active_labs)와 파생 행의 재료
    (extra_rows.months_by_category)가 같은 판정을 써야 두 숫자가 어긋나지 않는다."""
    return bool(lab.is_active) and (lab.part_code or "").upper() != "TOTAL"


def summable_pks(db: Session, as_of: int) -> list[str]:
    """그 시점에 합산에 넣을 연구소 pk 목록(is_summable 기준)."""
    return sorted(lab.pk for lab in lab_views(db, as_of) if is_summable(lab))


# ---------- 기준정보 변경(연구소 편집 화면·단건 API)이 쓰는 헬퍼 ----------
def current_basis_yyyymm(db: Session) -> int:
    """지금 편성 중인 기준연월 YYYYMM — 기준정보를 업로드 · 수정할 수 있는 유일한 달. 속보 값이 하나도
    없으면 오늘이 속한 달이다."""
    latest = db.scalar(
        select(func.max(CostEntry.yyyymm)).where(CostEntry.account_key == ACCOUNT_KEY, CostEntry.version_type == "forecast")
    )
    if latest:
        return latest
    now = datetime.now(timezone.utc)
    return now.year * 100 + now.month


def edit_month(db: Session) -> int:
    """기준정보를 저장할 달 = 지금 편성 기준월. 몇 월부터 적용할지는 받지 않는다 — 바꾼 그 달부터다.

    같은 달에 여러 번 저장하면 그 달 값을 덮는다(월 단위 최종값). 지난 달은 조회 전용이다 — 지난 달을
    고치면 이미 마감 · 보고한 달의 숫자가 소급해서 바뀌는데, 그건 숫자가 틀리는 게 아니라 과거 보고서가
    달라지는 형태라 아무도 못 알아챈다."""
    return current_basis_yyyymm(db)


# 이력 한 줄의 칸 — name은 파트명(파트가 없으면 연구소명과 같다)이다.
LAB_ATTRS = ("lab_name", "name", "currency", "is_active", "sort_order", "memo", "is_deleted")


def lab_attrs(view: LabView) -> dict:
    """이력 한 줄에 담는 속성 묶음."""
    out = {k: getattr(view, k) for k in LAB_ATTRS if k != "name"}
    out["name"] = view.part_name or view.lab_name
    return out


def save_lab_revision(db: Session, lab_pk: str, values: dict, yyyymm: int) -> None:
    """연구소·파트 하나의 속성을 그 달(yyyymm) 값으로 저장한다.

    같은 달 행이 있으면 덮는다(월 단위 최종값). 저장할 값이 그 전 달까지의 값과 같으면 그 달 행을
    두지 않는다(있으면 지운다) — 같은 달에 바꿨다가 되돌린 경우 "바뀐 적 없음"으로 남는다."""
    before = db.scalars(
        select(OverseasLabRevision)
        .where(OverseasLabRevision.lab_pk == lab_pk, OverseasLabRevision.yyyymm < yyyymm)
        .order_by(OverseasLabRevision.yyyymm.desc())
        .limit(1)
    ).first()
    if before is not None and {k: getattr(before, k) for k in LAB_ATTRS} == values:
        db.execute(
            delete(OverseasLabRevision).where(OverseasLabRevision.lab_pk == lab_pk, OverseasLabRevision.yyyymm == yyyymm)
        )
        return
    stmt = pg_insert(OverseasLabRevision).values(lab_pk=lab_pk, yyyymm=yyyymm, **values)
    db.execute(
        stmt.on_conflict_do_update(
            index_elements=["lab_pk", "yyyymm"],
            set_={k: stmt.excluded[k] for k in values},
        )
    )


def check_category(db: Session, category_key: str) -> str:
    """category_code가 고정 항목(common_codes group=OVERSEAS_CATEGORY) 이거나, 이미 등록된 커스텀
    행(cost_entries.label이 채워진 행)이어야 한다 — 둘 다 아니면 오타·존재하지 않는 코드로 보고 막는다.
    고정 항목 중에서도 "그룹"(A·hr·labor·asset·direct·gen·mgr·itx처럼 그 달 계층에서 하위가 있는
    집계 전용 행)은 직접 금액을 못 넣는다 — 하위 항목들의 합계로만 존재해야
    하는 행에 실제 비용을 꽂으면 집계가 깨진다."""
    is_fixed = db.scalar(
        select(CommonCode.id).where(CommonCode.group_code == CodeGroup.OVERSEAS_CATEGORY.value, CommonCode.code == category_key)
    )
    is_registered_custom = db.scalar(
        select(CostEntry.id).where(
            CostEntry.account_key == ACCOUNT_KEY, CostEntry.category_code == category_key, CostEntry.label.is_not(None)
        )
    )
    if not is_fixed and not is_registered_custom:
        raise HTTPException(status_code=400, detail=f"알 수 없는 비용항목 코드: {category_key}")
    # 소계인지는 보는 달의 계층으로 판단한다 — 계층은 달마다 다를 수 있다(cost_groups).
    if category_key in cost_groups.GROUP_CALC:
        raise HTTPException(status_code=400, detail=f"'{category_key}'는 하위 항목의 합계로만 쓰이는 그룹이라 직접 금액을 넣을 수 없습니다.")
    return category_key
