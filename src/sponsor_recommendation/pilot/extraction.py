"""Replay validated, versioned judgments only while their sources remain permitted."""

import hashlib
import json

from .evidence import SourceError, allowed, observe
from .gemini import PROMPT_VERSION, SCHEMA_VERSION
from .judgments import fit_judgment, intent_labels, sponsor_claims
from .metering import cache_hit
from .models import SourceObservation

VALIDATORS = {"sponsorship": sponsor_claims, "fit": fit_judgment, "intent": intent_labels}
TARGETING = (
    "product",
    "category",
    "buyer",
    "problem",
    "activity",
    "languages",
    "boundary",
    "in_scope",
    "out_of_scope",
    "rivals",
    "niche",
)


def extract(model, brief, task, video_id, evidence):
    refs = sorted({pk for item in evidence for pk in item["source_refs"]})
    observations = list(SourceObservation.objects.filter(brief=brief, pk__in=refs).defer("payload"))
    if (
        not refs
        or len(observations) != len(refs)
        or any(not item.permits("extract") or not item.permits("derive") for item in observations)
        or not all(allowed("gemini", use) for use in ("retrieve", "derive"))
    ):
        raise SourceError("gemini", task, "permission_denied")
    payload = brief.payload()
    targeting = {key: payload[key] for key in TARGETING if key in payload}
    revision = getattr(brief, "revision", None)
    fields = ("id", "language", "text", "start", "end")
    citation_inputs = [{k: item[k] for k in fields if k in item} for item in evidence]
    identity = [
        revision,
        targeting,
        task,
        video_id,
        citation_inputs,
        refs,
        model.model,
        PROMPT_VERSION,
        SCHEMA_VERSION,
    ]
    key = hashlib.sha256(json.dumps(identity, sort_keys=True, allow_nan=False).encode()).hexdigest()
    cached = (
        SourceObservation.objects.filter(brief=brief, source="gemini", external_id=key)
        .order_by("pk")
        .first()
    )
    if cached and cached.permits("derive"):
        cache_hit("gemini")
        return {**cached.payload, "observation_id": cached.pk}
    generated = model.generate(task, video_id, targeting, citation_inputs)
    parsed = VALIDATORS[task](generated.pop("judgment"), evidence)
    result = {**generated, "result": parsed, "source_refs": refs}
    stored = observe(brief, "gemini", key, result, locator=f"{task}/{video_id}")
    return {**result, "observation_id": stored.pk}
