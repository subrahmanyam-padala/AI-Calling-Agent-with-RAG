from decimal import Decimal
from typing import Annotated

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, SecretStr, StringConstraints, model_validator

from backend.app.db.models import AvailabilityStatus


class AdminInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class Login(AdminInput):
    password: SecretStr = Field(min_length=1, max_length=256)


Label = Annotated[str, StringConstraints(min_length=1, max_length=160, pattern=r"^[^\x00-\x1F\x7F]+$")]


class PropertyInput(AdminInput):
    slug: str = Field(min_length=1, max_length=80, pattern=r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
    name: Label
    city: Label = Field(max_length=100)
    neighborhood: Label = Field(max_length=100)
    description: str = Field(min_length=1, max_length=4000, pattern=r"^[^\x00]+$")
    amenities: list[Label] = Field(default_factory=list, max_length=40)


class UnitInput(AdminInput):
    unit_number: str = Field(min_length=1, max_length=30, pattern=r"^[A-Za-z0-9][A-Za-z0-9 -]*$")
    bedrooms: int = Field(ge=0, le=20)
    area_sqft: int = Field(gt=0, le=100_000)
    monthly_rent: Decimal = Field(gt=0, max_digits=12, decimal_places=2)
    currency: str = Field(pattern=r"^[A-Z]{3}$")


class AvailabilityInput(AdminInput):
    status: AvailabilityStatus
    available_from: AwareDatetime | None = None

    @model_validator(mode="after")
    def check_date(self) -> "AvailabilityInput":
        if (self.status == AvailabilityStatus.AVAILABLE) != (self.available_from is not None):
            raise ValueError("An availability date is required only for available units")
        return self
