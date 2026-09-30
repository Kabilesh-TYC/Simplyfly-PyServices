from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict

from pyservices.core.config import BASE_SETTINGS_CONFIG


class OnboardingSettings(BaseSettings):
    """Sender/company details for the onboarding email (env prefix ``ONBOARDING_``).

    All optional here so the app starts without them; ``OnboardingEmailContext`` rejects
    missing values at render time.
    """

    model_config = SettingsConfigDict(**BASE_SETTINGS_CONFIG, env_prefix="ONBOARDING_")

    cin: str | None = None
    gstin: str | None = None
    sender_name: str | None = None
    contact_email: str | None = None
    contact_phone: str | None = None
    website_url: str | None = None


@lru_cache
def get_onboarding_settings() -> OnboardingSettings:
    return OnboardingSettings()
