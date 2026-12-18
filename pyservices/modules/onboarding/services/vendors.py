"""Third-party vendors of an airport (B107).

SimplyFly's own list of ground handlers, caterers and MROs it uses at an airport. Nothing here reads or writes answer
sets, the questionnaire, the forms, recipients or emails, and nothing there reads this table.
"""

from typing import Any

from sqlalchemy import case, select
from sqlalchemy.orm import Session

from pyservices.core.history import ChangeRecorder
from pyservices.core.ids import new_id
from pyservices.core.locking import check_and_bump
from pyservices.modules.onboarding.models import OnboardingAirport, OnboardingVendor
from pyservices.modules.onboarding.schemas.vendors import MAX_PER_CATEGORY, VENDOR_CATEGORIES, Vendor, VendorsSave
from pyservices.modules.onboarding.services.airports import invalid, lock_airport

VENDORS = "onboarding_vendors"
FIELDS = ("category", "organization_name", "contact_person", "email", "phone")


def vendor_view(vendor: OnboardingVendor) -> Vendor:
    return Vendor(
        id=vendor.id,
        airport_id=vendor.airport_id,
        category=vendor.category,
        organization_name=vendor.organization_name,
        contact_person=vendor.contact_person,
        email=vendor.email,
        phone=vendor.phone,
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


def save_vendors(session: Session, airport_id: str, body: VendorsSave, recorder: ChangeRecorder) -> list[Vendor]:
    """The airport ``FOR UPDATE`` first (one save at a time per airport), then its vendors. Removals and changed rows
    must carry the row's current ``lockVersion`` (409 ``stale`` otherwise); an unchanged row is left alone; rows the
    body does not name are never touched, so a vendor added by someone else meanwhile is kept. One change set."""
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
        check_and_bump(vendor, removal.lock_version)
        recorder.removed(VENDORS, vendor.id, label, _values(vendor))
        session.delete(vendor)
    for row in body.rows:
        values = {field: getattr(row, field) for field in FIELDS}
        if row.id is None:
            vendor = OnboardingVendor(
                id=new_id(), airport_id=airport.id, created_by=user_id, updated_by=user_id, **values
            )
            session.add(vendor)
            current[vendor.id] = vendor
            recorder.added(VENDORS, vendor.id, label, values)
            continue
        vendor = current[row.id]
        if _values(vendor) == values:
            continue
        check_and_bump(vendor, row.lock_version)
        for field, value in values.items():
            recorder.changed(VENDORS, vendor.id, label, field, getattr(vendor, field), value)
            setattr(vendor, field, value)
        vendor.updated_by = user_id

    for category in VENDOR_CATEGORIES:
        if sum(vendor.category == category for vendor in current.values()) > MAX_PER_CATEGORY:
            raise invalid("rows", f"at most {MAX_PER_CATEGORY} vendors per category")
    session.flush()
    for vendor in current.values():
        session.refresh(vendor)  # updated_at and the server defaults
    return list_vendors(session, airport.id)
