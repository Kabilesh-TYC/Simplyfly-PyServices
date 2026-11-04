import html
import re
from pathlib import Path
from urllib.parse import parse_qs, quote, unquote, urlsplit

import pytest
from pydantic import ValidationError

from pyservices.core.templates import EMAIL_SIZE_BUDGET_BYTES, html_size_bytes
from pyservices.modules.onboarding.context import OnboardingEmailContext
from pyservices.modules.onboarding.emails import (
    ATTACHMENTS_LINE,
    DRAFT_LEVELS,
    FORWARD_SUFFIX,
    MAILTO_MAX_CHARS,
    SUBJECT,
    VARIANTS,
    build_reply_mailto,
    render_onboarding_email,
    reply_draft_body,
)
from pyservices.modules.onboarding.questions import BANK_REPLY_FIELDS, BANKING_NOTE, QUESTIONNAIRE
from pyservices.modules.onboarding.samples import build_sample_context
from pyservices.modules.onboarding.settings import OnboardingSettings

FULL = {
    "recipient_name": "Airport Director",
    "airport_name": "Chennai International Airport",
    "icao_code": "vomm",
    "form_url": "https://simplyfly.test/onboarding/form?token=abc123&x=1",
    "form_action_url": "https://api.simplyfly.test/api/v1/onboarding/email-form/abc123",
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


@pytest.fixture(scope="module", params=VARIANTS)
def rendered(request) -> tuple[str, str, str]:
    subject, body = render_onboarding_email(request.param, ctx())
    return request.param, subject, body


def text_of(body: str) -> str:
    """Visible-ish text: tags stripped, entities decoded, whitespace collapsed."""
    return " ".join(html.unescape(re.sub(r"<[^>]+>", " ", body)).split())


def test_renders_with_full_context(rendered):
    _, subject, body = rendered
    assert subject == SUBJECT
    assert body.startswith("<!DOCTYPE html>")
    assert "Chennai International Airport (VOMM)" in body


@pytest.mark.parametrize("missing", ["airport_name", "form_url", "cin", "gstin", "sender_name", "website_url"])
def test_missing_required_value_raises(missing):
    data = {k: v for k, v in FULL.items() if k != missing}
    with pytest.raises(ValidationError):
        OnboardingEmailContext(**data)


def test_blank_or_placeholder_value_raises():
    with pytest.raises(ValidationError):
        ctx(cin="  ")
    with pytest.raises(ValidationError):
        ctx(cin="[Insert CIN here]")


def test_form_variant_requires_action_url():
    with pytest.raises(ValueError, match="form_action_url"):
        render_onboarding_email("form", ctx(form_action_url=None))


def test_every_question_label_appears(rendered):
    variant, _, body = rendered
    text = text_of(body)
    if variant in ("link", "reply"):
        pytest.skip("B93, B96: the link and reply emails list no questions (test_link_email_lists_no_questions)")
    for question in QUESTIONNAIRE.questions:
        assert question.label in text, question.key
    for section in QUESTIONNAIRE.sections:
        assert section.title in text
        if section.intro:
            assert section.intro in text
    assert BANKING_NOTE in text


def test_letter_text_verbatim(rendered):
    variant, _, body = rendered
    text = text_of(body)
    assert "(CIN: TEST-CIN-1 | GSTIN: TEST-GSTIN-1)" in text
    if variant == "link":  # B93: the two sentences that pointed at the question list point at the form
        assert "provide the critical operational details through the secure online form linked in this email." in text
        assert (
            "We strongly compel you to direct this to the concerned Point of Contact and supply this information "
            "through the button below without delay." in text
        )
        assert "listed below" not in text and "the following information" not in text
    elif variant == "reply":  # B96: they point at the reply
        assert "provide the critical operational details by replying to this email." in text
        assert (
            "We strongly compel you to direct this to the concerned Point of Contact and supply this information "
            "through the button below without delay." in text
        )
        assert "listed below" not in text and "the following information" not in text
    else:
        assert "provide the critical operational details listed below." in text
        assert (
            "We strongly compel you to direct this to the concerned Point of Contact and supply the following "
            "information without delay:" in text
        )
    assert "your airport’s profile is updated instantly for the world to see." in text


@pytest.mark.parametrize(
    ("variant", "extra"),
    [
        ("link", {}),
        ("zoho", {"zoho_form_url": "https://forms.zohopublic.in/s/formperma/x?ref=r"}),
        ("reply", {}),
        ("forward", {"forwarded_by": "Ms Director"}),
    ],
)
def test_link_email_lists_no_questions(variant, extra):
    """B93, B96: the link, Zoho, reply and forward emails show no question list, only the banking note; both buttons
    are kept."""
    text = text_of(render_onboarding_email(variant, ctx(**extra))[1])
    assert "Information Required" not in text
    for section in QUESTIONNAIRE.sections:
        assert section.title not in text, section.title
    for question in QUESTIONNAIRE.questions:
        assert question.label not in text, question.key
    assert BANKING_NOTE in text
    assert "answer-box" not in render_onboarding_email(variant, ctx(**extra))[1]
    if variant in ("reply", "forward"):
        assert text.count("Reply with Your Answers") == 2 and "Forward to a Colleague" in text
    else:
        assert text.count("Submit Airport Details") == 2


@pytest.mark.parametrize(
    ("variant", "template", "extra"),
    [
        ("link", "email/onboarding_link_2.html.j2", {}),
        ("zoho", "email/onboarding_zoho.html.j2", {"zoho_form_url": "https://forms.zohopublic.in/s/formperma/x"}),
        ("reply", "email/onboarding_reply_3.html.j2", {}),
        ("forward", "email/onboarding_forward_2.html.j2", {"forwarded_by": "Ms Director"}),
    ],
)
def test_released_versions_still_list_the_questions(variant, template, extra):
    """B93, B96: link 2, zoho 1, reply 3 and forward 2 (emails already sent) render as they were sent: the questions
    and the verbatim letter."""
    text = text_of(render_onboarding_email(variant, ctx(**extra), template=template)[1])
    assert "Information Required" in text and "listed below" in text
    for question in QUESTIONNAIRE.questions:
        assert question.label in text, question.key


CARD_TITLES = ("One-time", "Every 60 days")
CARD_PARAGRAPH = "this comprehensive data collection is a one-time exercise"
ZOHO = {"zoho_form_url": "https://forms.zohopublic.in/s/formperma/x"}


@pytest.mark.parametrize(
    ("variant", "extra"), [("link", {}), ("zoho", ZOHO), ("reply", {}), ("forward", {"forwarded_by": "Ms Director"})]
)
def test_newest_versions_have_no_stat_cards(variant, extra):
    """B97: the newest link, Zoho, reply and forward emails leave out the One-time / Every 60 days cards; the
    paragraph saying it stays."""
    body = render_onboarding_email(variant, ctx(**extra))[1]
    assert "stat-value" not in body
    text = text_of(body)
    assert CARD_PARAGRAPH in text
    assert "One-time comprehensive data collection" not in text and "Every 60 days" not in text


@pytest.mark.parametrize(
    ("variant", "template", "extra"),
    [
        ("link", "email/onboarding_link_2.html.j2", {}),
        ("zoho", "email/onboarding_zoho.html.j2", ZOHO),
        ("reply", "email/onboarding_reply_3.html.j2", {}),
        ("forward", "email/onboarding_forward_2.html.j2", {"forwarded_by": "Ms Director"}),
        ("form", None, {}),
    ],
)
def test_released_versions_keep_the_stat_cards(variant, template, extra):
    """B97: emails already sent render as they were sent, with the cards."""
    text = text_of(render_onboarding_email(variant, ctx(**extra), template=template)[1])
    assert all(title in text for title in CARD_TITLES)


def justified(html_body: str, css_class: str = "p") -> list[bool]:
    """Whether each element of ``css_class`` is justified (its inlined style)."""
    tags = re.findall(rf'<[a-z0-9]+ class="{css_class}"[^>]*>', html_body)
    assert tags, css_class
    return ["text-align: justify" in tag for tag in tags]


@pytest.mark.parametrize(
    ("variant", "extra"), [("link", {}), ("zoho", ZOHO), ("reply", {}), ("forward", {"forwarded_by": "Ms Director"})]
)
def test_newest_versions_justify_every_paragraph(variant, extra):
    """B98: every paragraph, heading, note and the signature are justified in the newest versions."""
    body = render_onboarding_email(variant, ctx(**extra))[1]
    for css_class in ("p", "h2", "signoff", "signature-name", "signature-meta", "callout", "notice notice-success"):
        assert all(justified(body, css_class)), css_class


@pytest.mark.parametrize(
    ("variant", "template", "extra"),
    [
        ("link", "email/onboarding_link_2.html.j2", {}),
        ("zoho", "email/onboarding_zoho.html.j2", ZOHO),
        ("reply", "email/onboarding_reply_3.html.j2", {}),
        ("forward", "email/onboarding_forward_2.html.j2", {"forwarded_by": "Ms Director"}),
    ],
)
def test_released_versions_keep_their_alignment(variant, template, extra):
    """B98: emails already sent keep their left-aligned paragraphs."""
    assert not any(justified(render_onboarding_email(variant, ctx(**extra), template=template)[1]))


def test_form_variant_has_one_input_per_field():
    _, body = render_onboarding_email("form", ctx())
    names = QUESTIONNAIRE.form_field_names
    assert len(names) == len(set(names)), "field names must be unique"
    for name in names:
        field = next(f for q in QUESTIONNAIRE.questions for r in q.form_rows for f in r if f.name == name)
        count = len(re.findall(rf'<(?:input|textarea)\b[^>]*\bname="{re.escape(name)}"', body))
        assert count == (2 if field.input_type == "yes_no" else 1), name
    rendered_names = set(re.findall(r'<(?:input|textarea)\b[^>]*\bname="([^"]+)"', body))
    assert rendered_names == set(names)


def test_every_input_is_labelled():
    _, body = render_onboarding_email("form", ctx())
    ids = re.findall(r'<(?:input|textarea)\b[^>]*\bid="([^"]+)"', body)
    assert len(ids) == len(re.findall(r"<(?:input|textarea)\b", body))
    for input_id in ids:
        assert f'for="{input_id}"' in body


@pytest.mark.parametrize("variant", ["link", "form"])
def test_form_url_in_both_ctas(variant):
    _, body = render_onboarding_email(variant, ctx())
    href = f'href="{html.escape(FULL["form_url"])}"'
    assert body.count(href) >= 2, variant


def test_form_variant_action_and_fallback_links():
    _, body = render_onboarding_email("form", ctx())
    assert re.search(
        rf'<form action="{re.escape(FULL["form_action_url"])}" method="post" enctype="multipart/form-data"', body
    )
    form_start, form_end = body.index("<form"), body.index("</form>")
    href = f'href="{html.escape(FULL["form_url"])}"'
    assert href in body[:form_start]
    assert href in body[form_end:]


@pytest.mark.parametrize("variant", ["link", "reply"])
def test_variant_has_no_form(variant):
    _, body = render_onboarding_email(variant, ctx())
    assert "<form" not in body
    assert "<input" not in body


def test_autoescape():
    for variant in VARIANTS:
        _, body = render_onboarding_email(variant, ctx(airport_name="<script>x</script>"))
        assert "<script>" not in body
        assert "&lt;script&gt;x&lt;/script&gt;" in body


def test_client_safety(rendered):
    _, _, body = rendered
    assert '<meta name="color-scheme" content="light only">' in body
    assert '<meta name="supported-color-schemes" content="light only">' in body
    assert re.search(r":root\s*\{\s*color-scheme:\s*light only", body)
    assert "[Insert" not in body
    assert "<script" not in body
    assert "<img" not in body
    assert 'lang="en"' in body


def test_styles_inlined_and_media_kept(rendered):
    _, _, body = rendered
    assert re.search(r'class="[^"]*\bcontainer\b[^"]*"[^>]*style="[^"]*width: ?640px', body)
    assert 'style="' in body and body.count('style="') > 50  # B93: the link email (no question list) has ~100
    assert "@media only screen and (max-width: 620px)" in body
    # Only @media rules remain in the main <style>; plain class rules were inlined and removed.
    main_style = re.findall(r"<style>(.*?)</style>", body, re.S)
    assert len(main_style) == 1 and main_style[0].lstrip().startswith("@media")


def test_layout_tables_are_presentational(rendered):
    _, _, body = rendered
    tables = re.findall(r"<table\b[^>]*>", body)
    assert tables and all('role="presentation"' in t or 'role="radiogroup"' in t for t in tables)


def test_question_keys_unique_and_named_for_their_content():
    keys = [q.key for q in QUESTIONNAIRE.questions]
    assert len(keys) == len(set(keys)), "question keys must be unique"
    # A key suffix names what the question collects; keys become table/column names later.
    suffix_types = {"_phone": "tel", "_email": "email"}
    for q in QUESTIONNAIRE.questions:
        assert re.fullmatch(r"[a-z][a-z0-9_]*", q.key), q.key
        for suffix, input_type in suffix_types.items():
            if q.key.endswith(suffix):
                kinds = {f.input_type for row in q.form_rows for f in row}
                assert kinds == {input_type}, f"{q.key} ends in {suffix} but collects {sorted(kinds)}"


REALISTIC_TOKEN = "f3a9c1e07b5d4a2e8c6b0d9f1e3a5c7b9d0f2e4a6c8b1d3f5e7a9c0b2d4f6e8a"


@pytest.mark.parametrize("variant", VARIANTS)
def test_rendered_size_within_budget(variant):
    assert len(REALISTIC_TOKEN) == 64
    context = ctx(
        recipient_name="Airport Director / Terminal Manager",
        airport_name="Chhatrapati Shivaji Maharaj International Airport, Mumbai",
        icao_code="VABB",
        form_url=f"https://portal.simplyfly.in/airport-onboarding/form?token={REALISTIC_TOKEN}",
        form_action_url=f"https://api.simplyfly.in/api/v1/onboarding/email-form/{REALISTIC_TOKEN}",
        sender_name="Simplyfly Airport Partnerships Desk",
        contact_email="airport-partnerships@simplyfly.in",
        contact_phone="+91 98765 43210",
        website_url="https://www.simplyfly.in",
    )
    _, body = render_onboarding_email(variant, context)
    size = html_size_bytes(body)
    assert size < EMAIL_SIZE_BUDGET_BYTES, f"{variant}: {size} bytes (budget {EMAIL_SIZE_BUDGET_BYTES})"


# --- Reply variant ------------------------------------------------------------------------------

BANK_QUESTIONS = [q for q in QUESTIONNAIRE.questions if q.reply_fields]


def reply_mailtos(body: str) -> list[str]:
    """The reply buttons' mailto: URLs (HTML-unescaped); the contact-email links have no query."""
    urls = [html.unescape(u) for u in re.findall(r'href="(mailto:[^"]+)"', body)]
    return [u for u in urls if "?" in u and FORWARD_SUFFIX + "@" not in u]


def forward_mailtos(body: str) -> list[str]:
    """The Forward to a Colleague buttons' drafts (B103: the forward address written out under the buttons is a plain
    ``mailto:`` with no query)."""
    urls = [html.unescape(u) for u in re.findall(r'href="(mailto:[^"]+)"', body)]
    return [u for u in urls if FORWARD_SUFFIX + "@" in u and "?" in u]


def draft_of(url: str) -> str:
    return parse_qs(urlsplit(url).query)["body"][0]


def test_reply_variant_requires_reply_to_address():
    with pytest.raises(ValueError, match="reply_to_address"):
        render_onboarding_email("reply", ctx(reply_to_address=None))


def test_reply_to_address_is_validated():
    with pytest.raises(ValidationError):
        ctx(reply_to_address="not an address")


def test_reply_buttons_open_a_prefilled_draft():
    _, body = render_onboarding_email("reply", ctx())
    urls = reply_mailtos(body)
    assert len(urls) == 2 and len(set(urls)) == 1  # the top button and the closing call-to-action
    url = urls[0]
    assert len(url) <= MAILTO_MAX_CHARS

    parts = urlsplit(url)
    assert parts.scheme == "mailto"
    assert unquote(parts.path) == FULL["reply_to_address"]
    assert parse_qs(parts.query)["subject"] == ["Re: " + SUBJECT]
    assert "%0D%0A" in url  # CRLF line breaks
    lines = draft_of(url).split("\r\n")
    assert lines[0] == "Dear Simplyfly team, here are our answers for Chennai International Airport:"
    assert lines[-1] == ATTACHMENTS_LINE
    for q in QUESTIONNAIRE.questions:  # every question, the bank ones included
        if q.reply_fields:
            i = lines.index(f"{q.short_label}:")
            assert lines[i + 1 : i + 1 + len(BANK_REPLY_FIELDS)] == [f"{name}: " for name in BANK_REPLY_FIELDS]
        else:
            i = lines.index(f"{q.short_label}: ")
        assert lines[i + 1 + len(q.reply_fields)] == "", q.key  # a blank line after each answer
    assert len(BANK_QUESTIONS) == 3


def test_reply_hint_under_the_button():
    _, body = render_onboarding_email("reply", ctx())
    text = text_of(body)  # B99: the "Other ways to respond" box, without the web form line (no Zoho link)
    assert (
        "Reply with Your Answers Forward to a Colleague If the button does not work, reply to this email with your "
        "answers, numbered as in the questions. To forward this request without the button, send an email to "
        "ops+onb-0123456789abcdef0123-fwd@simplyfly.test with your colleague's email address in it. We will send "
        "them this request. Other ways to respond • Reply button: opens an email with the "
        "questions ready to fill in. • Not the right person? Press Forward to a Colleague , add their email and send. "
        "We will write to them directly. Please use this button rather than your mail app's Forward." in text
    )
    assert "Prefer a web form?" not in text and "Or simply press" not in text
    zoho = text_of(render_onboarding_email("reply", ctx(zoho_form_url="https://forms.zohopublic.in/s/formperma/x"))[1])
    assert "• Prefer a web form? Fill in the online form instead." in zoho
    _, body = render_onboarding_email("reply", ctx(), template="email/onboarding_reply_3.html.j2")
    assert (
        "Reply with Your Answers Forward to a Colleague Or simply press Reply and type your answers in the boxes "
        "below each question." in text_of(body)
    )


def test_forward_button_opens_a_draft_to_the_forward_address():
    """B66: one "Forward to a Colleague" button, next to the reply button: a draft to the reply address with "-fwd"
    on its tag, asking for the colleagues' addresses."""
    _, body = render_onboarding_email("reply", ctx())
    [url] = forward_mailtos(body)
    parts = urlsplit(url)
    local, domain = FULL["reply_to_address"].split("@")
    assert unquote(parts.path) == f"{local}-fwd@{domain}"
    assert parse_qs(parts.query)["subject"] == ["Please forward: " + SUBJECT]
    draft = draft_of(url)
    assert draft.startswith("Please send this request to:\r\n")
    assert "@" not in draft  # nothing in the draft is read as an address
    assert "Not the right person? Press Forward to a Colleague" in text_of(body)


def test_forward_template_has_the_note_after_the_greeting():
    """B67: the forward template = reply version 2 plus the note naming who asked us to write."""
    _, body = render_onboarding_email("forward", ctx(forwarded_by="Ms Director (director@example.org)"))
    text = text_of(body)
    note = "Ms Director (director@example.org) asked us to send our request to you as the right person to answer it"
    assert text.index("Dear Airport Director,") < text.index(note) < text.index("Greetings from Simplyfly!")
    assert len(forward_mailtos(body)) == 1 and len(reply_mailtos(body)) == 2


@pytest.mark.parametrize(
    ("variant", "extra", "button"),
    [
        ("link", {}, FULL["form_url"]),
        ("zoho", ZOHO, ZOHO["zoho_form_url"]),
        ("forward_link", {"forwarded_by": "Ms Director"}, FULL["form_url"]),
        ("forward_zoho", {"forwarded_by": "Ms Director", **ZOHO}, ZOHO["zoho_form_url"]),
    ],
)
def test_form_emails_have_the_forward_button(variant, extra, button):
    """B101: the web form and Zoho emails and their forwards have "Forward to a Colleague" beside the form button and
    the "Other ways to respond" box with its forward point only; no reply draft button."""
    body = render_onboarding_email(variant, ctx(**extra))[1]
    [url] = forward_mailtos(body)
    assert unquote(urlsplit(url).path) == FULL["reply_to_address"].replace("@", "-fwd@")
    assert reply_mailtos(body) == [] and "Reply with Your Answers" not in body
    # the button, the closing button, and B103's link written out under the buttons (its href and its text)
    assert html.unescape(body).count(button) == 4
    text = text_of(body)
    assert "Other ways to respond • Not the right person? Press Forward to a Colleague" in text
    assert "Reply button:" not in text and "Prefer a web form?" not in text
    if variant.startswith("forward"):
        assert "asked us to send our request to you" in text and "As the concerned Point of Contact" in text
    else:
        assert "We strongly compel you to direct this to the concerned Point of Contact" in text


def test_form_emails_need_the_reply_address():
    for variant in ("link", "forward_link"):
        with pytest.raises(ValueError, match="reply_to_address"):
            render_onboarding_email(variant, ctx(reply_to_address=None))


def test_forward_callout_addresses_the_point_of_contact():
    """B100: forward 3 asks the colleague, named as the right person, to supply the information; the other emails
    keep the letter's callout."""
    forward = text_of(render_onboarding_email("forward", ctx(forwarded_by="Ms Director"))[1])
    assert (
        "As the concerned Point of Contact, please supply this information through the button below without delay."
        in forward
    )
    assert "direct this to the concerned Point of Contact" not in forward
    reply = text_of(render_onboarding_email("reply", ctx())[1])
    assert (
        "We strongly compel you to direct this to the concerned Point of Contact and supply this information" in reply
    )
    released = render_onboarding_email(
        "forward", ctx(forwarded_by="Ms Director"), template="email/onboarding_forward_2.html.j2"
    )
    assert "We strongly compel you to direct this to the concerned Point of Contact" in text_of(released[1])


def test_no_note_without_forwarded_by():
    for variant in (*VARIANTS, "forward"):
        _, body = render_onboarding_email(variant, ctx())
        assert "asked us to send our request to you as the right person to answer it" not in text_of(body), variant


def test_the_first_reply_version_has_no_forward_button():
    """A stored email renders its own released version (B66: version 1 stays as it was sent)."""
    _, body = render_onboarding_email("reply", ctx(), template="email/onboarding_reply.html.j2")
    assert forward_mailtos(body) == [] and len(reply_mailtos(body)) == 2


def answer_boxes(body: str) -> list[str]:
    """The placeholder text of each answer box, in order."""
    cells = re.findall(r'<td class="answer-box"[^>]*>(.*?)</td>', body, re.S)
    return [html.unescape(re.sub(r"<[^>]+>", "", cell)).strip() for cell in cells]


def test_reply_answer_boxes():
    """Reply 3 (B96: reply 4 has no question list and no boxes)."""
    _, body = render_onboarding_email("reply", ctx(), template="email/onboarding_reply_3.html.j2")
    expected = []
    for q in QUESTIONNAIRE.questions:
        expected += list(q.reply_fields) or [q.answer_hint]
    assert answer_boxes(body) == expected

    text = text_of(body)
    for q in QUESTIONNAIRE.questions:  # each full label, followed by its boxes
        assert f"{q.label} {' '.join(q.reply_fields) or q.answer_hint}" in text, q.key

    # Placeholder-style, dark-mode-safe plain cells.
    [cell] = set(re.findall(r'<td class="answer-box"[^>]*>', body))
    assert 'bgcolor="#ffffff"' in cell and 'height="36"' in cell
    for rule in ("border: 1px solid #b8c2d1", "border-radius: 5px", "padding: 9px 10px", "min-height: 36px"):
        assert rule in cell, rule
    [hint] = set(re.findall(r'<span class="answer-hint"[^>]*>', body))
    for rule in ("color: #8a94a6", "font-style: italic", "font-size: 13px"):
        assert rule in hint, rule


def test_reply_variant_keeps_the_banking_section_and_note():
    """Reply 3 (B96: reply 4 keeps the note only, test_link_email_lists_no_questions)."""
    _, body = render_onboarding_email("reply", ctx(), template="email/onboarding_reply_3.html.j2")
    text = text_of(body)
    for section in QUESTIONNAIRE.sections:
        assert section.title in text
        assert section.intro is None or section.intro in text
    assert BANKING_NOTE in text
    assert "secure online form" not in text


def test_reply_variant_has_no_inputs():
    _, body = render_onboarding_email("reply", ctx())
    for tag in ("<form", "<input", "<textarea", "contenteditable"):
        assert tag not in body, tag


def test_reply_mailto_escaped_in_html():
    _, body = render_onboarding_email("reply", ctx())
    assert "&body=" not in body and "&amp;body=" in body


ADDRESS = "ops+onb-0123456789abcdef0123@simplyfly.test"


def mailto_length(subject: str, airport_name: str, level: int) -> int:
    prefix = f"mailto:{quote(ADDRESS, safe='@+')}?subject={quote('Re: ' + subject, safe='')}&body="
    return len(prefix) + len(quote(reply_draft_body(airport_name, level), safe=""))


def test_reply_mailto_full_draft_fits_with_long_names():
    name = "Chhatrapati Shivaji Maharaj International Airport, Mumbai"
    url = build_reply_mailto("postsmtp23+onb-0123456789abcdef0123@gmail.com", SUBJECT, name)
    assert len(url) <= MAILTO_MAX_CHARS
    assert draft_of(url) == reply_draft_body(name, 0)


@pytest.mark.parametrize("level", range(1, len(DRAFT_LEVELS)))
def test_reply_mailto_shortens_step_by_step(level):
    # A subject just long enough that the previous level doesn't fit, but this one does.
    base = mailto_length("", "Airport", level)
    subject = "S" * (MAILTO_MAX_CHARS - base)
    assert mailto_length(subject, "Airport", level - 1) > MAILTO_MAX_CHARS
    url = build_reply_mailto(ADDRESS, subject, "Airport")
    assert len(url) == MAILTO_MAX_CHARS
    assert draft_of(url) == reply_draft_body("Airport", level)
    assert build_reply_mailto(ADDRESS, subject, "Airport") == url  # deterministic


def test_reply_draft_levels():
    full, no_greeting, short, one_line, numbers = (reply_draft_body("Airport", level) for level in range(5))
    assert full.startswith("Dear Simplyfly team") and not no_greeting.startswith("Dear")
    assert "1.1 Slot format (Yes/No, attach if specific): " in no_greeting
    assert "1.1 Slot format: " in short and "(Yes/No" not in short
    assert "\r\nAccount holder name: \r\n" in short
    assert (
        "4.1 Bank details for AAI & ANS charges (Account holder name, Bank name & branch, Account number, IFSC, "
        "Billing email ID): \r\n" in one_line
    )
    assert "\r\nAccount holder name: " not in one_line
    assert numbers.startswith("1.1: \r\n") and "4.3 (Account holder name" in numbers
    for draft in (full, no_greeting, short, one_line, numbers):
        assert draft.endswith(ATTACHMENTS_LINE)


def test_reply_mailto_refuses_when_nothing_fits():
    with pytest.raises(ValueError, match=str(MAILTO_MAX_CHARS)):
        build_reply_mailto(ADDRESS, "S" * MAILTO_MAX_CHARS, "Airport")


def test_short_labels_and_answer_hints():
    labels = [q.short_label for q in QUESTIONNAIRE.questions]
    assert all(label.strip() for label in labels)
    assert len(labels) == len(set(labels))
    for section in QUESTIONNAIRE.sections:
        for i, q in enumerate(section.questions, 1):
            assert q.short_label.startswith(f"{section.number}.{i} "), q.key
            assert q.answer_hint.strip(), q.key


def test_bank_questions_answered_field_by_field():
    assert [q.key for q in BANK_QUESTIONS] == ["bank_aai_ans", "bank_landing_parking_housing", "other_agency_fees"]
    assert BANK_REPLY_FIELDS == (
        "Account holder name",
        "Bank name & branch",
        "Account number",
        "IFSC",
        "Billing email ID",
    )
    for q in BANK_QUESTIONS:
        assert q.answer_hint.startswith(" · ".join(BANK_REPLY_FIELDS)), q.key


# --- Link and form output unchanged -------------------------------------------------------------

GOLDEN = Path(__file__).parent / "golden"


@pytest.mark.parametrize("variant", ["link", "form"])
def test_link_and_form_output_unchanged(variant):
    # Snapshots rendered from the sample context before the reply variant was added. After an intended
    # template change, regenerate them (with no ONBOARDING_* settings set):
    #   uv run python -m pyservices.modules.onboarding.cli render --variant <v> --out tests/modules/onboarding/golden
    context = build_sample_context(OnboardingSettings(_env_file=None))
    _, body = render_onboarding_email(variant, context)
    assert body.encode("utf-8") == (GOLDEN / f"onboarding_{variant}.html").read_bytes()
