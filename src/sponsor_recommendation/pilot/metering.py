"""Reserve provider attempts before dispatch, including attempts interrupted by a restart."""

import json
import os
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import timedelta

from django.conf import settings
from django.db import transaction
from django.db.models import F, Sum
from django.utils import timezone

from .db_retry import retry_locked
from .models import Brief, DiscoveryRun, SourceUsage

_scope = ContextVar("discovery_meter", default=None)
_lease = ContextVar("worker_lease", default=None)
LEASE_DURATION = timedelta(minutes=3)


class MeterFailure(Exception):
    """Worker-visible reason a provider request cannot start."""


@contextmanager
def meter_run(run):
    token = _lease.set(run.lease_token)
    try:
        with meter_brief(run.brief_id, run.pk):
            yield
    finally:
        _lease.reset(token)


@contextmanager
def meter_brief(brief_id, run_id=None):
    token = _scope.set({"brief_id": brief_id, "run_id": run_id})
    try:
        yield
    finally:
        _scope.reset(token)


def read_budgets():
    try:
        budgets = getattr(settings, "PILOT_READ_BUDGETS", None)
        if budgets is None:
            budgets = json.loads(os.environ.get("PILOT_READ_BUDGETS", "{}"))
        if not isinstance(budgets, dict) or any(
            type(n) is not int or n < 0 for n in budgets.values()
        ):
            raise ValueError
        return budgets
    except (TypeError, ValueError):
        raise MeterFailure("configuration") from None


@retry_locked
@transaction.atomic
def _reserve(scope, source):
    budget = read_budgets().get(source)
    # A brief lock serializes reservations across all revisions and worker leases.
    Brief.objects.select_for_update().get(pk=scope["brief_id"])
    if scope["run_id"] and _lease.get():
        now = timezone.now()
        owned = DiscoveryRun.objects.filter(
            pk=scope["run_id"], status="running", lease_token=_lease.get(), lease_until__gt=now
        )
        if not owned.update(lease_until=now + LEASE_DURATION, updated_at=now):
            raise MeterFailure("lease_expired")
    if budget is not None:
        used = (
            SourceUsage.objects.filter(brief_id=scope["brief_id"], source=source).aggregate(
                total=Sum("reads")
            )["total"]
            or 0
        )
        if used >= budget:
            raise MeterFailure("budget_exhausted")
    usage, _ = SourceUsage.objects.get_or_create(**scope, source=source)
    SourceUsage.objects.filter(pk=usage.pk).update(reads=F("reads") + 1)


def reserve_read(source):
    if scope := _scope.get():
        _reserve(scope, source)


def cache_hit(source):
    if scope := _scope.get():
        row, _ = SourceUsage.objects.get_or_create(**scope, source=source)
        SourceUsage.objects.filter(pk=row.pk).update(cache_hits=F("cache_hits") + 1)


def record_response(source, data):
    scope = _scope.get()
    if not scope:
        return
    items = data.get("items") if isinstance(data, dict) else data
    records = len(items) if isinstance(items, list) else 1
    updates = {"records": F("records") + records}
    if source == "gemini" and isinstance(data, dict):
        usage = data.get("usageMetadata")
        count = usage.get("totalTokenCount") if isinstance(usage, dict) else None
        if type(count) is int and count >= 0:
            updates.update(tokens=F("tokens") + count, metered_responses=F("metered_responses") + 1)
    SourceUsage.objects.filter(**scope, source=source).update(**updates)
