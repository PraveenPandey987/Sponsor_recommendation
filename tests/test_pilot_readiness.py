import io
import json
from copy import deepcopy
from pathlib import Path

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError

from contracts.e6 import recordings
from sponsor_recommendation.pilot.evidence import observe
from sponsor_recommendation.pilot.models import Brief, Candidate, ScoringProfile
from sponsor_recommendation.pilot.revisions import record_revision

pytestmark = pytest.mark.django_db


def run(action, manifest, recording):
    return json.loads(
        call_command(
            "pilot_readiness", action, str(manifest), recording=str(recording), stdout=io.StringIO()
        )
    )


@pytest.fixture
def inputs(tmp_path, settings, monkeypatch, django_user_model):
    from datetime import date
    from urllib import request

    recordings.install(settings, monkeypatch)
    monkeypatch.setenv("DJANGO_SECRET_KEY", "local-test-signature-only")
    user = django_user_model.objects.create_user(username="lead", is_staff=True)
    brief = Brief.objects.create(
        brand="One",
        owner=user,
        approved=True,
        cohort="established",
        niche="desk",
        details={"buyer": "programmers", "problem": "wrist pain", "activity": "coding"},
    )
    package = json.loads(
        (Path(__file__).parents[1] / "contracts/e3/fixture_profile.json").read_text()
    )
    package.update(version="desk-release", niches=["desk"], extraction_version="pilot-1")
    cases = []
    pins = []
    for i in range(4):
        label = ["weak", "moderate", "strong", "strong"][i]
        vid = f"desk-{i}"
        fmt = "Shorts" if i == 1 else "Long-form"
        video = {
            "video_id": vid,
            "title": recordings.TOPIC,
            "description": recordings.READ if i == 0 else recordings.TOPIC,
            "language": "hi",
            "published_on": "2026-03-01",
            "format": fmt,
        }
        obs = observe(
            brief,
            "youtube",
            "video:" + vid,
            video,
            locator="https://www.youtube.com/watch?v=" + vid,
            language="hi",
        )
        c = Candidate.objects.create(brief=brief, channel_id="channel" + vid)
        q = record_revision(
            c,
            date(2026, 7, 1),
            {
                "bucket": 2,
                "coverage": {"videos": [{**video, "placements": []}]},
                "intent": {"state": "observed", "rate_per_1000": 1, "distinct": 5},
                "source_refs": [obs.pk],
            },
        )
        pins.append(
            {"assessment_id": q.pk, "label": label, "video_id": vid, "sentence": recordings.TOPIC}
        )
        if i < 3:
            package["examples"][i].update(
                label=label,
                video_id=vid,
                niche="desk",
                format=fmt,
                language="hi",
                buyer="programmers",
                problem="wrist pain",
                activity="coding",
                published_on="2026-03-01",
                rate_per_1000=1,
            )
            for task, truth in [
                ("sponsorship", ["positive", "negative", "ambiguous"][i]),
                ("fit", label),
                ("intent", "relevant" if i == 0 else "off_topic"),
            ]:
                ref = obs
                selector = "description"
                if task == "intent":
                    message = {"id": vid + "-comment", "text": "Where can I buy the wrist rest?"}
                    ref = observe(
                        brief,
                        "youtube",
                        "comments:" + vid,
                        {"comments": [message]},
                        locator=obs.locator,
                    )
                    selector = message["id"]
                cases.append(
                    {
                        "id": f"{task}-{i}",
                        "task": task,
                        "video_id": vid,
                        "source_id": ref.pk,
                        "selector": selector,
                        "language": "hi",
                        "niche": "desk",
                        "format": fmt,
                        "code_switching": i == 1,
                        "truth": truth,
                        "reviewer": "person",
                        "review_seconds": 11,
                    }
                )
    from functools import wraps

    prev = request.urlopen

    @wraps(prev)
    def versioned(req, *args, **kwargs):
        response = json.load(prev(req, *args, **kwargs))
        response["modelVersion"] = "gemini-2.5-flash-001"
        if "sponsorship-2" in req.data.decode():
            response["candidates"][0]["content"]["parts"][0]["text"] = json.dumps(
                {"claims": [], "uncertain": True}
            )
        return io.BytesIO(json.dumps(response).encode())

    monkeypatch.setattr(request, "urlopen", versioned)
    manifest = {
        "origin": "pilot",
        "profile": package,
        "model": "gemini-2.5-flash",
        "model_version": "gemini-2.5-flash-001",
        "permission": {
            "id": "signed-approval-1",
            "approved_by": "lead",
            "valid_through": "2099-01-01",
            "sources": ["youtube"],
        },
        "cases": cases,
        "references": pins[:3],
        "unrelated": pins[3],
        "adjudications": {},
        "release": {"by": "lead", "decision": "hold", "reason": "inspect reported mismatches"},
    }
    path = tmp_path / "manifest.json"
    path.write_text(json.dumps(manifest))
    return path, tmp_path / "record.json", manifest


def test_missing_live_data_and_fixture_do_not_release(inputs):
    path, rec, manifest = inputs
    manifest["profile"]["version"] = "fixture-v1"
    path.write_text(json.dumps(manifest))
    with pytest.raises(CommandError, match="fixture"):
        run("freeze", path, rec)
    manifest["profile"]["version"] = "new"
    manifest["cases"] = [c for c in manifest["cases"] if c["format"] != "Shorts"]
    path.write_text(json.dumps(manifest))
    with pytest.raises(CommandError, match="Shorts"):
        run("sample", path, rec)
    assert not rec.exists() and not ScoringProfile.objects.exists()


def test_model_pin_and_region_fail_closed(inputs):
    path, recording, manifest = inputs
    manifest["model_version"] = "gemini-2.5-flash-unexpected"
    path.write_text(json.dumps(manifest))
    with pytest.raises(CommandError, match="model version"):
        run("sample", path, recording)
    assert not recording.exists()
    manifest["profile"]["regional_languages"].append("ta")
    path.write_text(json.dumps(manifest))
    with pytest.raises(CommandError, match="language=ta"):
        run("sample", path, recording)


def test_changed_calibration_inputs_require_new_capture(inputs):
    path, recording, manifest = inputs
    run("sample", path, recording)
    manifest["cases"][0]["review_seconds"] += 1
    path.write_text(json.dumps(manifest))
    with pytest.raises(CommandError, match="does not match"):
        run("freeze", path, recording)
    assert not ScoringProfile.objects.exists()


def test_live_sample_replay_and_signed_release(inputs, monkeypatch):
    path, rec, manifest = inputs
    run("sample", path, rec)
    monkeypatch.delenv("GEMINI_API_KEY")
    report = run("replay", path, rec)
    assert not report["ready"] and report["counts"]["sponsorship"]["hi"] == {
        "match": 2,
        "error": 0,
        "abstain": 1,
    }
    assert report["review_seconds"] == 99 and "fit-0" in report["disputed"]
    assert "Where can I buy" not in rec.read_text()
    with pytest.raises(CommandError, match="Release"):
        run("freeze", path, rec)
    manifest["adjudications"] = {
        key: {"by": "lead", "decision": "retain_reference", "reason": "Rechecked source"}
        for key in report["disputed"]
    }
    manifest["release"].update(decision="approve", reason="Source and disputes checked")
    path.write_text(json.dumps(manifest))
    approved = run("freeze", path, rec)
    assert (
        approved["ready"] and approved["stability"]["original"] == approved["stability"]["replayed"]
    )
    assert approved["release"] == manifest["release"]
    assert approved["source_coverage"]["youtube"] == 9
    assert ScoringProfile.objects.get(frozen=True).version == "desk-release"
    assert run("freeze", path, rec) == approved
    assert run("replay", path, rec) == approved


def test_tamper_permission_and_expiry_block_reuse(inputs, settings):
    path, rec, manifest = inputs
    run("sample", path, rec)
    original = json.loads(rec.read_text())
    altered = deepcopy(original)
    altered["results"][0]["label"] = "negative"
    rec.write_text(json.dumps(altered))
    with pytest.raises(CommandError, match="signature"):
        run("replay", path, rec)
    rec.write_text(json.dumps(original))
    settings.PILOT_SOURCE_POLICIES["youtube"]["uses"].remove("export")
    with pytest.raises(CommandError, match="permission"):
        run("replay", path, rec)
