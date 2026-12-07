"""E6. A product becomes a reviewed 2/8 shortlist and one confirmed discovery."""

from datetime import datetime
from pathlib import Path

from django.core.management import call_command
from django.utils import timezone
from playwright.sync_api import expect, sync_playwright

from sponsor_recommendation.pilot.models import Brief, Delivery

from .recordings import install


def test_product_to_verified_contact_and_report(
    live_server, django_user_model, monkeypatch, settings
):
    clock = [datetime.fromisoformat("2026-07-01T10:00:00+05:30")]
    monkeypatch.setattr(timezone, "now", lambda: clock[0])
    calls = install(settings, monkeypatch)
    users = [
        django_user_model.objects.create_user(
            username=role, password="test-only", is_staff=role == "lead"
        )
        for role in ("owner", "reviewer", "lead")
    ]
    call_command(
        "scoring_profile", "freeze", str(Path(__file__).parents[1] / "e3" / "fixture_profile.json")
    )
    # Playwright's sync bridge owns an idle asyncio loop on this test thread.
    # Database calls here are serial. HTTP requests use Django's live server threads.
    monkeypatch.setenv("DJANGO_ALLOW_ASYNC_UNSAFE", "true")
    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel="chrome")

        def login(user):
            page = browser.new_page()
            page.set_default_timeout(5000)
            page.goto(live_server.url + "/accounts/login/")
            page.fill("[name=username]", user.username)
            page.fill("[name=password]", "test-only")
            page.get_by_role("button", name="Sign in").click()
            return page

        owner, reviewer, lead = map(login, users)
        owner.get_by_role("link", name="New brief").first.click()
        for field, value in {
            "product": "wrist rest for programmers",
            "brand": "DeskCo",
            "niche": "ergonomics",
            "buyer": "programmers",
            "problem": "wrist pain",
            "activity": "coding",
            "languages": "hi",
            "category": "desk accessories",
            "price_tier": "budget",
            "region": "India",
            "boundary": "wrist rests",
            "in_scope": "wrist rest",
            "out_of_scope": "laptop",
            "rivals": "Acme",
        }.items():
            owner.fill(f"[name={field}]", value)
        owner.select_option("[name=placement_format]", "Long-form")
        owner.get_by_role("button", name="Confirm brief").click()
        brief = Brief.objects.get()
        brief.reviewers.add(users[1])
        owner.get_by_role("button", name="Find creators").click()
        expect(owner.get_by_text("Queued", exact=True).first).to_be_visible()
        call_command("work_discovery", "--once")
        assert {
            "www.googleapis.com",
            "sponsor.ajay.app",
            "test.example",
            "generativelanguage.googleapis.com",
        } <= set(calls)
        for _ in range(10):
            reviewer.goto(live_server.url + "/portal/reviews/")
            reviewer.locator("a[data-review]").first.click()
            reviewer.select_option("[name=route_type]", "business_email")
            reviewer.fill("[name=route_value]", "business@example.org")
            reviewer.fill("[name=route_source]", "https://example.org/contact")
            reviewer.fill("[name=verified_on]", "2026-07-01")
            for check in reviewer.locator("form[data-decision] input[type=checkbox]").all():
                check.check()
            reviewer.get_by_role("button", name="Complete review").click()
            expect(reviewer.locator("form[data-decision]")).to_have_count(0)
        lead.goto(live_server.url + f"/portal/publish/{brief.pk}/")
        lead.get_by_role("button", name="Publish shortlist").click()
        expect(lead.get_by_text("Published", exact=True)).to_be_visible()
        delivery = Delivery.objects.get()
        assert [delivery.slots.filter(bucket=i).count() for i in (1, 2)] == [2, 8]
        owner.goto(live_server.url + f"/portal/briefs/{brief.pk}/")
        owner.get_by_role("link", name="View shortlist").first.click()
        expect(owner.locator("article")).to_have_count(10)
        assert "business@example.org" not in owner.content()
        card = owner.locator("article").filter(has_text="@desk2")
        card.get_by_role("button", name="No", exact=True).click()
        owner.reload()
        expect(card.get_by_text("business@example.org", exact=True)).to_be_visible()
        expect(card).to_contain_text("Rank 1")
        expect(card).to_contain_text("2026-03-")
        expect(card.locator('a[href*="lc="]').first).to_be_visible()
        clock[0] = datetime.fromisoformat("2026-07-14T10:00:00+05:30")
        card.get_by_text("Record outreach", exact=True).click()
        card.locator("[name=sent_on]").fill("2026-07-14")
        card.locator("[name=channel]").select_option("email")
        card.locator("[name=pricing_inquiry_sent]").check()
        card.get_by_role("button", name="Confirm send").click()
        expect(card).to_contain_text("2026-07-14")
        owner.reload()
        lead.goto(live_server.url + "/portal/report/")
        for _ in range(2):
            expect(lead.locator("[data-true-total]")).to_have_text("1")
            lead.reload()
        browser.close()
