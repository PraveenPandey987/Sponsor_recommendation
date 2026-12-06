import json

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from ...calibration import replay, validate_package
from ...models import ScoringProfile


class Command(BaseCommand):
    help = "Validate, replay, save a draft or freeze an operator-reviewed calibration package."

    def add_arguments(self, parser):
        parser.add_argument("operation", choices=["validate", "draft", "freeze", "replay"])
        parser.add_argument("source", help="Package file, or a frozen version for replay.")

    def handle(self, *args, **options):
        operation = options["operation"]
        try:
            if operation == "replay":
                profile = ScoringProfile.for_ranking(options["source"])
                rows = [
                    {
                        "video_id": r["video_id"],
                        **replay(profile.package, r["label"], r["distinct"], r["rate_per_1000"]),
                    }
                    for r in profile.package["examples"]
                ]
                return json.dumps({"version": profile.version, "examples": rows})
            with open(options["source"], encoding="utf-8-sig") as stream:
                package = json.load(stream)
            validate_package(package)
            if operation != "validate":
                with transaction.atomic():
                    profile, _ = ScoringProfile.objects.select_for_update().get_or_create(
                        version=package["version"], defaults={"package": package}
                    )
                    if profile.frozen:
                        if operation != "freeze" or profile.package != package:
                            raise ValueError("This scoring version is frozen. Use a new version.")
                    else:
                        profile.package = package
                        profile.frozen = operation == "freeze"
                        profile.save(update_fields=["package", "frozen"])
            return json.dumps(
                {"version": package["version"], "coverage": "complete", "operation": operation}
            )
        except (OSError, ValueError, TypeError, KeyError) as exc:
            raise CommandError(f"Invalid scoring profile: {exc}") from exc
