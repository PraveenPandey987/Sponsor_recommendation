"""Pilot accounts. Only an administrator can grant access across campaigns."""

from django import forms
from django.contrib.auth import login
from django.contrib.auth.decorators import login_required
from django.contrib.auth.forms import UserCreationForm
from django.contrib.auth.models import User
from django.core.exceptions import PermissionDenied
from django.db import IntegrityError, transaction
from django.http import HttpResponseBadRequest
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.debug import sensitive_post_parameters
from django.views.decorators.http import require_http_methods, require_POST

from .models import PilotAccess


def unused_email(value):
    if User.objects.filter(email__iexact=value).exists():
        raise forms.ValidationError("This email is already registered. Try signing in.")


class SignupForm(UserCreationForm):
    email = forms.EmailField(max_length=254, validators=[unused_email])
    role = forms.ChoiceField(
        label="How will you use Shortlist?",
        choices=[("owner", "Campaign owner"), ("lead", "Pilot lead"), ("both", "Both roles")],
        initial="owner",
        widget=forms.RadioSelect,
    )

    class Meta(UserCreationForm.Meta):
        fields = ("username", "email")

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["username"].help_text = ""
        self.fields["password2"].help_text = ""
        self.fields["username"].widget.attrs["autocomplete"] = "username"
        self.fields["email"].widget.attrs["autocomplete"] = "email"

    @transaction.atomic
    def register(self):
        user = self.save()
        role = self.cleaned_data["role"]
        PilotAccess.objects.create(
            user=user,
            owner=role != "lead",
            requested_at=timezone.now() if role != "owner" else None,
        )
        return user


class RecoveryEmailForm(forms.Form):
    email = forms.EmailField(label="Recovery email", max_length=254)
    password = forms.CharField(label="Current password", widget=forms.PasswordInput)

    def __init__(self, user, *args, **kwargs):
        self.user = user
        super().__init__(*args, **kwargs)

    def clean_email(self):
        email = self.cleaned_data["email"]
        if email.casefold() != self.user.email.casefold():
            unused_email(email)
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
    form = SignupForm(request.POST if request.method == "POST" else None)
    if form.is_valid():
        try:
            user = form.register()
        except IntegrityError:
            form.add_error(None, "This account already exists. Try signing in.")
        else:
            login(request, user)
            return redirect("home" if form.cleaned_data["role"] == "owner" else "account")
    return render(request, "registration/signup.html", {"form": form})


@sensitive_post_parameters()
@never_cache
@login_required
@require_http_methods(["GET", "POST"])
def account(request):
    user = request.user
    form = RecoveryEmailForm(user, initial={"email": user.email})
    if request.method == "POST":
        action = request.POST.get("action")
        if action == "email":
            form = RecoveryEmailForm(user, request.POST)
            if form.is_valid():
                user.email = form.cleaned_data["email"]
                user.save(update_fields=["email"])
                return redirect("account")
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
        {"owner": PilotAccess.can_own(user), "pending": pending, "form": form},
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
