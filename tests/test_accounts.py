import re

import pytest
from django.contrib.auth.models import User
from django.test import Client
from playwright.sync_api import expect, sync_playwright

pytestmark = pytest.mark.django_db

PASSWORD = "Long-test-pass-67!"
ACCOUNT = "/accounts/profile/"
SIGNUP = "/accounts/signup/"
RESET = "/accounts/password_reset/"


def register(client, role="owner", **extra):
    fields = dict(
        username="alex",
        email="alex@example.com",
        password1=PASSWORD,
        password2=PASSWORD,
        role=role,
    )
    response = client.post(SIGNUP, fields | extra)
    assert response.status_code == 302
    return User.objects.get(username="alex")


def test_owner_signup_and_upgrade(client):
    user = register(client, is_staff=True, is_superuser=True)
    assert not user.is_staff and not user.is_superuser
    assert user.check_password(PASSWORD)
    assert client.get("/portal/new/").status_code == 200
    assert client.get("/portal/report/").status_code == 403
    client.post(ACCOUNT, {"action": "request_lead"})
    assert b"Pending approval" in client.get(ACCOUNT).content
    assert client.post(f"/accounts/requests/{user.pk}/", {"action": "approve"}).status_code == 403
    assert client.get("/portal/report/").status_code == 403


@pytest.mark.parametrize("role", ["lead", "both"])
def test_lead_requires_admin_and_owner_is_independent(client, role):
    user = register(client, role)
    assert not user.is_staff and not user.is_superuser
    assert client.get("/portal/reviews/").status_code == 404
    assert client.get("/portal/new/").status_code == (403 if role == "lead" else 200)
    if role == "lead":
        assert client.post("/api/briefs/", {}).status_code == 403
    admin = Client()
    route = f"/accounts/requests/{user.pk}/"
    admin.force_login(User.objects.create_user("other-lead", is_staff=True))
    assert admin.post(route, {"action": "approve"}).status_code == 403
    admin.force_login(User.objects.create_superuser("admin"))
    assert b"alex@example.com" in admin.get(ACCOUNT).content
    assert admin.get(route).status_code == 405
    assert admin.post(route, {"action": "approve"}).status_code == 302
    assert admin.post(route, {"action": "decline"}).status_code == 404
    user.refresh_from_db()
    assert user.is_staff and not user.is_superuser
    assert client.get("/portal/report/").status_code == 200
    if role == "lead":
        assert b"New brief" not in client.get("/portal/").content
        assert client.get("/portal/new/").status_code == 403
        client.post(ACCOUNT, {"action": "add_owner"})
    assert b"New brief" in client.get("/portal/").content
    assert client.get("/portal/new/").status_code == 200
    assert b"Publication queue" in client.get("/portal/").content


def test_decline_does_not_grant_access(client):
    user = register(client, "both")
    admin = Client()
    admin.force_login(User.objects.create_superuser("admin"))
    assert admin.post(f"/accounts/requests/{user.pk}/", {"action": "decline"}).status_code == 302
    assert b"Declined" in client.get(ACCOUNT).content
    assert client.get("/portal/reviews/").status_code == 404


def test_validation_and_recovery_for_existing_accounts(client):
    legacy = User.objects.create_user("legacy", password=PASSWORD, is_staff=True)
    client.force_login(legacy)
    data = {"action": "email", "email": "owner@example.com"}
    client.post(ACCOUNT, data | {"password": "wrong"})
    legacy.refresh_from_db()
    assert not legacy.email
    client.post(ACCOUNT, data | {"password": PASSWORD})
    legacy.refresh_from_db()
    assert legacy.email == "owner@example.com"
    client.logout()
    fields = dict(username="new", password1=PASSWORD, password2=PASSWORD, role="owner")
    for changes in [
        {"email": "Owner@example.com"},
        {"email": "new@example.com", "role": "admin"},
        {"email": "new@example.com", "password1": "a", "password2": "a"},
    ]:
        assert client.post(SIGNUP, fields | changes).context["form"].errors
    assert User.objects.count() == 1


def test_reset_email_one_use_and_unknown_account(client, mailoutbox):
    register(client)
    client.logout()
    unknown = client.post(RESET, {"email": "nobody@example.com"})
    assert not mailoutbox
    known = client.post(RESET, {"email": "alex@example.com"})
    assert known.status_code == 302 and unknown.url == known.url
    assert len(mailoutbox) == 1 and mailoutbox[0].to == ["alex@example.com"]
    link = re.search(r"http://testserver(/accounts/reset/\S+)", mailoutbox[0].body)[1]
    form = client.get(link, follow=True)
    assert form.context["validlink"]
    password = "New-test-password-57!"
    done = client.post(
        form.request["PATH_INFO"],
        {"new_password1": password, "new_password2": password},
        follow=True,
    )
    assert b"Password updated" in done.content
    assert not client.get(link, follow=True).context["validlink"]
    assert not client.login(username="alex", password=PASSWORD)
    assert client.login(username="alex", password=password)


def test_change_password_preserves_current_login(client):
    register(client)
    new_password = "Next-account-password-93!"
    result = client.post(
        "/accounts/password_change/",
        {"old_password": PASSWORD, "new_password1": new_password, "new_password2": new_password},
        follow=True,
    )
    assert b"Password updated" in result.content
    assert client.get(ACCOUNT).status_code == 200
    client.logout()
    assert client.login(username="alex", password=new_password)


def test_mobile_signup_and_back_links(live_server):
    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel="chrome")
        page = browser.new_page(viewport={"width": 360, "height": 740})
        page.set_default_timeout(4000)
        page.goto(live_server.url + "/accounts/login/")
        page.get_by_role("link", name="Forgot password?").click()
        expect(page.locator(".back-link svg")).to_be_visible()
        page.locator(".back-link").click()
        page.get_by_role("link", name="Sign up").click()
        page.get_by_label("Username").fill("mobile")
        page.get_by_label("Email").fill("mobile@example.com")
        page.locator("[name=password1]").fill(PASSWORD)
        page.locator("[name=password2]").fill(PASSWORD)
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        page.get_by_role("button", name="Create account").click()
        page.get_by_role("link", name="New brief").click()
        expect(page.locator(".back-link svg")).to_be_visible()
        page.locator(".back-link").click()
        page.get_by_role("link", name="Account", exact=True).click()
        expect(page.get_by_role("heading", name="Account", exact=True)).to_be_visible()
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        browser.close()
