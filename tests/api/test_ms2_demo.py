"""The MS2 demo, end to end (PRD API §27): add an airport with recipients, pause it, read the timeline."""

from collections.abc import Callable

from fastapi.testclient import TestClient

from .conftest import bearer

BASE = "/api/v1/onboarding"


def test_add_an_airport_with_recipients_pause_it_and_read_the_timeline(
    client: TestClient, boss: str, log_lines: Callable[[], list[str]]
) -> None:
    headers = bearer(boss)
    created = client.post(
        f"{BASE}/airports",
        json={
            "icaoCode": "VODM",
            "iataCode": "DMO",
            "name": "Demo Airport",
            "operatorName": "Airports Authority of India",
            "operatorType": "aai",
            "state": "Demo State",
            "city": "Demo City",
            "emailContactable": True,
            "recipients": [
                {"designation": "apd", "email": "apd.demo@example.org", "name": "Demo Director"},
                {"designation": "terminal_manager", "email": "tm.demo@example.org"},
            ],
        },
        headers=headers,
    )
    assert created.status_code == 201, created.text
    airport = created.json()
    assert airport["mailing"]["state"] == "scheduled"
    assert airport["recipients"] == {"to": 1, "cc": 1, "bounced": 0}

    recipients = client.get(f"{BASE}/airports/{airport['id']}/recipients", headers=headers).json()["items"]
    assert [item["mailRole"] for item in recipients] == ["to", "cc"]

    mailing = client.get(f"{BASE}/airports/{airport['id']}/mailing", headers=headers).json()
    paused = client.post(
        f"{BASE}/airports/{airport['id']}/mailing/pause",
        json={"until": None, "reason": "Waiting for the new director", "lockVersion": mailing["lockVersion"]},
        headers=headers,
    )
    assert paused.status_code == 200, paused.text
    assert (paused.json()["state"], paused.json()["pauseCode"]) == ("paused", "admin")

    listed = client.get(f"{BASE}/airports", params={"mailingState": "paused"}, headers=headers).json()
    assert [item["icaoCode"] for item in listed["items"]] == ["VODM"]

    timeline = client.get(f"{BASE}/airports/{airport['id']}/timeline", headers=headers)
    assert timeline.status_code == 200, timeline.text
    pause_entry, create_entry = timeline.json()["items"]
    assert (pause_entry["source"], pause_entry["reason"]) == ("admin_edit", "Waiting for the new director")
    assert pause_entry["summary"][0] == "VODM: mailing: pause_code — → admin"
    assert create_entry["actor"]["userId"] == boss
    assert create_entry["timeline"] == {"type": "airport", "id": airport["id"], "label": "VODM"}
    assert create_entry["fieldChangeCount"] > 10
    detail = client.get(f"{BASE}/change-sets/{create_entry['id']}", headers=headers).json()
    emails = sorted(c["newValue"] for c in detail["fieldChanges"] if c["field"] == "email")
    assert emails == ["a•••@example.org", "t•••@example.org"]  # masked (§4.8)
    # The access log names route templates only; no address, name or token in any log line.
    lines = "\n".join(log_lines())
    assert "/api/v1/onboarding/airports/{airport_id}/timeline" in lines
    for secret in ("apd.demo@example.org", "Demo Director", headers["Authorization"].split()[1]):
        assert secret not in lines
    assert timeline.headers["Cache-Control"] == "no-store" and timeline.headers["X-Request-ID"]
