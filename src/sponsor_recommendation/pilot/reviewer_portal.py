from copy import deepcopy
from datetime import datetime

from django.contrib.auth.decorators import login_required
from django.core import signing
from django.db import transaction
from django.db.models import F
from django.http import Http404, JsonResponse
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET, require_http_methods

from . import video_analysis
from .evidence import displayable
from .intent import video_comments
from .models import Brief, Candidate, CardReview, ScoringProfile
from .review import correct, decide, sources, watch
from .review_display import can_label, evidence_rows, summary
from .review_views import _assessment


@never_cache
@login_required
@require_GET
def queue(request):
    qs = (
        Candidate.objects.exclude(assessment=None)
        .filter(brief__delivery__isnull=True)
        .select_related("assessment", "brief")
        .prefetch_related("assessment__reviews")
    )
    if not request.user.is_staff:
        if not request.user.assigned_briefs.exists():
            raise Http404
        qs = qs.filter(brief__reviewers=request.user)
    completed = request.GET.get("list") == "completed"
    rows = []
    counts = {"pending": 0, "complete": 0}
    for candidate in qs.order_by("brief__brand", "channel_id"):
        if not displayable(candidate.assessment.result):
            continue
        reviews = list(candidate.assessment.reviews.all())
        latest = max(reviews, key=lambda r: r.pk) if reviews else None
        done = bool(latest and latest.status == "complete")
        counts["complete" if done else "pending"] += 1
        if done == completed:
            result = candidate.assessment.result
            proposal = result.get("proposal", {})
            rows.append(
                {
                    "candidate": candidate,
                    "name": proposal.get("name") or candidate.channel_id,
                    "info": summary(result, latest),
                }
            )
    order = ["ready", "comments", "sponsors", "other", "reach", "done"]
    rows.sort(key=lambda row: order.index(row["info"]["kind"]))
    filters = {row["info"]["kind"]: row["info"]["status"] for row in rows}
    calibration = (
        Brief.objects.filter(
            approved=True,
            observations__referenceexample__brief_revision=F("revision"),
            observations__removed_at=None,
            observations__expires_at__gt=timezone.now(),
        ).distinct()
        if request.user.is_staff
        else []
    )
    return render(
        request,
        "pilot/review_queue.html",
        {
            "rows": rows,
            "completed": completed,
            "counts": counts,
            "filters": filters,
            "calibration": calibration,
        },
    )


def corrected_inventory(candidate, proposal, form):
    inventory = deepcopy(proposal["inventory"])
    video = next((v for v in inventory["uploads"] if v["video_id"] == form["video_id"]), None)
    if video is None:
        raise ValueError("Choose a video from this assessment.")
    change = form.get("change", "placement")
    if change == "placement":
        claims = video.setdefault("placements", [])
        raw = form.get("claim_index", "")
        if raw == "new":
            claim = {}
            claims.append(claim)
        elif raw.isdecimal() and int(raw) < len(claims):
            claim = claims[int(raw)]
        else:
            raise ValueError("Choose an existing placement or add one.")
        scope = form.get("scope")
        if scope not in ("direct", "adjacent", "unresolved", "unpaid"):
            raise ValueError("Choose a valid product scope.")
        claim.update(
            scope=scope if scope != "unpaid" else "unresolved",
            paid=scope != "unpaid",
            product=form.get("product", "").strip(),
            advertiser=form.get("advertiser", "").strip(),
            reviewed_on=timezone.localdate().isoformat(),
        )
        if form.get("disclosure", "").strip():
            claim["disclosure"] = form["disclosure"].strip()
        if form.get("timestamp"):
            claim["timestamp"] = int(form["timestamp"])
            if claim["timestamp"] < 0:
                raise ValueError("Enter a positive timestamp.")
        if claim["paid"] and not (claim.get("disclosure") and claim["advertiser"]):
            raise ValueError("A verified placement needs an advertiser and disclosure.")
    elif change == "spoken":
        if form.get("spoken_reviewed") != "yes":
            raise ValueError("Confirm you checked the full video for spoken disclosures.")
        video["spoken_reviewed"] = True
    elif change == "format":
        if form["format"] not in ("Long-form", "Shorts"):
            raise ValueError("Select a verified format.")
        video["format"] = form["format"]
    elif change == "sample":
        if not can_label(video, proposal):
            raise ValueError("The complete set of original comments is required.")
        for i, comment in enumerate(video["comments"]):
            answers = form.getlist(f"label-{i}")
            if answers not in (["yes"], ["no"]):
                raise ValueError("Choose yes or no for every comment before saving.")
            comment["buying_intent"] = answers[0] == "yes"
        video["comment_status"] = "complete"
        if video_comments(video)[0] != "complete":
            raise ValueError("The original comment sample is incomplete.")
    elif change == "comment":
        comment = next(
            (c for c in video.get("comments", []) if c["id"] == form.get("comment_id")), None
        )
        if not comment or form.get("judgment") not in ("yes", "no"):
            raise ValueError("Choose a sampled comment and its reviewed judgment.")
        comment["buying_intent"] = form["judgment"] == "yes"
    elif change == "relevance":
        if form.get("judgment") not in ("yes", "no"):
            raise ValueError("Choose a relevance judgment.")
        video["relevant"] = form["judgment"] == "yes"
    else:
        raise ValueError("Unknown correction.")
    return inventory


def review_packet(candidate, form, clock):
    stamp = signing.loads(clock, salt="pilot-review")
    if stamp[:2] != [candidate.assessment_id, form["reviewer_pk"]]:
        raise ValueError("Reopen this assessment to start the review.")
    contact = None
    checked = form.getlist("checked_links")
    if form.get("route_type") and form["route_type"] != "none":
        contact = {
            "type": form["route_type"],
            "value": form.get("route_value", "").strip(),
            "source": form.get("route_source", "").strip(),
            "verified_on": form.get("verified_on", ""),
        }
        if form.get("contact_checked") == "yes":
            checked.extend([contact["value"], contact["source"]])
    return {
        "profile_version": form.get("profile_version"),
        "name": form.get("name", ""),
        "handle": form.get("handle", ""),
        "fit": {
            "assessment_id": candidate.assessment_id,
            "label": form.get("label"),
            "sentence": form.get("sentence"),
            "video_id": form.get("video_id"),
        },
        "checked_links": checked,
        "confirmed_comments": form.getlist("confirmed_comments"),
        "contact": contact,
        "started_at": datetime.fromisoformat(stamp[2]).isoformat(),
        "finished_at": timezone.now().isoformat(),
    }


def _recheck_progress(assessment, run):
    candidate = assessment.candidate
    progress = {"current": candidate.assessment_id, "message": "", "poll": False}
    if candidate.assessment_id and candidate.assessment_id != assessment.pk:
        progress["replacement"] = reverse("review-card", args=[candidate.assessment_id])
    if not run or run.video_recheck_id != assessment.pk or candidate.assessment_id != assessment.pk:
        return progress
    if not displayable(assessment.result):
        return progress
    if run.status == "failed":
        from .dashboard import _progress

        reason = _progress(candidate.brief, run).get("message", "See campaign progress.")
        progress["message"] = "Video recheck paused. " + reason
        return progress
    progress["poll"] = True
    if run.status == "deferred":
        retry = timezone.localtime(run.retry_at).strftime("%d %b, %H:%M %Z")
        reason = (
            "Provider quota reached"
            if run.error == "quota_deferred"
            else "Waiting for the provider"
        )
        progress["message"] = f"{reason}. Automatic retry after {retry}."
    elif run.status == "running":
        if run.lease_until and run.lease_until <= timezone.now():
            progress["message"] = "Waiting for the worker to resume."
        else:
            progress["message"] = "Video recheck running."
    else:
        progress["message"] = "Video recheck queued."
    sample = {watch(v["video_id"]) for v in assessment.result["coverage"]["videos"]}
    observations = candidate.brief.observations.filter(
        source=video_analysis.SOURCE, removed_at=None, expires_at__gt=timezone.now()
    ).only("locator", "source", "uses", "expires_at", "removed_at")
    saved = {o.locator.partition("&")[0] for o in observations if o.permits("display")}
    progress["message"] += (
        f" Gemini results saved for {len(saved & sample)} of {len(sample)} sampled videos."
    )
    if sample and sample <= saved and run.status == "running":
        progress["message"] += " The worker is processing the remaining evidence."
    return progress


@never_cache
@login_required
@require_http_methods(["GET", "POST"])
@transaction.atomic
def card(request, pk):
    from .evidence import project

    assessment = _assessment(request.user, pk)
    if request.method == "GET" and request.headers.get("Accept") == "application/json":
        brief = assessment.candidate.brief
        return JsonResponse(
            _recheck_progress(assessment, brief.runs.filter(revision=brief.revision).first())
        )
    candidate = Candidate.objects.select_for_update().get(pk=assessment.candidate_id)
    if candidate.assessment_id != pk:
        return render(
            request, "pilot/stale_review.html", {"current": candidate.assessment_id}, status=409
        )
    result = project(assessment.result)
    run = candidate.brief.runs.filter(revision=candidate.brief.revision).first()
    rechecking = bool(run and run.video_recheck_id == pk)
    can_recheck = bool(
        run
        and not run.video_recheck_id
        and run.status == "complete"
        and run.stage == "awaiting_review"
        and run.cutoff == assessment.cutoff
        and "insufficient_sponsorship_coverage" in result.get("reasons", [])
        and "corrected_from" not in result
        and not assessment.reviews.exists()
        and not hasattr(candidate.brief, "delivery")
        and video_analysis.enabled()
    )
    proposal = result.get("proposal", {})
    fit = proposal.get("fit") or {}
    proposal.setdefault("name", "")
    proposal.setdefault("handle", "")
    fit.setdefault("sentence", "")
    videos = result.get("coverage", {}).get("videos", [])
    video = (
        request.POST.get("video_id")
        or request.GET.get("video_id")
        or fit.get("video_id")
        or (videos[0]["video_id"] if videos else "")
    )
    links = (
        sources(assessment, video)
        if displayable(assessment.result) and video in {v.get("video_id") for v in videos}
        else {}
    )
    status = 200
    error = ""
    clock = request.POST.get("clock") or signing.dumps(
        [pk, str(request.user.pk), timezone.now().isoformat()], salt="pilot-review"
    )
    if request.method == "POST":
        try:
            if not displayable(assessment.result) or hasattr(candidate.brief, "delivery"):
                raise ValueError("This assessment is unavailable for a new decision.")
            if request.POST.get("action") == "video_recheck":
                if rechecking:
                    return redirect("review-card", pk=pk)
                if not can_recheck or not candidate.brief.runs.filter(
                    pk=run.pk, status="complete", stage="awaiting_review", video_recheck=None
                ).update(
                    status="queued",
                    stage="evidence",
                    video_recheck=assessment,
                    updated_at=timezone.now(),
                ):
                    raise ValueError("This review cannot be queued again.")
                return redirect("review-card", pk=pk)
            if request.POST.get("action") == "abstain":
                reason = request.POST.get("reason", "").strip()
                if not reason:
                    raise ValueError("Record why the evidence needs further review.")
                CardReview.objects.create(
                    assessment=assessment, reviewer=request.user, status="abstained", reason=reason
                )
                return redirect("review-queue")
            if request.POST.get("action") == "correct":
                inventory = corrected_inventory(candidate, proposal, request.POST)
                replacement = correct(
                    candidate,
                    request.user,
                    {
                        "inventory": inventory,
                        "reason": request.POST.get("reason", ""),
                        "proposal": {**proposal, "inventory": inventory},
                        "source_refs": result.get("source_refs", []),
                    },
                )
                return redirect("review-card", pk=replacement["assessment_id"])
            form = request.POST.copy()
            form["reviewer_pk"] = str(request.user.pk)
            decision = decide(candidate, request.user, review_packet(candidate, form, clock))
            if decision["status"] in ("complete", "qualified, no contact route"):
                return redirect("review-queue")
            error = (
                "Open and check every source before completing the review."
                if decision["status"] == "unchecked_links"
                else "Confirm each qualifying commenter or correct the evidence."
            )
        except (signing.BadSignature, KeyError, TypeError, ValueError) as exc:
            error = str(exc)
        status = 422
    return render(
        request,
        "pilot/review_form.html",
        {
            "candidate": candidate,
            "assessment": assessment,
            "info": summary(result, assessment.reviews.order_by("-pk").first()),
            **evidence_rows(result, links),
            "can_recheck": can_recheck,
            "recheck": _recheck_progress(assessment, run) if rechecking else None,
            "proposal": proposal,
            "labels": ("weak", "moderate", "strong"),
            "profiles": ScoringProfile.objects.filter(frozen=True).order_by("-pk"),
            "fit": fit,
            "video_id": video,
            "videos": videos,
            "clock": clock,
            "links": links,
            "error": error,
            "values": request.POST,
            "result": result,
        },
        status=status,
    )
