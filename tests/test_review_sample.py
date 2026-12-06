from datetime import date, timedelta

import pytest
from django.core.management import call_command


def uploads(start, n):
    return [
        {"video_id": str(i), "published_on": (start + timedelta(days=i)).isoformat()}
        for i in range(n)
    ]


def test_sparse_window_extends_only_as_far_as_needed():
    from sponsor_recommendation.pilot.qualification import sponsorship_sample

    older = uploads(date(2025, 12, 12), 20)
    recent = uploads(date(2026, 6, 1), 18)
    for u in older:
        u["video_id"] = "old" + u["video_id"]
    s = sponsorship_sample(recent + older, date(2026, 7, 1))
    assert set(s["ids"]) == {v["video_id"] for v in recent + older[-12:]}
    assert (s["earliest"], s["latest"]) == ("2025-12-20", "2026-06-18")


def test_daily_sample_is_even_and_order_independent():
    from sponsor_recommendation.pilot.qualification import sponsorship_sample

    inventory = uploads(date(2026, 1, 1), 181)
    s = sponsorship_sample(inventory, date(2026, 7, 1))
    ids = [int(i) for i in s["ids"]]
    assert len(set(ids)) == 50 and ids[0] == 0 and ids[-1] == 180
    assert max(b - a for a, b in zip(ids, ids[1:], strict=False)) <= 4
    assert sponsorship_sample(inventory[::-1], date(2026, 7, 1)) == s


@pytest.mark.parametrize("n", [0, 12, 30, 40, 50])
def test_recent_count_controls_extension(n):
    from sponsor_recommendation.pilot.qualification import sponsorship_sample

    videos = uploads(date(2026, 2, 1), n)
    if n >= 30:
        videos += [{"video_id": "old", "published_on": "2025-12-31"}]
    sample = sponsorship_sample(videos, date(2026, 7, 1))
    assert len(sample["ids"]) == n and "old" not in sample["ids"]


def test_calendar_window_clamps_end_of_month_and_excludes_cutoff():
    from sponsor_recommendation.pilot.qualification import sponsorship_sample

    sample = sponsorship_sample(
        [{"video_id": "f", "published_on": "2024-08-31"}], date(2024, 8, 31)
    )
    assert sample["start"] == "2024-02-29" and sample["ids"] == []


@pytest.mark.django_db
def test_recorded_sample_is_persisted_and_retry_safe(owner_client, brief_data, tmp_path):
    import json

    from sponsor_recommendation.pilot.models import Candidate, Qualification

    pk = owner_client.post("/api/briefs/", brief_data, content_type="application/json").json()["id"]
    owner_client.post(f"/api/briefs/{pk}/approve/", {}, content_type="application/json")
    c = Candidate.objects.create(brief_id=pk, channel_id="C")
    source = tmp_path / "inventory.json"
    source.write_text(
        json.dumps(
            {
                "brief_id": pk,
                "channel_id": "C",
                "as_of": "2026-07-01",
                "uploads": uploads(date(2026, 2, 1), 12),
            }
        )
    )
    for _ in range(2):
        call_command("assess_candidate", pk, "C", str(source))
    assert Qualification.objects.filter(candidate=c).count() == 1
    c.refresh_from_db()
    assert c.assessment.result["sample"]["earliest"] == "2026-02-01"
    assert len(c.assessment.result["sample"]["ids"]) == 12
