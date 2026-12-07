"""Offline comparison of recorded Track B searches and a pinned concept-vector retriever."""

import hashlib
import json
import math
import unicodedata
from collections import defaultdict
from dataclasses import asdict
from types import SimpleNamespace

from .calibration import validate_package
from .discovery import buyer_queries
from .ranking import rank_candidates

MODEL_VERSION = "multilingual-concept-v1"
CONCEPTS = (
    ("skin", "face", "cheeks", "complexion", "त्वचा", "चेहरा", "चेहरे"),
    ("oily", "shine", "oil", "gloss", "तैलीय", "चिकनाई", "तेल"),
    ("wash", "cleanse", "rinsing", "धोना", "सफाई"),
    ("desk", "keyboard", "typing", "workstation", "डेस्क", "टाइपिंग"),
    ("wrist", "forearm", "कलाई"),
    ("pain", "ache", "sore", "दर्द"),
)
MIN_COSINE = 0.70


def _tokens(text):
    # Combining marks belong to their base in words such as कलाई.
    text = unicodedata.normalize("NFKC", text).casefold()
    return set(
        "".join(
            ch if ch.isalnum() or unicodedata.category(ch).startswith("M") else " " for ch in text
        ).split()
    )


def _embed(text):
    words = _tokens(text)
    return tuple(float(any(t in words for t in concept)) for concept in CONCEPTS)


def _cosine(a, b):
    denominator = math.hypot(*a) * math.hypot(*b)
    return sum(x * y for x, y in zip(a, b, strict=True)) / denominator if denominator else 0


def _scores(ids, pool, profile):
    candidates, reviews = [], {}
    for vid in sorted(ids):
        video = pool[vid]
        frozen = video.get("frozen")
        if not frozen:
            continue
        channel = video["channel_id"]
        review = frozen["review"]
        evidence = frozen["assessment"]
        if channel in reviews:
            raise ValueError("Reference pool requires one scored assessment per channel.")
        candidates.append(
            SimpleNamespace(
                channel_id=channel,
                assessment_id=review["assessment_id"],
                assessment=SimpleNamespace(result=evidence),
            )
        )
        reviews[channel] = review
    return {r["channel_id"]: r for r in rank_candidates(candidates, profile, reviews)}


def _replay_language(queries, videos, recordings):
    baseline, variant = defaultdict(list), defaultdict(list)
    for query in queries:
        key = (query.language, query.text)
        if key not in recordings:
            raise ValueError(f"Missing recording for {key}.")
        for vid in recordings[key]:
            if vid not in videos:
                raise ValueError(
                    "Search recording returned a video outside its labeled language pool."
                )
            hit = {**asdict(query), "source": "query", "channel_id": videos[vid]["channel_id"]}
            baseline[vid].append(hit)
            variant[vid].append(hit)
        vector = _embed(query.text)
        for vid, video in sorted(videos.items()):
            similarity = _cosine(vector, _embed(video["text"]))
            if similarity >= MIN_COSINE:
                variant[vid].append(
                    {
                        **asdict(query),
                        "source": "semantic",
                        "model": MODEL_VERSION,
                        "channel_id": video["channel_id"],
                        "cosine": round(similarity, 6),
                    }
                )
    added = sorted(variant.keys() - baseline.keys())
    relevant = {v for v, data in videos.items() if data["relevant"]}
    return {
        "pool_size": len(videos),
        "relevant_in_pool": len(relevant),
        "baseline": dict(baseline),
        "variant": dict(variant),
        "baseline_relevant": len(relevant.intersection(baseline)),
        "variant_relevant": len(relevant.intersection(variant)),
        "additional_relevant": [v for v in added if v in relevant],
        "additional_irrelevant": [v for v in added if v not in relevant],
    }


def evaluate(reference, scales):
    if (
        reference["model_version"] != MODEL_VERSION
        or reference["profile_version"] != scales["version"]
    ):
        raise ValueError("Replay requires the pinned embedding and scoring profile versions.")
    validate_package(scales)
    profile = SimpleNamespace(package=scales, version=scales["version"])
    model_hash = hashlib.sha256(
        json.dumps([MODEL_VERSION, CONCEPTS, MIN_COSINE], ensure_ascii=False).encode()
    ).hexdigest()
    if model_hash != reference["model_sha256"]:
        raise ValueError("The encoder digest differs from the pinned reference.")
    report = {
        "model_version": MODEL_VERSION,
        "model_sha256": model_hash,
        "profile_version": profile.version,
        "briefs": [],
        "score_comparison": [],
    }
    for brief in reference["briefs"]:
        pool = {v["video_id"]: v for v in brief["videos"]}
        if len(pool) != len(brief["videos"]) or any(
            type(v["relevant"]) is not bool for v in pool.values()
        ):
            raise ValueError("Use unique labeled video IDs in each reference brief.")
        recordings = {(r["language"], r["query"]): r["videos"] for r in brief["recordings"]}
        queries = list(buyer_queries(brief["confirmed"]))
        if len(recordings) != len(brief["recordings"]) or set(recordings) != {
            (q.language, q.text) for q in queries
        }:
            raise ValueError("Supply one recording for each fixed buyer query and language.")
        result = {}
        base_ids, variant_ids = set(), set()
        for lang in dict.fromkeys(q.language for q in queries):
            scoped = {vid: v for vid, v in pool.items() if v["language"] == lang}
            row = _replay_language([q for q in queries if q.language == lang], scoped, recordings)
            result[lang] = row
            base_ids.update(row["baseline"])
            variant_ids.update(row["variant"])
        report["briefs"].append({"id": brief["id"], "languages": result})
        baseline_scores, variant_scores = (
            _scores(base_ids, pool, profile),
            _scores(variant_ids, pool, profile),
        )
        for channel, original in baseline_scores.items():
            other = variant_scores[channel]
            if (original["bucket"], original["breakdown"]) != (other["bucket"], other["breakdown"]):
                raise ValueError(f"Frozen scoring changed for {channel}.")
            report["score_comparison"].append(
                {
                    "brief": brief["id"],
                    "channel_id": channel,
                    "bucket": original["bucket"],
                    "baseline_score": original["score"],
                    "variant_score": other["score"],
                }
            )
    return report
