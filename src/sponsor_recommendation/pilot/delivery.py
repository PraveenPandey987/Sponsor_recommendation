"""Allocate the reviewed supply and publish an immutable shortlist in one transaction."""

import json
from collections import Counter
from dataclasses import dataclass
from datetime import date, timedelta

from django.db import transaction
from django.utils import timezone
from django.utils.crypto import constant_time_compare, salted_hmac

from .db_retry import retry_locked
from .diagnostics import evidence_snapshot
from .models import Brief, CardReview, Delivery, Slot
from .ranking import reviewed_fit_fields
from .review import latest_reviews, reviewed_ranking, sources


def allocate(rows, *, only_untapped=False):
    first = [row for row in rows if row["bucket"] == 1 and not only_untapped]
    second = [row for row in rows if row["bucket"] == 2]
    return first[: max(5, 10 - len(second))] + second[: max(5, 10 - len(first))]


def _evidence(brief, row, review):
    result = review.assessment.result
    packet = review.decision
    links = sources(review.assessment, packet["fit"]["video_id"])
    sample, coverage, intent = result["sample"], result["coverage"], result["intent"]
    end = (date.fromisoformat(sample["cutoff"]) - timedelta(days=1)).isoformat()
    sponsorship = {
        "start": sample["start"],
        "end": end,
        "earliest_video": sample["earliest"],
        "latest_video": sample["latest"],
        "assessable": coverage["assessable"],
        "sampled": coverage["sampled"],
        "placements": links["placements"],
        "category": brief.details.get("boundary", brief.niche),
    }
    if row["bucket"] == 2:
        sponsorship["statement"] = (
            f"No {sponsorship['category']} sponsor detected in the sampled videos "
            f"from {sample['start']} through {end}."
        )
    reach = {
        fmt: {k: values[k] for k in ("count", "median_views", "qualified")}
        for fmt, values in result["reach"].items()
    }
    return {
        **reviewed_fit_fields(row),
        "source_refs": result.get("source_refs", []),
        "name": packet["name"],
        "handle": packet["handle"],
        "sponsorship": sponsorship,
        "reach": reach,
        "contact": packet["contact"],
        "observed_buying_intent": {
            **{key: intent[key] for key in ("distinct", "read", "state", "views", "rate_per_1000")},
            "videos": intent["videos"],
            "comment_links": links["comment_links"],
        },
    }


def _shortfall_reason(pairs, chosen, version, only_untapped):
    if len(chosen) == 10:
        return ""
    reasons = Counter()
    for candidate, review in pairs:
        assessment = candidate.assessment
        if not assessment:
            reasons["pending qualification"] += 1
        elif not assessment.result.get("bucket"):
            reasons.update(assessment.result["reasons"])
        elif only_untapped and assessment.result["bucket"] == 1:
            reasons["outside zero-to-one bucket"] += 1
        elif not review:
            reasons["pending review of current assessment"] += 1
        elif review.status != "complete":
            reasons[review.status] += 1
        elif review.profile_id != version:
            reasons["review uses another scoring version"] += 1
    supply = f"{len(chosen)} eligible reviewed creators"
    return ", ".join(
        [supply, *[f"{reason} ({count})" for reason, count in sorted(reasons.items())]]
    )


class StalePreview(ValueError):
    """The selected cards or their review revisions changed after preview."""


@dataclass
class Allocation:
    rows: list
    reason: str
    reviews: list
    token: str


def preview_delivery(brief, version):
    pairs = latest_reviews(brief)
    eligible = reviewed_ranking(brief, version, reviews=pairs)
    only_untapped = brief.cohort == "zero_to_one" and not brief.details.get("rivals")
    rows = allocate(eligible, only_untapped=only_untapped)
    summary = _shortfall_reason(pairs, rows, version, only_untapped)
    revisions = sorted(
        (c.pk, c.assessment_id, r.pk if r else None, r.status if r else None) for c, r in pairs
    )
    snapshot = json.dumps(
        [brief.pk, brief.revision, version, revisions, rows, summary], sort_keys=True
    )
    token = salted_hmac("shortlist-publication", snapshot, algorithm="sha256").hexdigest()
    return Allocation(rows, summary, pairs, token)


@transaction.atomic
def _publish(brief_id, version, reason, preview_token):
    brief = Brief.objects.select_for_update().get(pk=brief_id)
    existing = Delivery.objects.filter(brief=brief).first()
    if existing:
        return existing, False
    if not brief.approved:
        raise ValueError("Approve the brief before publication.")
    # Corrections and review decisions lock these same candidate rows.
    list(brief.candidates.order_by("pk").select_for_update().values_list("pk", flat=True))
    preview = preview_delivery(brief, version)
    if preview_token is not None and not constant_time_compare(preview_token, preview.token):
        raise StalePreview
    chosen = preview.rows
    summary = preview.reason
    if reason and summary:
        summary += ". " + reason
    delivery = Delivery.objects.create(
        brief=brief,
        profile_id=version,
        delivered_at=timezone.now() if chosen else None,
        reason=summary,
        unfilled=10 - len(chosen),
        diagnostics=evidence_snapshot(brief, preview.reviews),
    )
    reviews = CardReview.objects.select_related("assessment__candidate").in_bulk(
        [r["review_id"] for r in chosen]
    )
    prior = {x.strip() for x in brief.details.get("prior_shortlist", [])}
    handles = {x.casefold() for x in prior if x.startswith("@")}
    slots = []
    for row in chosen:
        review = reviews[row["review_id"]]
        evidence = _evidence(brief, row, review)
        slots.append(
            Slot(
                delivery=delivery,
                review=review,
                channel_id=row["channel_id"],
                bucket=row["bucket"],
                rank=row["rank"],
                evidence=evidence,
                prior_match=row["channel_id"] in prior or evidence["handle"].casefold() in handles,
            )
        )
    Slot.objects.bulk_create(slots)
    return delivery, True


@retry_locked
def publish_delivery(brief_id, version, reason="", *, preview_token=None):
    return _publish(brief_id, version, reason, preview_token)


def operations_snapshot(delivery):
    return {
        "id": delivery.pk,
        "delivered_at": delivery.delivered_at,
        "profile_version": delivery.profile_id,
        "reason": delivery.reason,
        "unfilled": delivery.unfilled,
        "slots": list(
            delivery.slots.order_by("bucket", "rank").values("id", "channel_id", "bucket", "rank")
        ),
    }
