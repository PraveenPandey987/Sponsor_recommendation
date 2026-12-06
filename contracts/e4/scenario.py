"""Synthetic reviewed-inventory inputs for the E4 HTTP workflow."""

import json
from pathlib import Path

from django.core.management import call_command

from sponsor_recommendation.pilot.models import Brief, Candidate


class Pilot:
    def __init__(self, client, users, tmp_path):
        self.client = client
        self.owner = users.objects.create_user(username="campaign-owner")
        self.lead = users.objects.create_user(username="pilot-lead", is_staff=True)
        self.client.force_login(self.lead)
        self.tmp_path = tmp_path
        self.brief = Brief.objects.create(
            owner=self.owner,
            approved=True,
            brand="DeskCo",
            cohort="established",
            niche="ergonomics",
            details={
                "category": "desk accessories",
                "boundary": "wrist rests",
                "in_scope": "wrist rest",
                "out_of_scope": "sunscreen",
                "placement_format": "Long-form",
                "rivals": ["R"],
                "prior_shortlist": ["C7"],
            },
        )
        call_command(
            "scoring_profile",
            "freeze",
            str(Path(__file__).parents[1] / "e3" / "fixture_profile.json"),
        )

    def candidate(self, channel, bucket):
        candidate = Candidate.objects.create(brief=self.brief, channel_id=channel)
        uploads = [
            {
                "video_id": f"{channel}-{i}",
                "published_on": f"2026-03-{i + 1:02d}",
                "language": "Hindi",
                "views": 1200,
                "format": "Long-form",
                "relevant": True,
                "spoken_reviewed": True,
                "placements": [
                    {
                        "paid": True,
                        "scope": "direct" if bucket == 1 else "adjacent",
                        "advertiser": "R" if bucket == 1 else "Laptop X",
                        "product": "wrist rest" if bucket == 1 else "laptop",
                        "disclosure": "Sponsored segment",
                        "timestamp": 90,
                    }
                ]
                if i == 0
                else [],
                "comment_status": "complete",
                "comments": [
                    {
                        "id": f"{channel}-c{n}",
                        "author": str(n),
                        "published_at": "2026-03-10T12:00:00Z",
                        "buying_intent": True,
                    }
                    for n in range(5)
                    if i == 0 and bucket == 2
                ],
            }
            for i in range(8)
        ]
        packet = {
            "brief_id": self.brief.pk,
            "channel_id": channel,
            "as_of": "2026-07-01",
            "channel_created": "2024-01-01",
            "uploads": uploads,
        }
        path = self.tmp_path / "inventory.json"
        path.write_text(json.dumps(packet), encoding="utf8")
        call_command("assess_candidate", self.brief.pk, channel, str(path))
        candidate.refresh_from_db()
        return candidate, packet

    def decision(self, candidate):
        channel = candidate.channel_id
        video_id = f"{channel}-0"
        url = f"/api/reviews/{candidate.assessment_id}/"
        draft = self.client.get(url, {"video_id": video_id})
        assert draft.status_code == 200, draft.content
        sources = draft.json()
        contact = {
            "type": "management_form",
            "value": "https://example.org/inquiry",
            "source": "https://example.org/business",
            "verified_on": "2026-07-01",
        }
        return {
            "profile_version": "fixture-v1",
            "name": f"Desk {channel}",
            "handle": f"@{channel}",
            "fit": {
                "assessment_id": candidate.assessment_id,
                "video_id": video_id,
                "label": "strong",
                "sentence": "This Hindi video shows wrist support while coding.",
            },
            "contact": contact,
            "checked_links": [*sources["links"], contact["source"], contact["value"]],
            "confirmed_comments": sources["comment_links"],
            "started_at": "2026-07-01T10:00:00+05:30",
            "finished_at": "2026-07-01T10:04:00+05:30",
        }

    def review(self, candidate, decision):
        return self.client.post(
            f"/api/reviews/{candidate.assessment_id}/decision/",
            decision,
            content_type="application/json",
        )

    def deliver(self, **overrides):
        return self.client.post(
            f"/api/briefs/{self.brief.pk}/delivery/",
            {"profile_version": "fixture-v1", **overrides},
            content_type="application/json",
        )
