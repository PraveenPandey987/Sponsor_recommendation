import pytest

from contracts.e4.scenario import Pilot
from sponsor_recommendation.pilot.models import Outreach, Slot


@pytest.mark.django_db
def test_interleave_only_in_html_and_preserve_description_evidence(
    client, django_user_model, tmp_path
):
    pilot = Pilot(client, django_user_model, tmp_path)
    for index in range(3):
        candidate, _ = pilot.candidate(f"C{index}", 1 if index < 2 else 2)
        if index == 0:
            placement = candidate.assessment.result["coverage"]["videos"][0]["placements"][0]
            placement.update(timestamp=None, disclosure="यह प्रायोजित है")
            candidate.assessment.save()
        assert pilot.review(candidate, pilot.decision(candidate)).json()["status"] == "complete"
    published = pilot.deliver().json()
    client.force_login(pilot.owner)
    base = f"/api/deliveries/{published['id']}/"
    cards = client.get(base + "cards/").content.decode()
    assert cards.index("@C0") < cards.index("@C2") < cards.index("@C1")
    assert "यह प्रायोजित है" not in cards and "Laptop X" not in cards
    assert [s["channel_id"] for s in client.get(base + "slots/").json()["slots"]] == [
        "C0",
        "C1",
        "C2",
    ]
    slot = Slot.objects.get(channel_id="C0")
    reveal = client.post(f"/api/slots/{slot.pk}/recognition/", {"response": "No"})
    assert reveal.url.endswith(f"/cards/#creator-{slot.pk}")
    html = client.get(base + "cards/").content.decode()
    assert 'href="https://www.youtube.com/watch?v=C0-0">Video description' in html
    assert "यह प्रायोजित है" in html
    assert "Laptop X" not in html and "Sponsor-friendly" not in html
    assert not Outreach.objects.exists()
