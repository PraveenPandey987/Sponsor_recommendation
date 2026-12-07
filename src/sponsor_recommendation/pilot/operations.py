"""Lead-visible worker utilization and scheduled follow-up reconciliation."""

from datetime import datetime, time, timedelta

from django.db.models import Count
from django.http import JsonResponse
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET

from .models import Delivery, DiscoveryRun, SourceObservation, SourceUsage
from .outreach import IST
from .reporting import pilot_report
from .views import authenticated


def close_followup(now):
    # Delivery dates strictly earlier than this local midnight have completed day fourteen.
    boundary = datetime.combine(now.astimezone(IST).date() - timedelta(days=13), time.min, IST)
    return Delivery.objects.filter(
        followup_closed_at__isnull=True, delivered_at__lt=boundary
    ).update(followup_closed_at=now)


def operations_snapshot(now):
    report = pilot_report(now)
    usage = []
    for run in DiscoveryRun.objects.prefetch_related("usage").order_by("pk"):
        usage.append(
            {
                "id": run.pk,
                "brief_id": run.brief_id,
                "status": run.status,
                "stage": run.stage,
                "error": run.error,
                "retry_at": run.retry_at,
                "queue_age_seconds": max(
                    0, int(((run.first_claimed_at or now) - run.created_at).total_seconds())
                ),
                "deferrals": run.deferrals,
                "sources": {
                    row.source: {
                        "reads": row.reads,
                        "records": row.records,
                        "cache_hits": row.cache_hits,
                        "tokens": row.tokens if row.metered_responses else None,
                        "metered_responses": row.metered_responses,
                    }
                    for row in run.usage.all()
                },
            }
        )
    coverage = (
        SourceObservation.objects.values("brief_id", "source", "language", "outcome")
        .annotate(observations=Count("pk"))
        .order_by("brief_id", "source", "language", "outcome")
    )
    return {
        "as_of": now,
        "runs": usage,
        "manual_reads": list(
            SourceUsage.objects.filter(run=None)
            .values(
                "brief_id",
                "source",
                "reads",
                "records",
                "cache_hits",
                "tokens",
                "metered_responses",
            )
            .order_by("brief_id", "source")
        ),
        "coverage": list(coverage),
        "overall": report["overall"],
        "true_requests": report["true_requests"],
        "all_requests": sum(
            row["all_requests_per_slot"]["numerator"] for row in report["buckets"].values()
        ),
        "briefs": [
            {
                key: row[key]
                for key in (
                    "brief_id",
                    "slots_shown",
                    "language_coverage",
                    "review_seconds",
                    "exclusions",
                    "stage",
                )
                if key in row
            }
            for row in report["diagnostics"]["briefs"]
        ],
    }


@never_cache
@authenticated
@require_GET
def operations(request):
    if not request.user.is_staff:
        return JsonResponse({"error": "Pilot lead required."}, status=403)
    return JsonResponse(operations_snapshot(timezone.now()))
