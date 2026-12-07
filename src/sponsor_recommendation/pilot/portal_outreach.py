"""Browser forms for the same send confirmations used by the E5 API."""

from collections import defaultdict
from uuid import uuid4

from django.contrib.auth.decorators import login_required
from django.shortcuts import redirect, render
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods

from .models import Outreach
from .outreach import ConfirmationConflict, in_window, owner_slot, record_send

CHANNELS = {"email": "Email", "dm": "Business DM", "management_form": "Management form"}


def attach_outreach(delivery, slots):
    history = defaultdict(list)
    for send in Outreach.objects.filter(slot__delivery=delivery).order_by("-sent_on", "-pk"):
        history[send.slot_id].append(
            {
                "sent_on": send.sent_on,
                "channel": CHANNELS.get(send.channel, send.channel),
                "in_window": in_window(delivery.delivered_at, send.sent_on),
            }
        )
    for slot in slots:
        slot.update(history=history[slot["id"]], request_key=uuid4(), channels=CHANNELS)


@never_cache
@login_required
@require_http_methods(["GET", "POST"])
def confirm(request, pk):
    slot = owner_slot(request.user, pk)
    error = ""
    status = 200
    if request.method == "POST":
        packet = request.POST.dict()
        packet["pricing_inquiry_sent"] = packet.get("pricing_inquiry_sent") == "on"
        try:
            if packet.get("channel") not in CHANNELS:
                raise ValueError("Choose a contact channel.")
            record_send(slot, request.user, packet, packet.get("request_key", "").strip())
        except ValueError as exc:
            error = str(exc)
            status = 409 if isinstance(exc, ConfirmationConflict) else 422
        else:
            return redirect("delivery-cards", pk=slot.delivery_id)
    return render(
        request,
        "pilot/outreach.html",
        {
            "slot": {"id": pk, "request_key": uuid4(), "channels": CHANNELS},
            "delivery_id": slot.delivery_id,
            "name": slot.evidence["name"],
            "error": error,
        },
        status=status,
    )
