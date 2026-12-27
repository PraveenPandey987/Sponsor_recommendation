"""Owner campaign forms backed by the E1 brief and approval rules."""

from urllib.parse import urlsplit

from django import forms
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.db import IntegrityError, transaction
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods

from .intake import BriefFields, approval_errors
from .models import Brief, PilotAccess


def prior_identity(value):
    parts = urlsplit(value if "://" in value else "https://" + value)
    if parts.hostname in {"youtube.com", "www.youtube.com", "m.youtube.com"}:
        path = parts.path.strip("/").split("/")
        if len(path) >= 2 and path[0] == "channel":
            return path[1]
        if path[0].startswith("@"):
            return path[0]
    return value


class CampaignForm(BriefFields):
    product = forms.CharField(
        label="What are you promoting?",
        widget=forms.TextInput(attrs={"placeholder": "e.g. Wrist rest for programmers"}),
    )
    cohort = forms.ChoiceField(
        choices=[
            ("established", "Established category"),
            ("zero_to_one", "New or underserved category"),
        ]
    )
    category = forms.CharField(required=False)
    price_tier = forms.CharField(required=False, label="Price or price tier")
    buyer = forms.CharField(required=False, label="Who buys it?")
    problem = forms.CharField(required=False, label="Problem they want to solve")
    activity = forms.CharField(required=False, label="When do they use it?")
    region = forms.CharField(required=False, initial="India")
    languages = forms.CharField(
        required=False,
        label="Buyer languages",
        help_text="Language codes, primary first. For example, hi, en.",
    )
    search_phrases = forms.CharField(
        required=False,
        widget=forms.Textarea(attrs={"rows": 2}),
        label="Additional language searches",
        help_text="One line per extra language, for example en | wrist pain | coding.",
    )
    placement_format = forms.ChoiceField(
        choices=[(f, f) for f in ("Either", "Long-form", "Shorts")]
    )
    boundary = forms.CharField(required=False, label="What counts as a competing product?")
    in_scope = forms.CharField(required=False, label="Competing example")
    out_of_scope = forms.CharField(required=False, label="Excluded example")
    rivals = forms.CharField(
        required=False,
        label="Rival brands",
        help_text="Separate names with commas. Leave blank if unknown.",
    )
    prior_shortlist = forms.CharField(
        required=False,
        label="Creators you already know",
        help_text="Channel IDs, YouTube URLs or @handles, separated by commas.",
    )
    revision = forms.IntegerField(required=False, widget=forms.HiddenInput)
    field_order = ["product", "brand", "niche", "cohort"]

    def clean_search_phrases(self):
        phrases = {}
        for line in self.cleaned_data["search_phrases"].splitlines():
            parts = [s.strip() for s in line.split("|")]
            if len(parts) != 3 or not all(parts):
                raise forms.ValidationError("Use language | problem | activity.")
            phrases[parts[0]] = {"problem": parts[1], "activity": parts[2]}
        return phrases

    def clean(self):
        data = super().clean()
        for key in ("languages", "rivals", "prior_shortlist"):
            values = [s.strip() for s in data.get(key, "").split(",") if s.strip()]
            if key == "prior_shortlist":
                try:
                    values = [prior_identity(s) for s in values]
                except ValueError:
                    self.add_error(key, "Check the channel addresses.")
            data[key] = list(dict.fromkeys(values))
        return data


def initial_values(brief):
    data = brief.payload()
    for k in ("languages", "rivals", "prior_shortlist"):
        data[k] = ", ".join(data.get(k, []))
    data["search_phrases"] = "\n".join(
        f"{lang} | {v['problem']} | {v['activity']}"
        for lang, v in data.get("search_phrases", {}).items()
    )
    return dict(data, revision=brief.revision)


@never_cache
@login_required
def home(request):
    owner = PilotAccess.can_own(request.user)
    if not owner and not request.user.is_staff:
        return redirect("account")
    return render(
        request,
        "pilot/home.html",
        {
            "owner": owner,
            "briefs": request.user.brief_set.order_by("-pk"),
            "lead_briefs": Brief.objects.filter(approved=True)
            .select_related("delivery")
            .order_by("-pk")
            if request.user.is_staff
            else (),
            "reviewer": request.user.assigned_briefs.exists(),
        },
    )


@never_cache
@login_required
@require_http_methods(["GET", "POST"])
@transaction.atomic
def edit(request, pk=None):
    if not PilotAccess.can_own(request.user):
        raise PermissionDenied
    brief = None
    if pk:
        brief = get_object_or_404(Brief.objects.select_for_update(), pk=pk, owner=request.user)
    form = CampaignForm(
        request.POST if request.method == "POST" else None,
        initial=initial_values(brief) if brief else {},
    )
    status = 200
    if request.method == "POST":
        status = 422
        approve = request.POST.get("action") == "approve"
        if form.is_valid():
            data = form.cleaned_data.copy()
            revision = data.pop("revision")
            if brief and (brief.approved or revision != brief.revision):
                form.add_error(
                    None, "This brief changed. Reload the latest version before confirming."
                )
                status = 409
            elif approve and (errors := approval_errors(data)):
                for key, error in errors.items():
                    form.add_error(key, error)
            else:
                record = brief or Brief(owner=request.user, details={})
                for key in BriefFields.base_fields:
                    setattr(record, key, data.pop(key))
                record.details = {**record.details, **data, "_owner_portal": True}
                record.approved = approve
                if brief:
                    record.revision += 1
                try:
                    with transaction.atomic():
                        record.save()
                except IntegrityError:
                    form.add_error(
                        "brand", "This brand is already enrolled. Open its existing brief."
                    )
                    status = 409
                else:
                    if approve:
                        return redirect(f"/portal/briefs/{record.pk}/")
                    return redirect("edit-brief", pk=record.pk)
    if brief and brief.approved and request.method == "GET":
        return redirect("home")
    return render(request, "pilot/edit.html", {"form": form, "brief": brief}, status=status)
