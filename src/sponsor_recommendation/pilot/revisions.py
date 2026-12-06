import hashlib
import json

from django.db import transaction

from .models import Candidate, Qualification


@transaction.atomic
def record_revision(candidate, cutoff, result):
    digest = hashlib.sha256(
        json.dumps(result, sort_keys=True, allow_nan=False).encode()
    ).hexdigest()
    locked = Candidate.objects.select_for_update().get(pk=candidate.pk)
    revision, _ = Qualification.objects.get_or_create(
        candidate=locked, cutoff=cutoff, digest=digest, defaults={"result": result}
    )
    if not locked.assessment_id or locked.assessment.cutoff <= cutoff:
        locked.assessment = revision
        locked.save(update_fields=["assessment"])
    return revision
