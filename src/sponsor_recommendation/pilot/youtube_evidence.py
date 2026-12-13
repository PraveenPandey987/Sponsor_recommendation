"""YouTube Data API channel inventories and resumable top-level comment samples."""

import hashlib
import re
from datetime import datetime
from urllib.parse import urlencode

from django.utils.crypto import salted_hmac

from .evidence import SourceError, allowed, fetch_json, observe
from .metering import cache_hit
from .outreach import IST
from .qualification import six_months_before
from .review import watch


def _day(value):
    return datetime.fromisoformat(value).astimezone(IST).date()


def duration_seconds(item):
    match = re.fullmatch(
        r"PT(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?", item.get("contentDetails", {}).get("duration", "")
    )
    if match:
        h, m, s = (int(v or 0) for v in match.groups())
        return h * 3600 + m * 60 + s
    return None


def _format(item):
    if item.get("format") in ("Shorts", "Long-form"):
        return item["format"]
    # Very short horizontal videos also exist; leave ambiguous uploads for review.
    if (duration_seconds(item) or 0) > 180:
        return "Long-form"
    return "unknown"


def _upload(item):
    snippet = item["snippet"]
    views = item.get("statistics", {}).get("viewCount")
    return {
        "video_id": item["id"],
        "title": snippet["title"],
        "description": snippet.get("description", ""),
        "published_on": _day(snippet["publishedAt"]).isoformat(),
        "language": snippet.get("defaultAudioLanguage")
        or snippet.get("defaultLanguage")
        or "unknown",
        "views": int(views) if views is not None else None,
        "format": _format(item),
        "duration_seconds": duration_seconds(item),
    }


class YouTubeEvidence:
    def __init__(self, brief, api_key, *, opener=None):
        self.brief = brief
        self.api_key = api_key
        self.opener = opener

    def _fetch(self, method, **params):
        if not self.api_key:
            raise SourceError("youtube", method, "configuration")
        if not allowed("youtube", "derive"):
            raise SourceError("youtube", method, "permission_denied")
        url = "https://www.googleapis.com/youtube/v3/" + method + "?" + urlencode(params)
        return fetch_json(
            "youtube", method, url, opener=self.opener, headers={"X-Goog-Api-Key": self.api_key}
        )

    def durations(self, ids):
        """Backfill only what is missing from older cached inventories."""
        if not ids:
            return {}
        data = self._fetch("videos", part="contentDetails", id=",".join(ids))
        return {item["id"]: duration_seconds(item) for item in data["items"] if item["id"] in ids}

    def inventory(self, channel_id, cutoff):
        channels = self._fetch("channels", part="snippet,contentDetails", id=channel_id)["items"]
        channel = next((item for item in channels if item["id"] == channel_id), None)
        if not channel:
            raise SourceError("youtube", "channels", "missing")
        meta = channel["snippet"]
        profile = {
            "name": meta["title"],
            "handle": meta.get("customUrl", ""),
            "channel_created": _day(meta["publishedAt"]).isoformat()
            if meta.get("publishedAt")
            else None,
        }
        parent = observe(
            self.brief,
            "youtube",
            "channel:" + channel_id,
            profile,
            locator="https://www.youtube.com/channel/" + channel_id,
        )
        playlist = channel["contentDetails"]["relatedPlaylists"]["uploads"]
        start = six_months_before(cutoff).isoformat()
        uploads = {}
        seen_tokens = set()
        complete = True
        params = {"part": "contentDetails", "playlistId": playlist, "maxResults": 50}
        while True:
            page = self._fetch("playlistItems", **params)
            ids = list(dict.fromkeys(i["contentDetails"]["videoId"] for i in page["items"]))
            if ids:
                videos = self._fetch(
                    "videos", part="snippet,contentDetails,statistics", id=",".join(ids)
                )["items"]
                usable = [
                    v for v in videos if v["id"] in ids and v["snippet"]["channelId"] == channel_id
                ]
                if set(ids) != {v["id"] for v in usable}:
                    complete = False
                for item in usable:
                    upload = _upload(item)
                    if upload["published_on"] < cutoff.isoformat():
                        uploads[item["id"]] = upload
            token = page.get("nextPageToken")
            if not token or (
                len(uploads) >= 30 and any(v["published_on"] < start for v in uploads.values())
            ):
                break
            if token in seen_tokens:
                complete = False
                break
            seen_tokens.add(token)
            params["pageToken"] = token
        ordered = sorted(
            uploads.values(), key=lambda u: (u["published_on"], u["video_id"]), reverse=True
        )
        kept = []
        for i, upload in enumerate(ordered):
            if i >= 30 and upload["published_on"] < start:
                break
            vid = upload["video_id"]
            obs = observe(
                self.brief,
                "youtube",
                "video:" + vid,
                upload,
                locator=watch(vid),
                language=upload["language"],
            )
            kept.append({**upload, "source_refs": [obs.pk]})
        return {
            **profile,
            "source_refs": [parent.pk],
            "uploads": kept,
            "inventory_complete": complete,
        }

    def _comment(self, video_id, thread):
        comment = thread["snippet"]["topLevelComment"]
        meta = comment["snippet"]
        author = meta.get("authorChannelId", {}).get("value")
        pseudonym = (
            salted_hmac(f"pilot-comment:{self.brief.pk}", author, algorithm="sha256").hexdigest()
            if author
            else None
        )
        return {
            "id": comment["id"],
            "published_at": meta["publishedAt"],
            "author": pseudonym,
            "text": meta.get("textOriginal") or meta.get("textDisplay", ""),
            "url": watch(video_id, lc=comment["id"]),
        }

    def _comment_page(self, video_id, sample_key, token):
        # A single observation atomically stores a page and its continuation.
        key = "comments:" + hashlib.sha256(f"{sample_key}:{video_id}:{token}".encode()).hexdigest()
        cached = (
            self.brief.observations.filter(source="youtube", external_id=key)
            .order_by("-pk")
            .first()
        )
        if cached:
            if not cached.permits("derive") or not allowed("youtube", "retrieve"):
                raise SourceError("youtube", "commentThreads", "unavailable")
            cache_hit("youtube")
            return cached
        params = {
            "part": "snippet",
            "videoId": video_id,
            "order": "time",
            "textFormat": "plainText",
            "maxResults": 100,
        }
        if token:
            params["pageToken"] = token
        page = self._fetch("commentThreads", **params)
        data = {
            "comments": [self._comment(video_id, i) for i in page["items"]],
            "next": page.get("nextPageToken"),
            "available": page.get("pageInfo", {}).get("totalResults"),
        }
        return observe(self.brief, "youtube", key, data, locator=watch(video_id))

    def comments(self, video_id, *, sample_key):
        comments = {}
        refs = []
        tokens = set()
        token = None
        status = "complete"
        available = None
        while len(comments) < 100:
            if token in tokens:
                status = "partial"
                break
            tokens.add(token)
            try:
                obs = self._comment_page(video_id, sample_key, token)
            except SourceError as exc:
                if exc.outcome in {"transient", "quota_deferred", "configuration"}:
                    raise
                status = (
                    "partial"
                    if comments
                    else ("disabled" if exc.outcome == "disabled" else "unavailable")
                )
                break
            refs.append(obs.pk)
            data = obs.payload
            if available is None:
                available = data["available"]
            for item in data["comments"]:
                comments.setdefault(item["id"], {**item, "source_refs": [obs.pk]})
            token = data["next"]
            if not token:
                break
        if available is not None and len(comments) < min(100, available):
            status = "partial"
        return {
            "comments": list(comments.values())[:100],
            "comment_status": status,
            "available_top_level": available,
            "source_refs": refs,
        }
