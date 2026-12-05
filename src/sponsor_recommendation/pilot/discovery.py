from dataclasses import dataclass
from datetime import date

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


@transaction.atomic
def retain_hit(brief, query, result):
    candidate, _ = Candidate.objects.get_or_create(brief=brief, channel_id=result["channel_id"])
    disclosure = result.get("disclosure") or None
    fields = {
        "title": result["title"],
        "published_on": date.fromisoformat(result["published_on"]),
        "timestamp": result.get("timestamp"),
        "disclosure": disclosure,
        "advertiser": result.get("advertiser") if disclosure else None,
        "product": result.get("product") if disclosure else None,
        "reviewed_on": result.get("reviewed_on") or timezone.localdate(),
        "fit_evidence": result.get("fit_evidence", ""),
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


def discover(brief, source):
    if not brief.approved:
        raise ValueError("Discovery requires an approved brief.")
    for query in competitor_queries(brief.payload()):
        for result in source.search(query.text, query.language):
            retain_hit(brief, query, result)
