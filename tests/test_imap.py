"""The IMAP wrapper (PRD API §23.4): EXAMINE only, BODY.PEEK only, quoted folder names, UID searches, the open /
login path and its configuration checks, and ``ImapSource`` (B108): the bookmark, the UIDVALIDITY rules and outages.
``FakeImap`` stands in for ``imaplib.IMAP4_SSL``; no network."""

import imaplib
from datetime import UTC, date, datetime

import pytest
from fakes import FakeImap

from pyservices.core import clock
from pyservices.core.config import Settings
from pyservices.core.exceptions import ConfigMissing
from pyservices.core.imap import ImapClient, ImapError, ImapSource, make_cursor, open_imap, parse_cursor
from pyservices.core.inbox import OVER_SIZE, InboxUnavailable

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


# --- ImapSource (B108) -----------------------------------------------------------------------------------------------

ALL_MAIL = "[Gmail]/All Mail"


@pytest.fixture
def source(fake: FakeImap, monkeypatch: pytest.MonkeyPatch) -> ImapSource:
    monkeypatch.setattr(clock, "utcnow", lambda: datetime(2026, 10, 7, 12, 0, tzinfo=UTC))
    return ImapSource(ImapClient(fake))


@pytest.mark.parametrize(
    ("cursor", "parsed"),
    [
        (None, (None, None)),
        ("42:7", (42, 7)),
        ("42:", (42, None)),
        (":7", (None, 7)),
        ("", (None, None)),
        ("https://graph.microsoft.com/x", (None, None)),  # not the IMAP form: read 30 days
        ("42:7:1", (None, None)),
        ("a:7", (None, None)),
    ],
)
def test_cursor_parsing(cursor: str | None, parsed: tuple) -> None:
    assert parse_cursor(cursor) == parsed


def test_cursor_text() -> None:
    assert (make_cursor(42, 7), make_cursor(42, None), make_cursor(None, 7), make_cursor(None, None)) == (
        "42:7",
        "42:",
        ":7",
        None,
    )


def test_first_read_is_30_days_with_a_bookmark_per_message(fake: FakeImap, source: ImapSource) -> None:
    fake.add(ALL_MAIL, RAW, uid=3, on=date(2026, 8, 1))
    fake.add(ALL_MAIL, RAW, uid=5, on=date(2026, 9, 20))
    fake.add(ALL_MAIL, RAW, uid=9, on=date(2026, 10, 6))
    batch = source.new_messages(ALL_MAIL, None, 500)
    assert fake.commands == [f"EXAMINE {ALL_MAIL}", "UID SEARCH SINCE 07-Sep-2026"]
    assert [(m.ref, m.cursor_after, m.imap_uidvalidity, m.imap_uid) for m in batch.messages] == [
        ("5", "42:5", 42, 5),
        ("9", "42:9", 42, 9),
    ]
    assert batch.end_cursor == "42:9"
    assert source.received_via == "imap"


def test_next_read_is_after_the_last_uid_and_capped(fake: FakeImap, source: ImapSource) -> None:
    for uid in range(1, 6):
        fake.add(ALL_MAIL, RAW, uid=uid)
    batch = source.new_messages(ALL_MAIL, "42:2", 2)
    assert "UID SEARCH UID 3:*" in fake.commands
    assert [m.ref for m in batch.messages] == ["3", "4"]
    assert batch.end_cursor == "42:4"  # the rest is read next time


def test_nothing_new_keeps_the_bookmark(fake: FakeImap, source: ImapSource) -> None:
    fake.add(ALL_MAIL, RAW, uid=7)
    assert source.new_messages(ALL_MAIL, "42:7", 500) == source.new_messages(ALL_MAIL, "42:7", 500)
    batch = source.new_messages(ALL_MAIL, "42:7", 500)
    assert (batch.messages, batch.end_cursor) == ([], "42:7")
    other = FakeImap()
    other.folder(ALL_MAIL, uidvalidity=8)
    assert ImapSource(ImapClient(other)).new_messages(ALL_MAIL, None, 500).end_cursor == "8:"  # nothing found yet


def test_a_new_uidvalidity_reads_30_days_again(fake: FakeImap, source: ImapSource) -> None:
    fake.add(ALL_MAIL, RAW, uid=1, on=date(2026, 10, 1))
    batch = source.new_messages(ALL_MAIL, "41:99", 500)
    assert any(command.startswith("UID SEARCH SINCE") for command in fake.commands)
    assert ([m.ref for m in batch.messages], batch.end_cursor) == (["1"], "42:1")


def test_a_stored_empty_uidvalidity_is_filled_in(fake: FakeImap, source: ImapSource) -> None:
    fake.add(ALL_MAIL, RAW, uid=8)
    batch = source.new_messages(ALL_MAIL, ":7", 500)
    assert "UID SEARCH UID 8:*" in fake.commands
    assert batch.end_cursor == "42:8"


def test_size_from_the_header_fetch(fake: FakeImap, source: ImapSource) -> None:
    fake.add(ALL_MAIL, RAW, uid=1)
    fake.add(ALL_MAIL, RAW, uid=2)
    fake.folders[ALL_MAIL].sizes[2] = 30 * 1024 * 1024
    source.new_messages(ALL_MAIL, None, 500)
    assert b"Subject: Test" in source.fetch_headers(ALL_MAIL, "1")
    assert source.fetch_message(ALL_MAIL, "1", 1000) == RAW
    assert source.fetch_headers(ALL_MAIL, "2") is not None
    fake.commands.clear()
    assert source.fetch_message(ALL_MAIL, "2", 25 * 1024 * 1024) is OVER_SIZE
    assert fake.commands == []  # not downloaded, no extra command
    assert source.fetch_headers(ALL_MAIL, "3") is None and source.fetch_message(ALL_MAIL, "3", 1000) is None


def test_a_lost_connection_is_an_outage_a_refusal_is_not(fake: FakeImap, source: ImapSource) -> None:
    fake.add(ALL_MAIL, RAW, uid=1)
    fake.fail["EXAMINE"] = imaplib.IMAP4.abort("socket error")
    with pytest.raises(InboxUnavailable) as caught:
        source.new_messages(ALL_MAIL, None, 500)
    assert caught.value.error_class == "abort" and "socket" not in str(caught.value)
    del fake.fail["EXAMINE"]
    source.new_messages(ALL_MAIL, None, 500)
    fake.fail_uid[1] = imaplib.IMAP4.abort("socket error")
    with pytest.raises(InboxUnavailable):
        source.fetch_headers(ALL_MAIL, "1")
    with pytest.raises(InboxUnavailable):
        source.fetch_message(ALL_MAIL, "1", 1000)
    fake.fail_uid[1] = imaplib.IMAP4.error("bad")  # a refused command: that message's own failure
    with pytest.raises(imaplib.IMAP4.error) as refused:
        source.fetch_headers(ALL_MAIL, "1")
    assert not isinstance(refused.value, InboxUnavailable)
