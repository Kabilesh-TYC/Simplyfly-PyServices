"""The onboarding setting catalogue (PRD database §11). ``description`` = the Meaning text of §11.

Module ``onboarding``. A missing ``core_settings`` row means the default below applies.
"""

import dataclasses

from pyservices.core.config import Settings
from pyservices.core.settings_registry import SettingDef

MODULE = "onboarding"
PROVIDER_KEY = "bank_validation.provider"
NO_PROVIDER = "none"

ONBOARDING_SETTINGS: tuple[SettingDef, ...] = (
    SettingDef(
        "mailing.enabled",
        "bool",
        False,
        "mailing_toggle",
        "Master switch: when off, the scheduler queues nothing and the sender sends nothing (queued emails wait).",
    ),
    SettingDef(
        "mailing.default_interval_days",
        "int",
        60,
        "mailing",
        "Days between two cycles of an airport, unless the airport has `interval_days_override`.",
        min=1,
        max=730,
    ),
    SettingDef(
        "mailing.cycle_anchor",
        "enum",
        "confirmed",
        "mailing",
        "What the interval counts from: the confirmation date of the airport's answers, or the sending date of the "
        "cycle's request.",
        choices=("confirmed", "last_sent"),
    ),
    SettingDef(
        "mailing.first_email",
        "enum",
        "immediately",
        "mailing",
        "When a newly added airport's first request goes out: at once (ignoring the sending window), or in the next "
        "window.",
        choices=("immediately", "next_window"),
    ),
    SettingDef(
        "mailing.link_validity_days",
        "int",
        30,
        "mailing",
        "Days a form / reply link stays valid, counted from sending.",
        min=1,
        max=180,
    ),
    SettingDef(
        "mailing.timezone",
        "timezone",
        "Asia/Kolkata",
        "mailing",
        "Zone of the sending window, blackout dates, and the day and month boundaries of limits and budgets.",
    ),
    SettingDef(
        "mailing.window_start",
        "time",
        "10:00",
        "mailing",
        "Start of the daily sending window (local time).",
    ),
    SettingDef(
        "mailing.window_end",
        "time",
        "17:00",
        "mailing",
        "End of the daily sending window (local time, exclusive).",
    ),
    SettingDef(
        "mailing.window_days",
        "weekdays",
        ["mon", "tue", "wed", "thu", "fri"],
        "mailing",
        "Weekdays on which emails are sent.",
    ),
    SettingDef(
        "mailing.blackout_dates",
        "dates",
        [],
        "mailing",
        "Local dates on which nothing is sent.",
    ),
    SettingDef(
        "mailing.daily_limit",
        "int",
        150,
        "mailing",
        "Maximum number of addresses (To + CC) emailed per local day.",
        min=1,
        max=500,
    ),
    SettingDef(
        "mailing.hourly_limit",
        "int",
        None,
        "mailing",
        "Maximum number of addresses (To + CC) per rolling 60 minutes; `null` = no hourly limit.",
        min=1,
        max=500,
        nullable=True,
    ),
    SettingDef(
        "mailing.no_response_retry_days",
        "int",
        60,
        "mailing",
        "Days after a cycle closed as `no_response` before a new cycle starts (tentative, O5).",
        min=1,
        max=730,
    ),
    SettingDef(
        "mailing.send_order",
        "enum",
        "oldest_due",
        "mailing",
        "Order in which queued emails are sent.",
        choices=("oldest_due", "requests_first", "reminders_first"),
    ),
    SettingDef(
        "reminders.enabled",
        "bool",
        True,
        "mailing",
        "Whether automatic reminders are sent.",
    ),
    SettingDef(
        "reminders.interval_days",
        "int",
        7,
        "mailing",
        "Days after the cycle's last request or reminder before the next reminder.",
        min=1,
        max=90,
    ),
    SettingDef(
        "reminders.max_per_cycle",
        "int",
        3,
        "mailing",
        "Maximum reminders per cycle (manual reminders count).",
        min=0,
        max=10,
    ),
    SettingDef(
        "reminders.after_max",
        "enum",
        "no_response",
        "mailing",
        "After the last reminder's interval: close the cycle as `no_response`; also pause the airport; or keep "
        "sending reminders.",
        choices=("no_response", "pause_airport", "keep_reminding"),
    ),
    SettingDef(
        "mailing.max_forwards_per_cycle",
        "int",
        3,
        "mailing",
        "Maximum colleagues an airport can forward the request to per cycle (0 = forwarding off).",
        min=0,
        max=10,
    ),
    SettingDef(
        "bounce.no_to_action",
        "enum",
        "pause_airport",
        "mailing",
        "When no usable To address remains: pause the airport, or send to the CC addresses as To.",
        choices=("pause_airport", "use_cc"),
    ),
    SettingDef(
        "template.active",
        "enum",
        "reply",
        "mailing",
        "Template for new requests and reminders: `reply` (answer by replying), `link` (our hosted form) or `zoho` "
        "(the Zoho Forms link of `zoho_forms.form_url`, B74); recorded on each email and never drives logic (E3).",
        choices=("reply", "link", "zoho"),
    ),
    # B94: the version of each request template that new emails use; `latest` = the newest. The choices are
    # `latest` plus the released versions of services.emails.TEMPLATES (a test keeps them equal).
    SettingDef(
        "template.version.reply",
        "enum",
        "latest",
        "mailing",
        "Version of the `reply` template for new requests and reminders: `latest` (the newest) or a released version, "
        "to roll back (B94). Emails already queued keep their version.",
        choices=("latest", "1", "2", "3", "4"),
    ),
    SettingDef(
        "template.version.link",
        "enum",
        "latest",
        "mailing",
        "Version of the `link` template for new requests and reminders: `latest` (the newest) or a released version, "
        "to roll back (B94). Emails already queued keep their version.",
        choices=("latest", "1", "2", "3"),
    ),
    SettingDef(
        "template.version.zoho",
        "enum",
        "latest",
        "mailing",
        "Version of the `zoho` template for new requests and reminders: `latest` (the newest) or a released version, "
        "to roll back (B94). Emails already queued keep their version.",
        choices=("latest", "1", "2"),
    ),
    SettingDef(
        "template.version.forward",
        "enum",
        "latest",
        "mailing",
        "Version of the `forward` template for new forwards: `latest` (the newest) or a released version, to roll "
        "back (B94). Emails already queued keep their version.",
        choices=("latest", "1", "2", "3"),
    ),
    SettingDef(
        "zoho_forms.form_url",
        "string",
        None,
        "mailing",
        "Public link of the Zoho Forms questionnaire (B73, B74), e.g. `https://forms.zohopublic.in/…/formperma/…`. "
        "The `zoho` template's buttons open it with the email's reference in `?ref=`; required while "
        "`template.active` is `zoho`. Must start with `https://`.",
        nullable=True,
        max_length=500,
    ),
    SettingDef(
        "inbox.check_interval_minutes",
        "int",
        60,
        "mailing",
        "Minutes between two mailbox checks.",
        min=5,
        max=1440,
    ),
    SettingDef(
        "inbox.folders",
        "string_list",
        ["[Gmail]/All Mail", "[Gmail]/Spam"],
        "mailing",
        "Mailbox folders read for replies and bounces. Gmail: [Gmail]/All Mail, [Gmail]/Spam. Microsoft 365: inbox, "
        "junkemail.",
    ),
    SettingDef(
        "ai.fallback_enabled",
        "bool",
        True,
        "ai",
        "Use AI when the rules parser reads too few answers.",
    ),
    SettingDef(
        "ai.provider",
        "enum",
        "openai",
        "ai",
        "The one active AI provider.",
        choices=("anthropic", "openai"),
    ),
    SettingDef(
        "ai.model",
        "string",
        "gpt-4o-mini",
        "ai",
        "Model name sent to the provider; also the key into `ai.prices`.",
        max_length=100,
    ),
    SettingDef(
        "ai.trigger_threshold_pct",
        "int",
        70,
        "ai",
        "AI is used when the rules read fewer than this percentage of the questions.",
        min=0,
        max=100,
    ),
    SettingDef(
        "ai.monthly_budget_usd",
        "number",
        10,
        "ai",
        "AI spend cap per local month; once reached, AI calls are skipped (`skipped_budget`).",
        min=0,
        max=1000,
    ),
    SettingDef(
        "ai.prices",
        "prices",
        {
            "claude-haiku-4-5": {"input": 1.0, "output": 5.0, "cachedInput": 0.1},
            "gpt-4o-mini": {"input": 0.15, "output": 0.6, "cachedInput": 0.075},
        },
        "ai",
        "List prices per model (USD per 1M tokens) used for cost estimates.",
    ),
    SettingDef(
        "ai.usd_to_inr",
        "number",
        88,
        "ai",
        "Exchange rate used to show AI spend in ₹.",
        min=1,
        max=1000,
    ),
    SettingDef(
        "ai.timeout_seconds",
        "int",
        30,
        "ai",
        "Timeout of one AI call.",
        min=5,
        max=120,
    ),
    SettingDef(
        "bank_validation.enabled",
        "bool",
        True,
        "superadmin",
        "Automatic bank checks when answers arrive (carry-over from the based-on set always applies).",
    ),
    SettingDef(
        "bank_validation.provider",
        "enum",
        "none",
        "superadmin",
        "Active verification provider adapter; `none` = no paid provider: IFSC lookup, then `ManualVerifier` (a "
        "person records the result, `manual` row in `pending`), until a provider is chosen. `manual` is not a choice.",
        # `none` + the registered adapter names (`fake` only in development): `settings_catalogue` computes them from
        # the provider registry (API §17, B41).
        choices=("none",),
    ),
    SettingDef(
        "bank_validation.ifsc_lookup",
        "bool",
        True,
        "superadmin",
        "Run the free IFSC lookup before the provider.",
    ),
    SettingDef(
        "bank_validation.name_match_threshold_pct",
        "int",
        80,
        "superadmin",
        "A name-match score below this turns a `valid` result into `name_mismatch`.",
        min=0,
        max=100,
    ),
    SettingDef(
        "bank_validation.monthly_budget_inr",
        "number",
        0,
        "superadmin",
        "Paid checks stop for the local month when reached (0 = no paid checks).",
        min=0,
        max=1000000,
    ),
    SettingDef(
        "bank_validation.price_per_check_inr",
        "number",
        None,
        "superadmin",
        "Price of one paid check, from the chosen provider; `null` = no paid checks.",
        min=0,
        max=1000,
        nullable=True,
    ),
    SettingDef(
        "bank_validation.notice_on",
        "enum_list",
        ["invalid", "name_mismatch"],
        "superadmin",
        "Results that draft a validation email to the airport (sent only after approval).",
        choices=("invalid", "name_mismatch", "error"),
    ),
    SettingDef(
        "privacy.record_ip",
        "bool",
        False,
        "superadmin",
        "Store admins' IP addresses with their change sets (`core_change_set_ips`). Stays `false` until legal / "
        "compliance approval (DPDP Act 2023).",
    ),
    SettingDef(
        "privacy.ip_retention_days",
        "int",
        365,
        "superadmin",
        "Days after which stored IP addresses are deleted.",
        min=30,
        max=3650,
    ),
)


def settings_catalogue(settings: Settings) -> tuple[SettingDef, ...]:
    """``ONBOARDING_SETTINGS`` with the ``bank_validation.provider`` choices computed from the provider registry:
    ``none`` + the registered adapter names (API §17, B41; ``fake`` only when ``ENVIRONMENT=development``). The
    settings endpoints validate with it and ``GET /settings/options`` shows it."""
    from pyservices.modules.onboarding.bank import provider_registry

    choices = (NO_PROVIDER, *provider_registry(settings))
    return tuple(
        dataclasses.replace(definition, choices=choices) if definition.key == PROVIDER_KEY else definition
        for definition in ONBOARDING_SETTINGS
    )
