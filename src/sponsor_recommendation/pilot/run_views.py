from django.http import JsonResponse
from django.shortcuts import get_object_or_404
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from .models import Brief, DiscoveryRun
from .runs import retry_run, start_run
from .views import authenticated


def run_data(run):
    return {
        "id": run.pk,
        "status": run.status,
        "stage": run.stage,
        "retryable": run.retryable and run.status == "failed",
        "retry_at": run.retry_at,
        "error": run.error,
        "failure_stage": run.failure_stage,
        "cutoff": run.cutoff,
        "revision": run.revision,
        "algorithm_version": run.algorithm_version,
    }


@never_cache
@authenticated
@require_http_methods(["GET", "POST"])
def runs(request, pk):
    brief = get_object_or_404(Brief, pk=pk, owner=request.user)
    if request.method == "GET":
        run = get_object_or_404(brief.runs, revision=brief.revision)
        return JsonResponse(run_data(run))
    try:
        run, created = start_run(brief)
    except ValueError as exc:
        return JsonResponse({"error": str(exc)}, status=409)
    return JsonResponse(run_data(run), status=201 if created else 200)


@never_cache
@authenticated
@require_GET
def status(request, pk):
    run = get_object_or_404(DiscoveryRun, pk=pk, brief__owner=request.user)
    return JsonResponse(run_data(run))


@never_cache
@authenticated
@require_POST
def retry(request, pk):
    run = get_object_or_404(DiscoveryRun, pk=pk, brief__owner=request.user)
    try:
        retry_run(run)
    except ValueError as exc:
        return JsonResponse({"error": str(exc)}, status=409)
    return JsonResponse(run_data(run))
