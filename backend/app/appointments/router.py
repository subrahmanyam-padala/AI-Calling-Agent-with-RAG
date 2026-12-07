from uuid import UUID

from fastapi import APIRouter, Response, status

from backend.app.appointments import service
from backend.app.appointments.schemas import AppointmentCreate, AppointmentDetails
from backend.app.core.errors import ErrorResponse
from backend.app.db.session import DatabaseSession

router = APIRouter(prefix="/appointments", tags=["appointments"])


@router.post(
    "",
    status_code=status.HTTP_201_CREATED,
    responses={404: {"model": ErrorResponse}, 409: {"model": ErrorResponse}},
)
def schedule_appointment(
    payload: AppointmentCreate, db: DatabaseSession, response: Response
) -> AppointmentDetails:
    appointment = service.schedule_appointment(db, payload)
    response.headers["Location"] = f"/api/v1/appointments/{appointment.id}"
    return appointment


@router.get("/{appointment_id}", responses={404: {"model": ErrorResponse}})
def get_appointment(appointment_id: UUID, db: DatabaseSession) -> AppointmentDetails:
    return service.get_appointment(db, appointment_id)
