"""Third-party vendors of an airport (B107).

SimplyFly's own list of ground handlers, caterers and MROs it uses at an airport. Nothing here reads or writes answer
sets, the questionnaire, the forms, recipients or emails, and nothing there reads this table. A vendor can have bank
details (B118): encrypted, masked in every view, one field at a time in full (``reveal_bank_value``).
"""

from typing import Any

from sqlalchemy import case, select
from sqlalchemy.orm import Session

from pyservices.core import crypto, masking
from pyservices.core.crypto import LIMIT_NAME, LIMIT_SHORT
from pyservices.core.exceptions import NotFound
from pyservices.core.history import ChangeRecorder
from pyservices.core.http import forbidden
from pyservices.core.ids import new_id
from pyservices.core.locking import check_and_bump
from pyservices.modules.onboarding.models import OnboardingAirport, OnboardingVendor
from pyservices.modules.onboarding.schemas.bank import Revealed
from pyservices.modules.onboarding.schemas.vendors import (
    MAX_PER_CATEGORY,
    VENDOR_CATEGORIES,
    Vendor,
    VendorBank,
    VendorBankInput,
    VendorsSave,
)
from pyservices.modules.onboarding.services.airports import invalid, lock_airport

VENDORS = "onboarding_vendors"
FIELDS = ("category", "organization_name", "contact_person", "email", "phone")
BANK_LIMITS = {  # stored in "<field>_enc"
    "account_holder": LIMIT_NAME,
    "bank_branch": LIMIT_NAME,
    "account_number": LIMIT_SHORT,
    "ifsc": LIMIT_SHORT,
}
REVEAL_FIELDS = {"accountNumber": "account_number", "ifsc": "ifsc", "accountHolder": "account_holder"}


def _bank_values(vendor: OnboardingVendor) -> dict[str, str | None]:
    """The bank details in full (for the history and to compare); every value None when there are none."""
    if vendor.enc_key_id is None:
        return dict.fromkeys(BANK_LIMITS)
    cipher = crypto.get_crypto()
    tokens = {field: getattr(vendor, f"{field}_enc") for field in BANK_LIMITS}
    return {field: None if token is None else cipher.decrypt_text(token) for field, token in tokens.items()}


def _set_bank(vendor: OnboardingVendor, bank: VendorBankInput | None) -> None:
    if bank is None:
        for field in BANK_LIMITS:
            setattr(vendor, f"{field}_enc", None)
        vendor.enc_key_id = None
        return
    cipher = crypto.get_crypto()
    for field, limit in BANK_LIMITS.items():
        value = getattr(bank, field)
        setattr(vendor, f"{field}_enc", None if value is None else cipher.encrypt_text(value, limit))
    vendor.enc_key_id = cipher.current_key_id


def _bank_view(vendor: OnboardingVendor) -> VendorBank | None:
    if vendor.enc_key_id is None:
        return None
    values = _bank_values(vendor)
    return VendorBank(
        account_holder=masking.mask_name(values["account_holder"]),
        bank_branch=values["bank_branch"],
        account_number=masking.mask_account_number(values["account_number"]),
        ifsc=masking.mask_ifsc(values["ifsc"]),
    )


def vendor_view(vendor: OnboardingVendor) -> Vendor:
    return Vendor(
        id=vendor.id,
        airport_id=vendor.airport_id,
        category=vendor.category,
        organization_name=vendor.organization_name,
        contact_person=vendor.contact_person,
        email=vendor.email,
        phone=vendor.phone,
        bank=_bank_view(vendor),
        created_at=vendor.created_at,
        updated_at=vendor.updated_at,
        lock_version=vendor.lock_version,
    )


def list_vendors(session: Session, airport_id: str) -> list[Vendor]:
    """By category (gha, catering, mro), then in the order they were added."""
    order = case({category: index for index, category in enumerate(VENDOR_CATEGORIES)}, value=OnboardingVendor.category)
    query = (
        select(OnboardingVendor)
        .where(OnboardingVendor.airport_id == airport_id)
        .order_by(order, OnboardingVendor.created_at, OnboardingVendor.id)
    )
    return [vendor_view(vendor) for vendor in session.scalars(query)]


def _label(airport: OnboardingAirport) -> str:
    return f"{airport.icao_code}: third-party vendor"  # never the name or contact (the label is stored in plain text)


def _values(vendor: OnboardingVendor) -> dict[str, Any]:
    return {field: getattr(vendor, field) for field in FIELDS}


def reveal_bank_value(
    session: Session, airport: OnboardingAirport, vendor_id: str, field: str, recorder: ChangeRecorder
) -> Revealed:
    """One value in full (null when there are no bank details), recorded as ``viewed``. Never logged."""
    vendor = session.get(OnboardingVendor, vendor_id)
    if vendor is None or vendor.airport_id != airport.id:
        raise NotFound("vendor not found")
    column = REVEAL_FIELDS[field]
    recorder.viewed(VENDORS, vendor.id, _label(airport), column)
    return Revealed(field=field, value=_bank_values(vendor)[column])


def save_vendors(
    session: Session, airport_id: str, body: VendorsSave, recorder: ChangeRecorder, *, can_edit_bank: bool
) -> list[Vendor]:
    """The airport ``FOR UPDATE`` first (one save at a time per airport), then its vendors. Removals and changed rows
    must carry the row's current ``lockVersion`` (409 ``stale`` otherwise); an unchanged row is left alone; rows the
    body does not name are never touched, so a vendor added by someone else meanwhile is kept. One change set.
    Bank details (B118) change only when a row sends ``bank``; that, and removing a vendor that has them, is 403 without
    ``can_edit_bank``."""
    airport = lock_airport(session, airport_id)
    current = {
        vendor.id: vendor
        for vendor in session.scalars(
            select(OnboardingVendor)
            .where(OnboardingVendor.airport_id == airport.id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    }
    if not can_edit_bank and any("bank" in row.model_fields_set for row in body.rows):
        raise forbidden()
    named: set[str] = set()
    for index, removal in enumerate(body.removed):
        if removal.id not in current or removal.id in named:
            raise invalid(f"removed.{index}.id", "not a vendor of this airport")
        named.add(removal.id)
    for index, row in enumerate(body.rows):
        if row.id is not None and (row.id not in current or row.id in named):
            raise invalid(f"rows.{index}.id", "not a vendor of this airport")
        if row.id is not None:
            named.add(row.id)

    user_id = recorder.actor.user_id
    label = _label(airport)
    for removal in body.removed:
        vendor = current.pop(removal.id)
        if vendor.enc_key_id is not None and not can_edit_bank:
            raise forbidden()
        check_and_bump(vendor, removal.lock_version)
        bank = {field: value for field, value in _bank_values(vendor).items() if value is not None}
        recorder.removed(VENDORS, vendor.id, label, _values(vendor) | bank)
        session.delete(vendor)
    for row in body.rows:
        values = {field: getattr(row, field) for field in FIELDS}
        if row.id is None:
            vendor = OnboardingVendor(
                id=new_id(), airport_id=airport.id, created_by=user_id, updated_by=user_id, **values
            )
            _set_bank(vendor, row.bank)
            session.add(vendor)
            current[vendor.id] = vendor
            recorder.added(VENDORS, vendor.id, label, values | _bank_values(vendor))
            continue
        vendor = current[row.id]
        old = _values(vendor)
        if "bank" in row.model_fields_set:
            old |= _bank_values(vendor)
            values |= {field: getattr(row.bank, field, None) for field in BANK_LIMITS}
        if old == values:
            continue
        check_and_bump(vendor, row.lock_version)
        for field, value in values.items():
            recorder.changed(VENDORS, vendor.id, label, field, old[field], value)
        for field in FIELDS:
            setattr(vendor, field, values[field])
        if "bank" in row.model_fields_set:
            _set_bank(vendor, row.bank)
        vendor.updated_by = user_id

    for category in VENDOR_CATEGORIES:
        if sum(vendor.category == category for vendor in current.values()) > MAX_PER_CATEGORY:
            raise invalid("rows", f"at most {MAX_PER_CATEGORY} vendors per category")
    session.flush()
    for vendor in current.values():
        session.refresh(vendor)  # updated_at and the server defaults
    return list_vendors(session, airport.id)
