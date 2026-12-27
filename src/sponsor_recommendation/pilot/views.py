import json
from functools import wraps

from django.db import IntegrityError, transaction
from django.http import JsonResponse
from django.shortcuts import get_object_or_404
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import ensure_csrf_cookie
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from .evidence import project
from .intake import BriefFields, approval_errors
from .models import Brief, CardReview, Delivery, PilotAccess


def authenticated(view):
    @wraps(view)
    def wrapper(request, *args, **kwargs):
        if not request.user.is_authenticated:
            return JsonResponse({"error": "Authentication required"}, status=401)
        return view(request, *args, **kwargs)

    return wrapper


@ensure_csrf_cookie
@authenticated
@require_http_methods(["GET", "POST"])
def briefs(request):
    if request.method == "GET":
        return JsonResponse(
            {
                "briefs": list(
                    Brief.objects.filter(owner=request.user)
                    .order_by("pk")
                    .values("id", "brand", "approved")
                )
            }
        )
    if not PilotAccess.can_own(request.user):
        return JsonResponse({"error": "Campaign owner access required."}, status=403)
    try:
        data = json.loads(request.body)
    except (ValueError, UnicodeDecodeError):
        data = None
    if not isinstance(data, dict):
        return JsonResponse({"error": "Expected a JSON object"}, status=400)
    form = BriefFields(data)
    if not form.is_valid():
        return JsonResponse({"errors": form.errors.get_json_data()}, status=422)
    details = {key: value for key, value in data.items() if key not in form.fields}
    try:
        with transaction.atomic():
            brief = Brief.objects.create(owner=request.user, details=details, **form.cleaned_data)
    except IntegrityError:
        if Brief.objects.filter(brand__iexact=form.cleaned_data["brand"]).exists():
            return JsonResponse({"error": "Brand already enrolled"}, status=409)
        raise
    return JsonResponse({"id": brief.pk}, status=201)


@authenticated
@require_http_methods(["GET", "PATCH"])
@transaction.atomic
def detail(request, pk):
    records = Brief.objects.select_for_update() if request.method == "PATCH" else Brief.objects
    brief = get_object_or_404(records, pk=pk, owner=request.user)
    if request.method == "PATCH":
        if brief.approved:
            return JsonResponse({"error": "Approved brief is frozen"}, status=409)
        try:
            changes = json.loads(request.body)
        except (ValueError, UnicodeDecodeError):
            changes = None
        if not isinstance(changes, dict) or changes.keys() & {
            "brand",
            "cohort",
            "niche",
            "_owner_portal",
        }:
            return JsonResponse({"error": "Supply brief details only"}, status=400)
        brief.details.update(changes)
        brief.revision += 1
        brief.save(update_fields=["details", "revision"])
    return JsonResponse({"id": pk, "brief": brief.payload(), "approved": brief.approved})


@authenticated
@require_POST
@transaction.atomic
def approve(request, pk):
    brief = get_object_or_404(Brief.objects.select_for_update(), pk=pk, owner=request.user)
    errors = approval_errors(brief.payload())
    if errors:
        return JsonResponse({"errors": errors}, status=422)
    brief.approved = True
    brief.save(update_fields=["approved"])
    return JsonResponse({"id": pk, "approved": True})


@authenticated
@require_GET
def roster(request):
    if not request.user.is_staff:
        return JsonResponse({"error": "Pilot lead required"}, status=403)
    established = Brief.objects.filter(cohort="established")
    return JsonResponse(
        {
            "established": established.count(),
            "established_target": [6, 8],
            "established_niches": established.values("niche").distinct().count(),
            "niche_target": [1, 2],
            "zero_to_one": Brief.objects.filter(cohort="zero_to_one").count(),
            "zero_to_one_target": 2,
        }
    )


@never_cache
@authenticated
@require_GET
def candidates(request, pk):
    brief = get_object_or_404(Brief, pk=pk, owner=request.user)
    if (
        brief.details.get("_owner_portal")
        or brief.runs.exists()
        or Delivery.objects.filter(brief=brief).exists()
        or CardReview.objects.filter(assessment__candidate__brief=brief).exists()
    ):
        return JsonResponse(
            {
                "error": "Creator evidence for this brief is available through reviewed shortlist cards."
            },
            status=403,
        )
    records = (
        brief.candidates.order_by("channel_id")
        .select_related("assessment")
        .prefetch_related("hits")
    )
    result = []
    for candidate in records:
        hits = [
            {
                "track": hit.track,
                "kind": hit.kind,
                "query": hit.query,
                "language": hit.language,
                "video_id": hit.video_id,
                "published_on": hit.published_on,
                "title": hit.title,
                "timestamp": hit.timestamp,
                "advertiser": hit.advertiser,
                "product": hit.product,
                "disclosure": hit.disclosure,
                "reviewed_on": hit.reviewed_on,
                "fit_evidence": hit.fit_evidence,
            }
            for hit in sorted(candidate.hits.all(), key=lambda item: item.pk)
        ]
        assessment = project(candidate.assessment.result) if candidate.assessment_id else None
        if assessment and "intent" in assessment:
            assessment = {
                **assessment,
                "intent": {
                    key: value
                    for key, value in assessment["intent"].items()
                    if key != "bucket1_intent_points"
                },
            }
        result.append(
            {
                "channel_id": candidate.channel_id,
                "bucket": assessment.get("bucket") if assessment else None,
                "hits": hits,
                "qualification": assessment,
            }
        )
    return JsonResponse({"candidates": result})
