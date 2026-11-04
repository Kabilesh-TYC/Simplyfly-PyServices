"""B103: the text part of the newest templates laid out for reading, and their HTML still readable when a mail gateway
strips it (simulated by ``html_to_text``, which drops every tag and so every link).

The text parts are pinned by ``golden/text/``. After an intended change, regenerate them with
``ONBOARDING_GOLDEN_UPDATE=1 uv run pytest tests/modules/onboarding/test_text_part.py -k golden``."""

import html
import os
import re
from pathlib import Path
from types import SimpleNamespace

import pytest

from pyservices.core.templates import (
    EMAIL_SIZE_BUDGET_BYTES,
    html_size_bytes,
    html_to_text,
    tidy_layout_whitespace,
)
from pyservices.modules.onboarding import emails as onboarding_emails
from pyservices.modules.onboarding import questions
from pyservices.modules.onboarding.context import OnboardingEmailContext
from pyservices.modules.onboarding.emails import (
    ANSWERS_INTRO,
    ATTACHMENTS_LINE,
    forward_address,
    render_onboarding_email,
    render_onboarding_text,
    reply_draft_body,
)
from pyservices.modules.onboarding.jobs.parsing import QUESTION_COUNT, parse_reply_text
from pyservices.modules.onboarding.services import emails as email_service
from pyservices.modules.onboarding.settings import OnboardingSettings

FULL = {
    "recipient_name": "Airport Director",
    "airport_name": "Chennai International Airport",
    "icao_code": "vomm",
    "form_url": "https://simplyfly.test/onboarding/form?token=abc123&x=1",
    "reply_to_address": "ops+onb-0123456789abcdef0123@simplyfly.test",
    "cin": "TEST-CIN-1",
    "gstin": "TEST-GSTIN-1",
    "sender_name": "Test Sender",
    "contact_email": "team@simplyfly.test",
    "contact_phone": "+91 11111 22222",
    "website_url": "https://simplyfly.test",
}


def ctx(**overrides) -> OnboardingEmailContext:
    return OnboardingEmailContext(**{**FULL, **overrides})


GOLDEN = Path(__file__).parent / "golden" / "text"
ZOHO_URL = "https://forms.zohopublic.in/s/formperma/x?ref=r"
FORWARDED_BY = {"forwarded_by": "Ms Director"}
# The six newest templates (services.emails.TEXT_LAYOUT_TEMPLATES) and the context each is sent with.
NEWEST = {
    "reply": {},
    "forward": FORWARDED_BY,
    "link": {},
    "zoho": {"zoho_form_url": ZOHO_URL},
    "forward_link": FORWARDED_BY,
    "forward_zoho": {**FORWARDED_BY, "zoho_form_url": ZOHO_URL},
}
REPLY_KINDS = ("reply", "forward")
FORWARD_ADDRESS = forward_address(FULL["reply_to_address"])
PREHEADER = "Showcase Chennai International Airport to the world's premium business aviation operators"
FALLBACK_LINK = "If the button does not work, copy this link into your browser:"
FALLBACK_REPLY = "If the button does not work, reply to this email with your answers, numbered as in the questions."
FALLBACK_FORWARD = (
    f"To forward this request without the button, send an email to {FORWARD_ADDRESS} with your colleague's email "
    "address in it. We will send them this request."
)


def render(variant: str) -> tuple[str, str]:
    """``(html, text part)`` of a newest template."""
    _, body = render_onboarding_email(variant, ctx(**NEWEST[variant]))
    return body, render_onboarding_text(variant, body, FULL["airport_name"])


def web_links(body: str) -> set[str]:
    """The web links, without the website's (written as its address without ``https://``)."""
    urls = {html.unescape(url) for url in re.findall(r'href="(https?://[^"]+)"', body)}
    return urls - {FULL["website_url"]}


def buttons(body: str) -> list[tuple[str, str]]:
    """``(href, label)`` of each button (css-inline puts ``style`` after the other attributes)."""
    found = re.findall(r'<a class="btn(?:-alt)?"[^>]* href="([^"]+)"[^>]*>([^<]*)</a>', body)
    return [(html.unescape(href), label.strip()) for href, label in found]


def stripped(body: str) -> str:
    """The worst gateway: every tag dropped, whitespace collapsed."""
    return " ".join(html_to_text(body).split())


@pytest.fixture(params=list(NEWEST))
def variant(request) -> str:
    return request.param


def test_newest_templates_are_laid_out():
    assert {
        email_service.TEMPLATES[key][email_service.newest_version(key)] for key in NEWEST
    } == email_service.TEXT_LAYOUT_TEMPLATES


# --- The text part -------------------------------------------------------------------------------------------------


def test_text_part_has_every_link_and_the_forward_address(variant):
    body, text = render(variant)
    for url in web_links(body):
        assert url in text, url
    assert FALLBACK_FORWARD in text
    if variant in REPLY_KINDS:
        assert "Reply with Your Answers" not in text and FALLBACK_REPLY not in text
    else:
        assert text.count("SUBMIT AIRPORT DETAILS\n") == 2 and FALLBACK_LINK not in text
    assert "Forward to a Colleague" not in text  # no button in plain text: the forward line instead


def test_text_part_is_clean(variant):
    _, text = render(variant)
    assert "\n\n\n" not in text and "\r" not in text and text.endswith("\n") and not text.startswith("\n")
    assert not re.search(r"&(?:[a-z]+|#\d+);", text)
    assert PREHEADER not in text
    for line in text.split("\n"):
        assert len(line) <= 998  # RFC 5322; a paragraph is one line, wrapped by the mail program
        assert line == line.lstrip(), line
        assert line == line.rstrip() or line.endswith(": "), line  # the draft's "label: " lines


def stored(kind: str, key: str, subject: str, render_context: dict) -> SimpleNamespace:
    return SimpleNamespace(
        kind=kind, template_key=key, template_version="2", subject=subject, render_context=render_context
    )


def test_hand_written_text_parts_are_clean():
    """B103: bank_notice 2 and answers_followup 2 keep their hand-written ``.txt.j2``; the same checks."""
    common = {
        "recipientName": "Airport Director",
        "airportName": FULL["airport_name"],
        "icaoCode": "VOMM",
        "senderName": FULL["sender_name"],
        "contactEmail": FULL["contact_email"],
        "contactPhone": FULL["contact_phone"],
        "questionnaireVersion": questions.CURRENT.QUESTIONNAIRE_VERSION,
    }
    account = {"purposeLabel": "Landing", "accountEnding": "4321", "ifscMasked": "SBIN0••••••", "problem": "invalid"}
    items = [{"label": "Runway length", "position": "1.2", "problem": "unclear"}]
    emails = [
        stored(email_service.NOTICE_KIND, "bank_notice", "Notice", {**common, "accounts": [account]}),
        stored(
            email_service.FOLLOWUP_KIND, "answers_followup", "Follow-up", {**common, "answerBy": "link", "items": items}
        ),
    ]
    for email in emails:
        text = email_service.render_stored(email, preview=True).text
        assert "\n\n\n" not in text and not re.search(r"&(?:[a-z]+|#\d+);", text), email.template_key
        for line in text.split("\n"):
            assert len(line) <= 998 and line == line.lstrip(), (email.template_key, line)


def test_text_part_reads_in_order(variant):
    _, text = render(variant)
    assert text.startswith("Simplyfly – Global Business Aviation Portal\n\nPartnering in India’s Aviation Boom\n\n")
    order = ["Dear Airport Director,", "Greetings from Simplyfly!", "CIN: TEST-CIN-1\nGSTIN: TEST-GSTIN-1"]
    order += ["About Simplyfly\n\nSimplyfly is", FALLBACK_FORWARD, "Warmest regards,\nTest Sender\n"]
    order += ["simplyfly.test\n\nSIMPLYFLY LLP · CIN: TEST-CIN-1"]
    positions = [text.index(part) for part in order]
    assert positions == sorted(positions)


def test_other_ways_box_only_with_the_web_form_point():
    """The text part has no buttons: the reply and forward points are left out, and the box when nothing is left."""
    for variant in NEWEST:
        assert "Other ways to respond" not in render(variant)[1], variant
    _, body = render_onboarding_email("reply", ctx(zoho_form_url=ZOHO_URL))
    text = render_onboarding_text("reply", body, FULL["airport_name"])
    assert "Other ways to respond\n\n- Prefer" in text
    assert f"- Prefer a web form? Fill in the online form: {ZOHO_URL} instead." in text
    assert "Reply button:" not in text and "Not the right person?" not in text


# --- The answer block of the reply and forward emails --------------------------------------------------------------


def answer_lines(text: str) -> list[str]:
    """The lines the reader copies: after the instruction, up to the Attachments line."""
    start = text.index(ANSWERS_INTRO) + len(ANSWERS_INTRO)
    end = text.index(ATTACHMENTS_LINE) + len(ATTACHMENTS_LINE)
    return text[start:end].strip("\n").split("\n")


@pytest.mark.parametrize("variant", REPLY_KINDS)
def test_answer_block_is_the_reply_draft(variant):
    _, text = render(variant)
    assert "YOUR ANSWERS\n\n" + ANSWERS_INTRO in text
    assert answer_lines(text) == reply_draft_body(FULL["airport_name"]).split("\r\n")
    assert text.index("We strongly compel you" if variant == "reply" else "As the concerned Point of Contact") < (
        text.index("YOUR ANSWERS")
    )


VALUES = {
    "1.1": "Yes",
    "1.2": "slots@example.com",
    "1.3": "Yes, +91 98765 43210",
    "1.4": "No",
    "2.1": "AOCC desk, aocc@example.com, 044 1234 5678",
    "2.2": "Maximum parking 48 hours on the general aviation apron.",
    "2.3": "ATC atc@example.com",
    "2.4": "Yes, Test Security Services, 98765 00001",
    "3.1": "gha@example.com",
    "3.2": "catering@example.com",
    "3.3": "MRO desk, 98765 00003",
}
BANK_VALUES = {
    "Account holder name": "Test Airport Authority",
    "Bank name & branch": "Test Bank, Main Branch",
    "Account number": "001234567890",
    "IFSC": "ABCD0123456",
    "Billing email ID": "billing@example.com",
}


def filled(lines: list[str]) -> list[str]:
    out = []
    for line in lines:
        number = line.split(" ", 1)[0]
        field = line.split(":", 1)[0]
        if line.endswith(": ") and number in VALUES:
            line += VALUES[number]
        elif line.endswith(": ") and field in BANK_VALUES:
            line += BANK_VALUES[field]
        out.append(line)
    return out


@pytest.mark.parametrize("variant", REPLY_KINDS)
def test_a_plain_text_reply_with_the_copied_lines_is_read(variant):
    """The reader copies the lines to the top of the reply, answers after each colon, and the original is quoted
    below: the parser finds every question."""
    _, text = render(variant)
    quoted = "\n".join("> " + line for line in text.split("\n"))
    reply = "\n".join(filled(answer_lines(text))) + "\n\nOn Tue, 3 Nov 2026 at 10:00, Simplyfly wrote:\n" + quoted
    result = parse_reply_text(reply)
    assert result.found == QUESTION_COUNT
    assert result.submission.answers["slot_format"] is True and result.submission.answers["ppr_mandatory"] is False
    assert len(result.submission.bank_accounts) == 3


@pytest.mark.parametrize("variant", REPLY_KINDS)
def test_the_quoted_text_part_alone_gives_no_answers(variant):
    _, text = render(variant)
    reply = "Thanks, see below.\n\nOn Tue, 3 Nov 2026 at 10:00, Simplyfly wrote:\n" + text
    assert parse_reply_text(reply).found == 0
    assert parse_reply_text("Thanks.\n\n" + "\n".join("> " + line for line in text.split("\n"))).found == 0


# --- The HTML when a gateway strips it -----------------------------------------------------------------------------


def test_stripped_html_keeps_every_link_and_the_forward_address(variant):
    body, _ = render(variant)
    text = stripped(body)
    for url in web_links(body):
        assert url in text, url
    assert FALLBACK_FORWARD in text
    assert PREHEADER not in text  # B103: no preheader
    if variant in REPLY_KINDS:
        assert FALLBACK_REPLY in text
    else:
        assert f"{FALLBACK_LINK} {buttons(body)[0][0]}" in text


def test_html_has_no_images_and_buttons_are_text_links(variant):
    body, _ = render(variant)
    assert "<img" not in body
    found = buttons(body)
    assert len(found) == 3 and all(label for _, label in found)  # the pair and the closing button
    assert html_size_bytes(body) < EMAIL_SIZE_BUDGET_BYTES


def visible(body: str) -> str:
    return " ".join(html.unescape(re.sub(r"<[^>]+>", " ", body)).split())


def test_html_is_tidied_without_changing_what_shows(variant, monkeypatch):
    """B103: no whitespace around the layout tags, so a gateway that deletes the tags leaves no indented lines; the
    text, the links and the tags are those of the untidied HTML (the browser preview showed the same layout)."""
    tidy, _ = render(variant)
    monkeypatch.setattr(onboarding_emails, "tidy_layout_whitespace", lambda body: body)
    raw, _ = render(variant)
    assert tidy != raw and len(tidy) < len(raw)
    assert visible(tidy) == visible(raw)
    assert re.findall(r"<[^>]+>", tidy) == re.findall(r"<[^>]+>", raw)
    assert not re.search(r"^[ \t]+\S", html_to_text(tidy), re.MULTILINE)
    assert re.search(r"^[ \t]+\S", html_to_text(raw), re.MULTILINE)


def test_tidy_keeps_spaces_between_words_and_inline_elements():
    body = '<table>\n  <tr>\n    <td>\n      <p>Press <strong>Forward</strong> and <a href="x">send</a> it.</p>\n'
    assert (
        tidy_layout_whitespace(body)
        == '<table><tr><td><p>Press <strong>Forward</strong> and <a href="x">send</a> it.</p>'
    )
    links = '<div><a href="mailto:a@x.test">a@x.test</a>\n      &nbsp;|&nbsp;\n      <a href="tel:1">1</a></div>'
    assert (
        tidy_layout_whitespace(links)
        == '<div><a href="mailto:a@x.test">a@x.test</a> &nbsp;|&nbsp; <a href="tel:1">1</a></div>'
    )


@pytest.mark.parametrize(
    ("variant", "template", "extra"),
    [("reply", "email/onboarding_reply_3.html.j2", {}), ("link", "email/onboarding_link_2.html.j2", {})],
)
def test_released_versions_are_not_tidied(variant, template, extra):
    body = render_onboarding_email(variant, ctx(**extra), template=template)[1]
    assert "</td>\n" in body


# --- Released versions and the wiring ------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("key", "version"),
    [("reply", "3"), ("reply", "4"), ("link", "2"), ("link", "3"), ("zoho", "1"), ("zoho", "2"), ("forward", "2")],
)
def test_render_stored_lays_out_only_the_newest_templates(key, version):
    rendered = email_service.preview_template(key, version, OnboardingSettings(_env_file=None))
    if email_service.TEMPLATES[key][version] in email_service.TEXT_LAYOUT_TEMPLATES:
        assert rendered.text.startswith("Simplyfly – Global Business Aviation Portal\n")
        assert ("YOUR ANSWERS" in rendered.text) == (key in REPLY_KINDS)
    else:
        assert rendered.text == html_to_text(rendered.html)  # as sent (B30)
        assert "Showcase Sample Airport" in rendered.text  # released versions keep their preheader


def test_golden_text(variant):
    path = GOLDEN / f"{variant}.txt"
    _, text = render(variant)
    if os.environ.get("ONBOARDING_GOLDEN_UPDATE"):
        path.parent.mkdir(exist_ok=True)
        path.write_bytes(text.encode("utf-8"))
    assert path.read_bytes().decode("utf-8") == text, f"{path.name} changed; see the module docstring"
