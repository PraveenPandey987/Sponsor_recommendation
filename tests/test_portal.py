import pytest

from sponsor_recommendation.pilot.models import Brief


@pytest.mark.django_db
def test_resume_validate_and_confirm_with_revision(owner_client, brief_data):
    assert b"New brief" in owner_client.get("/portal/").content
    path = "/portal/new/"
    data = {
        **brief_data,
        "languages": "hi, en",
        "rivals": "",
        "cohort": "zero_to_one",
        "prior_shortlist": "https://youtube.com/channel/C7, @legacy",
        "search_phrases": "en | oily skin | coding",
        "problem": "",
        "action": "save",
    }
    assert owner_client.post(path, data).status_code == 302
    brief = Brief.objects.get()
    path = f"/portal/briefs/{brief.pk}/edit/"
    assert b"face wash" in owner_client.get(path).content
    data.update(action="approve", revision=1)
    assert owner_client.post(path, data).status_code == 422
    data.update(problem="oily skin", action="save")
    assert owner_client.post(path, data).status_code == 302
    data.update(action="approve")
    assert owner_client.post(path, data).status_code == 409
    data.update(revision=2)
    assert owner_client.post(path, data).status_code == 302
    brief.refresh_from_db()
    assert brief.approved and brief.details["prior_shortlist"] == ["C7", "@legacy"]
    assert brief.details["languages"] == ["hi", "en"] and brief.details["rivals"] == []
    assert brief.details["search_phrases"]["en"]["activity"] == "coding"
    assert owner_client.post(path, data).status_code == 409
    assert Brief.objects.count() == 1
