"""해외연구소 비용 계정의 한글명과 집계 그룹 정의 — API·MCP 서버·챗봇이 함께 쓰는 단일 원본.

**원본은 DB다.** 이름 · 영문명 · 사용 여부는 common_codes(group_code='OVERSEAS_CATEGORY')에, 계층(상위 계정)과
순서는 overseas_category_revisions에 **달마다** 있다. 아래 하드코딩 값은 DB를 읽기 전까지(그리고 DB를 못 읽을
때) 쓰는 초기값일 뿐이다.

계층은 달마다 다를 수 있다 — 출장비를 26.11부터 자산성경비 밑으로 옮기면, 26.10 화면 · 소계는 인원성경비 밑
그대로이고 26.11부터 자산성경비에 더해진다. 그래서 계정 정의는 "달 하나의 트리"(CategoryTree)로 만들고,
요청이 어느 달을 보고 있는지(use_month)에 따라 그 달 트리를 쓴다.

다른 모듈은 지금처럼 `from cost_groups import GROUP_CALC`로 이름을 들고 쓴다. 그 이름들은 값이 아니라
**지금 요청의 달 트리를 비추는 창**(_MapView · _SeqView · _SetView)이라, 이름을 들고 있어도 달이 바뀌면
그 달 값을 본다. 보는 달이 정해지지 않은 곳(기동 직후 · 스크립트 · 테스트)은 지금 편성 중인 달의 트리를 쓴다.

frontend-html/shared/core.js의 OV_EL도 같은 달의 계층을 서버(GET /overseas/categories?as_of=)에서 받아 맞춘다.
"""

import logging
import threading
from collections.abc import Iterable, MutableMapping, MutableSequence, MutableSet
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from typing import Any, Callable, Iterator

# 아래 _INIT_* 는 DB를 읽기 전(또는 못 읽을 때) 쓰는 초기값이다. 다른 모듈이 쓰는 이름(CATEGORY_LABELS ·
# GROUP_CALC · VARIANCE_ROWS · AGGREGATE_ROWS)은 이 파일 아래쪽에서 "지금 달 트리의 창"으로 만든다.

# 계정 코드를 사람이 읽는 한글명으로 바꿀 때 쓴다 — 챗봇이 쓰기 승인 전에 보여주는 설명 문장이나
# 파생 행의 근거("인건비 ÷ 인력")에 'labor' 같은 내부 코드를 그대로 노출하지 않기 위함.
_INIT_LABELS: dict[str, str] = {
    "hc": "인력", "sal": "급여", "bonus": "상여", "welf": "복리후생", "edu": "교육훈련비",
    "travel": "출장비", "dep": "감가상각비", "amort": "무형자산상각", "rent": "임차료",
    "repair": "수선비", "ins": "보험료", "supp": "개발소모품비", "test": "인증테스트비",
    "ord": "경상연구비", "comm": "지급수수료", "it": "전산비", "cons": "일반소모품",
    "util": "수도광열비", "car": "차량유지비", "tel": "통신비", "pub": "도서인쇄비", "oth": "잡비",
    "conv": "회의비", "event": "행사비", "social": "교제비", "misc": "기타경비", "tax": "조세공과",
    "nonop": "영업외수지", "hr": "인원성경비", "asset": "자산성경비", "direct": "직접개발비",
    "gen": "일반운영비", "mgr": "통제성경비", "itx": "IT 관련 비용", "eda": "EDA Tool",
    "emu": "Emulator", "swl": "SW/License구매", "svr": "SVR/Storage임대", "itoth": "IT 기타",
    "outx": "외주용역비", "outs": "외주용역(업체 목록)", "A": "개발비", "tot": "개발비(매출)", "labor": "인건비", "B": "MARK UP",
    # 계정이 아니라 "MARK UP ÷ 개발비(매출)" 비율 행이라 이름이 기호다(프런트 OV_EL과 같게).
    "pct": "(%)",
}

# 업로드 파일은 영문 양식으로 온다 — 행 이름을 맞출 때(app/shared/core/row_match.py) 한글명만으로는
# `Travel Exp` 같은 파일 표기를 알아볼 수 없어서 영문명도 같이 둔다. core.js OV_EL의 en 필드와
# 1:1로 맞출 것(계정이 늘어나면 양쪽을 같이 고친다).
_INIT_LABELS_EN: dict[str, str] = {
    "hc": "Headcount", "tot": "Development Expense Total (A+B)", "A": "Development Expense (A)",
    "hr": "HR related", "labor": "Labor Cost", "sal": "Salaries & Wages", "bonus": "Bonus (MBO etc)",
    "welf": "Welfare, Health Insurance", "edu": "Education & Trainning Exp", "travel": "Travel Exp",
    "asset": "Asset related Exp", "dep": "Depreciation Exp", "amort": "Amortization Exp",
    "rent": "Rent Exp", "repair": "Repair & Maintenance Exp", "ins": "Insurance Exp",
    "direct": "Direct R&D Exp", "supp": "Product Supplies Exp", "test": "Test Exp",
    "ord": "Ordinary R&D Exp", "gen": "General Operation Exp", "comm": "Commision & Service Exp",
    "it": "IT Expense", "cons": "Consumable Supplies Expense", "util": "Light&Fuel Exp",
    "car": "Car R&M Exp", "tel": "Telecom Exp", "pub": "Publishing Exp", "oth": "others",
    "mgr": "Managerial Exp", "conv": "Convention Exp", "event": "Event Exp", "social": "Social Exp",
    "misc": "Misc.", "tax": "Taxes and Duties", "nonop": "Non-operational", "B": "Margin (B)",
    "itx": "IT Expenses", "eda": "EDA Tool", "emu": "Emulator", "swl": "SW/License Purchase",
    "svr": "Rent for SVR/Storage", "itoth": "Other IT Expenses",
    "outx": "Outsourcing Expense(Only for R&D)", "outs": "Outsourcing Expense - Vendor List", "pct": "(%)",
}

# 그리드의 "구분"에 보이는 집계 행(개발비(A) 등)은 그 자체로 저장된 값이 아니라 리프 여러 개를
# 더한 값이다. 이 정의로 리프까지 재귀 전개해서 계산한다 — LLM이 직접 더하다 리프를 빠뜨리는
# 사고를 원천 차단하기 위함.
# "tot"의 "B"(MARK UP)는 하위 리프가 없는 자체 입력값이라 그대로 둔다.
_INIT_GROUP_CALC: dict[str, tuple[str, ...]] = {
    "tot": ("A", "B"),
    "A": ("hr", "asset", "direct", "gen", "mgr", "misc", "tax", "nonop"),
    "hr": ("labor", "edu", "travel"),
    "labor": ("sal", "bonus", "welf"),
    "asset": ("dep", "amort", "rent", "repair", "ins"),
    "direct": ("supp", "test", "ord"),
    "gen": ("comm", "it", "cons", "util", "car", "tel", "pub", "oth"),
    "mgr": ("conv", "event", "social"),
    "itx": ("eda", "emu", "swl", "svr", "itoth"),
    "outx": ("outs",),
}

# GROUP_CALC를 사람(LLM)이 읽을 설명으로 풀어쓴 것 — 실제 계산은 위 구조화된 dict로 한다.
COST_GROUP_DEFS = (
    'tot(개발비(매출)) = A + B · A(개발비, Development Expense) = hr + asset + direct + gen + mgr + '
    "misc + tax + nonop (hc·B 제외, 리프 거의 전체의 합) · hr(인원성경비) = sal + bonus + welf + edu + "
    "travel · labor(인건비, hr의 하위) = sal + bonus + welf · asset(자산성경비) = dep + amort + rent + "
    "repair + ins · direct(직접개발비) = supp + test + ord · gen(일반운영비) = comm + it + cons + util + "
    "car + tel + pub + oth · mgr(통제성경비) = conv + event + social · misc(기타경비)/tax(조세공과)/"
    "nonop(영업외수지)은 하위 없이 그 자체가 리프다"
)


def resolve_leaves(group_key: str) -> list[str]:
    """집계 그룹 키를 실제로 저장된 리프 계정 키 목록으로 재귀 전개한다.
    그룹이 아니면(리프거나 커스텀 행 키면) 그 키 하나만 담아 돌려준다."""
    if group_key not in GROUP_CALC:
        return [group_key]
    leaves: list[str] = []
    for sub in GROUP_CALC[group_key]:
        leaves.extend(resolve_leaves(sub))
    return leaves


def category_label(key: str) -> str:
    """계정 코드의 한글명. 등록되지 않은 키(사용자가 추가한 행 등)는 코드를 그대로 돌려준다."""
    return CATEGORY_LABELS.get(key, key)


# 증감분석 표의 행 순서·들여쓰기·단위. 화면(frontend/src/data/overseasConstants.js의 OV_EL)과 1:1로
# 맞춰야 한다 — 서버가 내려주는 증감분석 표(/overseas/variance)와 화면 표의 행 순서가 다르면,
# 챗봇이 "위에서 세 번째 줄"처럼 위치로 말할 때 어긋나고 엑셀 다운로드와도 대조가 안 된다.
# unit: krw(원화 금액) | hc(명, 월평균) | pct(%, B÷A)
_INIT_VARIANCE_ROWS: list[tuple[str, int, str]] = [
    ("hc", 0, "hc"),
    ("tot", 0, "krw"),
    ("A", 0, "krw"),
    ("hr", 1, "krw"),
    ("labor", 2, "krw"),
    ("sal", 3, "krw"),
    ("bonus", 3, "krw"),
    ("welf", 3, "krw"),
    ("edu", 2, "krw"),
    ("travel", 2, "krw"),
    ("asset", 1, "krw"),
    ("dep", 2, "krw"),
    ("amort", 2, "krw"),
    ("rent", 2, "krw"),
    ("repair", 2, "krw"),
    ("ins", 2, "krw"),
    ("direct", 1, "krw"),
    ("supp", 2, "krw"),
    ("test", 2, "krw"),
    ("ord", 2, "krw"),
    ("gen", 1, "krw"),
    ("comm", 2, "krw"),
    ("it", 2, "krw"),
    ("cons", 2, "krw"),
    ("util", 2, "krw"),
    ("car", 2, "krw"),
    ("tel", 2, "krw"),
    ("pub", 2, "krw"),
    ("oth", 2, "krw"),
    ("mgr", 1, "krw"),
    ("conv", 2, "krw"),
    ("event", 2, "krw"),
    ("social", 2, "krw"),
    ("misc", 1, "krw"),
    ("tax", 1, "krw"),
    ("nonop", 1, "krw"),
    ("B", 0, "krw"),
    ("pct", 0, "pct"),
]


# 집계 화면 ① 전체 계정 표의 행 구성 — (key, 들여쓰기, 단위, 참고행인지).
# VARIANCE_ROWS(증감분석 표)와 달리 "참고 행"(memo)을 포함한다 — IT 관련 비용 분해와 외주용역비는
# 개발비 합계에 들어가지 않고 따로 보여주는 값이다(그래서 resolve_leaves("tot")에도 없다).
# 라벨은 CATEGORY_LABELS / CATEGORY_LABELS_EN에서 가져온다 — 이름을 두 번 적지 않기 위함이다.
_INIT_AGGREGATE_ROWS: list[tuple[str, int, str, bool]] = [
    (key, level, unit, False) for key, level, unit in _INIT_VARIANCE_ROWS
] + [
    # 참고 행 — 합계와 무관하다(이미 다른 분류에 잡힌 금액을 다른 각도로 묶어 보여주는 줄이라,
    # 총계에 또 더하면 같은 돈을 두 번 세게 된다). 여기에 붙인 추가 행도 이 줄 합계까지만 잡힌다 —
    # 추가 행은 자기가 붙은 자리의 합계에 더해진다(services/aggregate.py의 extra_keys).
    # itx는 아래 5개의 합(GROUP_CALC에 정의돼 있다).
    ("itx", 0, "krw", True),
    ("eda", 1, "krw", True),
    ("emu", 1, "krw", True),
    ("swl", 1, "krw", True),
    ("svr", 1, "krw", True),
    ("itoth", 1, "krw", True),
    ("outx", 0, "krw", True),
    ("outs", 1, "krw", True),
]


# ---------- 달 하나의 계정 트리 ----------
#
# common_codes에 **코드가 없는** 화면 전용 행. tot·B·pct는 저장되는 계정이 아니라 화면·서버가
# 계산해서 만드는 줄이라(A+B 합계, MARK UP, 그 비율) parent_code로 계층을 표현할 대상이 없어
# 공통코드에 둘 수 없다(seed.py의 같은 설명 참고). 자리만 여기서 정해 끼워 넣는다.
# (key, 단위, 어느 코드 뒤에 끼울지 — None이면 맨 끝)
_SCREEN_ONLY_ROWS: tuple[tuple[str, str, str | None], ...] = (
    ("tot", "krw", "hc"),   # 인력 다음 줄
    ("B", "krw", None),
    ("pct", "pct", None),
)
_SCREEN_ONLY_LABELS = {"tot": ("개발비(매출)", "Development Expense Total (A+B)"),
                       "B": ("MARK UP", "Margin (B)"), "pct": ("(%)", "(%)")}


@dataclass
class CategoryTree:
    """한 달의 계정 정의 전부. 이름은 모든 달이 같고, 계층(parent)과 순서(order)가 달마다 다를 수 있다.
    derived는 다른 모듈이 이 트리에서 뽑아 두는 파생값(aggregate.py의 TOT_TREE 등) — on_reload 훅이 채운다."""

    labels: dict[str, str]
    labels_en: dict[str, str]
    group_calc: dict[str, tuple[str, ...]]
    variance_rows: list[tuple[str, int, str]]
    aggregate_rows: list[tuple[str, int, str, bool]]
    parent: dict[str, str | None] = field(default_factory=dict)
    derived: dict[str, Any] = field(default_factory=dict)


#: 다른 모듈이 등록해 두는 콜백 — 트리를 새로 만들 때마다 그 트리를 지금 트리로 두고 부른다(aggregate.py의
#: _rebuild_trees가 TOT_TREE 등을 채운다). 여기 모아 두는 이유: cost_groups가 그 모듈들을 import하면 순환 참조가 된다.
_RELOAD_HOOKS: list[Callable[[], None]] = []

#: 보는 달이 정해지지 않았을 때 쓰는 트리 — 지금 편성 중인 달(reload_from_db) 또는 하드코딩 초기값.
_BASE = CategoryTree(
    labels=dict(_INIT_LABELS), labels_en=dict(_INIT_LABELS_EN), group_calc=dict(_INIT_GROUP_CALC),
    variance_rows=list(_INIT_VARIANCE_ROWS), aggregate_rows=list(_INIT_AGGREGATE_ROWS),
)
#: 달(YYYYMM) → 그 달 트리. 계정을 저장하면(reload_from_db) 비운다.
_TREES: dict[int, CategoryTree] = {}
_TREES_LOCK = threading.Lock()
#: 지금 요청이 보는 달. FastAPI는 요청마다 컨텍스트를 따로 복사하므로 다른 요청으로 새지 않는다.
_ACTIVE_MONTH: ContextVar[int | None] = ContextVar("overseas_category_month", default=None)
#: 트리를 만드는 동안(훅 실행) 잠깐 그 트리를 지금 트리로 둔다 — 달보다 앞선다.
_ACTIVE_TREE: ContextVar[CategoryTree | None] = ContextVar("overseas_category_tree", default=None)


def current() -> CategoryTree:
    """지금 요청이 보는 달의 트리. 달이 정해지지 않았으면 기본 트리(지금 편성 중인 달)."""
    t = _ACTIVE_TREE.get()
    if t is not None:
        return t
    ym = _ACTIVE_MONTH.get()
    if ym is None:
        return _BASE
    t = _TREES.get(ym)
    if t is None:
        t = _load_month(ym)
    return t


@contextmanager
def _using(tree: CategoryTree) -> Iterator[CategoryTree]:
    token = _ACTIVE_TREE.set(tree)
    try:
        yield tree
    finally:
        _ACTIVE_TREE.reset(token)


def use_month(yyyymm: int | None, db: Any = None) -> None:
    """이 요청(컨텍스트)이 보는 편성 기준월을 정한다 — 이후 GROUP_CALC 등이 그 달 계층을 쓴다.
    db를 주면 그 세션으로 트리를 바로 만든다(테스트처럼 아직 커밋 안 된 계층을 봐야 할 때)."""
    if not yyyymm:
        _ACTIVE_MONTH.set(None)
        return
    if db is not None:
        tree_at(db, yyyymm)
    _ACTIVE_MONTH.set(int(yyyymm))


@contextmanager
def at(db: Any, yyyymm: int) -> Iterator[CategoryTree]:
    """with 블록 안에서만 그 달 트리를 쓴다(한 요청에서 다른 달 계층을 잠깐 봐야 할 때)."""
    with _using(tree_at(db, yyyymm)) as t:
        yield t


def active_month() -> int | None:
    return _ACTIVE_MONTH.get()


def on_reload(fn: Callable[[], None]) -> Callable[[], None]:
    """트리를 새로 만들 때마다 부를 콜백을 등록한다(데코레이터로도 쓸 수 있다). 이미 만든 트리에도 한 번 돌린다."""
    _RELOAD_HOOKS.append(fn)
    for t in [_BASE, *_TREES.values()]:
        with _using(t):
            fn()
    return fn


# ---------- 창(view) — 이름은 그대로, 값은 지금 트리 ----------

class _MapView(MutableMapping):
    def __init__(self, attr: str) -> None:
        self._attr = attr

    def _d(self) -> dict:
        return getattr(current(), self._attr)

    def __getitem__(self, k: Any) -> Any:
        return self._d()[k]

    def __setitem__(self, k: Any, v: Any) -> None:
        self._d()[k] = v

    def __delitem__(self, k: Any) -> None:
        del self._d()[k]

    def __iter__(self) -> Iterator:
        return iter(self._d())

    def __len__(self) -> int:
        return len(self._d())

    def __contains__(self, k: object) -> bool:
        return k in self._d()

    def get(self, k: Any, default: Any = None) -> Any:
        return self._d().get(k, default)

    def copy(self) -> dict:
        return dict(self._d())

    def __repr__(self) -> str:
        return repr(self._d())


class _SeqView(MutableSequence):
    def __init__(self, attr: str, derived: bool = False) -> None:
        self._attr, self._derived = attr, derived

    def _l(self) -> list:
        t = current()
        return t.derived.setdefault(self._attr, []) if self._derived else getattr(t, self._attr)

    def __getitem__(self, i: Any) -> Any:
        return self._l()[i]

    def __setitem__(self, i: Any, v: Any) -> None:
        self._l()[i] = v

    def __delitem__(self, i: Any) -> None:
        del self._l()[i]

    def __len__(self) -> int:
        return len(self._l())

    def __iter__(self) -> Iterator:
        return iter(self._l())

    def insert(self, i: int, v: Any) -> None:
        self._l().insert(i, v)

    def __eq__(self, other: object) -> bool:
        return self._l() == (list(other) if isinstance(other, (_SeqView, list, tuple)) else other)

    def __add__(self, other: Iterable) -> list:
        return self._l() + list(other)

    def copy(self) -> list:
        return list(self._l())

    def __repr__(self) -> str:
        return repr(self._l())


class _SetView(MutableSet):
    def __init__(self, name: str) -> None:
        self._name = name

    def _s(self) -> set:
        return current().derived.setdefault(self._name, set())

    @classmethod
    def _from_iterable(cls, it: Iterable) -> set:
        return set(it)

    def __contains__(self, x: object) -> bool:
        return x in self._s()

    def __iter__(self) -> Iterator:
        return iter(self._s())

    def __len__(self) -> int:
        return len(self._s())

    def add(self, x: Any) -> None:
        self._s().add(x)

    def discard(self, x: Any) -> None:
        self._s().discard(x)

    def update(self, *its: Iterable) -> None:
        self._s().update(*its)

    def clear(self) -> None:
        self._s().clear()

    def copy(self) -> set:
        return set(self._s())

    def __repr__(self) -> str:
        return repr(self._s())


def derived_set(name: str) -> _SetView:
    """다른 모듈이 트리에서 뽑아 두는 집합 — 달마다 따로 들고, on_reload 훅이 채운다."""
    return _SetView(name)


def derived_list(name: str) -> _SeqView:
    return _SeqView(name, derived=True)


# 계정 코드를 사람이 읽는 한글명으로 바꿀 때 쓴다 — 챗봇이 쓰기 승인 전에 보여주는 설명 문장이나
# 파생 행의 근거("인건비 ÷ 인력")에 'labor' 같은 내부 코드를 그대로 노출하지 않기 위함.
CATEGORY_LABELS: MutableMapping = _MapView("labels")
# 업로드 파일은 영문 양식으로 온다 — 행 이름을 맞출 때(app/shared/core/row_match.py) 한글명만으로는
# `Travel Exp` 같은 파일 표기를 알아볼 수 없어서 영문명도 같이 둔다.
CATEGORY_LABELS_EN: MutableMapping = _MapView("labels_en")
# 그리드의 "구분"에 보이는 집계 행(개발비(A) 등)은 리프 여러 개를 더한 값이다. 이 정의로 리프까지 재귀
# 전개해서 계산한다. "tot"의 "B"(MARK UP)는 하위 리프가 없는 자체 입력값이라 그대로 둔다.
GROUP_CALC: MutableMapping = _MapView("group_calc")
# 증감분석 표의 행 순서·들여쓰기·단위(key, level, unit) — 화면 OV_EL과 같은 순서.
VARIANCE_ROWS: _SeqView = _SeqView("variance_rows")
# 집계 화면 ① 전체 계정 표의 행 구성(key, level, unit, 참고행인지) — 참고 행(IT 관련 비용 · 외주용역비)을 포함한다.
AGGREGATE_ROWS: _SeqView = _SeqView("aggregate_rows")


# ---------- 공통코드 · 계층 이력(DB) → 트리 ----------

def _level_of(code: str, parent: dict[str, str | None]) -> int:
    """parent_code 체인을 타고 올라가며 센 들여쓰기 깊이 — 화면 ovCatLevel과 같은 계산이다."""
    lv, p, guard = 0, parent.get(code), 0
    while p and guard < 10:
        lv, p, guard = lv + 1, parent.get(p), guard + 1
    return lv


def _build_tree(rows: list[Any]) -> CategoryTree | None:
    """code · name · description · parent_code · sort_order · is_active를 가진 행들로 트리 하나를 만든다
    (ORM 행이든 dict든). **사용 중(is_active=true)인 코드만** 쓴다: 끈 코드는 이름 사전에서 빠지므로 업로드에서
    그 이름으로 온 행은 매칭되지 않고 신규로 떨어진다. 행이 비면 None — 빈 계정 목록으로 돌면 집계가 전부 0이 된다."""
    get = lambda r, k: (r.get(k) if isinstance(r, dict) else getattr(r, k, None))
    live = [r for r in rows if get(r, "is_active")]
    if not live:
        return None
    live.sort(key=lambda r: (get(r, "sort_order") or 0, str(get(r, "code"))))
    codes = [str(get(r, "code")) for r in live]
    parent = {str(get(r, "code")): (get(r, "parent_code") or None) for r in live}
    # 끊긴 parent_code(상위가 중지됐거나 지워진 경우)는 최상위로 본다 — 안 그러면 들여쓰기
    # 계산이 없는 코드를 따라가고, 그룹 합계에도 아무 데도 안 걸린 행이 생긴다.
    parent = {k: (v if v in parent else None) for k, v in parent.items()}

    labels: dict[str, str] = {}
    labels_en: dict[str, str] = {}
    for r in live:
        code = str(get(r, "code"))
        labels[code] = str(get(r, "name") or code)
        labels_en[code] = str(get(r, "description") or get(r, "name") or code)
    for code, (ko, en) in _SCREEN_ONLY_LABELS.items():
        labels[code] = ko
        labels_en[code] = en

    # 그룹 합계식 = parent_code의 역방향(자식 목록, sort_order 순). tot만 화면 전용이라 끼워 넣는다.
    group_calc: dict[str, tuple[str, ...]] = {}
    for code in codes:
        p = parent[code]
        if p:
            group_calc[p] = group_calc.get(p, ()) + (code,)
    if "A" in labels:
        group_calc["tot"] = ("A", "B")

    # 표 행 목록 — 참고 행(memo)은 "개발비(매출) 트리 밖"이라는 뜻이다. 분류가 바뀌면 참고 행 구분도 따라간다.
    tot_tree: set[str] = set()

    def _walk(key: str) -> None:
        tot_tree.add(key)
        for sub in group_calc.get(key, ()):
            _walk(sub)

    _walk("tot")
    # 줄 순서는 부모 → 자식(깊이 우선)이다 — 상위를 바꾼 계정은 새 상위 밑에 그려져야 한다.
    kids: dict[str | None, list[str]] = {}
    for c in codes:
        kids.setdefault(parent[c], []).append(c)
    ordered: list[str] = []

    def _dfs(c: str, guard: int = 0) -> None:
        ordered.append(c)
        if guard < 10:
            for k in kids.get(c, []):
                _dfs(k, guard + 1)

    for c in kids.get(None, []):
        _dfs(c)
    unit_of = lambda code: "hc" if code == "hc" else "krw"
    main = [(c, _level_of(c, parent), unit_of(c)) for c in ordered if c in tot_tree or c == "hc"]
    memo = [(c, _level_of(c, parent), unit_of(c), True) for c in ordered if c not in tot_tree and c != "hc"]
    for code, unit, after in _SCREEN_ONLY_ROWS:
        row = (code, 0, unit)
        if after is None:
            main.append(row)
        else:
            at_ = next((i for i, x in enumerate(main) if x[0] == after), len(main) - 1)
            main.insert(at_ + 1, row)

    t = CategoryTree(
        labels=labels, labels_en=labels_en, group_calc=group_calc,
        variance_rows=main, aggregate_rows=[(k, lv, u, False) for k, lv, u in main] + memo,
        parent=parent,
    )
    for hook in _RELOAD_HOOKS:
        with _using(t):
            hook()
    return t


def reload_from_rows(rows: list[Any]) -> None:
    """행들로 기본 트리(보는 달이 정해지지 않았을 때 쓰는 트리)를 바꾼다. 달별 트리 캐시는 비운다."""
    global _BASE, COST_GROUP_DEFS
    t = _build_tree(rows)
    if t is None:
        return
    with _TREES_LOCK:
        _TREES.clear()
        _BASE = t
    with _using(t):
        COST_GROUP_DEFS = group_defs_text()


# 1Q~4Q · 연간을 월 평균으로 내는 계정(overseas_category_settings.period_agg = 'avg'). 나머지는 월 합이다.
# 모든 달 공통이라 달별 트리가 아니라 이 집합 하나로 둔다 — reload_from_db · 계정 저장 때 다시 읽는다.
PERIOD_AVG: set[str] = {"hc"}


def period_how(key: str) -> str:
    """그 계정의 분기 · 연간 집계 방식 — "avg" | "sum"."""
    return "avg" if key in PERIOD_AVG else "sum"


def load_period_agg(db: Any) -> None:
    from sqlalchemy import select

    from app.accounts.overseas.models import OverseasCategorySetting

    global PERIOD_AVG
    PERIOD_AVG = set(db.scalars(select(OverseasCategorySetting.code).where(OverseasCategorySetting.period_agg == "avg")))


def rows_at(db: Any, yyyymm: int, include_removed: bool = False) -> list[dict[str, Any]]:
    """그 달의 계정 행들 — 이름 · 영문명 · 사용 여부는 공통코드, 상위 계정 · 순서는 그 달 이하의 가장 최근 이력.
    그 달 이하에 이력이 없는 코드는 그 달에는 없던 계정이라 뺀다. 그 달 이하 가장 최근 이력이 삭제(is_removed)면
    그 달에는 없는 계정이다 — include_removed면 removed=True로 같이 준다([업로드 양식 관리]가 다시 넣을 후보로 쓴다).
    이력 테이블이 통째로 비어 있으면(아직 옮기기 전 DB) 공통코드의 상위 · 순서를 그대로 쓴다.
    period_agg는 overseas_category_settings 값(없으면 sum)이다."""
    from sqlalchemy import select

    from app.accounts.overseas.models import OverseasCategoryRevision, OverseasCategorySetting
    from app.shared.core.enums import CodeGroup
    from app.shared.models.system import CommonCode

    codes = list(db.scalars(select(CommonCode).where(CommonCode.group_code == CodeGroup.OVERSEAS_CATEGORY.value)))
    revs = list(db.scalars(
        select(OverseasCategoryRevision)
        .where(OverseasCategoryRevision.yyyymm <= yyyymm)
        .order_by(OverseasCategoryRevision.code, OverseasCategoryRevision.yyyymm)
    ))
    any_rev = revs or db.scalar(select(OverseasCategoryRevision.id).limit(1)) is not None
    last = {r.code: r for r in revs}
    agg = {c: a for c, a in db.execute(select(OverseasCategorySetting.code, OverseasCategorySetting.period_agg))}
    out = []
    for c in codes:
        base = dict(code=c.code, name=c.name, description=c.description, is_active=c.is_active,
                    period_agg=agg.get(c.code, "sum"), removed=False)
        if any_rev:
            r = last.get(c.code)
            if r is None:
                continue
            if r.is_removed:
                if not include_removed:
                    continue
                base.update(removed=True, is_active=False)
            base.update(parent_code=r.parent_code, sort_order=r.sort_order)
        else:
            base.update(parent_code=c.parent_code, sort_order=c.sort_order)
        out.append(base)
    out.sort(key=lambda x: (x["sort_order"] or 0, x["code"]))
    return out


def tree_at(db: Any, yyyymm: int) -> CategoryTree:
    """그 달의 트리(캐시). 행이 없으면 기본 트리."""
    ym = int(yyyymm)
    t = _TREES.get(ym)
    if t is not None:
        return t
    t = _build_tree(rows_at(db, ym)) or _BASE
    with _TREES_LOCK:
        _TREES[ym] = t
    return t


def _load_month(ym: int) -> CategoryTree:
    """세션 없이 그 달 트리가 필요할 때(요청 의존성이 달만 정해 둔 경우) — 자기 세션으로 읽는다. 실패하면 기본 트리."""
    try:
        from app.db.session import SessionLocal

        with SessionLocal() as s:
            return tree_at(s, ym)
    except Exception:  # noqa: BLE001 — 계정 정의 때문에 화면 전체가 멈추면 안 된다
        logging.getLogger(__name__).warning("해외연구소 %s 계정 계층을 읽지 못했습니다", ym, exc_info=True)
        return _BASE


def invalidate() -> None:
    """달별 트리 캐시를 비운다(계층 · 이름을 저장했을 때)."""
    with _TREES_LOCK:
        _TREES.clear()


def reload_from_db(db: Any) -> None:
    """DB에서 지금 편성 중인 달의 계정 정의를 읽어 기본 트리로 둔다. 달별 캐시도 비운다. 실패는 삼킨다 —
    계정 정의를 못 읽어도 하드코딩 초기값으로 계속 서비스하는 게 맞다(기동이 막히면 화면 전체가 안 뜬다)."""
    try:
        from app.accounts.overseas.services.labs import current_basis_yyyymm

        invalidate()
        # 세이브포인트 안에서 읽는다 — 읽다 실패해도 호출한 쪽 트랜잭션이 깨진 채로 남지 않는다.
        with db.begin_nested():
            rows = rows_at(db, current_basis_yyyymm(db))
            load_period_agg(db)
        reload_from_rows(rows)
    except Exception:  # noqa: BLE001
        logging.getLogger(__name__).warning("해외연구소 계정 정의를 공통코드에서 읽지 못했습니다", exc_info=True)


def moves_between(db: Any, from_ym: int, to_ym: int) -> list[tuple[str, str | None, str | None]]:
    """두 달 사이에 상위 계정이 바뀐 계정 — (코드, from_ym의 상위, to_ym의 상위). 두 달 모두에 있는 계정만 본다."""
    a, b = tree_at(db, from_ym), tree_at(db, to_ym)
    return [(c, a.parent.get(c), b.parent.get(c)) for c in b.parent if c in a.parent and a.parent.get(c) != b.parent.get(c)]


def group_defs_text() -> str:
    """GROUP_CALC를 LLM이 읽을 한 줄 설명으로 풀어쓴다 — 손으로 적어 두면 공통코드가 바뀔 때
    설명만 옛 분류로 남는다(챗봇이 그걸 근거로 답한다)."""
    parts = []
    for key, subs in GROUP_CALC.items():
        parts.append(f"{key}({CATEGORY_LABELS.get(key, key)}) = " + " + ".join(subs))
    leaves = [k for k in CATEGORY_LABELS if k not in GROUP_CALC and k not in ("hc", "pct")]
    return " · ".join(parts) + (f" · 나머지는 하위 없는 리프다: {', '.join(sorted(leaves))}" if leaves else "")
