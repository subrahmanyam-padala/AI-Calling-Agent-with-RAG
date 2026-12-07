from datetime import datetime
from decimal import Decimal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator

from backend.app.db.models import AvailabilityStatus


class PropertyFilters(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    q: str | None = Field(default=None, min_length=1, max_length=100, pattern=r"^[^\x00-\x1F\x7F]+$")
    city: str | None = Field(default=None, min_length=1, max_length=100, pattern=r"^[^\x00-\x1F\x7F]+$")
    bedrooms: int | None = Field(default=None, ge=0, le=20)
    max_monthly_rent: Decimal | None = Field(default=None, gt=0, max_digits=12, decimal_places=2)
    currency: str | None = Field(default=None, pattern=r"^[A-Z]{3}$")
    available_only: bool = False
    limit: int = Field(default=20, ge=1, le=100)
    offset: int = Field(default=0, ge=0, le=1_000_000)

    @model_validator(mode="after")
    def require_currency_for_budget(self) -> "PropertyFilters":
        if self.max_monthly_rent is not None and self.currency is None:
            raise ValueError("currency is required with max_monthly_rent")
        return self


class PropertySummary(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    slug: str
    name: str
    city: str
    neighborhood: str


class PropertyPage(BaseModel):
    items: list[PropertySummary]
    limit: int
    offset: int


class UnitDetails(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    unit_number: str
    bedrooms: int
    area_sqft: int
    monthly_rent: Decimal
    currency: str


class PropertyDetails(PropertySummary):
    description: str
    amenities: list[str]
    units: list[UnitDetails]


class UnitAvailability(UnitDetails):
    status: AvailabilityStatus | None
    available_now: bool
    available_from: datetime | None
    updated_at: datetime | None


class PropertyAvailability(BaseModel):
    property_id: UUID
    checked_at: datetime
    units: list[UnitAvailability]
