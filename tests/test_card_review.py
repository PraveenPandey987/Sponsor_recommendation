import pytest

from contracts.e4.scenario import Pilot


@pytest.fixture
def pilot(client, django_user_model, tmp_path):
    return Pilot(client, django_user_model, tmp_path)


@pytest.mark.django_db
def test_every_displayed_link_must_be_checked_and_five_distinct_buyers_confirmed(pilot):
    candidate, _ = pilot.candidate("B", 2)
    packet = pilot.decision(candidate)
    missing = packet["checked_links"].pop(0)
    pending = pilot.review(candidate, packet).json()
    assert pending["status"] == "unchecked_links" and missing in pending["missing_links"]
    packet["checked_links"].append(missing)
    complete = pilot.review(candidate, packet).json()
    assert complete["status"] == "complete" and complete["seconds"] == 240
    assert complete["contact"]["verified_on"] == "2026-07-01"
    packet["confirmed_comments"] = [
        *packet["confirmed_comments"][:4],
        packet["confirmed_comments"][0],
    ]
    assert pilot.review(candidate, packet).json()["status"] == "return_to_qualification"


@pytest.mark.django_db
@pytest.mark.parametrize(
    "route,value",
    [
        ("business_email", "sales@example.org"),
        ("management_form", "https://example.org/form"),
        ("business_dm", "https://example.org/creator-dm"),
        (None, None),
    ],
)
def test_public_business_routes(pilot, route, value):
    candidate, _ = pilot.candidate("B", 2)
    packet = pilot.decision(candidate)
    if route:
        packet["contact"].update(type=route, value=value)
        packet["checked_links"].append(value)
    else:
        packet["contact"] = None
    result = pilot.review(candidate, packet).json()
    assert result["status"] == ("complete" if route else "qualified, no contact route")
    assert result["contact"] == packet["contact"]


@pytest.mark.django_db
def test_corrected_direct_placement_requalifies_and_reranks(pilot):
    from sponsor_recommendation.pilot.models import CardReview
    from sponsor_recommendation.pilot.review import reviewed_ranking

    a, inventory = pilot.candidate("A", 1)
    b, _ = pilot.candidate("B", 1)
    for candidate in (a, b):
        assert pilot.review(candidate, pilot.decision(candidate)).json()["status"] == "complete"
    assert [r["channel_id"] for r in reviewed_ranking(pilot.brief, "fixture-v1")] == ["A", "B"]
    stale = a.assessment_id
    inventory["uploads"][0]["placements"][0].update(product="sunscreen", scope="adjacent")
    correction = pilot.review(
        a,
        {
            "action": "correct",
            "reason": "Verified sunscreen in linked disclosure.",
            "inventory": inventory,
        },
    )
    assert correction.status_code == 200 and correction.json()["bucket"] is None
    assert CardReview.objects.get(assessment_id=stale, status="corrected").reason.startswith(
        "Verified sunscreen"
    )
    assert pilot.review(a, {}).status_code == 409
    ranked = reviewed_ranking(pilot.brief, "fixture-v1")
    assert [(r["channel_id"], r["rank"]) for r in ranked] == [("B", 1)]


@pytest.mark.django_db
def test_owner_cannot_submit_or_view_internal_review(pilot):
    c, _ = pilot.candidate("A", 1)
    pilot.client.force_login(pilot.owner)
    assert pilot.client.get(f"/api/reviews/{c.assessment_id}/").status_code in (403, 404)
    assert pilot.review(c, {}).status_code in (403, 404)
