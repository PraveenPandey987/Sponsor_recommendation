import json
from io import BytesIO
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError


def test_rival_and_niche_queries_are_unique_per_language(brief_data):
    from sponsor_recommendation.pilot.discovery import competitor_queries

    brief_data.update(rivals=["R", "R"], languages=["hi", "en"])
    assert [(q.text, q.language) for q in competitor_queries(brief_data)] == [
        ("R", "hi"),
        ("skincare", "hi"),
        ("R", "en"),
        ("skincare", "en"),
    ]


def test_youtube_transport_records_disclosed_product_and_exact_video_metadata():
    from sponsor_recommendation.pilot.sources import YouTubeSource

    responses = [
        {"items": [{"id": {"videoId": "V1"}}], "nextPageToken": "p2"},
        {
            "items": [
                {
                    "id": "V1",
                    "snippet": {
                        "channelId": "C1",
                        "publishedAt": "2026-04-01T12:00:00Z",
                        "title": "Cleanser review",
                        "description": "Sponsored by R for Cleanser P.",
                    },
                }
            ]
        },
        {"items": []},
    ]
    with patch(
        "sponsor_recommendation.pilot.sources.urlopen",
        side_effect=[BytesIO(json.dumps(r).encode()) for r in responses],
    ) as get:
        hits = list(YouTubeSource("test-key", pages=2).search("R", "hi"))
    assert len(hits) == 1
    assert hits[0]["video_id"] == "V1" and hits[0]["published_on"] == "2026-04-01"
    assert hits[0]["advertiser"] == "R" and hits[0]["product"] == "Cleanser P"
    first = parse_qs(urlsplit(get.call_args_list[0].args[0]).query)
    assert (first["q"], first["relevanceLanguage"], first["type"]) == (["R"], ["hi"], ["video"])
    assert "pageToken=p2" in get.call_args_list[2].args[0]


@pytest.mark.django_db
def test_competitor_search_preserves_both_queries_and_timestamp_only_lead(
    owner_client, brief_data, tmp_path
):
    pk = owner_client.post("/api/briefs/", brief_data, content_type="application/json").json()["id"]
    path = f"/api/briefs/{pk}/"
    common = {
        "channel_id": "C1",
        "video_id": "V1",
        "title": "Morning routine",
        "published_on": "2026-04-01",
        "timestamp": 90,
        "advertiser": "R",
        "product": "Cleanser P",
        "disclosure": "Paid by R for Cleanser P.",
        "reviewed_on": "2026-06-01",
    }
    unknown = {
        "channel_id": "C2",
        "video_id": "V2",
        "published_on": "2026-04-02",
        "title": "Routine",
        "timestamp": 42,
    }
    recording = tmp_path / "recording.json"
    recording.write_text(
        json.dumps(
            [
                {"query": "R", "language": "hi", "results": [common, unknown]},
                {"query": "skincare", "language": "hi", "results": [common]},
            ]
        )
    )
    with pytest.raises(CommandError, match="approved"):
        call_command("discover_brief", pk, recording=str(recording))
    owner_client.post(path + "approve/", {}, content_type="application/json")
    for _ in range(2):
        call_command("discover_brief", pk, recording=str(recording))
    a, b = owner_client.get(path + "candidates/").json()["candidates"]
    assert a["channel_id"] == "C1" and a["bucket"] is None
    assert {h["query"] for h in a["hits"]} == {"R", "skincare"}
    assert len(a["hits"]) == 2
    for hit in a["hits"]:
        assert all(hit[k] == v for k, v in common.items() if k != "channel_id")
        assert hit["track"] == "A" and hit["language"] == "hi"
    assert b["bucket"] is None and len(b["hits"]) == 1
    assert b["hits"][0]["timestamp"] == 42 and b["hits"][0]["advertiser"] is None
    assert b["hits"][0]["disclosure"] is None


@pytest.mark.django_db
def test_empty_search_preserves_original_enrollment(owner_client, brief_data, tmp_path):
    pk = owner_client.post("/api/briefs/", brief_data, content_type="application/json").json()["id"]
    path = f"/api/briefs/{pk}/"
    owner_client.post(path + "approve/", {}, content_type="application/json")
    recording = tmp_path / "empty.json"
    recording.write_text("[]")
    call_command("discover_brief", pk, recording=str(recording))
    assert owner_client.get(path + "candidates/").json() == {"candidates": []}
    assert owner_client.get(path).json()["brief"] == brief_data
