from pathlib import Path

from django.core.management.base import BaseCommand, CommandError

from scout.models import Business
from scout.services.importer import parse_csv, upsert_businesses
from scout.services.runner import run_checks


class Command(BaseCommand):
    help = "Import businesses from a CSV file (columns: name, country, website, phone, city, address, category, company_number)."

    def add_arguments(self, parser):
        parser.add_argument("path")
        parser.add_argument("--check", action="store_true", help="Check the websites after importing")

    def handle(self, *args, **opts):
        path = Path(opts["path"])
        if not path.exists():
            raise CommandError(f"No such file: {path}")
        rows, errors = parse_csv(path.read_text(encoding="utf-8-sig", errors="replace"))
        for e in errors:
            self.stderr.write(e)
        created, updated, ids = upsert_businesses(rows, Business.Source.CSV)
        self.stdout.write(self.style.SUCCESS(f"{created} new, {updated} updated, {len(errors)} skipped."))
        if opts["check"] and ids:
            self.stdout.write(self.style.SUCCESS(f"Checked {run_checks(ids)} websites."))
