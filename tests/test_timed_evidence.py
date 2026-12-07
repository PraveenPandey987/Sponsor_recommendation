import json
from io import BytesIO
from urllib.error import HTTPError

import pytest

from sponsor_recommendation.pilot.transcripts import spoken_packet


@pytest.fixture
def case(settings, published_slot):
    settings.PILOT_TRANSCRIPT_URL = "https://captions.example/{video_id}"
    settings.PILOT_SOURCE_POLICIES = {
        s: {"uses": ["retrieve", "extract", "display", "derive"], "ttl_days": 1}
        for s in ("transcript", "gemini", "audio")
    }
    return published_slot().delivery.brief, {
        "video_id": "V",
        "description": "Paid by Acme for cleanser",
        "source_refs": [],
    }


def response(data):
    return BytesIO(json.dumps(data, ensure_ascii=False).encode())


@pytest.mark.django_db
def test_clip_preserves_overlapping_cues_and_separates_description(case):
    brief, upload = case
    cues = [
        {"start": a, "end": b, "text": f"हिंदी {a}"}
        for a, b in [(155, 160), (148, 155), (93, 148), (85, 93)]
    ]

    def opener(req, timeout):
        return response({"cues": cues, "language": "hi", "full_video": True})

    packet = spoken_packet(
        brief, upload, [{"id": "segA", "start": 90, "end": 150, "source_refs": []}], opener=opener
    )
    p = packet["passages"][0]
    assert p["cues"] == list(reversed(cues[1:]))
    assert (p["language"], p["start"], p["end"], p["full_video"]) == ("hi", 90, 150, False)
    assert "हिंदी 155" not in p["text"] and p["source_refs"]
    assert packet["description"]["text"] == upload["description"]
    full = spoken_packet(brief, upload, [], opener=opener)
    assert full["passages"][0]["full_video"] is True
    assert len(full["passages"][0]["cues"]) == 4


@pytest.mark.django_db
def test_missing_access_routes_to_review_and_keeps_description(case):
    brief, upload = case

    def opener(req, timeout):
        raise HTTPError(req.full_url, 403, "forbidden", {}, BytesIO(b""))

    packet = spoken_packet(brief, upload, [], opener=opener)
    assert packet["outcome"] == "review_required" and not packet["passages"]
    assert packet["description"]["text"] == upload["description"] and packet[
        "playback_url"
    ].endswith("v=V")


@pytest.mark.django_db
def test_authorized_audio_clip_transcribed_with_explicit_timeline(case, settings):
    settings.PILOT_AUDIO_URL = "https://audio.example/{video_id}"
    settings.GEMINI_API_KEY = "fixture"
    settings.GEMINI_MODEL = "gemini-2.5-flash"
    brief, upload = case
    calls = []

    def opener(req, timeout):
        calls.append(req.full_url)
        if "captions.example" in req.full_url:
            raise HTTPError(req.full_url, 404, "missing", {}, BytesIO(b""))
        if "audio.example" in req.full_url:
            return response(
                {
                    "mime_type": "audio/wav",
                    "data": "YXVkaW8=",
                    "start": 90,
                    "language": "hi",
                    "full_video": False,
                }
            )
        assert req.full_url.startswith("https://generativelanguage.googleapis.com/")
        parts = json.loads(req.data)["contents"][0]["parts"]
        assert parts[1]["inlineData"]["data"] == "YXVkaW8="
        return response(
            {
                "candidates": [
                    {
                        "content": {
                            "parts": [
                                {
                                    "text": json.dumps(
                                        {"cues": [{"start": 0, "end": 5, "text": "paid read"}]}
                                    )
                                }
                            ]
                        }
                    }
                ]
            }
        )

    result = spoken_packet(
        brief, upload, [{"id": "s", "start": 90, "end": 150, "source_refs": []}], opener=opener
    )
    p = result["passages"][0]
    assert p["cues"] == [{"start": 90, "end": 95, "text": "paid read"}] and not p["full_video"]
    assert p["origin"] == "audio" and p["language"] == "hi" and len(calls) == 3


@pytest.mark.django_db
def test_official_caption_track_uses_authorized_download_and_vtt(case, settings):
    brief, upload = case
    settings.PILOT_TRANSCRIPT_URL = ""
    settings.YOUTUBE_CAPTIONS_TOKEN = "credential"
    calls = []

    def opener(req, timeout):
        calls.append(req.full_url)
        assert req.get_header("Authorization") == "Bearer credential"
        if "tfmt=vtt" in req.full_url:
            return BytesIO(b"WEBVTT\n\n00:04:20.000 --> 00:04:24.500\nPaid by Brand\n")
        return response(
            {"items": [{"id": "track", "snippet": {"language": "en", "status": "serving"}}]}
        )

    result = spoken_packet(brief, upload, [], opener=opener)
    assert len(calls) == 2 and result["passages"][0]["full_video"]
    assert result["passages"][0]["cues"] == [{"start": 260, "end": 264.5, "text": "Paid by Brand"}]
