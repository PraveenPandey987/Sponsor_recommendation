"""The pilot lead can label observed, permitted sources without a model request."""

from datetime import timedelta

import pytest
from django.utils import timezone

from sponsor_recommendation.pilot.evidence import observe, remove_observations
from sponsor_recommendation.pilot.models import Brief, ScoringProfile
from sponsor_recommendation.pilot.readiness import sample_input

pytestmark = pytest.mark.django_db


@pytest.fixture
def sample(client, django_user_model, settings):
    settings.PILOT_SOURCE_POLICIES = {
        "youtube": {"uses": ["retrieve", "display", "derive", "extract"], "ttl_days": 5}
    }
    lead = django_user_model.objects.create_user(username="lead", is_staff=True)
    client.force_login(lead)
    brief = Brief.objects.create(
        brand="Desk",
        owner=lead,
        approved=True,
        cohort="established",
        niche="desk",
        details={"product": "Wrist rest", "buyer": "Coders", "problem": "Wrist pain"},
    )
    locator = "https://www.youtube.com/watch?v=abc123"
    video = observe(
        brief,
        "youtube",
        "video:abc123",
        {
            "video_id": "abc123",
            "title": "Programming with wrist pain",
            "description": "Acme paid for this video",
            "format": "unknown",
            "published_on": "2026-02-01",
        },
        locator=locator,
    )
    comments = observe(
        brief,
        "youtube",
        "comments:page",
        {"comments": [{"id": "comment-id", "text": "Where can I buy it?"}]},
        locator=locator,
    )
    return brief, video, comments, f"/portal/calibration/{brief.pk}/"


def queue(sample):
    from sponsor_recommendation.pilot.reference_review import prepare

    b, v, c, _ = sample
    return prepare(
        b,
        [
            ("intent", c.pk, "comment-id"),
            ("fit", v.pk, "title"),
            ("sponsorship", v.pk, "description"),
        ],
    )


def answer(response):
    return {
        "clock": response.context["clock"],
        "truth": "relevant",
        "language": "hi",
        "format": "Shorts",
        "code_switching": "yes",
    }


def test_only_staff_can_label_once_and_form_is_blind(
    sample, client, django_user_model, monkeypatch
):
    from sponsor_recommendation.pilot.models import ReferenceExample

    _, _, _, url = sample
    queue(sample)
    queue(sample)
    assert ReferenceExample.objects.count() == 3
    page = client.get(url)
    assert b"Where can I buy it?" in page.content and b"comment-id" in page.content
    assert b"Acme paid" not in page.content and b"checked=" not in page.content
    form = answer(page)
    now = timezone.now() + timedelta(seconds=17)
    monkeypatch.setattr(timezone, "now", lambda: now)
    assert client.post(url, {**form, "truth": "positive"}).status_code == 422
    assert client.post(url, form).status_code == 302
    assert client.post(url, form).status_code == 409
    row = ReferenceExample.objects.get(task="intent")
    assert row.reviewer.username == "lead" and row.seconds == 17 and row.code_switching
    assert b"Programming with wrist pain" in client.get(url).content
    assert not ScoringProfile.objects.exists()
    client.force_login(django_user_model.objects.create_user(username="other"))
    assert client.get(url).status_code == 404 and client.post(url, form).status_code == 404


def test_revocation_and_new_brief_hide_sources(sample, client, settings):
    from sponsor_recommendation.pilot.models import ReferenceExample

    b, _, c, url = sample
    queue(sample)
    form = answer(client.get(url))
    settings.PILOT_SOURCE_POLICIES["youtube"]["uses"].remove("display")
    assert b"Where can I buy" not in client.get(url).content
    assert client.post(url, form).status_code == 409
    settings.PILOT_SOURCE_POLICIES["youtube"]["uses"].append("display")
    remove_observations(b.pk, [c.pk])
    assert not ReferenceExample.objects.filter(source=c).exists()
    assert client.post(url, form).status_code == 409
    b.revision += 1
    b.save()
    assert b"Programming with wrist pain" not in client.get(url).content


def test_no_automatic_export_or_format_inference(sample, client, settings):
    from sponsor_recommendation.pilot.models import ReferenceExample
    from sponsor_recommendation.pilot.reference_review import reviewed_cases

    b, v, c, url = sample
    queue(sample)
    assert not ReferenceExample.objects.exclude(truth="").exists()
    assert client.post(url, answer(client.get(url))).status_code == 302
    with pytest.raises(ValueError, match="permission"):
        reviewed_cases(b)
    settings.PILOT_SOURCE_POLICIES["youtube"]["uses"].append("export")
    with pytest.raises(ValueError, match="permission"):
        reviewed_cases(b)
    for obs in (v, c):
        obs.uses = [*obs.uses, "export"]
        obs.save()
    (case,) = reviewed_cases(b)
    assert case["format"] == "Shorts" and case["truth"] == "relevant"
    _, citation, _ = sample_input(case, {"sources": ["youtube"]})
    assert citation["text"] == "Where can I buy it?"
    for override in ({"truth": "off_topic"}, {"format": "Long-form"}, {"reviewer": "other"}):
        with pytest.raises(ValueError):
            sample_input({**case, **override}, {"sources": ["youtube"]})
    v.refresh_from_db()
    assert v.payload["format"] == "unknown"


def test_invalid_selection_is_atomic(sample):
    from sponsor_recommendation.pilot.models import ReferenceExample
    from sponsor_recommendation.pilot.reference_review import prepare

    b, v, c, _ = sample
    with pytest.raises(ValueError):
        prepare(b, [("fit", v.pk, "title"), ("intent", c.pk, "missing")])
    assert not ReferenceExample.objects.exists()


def test_reference_check_lists_gaps_without_source_text(sample):
    import io
    import json

    from django.core.management import call_command

    b, v, c, _ = sample
    output = io.StringIO()
    call_command(
        "pilot_examples",
        str(b.pk),
        "--add",
        f"intent:{c.pk}:comment-id",
        "--add",
        f"fit:{v.pk}:title",
        stdout=output,
    )
    data = json.loads(output.getvalue())
    assert data["pending"] == 2 and data["reviewed"] == 0
    assert set(data["missing_formats"]) == {"Long-form", "Shorts"}
    assert data["qualified_creators"] == 0 and not data["export_permitted"]
    assert "Where can I buy" not in output.getvalue()


def test_staff_review_browser(live_server, sample, settings, client):
    from playwright.sync_api import expect, sync_playwright

    queue(sample)
    cookie = settings.SESSION_COOKIE_NAME
    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel="chrome")
        page = browser.new_page(viewport={"width": 375, "height": 840})
        page.context.add_cookies(
            [{"name": cookie, "value": client.cookies[cookie].value, "url": live_server.url}]
        )
        page.goto(live_server.url + "/portal/reviews/")
        page.get_by_role("link", name="Pilot examples · Desk").click()
        expect(page.locator("blockquote")).to_have_text("Where can I buy it?")
        page.get_by_role("link", name="Skip for now").click()
        expect(page.locator("blockquote")).to_have_text("Programming with wrist pain")
        page.get_by_role("radio", name="Strong").check()
        page.select_option("[name=language]", "en")
        page.select_option("[name=code_switching]", "no")
        page.select_option("[name=format]", "Long-form")
        page.get_by_role("button", name="Save and continue").click()
        expect(page.get_by_text("1 of 3 reviewed")).to_be_visible()
        expect(page.locator("blockquote")).to_have_text("Where can I buy it?")
        assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
        browser.close()
