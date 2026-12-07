from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone

from ...evidence import remove_observations
from ...models import SourceObservation


class Command(BaseCommand):
    help = "Erase expired observations and their cached evidence. Use --remove ID for a source withdrawal."

    def add_arguments(self, parser):
        parser.add_argument("--remove", type=int)

    def handle(self, *args, **options):
        if options["remove"] is not None:
            try:
                row = SourceObservation.objects.get(pk=options["remove"])
                remove_observations(row.brief_id, [row.pk])
            except SourceObservation.DoesNotExist as exc:
                raise CommandError("Unknown observation ID.") from exc
            return
        expired = SourceObservation.objects.filter(
            removed_at__isnull=True, expires_at__lte=timezone.now()
        )
        for brief_id in list(expired.values_list("brief_id", flat=True).distinct()):
            remove_observations(
                brief_id, expired.filter(brief_id=brief_id).values_list("pk", flat=True)
            )
