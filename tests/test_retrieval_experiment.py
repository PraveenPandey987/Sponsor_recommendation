import json
from copy import deepcopy
from io import BytesIO, StringIO
from pathlib import Path

import pytest
from django.core.management import call_command

from sponsor_recommendation.pilot.discovery import discover
from sponsor_recommendation.pilot.gemini import GeminiFlash
from sponsor_recommendation.pilot.models import Brief
from sponsor_recommendation.pilot.product_profiles import propose
from sponsor_recommendation.pilot.retrieval import evaluate

ROOT = Path(__file__).resolve().parents[1]
REFERENCE = ROOT / "contracts/retrieval/reference.json"
SCALES = ROOT / "contracts/e3/fixture_profile.json"
SELLER = {"description": "Unscented facial cleanser", "price": "₹450", "buyer": "commuters"}


def test_taxonomy_proposal_unknowns_and_versioned_ids():
    draft = propose(SELLER)
    assert draft["product"] == SELLER["description"] and draft["price"] == "₹450"
    assert draft["buyer"] == "commuters" and draft["problem"] is None
    assert draft["taxonomy"]["google_product"]["id"] == "2526"
    assert draft["taxonomy"]["iab_content"]["id"] == "559"
    assert draft["taxonomy"]["iab_product"]["id"] == "1244"
    assert all(row["version"] for row in draft["taxonomy"].values())
    other = propose(dict(SELLER, description="custom object"))
    assert other["taxonomy"] == {}


def test_gemini_returns_suggestions_only_and_cannot_inject_ids(monkeypatch):
    def recorded(request, timeout):
        packet = json.loads(request.data)
        assert "commuters" in packet["contents"][0]["parts"][0]["text"]
        answer = {
            "problem": "dust after travel",
            "activity": None,
            "taxonomy": {"google_product": "wrong"},
        }
        return BytesIO(
            json.dumps(
                {"candidates": [{"content": {"parts": [{"text": json.dumps(answer)}]}}]}
            ).encode()
        )

    monkeypatch.setattr("urllib.request.urlopen", recorded)
    draft = propose(SELLER, flash=GeminiFlash("fixture"))
    assert draft["problem"] == "dust after travel" and draft["taxonomy"] == {}


@pytest.mark.django_db
def test_owner_changes_alone_reach_discovery(owner_client, brief_data):
    draft = propose(SELLER)
    url = "/api/briefs/"
    pk = owner_client.post(url, {**brief_data, **draft}, content_type="application/json").json()[
        "id"
    ]
    brief = Brief.objects.get(pk=pk)

    class Source:
        def __init__(self):
            self.seen = []

        def search(self, query, language):
            self.seen.append(query)
            return []

    source = Source()
    with pytest.raises(ValueError, match="approved"):
        discover(brief, source)
    assert not source.seen
    detail = f"{url}{pk}/"
    updates = {
        "problem": "dust on my face",
        "activity": "wash after cycling",
        "languages": ["en"],
        "search_phrases": {},
    }
    owner_client.patch(
        detail,
        {**updates, "taxonomy": {"google_product": {"id": "999", "version": "bad"}}},
        content_type="application/json",
    )
    assert owner_client.post(detail + "approve/").status_code == 422
    assert (
        owner_client.patch(detail, {"taxonomy": {}}, content_type="application/json").status_code
        == 200
    )
    assert owner_client.post(detail + "approve/").status_code == 200
    brief.refresh_from_db()
    discover(brief, source, "B")
    assert source.seen == [updates["problem"], updates["activity"]]
    assert brief.payload()["taxonomy"] == {}


def test_reference_replay_and_actual_frozen_scores():
    reference = json.loads(REFERENCE.read_text(encoding="utf-8"))
    original = deepcopy(reference)
    report = evaluate(reference, json.loads(SCALES.read_text()))
    assert reference == original
    assert report["model_sha256"] and report["profile_version"] == "fixture-v1"
    langs = report["briefs"][0]["languages"]
    assert langs["en"]["additional_relevant"] == ["en-paraphrase"]
    assert langs["en"]["additional_irrelevant"] == ["en-oil-paint"]
    assert langs["hi"]["additional_relevant"] == ["hi-paraphrase"]
    base = langs["en"]["baseline"]
    assert base["en-baseline"][0]["kind"] == "problem"
    assert langs["en"]["variant"]["en-paraphrase"][0]["model"] == report["model_version"]
    assert {row["bucket"] for row in report["score_comparison"]} == {1, 2}
    assert all(row["baseline_score"] == row["variant_score"] for row in report["score_comparison"])
    with pytest.raises(ValueError, match="version"):
        evaluate(dict(reference, model_version="floating-latest"), json.loads(SCALES.read_text()))
    with pytest.raises(ValueError, match="digest"):
        evaluate(dict(reference, model_sha256="wrong"), json.loads(SCALES.read_text()))
    assert langs["en"]["variant"]["en-paraphrase"][0]["channel_id"] == "ref-0-1"
    reference["briefs"][0]["recordings"][0]["query"] = "different"
    with pytest.raises(ValueError, match="recording"):
        evaluate(reference, json.loads(SCALES.read_text()))


def test_runnable_cli_reproduces_report(tmp_path):
    output = StringIO()
    call_command(
        "retrieval_experiment", "replay", str(REFERENCE), "--scales", str(SCALES), stdout=output
    )
    assert len(json.loads(output.getvalue())["briefs"]) >= 2
    seller = tmp_path / "seller.json"
    seller.write_text(json.dumps(SELLER))
    result = StringIO()
    call_command("retrieval_experiment", "draft", str(seller), stdout=result)
    assert json.loads(result.getvalue())["product"] == SELLER["description"]
