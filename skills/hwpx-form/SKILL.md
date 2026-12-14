---
name: 한글 양식 채우기
description: 조회한 연구소별 금액을 정해진 한글 양식(.hwpx)에 채워 달라는 요청('양식에 맞춰' · '보고 양식으로' · '양식 채워줘'). 양식 얘기 없이 결과를 한글 파일로만 달라는 요청에는 쓰지 않는다.
screens: 취합
---
정해진 한글 양식에 조회 값을 채워 문서를 만든다. 양식의 모양(제목 · 표 · 글꼴)은 바꾸지 않고 값이 들어갈 자리만 채운다.

## 이 스킬의 파일

- `연구소별_금액_양식.hwpx` — 양식. 자리: `{{제목}}` · `{{조건}}` · `{{읽은버전}}` · `{{단위}}`, 표의 늘어나는 줄 `{{줄.연구소}}` · `{{줄.금액}}`.
- `hwpx_fill.py` — 양식의 자리에 값을 넣어 저장하는 함수 `fill(template, out, values, rows)`.

## 하는 법

1. run_cost_analysis를 부른다. 조회 조건은 평소대로 정하고(연구소별로 나누려면 split=lab), `skill`에 이 스킬 이름(`hwpx-form`)을 넣는다 — 넣어야 위 두 파일이 `../in/`에 놓인다.
2. 코드는 아래 틀을 그대로 쓰고, 표시한 곳만 요청에 맞게 고친다.

```python
import json, sys
sys.path.insert(0, "../in")
import pandas as pd
from hwpx_fill import fill

df = pd.read_csv("../in/data.csv")
meta = json.load(open("../in/data.json", encoding="utf-8"))

# 양식의 표는 연구소마다 한 줄 · 금액 한 칸이다 — 계정 하나 · 기간 하나로 좁혀서 넣는다.
one = df[(df["key"] == "k:labor") & (df["period"] == df["period"].iloc[0])]   # ← 요청한 계정 · 기간으로 고친다
rows = [
    {"연구소": r.lab, "금액": None if pd.isna(r.value) else f"{r.value / 1000:,.0f}"}   # $ → K$
    for r in one.itertuples()
]
sources = " · ".join(
    f"{s['year']}년 {s['label']}" if s.get("has_data", True) else f"{s['year']}년 {s.get('note', '없음')}"
    for s in meta["sources"]
)
fill(
    "../in/연구소별_금액_양식.hwpx",
    "연구소별 금액.hwpx",                      # ← 파일 이름은 내용에 맞게
    {"제목": "연구소별 인건비", "조건": "2026년 연간 · 연구소별 · 인건비", "읽은버전": sources, "단위": "K$"},   # ← 요청에 맞게
    rows,
)
for r in rows:
    print(r["연구소"], r["금액"])
```

## 지킬 것

- 양식의 표는 **연구소 × 금액 한 칸**이다. 사용자가 여러 기간 · 여러 계정을 한 표에 달라고 하면 이 양식으로는 못 만든다 — 그렇게 말하고, 양식 없이 한글 파일로 만들지(평소의 run_cost_analysis) 물어라.
- 값이 없는 칸은 `None`으로 넘긴다(`fill`이 '–'로 적는다). 0으로 채우지 마라.
- 금액은 화면 단위에 맞춘다(K$면 1000으로 나눈다). `{{단위}}`에 그 단위를 적는다.
- 문서에 넣은 숫자는 전부 print 한다 — 답에는 print 된 숫자만 쓴다.
- `fill`이 "양식의 자리에 넣을 값이 없다"로 실패하면 values · rows에 그 이름을 빠뜨린 것이다. 이름을 맞춰 다시 부른다.
