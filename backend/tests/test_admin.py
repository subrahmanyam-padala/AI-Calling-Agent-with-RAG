from datetime import UTC, datetime, timedelta
from secrets import token_urlsafe
from uuid import UUID, uuid4

from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy import select, update

from backend.app.core.access import COOKIE_NAME
from backend.app.db.models import AdminSession, Appointment, Conversation, Message
from backend.app.main import create_app
from backend.tests.test_voice import PATH, next_event, say, start

ADMIN = "/api/v1/admin"
CONVERSATIONS = "/api/v1/conversations"


def test_authentication_cookie_and_mutation_protection(client):
    assert client.get(f"{ADMIN}/session").json()["role"] == "administrator"
    removed = client.headers.pop("X-Admin-Request")
    assert client.post(CONVERSATIONS).status_code == 403
    client.headers["X-Admin-Request"] = removed
    assert client.post(f"{ADMIN}/logout").status_code == 204
    assert client.get(f"{ADMIN}/session").status_code == 401
    assert client.post(CONVERSATIONS).status_code == 401
    assert client.post("/api/v1/knowledge/answer", json={"question": "What is the deposit?"}).status_code == 401
    assert client.get(f"/api/v1/appointments/{uuid4()}").status_code == 401
    assert client.get("/api/v1/properties").status_code == 200


def test_expired_login_and_rate_limited_password_attempts(client, engine):
    with engine.begin() as connection:
        connection.execute(update(AdminSession).values(expires_at=datetime.now(UTC) - timedelta(seconds=1)))
    assert client.get(f"{ADMIN}/session").status_code == 401
    for _ in range(7):
        assert client.post(f"{ADMIN}/login", json={"password": "incorrect"}).status_code == 401
    throttled = client.post(f"{ADMIN}/login", json={"password": "incorrect"})
    assert throttled.status_code == 429
    assert int(throttled.headers["Retry-After"]) > 0


def test_https_admin_cookie_and_password_rotation(client, admin_password):
    settings = client.app.state.settings.model_copy(update={"admin_cookie_secure": True})
    with TestClient(create_app(settings), base_url="https://testserver") as secure:
        logged_in = secure.post(f"{ADMIN}/login", headers={"X-Admin-Request": "1"},
                                json={"password": admin_password.get_secret_value()})
        assert logged_in.status_code == 204
        cookie = logged_in.headers["Set-Cookie"].lower()
        assert "httponly" in cookie and "secure" in cookie and "samesite=strict" in cookie
        assert secure.get(f"{ADMIN}/session").headers["Cache-Control"] == "no-store"
        secure.app.state.settings = settings.model_copy(update={"admin_password": SecretStr(token_urlsafe(32))})
        assert secure.get(f"{ADMIN}/session").status_code == 401


def test_catalog_management_updates_public_availability(client):
    property_data = {"slug": "harbor-demo", "name": "Harbor Demo", "city": "Hyderabad", "neighborhood": "Kondapur",
                     "description": "Fictional management fixture", "amenities": ["Parking"]}
    created = client.post(f"{ADMIN}/properties", json=property_data)
    assert created.status_code == 201, created.text
    property_id = created.json()["id"]
    duplicate = client.post(f"{ADMIN}/properties", json=property_data)
    assert duplicate.status_code == 409
    unit_data = {"unit_number": "H-101", "bedrooms": 2, "area_sqft": 940, "monthly_rent": "32000", "currency": "INR"}
    unit = client.post(f"{ADMIN}/properties/{property_id}/units", json=unit_data).json()
    invalid = client.put(f"{ADMIN}/units/{unit['id']}/availability", json={"status": "available"})
    assert invalid.status_code == 422
    past = (datetime.now(UTC) - timedelta(days=1)).isoformat()
    update_status = client.put(f"{ADMIN}/units/{unit['id']}/availability", json={"status": "available", "available_from": past})
    assert update_status.status_code == 204
    assert client.get(f"/api/v1/properties/{property_id}/availability").json()["units"][0]["available_now"] is True
    assert client.delete(f"{ADMIN}/properties/{property_id}").status_code == 204


def test_retention_cascades_conversation_data_and_preserves_booking(client, engine):
    conversation_id = client.post(CONVERSATIONS).json()["id"]
    path = f"{CONVERSATIONS}/{conversation_id}/turns"
    starts = (datetime.now(UTC) + timedelta(days=2)).isoformat()
    proposal = client.post(path, json={"request_id": str(uuid4()),
        "message": f"Book a viewing for A-302 on {starts}; name: Demo Viewer; email: viewer@example.com",
    }).json()["pending_confirmation"]
    result = client.post(path, json={"request_id": str(uuid4()), "message": "confirm", "confirmation_id": proposal["id"]}).json()
    appointment_id = result["appointment"]["id"]
    with engine.begin() as connection:
        now = datetime.now(UTC)
        connection.execute(update(Conversation).where(Conversation.id == UUID(conversation_id))
                           .values(started_at=now - timedelta(days=60), ended_at=now - timedelta(days=45)))
    assert client.post(f"{ADMIN}/conversations/purge").json()["deleted"] == 1
    assert client.get(f"{CONVERSATIONS}/{conversation_id}/messages").status_code == 404
    with engine.connect() as connection:
        assert connection.scalar(select(Appointment.conversation_id).where(Appointment.id == UUID(appointment_id))) is None
        assert not connection.scalars(select(Message).where(Message.conversation_id == UUID(conversation_id))).all()
    assert client.post(f"{ADMIN}/appointments/{appointment_id}/cancel").json()["status"] == "cancelled"
    assert client.get(f"{ADMIN}/appointments", params={"status": "cancelled"}).json()[0]["id"] == appointment_id


def test_voice_telemetry_and_transcript_are_available_to_admin_only(client):
    cookie = client.cookies.get(COOKIE_NAME)
    client.cookies.clear()
    with client.websocket_connect(PATH) as socket:
        call = start(socket)
        say(socket)
        next_event(socket, "latency")
        socket.send_json({"type": "end"})
        assert "pricing check" in next_event(socket, "ended")["summary"]
    conversation_id = call["conversation_id"]
    assert client.get(f"{CONVERSATIONS}/{conversation_id}/messages").status_code == 401
    client.cookies.set(COOKIE_NAME, cookie, path="/api/v1")
    metrics = client.get(f"{ADMIN}/analytics").json()
    assert metrics["voice_latency"]["total"]["count"] == 1
    assert metrics["voice_latency"]["total"]["p95_ms"] >= 0
    assert {"tool": "get_pricing", "outcome": "success", "count": 1} in metrics["tool_outcomes"]
    assert len(client.get(f"{CONVERSATIONS}/{conversation_id}/messages").json()) == 2
    assert client.delete(f"{ADMIN}/conversations/{conversation_id}").status_code == 204
    assert client.get(f"{ADMIN}/analytics").json()["voice_latency"]["total"]["count"] == 0
