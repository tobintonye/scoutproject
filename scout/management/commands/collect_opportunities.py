from django.core.management.base import BaseCommand

from scout.services.opportunities import collector
from scout.services.opportunities.registry import SOURCES


class Command(BaseCommand):
    help = "Collect opportunities from the sources now and print what each one returned."

    def add_arguments(self, parser):
        parser.add_argument("--source", action="append", choices=sorted(SOURCES), help="Only this source (repeatable)")
        parser.add_argument("--ignore-intervals", action="store_true",
                            help="Read sources even if they were read recently. Use sparingly: Remotive asks for at most 4 reads a day.")

    def handle(self, *args, **opts):
        results = collector.collect(keys=opts["source"], respect_intervals=not opts["ignore_intervals"])
        for r in results:
            label = SOURCES[r["source"]].label
            style = self.style.SUCCESS if r["ok"] else self.style.ERROR
            if r["skipped"]:
                style = self.style.WARNING
            self.stdout.write(style(f"{label:34} ") + r["message"])
        self.stdout.write(self.style.SUCCESS(collector.summary(results)))
