"""Build reviewer rankings and the score-free portion of a revealed creator card."""

from itertools import groupby
from operator import itemgetter
from urllib.parse import urlencode

from .scoring import bucket_one_score, normalized_components


def _reviewed_row(candidate, profile, review):
    channel = candidate.channel_id
    if not isinstance(review, dict) or review.get("assessment_id") != candidate.assessment_id:
        raise ValueError(f"{channel}: supply a fit review for the current assessment.")
    label, sentence = review.get("label"), review.get("sentence")
    if label not in profile.package["fit"] or not isinstance(sentence, str) or not sentence.strip():
        raise ValueError(f"{channel}: expected a reviewed fit label and approved sentence.")
    assessment = candidate.assessment.result
    bucket, coverage = assessment["bucket"], assessment["coverage"]
    example = next((v for v in coverage["videos"] if v["video_id"] == review.get("video_id")), None)
    if example is None:
        raise ValueError(f"{channel}: the dated fit video is missing from this assessment.")
    components = normalized_components(profile.package, label, assessment["intent"], bucket)
    fit, intent = components["fit"], components["intent"]
    if bucket == 1:
        breakdown = bucket_one_score(coverage, fit, intent)
    else:
        breakdown = {"fit": 55 * fit, "intent": 45 * intent, "score": 55 * fit + 45 * intent}
    return {
        "channel_id": channel,
        "assessment_id": candidate.assessment_id,
        "profile_version": profile.version,
        "bucket": bucket,
        "score": breakdown["score"],
        "breakdown": breakdown,
        "normalized": components,
        "fit_sentence": sentence.strip(),
        "fit_example": {
            "published_on": example["published_on"],
            "url": "https://www.youtube.com/watch?" + urlencode({"v": example["video_id"]}),
            "language": example["language"],
        },
        "audience_geography": "unknown",
    }


def rank_candidates(candidates, profile, reviews):
    rows = []
    for candidate in candidates:
        if candidate.assessment_id and candidate.assessment.result.get("bucket") in (1, 2):
            rows.append(_reviewed_row(candidate, profile, reviews.get(candidate.channel_id)))
    extra = reviews.keys() - {r["channel_id"] for r in rows}
    if extra:
        raise ValueError(
            "Review supplied for ineligible or unknown channel: " + ", ".join(sorted(extra))
        )
    rows.sort(key=lambda row: (row["bucket"], -row["score"], row["channel_id"]))
    for _, bucket_rows in groupby(rows, key=itemgetter("bucket")):
        for rank, row in enumerate(bucket_rows, 1):
            row["rank"] = rank
    return rows


def reviewed_fit_fields(row):
    card = {
        k: row[k] for k in ("channel_id", "bucket", "rank", "fit_sentence", "audience_geography")
    }
    card["fit_example"] = {k: row["fit_example"][k] for k in ("url", "published_on", "language")}
    return card


def brand_card(row, *, recognition):
    """Project ranking fields using the delivery's stored first-recognition response."""
    if recognition in ("Yes", "No", "Unsure"):
        return reviewed_fit_fields(row)
    return {"channel_id": row["channel_id"]}
