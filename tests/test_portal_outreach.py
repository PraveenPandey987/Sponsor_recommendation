import re

import pytest

from sponsor_recommendation.pilot.models import Outreach

pytestmark = pytest.mark.django_db


@pytest.mark.parametrize(
    "answer,day,channel,all_count,true_count",
    [("No", 14, "email", 1, 1), ("No", 15, "email", 0, 0), (None, 4, "dm", 1, 0)],
)
def test_confirm_from_card_and_replay(
    published_slot, client, answer, day, channel, all_count, true_count
):
    slot = published_slot()
    slot.recognition = answer
    slot.recognized_at = slot.delivery.delivered_at if answer else None
    slot.evidence["fit_sentence"] = "Evidence gated until recognition."
    slot.save()
    client.force_login(slot.delivery.brief.owner)
    url = f"/portal/slots/{slot.pk}/outreach/"
    cards = f"/api/deliveries/{slot.delivery_id}/cards/"
    page = client.get(cards).content.decode()
    assert "Record outreach" in page and url in page
    if answer is None:
        page = client.get(url).content.decode()
        assert slot.evidence["fit_sentence"] not in page
    packet = {
        "request_key": re.search(r'name="request_key" value="([^"]+)"', page)[1],
        "pricing_inquiry_sent": "on",
        "channel": channel,
        "sent_on": f"2026-07-{day:02}",
    }
    for _ in range(2):
        assert client.post(url, packet).status_code == 302
    assert Outreach.objects.count() == 1
    html = client.get(cards).content.decode()
    assert packet["sent_on"] in html and ("Email" if channel == "email" else "Business DM") in html
    assert ("Outside the 14-day window" in html) == (day == 15)
    slot.refresh_from_db()
    assert slot.recognition == answer and not slot.prior_match
    if not answer:
        assert slot.evidence["fit_sentence"] not in html and "Before today" in html
    counts = client.get(f"/api/briefs/{slot.delivery.brief_id}/outcome/").json()
    assert (counts["all_requests"], counts["true_requests"]) == (all_count, true_count)


def test_form_rejects_foreign_slots_and_unconfirmed_sends(published_slot, owner_client):
    slot = published_slot()
    url = f"/portal/slots/{slot.pk}/outreach/"
    assert owner_client.get(url).status_code == owner_client.post(url).status_code == 404
    owner_client.force_login(slot.delivery.brief.owner)
    packet = {"sent_on": "2026-07-14", "channel": "email", "request_key": "one"}
    response = owner_client.post(url, packet)
    assert response.status_code == 422 and b"Confirm that" in response.content
    assert not Outreach.objects.exists()
