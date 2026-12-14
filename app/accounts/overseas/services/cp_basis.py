"""증감분석 · 시뮬레이션 · 인건비 분해에서 CP 금액을 무엇으로 볼지 정한다.

CP는 분기 정산 계약이라 개발비(매출)와 인건비 줄은 올라온 월별 PL이 아니라 **계약 금액**(연 금액 ÷ 4를
3 · 6 · 9 · 12월)으로 본다 — 집계 ① 개발비 표와 같은 금액이다. 하위 계정은 계약에 나뉘어 있지 않아 PL 그대로다.
계약서가 $라 이 두 줄에는 현지→$ 환차가 없다.

비교하는 두 버전 중 한쪽이라도 그 해 계약이 없으면 **양쪽 모두 PL**로 본다. 한쪽만 계약이면 계약 금액 전부가
증감으로 잡히고, 계약과 PL을 맞대면 정산 방식 차이가 증감으로 잡힌다.
"""

from dataclasses import dataclass

from sqlalchemy.orm import Session

from app.accounts.overseas.services.aggregate import CP_PK, cp_quarter_amounts

# 계약 금액으로 바꿔 보는 줄
CONTRACT_KEYS = ("tot", "labor")

CONTRACT_NOTE = (
    "CP : 개발비(매출), 인건비 = CP 계약 분기 보정 값 (Total, Cost Sum POC ÷ 4, 3, 6, 9, 12월), 하위 계정 = PL 월별 값"
)


@dataclass(frozen=True)
class CpBasis:
    """계약 분기 금액($) — {"tot", "labor"}. contract=False면 양쪽 다 PL로 계산한다."""

    cur: dict[str, float]
    base: dict[str, float]
    contract: bool
    note: str = ""

    def applies(self, pk: str, key: str) -> bool:
        return self.contract and pk == CP_PK and key in CONTRACT_KEYS

    def usd(self, side: str, key: str, j: int) -> float:
        """그 달(j, 0=1월)의 $ 금액. 분기 말 달에만 있다. side: cur | base"""
        return (self.cur if side == "cur" else self.base)[key] if (j + 1) % 3 == 0 else 0.0


NO_CP = CpBasis({}, {}, False)


def _as_of(spec: tuple, slot_ym: int) -> int:
    """계약을 읽을 시점(YYYYMM). 경영계획은 달이 없어 보고 있는 달(slot_ym)과 계획 연도 1월 중 늦은 쪽이다 —
    내년 계획은 올해 안에 올린 내년 계약을 봐야 한다."""
    return max(slot_ym, spec[0] * 100 + 1) if spec[2] == "plan" else spec[0] * 100 + spec[1]


def cp_basis(
    db: Session, cur_spec: tuple, base_spec: tuple, cur_has: bool, base_has: bool,
    cur_slot: int, base_slot: int, cur_label: str, base_label: str,
) -> CpBasis:
    """spec은 (연, 월, 종류, …), has는 그 버전에 CP 값이 있나, slot은 경영계획일 때 빌리는 연월.
    CP 값이 없는 버전은 0이다(계약이 있어도 그 버전에 CP가 올라오지 않았다)."""
    if not cur_has and not base_has:
        return NO_CP
    amounts, missing = [], []
    for spec, has, slot, label in (
        (cur_spec, cur_has, cur_slot, cur_label), (base_spec, base_has, base_slot, base_label),
    ):
        tot, labor = cp_quarter_amounts(db, spec[0], _as_of(spec, slot)) if has else (0.0, 0.0)
        if has and not (tot or labor):
            missing.append(f"{label}({spec[0]}년)")
        amounts.append({"tot": tot, "labor": labor})
    if missing:
        return CpBasis({}, {}, False, (
            f"CP : {' · '.join(missing)}에 등록된 CP 계약이 없어, CP는 두 버전 모두 연구소가 보낸 PL 월별 값으로 비교했습니다. "
            "기준정보 › CP 계약에 그 해 계약을 올리면 계약 금액으로 바뀝니다."
        ))
    return CpBasis(amounts[0], amounts[1], True, CONTRACT_NOTE)
