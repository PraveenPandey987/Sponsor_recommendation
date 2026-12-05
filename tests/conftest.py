import pytest


@pytest.fixture
def brief_data():
    return {
        "brand": "G",
        "cohort": "established",
        "niche": "skincare",
        "product": "face wash",
        "category": "cleanser",
        "price_tier": "budget",
        "buyer": "students",
        "problem": "oily skin",
        "activity": "morning routine",
        "region": "India",
        "languages": ["hi"],
        "placement_format": "Either",
        "boundary": "facial cleansers",
        "in_scope": "cleanser",
        "out_of_scope": "sunscreen",
        "rivals": ["R"],
        "prior_shortlist": ["C7"],
    }


@pytest.fixture
def owner_client(client, django_user_model):
    client.force_login(django_user_model.objects.create_user(username="owner"))
    return client
