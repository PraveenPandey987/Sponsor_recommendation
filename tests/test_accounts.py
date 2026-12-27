import re

import pytest
from django.contrib.auth.models import User
from django.core import mail
from django.core.cache import cache
from django.test import Client
from playwright.sync_api import expect, sync_playwright

from sponsor_recommendation.pilot.models import Brief

pytestmark = pytest.mark.django_db

PASSWORD = "Long-test-pass-67!"
ACCOUNT = "/accounts/profile/"
SIGNUP = "/accounts/signup/"
RESET = "/accounts/password_reset/"
VERIFY = "/accounts/verify-email/"


@pytest.fixture(autouse=True)
def test_inbox(settings):
    settings.LOCAL_MAIL = False
    cache.clear()


def code():
    return re.search(r"\b[0-9]{8}\b", mail.outbox[-1].body)[0]


def complete(client, value):
    return client.post(
        VERIFY, {"code": value, "new_password1": PASSWORD, "new_password2": PASSWORD}
    )


def register(client, role="owner", **extra):
    fields = dict(
        full_name="Alex Sharma",
        email="alex@example.com",
        role=role,
    )
    response = client.post(SIGNUP, fields | extra)
    assert response.status_code == 302 and response.url == VERIFY
    assert not User.objects.filter(email=fields["email"]).exists()
    assert mail.outbox[-1].to == ["alex@example.com"]
    assert complete(client, code()).status_code == 302
    mail.outbox.clear()
    return User.objects.get(email=fields["email"])


def sign_in(client, identifier, password=PASSWORD):
    return client.post("/accounts/login/", {"username": identifier, "password": password})


def test_email_sign_in_and_display_name(client):
    user = register(client, username="not-a-login")
    assert user.username not in {"not-a-login", user.email}
    assert user.get_full_name() == "Alex Sharma"
    profile = client.get(ACCOUNT).content
    assert b"Alex Sharma" in profile and user.username.encode() not in profile
    client.logout()
    assert sign_in(client, user.username).status_code == 200
    assert sign_in(client, user.email, "incorrect").status_code == 200
    assert sign_in(client, " ALEX@EXAMPLE.COM ").url == "/portal/"
    assert int(client.session["_auth_user_id"]) == user.pk
    client.logout()
    user.is_active = False
    user.save()
    assert sign_in(client, user.email).status_code == 200


def test_legacy_account_migrates_in_place(client):
    old = User.objects.create_user("lead1", "lead@example.com", PASSWORD, is_staff=True)
    brief = Brief.objects.create(owner=old, brand="Sample", details={})
    brief.reviewers.add(old)
    assert sign_in(client, old.email).status_code == 200
    assert sign_in(client, old.username).url == "/portal/"
    assert b"Verify your email" in client.get("/portal/").content
    client.post(ACCOUNT, {"action": "name", "full_name": "Asha Rao"})
    client.post(ACCOUNT, {"action": "email", "email": old.email, "password": PASSWORD})
    assert client.post(VERIFY, {"code": code()}).url == ACCOUNT
    client.logout()
    assert sign_in(client, old.username).status_code == 200
    assert sign_in(client, old.email).url == "/portal/"
    assert int(client.session["_auth_user_id"]) == old.pk
    old.refresh_from_db()
    assert old.username == "lead1" and old.get_full_name() == "Asha Rao"
    assert old.is_staff and brief.reviewers.get() == old and brief.owner_id == old.pk
    assert b"Verify your email" not in client.get("/portal/").content


def test_signup_requires_name_and_respects_legacy_identifiers(client):
    User.objects.create_user("taken@example.com", password=PASSWORD)
    data = {"full_name": " ", "email": "new@example.com", "role": "owner"}
    assert "full_name" in client.post(SIGNUP, data).context["form"].errors
    data.update(full_name="Alex", email="TAKEN@example.com")
    assert "email" in client.post(SIGNUP, data).context["form"].errors
    assert not mail.outbox


def test_inbox_required_for_registration(client, settings):
    data = dict(full_name="Alex Sharma", email="alex@example.com", role="both")
    settings.LOCAL_MAIL = True
    assert client.post(SIGNUP, data).context["form"].errors
    assert not mail.outbox and not User.objects.exists()
    settings.LOCAL_MAIL = False
    assert client.post(SIGNUP, data).url == VERIFY
    correct = code()
    assert complete(Client(), correct).status_code == 302
    assert complete(client, "00000000" if correct != "00000000" else "11111111").status_code == 200
    assert not User.objects.exists()
    assert client.get("/portal/").status_code == 302
    assert (
        client.post(
            VERIFY, {"code": correct, "new_password1": "a", "new_password2": "a"}
        ).status_code
        == 200
    )
    assert not User.objects.exists()
    assert complete(client, correct).url == ACCOUNT
    user = User.objects.get()
    assert user.pilotaccess.verified_email == user.email == data["email"]
    assert user.pilotaccess.requested_at and not user.is_staff
    assert client.get(VERIFY).status_code == 302


def test_failed_email_delivery_leaves_no_account_or_valid_code(client, monkeypatch):
    def unavailable(*args):
        raise OSError("Delivery failed")

    monkeypatch.setattr("sponsor_recommendation.pilot.verification.send_mail", unavailable)
    response = client.post(SIGNUP, dict(full_name="Alex", email="alex@example.com", role="lead"))
    assert response.context["form"].non_field_errors()
    assert client.get(VERIFY).url == SIGNUP
    assert not User.objects.exists()


def test_resend_expiry_and_attempt_limit(client, settings, monkeypatch):
    values = iter([12345678, 98765432, 12344321])
    monkeypatch.setattr(
        "sponsor_recommendation.pilot.verification.secrets.randbelow", lambda n: next(values)
    )
    data = dict(full_name="Alex", email="alex@example.com", role="owner")
    assert client.post(SIGNUP, data).url == VERIFY
    old = code()
    assert client.get(SIGNUP).context["has_code"]
    client.post(VERIFY, {"action": "resend"})
    assert len(mail.outbox) == 1
    cache.clear()
    client.post(VERIFY, {"action": "resend"})
    assert len(mail.outbox) == 2
    complete(client, old)
    assert not User.objects.exists()
    for _ in range(5):
        complete(client, "12345678" if code() != "12345678" else "11111111")
    complete(client, code())
    assert not User.objects.exists()
    cache.clear()
    settings.EMAIL_CODE_TIMEOUT = -1
    client.post(SIGNUP, data)
    complete(client, code())
    assert not User.objects.exists()


def test_sign_in_prompt_and_change_preserves_verified_address(client):
    user = User.objects.create_user("legacy", password=PASSWORD)
    response = client.post(
        "/accounts/login/", {"username": "legacy", "password": PASSWORD}, follow=True
    )
    assert b"Add a recovery email" in response.content
    for email in ["first@example.com", "next@example.com"]:
        old_email = user.email
        assert (
            client.post(ACCOUNT, {"action": "email", "email": email, "password": PASSWORD}).url
            == VERIFY
        )
        user.refresh_from_db()
        assert user.email == old_email
        assert client.post(VERIFY, {"code": code()}).url == ACCOUNT
        user.refresh_from_db()
        assert user.email == email
        assert client.post(VERIFY, {"code": code()}).url == ACCOUNT
        assert b"Add a recovery email" not in client.get("/portal/").content
    assert b"Verified" in client.get(ACCOUNT).content
    client.logout()
    assert sign_in(client, "legacy").status_code == 200
    assert sign_in(client, "first@example.com").status_code == 200
    assert sign_in(client, "next@example.com").url == "/portal/"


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
    assert client.post(VERIFY, {"code": code()}).url == ACCOUNT
    legacy.refresh_from_db()
    assert legacy.email == "owner@example.com"
    client.logout()
    fields = dict(full_name="New Owner", role="owner")
    for changes in [
        {"email": "Owner@example.com"},
        {"email": "new@example.com", "role": "admin"},
        {"email": ""},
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
    assert sign_in(client, "alex@example.com", PASSWORD).status_code == 200
    assert sign_in(client, "alex@example.com", password).url == "/portal/"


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
    assert sign_in(client, "alex@example.com", new_password).url == "/portal/"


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
        page.get_by_label("Full name").fill("Mobile Owner")
        page.get_by_label("Email").fill("mobile@example.com")
        page.get_by_role("button", name="Send verification code").click()
        expect(page.get_by_role("heading", name="Verify your email")).to_be_visible()
        page.locator("[name=code]").fill(code())
        page.locator("[name=new_password1]").fill(PASSWORD)
        page.locator("[name=new_password2]").fill(PASSWORD)
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        page.get_by_role("button", name="Create account").click()
        page.get_by_role("link", name="New brief").click()
        expect(page.locator(".back-link svg")).to_be_visible()
        page.locator(".back-link").click()
        page.get_by_role("link", name="Account", exact=True).click()
        expect(page.get_by_role("heading", name="Account", exact=True)).to_be_visible()
        page.get_by_role("button", name="Sign out").click()
        page.get_by_label("Email address").fill("mobile@example.com")
        page.get_by_label("Password").fill(PASSWORD)
        page.get_by_role("button", name="Sign in").click()
        expect(page.get_by_role("link", name="New brief")).to_be_visible()
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        browser.close()
