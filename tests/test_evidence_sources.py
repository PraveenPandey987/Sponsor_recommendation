from datetime import timedelta
from io import BytesIO
from urllib.error import HTTPError

import pytest
from django.core.management import call_command
from django.utils import timezone

from sponsor_recommendation.pilot.evidence import SourceError, fetch_json, observe, project
from sponsor_recommendation.pilot.models import Outreach


@pytest.fixture
def policies(settings):
    settings.PILOT_SOURCE_POLICIES = {
        "A": {"uses": ["retrieve", "display"], "ttl_days": 1},
        "B": {"uses": ["retrieve", "extract", "derive", "display", "export"], "ttl_days": 2},
    }
    return settings.PILOT_SOURCE_POLICIES


@pytest.mark.django_db
def test_policy_controls_provenance_and_model_access(policies, published_slot):
    brief = published_slot().delivery.brief
    packet = {"excerpt": "a spoken mention"}
    first, other = [
        observe(brief, s, "V", packet, locator="V?t=90", language="hi") for s in policies
    ]
    assert first.read("display") == packet
    assert first.read("extract") is None and first.read("derive") is None
    assert other.read("extract") == other.read("derive") == packet
    assert other.pk == observe(brief, "B", "V", packet, locator="V?t=90", language="hi").pk
    assert other.revision and other.observed_at and other.language == "hi"
    assert other.uses == policies["B"]["uses"]
    assert other.expires_at - other.observed_at == timedelta(days=2)
    assert project({"source_refs": [first.pk], **packet}, "export") == {"unavailable": True}
    policies["B"]["uses"].remove("derive")
    assert other.read("derive") is None
    assert project({"nested": {"source_refs": [other.pk], **packet}}, "derive") == {
        "nested": {"unavailable": True}
    }


@pytest.mark.django_db
@pytest.mark.parametrize("manual", [True, False])
def test_expiry_drops_linked_payloads_without_losing_attribution(
    policies, published_slot, client, manual
):
    slot = published_slot()
    owner = slot.delivery.brief.owner
    Outreach.objects.create(
        owner=owner, slot=slot, channel="DM", sent_on="2026-07-04", request_key="request"
    )
    obs = observe(slot.delivery.brief, "B", "V", {"excerpt": "protected"}, locator="V")
    cached = observe(
        slot.delivery.brief,
        "B",
        "extract",
        {"source_refs": [obs.pk], "excerpt": "protected"},
        locator="V",
    )
    q = slot.review.assessment
    q.result.update(source_refs=[obs.pk], excerpt="protected")
    q.save()
    slot.recognition = "No"
    slot.evidence.update(excerpt="protected", source_refs=[obs.pk])
    slot.save()
    slot.review.decision = {"sentence": "protected"}
    slot.review.save()
    client.force_login(owner)
    if manual:
        call_command("expire_evidence", remove=obs.pk)
    else:
        obs.expires_at = timezone.now()
        obs.save()
        assert "protected" not in client.get(f"/api/slots/{slot.pk}/").content.decode()
    call_command("expire_evidence")
    call_command("expire_evidence")
    obs.refresh_from_db()
    cached.refresh_from_db()
    assert cached.payload is None and cached.removed_at
    slot.refresh_from_db()
    q.refresh_from_db()
    assert obs.removed_at and obs.payload is None and obs.read("extract") is None
    assert q.result.get("unavailable") and "protected" not in str(slot.review.decision)
    assert "protected" not in str(slot.evidence)
    assert client.get(f"/api/slots/{slot.pk}/").json()["unavailable"] is True
    assert (slot.rank, slot.bucket, slot.outreach.count()) == (1, 2, 1)


def test_failure_is_typed_and_sanitized(policies, caplog):
    def failed(request, timeout):
        raise HTTPError(
            "https://host/?key=secret", 503, "private@example.test", {}, BytesIO(b"raw-comment")
        )

    with pytest.raises(SourceError) as error:
        fetch_json("B", "transcript", "https://host/?key=secret", opener=failed)
    assert (error.value.source, error.value.stage, error.value.outcome) == (
        "B",
        "transcript",
        "transient",
    )
    for secret in ("secret", "private@example.test", "raw-comment"):
        assert secret not in str(error.value) + caplog.text
    with pytest.raises(SourceError, match="permission_denied"):
        fetch_json("unconfigured", "comments", "https://host/", opener=failed)
