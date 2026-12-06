"""Score stored qualification evidence against one frozen pilot rubric."""

from calendar import monthrange
from collections import defaultdict
from datetime import date

from .calibration import replay


def _six_month_anniversary(day):
    year, month = divmod(day.year * 12 + day.month - 1 + 6, 12)
    month += 1
    return date(year, month, min(day.day, monthrange(year, month)[1]))


def sponsorship_points(videos):
    campaigns = defaultdict(dict)
    for video in videos:
        for claim in video["placements"]:
            if claim["scope"] == "direct":
                advertiser = claim["advertiser"].strip().casefold()
                campaigns[advertiser][video["video_id"]] = date.fromisoformat(video["published_on"])
    if not campaigns:
        return 0
    long_repeat = any(
        len(videos_by_id) >= 2
        and max(videos_by_id.values()) >= _six_month_anniversary(min(videos_by_id.values()))
        for videos_by_id in campaigns.values()
    )
    multiple_rivals = len(campaigns) >= 2
    if multiple_rivals and long_repeat:
        return 40
    if multiple_rivals or long_repeat:
        return 30
    return 15 if len(next(iter(campaigns.values()))) >= 2 else 10


def normalized_components(package, label, observation, bucket):
    state = observation["state"]
    rate = observation["rate_per_1000"]
    if state == "observed" and rate is not None:
        return {**replay(package, label, observation["distinct"], rate), "intent_state": state}
    if bucket == 2:
        raise ValueError("Bucket 2 needs a complete, measurable intent sample.")
    return {
        "fit": package["fit"][label],
        "intent": 0,
        "scaled_count": None,
        "scaled_rate": None,
        "intent_state": state,
    }


def bucket_one_score(coverage, fit, intent):
    sampled, assessable = coverage["sampled"], coverage["assessable"]
    known = bool(sampled) and 5 * assessable >= 4 * sampled
    videos = coverage["videos"]
    sponsored = sum(bool(v["placements"]) and v["assessable"] for v in videos)
    penalty = 10 * sponsored / assessable if known else 0
    points = sponsorship_points(videos)
    return {
        "sponsorship": points,
        "fit": 30 * fit,
        "intent": 20 * intent,
        "saturation": penalty,
        "saturation_known": known,
        "sponsored_videos": sponsored,
        "assessable": assessable,
        "sampled": sampled,
        "score": points + 30 * fit + 20 * intent - penalty,
    }
