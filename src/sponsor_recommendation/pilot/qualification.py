"""Deterministic assessment of one approved brief's dated creator observations."""

from calendar import monthrange
from datetime import date
from statistics import median

from .intent import observed_intent
from .sponsorship import sponsorship_coverage


def six_months_before(day):
    year, month = divmod(day.year * 12 + day.month - 7, 12)
    month += 1
    return date(year, month, min(day.day, monthrange(year, month)[1]))


def sponsorship_sample(uploads, cutoff):
    start = six_months_before(cutoff)
    dated = []
    seen = set()
    for upload in uploads:
        video_id = upload["video_id"]
        if not isinstance(video_id, str) or not video_id.strip() or video_id in seen:
            raise ValueError("Expected unique, nonempty video IDs")
        seen.add(video_id)
        day = date.fromisoformat(upload["published_on"])
        if day < cutoff:
            dated.append((day, video_id))
    dated.sort()
    selected = [entry for entry in dated if entry[0] >= start]
    if len(selected) < 30:
        selected = dated[-30:]
    elif len(selected) > 50:
        remaining = list(selected)
        first, last = remaining[0][0].toordinal(), remaining[-1][0].toordinal()
        selected = []
        for i in range(50):
            target = first * 49 + (last - first) * i
            nearest = min(
                remaining, key=lambda item: (abs(item[0].toordinal() * 49 - target), item)
            )
            remaining.remove(nearest)
            selected.append(nearest)
        selected.sort()
    return {
        "start": min(start, selected[0][0]).isoformat() if selected else start.isoformat(),
        "cutoff": cutoff.isoformat(),
        "ids": [video for _, video in selected],
        "earliest": selected[0][0].isoformat() if selected else None,
        "latest": selected[-1][0].isoformat() if selected else None,
    }


def format_reach(window, requested):
    formats = ("Long-form", "Shorts") if requested == "Either" else (requested,)
    newest = sorted(window, key=lambda u: (u["published_on"], u["video_id"]), reverse=True)
    result = {}
    for fmt in formats:
        selected = [u for u in newest if u.get("format") == fmt][:10]
        counts = [u.get("views") for u in selected]
        observed = bool(counts) and all(type(n) is int and n >= 0 for n in counts)
        middle = median(counts) if observed else None
        reason = None
        if len(selected) < 5:
            reason = "too_few_uploads"
        elif middle is None:
            reason = "unknown_views"
        elif middle < 1000:
            reason = "low_median_views"
        result[fmt] = {
            "ids": [u["video_id"] for u in selected],
            "count": len(selected),
            "median_views": middle,
            "qualified": reason is None,
            "reason": reason,
        }
    return result


def assess(brief, evidence, cutoff):
    uploads = evidence["uploads"]
    if not isinstance(uploads, list):
        raise ValueError("uploads must be an inventory list")
    sample = sponsorship_sample(uploads, cutoff)
    window = [u for u in uploads if sample["start"] <= u["published_on"] < sample["cutoff"]]
    indexed = {u["video_id"]: u for u in window}
    coverage = sponsorship_coverage([indexed[vid] for vid in sample["ids"]], brief.payload())
    return {
        "sample": sample,
        "reach": format_reach(window, brief.details["placement_format"]),
        "coverage": coverage,
        "intent": observed_intent(window),
    }
