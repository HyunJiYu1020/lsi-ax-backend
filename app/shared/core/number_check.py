"""챗봇 답의 숫자를 서버가 낸 숫자와 대조한다.

답에 쓰인 숫자는 도구 결과 · 사용자가 친 글 · 화면이 보낸 값 가운데 하나여야 한다. 거기 없는 숫자는 모델이 머리로
계산했거나 지어낸 것으로 본다 — 계산은 서버 도구가 하고 모델은 그 결과를 옮겨 적기만 한다. 프롬프트로만 시키면 가끔
어기므로 답을 내보내기 전에 코드로 막는다.

같은 숫자로 보는 범위: 천 단위 환산(K$ ↔ $ ↔ 백만), 비율 ↔ %, 표시 자릿수에서의 반올림 · 버림, 부호.
검사하지 않는 숫자: 연도 · 연월 · 날짜 · 버전 이름(26.11 속보), 개수 · 순번(12개월, 3곳), 단위 없는 두 자리 이하 정수.

여기서 확인하는 것은 "서버가 낸 숫자인가"까지다. 그 숫자가 질문에 맞는 숫자인지(다른 칸의 값을 옮겨 적었는지)는 가리지 못한다.
"""

import json
import re
from bisect import bisect_left
from typing import Any, Iterable, NamedTuple

# 서버 값과 답의 값 사이에 허용하는 환산. 억 · 만 환산은 넣지 않는다 — 넓힐수록 우연히 맞는 숫자가 늘어 검사가 무뎌진다.
SCALES = (1.0, 1e3, 1e-3, 1e6, 1e-6, 100.0)

_NUMBER = r"(?:\d{1,3}(?:,\d{3})+(?!\d)|\d+)(?:\.\d+)?(?:[eE][-+]?\d+)?"
# 서버 쪽 글: 앞이 숫자 · 소수점만 아니면 모두 줍는다(많이 주울수록 안전하다).
_KNOWN = re.compile(r"(?<![\d.])" + _NUMBER)
# 답: 이름 · 코드 · 파일명에 붙은 숫자(SV01, k:hc2, 결과_2026.xlsx)는 값이 아니다.
_CLAIM = re.compile(r"(?<![A-Za-z0-9_.])" + _NUMBER)
_CODE = re.compile(r"```.*?```|`[^`\n]*`", re.S)

_VALUE_UNIT = re.compile(r"\s?(?:%|％|퍼센트|명|[KkM]\$|\$|달러|원|억|만|천|백만|배|bp\b|p\b)")
_MONEY_BEFORE = re.compile(r"(?:\$|₩)\s?$")
# 개수 · 순번 · 기간을 세는 말. 숫자에 바로 붙은 것만 본다.
_COUNT_UNIT = re.compile(
    r"(?:개월|개년|개|건|줄|행|열|곳|번째|번|차|회|위|가지|종|쪽|장|칸|단계|자리|년|월|일|주|시간|분기|반기|분|초|등)"
)
_VERSION_WORD = re.compile(r"\s?(?:속보|실적|경영계획|계획|전망|기준|버전|마감)")
_YEAR_MONTH = re.compile(r"(?:19|20|21)\d\d\.(?:0?[1-9]|1[0-2])")  # 2026.11
_YYYYMM = re.compile(r"(?:19|20|21)\d\d(?:0[1-9]|1[0-2])")  # 202611
_SHORT_YEAR_MONTH = re.compile(r"\d\d\.(?:0[1-9]|1[0-2])")  # 26.11


class Claim(NamedTuple):
    text: str  # 답에 적힌 그대로
    value: float
    unit: float  # 표시된 마지막 자리의 크기(정수 1, 소수 한 자리 0.1)


def _split(token: str) -> tuple[float, float]:
    mantissa, _, exponent = token.lower().partition("e")
    power = int(exponent) if exponent else 0
    decimals = len(mantissa.partition(".")[2])
    return float(token.replace(",", "")), 10.0 ** (power - decimals)


def _from_text(text: str) -> list[float]:
    out: list[float] = []
    for m in _KNOWN.finditer(text):
        token = m.group()
        out.append(_split(token)[0])
        if "," in token:
            # "100,200,300"은 천 단위 쉼표일 수도, 쉼표로 이어 쓴 세 값일 수도 있어 둘 다 담는다.
            out += [float(piece) for piece in re.sub(r"[eE].*", "", token).split(",")]
    return out


def numbers_in(value: Any) -> list[float]:
    """서버가 낸 값(글 · JSON)에 들어 있는 숫자를 모두 모은다. 부호는 뗀다."""
    if isinstance(value, bool) or value is None:
        return []
    if isinstance(value, (int, float)):
        return [abs(float(value))] if value == value and abs(value) != float("inf") else []
    if isinstance(value, dict):
        return [n for v in value.values() for n in numbers_in(v)]
    if isinstance(value, (list, tuple)):
        return [n for v in value for n in numbers_in(v)]
    text = str(value)
    if text[:1] in "{[":
        try:
            return numbers_in(json.loads(text))
        except ValueError:
            pass
    return _from_text(text)


# 줄 앞의 목록 번호("6. SSIR" · "10) DSRJ")는 순서이지 값이 아니다 — 앞 줄 끝의 '$'에 붙어 금액으로 읽히지 않게 먼저 지운다.
_LIST_MARK = re.compile(r"(?m)^[ \t]*\d{1,3}[.)](?=[ \t])")


def claims(reply: str) -> list[Claim]:
    """답에서 검사할 숫자만 고른다 — 서버 계산의 결과일 수 있는 값."""
    reply = _LIST_MARK.sub(" ", _CODE.sub(" ", reply))
    out: list[Claim] = []
    for m in _CLAIM.finditer(reply):
        token, before, after = m.group(), reply[max(0, m.start() - 3) : m.start()], reply[m.end() : m.end() + 8]
        value, unit = _split(token)
        has_value_unit = bool(_VALUE_UNIT.match(after) or _MONEY_BEFORE.search(before))
        if _YEAR_MONTH.fullmatch(token) or _YYYYMM.fullmatch(token):
            continue
        if _SHORT_YEAR_MONTH.fullmatch(token) and (_VERSION_WORD.match(after) or before.endswith(("'", "’"))):
            continue
        if unit >= 1 and _COUNT_UNIT.match(after):
            continue
        if unit >= 1 and "," not in token and not has_value_unit and (value < 100 or 1900 <= value <= 2199):
            continue
        if value == 0 or (value == 100 and after[:1] in ("%", "％")):
            continue
        out.append(Claim(token, value, unit))
    return out


def unverified(reply: str, sources: Iterable[Any]) -> list[str]:
    """답의 숫자 가운데 서버가 낸 값(sources)에서 찾지 못한 것. 답에 적힌 모양 그대로, 나온 순서로 돌려준다."""
    found = claims(reply)
    if not found:
        return []
    known = sorted({n * s for source in sources for n in numbers_in(source) for s in SCALES})
    out: list[str] = []
    for c in found:
        slack = 1e-9 * max(1.0, c.value)
        # 반올림이면 서버 값이 [값 − 반 자리, 값 + 반 자리], 버림이면 [값, 값 + 한 자리) 안에 있다.
        low, high = c.value - c.unit / 2 - slack, c.value + c.unit - slack
        at = bisect_left(known, low)
        if (at >= len(known) or known[at] >= high) and c.text not in out:
            out.append(c.text)
    return out
