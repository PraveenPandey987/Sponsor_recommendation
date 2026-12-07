"""Owner-attested pricing inquiries, counted against original shortlist slots."""

from datetime import date, timedelta
from zoneinfo import ZoneInfo

from django.http import JsonResponse
from django.shortcuts import get_object_or_404
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_POST

from .models import Outreach, Slot
from .review_views import json_object
from .views import authenticated

IST = ZoneInfo("Asia/Kolkata")


def window_end(delivered_at):
    return delivered_at.astimezone(IST).date() + timedelta(days=14)


def in_window(delivered_at, sent_on):
    return delivered_at.astimezone(IST).date() <= sent_on < window_end(delivered_at)


def slot_attribution(slot, confirmations, as_of):
    valid = [
        c
        for c in confirmations
        if c.recorded_at <= as_of
        and c.sent_on <= as_of.astimezone(IST).date()
        and in_window(slot.delivery.delivered_at, c.sent_on)
    ]
    discovery = bool(
        slot.recognition == "No"
        and slot.recognized_at
        and not slot.prior_match
        and any(
            c.sent_on >= slot.recognized_at.astimezone(IST).date()
            and c.recorded_at >= slot.recognized_at
            for c in valid
        )
    )
    return bool(valid), discovery


class ConfirmationConflict(ValueError):
    pass


def owner_slot(owner, pk):
    return get_object_or_404(
        Slot.objects.select_related("delivery"),
        pk=pk,
        delivery__brief__owner=owner,
        delivery__delivered_at__isnull=False,
    )


def record_send(slot, owner, packet, key):
    channel = packet.get("channel")
    if not key or len(key) > 128:
        raise ValueError("Supply an Idempotency-Key of up to 128 characters.")
    if packet.get("pricing_inquiry_sent") is not True:
        raise ValueError("Confirm that a pricing inquiry was sent.")
    if not isinstance(channel, str) or not channel.strip() or len(channel.strip()) > 80:
        raise ValueError("Supply the outreach channel (up to 80 characters).")
    try:
        sent_on = date.fromisoformat(packet.get("sent_on"))
    except (ValueError, TypeError) as exc:
        raise ValueError("Supply a valid send date.") from exc
    if sent_on > timezone.localdate(timezone.now(), IST):
        raise ValueError("A confirmed send date cannot be in the future.")
    row, created = Outreach.objects.get_or_create(
        slot=slot,
        request_key=key,
        defaults={"owner": owner, "sent_on": sent_on, "channel": channel.strip()},
    )
    if (sent_on, channel.strip()) != (row.sent_on, row.channel):
        raise ConfirmationConflict("This key already identifies a different confirmation.")
    return row, created


@never_cache
@authenticated
@require_POST
def confirm_send(request, pk):
    slot = owner_slot(request.user, pk)
    try:
        key = request.headers.get("Idempotency-Key", "").strip()
        row, created = record_send(slot, request.user, json_object(request), key)
    except ConfirmationConflict as exc:
        return JsonResponse({"error": str(exc)}, status=409)
    except (ValueError, TypeError) as exc:
        return JsonResponse({"error": str(exc)}, status=422)
    return JsonResponse(
        {
            "id": row.pk,
            "sent_on": row.sent_on,
            "channel": row.channel,
            "in_window": in_window(slot.delivery.delivered_at, row.sent_on),
        },
        status=201 if created else 200,
    )
