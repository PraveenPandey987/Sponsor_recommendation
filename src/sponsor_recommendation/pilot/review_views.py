import json

from django.db import transaction
from django.http import JsonResponse
from django.shortcuts import get_object_or_404
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET, require_POST

from .evidence import displayable
from .models import Candidate, Qualification
from .review import correct, decide, sources
from .views import authenticated


def json_object(request):
    data = json.loads(request.body)
    if not isinstance(data, dict):
        raise ValueError("Expected a JSON object.")
    return data


def _assessment(user, pk):
    qs = Qualification.objects.select_related("candidate__brief")
    if not user.is_staff:
        qs = qs.filter(candidate__brief__reviewers=user)
    return get_object_or_404(qs, pk=pk)


@never_cache
@authenticated
@require_GET
def draft(request, pk):
    assessment = _assessment(request.user, pk)
    if not displayable(assessment.result):
        return JsonResponse({"unavailable": True}, status=410)
    if assessment.candidate.assessment_id != pk:
        return JsonResponse({"error": "Stale assessment."}, status=409)
    payload = {
        "assessment_id": pk,
        "channel_id": assessment.candidate.channel_id,
        "claims": assessment.result,
    }
    if video_id := request.GET.get("video_id"):
        try:
            payload.update(sources(assessment, video_id))
        except ValueError as exc:
            return JsonResponse({"error": str(exc)}, status=422)
    return JsonResponse(payload)


@never_cache
@authenticated
@require_POST
@transaction.atomic
def decision(request, pk):
    assessment = _assessment(request.user, pk)
    if not displayable(assessment.result):
        return JsonResponse({"unavailable": True}, status=410)
    candidate = Candidate.objects.select_for_update().get(pk=assessment.candidate_id)
    if candidate.assessment_id != pk:
        return JsonResponse({"error": "Stale assessment."}, status=409)
    try:
        packet = json_object(request)
        if packet.get("action") == "correct":
            result = correct(candidate, request.user, packet)
        else:
            result = decide(candidate, request.user, packet)
    except (ValueError, KeyError, TypeError) as exc:
        return JsonResponse({"error": str(exc)}, status=422)
    return JsonResponse(result)
