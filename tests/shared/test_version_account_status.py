"""버전 × 계정의 "계정 확정" 상태·일시.

화면이 localStorage에 들고 있던 값을 서버로 옮긴 것이라, 테스트도 그 이유를 지킨다:
확정하면 일시가 찍히고, 확정을 취소하면 일시와 단서(note)가 같이 지워진다(공통 RULE:
완료 후 수정 시 작성중 + 일자 삭제).
"""

import pytest
from fastapi import HTTPException
from sqlalchemy import select

from app.shared.endpoints.version import list_version_accounts, update_version_account
from app.shared.models.account import Account
from app.shared.models.version import Version
from app.shared.schemas.version import VersionAccountStatusUpdate as Upd

VERSION_TYPE = "forecast"


@pytest.fixture
def ver(db):
    """테스트용으로 안 쓰는 연월 버전 하나를 연다(바깥 트랜잭션이 롤백되니 DB에는 안 남는다)."""
    v = db.scalar(select(Version).where(Version.yyyymm == 209901, Version.version_type == VERSION_TYPE))
    if not v:
        v = Version(yyyymm=209901, version_type=VERSION_TYPE, status="drafting")
        db.add(v)
        db.flush()
    return v


def _args(ver):
    return dict(yyyymm=ver.yyyymm, version_type=ver.version_type)


def test_confirm_stamps_time_and_note(db, ver):
    """확정하면 확정 일시가 찍히고, "무엇을 알고도 확정했는지"가 note로 남는다 —
    미업로드가 있는데 확정한 총액을 나중에 전체 합계로 오해하지 않게 하는 단서다."""
    out = update_version_account(**_args(ver), account_key="overseas", body=Upd(status="done", note="미업로드 2개 포함 확정"), db=db)

    assert out.status == "done" and out.confirmed_at is not None
    assert out.note == "미업로드 2개 포함 확정"
    listed = list_version_accounts(**_args(ver), db=db)
    assert [(r.account_key, r.status) for r in listed if r.status != "not_started"] == [("overseas", "done")]


def test_unconfirm_clears_time_and_note(db, ver):
    """작성중으로 되돌리면 확정 일시와 note를 같이 지운다 — 되돌렸는데 "미업로드 2개 포함 확정"이
    남아 있으면 그게 지금 상태인 줄 읽힌다."""
    update_version_account(**_args(ver), account_key="overseas", body=Upd(status="done", note="미업로드 2개 포함 확정"), db=db)
    out = update_version_account(**_args(ver), account_key="overseas", body=Upd(status="drafting"), db=db)

    assert out.status == "drafting" and out.confirmed_at is None and out.note == ""


def test_reconfirm_updates_the_time(db, ver):
    """다시 확정하면 일시도 다시 찍는다(예전 확정 시각이 남아 있으면 안 된다)."""
    first = update_version_account(**_args(ver), account_key="overseas", body=Upd(status="done"), db=db)
    update_version_account(**_args(ver), account_key="overseas", body=Upd(status="drafting"), db=db)
    second = update_version_account(**_args(ver), account_key="overseas", body=Upd(status="done"), db=db)

    assert second.confirmed_at is not None and second.confirmed_at >= first.confirmed_at


def test_accounts_without_a_row_come_back_not_started(db, ver):
    """계정 19개를 전부 돌려주고, 행이 없는 계정은 not_started로 온다 — 저장은 안 하되(버전마다
    19개 행을 미리 만들지 않는다) 응답에는 담아서, 빠진 계정의 상태를 화면이 지어내지 않게 한다."""
    listed = list_version_accounts(**_args(ver), db=db)

    assert len(listed) == db.query(Account).count()
    assert {r.status for r in listed} == {"not_started"}
    assert all(r.confirmed_at is None and r.note == "" for r in listed)


def test_unknown_version_or_account_is_rejected(db, ver):
    """열리지 않은 버전이나 없는 계정에는 확정을 남길 수 없다."""
    with pytest.raises(HTTPException) as e:
        update_version_account(yyyymm=199901, version_type=VERSION_TYPE, account_key="overseas", body=Upd(status="done"), db=db)
    assert e.value.status_code == 404

    with pytest.raises(HTTPException) as e:
        update_version_account(**_args(ver), account_key="nope", body=Upd(status="done"), db=db)
    assert e.value.status_code == 404

    with pytest.raises(HTTPException) as e:
        update_version_account(**_args(ver), account_key="overseas", body=Upd(status="made_up"), db=db)
    assert e.value.status_code == 400


# ---------- 버전 완료는 계정 확정에서 따라온다 (services/version_sync) ----------
def _confirm_all(db, ver):
    keys = list(db.scalars(select(Account.key)))
    out = None
    for k in keys:
        out = update_version_account(**_args(ver), account_key=k, body=Upd(status="done"), db=db)
    return keys, out


def test_last_account_confirm_completes_the_version(db, ver):
    """계정 전부가 완료되는 순간 버전이 완료되고 완료 일자가 찍힌다 — 사람이 버전을 따로 확정하지 않는다.
    마지막 계정 하나 전까지는 작성 중 그대로다."""
    keys = list(db.scalars(select(Account.key)))
    for k in keys[:-1]:
        out = update_version_account(**_args(ver), account_key=k, body=Upd(status="done"), db=db)
        assert out.version_done is False
    out = update_version_account(**_args(ver), account_key=keys[-1], body=Upd(status="done"), db=db)

    assert out.version_done is True and out.version_completed_on is not None
    db.refresh(ver)
    assert ver.status == "done" and ver.confirmed_at == out.version_completed_on


def test_unconfirming_a_done_account_reopens_the_version(db, ver):
    """완료된 버전에서 계정 하나를 확정 취소하면(= 완료 후 수정) 버전이 작성 중으로 돌아가고 완료 일자가
    지워진다. 다시 열린 날은 남는다 — 다음 버전 화면이 "직전 버전 값 변경됨"을 띄우는 근거다."""
    keys, _ = _confirm_all(db, ver)
    out = update_version_account(**_args(ver), account_key=keys[0], body=Upd(status="drafting"), db=db)

    assert out.version_done is False and out.version_completed_on is None
    assert out.version_reopened_on is not None
    db.refresh(ver)
    assert ver.status == "drafting" and ver.confirmed_at is None and ver.reopened_at is not None


def test_confirming_one_account_does_not_undo_an_already_done_version(db):
    """1~8월처럼 버전 단위로 이미 완료된 버전에는 계정별 행이 없다. 거기서 계정 하나를 새로 확정했다고
    "아직 다 안 끝났다"며 작성 중으로 내리면 아무것도 안 바뀌었는데 완료가 풀린다."""
    v = Version(yyyymm=209902, version_type=VERSION_TYPE, status="done")
    db.add(v)
    db.flush()
    out = update_version_account(yyyymm=209902, version_type=VERSION_TYPE, account_key="overseas", body=Upd(status="done"), db=db)

    assert out.version_done is True
    db.refresh(v)
    assert v.status == "done" and v.reopened_at is None
