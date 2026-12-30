"""Exercise every operation in the published application OpenAPI contract."""

import json
from datetime import UTC, datetime, timedelta
from uuid import uuid4

from backend.tests.test_knowledge import make_pdf


def test_every_http_operation_and_negative_contract(client):
    published = client.get("/openapi.json").json()["paths"]
    expected = {(method.upper(), path) for path, operations in published.items() for method in operations}
    observed = {}
    prefix = "/api/v1"
    admin = prefix + "/admin"
    anonymous = {"X-Admin-Request": "1"}
    identifiers = {}
    password = client.app.state.settings.admin_password.get_secret_value()

    def call(method, template, status, *, invalid=None, **kwargs):
        path = template.format(**identifiers)
        response = client.request(method, path, **kwargs)
        assert response.status_code == status, (method, template, response.status_code)
        assert response.headers["X-Request-ID"]
        if path.startswith(prefix):
            assert response.headers["Cache-Control"] == "no-store"
        checks = [status]
        if invalid is not None:
            bad = client.request(method, path, **invalid)
            assert bad.status_code == 422, (method, template, bad.status_code)
            assert bad.json()["error"]["request_id"] == bad.headers["X-Request-ID"]
            checks.append(bad.status_code)
        observed[method, template] = checks
        return response.json() if response.content else None

    call("GET", "/health/live", 200)
    call("GET", "/health/ready", 200)
    call("GET", prefix + "/voice/config", 200)
    listings = call("GET", prefix + "/properties", 200, invalid={"params": {"limit": -1}})
    identifiers["property_id"] = listings["items"][0]["id"]
    details = call("GET", prefix + "/properties/{property_id}", 200)
    call("GET", prefix + "/properties/{property_id}/availability", 200)
    unit = next(item for item in details["units"] if item["unit_number"] == "A-302")
    starts = datetime.now(UTC) + timedelta(days=4)
    appointment = {"unit_id": unit["id"], "starts_at": starts.isoformat(),
                   "ends_at": (starts + timedelta(minutes=30)).isoformat(),
                   "customer": {"name": "Synthetic Viewer", "email": "viewer@example.com"}}
    booked = call("POST", prefix + "/appointments", 201, json=appointment, invalid={"json": {}})
    identifiers["appointment_id"] = booked["id"]
    call("GET", prefix + "/appointments/{appointment_id}", 200)
    call("GET", admin + "/appointments", 200, invalid={"params": {"status": "bogus"}})
    cancelled = call("POST", admin + "/appointments/{appointment_id}/cancel", 200)
    assert cancelled["status"] == "cancelled"
    call("GET", admin + "/session", 200)
    call("GET", admin + "/analytics", 200, invalid={"params": {"days": 0}})
    call("POST", admin + "/login", 204, json={"password": password}, invalid={"json": {}})
    pdf = make_pdf("Property brochure.", "The bicycle storage room is open from 7 a.m. to 9 p.m. daily.")
    upload = call("POST", prefix + "/knowledge/documents", 201, files={"file": ("audit.pdf", pdf)}, invalid={})
    identifiers["document_id"] = upload["document_id"]
    call("GET", admin + "/documents", 200, invalid={"params": {"offset": -1}})
    question = {"question": "What are the opening hours of the bicycle storage room?"}
    call("POST", prefix + "/knowledge/retrieve", 200, json=question, invalid={"json": {**question, "top_k": 0}})
    answer = call("POST", prefix + "/knowledge/answer", 200, json=question, invalid={"json": {"question": ""}})
    assert answer["citations"][0]["page"] == 2
    call("DELETE", admin + "/documents/{document_id}", 204)
    assert client.post(prefix + "/knowledge/answer", json=question).json()["status"] == "insufficient_evidence"
    property_data = {"slug": "audit-house", "name": "Audit House", "city": "Hyderabad",
                     "neighborhood": "Kondapur", "description": "Synthetic home"}
    created = call("POST", admin + "/properties", 201, json=property_data, invalid={"json": {}})
    identifiers["property_id"] = created["id"]
    call("PUT", admin + "/properties/{property_id}", 200, json={**property_data, "name": "Updated House"},
         invalid={"json": {**property_data, "slug": "bad slug"}})
    unit_data = {"unit_number": "Y-101", "bedrooms": 1, "area_sqft": 700, "monthly_rent": "20000", "currency": "INR"}
    created = call("POST", admin + "/properties/{property_id}/units", 201, json=unit_data, invalid={"json": {}})
    identifiers["unit_id"] = created["id"]
    call("PUT", admin + "/units/{unit_id}", 200, json={**unit_data, "monthly_rent": "21000"},
         invalid={"json": {**unit_data, "monthly_rent": -1}})
    call("PUT", admin + "/units/{unit_id}/availability", 204, json={"status": "occupied"},
         invalid={"json": {"status": "available"}})
    call("DELETE", admin + "/units/{unit_id}", 204)
    call("DELETE", admin + "/properties/{property_id}", 204)
    conversation = call("POST", prefix + "/conversations", 201)
    identifiers["conversation_id"] = conversation["id"]
    base = prefix + "/conversations/{conversation_id}"
    result = call("POST", base + "/turns", 200, json={"request_id": str(uuid4()), "message": "Human support"},
                  invalid={"json": {"message": ""}})
    identifiers["ticket_id"] = result["support"]["id"]
    call("POST", admin + "/escalations/{ticket_id}/resolve", 204)
    assert call("GET", base, 200)["support"]["status"] == "resolved"
    call("GET", base + "/messages", 200, invalid={"params": {"limit": 0}})
    call("GET", base + "/actions", 200, invalid={"params": {"offset": -1}})
    call("POST", base + "/end", 200)
    call("GET", admin + "/conversations", 200, invalid={"params": {"limit": 101}})
    call("POST", admin + "/conversations/purge", 200)
    call("DELETE", admin + "/conversations/{conversation_id}", 204)
    call("POST", admin + "/logout", 204)
    assert expected == set(observed)
    public = {prefix + "/voice/config", admin + "/login", admin + "/logout"}
    protected = [(method, path) for method, path in expected
                 if path.startswith(prefix) and not path.startswith(prefix + "/properties") and path not in public]
    for method, path in protected:
        response = client.request(method, path.format(**identifiers), headers=anonymous)
        assert response.status_code == 401 and response.json()["error"]["code"] == "admin_required", (method, path)
    print(json.dumps({"operations": len(observed), "invalid_payloads": sum(len(v) - 1 for v in observed.values()),
                      "unauthorized": len(protected), "routes": {f"{m} {p}": v for (m, p), v in observed.items()}}))
