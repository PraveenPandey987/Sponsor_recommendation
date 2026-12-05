import json

import pytest
from django.core.management import call_command


def test_localized_problem_and_activity_queries_preserve_query_language(brief_data):
    from sponsor_recommendation.pilot.discovery import buyer_queries

    brief_data.update(
        languages=["en", "hi"],
        problem="wrist pain",
        activity="coding at home",
        search_phrases={"hi": {"problem": "कलाई में दर्द", "activity": "घर पर कोडिंग"}},
    )
    assert [(q.language, q.kind, q.text) for q in buyer_queries(brief_data)] == [
        ("en", "problem", "wrist pain"),
        ("en", "activity", "coding at home"),
        ("hi", "problem", "कलाई में दर्द"),
        ("hi", "activity", "घर पर कोडिंग"),
    ]


def test_multilingual_brief_names_missing_localized_phrases(brief_data):
    from sponsor_recommendation.pilot.intake import approval_errors

    brief_data.update(languages=["hi", "en"])
    assert "search_phrases" in approval_errors(brief_data)


@pytest.mark.django_db
def test_problem_and_activity_search_merge_with_prior_rival_video(
    owner_client, brief_data, tmp_path
):
    brief_data.update(buyer="programmers", problem="कलाई में दर्द", activity="घर पर कोडिंग")
    pk = owner_client.post("/api/briefs/", brief_data, content_type="application/json").json()["id"]
    path = f"/api/briefs/{pk}/"
    owner_client.post(path + "approve/", {}, content_type="application/json")
    home = {
        "channel_id": "C2",
        "video_id": "V2",
        "title": "Desk setup",
        "published_on": "2026-04-02",
        "fit_evidence": "Viewer and creator discuss wrist support while coding.",
    }
    rival = dict(home, video_id="V1", published_on="2026-04-01")
    rows = [{"query": "R", "language": "hi", "results": [rival]}]
    rows.extend(
        {"query": brief_data[k], "language": "hi", "results": [home]}
        for k in ["problem", "activity"]
    )
    recording = tmp_path / "search.json"
    recording.write_text(json.dumps(rows))
    call_command("discover_brief", pk, recording=str(recording), track="A")
    for _ in range(2):
        call_command("discover_brief", pk, recording=str(recording), track="B")
    candidates = owner_client.get(path + "candidates/").json()["candidates"]
    assert len(candidates) == 1 and candidates[0]["bucket"] is None
    assert candidates[0]["channel_id"] == "C2"
    hits = candidates[0]["hits"]
    assert len(hits) == 3
    assert {(h["track"], h["video_id"]) for h in hits} == {("A", "V1"), ("B", "V2")}
    assert {
        (h["kind"], h["query"], h["language"], h["fit_evidence"]) for h in hits if h["track"] == "B"
    } == {
        ("problem", brief_data["problem"], "hi", home["fit_evidence"]),
        ("activity", brief_data["activity"], "hi", home["fit_evidence"]),
    }


@pytest.mark.django_db
def test_live_shaped_hit_without_supplied_fit_records_search_context(
    owner_client, brief_data, tmp_path
):
    pk = owner_client.post("/api/briefs/", brief_data, content_type="application/json").json()["id"]
    path = f"/api/briefs/{pk}/"
    owner_client.post(path + "approve/", {}, content_type="application/json")
    recording = tmp_path / "search.json"
    recording.write_text(
        json.dumps(
            [
                {
                    "query": "morning routine",
                    "language": "hi",
                    "results": [
                        {
                            "channel_id": "C",
                            "video_id": "V",
                            "title": "Student routines",
                            "published_on": "2026-04-01",
                        }
                    ],
                }
            ]
        )
    )
    call_command("discover_brief", pk, recording=str(recording))
    hit = owner_client.get(path + "candidates/").json()["candidates"][0]["hits"][0]
    assert all(
        term in hit["fit_evidence"] for term in ["morning routine", "Student routines", "students"]
    )
