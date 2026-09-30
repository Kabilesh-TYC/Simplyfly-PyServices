"""Render the onboarding emails to HTML files for previewing.

    python -m pyservices.modules.onboarding.cli render --variant all --out ./out

Values come from ``samples.build_sample_context``: ONBOARDING_* settings when set, otherwise sample values.
To send a test email, use the development-only ``POST /api/v1/onboarding/test-email`` endpoint (see README).
"""

import argparse
from pathlib import Path

from pyservices.core.templates import EMAIL_SIZE_BUDGET_BYTES, html_size_bytes
from pyservices.modules.onboarding.emails import VARIANTS, render_onboarding_email
from pyservices.modules.onboarding.samples import build_sample_context
from pyservices.modules.onboarding.settings import OnboardingSettings, get_onboarding_settings


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m pyservices.modules.onboarding.cli")
    commands = parser.add_subparsers(dest="command", required=True)

    render = commands.add_parser("render", help="write onboarding_<variant>.html files")
    render.add_argument("--variant", choices=[*VARIANTS, "all"], default="all")
    render.add_argument("--out", type=Path, default=Path("out"))
    render.add_argument("--recipient-name")
    render.add_argument("--airport-name")
    render.add_argument("--icao")
    return parser


def _size_label(size: int) -> str:
    flag = f"  OVER BUDGET ({EMAIL_SIZE_BUDGET_BYTES / 1000:.0f} KB)" if size > EMAIL_SIZE_BUDGET_BYTES else ""
    return f"{size / 1000:.1f} KB{flag}"


def main(argv: list[str] | None = None, *, onboarding_settings: OnboardingSettings | None = None) -> int:
    args = build_parser().parse_args(argv)
    context = build_sample_context(
        onboarding_settings or get_onboarding_settings(),
        recipient_name=args.recipient_name,
        airport_name=args.airport_name,
        icao_code=args.icao,
    )
    args.out.mkdir(parents=True, exist_ok=True)
    for variant in VARIANTS if args.variant == "all" else (args.variant,):
        _, html = render_onboarding_email(variant, context)
        path = args.out / f"onboarding_{variant}.html"
        path.write_bytes(html.encode("utf-8"))  # bytes, so Windows doesn't add \r and the file matches what is sent
        print(f"wrote {path} ({_size_label(html_size_bytes(html))})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
