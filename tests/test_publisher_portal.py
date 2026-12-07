import pytest

from contracts.e4.scenario import Pilot
from sponsor_recommendation.pilot.models import Delivery, ScoringProfile, Slot


@pytest.fixture
def pilot(client, django_user_model, tmp_path):
    return Pilot(client, django_user_model, tmp_path)


def approve(pilot, number, bucket=2, route=True):
    channel, _ = pilot.candidate(f"C{number:02d}", bucket)
    packet = pilot.decision(channel)
    if not route:
        packet["contact"] = None
    decision = pilot.review(channel, packet).json()
    assert decision["status"] == ("complete" if route else "qualified, no contact route")
    return channel


def preview(pilot):
    url = f"/portal/publish/{pilot.brief.pk}/"
    result = pilot.client.get(url)
    assert result.status_code == 200
    assert "no-store" in result["Cache-Control"]
    return (
        url,
        result,
        {"profile_version": "fixture-v1", "preview_token": result.context["preview_token"]},
    )


@pytest.mark.django_db
def test_publish_exact_reconciled_supply_and_return_original_on_retries(pilot):
    for i in range(14):
        approve(pilot, i, 1 if i < 2 else 2)
    url, page, body = preview(pilot)
    expected = [(f"C{i:02d}", 1 if i < 2 else 2, i + 1 if i < 2 else i - 1) for i in range(10)]
    assert [(r["channel_id"], r["bucket"], r["rank"]) for r in page.context["rows"]] == expected
    assert "Publish shortlist" in page.content.decode()
    assert not Delivery.objects.exists()
    for _ in range(2):
        result = pilot.client.post(url, body, follow=True)
        assert result.status_code == 200 and "Published" in result.content.decode()
        assert (
            list(
                Slot.objects.order_by("bucket", "rank").values_list("channel_id", "bucket", "rank")
            )
            == expected
        )
    assert Delivery.objects.count() == 1 and Delivery.objects.get().delivered_at


@pytest.mark.django_db
def test_contact_lost_before_publish_invalidates_token_then_allows_fresh_preview(pilot):
    candidates = [approve(pilot, i) for i in range(7)]
    url, original, body = preview(pilot)
    assert "3 unfilled" in original.content.decode()
    stale = candidates[0]
    packet = pilot.decision(stale)
    packet["contact"] = None
    pilot.review(stale, packet)
    conflict = pilot.client.post(url, body)
    assert conflict.status_code == 409 and "Refresh preview" in conflict.content.decode()
    assert f'href="{url}"' in conflict.content.decode()
    assert not Delivery.objects.exists()
    url, new_page, fresh = preview(pilot)
    assert stale.channel_id not in [r["channel_id"] for r in new_page.context["rows"]]
    assert fresh["preview_token"] != body["preview_token"]
    assert pilot.client.post(url, fresh, follow=True).status_code == 200
    assert Delivery.objects.get().unfilled == 4 and Slot.objects.count() == 6


@pytest.mark.django_db
@pytest.mark.parametrize("size", [0, 7])
def test_confirm_partial_or_empty_outcome_with_reason(pilot, size):
    for i in range(size or 1):
        approve(pilot, i, route=bool(size))
    url, preview_page, body = preview(pilot)
    if not size:
        assert "Close as undelivered" in preview_page.content.decode()
    result = pilot.client.post(url, body, follow=True)
    row = Delivery.objects.get()
    assert row.brief == pilot.brief and bool(row.delivered_at) == bool(size)
    assert row.unfilled == 10 - size and row.reason
    assert row.slots.count() == size
    assert f"Delivery #{row.pk}" in result.content.decode()
    if not size:
        assert "no contact route" in result.content.decode()


@pytest.mark.django_db
def test_require_lead_and_original_preview_even_for_empty_supply(pilot):
    url, page, body = preview(pilot)
    for invalid in ({}, {"preview_token": "forged", "profile_version": "fixture-v1"}):
        assert pilot.client.post(url, invalid).status_code == 409
    assert not Delivery.objects.exists()
    pilot.client.force_login(pilot.owner)
    assert pilot.client.get(url).status_code == pilot.client.post(url, body).status_code == 403


@pytest.mark.django_db
def test_no_frozen_profile_blocks_publication_and_selection_is_pinned(pilot):
    approve(pilot, 1)
    url, page, body = preview(pilot)
    ScoringProfile.objects.create(
        version="v2", package=ScoringProfile.objects.get().package, frozen=True
    )
    assert pilot.client.post(url, {**body, "profile_version": "v2"}).status_code == 409
    ScoringProfile.objects.update(frozen=False)
    assert "frozen scoring profile" in pilot.client.get(url).content.decode()
    assert not Delivery.objects.exists()
