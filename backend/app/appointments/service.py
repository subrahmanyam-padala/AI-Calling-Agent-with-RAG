from uuid import UUID, uuid4

from psycopg.errors import DeadlockDetected, ExclusionViolation
from sqlalchemy import select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import IntegrityError, OperationalError
from sqlalchemy.orm import Session

from backend.app.appointments.schemas import AppointmentCreate, AppointmentDetails
from backend.app.core.errors import ApiError
from backend.app.db.models import Appointment, AppointmentStatus, Availability, Customer, PropertyUnit
from backend.app.properties.service import is_available_at


def schedule_appointment(
    session: Session, request: AppointmentCreate, *, conversation_id: UUID | None = None
) -> AppointmentDetails:
    # Simultaneous GiST inserts can deadlock. PostgreSQL aborts one transaction, which can retry safely.
    retry = True
    while True:
        try:
            transaction = session.begin_nested() if session.in_transaction() else session.begin()
            with transaction:
                return _create_appointment(session, request, conversation_id)
        except IntegrityError as exc:
            if isinstance(exc.orig, ExclusionViolation):
                constraint = exc.orig.diag.constraint_name
                if constraint == "ex_appointments_unit_overlap":
                    raise ApiError(409, "unit_booking_conflict", "The unit already has a viewing in this slot.") from exc
                if constraint == "ex_appointments_customer_overlap":
                    raise ApiError(409, "customer_booking_conflict", "The customer already has a viewing in this slot.") from exc
            raise
        except OperationalError as exc:
            if not retry or not isinstance(exc.orig, DeadlockDetected):
                raise
            retry = False


def _create_appointment(
    session: Session, request: AppointmentCreate, conversation_id: UUID | None
) -> AppointmentDetails:
    unit = session.scalar(
        select(PropertyUnit).where(PropertyUnit.id == request.unit_id).with_for_update(read=True)
    )
    if unit is None:
        raise ApiError(404, "unit_not_found", "Property unit not found.")

    availability = session.scalar(
        select(Availability).where(Availability.unit_id == unit.id).with_for_update(read=True)
    )
    if not is_available_at(availability, request.starts_at):
        raise ApiError(409, "unit_unavailable", "The unit is unavailable at the requested start time.")

    email = request.customer.email.lower()
    create_customer = (
        insert(Customer)
        .values(id=uuid4(), name=request.customer.name, email=email)
        .on_conflict_do_nothing(constraint="uq_customers_email")
        .returning(Customer.id)
    )
    customer_id = session.scalar(create_customer)
    if customer_id is None:
        customer_id = session.execute(select(Customer.id).where(Customer.email == email)).scalar_one()

    appointment = Appointment(
        unit_id=unit.id, customer_id=customer_id, conversation_id=conversation_id,
        starts_at=request.starts_at, ends_at=request.ends_at,
    )
    session.add(appointment)
    session.flush()
    return AppointmentDetails.model_validate(appointment)


def get_appointment(
    session: Session, appointment_id: UUID, *, conversation_id: UUID | None = None
) -> AppointmentDetails:
    stmt = select(Appointment).where(Appointment.id == appointment_id)
    if conversation_id is not None:
        stmt = stmt.where(Appointment.conversation_id == conversation_id)
    appointment = session.scalar(stmt)
    if appointment is None:
        raise ApiError(404, "appointment_not_found", "Appointment not found.")
    return AppointmentDetails.model_validate(appointment)


def cancel_appointment(
    session: Session, appointment_id: UUID, *, conversation_id: UUID | None = None
) -> AppointmentDetails:
    stmt = update(Appointment).where(Appointment.id == appointment_id)
    if conversation_id is not None:
        stmt = stmt.where(Appointment.conversation_id == conversation_id)
    transaction = session.begin_nested() if session.in_transaction() else session.begin()
    with transaction:
        appointment = session.scalar(stmt.values(status=AppointmentStatus.CANCELLED).returning(Appointment))
        if appointment is None:
            raise ApiError(404, "appointment_not_found", "Appointment not found.")
        return AppointmentDetails.model_validate(appointment)
