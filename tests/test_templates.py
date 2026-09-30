import logging

from pyservices.core.templates import GMAIL_CLIP_BYTES, html_size_bytes, render_email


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
