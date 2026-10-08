"""The IMAP wrapper (PRD API §23.4): EXAMINE only, BODY.PEEK only, quoted folder names, UID searches, the open /
login path and its configuration checks. ``FakeImap`` stands in for ``imaplib.IMAP4_SSL``; no network."""

import imaplib
from datetime import date

import pytest
from fakes import FakeImap

from pyservices.core.config import Settings
from pyservices.core.exceptions import ConfigMissing
from pyservices.core.imap import ImapClient, ImapError, open_imap

RAW = b"From: a@example.org\r\nTo: b@example.org\r\nSubject: Test\r\nMessage-ID: <m@example.org>\r\n\r\nBody\r\n"


@pytest.fixture
def fake() -> FakeImap:
    imap = FakeImap()
    imap.folder("[Gmail]/All Mail", uidvalidity=42)
    return imap


def test_examine_is_read_only_and_returns_uidvalidity(fake: FakeImap) -> None:
    client = ImapClient(fake)
    assert client.examine("[Gmail]/All Mail") == 42
    assert fake.commands == ["EXAMINE [Gmail]/All Mail"]


def test_examine_of_a_missing_folder_fails_without_server_text(fake: FakeImap) -> None:
    with pytest.raises(ImapError, match="^IMAP EXAMINE failed$"):
        ImapClient(fake).examine("Nope")


def test_searches(fake: FakeImap) -> None:
    for uid, day in ((3, date(2026, 9, 1)), (5, date(2026, 9, 20)), (9, date(2026, 10, 6))):
        fake.add("[Gmail]/All Mail", RAW, uid=uid, on=day)
    client = ImapClient(fake)
    client.examine("[Gmail]/All Mail")
    assert client.uids_since(date(2026, 9, 7)) == [5, 9]
    assert client.uids_after(5) == [9]
    assert client.uids_after(9) == []  # "10:*" matches the newest message (9), which is dropped
    assert fake.commands[1:] == ["UID SEARCH SINCE 07-Sep-2026", "UID SEARCH UID 6:*", "UID SEARCH UID 10:*"]


def test_fetches_use_body_peek(fake: FakeImap) -> None:
    fake.add("[Gmail]/All Mail", RAW, uid=1)
    fake.folders["[Gmail]/All Mail"].sizes[1] = 12345
    client = ImapClient(fake)
    client.examine("[Gmail]/All Mail")
    headers = client.fetch_headers(1)
    assert (headers.uid, headers.size) == (1, 12345)
    assert b"Subject: Test" in headers.headers and b"Body" not in headers.headers
    assert client.fetch_message(1) == RAW
    assert client.fetch_headers(2) is None and client.fetch_message(2) is None  # gone
    fetch = fake.commands[1]
    assert fetch.startswith("UID FETCH 1 (RFC822.SIZE BODY.PEEK[HEADER.FIELDS (MESSAGE-ID IN-REPLY-TO REFERENCES")
    assert fake.commands[2] == "UID FETCH 1 (BODY.PEEK[])"


def test_open_imap_connects_with_ssl_and_logs_in(monkeypatch: pytest.MonkeyPatch, fake: FakeImap) -> None:
    opened = []

    def ssl(host: str, port: int, timeout: float | None = None) -> FakeImap:
        opened.append((host, port, timeout))
        return fake

    monkeypatch.setattr(imaplib, "IMAP4_SSL", ssl)
    settings = Settings(_env_file=None, smtp_username="desk@example.com", smtp_password="test-password")
    client = open_imap(settings)  # IMAP_USERNAME / IMAP_PASSWORD default to the SMTP values
    assert opened == [("imap.gmail.com", 993, 60)]
    assert fake.login_args == ("desk@example.com", "test-password")
    client.close()
    assert fake.commands == ["LOGIN", "LOGOUT"]


def test_open_imap_failed_login_closes(monkeypatch: pytest.MonkeyPatch, fake: FakeImap) -> None:
    fake.fail["LOGIN"] = imaplib.IMAP4.error("[AUTHENTICATIONFAILED]")
    monkeypatch.setattr(imaplib, "IMAP4_SSL", lambda host, port, timeout=None: fake)
    with pytest.raises(imaplib.IMAP4.error):
        open_imap(Settings(_env_file=None, imap_username="desk@example.com", imap_password="test-password"))
    assert fake.commands == ["LOGIN", "LOGOUT"]


@pytest.mark.parametrize(
    ("values", "key"),
    [({}, "IMAP_USERNAME"), ({"imap_username": "desk@example.com"}, "IMAP_PASSWORD")],
)
def test_open_imap_needs_username_and_password(values: dict, key: str) -> None:
    with pytest.raises(ConfigMissing, match=key):
        open_imap(Settings(_env_file=None, **values))


def test_the_safety_net_blocks_real_connections() -> None:
    with pytest.raises(AssertionError, match="must not open real IMAP"):
        imaplib.IMAP4_SSL("imap.example.com", 993)
