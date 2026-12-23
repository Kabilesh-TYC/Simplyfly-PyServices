"""Group 6 — Emails (PRD API §10, §4.4, §25): list, detail, preview, mark-sent, requeue."""

from datetime import UTC, datetime, timedelta
from urllib.parse import quote

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from pyservices.core import clock
from pyservices.core.crypto import Hmac
from pyservices.modules.onboarding.models import OnboardingAirport, OnboardingEmail
from pyservices.modules.onboarding.samples import SAMPLE
from pyservices.modules.onboarding.services import emails as email_service
from pyservices.modules.onboarding.settings import OnboardingSettings, company_settings

from .conftest import bearer
from .factory import Data
from .test_airports import assert_error, assert_headers, history
from .test_mailing import EMAIL_ITEM_KEYS

BASE = "/api/v1/onboarding"
NOW = datetime(2026, 10, 7, 6, 30, tzinfo=UTC)  # Wednesday 12:00 in Asia/Kolkata
MISSING_ID = "0192f0c4-2222-7000-8000-000000000001"
DETAIL_KEYS = EMAIL_ITEM_KEYS | {
    "addresses",
    "approvedBy",
    "approvedAt",
    "discardedBy",
    "discardedAt",
    "discardReason",
    "messageId",
    "linkExpiresAt",
    "sendingStartedAt",
    "lastError",
    "htmlSizeBytes",
    "settingsSnapshot",
    "forward",
    "lockVersion",
}
PREVIEW_CSP = "sandbox; default-src 'none'; img-src data: https:; style-src 'unsafe-inline'"


@pytest.fixture(autouse=True)
def _frozen(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(clock, "utcnow", lambda: NOW)


def queued_request(client: TestClient, boss: str, data: Data, db_session: Session) -> OnboardingEmail:
    """A request queued through §9.6 (a real render_context and token hashes)."""
    data.setting("mailing.enabled", True)
    airport = data.airport(name="Test Field Airport")
    data.recipient(airport)
    response = client.post(f"{BASE}/airports/{airport.id}/cycles", json={"reason": "Ask"}, headers=bearer(boss))
    assert response.status_code == 202, response.text
    return db_session.get(OnboardingEmail, response.json()["emailId"])


def ids(response) -> list[str]:
    assert response.status_code == 200, response.text
    return [item["id"] for item in response.json()["items"]]


# --- GET /emails (§10.1) --------------------------------------------------------------------------------------------


def test_list_emails_shape_and_sort(client: TestClient, admin: str, data: Data) -> None:
    airport = data.airport()
    cycle = data.cycle(airport)
    old = data.email(airport, cycle, created_at=NOW - timedelta(days=2), status="sent", sent_at=NOW - timedelta(days=2))
    new = data.email(airport, cycle, kind="reminder", sequence_in_cycle=2, created_at=NOW, sent_at=None)
    response = client.get(f"{BASE}/emails", headers=bearer(admin))
    assert response.status_code == 200, response.text
    assert_headers(response)
    body = response.json()
    assert set(body) == {"items", "total", "page", "limit", "totalPages"}
    assert (body["total"], body["page"], body["limit"], body["totalPages"]) == (2, 1, 50, 1)
    assert set(body["items"][0]) == EMAIL_ITEM_KEYS
    assert ids(response) == [new.id, old.id]  # default -createdAt
    assert ids(client.get(f"{BASE}/emails?sort=createdAt", headers=bearer(admin))) == [old.id, new.id]
    assert ids(client.get(f"{BASE}/emails?sort=-sentAt", headers=bearer(admin))) == [old.id, new.id]
    assert ids(client.get(f"{BASE}/emails?sort=sentAt", headers=bearer(admin))) == [new.id, old.id]  # null first
    page = client.get(f"{BASE}/emails?limit=1&page=2", headers=bearer(admin)).json()
    assert ([item["id"] for item in page["items"]], page["totalPages"]) == ([old.id], 2)


def test_list_emails_filters(client: TestClient, admin: str, boss: str, data: Data) -> None:
    first, second = data.airport(), data.airport()
    cycle = data.cycle(first)
    sent = data.email(first, cycle, status="sent", sent_at=NOW)  # 12:00 local on 2026-10-07
    late = data.email(
        first, cycle, status="sent", sent_at=datetime(2026, 10, 7, 19, 0, tzinfo=UTC)
    )  # 00:30 local, 10-08
    data.email_recipient(late, bounced_at=NOW)
    admin_reminder = data.email(
        first, cycle, kind="reminder", sequence_in_cycle=2, triggered_by="admin", triggered_by_user_id=boss
    )
    other = data.email(second, data.cycle(second), status="failed", failed_at=NOW)

    def get(query: str) -> list[str]:
        return ids(client.get(f"{BASE}/emails?{query}&sort=createdAt", headers=bearer(admin)))

    assert get(f"airportId={second.id}") == [other.id]
    assert get(f"cycleId={cycle.id}") == [sent.id, late.id, admin_reminder.id]
    assert get("kind=reminder") == [admin_reminder.id]
    assert get("status=sent,failed") == [sent.id, late.id, other.id]
    assert get("triggeredBy=admin") == [admin_reminder.id]
    assert get("hasBounces=true") == [late.id]
    assert late.id not in get("hasBounces=false")
    assert get("sentFrom=2026-10-07&sentTo=2026-10-07") == [sent.id]  # local days in mailing.timezone
    assert get("sentFrom=2026-10-08") == [late.id]
    assert_error(client.get(f"{BASE}/emails?kind=letter", headers=bearer(admin)), 422, "validation_failed")
    assert_error(client.get(f"{BASE}/emails?sort=subject", headers=bearer(admin)), 422, "validation_failed")
    assert_error(client.get(f"{BASE}/emails?sentFrom=07-10-2026", headers=bearer(admin)), 422, "validation_failed")
    assert_error(client.get(f"{BASE}/emails"), 403, "forbidden")
    expired = client.get(f"{BASE}/emails", headers=bearer(admin, expires_in=-10))
    assert (expired.status_code, expired.json()) == (401, {"error": "expired token"})


def test_emails_of_deleted_airports_need_records_delete(client: TestClient, admin: str, boss: str, data: Data) -> None:
    live = data.airport()
    deleted = data.airport(deleted_at=NOW, deleted_by=boss)
    shown = data.email(live, data.cycle(live))
    hidden = data.email(deleted, data.cycle(deleted, status="cancelled"), status="failed")
    assert ids(client.get(f"{BASE}/emails", headers=bearer(admin))) == [shown.id]
    assert set(ids(client.get(f"{BASE}/emails", headers=bearer(boss)))) == {shown.id, hidden.id}
    assert_error(client.get(f"{BASE}/emails/{hidden.id}", headers=bearer(admin)), 404, "not_found")
    assert client.get(f"{BASE}/emails/{hidden.id}", headers=bearer(boss)).status_code == 200
    assert_error(client.get(f"{BASE}/emails/{hidden.id}/preview", headers=bearer(admin)), 404, "not_found")


# --- GET /emails/{id} (§10.2) ---------------------------------------------------------------------------------------


def test_email_detail(client: TestClient, admin: str, data: Data) -> None:
    airport = data.airport()
    email = data.email(
        airport,
        data.cycle(airport),
        status="sent",
        sending_started_at=NOW - timedelta(minutes=1),
        sent_at=NOW,
        html_size_bytes=42_000,
        settings_snapshot={"ignoreWindow": False},
    )
    cc = data.email_recipient(email, "cc", email_address="cc@example.org", bounced_at=NOW, bounce_reason="550")
    to = data.email_recipient(email, "to", email_address="to@example.org")
    response = client.get(f"{BASE}/emails/{email.id}", headers=bearer(admin))
    assert response.status_code == 200, response.text
    assert_headers(response)
    body = response.json()
    assert set(body) == DETAIL_KEYS
    assert body["addresses"] == [
        {
            "id": to.id,
            "role": "to",
            "emailAddress": "to@example.org",
            "recipientId": None,
            "bouncedAt": None,
            "bounceReason": None,
        },
        {
            "id": cc.id,
            "role": "cc",
            "emailAddress": "cc@example.org",
            "recipientId": None,
            "bouncedAt": clock.iso_z(NOW),
            "bounceReason": "550",
        },
    ]
    assert body["recipients"] == {"to": 1, "cc": 1, "bounced": 1}
    assert (body["messageId"], body["htmlSizeBytes"], body["lockVersion"]) == (email.message_id, 42_000, 1)
    assert body["sendingStartedAt"] == clock.iso_z(NOW - timedelta(minutes=1))
    assert body["settingsSnapshot"] == {"ignoreWindow": False}
    assert (body["approvedBy"], body["discardedBy"], body["lastError"]) == (None, None, None)
    assert_error(client.get(f"{BASE}/emails/{MISSING_ID}", headers=bearer(admin)), 404, "not_found")
    assert_error(client.get(f"{BASE}/emails/nope", headers=bearer(admin)), 400, "bad_request")
    assert_error(client.get(f"{BASE}/emails/{email.id}"), 403, "forbidden")


# --- GET /emails/{id}/preview (§10.3) -------------------------------------------------------------------------------


def test_preview_reply_template(
    client: TestClient, admin: str, boss: str, data: Data, db_session: Session, test_hmac: Hmac
) -> None:
    email = queued_request(client, boss, data, db_session)
    before = len(history(db_session, email.airport_id))
    response = client.get(f"{BASE}/emails/{email.id}/preview", headers=bearer(admin))
    assert response.status_code == 200, response.text
    assert_headers(response)
    assert response.headers["content-type"] == "text/html; charset=utf-8"
    assert response.headers["Content-Security-Policy"] == PREVIEW_CSP
    html = response.text
    assert "Test Field Airport" in html
    assert quote("••••@••••", safe="@+") in html  # the reply address placeholder in the mailto: link
    for token in (test_hmac.email_token(email.id, "form"), test_hmac.email_token(email.id, "reply")):
        assert token not in html  # no real token is ever computed for a preview
    assert "example.invalid" not in html  # the stand-ins only validate the context
    assert len(history(db_session, email.airport_id)) == before  # nothing is logged as access

    text = client.get(f"{BASE}/emails/{email.id}/preview?format=text", headers=bearer(admin))
    assert text.status_code == 200
    assert text.headers["content-type"] == "text/plain; charset=utf-8"
    assert "Test Field Airport" in text.text and "<" not in text.text.replace("<•", "")
    assert_error(
        client.get(f"{BASE}/emails/{email.id}/preview?format=pdf", headers=bearer(admin)), 422, "validation_failed"
    )
    assert_error(client.get(f"{BASE}/emails/{MISSING_ID}/preview", headers=bearer(admin)), 404, "not_found")
    assert_error(client.get(f"{BASE}/emails/{email.id}/preview"), 403, "forbidden")


def test_preview_link_template(client: TestClient, admin: str, boss: str, data: Data, db_session: Session) -> None:
    data.setting("template.active", "link")
    email = queued_request(client, boss, data, db_session)
    assert email.template_key == "link"
    html = client.get(f"{BASE}/emails/{email.id}/preview", headers=bearer(admin)).text
    assert "https://••••" in html  # the form URL placeholder
    assert "/public/forms/" not in html and "http://localhost:8000/f/" not in html


# --- GET /templates/{key}/versions/{version}/preview (B95) ---------------------------------------------------------


@pytest.mark.parametrize(
    ("key", "version"),
    [(key, version) for key in email_service.VERSIONED_TEMPLATES for version in email_service.TEMPLATES[key]],
)
def test_template_preview_every_version(client: TestClient, admin: str, db_session: Session, key, version) -> None:
    url = f"{BASE}/templates/{key}/versions/{version}/preview"
    response = client.get(url, headers=bearer(admin))
    assert response.status_code == 200, response.text
    assert_headers(response)
    assert response.headers["content-type"] == "text/html; charset=utf-8"
    assert response.headers["Content-Security-Policy"] == PREVIEW_CSP
    html = response.text
    assert "Sample Airport" in html and "XXXX" in html
    assert "TEST-CIN-0001" in html  # the company details the server has
    assert "example.invalid" not in html  # the stand-ins only validate the context
    assert "/public/forms/" not in html and "http://localhost:8000/f/" not in html
    text = client.get(f"{url}?format=text", headers=bearer(admin))
    assert text.status_code == 200
    assert text.headers["content-type"] == "text/plain; charset=utf-8"
    assert "Sample Airport" in text.text
    assert db_session.query(OnboardingEmail).count() == 0  # nothing is stored


def test_template_preview_latest_is_the_newest(client: TestClient, admin: str) -> None:
    for key in email_service.VERSIONED_TEMPLATES:
        newest = email_service.newest_version(key)
        latest = client.get(f"{BASE}/templates/{key}/versions/latest/preview", headers=bearer(admin))
        same = client.get(f"{BASE}/templates/{key}/versions/{newest}/preview", headers=bearer(admin))
        assert latest.status_code == 200 and latest.text == same.text


def test_template_preview_shows_each_versions_content(client: TestClient, admin: str) -> None:
    def html(key: str, version: str) -> str:
        return client.get(f"{BASE}/templates/{key}/versions/{version}/preview", headers=bearer(admin)).text

    assert "Information Required" in html("link", "2") and "Information Required" not in html("link", "3")
    assert "Information Required" in html("zoho", "1") and "Information Required" not in html("zoho", "2")
    assert "Information Required" in html("reply", "3") and "Information Required" not in html("reply", "4")
    assert "Information Required" in html("forward", "2") and "Information Required" not in html("forward", "3")
    assert "asked us to send our request to you" in html("forward", "3")
    assert quote("••••@••••", safe="@+") in html("reply", "4")  # the reply address placeholder


def test_template_preview_samples_missing_company_details(make_db_app, admin: str) -> None:
    app = make_db_app()
    app.dependency_overrides[company_settings] = lambda: OnboardingSettings(_env_file=None)
    response = TestClient(app).get(f"{BASE}/templates/link/versions/latest/preview", headers=bearer(admin))
    assert response.status_code == 200, response.text
    assert SAMPLE["cin"] in response.text


def test_template_preview_unknown(client: TestClient, admin: str) -> None:
    for path in ("bank_notice/versions/1", "answers_followup/versions/latest", "nope/versions/1", "link/versions/9"):
        assert_error(client.get(f"{BASE}/templates/{path}/preview", headers=bearer(admin)), 404, "not_found")
    assert_error(
        client.get(f"{BASE}/templates/link/versions/1/preview?format=pdf", headers=bearer(admin)),
        422,
        "validation_failed",
    )


def test_template_preview_needs_login(client: TestClient) -> None:
    assert client.get(f"{BASE}/templates/link/versions/1/preview").status_code in (401, 403)


# --- POST /emails/{id}/mark-sent (§10.4) ----------------------------------------------------------------------------


def unknown_email(data: Data, airport: OnboardingAirport | None = None, **values) -> OnboardingEmail:
    airport = airport or data.airport()
    data.recipient(airport)
    started = NOW - timedelta(hours=2)
    defaults = {"status": "unknown", "sending_started_at": started, "attempt_count": 1, "last_error": "smtp x"}
    return data.email(airport, data.cycle(airport), **(defaults | values))


def test_mark_sent(client: TestClient, boss: str, data: Data, db_session: Session) -> None:
    email = unknown_email(data)
    url = f"{BASE}/emails/{email.id}/mark-sent"
    response = client.post(
        url, json={"reason": "The airport confirmed receipt", "lockVersion": 1}, headers=bearer(boss)
    )
    assert response.status_code == 200, response.text
    assert_headers(response)
    body = response.json()
    assert set(body) == DETAIL_KEYS
    started = NOW - timedelta(hours=2)
    assert (body["status"], body["sentAt"], body["lockVersion"]) == ("sent", clock.iso_z(started), 2)
    mailing = data.mailing(db_session.get(OnboardingAirport, email.airport_id))
    db_session.refresh(mailing)
    assert mailing.last_sent_at == started
    # Recalculated: the cycle's request was sent -> reminder after the first wait (2 days).
    assert (mailing.next_send_due_at, mailing.next_send_kind) == (started + timedelta(days=2), "reminder")
    [(change_set, changes)] = history(db_session, email.airport_id)
    assert (change_set.source, change_set.reason) == ("admin_edit", "The airport confirmed receipt")
    assert [(c.entity_type, c.field, c.old_value, c.new_value) for c in changes] == [
        ("onboarding_emails", "status", "unknown", "sent"),
        ("onboarding_emails", "sent_at", None, clock.iso_z(started)),
    ]


def test_mark_sent_keeps_a_later_last_sent_at(client: TestClient, boss: str, data: Data, db_session: Session) -> None:
    airport = data.airport(mailing={"last_sent_at": NOW - timedelta(minutes=5)})
    email = unknown_email(data, airport)
    client.post(f"{BASE}/emails/{email.id}/mark-sent", json={"reason": "x", "lockVersion": 1}, headers=bearer(boss))
    mailing = data.mailing(airport)
    db_session.refresh(mailing)
    assert mailing.last_sent_at == NOW - timedelta(minutes=5)


def test_mark_sent_errors(client: TestClient, admin: str, boss: str, data: Data) -> None:
    email = unknown_email(data)
    url = f"{BASE}/emails/{email.id}/mark-sent"
    body = {"reason": "x", "lockVersion": 1}
    assert_error(client.post(url, json=body, headers=bearer(admin)), 403, "forbidden")
    assert_error(client.post(url, json=body | {"lockVersion": 3}, headers=bearer(boss)), 409, "stale")
    assert_error(client.post(url, json={"lockVersion": 1}, headers=bearer(boss)), 422, "validation_failed")
    missing = client.post(f"{BASE}/emails/{MISSING_ID}/mark-sent", json=body, headers=bearer(boss))
    assert_error(missing, 404, "not_found")
    for state in ("queued", "sending", "sent", "failed"):
        other = unknown_email(data, status=state)
        response = client.post(f"{BASE}/emails/{other.id}/mark-sent", json=body, headers=bearer(boss))
        assert_error(response, 409, "wrong_state")


# --- POST /emails/{id}/requeue (§10.5) ------------------------------------------------------------------------------


def test_requeue_keeps_tokens_and_message_id(client: TestClient, boss: str, data: Data, db_session: Session) -> None:
    queued_at = NOW - timedelta(hours=3)
    email = unknown_email(
        data, queued_at=queued_at, settings_snapshot={"ignoreWindow": True, "mailing.daily_limit": 150}
    )
    identity = (email.form_token_hash, email.reply_token_hash, email.message_id)
    response = client.post(
        f"{BASE}/emails/{email.id}/requeue", json={"reason": "Send again", "lockVersion": 1}, headers=bearer(boss)
    )
    assert response.status_code == 202, response.text
    assert_headers(response)
    assert response.json() == {"emailId": email.id}
    db_session.refresh(email)
    assert (email.status, email.queued_at, email.last_error, email.lock_version) == ("queued", NOW, None, 2)
    assert email.settings_snapshot == {"ignoreWindow": False, "mailing.daily_limit": 150}
    assert (email.form_token_hash, email.reply_token_hash, email.message_id) == identity  # DB F3, B9
    [(change_set, changes)] = history(db_session, email.airport_id)
    assert (change_set.source, change_set.reason) == ("admin_edit", "Send again")
    assert [(c.field, c.old_value, c.new_value) for c in changes] == [
        ("status", "unknown", "queued"),
        ("queued_at", clock.iso_z(queued_at), clock.iso_z(NOW)),
        ("last_error", "smtp x", None),
    ]


def test_requeue_a_failed_email(client: TestClient, boss: str, data: Data) -> None:
    email = unknown_email(data, status="failed", failed_at=NOW)
    response = client.post(
        f"{BASE}/emails/{email.id}/requeue", json={"reason": "x", "lockVersion": 1}, headers=bearer(boss)
    )
    assert response.status_code == 202


def test_requeue_errors(client: TestClient, admin: str, boss: str, data: Data) -> None:
    body = {"reason": "x", "lockVersion": 1}

    def requeue(email: OnboardingEmail, user: str = boss, payload: dict = body):
        return client.post(f"{BASE}/emails/{email.id}/requeue", json=payload, headers=bearer(user))

    email = unknown_email(data)
    assert_error(requeue(email, admin), 403, "forbidden")
    assert_error(requeue(email, payload=body | {"lockVersion": 2}), 409, "stale")
    assert_error(requeue(email, payload=body | {"reason": ""}), 422, "validation_failed")
    missing = client.post(f"{BASE}/emails/{MISSING_ID}/requeue", json=body, headers=bearer(boss))
    assert_error(missing, 404, "not_found")
    for state in ("queued", "sending", "sent"):
        assert_error(requeue(unknown_email(data, status=state)), 409, "wrong_state")
    deleted = data.airport(deleted_at=NOW, deleted_by=boss)
    assert_error(requeue(unknown_email(data, deleted)), 409, "not_mailable")
    closed = data.airport()
    data.recipient(closed)
    cycle = data.cycle(closed, status="closed")
    assert_error(requeue(data.email(closed, cycle, status="failed", failed_at=NOW)), 409, "not_mailable")
