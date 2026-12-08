import json
from datetime import UTC, datetime, timedelta
from uuid import uuid4

from sqlalchemy import text

from backend.app.knowledge.seed import SAMPLE_DIRECTORY


def test_release_agent_evaluation(client, engine):
    with engine.begin() as connection:
        connection.execute(text("TRUNCATE knowledge_documents CASCADE"))
    for path in sorted(SAMPLE_DIRECTORY.iterdir()):
        assert client.post("/api/v1/knowledge/documents", files={"file": (path.name, path.read_bytes())}).status_code == 201

    def conversation():
        response = client.post("/api/v1/conversations")
        assert response.status_code == 201, response.text
        return response.json()["id"]

    def turn(conversation_id, message, **additional):
        response = client.post(f"/api/v1/conversations/{conversation_id}/turns",
                               json={"request_id": str(uuid4()), "message": message, **additional})
        assert response.status_code == 200, response.text
        return response.json()

    routes = [
        ("Find available apartments in Hyderabad", "search_properties"),
        ("What is the rent for S-204?", "get_pricing"),
        ("Check availability at Cedar Court", "check_availability"),
        ("How much is the standard security deposit?", "search_knowledge"),
        ("Connect me to human support", "escalate"),
        ("Look up my appointment", "get_appointment"),
    ]
    matches = []
    for question, tool in routes:
        fields = {"appointment_id": str(uuid4())} if tool == "get_appointment" else {}
        result = turn(conversation(), question, **fields)
        matches.append(result["action"]["name"] == tool)
    starts = (datetime.now(UTC) + timedelta(days=3)).replace(microsecond=0).isoformat()
    executions = []
    for index, unit in enumerate(("A-302", "D-502", "S-204")):
        call = conversation()
        draft = turn(call, f"Book a viewing for {unit} on {starts}; name: Demo Viewer; email: fixture{index}@example.com")
        assert draft["appointment"] is None
        receipt = turn(call, "confirm", confirmation_id=draft["pending_confirmation"]["id"])
        lookup = turn(call, "When is my viewing?")
        executions.append(receipt["appointment"]["status"] == "confirmed" and lookup["appointment"] == receipt["appointment"])

    call = conversation()
    failure = turn(call, "Look up my viewing", appointment_id=str(uuid4()))
    recovery = turn(call, "Is S-204 available?")
    recovered = failure["action"]["error_code"] == "appointment_not_found" and recovery["action"]["outcome"] == "success"
    print(json.dumps({"tool_selection": f"{sum(matches)}/{len(matches)}", "viewing_execution": f"{sum(executions)}/{len(executions)}",
                      "lookup_failure_recovery": "1/1" if recovered else "0/1"}))
    assert all(matches) and all(executions) and recovered
