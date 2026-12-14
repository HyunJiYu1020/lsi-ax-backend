from datetime import datetime
from typing import Literal

from pydantic import BaseModel

from app.shared.schemas.system import CommonCodeOut


class VersionData(BaseModel):
    """월 값은 float | None이다 — None은 "미등록/미업로드"(저장된 칸이 아예 없음)이고 0.0은
    "0으로 올라왔다"는 뜻이라 서로 다르다. 화면은 None을 빈칸으로 그리고, 합계는 있는 값만 더한다
    (공통 RULE: 빈칸 처리). PUT으로 None을 보내면 그 달은 저장하지 않고 미등록으로 둔다."""

    d: dict[str, dict[str, list[float | None]]]  # pk -> category_key -> [12 months]
    # 저장된 1Q~4Q · 연간. pk -> category_key -> [q1,q2,q3,q4,year]. 읽기 전용(쓰기는 cost_periods).
    per: dict[str, dict[str, list[float | None]]] = {}
    # 비고(cost_entries.memo). pk -> category_key -> 글. 읽기 전용 — 쓰기는 PUT /overseas/cost-memo.
    # 일괄 저장으로 되돌려 받으면 그 사이 다른 사람이 고친 비고를 덮는다.
    memo: dict[str, dict[str, str]] = {}


class ActualSnapshot(BaseModel):
    """'N월실적' 헤더로 업로드된, 확정된 실적 스냅샷. version='cur'에서만 쓰인다
    (예: 지금 기준월이 10월이고 9월 실적이 확정됐으면 thru_month=9)."""

    thru_month: int
    d: dict[str, dict[str, list[float | None]]]  # None = 미등록 (VersionData 주석 참고)


class ReasonRow(BaseModel):
    """증감사유 업로드 1행(연구소×버전×비용항목×구간). overseas_reason_rows와 1:1.
    lab_code는 파트 없는 연구소 코드(SARC는 CPU+GPU 합계 기준)."""

    lab_code: str
    version_type: str = "forecast"  # forecast(속보) | actual(실적) | plan(경영계획)
    # 경영계획 차수(P00 · P02). 속보·실적은 빈 문자열. 경영계획 행의 yyyymm은 연도만 읽어 계획 연도*100+1로 저장된다.
    version_code: str = ""
    slot: str = ""  # 응답에만 담는 자리(cur · prev · prior · plan). 저장되는 값이 아니다
    yyyymm: int = 0
    category_key: str
    block: str  # "y"(연간) | "m"(월별)
    mon_label: str = ""
    plan_value: float = 0
    prev_value: float = 0
    cur_value: float = 0
    diff_plan: float = 0
    diff_prev: float = 0
    remark_plan: str = ""
    remark_prev: str = ""
    prev_label: str = ""
    cur_label: str = ""
    source_file: str = ""
    # [업로드 양식 관리]로 증감분석 시트에 붙인 열의 값 {열 머리글: 값}. 연간 블록(y) 행에만 온다.
    extra: dict[str, str] = {}


class VendorRow(BaseModel):
    """외주용역 상세 1행(연구소×버전×행). DB는 마스터(overseas_vendor_rows) + 월별 디테일
    (overseas_vendor_row_details)로 나눠 저장하지만, 화면은 한 행 = 12개월 배열로 다루므로
    API에서는 합쳐서 주고받는다. lab_code는 증감사유와 같이 파트 없는 연구소 코드다 —
    외주용역 시트도 SARC는 CPU+GPU를 합쳐 연구소 단위로만 올라온다."""

    lab_code: str
    version_type: str = "forecast"  # forecast | actual | plan
    version_code: str = ""  # 경영계획 차수(P00 · P02). 속보·실적은 빈 문자열(ReasonRow.version_code와 같은 규칙)
    slot: str = ""
    yyyymm: int = 0
    row_no: int  # 업로드한 시트 안에서의 행 순서(1부터)
    category: str = ""  # Category
    project: str = ""  # Project name
    company: str = ""  # Company / Institution
    description: str = ""  # Description / Purpose
    m: list[float] = []  # 1~12월 금액
    source_file: str = ""
    # [업로드 양식 관리]로 외주용역 시트에 붙인 열에 연구소가 채운 값 {열 머리글: 값}
    extra: dict[str, str] = {}


class VendorRowsIn(BaseModel):
    """외주용역 전용 저장 요청(PUT /overseas/vendor-rows). .

    rows에 들어온 (연구소, 버전) 조합만 통째로 바뀐다 — 보내지 않은 조합은 건드리지 않는다.
    빈 rows로 한 조합을 비울 수는 없다(무엇을 비울지 알 수 없으므로). 그건 행 삭제 API의 일이다.
    """

    yyyymm: int  # 편성 기준연월(202609). 월 금액을 어느 해 디테일로 저장할지 + 행에 yyyymm이 없을 때 쓸 연월(ReasonRowsIn과 같다)
    rows: list[VendorRow]
    # 동시 편집 보호 — /overseas/state와 같은 지문. 빈 문자열이면 검사하지 않는다.
    state_token: str = ""


class CpRow(BaseModel):
    """CP 계약 업로드 1행(POC×직급). overseas_cp_rows와 1:1 — POC 헤더값은 각 행에 반복된다."""

    year: str
    poc_type: str = ""
    poc_proj: str = ""
    poc_desc: str = ""
    title: str
    dedicated: float = 0
    common: float = 0
    man_month: float = 0
    cost_year: float = 0
    poc_cost_sum: float = 0
    poc_mm_sum: float = 0
    poc_direct: float = 0
    poc_ovh: float = 0
    poc_total: float = 0
    # ② Overhead 비중(%) — 세트 전체에 하나라 각 행에 반복된다. None = 계약서에 없음
    overhead_pct: float | None = None
    source_file: str = ""


class ReasonRowsIn(BaseModel):
    """증감사유 전용 저장 요청(PUT /overseas/reason-rows). .

    외주용역·CP와 달리 **전체 교체가 아니라 보낸 것만 누적 반영**이다 — 연구소 회신을 항목별로
    쌓아 가는 자료라, 한 시트를 올렸을 때 다른 항목의 사유가 사라지면 안 된다.
    """

    rows: list[ReasonRow]
    # 행에 yyyymm이 없을 때 쓸 기준연월(202609). 둘 다 없으면 400이다 — 월을 모르는 채로는 넣지 않는다.
    yyyymm: int = 0
    state_token: str = ""  # /overseas/state와 같은 지문. 빈 문자열이면 검사하지 않는다


class CpRowsIn(BaseModel):
    """CP 계약 전용 저장 요청(PUT /overseas/cp-rows). .

    rows에 들어온 연도만 통째로 바뀐다 — 연 1회 올리는 파일이라 사라진 POC·직급은 지워야 한다.
    보내지 않은 연도는 건드리지 않는다.
    """

    rows: list[CpRow]
    state_token: str = ""  # /overseas/state와 같은 지문. 빈 문자열이면 검사하지 않는다
    # 계약을 줄이는 교체(POC 수 · 직급 행 수 · 총 계약금 감소)를 허용할지. 기본 거부(400) —
    # CP는 연도 단위 전체 교체라 깨진 업로드 한 번이 그 해 계약을 지운다. 사람이 확인했을 때만 true.
    confirm_shrink: bool = False


class OverseasState(BaseModel):
    # 편성 기준연월 YYYYMM(202609, 프론트 S.basis). cur/prev/plan은 이 연도, prior는 이 연도-1이고
    # V["cur"]를 이 달 기준으로 저장한다
    yyyymm: int
    # V["cur"]가 속보(forecast)인가 실적(actual)인가 — PUT은 이 종류로 저장한다.
    version_type: str = "forecast"
    V: dict[str, VersionData]  # version -> VersionData (cur는 yyyymm · version_type 버전의 값)
    actualV: dict[str, ActualSnapshot] = {}  # version -> 실적 스냅샷. 지금은 cur만 쓰임
    reason: list[ReasonRow] = []  # 증감사유 업로드 (연구소×버전×항목×구간 키로 upsert, cost처럼 누적)
    vendor: list[VendorRow] = []  # 외주용역 상세 (연구소×버전 단위로 전체 교체 — 업로드마다 행 수가 달라짐)
    cp: list[CpRow] = []  # CP 계약 업로드 (연도 단위로 전체 교체 — 연 1회 올리는 파일)
    # CpRowsIn.confirm_shrink와 같다 — 일괄 저장으로 CP를 보낼 때도 줄이는 교체는 확인이 필요하다.
    confirm_cp_shrink: bool = False
    # 이번 업로드로 들어온 1Q~4Q · 연간. pk -> category_key -> [q1,q2,q3,q4,year] (당월 속보만).
    # 파일 숫자를 월 합으로 고치지 않고 그대로 저장한다(월 합과 다르면 "기간 합 불일치"로 알린다).
    # V["cur"].per(읽기)와 일부러 다른 필드다 — 읽은 per를 쓰기로 받으면 월을 고쳐도 옛 분기 값이 다시 박힌다.
    cost_periods: dict[str, dict[str, list[float | None]]] = {}
    # 화면에서 월 값을 고친 행(과 그 위 소계). pk -> [category_key, ...] (당월 속보만). 저장된 파일
    # 1Q~4Q·연간을 지워 재계산되게 한다. 지운 뒤 cost_periods를 쓰므로 같은 저장의 업로드 값이 이긴다.
    cost_periods_clear: dict[str, list[str]] = {}
    # V["plan"] 자리의 경영계획 차수. GET은 읽은 차수(★ → 확정 최신 → 최신), PUT은 쓸 차수.
    # PUT에서 비우면 ★ 확정 안 된 최신 차수에 쓴다 — 확정 차수를 덮으면 지난 보고가 소급해서 바뀐다.
    plan_version_code: str = ""
    # 각 자리가 가리키는 버전("202608|actual", 경영계획은 "2026|P02"). 전실행 규칙은 서버만 알아서 답을 같이 내려준다.
    slots: dict[str, str] = {}
    # 동시 편집 보호 — GET이 준 지문을 PUT이 돌려보내고, 그 사이 다른 저장이 있었으면 409. 빈 문자열이면 검사 안 함.
    state_token: str = ""


class LabOut(BaseModel):
    pk: str
    lab_code: str
    part_code: str | None
    name: str  # 화면 이름 — 파트가 있으면 "SARC+ACL · CPU"(lab_name · part_name), 없으면 연구소명
    lab_name: str  # 연구소명("SARC+ACL")
    part_name: str | None = None  # 파트명("CPU"). 파트가 없는 연구소는 None
    sort_order: int
    currency: str
    is_active: bool
    memo: str = ""
    # 나중에 붙인 파트인가 — [업로드 양식 관리]가 이 파트 시트에만 삭제(✕)를 단다.
    added: bool = False


class LabOneOut(LabOut):
    """연구소 하나를 저장했을 때의 응답(PUT /overseas/labs/one). 기준정보 값에 더해, 그 통화로
    환산할 환율이 실제로 있는지 확인한 결과를 같이 준다.

    왜 응답에 끼워 넣나: 환율이 없는 통화로 연구소를 잡아도 집계는 멈추지 않고 조용히 환산을
    건너뛴다(services/fxcalc.lab_currency_warning 주석). 따로 조회해야 알 수 있게 두면 호출하는
    쪽(챗봇·스크립트)이 빼먹고, 빼먹은 티도 안 난다 — 저장 응답에 같이 실어 보내면 안 볼 수 없다."""

    fx_warning: str | None = None


class LabIn(BaseModel):
    """연구소 기준정보 편집 화면(ovLabPage) 저장 payload. lab_code 단위 1행 = 화면의 1행이고,
    SARC처럼 lab_code 하나에 파트(pk)가 여러 개면 currency·is_active·sort_order는 그 파트들에
    동일하게 적용된다 (화면에 파트별로 나눠서 고치는 입력란이 없음)."""

    # 연구소 코드 — 한 번 정하면 바뀌지 않는다. 새 연구소는 비우면 서버가 이름과 무관한 번호(LAB21)로 만든다.
    lab_code: str | None = None
    name: str  # 연구소명 — 파트가 나뉜 연구소는 파트 전부의 연구소명이 이 값으로 바뀐다
    currency: str
    is_active: bool = True
    # 메모. None이면 지금 값 유지(메모를 모르는 호출부가 지우지 않게), 지우려면 "".
    memo: str | None = None
    # 새로 붙일 파트(파트명 + 사용 여부). 이미 파트가 나뉜 연구소에만. 파트코드는 서버가 번호(P1 · P2 …)로 만든다.
    new_parts: list["NewPartIn"] = []
    # 파트명 수정(파트코드 → 새 파트명). None이면 안 건드림. 파트명이 업로드 양식의 파트 비용 시트명이다.
    part_names: dict[str, str] | None = None
    # 파트별 사용 여부(파트코드 → 켬/끔). 연구소가 꺼지면 파트 전부 끈다. None이면 지금 값 유지
    # (연구소를 다시 켰는데 파트가 전부 꺼져 있으면 전부 켠다).
    part_active: dict[str, bool] | None = None


class NewPartIn(BaseModel):
    name: str  # 파트명 = 업로드 양식의 파트 비용 시트명
    is_active: bool = True


LabIn.model_rebuild()


class LabSheetOut(BaseModel):
    lab_code: str
    sheet_key: str
    name: str
    sheet_order: int


class LabSheetIn(BaseModel):
    """연구소(lab_code)에 시트(sheet_key)를 배정한다. sheet_key는 미리 common_codes
    (group_code='OVERSEAS_SHEET_TYPE')에 등록돼 있어야 한다."""

    lab_code: str
    sheet_key: str
    sheet_order: int = 0


class SheetRowIn(BaseModel):
    lab_pk: str
    version: str
    sheet_key: str
    row_key: str
    sort_order: int = 0
    data: dict


class SheetRowOut(SheetRowIn):
    pass


class CostEntryIn(BaseModel):
    lab_pk: str
    version_type: str  # forecast(속보) | actual(실적)
    category_key: str
    yyyymm: int  # 편성 기준 연월 YYYYMM 6자리 정수 (cost_entries.yyyymm)
    month: int  # 이 금액이 속한 달. 1~12는 yyyymm 연도, 13~24는 다음 연도 1~12월 … 12개씩 다음 해로 넘어간다.
    amount: float


class CostEntryOut(BaseModel):
    lab_pk: str
    version_type: str
    category_key: str
    yyyymm: int
    year: int
    month: int
    # None = 그 달 칸이 등록되지 않음(미업로드). 0.0과 구분해야 하므로 0으로 치환하지 않는다.
    amount: float | None


class ExtraRowIn(BaseModel):
    lab_pk: str
    version_type: str  # forecast(속보) | actual(실적)
    row_key: str
    label: str  # 구분(한글)
    label_en: str = ""  # Cost Element(영문)
    yyyymm: int  # v가 속한 편성 기준 연월 YYYYMM 6자리 정수 (cost_entries.yyyymm)
    anchor_key: str | None = None  # 표에서 이 계정(core.js OV_EL의 k) 바로 뒤에 끼워 넣는다. None이면 맨 끝
    # 원시 행의 월별 값. 12개월 또는 12의 배수. 파생 행은 formula로 계산하므로 비워 보낸다.
    # None인 달은 미등록이라 저장하지 않는다. 필드 자체가 None이면 금액은 건드리지 않는다(이름·위치만 고칠 때) —
    # 금액을 되보내게 하면 K$ 환산 왕복에서 1000배로 부풀 수 있다.
    v: list[float | None] | None = None
    # 파일에 적혀 온 [1Q,2Q,3Q,4Q,연간] — 고정 계정처럼 보고한 분기·연간을 월 합으로 덮지 않는다.
    # None이면 건드리지 않고, 리스트면 전체 교체([]는 지움 — 분기 칸 없는 재업로드가 옛 값을 남기면 안 된다).
    per: list[float | None] | None = None
    # 동시 편집 지문 — 낡았으면 409, 응답에 새 지문. 화면이 새 지문으로 바꾸지 않으면 다음 전체 저장이
    # 자기 저장과 충돌한다. 안 보내면 검사하지 않는다.
    state_token: str | None = None
    # 누가 부르는지(screen | chat). 같은 이름 행 검사는 표를 못 보는 챗봇에만 건다 — 화면은 이 PUT의
    # 실패를 무시하므로 400을 주면 화면에만 행이 보이고 서버에는 없는 상태가 생긴다.
    source: str = "screen"
    # True면 다른 계정을 조합해 계산한 파생 행(집계에서 추가). 삭제 권한 · 표시 규칙 · '개발비(A)' 합계 제외가
    # 모두 이 플래그로 갈린다.
    is_derived: bool = False
    # 파생 행의 계산식. 계정을 세로로 묶는다 — {"op":"div_elementwise","operands":["labor","hc"]}는
    # 인건비 ÷ 인력(= 인당인건비). op: sum_elementwise | div_elementwise. 원시 행은 None.
    formula: dict | None = None


class ExtraRowOut(ExtraRowIn):
    # 파생 행의 계산 근거("인건비 1,000 ÷ 인력 10 = 100") — 재료별 월 값과 계산 결과.
    basis: dict | None = None
    # 파생 행의 17칸(월 12 + 1Q~4Q + 연간). 비율형은 분기·연간을 "구간 재료 합끼리" 다시 계산한다(derived_17).
    values: list[float | None] | None = None


class ExtraColIn(BaseModel):
    """편성 그리드에 추가한 열. label 자체가 열 식별자라 이름 변경은 지원하지 않는다
    (바꾸려면 옛 이름을 지우고 새 이름으로 다시 만들면 된다)."""

    lab_pk: str
    version_type: str  # forecast(속보) | actual(실적)
    yyyymm: int
    label: str
    # True면 월을 가로로 묶어 계산한 파생 열(집계 전용). 칸 값을 저장하지 않고 formula로 매번 계산한다.
    is_derived: bool = False
    # 파생 열의 계산식. 월을 가로로 묶는다 — {"op":"sum_months","months":[7,8,9]}는 3분기 합계.
    # op: sum_months | avg_months | share_months(비중 %, base=기준 계정 키). table(t2u · t5u · t6u · t7u · t3)을
    # 주면 그 연구소별 표(집계 ①②③)의 열이고, 없으면 ④ 전체 계정 표의 열이다. 원시 열은 None.
    formula: dict | None = None
    # 표시 형식(값은 그대로). raw | pct_ratio(0.825 → 82.5%) | pct_plain(82.5 → 82.5%).
    fmt: str = "raw"


class ExtraColOut(ExtraColIn):
    pass


class ExtraValueIn(BaseModel):
    """추가 열의 칸 하나(행×열) 값. row_key는 cost_entries.category_code(고정 계정 또는 사용자 추가 행의 키),
    yyyymm은 그 행이 속한 편성 기준 연월(다른 모든 행과 마찬가지로 항상 있어야 함). label 자체가 열
    식별자라 열 이름을 바꾸는 건 지원하지 않는다 — 바꾸려면 옛 이름을 지우고 새 이름으로 다시 넣으면 된다.

    value는 숫자와 글자를 다 받는다 — 양식 밖 열이라 금액·비율·메모가 섞여 온다. 어느 쪽으로
    저장할지는 서버가 한 곳에서 판정한다(services/extra_rows.classify_extra_value): "1,200"처럼
    숫자로 읽히는 글자는 숫자, 나머지는 원문 그대로 text. JSON 응답의 타입이 곧 저장된 타입이다
    (숫자면 number, 문자열이면 text) — 받는 쪽은 typeof 분기만 하면 된다."""

    lab_pk: str
    version_type: str
    row_key: str
    yyyymm: int
    label: str
    value: float | str = 0
    # 동시 편집 지문 — ExtraRowIn.state_token과 같은 규칙(낡았으면 409, 응답에 새 지문).
    state_token: str | None = None


class ExtraValueOut(ExtraValueIn):
    # 파생 열의 칸일 때만 채워지는 계산 근거 — "7월 100 + 8월 110 + 9월 120 = 330".
    basis: dict | None = None


class CostMemoItem(BaseModel):
    """비고 한 칸 — (연구소 · 버전 · 기준월 · 비용항목) 행의 비고. 빈 글자면 비고를 지운다(NULL)."""

    lab_pk: str
    version_type: str
    yyyymm: int
    category_key: str
    memo: str = ""


class CostMemoIn(BaseModel):
    """PUT /overseas/cost-memo 본문. 화면에서 칸 하나를 고칠 때는 1건, 업로드 파일의 비고 열을
    반영할 때는 그 시트 전체가 한 번에 온다."""

    items: list[CostMemoItem]
    # 동시 편집 지문 — ExtraRowIn.state_token과 같은 규칙(낡았으면 409, 응답에 새 지문).
    state_token: str | None = None


class CostMemoOut(BaseModel):
    saved: int
    state_token: str


class CostHeaderIn(BaseModel):
    """연구소 비용 시트의 기간 열 머리글 원문 한 벌(그 시트 전체). 업로드를 반영할 때 한 번 보낸다.

    labels는 열 자리 → 머리글 글자다: "m1".."m12"는 월(기간을 12개월 너머로 받으면 "m13"…),
    "q1".."q4"는 분기, "y"는 연간. 파일에 없던 열은 키 자체를 빼고 보내면 된다 — 그 열은 화면이
    코드 머리글("1월")을 쓴다.

    보낸 한 벌이 그 (연구소 · 버전 · 기준월)의 머리글 **전체를 교체**한다. 파일마다 열 구성이
    달라질 수 있어서 열별 덮어쓰기로는 지난 업로드의 열이 남는다(외주용역 행과 같은 방식).
    빈 labels를 보내면 그 시트의 머리글을 지운다(= 코드 머리글로 되돌린다)."""

    lab_pk: str
    version_type: str  # forecast(속보) | actual(실적)
    yyyymm: int
    labels: dict[str, str] = {}
    source_file: str = ""


class CostHeaderOut(CostHeaderIn):
    pass


class LaborSplitLab(BaseModel):
    """인건비 분해의 연구소 한 줄. amount 단위는 전부 원이고 인원만 명이다."""

    lab_pk: str
    lab_name: str
    currency: str
    hc_base: float
    hc_cur: float
    per_head_base: float  # 원/명 — 비교 버전 환율로 환산한 인건비 ÷ 평균 인원
    per_head_cur: float
    hc_effect: float
    rate_effect: float
    # 인력(hc)이 없어서 인원·단가로 나눌 수 없는 연구소의 환차外 몫. 나눌 수 있으면 0이다.
    unsplit: float
    fx_outside: float  # = hc_effect + rate_effect + unsplit


class LaborSplitResult(BaseModel):
    """'인건비가 왜 늘었나'를 인원 효과와 단가 효과로 나눈 결과.

    화면(분석 › 증감분석 › 계정별 증감분석 › 계정별 상세)의 인건비 행 아래 줄들과 같은 계산이다.
    환율이 움직여서 변한 몫(환차)은 빼고, 환차外만 나눈다:
      환차外 = (당월인원 − 비교인원) × 비교단가 + 당월인원 × (당월단가 − 비교단가)
    두 효과의 합(+ 인력 없는 연구소 몫)은 fx_outside와 정확히 일치한다."""

    yyyymm: int  # 어느 버전의 분해인가(편성 기준연월 202609)
    version_type: str = "forecast"  # forecast(속보) | actual(실적) — 집계표·증감 표와 같은 뜻
    base_label: str = ""  # 비교 대상 라벨("26.08 실적") — 무엇과 비교한 분해인지
    period: str  # y(연간) | q1~q4 | m1~m12
    base_version: str  # prev(전실행) | prior(전년 실적) | plan(경영계획)
    lab_scope: str  # "ALL" 또는 연구소 코드/pk
    hc_base: float
    hc_cur: float
    per_head_base: float
    per_head_cur: float
    hc_effect: float
    rate_effect: float
    unsplit: float
    fx_outside: float
    # 화면의 "환차外" 칸과 맞춰볼 수 있게 같이 돌려준다 — 이 값이 화면과 다르면 분해값도 다르다.
    labor_cur: float  # 당월 인건비 (원, 비교 버전 환율로 환산)
    labor_base: float  # 비교 버전 인건비 (원)
    labs: list[LaborSplitLab]
    note: str = ""


class VendorProjectRow(BaseModel):
    """외주용역비를 과제(project) 단위로 묶은 한 줄. 금액 단위는 백만원(화면 외주용역 표와 같다)."""

    project: str
    amount: float
    item_count: int  # 그 과제에 달린 외주용역 건수
    labs: list[str]
    company_count: int
    # 아래 셋은 비교 데이터가 있을 때만 값이 있다. 없으면 null — 0이면 "증감 없음"으로 읽힌다.
    base_amount: float | None = None
    diff: float | None = None
    status: str | None = None  # 신규 | 종료 | 변동 | 동일


class VendorByProjectResult(BaseModel):
    """외주용역비 과제별 집계. 비용 본체(cost_entries)에는 과제 칸이 없어서 과제 기준 분석은
    외주용역 시트에서만 된다 — 그래서 이 결과는 개발비 전체가 아니라 외주용역비만 다룬다는 걸
    scope_note로 분명히 밝힌다(챗봇이 '개발비를 과제별로 쪼갰다'고 오해해서 답하면 안 된다)."""

    version: str
    base_version: str | None = None
    period: str
    lab_code: str | None = None
    unit: str = "백만원"
    total: float
    # 비교하지 못했으면 null (위 base_amount 주석과 같은 이유)
    base_total: float | None = None
    diff: float | None = None
    # 비교 버전을 요청했고 그 데이터가 실제로 있어서 증감을 낸 경우에만 True.
    compared: bool = False
    projects: list[VendorProjectRow]
    scope_note: str = "외주용역비만. 개발비 전체가 아니다(비용 데이터에는 과제 칸이 없다)."
    note: str = ""


class OverseasSummaryLab(BaseModel):
    """히어로 카드의 "업로드 n/12" 진척을 연구소 단위로 푼 것. 파트가 여러 개인 연구소(SARC)는
    파트가 모두 올라와야 uploaded=True다 — 화면 ovHas 판정과 같은 규칙."""

    lab_code: str
    name: str
    # 등록된 칸이 하나라도 있으면 True — 전부 0으로 올라온 연구소도 업로드된 것이다.
    uploaded: bool


class OverseasSummary(BaseModel):
    """해외연구소 화면 맨 위 히어로 카드 한 장에 들어가는 값 전부.

    화면(frontend-html/shared/core.js)이 그대로 그리는 숫자다 — 화면이
    이 응답을 그대로 그린다 — 히어로 카드와 ③집계 KPI 카드가 모두 이 값을 쓴다."""

    yyyymm: int  # 편성 기준연월 YYYYMM 6자리 정수(202609)
    basis_label: str  # "26.09" — 카드 제목의 "(26.09 속보 기준)"
    period: str  # y(연간) | q1~q4 | m1~m12
    version: str  # cur | prev | prior | plan
    # 읽은 버전. version_type은 읽은 버전의 종류(version=prev면 전실행의 종류), version_label은
    # 화면·챗봇이 그대로 쓰는 이름("26.08 실적") — 따로 만들면 같은 버전을 다르게 부른다.
    version_type: str = "forecast"
    version_code: str = ""  # 읽은 버전이 경영계획이면 그 차수("P02"), 아니면 빈 문자열
    version_label: str = ""
    total: float  # 개발비(매출) = 연구소 합계 (원)
    labor: float  # 인건비 (원, CP 분기 정산 반영)
    non_labor: float  # 인건비외 (원, CP 분기 정산 반영)
    # 위 세 금액의 달러($) — 환율을 곱하기 전 값. KPI 카드가 원화 옆에 ($K)로 적는다.
    total_usd: float = 0.0
    labor_usd: float = 0.0
    non_labor_usd: float = 0.0
    labor_pct: float
    non_labor_pct: float
    uploaded: int  # 데이터가 올라온 연구소 수
    lab_count: int  # 전체 연구소 수
    labs: list[OverseasSummaryLab]
    # 위 금액이 올라온 연구소만 더한 합계라는 문장("12개 중 n개 기준") — 전체 합계로 단정하지 않게.
    coverage_note: str = ""
    note: str = ""


class ReasonTranslateIn(BaseModel):
    """증감사유 번역 요청. texts는 연구소 회신 원문(영문)이고, 같은 문장이 여러 번 들어와도 된다 —
    서버가 정규화·중복 제거해서 LLM에는 한 번만 묻는다."""

    texts: list[str]
    provider: str | None = None
    # True면 캐시(text_translations)를 무시하고 다시 번역한다. 기본은 캐시 우선(같은 원문은 같은 번역).
    refresh: bool = False


class ReasonTranslateItem(BaseModel):
    """원문 1건의 번역 결과. ko가 null이면 번역하지 못한 것이고, 그때 화면은 원문을 그대로 보여준다
    (번역 실패를 빈칸으로 두면 연구소가 사유를 안 쓴 것처럼 보인다)."""

    source: str  # 정규화한 원문 (요청에 넣은 문장과 공백만 다를 수 있다)
    ko: str | None = None
    engine: str = ""
    cached: bool = False  # True면 이번에 LLM을 부르지 않고 저장된 번역을 그대로 돌려준 것


class ReasonTranslateResult(BaseModel):
    """번역 결과 묶음. LLM 호출이 실패해도 200으로 돌려주고 error에 이유를 담는다 — 증감분석 화면은
    번역 없이도 원문으로 그려져야 하는데, 여기서 4xx/5xx를 던지면 화면 쪽에서 구분하기 어렵다."""

    items: list[ReasonTranslateItem]
    provider: str
    translated: int = 0  # 이번에 LLM을 불러 새로 번역한 건수
    cached: int = 0  # 저장된 번역을 그대로 쓴 건수
    failed: int = 0  # 번역하지 못한 건수(ko=null)
    error: str = ""


class ReasonSummaryItem(BaseModel):
    """요약에 넣을 회신 한 줄. label은 그 사유가 달린 계정 이름(인건비 등)이다 — 원문만 모아 보내면
    모델이 "무엇이 늘었는지"를 본문에서 추측하게 되고, 계정 이름이 원문에 없으면 지어낸다."""

    label: str
    text: str


class ReasonSummaryIn(BaseModel):
    """지금 화면에 보이는 회신 묶음을 요약해 달라는 요청. 무엇을 보내느냐는 화면이 정한다 —
    연구소·기간·비교 기준으로 이미 걸러 놓은 그 목록이 담당자가 읽으려던 범위다."""

    items: list[ReasonSummaryItem]
    scope_label: str = ""  # "SARC · 전실행 대비 · 연간" — 요약문이 무엇을 본 것인지 모델에게 알려준다
    provider: str | None = None


class ReasonSummaryResult(BaseModel):
    """요약 결과. 번역과 같은 약속으로 실패해도 200에 error를 담는다 — 요약이 안 된다고 표가
    사라지면 안 되고, 원문·번역은 표에 그대로 남아 있다."""

    lines: list[str] = []
    count: int = 0  # 요약에 들어간 회신 건수(화면이 "15건을 요약했습니다"로 밝힌다)
    engine: str = ""
    error: str = ""


class RowMatchSuggestion(BaseModel):
    """"이 행과 같은 행인가요?"로 보여줄 후보 하나. score는 후보를 고르는 기준이 아니라 정렬용이다 —
    합칠지 말지는 항상 사람이 답한다(자동 병합은 Travel Exp / Test Exp처럼 다른 행을 합칠 수 있다)."""

    kind: str  # "category"(고정 계정) | "extra_row"(이미 있는 추가 행)
    key: str  # category면 비용항목 키(travel), extra_row면 정식 이름의 정규화값
    label: str  # 화면에 보여줄 정식 이름(한글)
    label_en: str = ""
    matched_on: str = ""  # 후보의 어느 이름에 걸렸는지(한글명 / 영문명) — 사람이 판단할 근거
    score: float = 0
    # 그 추가 행을 쓰고 있는 연구소(고정 계정이면 빈 목록).
    labs: list[str] = []


class RowMatchItem(BaseModel):
    """업로드 파일의 행 이름 1건에 대한 판정 결과.

    resolved가 있으면 이미 사람이 답해 둔 이름이라 묻지 않고 그대로 반영한다(별칭 재사용).
    resolved가 없고 suggestions가 있으면 [반영] 전에 물어본다. 둘 다 없으면 그냥 새 행이다."""

    label: str
    resolved: RowMatchSuggestion | None = None
    # resolved.kind가 "distinct"면 "별개 행"이라고 이미 답한 이름이다 — 묻지 않고 새 행으로 둔다.
    suggestions: list[RowMatchSuggestion] = []


class RowMatchIn(BaseModel):
    """labels: 업로드 파일에서 계정 목록에 없던 행 이름들. version_type·yyyymm은 후보로 쓸 "이미 있는
    추가 행"을 어느 버전에서 찾을지 정한다(그 달에 실제로 쓰이는 행만 후보로 올린다)."""

    labels: list[str]
    yyyymm: int
    version_type: str | None = None


class RowMatchResult(BaseModel):
    items: list[RowMatchItem]


class RowAliasIn(BaseModel):
    """"같은 행" 또는 "별개 행"이라고 답한 결과를 저장한다. target_kind="distinct"면 key·label은 비운다."""

    alias_label: str
    target_kind: str  # "category" | "extra_row" | "distinct"
    target_key: str = ""
    target_label: str = ""


class RowAliasOut(BaseModel):
    alias_norm: str
    alias_label: str
    target_kind: str
    target_key: str = ""
    target_label: str = ""


class RowMergeIn(BaseModel):
    """이미 적재된 추가 행의 금액을 다른 행으로 합쳐 옮긴다.

    별칭(RowAliasIn)과 하는 일이 다르다 — 별칭은 "앞으로 올라올 파일"의 이름을 맞추고, 이건 "이미
    들어간 값"을 옮긴다. 담당자가 "Other랑 Misc 기타경비로 합쳐줘" 한 마디로 둘 다 원하므로 보통
    같이 호출되지만, 별칭은 지울 수 있고 합치기는 되돌릴 수 없어서 따로 둔다."""

    yyyymm: int # 합칠 칸의 편성 기준 연월 YYYYMM 6자리 정수
    version_type: str # forecast(속보) | actual(실적)
    source_labels: list[str] # 합쳐 없앨 추가 행 이름들(정규화해서 찾는다 — 'Other'/'other' 같다)
    target_kind: str # "category"(고정 계정으로) | "extra_row"(이미 있는 추가 행으로)
    target_key: str = "" # category면 비용항목 키(misc 등), extra_row면 정식 이름의 정규화값
    target_label: str = "" # extra_row면 합쳐 넣을 정식 이름
    # True면 저장하지 않고 결과만 돌려준다. 합치기는 되돌릴 수 없어 먼저 보여주고 확인을 받는다.
    dry_run: bool = True


class RowMergePreview(BaseModel):
    """한 연구소에서 합쳐질 내용 한 건 — 무엇이 얼마로 바뀌는지."""

    lab_pk: str
    source_label: str
    source_total: float # 합쳐 넣을 금액(연간 합, $)
    target_before: float # 합치기 전 대상 행 금액(연간 합, $)
    target_after: float


class RowMergeResult(BaseModel):
    """합치기 결과(또는 dry_run 미리보기)."""

    dry_run: bool
    yyyymm: int
    version_type: str
    target_label: str
    merged: list[RowMergePreview] = []
    # 합쳐 없앤(또는 없앨) 행 수. 한 연구소가 원본 둘을 쓰면 merged와 다르다.
    removed_rows: int = 0
    # 확정을 작성 중으로 되돌렸는지(D7). dry_run이면 항상 False.
    unconfirmed: bool = False
    note: str = ""


class CarryDefIn(BaseModel):
    """집계 파생 행·열을 "다음 버전에도 유지"할지 정한다. carry=False면 저장해 둔 승인을 지운다."""

    kind: str  # "row"(파생 행) | "col"(파생 열)
    def_key: str  # 파생 행이면 row_key, 파생 열이면 label
    label: str = ""
    carry: bool = True


class CarryDefOut(BaseModel):
    kind: str
    def_key: str
    label: str = ""


class CarryForwardIn(BaseModel):
    """새 버전을 열 때, 유지 승인한 파생 행·열의 정의(계산식)만 그 버전으로 복제한다.
    값은 복제하지 않는다 — 재료가 새 버전 업로드 값으로 바뀌면 계산 결과도 그 버전 숫자로 나와야 한다."""

    from_yyyymm: int
    from_version_type: str
    to_yyyymm: int
    to_version_type: str


class CarryForwardResult(BaseModel):
    rows: int = 0  # 복제한 파생 행 수
    cols: int = 0  # 복제한 파생 열 수
    skipped: list[str] = []  # 이미 그 버전에 있어서 건너뛴 것(이름)


# ---------- 비교 기준 (전실행 · 전년 · 경영계획) ----------
class PlanRevisionOut(BaseModel):
    """경영계획 차수 하나. 증감분석 화면의 "경영계획 대비"가 어느 차수를 보는지 고르는 선택지다."""

    version_code: str  # "P00" | "P01" ...
    label: str  # 화면에 보일 이름. 공식 비교 기준(is_final)이면 "P01 ★"
    is_final: bool  # 그 연도의 공식 비교 기준(★). 화면 기본 선택이 이 차수다
    is_confirmed: bool
    finalized_at: str = ""


class VarianceBasisOut(BaseModel):
    """비교 기준 한 칸이 "실제로 무엇과 비교하는지"를 풀어 놓은 것.

    화면 버튼에 "전실행"이라고만 쓰면 담당자는 그게 8월 실적인지 9월 속보인지 알 수 없다. 1월 속보의
    전실행은 전년 12월 실적이라 연도까지 넘어가므로 더더욱 그렇다. 그래서 라벨을 서버가 만들어 준다 —
    화면·챗봇·엑셀이 같은 문장을 쓰게 하려는 것이다."""

    key: str  # prev | prior | plan
    label: str  # "전실행" | "전년" | "경영계획"
    resolved_label: str  # 실제 비교 대상 "25.12 실적" | "P01 ★"
    yyyymm: int = 0  # 속보·실적 버전의 연월 YYYYMM(202512). 경영계획은 0
    year: int = 0  # 경영계획 버전의 연도(경영계획은 월이 없다). 속보·실적은 0
    version_type: str = ""  # forecast | actual | plan
    version_code: str = ""  # 경영계획 버전의 차수(key=plan일 때). 속보·실적은 빈 문자열
    has_data: bool = True  # 그 버전에 저장된 데이터가 있는지. False면 증감을 낼 수 없다
    # 데이터가 없어 증감을 낼 수 없을 때의 안내 문구(has_data=False와 같이 온다). 다른 버전으로 대신 비교하지 않는다.
    fallback_note: str = ""


class VarianceBasisResult(BaseModel):
    yyyymm: int  # 편성 기준연월 YYYYMM 6자리 정수(202609)
    version_type: str  # forecast | actual | plan
    basis_label: str  # "26.09 속보"
    bases: list[VarianceBasisOut]
    plan_revisions: list[PlanRevisionOut] = []
    default_plan_version_code: str = ""  # ★ 차수(없으면 가장 최근 차수)
    # version_type=plan일 때 cur를 읽은 차수(요청 차수, 없으면 ★). 속보 · 실적이면 빈 문자열.
    version_code: str = ""


# ---------- 증감분석 표 (근거 데이터) ----------
class VarianceRow(BaseModel):
    """계정 한 줄의 증감 분해. 금액은 모두 원(KRW)이고, 화면이 억원/백만원으로 줄여 보여준다
    (공통 RULE: 저장·전송은 원금액, 표시만 줄인다).

    환차를 두 칸으로 가르는 이유: USD가 아닌 통화를 쓰는 연구소는 "현지통화가 $ 대비 움직인 몫"과
    "$가 원 대비 움직인 몫"이 섞여 있어서, 합쳐 놓으면 어느 환율 때문에 변했는지 알 수 없다.
    USD 연구소는 현지→$ 단계가 없으니 fx_local이 항상 0이다."""

    category_key: str
    label: str
    label_en: str = ""
    level: int = 0  # 손익계산서형 들여쓰기 단계
    unit: str = "krw"  # krw(금액) | hc(명) | pct(%)
    memo: bool = False  # 참고 행(IT 관련 비용·외주용역비) — 개발비 합계에 들어가지 않는다
    base: float = 0  # 비교 기준 금액
    cur: float = 0  # 지금 보고 있는 버전 금액
    diff: float = 0  # cur - base
    diff_pct: float | None = None  # 증감률 %. 기준이 0이면 낼 수 없어 null
    fx: float = 0  # 환차 계 = fx_local + fx_usd
    fx_local: float = 0  # 환차 현지→$ (USD 연구소는 0)
    fx_usd: float = 0  # 환차 $→원
    fx_outside: float = 0  # 화면 '환차外' = 증감 − 환차 계 (금액 자체의 증감)
    fx_outside_usd_basis: float = 0  # 화면 '환차外 ($→원화 기준)' = 증감 − $→원 = fx_outside + fx_local


class VarianceResult(BaseModel):
    """증감분석 표 한 장 전체. 챗봇이 "SARC 인건비 왜 늘었어?"에 답할 때 근거로 쓰는 데이터이기도
    해서, 화면이 보여주는 것과 같은 값을 같은 식으로 낸다(식을 바꿀 때는 core.js도 같이 고칠 것)."""

    yyyymm: int  # 편성 기준연월 YYYYMM 6자리 정수(202609)
    version_type: str
    stage: str = ""  # 실적의 first(1차) | second(2차). 속보는 빈 문자열
    base_version: str
    base_label: str  # "25.12 실적" — 표 머리글에 그대로 쓴다
    period: str
    lab_scope: str
    plan_version_code: str = ""  # 경영계획 대비 자리가 읽은 차수(base_version=plan일 때)
    rows: list[VarianceRow]
    # 표시 통화 krw(원) | usd($) | loc(연구소 현지통화). currency는 금액이 실제로 적힌 통화(loc에서 연구소가 여럿이면
    # " · "로 이어진다), mixed_currency는 loc에서 통화가 둘 이상 섞여 더할 수 없는 범위다(금액 대신 안내를 그린다).
    cm: str = "krw"
    currency: str = ""
    mixed_currency: bool = False
    fallback_note: str = ""
    note: str = ""


class LaborSplitTotals(BaseModel):
    """인건비 분해의 합계만. 증감분석 표에 실어 보내는 모양이다.

    왜 연구소별 상세(LaborSplitResult.labs)를 빼는가: 화면은 합계 줄만 그리는데, 17기간 × 연구소
    20여 곳이면 한 응답에 안 쓰는 줄 340개가 실린다(260KB → 60KB). 엑셀 다운로드는 연구소마다
    따로 받으니 그 차이가 수 MB가 된다. 연구소별 상세가 필요하면 `/overseas/labor-split`을 쓴다.
    """

    hc_base: float = 0
    hc_cur: float = 0
    per_head_base: float = 0  # 원/명
    per_head_cur: float = 0
    hc_effect: float = 0  # 인원이 늘어서 생긴 몫
    rate_effect: float = 0  # 1인당 인건비가 올라서 생긴 몫
    unsplit: float = 0  # 인력을 안 낸 연구소 몫(나눌 수 없어 따로 뺀다)
    fx_outside: float = 0  # = hc_effect + rate_effect + unsplit


class VarianceLabCell(BaseModel):
    """연구소 한 곳의 한 기간 증감. 금액은 전부 원이고 인원만 명이다.

    화면(분석 › 증감분석 › 연구소별 증감 요약)의 한 칸이다. 환차外를 인건비 / 인건비外로 한 번 더
    가르는 이유: 그 표가 "인건비가 늘어서인가, 그 외가 늘어서인가"를 묻는 표이기 때문이다.
    인건비 분해(인원 효과 · 단가 효과)는 그 칸을 우클릭해 펼칠 때 쓰고, 인력이 없는 연구소는
    나눌 수 없어 unsplit에 남는다(services/labor_split.py)."""

    base: float = 0 # 비교 기준 금액
    cur: float = 0 # 지금 보고 있는 버전 금액
    diff: float = 0 # cur - base
    fx: float = 0 # 환차 계 = fx_local + fx_usd
    fx_local: float = 0 # 환차 현지→$ (USD 연구소는 0)
    fx_usd: float = 0 # 환차 $→원
    fx_outside: float = 0 # 환차外 계 = labor_outside + non_labor_outside
    labor_outside: float = 0 # 환차外 · 인건비
    non_labor_outside: float = 0 # 환차外 · 인건비外
    # 화면 '환차外 ($→원화 기준)' = 증감 − $→원. 현지→$ 효과가 들어 있다(USD 연구소는 위 값과 같다).
    fx_outside_usd_basis: float = 0 # 계 = labor_outside_usd_basis + non_labor_outside_usd_basis
    labor_outside_usd_basis: float = 0 # 인건비
    non_labor_outside_usd_basis: float = 0 # 인건비外
    # 인건비 분해 — 분해할 수 없으면 전부 0이고 splittable=false다.
    splittable: bool = False
    hc_base: float = 0
    hc_cur: float = 0
    per_head_base: float = 0
    per_head_cur: float = 0
    hc_effect: float = 0
    rate_effect: float = 0
    unsplit: float = 0


class VarianceLabRow(BaseModel):
    """연구소 한 줄(= 표의 한 행). cells의 키는 기간 코드(y · h1~h2 · q1~q4 · m1~m12)다."""

    lab_code: str
    lab_name: str
    is_total: bool = False # 맨 윗줄 "전체 연구소" 합계행
    cells: dict[str, VarianceLabCell]
    # 증감사유 칸의 [분석 초안] 블록(연간 기준, 원화 값으로 쓴다). 합계행은 빈 문자열.
    reason_draft: str = ""
    currency: str = ""  # 표의 '통화' 칸. 합계행은 빈 문자열, 현지통화 표의 CP는 'USD (계약)'
    # 현지통화 표에서 통화가 둘 이상 섞인 줄 — 금액을 더할 수 없어 화면은 '–'로 그린다.
    mixed_currency: bool = False


class VarianceLabBasisRow(BaseModel):
    """엑셀 '계산 근거' 한 줄 — 연구소 × 월 × (전체 | 인건비). 금액은 $(K$ 아님), 환율은 그 달 적용 환율.

    결과(원화 · 환차)는 싣지 않는다 — 엑셀이 이 입력값에서 수식으로 다시 계산해 서버 값과 맞대어 보게 하려는 것이다.
    인건비外는 전체 − 인건비라 줄을 따로 내지 않는다."""

    lab_code: str
    lab_name: str
    currency: str  # 계산에 쓴 통화. 현지 환율이 없거나 계약 금액으로 보는 CP는 USD
    month: int  # 1~12
    part: str  # 전체 | 인건비
    cur_usd: float
    base_usd: float
    cur_krw_rate: float  # 원/$
    base_krw_rate: float
    cur_loc_rate: float  # 현지/$ (USD로 계산한 줄은 1)
    base_loc_rate: float


class VarianceLabsResult(BaseModel):
    """증감분석 **연구소별** 요약 표 — 17기간 × 연구소. 계정별 표(VarianceTable)의 짝이다.

    왜 따로 두나: 계정별 표는 "한 연구소(또는 전체)의 계정들"이고 이 표는 "한 계정 묶음(개발비
    매출)의 연구소들"이라, 축이 반대다. 화면이 두 축을 모두 서버에서 받아야 위·아래 표가 같은
    숫자를 보여준다 — 한쪽만 브라우저가 계산하면 두 표가 크게 벌어진다.
    """

    yyyymm: int  # 편성 기준연월 YYYYMM 6자리 정수(202609)
    version_type: str
    stage: str = ""
    base_version: str
    base_label: str
    plan_version_code: str = ""  # 경영계획 대비 자리가 읽은 차수(base_version=plan일 때)
    labs: list[VarianceLabRow]
    # with_basis=true일 때만 채운다(엑셀 '계산 근거').
    basis: list[VarianceLabBasisRow] = []
    cp_contract: bool = False  # CP 개발비(매출) · 인건비를 계약 금액(분기 말)으로 계산했나
    cp_note: str = ""  # CP를 어떻게 봤는지 화면에 적을 문장. 계약이 없어 PL로 비교했으면 그 까닭
    fallback_note: str = ""
    note: str = ""


class VarianceExtraCell(BaseModel):
    """추가 행 한 칸(기간 하나)의 증감. 뜻과 계산식은 고정 계정 행(VarianceRow)의 금액 칸과 같다 —
    추가 행은 인력·비율 같은 단위 구분이 없어 항상 금액(원)이다."""

    base: float = 0
    cur: float = 0
    diff: float = 0
    fx: float = 0
    fx_local: float = 0
    fx_usd: float = 0
    fx_outside: float = 0
    fx_outside_usd_basis: float = 0  # 화면 '환차外 ($→원화 기준)' = 증감 − $→원


class VarianceExtraRow(BaseModel):
    """연구소가 직접 추가한 행 한 줄의 증감(17기간).

    고정 45행에는 이 행의 이름이 없다 — 금액은 anchor_key로 지정한 계정 합계에 녹아 들어간다.
    그래서 당월에만 생긴 행이 있어도 표에서는 "기타경비가 늘었다"까지만 보이고 **무엇이 늘었는지**가
    안 보인다. 이 목록이 그 줄을 이름째로 준다: 비교 기준에 없던 행은 base가 0이고 증감이 전액이다.

    **줄은 (얹힌 계정, 이름)으로 묶는다.** 집계표 ① 전체 계정 탭과 같은 규칙이다(core.js의
    byLabel) — 한 연구소가 '클라우드 사용료'를 추가하면 연구소마다 자기 줄이 따로 서는 게 아니라
    어느 범위로 보든 같은 한 줄이고, 그 줄에 더해지는 금액만 범위에 따라 달라진다. 그래서 행 목록은
    **전체 연구소**에서 모으고(그 연구소에 없으면 0원 줄로 선다), 금액만 조회 범위로 더한다.
    이름이 같아도 얹힌 계정이 다르면 다른 줄이다 — 그래야 각 줄이 자기 계정 합계와 맞는다.

    기간별로 쪼개지 않고 한 줄이 17칸을 들고 있는 이유: 줄의 정체(이름 · 얹힌 계정)는 기간과
    무관한데, 기간으로 쪼개면 같은 정체를 17번 되풀이해 보내게 된다.
    """

    label: str
    label_en: str = ""
    # 얹힌 계정 키와 그 이름. 합산 제외 행("__none__")은 어느 계정 합계에도 안 들어간다.
    anchor_key: str = ""
    anchor_label: str = ""
    # 얹힌 계정 합계(고정 45행)에 이 금액이 들어가 있는가 — 더하면 두 번 세는지 판단용.
    in_total: bool = True
    # 이 줄에 값이 있는 연구소 pk들(조회 범위 안). 빈 목록이면 이 범위에서는 0원 줄이다.
    labs: list[str] = []
    # 합쳐진 원본 행 키들(연구소마다 row_key가 다르다 — 'ux_cloudfee' · 'cloud_fee_dsra').
    row_keys: list[str] = []
    cells: dict[str, VarianceExtraCell] = {}


class VarianceTable(BaseModel):
    """증감분석 화면 표 한 장 전체 — 17기간 × 계정. periods의 키는 조회 파라미터와 같은 기간 코드
    (y · q1~q4 · m1~m12)이고, 값은 그 기간의 계정 행 목록이다.

    기간별 행을 따로 주는 이유: 월 금액을 더해 분기를 만들 수 없는 행이 있다 — 인력은 평균이고
    비율은 분자·분모를 각각 더한 뒤 나눠야 한다. 화면이 월 값을 접어 분기를 만들면 그 두 행이
    틀어진다(to_17 참조).
    """

    yyyymm: int  # 편성 기준연월 YYYYMM 6자리 정수(202609)
    version_type: str
    stage: str = ""
    base_version: str
    base_label: str
    lab_scope: str
    plan_version_code: str = ""  # 경영계획 대비 자리가 읽은 차수(base_version=plan일 때)
    periods: dict[str, list[VarianceRow]]
    # 기간별 인건비 분해(인원 · 단가 효과). 따로 부르면 기간마다 호출이 늘어 같은 응답에 담는다.
    # 분해할 수 없으면 빈 dict.
    labor_split: dict[str, LaborSplitTotals] = {}
    # 연구소가 추가한 행들 — 고정 45행에서는 얹힌 계정에 녹아 보이지 않아 따로 준다.
    extras: list[VarianceExtraRow] = []
    cp_contract: bool = False  # CP 개발비(매출) · 인건비를 계약 금액(분기 말)으로 계산했나
    cp_note: str = ""  # CP를 어떻게 봤는지 화면에 적을 문장. 계약이 없어 PL로 비교했으면 그 까닭
    # 기간 → 개발비(매출) · 인건비 두 줄: CP 계약 금액 − PL. 하위 계정 합과 위 줄이 어긋나는 만큼이다.
    cp_adjust: dict[str, list[VarianceRow]] = {}
    # 표시 통화 krw(원) | usd($) | loc(연구소 현지통화). currency는 금액이 실제로 적힌 통화(loc에서 연구소가 여럿이면
    # " · "로 이어진다), mixed_currency는 loc에서 통화가 둘 이상 섞여 더할 수 없는 범위다(금액 대신 안내를 그린다).
    cm: str = "krw"
    currency: str = ""
    mixed_currency: bool = False
    fallback_note: str = ""
    note: str = ""


# ---------- 증감사유 (회신 원문 → 번역 + AI 초안 → 수정 후 저장) ----------
class VarianceReasonKey(BaseModel):
    """사유 한 칸의 자리. 화면의 "비교 기준 | 기간 | 연구소" 선택 + 계정 한 줄에 대응한다."""

    yyyymm: int  # 편성 기준연월 YYYYMM 6자리 정수(202609). 경영계획은 계획 연도*100+1(202701)
    version_type: str = "forecast"  # forecast | actual | plan
    # 경영계획 차수(P00 · P02). 속보·실적은 빈 문자열. 경영계획인데 비우면 그 해 기본 차수(★)다.
    version_code: str = ""
    stage: str = ""  # 실적일 때 first(1차) | second(2차). 속보 · 경영계획은 빈 문자열
    base_version: str  # prev | prior | plan
    period: str  # y | q1~q4 | m1~m12
    lab_scope: str = "ALL"
    category_key: str


# ---------- 증감분석 시뮬레이션 (버전 A vs 버전 B) ----------
class VarianceSimSide(BaseModel):
    """시뮬레이션에서 고른 버전 한 쪽."""

    yyyymm: int = 0  # 속보·실적 버전의 연월 YYYYMM. 경영계획은 0
    year: int = 0  # 경영계획 버전의 연도(경영계획은 월이 없다). 속보·실적은 0
    version_type: str  # forecast | actual | plan
    version_code: str = ""  # 읽은 버전이 경영계획이면 그 차수
    label: str  # "26.09 속보" · "'27 경영계획 P02"
    has_data: bool = True  # False면 그 버전 값이 없어 0으로 비교된 것이다 — 증감을 "줄었다"로 읽지 마라


class VarianceSimCell(BaseModel):
    """시뮬레이션 한 칸(연구소 · 기간 또는 계정 · 기간). cur = A, base = B, diff = A − B.

    금액 단위는 표시 통화(cm)를 따른다 — krw면 원, usd면 $, loc면 연구소 현지통화(환율이 없으면 $).
    None = 그 통화에서는 낼 수 없는 값이라 화면이 '–'로 그린다: 현지통화 표의 환차 칸 전부, 그리고
    통화가 섞이는 합계(전체 연구소)의 현지통화 금액."""

    base: float | None = 0
    cur: float | None = 0
    diff: float | None = 0
    fx: float | None = 0  # 환차 계 = fx_local + fx_usd
    fx_local: float | None = 0  # 환차 현지→$
    fx_usd: float | None = 0  # 환차 $→원 (usd 표는 0)
    fx_outside: float | None = 0  # 환차外 계
    labor_outside: float | None = 0
    non_labor_outside: float | None = 0
    fx_outside_usd_basis: float | None = 0  # 환차外 ($→원화 기준) = 환차外 + 현지→$
    labor_outside_usd_basis: float | None = 0
    non_labor_outside_usd_basis: float | None = 0


class VarianceSimPeriod(BaseModel):
    """표의 기간 한 묶음. 기간을 '전 기간'으로 두면 연간 · 반기 · 분기 · 월 19개, 하나를 고르면 sel 한 개다."""

    key: str  # y | h1 | q3 | m9 … | sel
    label: str  # "연간 (1~12월)" · "3Q" · "A 3Q vs B 2Q"
    a_months: list[int]  # A 쪽 달(1~12)
    b_months: list[int]  # B 쪽 달 — 같은 순서 달끼리 짝을 짓는다


class VarianceSimLabRow(BaseModel):
    lab_code: str
    lab_name: str
    is_total: bool = False
    currency: str = ""  # 통화 열(연구소 통화). 전체 연구소는 빈 값
    cells: dict[str, VarianceSimCell]
    # 증감사유 초안(규칙으로 만든 문장, 저장하지 않는다). 기간 하나를 골랐으면 그 기간, 전 기간이면 연간 기준.
    reason_draft: str = ""


class VarianceSimRow(BaseModel):
    """계정별 상세 한 줄의 한 기간. 인력(hc)은 명이고 환차 칸은 None이다."""

    category_key: str
    unit: str = ""  # "" = 금액 | hc
    cur: float | None = 0
    base: float | None = 0
    diff: float | None = 0
    fx_local: float | None = 0
    fx_usd: float | None = 0
    fx_outside: float | None = 0
    fx_outside_usd_basis: float | None = 0


class VarianceSimBasisRow(BaseModel):
    """엑셀 '계산 근거' 한 줄 — 연구소 × 인건비/인건비外 × (A 달, B 달). 금액은 $(K$ 아님), 환율은 그 달 적용 환율."""

    lab_code: str
    lab_name: str
    currency: str
    part: str  # 인건비 | 인건비外
    a_month: int
    b_month: int
    a_usd: float
    b_usd: float
    a_krw_rate: float  # 원/$
    b_krw_rate: float
    a_loc_rate: float  # 현지/$ (USD 연구소 · 환율 없음은 1)
    b_loc_rate: float


class VarianceSimCheck(BaseModel):
    """엑셀 '계산 근거' 합계 확인 — 연구소(ALL = 전체) × 계/인건비/인건비外의 요약 값(표시 통화)."""

    lab_code: str
    part: str  # 계 | 인건비 | 인건비外
    diff: float | None = None
    fx_local: float | None = None
    fx_usd: float | None = None
    fx_outside: float | None = None


class VarianceSimResult(BaseModel):
    """분석 › 증감분석 › 시뮬레이션 — 버전 A · B와 각자의 기간을 골라 A − B를 본다.

    칸의 뜻은 증감분석과 같다: cur = A, base = B, diff = A − B. 계산도 같은 함수(variance_cells)를 쓴다.
    labs는 연구소별 요약(맨 위가 전체), periods는 lab_scope의 계정별 상세(기간 키 → 행)다."""

    a: VarianceSimSide
    b: VarianceSimSide
    cm: str = "krw"  # 표시 통화 krw | usd | loc
    a_period: str = "all"
    b_period: str = "all"
    period_list: list[VarianceSimPeriod]
    lab_scope: str = "ALL"
    labs: list[VarianceSimLabRow]
    periods: dict[str, list[VarianceSimRow]]
    # with_basis=true일 때만 채운다(엑셀 '계산 근거' · 합계 확인).
    basis: list[VarianceSimBasisRow] = []
    checks: list[VarianceSimCheck] = []
    note: str = ""
    cp_contract: bool = False  # CP 개발비(매출) · 인건비를 계약 금액(분기 말)으로 계산했나
    cp_note: str = ""  # CP를 어떻게 봤는지 화면에 적을 문장. 계약이 없어 PL로 비교했으면 그 까닭


class VarianceSimPatternIn(BaseModel):
    """빠른 선택에 추가할 비교 패턴 — A 기준 관계만 담는다(버전 · 숫자는 담지 않는다).

    b_rel: B가 A의 무엇인가 — same(같은 버전) | prev(전실행) | prior(전년) | plan(경영계획).
    a_period_rel · b_period_rel: all | y | cur(당월) | pm(전월) | cq(당분기) | pq(전분기) | ytd(1~당월 누적) | fix:<기간 키>."""

    name: str
    b_rel: str
    a_period_rel: str
    b_period_rel: str


class VarianceSimPatternOut(VarianceSimPatternIn):
    id: str  # 기본 버튼은 mom · qoq · yoy · exe · plan, 추가한 버튼은 숫자 문자열
    builtin: bool = False
    tip: str = ""  # "A 기준 → B : 전실행, 기간 : A 전 기간 vs B 전 기간"


class VarianceSimApplied(BaseModel):
    """빠른 선택을 지금 A에 적용한 결과 — B 버전과 두 기간."""

    b_yyyymm: int = 0
    b_version_type: str
    b_version_code: str = ""
    a_period: str
    b_period: str


class VarianceSimInferred(BaseModel):
    """지금 고른 조건을 A 기준 관계로 읽은 것. ok=false면 빠른 선택에 추가할 수 없고 why에 까닭이 있다."""

    ok: bool
    why: str = ""
    b_rel: str = ""
    a_period_rel: str = ""
    b_period_rel: str = ""
    text: str = ""  # "A 기준 → B : 전실행, 기간 : A 전 기간 vs B 전 기간"
    default_name: str = ""


class VarianceSimHasData(BaseModel):
    """해외연구소 값이 있는 버전 — 버전 고르는 칸의 '(데이터 없음)' 표시에 쓴다."""

    versions: list[str]  # "202609|forecast" · "2027|plan|P01"


class VarianceReasonOut(VarianceReasonKey):
    """사유 한 칸의 상태 전부. 화면은 source_text(회신 원문)와 source_ko(번역)를 읽기 전용으로 보여주고,
    ai_draft를 [AI 초안 넣기]로 편집칸에 복사하고, 담당자가 고친 결과를 reason_text로 저장한다."""

    source_text: str = ""
    source_ko: str = ""
    ai_draft: str = ""
    reason_text: str = ""
    saved_diff: float | None = None
    needs_recheck: bool = False
    saved_at: str = ""
    # 지금 증감액(원). saved_diff와 다르면 재업로드로 금액이 바뀐 것이다.
    current_diff: float | None = None


class VarianceReasonIn(VarianceReasonKey):
    """[저장] 또는 초안 보관. reason_text를 보내면 그 문장으로 저장하고, 저장 시점 증감액(current_diff)을
    같이 받아 스냅샷으로 남긴다 — 그래야 다음 업로드에서 금액이 바뀐 걸 서버가 알아챈다.

    current_diff를 생략하면 서버가 직접 계산한다(화면이 안 보냈을 때의 안전장치)."""

    source_text: str | None = None
    source_ko: str | None = None
    ai_draft: str | None = None
    reason_text: str | None = None
    current_diff: float | None = None
    # True면 [저장]을 누른 것(saved_at·saved_diff를 갱신하고 재확인 표시를 지운다).
    # False면 초안만 보관한다(원문·번역·AI 초안만 채울 때).
    commit: bool = True


class VarianceReasonDraftIn(VarianceReasonKey):
    """회신 원문을 번역하고 보고용 사유 초안까지 만들어 달라는 요청.

    증감 금액은 받지 않는다 — "채용 증가"라는 원문만으로는 보고용 문장이 안 되고 "신규 채용 3명에
    따른 인건비 1.2억원 증가"처럼 숫자가 붙어야 하는데, 그 숫자는 서버가 이 칸의 자리(VarianceReasonKey)로
    증감분석 표와 같은 함수(diff_by_category)를 돌려 계산한다. 화면이 계산해 보내면 표와 어긋날 수 있다."""

    source_text: str
    provider: str | None = None
    save: bool = True  # True면 번역·초안을 그 칸에 보관한다(확정 사유는 건드리지 않는다)


class VarianceReasonDraftResult(BaseModel):
    source_text: str
    source_ko: str = ""
    ai_draft: str = ""
    engine: str = ""
    error: str = ""  # 번역·초안 생성이 실패해도 200으로 돌려주고 이유를 담는다(화면은 원문으로 그려진다)


class VarianceReasonGap(BaseModel):
    """"증감률이 큰데 사유가 없는 연구소" 하나. 확정 직전 경고에 쓴다.

    사유는 증감분석 화면이 연구소마다 한 칸(category_key="tot")에 적는다 — label은 연구소명이다."""

    lab_code: str = ""
    category_key: str
    label: str
    diff: float
    diff_pct: float
    reason_text: str = ""
    needs_recheck: bool = False


class VarianceReasonCheck(BaseModel):
    """확정 경고 — 증감률이 기준치를 넘었는데 사유가 비어 있거나 재확인이 필요한 연구소 목록.

    확정을 서버가 막지는 않는다(공통 RULE: 미업로드가 있어도 이동·확정을 막지 않고 밝힌다). 대신
    무엇을 알고도 확정하는지 화면이 보여줄 수 있게 목록과 문장을 돌려준다."""

    threshold_pct: float
    # 적용한 금액 기준(원). 0이면 금액으로 걸러내지 않았다 — 어떤 기준의 결과인지 밝히는 데 쓴다.
    threshold_amount: float = 0.0
    missing: list[VarianceReasonGap] = []  # 사유가 비어 있는 연구소
    stale: list[VarianceReasonGap] = []  # 사유는 있지만 금액이 바뀌어 재확인이 필요한 연구소
    note: str = ""


# ---------- 증감 동인 표 (AI) ----------
class VarianceDriverFactor(BaseModel):
    """동인 한 줄. 금액이 아니라 계산식을 담는다 — 원본이 업로드로 바뀌면 같이 바뀌어야 한다."""

    label: str
    op: str = "ref"  # ref(그 항목 그대로) | div_elementwise(월별 나누기) | sub(차) | sum(합)
    operands: list[str] = []  # 비용항목 키(labor · hc ...)
    unit: str = "krw"  # krw | usd | hc | pct


class VarianceDriverIn(BaseModel):
    yyyymm: int  # 편성 기준연월 YYYYMM 6자리 정수(202609)
    version_type: str = "forecast"
    lab_scope: str = "ALL"
    driver_key: str
    title: str
    target_key: str
    factors: list[VarianceDriverFactor]
    requested_text: str = ""
    # "다음 버전에도?"의 답. True로 저장하면 이후 버전 조회에도 이 표가 따라온다.
    carry_over: bool = False


class VarianceDriverRow(BaseModel):
    """동인 한 줄의 계산 결과(기준 · 당월 · 증감). 근거를 같이 보여주려고 재료 값도 담는다."""

    label: str
    unit: str = "krw"
    base: float | None = None
    cur: float | None = None
    diff: float | None = None
    diff_pct: float | None = None
    basis_text: str = ""  # "인건비 1,000 ÷ 인력 10 = 100" — 챗봇·화면이 근거로 그대로 보여준다


class VarianceDriverOut(VarianceDriverIn):
    rows: list[VarianceDriverRow] = []
    # 지금 버전에서 만든 표인가(False면 이전 버전에서 carry_over로 따라온 것).
    created_here: bool = True
    created_basis: str = ""  # 이 표를 처음 붙인 버전 "26.09 속보"
    created_at: str = ""


# ---------- 실적 1차/2차 분석 ----------
class ActualFirstRow(BaseModel):
    """1차(ERP 약식) 연구소 한 줄. 현지통화 총액 → $ → 원화로 환산한 값과 환차 분해까지 담는다.

    1차에는 계정 상세도 외주용역도 없다 — ERP 약식이 연구소 총액만 주기 때문이다. 그래서 이 한 줄이
    1차 분석의 전부다."""

    lab_code: str
    lab_name: str = ""
    currency: str = "USD"
    local_amount: float = 0  # 현지통화 총액 (그 달)
    usd_amount: float = 0 # $ 환산($ — 저장 단위와 같다)
    krw_amount: float = 0  # 원화 환산 (원)
    base_krw: float = 0  # 비교 기준 금액 (원)
    base_usd: float = 0  # 비교 기준 금액 ($ — 저장 단위)
    # 비교 기준 현지통화 = 비교 $ × 비교 현지/$ (비교 버전은 $로 저장돼 현지통화를 역산한다). USD 연구소는 $와 같다.
    base_local: float = 0
    diff: float = 0
    diff_pct: float | None = None
    fx: float = 0
    fx_local: float = 0  # 현지→$ (USD 연구소는 0)
    fx_usd: float = 0  # $→원
    fx_outside: float = 0
    fx_outside_usd_basis: float = 0  # 화면 '환차外 ($→원화 기준)' = 증감 − $→원
    reason_text: str = ""
    # ERP가 $ 환산액을 같이 줬는지. False면 usd_amount는 서버가 환율로 계산한 값이다.
    usd_from_source: bool = False


class ActualFirstIn(BaseModel):
    """1차 값·사유 저장. [1차 고정] 상태면 서버가 409로 거부한다 — 보고까지 끝난 값이라서다."""

    yyyymm: int
    lab_code: str
    local_amount: float | None = None
    usd_amount: float | None = None
    reason_text: str | None = None
    source_file: str = ""


class ActualStageOut(BaseModel):
    """실적 한 달의 1차/2차 상태. 화면이 1차 탭을 열 수 있는지, 수정할 수 있는지를 이걸로 판단한다."""

    yyyymm: int
    # 실적결산 1차가 끝났는지. False면 화면의 [1차 분석] 탭을 비활성으로 둔다(가져올 ERP 값이 없다).
    close_first_done: bool = False
    first_locked: bool = False
    first_locked_at: str = ""
    # 1차에 저장된 연구소 수 / 전체 연구소 수 — "12개 중 9개 입력" 안내용.
    first_filled: int = 0
    lab_count: int = 0
    note: str = ""


class ActualStageIn(BaseModel):
    yyyymm: int
    close_first_done: bool | None = None
    first_locked: bool | None = None


class ActualFirstResult(BaseModel):
    """1차 분석 표 한 장. 합계는 연구소 줄을 더한 값이다(1차에는 '원화 기타'가 없다 — 그건 2차에서
    더하는 값이라 1차 보고 범위에 들어가지 않는다)."""

    yyyymm: int
    base_version: str
    base_label: str
    stage: ActualStageOut
    rows: list[ActualFirstRow]
    total: ActualFirstRow
    usd_rate_cur: float = 0  # 그 달 실적 원/$
    usd_rate_base: float = 0  # 비교 기준 원/$
    unmapped_count: int = 0  # 실적결산 가공에서 연구소를 못 정한 해외연구소 전표 수
    fallback_note: str = ""
    note: str = ""


class ActualStageShift(BaseModel):
    """2차 화면 맨 위의 "1차 → 2차 변동" 한 줄(연구소별 + 합계).

    1차는 ERP 약식, 2차는 PL이라 금액이 달라지는 게 정상이다. 그 차이를 2차 화면에서 먼저 보여주지
    않으면, 1차로 이미 보고한 숫자와 2차 숫자가 왜 다른지 설명할 수 없다."""

    lab_code: str
    lab_name: str = ""
    first_krw: float = 0  # 1차 원화 환산
    second_krw: float = 0  # 2차(PL) 원화 환산
    first_usd: float = 0  # 1차 $ (ERP 현지통화 ÷ 그 달 실적 현지/$, ERP가 $를 줬으면 그 값)
    second_usd: float = 0  # 2차(PL) $
    diff: float = 0
    diff_pct: float | None = None
    first_reason: str = ""


class ActualStageShiftResult(BaseModel):
    yyyymm: int
    rows: list[ActualStageShift]
    total: ActualStageShift
    # 1차가 없으면(실적결산 1차 미완료) 비교할 대상이 없다 — 화면은 이 경우 변동 줄을 숨긴다.
    has_first: bool = True
    note: str = ""


# ---------- 집계 화면: CP 계약 · 확정 사전점검 · 인건비율 ----------
class AggregateRow(BaseModel):
    """집계표 한 줄 × 17칸(월 12 + 분기 4 + 연간).

    values의 None은 미등록(빈칸)이고 0.0은 "0원으로 올라왔다"는 뜻이다 — 화면이 둘을 다르게
    그려야 한다(공통 RULE: 빈칸 처리).
    """

    key: str
    label: str
    label_en: str = ""
    level: int = 0  # 손익계산서형 들여쓰기 단계
    format: str = "krw" # krw(금액) | usd($ — 화면이 K$로 나눠 보여준다) | hc(명) | pct(%)
    memo: bool = False  # 참고 행(IT 관련 비용·외주용역비) — 개발비 합계에 들어가지 않는다
    values: list[float | None]


class AggregateDerivedCol(BaseModel):
    """집계 ① 표의 파생 열(계산 열) 하나. 화면에서 [+ 열 추가]로 만든 "3분기 합계" 같은 열이다.

    칸 값은 저장하지 않는다 — 계산식만 저장하고 볼 때마다 계산한다. 그 계산을
    서버가 한다. values의 키는 행을 가리키고 세 종류가 있다:
    - "k:<계정키>" 고정 45행 (예: "k:sal")
    - "l:<라벨>" 취합에서 연구소가 추가한 원시 행 — 집계표에서는 **라벨로 합쳐진** 한 줄이다
    - "d:<행키>" 집계에서 추가한 파생 행
    값이 null인 칸은 "그 행은 이 열로 묶을 수 없다"는 뜻이다(비율·환율 행) — 0이 아니다.
    """

    label: str
    op: str # sum_months | avg_months | share_months(비중 % — 그 행 ÷ base 행 × 100)
    months: list[int] # 1~12
    base: str | None = None  # share_months의 기준 행(계정 키). 다른 op는 None
    values: dict[str, float | None]


class LabTableDerivedCol(BaseModel):
    """연구소별 표(집계 ①②③)의 계산 열 하나. values는 그 표 rows와 같은 순서 · 같은 길이다.
    share_months의 기준은 그 표의 합계 줄이다. null은 묶을 수 없는 줄(환율)이거나 값이 없는 줄이다."""

    label: str
    op: str
    months: list[int]
    values: list[float | None]


class AggregateCustomRow(BaseModel):
    """집계 ① 표에 끼워 넣는 추가 행 한 줄(연구소들의 같은 라벨 행 합). values는 17칸(월 12 + 분기 4 + 연간)."""

    label: str
    label_en: str = ""
    anchor_key: str | None = None  # 이 계정(core.js OV_EL의 k) 바로 뒤에 끼워 넣는다. None이면 맨 끝
    format: str = "krw"  # krw | usd
    values: list[float | None]


class AggregateTable(BaseModel):
    """집계 화면 표 한 장. 캡션·안내 문장까지 서버가 만들어 준다 — 화면과 챗봇이 같은 설명을
    쓰게 하려는 것이다(/overseas/summary의 coverage_note와 같은 방식)."""

    yyyymm: int  # 편성 기준연월 YYYYMM 6자리 정수(202609)
    version: str
    # 어느 버전의 표인가 — 요청한 기준연월·종류를 되돌려준다(연도만으로는 구분이 안 된다).
    version_type: str = "forecast"  # forecast(속보) | actual(실적) | plan(경영계획)
    version_code: str = ""  # 읽은 버전이 경영계획일 때(version_type=plan 또는 version=plan)의 차수("P02")
    version_label: str = ""  # "26.08 실적" · "2026년 경영계획 P02"
    mode: str  # usd | krw
    caption: str
    note: str
    rows: list[AggregateRow]
    # 화면에서 [+ 열 추가]로 만든 파생 열의 값. 열이 없으면 빈 목록이다.
    derived_cols: list[AggregateDerivedCol] = []
    # [+ 행 추가]로 만든 파생 행 — 이 표의 단위로 계산한다(원화 표면 재료를 환산한 뒤 식을 평가).
    # 끼워 넣을 자리(anchor_key)는 화면이 정해서 rows와 따로 보낸다.
    derived_rows: list[ExtraRowOut] = []
    # 연구소가 추가한 원시 행을 라벨로 합친 줄 × 17칸(원화 표면 서버가 환산).
    custom_rows: list[AggregateCustomRow] = []


class LabTableRow(BaseModel):
    """집계 ②③④ 탭의 한 줄 × 17칸. ①(AggregateRow)과 달리 계정이 아니라 **연구소** 줄이라
    category key가 없고, 대신 표시 규칙(합계줄·굵게·참고줄)을 서버가 같이 내려준다 — 행 구성이
    표마다 다르기 때문이다(③ 달러 표만 "CP·SRCX 제외" 줄이 없고, ②·④만 SARC 하위 줄이 있다).

    values의 None은 미등록(빈칸), 0.0은 "0으로 올라왔다"다(공통 RULE: 빈칸 처리).
    """

    label: str
    # 연구소 줄의 식별자(연구소 코드, 하위 파트는 pk). 합계·소계·환율·인당 줄은 빈 문자열.
    # 두 버전의 표를 짝지을 때 쓴다 — 라벨은 표마다 달라 짝짓기에 못 쓴다.
    key: str = ""
    level: int = 0  # 들여쓰기 단계(0 = 합계·소계, 1 = 연구소, 2 = 연구소 하위 파트)
    format: str = "krw" # krw(원) | usd($ — 화면이 K$로 나눠 보여준다) | rate(원/$)
    total: bool = False  # 표 맨 위 합계줄
    bold: bool = False  # 소계줄(예: 개발비(A,CP제외))
    muted: bool = False  # 참고줄(하위 파트 · 적용 환율)
    values: list[float | None]


class LabTableDerivedRow(BaseModel):
    """연구소별 표(집계 ①②③)의 계산 행 하나 — 그 표의 줄끼리 계산한 17칸. format: usd · krw(금액) | pct(비중) | raw."""

    row_key: str
    label: str
    op: str
    formula: dict = {}
    format: str
    values: list[float | None]


class LabTable(BaseModel):
    """집계 화면 연구소별 표 한 장(탭 ①②③). 계산 열 values는 rows 다음에 derived_rows를 이어 붙인 순서다."""

    caption: str
    note: str
    rows: list[LabTableRow]
    derived_rows: list[LabTableDerivedRow] = []
    derived_cols: list[LabTableDerivedCol] = []


class LabTablesOut(BaseModel):
    """집계 화면 탭 ①②③의 표를 한 번에. 탭을 누를 때마다 따로 받지 않는 이유: 비싼 건 표 조립이
    아니라 화면 상태를 읽는 일이고 그건 모든 표가 같이 쓴다 — 열 번 부르면 같은 읽기를 열 번 한다.

    tables의 키(화면도 같은 키로 표를 집는다):
    ① 개발비 — t2u · t2k(총계 달러·원화) · t5u · t5(인건비) · t6u · t6(인건비외) · CP 분기 정산
    ② 개발비(CP_PL) — t7u · t7k
    ③ 인건비(CP_PL) — t3 · t4
    환율이 없으면 원화 표가, CP 계약이 없으면 ① 전체가 빠진다 — 재료 없이 만든 0원 표를
    내려보내지 않으려는 것이다(④ 전체 계정은 이 응답이 아니라 AggregateTable이다).
    """

    yyyymm: int  # 편성 기준연월 YYYYMM 6자리 정수(202609)
    version: str
    version_type: str = "forecast"  # ①(AggregateTable)과 같은 뜻 — 어느 버전의 표인가
    version_code: str = ""  # 읽은 버전이 경영계획이면 그 차수
    version_label: str = ""
    tables: dict[str, LabTable]


class CpContractPoc(BaseModel):
    """CP 계약의 POC 한 건(직급 행을 접은 값). 금액 단위는 저장값과 같은 $다."""

    poc_type: str = ""
    poc_proj: str = ""
    total: float = 0  # POC Total (연 계약 총액)
    cost_sum: float = 0  # Cost Sum POC (그중 인건비)


class CpContractOut(BaseModel):
    """그 해 CP 계약(기준정보 › CP 계약) 요약 — 집계 ④ CP 보정 탭이 이 금액으로 분기 정산한다.

    registered=False는 "계약 금액이 0원"이 아니라 "아직 안 올라왔다"는 뜻이다. 화면은 그때 CP 정산
    칸을 0이 아니라 빈칸으로 두고 알린다(공통 RULE: CP 계약 미등록이면 CP 정산 칸 빈칸 + 알림) —
    0으로 채우면 "CP는 계약이 없다"가 아니라 "CP 비용이 0원"으로 읽혀서 총액을 잘못 말하게 된다.

    quarter_*는 연 금액 ÷ 4다(분기 정산 계약이라 3 · 6 · 9 · 12월에 한 번씩 발생한다)."""

    year: int
    registered: bool
    poc_count: int = 0
    year_total: float = 0  # 연 계약 총액($)
    year_labor: float = 0  # 그중 인건비($)
    quarter_total: float = 0  # 분기 하나치($)
    quarter_labor: float = 0
    source_file: str = ""
    uploaded_at: str = ""
    pocs: list[CpContractPoc] = []
    note: str = ""


class CpContractAmountIn(BaseModel):
    """CP 계약 "금액만" 바꾸는 요청(PUT /overseas/cp-contract-amount).

    업로드(PUT /overseas/cp-rows)는 파일 하나로 표 전체를 갈아끼우는 경로고, 이건 "2026 계약액을
    5.2M$로 바꿔줘"처럼 **금액 하나만** 고치는 경로다. 직급 행·인원·맨먼스는 그대로 두고 금액
    항목만 같은 비율로 움직인다(services/cp.rescale_rows).

    금액 단위는 저장값과 같은 **$**다 — 5.2M$는 5200000이다. 집계 표가 K$로 보여주는 건 화면이
    1000으로 나누기 때문이고, 여기 들어오는 값은 계약서 금액 그대로다.

    두 가지 중 하나만 쓴다:
    - year_total: 그 해 연 계약 총액을 이 값으로($). POC가 여러 개면 **지금 비중대로** 나눠 가진다.
    - poc_proj(+poc_type) + poc_total: POC 하나의 계약액만 이 값으로. 나머지 POC는 그대로.

    둘 다 주거나 둘 다 안 주면 거부한다 — "연 합계를 바꾸려던 건지 POC 하나를 바꾸려던 건지"는
    금액이 몇 배씩 달라지는 차이라, 서버가 짐작하면 안 된다.
    """

    year: int
    year_total: float | None = None
    poc_type: str | None = None
    poc_proj: str | None = None
    poc_total: float | None = None
    state_token: str = ""


class CpContractChangeOut(BaseModel):
    """계약액 변경 결과 — 전·후를 같이 돌려준다.

    왜 after만 주지 않나: 이 변경의 핵심은 "얼마가 얼마로 바뀌고, 분기 정산액이 어떻게 되는가"다.
    after만 주면 부르는 쪽(챗봇·화면)이 before를 따로 조회해 둬야 하고, 그걸 빼먹으면 사용자는
    바뀐 숫자만 보게 된다."""

    before: CpContractOut
    after: CpContractOut
    yyyymm: int  # 이 달(YYYYMM)부터 새 계약이 적용된다
    note: str  # 사람이 그대로 읽어도 되는 전후 요약


class CpSheetRate(BaseModel):
    """CP 계약 ① 인건비 단가표 한 줄. labor(인건비 = Labor Cost × P/M)는 서버가 채운다."""

    cl: str = ""
    labor_cost: float = 0
    pm: float = 0
    labor: float = 0


class CpSheetLine(BaseModel):
    """③ 과제별 계약금액의 직급 한 줄. c = a + b, d = c × 그 직급 Labor Cost는 서버가 채운다."""

    title: str = ""
    a: float = 0  # Dedicated Engineers
    b: float = 0  # Common Engineers
    c: float = 0  # Man Month = a + b
    d: float = 0  # Cost Year = c × Labor Cost


class CpSheetPoc(BaseModel):
    """③ 과제별 계약금액의 POC 한 건. 계산 칸(cost_sum · mm_sum · ovh · total)은 서버가 채운다."""

    type: str = ""
    proj: str = ""
    desc: str = ""
    rows: list[CpSheetLine] = []
    cost_sum: float = 0  # Cost Sum POC = Σd
    mm_sum: float = 0  # MM Sum = Σc
    direct: float = 0  # Direct R&D
    ovh: float = 0  # Overhead and markup = (cost_sum + direct) × overhead %
    total: float = 0  # cost_sum + direct + ovh
    # 응답 전용: 저장된 Overhead가 (cost_sum + direct) × overhead %와 1$ 넘게 다르다(화면의 노란 칸)
    ovh_mismatch: bool = False


class CpSheetRateTotals(BaseModel):
    """① 인건비 단가표 합계 줄(파일에 적힌 값)."""

    pm: float | None = None
    labor: float | None = None


class CpSheet(BaseModel):
    """CP 계약 화면 표 3개(① 단가표 · ② Overhead % · ③ 과제별 계약금액)를 한 덩어리로."""

    year: str
    overhead_pct: float | None = None  # None = 계약서에 없음 → Overhead를 다시 계산하지 않는다
    rates: list[CpSheetRate] = []
    pocs: list[CpSheetPoc] = []
    source_file: str = ""
    # 업로드 파일의 합계 줄(③ · ①) — 계산 합계와 맞대 보기만 하고 저장하지 않는다. 키는 CpSheetTotals와 같다.
    file_totals: dict[str, float] | None = None
    file_rate_totals: CpSheetRateTotals | None = None


class CpSheetTotals(BaseModel):
    """③ 합계 줄."""

    a: float = 0
    b: float = 0
    c: float = 0
    d: float = 0
    cost_sum: float = 0
    mm_sum: float = 0
    direct: float = 0
    ovh: float = 0
    total: float = 0


class CpSheetCheck(BaseModel):
    """①과 ③ 맞춰 보기 — 직급마다 ① P/M = ③ Man Month 합, ① 인건비 = ③ Cost Year 합인가(grade_ok),
    그리고 P/M 합계 = MM Sum, 인건비 합계 = Cost Sum POC 인가."""

    grade_ok: bool = True  # 직급별로 하나라도 안 맞으면 False — 그 직급 줄은 warns에 빨간 칸으로 온다
    pm_sum: float = 0
    mm_sum: float = 0
    pm_ok: bool = True
    labor_sum: float = 0
    cost_sum: float = 0
    labor_ok: bool = True


class CpSheetDiff(BaseModel):
    """계산값과 다른 칸 — 들어온(파일 · 저장된) 값과 계산식으로 나온 값."""

    cell: str  # 화면 칸 주소: rate|i|labor · row|poc|i|c · poc|i|cost_sum … · tot|k · ratetot|k
    label: str
    value: float
    calc: float
    msg: str = ""  # 업로드: 파일 값을 계산값으로 바꿨다는 문장(화면 툴팁)


class CpSheetWarn(BaseModel):
    """① 단가표와 ③ 과제별 계약금액이 맞지 않는 칸 — 자동으로 고칠 수 없어 사람이 고쳐야 한다."""

    cell: str  # row|poc|i|c · row|poc|i|d · poc|i|cost_sum … · ratetot|pm · ratetot|labor · tot|k
    msg: str
    # fix: 사람이 고칠 칸 · affected: 고칠 칸에서 계산돼 같이 틀린 칸(그 POC의 합 · Overhead · Total, 합계 줄)
    kind: Literal["fix", "affected"] = "fix"


class CpSheetOut(CpSheet):
    """CP 계약 화면 응답 — 표 3개 + 합계 · 맞춰 보기. 화면은 이 값을 그대로 그린다."""

    diffs: list[CpSheetDiff] = []  # 계산값과 다른 칸(check) · 파일 값을 계산값으로 바꾼 칸(upload)
    warns: list[CpSheetWarn] = []  # ①과 ③이 맞지 않는 칸(직급별 Man Month · Cost Year 합, 합계)
    # 계산 칸 주소 → 그 칸 숫자를 넣은 식(예: "10.25 × 100,000 = 1,025,000"). 화면 툴팁.
    formulas: dict[str, str] = {}

    rate_pm_sum: float = 0  # ① 합계 줄 P/M
    rate_labor_sum: float = 0  # ① 합계 줄 인건비
    totals: CpSheetTotals = CpSheetTotals()
    check: CpSheetCheck | None = None  # 단가표나 POC가 없으면 None(맞춰 볼 게 없다)
    ovh_mismatch: bool = False  # POC 하나라도 ovh_mismatch면 true
    as_of: int = 0  # 조회한 달(YYYYMM) — 기준정보 화면 년/월 필터
    # 연도 칩: 조회한 달의 연도 + 그 달까지 저장된 계약 연도(오름차순). /cp-sheet/calc에서는 비어 있다.
    years: list[str] = []
    yyyymm: int | None = None  # 그 달이 보는 세트가 적용되기 시작한 달(0 = 처음부터, None = 계약 없음)
    current_yyyymm: int = 0  # 지금 편성 기준월 — 이 달만 업로드 · 수정할 수 있다
    read_only: bool = True  # as_of가 지금 편성 기준월이 아니면 true(지난 달은 조회 전용)
    uploaded_at: str = ""
    note: str = ""


class CpSheetIn(CpSheet):
    """CP 계약 저장 요청(PUT /overseas/cp-sheet) — 표 3개를 한 번에. 저장 규칙은 PUT /overseas/cp-rows와 같다."""

    state_token: str = ""
    # 계약을 줄이는 교체를 허용할지. false인데 줄어들면 저장하지 않고 status="confirm"과 비교 문장을 돌려준다.
    confirm_shrink: bool = False
    # 화면에서 보고 있는 달(YYYYMM). 개발 모드(APP_MODE=dev)에서만 이 달 시점 세트로 저장한다 — 지난 해 계약을
    # 넣어 볼 수 있게. 운영 모드에서는 보지 않고 지금 편성 기준월로 저장한다.
    as_of: int = 0


class RefMonthOut(BaseModel):
    """기준정보 화면의 년/월 필터가 가리키는 달이 고칠 수 있는 달인가(GET /overseas/ref-month)."""

    as_of: int  # 조회한 달 YYYYMM
    current_yyyymm: int  # 지금 편성 기준월 — 기준정보를 업로드 · 수정할 수 있는 유일한 달
    editable: bool  # as_of == current_yyyymm
    note: str = ""


class OverseasConfirmCheck(BaseModel):
    """[계정 확정]을 눌러도 되는지 — 서버가 판정한 결과.

    blocking이 비어 있으면 확정할 수 있다. 지금 막는 것은 "환율 미등록 월"뿐이다 — 환율이 없는 달은
    원화 환산 자체가 안 돼서 확정해도 그 달 숫자가 없다(공통 RULE: 환율 미등록 월 있으면 확정 불가).

    warnings는 "알고도 확정할 수 있는" 것들이다(미업로드 연구소 · 증감사유 미작성 · 금액이 바뀌어
    재확인이 필요한 사유 · CP 계약 미등록). 서버가 막지 않고 밝히기만 하는 이유는 공통 RULE이
    그렇게 정하기 때문이다 — 대신 확정할 때 note("미업로드 2개 포함 확정")를 같이 남겨서, 나중에
    그 총액을 연구소 전체 합계로 오해하지 않게 한다."""

    yyyymm: int  # 편성 기준연월 YYYYMM 6자리 정수(202609)
    version_type: str  # forecast(속보 편성) | actual(실적 시뮬레이션)
    can_confirm: bool
    blocking: list[str] = []
    warnings: list[str] = []
    # 확정 시 version_account_status.note에 그대로 넣을 문장. 경고가 없으면 빈 문자열이다.
    note: str = ""
    fx_missing_months: list[int] = []  # 적용 환율(원/$)이 없는 달
    # 현지통화 연구소가 쓰는 통화(ILS · INR …) → 그 통화 환율이 없는 달. 없는 통화는 키 자체가 없다.
    local_fx_missing_months: dict[str, list[int]] = {}
    missing_labs: list[str] = []  # 아직 안 올라온 연구소 이름
    lab_count: int = 0
    uploaded: int = 0
    reason_missing: int = 0  # 증감률이 기준치를 넘었는데 사유가 빈 연구소 수
    reason_stale: int = 0  # 사유 저장 뒤 금액이 바뀌어 재확인이 필요한 연구소 수
    cp_contract_registered: bool = True


class OverseasLaborRatioRow(BaseModel):
    """인건비율 한 줄(전체 또는 연구소). ratio가 null이면 분모(개발비)가 0이거나 아직 안 올라와서
    비율을 낼 수 없다는 뜻이다 — 화면은 0%가 아니라 '—'로 적는다."""

    lab_code: str  # "ALL"이면 전체 연구소 합계
    name: str
    total: float  # 개발비(매출), 원
    labor: float  # 인건비, 원
    ratio: float | None = None  # 인건비 ÷ 개발비 × 100


class OverseasLaborRatio(BaseModel):
    """인건비율 = 인건비 ÷ 개발비(매출). 집계 화면의 인건비율 팝업과 같은 값이다.

    분기 · 연간은 월별 비율을 더하거나 평균 내지 않고 "합계끼리" 나눈다(공통 RULE) — 달마다 금액이
    다르면 월별 비율의 평균은 실제 비율과 어긋난다. 그래서 period를 받아 그 기간 합계로 계산한다.
    기준은 원화 · CP 분기 정산 반영(히어로 카드 구성 비율과 같은 기준)이다."""

    yyyymm: int  # 편성 기준연월 YYYYMM 6자리 정수(202609)
    period: str  # y(연간) | q1~q4 | m1~m12
    version: str
    version_type: str = "forecast"  # 집계표(AggregateTable)와 같은 뜻 — 읽은 버전의 종류
    version_code: str = ""  # 읽은 버전이 경영계획이면 그 차수
    version_label: str = ""  # "26.08 실적"
    rows: list[OverseasLaborRatioRow]
    note: str = ""


class AnomalyRuleOut(BaseModel):
    """이상 감지 기준 1건. 쓰지 않는 파라미터는 null이다(급변은 pct+amount, 합계 불일치는 amount …).
    desc는 지금 값이 들어간 설명 문장이라 화면·챗봇이 그대로 읽어 쓸 수 있다.

    목록은 검증 항목마다 **기본 행**(category_key · col_key가 빈 글자 = 시트 전체) 하나와, 그 검사를
    특정 계정 행 · 기간 열에만 다르게 거는 **조건 행**(사용자가 추가한 항목)들이 바로 뒤에 이어 온다.
    조건 행의 값은 그 대상에 실제로 적용되는 값이고(안 정한 값은 기본 행 것을 물려받아 채워서 준다),
    label은 사용자가 붙인 이름이다(안 붙였으면 기본 행 이름)."""

    # anomaly_rules.id. 조건 행을 지울 때 쓴다. 기본 행이 아직 테이블에 없으면 null.
    id: int | None = None
    rule_key: str
    label: str
    # 이 기준을 거는 대상 — 빈 글자면 모든 행 · 모든 열. target은 그걸 읽는 말("전체" · "급여 행 · 12월 열").
    category_key: str = ""
    col_key: str = ""
    target: str = "전체"
    sheet: str = ""
    enabled: bool = True
    pct: float | None = None
    amount: float | None = None # $(저장 단위). amount_unit이 "명"인 항목(인력 증감)은 인원
    ratio: float | None = None
    amount_unit: str = "$"
    desc: str = ""
    # 기본 행만 채운다 — 이 항목에 조건 행을 붙일 때 고를 수 있는 대상.
    # row_kind: "leaf" 입력 계정 · "group" 소계·합계 행 · "any" 둘 다 · "" 행을 고를 수 없다.
    # col_opts: 고를 수 있는 기간 열 [[col_key, 이름], …]. 비어 있으면 열을 고를 수 없다.
    row_kind: str = ""
    col_opts: list[list[str]] = []


class AnomalyRuleIn(BaseModel):
    """기준 변경. 보낸 항목만 바뀐다(pct만 보내면 amount는 그대로) — "50% 넘는것만 알려줘"는
    비율만 바꾸는 말이고, 그때 금액 하한까지 초기화되면 경고 범위가 엉뚱하게 달라진다.
    reset=true면 그 기준을 기본값으로 되돌린다("기준 원래대로").

    category_key · col_key를 채워 보내면 그 계정 행 · 기간 열에만 거는 조건 행을 바꾼다 — 없으면 새로
    만든다(값을 안 보낸 항목은 기본 행 값을 따른다). 조건 행은 reset 대신 삭제로 없앤다.
    챗봇의 검증 항목 추가가 이 경로다 — label로 그 항목의 이름을 붙인다(기본 항목 이름은 못 바꾼다)."""

    rule_key: str
    category_key: str = ""
    col_key: str = ""
    # 추가한 항목(조건 행)의 이름. None이면 안 건드린다, 빈 글자면 이름을 지운다(기본 항목 이름으로 보인다).
    label: str | None = None
    enabled: bool | None = None
    pct: float | None = None
    amount: float | None = None
    ratio: float | None = None
    reset: bool = False
    source: str = "screen"  # chat | screen | reset — 이력에 남는다
    note: str = ""  # 무슨 말로 바꿨는지(챗봇 요청 문장)


class AnomalyRuleLogOut(BaseModel):
    rule_key: str
    # 어느 대상의 기준이 바뀌었나(빈 글자 = 전체). before가 null이면 조건 행 추가, after가 null이면 삭제.
    category_key: str = ""
    col_key: str = ""
    target: str = "전체"
    before: dict | None = None
    after: dict | None = None
    source: str = ""
    note: str = ""
    changed_at: datetime


class OutsRowIn(BaseModel):
    """외주용역 목록 한 줄 — 기간 합 대조 · 전실행 건별 대조에 쓴다(저장 경로와 무관).
    project · company · description은 건을 전실행과 짝짓는 키다(저장된 외주용역 행과 같은 세 칸)."""

    label: str = ""
    months: list[float | None] = []
    periods: list[float | None] = []
    project: str = ""
    company: str = ""
    description: str = ""


class AnomalyFinding(BaseModel):
    """이상 감지 1건. category_key·month로 화면이 어느 칸을 표시할지 정한다(month=null이면 행 전체)."""

    rule: str
    rule_label: str
    category_key: str
    category_label: str
    month: int | None = None
    # 칸이 여럿인 기준(빈칸 등)은 months로 묶는다. 1~12는 달, 13~16은 1Q~4Q, 17은 연간.
    months: list[int] = []
    message: str
    value: float | None = None
    base: float | None = None
    rate: float | None = None
    # 외주용역처럼 계정이 아니라 행 이름으로 가리키는 경우의 그 행 이름.
    row_label: str = ""
    # 증감분석에서 어느 블록인지("y"=연간 · "m"=당월). 화면이 그 블록 칸만 표시한다.
    block: str = ""
    # 그 블록에서 문제가 있는 칸("plan" · "prev" · "cur") — 블록 전체가 아니라 이 칸만 표시한다.
    fields: list[str] = []
    # 외주용역 건별 변동(outs_prev)의 종류 — "new"(신규) · "change"(변동) · "ended"(종료, 파일에 그 행이 없다).
    kind: str = ""


class AnomalyScanIn(BaseModel):
    """반영 전 업로드 값을 검사한다. vals를 주면 그 값으로(=대기 중인 파일), 안 주면 이미 저장된
    값으로 검사한다([계정 확정] 전에 "남아 있는 이상"을 세는 쪽이 이 경로를 쓴다).

    급변·단위(배수)를 비교할 전실행은 **서버가 푼다**(version_type · yyyymm의 직전 버전 — 증감분석과 같은
    해석기). 호출하는 쪽이 비교 상대를 보내지 않는다 — 화면이 따로 계산하면 실적 버전(전실행 = 같은
    달 속보)에서 틀린 달을 고르게 된다. base_yyyymm · base_version은 받지 않는다(보내도 무시된다)."""

    lab_pk: str
    version_type: str
    yyyymm: int
    vals: dict[str, list[float | None]] | None = None
    # 파일에 적혀 온 소계·합계 행(계정 키 → 12개월). 합계 불일치 검사에만 쓴다.
    sums: dict[str, list[float | None]] | None = None
    # 파일에 적혀 온 소계·합계 행의 1Q~4Q·연간 칸(계정 키 → 5칸). 합계 불일치를 칸마다 볼 때 쓴다.
    sum_periods: dict[str, list[float | None]] | None = None
    # 몇 년째 시트인가(0 = 버전의 해, 1 = 다음 해). 다음 해 시트는 실적 달이 없어 실적 월 변경 검사를 안 한다.
    year_offset: int = 0
    # 계정 키 → 증감사유 텍스트. 사유 누락 검사에만 쓴다.
    reasons: dict[str, str] | None = None
    # 전실행을 연구소 단위(파트 합)로 읽는다 — 증감분석·외주용역 시트는 연구소 전체 값이라서.
    # 비용 시트는 파트별로 오므로 켜지 않는다.
    base_lab_wide: bool = False
    # 파일에 적혀 온 분기·연간 칸(계정 키 → [1Q,2Q,3Q,4Q,연간]). 월 합과 대조한다.
    # 빈칸은 null로 보낸다 — 0으로 바꿔 보내면 "0이라고 적어 보냈다"가 되어 전부 불일치로 걸린다.
    periods: dict[str, list[float | None]] | None = None
    # 외주용역 목록의 업체 행(월 12칸 + 분기·연간 칸). 계정이 아니라 행 이름으로 가리킨다.
    outs_rows: list[OutsRowIn] | None = None
    # 외주용역 시트에 적혀 온 Total 줄(months 12칸 · periods 1Q~4Q·연간). 비용 시트 외주용역비(cost_vals["outs"])와 맞댄다.
    outs_total: OutsRowIn | None = None
    # 증감분석 시트 값(계정 키 → {"y": 연간 블록, "m": 당월 블록} → {plan, prev, cur}). 업로드 파싱 결과 모양 그대로.
    analysis: dict[str, dict[str, dict[str, float | None]]] | None = None
    # 같은 파일로 온 비용 시트의 월별 값(계정 키 → 12개월) — 증감분석 당월 열 대조에만 쓴다(반영 전이라 DB에 없다).
    # 파트가 나뉜 연구소는 파트를 합쳐 보낸다(TOTAL 제외). 안 보내면 대조를 건너뛴다.
    cost_vals: dict[str, list[float | None]] | None = None
    # 파일에 실제로 있던 기간 열 키("m1".."m12" · "q1".."q4" · "y") — 열 누락 검사가 양식과 대조한다.
    # 안 보내면 그 검사를 건너뛴다(열 목록을 모르는 호출이 "열이 다 없다"가 되면 안 된다).
    cols: list[str] | None = None
    # 당월이 몇 월인지(메시지에만 쓴다). 안 주면 "당월"로 적는다.
    basis_month: int | None = None
    # 이번 검사에만 적용할 임시 기준("이번만 50%로 봐줘") — 저장하지 않는다.
    overrides: dict[str, dict] | None = None
    # 계정 목록에 없는 행(추가 행으로 들어갈 행) — 미리보기 17칸 계산에만 쓴다.
    extra_rows: list["PreviewExtraIn"] | None = None
    # 총계 시트 카드(…:TOTAL)일 때 같은 파일의 파트 시트 값(파트 pk -> 계정 키 -> 12개월).
    # 총계는 파트 합으로 저장되므로 파일 총계를 그 합과 맞대 본다. 파일에 없는 파트는 저장된 원본을 쓴다.
    part_vals: dict[str, dict[str, list[float | None]]] | None = None


class PreviewExtraIn(BaseModel):
    label: str
    v: list[float | None] = []
    per: list[float | None] | None = None


class AnomalyScanResult(BaseModel):
    lab_pk: str
    findings: list[AnomalyFinding]
    # 기준별 건수 — 화면이 "급변 3 · 사유 누락 1"처럼 요약을 띄운다.
    counts: dict[str, int] = {}
    rules: list[AnomalyRuleOut] = []
    # 검사하지 못한 기준과 이유 — 비워 두면 "이상 없음"으로 읽힌다.
    skipped: list[str] = []
    # 급변·단위(배수)가 실제로 비교한 전실행("26.08 실적"). 비교할 값이 없었으면 빈 글자.
    base_label: str = ""
    # 업로드 미리보기 표(vals를 보낸 검사만) — 계정 키 → 17칸. preview_calc = 하위 합으로 만든 소계 줄,
    # preview_extra = 추가 행 17칸.
    preview: dict[str, list[float | None]] = {}
    preview_calc: list[str] = []
    # 파일의 소계 · 분기 · 연간 칸을 쓰지 않고 전부 계산한 17칸 — [계산값으로 반영]이 어긋난 칸을 이 값으로 바꾼다.
    preview_computed: dict[str, list[float | None]] = {}
    preview_extra: dict[str, list[float | None]] = {}
    # 총계 시트 카드만 — 반영하면 저장되는 파트 합(계정 키 -> 12개월). 파일 총계와 다른 칸은 findings의
    # total_mismatch로 온다. total_from_db = 파일에 없어 저장된 원본을 더한 파트 pk.
    total_calc: dict[str, list[float | None]] | None = None
    total_from_db: list[str] = []


class LaborRatioBlock(BaseModel):
    """인건비율 팝업의 한 블록(전체 · 연구소 · 파트). 세 배열 모두 17칸이다(월 12 + 분기 4 + 연간).

    `/overseas/labor-ratio`와 **다른 표**다 — 그쪽은 원화 · CP 분기 정산 · 한 기간 한 줄이고,
    이 팝업은 달러($ 저장 단위, 화면이 K$로 나눠 보여준다) · CP는 올라온 PL 그대로 · 17칸 · 파트까지 내려간다. 팝업이 "환율과 상관
    없이 비율만 본다"는 화면이라 단위가 다르다.

    ratio는 기간 **합계끼리** 나눈 값이다 — 월별 비율의 평균으로 내면 금액이 작은 달의 비율이
    왜곡되게 끼어든다. 분모가 0이거나 미등록이면 null이고, 그때 화면은 "–"를 그린다(0%가 아니다).
    """

    key: str # ALL | 연구소 코드 | 파트 pk
    label: str
    level: int # 0 전체 · 1 연구소 · 2 파트
    labor: list[float | None]
    dev: list[float | None]
    ratio: list[float | None]


class LaborRatioTable(BaseModel):
    """집계 화면 인건비율 팝업 전체. 블록 순서가 그대로 화면 줄 순서다."""

    yyyymm: int  # 편성 기준연월 YYYYMM 6자리 정수(202609)
    version: str
    version_type: str = "forecast"
    version_code: str = ""  # 읽은 버전이 경영계획이면 그 차수
    version_label: str = ""
    unit: str = "K$" # 화면에 쓰는 표시 단위 이름. 값 자체는 $다(화면이 1000으로 나눈다)
    blocks: list[LaborRatioBlock]
    note: str = ""


class LabMonthlyRow(BaseModel):
    """연구소 **파트** 한 줄의 월별 원화. 마감 전표 매핑 단위가 파트라서 연구소 묶음이 아니다."""

    pk: str
    lab_code: str
    label: str
    months: list[float | None] # 12칸, 원


class LabMonthlyOut(BaseModel):
    """마감 2단계가 쓰는 연구소별 월별 원화 금액(개발비(매출) · CP 분기 보정 반영).

    왜 따로 있나: 마감 화면은 "그 달 전표를 어느 연구소에 붙일까"의 타깃 금액과, 비교 기준이 되는
    12개월 금액이 필요하다. 집계표(②)는 연구소 묶음 단위라 파트가 없고, 히어로(summary)는 합계
    하나뿐이다. 둘 다 이 화면이 쓸 모양이 아니라서 pk 단위로 따로 내려준다.
    """

    yyyymm: int  # 편성 기준연월 YYYYMM 6자리 정수(202609)
    version: str
    version_type: str = "forecast"
    version_code: str = ""  # 읽은 버전이 경영계획이면 그 차수
    version_label: str = ""
    unit: str = "원"
    rows: list[LabMonthlyRow]
    total: list[float | None] # 12칸, 원 — 연구소 전체 합계
    note: str = ""


# ---------- 외주용역 증감(환차 / 환차外) ----------
class VendorFxCell(BaseModel):
    """한 기간의 금액과 분해. 전부 **원화**다 — 저장값은 $이고 환산은 서버가 한다.

    fx(환차 계) = fx_local + fx_usd, 그리고 fx + fx_outside = diff다. 화면이 '계' 열을 따로
    더하지 않게 서버가 같이 준다(두 곳에서 더하면 반올림이 갈린다)."""

    period: str   # y | m1~m12
    label: str    # "연간 (1~12월)" · "당월 (9월)" · "10월"
    cur: float
    base: float
    diff: float
    fx: float
    fx_local: float   # 현지통화→$ 환차 (USD 연구소는 0)
    fx_usd: float     # $→원 환차
    fx_outside: float # 화면 '환차外' = 증감 − 환차 계
    fx_outside_usd_basis: float = 0  # 화면 '환차外 ($→원화 기준)' = 증감 − $→원


class VendorVarianceItem(BaseModel):
    """외주용역 건 하나(과제 · 업체 · 내용으로 짝지은 것)."""

    project: str
    company: str
    description: str
    category: str = ""   # 시트의 Category 칸. 짝짓기 키가 아니라 표시용이다(당월 행 값을 쓴다)
    status: str   # 신규 | 종료 | 동일 | 변동
    cells: list[VendorFxCell]
    # 양식에 붙인 열(외주용역)의 원문 {열 이름: 값} — Category처럼 당월 행 값이다(없으면 비교 버전 값).
    extra: dict[str, str] = {}


class VendorVarianceLab(BaseModel):
    lab_code: str
    name: str
    currency: str
    has_cur: bool
    has_base: bool   # False면 증감 열은 "당월 전액 증가"로 보인다 — 화면이 그 사실을 적어야 한다
    cells: list[VendorFxCell]
    items: list[VendorVarianceItem]


class VendorVarianceResult(BaseModel):
    """외주용역 증감을 환차(현지→$ · $→원) · 환차外로 나눈 표. 비용 증감분석과 **같은 식**
    (services/variance.fx_amounts)을 쓴다."""

    yyyymm: int  # 편성 기준연월 YYYYMM 6자리 정수(202609)
    version_type: str
    version: str
    base_version: str
    version_label: str
    base_label: str
    unit: str = "원"
    labs_without_base: list[str] = []
    total: list[VendorFxCell] = []
    labs: list[VendorVarianceLab] = []
    note: str = ""


class LabHrMetricRow(BaseModel):
    """임금인상률 · 인력 표의 한 행 = 연구소 하나의 전년도 · 경영계획 · 당해년도 값.
    None이면 빈칸(0과 다르다 — 평균 · 합계에서 빠진다)."""

    lab_name: str
    prev_year: float | None = None
    plan: float | None = None
    cur_year: float | None = None


class LabHrMetricRowOut(LabHrMetricRow):
    created_at: datetime
    updated_at: datetime


class LabHrMetricVersionIn(BaseModel):
    """[버전추가] · 버전 저장 payload. 행 목록은 그 버전의 전체다 — 목록에서 빠진 연구소 행은 지운다."""

    category: str
    year: int
    version_name: str
    rows: list[LabHrMetricRow]


class LabHrMetricVersionOut(BaseModel):
    category: str
    year: int
    yyyymm: int  # 이 버전을 등록한 편성 기준월(참고용 — 조회는 연도만 탄다)
    month: int  # yyyymm의 월(화면 표시용)
    editable: bool = True  # 그 해 버전은 언제든 고치거나 지울 수 있다
    version_code: str
    version_name: str
    # 버전의 등록 = 가장 먼저 들어간 행, 수정 = 가장 최근에 바뀐 행.
    created_at: datetime
    updated_at: datetime
    rows: list[LabHrMetricRowOut]
    # 표 맨 아래 "전체" 줄 — 임금인상률은 평균, 인력은 합계. 빈칸은 빼고, 값이 없는 열은 None.
    total: dict[str, float | None]


# ---------- 시뮬레이션 버전(cost_entries.scenario_code) ----------
class CostScenarioIn(BaseModel):
    """[＋ 새 시나리오] payload. 코드(SV01 · SV02 …)는 서버가 매긴다."""

    yyyymm: int
    version_type: str = "forecast"  # forecast(속보) | actual(실적)
    scenario_name: str


class CostScenarioOut(BaseModel):
    yyyymm: int
    version_type: str
    # SV01 · SV02 …(그 달 안에서 만든 순서). 원본(ORG)은 목록에 없다.
    scenario_code: str
    scenario_name: str
    # 그 달의 최종 시나리오인가(cost_scenarios.is_final)
    is_final: bool = False
    created_at: datetime
    updated_at: datetime
    # 이 시나리오에 행이 들어 있는 연구소(pk) 수.
    lab_count: int
    # 잠겼나 — 계정 확정 · 전실행 잠금 전에 만든 시나리오는 수정 · 삭제 불가(services/scenario_lock.py)
    locked: bool = False


class CostScenarioRow(BaseModel):
    """버전 표의 한 줄. 값은 17칸(1~12월 · 1Q~4Q · 연간), 금액은 저장 단위($) 그대로다.
    None은 빈칸(미등록)이다 — 0과 다르다."""

    key: str
    label: str
    label_en: str = ""
    level: int = 0
    format: str  # usd | hc | pct
    memo: bool = False      # 참고 행(개발비(매출) 합계 밖 — IT 관련 비용 · 외주용역비)
    custom: bool = False    # 연구소가 추가한 행
    editable: bool = False  # 값을 넣는 줄(소계 · 비율은 False)
    original: list[float | None]
    final: list[float | None]
    # 수정표 12칸 — 최종본이 원본과 다른 달만 그 값, 같은 달은 None(빈칸).
    override: list[float | None]


class CostScenarioTable(BaseModel):
    yyyymm: int
    version_type: str
    scenario_code: str
    scenario_name: str
    lab_pk: str
    has_origin: bool  # 이 연구소의 원본이 저장돼 있는가
    rows: list[CostScenarioRow]


class CostScenarioSaveIn(BaseModel):
    """[수정] 저장 payload. cells는 수정표 전체다 — 계정 키 -> 12칸($, 빈칸은 None).
    여기 없는 계정 · 빈칸은 원본 값 그대로 최종본이 된다."""

    yyyymm: int
    version_type: str = "forecast"
    scenario_code: str
    lab_pk: str
    cells: dict[str, list[float | None]]


class ScenarioReasonCell(BaseModel):
    """증감분석 버전 수정표의 한 줄(비용항목 × 구간). None/빈 글자 = 원본 그대로."""

    cur_value: float | None = None
    remark_plan: str | None = None
    remark_prev: str | None = None


class ScenarioReasonRow(BaseModel):
    category_key: str
    label: str
    label_en: str = ""
    level: int = 0
    format: str  # usd | hc
    block: str  # y(연간) | m(당월)
    mon_label: str = ""
    # 원본 · 최종본 각각 {plan_value, prev_value, cur_value, diff_plan, diff_prev, remark_plan, remark_prev}
    original: dict
    final: dict
    # 수정표 — 최종본이 원본과 다른 칸만(같으면 None).
    override: ScenarioReasonCell
    # 양식에 붙인 열(증감분석)에 연구소가 채운 원문 {열 이름: 값} — 연간(y) 줄에만 있다. 보여주기만 하고 수정표 대상이 아니다.
    extra: dict[str, str] = {}


class ScenarioReasonTable(BaseModel):
    yyyymm: int
    version_type: str
    scenario_code: str
    scenario_name: str
    lab_code: str
    has_origin: bool
    rows: list[ScenarioReasonRow]


class ScenarioReasonSaveIn(BaseModel):
    """cells 키는 "비용항목|구간"(예: "sal|y"). 여기 없는 줄 · 빈 칸은 원본 그대로다.
    증감(당기 − 경영계획 · 당기 − 전실행)은 서버가 다시 계산한다."""

    yyyymm: int
    version_type: str = "forecast"
    scenario_code: str
    lab_code: str
    cells: dict[str, ScenarioReasonCell]


class ScenarioVendorRow(BaseModel):
    row_no: int
    category: str = ""
    project: str = ""
    company: str = ""
    description: str = ""
    original: list[float | None]  # 17칸($)
    final: list[float | None]
    override: list[float | None]  # 12칸 — 원본과 다른 달만
    # 양식에 붙인 열(외주용역)에 연구소가 채운 원문 {열 이름: 값}. 보여주기만 하고 수정표 대상이 아니다.
    extra: dict[str, str] = {}


class ScenarioVendorTable(BaseModel):
    yyyymm: int
    version_type: str
    scenario_code: str
    scenario_name: str
    lab_code: str
    has_origin: bool
    rows: list[ScenarioVendorRow]
    total_original: list[float | None]
    total_final: list[float | None]


class ScenarioVendorSaveIn(BaseModel):
    """cells 키는 행 번호(row_no, 문자열) → 12칸($, 빈칸 None). 여기 없는 행 · 빈칸은 원본 그대로다."""

    yyyymm: int
    version_type: str = "forecast"
    scenario_code: str
    lab_code: str
    cells: dict[str, list[float | None]]


# ---------- 편성표 원본 · 조정 · 최종 (services/cost_adjust.py) ----------
class CostAdjustRow(BaseModel):
    # "k:계정키"(고정 계정) | "x:행키"(연구소가 추가한 행 — 여러 연구소를 합친 표에서는 "x:행 이름")
    key: str
    label: str
    label_en: str = ""
    level: int = 0
    # 조정을 넣을 수 있는 줄인가(입력 계정 · 추가 행, 연구소(파트) 한 곳일 때만). 소계 · 인력 · 비율은 False
    adjustable: bool
    # 17 × years칸(연도마다 1~12월 · 1~4Q · 연간). 최종 = 원본 + 조정
    orig: list[float | None]
    adjust: list[float | None]
    final: list[float | None]
    # 원본 월 값 12 × years칸 — 원본이 없는 달(None)에는 조정을 넣을 수 없다
    orig12: list[float | None]
    adjust12: list[float | None]
    # 연구소가 파일에 적어 보낸 1Q~4Q · 연간(없는 칸 None) — 화면이 아직 저장 안 한 값과 맞대 보는 데 쓴다
    per: list[float | None] = [None] * 5
    # 소계 줄에 적어 보낸 값이 하위 합과 다른 칸 — 칸 자리(0~16) → 올라온 값(1년차 · 연구소 한 곳일 때만)
    mismatch: dict[int, float] = {}


class CostAdjustTable(BaseModel):
    yyyymm: int
    version_type: str
    scenario_code: str
    # 연구소(파트) pk | 연구소 코드(총계) | "ALL"
    pk: str
    editable: bool
    # 몇 해치인가 — orig · adjust · final은 17 × years칸(1년차 17칸, 2년차 17칸 …)
    years: int = 1
    # 조정을 넣을 수 있는 달(1~12) — 전망 달만(속보 M → M~12월, 실적 M → M+1~12월). 원본 · 합계 범위 · 경영계획은 빈 목록
    months: list[int] = []
    # 조정이 들어간 월 칸 수
    n_adjusted: int
    rows: list[CostAdjustRow]
    # 저장(PUT) 뒤 새 지문 — 조정도 cost_entry_details를 고치므로 화면의 저장 지문이 바뀐다
    state_token: str = ""


class CostAdjustSaveIn(BaseModel):
    """조정 저장(시나리오 비용 표 [수정]의 [저장]). cells: 행 키("k:sal" · "x:행키") → 12칸(빈칸 = 조정 없음). 보낸 행만 바꾼다."""

    yyyymm: int
    version_type: str = "forecast"
    scenario_code: str = "ORG"
    pk: str
    cells: dict[str, list[float | None]]


class CostAdjustPreviewIn(BaseModel):
    """수정 모드 미리보기 — 저장하지 않고 다시 계산만 한다. adjust/final: 행 키 → {월(0~11): 값 | null}.
    조정을 고친 칸은 그 값, 최종을 고친 칸은 조정을 역산한다(조정 = 최종 − 원본). 원본은 그대로다."""

    yyyymm: int
    version_type: str = "forecast"
    scenario_code: str = "ORG"
    pk: str
    adjust: dict[str, dict[int, float | None]] = {}
    final: dict[str, dict[int, float | None]] = {}
    # 저장하지 않은 원본 고침 — 원본을 그 값으로 보고 다시 계산한다(최종 = 새 원본 + 조정)
    orig: dict[str, dict[int, float | None]] = {}
    # 저장하지 않은 파일 분기 · 연간 칸(0~3 = 1Q~4Q, 4 = 연간; null = 파일 칸 없음)
    per: dict[str, dict[int, float | None]] = {}


class CostAdjustBulkIn(BaseModel):
    """[값 일괄 수정] — 고른 계정 × 고른 월의 최종을 value만큼 바꾸도록 조정 칸을 다시 계산한다(저장은 안 함).
    adjust는 표에서 고쳐 놓고 저장 안 한 조정(미리보기와 같은 모양) — 그 위에 더한다.
    mode=amt면 value는 저장 단위($) 금액, pct면 칸마다 원본의 value%."""

    yyyymm: int
    version_type: str = "forecast"
    scenario_code: str = "ORG"
    pk: str
    adjust: dict[str, dict[int, float | None]] = {}
    # 행 키("k:sal" · "x:행키") — 하위 계정만(소계 · 비율 · 인력은 400)
    keys: list[str]
    # 월 자리 0~11
    months: list[int]
    mode: Literal["amt", "pct"] = "amt"
    value: float


class CostAdjustLoadAllIn(BaseModel):
    """[모든 연구소에 불러오기] — 대상은 이 달(yyyymm · version_type)의 시나리오 scenario_code, 불러올 곳은 규칙대로
    (기본: 속보 M ← 실적 M-1, 실적 M ← 속보 M — src_yyyymm · src_version_type으로 바꿀 수 있다)의 시나리오 src_code. 전망 달만 바꾼다. dry_run이면 세기만 한다."""

    yyyymm: int
    version_type: str = "forecast"
    scenario_code: str = "ORG"
    src_code: str
    # 불러올 버전 — 안 주면 기본값(속보 M ← 실적 M-1, 실적 M ← 속보 M)
    src_yyyymm: int | None = None
    src_version_type: str | None = None
    dry_run: bool = True


class CostAdjustLoadLab(BaseModel):
    pk: str
    name: str
    # 바뀌는(바뀐) 조정 칸 수 — 전망 달만
    n: int


class CostAdjustLoadAllOut(BaseModel):
    # 바꾼 달(1~12)
    months: list[int]
    # 불러온 곳("26.10 실적")
    src_label: str
    labs: list[CostAdjustLoadLab]
    n: int
    # 대상 시나리오에 없는 추가 행이라 건너뛴 줄 수(dry_run이면 0)
    skipped: int = 0
    # 저장(dry_run=false) 뒤 새 지문
    state_token: str = ""


class CostAdjustBulkOut(BaseModel):
    # 고른 계정의 새 조정 12칸(조정 없음 = None) — 화면이 표의 그 줄 조정 칸을 이 값으로 바꾼다
    cells: dict[str, list[float | None]]
    # 값이 바뀐 칸 수(비중 방식에서 원본이 없는 칸은 건너뛴다)
    n: int


class CategoryEditIn(BaseModel):
    """[업로드 양식 관리] 창(또는 비용 표 [수정])의 한 줄. 기존 계정은 code로 찾고, is_new면 새 계정을 만든다.
    새 계정의 code가 비면 서버가 Cost Element로 약자를 만든다(기존 코드와 겹치면 숫자를 붙인다).
    상위 계정 · 순서는 지금 편성 중인 달부터 적용된다(지난달 계층은 그대로). parent_code가 비면 최상위다."""

    code: str
    name: str
    description: str | None = None
    parent_code: str | None = None
    sort_order: int = 0
    is_active: bool = True
    is_new: bool = False
    # 1Q~4Q · 연간을 월 합(sum)으로 낼지 월 평균(avg)으로 낼지 — 모든 달 공통. None이면 지금 값을 그대로 둔다.
    period_agg: Literal["sum", "avg"] | None = None
    # [행 삭제] — 지금 편성 중인 달부터 계정을 뺀다(지난달 계층 · 값은 그대로). 뺀 계정을 다시 넣으려면 False로 보낸다.
    removed: bool = False


class CategoryOut(CommonCodeOut):
    """[업로드 양식 관리] · 화면 계정 목록의 한 줄 — 공통코드에 분기 · 연간 집계 방식과 그 달 삭제 여부를 붙인다."""

    period_agg: str = "sum"
    # 그 달부터 뺀 계정(목록을 include_removed로 받을 때만 온다) — 다시 넣을 후보로 보여준다
    removed: bool = False


class SheetNameIn(BaseModel):
    """양식 시트명 한 줄 — 시트 종류 공통코드(OVERSEAS_SHEET_TYPE)의 description에 저장한다."""

    code: str
    sheet_name: str
    # 양식에 넣을지 — False면 내려받는 양식 · 업로드 현황에서 빠진다(이미 올린 값은 그대로). 없으면 그대로 둔다.
    is_active: bool | None = None


class CategoryUsageOut(BaseModel):
    """원본(ORG)에 0이 아닌 금액이 저장된 계정. 사용 중지 경고에 쓴다."""

    code: str
    months: list[int]   # 금액이 있는 편성 기준월(yyyymm), 오름차순
    labs: int           # 금액을 낸 연구소 수(파트는 묶어서 연구소 단위)


class ExtraSheetIn(BaseModel):
    """추가 시트 만들기 · 고치기 — 시트명과 머리글."""

    sheet_name: str
    columns: list[str] = []


class ExtraSheetOut(BaseModel):
    id: int
    sheet_name: str
    columns: list[str]
    sort_order: int
    from_yyyymm: int
    to_yyyymm: int | None = None


class FormColIn(BaseModel):
    """양식 열 만들기 · 이름 바꾸기 — 시트(cost 비용 · rsn 증감분석 · outs 외주용역) 오른쪽에 붙일 머리글.
    이름 바꾸기에서는 sheet를 보지 않는다 — 열이 원래 속한 시트를 따른다."""

    label: str
    sheet: Literal["cost", "rsn", "outs"] = "cost"


class FormColOrderIn(BaseModel):
    """양식 열 순서 — 그 시트 · 그 달 양식에 붙는 열 id를 왼쪽부터 전부 적는다."""

    ids: list[int]
    sheet: Literal["cost", "rsn", "outs"] = "cost"


class FormColOut(BaseModel):
    id: int
    sheet: str
    # 처음부터 있던 열이면 그 종류(models.OverseasFormCol.fixed_key), [+ 열 추가]로 붙인 열이면 None
    fixed_key: str | None = None
    label: str
    sort_order: int
    from_yyyymm: int
    to_yyyymm: int | None = None


class OutsRowIn(BaseModel):
    """외주용역 시트 양식에 미리 적어 둘 줄 — 네 칸 중 하나는 채워야 한다."""

    category: str = ""
    project: str = ""
    company: str = ""
    description: str = ""


class OutsRowOut(OutsRowIn):
    id: int
    sort_order: int
    from_yyyymm: int
    to_yyyymm: int | None = None


class ExtraSheetDataIn(BaseModel):
    """추가 시트 한 장(연구소 하나)의 업로드 값 — 시트 원문(행 × 칸)."""

    sheet_id: int
    lab_code: str
    version_type: str
    yyyymm: int
    version_code: str = ""
    grid: list[list[str | float | int | None]] = []
    source_file: str = ""


class ExtraSheetDataOut(BaseModel):
    sheet_id: int
    lab_code: str
    grid: list[list[str | float | int | None]]
    source_file: str = ""
    uploaded_at: datetime | None = None


# ---------- 비용 기간 조회(POST /overseas/cost-query) — 규칙은 QUERY.md ----------
class CostQuerySpec(BaseModel):
    """조회 조건 — 기준 버전을 뺀 나머지. 저장한 조회(saved_queries.spec)가 이 모양이다."""

    # 조회할 연도 범위. 둘 다 비우면 기준 버전의 해 하나
    from_year: int | None = None
    to_year: int | None = None
    grain: Literal["month", "quarter", "year"] = "month"
    # 연구소 코드 · 파트 pk · "ALL". 비우면 split이 정한다
    labs: list[str] | None = None
    # sum = 전체 연구소 한 줄 묶음 | lab = 연구소마다 | part = 파트마다
    split: Literal["sum", "lab", "part"] = "sum"
    # 계정 키("sal" · "labor" · "tot" …) · 계정 이름 · 추가 행 이름. 비우면 표의 모든 줄
    categories: list[str] | None = None
    value: Literal["final", "orig", "adjust"] = "final"
    # 버전마다 펼치기 — 주면 연도 범위 안 달마다 이 종류의 버전을 하나씩 읽어 그 해 1~12월 · 1~4Q · 연간을
    # 버전 순서대로 옆으로 잇는다(grain은 쓰이지 않는다). 비우면 해마다 버전 하나
    version_types: list[Literal["forecast", "actual"]] | None = None


class CostQueryIn(CostQuerySpec):
    """취합 비용표를 여러 해 · 여러 연구소 · 고른 계정으로 한 번에 읽는 조건 = 기준 버전 + 조회 조건."""

    # 기준 버전 = 화면이 보는 버전. scenario_code를 비우면 그 달의 최종 시나리오
    yyyymm: int
    version_type: str = "forecast"
    scenario_code: str | None = None


class SavedQueryIn(BaseModel):
    """조회 저장. 같은 이름이 있으면 409 — overwrite=true로 다시 보내면 그 이름의 조건을 바꾼다."""

    name: str
    spec: CostQuerySpec
    overwrite: bool = False


class SavedQueryOut(BaseModel):
    id: int
    name: str
    spec: CostQuerySpec
    # 조건을 한 줄로 푼 글 — 목록과 승인 카드가 같은 문장을 쓴다
    summary: str
    updated_at: datetime


class CostQuerySource(BaseModel):
    """그 해를 어느 버전에서 읽었나. has_data가 False면 그 해 칸은 전부 빈칸이고 note가 이유다."""

    year: int
    yyyymm: int
    version_type: str
    scenario_code: str
    label: str  # "25.12 실적"
    has_data: bool
    note: str = ""


class CostQueryPeriod(BaseModel):
    key: str  # "2025-01" | "2025-Q1" | "2025" | 버전마다: "202503-forecast-01" · "202503-forecast-Q1" · "202503-forecast-Y"
    label: str  # "25.01" | "25.1Q" | "2025년" | 버전마다: "1월" · "1Q" · "연간"
    year: int
    # 이 칸을 읽은 버전 — sources의 몇 번째인가
    source: int = 0


class CostQuerySeries(BaseModel):
    scope: str  # "ALL" | 연구소 코드 | 파트 pk
    scope_label: str
    key: str  # 비용표의 줄 키 — "k:계정키" | "x:행키"
    label: str
    label_en: str = ""
    level: int = 0
    # usd = 달러 금액($ 단위) | hc = 명 | pct = %
    format: str
    # periods와 같은 순서 · 같은 길이. None = 올라온 값이 없음
    values: list[float | None]


class CostQueryOut(BaseModel):
    yyyymm: int
    version_type: str
    scenario_code: str
    grain: str
    value: str
    sources: list[CostQuerySource]
    periods: list[CostQueryPeriod]
    series: list[CostQuerySeries]
    n_cells: int
    # 조회 조건을 한 줄로 푼 글("2024 ~ 2026년 · 연도별 · 연구소마다 · 인건비") — 결과 창 제목 줄이 그대로 쓴다.
    summary: str = ""


class CostMetricPick(BaseModel):
    """표준 계산식 하나를 고른 것(QUERY.md 11절). basis는 사용자가 고른 기준이다."""

    # average(평균) | per_head(인당 값) | share(비중) | change(증감률)
    metric: Literal["average", "per_head", "share", "change"]
    basis: str
    # 마지막 기간의 값으로 줄을 세운다. 비우면 표의 순서
    sort: Literal["desc", "asc"] | None = None
    # 평균만: True면 해마다 따로, False면 조회한 기간 전체를 하나로
    by_year: bool = False


class CostMetricIn(CostQueryIn, CostMetricPick):
    """비용 기간 조회 조건 + 표준 계산식. grain은 계산식이 정하므로 쓰이지 않는다."""


class CostMetricCell(BaseModel):
    period: str  # "2026" | "2026-03" | "2023~2026"
    # 계산한 값. None = 계산하지 않음(note가 이유)
    value: float | None
    # 계산에 넣은 값 — 이름 → 값("합계" · "달 수" · "금액" · "인원" …)
    inputs: dict[str, float | int | str | None]
    note: str = ""


class CostMetricRow(BaseModel):
    scope: str
    lab: str
    key: str
    label: str
    # 계산한 값의 단위: usd = $ | hc = 명 | pct = %
    format: str
    cells: list[CostMetricCell]


class CostMetricOut(BaseModel):
    metric: str
    metric_label: str
    basis: str
    basis_label: str
    # 식을 말로 푼 글 — 답과 근거에 그대로 싣는다
    formula: str
    unit: str
    summary: str = ""
    sources: list[CostQuerySource]
    rows: list[CostMetricRow]


class CostAnalysisIn(BaseModel):
    """비용 기간 조회 + 그 결과를 가공할 코드. 코드는 조회 결과 파일만 읽는다(QUERY.md 9절)."""

    query: CostQueryIn
    code: str
    # 표준 계산식 — 주면 서버가 계산한 값을 metric.csv · metric.json으로 같이 넘긴다(코드가 다시 계산하지 않게).
    metric: CostMetricPick | None = None
    # 스킬 폴더 이름 — 주면 그 스킬의 양식 · 코드 파일을 조회 결과와 같은 입력 폴더에 넣는다(skills.py).
    skill: str | None = None


class CostAnalysisFile(BaseModel):
    name: str
    size: int
    # 받기 주소의 열쇠 — GET /overseas/cost-analysis/files/{token}/{name}
    token: str


class CostAnalysisOut(BaseModel):
    ok: bool
    timed_out: bool
    stdout: str
    stderr: str
    files: list[CostAnalysisFile]
    # 상한을 넘어 가져오지 않은 파일(이름: 이유)
    dropped: list[str]
    summary: str
    sources: list[CostQuerySource]
