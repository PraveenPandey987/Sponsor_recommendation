"""Collect provider evidence outside the worker lock and commit a provisional E2 revision."""

import os
from datetime import timedelta

from django.db import transaction
from django.utils import timezone

from . import video_analysis
from .evidence import SourceError, allowed, observe, permitted_refs
from .extraction import extract
from .gemini import DEFAULT_MODEL, PROMPT_VERSION, SCHEMA_VERSION, ExtractionError, GeminiFlash
from .judgments import UnsupportedJudgment
from .metering import cache_hit
from .models import Candidate
from .qualification import assess, format_reach, sponsorship_sample
from .revisions import record_revision, revision_digest
from .runs import RunFailure
from .sponsorblock import sponsor_segments
from .transcripts import spoken_packet
from .youtube_evidence import YouTubeEvidence


def _text(upload, key):
    return {
        "id": key,
        "text": upload[key],
        "source_refs": upload["source_refs"],
        "language": upload["language"],
    }


def _speech(passages):
    # A whole caption track needs cue times. A SponsorBlock clip keeps the segment bounds.
    for i, passage in enumerate(passages):
        excerpts = passage["cues"] if passage["segment_id"] == "track" else [passage]
        for j, excerpt in enumerate(excerpts):
            yield {
                "id": f"spoken-{i}-{j}",
                "text": excerpt["text"],
                "start": excerpt["start"],
                "end": excerpt["end"],
                "source_refs": passage["source_refs"],
                "language": passage["language"],
            }


class Collection:
    def __init__(self, candidate, cutoff):
        self.brief = candidate.brief
        self.channel = candidate.channel_id
        self.cutoff = cutoff
        self.provider = YouTubeEvidence(self.brief, os.getenv("YOUTUBE_API_KEY"))
        self.model = GeminiFlash(
            os.getenv("GEMINI_API_KEY"), os.getenv("GEMINI_MODEL") or DEFAULT_MODEL
        )
        self.refs = set()
        self.holds = []
        self.videos = []
        self.fits = []

    def hold(self, video_id, task, reason):
        self.holds.append({"video_id": video_id, "task": task, "reason": reason})

    def judge(self, task, video_id, citations):
        if not citations:
            self.hold(video_id, task, "missing_evidence")
            return None
        try:
            judgment = extract(self.model, self.brief, task, video_id, citations)
        except UnsupportedJudgment as exc:
            self.hold(video_id, task, str(exc))
            return None
        except SourceError as exc:
            if exc.outcome != "permission_denied":
                raise
            self.hold(video_id, task, exc.outcome)
            return None
        self.refs.add(judgment["observation_id"])
        return judgment

    def inventory(self):
        key = f"inventory:{self.brief.revision}:{self.cutoff}:{self.channel}"
        cached = (
            self.brief.observations.filter(source="youtube", external_id=key)
            .order_by("-pk")
            .first()
        )
        if (
            cached
            and cached.permits("derive")
            and permitted_refs(cached.payload["source_refs"], "derive")
        ):
            cache_hit("youtube")
            self.refs.add(cached.pk)
            return cached.payload["inventory"]
        inventory = self.provider.inventory(self.channel, self.cutoff)
        if inventory["inventory_complete"]:
            refs = inventory["source_refs"] + [
                i for v in inventory["uploads"] for i in v["source_refs"]
            ]
            row = observe(
                self.brief,
                "youtube",
                key,
                {"inventory": inventory, "source_refs": refs},
                locator=f"https://www.youtube.com/channel/{self.channel}",
            )
            self.refs.add(row.pk)
        return inventory

    def lookup(self, vid):
        row = (
            self.brief.observations.filter(source="sponsorblock", external_id=vid)
            .order_by("-pk")
            .first()
        )
        if row and row.permits("derive"):
            cache_hit("sponsorblock")
            return {
                "segments": [{**s, "source_refs": [row.pk]} for s in row.payload["segments"]],
                "outcome": row.outcome,
                "source_refs": [row.pk],
            }
        return sponsor_segments(self.brief, vid)

    def review_video(self, upload, lookup, packet):
        vid = upload["video_id"]
        reviewed = {p["segment_id"] for p in packet["passages"]}
        checks = []
        if not video_analysis.enabled() or any(p["full_video"] for p in packet["passages"]):
            return checks
        for segment in lookup["segments"] or [None]:
            if segment and segment["id"] in reviewed:
                continue
            try:
                check = video_analysis.analyze(self.brief, self.model, upload, segment)
            except UnsupportedJudgment as exc:
                self.hold(vid, "video", str(exc))
                continue
            checks.append(check)
            if check["full_video"]:
                upload["spoken_reviewed"] = True
            for claim in check["claims"]:
                upload["placements"].append(
                    {
                        **claim,
                        "source_refs": [*claim["source_refs"], check["observation_id"]],
                        "extractor": {
                            "model": check["model"],
                            "prompt_version": check["version"],
                            "schema_version": check["version"],
                        },
                    }
                )
        return checks

    def disclosures(self, upload, descriptions=None):
        vid = upload["video_id"]
        try:
            lookup = self.lookup(vid)
        except SourceError as exc:
            if exc.outcome not in {"permission_denied", "unavailable", "transient"}:
                raise
            lookup = {"segments": [], "source_refs": [], "outcome": exc.outcome}
        packet = spoken_packet(self.brief, upload, lookup["segments"])
        passages = packet["passages"]
        refs = set(upload["source_refs"] + lookup["source_refs"])
        for passage in passages:
            refs.update(passage["source_refs"])
        self.refs.update(refs)
        self.videos.append(
            {
                "video_id": vid,
                "description": upload["description"],
                "passages": passages,
                "segments": lookup["segments"],
                "segment_status": lookup["outcome"],
                "spoken_status": packet["outcome"],
                "source_refs": sorted(refs),
            }
        )
        sources = list(_speech(passages))
        if upload["description"].strip():
            sources.append(_text(upload, "description"))
        judgment = (
            self.judge("sponsorship", vid, sources)
            if descriptions is None
            else descriptions.get(vid)
        )
        upload["placements"] = []
        upload["spoken_reviewed"] = bool(judgment and any(p["full_video"] for p in passages))
        if judgment:
            for claim in judgment["result"]:
                upload["placements"].append(
                    {
                        **claim,
                        "source_refs": [*claim["source_refs"], judgment["observation_id"]],
                        "extractor": {
                            k: judgment[k] for k in ("model", "prompt_version", "schema_version")
                        },
                    }
                )
        checks = self.review_video(upload, lookup, packet)
        if checks:
            self.refs.update(c["observation_id"] for c in checks)
            video = self.videos[-1]
            video["video_checks"] = checks
            video["source_refs"] = sorted(refs | {c["observation_id"] for c in checks})
            video["spoken_status"] = "video_review" if upload["spoken_reviewed"] else "clip_review"
            # One read may also be disclosed in the description. Prefer its playback link.
            spoken = {
                (c["advertiser"].casefold(), (c["product"] or "").casefold())
                for c in upload["placements"]
                if c["timestamp"] is not None
            }
            upload["placements"] = [
                c
                for c in upload["placements"]
                if c["timestamp"] is not None
                or (c["advertiser"].casefold(), (c["product"] or "").casefold()) not in spoken
            ]
        if not upload["placements"] and not upload["spoken_reviewed"]:
            self.hold(vid, "spoken_review", "insufficient_evidence")
        return sources

    def descriptions(self, uploads):
        # With no permitted speech, only a cited paid description can count.
        result = {}
        active = [v for v in uploads if v["description"].strip()]
        for i in range(0, len(active), 10):
            batch = active[i : i + 10]
            inputs = [{**_text(v, "description"), "id": v["video_id"]} for v in batch]
            judgment = self.judge("sponsorship", batch[0]["video_id"], inputs)
            if not judgment:
                reason = self.holds[-1]["reason"]
                for v in batch[1:]:
                    self.hold(v["video_id"], "sponsorship", reason)
                continue
            for v in batch:
                vid = v["video_id"]
                result[vid] = {
                    **judgment,
                    "result": [c for c in judgment["result"] if c["evidence_id"] == vid],
                }
        return result

    def comments(self, upload):
        vid = upload["video_id"]
        data = self.provider.comments(vid, sample_key=f"{self.brief.revision}:{self.cutoff}")
        self.refs.update(data.pop("source_refs"))
        upload.update(data)
        if data["comment_status"] != "complete":
            self.hold(vid, "comments", data["comment_status"])
        elif data["comments"]:
            judgment = self.judge("intent", vid, data["comments"])
            if not judgment:
                upload["comment_status"] = "partial"
                return
            for comment in data["comments"]:
                comment["buying_intent"] = judgment["result"][comment["id"]]["buying_intent"]
                comment["source_refs"].append(judgment["observation_id"])

    def collect(self):
        try:
            inventory = self.inventory()
        except SourceError as exc:
            if exc.outcome not in {"missing", "unavailable"}:
                raise
            self.hold(None, "inventory", exc.outcome)
            inventory = {
                "name": "",
                "handle": "",
                "source_refs": [],
                "uploads": [],
                "inventory_complete": False,
            }
        inventory.update(
            brief_id=self.brief.pk, channel_id=self.channel, as_of=self.cutoff.isoformat()
        )
        self.refs.update(inventory["source_refs"])
        sample = sponsorship_sample(inventory["uploads"], self.cutoff)
        window = [
            v
            for v in inventory["uploads"]
            if sample["start"] <= v["published_on"] < sample["cutoff"]
        ]
        reach = format_reach(window, self.brief.details["placement_format"])
        viable = inventory["inventory_complete"] and any(r["qualified"] for r in reach.values())
        if not viable and inventory["inventory_complete"]:
            self.hold(None, "reach", "verify_format_and_reach_before_collecting_more_evidence")
        relevant = 0
        if viable and video_analysis.enabled():
            missing = [
                v for v in window if v["video_id"] in sample["ids"] and "duration_seconds" not in v
            ]
            if missing:
                durations = self.provider.durations([v["video_id"] for v in missing])
                for upload in missing:
                    upload["duration_seconds"] = durations.get(upload["video_id"])
        description_sources = {}
        if viable and not any(
            allowed(s, "retrieve") and allowed(s, "extract") for s in ("transcript", "audio")
        ):
            selected = [v for v in window if v["video_id"] in sample["ids"]]
            claims = self.descriptions(selected)
            for v in selected:
                description_sources[v["video_id"]] = self.disclosures(v, claims)
            preliminary = assess(self.brief, inventory, self.cutoff)
            if "insufficient_sponsorship_coverage" in preliminary["reasons"]:
                viable = False
                self.hold(None, "intent", "verify_sponsorship_before_collecting_comments")
        # Inventory is newest first. Reach uses all uploads, independently of the sponsor sample.
        for upload in inventory["uploads"]:
            self.refs.update(upload["source_refs"])
            if not viable:
                continue
            vid = upload["video_id"]
            sampled = vid in sample["ids"]
            if not sampled and relevant >= 10:
                continue
            if vid in description_sources:
                sources = description_sources[vid]
            else:
                sources = self.disclosures(upload) if sampled else [_text(upload, "description")]
            judgment = self.judge("fit", vid, [_text(upload, "title"), *sources])
            upload["relevant"] = bool(judgment and judgment["result"]["relevant"])
            if upload["relevant"]:
                if sampled:
                    self.fits.append(
                        {
                            **judgment["result"],
                            "video_id": vid,
                            "source_refs": [*judgment["source_refs"], judgment["observation_id"]],
                        }
                    )
                if relevant < 10:
                    self.comments(upload)
                    relevant += 1
        if inventory["inventory_complete"]:
            result = assess(self.brief, inventory, self.cutoff)
        else:
            self.hold(None, "inventory", "incomplete_inventory")
            result = assess(self.brief, {"uploads": []}, self.cutoff)
            result["reasons"] = ["incomplete_inventory"]
        if result["bucket"] == 2 and any(
            h["task"] == "sponsorship" and h["reason"] != "missing_evidence" for h in self.holds
        ):
            result.update(bucket=None, badges=[], reasons=["unresolved_disclosure"])
        fit = max(
            self.fits,
            key=lambda item: ("weak", "moderate", "strong").index(item["label"]),
            default=None,
        )
        refs = sorted(self.refs)
        result["source_refs"] = refs
        result["proposal"] = {
            "name": inventory["name"],
            "handle": inventory["handle"],
            "fit": fit,
            "holds": self.holds,
            "videos": self.videos,
            "inventory": inventory,
            "source_refs": refs,
            "extractor": {
                "model": self.model.model,
                "prompt_version": PROMPT_VERSION,
                "schema_version": SCHEMA_VERSION,
            },
        }
        return result


def collect_candidate(candidate, cutoff):
    try:
        return Collection(candidate, cutoff).collect()
    except (ExtractionError, SourceError) as exc:
        kind = exc.outcome if isinstance(exc, SourceError) else str(exc)
        retry = getattr(exc, "retry_at", None)
        if kind == "quota_deferred" and not retry:
            retry = timezone.now() + timedelta(minutes=1)
        raise RunFailure(
            kind, retryable=kind in {"configuration", "transient", "quota_deferred"}, retry_at=retry
        ) from None


@transaction.atomic
def persist_candidate(candidate, cutoff, prepared):
    if not permitted_refs(prepared["source_refs"], "derive"):
        raise RunFailure("evidence_unavailable")
    current = Candidate.objects.select_for_update().get(pk=candidate.pk).assessment
    if (
        current
        and current.cutoff == cutoff
        and current.result.get("corrected_from") == revision_digest(prepared)
    ):
        return current
    return record_revision(candidate, cutoff, prepared)
