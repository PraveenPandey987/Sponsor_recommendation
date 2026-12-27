"""Short-lived recovery email challenges bound to a browser session and account."""

import secrets
import time
from smtplib import SMTPException

from django.conf import settings
from django.core.cache import cache
from django.core.mail import send_mail
from django.utils.crypto import constant_time_compare, salted_hmac

SESSION_KEY = "email_verification"
MAX_ATTEMPTS = 5


class SendError(Exception):
    pass


def _digest(value):
    return salted_hmac("shortlist.email-verification", value, algorithm="sha256").hexdigest()


def send(request, details):
    if settings.LOCAL_MAIL:
        raise SendError("Email delivery is not configured. Ask the administrator to enable it.")
    email = details["email"]
    cooldown = "mail-cooldown:" + _digest(email.casefold())
    if not cache.add(cooldown, True, timeout=60):
        raise SendError("Wait a minute before requesting another code.")
    code = f"{secrets.randbelow(100_000_000):08d}"
    nonce = secrets.token_urlsafe(24)
    try:
        sent = send_mail(
            "Your Shortlist verification code",
            f"Your verification code is {code}. It expires in 10 minutes.\n\n"
            "Enter this code only in Shortlist. If you did not request it, ignore this email.",
            None,
            [email],
        )
    except (OSError, SMTPException):
        sent = 0
    if not sent:
        cache.delete(cooldown)
        raise SendError("We couldn't send your code. Check the address and try again.")
    request.session[SESSION_KEY] = {
        "details": details,
        "user": request.user.pk,
        "nonce": nonce,
        "digest": _digest(nonce + code),
        "expires": time.time() + settings.EMAIL_CODE_TIMEOUT,
    }


def current(request):
    state = request.session.get(SESSION_KEY)
    if state and state["user"] == request.user.pk:
        return state
    return None


def check(request, state, code):
    if time.time() >= state["expires"]:
        return "That code expired. Request a new one."
    key = "email-attempts:" + state["nonce"]
    cache.add(key, 0, timeout=settings.EMAIL_CODE_TIMEOUT)
    if cache.incr(key) > MAX_ATTEMPTS:
        return "Too many attempts. Request a new code."
    if not constant_time_compare(state["digest"], _digest(state["nonce"] + code)):
        return "That code doesn't match. Check the latest email."
    return None
