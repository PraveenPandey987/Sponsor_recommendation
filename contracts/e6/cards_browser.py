"""I25 browser checks. Run explicitly with pytest contracts/e6/cards_browser.py."""

import pytest
from playwright.sync_api import expect, sync_playwright

from contracts.e4.scenario import Pilot
from sponsor_recommendation.pilot.models import Outreach


def tab_to(page, target):
    for _ in range(25):
        page.keyboard.press("Tab")
        if target.evaluate("el => el === document.activeElement"):
            return
    pytest.fail("Could not reach the control with Tab")


def assert_width(page):
    assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")


@pytest.mark.parametrize("width", [375, 1280])
def test_keyboard_reveal_and_verified_routes(
    width, live_server, client, django_user_model, tmp_path, settings
):
    pilot = Pilot(client, django_user_model, tmp_path)
    routes = {
        "C0": ("management_form", "https://example.org/inquiry"),
        "C2": ("business_email", "owner@example.org"),
        "C1": ("business_dm", "https://example.org/messages"),
    }
    for index in range(10):
        candidate, _ = pilot.candidate(f"C{index}", 1 if index < 2 else 2)
        packet = pilot.decision(candidate)
        if candidate.channel_id in routes:
            kind, value = routes[candidate.channel_id]
            packet["contact"].update(type=kind, value=value)
            packet["checked_links"].append(value)
        assert pilot.review(candidate, packet).json()["status"] == "complete"
    assert pilot.deliver().status_code == 201
    client.force_login(pilot.owner)
    cookie = settings.SESSION_COOKIE_NAME
    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel="chrome")
        page = browser.new_page(viewport={"width": width, "height": 850})
        page.set_default_timeout(3000)
        page.context.add_cookies(
            [{"name": cookie, "value": client.cookies[cookie].value, "url": live_server.url}]
        )
        page.goto(f"{live_server.url}/portal/briefs/{pilot.brief.pk}/")
        tab_to(page, page.get_by_role("link", name="View shortlist"))
        page.keyboard.press("Enter")
        cards = page.locator("article")
        expect(cards).to_have_count(10)
        assert cards.locator("h2").all_text_contents()[:4] == [
            "Desk C0",
            "Desk C2",
            "Desk C1",
            "Desk C3",
        ]
        assert "Laptop X" not in page.content() and "owner@example.org" not in page.content()
        assert_width(page)
        card = cards.nth(1)
        tab_to(page, card.get_by_role("button", name="Yes", exact=True))
        page.keyboard.press("Tab")
        expect(card.get_by_role("button", name="No", exact=True)).to_be_focused()
        page.keyboard.press("Enter")
        expect(card).to_contain_text("Sponsor-friendly")
        page.reload()
        expect(card).to_contain_text("Laptop X")
        expect(card).to_contain_text("Rank 1")
        expect(card).to_contain_text("2026-03-01")
        expect(card).to_contain_text("Hindi")
        expect(card.locator('a[href*="lc="]')).to_have_count(5)
        assert "score" not in page.locator("main").inner_text().lower()
        assert_width(page)
        expect(cards.locator("fieldset")).to_have_count(9)
        page.route("https://www.youtube.com/**", lambda route: route.fulfill(body="Recorded video"))
        link = card.get_by_role("link", name="Watch fit example")
        tab_to(page, link)
        page.keyboard.press("Enter")
        page.wait_for_url("https://www.youtube.com/watch?v=C2-0")
        page.go_back()
        for index in (0, 2):
            cards.nth(index).get_by_role("button", name="Unsure").click()
            expect(cards.nth(index)).to_contain_text("Proven Sponsored Creators")
        expect(cards.nth(0).locator('a[href*="t=90"]')).to_have_attribute(
            "href", "https://www.youtube.com/watch?v=C0-0&t=90"
        )
        # Capture the browser's actual link target without launching a mail app or leaving the test.
        page.evaluate("""document.addEventListener('click', e => {
          e.preventDefault()
          window.routeTarget = e.target.closest('a').href
        })""")
        for index, (kind, value) in enumerate(routes.values()):
            action = cards.nth(index).get_by_role("link", name="Ask for a quote")
            action.click()
            expected = "mailto:" + value if kind == "business_email" else value
            assert page.evaluate("window.routeTarget") == expected
        assert_width(page)
        browser.close()
    assert not Outreach.objects.exists()
