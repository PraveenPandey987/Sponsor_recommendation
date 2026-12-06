"""E3_01. A second bucket cannot change scores or order in the first run."""

import json
from io import StringIO
from pathlib import Path

import pytest
from django.core.management import call_command

from sponsor_recommendation.pilot.models import Brief, Candidate


@pytest.mark.django_db
def test_replay_ranking_with_an_unrelated_sponsored_channel(django_user_model, tmp_path):
    owner = django_user_model.objects.create_user(username="deskco")
    brief = Brief.objects.create(
        owner=owner,
        brand="DeskCo",
        cohort="established",
        niche="ergonomics",
        approved=True,
        details={
            "buyer": "programmers",
            "problem": "wrist pain",
            "activity": "coding",
            "languages": ["hi"],
            "placement_format": "Long-form",
            "boundary": "wrist rests",
            "in_scope": "wrist rest",
            "out_of_scope": "laptop",
            "rivals": ["R"],
        },
    )
    call_command("scoring_profile", "freeze", str(Path(__file__).with_name("fixture_profile.json")))
    reviews = {}
    packet = tmp_path / "packet.json"

    def qualify(channel, distinct, views, label, sponsored=False):
        candidate = Candidate.objects.create(brief=brief, channel_id=channel)
        uploads = []
        for i in range(5):
            video_id = f"{channel}-{i}"
            uploads.append(
                {
                    "video_id": video_id,
                    "published_on": f"2026-03-0{i + 1}",
                    "language": "hi",
                    "views": views,
                    "format": "Long-form",
                    "relevant": True,
                    "spoken_reviewed": True,
                    "placements": [
                        {
                            "paid": True,
                            "advertiser": "R",
                            "product": "wrist rest",
                            "disclosure": "Sponsored by R",
                        }
                    ]
                    if sponsored
                    else [],
                    "comment_status": "complete",
                    "comments": [
                        {
                            "id": str(n),
                            "author": str(n),
                            "published_at": "2026-03-07T12:00:00Z",
                            "buying_intent": True,
                        }
                        for n in range(distinct)
                        if i == 4
                    ],
                }
            )
        packet.write_text(
            json.dumps(
                {
                    "brief_id": brief.pk,
                    "channel_id": channel,
                    "as_of": "2026-07-01",
                    "channel_created": "2024-07-01",
                    "uploads": uploads,
                }
            ),
            encoding="utf8",
        )
        call_command("assess_candidate", brief.pk, channel, str(packet))
        candidate.refresh_from_db()
        reviews[channel] = {
            "assessment_id": candidate.assessment_id,
            "label": label,
            "video_id": f"{channel}-4",
            "sentence": "This Hindi video shows programmers how to manage wrist pain while coding.",
        }

    def rank():
        packet.write_text(json.dumps({"brief_id": brief.pk, "reviews": reviews}), encoding="utf8")
        out = StringIO()
        call_command("rank_brief", brief.pk, "fixture-v1", str(packet), stdout=out)
        return json.loads(out.getvalue())

    qualify("A", 5, 1250, "strong")
    qualify("B", 35, 8750, "moderate")
    first = rank()
    qualify("C", 0, 2000, "weak", sponsored=True)
    second = rank()
    assert [r["channel_id"] for r in second if r["bucket"] == 1] == ["C"]
    for run in (first, second):
        rows = [r for r in run if r["bucket"] == 2]
        assert [(r["channel_id"], r["rank"], r["score"]) for r in rows] == [
            ("A", 1, 71),
            ("B", 2, 58),
        ]
        for row in rows:
            example = row["fit_example"]
            assert example["published_on"] == "2026-03-05"
            assert example["url"] == f"https://www.youtube.com/watch?v={row['channel_id']}-4"
