"""Mail provider section of the Settings page (PRD mail settings §7, §11, §13.2, B111): who may use it, saving and
switching, and the secret never answered, logged or recorded."""

import logging
from collections.abc import Callable

import pytest
from cryptography.fernet import Fernet
from fakes import add_mail_account
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from pyservices.core import clock
from pyservices.core.crypto import Crypto
from pyservices.core.models.core import CoreChangeSet, CoreFieldChange, CoreFieldChangeSecret, CoreMailAccount

from .conftest import bearer
from .test_airports import assert_error

BASE = "/api/v1/onboarding/mail-accounts"
TENANT = "11111111-2222-3333-4444-555555555555"
CLIENT = "AAAAAAAA-BBBB-CCCC-DDDD-EEEEEEEEEEEE"
GRAPH_SECRET = "Graph~secret.value-never-shown"
GMAIL_SECRET = "abcd efgh ijkl mnop"  # as Google shows it
MICROSOFT = {
    "address": "Avex@SimplyFly.test",
    "tenantId": TENANT,
    "clientId": CLIENT,
    "secret": GRAPH_SECRET,
    "folders": ["inbox", "junkemail"],
    "lockVersion": None,
}


def put(client: TestClient, user: str, provider: str, **body):
    """The save (PATCH: the CORS rule allows GET, POST and PATCH only)."""
    return client.patch(f"{BASE}/{provider}", json=body, headers=bearer(user))


def in_use(client: TestClient, user: str, provider: str):
    return client.post(f"{BASE}/in-use", json={"provider": provider, "reason": "Switch"}, headers=bearer(user))


def row(db_session: Session, provider: str) -> CoreMailAccount:
    db_session.expire_all()
    return db_session.scalars(select(CoreMailAccount).where(CoreMailAccount.provider == provider)).one()


def account(body: dict, provider: str) -> dict:
    return next(item for item in body["accounts"] if item["provider"] == provider)


def history(db_session: Session) -> list[tuple]:
    db_session.expire_all()
    rows = db_session.scalars(
        select(CoreFieldChange).where(CoreFieldChange.entity_type == "core_mail_accounts").order_by(CoreFieldChange.id)
    ).all()
    return [(r.field, r.action, r.old_value, r.new_value) for r in rows]


# --- Who ---------------------------------------------------------------------------------------------------------


def test_only_confirmed_superadmins(
    client: TestClient, admin: str, node_admins: Callable[..., str], grant: Callable[..., None]
) -> None:
    for key in ("mailing.toggle", "mailing_settings.edit", "ai_settings.edit"):
        grant(admin, key)
    unconfirmed = node_admins(role="superadmin")
    for user in (admin, unconfirmed):
        assert_error(client.get(BASE, headers=bearer(user)), 403, "forbidden")
        assert_error(put(client, user, "microsoft", **MICROSOFT), 403, "forbidden")
        assert_error(in_use(client, user, "gmail"), 403, "forbidden")
        assert_error(client.post(f"{BASE}/gmail/check", headers=bearer(user)), 403, "forbidden")


# --- GET -----------------------------------------------------------------------------------------------------------


def test_nothing_saved_yet(client: TestClient, boss: str) -> None:
    response = client.get(BASE, headers=bearer(boss))
    assert response.status_code == 200, response.text
    body = response.json()
    assert (body["inUse"], body["notSetUpReason"]) == (None, "no provider in use")
    assert [item["provider"] for item in body["accounts"]] == ["microsoft", "gmail"]  # MAIL_PROVIDERS order (B112)
    gmail = account(body, "gmail")
    assert gmail["folders"] == ["[Gmail]/All Mail", "[Gmail]/Spam"]
    assert (gmail["secretSet"], gmail["secretReadable"], gmail["complete"], gmail["lockVersion"]) == (
        False,
        None,
        False,
        None,
    )
    assert account(body, "microsoft")["folders"] == ["inbox", "junkemail"]


def test_development_without_a_provider_is_file(make_db_app: Callable[..., FastAPI], boss: str) -> None:
    body = TestClient(make_db_app(environment="development")).get(BASE, headers=bearer(boss)).json()
    assert (body["inUse"], body["notSetUpReason"]) == ("file", None)


def test_a_secret_this_server_cannot_read(client: TestClient, boss: str, db_session: Session) -> None:
    add_mail_account(db_session, Crypto([("x1", Fernet.generate_key())]))  # another server's key
    body = client.get(BASE, headers=bearer(boss)).json()
    assert (body["inUse"], body["notSetUpReason"]) == ("gmail", "secret unreadable")
    gmail = account(body, "gmail")
    assert (gmail["secretSet"], gmail["secretReadable"], gmail["complete"]) == (True, False, True)


# --- PATCH (save) -----------------------------------------------------------------------------------------------------


def test_save_and_switch_to_microsoft(client: TestClient, boss: str, db_session: Session, crypto: Crypto) -> None:
    response = put(client, boss, "microsoft", **MICROSOFT, reason="New app from IT")
    assert response.status_code == 200, response.text
    item = account(response.json(), "microsoft")
    assert item["address"] == "avex@simplyfly.test"
    assert (item["tenantId"], item["clientId"]) == (TENANT, CLIENT.lower())
    assert (item["secretSet"], item["secretReadable"], item["complete"], item["inUse"]) == (True, True, True, False)
    assert item["secretSetBy"]["userId"] == boss and item["lockVersion"] == 1
    assert crypto.decrypt_text(row(db_session, "microsoft").secret_enc) == GRAPH_SECRET
    assert history(db_session) == [
        ("address", "added", None, "avex@simplyfly.test"),
        ("tenantId", "added", None, TENANT),
        ("clientId", "added", None, CLIENT.lower()),
        ("folders", "added", None, ["inbox", "junkemail"]),
        ("secret", "added", None, "set"),
    ]

    switched = in_use(client, boss, "microsoft")
    assert switched.status_code == 200, switched.text
    assert (switched.json()["inUse"], switched.json()["notSetUpReason"]) == ("microsoft", None)
    assert account(switched.json(), "microsoft")["lockVersion"] == 2
    assert history(db_session)[-1] == ("inUse", "changed", False, True)
    assert in_use(client, boss, "microsoft").status_code == 200  # already in use: nothing written
    assert row(db_session, "microsoft").lock_version == 2


def test_switching_takes_the_other_account_out_of_use(
    client: TestClient, boss: str, db_session: Session, crypto: Crypto
) -> None:
    add_mail_account(db_session, crypto)
    put(client, boss, "microsoft", **MICROSOFT)
    assert in_use(client, boss, "microsoft").json()["inUse"] == "microsoft"
    assert (row(db_session, "gmail").active, row(db_session, "microsoft").active) == (False, True)
    assert ("inUse", "changed", True, False) in history(db_session)


def test_the_secret_is_never_answered_logged_or_recorded(
    client: TestClient, boss: str, db_session: Session, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    texts = [put(client, boss, "microsoft", **MICROSOFT).text]
    replaced = "Another~secret.value-from-IT"
    texts.append(put(client, boss, "microsoft", **(MICROSOFT | {"secret": replaced, "lockVersion": 1})).text)
    texts.append(in_use(client, boss, "microsoft").text)
    texts.append(client.get(BASE, headers=bearer(boss)).text)
    logged = " ".join(f"{r.getMessage()} {r.__dict__}" for r in caplog.records)
    stored = " ".join(str(change) for change in history(db_session))
    for secret in (GRAPH_SECRET, replaced):
        assert all(secret not in text for text in texts)
        assert secret not in logged and secret not in stored
    assert ("secret", "changed", "set", "replaced") in history(db_session)
    assert db_session.scalar(select(CoreFieldChangeSecret).limit(1)) is None


def test_a_missing_secret_keeps_the_saved_one_and_a_new_one_clears_the_check(
    client: TestClient, boss: str, db_session: Session
) -> None:
    put(client, boss, "microsoft", **MICROSOFT)
    saved = row(db_session, "microsoft")
    saved.last_check_at, saved.last_check_ok, saved.last_check_error = clock.utcnow(), False, "sign-in refused"
    db_session.flush()
    before = saved.secret_enc
    body = {key: value for key, value in MICROSOFT.items() if key != "secret"} | {"lockVersion": 1}
    assert put(client, boss, "microsoft", **body).status_code == 200
    kept = row(db_session, "microsoft")
    assert kept.secret_enc == before and kept.last_check_error == "sign-in refused"
    assert put(client, boss, "microsoft", **(MICROSOFT | {"secret": "x-new", "lockVersion": 2})).status_code == 200
    assert (row(db_session, "microsoft").last_check_at, row(db_session, "microsoft").last_check_ok) == (None, None)


def test_stale_save_is_409(client: TestClient, boss: str) -> None:
    put(client, boss, "microsoft", **MICROSOFT)
    assert_error(put(client, boss, "microsoft", **MICROSOFT), 409, "stale")  # lockVersion null: it exists now
    assert_error(put(client, boss, "microsoft", **(MICROSOFT | {"lockVersion": 7})), 409, "stale")


def test_gmail_app_password(client: TestClient, boss: str, db_session: Session, crypto: Crypto) -> None:
    body = {"address": "desk@gmail.test", "folders": ["[Gmail]/All Mail"], "lockVersion": None}
    response = put(client, boss, "gmail", **body, secret=GMAIL_SECRET)
    assert response.status_code == 200, response.text
    assert crypto.decrypt_text(row(db_session, "gmail").secret_enc) == "abcdefghijklmnop"  # spaces removed
    short = put(client, boss, "gmail", **(body | {"lockVersion": 1}), secret="tooshort-secret-1")
    assert_error(short, 422, "validation_failed")
    assert short.json()["details"] == [{"field": "secret", "message": "A Gmail app password is 16 letters."}]
    assert "tooshort" not in short.text
    ids = put(client, boss, "gmail", **(body | {"lockVersion": 1, "tenantId": TENANT}))
    assert_error(ids, 422, "validation_failed")


@pytest.mark.parametrize(
    "change",
    [
        {"address": "not an address"},
        {"tenantId": "not-a-guid"},
        {"folders": []},
        {"folders": ["inbox", "inbox"]},
        {"folders": ["x" * 101]},
        {"secret": "s" * 501},
    ],
)
def test_invalid_saves_are_422(client: TestClient, boss: str, change: dict) -> None:
    response = put(client, boss, "microsoft", **(MICROSOFT | change))
    assert_error(response, 422, "validation_failed")
    assert "s" * 501 not in response.text


def test_the_account_in_use_must_stay_complete(client: TestClient, boss: str, db_session: Session) -> None:
    put(client, boss, "microsoft", **MICROSOFT)
    in_use(client, boss, "microsoft")
    response = put(client, boss, "microsoft", **(MICROSOFT | {"clientId": None, "lockVersion": 2}))
    assert_error(response, 422, "mail_account_in_use")
    assert row(db_session, "microsoft").client_id == CLIENT.lower()


# --- In use --------------------------------------------------------------------------------------------------------


def test_an_incomplete_account_cannot_be_put_in_use(client: TestClient, boss: str, db_session: Session) -> None:
    response = in_use(client, boss, "microsoft")
    assert_error(response, 422, "mail_account_incomplete")
    assert {d["field"] for d in response.json()["details"]} == {"address", "secret", "tenantId", "clientId"}
    put(client, boss, "microsoft", **(MICROSOFT | {"secret": None}))
    assert {d["field"] for d in in_use(client, boss, "microsoft").json()["details"]} == {"secret"}
    add_mail_account(db_session, Crypto([("x1", Fernet.generate_key())]), active=False)
    assert {d["field"] for d in in_use(client, boss, "gmail").json()["details"]} == {"secretUnreadable"}


def test_file_is_for_development_only(
    client: TestClient, make_db_app: Callable[..., FastAPI], boss: str, db_session: Session, crypto: Crypto
) -> None:
    assert_error(in_use(client, boss, "file"), 422, "file_not_available")
    add_mail_account(db_session, crypto)
    body = in_use(TestClient(make_db_app(environment="development")), boss, "file").json()
    assert body["inUse"] == "file" and not row(db_session, "gmail").active


# --- Check request (§7.4) ------------------------------------------------------------------------------------------


def test_check_request(client: TestClient, boss: str, db_session: Session) -> None:
    assert_error(client.post(f"{BASE}/microsoft/check", headers=bearer(boss)), 404, "not_found")
    put(client, boss, "microsoft", **(MICROSOFT | {"secret": None}))
    assert_error(client.post(f"{BASE}/microsoft/check", headers=bearer(boss)), 422, "mail_account_incomplete")
    put(client, boss, "microsoft", **(MICROSOFT | {"lockVersion": 1}))
    response = client.post(f"{BASE}/microsoft/check", headers=bearer(boss))
    assert response.status_code == 202, response.text
    assert account(response.json(), "microsoft")["check"]["requestedAt"].endswith("Z")
    stored = row(db_session, "microsoft")
    assert (stored.check_requested_by, stored.lock_version) == (boss, 2)  # no lock_version change
    changes = db_session.scalar(select(CoreChangeSet).order_by(CoreChangeSet.id.desc()).limit(1))
    assert changes is not None and history(db_session)[-1][0] != "check"


# --- MAIL_PROVIDERS (B112) ---------------------------------------------------------------------------------------


def test_only_the_offered_providers(
    make_db_app: Callable[..., FastAPI], boss: str, db_session: Session, crypto: Crypto
) -> None:
    client = TestClient(make_db_app(mail_providers="microsoft"))
    body = client.get(BASE, headers=bearer(boss)).json()
    assert [item["provider"] for item in body["accounts"]] == ["microsoft"]
    gmail = {"address": "desk@gmail.test", "secret": GMAIL_SECRET, "folders": ["INBOX"], "lockVersion": None}
    assert_error(put(client, boss, "gmail", **gmail), 422, "provider_not_offered")
    assert_error(in_use(client, boss, "gmail"), 422, "provider_not_offered")
    assert_error(client.post(f"{BASE}/gmail/check", headers=bearer(boss)), 422, "provider_not_offered")
    add_mail_account(db_session, crypto)  # Gmail put in use while it was offered
    body = client.get(BASE, headers=bearer(boss)).json()
    assert (body["inUse"], body["notSetUpReason"]) == ("gmail", "provider not offered")
    put(client, boss, "microsoft", **MICROSOFT)
    switched = in_use(client, boss, "microsoft").json()  # the queue now goes out through Microsoft 365
    assert (switched["inUse"], switched["notSetUpReason"]) == ("microsoft", None)


def test_save_with_use_puts_a_ready_account_in_use_in_one_request(
    client: TestClient, boss: str, db_session: Session
) -> None:
    """§16: the page's one Save. Not ready → saved, left out of use; ready → saved and in use."""
    incomplete = put(client, boss, "microsoft", **(MICROSOFT | {"secret": None}), use=True)
    assert incomplete.status_code == 200, incomplete.text
    assert (incomplete.json()["inUse"], row(db_session, "microsoft").active) == (None, False)
    ready = put(client, boss, "microsoft", **(MICROSOFT | {"lockVersion": 1}), use=True)
    assert ready.status_code == 200, ready.text
    assert (ready.json()["inUse"], ready.json()["notSetUpReason"]) == ("microsoft", None)
    assert history(db_session)[-1] == ("inUse", "changed", False, True)
