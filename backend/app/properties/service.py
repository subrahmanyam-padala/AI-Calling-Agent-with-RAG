from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy import and_, func, or_, select
from sqlalchemy.orm import Session, selectinload

from backend.app.core.errors import ApiError
from backend.app.db.models import Availability, AvailabilityStatus, Property, PropertyUnit
from backend.app.properties.schemas import (
    PropertyAvailability,
    PropertyFilters,
    UnitAvailability,
    UnitDetails,
)


def search_properties(session: Session, filters: PropertyFilters) -> list[Property]:
    stmt = select(Property)
    if filters.city:
        stmt = stmt.where(func.lower(Property.city) == filters.city.lower())
    if filters.q:
        stmt = stmt.where(or_(
            Property.name.icontains(filters.q, autoescape=True),
            Property.city.icontains(filters.q, autoescape=True),
            Property.neighborhood.icontains(filters.q, autoescape=True),
            Property.description.icontains(filters.q, autoescape=True),
        ))

    unit_conditions = []
    if filters.bedrooms is not None:
        unit_conditions.append(PropertyUnit.bedrooms == filters.bedrooms)
    if filters.currency is not None:
        unit_conditions.append(PropertyUnit.currency == filters.currency)
    if filters.max_monthly_rent is not None:
        unit_conditions.append(PropertyUnit.monthly_rent <= filters.max_monthly_rent)
    if filters.available_only:
        unit_conditions.append(PropertyUnit.availability.has(
            (Availability.status == AvailabilityStatus.AVAILABLE)
            & (Availability.available_from <= datetime.now(UTC))
        ))
    if unit_conditions:
        stmt = stmt.where(Property.units.any(and_(*unit_conditions)))

    stmt = stmt.order_by(Property.name, Property.id).offset(filters.offset).limit(filters.limit)
    return list(session.scalars(stmt))


def get_property(session: Session, property_id: UUID) -> Property:
    stmt = select(Property).where(Property.id == property_id).options(selectinload(Property.units))
    property_ = session.scalar(stmt)
    if property_ is None:
        raise ApiError(404, "property_not_found", "Property not found.")
    return property_


def get_availability(session: Session, property_id: UUID) -> PropertyAvailability:
    stmt = (
        select(Property.id, PropertyUnit, Availability)
        .outerjoin(PropertyUnit, PropertyUnit.property_id == Property.id)
        .outerjoin(Availability, Availability.unit_id == PropertyUnit.id)
        .where(Property.id == property_id)
        .order_by(PropertyUnit.unit_number)
    )
    checked_at = datetime.now(UTC)
    rows = session.execute(stmt).all()
    if not rows:
        raise ApiError(404, "property_not_found", "Property not found.")

    units = []
    for _, unit, availability in rows:
        if unit is None:
            continue
        units.append(UnitAvailability(
            **UnitDetails.model_validate(unit).model_dump(),
            status=availability.status if availability else None,
            available_now=is_available_at(availability, checked_at),
            available_from=availability.available_from if availability else None,
            updated_at=availability.updated_at if availability else None,
        ))
    return PropertyAvailability(property_id=property_id, checked_at=checked_at, units=units)


def is_available_at(availability: Availability | None, when: datetime) -> bool:
    return (
        availability is not None
        and availability.status == AvailabilityStatus.AVAILABLE
        and availability.available_from is not None
        and availability.available_from <= when
    )
