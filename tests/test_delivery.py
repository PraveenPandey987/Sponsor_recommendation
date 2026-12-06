from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest
from django.db import close_old_connections, connections
from django.test import Client

from contracts.e4.scenario import Pilot
from sponsor_recommendation.pilot.delivery import allocate
from sponsor_recommendation.pilot.models import Delivery, Slot


@pytest.mark.parametrize(
    "supply,counts,zero",
    [
        ((7, 7), (5, 5), False),
        ((2, 12), (2, 8), False),
        ((12, 2), (8, 2), False),
        ((0, 12), (0, 10), True),
        ((2, 5), (2, 5), False),
        ((2, 12), (0, 10), True),
    ],
)
def test_top_eligible_supply_is_backfilled_in_rank_order(supply, counts, zero):
    rows = [
        {"bucket": b, "rank": r, "channel_id": f"{b}/{r}"}
        for b, n in enumerate(supply, 1)
        for r in range(1, n + 1)
    ]
    chosen = allocate(rows, only_untapped=zero)
    for b, n in enumerate(counts, 1):
        assert [r["rank"] for r in chosen if r["bucket"] == b] == list(range(1, n + 1))


@pytest.fixture
def pilot(client, django_user_model, tmp_path):
    return Pilot(client, django_user_model, tmp_path)


def approve(pilot, channel, bucket):
    c, _ = pilot.candidate(channel, bucket)
    packet = pilot.decision(c)
    assert pilot.review(c, packet).json()["status"] == "complete"
    return c


@pytest.mark.django_db
def test_partial_delivery_is_permanent_despite_new_supply_and_retry(pilot):
    for i in range(7):
        approve(pilot, f"C{i}", 1 if i < 2 else 2)
    first = pilot.deliver()
    assert first.status_code == 201
    frozen = first.json()
    assert frozen["unfilled"] == 3 and frozen["reason"] and frozen["delivered_at"]
    assert len(frozen["slots"]) == 7 and frozen["profile_version"] == "fixture-v1"
    approve(pilot, "A", 1)
    second = pilot.deliver()
    assert second.status_code == 200 and second.json() == frozen
    assert Slot.objects.count() == 7 and Delivery.objects.count() == 1


@pytest.mark.django_db
def test_undelivered_keeps_enrollment_and_route_failure_reason(pilot):
    c, _ = pilot.candidate("A", 2)
    packet = pilot.decision(c)
    packet["contact"] = None
    pilot.review(c, packet)
    data = pilot.deliver().json()
    assert data["delivered_at"] is None and data["slots"] == []
    assert "no contact route" in data["reason"]
    assert Delivery.objects.get().brief_id == pilot.brief.pk
    assert pilot.deliver().json() == data


@pytest.mark.django_db
def test_changed_revision_or_unverified_profile_cannot_deliver_old_review(pilot):
    c = approve(pilot, "A", 1)
    _, _ = pilot.candidate("B", 2)
    assert pilot.deliver(profile_version="draft").status_code == 422
    c.assessment = None
    c.save(update_fields=["assessment"])
    result = pilot.deliver().json()
    assert result["slots"] == [] and result["delivered_at"] is None


@pytest.mark.django_db(transaction=True)
def test_simultaneous_publication_freezes_one_snapshot(pilot):
    approve(pilot, "A", 1)
    clients = [Client(), Client()]
    for client in clients:
        client.force_login(pilot.lead)
    gate = Barrier(2)

    def publish(client):
        close_old_connections()
        try:
            gate.wait(timeout=10)
            response = client.post(
                f"/api/briefs/{pilot.brief.pk}/delivery/",
                {"profile_version": "fixture-v1"},
                content_type="application/json",
            )
            return response.status_code, response.json()
        finally:
            connections.close_all()

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(publish, clients))
    assert sorted(status for status, _ in results) == [200, 201]
    assert results[0][1] == results[1][1]
    assert Delivery.objects.count() == Slot.objects.count() == 1
