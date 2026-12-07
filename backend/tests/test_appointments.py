from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from threading import Barrier
from uuid import uuid4

import pytest
from psycopg.errors import ExclusionViolation
from sqlalchemy import func, insert, select, update
from sqlalchemy.exc import IntegrityError

from backend.app.db.models import Appointment, Customer


@pytest.fixture
def units(client):
    property_list = client.get("/api/v1/properties").json()["items"]
    return {
        unit["unit_number"]: unit["id"]
        for property_ in property_list
        for unit in client.get(f"/api/v1/properties/{property_['id']}").json()["units"]
    }


@pytest.fixture
def start():
    return (datetime.now(UTC) + timedelta(days=2)).replace(hour=11, minute=0, second=0, microsecond=0)


def booking(unit_id, start, email="viewer@example.com"):
    return {
        "unit_id": unit_id,
        "customer": {"name": "Demo Viewer", "email": email},
        "starts_at": start.isoformat(),
        "ends_at": (start + timedelta(minutes=30)).isoformat(),
    }


def test_create_and_retrieve_appointment(client, units, start):
    response = client.post("/api/v1/appointments", json=booking(units["A-302"], start))
    assert response.status_code == 201
    created = response.json()
    assert created["status"] == "confirmed"
    assert created["unit_id"] == units["A-302"]
    assert datetime.fromisoformat(created["starts_at"]) == start
    assert "customer" not in created
    assert client.get(response.headers["Location"]).json() == created


def test_overlaps_rollback_and_adjacent_slots_can_book(client, engine, units, start):
    path = "/api/v1/appointments"
    assert client.post(path, json=booking(units["A-302"], start)).status_code == 201

    overlap = start + timedelta(minutes=15)
    response = client.post(path, json=booking(units["A-302"], overlap, "second@example.com"))
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "unit_booking_conflict"
    with engine.connect() as connection:
        assert connection.scalar(select(func.count()).select_from(Customer)) == 1

    response = client.post(path, json=booking(units["D-502"], start, "VIEWER@EXAMPLE.COM"))
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "customer_booking_conflict"
    assert client.post(path, json=booking(units["A-302"], start)).status_code == 409
    adjacent = start + timedelta(minutes=30)
    assert client.post(path, json=booking(units["A-302"], adjacent)).status_code == 201


def test_parallel_booking_allows_one_winner(client, engine, units, start):
    barrier = Barrier(2, timeout=10)

    def submit(email):
        barrier.wait()
        return client.post("/api/v1/appointments", json=booking(units["A-302"], start, email))

    with ThreadPoolExecutor(max_workers=2) as pool:
        responses = list(pool.map(submit, ["first@example.com", "second@example.com"]))
    assert sorted(response.status_code for response in responses) == [201, 409]
    conflict = next(response for response in responses if response.status_code == 409)
    assert conflict.json()["error"]["code"] == "unit_booking_conflict"
    with engine.connect() as connection:
        assert connection.scalar(select(func.count()).select_from(Appointment)) == 1
        assert connection.scalar(select(func.count()).select_from(Customer)) == 1


def test_exclusion_constraint_protects_direct_writes_and_ignores_cancelled(client, engine, units, start):
    path = "/api/v1/appointments"
    assert client.post(path, json=booking(units["A-302"], start)).status_code == 201

    with pytest.raises(IntegrityError) as failure, engine.begin() as connection:
        existing = connection.execute(select(Appointment.__table__)).mappings().one()
        connection.execute(insert(Appointment.__table__).values(
            **{**existing, "id": uuid4()}
        ))
    assert isinstance(failure.value.orig, ExclusionViolation)

    with engine.begin() as connection:
        connection.execute(update(Appointment).values(status="cancelled"))
    assert client.post(path, json=booking(units["A-302"], start)).status_code == 201


@pytest.mark.parametrize("unit_number", ["B-504", "C-107", "D-401", "S-208"])
def test_units_unavailable_at_viewing_time(client, units, start, unit_number):
    response = client.post("/api/v1/appointments", json=booking(units[unit_number], start))
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "unit_unavailable"


def test_missing_unit_and_appointment(client, start):
    response = client.post("/api/v1/appointments", json=booking(str(uuid4()), start))
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "unit_not_found"
    response = client.get(f"/api/v1/appointments/{uuid4()}")
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "appointment_not_found"


@pytest.mark.parametrize("case", ["email", "naive", "short", "past", "uuid", "blank_name"])
def test_invalid_appointment_input(client, start, case):
    payload = booking(str(uuid4()), start)
    if case == "email":
        payload["customer"]["email"] = "not-an-email"
    elif case == "naive":
        payload["starts_at"] = start.replace(tzinfo=None).isoformat()
    elif case == "short":
        payload["ends_at"] = (start + timedelta(minutes=5)).isoformat()
    elif case == "past":
        payload = booking(str(uuid4()), start - timedelta(days=7))
    elif case == "uuid":
        payload["unit_id"] = "invalid"
    elif case == "blank_name":
        payload["customer"]["name"] = "   "

    response = client.post("/api/v1/appointments", json=payload)
    assert response.status_code == 422
    assert response.json()["error"]["issues"]
    assert "viewer@example.com" not in response.text
