from types import SimpleNamespace

import pytest

from sponsor_recommendation.pilot.ranking import brand_card, rank_candidates


def candidate(channel, bucket=2):
    def video(i):
        return {
            "video_id": f"v-{i}",
            "published_on": "2026-03-05",
            "language": "Hindi",
            "placements": [{"scope": "direct", "advertiser": n} for n in ("R", "S")]
            if bucket == 1 and i == 0
            else [],
            "assessable": i == 0 or bucket == 2,
        }

    result = {
        "bucket": bucket,
        "coverage": {
            "videos": [video(0), video(1)],
            "sampled": 2,
            "assessable": 1 if bucket == 1 else 2,
        },
        "intent": {"state": "observed", "distinct": 5, "rate_per_1000": 1},
    }
    return SimpleNamespace(
        channel_id=channel, assessment_id=43, assessment=SimpleNamespace(result=result)
    )


def review(**changes):
    return {
        "assessment_id": 43,
        "label": "strong",
        "video_id": "v-1",
        "sentence": "This Hindi video helps programmers address wrist pain while coding.",
        **changes,
    }


@pytest.fixture
def profile():
    return SimpleNamespace(
        version="frozen-v2",
        package={
            "fit": {"strong": 1},
            "count_anchors": [[0, 0], [5, 1]],
            "rate_anchors": [[0, 0], [1, 1]],
        },
    )


def test_tie_break_and_independent_bucket_one_at_eighty(profile):
    candidates = [candidate("Z"), candidate("M", 1), candidate("A")]
    rows = rank_candidates(candidates, profile, {c.channel_id: review() for c in candidates})
    assert [(r["bucket"], r["channel_id"], r["score"], r["rank"]) for r in rows] == [
        (1, "M", 80, 1),
        (2, "A", 100, 1),
        (2, "Z", 100, 2),
    ]
    assert rows[0]["breakdown"]["saturation_known"] is False
    assert rows[0]["profile_version"] == "frozen-v2"


@pytest.mark.parametrize("response", ["Yes", "No", "Unsure"])
def test_ranked_card_exposes_only_approved_fields(profile, response):
    (row,) = rank_candidates([candidate("A")], profile, {"A": review()})
    row["fit_example"]["internal_notes"] = "private"
    assert brand_card(row, recognition=response) == {
        "channel_id": "A",
        "bucket": 2,
        "rank": 1,
        "audience_geography": "unknown",
        "fit_sentence": review()["sentence"],
        "fit_example": {
            "url": "https://www.youtube.com/watch?v=v-1",
            "published_on": "2026-03-05",
            "language": "Hindi",
        },
    }
    assert brand_card(row, recognition=None) == {"channel_id": "A"}


@pytest.mark.parametrize(
    "reviews",
    [
        {},
        {"A": review(assessment_id=44)},
        {"A": review(video_id="other")},
        {"A": review(sentence=" ")},
        {"A": review(label="unreviewed")},
    ],
)
def test_unreviewed_or_stale_fit_cannot_be_ranked(profile, reviews):
    with pytest.raises(ValueError):
        rank_candidates([candidate("A")], profile, reviews)
