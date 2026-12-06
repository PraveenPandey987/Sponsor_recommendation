"""E2_01: qualification follows the observations for the approved brief."""

import json
from urllib.request import Request, urlopen

from django.core.management import call_command


def test_fifth_distinct_buyer_changes_provisional_qualification(
    live_server, client, django_user_model, tmp_path
):
    client.force_login(django_user_model.objects.create_user(username="brand-owner"))
    brief = {
        "brand": "DeskCo",
        "cohort": "zero_to_one",
        "niche": "ergonomics",
        "product": "wrist rest",
        "category": "desk accessories",
        "price_tier": "budget",
        "buyer": "programmers",
        "problem": "wrist pain",
        "activity": "home coding",
        "region": "India",
        "languages": ["en"],
        "placement_format": "Long-form",
        "boundary": "desk wrist rests",
        "in_scope": "wrist rest",
        "out_of_scope": "laptop",
        "rivals": [],
        "prior_shortlist": [],
    }
    pk = client.post("/api/briefs/", brief, content_type="application/json").json()["id"]
    base = f"/api/briefs/{pk}/"
    assert client.post(base + "approve/", {}, content_type="application/json").status_code == 200
    source = tmp_path / "discovery.json"
    lead = {
        "channel_id": "C",
        "video_id": "v1",
        "published_on": "2026-06-01",
        "title": "Desk setup",
    }
    source.write_text(
        json.dumps(
            [
                {"query": q, "language": "en", "results": [lead]}
                for q in ("ergonomics", "wrist pain")
            ]
        )
    )
    call_command("discover_brief", pk, recording=str(source))
    uploads = [
        {
            "video_id": f"v{i}",
            "published_on": f"2026-06-0{i}",
            "format": "Long-form",
            "views": 1000,
            "relevant": True,
            "spoken_reviewed": i <= 4,
            "comment_status": "complete",
            "comments": [
                {
                    "id": f"c{i}",
                    "author": f"user{i}",
                    "published_at": "2026-06-15T00:00:00Z",
                    "buying_intent": True,
                    "text": "Where can I buy this wrist rest?",
                }
            ],
        }
        for i in range(1, 6)
    ]
    evidence = tmp_path / "observations.json"

    def evaluate():
        evidence.write_text(
            json.dumps(
                {
                    "brief_id": pk,
                    "channel_id": "C",
                    "channel_created": "2026-01-01",
                    "as_of": "2026-07-01",
                    "uploads": uploads,
                }
            )
        )
        call_command("assess_candidate", pk, "C", str(evidence))
        request = Request(
            live_server.url + base + "candidates/",
            headers={"Cookie": f"sessionid={client.cookies['sessionid'].value}"},
        )
        with urlopen(request, timeout=10) as response:
            [candidate] = json.load(response)["candidates"]
        return candidate

    first = evaluate()
    assert {hit["track"] for hit in first["hits"]} == {"A", "B"}
    assert first["bucket"] == 2
    assert first["qualification"]["coverage"]["assessable"] == 4
    assert first["qualification"]["coverage"]["sampled"] == 5
    assert first["qualification"]["intent"]["distinct"] == 5
    uploads[-1]["comments"][0]["author"] = "user1"
    second = evaluate()
    assert second["bucket"] is None
    assert second["qualification"]["reasons"] == ["insufficient_buying_intent"]
