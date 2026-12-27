"""Check the shared type scale as rendered in Chrome."""

import pytest
from playwright.sync_api import sync_playwright


def typography(page):
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth"), page.url
    return page.evaluate(
        """() => ['body', 'main h1', 'nav .wordmark'].map(selector => {
            const style = getComputedStyle(document.querySelector(selector));
            return [style.fontFamily, style.fontSize, style.fontWeight,
                    style.letterSpacing, style.lineHeight];
        })"""
    )


@pytest.mark.parametrize(("width", "title_size"), [(375, "29px"), (1280, "38px")])
def test_portal_matches_review_typography(live_server, django_user_model, width, title_size):
    django_user_model.objects.create_user("reviewer", password="example", is_staff=True)
    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel="chrome")
        page = browser.new_page(viewport={"width": width, "height": 800})
        page.goto(f"{live_server.url}/accounts/login/")
        sign_in = typography(page)
        button = page.get_by_role("button", name="Sign in")
        button_size = button.evaluate("el => getComputedStyle(el).fontSize")
        page.get_by_label("Email address").fill("reviewer")
        page.get_by_label("Password").fill("example")
        button.click()
        page.wait_for_url(f"{live_server.url}/portal/")
        campaigns = typography(page)

        page.goto(f"{live_server.url}/portal/reviews/")
        review = typography(page)
        assert review[0][1] == "15px"
        assert review[1][1] == title_size
        assert sign_in == review
        assert button_size == "14px"
        assert campaigns == review
        for path in ("new", "report"):
            page.goto(f"{live_server.url}/portal/{path}/")
            assert typography(page) == review, path
        browser.close()
