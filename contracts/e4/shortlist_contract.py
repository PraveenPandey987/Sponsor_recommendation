"""E4_01: a reviewed 2/8 delivery survives recognition with every original slot intact."""

from collections import Counter

import pytest

from .scenario import Pilot


@pytest.mark.django_db
def test_owner_recognizes_one_of_ten_reviewed_creators(client, django_user_model, tmp_path):
    pilot = Pilot(client, django_user_model, tmp_path)
    for i in range(10):
        candidate, _ = pilot.candidate(f"C{i}", 1 if i < 2 else 2)
        reviewed = pilot.review(candidate, pilot.decision(candidate))
        assert reviewed.status_code == 200 and reviewed.json()["status"] == "complete"
    delivered = pilot.deliver()
    assert delivered.status_code == 201
    snapshot = delivered.json()

    def signature(data):
        return [(s["id"], s["channel_id"], s["bucket"], s["rank"]) for s in data["slots"]]

    original = signature(snapshot)
    assert len(set(s[1] for s in original)) == 10
    assert Counter(s[2] for s in original) == {1: 2, 2: 8}
    first = next(s[0] for s in original if s[2:] == (2, 1))

    client.force_login(pilot.owner)
    slot = f"/api/slots/{first}/"
    before = client.get(slot).json()
    assert before["prompt"] == "Before today, had you heard of this creator?"
    assert "fit_example" not in before and "contact" not in before
    response = client.put(
        slot + "recognition/", {"response": "Yes"}, content_type="application/json"
    )
    assert response.status_code == 200
    revealed = client.get(slot).json()
    assert revealed["recognition"] == "Yes"
    assert revealed["fit_example"]["published_on"] == "2026-03-01"
    assert revealed["contact"]["verified_on"] == "2026-07-01"
    assert revealed["rank"] == 1 and revealed["bucket"] == 2
    assert "score" not in revealed
    client.force_login(pilot.lead)
    retry = pilot.deliver()
    assert retry.status_code == 200
    assert signature(retry.json()) == original
