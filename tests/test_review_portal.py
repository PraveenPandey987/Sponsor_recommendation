import pytest

from contracts.e4.scenario import Pilot


@pytest.mark.django_db
def test_reviewer_queue_and_unchecked_link(client, django_user_model, tmp_path):
    p = Pilot(client, django_user_model, tmp_path)
    c, inventory = p.candidate("C", 2)
    assessment = c.assessment
    assessment.result["source_refs"] = []
    packet = p.decision(c)
    assessment.result["proposal"] = {
        "name": "Desk C",
        "handle": "@deskC",
        "fit": packet["fit"],
        "inventory": inventory,
    }
    assessment.save()
    reviewer = django_user_model.objects.create_user(username="reviewer")
    client.force_login(reviewer)
    url = f"/portal/reviews/{assessment.pk}/"
    assert client.get(url).status_code == 404
    p.brief.reviewers.add(reviewer)
    assert url.encode() in client.get("/portal/reviews/").content
    page = client.get(url)
    assert page.status_code == 200
    form = {
        "action": "complete",
        "name": "Desk C",
        "handle": "@deskC",
        "profile_version": "fixture-v1",
        "label": "strong",
        "video_id": "C-0",
        "sentence": "Wrist pain while coding",
        "route_type": "business_email",
        "route_value": "creator@example.org",
        "route_source": "https://example.org/contact",
        "verified_on": "2026-07-01",
        "contact_checked": "yes",
        "confirmed_comments": packet["confirmed_comments"],
        "clock": page.context["clock"],
        "checked_links": packet["checked_links"][1:],
    }
    assert client.post(url, form).status_code == 422
    form["checked_links"] = packet["checked_links"]
    assert client.post(url, form).status_code == 302
    assert url.encode() not in client.get("/portal/reviews/").content
    changed = client.post(
        url,
        {
            "action": "correct",
            "video_id": "C-0",
            "claim_index": 0,
            "scope": "direct",
            "product": "cleanser",
            "reason": "Verified promoted cleanser",
            "advertiser": "R",
        },
    )
    assert changed.status_code == 302
    assert client.post(url, form).status_code == 409
