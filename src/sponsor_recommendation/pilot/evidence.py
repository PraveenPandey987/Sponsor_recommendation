"""Scoped, expiring observations shared by live and replay transports."""

import hashlib
import json
import logging
import os
from datetime import timedelta
from email.utils import parsedate_to_datetime
from urllib import request
from urllib.error import HTTPError

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from .metering import record_response, reserve_read
from .models import Brief, CardReview, Qualification, Slot, SourceObservation

log = logging.getLogger(__name__)


class SourceError(Exception):
    def __init__(self, source, stage, outcome, retry_at=None):
        self.source = source
        self.stage = stage
        self.outcome = outcome
        self.retry_at = retry_at
        super().__init__(f"{source} {stage} {outcome}")


def policy(source):
    policies = getattr(settings, "PILOT_SOURCE_POLICIES", None)
    if policies is None:
        try:
            policies = json.loads(os.getenv("PILOT_SOURCE_POLICIES", "{}"))
        except ValueError:
            raise SourceError(source, "policy", "configuration") from None
    entry = policies.get(source, {}) if isinstance(policies, dict) else {}
    if not isinstance(entry, dict) or not isinstance(entry.get("uses", []), list):
        raise SourceError(source, "policy", "configuration")
    return entry


def allowed(source, use):
    return use in policy(source).get("uses", [])


def observe(brief, source, external_id, payload, *, locator, language="", outcome="complete"):
    rules = policy(source)
    if not allowed(source, "retrieve"):
        raise SourceError(source, "retrieve", "permission_denied")
    ttl = rules.get("ttl_days")
    if type(ttl) is not int or not 1 <= ttl <= 36500:
        raise SourceError(source, "policy", "configuration")
    now = timezone.now()
    values = {
        "outcome": outcome,
        "uses": rules["uses"],
        "language": language,
        "locator": locator,
        "payload": payload,
    }
    revision = hashlib.sha256(
        json.dumps([values, ttl], sort_keys=True, allow_nan=False).encode()
    ).hexdigest()
    row, _ = SourceObservation.objects.get_or_create(
        brief=brief,
        source=source,
        external_id=external_id,
        revision=revision,
        defaults={**values, "observed_at": now, "expires_at": now + timedelta(days=ttl)},
    )
    if row.removed_at or row.expires_at <= now:
        raise SourceError(source, "observe", "unavailable")
    return row


def permitted_refs(refs, use):
    if not refs:
        return True
    observations = SourceObservation.objects.filter(pk__in=refs).defer("payload")
    return len(observations) == len(set(refs)) and all(obs.permits(use) for obs in observations)


def displayable(data):
    return not data.get("unavailable") and permitted_refs(data.get("source_refs"), "display")


def project(document, use="display"):
    """Redact linked fields on access, including before the scheduled purge runs."""
    if isinstance(document, list):
        return [project(value, use) for value in document]
    if isinstance(document, dict):
        if not permitted_refs(document.get("source_refs"), use):
            return {"unavailable": True}
        return {k: project(v, use) for k, v in document.items()}
    return document


def retry_after(headers):
    header = headers.get("Retry-After", "") if headers else ""
    now = timezone.now()
    try:
        reset = (
            now + timedelta(seconds=int(header))
            if header.isdecimal()
            else parsedate_to_datetime(header)
        )
        if timezone.is_aware(reset) and reset > now:
            return reset
    except (ValueError, TypeError, OverflowError):
        pass
    return None


def _http_failure(error):
    if error.code == 404:
        return "missing"
    if error.code == 429:
        return "quota_deferred"
    if error.code == 403:
        try:
            reason = json.loads(error.read()).get("error", {}).get("errors", [{}])[0].get("reason")
        except (ValueError, TypeError, AttributeError, IndexError, KeyError):
            reason = None
        if reason == "commentsDisabled":
            return "disabled"
        if reason in {
            "quotaExceeded",
            "rateLimitExceeded",
            "dailyLimitExceeded",
            "userRateLimitExceeded",
        }:
            return "quota_deferred"
    if error.code in (401, 403):
        return "permission_denied"
    return "transient" if error.code >= 500 or error.code == 408 else "unavailable"


def fetch_json(source, stage, url, *, opener=None, headers=None, body=None, text=False):
    if not allowed(source, "retrieve"):
        raise SourceError(source, stage, "permission_denied")
    req = request.Request(url, headers=headers or {}, data=body)
    retry_at = None
    reserve_read(source)
    try:
        with (opener or request.urlopen)(req, timeout=20) as response:
            data = response.read().decode("utf-8-sig") if text else json.load(response)
        record_response(source, data)
        return data
    except HTTPError as error:
        outcome = _http_failure(error)
        if outcome == "quota_deferred":
            retry_at = retry_after(error.headers) or timezone.now() + timedelta(hours=1)
    except (OSError, ValueError):
        outcome = "transient"
    failure = SourceError(source, stage, outcome, retry_at)
    if source == "sponsorblock" and outcome == "missing":
        log.debug("No SponsorBlock interval returned.")
    else:
        log.warning("Evidence request failed: %s", failure)
    raise failure


@transaction.atomic
def remove_observations(brief_id, keys):
    Brief.objects.select_for_update().get(pk=brief_id)
    active = SourceObservation.objects.filter(brief_id=brief_id, removed_at__isnull=True)
    removed = set(keys)
    # Each derived record points only to its already persisted parent observations.
    for pk, refs in active.order_by("pk").values_list("pk", "payload__source_refs"):
        if isinstance(refs, list) and removed.intersection(refs):
            removed.add(pk)
    if not removed:
        return
    active.filter(pk__in=removed).update(payload=None, removed_at=timezone.now())
    from django.db.models import Q

    from .models import ReferenceExample

    ReferenceExample.objects.filter(Q(source_id__in=removed) | Q(video_id__in=removed)).delete()
    # Keep the original attribution records while removing materialized source content.
    for assessment in Qualification.objects.select_for_update().filter(
        candidate__brief_id=brief_id
    ):
        if not removed.intersection(assessment.result.get("source_refs", [])):
            continue
        assessment.result = {"unavailable": True, "bucket": None, "reasons": ["source_unavailable"]}
        assessment.save(update_fields=["result"])
        CardReview.objects.filter(assessment=assessment).update(decision={"unavailable": True})
    for slot in Slot.objects.select_for_update().filter(delivery__brief_id=brief_id):
        if removed.intersection(slot.evidence.get("source_refs", [])):
            slot.evidence = {"unavailable": True}
            slot.save(update_fields=["evidence"])
