from dataclasses import dataclass
from datetime import date
from itertools import chain

from django.db import transaction
from django.utils import timezone

from .models import Candidate, DiscoveryHit


@dataclass(frozen=True)
class Query:
    track: str
    kind: str
    text: str
    language: str


def competitor_queries(brief):
    for language in dict.fromkeys(brief["languages"]):
        for rival in dict.fromkeys(brief.get("rivals", [])):
            yield Query("A", "rival", rival, language)
        yield Query("A", "niche", brief["niche"], language)


def buyer_queries(brief):
    translations = brief.get("search_phrases", {})
    for language in dict.fromkeys(brief["languages"]):
        terms = translations.get(language, brief)
        for kind in ("problem", "activity"):
            yield Query("B", kind, terms[kind], language)


@transaction.atomic
def retain_hit(brief, query, result):
    candidate, _ = Candidate.objects.get_or_create(brief=brief, channel_id=result["channel_id"])
    disclosure = result.get("disclosure") or None
    fit = result.get("fit_evidence", "")
    if query.track == "B" and not fit:
        fit = (
            f"Video “{result['title']}” surfaced for {query.kind} search "
            f"“{query.text}” for the brief’s buyer, {brief.details['buyer']}."
        )
    fields = {
        "title": result["title"],
        "published_on": date.fromisoformat(result["published_on"]),
        "timestamp": result.get("timestamp"),
        "disclosure": disclosure,
        "advertiser": result.get("advertiser") if disclosure else None,
        "product": result.get("product") if disclosure else None,
        "reviewed_on": result.get("reviewed_on") or timezone.localdate(),
        "fit_evidence": fit,
    }
    DiscoveryHit.objects.update_or_create(
        candidate=candidate,
        track=query.track,
        kind=query.kind,
        query=query.text,
        language=query.language,
        video_id=result["video_id"],
        defaults=fields,
    )


def discover(brief, source, track="both"):
    if not brief.approved:
        raise ValueError("Discovery requires an approved brief.")
    payload = brief.payload()
    queries = chain(competitor_queries(payload), buyer_queries(payload))
    for query in queries:
        if track != "both" and query.track != track:
            continue
        for result in source.search(query.text, query.language):
            retain_hit(brief, query, result)
