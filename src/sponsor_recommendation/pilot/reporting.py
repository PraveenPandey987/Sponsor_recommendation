"""Reconcile the enrollment register with the original slots and distinct creator sends."""

from collections import Counter

from django.db.models import Q
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, render
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET, require_POST

from .diagnostics import diagnostic_row, expansion
from .models import Brief, CardView, Slot
from .outcomes import brand_outcome, observation_time, slot_facts
from .review_views import json_object
from .views import authenticated


def ratio(numerator, denominator):
    return {
        "numerator": numerator,
        "denominator": denominator,
        "rate": numerator / denominator if denominator else None,
    }


def cohort_summary(counts):
    return {
        "coverage": ratio(counts["delivered"], counts["enrolled"]),
        "pass_rate": ratio(counts["passed"], counts["delivered"]),
    }


def slot_summary(counts):
    return {
        "all_requests_per_slot": ratio(counts["all"], counts["slots"]),
        "true_requests_per_slot": ratio(counts["true"], counts["slots"]),
        "views": counts["views"],
    }


def pilot_report(instant):
    register = (
        Brief.objects.filter(Q(enrolled_at__lte=instant) | Q(delivery__delivered_at__lte=instant))
        .select_related("delivery")
        .prefetch_related(
            "delivery__slots__outreach",
            "delivery__slots__view_events",
            "delivery__slots__review__assessment",
        )
        .order_by("pk")
    )
    cohorts = {"established": Counter(), "zero_to_one": Counter()}
    buckets = {1: Counter(), 2: Counter()}
    ranks = {1: {}, 2: {}}
    provisional = False
    diagnostics = []
    for brief in register:
        counts = cohorts[brief.cohort]
        counts["enrolled"] += 1
        delivery = getattr(brief, "delivery", None)
        if not delivery or not delivery.delivered_at or delivery.delivered_at > instant:
            finalized = (
                delivery
                and not delivery.delivered_at
                and delivery.finalized_at
                and delivery.finalized_at <= instant
            )
            provisional |= not finalized
            diagnostics.append(diagnostic_row(brief, delivery if finalized else None, None, 0))
            continue
        counts["delivered"] += 1
        facts = slot_facts(delivery, instant)
        outcome = brand_outcome(delivery, facts, instant)
        counts["passed"] += outcome["status"] == "pass"
        provisional |= not outcome["closed"]
        views = 0
        for slot, sent, discovery in facts:
            values = {
                "slots": 1,
                "all": int(sent),
                "true": int(discovery),
                "views": sum(e.viewed_at <= instant for e in slot.view_events.all()),
            }
            buckets[slot.bucket].update(values)
            views += values["views"]
            ranks[slot.bucket].setdefault(slot.rank, Counter()).update(values)
        diagnostics.append(diagnostic_row(brief, delivery, outcome, views))
    total = cohorts["established"] + cohorts["zero_to_one"]
    if provisional:
        result = "pending"
    elif not total["delivered"]:
        result = "insufficient_data"
    else:
        result = "pass" if 5 * total["passed"] >= 3 * total["delivered"] else "fail"
    return {
        "as_of": instant,
        "provisional": provisional,
        "result": result,
        "track_b": expansion(diagnostics),
        "diagnostics": {"briefs": diagnostics},
        "overall": cohort_summary(total),
        "true_requests": sum(counts["true"] for counts in buckets.values()),
        "cohorts": {k: cohort_summary(v) for k, v in cohorts.items()},
        "buckets": {
            b: {**slot_summary(c), "ranks": {r: slot_summary(v) for r, v in ranks[b].items()}}
            for b, c in buckets.items()
        },
    }


@never_cache
@authenticated
@require_GET
def report(request, html=False):
    if not request.user.is_staff:
        return JsonResponse({"error": "Pilot lead required."}, status=403)
    try:
        instant = observation_time(request.GET.get("as_of"))
    except ValueError as exc:
        return JsonResponse({"error": str(exc)}, status=422)
    data = pilot_report(instant)
    if html:
        return render(request, "pilot/report.html", {"report": data})
    return JsonResponse(data)


@never_cache
@authenticated
@require_POST
def record_view(request, pk):
    slot = get_object_or_404(Slot, pk=pk, delivery__brief__owner=request.user)
    if slot.recognition is None:
        return JsonResponse({"error": "Evidence has not been revealed."}, status=409)
    try:
        key = json_object(request).get("event_id")
        if not isinstance(key, str) or not key.strip() or len(key) > 128:
            raise ValueError("Supply a stable card-view event ID.")
    except (TypeError, ValueError) as exc:
        return JsonResponse({"error": str(exc)}, status=422)
    event, created = CardView.objects.get_or_create(slot=slot, event_id=key)
    return JsonResponse(
        {"id": event.pk, "viewed_at": event.viewed_at}, status=201 if created else 200
    )
