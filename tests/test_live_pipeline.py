import json
from copy import deepcopy
from datetime import date

import pytest

from contracts.e6 import recordings
from sponsor_recommendation.pilot.evidence import project
from sponsor_recommendation.pilot.models import Candidate
from sponsor_recommendation.pilot.review import correct

pytestmark = pytest.mark.django_db
CUTOFF = date(2026, 7, 1)


@pytest.fixture
def candidate(owner_client, brief_data):
    pk = owner_client.post("/api/briefs/", brief_data, content_type="application/json").json()["id"]
    owner_client.post(f"/api/briefs/{pk}/approve/", {}, content_type="application/json")
    return Candidate.objects.create(brief_id=pk, channel_id=recordings.CHANNELS[0])


@pytest.mark.parametrize(("idx", "bucket"), [(0, 1), (2, 2)])
def test_live_qualification_replays_auditable_evidence(
    settings, monkeypatch, candidate, idx, bucket
):
    from sponsor_recommendation.pilot.pipeline import collect_candidate, persist_candidate

    candidate.channel_id = recordings.CHANNELS[idx]
    candidate.save()
    calls = recordings.install(settings, monkeypatch)
    result = collect_candidate(candidate, CUTOFF)
    record = persist_candidate(candidate, CUTOFF, result)
    assert record.result["bucket"] == bucket
    assert result["intent"]["distinct"] == 5
    assert result["coverage"]["assessable"] == 5
    assert result["proposal"]["fit"]["label"] == "strong"
    assert result["proposal"]["handle"] == f"@desk{idx}"
    if bucket == 1:
        placement = result["coverage"]["videos"][0]["placements"][0]
        assert (placement["timestamp"], placement["end"], placement["scope"]) == (90, 150, "direct")
        assert placement["source_refs"]
    count = calls.count("generativelanguage.googleapis.com")
    replay = collect_candidate(candidate, CUTOFF)
    assert persist_candidate(candidate, CUTOFF, replay).pk == record.pk
    assert calls.count("generativelanguage.googleapis.com") == count > 0
    settings.PILOT_SOURCE_POLICIES["transcript"]["uses"].remove("display")
    assert project(record.result) == {"unavailable": True}


def test_rerunning_same_input_preserves_reviewed_correction(settings, monkeypatch, candidate):
    from sponsor_recommendation.pilot.pipeline import collect_candidate, persist_candidate

    recordings.install(settings, monkeypatch)
    original = collect_candidate(candidate, CUTOFF)
    persist_candidate(candidate, CUTOFF, original)
    candidate.refresh_from_db()
    inventory = deepcopy(original["proposal"]["inventory"])
    for upload in inventory["uploads"]:
        upload["views"] = 50
    corrected = correct(
        candidate, candidate.brief.owner, {"inventory": inventory, "reason": "Verified video views"}
    )
    assert corrected["bucket"] is None
    replay = persist_candidate(candidate, CUTOFF, collect_candidate(candidate, CUTOFF))
    assert replay.pk == corrected["assessment_id"]
    assert replay.result["source_refs"] == original["source_refs"]
    assert replay.result["proposal"]["inventory"] == inventory


def test_rejected_claim_requires_review_even_with_otherwise_sufficient_coverage(
    settings, monkeypatch, candidate
):
    from sponsor_recommendation.pilot.pipeline import collect_candidate

    recordings.install(settings, monkeypatch)
    original = recordings.model_response

    def fabricate(request):
        response = original(request)
        part = response["candidates"][0]["content"]["parts"][0]
        data = json.loads(part["text"])
        if data.get("claims"):
            data["claims"][0]["quote"] = "Fake paid sponsor quote"
            part["text"] = json.dumps(data)
        return response

    monkeypatch.setattr(recordings, "model_response", fabricate)
    result = collect_candidate(candidate, CUTOFF)
    assert result["bucket"] is None
    assert result["coverage"]["assessable"] == 4
    assert not result["coverage"]["videos"][0]["placements"]
    assert "unresolved_disclosure" in result["reasons"]
    assert any(h["reason"] == "unsupported_citation" for h in result["proposal"]["holds"])


def test_missing_transcripts_do_not_earn_negative_coverage(settings, monkeypatch, candidate):
    from sponsor_recommendation.pilot.pipeline import collect_candidate

    recordings.install(settings, monkeypatch)
    settings.PILOT_SOURCE_POLICIES.pop("transcript")
    settings.PILOT_SOURCE_POLICIES.pop("audio")
    result = collect_candidate(candidate, CUTOFF)
    assert result["bucket"] is None
    assert result["coverage"]["assessable"] == 0
    assert "insufficient_sponsorship_coverage" in result["reasons"]
    assert len([h for h in result["proposal"]["holds"] if h["task"] == "spoken_review"]) == 5


def test_missing_gemini_secret_fails_worker_safely(settings, monkeypatch, candidate):
    from sponsor_recommendation.pilot.runs import start_run, work_one

    calls = recordings.install(settings, monkeypatch)
    monkeypatch.delenv("GEMINI_API_KEY")
    run, _ = start_run(candidate.brief)
    run.stage = "evidence"
    run.save()
    assert work_one()
    run.refresh_from_db()
    assert (run.status, run.error, run.retryable) == ("failed", "configuration", True)
    assert not calls
