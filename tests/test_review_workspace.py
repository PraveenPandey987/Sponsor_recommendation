"""Review pages should explain blockers before exposing raw evidence."""

import pytest

from contracts.e4.scenario import Pilot
from sponsor_recommendation.pilot.qualification import assess

pytestmark = pytest.mark.django_db


@pytest.fixture
def pending(client, django_user_model, tmp_path):
    pilot = Pilot(client, django_user_model, tmp_path)
    c, inventory = pilot.candidate("A", 2)
    video = inventory["uploads"][0]
    video.update(
        title="How to avoid wrist pain #coding", comment_status="partial", available_top_level=5
    )
    for i, comment in enumerate(video["comments"]):
        comment.pop("buying_intent")
        comment["text"] = f"Is this rest available in size {i}?"
    a = c.assessment
    a.result = assess(pilot.brief, inventory, a.cutoff)
    a.result.update(
        source_refs=[],
        proposal={
            "name": "Desk creator",
            "handle": "@desk",
            "inventory": inventory,
            "holds": [{"video_id": "A-0", "task": "intent", "reason": "unsupported_citation"}],
        },
    )
    a.save()
    return c, f"/portal/reviews/{a.pk}/"


def test_review_leads_with_action_and_readable_evidence(client, pending):
    _, url = pending
    queue = client.get("/portal/reviews/").content.decode()
    assert "Check comments" in queue and "Desk creator" in queue and "DeskCo" in queue
    page = client.get(url).content.decode()
    assert page.index("1 of 8 comment samples") < page.index("How to avoid wrist pain")
    assert "match" in page and "unsupported_citation" not in page
    assert "1,200" in page and "Review comments" in page
    assert "Complete review" not in page


def test_review_all_comments_before_resolving_a_sample(client, pending):
    candidate, url = pending
    form = {
        "action": "correct",
        "change": "sample",
        "video_id": "A-0",
        "reason": "Reviewed all five",
    }
    assert client.post(url, form).status_code == 422
    form.update({f"label-{i}": "yes" for i in range(5)})
    assert client.post(url, form).status_code == 302
    candidate.refresh_from_db()
    assert candidate.assessment.result["bucket"] == 2
    assert candidate.assessment.result["intent"]["distinct"] == 5
    assert client.post(url, form).status_code == 409


def test_missing_comments_cannot_be_marked_complete(client, pending):
    c, url = pending
    a = c.assessment
    a.result["proposal"]["inventory"]["uploads"][0]["available_top_level"] = 9
    a.save()
    form = {"action": "correct", "change": "sample", "video_id": "A-0", "reason": "Incomplete"}
    form.update({f"label-{i}": "yes" for i in range(5)})
    assert client.post(url, form).status_code == 422
    assert b"Save comment review" not in client.get(url).content


def test_pending_review_browser(live_server, client, pending, settings):
    from playwright.sync_api import expect, sync_playwright

    _, url = pending
    cookie = settings.SESSION_COOKIE_NAME
    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel="chrome")
        page = browser.new_page()
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.context.add_cookies(
            [{"name": cookie, "value": client.cookies[cookie].value, "url": live_server.url}]
        )
        for route in ("/portal/reviews/", url):
            page.goto(live_server.url + route)
            for width in (1440, 1024, 768, 320):
                page.set_viewport_size({"width": width, "height": 850})
                assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
            if route != url:
                field = page.get_by_placeholder("Search creators or campaigns")
                field.fill("Nobody")
                expect(page.locator("[data-review]:visible")).to_have_count(0)
                field.fill("Desk")
                expect(page.locator("[data-review]:visible")).to_have_count(1)
        page.get_by_role("button", name="Review comments", exact=True).press("Enter")
        expect(
            page.get_by_role("link", name="Is this rest available in size 0?", exact=True)
        ).to_be_visible()
        page.get_by_role("radio", name="Yes").first.check()
        expect(page.locator(".sample-progress")).to_contain_text("1 of 5 answered")
        assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
        page.get_by_role("button", name="All videos", exact=False).click()
        page.get_by_placeholder("Search video titles").fill("wrist")
        expect(page.locator("[data-video]:visible")).to_have_count(1)
        for radio in page.get_by_role("radio", name="Yes").all():
            radio.check()
        page.locator(".sample input[name=reason]").fill("All original comments reviewed")
        page.get_by_role("button", name="Save comment review").click()
        expect(page.get_by_text("Review decision", exact=True)).to_be_visible()
        page.get_by_role("button", name="Buying intent 5").click()
        expect(page.locator(".buyer-row:visible")).to_have_count(5)
        assert not errors
        browser.close()
