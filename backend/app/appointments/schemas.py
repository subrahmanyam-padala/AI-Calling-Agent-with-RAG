from datetime import UTC, datetime, timedelta
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, ConfigDict, EmailStr, Field, model_validator

from backend.app.db.models import AppointmentStatus


class CustomerInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    name: str = Field(min_length=1, max_length=120, pattern=r"^[^\x00-\x1F\x7F]+$")
    email: EmailStr = Field(max_length=254)


class AppointmentCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    unit_id: UUID
    customer: CustomerInput
    starts_at: AwareDatetime
    ends_at: AwareDatetime

    @model_validator(mode="after")
    def validate_times(self) -> "AppointmentCreate":
        self.starts_at = self.starts_at.astimezone(UTC)
        self.ends_at = self.ends_at.astimezone(UTC)
        if self.starts_at <= datetime.now(UTC):
            raise ValueError("starts_at must be in the future")
        if not timedelta(minutes=15) <= self.ends_at - self.starts_at <= timedelta(hours=2):
            raise ValueError("Viewing duration must be between 15 and 120 minutes")
        return self


class AppointmentDetails(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    unit_id: UUID
    starts_at: datetime
    ends_at: datetime
    status: AppointmentStatus
    created_at: datetime
