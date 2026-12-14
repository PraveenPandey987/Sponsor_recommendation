"""Lease one discovery page or a single channel assessment at a time."""

import json
import os
from datetime import datetime, timedelta
from urllib.error import HTTPError
from uuid import uuid4
from zoneinfo import ZoneInfo

from django.db import transaction
from django.db.models import Case, Count, F, Q, Value, When
from django.db.models.functions import Coalesce
from django.utils import timezone

from .db_retry import retry_locked
from .discovery import buyer_queries, competitor_queries, retain_hit
from .evidence import SourceError, allowed, retry_after
from .metering import LEASE_DURATION, MeterFailure, meter_run
from .models import Brief, DiscoveryRun
from .sources import YouTubeSource

ALGORITHM_VERSION = "youtube-v1"


class RunFailure(Exception):
    """Only safe failure codes cross from the providers into status responses."""

    def __init__(self, kind, retryable=False, retry_at=None):
        super().__init__(kind)
        self.kind = kind
        self.retryable = retryable
        self.retry_at = retry_at


def search_source():
    api_key = os.environ.get("YOUTUBE_API_KEY")
    if not api_key:
        raise RunFailure("configuration", retryable=True)
    try:
        if not allowed("youtube", "retrieve") or not allowed("youtube", "derive"):
            raise RunFailure("permission_denied", retryable=True)
    except SourceError as exc:
        raise RunFailure(exc.outcome, retryable=True) from None
    return YouTubeSource(api_key)


@retry_locked
def start_run(brief):
    if not brief.approved or hasattr(brief, "delivery"):
        raise ValueError("Discovery requires an approved, unpublished brief.")
    return DiscoveryRun.objects.get_or_create(
        brief=brief,
        revision=brief.revision,
        defaults={
            "created_at": timezone.now(),
            "cutoff": timezone.localdate(timezone=ZoneInfo("Asia/Kolkata")),
            "algorithm_version": ALGORITHM_VERSION,
        },
    )


def retry_run(run):
    # Automatic quota/backoff delays cannot be shortened with the retry button.
    changed = DiscoveryRun.objects.filter(
        pk=run.pk, status="failed", retryable=True, brief__delivery__isnull=True
    ).update(status="queued", attempts=0, retryable=False, retry_at=None, updated_at=timezone.now())
    if not changed:
        raise ValueError("This run is not ready for a manual retry.")
    run.refresh_from_db()


@retry_locked
def claim():
    now = timezone.now()
    ready = (
        Q(status="queued")
        | Q(status="running", lease_until__lte=now)
        | Q(status="deferred", retry_at__lte=now)
        # A worker predating video rechecks can finish a batch without consuming the request.
        | Q(
            status="complete",
            stage="awaiting_review",
            video_recheck__isnull=False,
            lease_token=None,
        )
    )
    jobs = DiscoveryRun.objects.filter(ready, brief__delivery__isnull=True)
    # Conditional UPDATE is the compare-and-swap for two pollers racing for the same job.
    for pk in jobs.order_by("updated_at", "pk").values_list("pk", flat=True)[:10]:
        token = uuid4()
        if DiscoveryRun.objects.filter(ready, pk=pk).update(
            status="running",
            stage=Case(
                When(video_recheck__isnull=False, then=Value("evidence")), default=F("stage")
            ),
            first_claimed_at=Coalesce("first_claimed_at", now),
            lease_token=token,
            lease_until=now + LEASE_DURATION,
            updated_at=now,
        ):
            return DiscoveryRun.objects.select_related("brief").get(pk=pk, lease_token=token)
    return None


def _locked(run):
    return (
        DiscoveryRun.objects.select_for_update()
        .filter(
            pk=run.pk, status="running", lease_token=run.lease_token, lease_until__gt=timezone.now()
        )
        .first()
    )


def _release(job):
    job.lease_token = job.lease_until = None
    job.save()


def _advance(job):
    job.status = "complete" if job.stage == "awaiting_review" else "queued"
    job.retryable = False
    job.retry_at = None
    job.attempts = 0
    job.error = job.failure_stage = ""
    _release(job)


def _queries(brief):
    payload = brief.payload()
    return [*competitor_queries(payload), *buyer_queries(payload)]


@transaction.atomic
def commit_page(run, records, next_token):
    owned = _locked(run)
    if not owned:
        return False
    queries = _queries(run.brief)
    for record in records:
        retain_hit(run.brief, queries[owned.query_index], record)
    owned.page_token = next_token or ""
    if not owned.page_token:
        owned.query_index += 1
        if owned.query_index >= len(queries):
            owned.stage = "evidence"
    _advance(owned)
    return True


@transaction.atomic
def next_batch(run):
    brief = Brief.objects.select_for_update().get(pk=run.brief_id)
    if hasattr(brief, "delivery") or not brief.candidates.filter(assessment=None).exists():
        raise ValueError("No further collection is available.")
    assessed = brief.candidates.exclude(assessment=None).count()
    changed = DiscoveryRun.objects.filter(
        pk=run.pk,
        status="complete",
        stage="awaiting_review",
        evidence_target=run.evidence_target,
        video_recheck=None,
    ).update(
        status="queued", stage="evidence", evidence_target=assessed + 10, updated_at=timezone.now()
    )
    if not changed:
        raise ValueError("Collection is already in progress.")


def next_candidate(run):
    pool = run.brief.candidates
    if pool.exclude(assessment=None).count() >= run.evidence_target:
        return None
    # A primary-key cursor would omit earlier IDs after a higher-priority hit.
    return (
        pool.filter(assessment=None)
        .annotate(
            relevant_hits=Count(
                "hits__video_id", filter=Q(hits__kind__in=["problem", "rival"]), distinct=True
            ),
            videos=Count("hits__video_id", distinct=True),
        )
        .order_by("-relevant_hits", "-videos", "pk")
        .first()
    )


def _collect(run):
    if run.video_recheck_id:
        candidate = run.brief.candidates.filter(
            assessment_id=run.video_recheck_id, assessment__reviews=None
        ).first()
    else:
        candidate = next_candidate(run)
    if candidate:
        from .pipeline import collect_candidate, persist_candidate

        prepared = collect_candidate(candidate, run.cutoff)
    with transaction.atomic():
        owned = _locked(run)
        if not owned:
            return
        if owned.video_recheck_id:
            if candidate:
                current = owned.brief.candidates.select_for_update().get(pk=candidate.pk)
                if (
                    current.assessment_id == owned.video_recheck_id
                    and not current.assessment.reviews.exists()
                    and not hasattr(owned.brief, "delivery")
                ):
                    persist_candidate(current, run.cutoff, prepared)
            owned.video_recheck = None
            owned.stage = "awaiting_review"
            _advance(owned)
            return
        if candidate:
            persist_candidate(candidate, run.cutoff, prepared)
            owned.last_candidate_id = candidate.pk
        else:
            owned.stage = "awaiting_review"
        _advance(owned)


@transaction.atomic
def _failed(run, error):
    job = _locked(run)
    if not job:
        return
    # The claimed instance retains its start time, while the database lease is renewed
    # during provider calls. Only newly saved judgments advance the retry checkpoint.
    if (
        job.attempts
        and job.stage == "evidence"
        and job.brief.observations.filter(
            source__in=("gemini_video", "gemini"), observed_at__gt=run.updated_at
        ).exists()
    ):
        job.attempts = 0
    if error.kind == "transient":
        job.attempts += 1
    job.failure_stage = job.stage
    job.error = error.kind
    job.retryable = error.retryable
    job.retry_at = error.retry_at
    now = timezone.now()
    if error.kind == "transient" and job.attempts <= 3:
        job.retry_at = now + timedelta(seconds=5 * 2 ** (job.attempts - 1))
    if job.retry_at and job.retry_at > now:
        job.deferrals += 1
        job.status = "deferred"
    else:
        job.status = "failed"
        job.retry_at = None
    _release(job)


def _http_failure(error):
    if error.code >= 500:
        return RunFailure("transient", retryable=True)
    reason = ""
    if error.code == 403:
        try:
            reason = json.loads(error.read())["error"]["errors"][0]["reason"]
        except (KeyError, ValueError, TypeError, IndexError):
            pass
    if error.code == 429 or reason in ("quotaExceeded", "dailyLimitExceeded", "rateLimitExceeded"):
        now = timezone.now()
        retry = retry_after(error.headers)
        if retry:
            return RunFailure("quota_deferred", True, retry)
        pacific = ZoneInfo("America/Los_Angeles")
        tomorrow = now.astimezone(pacific).date() + timedelta(days=1)
        return RunFailure(
            "quota_deferred", True, datetime.combine(tomorrow, datetime.min.time(), pacific)
        )
    return RunFailure("permission_denied" if error.code in (401, 403) else "provider_request")


def work_one(source=None):
    run = claim()
    if not run:
        return False
    try:
        with meter_run(run):
            _work(run, source)
    except KeyboardInterrupt:
        DiscoveryRun.objects.filter(
            pk=run.pk, lease_token=run.lease_token, status="running"
        ).update(status="queued", lease_token=None, lease_until=None, updated_at=timezone.now())
        raise
    return True


def _work(run, source):
    try:
        if run.revision != run.brief.revision or run.algorithm_version != ALGORITHM_VERSION:
            raise RunFailure("revision_changed")
        if run.stage == "discovery":
            query = _queries(run.brief)[run.query_index]
            records, token = (source or search_source()).search_page(
                query.text, query.language, run.page_token or None
            )
            if token and token == run.page_token:
                raise RunFailure("repeated_cursor")
            commit_page(run, records, token)
        else:
            _collect(run)
    except RunFailure as error:
        _failed(run, error)
    except MeterFailure as error:
        _failed(run, RunFailure(str(error), retryable=True))
    except HTTPError as error:
        _failed(run, _http_failure(error))
    except OSError:
        _failed(run, RunFailure("transient", retryable=True))
    except (KeyError, TypeError, IndexError, ValueError):
        _failed(run, RunFailure("invalid_response", retryable=True))
