import json
from datetime import date

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError


def decide(
    *,
    assessable=40,
    history="2026-01-01",
    distinct=5,
    hold=False,
    direct=False,
    reach=True,
    state="observed",
    rate=1.0,
):
    from sponsor_recommendation.pilot.qualification import eligibility

    video = {
        "video_id": "V1",
        "published_on": "2026-04-01",
        "unresolved_rival": hold,
        "placements": [{"scope": "direct" if direct else "adjacent", "advertiser": "Laptop X"}],
    }
    return eligibility(
        {"Long-form": {"qualified": reach}},
        {"sampled": 50, "assessable": assessable, "videos": [video]},
        {"distinct": distinct, "state": state, "rate_per_1000": rate},
        history,
        date(2026, 7, 1),
    )


@pytest.mark.parametrize(
    "change,reason",
    [
        ({"assessable": 39}, "insufficient_sponsorship_coverage"),
        ({"history": "2026-01-02"}, "insufficient_channel_history"),
        ({"distinct": 4}, "insufficient_buying_intent"),
        ({"hold": True}, "unresolved_product"),
        ({"reach": False}, "insufficient_reach"),
        ({"state": "partial", "rate": None}, "incomplete_comment_sample"),
        ({"rate": None}, "unknown_intent_rate"),
        ({"history": None}, "unknown_channel_history"),
    ],
)
def test_each_bucket_two_gate_is_independent(change, reason):
    assert decide()["bucket"] == 2
    result = decide(**change)
    assert result["bucket"] is None and reason in result["reasons"]


def test_direct_placement_overrides_coverage_and_comments_but_requires_reach():
    inputs = {
        "assessable": 5,
        "direct": True,
        "distinct": 0,
        "state": "unavailable",
        "rate": None,
        "history": "2026-06-01",
        "hold": True,
    }
    assert decide(**inputs)["bucket"] == 1
    assert decide(**inputs, reach=False)["bucket"] is None


def test_adjacent_badge_preserves_advertiser_video_and_date():
    assert decide()["badges"] == [
        {"advertiser": "Laptop X", "published_on": "2026-04-01", "video_id": "V1"}
    ]


@pytest.mark.django_db
def test_revisions_are_scoped_and_old_snapshot_cannot_replace_current(assess_inventory):
    from sponsor_recommendation.pilot.models import Candidate

    assess_inventory([])
    c = Candidate.objects.get()
    current = c.assessment_id
    assess_inventory([], as_of="2026-06-01")
    c.refresh_from_db()
    assert c.assessment_id == current
    with pytest.raises(CommandError, match="another brief or channel"):
        assess_inventory([], channel_id="other")
    c.refresh_from_db()
    assert c.assessment_id == current and c.assessments.count() == 2


@pytest.mark.django_db
def test_owner_reads_only_their_qualification_and_track_b_can_enter_bucket_one(
    owner_client, brief_data, django_user_model, tmp_path
):
    from sponsor_recommendation.pilot.models import Candidate, DiscoveryHit

    pk = owner_client.post("/api/briefs/", brief_data, content_type="application/json").json()["id"]
    path = f"/api/briefs/{pk}/"
    owner_client.post(path + "approve/", {}, content_type="application/json")
    c = Candidate.objects.create(brief_id=pk, channel_id="C")
    DiscoveryHit.objects.create(
        candidate=c,
        track="B",
        kind="problem",
        query="oily skin",
        language="hi",
        video_id="V1",
        published_on="2026-04-01",
        title="Routine",
        reviewed_on="2026-07-01",
    )
    uploads = [
        {
            "video_id": f"V{i}",
            "published_on": "2026-04-01",
            "format": "Long-form",
            "views": 1000,
            "comment_status": "disabled",
            "relevant": True,
        }
        for i in range(10)
    ]
    uploads[1]["placements"] = [
        {"paid": True, "product": "cleanser", "advertiser": "R", "disclosure": "Paid by R"}
    ]
    src = tmp_path / "data.json"
    src.write_text(
        json.dumps({"brief_id": pk, "channel_id": "C", "as_of": "2026-07-01", "uploads": uploads})
    )
    call_command("assess_candidate", pk, "C", str(src))
    card = owner_client.get(path + "candidates/").json()["candidates"][0]
    assert card["bucket"] == 1 and card["qualification"]["provisional"] is True
    assert card["qualification"]["coverage"]["assessable"] == 1
    assert card["qualification"]["intent"]["state"] == "unavailable"
    assert "bucket1_intent_points" not in card["qualification"]["intent"]
    owner_client.force_login(django_user_model.objects.create_user(username="other"))
    assert owner_client.get(path + "candidates/").status_code == 404


@pytest.mark.django_db
def test_explicitly_incomplete_inventory_cannot_replace_completed_revision(assess_inventory):
    from sponsor_recommendation.pilot.models import Candidate

    assess_inventory([])
    original = Candidate.objects.get().assessment_id
    with pytest.raises(CommandError, match="complete upload inventory"):
        assess_inventory([], inventory_complete=False)
    assert Candidate.objects.get().assessment_id == original
