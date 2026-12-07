import json
from io import BytesIO

import pytest

from sponsor_recommendation.pilot.evidence import observe
from sponsor_recommendation.pilot.extraction import extract
from sponsor_recommendation.pilot.gemini import GeminiFlash
from sponsor_recommendation.pilot.intent import observed_intent
from sponsor_recommendation.pilot.judgments import UnsupportedJudgment, fit_judgment, intent_labels

FIT = [
    {"id": "V:title", "text": "Wrist pain relief for programmers while coding", "language": "hi"}
]
SENTENCE = "This Hindi video addresses wrist pain for programmers while coding."
JUDGMENT = {
    "label": "strong",
    "relevant": True,
    "quote": FIT[0]["text"],
    "evidence_id": "V:title",
    "sentence": SENTENCE,
}


def test_approved_fit_requires_local_supported_citation():
    fit = fit_judgment(JUDGMENT, FIT)
    assert fit["sentence"] == SENTENCE and fit["label"] == "strong" and fit["language"] == "hi"
    for changes in (
        {"evidence_id": "another:title"},
        {"quote": "invented"},
        {"sentence": "A cleanser for swimmers."},
        {"sentence": ""},
        {"label": "100%"},
        {"relevant": "yes"},
    ):
        with pytest.raises(UnsupportedJudgment):
            fit_judgment({**JUDGMENT, **changes}, FIT)


@pytest.mark.django_db
def test_hindi_hinglish_duplicates_and_unrelated_purchase_questions(
    settings, monkeypatch, published_slot
):
    settings.PILOT_SOURCE_POLICIES = {
        k: {"uses": ["retrieve", "extract", "derive", "display"], "ttl_days": 3}
        for k in ("youtube", "gemini")
    }
    brief = published_slot().delivery.brief
    brief.details = {
        "product": "cleanser",
        "buyer": "students",
        "problem": "oily skin",
        "activity": "daily skincare",
    }
    texts = [
        "यह क्लीन्ज़र कहां से खरीदूं?",
        "bhai cleanser ka link do",
        "nice video!",
        "Where do I buy that ring?",
        "Face wash kitne ka hai?",
    ]
    labels = [True, True, False, False, True]
    items = []
    for i, text in enumerate(texts):
        ref = observe(brief, "youtube", str(i), {"text": text}, locator=f"V?lc={i}")
        items.append({"id": str(i), "text": text, "source_refs": [ref.pk]})

    def recorded(request, timeout):
        packet = json.loads(json.loads(request.data)["contents"][0]["parts"][0]["text"])
        assert packet["task"] == "intent" and packet["brief"]["problem"] == "oily skin"
        judgments = {
            "labels": [
                {"evidence_id": e["id"], "quote": e["text"], "buying_intent": labels[int(e["id"])]}
                for e in reversed(packet["evidence"])
            ]
        }
        return BytesIO(
            json.dumps(
                {"candidates": [{"content": {"parts": [{"text": json.dumps(judgments)}]}}]}
            ).encode()
        )

    monkeypatch.setattr("urllib.request.urlopen", recorded)
    result = extract(GeminiFlash("key"), brief, "intent", "V", items)["result"]
    comments = [
        {
            **e,
            "published_at": "2026-06-01T00:00:00Z",
            "author": author,
            "buying_intent": result[e["id"]]["buying_intent"],
        }
        for e, author in zip(items, ["A", "B", "C", "D", "A"], strict=True)
    ]
    observed = observed_intent(
        [
            {
                "video_id": "V",
                "published_on": "2026-05-22",
                "views": 1000,
                "relevant": True,
                "comment_status": "complete",
                "comments": comments,
            }
        ]
    )
    assert observed["distinct"] == 2
    assert result["0"]["quote"] == texts[0]
    assert {e["comment_id"] for e in observed["evidence"]} == {"1", "4"}


@pytest.mark.parametrize(
    "change", [{"evidence_id": "other"}, {"buying_intent": 1}, {"quote": "another"}]
)
def test_invalid_comment_citation_or_label_cannot_count(change):
    label = {"evidence_id": "c", "quote": "link?", "buying_intent": True}
    evidence = [{"id": "c", "text": "link?"}]
    for rows in ([], [label, label], [{**label, **change}]):
        with pytest.raises(UnsupportedJudgment):
            intent_labels({"labels": rows}, evidence)
