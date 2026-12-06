"""Observed intent from purpose-selected videos and reviewed comment labels."""

from datetime import datetime


def _comment_order(comment):
    stamp = datetime.fromisoformat(comment["published_at"])
    if stamp.utcoffset() is None:
        raise ValueError("Comment timestamps must include a UTC offset.")
    return stamp, comment["id"]


def video_comments(upload):
    status = upload.get("comment_status", "unavailable")
    if status not in {"complete", "partial", "disabled", "unavailable"}:
        raise ValueError("Unknown comment_status")
    available = upload.get("available_top_level")
    if available is not None and (type(available) is not int or available < 0):
        raise ValueError("available_top_level must be a nonnegative integer")
    if status != "complete":
        return status, available, []
    unique = {c["id"]: c for c in upload["comments"] if c.get("parent_id") is None}
    available = len(unique) if available is None else available
    if available < len(unique) or len(unique) < min(100, available):
        return "partial", available, []
    newest = sorted(unique.values(), key=_comment_order, reverse=True)[:100]
    if any(type(c.get("buying_intent")) is not bool for c in newest):
        return "partial", available, []
    return status, available, newest


def observed_intent(window):
    relevant = (v for v in window if v.get("relevant") is True)
    selected = sorted(relevant, key=lambda v: (v["published_on"], v["video_id"]), reverse=True)[:10]
    depths = []
    evidence = {}
    view_counts = []
    for video in selected:
        status, available, comments = video_comments(video)
        depths.append(
            {
                "video_id": video["video_id"],
                "status": status,
                "available": available,
                "read": len(comments),
            }
        )
        if status != "complete":
            continue
        view_counts.append(video.get("views"))
        for c in comments:
            author = c.get("author")
            if c["buying_intent"] and isinstance(author, str) and author.strip():
                evidence.setdefault(author, {"video_id": video["video_id"], "comment_id": c["id"]})
    state = (
        "partial"
        if any(v["status"] == "partial" for v in depths)
        else ("observed" if view_counts else "unavailable")
    )
    views = (
        sum(view_counts)
        if view_counts and all(type(v) is int and v >= 0 for v in view_counts)
        else None
    )
    distinct = len(evidence)
    rate = 1000 * distinct / views if views and state == "observed" else None
    return {
        "state": state,
        "videos": depths,
        "read": sum(v["read"] for v in depths),
        "distinct": distinct,
        "views": views,
        "rate_per_1000": rate,
        "evidence": list(evidence.values()),
        "bucket1_intent_points": None if distinct and rate is not None else 0,
    }
