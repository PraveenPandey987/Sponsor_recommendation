import json
from datetime import date, timedelta

import pytest
from django.core.management import call_command

from contracts.e4.scenario import Pilot
from sponsor_recommendation.pilot.models import Slot


@pytest.fixture
def pilot(client, django_user_model, tmp_path):
    return Pilot(client, django_user_model, tmp_path)


def approve(pilot, c):
    assert pilot.review(c, pilot.decision(c)).json()["status"] == "complete"


@pytest.mark.django_db
def test_first_reveal_and_prior_matches_are_independent_and_owner_scoped(pilot, django_user_model):
    for channel in ("C7", "C8"):
        c, _ = pilot.candidate(channel, 2)
        approve(pilot, c)
    publication = pilot.deliver().json()
    ids = [s["id"] for s in publication["slots"]]
    listing = f"/api/deliveries/{publication['id']}/slots/"
    cards = f"/api/deliveries/{publication['id']}/cards/"
    client = pilot.client
    client.force_login(django_user_model.objects.create_user(username="other-owner"))
    assert client.get(listing).status_code == client.get(cards).status_code == 404
    slot = f"/api/slots/{ids[0]}/"
    assert (
        client.put(
            slot + "recognition/", {"response": "No"}, content_type="application/json"
        ).status_code
        == 404
    )
    client.force_login(pilot.owner)
    listed = client.get(listing)
    assert "no-store" in listed["Cache-Control"] and "private" in listed["Cache-Control"]
    for row in listed.json()["slots"]:
        assert set(row) == {"id", "channel_id", "name", "handle", "prompt"}
    identity = client.get(slot).json()
    assert identity["handle"] == "@C7" and identity["name"] == "Desk C7"
    unrevealed = client.get(cards).content.decode()
    assert (
        "Before today" in unrevealed
        and "inquiry" not in unrevealed
        and "Sponsored segment" not in unrevealed
    )
    assert client.get(f"/api/briefs/{pilot.brief.pk}/candidates/").status_code == 403
    assert client.get(f"/api/briefs/{pilot.brief.pk}/delivery/").json()["id"] == publication["id"]
    rec = slot + "recognition/"
    assert (
        client.put(rec, {"response": "Maybe"}, content_type="application/json").status_code == 422
    )
    assert client.put(rec, {"response": "No"}, content_type="application/json").status_code == 200
    stamp = Slot.objects.get(pk=ids[0]).recognized_at
    assert client.put(rec, {"response": "No"}, content_type="application/json").status_code == 200
    assert client.put(rec, {"response": "Yes"}, content_type="application/json").status_code == 409
    assert Slot.objects.get(pk=ids[0]).recognized_at == stamp
    second = f"/api/slots/{ids[1]}/"
    assert "contact" not in client.get(second).json()
    response = client.post(second + "recognition/", {"response": "No"})
    assert response.status_code == 302
    assert [(s.recognition, s.prior_match, s.rank) for s in Slot.objects.order_by("rank")] == [
        ("No", True, 1),
        ("No", False, 2),
    ]
    assert "inquiry" in client.get(cards).content.decode()


@pytest.mark.django_db
def test_unsure_reveals_reviewed_sample_and_business_route_on_reload(pilot):
    c, packet = pilot.candidate("A", 2)
    template = packet["uploads"][0]
    uploads = []
    for i in range(50):
        comments = (
            [
                {
                    "id": f"{i}-c{n}",
                    "author": f"buyer{n % 5}",
                    "published_at": "2026-03-09T11:00:00Z",
                    "buying_intent": n < 5,
                }
                for n in range(20)
            ]
            if i < 4
            else []
        )
        uploads.append(
            {
                **template,
                "video_id": f"A-{i}",
                "published_on": str(date(2026, 1, 1) + timedelta(days=i * 180 // 49)),
                "format": "Long-form" if i < 8 else "Shorts",
                "placements": [],
                "spoken_reviewed": i < 41,
                "relevant": i < 4,
                "comments": comments,
            }
        )
    packet["uploads"] = uploads
    path = pilot.tmp_path / "full.json"
    path.write_text(json.dumps(packet), encoding="utf8")
    call_command("assess_candidate", pilot.brief.pk, "A", str(path))
    c.refresh_from_db()
    approve(pilot, c)
    delivery = pilot.deliver().json()
    url = f"/api/slots/{delivery['slots'][0]['id']}/"
    pilot.client.force_login(pilot.owner)
    assert (
        pilot.client.put(
            url + "recognition/", {"response": "Unsure"}, content_type="application/json"
        ).status_code
        == 200
    )
    row = pilot.client.get(url).json()
    assert row["recognition"] == "Unsure" and (row["bucket"], row["rank"]) == (2, 1)
    assert row["fit_example"] == {
        "url": "https://www.youtube.com/watch?v=A-0",
        "language": "Hindi",
        "published_on": "2026-01-01",
    }
    assert row["reach"]["Long-form"] == {"median_views": 1200, "count": 8, "qualified": True}
    sponsor = row["sponsorship"]
    assert (sponsor["start"], sponsor["end"], sponsor["assessable"], sponsor["sampled"]) == (
        "2026-01-01",
        "2026-06-30",
        41,
        50,
    )
    assert all(s in sponsor["statement"] for s in ("wrist rests", "2026-01-01", "2026-06-30"))
    intent = row["observed_buying_intent"]
    assert (intent["distinct"], intent["read"], len(intent["videos"])) == (5, 80, 4)
    assert any("&lc=" in link for link in intent["comment_links"])
    assert (
        row["contact"]["verified_on"] == "2026-07-01"
        and row["contact"]["value"] == "https://example.org/inquiry"
    )
    assert "score" not in json.dumps(row)
    html = pilot.client.get(f"/api/deliveries/{delivery['id']}/cards/").content.decode()
    for value in (
        "Hindi",
        "1200",
        "41",
        "50",
        "2026-06-30",
        "80",
        "2026-07-01",
        "example.org/inquiry",
        "&amp;lc=",
    ):
        assert value in html
