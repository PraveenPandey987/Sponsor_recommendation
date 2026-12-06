from datetime import UTC, datetime, timedelta

import pytest


def comment(i, author=None, buying=True, **fields):
    timestamp = datetime(2026, 6, 15, tzinfo=UTC) + timedelta(seconds=i)
    return {
        "id": str(i),
        "author": author,
        "published_at": timestamp.isoformat(),
        "buying_intent": buying,
        **fields,
    }


def video(i, comments, **fields):
    return {
        "video_id": f"V{i}",
        "published_on": f"2026-06-{i:02}",
        "relevant": True,
        "comment_status": "complete",
        "views": 1000,
        "comments": comments,
        **fields,
    }


def test_only_latest_relevant_videos_and_newest_top_level_comments():
    from sponsor_recommendation.pilot.intent import observed_intent

    comments = [comment(i, str(i)) for i in range(105)] + [
        comment(i, str(i), parent_id="0") for i in range(105, 115)
    ]
    videos = [video(i, comments) for i in range(1, 12)] + [video(12, comments, relevant=False)]
    result = observed_intent(videos)
    assert [r["video_id"] for r in result["videos"]] == [f"V{i}" for i in range(11, 1, -1)]
    assert all((r["available"], r["read"]) == (105, 100) for r in result["videos"])
    assert result["read"] == 1000 and result["distinct"] == 100
    assert {item["comment_id"] for item in result["evidence"]} == {str(i) for i in range(5, 105)}


@pytest.mark.django_db
def test_deduplication_and_matching_views_reach_assessment(assess_inventory):
    videos = [
        video(1, [comment(1, "U1"), comment(2, "U1"), comment(3, "U2")], views=2000),
        video(2, [comment(4, "U3"), comment(5, "U4"), comment(6, "U5", buying=False)], views=3000),
        video(3, [], comment_status="disabled", views=20000),
    ]
    intent = assess_inventory(videos)["intent"]
    assert (intent["distinct"], intent["views"], intent["rate_per_1000"]) == (4, 5000, 0.8)
    assert intent["state"] == "observed" and len(intent["evidence"]) == 4


@pytest.mark.parametrize(
    "videos,state,read",
    [
        ([video(1, [comment(i, str(i), buying=False) for i in range(80)])], "observed", 80),
        ([video(1, [], comment_status="disabled")], "unavailable", 0),
        ([video(1, [comment(1, "U1")], comment_status="partial")], "partial", 0),
    ],
)
def test_measured_zero_differs_from_unavailable_or_incomplete(videos, state, read):
    from sponsor_recommendation.pilot.intent import observed_intent

    result = observed_intent(videos)
    assert (result["state"], result["read"], result["distinct"]) == (state, read, 0)
    assert result["bucket1_intent_points"] == 0


def test_unidentified_commenters_and_missing_views():
    from sponsor_recommendation.pilot.intent import observed_intent

    result = observed_intent([video(1, [comment(0, None), comment(1, "U1")], views=None)])
    assert result["distinct"] == 1 and result["rate_per_1000"] is None
    assert result["views"] is None


def test_inconsistent_source_depth_is_partial():
    from sponsor_recommendation.pilot.intent import observed_intent

    result = observed_intent([video(1, [comment(1, "U")], available_top_level=10)])
    assert result["state"] == "partial" and result["rate_per_1000"] is None
