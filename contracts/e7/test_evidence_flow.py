from datetime import datetime

import pytest
from django.utils import timezone

from contracts.e4.scenario import Pilot
from sponsor_recommendation.pilot.models import Candidate, Slot
from sponsor_recommendation.pilot.pipeline import collect_candidate, persist_candidate
from sponsor_recommendation.pilot.review import sources
from sponsor_recommendation.pilot.runs import start_run, work_one

from . import recordings


@pytest.mark.django_db
@pytest.mark.parametrize("speech", [True, False])
def test_hindi_disclosure_to_verified_link(
    client, django_user_model, tmp_path, settings, monkeypatch, speech
):
    monkeypatch.setattr(
        timezone, "now", lambda: datetime.fromisoformat("2026-07-01T10:00:00+05:30")
    )
    p = Pilot(client, django_user_model, tmp_path)
    p.brief.details.update(
        product="cleanser",
        category="cleanser",
        in_scope="cleanser",
        boundary="face wash",
        languages=["hi"],
        buyer="students",
        problem="oily skin",
        activity="morning routine",
        rivals=["Acme"],
    )
    p.brief.save()
    recordings.install(settings, monkeypatch)
    if not speech:
        for source in ("audio", "transcript"):
            settings.PILOT_SOURCE_POLICIES.pop(source)
    run, _ = start_run(p.brief)
    for _ in range(20):
        if not work_one():
            break
    run.refresh_from_db()
    assert run.status == "complete", run.error
    c = Candidate.objects.get()
    result = c.assessment.result
    vid = recordings.video_id(c.channel_id, 0)
    videos = {v["video_id"]: v for v in result["coverage"]["videos"]}
    if not speech:
        assert not videos[vid]["assessable"] and not videos[vid]["placements"]
        assert any(
            h["video_id"] == vid and h["task"] == "spoken_review"
            for h in result["proposal"]["holds"]
        )
        other = videos[recordings.video_id(c.channel_id, 1)]["placements"]
        assert len(other) == 1 and other[0]["timestamp"] is None and result["bucket"] == 1
        return
    (claim,) = videos[vid]["placements"]
    assert (claim["timestamp"], claim["end"], claim["language"]) == (90, 150, "hi")
    assert (claim["advertiser"], claim["product"], claim["disclosure"]) == (
        "Acme",
        "cleanser",
        recordings.READ,
    )
    assert claim["source_refs"] and claim["evidence_id"] and all(claim["extractor"].values())
    assert result["bucket"] == 1
    links = sources(c.assessment, vid)
    contact = "https://example.org/contact"
    packet = {
        "name": "Acme reviewer",
        "handle": "@review",
        "profile_version": "fixture-v1",
        "fit": {
            "label": "strong",
            "assessment_id": c.assessment_id,
            "video_id": vid,
            "sentence": "Hindi cleanser review for students.",
        },
        "contact": {
            "type": "business_email",
            "value": "test@example.org",
            "verified_on": "2026-07-01",
            "source": contact,
        },
        "checked_links": [*links["links"], contact],
        "confirmed_comments": links["comment_links"],
        "started_at": "2026-07-01T09:50:00+05:30",
        "finished_at": "2026-07-01T10:00:00+05:30",
    }
    assert p.review(c, packet).json()["status"] == "complete"
    assert p.deliver().status_code == 201
    slot = Slot.objects.get()
    client.force_login(p.owner)
    url = f"/api/slots/{slot.pk}/"
    client.post(url + "recognition/", {"response": "No"}, content_type="application/json")
    card = client.get(url).json()
    assert any(
        x["url"] == f"https://www.youtube.com/watch?v={vid}&t=90"
        for x in card["sponsorship"]["placements"]
    )
    replay = persist_candidate(c, run.cutoff, collect_candidate(c, run.cutoff))
    assert replay.pk == c.assessment_id and len(videos[vid]["placements"]) == 1
    assert list(Slot.objects.values_list("pk", "rank")) == [(slot.pk, 1)]
