"""Human-readable summaries derived from one immutable creator assessment."""

import re
from datetime import date
from urllib.parse import parse_qs, urlsplit

from .review import watch

REASONS = {
    "incomplete_comment_sample": "Some comment samples still need review.",
    "insufficient_reach": "No requested format has at least five uploads and 1,000 median views.",
    "insufficient_buying_intent": "At least five distinct commenters must show buying intent.",
    "insufficient_sponsorship_coverage": "Check at least 80% of the sample or verify a direct rival sponsorship.",
    "unresolved_product": "Identify which product the sponsor promoted.",
    "unresolved_disclosure": "Verify a possible paid disclosure.",
    "incomplete_inventory": "The upload history is incomplete.",
    "unknown_channel_history": "The channel creation date is missing.",
    "insufficient_channel_history": "The channel has less than six months of history.",
    "unknown_intent_rate": "View counts are missing for some comment samples.",
}
NOTES = {
    "abstained": "Decision deferred",
    "unchecked_links": "Sources left unchecked",
    "qualified, no contact route": "Business contact needed",
    "return_to_qualification": "Recheck buying intent",
    "complete": "Review complete",
}


def summary(result, review=None):
    coverage = result.get("coverage", {})
    intent = result.get("intent", {})
    samples = intent.get("videos", [])
    partial = sum(v["status"] == "partial" for v in samples)
    reasons = result.get("reasons", [])
    bucket = result.get("bucket")
    reach = result.get("reach", {})
    fmt, best = max(
        reach.items(),
        key=lambda r: (bool(r[1]["qualified"]), r[1]["median_views"] or 0),
        default=("", {}),
    )
    sampled = coverage.get("sampled", 0)
    checked = coverage.get("assessable", 0)
    label = NOTES.get(review.status, "") if review else ""
    if review and review.status == "complete":
        kind, status, note = "done", "Completed", "Evidence and contact checked"
    elif bucket:
        kind, status, note = "ready", "Ready for review", "Verify evidence and contact"
    elif "incomplete_comment_sample" in reasons:
        kind, status, note = (
            "comments",
            "Check comments",
            f"{partial} of {len(samples)} comment samples need review",
        )
        if partial == 1:
            note = note.replace("samples need", "samples needs")
    elif "insufficient_reach" in reasons:
        kind, status = "reach", "Check reach"
        note = (
            "Check upload formats" if not best.get("count") else "Review views and upload formats"
        )
    elif "insufficient_sponsorship_coverage" in reasons:
        kind, status, note = "sponsors", "Check sponsors", f"{checked} of {sampled} videos assessed"
    else:
        kind, status, note = (
            "other",
            "Check evidence",
            REASONS.get(reasons[0] if reasons else "", "Review the source material."),
        )
    return {
        "kind": kind,
        "status": status,
        "note": label or note,
        "headline": note,
        "reasons": [REASONS.get(r, "Review the source material.") for r in reasons],
        "median": f"{best['median_views']:,.0f}" if best.get("median_views") is not None else "—",
        "format": fmt,
        "count": best.get("count", 0),
        "checked": checked,
        "sampled": sampled,
        "partial": partial,
        "placements": sum(len(v["placements"]) for v in coverage.get("videos", [])),
        "buyers": intent.get("distinct", 0),
        "read": intent.get("read", 0),
        "has_intent": bool(intent.get("read") or intent.get("state") == "observed"),
    }


def can_label(video, proposal):
    comments = video.get("comments", [])
    available = video.get("available_top_level")
    return (
        video.get("comment_status") == "partial"
        and 0 < len(comments) <= 100
        and type(available) is int
        and len(comments) == min(100, available)
        and any(
            h.get("video_id") == video["video_id"] and h.get("task") == "intent"
            for h in proposal.get("holds", [])
        )
        and len({c["id"] for c in comments}) == len(comments)
        and all(c.get("text", "").strip() and c.get("parent_id") is None for c in comments)
    )


def _issue(task, reason):
    if task == "intent":
        if reason == "unsupported_citation":
            return "Gemini’s quote did not match the original comment."
        if reason == "incomplete_comment_batch":
            return "Gemini left some comments unclassified."
        return "The buying intent labels need verification."
    if task == "fit":
        return "Check whether the video addresses the buyer’s problem. The topic match could not be verified."
    if task == "reach":
        return "Check the upload format and recent views."
    if task in ("video", "spoken_review", "sponsorship"):
        return "Check the audio and description for paid disclosures."
    return "Some source evidence is missing. Check the original video."


def evidence_rows(result, links):
    proposal = result.get("proposal", {})
    clips = {v["video_id"]: v for v in proposal.get("videos", []) if "video_id" in v}
    holds = {}
    for h in proposal.get("holds", []):
        if h.get("video_id"):
            holds.setdefault(h["video_id"], {})[h["task"]] = _issue(h["task"], h["reason"])
    sample = {v["video_id"]: v for v in result.get("coverage", {}).get("videos", [])}
    intent = {v["video_id"]: v for v in result.get("intent", {}).get("videos", [])}
    rows = []
    titles = {}
    comments = {}
    for v in proposal.get("inventory", {}).get("uploads", []) or list(sample.values()):
        if "video_id" not in v:
            continue
        vid = v["video_id"]
        day = date.fromisoformat(v["published_on"]).strftime("%d %b %Y").lstrip("0")
        raw = v.get("title", "").strip()
        title = re.split(r"\s+#", raw, maxsplit=1)[0].strip() or raw or f"Upload from {day}"
        titles[vid] = title
        issues = holds.get(vid, {})
        depth = intent.get(vid, {})
        partial = depth.get("status") == "partial"
        if not partial and v.get("comment_status") == "complete":
            issues.pop("intent", None)
        if v.get("spoken_reviewed"):
            issues.pop("spoken_review", None)
        if partial:
            issues.setdefault("intent", "The comment sample is incomplete.")
        sampled = vid in sample
        if (
            sampled
            and not sample[vid]["assessable"]
            and "insufficient_sponsorship_coverage" in result.get("reasons", [])
        ):
            issues.setdefault("spoken_review", _issue("spoken_review", ""))
        if sample.get(vid, {}).get("unresolved_rival"):
            issues["product"] = REASONS["unresolved_product"]
        for c in v.get("comments", []):
            if "id" in c:
                comments[c["id"]] = c.get("text", "")
        rows.append(
            {
                "upload": v,
                "clip": clips.get(vid, {}),
                "coverage": sample.get(vid, {}),
                "title": title,
                "date": day,
                "issues": list(dict.fromkeys(issues.values())),
                "partial": partial,
                "can_label": partial and can_label(v, proposal),
                "sampled": sampled,
                "intent": depth,
                "url": watch(vid),
                "views": f"{v['views']:,}" if v.get("views") is not None else "",
                "issue": "Check comments"
                if partial
                else "Check topic"
                if "fit" in issues
                else "Check evidence",
            }
        )
    checks = []
    buyers = []
    for item in result.get("intent", {}).get("evidence", []):
        vid, cid = item["video_id"], item["comment_id"]
        buyers.append(
            {
                "title": titles.get(vid, "Watch video"),
                "text": comments.get(cid, ""),
                "url": watch(vid, lc=cid),
                "video_id": vid,
                "comment_id": cid,
            }
        )
    for url in links.get("links", []):
        query = parse_qs(urlsplit(url).query)
        video = titles.get(query.get("v", [""])[0], "Video")
        text = ""
        if "lc" in query:
            text = comments.get(query["lc"][0], "")
            name = f"Comment on {video}"
        elif "t" in query:
            name = f"Disclosure at {query['t'][0]}s · {video}"
        else:
            name = video if "v" in query else "Creator channel"
        checks.append({"url": url, "name": name, "text": text, "comment": "lc" in query})
    return {
        "evidence": rows,
        "checks": checks,
        "fit_choices": [
            (vid, titles.get(vid, f"Video from {item['published_on']}"))
            for vid, item in sample.items()
        ],
        "buyers": buyers,
        "attention": sum(bool(row["issues"]) and not row["partial"] for row in rows),
        "topic_only": all(
            row["issue"] == "Check topic" for row in rows if row["issues"] and not row["partial"]
        ),
        "comment_videos": len(intent),
    }
