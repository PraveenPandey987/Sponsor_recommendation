import json
from io import BytesIO

import pytest
from django.core.management import call_command

from sponsor_recommendation.pilot.evidence import SourceError, observe
from sponsor_recommendation.pilot.extraction import extract
from sponsor_recommendation.pilot.gemini import GeminiFlash
from sponsor_recommendation.pilot.models import SourceObservation


@pytest.mark.django_db
def test_cache_follows_revision_and_current_permission(monkeypatch, settings, published_slot):
    settings.PILOT_SOURCE_POLICIES = {
        k: {"uses": ["retrieve", "extract", "derive", "display"], "ttl_days": 4}
        for k in ("transcript", "gemini")
    }
    calls = []

    def respond(request, timeout):
        calls.append(request)
        return BytesIO(
            json.dumps(
                {
                    "candidates": [
                        {
                            "content": {
                                "parts": [{"text": json.dumps({"claims": [], "uncertain": False})}]
                            }
                        }
                    ]
                }
            ).encode()
        )

    monkeypatch.setattr("urllib.request.urlopen", respond)
    b = published_slot().delivery.brief
    source = observe(b, "transcript", "V", {"text": "demo"}, locator="V")
    model = GeminiFlash("token")
    evidence = [{"id": "V:0", "text": "demo", "source_refs": [source.pk]}]
    a = extract(model, b, "sponsorship", "V", evidence)
    assert a == extract(model, b, "sponsorship", "V", evidence)
    assert len(calls) == 1
    revised = observe(b, "transcript", "V", {"text": "demo2"}, locator="V")
    extract(
        model,
        b,
        "sponsorship",
        "V",
        [{**evidence[0], "text": "demo2", "source_refs": [revised.pk]}],
    )
    assert len(calls) == 2
    settings.PILOT_SOURCE_POLICIES["transcript"]["uses"].remove("extract")
    with pytest.raises(SourceError):
        extract(model, b, "sponsorship", "V", evidence)
    assert len(calls) == 2
    call_command("expire_evidence", remove=source.pk)
    assert SourceObservation.objects.get(pk=a["observation_id"]).payload is None


def test_local_env_keeps_existing_values(tmp_path, monkeypatch):
    from sponsor_recommendation.settings import load_environment

    monkeypatch.setenv("GEMINI_API_KEY", "shell")
    monkeypatch.delenv("PILOT_TOKEN", raising=False)
    path = tmp_path / ".env"
    path.write_text('GEMINI_API_KEY=other\nPILOT_TOKEN="contains=equals"\n# test', encoding="utf8")
    load_environment(path)
    assert __import__("os").environ["GEMINI_API_KEY"] == "shell"
    assert __import__("os").environ["PILOT_TOKEN"] == "contains=equals"
