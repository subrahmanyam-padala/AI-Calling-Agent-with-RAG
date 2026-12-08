from collections.abc import Iterator
from contextlib import contextmanager
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request, Response
from sqlalchemy import delete, func, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from backend.app.admin.analytics import dashboard_analytics
from backend.app.admin.retention import purge
from backend.app.admin.schemas import AvailabilityInput, Login, PropertyInput, UnitInput
from backend.app.agent.schemas import ConversationDetails
from backend.app.appointments.schemas import AppointmentDetails
from backend.app.core.access import require_admin, sign_in, sign_out
from backend.app.core.errors import ApiError, ErrorResponse
from backend.app.db.models import (
    Appointment, AppointmentStatus, Availability, Conversation, Customer, KnowledgeChunk,
    KnowledgeDocument, Property, PropertyUnit, SupportEscalation,
)
from backend.app.db.session import DatabaseSession
from backend.app.properties.schemas import PropertyDetails, UnitDetails
from backend.app.properties.service import get_property

router = APIRouter(prefix="/admin", tags=["administrator"])
protected = APIRouter(dependencies=[Depends(require_admin)], responses={401: {"model": ErrorResponse}})
Offset = Annotated[int, Query(ge=0, le=1_000_000)]
Limit = Annotated[int, Query(ge=1, le=100)]


@router.post("/login", status_code=204)
def login(body: Login, request: Request, response: Response, db: DatabaseSession) -> None:
    sign_in(request, response, body.password.get_secret_value(), db)


@router.post("/logout", status_code=204)
def logout(request: Request, response: Response, db: DatabaseSession) -> None:
    sign_out(request, response, db)


@protected.get("/session")
def session_info(request: Request) -> dict:
    return {"role": "administrator", "retention_days": request.app.state.settings.conversation_retention_days}


@protected.get("/analytics")
def analytics(db: DatabaseSession, days: Annotated[int, Query(ge=1, le=365)] = 30) -> dict:
    return dashboard_analytics(db, days)


@protected.get("/documents")
def documents(db: DatabaseSession, offset: Offset = 0, limit: Limit = 30) -> list[dict]:
    stmt = (select(KnowledgeDocument.id, KnowledgeDocument.filename, KnowledgeDocument.content_type,
                   KnowledgeDocument.created_at, func.count(KnowledgeChunk.id).label("chunk_count"))
            .outerjoin(KnowledgeChunk).group_by(KnowledgeDocument.id)
            .order_by(KnowledgeDocument.created_at.desc(), KnowledgeDocument.id).offset(offset).limit(limit))
    return [dict(row) for row in db.execute(stmt).mappings()]


@protected.delete("/documents/{document_id}", status_code=204)
def delete_document(document_id: UUID, db: DatabaseSession) -> None:
    _erase(db, KnowledgeDocument, document_id)


@protected.post("/properties", status_code=201)
def create_property(body: PropertyInput, db: DatabaseSession) -> PropertyDetails:
    with _catalog_change(db):
        property_ = Property(**body.model_dump())
        db.add(property_)
        db.flush()
        return PropertyDetails.model_validate(property_)


@protected.put("/properties/{property_id}")
def update_property(property_id: UUID, body: PropertyInput, db: DatabaseSession) -> PropertyDetails:
    with _catalog_change(db):
        property_ = get_property(db, property_id)
        for key, value in body.model_dump().items():
            setattr(property_, key, value)
        db.flush()
        return PropertyDetails.model_validate(property_)


@protected.delete("/properties/{property_id}", status_code=204)
def delete_property(property_id: UUID, db: DatabaseSession) -> None:
    _erase(db, Property, property_id)


@protected.post("/properties/{property_id}/units", status_code=201)
def create_unit(property_id: UUID, body: UnitInput, db: DatabaseSession) -> UnitDetails:
    with _catalog_change(db):
        _require_row(db, Property, property_id)
        unit = PropertyUnit(property_id=property_id, **body.model_dump())
        db.add(unit)
        db.flush()
        return UnitDetails.model_validate(unit)


@protected.put("/units/{unit_id}")
def update_unit(unit_id: UUID, body: UnitInput, db: DatabaseSession) -> UnitDetails:
    with _catalog_change(db):
        unit = _require_row(db, PropertyUnit, unit_id)
        for key, value in body.model_dump().items():
            setattr(unit, key, value)
        db.flush()
        return UnitDetails.model_validate(unit)


@protected.delete("/units/{unit_id}", status_code=204)
def delete_unit(unit_id: UUID, db: DatabaseSession) -> None:
    _erase(db, PropertyUnit, unit_id)


@protected.put("/units/{unit_id}/availability", status_code=204)
def set_availability(unit_id: UUID, body: AvailabilityInput, db: DatabaseSession) -> None:
    with _catalog_change(db):
        _require_row(db, PropertyUnit, unit_id)
        fields = body.model_dump()
        db.execute(insert(Availability).values(unit_id=unit_id, **fields).on_conflict_do_update(
            index_elements=[Availability.unit_id], set_={**fields, "updated_at": func.now()},
        ))


@protected.get("/appointments")
def appointments(db: DatabaseSession, offset: Offset = 0, limit: Limit = 30,
                 status: AppointmentStatus | None = None) -> list[dict]:
    stmt = (select(Appointment.id, Appointment.starts_at, Appointment.ends_at, Appointment.status,
                   Property.name.label("property_name"), PropertyUnit.unit_number,
                   Customer.name.label("customer_name"), Customer.email.label("customer_email"))
            .join(PropertyUnit, Appointment.unit_id == PropertyUnit.id)
            .join(Property, Property.id == PropertyUnit.property_id)
            .join(Customer, Appointment.customer_id == Customer.id))
    if status:
        stmt = stmt.where(Appointment.status == status)
    stmt = stmt.order_by(Appointment.starts_at.desc(), Appointment.id).offset(offset).limit(limit)
    return [dict(row) for row in db.execute(stmt).mappings()]


@protected.post("/appointments/{appointment_id}/cancel")
def cancel_appointment(appointment_id: UUID, db: DatabaseSession) -> AppointmentDetails:
    with db.begin():
        appointment = db.scalar(update(Appointment).where(Appointment.id == appointment_id)
                                .values(status=AppointmentStatus.CANCELLED).returning(Appointment))
        if appointment is None:
            raise ApiError(404, "appointment_not_found", "Appointment not found.")
        return AppointmentDetails.model_validate(appointment)


@protected.get("/conversations")
def conversations(db: DatabaseSession, offset: Offset = 0, limit: Limit = 30) -> list[ConversationDetails]:
    rows = db.scalars(select(Conversation).order_by(Conversation.started_at.desc(), Conversation.id).offset(offset).limit(limit))
    return [ConversationDetails.model_validate(row) for row in rows]


@protected.delete("/conversations/{conversation_id}", status_code=204)
def delete_conversation(conversation_id: UUID, request: Request, db: DatabaseSession) -> None:
    if conversation_id in request.app.state.voice.active:
        raise ApiError(409, "conversation_active", "End the active call before deleting its conversation.")
    _erase(db, Conversation, conversation_id)


@protected.post("/conversations/purge")
def purge_conversations(request: Request, db: DatabaseSession) -> dict:
    return {"deleted": purge(db, request.app.state.settings.conversation_retention_days, tuple(request.app.state.voice.active))}


@protected.post("/escalations/{ticket_id}/resolve", status_code=204)
def resolve_escalation(ticket_id: UUID, db: DatabaseSession) -> None:
    with db.begin():
        ticket = _require_row(db, SupportEscalation, ticket_id)
        ticket.status = "resolved"


@contextmanager
def _catalog_change(db: Session) -> Iterator[None]:
    try:
        with db.begin():
            yield
    except IntegrityError as exc:
        if getattr(exc.orig, "sqlstate", None) in {"23503", "23505"}:
            raise ApiError(409, "record_conflict", "This operation conflicts with an existing record.") from exc
        raise


def _require_row(db: Session, model, row_id: UUID):
    row = db.get(model, row_id)
    if row is None:
        raise ApiError(404, "record_not_found", "The requested record was not found.")
    return row


def _erase(db: Session, model, row_id: UUID) -> None:
    with _catalog_change(db):
        if db.scalar(delete(model).where(model.id == row_id).returning(model.id)) is None:
            raise ApiError(404, "record_not_found", "The requested record was not found.")


router.include_router(protected)
