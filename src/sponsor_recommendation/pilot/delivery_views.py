from django.http import JsonResponse
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_POST

from .delivery import operations_snapshot, publish_delivery
from .models import Brief
from .review_views import json_object
from .views import authenticated


@never_cache
@authenticated
@require_POST
def publish(request, pk):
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
