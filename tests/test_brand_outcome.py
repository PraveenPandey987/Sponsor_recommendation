from datetime import datetime

import pytest

from sponsor_recommendation.pilot.models import Outreach


@pytest.mark.django_db
@pytest.mark.parametrize(
    "buckets,sends,expected",
    [
        ([1, 1, 1, 2], [0, 1, 2], "fail"),
        ([1, 1, 1, 2], [0, 1, 3], "pass"),
        ([2, 2, 2], [0, 1, 2], "pass"),
        ([1, 1, 1], [0, 1, 2], "pass"),
        ([2] * 7, [], "fail"),
        ([2] * 7, [0, 1], "fail"),
    ],
)
def test_actual_mix_and_absolute_pass_bar(published_slot, client, buckets, sends, expected):
    rows = []
    for b in buckets:
        rows.append(published_slot(bucket=b, delivery=rows[0].delivery if rows else None))
    for idx in sends:
        s = rows[idx]
        s.recognition = "No"
        s.recognized_at = s.delivery.delivered_at
        s.save()
        row = Outreach.objects.create(
            slot=s,
            owner=s.delivery.brief.owner,
            request_key="1",
            sent_on="2026-07-14",
            channel="email",
        )
        Outreach.objects.filter(pk=row.pk).update(
            recorded_at=datetime.fromisoformat("2026-07-14T21:00:00+05:30")
        )
    d = rows[0].delivery
    client.force_login(d.brief.owner)
    response = client.get(
        f"/api/briefs/{d.brief_id}/outcome/", {"as_of": "2026-07-15T00:00:00+05:30"}
    )
    assert response.status_code == 200
    data = response.json()
    assert (data["status"], data["true_requests"], data["slots_shown"], data["delivered"]) == (
        expected,
        len(sends),
        len(rows),
        True,
    )


@pytest.mark.django_db
def test_exact_close_and_future_observations(published_slot, client, django_user_model):
    s = published_slot()
    d = s.delivery
    url = f"/api/briefs/{d.brief_id}/outcome/"
    client.force_login(d.brief.owner)
    for stamp, expected in [
        ("2026-07-13", "pending"),
        ("2026-07-14T18:29:59Z", "pending"),
        ("2026-07-14T18:30:00Z", "fail"),
    ]:
        data = client.get(url, {"as_of": stamp}).json()
        assert data["status"] == expected and data["delivered"]
    assert client.get(url, {"as_of": "2026-06-01"}).status_code == 404
    assert client.get(url, {"as_of": "invalid"}).status_code == 422
    client.force_login(django_user_model.objects.create_user(username="other-brand"))
    assert client.get(url).status_code == 404
