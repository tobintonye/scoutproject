import datetime as dt

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from scout.models import Business
from scout.services.companies_house import SIC_PRESETS, CompaniesHouse, rows_from_new_companies
from scout.services.importer import upsert_businesses
from scout.services.runner import run_checks


class Command(BaseCommand):
    help = "New Business Watcher: import UK companies incorporated in the last N days."

    def add_arguments(self, parser):
        parser.add_argument("--days", type=int, default=7)
        parser.add_argument("--group", choices=sorted(SIC_PRESETS), help="Industry group")
        parser.add_argument("--sic", help="Comma-separated SIC codes instead of --group")
        parser.add_argument("--size", type=int, default=100)
        parser.add_argument("--check", action="store_true")

    def handle(self, *args, **opts):
        key = settings.SCOUT["COMPANIES_HOUSE_API_KEY"]
        if not key:
            raise CommandError("Set COMPANIES_HOUSE_API_KEY in .env first.")
        sic = opts["sic"] or (SIC_PRESETS[opts["group"]][0] if opts["group"] else "")
        category = SIC_PRESETS[opts["group"]][1] if opts["group"] else ""
        end = dt.date.today()
        start = end - dt.timedelta(days=opts["days"])
        api = CompaniesHouse(key)
        try:
            items = api.new_companies(start, end, sic, opts["size"])
        finally:
            api.close()
        rows = rows_from_new_companies(items, category)
        created, updated, ids = upsert_businesses(rows, Business.Source.COMPANIES_HOUSE)
        self.stdout.write(self.style.SUCCESS(f"{len(rows)} companies: {created} new, {updated} updated."))
        if opts["check"] and ids:
            self.stdout.write(self.style.SUCCESS(f"Checked {run_checks(ids)} websites."))
