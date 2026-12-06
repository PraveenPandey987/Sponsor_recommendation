import json
from datetime import date

from django.core.management.base import BaseCommand, CommandError

from ...models import Candidate
from ...qualification import assess
from ...revisions import record_revision


class Command(BaseCommand):
    help = "Assess a discovered channel from a brief-specific reviewed inventory."

    def add_arguments(self, parser):
        parser.add_argument("brief_id", type=int)
        parser.add_argument("channel_id")
        parser.add_argument("evidence_file")

    def handle(self, *args, **options):
        try:
            with open(options["evidence_file"], encoding="utf-8-sig") as stream:
                evidence = json.load(stream)
            if (evidence["brief_id"], evidence["channel_id"]) != (
                options["brief_id"],
                options["channel_id"],
            ):
                raise ValueError("Evidence belongs to another brief or channel.")
            candidate = Candidate.objects.select_related("brief").get(
                brief_id=options["brief_id"], channel_id=options["channel_id"], brief__approved=True
            )
            cutoff = date.fromisoformat(evidence["as_of"])
            result = assess(candidate.brief, evidence, cutoff)
            revision = record_revision(candidate, cutoff, result)
        except (OSError, KeyError, ValueError, TypeError, Candidate.DoesNotExist) as exc:
            raise CommandError(f"Invalid assessment input: {exc}") from exc
        self.stdout.write(f"Assessment {revision.pk} recorded.")
