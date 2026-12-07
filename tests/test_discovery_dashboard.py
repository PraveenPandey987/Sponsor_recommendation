import pytest

from sponsor_recommendation.pilot.models import Brief, Candidate, Delivery, ScoringProfile


@pytest.fixture
def approved(owner_client, brief_data):
    brief_id = owner_client.post(
        "/api/briefs/", brief_data, content_type="application/json"
    ).json()["id"]
    owner_client.post(f"/api/briefs/{brief_id}/approve/", {}, content_type="application/json")
    return Brief.objects.get(pk=brief_id)


@pytest.mark.django_db
def test_browser_start_retry_and_follow_stages(owner_client, approved):
    url = f"/portal/briefs/{approved.pk}/"
    assert b"Find creators" in owner_client.get(url).content
    for _ in range(2):
        assert owner_client.post(url, {"action": "start"}).status_code == 302
    run = approved.runs.get()
    assert b"Queued" in owner_client.get(url).content
    run.stage = "evidence"
    run.status = "running"
    run.save()
    assert b"Collecting evidence" in owner_client.get(url).content
    run.status = "failed"
    run.error = "configuration"
    run.retryable = True
    run.save()
    assert b"Retry discovery" in owner_client.get(url).content
    assert owner_client.post(url, {"action": "retry"}).status_code == 302
    assert approved.runs.count() == 1
    run.status = "complete"
    run.stage = "awaiting_review"
    run.save()
    page = owner_client.get(url)
    assert b"Awaiting review" in page.content and b"Retry discovery" not in page.content


@pytest.mark.django_db
def test_owner_status_never_returns_candidates(approved, owner_client, django_user_model):
    url = f"/portal/briefs/{approved.pk}/"
    owner_client.post(url, {"action": "start"})
    Candidate.objects.create(brief=approved, channel_id="SECRET-CREATOR")
    for endpoint in (
        url,
        f"/api/briefs/{approved.pk}/runs/",
        f"/api/briefs/{approved.pk}/candidates/",
    ):
        response = owner_client.get(endpoint)
        assert b"SECRET-CREATOR" not in response.content
        assert "no-store" in response["Cache-Control"]
    assert owner_client.get(f"/api/briefs/{approved.pk}/candidates/").status_code == 403
    owner_client.force_login(django_user_model.objects.create_user(username="another-owner"))
    assert owner_client.get(url).status_code == 404
    assert owner_client.post(url, {"action": "retry"}).status_code == 404


@pytest.mark.django_db
def test_portal_brief_evidence_is_private_even_before_first_run(owner_client, brief_data):
    data = {
        **brief_data,
        "languages": "hi",
        "rivals": "R",
        "prior_shortlist": "",
        "action": "approve",
    }
    assert owner_client.post("/portal/new/", data).status_code == 302
    brief = Brief.objects.get()
    Candidate.objects.create(brief=brief, channel_id="private")
    response = owner_client.get(f"/api/briefs/{brief.pk}/candidates/")
    assert response.status_code == 403 and b"private" not in response.content


@pytest.mark.django_db
def test_partial_and_undelivered_owner_safe_status(published_slot, client):
    slot = published_slot()
    for _ in range(6):
        published_slot(delivery=slot.delivery)
    client.force_login(slot.delivery.brief.owner)
    url = f"/portal/briefs/{slot.delivery.brief_id}/"
    page = client.get(url)
    assert page.status_code == 200
    assert b"7 creators" in page.content and b"View shortlist" in page.content
    assert f"/api/deliveries/{slot.delivery_id}/cards/".encode() in page.content
    brief = Brief.objects.create(
        owner=slot.delivery.brief.owner,
        brand="Empty",
        cohort="established",
        niche="desk",
        details={},
    )
    delivery = Delivery.objects.create(
        brief=brief,
        profile=ScoringProfile.objects.get(),
        reason="0 eligible reviewed creators, qualified, no contact route (3). Internal contact private@example.org",
        unfilled=10,
    )
    page = client.get(f"/portal/briefs/{brief.pk}/")
    assert b"verified business contact route" in page.content
    assert b"View shortlist" not in page.content and b"private@example.org" not in page.content
    assert delivery.pk != slot.delivery_id
