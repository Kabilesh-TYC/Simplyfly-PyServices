# PyServices

One Python FastAPI app that sits next to `Backend/` and `Frontend/` and holds one module per feature.
Modules live in `pyservices/modules/<name>/` and are mounted at `/api/v1/<name>`. Shared code lives in
`pyservices/core/`.

Current modules:

| Module       | Prefix               | What it does                                                                   |
|--------------|----------------------|--------------------------------------------------------------------------------|
| `onboarding` | `/api/v1/onboarding` | Email templates that ask Indian airport operators for operational data (no routes yet) |

## Install

Requires Python 3.12+ and [uv](https://docs.astral.sh/uv/). uv manages the virtualenv (`.venv/`) and the
lockfile (`uv.lock`), so do not use `pip`.

```sh
cd PyServices
uv sync                 # creates .venv, installs the app (editable) plus the dev group (pytest, ruff, httpx)
cp .env.example .env    # then fill in the ONBOARDING_* values
```

Dependencies are changed with uv so that `pyproject.toml` and `uv.lock` stay in sync:

```sh
uv add <package>             # runtime dependency
uv add --dev <package>       # dev-only dependency (the [dependency-groups] dev table)
uv lock --upgrade-package <package>
```

## Run

```sh
uv run uvicorn pyservices.main:create_app --factory --reload   # http://localhost:8000/api/v1/health
uv run pytest
uv run ruff check . && uv run ruff format --check .
```

### Settings

Settings come from real environment variables and from an env file (see `.env.example`). When a
variable is set in both places, the environment variable wins.

The env file is `PyServices/.env`. It is found from the package location, not the working directory,
so `uv run --project PyServices ...` from the repo root reads the same file. To use a file somewhere
else, as in a deployment, set `PYSERVICES_ENV_FILE=/path/to/file.env` as a real environment variable.
It has no effect inside the env file itself. The default location assumes the editable/source install
that `uv sync` creates. With a non-editable install (a built wheel), you must set
`PYSERVICES_ENV_FILE`.

| Variable          | Default                 | Notes                                          |
|-------------------|-------------------------|------------------------------------------------|
| `ENVIRONMENT`     | `development`           |                                                |
| `ENABLED_MODULES` | `onboarding`            | Comma list. An unknown name fails at startup.   |
| `FRONTEND_URL`    | `http://localhost:5174` |                                                |
| `PUBLIC_BASE_URL` | `http://localhost:8000` |                                                |
| `ONBOARDING_*`    | none                    | `CIN`, `GSTIN`, `SENDER_NAME`, `CONTACT_EMAIL`, `CONTACT_PHONE`, `WEBSITE_URL`. Rendering fails if any is missing. |

## Render the onboarding emails

```sh
uv run python -m pyservices.modules.onboarding.cli render --variant all --out ./out
uv run python -m pyservices.modules.onboarding.cli render --variant link --out ./out \
    --recipient-name "Airport Director" --airport-name "Chennai International Airport" --icao VOMM
```

This writes `out/onboarding_<variant>.html`. Values that are not passed come from `ONBOARDING_*` settings,
and otherwise from obvious sample values (`SAMPLE-CIN-0000`, `simplyfly.example`, ...).

From code:

```python
from pyservices.modules.onboarding.context import OnboardingEmailContext
from pyservices.modules.onboarding.emails import render_onboarding_email
from pyservices.modules.onboarding.settings import get_onboarding_settings

context = OnboardingEmailContext.from_settings(
    get_onboarding_settings(),
    airport_name="Chennai International Airport",
    icao_code="VOMM",
    form_url="https://…/onboarding/form?token=…",
)
subject, html = render_onboarding_email("link", context)
```

There are two variants:

- **link** (production): the letter, the question list with answer-type chips, and "Submit Airport Details"
  buttons that link to `form_url`.
- **form** (experimental): the full questionnaire as `<form method="post" enctype="multipart/form-data">`
  posting to `form_action_url`, with a link to `form_url` above and below it. Apple Mail and iOS Mail
  support it, Gmail warns on submit, and Outlook strips or disables it.

How the templates work:

- The templates are Jinja2 with autoescape on and `StrictUndefined`, so a missing variable raises.
  `OnboardingEmailContext` rejects missing or blank values and leftover `[...]` placeholders.
- CSS is written as classes in `<style>`. `core.templates.render_email` inlines it with css-inline and
  keeps only the `@media` rules in `<style>`. The `:root { color-scheme }` block has
  `data-css-inline="keep"` and is kept as written.
- The questionnaire exists only once, as data, in `modules/onboarding/questions.py`. Both variants render
  from it.
- `templates/email/base.html.j2` and `macros.html.j2` are brand-level and contain nothing
  onboarding-specific, so they can move to `pyservices/core/templates/email/` unchanged. `core/templates/`
  is already on the loader path.

### Form field names (form variant)

Email clients run no JavaScript, so "add more" answers get fixed rows. Names are flat snake_case.
`N` is the row number, starting at 1.

| Question key                   | Inputs                                                                   |
|--------------------------------|--------------------------------------------------------------------------|
| `slot_format`                  | `slot_format` (radio `yes`/`no`), `slot_format_file` (file: PDF/PNG/JPEG) |
| `slot_request_emails`          | `slot_request_email_1` … `_3`                                            |
| `slot_followup`                | `slot_followup` (radio), `slot_followup_phone_1`, `_2`                   |
| `ppr_mandatory`                | `ppr_mandatory` (radio)                                                  |
| `aocc_contacts`                | `aocc_N_email`, `aocc_N_phone` (N = 1–2)                                 |
| `landing_parking_restrictions` | `landing_parking_restrictions` (textarea, max 500)                       |
| `atc_satco_contacts`           | `atc_email`, `atc_phone`, `satco_email`, `satco_phone`                   |
| `security_team_required`       | `security_team_required` (radio), `security_N_name`, `_email`, `_phone` (N = 1–2) |
| `gha_contacts`                 | `gha_N_name`, `gha_N_email`, `gha_N_phone` (N = 1–2)                     |
| `catering_contacts`            | `catering_N_name`, `_email`, `_phone` (N = 1–2)                          |
| `mro_contacts`                 | `mro_N_name`, `_email`, `_phone` (N = 1–2)                               |
| `bank_aai_ans`                 | `bank_aai_ans_account_name`, `_bank_name`, `_account_number`, `_ifsc`, `_billing_email` |
| `bank_landing_parking_housing` | `bank_landing_parking_housing_` + the same five suffixes                 |
| `other_agency_fees`            | `other_agency_fees_N_` + the same five suffixes (N = 1–2)                |

`questions.QUESTIONNAIRE.form_field_names` is the authoritative list, and a test checks that the form
renders exactly these names.

## Add a module

1. Create `pyservices/modules/<name>/__init__.py` that exports
   `module = Module(name="<name>", router=router, template_dir=...)`. See `core/module.py`.
2. Put routes on the module's `APIRouter`. They are served under `/api/v1/<name>`.
3. For module settings, add a `BaseSettings` subclass with `env_prefix="<NAME>_"` that reuses
   `core.config.BASE_SETTINGS_CONFIG`, and document its variables in `.env.example`.
4. For emails, call `core.templates.render_email(template, context, template_dirs=[module.template_dir])`.
   Core templates are always on the path.
5. Add `<name>` to `ENABLED_MODULES`, and add tests under `tests/modules/<name>/`.

`table_prefix` on `Module` is reserved for when persistence is added. There is no database yet.
