import datetime as dt

from django.core.management.base import BaseCommand
from django.db.models import Q
from django.utils import timezone

from scout.models import Business
from scout.services.runner import run_checks


class Command(BaseCommand):
    help = "Check websites. By default checks businesses never checked, or not checked for --older-than days."

    def add_arguments(self, parser):
        parser.add_argument("--all", action="store_true", help="Check every business")
        parser.add_argument("--ids", nargs="*", type=int, help="Business IDs to check")
        parser.add_argument("--country", help="Only this country code")
        parser.add_argument("--older-than", type=int, default=14, help="Days since the last check (default 14)")
        parser.add_argument("--batch", type=int, default=50, help="Businesses per batch")

    def handle(self, *args, **opts):
        qs = Business.objects.all()
        if opts["ids"]:
            qs = qs.filter(pk__in=opts["ids"])
        elif not opts["all"]:
            cutoff = timezone.now() - dt.timedelta(days=opts["older_than"])
            qs = qs.filter(Q(lead__last_checked_at__isnull=True) | Q(lead__last_checked_at__lt=cutoff))
        if opts["country"]:
            qs = qs.filter(country=opts["country"].upper())
        ids = list(qs.values_list("pk", flat=True))
        total = 0
        for i in range(0, len(ids), opts["batch"]):
            batch = ids[i:i + opts["batch"]]
            total += run_checks(batch)
            self.stdout.write(f"Checked {total} of {len(ids)}")
        self.stdout.write(self.style.SUCCESS(f"Done: {total} websites checked."))
