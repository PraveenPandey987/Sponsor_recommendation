"""Review decisions are append-only and refer to a specific qualification revision."""

from datetime import date, datetime
from urllib.parse import quote, urlencode

from django.core.exceptions import ValidationError
from django.core.validators import URLValidator, validate_email
from django.utils import timezone

from .evidence import displayable
from .models import CardReview, ScoringProfile
from .qualification import assess
from .ranking import rank_candidates
from .revisions import record_revision


def watch(video_id, **params):
    return "https://www.youtube.com/watch?" + urlencode({"v": video_id, **params})


def sources(assessment, video_id):
    data = assessment.result
    videos = data["coverage"]["videos"]
    if video_id not in {v["video_id"] for v in videos}:
        raise ValueError("Select a dated fit video from the assessment.")
    identity = "https://www.youtube.com/channel/" + quote(assessment.candidate.channel_id, safe="")
    comments = [watch(c["video_id"], lc=c["comment_id"]) for c in data["intent"]["evidence"]]
    placements = []
    for video in videos:
        for claim in video["placements"]:
            params = {"t": int(claim["timestamp"])} if claim.get("timestamp") is not None else {}
            placements.append(
                {
                    **claim,
                    "url": watch(video["video_id"], **params),
                    "published_on": video["published_on"],
                }
            )
    links = [identity, watch(video_id), *comments, *[p["url"] for p in placements]]
    for video in data.get("proposal", {}).get("videos", []):
        if any(check["full_video"] for check in video.get("video_checks", [])):
            links.append(watch(video["video_id"]))
    return {
        "links": list(dict.fromkeys(links)),
        "comment_links": comments,
        "placements": placements,
    }


def _contact(value, completed):
    if value is None:
        return None
    if not isinstance(value, dict):
        raise ValueError("Expected a public business contact.")
    route = {key: value[key] for key in ("type", "value", "source", "verified_on")}
    url = URLValidator(schemes=["http", "https"])
    try:
        url(route["source"])
        if route["type"] == "business_email":
            validate_email(route["value"])
        elif route["type"] in ("management_form", "business_dm"):
            url(route["value"])
        else:
            raise ValueError("Unknown business contact type.")
    except ValidationError as exc:
        raise ValueError("Invalid public business contact or source.") from exc
    if date.fromisoformat(route["verified_on"]) > timezone.localdate(completed):
        raise ValueError("Contact verification must precede review completion.")
    return route


def _strings(packet, key):
    values = packet[key]
    if not isinstance(values, list) or not all(isinstance(item, str) for item in values):
        raise ValueError(f"Expected a list of {key}.")
    return set(values)


def decide(candidate, reviewer, packet):
    assessment = candidate.assessment
    if assessment.result.get("bucket") not in (1, 2):
        raise ValueError("Only qualified assessments can be approved.")
    profile = ScoringProfile.for_ranking(packet["profile_version"])
    fit = packet["fit"]
    rank_candidates([candidate], profile, {candidate.channel_id: fit})
    if not all(
        isinstance(packet[k], str) and packet[k].strip() for k in ("name", "handle")
    ) or not packet["handle"].startswith("@"):
        raise ValueError("Verify the creator name and handle against the channel.")
    started, finished = (datetime.fromisoformat(packet[k]) for k in ("started_at", "finished_at"))
    if timezone.is_naive(started) or timezone.is_naive(finished) or finished < started:
        raise ValueError("Review times require offsets and an ordered interval.")
    seconds = int((finished - started).total_seconds())
    contact = _contact(packet.get("contact"), finished)
    evidence = sources(assessment, fit["video_id"])
    expected = set(evidence["links"])
    if contact:
        expected.add(contact["source"])
        if contact["type"] != "business_email":
            expected.add(contact["value"])
    missing = sorted(expected - _strings(packet, "checked_links"))
    comments = _strings(packet, "confirmed_comments")
    observed = set(evidence["comment_links"])
    if not comments <= observed:
        raise ValueError("Confirmed comments must belong to the current sample.")
    status = "complete"
    if missing:
        status = "unchecked_links"
    elif comments != observed or (assessment.result["bucket"] == 2 and len(comments) < 5):
        status = "return_to_qualification"
    elif not contact:
        status = "qualified, no contact route"
    saved = {
        **{k: packet[k] for k in ("fit", "name", "handle", "started_at", "finished_at")},
        "checked_links": sorted(expected - set(missing)),
        "confirmed_comments": sorted(comments),
        "contact": contact,
    }
    review = CardReview.objects.create(
        assessment=assessment,
        reviewer=reviewer,
        profile=profile,
        status=status,
        reason="" if status == "complete" else status,
        decision=saved,
        seconds=seconds,
    )
    return {
        "review_id": review.pk,
        "status": status,
        "seconds": seconds,
        "contact": contact,
        "missing_links": missing,
    }


def correct(candidate, reviewer, packet):
    inventory, reason = packet["inventory"], packet["reason"]
    old = candidate.assessment
    if not isinstance(reason, str) or not reason.strip():
        raise ValueError("Supply the reason for correcting the assessment.")
    if (inventory["brief_id"], inventory["channel_id"], date.fromisoformat(inventory["as_of"])) != (
        candidate.brief_id,
        candidate.channel_id,
        old.cutoff,
    ):
        raise ValueError("A correction must identify the same brief, channel and cutoff.")
    result = assess(candidate.brief, inventory, old.cutoff)
    if "proposal" in old.result:
        result.update(
            source_refs=old.result["source_refs"],
            proposal={**old.result["proposal"], "inventory": inventory},
            corrected_from=old.result.get("corrected_from", old.digest),
        )
        if inventory == old.result["proposal"]["inventory"]:
            raise ValueError("The correction did not change the assessment.")
    if result == old.result:
        raise ValueError("The correction did not change the assessment.")
    revision = record_revision(candidate, old.cutoff, result)
    CardReview.objects.create(
        assessment=old,
        reviewer=reviewer,
        status="corrected",
        reason=reason,
        decision={"replacement_assessment": revision.pk},
    )
    return {
        "status": "corrected",
        "assessment_id": revision.pk,
        "bucket": result["bucket"],
        "reasons": result["reasons"],
    }


def latest_reviews(brief):
    candidates = list(brief.candidates.select_related("assessment"))
    reviews = {}
    for review in CardReview.objects.filter(
        assessment_id__in=[c.assessment_id for c in candidates]
    ).order_by("pk"):
        reviews[review.assessment_id] = review
    return [(c, reviews.get(c.assessment_id)) for c in candidates]


def reviewed_ranking(brief, version, *, reviews=None):
    profile = ScoringProfile.for_ranking(version)
    if reviews is None:
        reviews = latest_reviews(brief)
    pairs = [
        (c, r)
        for c, r in reviews
        if r
        and r.profile_id == version
        and r.status == "complete"
        and displayable(c.assessment.result)
    ]
    by_channel = {c.channel_id: r for c, r in pairs}
    rows = rank_candidates(
        [c for c, _ in pairs], profile, {key: r.decision["fit"] for key, r in by_channel.items()}
    )
    for row in rows:
        row["review_id"] = by_channel[row["channel_id"]].pk
    return rows
