import pytest

from sponsor_recommendation.pilot.models import Brief, Delivery, Outreach


def confirm(s, answer="No"):
    s.recognition = answer
    s.recognized_at = s.delivery.delivered_at
    s.save()
    return Outreach.objects.create(
        slot=s,
        owner=s.delivery.brief.owner,
        request_key="first",
        sent_on="2026-07-03",
        channel="email",
    )


@pytest.fixture
def lead(client, django_user_model):
    client.force_login(django_user_model.objects.create_user(username="lead", is_staff=True))
    return client


@pytest.mark.django_db
def test_two_bucket_denominators_include_unopened_deliveries(published_slot, lead):
    deliveries = []
    for _ in range(2):
        first = published_slot(1)
        slots = [first, published_slot(1, delivery=first.delivery)]
        slots.extend(published_slot(2, delivery=first.delivery) for _ in range(8))
        deliveries.append(slots)
    slots = deliveries[0]
    for n in (0, 2, 3, 4):
        confirm(slots[n], "Yes" if n == 4 else "No")
    s = slots[0]
    Outreach.objects.create(
        slot=s,
        owner=s.delivery.brief.owner,
        request_key="repeat",
        channel="DM",
        sent_on="2026-07-04",
    )
    report = lead.get("/api/pilot/report/").json()
    for bucket, num, all_num, den in [("1", 1, 1, 4), ("2", 2, 3, 16)]:
        counts = report["buckets"][bucket]
        assert counts["true_requests_per_slot"] == {
            "numerator": num,
            "denominator": den,
            "rate": num / den,
        }
        assert counts["all_requests_per_slot"] == {
            "numerator": all_num,
            "denominator": den,
            "rate": all_num / den,
        }
    assert report["cohorts"]["zero_to_one"]["pass_rate"] == {
        "numerator": 0,
        "denominator": 0,
        "rate": None,
    }
    assert report["overall"]["pass_rate"]["numerator"] == 1


@pytest.fixture
def reconciled_pilot(published_slot):
    records = []
    for i in range(5):
        s = published_slot(2, cohort="zero_to_one" if i == 4 else "established")
        if i in (0, 1, 4):
            for slot in [s, published_slot(2, s.delivery), published_slot(2, s.delivery)]:
                records.append(confirm(slot))
    for i in range(5):
        brief = Brief.objects.create(
            owner=s.delivery.brief.owner,
            brand=f"U{i}",
            cohort="zero_to_one" if i == 4 else "established",
            details={},
        )
        Delivery.objects.create(
            brief=brief, profile=s.delivery.profile, reason="no candidates", unfilled=10
        )
    return records


@pytest.mark.django_db
def test_threshold_replays_at_three_then_two_out_of_five(reconciled_pilot, lead):
    records = reconciled_pilot
    report = lead.get("/api/pilot/report/").json()
    assert (
        report["overall"]["coverage"]["rate"] == 0.5
        and report["overall"]["pass_rate"]["rate"] == 0.6
    )
    assert report["result"] == "pass"
    records[0].delete()
    assert lead.get("/api/pilot/report/").json()["result"] == "fail"


@pytest.mark.django_db
def test_views_are_scoped_idempotent_and_follow_original_rank(
    published_slot, client, django_user_model
):
    s = published_slot(1)
    published_slot(1, s.delivery)
    url = f"/api/slots/{s.pk}/views/"

    def view(key):
        return client.post(url, {"event_id": key}, content_type="application/json")

    client.force_login(django_user_model.objects.create_user(username="outsider"))
    assert view("V").status_code == 404
    client.force_login(s.delivery.brief.owner)
    assert view("V").status_code == 409
    confirm(s)
    assert [view(k).status_code for k in ("V", "V", "W")] == [201, 200, 201]
    assert client.get("/api/pilot/report/").status_code == 403
    client.force_login(django_user_model.objects.create_user(username="report-lead", is_staff=True))
    r = client.get("/api/pilot/report/").json()
    assert (
        r["buckets"]["1"]["views"] == 2
        and r["buckets"]["1"]["all_requests_per_slot"]["numerator"] == 1
    )
    assert r["buckets"]["2"]["true_requests_per_slot"] == {
        "numerator": 0,
        "denominator": 0,
        "rate": None,
    }
    ranks = r["buckets"]["1"]["ranks"]
    assert ranks["1"]["true_requests_per_slot"]["numerator"] == 1 and ranks["1"]["views"] == 2
    assert ranks["2"]["true_requests_per_slot"]["numerator"] == ranks["2"]["views"] == 0


@pytest.mark.django_db
def test_historical_report_excludes_later_events_and_enrollments(published_slot, lead):
    s = published_slot()
    confirm(s)
    Brief.objects.create(
        owner=s.delivery.brief.owner, brand="Late", cohort="established", details={}
    )
    report = lead.get("/api/pilot/report/", {"as_of": "2026-07-10"}).json()
    assert report["provisional"] and report["result"] == "pending"
    assert report["overall"]["coverage"]["denominator"] == 1
    assert report["buckets"]["2"]["true_requests_per_slot"]["numerator"] == 0


@pytest.mark.django_db
def test_final_dashboard_reconciles_with_e5(reconciled_pilot, lead):
    response = lead.get("/portal/report/")
    assert response.status_code == 200
    html = response.content.decode()
    for expected in ("Final", "5/10", "3/5", "4/8", "2/4", "1/2", "1/1", "Run a larger pilot"):
        assert expected in html
    assert "data-true-total>9<" in html
    assert response.context["report"]["track_b"]["decision"] == "larger_pilot"


@pytest.mark.django_db
def test_provisional_dashboard_preserves_zero_and_unopened_slots(published_slot, lead):
    slot = published_slot()
    published_slot(2, slot.delivery)
    response = lead.get("/portal/report/", {"as_of": "2026-07-10"})
    assert response.status_code == 200
    html = response.content.decode()
    assert "Provisional" in html and "0/0 · Undefined" in html and "0/2" in html
    assert "data-true-total>0<" in html
    assert lead.get("/portal/report/", {"as_of": "tomorrow"}).status_code == 422


@pytest.mark.django_db
def test_owner_cannot_view_other_brands_results(published_slot, owner_client):
    slot = published_slot()
    for url in ("/portal/report/", "/api/pilot/report/"):
        response = owner_client.get(url)
        assert response.status_code == 403
        assert slot.delivery.brief.brand not in response.content.decode()
