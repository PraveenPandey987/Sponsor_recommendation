from datetime import date, datetime

import pytest

from sponsor_recommendation.pilot.models import Outreach
from sponsor_recommendation.pilot.outreach import in_window, slot_attribution


@pytest.mark.parametrize(
    "day,expected",
    [("2026-06-30", False), ("2026-07-01", True), ("2026-07-14", True), ("2026-07-15", False)],
)
def test_inclusive_ist_dates(day, expected):
    assert (
        in_window(datetime.fromisoformat("2026-06-30T20:00:00+00:00"), date.fromisoformat(day))
        is expected
    )


@pytest.mark.django_db
@pytest.mark.parametrize(
    "answer,prior,true",
    [
        ("No", False, True),
        ("Yes", False, False),
        ("Unsure", False, False),
        ("No", True, False),
        (None, False, False),
    ],
)
def test_owner_send_is_once_per_creator(published_slot, client, answer, prior, true):
    s = published_slot()
    s.recognition = answer
    s.recognized_at = s.delivery.delivered_at if answer else None
    s.prior_match = prior
    s.save()
    client.force_login(s.delivery.brief.owner)
    url = f"/api/slots/{s.pk}/outreach/"

    def send(key, **changes):
        data = {
            "channel": "email",
            "sent_on": "2026-07-03",
            "pricing_inquiry_sent": True,
            **changes,
        }
        return client.post(url, data, content_type="application/json", HTTP_IDEMPOTENCY_KEY=key)

    assert send("draft", pricing_inquiry_sent=False).status_code == 422
    assert send("incomplete", channel=" ").status_code == 422
    assert send("incomplete", sent_on=None).status_code == 422
    assert not Outreach.objects.exists()
    assert send("a").status_code == 201 and send("a").status_code == 200
    assert send("a", channel="business DM").status_code == 409
    assert send("b", channel="business DM").status_code == 201
    assert Outreach.objects.filter(owner=s.delivery.brief.owner, slot=s).count() == 2
    from django.utils import timezone

    assert slot_attribution(s, s.outreach.all(), timezone.now()) == (True, true)


@pytest.mark.django_db
def test_only_owner_can_confirm_and_future_sends_are_invalid(
    published_slot, client, django_user_model
):
    s = published_slot()
    url = f"/api/slots/{s.pk}/outreach/"
    data = {"channel": "email", "sent_on": "2099-07-03", "pricing_inquiry_sent": True}
    client.force_login(django_user_model.objects.create_user(username="other"))
    assert (
        client.post(
            url, data, content_type="application/json", HTTP_IDEMPOTENCY_KEY="k"
        ).status_code
        == 404
    )
    client.force_login(s.delivery.brief.owner)
    assert (
        client.post(
            url, data, content_type="application/json", HTTP_IDEMPOTENCY_KEY="k"
        ).status_code
        == 422
    )
    assert not Outreach.objects.exists()
