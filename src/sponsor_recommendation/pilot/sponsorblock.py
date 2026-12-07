"""Retrieve precise sponsor passage locators for an individual YouTube video."""

import math
from urllib.parse import urlencode

from .evidence import SourceError, allowed, fetch_json, observe
from .review import watch


def valid_interval(start, end):
    return (
        all(type(v) in (int, float) and math.isfinite(v) for v in (start, end)) and 0 <= start < end
    )


def sponsor_segments(brief, video_id, *, opener=None):
    source = "sponsorblock"
    url = "https://sponsor.ajay.app/api/skipSegments?" + urlencode(
        {"videoID": video_id, "category": "sponsor"}
    )
    if not allowed(source, "derive"):
        raise SourceError(source, "segments", "permission_denied")
    try:
        raw = fetch_json(source, "segments", url, opener=opener)
    except SourceError as exc:
        if exc.outcome != "missing":
            raise
        raw = []
    if not isinstance(raw, list):
        raise SourceError(source, "segments", "unavailable")
    segments = {}
    diagnostics = []
    for entry in raw:
        if not isinstance(entry, dict) or entry.get("category") != "sponsor":
            continue
        bounds = entry.get("segment")
        key = entry.get("UUID")
        if (
            not isinstance(key, str)
            or not key
            or not isinstance(bounds, list)
            or len(bounds) != 2
            or not valid_interval(*bounds)
        ):
            diagnostics.append("invalid_interval")
            continue
        start, end = bounds
        segments[key] = {
            "id": key,
            "start": start,
            "end": end,
            "url": watch(video_id, t=int(start)),
        }
    outcome = "partial" if diagnostics else ("complete" if segments else "miss")
    ordered = sorted(segments.values(), key=lambda s: (s["start"], s["end"], s["id"]))
    obs = observe(
        brief,
        source,
        video_id,
        {"segments": ordered, "diagnostics": diagnostics},
        locator=url,
        outcome=outcome,
    )
    return {
        "segments": [{**s, "source_refs": [obs.pk]} for s in ordered],
        "diagnostics": diagnostics,
        "outcome": outcome,
        "source_refs": [obs.pk],
    }
