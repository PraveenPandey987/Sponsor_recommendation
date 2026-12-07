"""Use authorized spoken evidence, with precise interval alignment and source attribution."""

import json
import os
import re
from urllib.parse import quote, urlencode

from django.conf import settings

from .evidence import SourceError, allowed, fetch_json, observe
from .review import watch
from .sponsorblock import valid_interval


def _config(name):
    return getattr(settings, name, None) or os.getenv(name, "")


def _seconds(stamp):
    value = 0
    for part in stamp.split(":"):
        value = value * 60 + float(part)
    return value


def _vtt(text):
    cues = []
    for block in re.split(r"\n\s*\n", text.replace("\r\n", "\n").strip()):
        lines = block.splitlines()
        for i, line in enumerate(lines):
            if " --> " in line:
                start, end = line.split(" --> ", 1)
                cues.append(
                    {
                        "start": _seconds(start),
                        "end": _seconds(end.split()[0]),
                        "text": " ".join(lines[i + 1 :]),
                    }
                )
                break
    return cues


def _caption_data(upload, opener):
    video_id = upload["video_id"]
    endpoint = _config("PILOT_TRANSCRIPT_URL")
    if endpoint:
        url = endpoint.format(video_id=quote(video_id, safe=""))
        return fetch_json("transcript", "captions", url, opener=opener)
    token = _config("YOUTUBE_CAPTIONS_TOKEN")
    if not token:
        return None
    base = "https://www.googleapis.com/youtube/v3/captions"
    headers = {"Authorization": "Bearer " + token}
    listed = fetch_json(
        "transcript",
        "tracks",
        base + "?" + urlencode({"videoId": video_id, "part": "snippet"}),
        headers=headers,
        opener=opener,
    )
    tracks = [t for t in listed["items"] if t["snippet"].get("status") == "serving"]
    if not tracks:
        return None
    track = next(
        (t for t in tracks if t["snippet"]["language"] == upload.get("language")), tracks[0]
    )
    url = base + "/" + quote(track["id"], safe="") + "?tfmt=vtt"
    text = fetch_json("transcript", "download", url, headers=headers, opener=opener, text=True)
    return {"language": track["snippet"]["language"], "cues": _vtt(text), "full_video": True}


def _audio_data(brief, video_id, opener):
    endpoint = _config("PILOT_AUDIO_URL")
    if not endpoint or not allowed("audio", "extract") or not allowed("gemini", "extract"):
        return None
    clip = fetch_json(
        "audio",
        "authorized_audio",
        endpoint.format(video_id=quote(video_id, safe="")),
        opener=opener,
    )
    model, key = _config("GEMINI_MODEL"), _config("GEMINI_API_KEY")
    if not (model.startswith("gemini-") and "flash" in model.lower() and key):
        raise SourceError("gemini", "speech_to_text", "configuration")
    mime = clip["mime_type"]
    if not mime.startswith("audio/"):
        raise SourceError("audio", "authorized_audio", "unavailable")
    parts = [
        {
            "text": "Transcribe this audio verbatim in the original language. Return JSON object with cues: list of {start,end,text}. Give times as numeric seconds from the beginning of this clip."
        },
        {"inlineData": {"mimeType": mime, "data": clip["data"]}},
    ]
    body = json.dumps(
        {
            "contents": [{"parts": parts}],
            "generationConfig": {"responseMimeType": "application/json"},
        }
    ).encode()
    raw = fetch_json(
        "gemini",
        "speech_to_text",
        "https://generativelanguage.googleapis.com/v1beta/models/"
        + quote(model, safe="")
        + ":generateContent",
        opener=opener,
        headers={"x-goog-api-key": key, "Content-Type": "application/json"},
        body=body,
    )
    try:
        cues = json.loads(raw["candidates"][0]["content"]["parts"][0]["text"])["cues"]
        offset = clip.get("start", 0)
        converted = [
            {"start": cue["start"] + offset, "end": cue["end"] + offset, "text": cue["text"]}
            for cue in cues
        ]
    except (KeyError, IndexError, TypeError, ValueError):
        raise SourceError("gemini", "speech_to_text", "unavailable") from None
    return {
        "cues": converted,
        "language": clip.get("language", "unknown"),
        "full_video": clip.get("full_video") is True and offset == 0,
        "model": model,
    }


def _load(brief, upload, opener):
    for origin in ("transcript", "audio"):
        if not allowed(origin, "retrieve") or not allowed(origin, "extract"):
            continue
        try:
            data = (
                _caption_data(upload, opener)
                if origin == "transcript"
                else _audio_data(brief, upload["video_id"], opener)
            )
            if data and data.get("cues"):
                cues = data["cues"]
                if not all(
                    valid_interval(c.get("start"), c.get("end"))
                    and isinstance(c.get("text"), str)
                    and c["text"].strip()
                    for c in cues
                ):
                    continue
                return origin, data
        except SourceError as exc:
            if exc.outcome not in ("missing", "permission_denied", "unavailable"):
                raise
        except (AttributeError, KeyError, ValueError, TypeError):
            continue
    return None, None


def spoken_packet(brief, upload, segments, *, opener=None):
    video_id = upload["video_id"]
    locator = watch(video_id)
    result = {
        "description": {
            "text": upload.get("description", ""),
            "source_refs": upload.get("source_refs", []),
        },
        "playback_url": locator,
        "passages": [],
        "outcome": "review_required",
    }
    origin, data = _load(brief, upload, opener)
    if not data:
        return result
    ordered = sorted(data["cues"], key=lambda c: (c["start"], c["end"]))
    # Missing ranges cause full-track review when an authorized full track exists.
    windows = segments or [
        {
            "start": ordered[0]["start"],
            "end": max(c["end"] for c in ordered),
            "id": "track",
            "source_refs": [],
        }
    ]
    for region in windows:
        start, end = region["start"], region["end"]
        cues = [
            {"start": c["start"], "end": c["end"], "text": c["text"]}
            for c in ordered
            if c["start"] < end and c["end"] > start
        ]
        if not cues:
            continue
        language = data.get("language") or "unknown"
        passage = {
            "text": "\n".join(c["text"] for c in cues),
            "cues": cues,
            "language": language,
            "origin": origin,
            "start": start,
            "end": end,
            "full_video": not segments and data.get("full_video") is True,
            "segment_id": region["id"],
            "source_refs": region.get("source_refs", []),
        }
        if origin == "audio":
            passage["model"] = data["model"]
        obs = observe(
            brief,
            origin,
            video_id + ":" + region["id"],
            passage,
            locator=watch(video_id, t=int(start)),
            language=language,
        )
        result["passages"].append({**passage, "source_refs": [*passage["source_refs"], obs.pk]})
    if result["passages"]:
        result["outcome"] = "complete" if len(result["passages"]) == len(windows) else "partial"
    return result
