"""Time-bounded pilot outcomes derived from the frozen slot mix."""

from datetime import date, datetime, time

from django.http import JsonResponse
from django.shortcuts import get_object_or_404
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET

from .models import Delivery
from .outreach import IST, slot_attribution, window_end
from .views import authenticated


def observation_time(value):
    now = timezone.now()
    if value is None:
        return now
    if len(value) == 10:
        day = date.fromisoformat(value)
        if day == timezone.localdate(now, IST):
            return now
        instant = datetime.combine(day, time.max, IST)
    else:
        instant = datetime.fromisoformat(value)
    if timezone.is_naive(instant) or instant > now:
        raise ValueError("Specify an elapsed IST date or a timestamp with an offset.")
    return instant


def slot_facts(delivery, as_of):
    return [(s, *slot_attribution(s, s.outreach.all(), as_of)) for s in delivery.slots.all()]


def brand_outcome(delivery, facts, as_of):
    buckets = {s.bucket for s, _, _ in facts}
    new = sum(discovered for _, _, discovered in facts)
    both = buckets == {1, 2}
    passed = new >= 3 and (
        not both or any(s.bucket == 2 and discovered for s, _, discovered in facts)
    )
    closed = as_of.astimezone(IST).date() >= window_end(delivery.delivered_at)
    return {
        "brief_id": delivery.brief_id,
        "delivered": True,
        "slots_shown": len(facts),
        "all_requests": sum(sent for _, sent, _ in facts),
        "true_requests": new,
        "closed": closed,
        "status": "pass" if passed else ("fail" if closed else "pending"),
    }


@never_cache
@authenticated
@require_GET
def outcome(request, pk):
    try:
        instant = observation_time(request.GET.get("as_of"))
    except ValueError as exc:
        return JsonResponse({"error": str(exc)}, status=422)
    qs = Delivery.objects.prefetch_related("slots__outreach")
    if not request.user.is_staff:
        qs = qs.filter(brief__owner=request.user)
    delivery = get_object_or_404(qs, brief_id=pk, delivered_at__lte=instant)
    return JsonResponse(brand_outcome(delivery, slot_facts(delivery, instant), instant))
