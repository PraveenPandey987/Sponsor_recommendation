"""Evaluate human reference labels against allowed, versioned extraction inputs."""

import os
import re
from collections import Counter, defaultdict
from datetime import date
from urllib.parse import parse_qs, urlsplit

from django.contrib.auth import get_user_model
from django.core import signing
from django.db import transaction
from django.utils import timezone

from .calibration import validate_package
from .evidence import allowed, permitted_refs
from .extraction import TARGETING, VALIDATORS
from .gemini import PROMPT_VERSION, SCHEMA_VERSION, GeminiFlash
from .judgments import UnsupportedJudgment
from .models import Qualification, ScoringProfile, SourceObservation
from .ranking import rank_candidates
from .revisions import revision_digest

LABELS = {
    "sponsorship": {"positive", "negative", "ambiguous"},
    "intent": {"relevant", "off_topic"},
    "fit": {"weak", "moderate", "strong"},
}


def require(condition, message):
    if not condition:
        raise ValueError(message)


def named(value):
    return isinstance(value, str) and bool(value.strip())


def validate_manifest(manifest):
    profile = manifest["profile"]
    require(
        manifest.get("origin") == "pilot"
        and "fixture"
        not in (str(profile.get("version")) + str(profile.get("extraction_version"))).casefold(),
        "A fixture or synthetic package cannot qualify as live pilot evidence.",
    )
    validate_package(profile)
    require(
        any(
            language.lower().split("-")[0] not in ("en", "english")
            for language in profile["regional_languages"]
        ),
        "Select a regional-language stratum for the pilot.",
    )
    require(
        profile["extraction_version"] == PROMPT_VERSION,
        "Profile extraction version must match the production prompt.",
    )
    require(
        re.fullmatch(r"gemini-[0-9][a-z0-9.\-]*flash[a-z0-9.\-]*", manifest["model"])
        and named(manifest["model_version"])
        and "flash" in manifest["model_version"]
        and "latest" not in manifest["model_version"],
        "Supply a version-pinned Gemini Flash model.",
    )
    approval = manifest["permission"]
    require(
        named(approval["id"])
        and named(approval["approved_by"])
        and date.fromisoformat(approval["valid_through"]) >= timezone.localdate(),
        "An active source-permission record is required.",
    )
    require(
        get_user_model()
        .objects.filter(username=approval["approved_by"], is_staff=True, is_active=True)
        .exists(),
        "Unknown lead on the source-permission record.",
    )
    require(
        isinstance(approval["sources"], list) and approval["sources"], "List the approved sources."
    )
    cases = manifest["cases"]
    ids = [c["id"] for c in cases]
    require(
        cases and all(map(named, ids)) and len(set(ids)) == len(ids),
        "Each reference needs a unique evidence ID.",
    )
    for case in cases:
        truth = LABELS.get(case["task"], set())
        require(
            case["truth"] in truth
            and named(case["reviewer"])
            and type(case["review_seconds"]) is int
            and case["review_seconds"] > 0,
            f"Invalid human reference or review time for {case['id']}.",
        )
    require(
        len({(c["task"], c["source_id"], c["selector"]) for c in cases}) == len(cases),
        "Duplicate source and selector for the same task.",
    )
    for key, required in (
        ("format", {"Long-form", "Shorts"}),
        ("niche", set(profile["niches"])),
        ("language", set(profile["regional_languages"])),
    ):
        missing = required - {c[key] for c in cases}
        require(not missing, f"Missing sample {key}: {', '.join(sorted(missing))}")
    require(any(c.get("code_switching") is True for c in cases), "Missing code-switching evidence.")
    for task, labels in LABELS.items():
        missing = labels - {c["truth"] for c in cases if c["task"] == task}
        require(not missing, f"Missing {task} reference labels: {', '.join(sorted(missing))}")


def sample_input(case, permission):
    obs = SourceObservation.objects.select_related("brief").filter(pk=case["source_id"]).first()
    require(
        obs
        and obs.source in permission["sources"]
        and all(obs.permits(u) for u in ("extract", "derive", "export"))
        and obs.brief.approved,
        f"Missing source or permission for {case['id']}.",
    )
    require(
        obs.brief.niche == case["niche"], f"Sample niche disagrees with source for {case['id']}."
    )
    vid, selector, task = case["video_id"], case["selector"], case["task"]
    require(
        parse_qs(urlsplit(obs.locator).query).get("v") == [vid],
        f"Source video disagrees for {case['id']}.",
    )
    payload = obs.payload
    if task == "intent":
        require(
            obs.source == "youtube" and obs.external_id.startswith("comments:"),
            "Intent needs a recorded YouTube comment.",
        )
        text = next((r["text"] for r in payload["comments"] if r["id"] == selector), None)
    elif obs.source == "youtube":
        require(
            obs.external_id == "video:" + vid
            and selector
            in (("description",) if task == "sponsorship" else ("title", "description")),
            "Select a dated video field.",
        )
        text = payload[selector]
    else:
        require(
            obs.source in ("transcript", "audio") and selector == "passage",
            "Select a recorded, permitted spoken passage.",
        )
        text = payload["text"]
    require(named(text), f"Missing source text for {case['id']}.")
    video = (
        obs.brief.observations.filter(
            source="youtube", external_id="video:" + vid, removed_at__isnull=True
        )
        .order_by("-pk")
        .first()
    )
    if "reference_id" in case:
        from .reference_review import check_reference

        check_reference(case, video)
    require(
        video
        and video.permits("derive")
        and video.permits("export")
        and (
            video.payload["format"] == case["format"]
            or (video.payload["format"] == "unknown" and "reference_id" in case)
        ),
        f"Missing matching observed video format for {case['id']}.",
    )
    citation = {
        "id": case["id"],
        "text": text,
        "language": case["language"],
        "source_refs": [obs.pk],
    }
    if selector == "passage":
        citation.update(start=payload["start"], end=payload["end"])
    require(
        permitted_refs(payload.get("source_refs"), "extract")
        and permitted_refs(payload.get("source_refs"), "export"),
        "Upstream source permission is unavailable.",
    )
    brief = obs.brief.payload()
    return (
        {k: brief[k] for k in TARGETING if k in brief},
        citation,
        {
            "source": obs.source,
            "source_id": obs.pk,
            "video_id": vid,
            "revision": obs.revision,
            "observed_at": obs.observed_at.isoformat(),
            "video_revision": video.revision,
        },
    )


def prepared_inputs(manifest):
    validate_manifest(manifest)
    require(
        all(allowed("gemini", u) for u in ("retrieve", "derive", "export")),
        "Gemini source permission is required.",
    )
    return [sample_input(c, manifest["permission"]) for c in manifest["cases"]]


def signature(document):
    return signer().signature(revision_digest(document))


def signer():
    key = os.getenv("DJANGO_SECRET_KEY")
    require(
        named(key), "Configure the stable deployment DJANGO_SECRET_KEY for evidence signatures."
    )
    return signing.Signer(key=key, salt="pilot-readiness-v1")


def binding(manifest, inputs):
    return revision_digest(
        [
            manifest["origin"],
            manifest["permission"],
            manifest["profile"],
            manifest["model"],
            manifest["model_version"],
            manifest["cases"],
            manifest["references"],
            manifest["unrelated"],
            inputs,
            PROMPT_VERSION,
            SCHEMA_VERSION,
        ]
    )


def live_sample(manifest, inputs):
    model = GeminiFlash(os.getenv("GEMINI_API_KEY"), manifest["model"])
    authority = signer()
    results = []
    for case, (brief, citation, provenance) in zip(manifest["cases"], inputs, strict=True):
        task = case["task"]
        require(
            sample_input(case, manifest["permission"]) == (brief, citation, provenance)
            and all(allowed("gemini", use) for use in ("retrieve", "derive", "export")),
            "Source or permission changed during sampling.",
        )
        generated = model.generate(task, case["video_id"], brief, [citation], strict_version=True)
        require(
            generated["model"] == manifest["model_version"],
            f"Provider model version disagrees for {case['id']}.",
        )
        reason = None
        try:
            if "abstention" in generated:
                raise UnsupportedJudgment(generated["abstention"])
            value = VALIDATORS[task](generated["judgment"], [citation])
            if task == "fit":
                label = value["label"] if value["relevant"] else "weak"
            elif task == "intent":
                label = "relevant" if value[case["id"]]["buying_intent"] else "off_topic"
            else:
                label = "positive" if value else "negative"
        except UnsupportedJudgment as exc:
            label, reason = None, str(exc)
        results.append({"id": case["id"], "label": label, "abstention": reason, **provenance})
    document = {
        "binding": binding(manifest, inputs),
        "model": manifest["model_version"],
        "prompt": PROMPT_VERSION,
        "schema": SCHEMA_VERSION,
        "recorded_at": timezone.now().isoformat(),
        "results": results,
    }
    return {**document, "signature": authority.signature(revision_digest(document))}


def evaluate(manifest, inputs, recording):
    from secrets import compare_digest

    document = {k: v for k, v in recording.items() if k != "signature"}
    require(
        compare_digest(signature(document), recording.get("signature", "")),
        "Invalid recording signature.",
    )
    require(
        document["binding"] == binding(manifest, inputs),
        "Recording does not match the approved sample, active sources, model or profile.",
    )
    counts = defaultdict(dict)
    disputes = []
    results = []
    coverage = Counter()
    for case, row in zip(manifest["cases"], document["results"], strict=True):
        require(row["id"] == case["id"], "Model output ID disagrees.")
        subgroup = counts[case["task"]].setdefault(
            case["language"], {"match": 0, "error": 0, "abstain": 0}
        )
        outcome = (
            "abstain"
            if row["label"] is None
            else ("match" if row["label"] == case["truth"] else "error")
        )
        subgroup[outcome] += 1
        coverage[row["source"]] += 1
        if outcome != "match":
            disputes.append(row["id"])
        results.append(
            {
                **row,
                "reference": case["truth"],
                "outcome": outcome,
                "task": case["task"],
                "language": case["language"],
                "reviewer": case["reviewer"],
                "review_seconds": case["review_seconds"],
            }
        )
    decisions = manifest["adjudications"]
    require(
        isinstance(decisions, dict) and set(decisions) <= set(disputes),
        "Adjudications must refer to disputed evidence IDs.",
    )
    for d in decisions.values():
        require(
            named(d["by"])
            and named(d["reason"])
            and d["decision"] in ("retain_reference", "correct_reference", "exclude"),
            "Incomplete adjudication.",
        )
    lead = manifest["release"]
    require(
        lead["decision"] in ("approve", "hold")
        and named(lead["reason"])
        and get_user_model()
        .objects.filter(username=lead["by"], is_staff=True, is_active=True)
        .exists(),
        "An active pilot lead must record a release decision and reason.",
    )
    open_disputes = [
        k for k in disputes if k not in decisions or decisions[k]["decision"] != "retain_reference"
    ]
    return {
        "ready": False,
        "eligible_for_freeze": lead["decision"] == "approve" and not open_disputes,
        "profile": manifest["profile"]["version"],
        "model": document["model"],
        "prompt": document["prompt"],
        "schema": document["schema"],
        "recorded_at": document["recorded_at"],
        "binding": document["binding"],
        "permission": manifest["permission"],
        "counts": dict(counts),
        "results": results,
        "review_seconds": sum(c["review_seconds"] for c in manifest["cases"]),
        "source_coverage": dict(coverage),
        "disputed": disputes,
        "open_disputes": open_disputes,
        "adjudications": decisions,
        "release": lead,
    }


def stability(manifest, profile):
    refs = manifest["references"]
    require(
        len(refs) >= 2 and len({r["video_id"] for r in refs}) == len(refs),
        "Use distinct reference creators with dated examples.",
    )
    examples = {r["video_id"]: r for r in profile.package["examples"]}
    require(
        set(examples) == {row["video_id"] for row in refs}, "Rank every profile reference example."
    )
    candidates = []
    reviews = {}
    for index, row in enumerate([*refs, manifest["unrelated"]]):
        assessment = (
            Qualification.objects.select_related("candidate__brief", "candidate__assessment")
            .filter(pk=row["assessment_id"])
            .first()
        )
        require(
            assessment
            and assessment.candidate.assessment_id == assessment.pk
            and assessment.result.get("bucket") in (1, 2)
            and assessment.result.get("source_refs")
            and all(
                permitted_refs(assessment.result["source_refs"], u) for u in ("derive", "export")
            ),
            "Require current qualified and permitted reference assessments.",
        )
        channel = assessment.candidate.channel_id
        require(channel not in reviews, "Reference and unrelated creators must be distinct.")
        if index < len(refs):
            example = examples[row["video_id"]]
            require(
                example["label"] == row["label"]
                and example["niche"] == assessment.candidate.brief.niche
                and example["distinct"] == assessment.result["intent"]["distinct"]
                and example["rate_per_1000"] == assessment.result["intent"]["rate_per_1000"],
                "Profile scoring example disagrees with the reviewed assessment.",
            )
            require(
                any(
                    c["video_id"] == row["video_id"]
                    and c["task"] == "fit"
                    and c["source_id"] in assessment.result["source_refs"]
                    and c["truth"] == row["label"]
                    and c["language"] == example["language"]
                    and c["format"] == example["format"]
                    for c in manifest["cases"]
                ),
                "Missing matching reviewed fit reference.",
            )
            observed = next(
                (
                    v
                    for v in assessment.result["coverage"]["videos"]
                    if v["video_id"] == row["video_id"]
                ),
                {},
            )
            require(
                observed.get("published_on") == example["published_on"],
                "Reference publication date disagrees.",
            )
            for field in ("buyer", "problem", "activity"):
                require(
                    example[field] == assessment.candidate.brief.details.get(field),
                    "Reference buyer, problem or use context disagrees with the brief.",
                )
        candidates.append(assessment.candidate)
        reviews[channel] = row
    original = rank_candidates(
        candidates[:-1], profile, {c.channel_id: reviews[c.channel_id] for c in candidates[:-1]}
    )
    expanded = rank_candidates(candidates, profile, reviews)

    def ordering(rows):
        return [[r["bucket"], r["channel_id"], r["score"]] for r in rows]

    before = ordering(original)
    after = ordering([r for r in expanded if r["channel_id"] != candidates[-1].channel_id])
    require(before == after, "Reference scores or within-bucket order changed.")
    return {
        "original": before,
        "replayed": after,
        "unrelated": candidates[-1].channel_id,
        "assessments": [r["assessment_id"] for r in refs],
    }


@transaction.atomic
def freeze(manifest, report):
    require(report["eligible_for_freeze"], "Release needs lead approval and resolved disputes.")
    package = manifest["profile"]
    profile, _ = ScoringProfile.objects.select_for_update().get_or_create(
        version=package["version"], defaults={"package": package}
    )
    if profile.frozen:
        require(
            {k: v for k, v in profile.package.items() if k != "release_report"} == package,
            "Profile version is frozen with different calibration.",
        )
    stored_report = profile.package.get("release_report") if profile.frozen else None
    profile.package = package.copy()
    report = {**report, "stability": stability(manifest, profile), "ready": True}
    if stored_report:
        require(
            stored_report == report,
            "Frozen release evidence differs. Use a new version.",
        )
    profile.package["release_report"] = report
    profile.frozen = True
    profile.save(update_fields=["package", "frozen"])
    return report


def replay_release(manifest, report):
    profile = ScoringProfile.objects.filter(pk=manifest["profile"]["version"], frozen=True).first()
    stored = profile.package.get("release_report") if profile else None
    if stored and report["eligible_for_freeze"]:
        current = {**report, "stability": stability(manifest, profile), "ready": True}
        if stored == current:
            return current
    return report
