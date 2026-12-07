"""Pilot lead preview and publication against an exact set of review revisions."""

from django.contrib.auth.decorators import login_required
from django.http import HttpResponseForbidden
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods

from .delivery import operations_snapshot, preview_delivery, publish_delivery
from .models import Brief, CardReview, Delivery, DiscoveryRun, ScoringProfile


def _summary(rows):
    return {
        "rows": rows,
        "direct": sum(r["bucket"] == 1 for r in rows),
        "untapped": sum(r["bucket"] == 2 for r in rows),
        "unfilled": 10 - len(rows),
    }


@never_cache
@login_required
@require_http_methods(["GET", "POST"])
def publish(request, pk):
    if not request.user.is_staff:
        return HttpResponseForbidden("Pilot lead required.")
    brief = get_object_or_404(Brief, pk=pk, approved=True)
    template = "pilot/publish.html"
    data = {"brief": brief, "preview_path": request.path}
    existing = Delivery.objects.filter(brief=brief).first()
    if existing:
        snapshot = operations_snapshot(existing)
        data.update(
            delivery=existing,
            version=existing.profile_id,
            reason=existing.reason,
            **_summary(snapshot["slots"]),
        )
        return render(request, template, data)
    if (
        DiscoveryRun.objects.filter(brief=brief, revision=brief.revision)
        .exclude(status="complete")
        .exists()
    ):
        data["error"] = "Discovery is still open. Resolve pending work before publication."
        return render(request, template, data, status=409)
    if request.method == "POST":
        try:
            publish_delivery(
                pk,
                request.POST.get("profile_version", ""),
                request.POST.get("reason", "").strip(),
                preview_token=request.POST.get("preview_token", ""),
            )
        except ValueError:
            data["error"] = (
                "The review or scoring profile changed. Check the latest shortlist before publishing."
            )
            return render(request, template, data, status=409)
        return redirect(request.path)
    versions = list(
        ScoringProfile.objects.filter(frozen=True)
        .order_by("version")
        .values_list("version", flat=True)
    )
    if not versions:
        data["error"] = "Choose a frozen scoring profile before publishing."
        return render(request, template, data)
    version = request.GET.get("profile_version")
    if version is None:
        version = (
            CardReview.objects.filter(
                assessment__candidate__brief=brief, profile__frozen=True, status="complete"
            )
            .order_by("-pk")
            .values_list("profile_id", flat=True)
            .first()
            or versions[0]
        )
    if version not in versions:
        data["error"] = "Select a current frozen scoring profile."
        return render(request, template, data, status=409)
    preview = preview_delivery(brief, version)
    names = {r.pk: r.decision for _, r in preview.reviews if r and r.status == "complete"}
    rows = [
        {
            **row,
            "name": names[row["review_id"]]["name"],
            "handle": names[row["review_id"]]["handle"],
        }
        for row in preview.rows
    ]
    data.update(
        version=version,
        versions=versions,
        reason=preview.reason,
        preview_token=preview.token,
        **_summary(rows),
    )
    return render(request, template, data)
