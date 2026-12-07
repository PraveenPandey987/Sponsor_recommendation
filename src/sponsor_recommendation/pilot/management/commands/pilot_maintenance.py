import json

from django.core.management import call_command
from django.core.management.base import BaseCommand
from django.core.serializers.json import DjangoJSONEncoder
from django.utils import timezone

from ...operations import close_followup, operations_snapshot


class Command(BaseCommand):
    help = "Expire evidence, close elapsed IST follow-up windows and print the reconciled pilot metrics."

    def add_arguments(self, parser):
        parser.add_argument("--work", action="store_true", help="Also drain ready worker steps.")

    def handle(self, *args, **options):
        call_command("expire_evidence")
        newly_closed = close_followup(timezone.now())
        if options["work"]:
            call_command("work_discovery", once=True)
        snapshot = operations_snapshot(timezone.now())
        return json.dumps({**snapshot, "newly_closed": newly_closed}, cls=DjangoJSONEncoder)
