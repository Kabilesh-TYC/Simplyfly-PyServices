from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict

from pyservices.core.config import BASE_SETTINGS_CONFIG


class OnboardingSettings(BaseSettings):
    """Sender/company details for the onboarding email (env prefix ``ONBOARDING_``).

    All optional here so the app starts without them; ``OnboardingEmailContext`` rejects
    missing values at render time.
    """

    # env_ignore_empty: the blank `ONBOARDING_CIN=` lines copied from .env.example mean "not set".
    model_config = SettingsConfigDict(**BASE_SETTINGS_CONFIG, env_prefix="ONBOARDING_", env_ignore_empty=True)

    cin: str | None = None
    gstin: str | None = None
    sender_name: str | None = None
    contact_email: str | None = None
    contact_phone: str | None = None
    website_url: str | None = None


@lru_cache
def get_onboarding_settings() -> OnboardingSettings:
    return OnboardingSettings()


def company_settings() -> OnboardingSettings:
    """Dependency for the routes that queue email (company values for ``render_context``, API §24.2); tests override
    it so the developer's ``.env`` is never read."""
    return get_onboarding_settings()
