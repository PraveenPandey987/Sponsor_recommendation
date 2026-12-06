"""Freeze evidence losses at publication and diagnose the zero-to-one cohort."""

from collections import Counter, defaultdict

from .models import CardReview


def _add_coverage(totals, result):
    for language, counts in result.get("coverage", {}).get("by_language", {}).items():
        totals[language].update(counts)


def evidence_snapshot(brief, pairs):
    languages = defaultdict(Counter)
    exclusions = Counter()
    qualified = 0
    missing_route = False
    for candidate, review in pairs:
        result = candidate.assessment.result if candidate.assessment_id else {}
        _add_coverage(languages, result)
        if result.get("bucket"):
            qualified += 1
            if review and review.status != "complete":
                exclusions[review.status] += 1
                missing_route |= review.status == "qualified, no contact route"
        else:
            exclusions.update(result.get("reasons", ["pending qualification"]))
    durations = Counter()
    seen = set()
    reviews = CardReview.objects.filter(assessment__candidate__brief=brief).select_related(
        "assessment__candidate"
    )
    for review in reviews:
        channel = review.assessment.candidate.channel_id
        start, end = (review.decision.get(k) for k in ("started_at", "finished_at"))
        interval = (channel, review.reviewer_id, start, end) if start and end else review.pk
        if interval not in seen:
            durations[channel] += review.seconds
            seen.add(interval)
    return {
        "source": "publication",
        "candidates": len(pairs),
        "qualified": qualified,
        "supply_stage": "discovery"
        if not pairs
        else ("contactability" if missing_route else "qualification"),
        "exclusions": dict(exclusions),
        "language_coverage": dict(languages),
        "review_seconds": sum(durations.values()),
        "review_seconds_by_channel": dict(durations),
    }


def _legacy_evidence(delivery):
    # Only report surviving, pinned evidence. Current candidates may have changed since publication.
    languages = defaultdict(Counter)
    durations = {}
    for slot in delivery.slots.all():
        _add_coverage(languages, slot.review.assessment.result)
        durations[slot.channel_id] = slot.review.seconds
    reason = delivery.reason.casefold()
    if "no contact route" in reason:
        stage = "contactability"
    elif "no candidates" in reason or reason == "0 eligible reviewed creators":
        stage = "discovery"
    elif any(
        word in reason
        for word in ("insufficient", "qualification", "review of current assessment", "coverage")
    ):
        stage = "qualification"
    else:
        stage = "unknown"
    return {
        "source": "legacy_snapshot",
        "candidates": None,
        "qualified": None,
        "supply_stage": stage,
        "exclusions": {},
        "language_coverage": dict(languages),
        "review_seconds": sum(durations.values()) if durations else None,
        "review_seconds_by_channel": durations,
    }


def diagnostic_row(brief, delivery, outcome, views):
    row = {
        "brief_id": brief.pk,
        "cohort": brief.cohort,
        "resolved": False,
        "true_requests": 0,
        "all_requests": 0,
        "slots_shown": 0,
        "stage": None,
        "reason": "",
        "views": views,
    }
    if delivery is None:
        return row
    snapshot = delivery.diagnostics or _legacy_evidence(delivery)
    row.update(snapshot, reason=delivery.reason)
    if outcome is None:
        row.update(resolved=True, stage=snapshot["supply_stage"])
    else:
        row.update(outcome, resolved=outcome["closed"])
        if outcome["status"] == "fail":
            row["stage"] = "buyer_action"
    return row


def expansion(rows):
    cohort = [r for r in rows if r["cohort"] == "zero_to_one"]
    resolved = [r for r in cohort if r["resolved"]]
    stages = Counter(r["stage"] for r in resolved if r["stage"])
    decision = "pending"
    if len(resolved) == len(cohort) and len(resolved) >= 2:
        decision = "larger_pilot" if any(r["true_requests"] >= 3 for r in resolved) else "diagnose"
    return {
        "decision": decision,
        "enrolled": len(cohort),
        "resolved": len(resolved),
        "failure_stages": dict(stages),
    }
