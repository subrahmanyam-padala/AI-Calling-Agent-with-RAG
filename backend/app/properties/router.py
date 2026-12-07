from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Query

from backend.app.core.errors import ErrorResponse
from backend.app.db.session import DatabaseSession
from backend.app.properties import service
from backend.app.properties.schemas import (
    PropertyAvailability,
    PropertyDetails,
    PropertyFilters,
    PropertyPage,
    PropertySummary,
)

router = APIRouter(prefix="/properties", tags=["properties"])


@router.get("")
def search_properties(filters: Annotated[PropertyFilters, Query()], db: DatabaseSession) -> PropertyPage:
    return PropertyPage(
        items=[PropertySummary.model_validate(item) for item in service.search_properties(db, filters)],
        limit=filters.limit,
        offset=filters.offset,
    )


@router.get("/{property_id}", responses={404: {"model": ErrorResponse}})
def property_details(property_id: UUID, db: DatabaseSession) -> PropertyDetails:
    return PropertyDetails.model_validate(service.get_property(db, property_id))


@router.get("/{property_id}/availability", responses={404: {"model": ErrorResponse}})
def property_availability(property_id: UUID, db: DatabaseSession) -> PropertyAvailability:
    return service.get_availability(db, property_id)
