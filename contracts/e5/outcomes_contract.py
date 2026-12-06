"""E5_01: reconcile the pilot from delivered shortlists and actual owner confirmations."""

from datetime import datetime

import pytest
from django.utils import timezone

from contracts.e4.scenario import Pilot
from sponsor_recommendation.pilot.models import Brief


@pytest.mark.django_db
def test_closed_pilot_reconciles_deliveries_outreach_and_expansion(
    client, django_user_model, tmp_path, monkeypatch
):
    clock = [datetime.fromisoformat("2026-07-01T10:00:00+05:30")]
    monkeypatch.setattr(timezone, "now", lambda: clock[0])
    pilot = Pilot(client, django_user_model, tmp_path)
    details = pilot.brief.details
    passed_slots = []
    for i in range(10):
        if i:
            pilot.brief = Brief.objects.create(
                brand=f"Brand {i}",
                cohort="established" if i < 8 else "zero_to_one",
                niche="ergonomics",
                details=details,
                owner=pilot.owner,
                approved=True,
            )
        if i in (0, 1, 2, 3, 8):
            for j in range(3):
                c, _ = pilot.candidate(f"D{j}", 2)
                assert pilot.review(c, pilot.decision(c)).json()["status"] == "complete"
        delivery = pilot.deliver().json()
        if i in (0, 1, 8):
            passed_slots.extend(s["id"] for s in delivery["slots"])
    assert len(passed_slots) == 9
    clock[0] = datetime.fromisoformat("2026-07-14T17:00:00+05:30")
    client.force_login(pilot.owner)
    for pk in passed_slots:
        url = f"/api/slots/{pk}/"
        assert (
            client.put(
                url + "recognition/", {"response": "No"}, content_type="application/json"
            ).status_code
            == 200
        )
        result = client.post(
            url + "outreach/",
            {"sent_on": "2026-07-14", "channel": "email", "pricing_inquiry_sent": True},
            content_type="application/json",
            HTTP_IDEMPOTENCY_KEY=f"send-{pk}",
        )
        assert result.status_code == 201
    clock[0] = datetime.fromisoformat("2026-07-15T00:00:00+05:30")
    client.force_login(pilot.lead)
    response = client.get("/api/pilot/report/")
    assert response.status_code == 200
    report = response.json()
    for group, counts in [
        (report["overall"], (5, 10, 3, 5)),
        (report["cohorts"]["established"], (4, 8, 2, 4)),
        (report["cohorts"]["zero_to_one"], (1, 2, 1, 1)),
    ]:
        assert (
            group["coverage"]["numerator"],
            group["coverage"]["denominator"],
            group["pass_rate"]["numerator"],
            group["pass_rate"]["denominator"],
        ) == counts
    assert report["result"] == "pass" and report["provisional"] is False
    assert report["track_b"]["decision"] == "larger_pilot"
