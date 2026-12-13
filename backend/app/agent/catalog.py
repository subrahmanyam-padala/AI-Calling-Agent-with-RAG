import re
from dataclasses import dataclass
from uuid import UUID

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from backend.app.agent.routing import normalize_words, unit_label
from backend.app.agent.schemas import ConversationMemory, TurnRequest
from backend.app.core.errors import ApiError
from backend.app.db.models import Property, PropertyUnit
from backend.app.properties.schemas import PropertyFilters


@dataclass(frozen=True)
class CatalogTarget:
    property: Property | None
    unit: PropertyUnit | None


def named_properties(db: Session, message: str) -> list[Property]:
    words = f" {normalize_words(message)} "
    return list(db.scalars(select(Property).where(or_(
        func.strpos(words, func.concat(" ", func.regexp_replace(func.lower(Property.name), "[^[:alnum:]]+", " ", "g"), " ")) > 0,
        func.strpos(words, func.concat(" ", func.replace(func.lower(Property.slug), "-", " "), " ")) > 0,
    )).order_by(Property.name, Property.id).limit(3)))


def resolve_target(db: Session, request: TurnRequest, memory: ConversationMemory) -> CatalogTarget:
    if request.property_id:
        property_ = db.get(Property, request.property_id)
        if property_ is None:
            raise ApiError(404, "property_not_found", "I could not find that property.")
    else:
        matches = named_properties(db, request.message)
        if len(matches) > 1:
            raise ApiError(422, "ambiguous_property", "Please choose one property for this request.")
        property_ = matches[0] if matches else None

    unit_id = request.unit_id or (request.booking.unit_id if request.booking else None)
    label = None if unit_id else unit_label(request.message)
    if unit_id or label:
        match = PropertyUnit.id == unit_id if unit_id else func.lower(PropertyUnit.unit_number) == label.lower()
        stmt = select(PropertyUnit).where(match)
        if property_:
            stmt = stmt.where(PropertyUnit.property_id == property_.id)
        units = list(db.scalars(stmt.limit(2)))
        if not units:
            raise ApiError(404, "unit_not_found", "I could not find that unit for this request.")
        if len(units) > 1:
            raise ApiError(422, "ambiguous_unit", "More than one property has that unit number. Please name the property.")
        unit = units[0]
        return CatalogTarget(property_ or db.get(Property, unit.property_id), unit)

    if property_:
        return CatalogTarget(property_, None)
    # Only use a remembered target when the customer is asking a follow-up, without a new named location.
    new_target = re.search(r"\b(?:at|in|for|about)\s+(?!(?:it|this|that|there|me|the same)\b)\w", request.message, re.I)
    if memory.property_id and not new_target:
        return CatalogTarget(db.get(Property, memory.property_id), db.get(PropertyUnit, memory.unit_id) if memory.unit_id else None)
    return CatalogTarget(None, None)


def search_filters(db: Session, request: TurnRequest) -> PropertyFilters:
    words = f" {normalize_words(request.message)} "
    city_names = db.scalars(select(Property.city).distinct())
    cities = [city for city in city_names if f" {normalize_words(city)} " in words]
    if len(cities) > 1:
        raise ApiError(422, "ambiguous_city", "Please choose one city for this search.")
    unknown_city = re.search(
        r"\b(?:property|properties|apartments?|listings?|rentals?|homes?)\s+in\s+([a-z ]+?)[?.!]*$", request.message, re.I,
    )
    city = cities[0] if cities else (unknown_city[1].strip() if unknown_city else None)
    bedroom = re.search(r"\b(\d{1,2})\s*[- ]?\s*(?:bhk|bedrooms?|beds?)\b", request.message, re.I)
    budget = re.search(r"\b(?:under|below|up to)\s+(?:([A-Z]{3})\s+)?([\d,]+)(?:\s+([A-Z]{3})\b)?", request.message)
    currency = (budget[1] or budget[3]) if budget else None
    if budget and not currency:
        raise ApiError(422, "missing_currency", "Please include a currency code with the rent limit, such as INR.")
    target = resolve_target(db, request, ConversationMemory())
    return PropertyFilters(
        q=target.property.name if target.property else None,
        city=city, bedrooms=int(bedroom[1]) if bedroom else None,
        max_monthly_rent=budget[2].replace(",", "") if budget else None, currency=currency,
        available_only=" available " in words, limit=8,
    )


def remember(memory: ConversationMemory, target: CatalogTarget) -> None:
    if target.property is not None:
        memory.property_id = target.property.id
        memory.property_name = target.property.name
        memory.unit_id = target.unit.id if target.unit else None
