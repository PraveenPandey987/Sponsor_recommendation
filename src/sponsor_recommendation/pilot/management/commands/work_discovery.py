from time import sleep

from django.core.management.base import BaseCommand
from django.db import close_old_connections

from ...runs import work_one


class Command(BaseCommand):
    help = "Run queued discovery and evidence work outside the web server."

    def add_arguments(self, parser):
        parser.add_argument(
            "--once", action="store_true", help="Drain currently runnable steps, then exit."
        )

    def handle(self, *args, **options):
        while True:
            close_old_connections()
            if work_one():
                continue
            if options["once"]:
                return
            sleep(2)
