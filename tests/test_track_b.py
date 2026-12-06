from datetime import datetime

import pytest
from django.utils import timezone

from contracts.e4.scenario import Pilot
from sponsor_recommendation.pilot.models import Brief, Candidate, CardView, Delivery, Outreach


@pytest.mark.django_db
def test_recognition_after_a_send_cannot_retroactively_trigger_expansion(
    published_slot, client, django_user_model
):
    first = published_slot(cohort="zero_to_one")
    published_slot(cohort="zero_to_one")
    for s in (
        first,
        published_slot(delivery=first.delivery),
        published_slot(delivery=first.delivery),
    ):
        s.recognition = "No"
        s.recognized_at = datetime.fromisoformat("2026-07-10T10:00:00+05:30")
        s.save()
        Outreach.objects.create(
            slot=s,
            owner=s.delivery.brief.owner,
            request_key="early",
            sent_on="2026-07-08",
            channel="email",
        )
    client.force_login(django_user_model.objects.create_user(username="track-lead", is_staff=True))
    r = client.get("/api/pilot/report/").json()
    assert r["buckets"]["2"]["all_requests_per_slot"]["numerator"] == 3
    assert r["buckets"]["2"]["true_requests_per_slot"]["numerator"] == 0
    assert r["track_b"]["decision"] == "diagnose"


@pytest.mark.django_db
@pytest.mark.parametrize("counts,decision", [((3, 0), "larger_pilot"), ((2, 2), "diagnose")])
def test_expansion_uses_each_track_b_brand_independently_of_overall(
    published_slot, client, django_user_model, counts, decision
):
    for i, target in enumerate([3, 3, 3, *counts]):
        s = published_slot(2, cohort="established" if i < 3 else "zero_to_one")
        for slot in [s, *[published_slot(2, s.delivery) for _ in range(2)]][:target]:
            slot.recognition = "No"
            slot.recognized_at = slot.delivery.delivered_at
            slot.save()
            Outreach.objects.create(
                slot=slot,
                owner=slot.delivery.brief.owner,
                request_key="k",
                sent_on="2026-07-10",
                channel="DM",
            )
    client.force_login(django_user_model.objects.create_user(username="lead", is_staff=True))
    data = client.get("/api/pilot/report/").json()
    assert data["result"] == "pass" and data["track_b"]["decision"] == decision


@pytest.mark.django_db
def test_one_closed_undelivered_track_b_brand(published_slot, client, django_user_model):
    s = published_slot(2, cohort="zero_to_one")
    for slot in (s, published_slot(2, s.delivery)):
        slot.recognition = "No"
        slot.recognized_at = slot.delivery.delivered_at
        slot.save()
        Outreach.objects.create(
            slot=slot,
            owner=s.delivery.brief.owner,
            request_key="k",
            sent_on="2026-07-08",
            channel="email",
        )
    b = Brief.objects.create(
        owner=s.delivery.brief.owner, brand="missing", cohort="zero_to_one", details={}
    )
    client.force_login(django_user_model.objects.create_user(username="lead", is_staff=True))
    assert client.get("/api/pilot/report/").json()["track_b"]["decision"] == "pending"
    Delivery.objects.create(
        brief=b, profile=s.delivery.profile, reason="no candidates", unfilled=10
    )
    r = client.get("/api/pilot/report/").json()
    assert r["track_b"]["decision"] == "diagnose"
    assert r["cohorts"]["zero_to_one"]["coverage"]["rate"] == 0.5
    assert r["cohorts"]["zero_to_one"]["pass_rate"]["rate"] == 0
    assert any(row["reason"] == "no candidates" for row in r["diagnostics"]["briefs"])


@pytest.mark.django_db
def test_funnel_uses_frozen_evidence_and_review_effort(
    client, django_user_model, tmp_path, monkeypatch
):
    clock = [datetime.fromisoformat("2026-07-01T17:00:00+05:30")]
    monkeypatch.setattr(timezone, "now", lambda: clock[0])
    p = Pilot(client, django_user_model, tmp_path)
    details = p.brief.details
    tracked = []
    for stage in ("discovery", "qualification", "contactability", "buyer_action"):
        p.brief = Brief.objects.create(
            brand=stage, owner=p.owner, cohort="zero_to_one", details=details, approved=True
        )
        if stage != "discovery":
            c, _ = p.candidate("C", 2)
            if stage == "qualification":
                q = c.assessment
                q.result.update(bucket=None, reasons=["insufficient_sponsorship_coverage"])
                q.result["coverage"]["by_language"] = {"Hindi": {"assessable": 39, "sampled": 50}}
                q.save()
            else:
                packet = p.decision(c)
                if stage == "contactability":
                    packet["contact"] = None
                p.review(c, packet)
        published = p.deliver()
        assert published.status_code == 201
        tracked.append(p.brief.pk)
        if stage == "buyer_action":
            slot = published.json()["slots"][0]["id"]
            CardView.objects.create(slot_id=slot, event_id="one")
    Candidate.objects.create(brief_id=tracked[0], channel_id="later")
    clock[0] = datetime.fromisoformat("2026-07-15T00:00:00+05:30")
    data = client.get("/api/pilot/report/").json()
    diag = data["diagnostics"]
    assert data["track_b"]["failure_stages"] == {
        "discovery": 1,
        "qualification": 1,
        "contactability": 1,
        "buyer_action": 1,
    }
    rows = {r["brief_id"]: r for r in diag["briefs"]}
    assert rows[tracked[1]]["language_coverage"]["Hindi"] == {"assessable": 39, "sampled": 50}
    assert "qualified, no contact route" in rows[tracked[2]]["reason"]
    assert rows[tracked[2]]["review_seconds"] == 240
    assert rows[tracked[3]]["views"] == 1 and rows[tracked[3]]["all_requests"] == 0
