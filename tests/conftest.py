import pytest


@pytest.fixture
def published_slot(django_user_model, monkeypatch):
    """An E4 snapshot builder. Each call appends a slot to the supplied or new delivery."""
    from datetime import datetime

    from django.utils import timezone

    monkeypatch.setattr(
        timezone, "now", lambda: datetime.fromisoformat("2026-07-25T12:00:00+05:30")
    )

    from sponsor_recommendation.pilot.models import (
        Brief,
        Candidate,
        CardReview,
        Delivery,
        Qualification,
        ScoringProfile,
        Slot,
    )

    owner = django_user_model.objects.create_user(username="outreach-owner")
    profile = ScoringProfile.objects.create(version="test", package={}, frozen=True)

    def build(bucket=2, delivery=None, cohort="established"):
        if delivery is None:
            brief = Brief.objects.create(
                owner=owner,
                brand=f"Brand {Brief.objects.count()}",
                cohort=cohort,
                niche="desk",
                details={},
            )
            delivery = Delivery.objects.create(
                brief=brief,
                profile=profile,
                unfilled=0,
                delivered_at=datetime.fromisoformat("2026-06-30T20:00:00+00:00"),
            )
        channel = f"C{Slot.objects.count()}"
        candidate = Candidate.objects.create(brief=delivery.brief, channel_id=channel)
        q = Qualification.objects.create(
            candidate=candidate, cutoff="2026-07-01", digest="demo", result={"bucket": bucket}
        )
        candidate.assessment = q
        candidate.save()
        review = CardReview.objects.create(
            assessment=q, profile=profile, reviewer=owner, status="complete"
        )
        return Slot.objects.create(
            delivery=delivery,
            review=review,
            channel_id=channel,
            bucket=bucket,
            rank=delivery.slots.filter(bucket=bucket).count() + 1,
            evidence={"name": channel, "handle": "@" + channel},
            prior_match=False,
        )

    return build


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
