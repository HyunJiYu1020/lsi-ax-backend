"""업로드 미리보기 표(services/preview.py) — 반영 전 파일 값으로 17칸을 서버가 만든다. DB를 쓰지 않는다."""

from types import SimpleNamespace

from app.accounts.overseas.services.preview import preview_extra, preview_table

N = [None] * 9


def test_leaf_uses_file_quarter_else_month_sum_and_keeps_blanks():
    t, _ = preview_table({"sal": [1.0, 2.0, None] + N}, {}, {"sal": [100.0, None, None, None, None]})
    assert t["sal"][:3] == [1.0, 2.0, None]
    assert t["sal"][12] == 100.0  # 파일에 적힌 1Q
    assert t["sal"][13] is None  # 2Q는 월이 다 비어 있다 — 0이 아니다
    assert t["sal"][16] == 3.0  # 연간은 월 합


def test_group_uses_file_sum_else_leaf_sum_and_headcount_averages():
    t, calc = preview_table(
        {"sal": [1.0, 2.0, 3.0] + N, "bonus": [10.0, None, None] + N, "hc": [10.0, 20.0, None] + N},
        {"labor": [50.0, None, None] + N},
        {},
    )
    assert t["labor"][:3] == [50.0, 2.0, 3.0]  # 1월은 파일 소계, 나머지는 리프 합
    assert t["labor"][12] == 55.0 and "labor" not in calc and "hr" in calc
    assert t["hc"][12] == 15.0 and t["hc"][16] == 15.0  # 인력은 평균
    assert "pct" not in t


def test_extra_rows():
    x = preview_extra([SimpleNamespace(label="Cloud", v=[5.0, 5.0], per=None)])
    assert x["Cloud"][12] == 10.0 and x["Cloud"][16] == 10.0
