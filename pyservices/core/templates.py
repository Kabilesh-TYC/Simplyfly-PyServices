"""Jinja2 email rendering shared by all modules.

Templates author their CSS as classes in a ``<style>`` block; ``render_email`` inlines it with
css-inline so clients that strip ``<style>`` (Gmail app, Outlook) still get the styling.
``@media`` rules are kept in ``<style>`` for clients that support them.
"""

from collections.abc import Mapping, Sequence
from functools import lru_cache
from pathlib import Path
from typing import Any

import css_inline
from jinja2 import Environment, FileSystemLoader, StrictUndefined

CORE_TEMPLATE_DIR = Path(__file__).parent / "templates"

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


def render_email(template: str, context: Mapping[str, Any], *, template_dirs: Sequence[Path] = ()) -> str:
    """Render ``template`` with ``context`` and return HTML with CSS inlined."""
    env = get_environment(*template_dirs)
    return inline_css(env.get_template(template).render(**context))
