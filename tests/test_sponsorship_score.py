from datetime import date

import pytest

from sponsor_recommendation.pilot.scoring import (
    bucket_one_score,
    normalized_components,
    sponsorship_points,
)
from sponsor_recommendation.pilot.sponsorship import sponsorship_coverage


def disclosed(advertiser, scope="direct"):
    return {
        "paid": True,
        "disclosure": "paid promotion",
        "advertiser": advertiser,
        "product": "item",
        "scope": scope,
    }


def video(index, day, *claims, reviewed=True):
    return {
        "video_id": str(index),
        "published_on": day,
        "placements": list(claims),
        "spoken_reviewed": reviewed,
    }


def coverage(uploads):
    return sponsorship_coverage(uploads, {})


@pytest.mark.parametrize(
    "dates_and_rivals,expected",
    [
        ([("01-01", "R")], 10),
        ([("01-01", "R"), ("01-28", "r")], 15),
        ([("01-01", "R"), ("06-30", "R")], 15),
        ([("01-01", "R"), ("07-01", "R")], 30),
        ([("01-01", "R"), ("01-02", "S")], 30),
        ([("01-01", "R"), ("07-01", "R"), ("07-02", "S")], 40),
        ([("08-31", "R"), ("02-28", "R")], 30),
    ],
)
def test_highest_direct_sponsorship_tier(dates_and_rivals, expected):
    uploads = []
    for index, (day, rival) in enumerate(dates_and_rivals):
        year = 2027 if day == "02-28" else 2026
        dated = date.fromisoformat(f"{year}-{day}")
        uploads.append(video(index, dated.isoformat(), disclosed(rival), disclosed(rival)))
    assert sponsorship_points(coverage(uploads)["videos"]) == expected


@pytest.mark.parametrize(
    "assessable,sampled,penalty,known", [(10, 12, 6, True), (8, 10, 7.5, True), (7, 10, 0, False)]
)
def test_auditable_breakdown_uses_only_assessable_videos(assessable, sampled, penalty, known):
    uploads = [
        video(0, "2026-01-01", disclosed("R"), disclosed("S")),
        *[video(i, "2026-01-02", disclosed("T", "adjacent")) for i in range(1, 6)],
        *[video(i, "2026-01-03", reviewed=i < assessable) for i in range(6, sampled)],
    ]
    result = bucket_one_score(coverage(uploads), 0.8, 0)
    assert result == {
        "sponsorship": 30,
        "fit": 24,
        "intent": 0,
        "saturation": penalty,
        "saturation_known": known,
        "sponsored_videos": 6,
        "assessable": assessable,
        "sampled": sampled,
        "score": 54 - penalty,
    }


def test_only_verified_direct_placements_contribute_to_repeat_tier():
    videos = coverage(
        [
            video(0, "2026-01-01", disclosed("A", "adjacent")),
            video(1, "2026-07-01", disclosed("A", "unresolved")),
        ]
    )["videos"]
    assert sponsorship_points(videos) == 0


@pytest.mark.parametrize("state", ["observed", "partial", "unavailable"])
def test_zero_or_missing_intent_never_redistributes_weight(state):
    profile = {
        "fit": {"strong": 0.8},
        "count_anchors": [[0, 0], [5, 1]],
        "rate_anchors": [[0, 0], [1, 1]],
    }
    obs = {"state": state, "distinct": 0, "rate_per_1000": 0 if state == "observed" else None}
    components = normalized_components(profile, "strong", obs, bucket=1)
    assert (components["fit"], components["intent"], components["intent_state"]) == (0.8, 0, state)
    if state != "observed":
        with pytest.raises(ValueError, match="Bucket 2"):
            normalized_components(profile, "strong", obs, bucket=2)
