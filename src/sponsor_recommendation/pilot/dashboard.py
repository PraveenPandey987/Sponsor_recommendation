"""Campaign-owner progress, backed by the persisted discovery and delivery states."""

from collections import Counter
from datetime import timedelta

from django.contrib.auth.decorators import login_required
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods

from .models import Brief
from .runs import next_batch, retry_run, start_run


def _shortfall(reason):
    # The publication reason can include private reviewer free text. Only show known outcomes.
    mappings = (
        ("no contact route", "The available creators had no verified business contact route."),
        (
            "insufficient_sponsorship_coverage",
            "The sponsorship evidence did not meet the coverage requirement.",
        ),
        (
            "insufficient_buying_intent",
            "The observed comments did not meet the buying-intent requirement.",
        ),
        ("insufficient_reach", "The available creators did not meet the reach requirement."),
        ("pending review", "The available creators had no completed evidence review."),
        ("no candidates", "The search produced no eligible creators."),
    )
    for token, message in mappings:
        if token in reason.casefold():
            return message
    return "No creators cleared the evidence and contact checks for this brief."


def _progress(brief, run):
    delivery = getattr(brief, "delivery", None)
    if delivery and delivery.delivered_at:
        count = delivery.slots.count()
        return {"label": "Shortlist delivered", "count": count, "delivery": delivery.pk}
    if delivery:
        return {"label": "Undelivered", "message": _shortfall(delivery.reason)}
    if not run:
        return {"label": "Ready for discovery" if brief.approved else "Draft"}
    if run.status == "failed":
        messages = {
            "configuration": "Discovery needs a configuration update from your pilot team.",
            "permission_denied": "A source declined access. The pilot team can review this brief.",
            "budget_exhausted": "The provider request budget has been reached. Ask the pilot lead to check the limit before retrying.",
            "transient": "A provider repeatedly timed out or was temporarily unavailable. Retry to resume from saved observations.",
        }
        return {
            "label": "Discovery paused",
            "message": messages.get(run.error, "A source could not complete this stage."),
            "retry": run.retryable,
        }
    if run.status == "deferred":
        return {"label": "Waiting for source", "retry_at": run.retry_at, "poll": True}
    if run.stage in ("awaiting_review", "evidence"):
        total = brief.candidates.count()
        assessed = brief.candidates.exclude(assessment=None).count()
        reviewing = run.stage == "awaiting_review" and not run.video_recheck_id
        label = "Awaiting review" if reviewing else "Collecting evidence"
        if run.video_recheck_id:
            label = (
                "Rechecking video evidence" if run.status == "running" else "Video recheck queued"
            )
        stale = (
            run.status == "running" and run.lease_until and run.lease_until <= timezone.now()
        ) or (run.status == "queued" and run.updated_at < timezone.now() - timedelta(minutes=3))
        if stale:
            label = "Waiting for worker to resume"
        summary = {}
        if reviewing:
            reasons = Counter()
            cleared = 0
            for bucket, issues in brief.candidates.exclude(assessment=None).values_list(
                "assessment__result__bucket", "assessment__result__reasons"
            ):
                if bucket in (1, 2):
                    cleared += 1
                else:
                    reasons.update(issues or [])
            summary = {
                "cleared": cleared,
                "reach": reasons["insufficient_reach"],
                "coverage": reasons["insufficient_sponsorship_coverage"],
                "inventory": reasons["incomplete_inventory"],
            }
        return {
            "label": label,
            "poll": True,
            "assessed": assessed,
            "total": total,
            "stale": bool(stale),
            "summary": summary,
            "target": min(max(run.evidence_target, assessed), total),
            "more": reviewing and assessed < total,
        }
    if run.status == "queued" and not run.query_index and not run.page_token:
        return {"label": "Queued", "poll": True}
    return {"label": "Searching YouTube", "poll": True}


@never_cache
@login_required
@require_http_methods(["GET", "POST"])
def dashboard(request, pk):
    brief = get_object_or_404(Brief.objects.select_related("delivery"), pk=pk, owner=request.user)
    run = brief.runs.filter(revision=brief.revision).first()
    error = ""
    if request.method == "POST":
        try:
            action = request.POST.get("action")
            if action == "start":
                start_run(brief)
            elif action == "retry" and run:
                retry_run(run)
            elif action == "more" and run:
                next_batch(run)
            else:
                raise ValueError("This action is unavailable for the current campaign.")
        except ValueError as exc:
            error = str(exc)
        else:
            return redirect("discovery-dashboard", pk=pk)
    progress = _progress(brief, run)
    if request.method == "GET" and request.headers.get("Accept") == "application/json":
        return JsonResponse(progress)
    return render(
        request,
        "pilot/dashboard.html",
        {"brief": brief, "run": run, "progress": progress, "error": error},
        status=409 if error else 200,
    )
