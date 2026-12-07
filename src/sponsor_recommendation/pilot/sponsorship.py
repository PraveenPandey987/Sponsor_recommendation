"""Classify reviewed disclosures for the current brief's competitive boundary."""


def placement_scope(claim, brief):
    product = (claim.get("product") or "").strip().casefold()
    review = claim.get("scope")
    if review not in (None, "direct", "adjacent", "unresolved"):
        raise ValueError("Unknown product scope")
    if not product:
        rivals = {r.strip().casefold() for r in brief.get("rivals", [])}
        if (
            claim["advertiser"].strip().casefold() in rivals
            or claim.get("plausible_direct") is True
        ):
            return "unresolved"
        return "adjacent" if review == "adjacent" else "unresolved"
    if review:
        return review
    if product == brief["out_of_scope"].strip().casefold():
        return "adjacent"
    if product in {brief[k].strip().casefold() for k in ("in_scope", "boundary")}:
        return "direct"
    return "unresolved"


def assess_video(upload, brief):
    placements = []
    for claim in upload.get("placements", []):
        if not isinstance(claim, dict):
            raise ValueError("Expected a reviewed placement object")
        if claim.get("paid") is not True or not all(
            isinstance(claim.get(k), str) and claim[k].strip() for k in ("advertiser", "disclosure")
        ):
            continue
        placements.append(
            {
                "advertiser": claim["advertiser"],
                "product": claim.get("product"),
                "scope": placement_scope(claim, brief),
                "disclosure": claim["disclosure"],
                "timestamp": claim.get("timestamp"),
                "reviewed_on": claim.get("reviewed_on"),
                **{
                    k: claim[k]
                    for k in (
                        "source_refs",
                        "end",
                        "language",
                        "extractor",
                        "evidence_id",
                        "promo_code",
                        "landing_url",
                    )
                    if k in claim
                },
            }
        )
    spoken = upload.get("spoken_reviewed") is True
    assessable = bool(placements) or spoken
    return {
        "video_id": upload["video_id"],
        "published_on": upload["published_on"],
        "language": upload.get("language") or "unknown",
        "assessable": assessable,
        "reason": "disclosure"
        if placements
        else ("spoken_review" if spoken else "insufficient_evidence"),
        "unresolved_rival": any(p["scope"] == "unresolved" for p in placements),
        "placements": placements,
    }


def sponsorship_coverage(selected, brief):
    videos = [assess_video(video, brief) for video in selected]
    by_language = {}
    for video in videos:
        totals = by_language.setdefault(video["language"], {"assessable": 0, "sampled": 0})
        totals["sampled"] += 1
        totals["assessable"] += int(video["assessable"])
    return {
        "sampled": len(videos),
        "assessable": sum(v["assessable"] for v in videos),
        "videos": videos,
        "by_language": by_language,
    }
