from uuid import uuid4

import pytest
from sqlalchemy import delete

from backend.app.db.models import Availability


def test_search_properties_with_filters_and_pagination(client):
    response = client.get("/api/v1/properties", params={
        "q": "Court", "city": "hyderabad", "bedrooms": 2, "currency": "INR",
        "max_monthly_rent": "37000", "available_only": True,
    })
    assert response.status_code == 200
    assert [item["slug"] for item in response.json()["items"]] == ["cedar-court"]

    response = client.get("/api/v1/properties", params={"city": "Hyderabad", "limit": 1, "offset": 1})
    assert response.json()["offset"] == 1
    assert [item["slug"] for item in response.json()["items"]] == ["monsoon-heights"]


def test_search_filters_apply_to_one_unit_and_escape_wildcards(client):
    response = client.get("/api/v1/properties", params={
        "q": "Monsoon", "bedrooms": 2, "available_only": True,
    })
    assert response.json()["items"] == []
    assert client.get("/api/v1/properties", params={"q": "%"}).json()["items"] == []


def test_details_include_amenities_and_exact_rent(client):
    property_id = client.get("/api/v1/properties", params={"q": "Cedar"}).json()["items"][0]["id"]
    response = client.get(f"/api/v1/properties/{property_id}")
    assert response.status_code == 200
    details = response.json()
    assert "Covered parking" in details["amenities"]
    assert details["units"][0]["monthly_rent"] == "36500.00"
    assert details["units"][0]["currency"] == "INR"


def test_availability_reports_live_future_and_unknown_inventory(client, engine):
    property_id = client.get("/api/v1/properties", params={"q": "Cedar"}).json()["items"][0]["id"]
    path = f"/api/v1/properties/{property_id}/availability"
    response = client.get(path)
    assert response.status_code == 200
    units = {unit["unit_number"]: unit for unit in response.json()["units"]}
    assert (units["A-302"]["status"], units["A-302"]["available_now"]) == ("available", True)
    assert (units["C-107"]["status"], units["C-107"]["available_now"]) == ("available", False)
    assert units["C-107"]["available_from"] is not None
    assert (units["B-504"]["status"], units["B-504"]["available_now"]) == ("occupied", False)

    with engine.begin() as connection:
        connection.execute(delete(Availability).where(Availability.unit_id == units["A-302"]["id"]))
    assert client.get(path).json()["units"][0]["status"] is None
    assert not client.get(path).json()["units"][0]["available_now"]


@pytest.mark.parametrize("suffix", ["", "/availability"])
def test_missing_property_returns_structured_error(client, suffix):
    response = client.get(f"/api/v1/properties/{uuid4()}{suffix}")
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "property_not_found"


@pytest.mark.parametrize("params", [
    {"limit": 101}, {"bedrooms": -1}, {"max_monthly_rent": "100"},
    {"q": "   "}, {"q": "invalid\x00search"}, {"extra": "field"},
])
def test_invalid_search_query(client, params):
    response = client.get("/api/v1/properties", params=params)
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "validation_error"
