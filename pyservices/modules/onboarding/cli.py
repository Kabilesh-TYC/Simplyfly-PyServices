"""Render the onboarding emails to HTML files for previewing.

    python -m pyservices.modules.onboarding.cli render --variant all --out ./out

Company details come from ONBOARDING_* settings when set, otherwise from obvious sample values.
"""

import argparse
from pathlib import Path

from pyservices.core.templates import EMAIL_SIZE_BUDGET_BYTES
from pyservices.modules.onboarding.context import OnboardingEmailContext
from pyservices.modules.onboarding.emails import VARIANTS, render_onboarding_email
from pyservices.modules.onboarding.settings import get_onboarding_settings

SAMPLE = {
    "recipient_name": "Airport Director",
    "airport_name": "Chennai International Airport",
    "icao_code": "VOMM",
    "form_url": "https://simplyfly.example/onboarding/form?token=SAMPLE-TOKEN",
    "form_action_url": "https://api.simplyfly.example/api/v1/onboarding/email-form/SAMPLE-TOKEN",
    "cin": "SAMPLE-CIN-0000",
    "gstin": "SAMPLE-GSTIN-0000",
    "sender_name": "Sample Sender",
    "contact_email": "onboarding@simplyfly.example",
    "contact_phone": "+91 00000 00000",
    "website_url": "https://simplyfly.example",
}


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


def build_context(args: argparse.Namespace) -> OnboardingEmailContext:
    given = {
        "recipient_name": args.recipient_name,
        "airport_name": args.airport_name,
        "icao_code": args.icao,
        **get_onboarding_settings().model_dump(),
    }
    return OnboardingEmailContext(**{**SAMPLE, **{k: v for k, v in given.items() if v is not None}})


def main(argv: list[str] | None = None) -> None:
    args = build_parser().parse_args(argv)
    context = build_context(args)
    args.out.mkdir(parents=True, exist_ok=True)
    for variant in VARIANTS if args.variant == "all" else (args.variant,):
        _, html = render_onboarding_email(variant, context)
        path = args.out / f"onboarding_{variant}.html"
        data = html.encode("utf-8")  # bytes, so Windows doesn't add \r and the file matches what is sent
        path.write_bytes(data)
        size = len(data)
        flag = f"  OVER BUDGET ({EMAIL_SIZE_BUDGET_BYTES / 1000:.0f} KB)" if size > EMAIL_SIZE_BUDGET_BYTES else ""
        print(f"wrote {path} ({size / 1000:.1f} KB){flag}")


if __name__ == "__main__":
    main()
