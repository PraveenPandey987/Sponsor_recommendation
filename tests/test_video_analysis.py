import json
from datetime import date
from urllib.error import HTTPError

import pytest

from contracts.e6 import recordings
from sponsor_recommendation.pilot import pipeline
from sponsor_recommendation.pilot.evidence import project
from sponsor_recommendation.pilot.models import Candidate
from sponsor_recommendation.pilot.review import sources

pytestmark = pytest.mark.django_db
CUTOFF = date(2026, 7, 1)


@pytest.fixture
def setup(owner_client, brief_data, settings, monkeypatch):
    pk = owner_client.post("/api/briefs/", brief_data, content_type="application/json").json()["id"]
    owner_client.post(f"/api/briefs/{pk}/approve/", {}, content_type="application/json")
    c = Candidate.objects.create(brief_id=pk, channel_id=recordings.CHANNELS[0])
    recordings.install(settings, monkeypatch)
    for source in ("transcript", "audio"):
        settings.PILOT_SOURCE_POLICIES.pop(source)
    settings.PILOT_SOURCE_POLICIES["gemini_video"] = {
        "uses": ["retrieve", "derive", "display"],
        "ttl_days": 30,
    }
    requests = []
    original = recordings.model_response

    def respond(request):
        parts = json.loads(request.data)["contents"][0]["parts"]
        if "fileData" not in parts[0]:
            return original(request)
        requests.append(parts[0])
        result = respond.answer(parts[0])
        return {
            "candidates": [{"content": {"parts": [{"text": json.dumps(result)}]}}],
            "modelVersion": "gemini-recorded-flash",
            "usageMetadata": {
                "totalTokenCount": 500,
                "promptTokensDetails": [{"modality": respond.modality, "tokenCount": 100}],
            },
        }

    respond.modality = "VIDEO"
    respond.answer = lambda part: disclosure() if "videoMetadata" in part else clear()
    monkeypatch.setattr(recordings, "model_response", respond)
    return c, requests, respond


def clear():
    return {"status": "clear", "language": "hi", "complete": True, "claims": []}


def disclosure():
    return {
        **clear(),
        "status": "paid",
        "claims": [
            {
                "start": 94,
                "end": 103,
                "quote": "Acme sponsored this video for Acme cleanser.",
                "advertiser": "Acme",
                "product": "cleanser",
                "scope": "direct",
            }
        ],
    }


def test_segment_and_whole_video_are_traceable(setup, settings):
    c, requests, _ = setup
    result = pipeline.collect_candidate(c, CUTOFF)
    assert len(requests) == 5
    assert requests[-1]["videoMetadata"] == {"startOffset": "90s", "endOffset": "150s"}
    vid = recordings.video_id(c.channel_id, 0)
    assert requests[-1]["fileData"]["fileUri"] == "https://www.youtube.com/watch?v=" + vid
    assert "videoMetadata" not in requests[0]
    assert result["bucket"] == 1 and result["coverage"]["assessable"] == 5
    (placement,) = result["coverage"]["videos"][0]["placements"]
    assert (
        placement["timestamp"] == 94 and placement["extractor"]["model"] == "gemini-recorded-flash"
    )
    record = pipeline.persist_candidate(c, CUTOFF, result)
    assert f"https://www.youtube.com/watch?v={vid}&t=94" in sources(record, vid)["links"]
    assert pipeline.collect_candidate(c, CUTOFF) == result and len(requests) == 5
    settings.PILOT_SOURCE_POLICIES.pop("gemini_video")
    assert project(result) == {"unavailable": True}


def test_unmarked_video_can_supply_a_dated_claim(setup):
    c, _, transport = setup
    transport.answer = lambda part: clear() if "videoMetadata" in part else disclosure()
    result = pipeline.collect_candidate(c, CUTOFF)
    assert result["bucket"] == 1
    assert not result["coverage"]["videos"][0]["assessable"]
    assert result["coverage"]["videos"][1]["placements"][0]["timestamp"] == 94


def test_available_transcripts_take_priority_over_video_requests(setup, settings):
    c, requests, _ = setup
    settings.PILOT_SOURCE_POLICIES["transcript"] = settings.PILOT_SOURCE_POLICIES["youtube"]
    result = pipeline.collect_candidate(c, CUTOFF)
    assert result["bucket"] == 1 and not requests


def test_text_only_response_cannot_count_as_a_video_review(setup):
    c, _, transport = setup
    transport.modality = "TEXT"
    result = pipeline.collect_candidate(c, CUTOFF)
    assert result["coverage"]["assessable"] == 0
    assert any(h["reason"] == "missing_video_input" for h in result["proposal"]["holds"])


def test_links_start_before_fractional_disclosure(setup):
    c, _, transport = setup
    claim = disclosure()
    claim["claims"][0]["start"] = 94.8
    transport.answer = lambda part: claim if "videoMetadata" in part else clear()
    record = pipeline.persist_candidate(c, CUTOFF, pipeline.collect_candidate(c, CUTOFF))
    vid = recordings.video_id(c.channel_id, 0)
    assert sources(record, vid)["placements"][0]["url"].endswith("&t=94")
    assert sources(record, vid)["placements"][0]["timestamp"] == 94.8


@pytest.mark.parametrize(
    "problem", ["blocked", "invalid_time", "uncertain", "partial", "uncited", "missing_audio"]
)
def test_unsupported_video_never_supplies_coverage(setup, problem):
    c, _, transport = setup

    def answer(part):
        if problem == "blocked":
            raise HTTPError("https://example.org", 400, "Unavailable", {}, None)
        if problem == "uncertain":
            return {**clear(), "status": "uncertain"}
        if problem == "partial":
            return {**clear(), "complete": False}
        if problem == "missing_audio":
            return {**clear(), "language": ""}
        result = disclosure()
        if problem == "invalid_time":
            result["claims"][0]["end"] = 501
        else:
            result["claims"][0]["advertiser"] = "Invented"
        return result

    transport.answer = answer
    result = pipeline.collect_candidate(c, CUTOFF)
    assert result["coverage"]["assessable"] == 0 and result["bucket"] is None
    assert any(h["task"] == "video" for h in result["proposal"]["holds"])


def test_reviewer_can_recheck_a_previous_batch_once(
    setup, settings, owner_client, django_user_model
):
    from sponsor_recommendation.pilot.runs import start_run, work_one

    c, requests, _ = setup
    policy = settings.PILOT_SOURCE_POLICIES.pop("gemini_video")
    old = pipeline.persist_candidate(c, CUTOFF, pipeline.collect_candidate(c, CUTOFF))
    settings.PILOT_SOURCE_POLICIES["gemini_video"] = policy
    run, _ = start_run(c.brief)
    run.status = "complete"
    run.stage = "awaiting_review"
    run.cutoff = CUTOFF
    run.save()
    url = f"/portal/reviews/{old.pk}/"
    assert owner_client.post(url, {"action": "video_recheck"}).status_code == 404
    owner_client.force_login(django_user_model.objects.create_user(username="staff", is_staff=True))
    assert b"Recheck with Gemini" in owner_client.get(url).content
    assert owner_client.post(url, {"action": "video_recheck"}).status_code == 302
    assert owner_client.post(url, {"action": "video_recheck"}).status_code == 302
    assert b"Video recheck queued" in owner_client.get(url).content
    assert requests == []
    assert work_one()
    run.refresh_from_db()
    c.refresh_from_db()
    assert run.status == "complete" and run.stage == "awaiting_review"
    assert c.assessment_id != old.pk and c.assessment.result["bucket"] == 1
    assert owner_client.get(url).status_code == 409
    card = owner_client.get(f"/portal/reviews/{c.assessment_id}/")
    assert b"Gemini speech review" in card.content and b"94s" in card.content


def test_stranded_video_recheck_resumes_once(setup, settings, owner_client, django_user_model):
    from sponsor_recommendation.pilot.dashboard import _progress
    from sponsor_recommendation.pilot.runs import next_batch, start_run, work_one

    c, requests, _ = setup
    policy = settings.PILOT_SOURCE_POLICIES.pop("gemini_video")
    old = pipeline.persist_candidate(c, CUTOFF, pipeline.collect_candidate(c, CUTOFF))
    settings.PILOT_SOURCE_POLICIES["gemini_video"] = policy
    run, _ = start_run(c.brief)
    run.status, run.stage, run.cutoff = "complete", "awaiting_review", CUTOFF
    run.video_recheck = old
    run.save()
    Candidate.objects.create(brief=c.brief, channel_id=recordings.CHANNELS[1])
    assert not _progress(c.brief, run)["more"]
    with pytest.raises(ValueError):
        next_batch(run)
    url = f"/portal/reviews/{old.pk}/"
    owner_client.force_login(django_user_model.objects.create_user(username="staff", is_staff=True))
    page = owner_client.get(url).content
    assert b"Video recheck queued" in page and b"Recheck with Gemini" not in page
    assert work_one() and not work_one()
    c.refresh_from_db()
    run.refresh_from_db()
    assert len(requests) == 5 and c.assessment_id != old.pk
    assert run.status == "complete" and run.video_recheck_id is None
    assert (
        owner_client.get(url, HTTP_ACCEPT="application/json").json()["current"] == c.assessment_id
    )


def test_recheck_progress_is_scoped_to_reviewer_and_sample(setup, owner_client, django_user_model):
    from django.utils import timezone

    from sponsor_recommendation.pilot.runs import claim, start_run

    c, _, _ = setup
    old = pipeline.persist_candidate(c, CUTOFF, pipeline.collect_candidate(c, CUTOFF))
    run, _ = start_run(c.brief)
    run.stage, run.cutoff, run.video_recheck = "evidence", CUTOFF, old
    run.save()
    url = f"/portal/reviews/{old.pk}/"
    assert owner_client.get(url, HTTP_ACCEPT="application/json").status_code == 404
    owner_client.force_login(django_user_model.objects.create_user(username="staff", is_staff=True))
    assert claim().pk == run.pk
    message = owner_client.get(url, HTTP_ACCEPT="application/json").json()["message"]
    assert "running" in message and "5 of 5" in message
    assert "remaining evidence" in message
    run.status, run.error, run.retry_at = "deferred", "quota_deferred", timezone.now()
    run.save()
    deferred = owner_client.get(url, HTTP_ACCEPT="application/json").json()
    assert deferred["poll"] and "quota" in deferred["message"] and "IST" in deferred["message"]
    run.status, run.error = "failed", "budget_exhausted"
    run.save()
    assert b"budget" in owner_client.get(url).content


def test_quota_defers_the_run(setup):
    from sponsor_recommendation.pilot.runs import start_run, work_one

    c, _, transport = setup

    def quota(_):
        raise HTTPError(
            "https://example.org", 429, "Too many requests", {"Retry-After": "120"}, None
        )

    transport.answer = quota
    run, _ = start_run(c.brief)
    run.cutoff = CUTOFF
    run.stage = "evidence"
    run.save()
    assert work_one()
    run.refresh_from_db()
    assert run.status == "deferred" and run.error == "quota_deferred"
    assert not work_one()
    c.refresh_from_db()
    assert c.assessment_id is None


def test_recheck_opens_new_assessment_in_browser(
    live_server, setup, settings, owner_client, django_user_model
):
    from concurrent.futures import ThreadPoolExecutor

    from django.db import connections
    from playwright.sync_api import expect, sync_playwright

    from sponsor_recommendation.pilot.runs import start_run, work_one

    c, requests, _ = setup
    policy = settings.PILOT_SOURCE_POLICIES.pop("gemini_video")
    old = pipeline.persist_candidate(c, CUTOFF, pipeline.collect_candidate(c, CUTOFF))
    settings.PILOT_SOURCE_POLICIES["gemini_video"] = policy
    run, _ = start_run(c.brief)
    run.status, run.stage, run.cutoff = "complete", "awaiting_review", CUTOFF
    run.save()
    owner_client.force_login(django_user_model.objects.create_user(username="staff", is_staff=True))
    cookie = settings.SESSION_COOKIE_NAME

    def run_worker():
        try:
            assert work_one()
            c.refresh_from_db()
            assert c.assessment_id != old.pk
        finally:
            connections.close_all()

    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel="chrome")
        page = browser.new_page()
        errors = []
        page.on("pageerror", lambda exc: errors.append(str(exc)))
        page.context.add_cookies(
            [{"name": cookie, "value": owner_client.cookies[cookie].value, "url": live_server.url}]
        )
        page.goto(f"{live_server.url}/portal/reviews/{old.pk}/")
        page.get_by_role("button", name="Recheck with Gemini").click()
        expect(page.get_by_role("status")).to_contain_text("Video recheck queued")
        with ThreadPoolExecutor(max_workers=1) as executor:
            executor.submit(run_worker).result()
        expect(page).to_have_url(
            f"{live_server.url}/portal/reviews/{c.assessment_id}/", timeout=12000
        )
        expect(page.locator("h3").first).to_contain_text("Gemini speech review")
        assert not errors and len(requests) == 5
        browser.close()
