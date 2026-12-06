import pytest


@pytest.fixture
def brief_data():
    return {
        "brand": "G",
        "cohort": "established",
        "niche": "skincare",
        "product": "face wash",
        "category": "cleanser",
        "price_tier": "budget",
        "buyer": "students",
        "problem": "oily skin",
        "activity": "morning routine",
        "region": "India",
        "languages": ["hi"],
        "placement_format": "Either",
        "boundary": "facial cleansers",
        "in_scope": "cleanser",
        "out_of_scope": "sunscreen",
        "rivals": ["R"],
        "prior_shortlist": ["C7"],
    }


@pytest.fixture
def owner_client(client, django_user_model):
    client.force_login(django_user_model.objects.create_user(username="owner"))
    return client


@pytest.fixture
def assess_inventory(owner_client, brief_data, tmp_path):
    import json

    from django.core.management import call_command

    from sponsor_recommendation.pilot.models import Candidate

    pk = owner_client.post("/api/briefs/", brief_data, content_type="application/json").json()["id"]
    owner_client.post(f"/api/briefs/{pk}/approve/", {}, content_type="application/json")
    candidate = Candidate.objects.create(brief_id=pk, channel_id="C")

    def assess(uploads, **overrides):
        source = tmp_path / "inventory.json"
        data = {
            "brief_id": pk,
            "channel_id": "C",
            "as_of": "2026-07-01",
            "uploads": uploads,
            "channel_created": "2025-06-01",
            **overrides,
        }
        source.write_text(json.dumps(data), encoding="utf-8")
        call_command("assess_candidate", pk, "C", str(source))
        candidate.refresh_from_db()
        return candidate.assessment.result

    return assess
