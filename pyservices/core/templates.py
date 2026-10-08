"""Jinja2 email rendering shared by all modules.

Templates author their CSS as classes in a ``<style>`` block; ``render_email`` inlines it with
css-inline so clients that strip ``<style>`` (Gmail app, Outlook) still get the styling.
``@media`` rules are kept in ``<style>`` for clients that support them.
"""

import html as html_module
import logging
import re
from collections.abc import Mapping, Sequence
from functools import lru_cache
from pathlib import Path
from typing import Any

import css_inline
import nh3
from jinja2 import Environment, FileSystemLoader, StrictUndefined

CORE_TEMPLATE_DIR = Path(__file__).parent / "templates"

# Gmail clips messages whose HTML exceeds ~102 KB behind "[Message clipped]", hiding everything after
# the cut (e.g. a form's Submit button). Templates should stay under the budget to leave headroom.
GMAIL_CLIP_BYTES = 102_000
EMAIL_SIZE_BUDGET_BYTES = 90_000

logger = logging.getLogger(__name__)

# Brand palette, exposed to templates as ``colors`` for the ``bgcolor`` attributes that
# must mirror the CSS backgrounds (see base.html.j2).
COLORS = {
    "navy": "#0b2a5b",
    "blue": "#1553b6",
    "saffron": "#f28c28",
    "green": "#138808",
    "text": "#1f2937",
    "muted": "#5b6472",
    "border": "#dde3ec",
    "panel": "#f5f8fc",
    "page": "#eef2f7",
    "white": "#ffffff",
    "callout": "#fff6ec",
    "notice_info": "#eef4ff",
    "notice_success": "#eef8ee",
}

_inliner = css_inline.CSSInliner(keep_at_rules=True, load_remote_stylesheets=False)


@lru_cache
def get_environment(*template_dirs: Path) -> Environment:
    """Environment that loads core templates plus the given module template dirs.

    Module dirs are searched first, so a module can override a core template.
    """
    search_path = [d for d in (*template_dirs, CORE_TEMPLATE_DIR) if d.is_dir()]
    env = Environment(
        loader=FileSystemLoader(search_path),
        autoescape=True,
        undefined=StrictUndefined,
        trim_blocks=True,
        lstrip_blocks=True,
    )
    env.globals["colors"] = COLORS
    return env


def inline_css(html: str) -> str:
    return _inliner.inline(html)


def html_size_bytes(html: str) -> int:
    """Size of ``html`` as sent (UTF-8 bytes), which is what Gmail's clipping limit counts."""
    return len(html.encode("utf-8"))


def render_email(template: str, context: Mapping[str, Any], *, template_dirs: Sequence[Path] = ()) -> str:
    """Render ``template`` with ``context`` and return HTML with CSS inlined.

    Logs a warning (but still returns the HTML) when the result is large enough for Gmail to clip.
    """
    env = get_environment(*template_dirs)
    html = inline_css(env.get_template(template).render(**context))
    size = html_size_bytes(html)
    if size > GMAIL_CLIP_BYTES:
        logger.warning(
            "rendered email %s is %d bytes, over the Gmail clip size of %d bytes",
            template,
            size,
            GMAIL_CLIP_BYTES,
            extra={"template": template, "size_bytes": size, "limit_bytes": GMAIL_CLIP_BYTES},
        )
    return html


# §23.5 step 1: these tags end a line of text.
_LINE_BREAKS = re.compile(r"<br\s*/?>|</p\s*>|</tr\s*>|</div\s*>", re.IGNORECASE)


def html_to_text(html: str) -> str:
    """HTML converted to text (PRD API §23.5 step 1, B30): ``<br>``, ``</p>``, ``</tr>`` and ``</div>`` become
    newlines, then ``nh3.clean(html, tags=set())`` drops every tag (and the content of ``<script>`` / ``<style>``),
    then ``html.unescape``. The text part of every outgoing email (§24.3) and the parser's text of an HTML-only reply
    (MS5)."""
    return html_module.unescape(nh3.clean(_LINE_BREAKS.sub("\n", html), tags=set()))
