"""Search boundaries shared by recorded evidence imports and live YouTube search."""

import json
import re
from urllib import request
from urllib.parse import urlencode

from .metering import record_response, reserve_read


def urlopen(url, **options):
    return request.urlopen(url, **options)


class RecordedSource:
    def __init__(self, path):
        with open(path, encoding="utf-8-sig") as stream:
            records = json.load(stream)
        self.results = {(r["query"], r["language"]): r["results"] for r in records}

    def search(self, query, language):
        return self.results.get((query, language), [])


class YouTubeSource:
    def __init__(self, api_key, pages=1):
        if not api_key or pages < 1:
            raise ValueError("Live discovery requires YOUTUBE_API_KEY and at least one page.")
        self.api_key = api_key
        self.pages = pages

    def fetch(self, method, **params):
        params["key"] = self.api_key
        url = "https://www.googleapis.com/youtube/v3/" + method + "?" + urlencode(params)
        reserve_read("youtube")
        with urlopen(url, timeout=20) as response:
            data = json.load(response)
        record_response("youtube", data)
        return data

    def search(self, query, language):
        token = None
        for _ in range(self.pages):
            records, token = self.search_page(query, language, token)
            yield from records
            if not token:
                break

    def search_page(self, query, language, page_token):
        params = {
            "part": "snippet",
            "type": "video",
            "q": query,
            "relevanceLanguage": language,
            "maxResults": 50,
        }
        if page_token:
            params["pageToken"] = page_token
        page = self.fetch("search", **params)
        ids = [item["id"]["videoId"] for item in page["items"]]
        records = []
        if ids:
            videos = self.fetch("videos", part="snippet", id=",".join(ids))
            records = [video_record(video) for video in videos["items"]]
        return records, page.get("nextPageToken")


def video_record(video):
    snippet = video["snippet"]
    record = {
        "channel_id": snippet["channelId"],
        "video_id": video["id"],
        "title": snippet["title"],
        "published_on": snippet["publishedAt"][:10],
    }
    # Retain only explicit, labeled declarations. More ambiguous text needs later review.
    for line in snippet["description"].splitlines():
        match = re.fullmatch(r"\s*Sponsored by\s+(.+?)\s+for\s+(.+?)[.]?\s*", line, re.I)
        if match:
            record.update(disclosure=line.strip(), advertiser=match[1], product=match[2])
            break
    return record
