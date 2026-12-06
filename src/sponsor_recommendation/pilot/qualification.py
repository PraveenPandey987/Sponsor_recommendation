"""Deterministic assessment of one approved brief's dated creator observations."""

from calendar import monthrange
from datetime import date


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


def assess(brief, evidence, cutoff):
    uploads = evidence["uploads"]
    if not isinstance(uploads, list):
        raise ValueError("uploads must be an inventory list")
    return {"sample": sponsorship_sample(uploads, cutoff)}
