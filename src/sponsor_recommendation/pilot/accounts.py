"""Pilot accounts. Only an administrator can grant access across campaigns."""

from uuid import uuid4

from django import forms
from django.conf import settings
from django.contrib.auth import login
from django.contrib.auth.decorators import login_required
from django.contrib.auth.forms import AuthenticationForm, SetPasswordForm
from django.contrib.auth.models import User
from django.core.exceptions import PermissionDenied
from django.db import IntegrityError, transaction
from django.db.models import Q
from django.http import HttpResponseBadRequest
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.debug import sensitive_post_parameters
from django.views.decorators.http import require_http_methods, require_POST

from . import verification
from .models import PilotAccess


class SignInForm(AuthenticationForm):
    """Translate a verified email at the portal boundary. Keep Django's session backend."""

    error_messages = {
        **AuthenticationForm.error_messages,
        "invalid_login": "Check your email address and password and try again.",
    }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # A text field accepts old account names during migration and long email addresses.
        self.fields["username"] = forms.CharField(
            label="Email address",
            max_length=254,
            widget=forms.TextInput(
                attrs={
                    "autocomplete": "username",
                    "inputmode": "email",
                    "autofocus": True,
                    "autocapitalize": "none",
                    "spellcheck": "false",
                }
            ),
        )

    def clean(self):
        identifier = self.cleaned_data.get("username")
        if not identifier or not self.cleaned_data.get("password"):
            return self.cleaned_data
        matches = User.objects.filter(
            Q(email__iexact=identifier, pilotaccess__verified_email__iexact=identifier)
            | Q(username=identifier, pilotaccess__verified_email__isnull=True)
        )
        try:
            self.cleaned_data["username"] = matches.values_list("username", flat=True).get()
        except (User.DoesNotExist, User.MultipleObjectsReturned):
            # Match the password hashing work performed by Django on failed sign-in.
            User().set_password(self.cleaned_data["password"])
            raise self.get_invalid_login_error() from None
        return super().clean()


def unused_email(value, *, exclude_user=None):
    accounts = User.objects.exclude(pk=exclude_user)
    if accounts.filter(
        Q(email__iexact=value) | Q(username__iexact=value, pilotaccess__verified_email__isnull=True)
    ).exists():
        raise forms.ValidationError("This email is already in use. Try signing in.")


class NameForm(forms.Form):
    full_name = forms.CharField(
        max_length=150, widget=forms.TextInput(attrs={"autocomplete": "name"})
    )


class SignupForm(NameForm):
    email = forms.EmailField(
        label="Email address",
        max_length=254,
        validators=[unused_email],
        widget=forms.EmailInput(attrs={"autocomplete": "email"}),
    )
    role = forms.ChoiceField(
        label="How will you use Shortlist?",
        choices=[("owner", "Campaign owner"), ("lead", "Pilot lead"), ("both", "Both roles")],
        initial="owner",
        widget=forms.RadioSelect,
    )


class RecoveryEmailForm(forms.Form):
    email = forms.EmailField(label="Sign-in and recovery email", max_length=254)
    password = forms.CharField(label="Current password", widget=forms.PasswordInput)

    def __init__(self, user, *args, **kwargs):
        self.user = user
        super().__init__(*args, **kwargs)

    def clean_email(self):
        email = self.cleaned_data["email"]
        unused_email(email, exclude_user=self.user.pk)
        return email

    def clean_password(self):
        if not self.user.check_password(self.cleaned_data["password"]):
            raise forms.ValidationError("Enter your current password.")
        return self.cleaned_data["password"]


@sensitive_post_parameters()
@never_cache
@require_http_methods(["GET", "POST"])
def signup(request):
    if request.user.is_authenticated:
        return redirect("account")
    pending = verification.current(request)
    form = SignupForm(
        request.POST if request.method == "POST" else None,
        initial=pending["details"] if pending else None,
    )
    if form.is_valid():
        try:
            verification.send(request, form.cleaned_data)
        except verification.SendError as exc:
            form.add_error(None, str(exc))
        else:
            return redirect("verify-email")
    return render(
        request,
        "registration/signup.html",
        {"form": form, "local_mail": settings.LOCAL_MAIL, "has_code": bool(pending)},
    )


@transaction.atomic
def _complete_verification(request, details, password_form):
    email = details["email"]
    if password_form is not None:
        signup = SignupForm(details)
        if not signup.is_valid():
            raise forms.ValidationError("These details are unavailable. Please start again.")
        user = password_form.save()
        PilotAccess.objects.create(
            user=user,
            verified_email=email,
            owner=details["role"] != "lead",
            requested_at=timezone.now() if details["role"] != "owner" else None,
        )
        return user
    user = User.objects.select_for_update().get(pk=request.user.pk)
    if user.email != details["original"]:
        raise forms.ValidationError("Your email changed. Please start again.")
    unused_email(email, exclude_user=user.pk)
    PilotAccess.objects.update_or_create(user=user, defaults={"verified_email": email})
    user.email = email
    user.save(update_fields=["email"])
    return user


@sensitive_post_parameters()
@never_cache
@require_http_methods(["GET", "POST"])
def verify_email(request):
    state = verification.current(request)
    if not state:
        return redirect("account" if request.user.is_authenticated else "signup")
    details = state["details"]
    post = request.method == "POST"
    resend = post and request.POST.get("action") == "resend"
    password_form = None
    if not request.user.is_authenticated:
        if "full_name" not in details:
            # A code sent by the previous signup form predates the required name field.
            del request.session[verification.SESSION_KEY]
            return redirect("signup")
        user = User(username=uuid4().hex, first_name=details["full_name"], email=details["email"])
        password_form = SetPasswordForm(user, request.POST if post and not resend else None)
    error = ""
    if resend:
        try:
            verification.send(request, details)
        except verification.SendError as exc:
            error = str(exc)
        else:
            return redirect("verify-email")
    elif post and (password_form is None or password_form.is_valid()):
        error = verification.check(request, state, request.POST.get("code", ""))
        if not error:
            try:
                user = _complete_verification(request, details, password_form)
            except forms.ValidationError as exc:
                error = exc.messages[0]
            except IntegrityError:
                error = "This email is already in use. Please start again."
            else:
                del request.session[verification.SESSION_KEY]
                if password_form is not None:
                    login(request, user)
                return redirect("home" if details.get("role") == "owner" else "account")
    return render(
        request,
        "registration/verify_email.html",
        {
            "email": details["email"],
            "form": password_form,
            "error": error,
        },
    )


@sensitive_post_parameters()
@never_cache
@login_required
@require_http_methods(["GET", "POST"])
def account(request):
    user = request.user
    name_form = NameForm(initial={"full_name": user.get_full_name()})
    form = RecoveryEmailForm(user, initial={"email": user.email})
    if request.method == "POST":
        action = request.POST.get("action")
        if action == "name":
            name_form = NameForm(request.POST)
            if name_form.is_valid():
                # Keep the supplied name intact, including single and multi-part names.
                user.first_name = name_form.cleaned_data["full_name"]
                user.last_name = ""
                user.save(update_fields=["first_name", "last_name"])
                return redirect("account")
        elif action == "email":
            form = RecoveryEmailForm(user, request.POST)
            if form.is_valid():
                try:
                    verification.send(
                        request, {"email": form.cleaned_data["email"], "original": user.email}
                    )
                except verification.SendError as exc:
                    form.add_error(None, str(exc))
                else:
                    return redirect("verify-email")
        elif action in {"request_lead", "add_owner"}:
            access, _ = PilotAccess.objects.get_or_create(user=user)
            if action == "add_owner":
                access.owner = True
                access.save(update_fields=["owner"])
            elif not user.is_staff and user.email:
                PilotAccess.objects.filter(pk=access.pk, requested_at=None).update(
                    requested_at=timezone.now()
                )
            return redirect("account")
        else:
            return HttpResponseBadRequest()
    pending = ()
    if user.is_superuser:
        pending = (
            PilotAccess.objects.filter(
                requested_at__isnull=False,
                decided_at=None,
                user__is_active=True,
                user__is_staff=False,
            )
            .select_related("user")
            .order_by("requested_at")
        )
    return render(
        request,
        "registration/account.html",
        {
            "owner": PilotAccess.can_own(user),
            "name_form": name_form,
            "pending": pending,
            "form": form,
            "local_mail": settings.LOCAL_MAIL,
            "has_code": bool(verification.current(request)),
        },
    )


@never_cache
@login_required
@require_POST
@transaction.atomic
def decide(request, pk):
    if not request.user.is_superuser or request.user.pk == pk:
        raise PermissionDenied
    action = request.POST.get("action")
    if action not in {"approve", "decline"}:
        return HttpResponseBadRequest()
    access = get_object_or_404(
        PilotAccess.objects.select_for_update(),
        user_id=pk,
        requested_at__isnull=False,
        decided_at=None,
        user__is_active=True,
        user__is_staff=False,
    )
    access.approved = action == "approve"
    access.decided_by = request.user
    access.decided_at = timezone.now()
    access.save(update_fields=["approved", "decided_at", "decided_by"])
    if access.approved:
        User.objects.filter(pk=pk).update(is_staff=True)
    return redirect("account")
