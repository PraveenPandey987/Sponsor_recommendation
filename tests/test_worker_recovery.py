from datetime import timedelta

import pytest
from django.utils import timezone

from contracts.e6 import recordings
from sponsor_recommendation.pilot import pipeline, runs
from sponsor_recommendation.pilot.metering import MeterFailure, meter_run, reserve_read
from sponsor_recommendation.pilot.models import Brief

pytestmark = pytest.mark.django_db


@pytest.fixture
def running(brief_data, owner_client):
    pk = owner_client.post("/api/briefs/", brief_data, content_type="application/json").json()["id"]
    owner_client.post(f"/api/briefs/{pk}/approve/", {}, content_type="application/json")
    brief = Brief.objects.get(pk=pk)
    run, _ = runs.start_run(brief)
    run.stage = "evidence"
    run.error = "transient"
    run.save()
    return run


def test_live_io_renews_lease_and_old_worker_cannot_spend(running, monkeypatch):
    a = runs.claim()
    now = a.lease_until - timedelta(seconds=10)
    monkeypatch.setattr(timezone, "now", lambda: now)
    with meter_run(a):
        reserve_read("youtube")
        now += timedelta(seconds=30)
        assert not runs.claim()
        now += timedelta(minutes=31)
        assert runs.claim().lease_token != a.lease_token
        with pytest.raises(MeterFailure):
            reserve_read("gemini")


def test_interrupted_step_returns_to_queue(running, monkeypatch):
    def stop(*args):
        raise KeyboardInterrupt

    monkeypatch.setattr(runs, "_work", stop)
    with pytest.raises(KeyboardInterrupt):
        runs.work_one()
    running.refresh_from_db()
    assert running.status == "queued"
    assert running.lease_token is None


def test_quota_waits_do_not_use_transient_retries(running):
    running.attempts = 2
    running.save()
    runs._failed(
        runs.claim(), runs.RunFailure("quota_deferred", True, timezone.now() + timedelta(minutes=1))
    )
    running.refresh_from_db()
    assert running.attempts == 2 and running.deferrals == 1
    running.retry_at = timezone.now()
    running.save()
    runs._failed(runs.claim(), runs.RunFailure("transient", True))
    running.refresh_from_db()
    assert running.status == "deferred" and running.attempts == 3


def test_new_model_evidence_resets_backoff_but_replay_does_not(running, settings):
    from sponsor_recommendation.pilot.evidence import observe

    settings.PILOT_SOURCE_POLICIES = {"gemini_video": {"uses": ["retrieve"], "ttl_days": 1}}
    running.attempts = 3
    running.save()
    for expected in [1, 2]:
        job = runs.claim()
        observe(job.brief, "gemini_video", "one", {"status": "clear"}, locator="test")
        runs._failed(job, runs.RunFailure("transient", True))
        running.refresh_from_db()
        assert running.status == "deferred" and running.attempts == expected
        running.retry_at = timezone.now()
        running.save()


def test_review_batch_can_expand_without_losing_skipped_ids(running, owner_client, monkeypatch):
    first, second = [
        running.brief.candidates.create(channel_id=name) for name in ("first", "second")
    ]
    second.hits.create(
        kind="problem",
        track="B",
        language="hi",
        video_id="v",
        published_on=running.cutoff,
        reviewed_on=running.cutoff,
    )
    running.evidence_target = 1
    running.save()
    monkeypatch.setattr(
        pipeline,
        "collect_candidate",
        lambda c, day: {"bucket": None, "source_refs": [], "reasons": ["insufficient_reach"]},
    )
    path = f"/portal/briefs/{running.brief_id}/"
    assert runs.work_one()
    assert runs.work_one()
    running.refresh_from_db()
    assert running.status == "complete" and not running.error
    second.refresh_from_db()
    assert second.assessment_id
    page = owner_client.get(path)
    assert b"1 of 2" in page.content and b"Collect next batch" in page.content
    assert b"0 cleared automated checks" in page.content
    assert b"1 need format or reach verification" in page.content
    assert owner_client.post(path, {"action": "more"}).status_code == 302
    assert runs.work_one()
    first.refresh_from_db()
    assert first.assessment_id


def test_reach_failure_skips_model_work(running, monkeypatch, settings):
    calls = recordings.install(settings, monkeypatch)
    original = recordings.video

    def small(vid):
        video = original(vid)
        video["statistics"]["viewCount"] = "4"
        return video

    monkeypatch.setattr(recordings, "video", small)
    c = running.brief.candidates.create(channel_id=recordings.CHANNELS[0])
    result = pipeline.collect_candidate(c, running.cutoff)
    assert result["bucket"] is None and "insufficient_reach" in result["reasons"]
    assert set(calls) == {"www.googleapis.com"}


def test_no_speech_batches_descriptions_and_preserves_holds(running, monkeypatch, settings):
    calls = recordings.install(settings, monkeypatch)
    for source in ("transcript", "audio"):
        settings.PILOT_SOURCE_POLICIES.pop(source)
    c = running.brief.candidates.create(channel_id=recordings.CHANNELS[0])
    result = pipeline.collect_candidate(c, running.cutoff)
    assert result["bucket"] is None
    assert result["coverage"]["assessable"] == 0
    assert calls.count("generativelanguage.googleapis.com") == 1
    assert len([h for h in result["proposal"]["holds"] if h["task"] == "spoken_review"]) == 5
    assert result["proposal"]["videos"][-1]["segments"][0]["start"] == 90
    count = len(calls)
    assert pipeline.collect_candidate(c, running.cutoff) == result
    assert len(calls) == count


def test_stale_dashboard_explains_resume(running, owner_client, monkeypatch):
    job = runs.claim()
    monkeypatch.setattr(timezone, "now", lambda: job.lease_until + timedelta(seconds=1))
    page = owner_client.get(f"/portal/briefs/{running.brief_id}/")
    assert b"Waiting for worker to resume" in page.content
    assert b"work_discovery" in page.content


def test_two_paid_descriptions_keep_distinct_video_ids():
    from sponsor_recommendation.pilot.judgments import sponsor_claims

    inputs = [{"id": vid, "text": "Sponsored by Acme for Acme cleanser"} for vid in ("a", "b")]
    rows = [
        dict(
            evidence_id=e["id"],
            quote=e["text"],
            advertiser="Acme",
            product="cleanser",
            scope="direct",
            promo_code=None,
            landing_url=None,
        )
        for e in inputs
    ]
    assert [
        c["evidence_id"] for c in sponsor_claims({"claims": rows, "uncertain": False}, inputs)
    ] == ["a", "b"]
