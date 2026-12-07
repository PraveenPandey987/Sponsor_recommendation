import os
from urllib.error import HTTPError, URLError

from django.core.management.base import BaseCommand, CommandError

from ...discovery import discover
from ...metering import MeterFailure, meter_brief
from ...models import Brief
from ...sources import RecordedSource, YouTubeSource


class Command(BaseCommand):
    help = "Search for YouTube creators for one approved pilot brief."

    def add_arguments(self, parser):
        parser.add_argument("brief_id", type=int)
        parser.add_argument("--track", choices=["A", "B", "both"], default="both")
        parser.add_argument(
            "--recording", help="Replay recorded search responses from a JSON file."
        )
        parser.add_argument(
            "--pages", type=int, default=1, help="Maximum live search pages per query."
        )

    def handle(self, *args, **options):
        try:
            brief = Brief.objects.get(pk=options["brief_id"])
            if not brief.approved:
                raise CommandError("Discovery requires an approved brief.")
            source = (
                RecordedSource(options["recording"])
                if options["recording"]
                else YouTubeSource(os.environ.get("YOUTUBE_API_KEY"), options["pages"])
            )
            with meter_brief(brief.pk):
                discover(brief, source, track=options["track"])
        except Brief.DoesNotExist as exc:
            raise CommandError("Unknown brief.") from exc
        except HTTPError as exc:
            raise CommandError(
                f"Search provider returned HTTP {exc.code}. Retry the discovery command."
            ) from None
        except URLError:
            raise CommandError(
                "Search provider unavailable. Retry the discovery command."
            ) from None
        except (ValueError, KeyError, OSError, MeterFailure) as exc:
            raise CommandError(str(exc)) from exc
