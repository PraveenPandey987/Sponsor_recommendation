import pytest


@pytest.mark.parametrize(
    "field",
    [
        "buyer",
        "problem",
        "activity",
        "languages",
        "placement_format",
        "boundary",
        "in_scope",
        "out_of_scope",
        "price_tier",
        "region",
        "category",
        "product",
    ],
)
def test_missing_approval_field_is_named(brief_data, field):
    from sponsor_recommendation.pilot.intake import approval_errors

    del brief_data[field]
    assert field in approval_errors(brief_data)


@pytest.mark.django_db
@pytest.mark.parametrize("cohort,rivals", [("established", ["R"]), ("zero_to_one", [])])
def test_approve_and_reopen_after_empty_discovery(owner_client, brief_data, cohort, rivals):
    brief_data.update(cohort=cohort, rivals=rivals)
    response = owner_client.post("/api/briefs/", brief_data, content_type="application/json")
    assert response.status_code == 201
    pk = response.json()["id"]
    path = f"/api/briefs/{pk}/"
    assert (
        owner_client.post(path + "approve/", {}, content_type="application/json").status_code == 200
    )
    result = owner_client.get(path).json()
    assert result["brief"] == brief_data
    assert result["approved"] is True


@pytest.mark.django_db
def test_invalid_draft_cannot_be_approved(owner_client, brief_data):
    del brief_data["problem"]
    pk = owner_client.post("/api/briefs/", brief_data, content_type="application/json").json()["id"]
    response = owner_client.post(f"/api/briefs/{pk}/approve/", {}, content_type="application/json")
    assert response.status_code == 422 and "problem" in response.json()["errors"]
    assert not owner_client.get(f"/api/briefs/{pk}/").json()["approved"]


@pytest.mark.django_db
def test_roster_includes_undelivered_brands_and_is_staff_only(
    owner_client, brief_data, django_user_model
):
    for i in range(9):
        data = dict(
            brief_data,
            brand=f"Brand {i}",
            cohort="established" if i < 7 else "zero_to_one",
            niche=["skincare", "fitness"][i % 2],
        )
        assert (
            owner_client.post("/api/briefs/", data, content_type="application/json").status_code
            == 201
        )
    assert owner_client.get("/api/roster/").status_code == 403
    owner_client.force_login(django_user_model.objects.create_user(username="lead", is_staff=True))
    assert owner_client.get("/api/roster/").json() == {
        "established": 7,
        "established_target": [6, 8],
        "established_niches": 2,
        "niche_target": [1, 2],
        "zero_to_one": 2,
        "zero_to_one_target": 2,
    }


@pytest.mark.django_db
def test_brand_is_unique_and_owner_access_is_scoped(owner_client, brief_data, django_user_model):
    response = owner_client.post("/api/briefs/", brief_data, content_type="application/json")
    pk = response.json()["id"]
    assert (
        owner_client.post("/api/briefs/", brief_data, content_type="application/json").status_code
        == 409
    )
    owner_client.force_login(django_user_model.objects.create_user(username="other"))
    assert owner_client.get(f"/api/briefs/{pk}/").status_code == 404
    owner_client.logout()
    assert owner_client.get("/api/briefs/").status_code == 401


@pytest.mark.django_db
def test_correct_a_draft_then_freeze_it(owner_client, brief_data):
    del brief_data["buyer"]
    pk = owner_client.post("/api/briefs/", brief_data, content_type="application/json").json()["id"]
    path = f"/api/briefs/{pk}/"
    assert (
        owner_client.patch(path, {"buyer": "students"}, content_type="application/json").status_code
        == 200
    )
    assert (
        owner_client.post(path + "approve/", {}, content_type="application/json").status_code == 200
    )
    assert (
        owner_client.patch(
            path, {"buyer": "someone else"}, content_type="application/json"
        ).status_code
        == 409
    )
    assert owner_client.get(path).json()["brief"]["buyer"] == "students"
