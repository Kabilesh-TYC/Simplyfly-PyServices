import html
import re

import pytest
from pydantic import ValidationError

from pyservices.core.templates import EMAIL_SIZE_BUDGET_BYTES, html_size_bytes
from pyservices.modules.onboarding.context import OnboardingEmailContext
from pyservices.modules.onboarding.emails import SUBJECT, VARIANTS, render_onboarding_email
from pyservices.modules.onboarding.questions import BANKING_NOTE, QUESTIONNAIRE

FULL = {
    "recipient_name": "Airport Director",
    "airport_name": "Chennai International Airport",
    "icao_code": "vomm",
    "form_url": "https://simplyfly.test/onboarding/form?token=abc123&x=1",
    "form_action_url": "https://api.simplyfly.test/api/v1/onboarding/email-form/abc123",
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
    _, _, body = rendered
    text = text_of(body)
    for question in QUESTIONNAIRE.questions:
        assert question.label in text, question.key
    for section in QUESTIONNAIRE.sections:
        assert section.title in text
        if section.intro:
            assert section.intro in text
    assert BANKING_NOTE in text


def test_letter_text_verbatim(rendered):
    text = text_of(rendered[2])
    assert "(CIN: TEST-CIN-1 | GSTIN: TEST-GSTIN-1)" in text
    assert (
        "We strongly compel you to direct this to the concerned Point of Contact and supply the following "
        "information without delay:" in text
    )
    assert "your airport’s profile is updated instantly for the world to see." in text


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


def test_form_url_in_both_ctas(rendered):
    variant, _, body = rendered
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


def test_link_variant_has_no_form():
    _, body = render_onboarding_email("link", ctx())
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
    assert 'style="' in body and body.count('style="') > 100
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
