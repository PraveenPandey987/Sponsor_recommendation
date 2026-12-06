import pytest


def placement(product=None, **fields):
    return {
        "advertiser": "R",
        "product": product,
        "paid": True,
        "disclosure": "Paid placement by R",
        **fields,
    }


def test_same_brand_classified_by_promoted_product(brief_data):
    from sponsor_recommendation.pilot.sponsorship import assess_video

    upload = {
        "video_id": "V",
        "published_on": "2026-04-01",
        "placements": [placement("cleanser"), placement("sunscreen")],
    }
    result = assess_video(upload, brief_data)
    assert result["assessable"] and [p["scope"] for p in result["placements"]] == [
        "direct",
        "adjacent",
    ]
    assert result["placements"][0]["disclosure"] == "Paid placement by R"


def test_unresolved_multi_category_hold_clears_after_review(brief_data):
    from sponsor_recommendation.pilot.sponsorship import assess_video

    upload = {"video_id": "V", "published_on": "2026-04-01", "placements": [placement()]}
    original = assess_video(upload, brief_data)
    assert original["unresolved_rival"] and original["assessable"]
    upload["placements"] = [placement("sunscreen")]
    assert not assess_video(upload, brief_data)["unresolved_rival"]


@pytest.mark.parametrize(
    "claim",
    [
        {"advertiser": "R", "product": "cleanser", "paid": False, "disclosure": "Review"},
        {"advertiser": "R", "product": "cleanser", "affiliate_url": "https://example.test/p"},
        {"advertiser": "R", "paid": True, "product": "cleanser", "disclosure": ""},
    ],
)
def test_no_paid_placement_from_unverified_claim(brief_data, claim):
    from sponsor_recommendation.pilot.sponsorship import assess_video

    result = assess_video(
        {"video_id": "V", "published_on": "2026-04-01", "placements": [claim]}, brief_data
    )
    assert result["placements"] == [] and not result["assessable"]


@pytest.mark.django_db
def test_coverage_and_missing_language_reason_persist(assess_inventory):
    uploads = [
        {"video_id": v, "published_on": "2026-04-01", "language": "hi", **extra}
        for v, extra in [
            ("A", {"placements": [placement("cleanser")]}),
            ("B", {"placements": [placement("sunscreen")]}),
            ("C", {"spoken_reviewed": True}),
            ("D", {"description": "My links", "sponsorblock": None}),
        ]
    ]
    coverage = assess_inventory(uploads)["coverage"]
    assert (coverage["assessable"], coverage["sampled"]) == (3, 4)
    assert coverage["by_language"]["hi"] == {"assessable": 3, "sampled": 4}
    assert coverage["videos"][-1]["reason"] == "insufficient_evidence"
