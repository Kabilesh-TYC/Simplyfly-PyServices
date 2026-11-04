import logging

import pytest

from pyservices.core.templates import GMAIL_CLIP_BYTES, html_size_bytes, html_to_layout_text, render_email


def test_html_size_bytes_counts_utf8():
    assert html_size_bytes("abc") == 3
    assert html_size_bytes("’") == 3  # multi-byte characters count as sent


def test_oversized_email_logs_warning_but_renders(tmp_path, caplog):
    (tmp_path / "big.html.j2").write_text("<html><body><p>{{ blob }}</p></body></html>", encoding="utf-8")
    blob = "x" * (GMAIL_CLIP_BYTES + 1_000)

    with caplog.at_level(logging.WARNING, logger="pyservices.core.templates"):
        html = render_email("big.html.j2", {"blob": blob}, template_dirs=[tmp_path])

    assert blob in html
    [record] = [r for r in caplog.records if r.name == "pyservices.core.templates"]
    assert record.levelno == logging.WARNING
    assert record.template == "big.html.j2"
    assert record.size_bytes == html_size_bytes(html) > GMAIL_CLIP_BYTES
    assert "big.html.j2" in record.getMessage()


def test_small_email_logs_nothing(tmp_path, caplog):
    (tmp_path / "small.html.j2").write_text("<p>{{ x }}</p>", encoding="utf-8")
    with caplog.at_level(logging.WARNING, logger="pyservices.core.templates"):
        render_email("small.html.j2", {"x": "hi"}, template_dirs=[tmp_path])
    assert not [r for r in caplog.records if r.name == "pyservices.core.templates"]


# --- B103: html_to_layout_text --------------------------------------------------------------------------------------


def lines(*parts: str) -> str:
    return "\n".join(parts) + "\n"


def test_layout_text_headings_paragraphs_and_skipped_parts():
    html = (
        "<html><head><title>Subject</title><style>.p { color: red; }</style></head><body>"
        '<div class="preheader">Hidden preview</div>'
        '<table><tr><td class="strip">&nbsp;</td></tr></table>'
        '<div class="wordmark">Simply<span>fly</span></div><div class="tagline">Portal</div>'
        "<h1>Title</h1><p>  First   paragraph\n  across lines. </p><h2>Section</h2><p>Second&nbsp;one.</p>"
        "</body></html>"
    )
    assert html_to_layout_text(html) == lines(
        "Simplyfly – Portal",
        "",
        "Title",
        "",
        "First paragraph across lines.",
        "",
        "Section",
        "",
        "Second one.",
    )


def test_layout_text_links_and_buttons():
    html = (
        '<p>See <a href="https://x.test/page">the page</a>, <a href="https://x.test/">x.test</a> or '
        '<a href="mailto:a@x.test">a@x.test</a>.</p>'
        '<table><tr><td><a class="btn" href="https://x.test/form?t=1">Submit Details</a></td></tr></table>'
        '<a class="btn" href="mailto:r@x.test?subject=Re">Reply</a>'
    )
    assert html_to_layout_text(html) == lines(
        "See the page: https://x.test/page, x.test or a@x.test.",
        "",
        "SUBMIT DETAILS",
        "https://x.test/form?t=1",
    )


def test_layout_text_groups_and_bullets():
    html = (
        '<p class="ways-title">Other ways</p><p class="ways-item">&bull;&nbsp; One</p>'
        '<p class="ways-item">&bull; Two</p>'
        '<p class="signoff">Regards,</p><p class="signature-name">Name</p>'
        '<table><tr><td class="footer"><div class="wordmark">Simplyfly</div><div class="footer-links">'
        '<a href="mailto:a@x.test">a@x.test</a>&nbsp;|&nbsp;<a href="tel:+911">+91 1</a></div>'
        '<div class="footer-legal">LLP</div></td></tr></table>'
    )
    assert html_to_layout_text(html) == lines(
        "Other ways",
        "",
        "- One",
        "- Two",
        "",
        "Regards,",
        "Name",
        "",
        "LLP",
    )


def test_layout_text_markers():
    html = '<p>Before</p><p data-text="skip">Not in the text</p><p data-text="slot:answers">Button hint</p><p>After</p>'
    text = html_to_layout_text(html, {"answers": "ANSWERS\n1.1 Q: "})
    assert text == lines("Before", "", "ANSWERS", "1.1 Q: ", "", "After")
    with pytest.raises(ValueError, match="answers"):
        html_to_layout_text(html)
