"""E1_01: an owner approves a brief and reads one merged, unranked creator."""

import json
from http.cookiejar import CookieJar
from urllib.request import HTTPCookieProcessor, Request, build_opener

from django.core.management import call_command


def test_owner_discovers_one_creator_via_both_tracks(
    live_server, client, django_user_model, tmp_path
):
    owner = django_user_model.objects.create_user(username="campaign-owner")
    client.force_login(owner)
    session = client.cookies["sessionid"].value
    jar = CookieJar()
    http = build_opener(HTTPCookieProcessor(jar))

    def api(path, payload=None):
        headers = {"Cookie": f"sessionid={session}"}
        if payload is not None:
            csrf = next(cookie.value for cookie in jar if cookie.name == "csrftoken")
            headers.update(
                {
                    "Cookie": f"sessionid={session}; csrftoken={csrf}",
                    "X-CSRFToken": csrf,
                    "Content-Type": "application/json",
                }
            )
        data = json.dumps(payload).encode() if payload is not None else None
        with http.open(Request(live_server.url + path, data=data, headers=headers)) as response:
            return json.load(response)

    api("/api/briefs/")
    brief = api(
        "/api/briefs/",
        {
            "brand": "DeskCo",
            "cohort": "established",
            "niche": "ergonomics",
            "product": "wrist rest",
            "price_tier": "budget",
            "category": "desk accessories",
            "buyer": "Hindi-speaking programmers",
            "problem": "कलाई में दर्द",
            "activity": "घर पर कोडिंग",
            "region": "India",
            "languages": ["hi"],
            "placement_format": "Either",
            "boundary": "desk wrist rests",
            "in_scope": "keyboard wrist rest",
            "out_of_scope": "laptop",
            "rivals": ["R"],
            "prior_shortlist": [],
        },
    )
    base = f"/api/briefs/{brief['id']}/"
    api(base + "approve/", {})
    recording = tmp_path / "search.json"
    rows = []
    for query, video, day in [("R", "V1", "2026-04-01"), ("कलाई में दर्द", "V2", "2026-04-02")]:
        rows.append(
            {
                "query": query,
                "language": "hi",
                "results": [
                    {
                        "channel_id": "C",
                        "video_id": video,
                        "published_on": day,
                        "title": query,
                        "fit_evidence": "Programmers discussing wrist pain",
                    }
                ],
            }
        )
    recording.write_text(json.dumps(rows), encoding="utf-8")
    call_command("discover_brief", brief["id"], recording=str(recording))
    result = api(base + "candidates/")
    assert len(result["candidates"]) == 1
    creator = result["candidates"][0]
    assert creator["channel_id"] == "C"
    assert creator["bucket"] is None
    assert {
        (h["track"], h["query"], h["video_id"], h["published_on"]) for h in creator["hits"]
    } == {
        ("A", "R", "V1", "2026-04-01"),
        ("B", "कलाई में दर्द", "V2", "2026-04-02"),
    }
