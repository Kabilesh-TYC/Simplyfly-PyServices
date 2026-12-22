"""Models of the settings group (PRD API §17). Setting keys keep their own form (``mailing.daily_limit``)."""

from typing import Annotated, Any

from pydantic import Field, StringConstraints, model_serializer, model_validator
from pydantic.alias_generators import to_camel

from pyservices.core.http import CamelModel, RequestModel
from pyservices.modules.onboarding.schemas.common import DateTimeZ, Reason, UserRef


class SettingItem(CamelModel):
    key: str
    value: Any
    is_default: bool
    updated_at: DateTimeZ | None
    updated_by: UserRef | None
    lock_version: int | None


class SettingItems(CamelModel):
    items: list[SettingItem]


class SettingOption(CamelModel):
    """``min`` / ``max`` / ``choices`` / ``maxItems`` omitted when not set."""

    key: str
    type: str
    default: Any
    min: int | float | None = None
    max: int | float | None = None
    choices: list[str] | None = None
    max_items: int | None = None
    nullable: bool
    group: str
    description: str

    @model_serializer(mode="wrap")
    def _omit_unset_limits(self, handler: Any) -> dict[str, Any]:
        data = handler(self)
        for name in ("min", "max", "choices", "max_items"):
            if getattr(self, name) is None:
                data.pop(name, None)
                data.pop(to_camel(name), None)
        return data


class SettingOptions(CamelModel):
    items: list[SettingOption]


class SettingChangeInput(RequestModel):
    """``value`` (any JSON value, ``null`` included) or ``reset: true``, never both; ``lockVersion`` = the stored
    row's version, ``null`` when the default applies."""

    key: Annotated[str, StringConstraints(min_length=1, max_length=100)]
    value: Any = None
    reset: bool = False
    lock_version: int | None

    @model_validator(mode="after")
    def _value_or_reset(self) -> "SettingChangeInput":
        sent = "value" in self.model_fields_set
        if self.reset and sent:
            raise ValueError("send value or reset, not both")
        if not self.reset and not sent:
            raise ValueError("send value or reset")
        return self


class SettingsPatch(RequestModel):
    changes: Annotated[list[SettingChangeInput], Field(min_length=1)]
    reason: Reason
