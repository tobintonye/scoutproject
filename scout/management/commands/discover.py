from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from scout.models import Business
from scout.services import overpass
from scout.services.importer import upsert_businesses
from scout.services.runner import run_checks


class Command(BaseCommand):
    help = "Import businesses from OpenStreetMap. Example: discover --area Manchester --country GB --type dentist"

    def add_arguments(self, parser):
        parser.add_argument("--area", required=True, help="City or district name as spelled in OpenStreetMap")
        parser.add_argument("--country", required=True, help="Two-letter country code")
        parser.add_argument("--type", dest="preset", choices=sorted(overpass.PRESETS), help="Business type preset")
        parser.add_argument("--tag", help="Custom key=value tag instead of --type, e.g. office=architect")
        parser.add_argument("--radius", type=int, default=10, help="Also search within this many km of the place's centre (0 = boundary only)")
        parser.add_argument("--limit", type=int, default=100)
        parser.add_argument("--check", action="store_true", help="Check the websites after importing")

    def handle(self, *args, **opts):
        if opts["preset"]:
            key, value, _ = overpass.PRESETS[opts["preset"]]
            category = opts["preset"]
        elif opts["tag"] and "=" in opts["tag"]:
            key, value = (p.strip() for p in opts["tag"].split("=", 1))
            category = value
        else:
            raise CommandError("Give --type or --tag key=value.")
        cfg = settings.SCOUT
        try:
            rows = overpass.fetch(
                opts["area"], key, value,
                country=opts["country"].upper(), limit=opts["limit"], category=category,
                endpoints=cfg["OVERPASS_URLS"], user_agent=cfg["USER_AGENT"], radius_km=opts["radius"],
            )
        except overpass.OverpassError as exc:
            raise CommandError(str(exc))
        created, updated, ids = upsert_businesses(rows, Business.Source.OSM)
        self.stdout.write(self.style.SUCCESS(f"{len(rows)} found: {created} new, {updated} updated."))
        if opts["check"] and ids:
            saved = run_checks(ids)
            self.stdout.write(self.style.SUCCESS(f"Checked {saved} websites."))
