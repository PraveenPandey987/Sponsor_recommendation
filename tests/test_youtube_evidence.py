import json
from datetime import date, timedelta
from io import BytesIO
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlsplit

import pytest

from sponsor_recommendation.pilot.evidence import SourceError
from sponsor_recommendation.pilot.qualification import format_reach, sponsorship_sample
from sponsor_recommendation.pilot.youtube_evidence import YouTubeEvidence


@pytest.fixture
def brief(settings, published_slot):
    settings.PILOT_SOURCE_POLICIES = {
        "youtube": {"uses": ["retrieve", "display", "extract", "derive"], "ttl_days": 30}
    }
    return published_slot().delivery.brief


def page(items, **extra):
    return BytesIO(json.dumps({"items": items, **extra}).encode())


@pytest.mark.django_db
def test_inventory_preserves_three_independent_samples(brief):
    cutoff = date(2026, 7, 1)

    def opener(req, timeout):
        url = urlsplit(req.full_url)
        params = parse_qs(url.query)
        if url.path.endswith("/channels"):
            return page(
                [
                    {
                        "id": "C",
                        "snippet": {
                            "publishedAt": "2020-02-02T00:00:00Z",
                            "title": "Test",
                            "customUrl": "@test",
                        },
                        "contentDetails": {"relatedPlaylists": {"uploads": "UU"}},
                    }
                ]
            )
        if url.path.endswith("/playlistItems"):
            start = 50 if "pageToken" in params else 0
            return page(
                [{"contentDetails": {"videoId": str(i)}} for i in range(start, start + 50)],
                nextPageToken="next" if not start else None,
            )
        assert url.path.endswith("/videos")
        return page(
            [
                {
                    "id": v,
                    "snippet": {
                        "title": "title",
                        "description": "cleanser",
                        "channelId": "C",
                        "publishedAt": str(cutoff - timedelta(days=int(v) + 1)) + "T06:00:00Z",
                    },
                    "statistics": {"viewCount": "1500"} if v != "32" else {},
                    "contentDetails": {"duration": "PT8M" if v != "60" else "PT1M"},
                }
                for v in params["id"][0].split(",")
            ]
        )

    result = YouTubeEvidence(brief, "key", opener=opener).inventory("C", cutoff)
    uploads = result["uploads"]
    assert result["inventory_complete"] and len(uploads) == 100
    assert len(sponsorship_sample(uploads, cutoff)["ids"]) == 50
    assert format_reach(uploads, "Long-form")["Long-form"]["ids"] == list(map(str, range(10)))
    assert uploads[32]["views"] is None and uploads[60]["format"] == "unknown"
    assert result["handle"] == "@test" and uploads[0]["source_refs"]


def comment(i):
    return {
        "snippet": {
            "topLevelComment": {
                "id": str(i),
                "snippet": {
                    "authorChannelId": {"value": "raw-author"},
                    "textDisplay": "कहाँ?",
                    "publishedAt": "2026-06-30T16:00:00Z",
                },
            }
        },
        "replies": {"comments": [{"id": "ignore"}]},
    }


@pytest.mark.django_db
def test_comment_cursor_resume_dedup_and_scoped_author(brief, published_slot):
    calls = []

    def opener(req, timeout):
        params = parse_qs(urlsplit(req.full_url).query)
        assert params["order"] == ["time"]
        token = params.get("pageToken", ["initial"])[0]
        calls.append(token)
        if token == "initial":
            return page(
                [comment(i) for i in range(50)], nextPageToken="a", pageInfo={"totalResults": 105}
            )
        if len(calls) == 2:
            raise TimeoutError()
        if token == "a":
            return page([comment(i) for i in range(50)], nextPageToken="b")
        return page([comment(i) for i in range(50, 105)])

    source = YouTubeEvidence(brief, "key", opener=opener)
    with pytest.raises(SourceError, match="transient"):
        source.comments("V", sample_key="run")
    result = YouTubeEvidence(brief, "key", opener=opener).comments("V", sample_key="run")
    assert calls == ["initial", "a", "a", "b"]
    assert result["comment_status"] == "complete" and result["available_top_level"] == 105
    assert len({c["id"] for c in result["comments"]}) == 100
    c = result["comments"][0]
    assert "lc=" in c["url"] and c["text"] == "कहाँ?" and c["author"] != "raw-author"
    assert source.comments("V2", sample_key="run")["comments"][0]["author"] == c["author"]
    other = YouTubeEvidence(published_slot().delivery.brief, "key", opener=opener)
    assert other.comments("V", sample_key="run")["comments"][0]["author"] != c["author"]
    assert "raw-author" not in str(list(brief.observations.values_list("payload", flat=True)))


@pytest.mark.django_db
@pytest.mark.parametrize("state", ["disabled", "complete", "partial"])
def test_disabled_empty_and_partial_comments_are_distinct(brief, state):
    def opener(req, timeout):
        if state == "disabled":
            raise HTTPError(
                req.full_url,
                403,
                "disabled",
                {},
                BytesIO(b'{"error":{"errors":[{"reason":"commentsDisabled"}]}}'),
            )
        return page([], pageInfo={"totalResults": 10 if state == "partial" else 0})

    result = YouTubeEvidence(brief, "key", opener=opener).comments("V", sample_key="run")
    assert result["comment_status"] == state
    assert result["comments"] == []
