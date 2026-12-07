"""Lease one discovery page or a single channel assessment at a time."""

import json
import os
from datetime import datetime, timedelta
from email.utils import parsedate_to_datetime
from urllib.error import HTTPError
from uuid import uuid4
from zoneinfo import ZoneInfo

from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from .db_retry import retry_locked
from .discovery import buyer_queries, competitor_queries, retain_hit
from .evidence import SourceError, allowed
from .models import DiscoveryRun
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
    )
    jobs = DiscoveryRun.objects.filter(ready, brief__delivery__isnull=True)
    # Conditional UPDATE is the compare-and-swap for two pollers racing for the same job.
    for pk in jobs.order_by("updated_at", "pk").values_list("pk", flat=True)[:10]:
        token = uuid4()
        if DiscoveryRun.objects.filter(ready, pk=pk).update(
            status="running",
            lease_token=token,
            lease_until=now + timedelta(minutes=30),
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


def _collect(run):
    candidate = run.brief.candidates.filter(pk__gt=run.last_candidate_id).order_by("pk").first()
    if candidate:
        from .pipeline import collect_candidate, persist_candidate

        prepared = collect_candidate(candidate, run.cutoff)
    with transaction.atomic():
        owned = _locked(run)
        if not owned:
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
    job.attempts += 1
    job.failure_stage = job.stage
    job.error = error.kind
    job.retryable = error.retryable
    job.retry_at = error.retry_at
    now = timezone.now()
    if error.kind == "transient" and job.attempts <= 3:
        job.retry_at = now + timedelta(seconds=5 * 2 ** (job.attempts - 1))
    if job.retry_at and job.retry_at > now:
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
        header = error.headers.get("Retry-After") if error.headers else None
        if header:
            try:
                retry = (
                    now + timedelta(seconds=int(header))
                    if header.isdecimal()
                    else parsedate_to_datetime(header)
                )
                if timezone.is_aware(retry) and retry > now:
                    return RunFailure("quota_deferred", True, retry)
            except (ValueError, TypeError, OverflowError):
                pass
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
    except HTTPError as error:
        _failed(run, _http_failure(error))
    except OSError:
        _failed(run, RunFailure("transient", retryable=True))
    except (KeyError, TypeError, IndexError, ValueError):
        _failed(run, RunFailure("invalid_response", retryable=True))
    return True
