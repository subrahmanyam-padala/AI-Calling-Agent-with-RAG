from datetime import UTC, datetime, timedelta
from decimal import Decimal
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from backend.app.core.config import get_settings
from backend.app.db.models import Availability, AvailabilityStatus, Property, PropertyUnit
from backend.app.db.session import make_engine

PROPERTIES = (
    {
        "slug": "cedar-court",
        "name": "Cedar Court Residences",
        "city": "Hyderabad",
        "neighborhood": "Kondapur",
        "description": "Mid-rise rental apartments with a courtyard and shuttle access to the business district.",
        "amenities": ["Covered parking", "Fitness studio", "Backup power"],
        "units": (
            ("A-302", 2, 1120, "36500.00", AvailabilityStatus.AVAILABLE, -7),
            ("B-504", 3, 1585, "52000.00", AvailabilityStatus.OCCUPIED, None),
            ("C-107", 1, 720, "26000.00", AvailabilityStatus.AVAILABLE, 30),
        ),
    },
    {
        "slug": "monsoon-heights",
        "name": "Monsoon Heights",
        "city": "Hyderabad",
        "neighborhood": "Nallagandla",
        "description": "Family apartments close to schools and a neighborhood market.",
        "amenities": ["Children's play area", "Walking track", "Parcel lockers"],
        "units": (
            ("D-401", 2, 1260, "40000.00", AvailabilityStatus.RESERVED, None),
            ("D-502", 3, 1710, "58500.00", AvailabilityStatus.AVAILABLE, -14),
        ),
    },
    {
        "slug": "fernway-studios",
        "name": "Fernway Studios",
        "city": "Bengaluru",
        "neighborhood": "Whitefield",
        "description": "Compact, furnished rentals near the Metro, with shared work and laundry facilities.",
        "amenities": ["Coworking lounge", "Laundry room", "Bicycle parking"],
        "units": (
            ("S-204", 0, 490, "28500.00", AvailabilityStatus.AVAILABLE, -4),
            ("S-208", 0, 505, "29500.00", AvailabilityStatus.MAINTENANCE, None),
        ),
    },
)


def seed_catalog(session: Session) -> None:
    now = datetime.now(UTC)
    for entry in PROPERTIES:
        fields = {key: value for key, value in entry.items() if key != "units"}
        session.execute(insert(Property).values(id=uuid4(), **fields).on_conflict_do_nothing(
            index_elements=[Property.slug]
        ))
        property_id = session.execute(select(Property.id).where(Property.slug == entry["slug"])).scalar_one()
        for number, bedrooms, area, rent, status, offset in entry["units"]:
            session.execute(insert(PropertyUnit).values(
                id=uuid4(), property_id=property_id, unit_number=number, bedrooms=bedrooms,
                area_sqft=area, monthly_rent=Decimal(rent), currency="INR",
            ).on_conflict_do_nothing(constraint="uq_property_units_number"))
            unit_id = session.execute(select(PropertyUnit.id).where(
                PropertyUnit.property_id == property_id, PropertyUnit.unit_number == number
            )).scalar_one()
            session.execute(insert(Availability).values(
                unit_id=unit_id, status=status,
                available_from=now + timedelta(days=offset) if offset is not None else None,
            ).on_conflict_do_nothing(index_elements=[Availability.unit_id]))


def main() -> None:
    engine = make_engine(get_settings().database_url.get_secret_value())
    try:
        with Session(engine) as session, session.begin():
            seed_catalog(session)
    finally:
        engine.dispose()
    print("Fictional property catalog seeded.")


if __name__ == "__main__":
    main()
