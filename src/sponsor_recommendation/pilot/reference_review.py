"""Collect human labels separately from creator qualification and release approval."""

import re
from datetime import datetime
from urllib.parse import parse_qs, urlsplit

from django.contrib.auth.decorators import login_required
from django.core import signing
from django.db import transaction
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods

from .models import Brief, ReferenceExample
from .readiness import LABELS, require
from .review import watch

SALT = "pilot-reference-review-v1"
TASKS = {
    "intent": (
        "Buying intent",
        "Is this a buying question about the product or problem?",
        [("relevant", "Yes, relevant"), ("off_topic", "No, unrelated or no buying intent")],
    ),
    "sponsorship": (
        "Sponsorship",
        "Does the description disclose a paid sponsorship?",
        [("positive", "Yes, paid"), ("negative", "No disclosure"), ("ambiguous", "Unclear")],
    ),
    "fit": (
        "Topic fit",
        "How closely does the title match the buyer’s problem?",
        [("weak", "Weak"), ("moderate", "Moderate"), ("strong", "Strong")],
    ),
}
FORMATS = ("Long-form", "Shorts")


def excerpt(row):
    payload = row.source.payload
    if row.task == "intent" and row.source.external_id.startswith("comments:"):
        return next(
            (
                c.get("text")
                for c in payload["comments"]
                if c["id"] == row.selector and c.get("parent_id") is None
            ),
            None,
        )
    if row.source_id == row.video_id and (row.task, row.selector) in {
        ("fit", "title"),
        ("sponsorship", "description"),
    }:
        return payload.get(row.selector)
    return None


def usable(row, brief, uses):
    return (
        brief.approved
        and row.brief_revision == brief.revision
        and all(
            obs.brief_id == brief.pk
            and obs.source == "youtube"
            and obs.payload
            and all(obs.permits(use) for use in uses)
            for obs in (row.video, row.source)
        )
        and bool((excerpt(row) or "").strip())
    )


@transaction.atomic
def prepare(brief, selections):
    """Pin a hand-picked set of original observations without reading model outputs."""
    brief = Brief.objects.select_for_update().get(pk=brief.pk, approved=True)
    ids = []
    sources = brief.observations.filter(source="youtube", removed_at=None)
    for task, pk, selector in selections:
        source = sources.filter(pk=pk).first()
        require(source and task in TASKS, "Unknown source or task.")
        vid = parse_qs(urlsplit(source.locator).query).get("v", [""])[0]
        video = sources.filter(external_id="video:" + vid).order_by("-pk").first()
        require(
            video and vid and video.payload.get("video_id") == vid, "No matching YouTube upload."
        )
        row, _ = ReferenceExample.objects.get_or_create(
            source=source,
            task=task,
            selector=selector,
            brief_revision=brief.revision,
            defaults={"video": video},
        )
        require(
            row.video_id == video.pk and usable(row, brief, ("derive", "display", "extract")),
            "Missing original evidence or permission.",
        )
        ids.append(row.pk)
    return ids


def _rows(brief):
    return (
        ReferenceExample.objects.filter(source__brief=brief, brief_revision=brief.revision)
        .select_related("source", "video", "reviewer")
        .order_by("pk")
    )


def _case(row, brief):
    require(
        row.reviewer_id and usable(row, brief, ("export", "derive", "extract")),
        "Missing label or source export permission.",
    )
    return {
        "id": f"review-{row.pk}",
        "reference_id": row.pk,
        "task": row.task,
        "source_id": row.source_id,
        "selector": row.selector,
        "video_id": row.video.payload["video_id"],
        "language": row.language,
        "niche": brief.niche,
        "format": row.format,
        "code_switching": row.code_switching,
        "truth": row.truth,
        "reviewer": row.reviewer.get_username(),
        "review_seconds": row.seconds,
    }


def reviewed_cases(brief):
    return [_case(row, brief) for row in _rows(brief).filter(recorded_at__isnull=False)]


def check_reference(case, video):
    require(video, "Missing video for reference.")
    row = _rows(video.brief).filter(pk=case["reference_id"], video=video).first()
    require(row and _case(row, video.brief) == case, "Case differs from the recorded human review.")


def _save(request, brief, rows):
    try:
        pk, user_id, revision, started = signing.loads(
            request.POST.get("clock", ""), salt=SALT, max_age=7200
        )
    except signing.BadSignature:
        return "Reopen the example to start a new review.", 409
    row = next((r for r in rows if r.pk == pk), None)
    if not row or user_id != request.user.pk or revision != brief.revision or row.recorded_at:
        return "This example is unavailable or already reviewed.", 409
    form = request.POST
    language = form.get("language", "").strip().lower()
    fmt = form.get("format", "")
    if (
        form.get("truth") not in LABELS[row.task]
        or form.get("code_switching") not in ("yes", "no")
        or not re.fullmatch(r"[a-z]{2,3}(-[a-z0-9]{2,8})?", language)
        or fmt not in FORMATS
        or row.video.payload["format"] not in ("unknown", fmt)
    ):
        return "Select an answer, language, language mix and verified video format.", 422
    now = timezone.now()
    saved = ReferenceExample.objects.filter(pk=row.pk, recorded_at=None).update(
        truth=form["truth"],
        reviewer=request.user,
        format=fmt,
        language=language,
        code_switching=form["code_switching"] == "yes",
        recorded_at=now,
        seconds=max(1, round((now - datetime.fromisoformat(started)).total_seconds())),
    )
    if not saved:
        return "This example was already reviewed.", 409
    return "", 302


@never_cache
@login_required
@require_http_methods(["GET", "POST"])
@transaction.atomic
def review(request, pk):
    if not request.user.is_staff:
        raise Http404
    qs = Brief.objects.select_for_update() if request.method == "POST" else Brief.objects.all()
    brief = get_object_or_404(qs, pk=pk, approved=True)
    rows = [row for row in _rows(brief) if usable(row, brief, ("derive", "display", "extract"))]
    error, status = "", 200
    if request.method == "POST":
        error, status = _save(request, brief, rows)
        if not error:
            return redirect("reference-review", pk=brief.pk)
    pending = [row for row in rows if not row.recorded_at]
    context = {
        "brief": brief,
        "total": len(rows),
        "done": len(rows) - len(pending),
        "error": error,
        "items": [(r.pk, TASKS[r.task][0], r.recorded_at) for r in rows],
    }
    if pending:
        row = next((r for r in pending if str(r.pk) == request.GET.get("item")), pending[0])
        name, question, choices = TASKS[row.task]
        video = row.video.payload
        url = watch(video["video_id"], **({"lc": row.selector} if row.task == "intent" else {}))
        context.update(
            row=row,
            position=rows.index(row) + 1,
            task_name=name,
            question=question,
            choices=choices,
            video=video,
            excerpt=excerpt(row),
            url=url,
            known_format=video["format"] if video["format"] in FORMATS else "",
            next_id=pending[(pending.index(row) + 1) % len(pending)].pk
            if len(pending) > 1
            else None,
            clock=signing.dumps(
                [row.pk, request.user.pk, brief.revision, timezone.now().isoformat()], salt=SALT
            ),
        )
    return render(request, "pilot/reference_review.html", context, status=status)
