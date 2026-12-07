import json
from io import BytesIO
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlsplit

import pytest

from sponsor_recommendation.pilot.evidence import SourceError
from sponsor_recommendation.pilot.sponsorblock import sponsor_segments


@pytest.fixture
def channel(settings, published_slot):
    settings.PILOT_SOURCE_POLICIES = {
        "sponsorblock": {"uses": ["retrieve", "display", "derive"], "ttl_days": 10}
    }
    return published_slot().delivery.brief


@pytest.mark.django_db
def test_multiple_sponsor_locations_keep_precision_and_are_not_placements(channel):
    def opener(req, timeout):
        assert parse_qs(urlsplit(req.full_url).query) == {"videoID": ["V"], "category": ["sponsor"]}
        records = [
            {"UUID": f"seg-{i}", "category": category, "segment": bounds}
            for i, (category, bounds) in enumerate(
                [
                    ("sponsor", [90.5, 149.75]),
                    ("intro", [0, 10]),
                    ("sponsor", [310, 342]),
                    ("selfpromo", [400, 440]),
                ]
            )
        ]
        return BytesIO(json.dumps(records).encode())

    first = sponsor_segments(channel, "V", opener=opener)
    second = sponsor_segments(channel, "V", opener=opener)
    assert first == second and len(channel.observations.all()) == 1
    assert [(s["id"], s["start"], s["end"]) for s in first["segments"]] == [
        ("seg-0", 90.5, 149.75),
        ("seg-2", 310, 342),
    ]
    assert all("paid" not in s and "advertiser" not in s for s in first["segments"])
    assert first["segments"][0]["url"] == "https://www.youtube.com/watch?v=V&t=90"


@pytest.mark.django_db
def test_miss_invalid_and_quota_are_distinct(channel):
    def missing(req, timeout):
        raise HTTPError(req.full_url, 404, "Not Found", {}, BytesIO(b""))

    assert sponsor_segments(channel, "na", opener=missing)["outcome"] == "miss"

    def invalid(req, timeout):
        return BytesIO(b'[{"UUID":"x","category":"sponsor","segment":[5,2]}]')

    result = sponsor_segments(channel, "bad", opener=invalid)
    assert (
        result["segments"] == []
        and result["outcome"] == "partial"
        and result["diagnostics"] == ["invalid_interval"]
    )

    def limited(req, timeout):
        raise HTTPError(req.full_url, 429, "slow", {"Retry-After": "30"}, BytesIO(b""))

    with pytest.raises(SourceError) as error:
        sponsor_segments(channel, "later", opener=limited)
    assert error.value.outcome == "quota_deferred" and error.value.retry_at
