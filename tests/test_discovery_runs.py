from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from threading import Barrier

import pytest
from django.core.management import call_command
from django.db import close_old_connections, connections
from django.test import Client
from django.utils import timezone

from sponsor_recommendation.pilot.models import Brief, DiscoveryHit
from sponsor_recommendation.pilot.sources import YouTubeSource


@pytest.fixture
def campaign(owner_client, brief_data):
    pk = owner_client.post("/api/briefs/", brief_data, content_type="application/json").json()["id"]
    owner_client.post(f"/api/briefs/{pk}/approve/", {}, content_type="application/json")
    return Brief.objects.get(pk=pk)


def api(brief):
    return f"/api/briefs/{brief.pk}/runs/"


@pytest.mark.django_db(transaction=True)
def test_two_start_requests_queue_one_run(campaign, monkeypatch):
    def forbidden(*args, **kwargs):
        pytest.fail("A web request called the provider")

    monkeypatch.setattr(YouTubeSource, "fetch", forbidden)
    clients = [Client(), Client()]
    for c in clients:
        c.force_login(campaign.owner)
    gate = Barrier(2)

    def start(c):
        close_old_connections()
        try:
            gate.wait(timeout=10)
            r = c.post(api(campaign))
            assert r.status_code in (200, 201)
            return r.json()
        finally:
            connections.close_all()

    with ThreadPoolExecutor(max_workers=2) as pool:
        a, b = pool.map(start, clients)
    assert a["id"] == b["id"]
    assert a["status"] == b["status"] == "queued"
    assert campaign.runs.count() == 1


@pytest.mark.django_db
def test_empty_results_are_ready_for_review_not_automatic_delivery(
    campaign, owner_client, monkeypatch
):
    from sponsor_recommendation.pilot.runs import work_one

    class Empty:
        def search_page(self, *args):
            return [], None

    owner_client.post(api(campaign))
    for _ in range(5):
        assert work_one(Empty())
    assert not work_one(Empty())
    campaign.refresh_from_db()
    assert owner_client.get(api(campaign)).json()["stage"] == "awaiting_review"
    assert not hasattr(campaign, "delivery")


@pytest.mark.django_db
def test_transient_failure_retries_stop_and_persist_safe_code(campaign, owner_client, monkeypatch):
    from sponsor_recommendation.pilot.runs import work_one

    class Broken:
        def search_page(self, *args):
            raise OSError("fixture secret")

    now = [timezone.now()]
    monkeypatch.setattr(timezone, "now", lambda: now[0])
    owner_client.post(api(campaign))
    for delay in (5, 10, 20):
        assert work_one(Broken())
        assert not work_one(Broken())
        now[0] += timedelta(seconds=delay)
    assert work_one(Broken())
    assert not work_one(Broken())
    status = owner_client.get(api(campaign)).json()
    assert status["status"] == "failed" and status["retryable"]
    assert "fixture secret" not in str(status)


@pytest.mark.django_db
def test_page_commit_is_atomic(campaign, owner_client):
    from sponsor_recommendation.pilot.runs import work_one

    class Broken:
        def search_page(self, *args):
            good = {"channel_id": "C", "video_id": "V", "published_on": "2026-01-01", "title": "OK"}
            return [good, {"channel_id": "B"}], "cursor"

    owner_client.post(api(campaign))
    assert work_one(Broken())
    assert not campaign.candidates.exists()
    assert campaign.runs.get().page_token == ""


@pytest.mark.django_db
def test_only_owner_can_start_or_read_approved_runs(campaign, owner_client, django_user_model):
    draft = Brief.objects.create(
        owner=campaign.owner, brand="draft", cohort="established", niche="x", details={}
    )
    assert owner_client.post(api(draft)).status_code == 409
    data = owner_client.post(api(campaign)).json()
    url = f"/api/runs/{data['id']}/"
    assert owner_client.get(url).json() == data
    owner_client.force_login(django_user_model.objects.create_user(username="other"))
    assert owner_client.post(api(campaign)).status_code == 404
    assert owner_client.get(url).status_code == 404
    assert owner_client.post(url + "retry/").status_code == 404
    assert not draft.runs.exists()


@pytest.mark.django_db(transaction=True)
def test_page_checkpoint_failure_retry_and_duplicate_discovery(owner_client, campaign, monkeypatch):
    from sponsor_recommendation.pilot.runs import RunFailure, work_one

    visits = []
    hit = {
        "video_id": "v1",
        "channel_id": "C",
        "title": "private title",
        "published_on": "2026-03-01",
    }

    class Provider:
        def search_page(self, query, language, page_token):
            assert not connections["default"].in_atomic_block
            visits.append((query, page_token))
            if page_token is None:
                return [hit], "next"
            if len(visits) == 2:
                raise RunFailure("configuration", retryable=True)
            return [hit], None

    started = owner_client.post(api(campaign)).json()
    assert work_one(Provider())
    assert campaign.runs.get().page_token == "next"
    assert work_one(Provider())
    status = owner_client.get(api(campaign)).json()
    assert status["failure_stage"] == "discovery" and status["retryable"]
    assert "private title" not in str(status)
    assert owner_client.post(f"/api/runs/{started['id']}/retry/").json()["id"] == started["id"]
    assert work_one(Provider())
    assert visits == [("R", None), ("R", "next"), ("R", "next")]
    assert DiscoveryHit.objects.count() == 1 and campaign.runs.count() == 1
    assert campaign.runs.get().query_index == 1


@pytest.mark.django_db
def test_reclaimed_lease_cannot_be_overwritten(owner_client, campaign, monkeypatch):
    from sponsor_recommendation.pilot.runs import claim, commit_page

    now = [datetime(2026, 6, 30, 20, tzinfo=UTC)]
    monkeypatch.setattr(timezone, "now", lambda: now[0])
    owner_client.post(api(campaign))
    a = claim()
    assert claim() is None
    now[0] = a.lease_until + timedelta(days=1)
    b = claim()
    assert a.pk == b.pk and a.lease_token != b.lease_token
    assert commit_page(b, [], "fresh")
    assert not commit_page(a, [{"channel_id": "stale"}], "stale")
    run = campaign.runs.get()
    assert run.page_token == "fresh" and run.cutoff.isoformat() == "2026-07-01"
    assert run.revision == campaign.revision and run.algorithm_version
    assert not campaign.candidates.exists()


@pytest.mark.django_db
def test_quota_waits_until_reset_and_permission_failure_is_terminal(
    campaign, owner_client, monkeypatch
):
    from sponsor_recommendation.pilot.runs import RunFailure, work_one

    now = [timezone.now()]
    reset = now[0] + timedelta(minutes=5)
    monkeypatch.setattr(timezone, "now", lambda: now[0])

    class Provider:
        def search_page(self, *args):
            if now[0] < reset:
                raise RunFailure("quota_deferred", retryable=True, retry_at=reset)
            raise RunFailure("permission_denied")

    rid = owner_client.post(api(campaign)).json()["id"]
    assert work_one(Provider())
    assert not work_one(Provider())
    assert owner_client.post(f"/api/runs/{rid}/retry/").status_code == 409
    now[0] = reset
    assert work_one(Provider())
    assert not work_one(Provider())
    data = owner_client.get(api(campaign)).json()
    assert data["error"] == "permission_denied" and not data["retryable"]
    assert owner_client.post(f"/api/runs/{rid}/retry/").status_code == 409


@pytest.mark.django_db(transaction=True)
def test_missing_credentials_are_a_safe_failure(owner_client, campaign, monkeypatch):
    monkeypatch.delenv("YOUTUBE_API_KEY", raising=False)
    owner_client.post(api(campaign))
    call_command("work_discovery", once=True)
    assert owner_client.get(api(campaign)).json()["error"] == "configuration"
