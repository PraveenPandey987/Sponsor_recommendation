import json

from django.core.management.base import BaseCommand, CommandError

from ...models import Brief, ScoringProfile
from ...ranking import rank_candidates


class Command(BaseCommand):
    help = "Rank provisionally qualified creators with reviewed fit judgments. Output is reviewer-only."

    def add_arguments(self, parser):
        parser.add_argument("brief_id", type=int)
        parser.add_argument("version")
        parser.add_argument("reviews_file")

    def handle(self, *args, **options):
        try:
            brief = Brief.objects.get(pk=options["brief_id"], approved=True)
            profile = ScoringProfile.for_ranking(options["version"])
            with open(options["reviews_file"], encoding="utf-8-sig") as stream:
                packet = json.load(stream)
            if packet["brief_id"] != brief.pk or not isinstance(packet["reviews"], dict):
                raise ValueError("Expected channel reviews for the selected approved brief.")
            rows = rank_candidates(
                brief.candidates.select_related("assessment"), profile, packet["reviews"]
            )
            return json.dumps(rows, allow_nan=False)
        except (Brief.DoesNotExist, KeyError, TypeError, ValueError, OSError) as exc:
            raise CommandError(f"Invalid ranking input: {exc}") from exc
