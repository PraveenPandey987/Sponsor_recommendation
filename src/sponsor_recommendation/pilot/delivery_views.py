from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET, require_http_methods

from .delivery import operations_snapshot, publish_delivery
from .evidence import displayable
from .models import Brief, Delivery, Slot
from .portal_outreach import attach_outreach
from .review_views import json_object
from .views import authenticated


@never_cache
@authenticated
@require_http_methods(["GET", "POST"])
def publish(request, pk):
    if request.method == "GET":
        delivery = get_object_or_404(
            Delivery, brief_id=pk, brief__owner=request.user, delivered_at__isnull=False
        )
        return JsonResponse(_owner_list(delivery))
    if not request.user.is_staff:
        return JsonResponse({"error": "Pilot lead required."}, status=403)
    try:
        packet = json_object(request)
        reason = packet.get("reason", "")
        if not isinstance(reason, str):
            raise ValueError("Supply a text shortfall reason.")
        delivery, created = publish_delivery(pk, packet["profile_version"], reason.strip())
    except Brief.DoesNotExist:
        return JsonResponse({"error": "Unknown brief."}, status=404)
    except (ValueError, KeyError, TypeError) as exc:
        return JsonResponse({"error": str(exc)}, status=422)
    return JsonResponse(operations_snapshot(delivery), status=201 if created else 200)


def _owner_slot(slot):
    if not displayable(slot.evidence):
        return (
            {
                "id": slot.pk,
                "channel_id": slot.channel_id,
                "name": "Evidence unavailable",
                "handle": "",
                "unavailable": True,
                "rank": slot.rank,
                "bucket": slot.bucket,
            }
            if slot.recognition
            else {
                "id": slot.pk,
                "channel_id": slot.channel_id,
                "name": "Evidence unavailable",
                "handle": "",
                "unavailable": True,
            }
        )
    identity = {
        "id": slot.pk,
        "channel_id": slot.channel_id,
        "name": slot.evidence["name"],
        "handle": slot.evidence["handle"],
    }
    if slot.recognition is None:
        return {**identity, "prompt": "Before today, had you heard of this creator?"}
    evidence = {k: v for k, v in slot.evidence.items() if k != "source_refs"}
    return {**evidence, **identity, "recognition": slot.recognition}


def _owner_list(delivery, *, interleave=False):
    order = ("rank", "bucket", "pk") if interleave else ("pk",)
    return {
        "id": delivery.pk,
        "delivered_at": delivery.delivered_at,
        "slots": [_owner_slot(slot) for slot in delivery.slots.order_by(*order)],
    }


@never_cache
@authenticated
@require_GET
def slots(request, pk, html=False):
    delivery = get_object_or_404(
        Delivery, pk=pk, brief__owner=request.user, delivered_at__isnull=False
    )
    data = _owner_list(delivery, interleave=html)
    if html:
        attach_outreach(delivery, data["slots"])
        return render(request, "pilot/cards.html", {**data, "brief_id": delivery.brief_id})
    return JsonResponse(data)


@never_cache
@authenticated
@require_GET
def slot_detail(request, pk):
    slot = get_object_or_404(Slot, pk=pk, delivery__brief__owner=request.user)
    return JsonResponse(_owner_slot(slot))


@never_cache
@authenticated
@require_http_methods(["PUT", "POST"])
def recognize(request, pk):
    slot = get_object_or_404(Slot, pk=pk, delivery__brief__owner=request.user)
    try:
        data = json_object(request) if request.content_type == "application/json" else request.POST
        answer = data.get("response")
        if answer not in ("Yes", "No", "Unsure"):
            raise ValueError("Choose Yes, No or Unsure.")
    except (ValueError, TypeError) as exc:
        return JsonResponse({"error": str(exc)}, status=422)
    # A conditional write makes the first choice permanent even across overlapping requests.
    Slot.objects.filter(pk=slot.pk, recognition__isnull=True).update(
        recognition=answer, recognized_at=timezone.now()
    )
    slot.refresh_from_db()
    if slot.recognition != answer:
        return JsonResponse({"error": "First recognition is already recorded."}, status=409)
    if request.method == "POST" and request.content_type != "application/json":
        return redirect(
            reverse("delivery-cards", args=[slot.delivery_id], fragment=f"creator-{slot.pk}")
        )
    return JsonResponse(_owner_slot(slot))
