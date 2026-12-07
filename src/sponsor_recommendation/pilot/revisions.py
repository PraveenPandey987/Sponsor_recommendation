import hashlib
import json

from django.db import transaction

from .models import Candidate, Qualification


def revision_digest(result):
    return hashlib.sha256(json.dumps(result, sort_keys=True, allow_nan=False).encode()).hexdigest()


@transaction.atomic
def record_revision(candidate, cutoff, result):
    digest = revision_digest(result)
    locked = Candidate.objects.select_for_update().get(pk=candidate.pk)
    revision, _ = Qualification.objects.get_or_create(
        candidate=locked, cutoff=cutoff, digest=digest, defaults={"result": result}
    )
    if not locked.assessment_id or locked.assessment.cutoff <= cutoff:
        locked.assessment = revision
        locked.save(update_fields=["assessment"])
    return revision
