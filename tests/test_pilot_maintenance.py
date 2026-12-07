import json
from datetime import datetime, timedelta
from email.utils import format_datetime
from io import BytesIO, StringIO
from urllib.error import HTTPError

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError
from django.urls import reverse
from django.utils import timezone

from sponsor_recommendation.pilot.models import Brief, Outreach
from sponsor_recommendation.pilot.runs import claim, start_run, work_one
from sponsor_recommendation.pilot.sources import YouTubeSource

pytestmark = pytest.mark.django_db


def test_provider_reset_times_survive_translation(monkeypatch, settings):
    from sponsor_recommendation.pilot.evidence import SourceError, fetch_json
    from sponsor_recommendation.pilot.gemini import ExtractionError, GeminiFlash

    reset = timezone.now().replace(microsecond=0) + timedelta(hours=3)

    def limit(req, **kwargs):
        raise HTTPError(req.full_url, 429, "wait", {"Retry-After": format_datetime(reset)}, None)

    settings.PILOT_SOURCE_POLICIES = {"sponsorblock": {"uses": ["retrieve"]}}
    with pytest.raises(SourceError) as caught:
        fetch_json("sponsorblock", "segments", "https://example.test/", opener=limit)
    assert caught.value.retry_at == reset
    monkeypatch.setattr("urllib.request.urlopen", limit)
    with pytest.raises(ExtractionError) as caught:
        GeminiFlash("test").generate("fit", "v", {}, [])
    assert caught.value.retry_at == reset


def maintain(**options):
    output = StringIO()
    call_command("pilot_maintenance", stdout=output, **options)
    return json.loads(output.getvalue())


def test_quota_restart_budget_and_metrics(brief_data, owner_client, monkeypatch, settings):
    now = [datetime.fromisoformat("2026-07-01T10:00:00+05:30")]
    monkeypatch.setattr(timezone, "now", lambda: now[0])
    pk = owner_client.post("/api/briefs/", brief_data, content_type="application/json").json()["id"]
    owner_client.post(f"/api/briefs/{pk}/approve/")
    run, _ = start_run(Brief.objects.get(pk=pk))
    settings.PILOT_READ_BUDGETS = {"youtube": 2}
    attempts = []

    def wire(url, **kwargs):
        attempts.append(url)
        if len(attempts) == 1:
            raise HTTPError(url, 429, "quota", {"Retry-After": "120"}, None)
        return BytesIO(b'{"items":[]}')

    monkeypatch.setattr("sponsor_recommendation.pilot.sources.urlopen", wire)
    now[0] += timedelta(seconds=17)
    source = YouTubeSource("test")
    assert work_one(source)
    now[0] += timedelta(seconds=119)
    assert not work_one(source)
    now[0] += timedelta(seconds=1)
    abandoned = claim()
    assert not work_one(source)
    now[0] = abandoned.lease_until
    assert work_one(source)
    assert work_one(source)
    run.refresh_from_db()
    assert len(attempts) == 2 and run.error == "budget_exhausted"
    assert run.retryable and run.status == "failed"
    metrics = maintain()["runs"][0]
    assert metrics["queue_age_seconds"] == 17
    assert metrics["deferrals"] == 1
    assert metrics["sources"]["youtube"]["reads"] == 2


def test_followup_closes_once_at_midnight_ist(published_slot, monkeypatch):
    slot = published_slot()
    now = [datetime.fromisoformat("2026-07-14T23:59:59+05:30")]
    monkeypatch.setattr(timezone, "now", lambda: now[0])
    slot.recognition = "No"
    slot.recognized_at = slot.delivery.delivered_at
    slot.save()

    def send(s, key):
        Outreach.objects.create(
            slot=s,
            owner=s.delivery.brief.owner,
            request_key=key,
            sent_on=now[0].date(),
            channel="email",
        )

    send(slot, "eligible")
    late = published_slot(delivery=slot.delivery)
    assert maintain()["newly_closed"] == 0
    now[0] += timedelta(seconds=1)
    send(late, "late")
    closed = maintain()
    assert closed["newly_closed"] == 1
    assert closed["overall"]["pass_rate"]["denominator"] == 1
    assert closed["true_requests"] == 1 and closed["all_requests"] == 1
    now[0] += timedelta(hours=1)
    assert maintain()["newly_closed"] == 0
    slot.delivery.refresh_from_db()
    assert slot.delivery.followup_closed_at.isoformat() == "2026-07-14T18:30:00+00:00"


def test_live_command_and_worker_share_one_brief_budget(
    brief_data, owner_client, monkeypatch, settings
):
    pk = owner_client.post("/api/briefs/", brief_data, content_type="application/json").json()["id"]
    owner_client.post(f"/api/briefs/{pk}/approve/")
    settings.PILOT_READ_BUDGETS = {"youtube": 1}
    monkeypatch.setenv("YOUTUBE_API_KEY", "fixture")
    calls = []

    def wire(url, **kwargs):
        calls.append(1)
        return BytesIO(b'{"items":[]}')

    monkeypatch.setattr("sponsor_recommendation.pilot.sources.urlopen", wire)
    with pytest.raises(CommandError, match="budget_exhausted"):
        call_command("discover_brief", pk)
    run, _ = start_run(Brief.objects.get(pk=pk))
    assert work_one(YouTubeSource("fixture"))
    run.refresh_from_db()
    assert run.error == "budget_exhausted" and calls == [1]
    assert maintain()["manual_reads"][0]["reads"] == 1


def test_cost_cache_coverage_and_access(published_slot, owner_client, settings, monkeypatch):
    from sponsor_recommendation.pilot.evidence import fetch_json, observe
    from sponsor_recommendation.pilot.metering import meter_run
    from sponsor_recommendation.pilot.models import DiscoveryRun
    from sponsor_recommendation.pilot.youtube_evidence import YouTubeEvidence

    slot = published_slot()
    brief = slot.delivery.brief
    settings.PILOT_SOURCE_POLICIES = {
        k: {"uses": ["retrieve", "derive"], "ttl_days": 7} for k in ("gemini", "youtube")
    }
    settings.PILOT_READ_BUDGETS = {"youtube": 1, "gemini": 1}
    run = DiscoveryRun.objects.create(
        brief=brief, revision=1, cutoff="2026-07-01", algorithm_version="test"
    )

    def wire(req, **kwargs):
        return BytesIO(b'{"items":[],"usageMetadata":{"promptTokenCount":22,"totalTokenCount":30}}')

    with meter_run(run):
        fetch_json("gemini", "speech_to_text", "https://example.test/", opener=wire)
        provider = YouTubeEvidence(brief, "test", opener=wire)
        for _ in range(2):
            provider.comments("video", sample_key="stable")
            observe(brief, "youtube", "hi-video", {}, locator="private", language="hi")
    url = reverse("operations")
    assert owner_client.get(url).status_code == 403
    lead = slot.delivery.brief.owner
    lead.is_staff = True
    lead.save()
    owner_client.force_login(lead)
    body = owner_client.get(url).json()
    measured = body["runs"][0]["sources"]
    assert measured["youtube"]["reads"] == measured["youtube"]["cache_hits"] == 1
    assert measured["gemini"]["tokens"] == 30
    assert [row["observations"] for row in body["coverage"] if row["language"] == "hi"] == [1]
    assert "private" not in json.dumps(body)
