"""Synthetic provider HTTP responses. No qualification or ranking records are injected."""

import io
import json
import urllib.request
from urllib.parse import parse_qs, urlsplit

CHANNELS = [f"UC{i:022d}" for i in range(10)]
READ = "Acme paid for this segment about the Acme wrist rest."
TOPIC = "Hindi wrist pain relief for programmers while coding"


def model_response(request):
    packet = json.loads(json.loads(request.data)["contents"][0]["parts"][0]["text"])
    items = packet["evidence"]
    task = packet["task"]
    if task == "intent":
        data = {
            "labels": [
                {"evidence_id": e["id"], "quote": e["text"], "buying_intent": True} for e in items
            ]
        }
    elif task == "fit":
        e = next((i for i in items if TOPIC in i["text"]), items[0])
        data = {
            "label": "strong",
            "evidence_id": e["id"],
            "quote": e["text"],
            "relevant": True,
            "sentence": "This Hindi video addresses wrist pain for programmers while coding.",
        }
    else:
        assert task == "sponsorship"
        cited = next((e for e in items if READ in e["text"]), None)
        claims = (
            []
            if not cited
            else [
                {
                    "evidence_id": cited["id"],
                    "quote": READ,
                    "advertiser": "Acme",
                    "product": "wrist rest",
                    "scope": "direct",
                    "promo_code": None,
                    "landing_url": None,
                }
            ]
        )
        data = {"claims": claims, "uncertain": False}
    return {"candidates": [{"content": {"parts": [{"text": json.dumps(data)}]}}]}


def video_id(channel, i):
    return f"v{CHANNELS.index(channel):08d}{i:02d}"


def video(vid):
    channel = CHANNELS[int(vid[1:9])]
    return {
        "id": vid,
        "snippet": {
            "channelId": channel,
            "publishedAt": f"2026-03-{int(vid[-2:]) + 1:02d}T05:00:00Z",
            "title": TOPIC,
            "description": TOPIC,
            "defaultAudioLanguage": "hi",
            "defaultLanguage": "hi",
        },
        "statistics": {"viewCount": "1200"},
        "contentDetails": {"duration": "PT8M"},
    }


def response(request):
    url = urlsplit(getattr(request, "full_url", request))
    query = {k: v[0] for k, v in parse_qs(url.query).items()}
    method = url.path.split("/")[-1]
    if url.hostname == "generativelanguage.googleapis.com":
        return model_response(request)
    if url.hostname == "sponsor.ajay.app":
        vid = query["videoID"]
        return (
            [
                {
                    "UUID": "seg-" + vid,
                    "category": "sponsor",
                    "actionType": "skip",
                    "segment": [90, 150],
                }
            ]
            if vid in [video_id(c, 0) for c in CHANNELS[:2]]
            else []
        )
    if url.hostname == "test.example":
        text = READ if method in [video_id(c, 0) for c in CHANNELS[:2]] else TOPIC
        return {
            "language": "hi",
            "full_video": True,
            "cues": [{"start": 90, "end": 150, "text": text}],
        }
    assert url.hostname == "www.googleapis.com"
    if method == "search":
        return {"items": [{"id": {"videoId": video_id(c, 0)}} for c in CHANNELS]}
    if method == "videos":
        return {"items": [video(v) for v in query["id"].split(",")]}
    if method == "channels":
        return {
            "items": [
                {
                    "id": c,
                    "snippet": {
                        "title": f"Desk {CHANNELS.index(c)}",
                        "customUrl": f"@desk{CHANNELS.index(c)}",
                        "publishedAt": "2024-01-01T05:00:00Z",
                    },
                    "contentDetails": {"relatedPlaylists": {"uploads": "UU" + c[2:]}},
                }
                for c in query["id"].split(",")
            ]
        }
    if method == "playlistItems":
        c = "UC" + query["playlistId"][2:]
        return {
            "items": [
                {
                    "contentDetails": {
                        "videoId": video_id(c, i),
                        "videoPublishedAt": video(video_id(c, i))["snippet"]["publishedAt"],
                    }
                }
                for i in range(5)
            ]
        }
    assert method == "commentThreads"
    vid = query["videoId"]
    items = [
        {
            "snippet": {
                "topLevelComment": {
                    "id": vid + "-c",
                    "snippet": {
                        "authorChannelId": {"value": "buyer" + vid},
                        "textDisplay": "Where can I buy the wrist rest?",
                        "textOriginal": "Where can I buy the wrist rest?",
                        "publishedAt": "2026-03-10T05:00:00Z",
                    },
                }
            }
        }
    ]
    return {"items": items, "pageInfo": {"totalResults": 1}}


def install(settings, monkeypatch):
    from sponsor_recommendation.pilot import sources

    calls = []

    def recorded(request, *args, **kwargs):
        calls.append(urlsplit(getattr(request, "full_url", request)).hostname)
        result = io.BytesIO(json.dumps(response(request)).encode())
        result.status = 200
        result.headers = {}
        return result

    for name, value in {
        "YOUTUBE_API_KEY": "recorded",
        "GEMINI_API_KEY": "recorded",
        "GEMINI_MODEL": "gemini-2.5-flash",
    }.items():
        monkeypatch.setenv(name, value)
        setattr(settings, name, value)
    settings.PILOT_TRANSCRIPT_URL = "https://test.example/transcripts/{video_id}"
    settings.PILOT_SOURCE_POLICIES = {
        k: {"uses": ["retrieve", "display", "extract", "derive", "export"], "ttl_days": 30}
        for k in ("youtube", "sponsorblock", "transcript", "audio", "gemini")
    }
    monkeypatch.setattr(urllib.request, "urlopen", recorded)
    monkeypatch.setattr(sources, "urlopen", recorded, raising=False)
    return calls
