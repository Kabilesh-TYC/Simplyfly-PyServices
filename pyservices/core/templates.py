"""Jinja2 email rendering shared by all modules.

Templates author their CSS as classes in a ``<style>`` block; ``render_email`` inlines it with
css-inline so clients that strip ``<style>`` (Gmail app, Outlook) still get the styling.
``@media`` rules are kept in ``<style>`` for clients that support them.
"""

import html as html_module
import logging
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from functools import lru_cache
from html.parser import HTMLParser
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


# --- B103: HTML that strips cleanly --------------------------------------------------------------------------------

_LAYOUT_TAG = r"</?(?:html|head|body|meta|title|style|table|tbody|thead|tr|td|th|div|p|h[1-6]|ul|ol|li|center)\b[^>]*>"
_SPACE_AFTER_LAYOUT_TAG = re.compile(rf"({_LAYOUT_TAG})\s+", re.IGNORECASE)
_SPACE_BEFORE_LAYOUT_TAG = re.compile(rf"\s+(?={_LAYOUT_TAG})", re.IGNORECASE)
_SPACE_WITH_LINE_BREAK = re.compile(r"[ \t\r\f\v]*\n\s*")


def tidy_layout_whitespace(html: str) -> str:
    """B103: ``html`` without the whitespace right after or before a block or layout tag (``<table>``, ``<td>``,
    ``<p>``, ``<div>`` …), and with any other whitespace that holds a line break as one space. A browser or mail
    program shows neither (the templates have no ``<pre>`` or ``white-space`` styles), but a mail gateway that deletes
    the tags keeps them as indented and blank lines. The space between words and inline elements (``<a>``,
    ``<strong>``) is kept."""
    html = _SPACE_BEFORE_LAYOUT_TAG.sub("", _SPACE_AFTER_LAYOUT_TAG.sub(r"\1", html))
    return _SPACE_WITH_LINE_BREAK.sub(" ", html)


# --- B103: the text part laid out for reading ----------------------------------------------------------------------

_SKIP_TAGS = frozenset({"head", "title", "style", "script"})
_VOID_TAGS = frozenset({"br", "img", "meta", "link", "hr", "input", "col", "wbr"})
_BLOCK_TAGS = frozenset({"p", "div", "td", "th", "tr", "table", "tbody", "h1", "h2", "h3", "li", "ul", "ol", "body"})
# The footer's contact links repeat the signature's, so the text keeps only the footer's legal line.
_SKIP_CLASSES = frozenset({"preheader", "strip", "footer-links"})
_BUTTON_CLASSES = frozenset({"btn", "btn-alt"})
# Lines of one group follow each other without a blank line.
_GROUP_CLASSES = {
    "signoff": "signature",
    "signature-name": "signature",
    "signature-meta": "signature",
    "ways-item": "ways",
    "kv-cell": "kv",
    "card": "cards",
    "card-outline": "cards",
}
# A label is written before the next line as "<prefix><label>: <line>".
_LABEL_CLASSES = {"kv-label": "", "card-title": "- ", "stat-value": "- "}
_TAGLINE_CLASSES = {"tagline": True}
_FOOTER_CLASSES = {"footer": True}
_SEPARATORS_ONLY = re.compile(r"[\s|·•\-–]+")
_LINE_BREAK = "\x00"  # a <br> in the collected text (other line breaks are spaces)
_LINK_SCHEMES = re.compile(r"^(?:mailto:|tel:|https?://)", re.IGNORECASE)


@dataclass
class _Block:
    text: str
    group: str | None = None


def _link_target(href: str) -> str:
    """``mailto:a@b.c`` → ``a@b.c``; web links stay whole."""
    return href[len("mailto:") :] if href.lower().startswith("mailto:") else href


def _same_target(label: str, href: str) -> bool:
    def key(value: str) -> str:
        return _LINK_SCHEMES.sub("", value).rstrip("/").replace(" ", "").lower()

    return key(label) == key(href)


class _LayoutParser(HTMLParser):
    def __init__(self, slots: Mapping[str, str]) -> None:
        super().__init__(convert_charrefs=True)
        self.slots = slots
        self.stack: list[tuple[str, frozenset[str], bool]] = []  # tag, classes, skipped
        self.pieces: list[str] = []
        self.links: list[tuple[int, str, frozenset[str]]] = []  # start in ``pieces``, href, classes
        self.blocks: list[_Block] = []
        self.label: tuple[str, str] | None = None

    def _skipping(self, depth: int | None = None) -> bool:
        return any(skipped for _, _, skipped in self.stack[:depth])

    def _find(self, table: Mapping[str, Any]) -> Any:
        """The value of the innermost open element whose tag or class is in ``table``."""
        for tag, classes, _ in reversed(self.stack):
            if tag in table:
                return table[tag]
            for name in classes:
                if name in table:
                    return table[name]
        return None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        values = dict(attrs)
        classes = frozenset((values.get("class") or "").split())
        if self._skipping():
            if tag not in _VOID_TAGS:
                self.stack.append((tag, classes, True))
            return
        if tag == "br":
            self.pieces.append(_LINE_BREAK)
            return
        if tag in _VOID_TAGS:
            return
        marker = values.get("data-text")
        skipped = (
            tag in _SKIP_TAGS
            or bool(classes & _SKIP_CLASSES)
            or marker == "skip"
            or ("wordmark" in classes and self._find(_FOOTER_CLASSES) is not None)
        )
        if tag in _BLOCK_TAGS or skipped or marker:
            self._flush()
        if marker and marker.startswith("slot:"):
            name = marker[len("slot:") :]
            if name not in self.slots:
                raise ValueError(f"no text for the {name!r} slot")
            self.blocks.append(_Block(self.slots[name]))
            skipped = True
        self.stack.append((tag, classes, skipped))
        if tag == "a" and not skipped:
            self.links.append((len(self.pieces), values.get("href") or "", classes))

    def handle_endtag(self, tag: str) -> None:
        index = next((i for i in range(len(self.stack) - 1, -1, -1) if self.stack[i][0] == tag), None)
        if index is None:
            return
        if not self._skipping(index + 1):
            if tag == "a":
                self._end_link()
            if tag in _BLOCK_TAGS:
                self._flush()
        del self.stack[index:]

    def handle_data(self, data: str) -> None:
        if not self._skipping():
            self.pieces.append(data)

    def _end_link(self) -> None:
        start, href, classes = self.links.pop()
        label = " ".join("".join(self.pieces[start:]).split())
        del self.pieces[start:]
        if classes & _BUTTON_CLASSES:
            # A web button becomes its label and link on their own lines; a mailto: button is left out (the
            # template gives text readers another way).
            if label and href and not href.lower().startswith("mailto:"):
                self._flush()
                self.blocks.append(_Block(f"{label.upper()}\n{href}"))
            return
        if not href or _same_target(label, href):
            self.pieces.append(label)
        else:
            self.pieces.append(f"{label}: {_link_target(href)}")

    def _flush(self) -> None:
        raw = "".join(self.pieces)
        self.pieces.clear()
        self.links = [(0, href, classes) for _, href, classes in self.links]
        text = "\n".join(line for line in (" ".join(part.split()) for part in raw.split(_LINE_BREAK)) if line)
        if not text or _SEPARATORS_ONLY.fullmatch(text):
            return
        prefix = self._find(_LABEL_CLASSES)
        if prefix is not None:
            self.label = (prefix, text)
            return
        if self._find(_TAGLINE_CLASSES) and self.blocks:
            self.blocks[-1].text += f" – {text}"
            return
        if text.startswith("•"):
            text = "-" + text[1:]
        if self.label is not None:
            prefix, label = self.label
            text = f"{prefix}{label}: {text}"
            self.label = None
        self.blocks.append(_Block(text, self._find(_GROUP_CLASSES)))


def html_to_layout_text(html: str, slots: Mapping[str, str] | None = None) -> str:
    """B103: the text part of an email laid out for reading, from its rendered HTML.

    ``<head>``, the preheader and the colour strip are left out. Headings and paragraphs are one line each (the mail
    program wraps it), with a blank line between them and no underlining; the lines of the signature, the "Other ways
    to respond" points, the CIN / GSTIN values and the cards follow each other. A web button is its label
    in capitals with its link on the next line; a ``mailto:`` button is left out. A link is its text, or
    ``text: link`` when the text is not the link. The footer keeps only its legal line (its contact links
    repeat the signature's).

    Template markers: ``data-text="skip"`` leaves an element out; ``data-text="slot:<name>"`` puts ``slots[name]``
    there as it is, in place of the element (``ValueError`` when no text is given for it). Lines end in ``\\n``.
    """
    parser = _LayoutParser(slots or {})
    parser.feed(html)
    parser.close()
    parser._flush()
    parts: list[str] = []
    previous: _Block | None = None
    for block in parser.blocks:
        if previous is not None:
            parts.append("\n" if block.group is not None and block.group == previous.group else "\n\n")
        parts.append(block.text)
        previous = block
    return "".join(parts) + "\n"
