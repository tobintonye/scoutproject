import datetime as dt

from django.core.management.base import BaseCommand
from django.db.models import Max, Q
from django.utils import timezone

from scout.models import Business, Lead

KEEP = [Lead.Status.REPLIED, Lead.Status.CALL_BOOKED, Lead.Status.WON]


class Command(BaseCommand):
    help = (
        "Data retention: delete businesses (with their contacts and history) that were added more than "
        "--months ago and have had no outreach in that time and no reply. Opt-outs stay on the suppression list."
    )

    def add_arguments(self, parser):
        parser.add_argument("--months", type=int, default=6)
        parser.add_argument("--dry-run", action="store_true")

    def handle(self, *args, **opts):
        cutoff = timezone.now() - dt.timedelta(days=30 * opts["months"])
        stale = (
            Lead.objects.exclude(status__in=KEEP)
            .filter(business__created_at__lt=cutoff)
            .annotate(last_sent=Max("messages__sent_at"))
            .filter(Q(last_sent__isnull=True) | Q(last_sent__lt=cutoff))
            .exclude(messages__replied=True)
        )
        ids = list(stale.values_list("business_id", flat=True).distinct())
        if opts["dry_run"]:
            self.stdout.write(f"Would delete {len(ids)} businesses.")
            return
        Business.objects.filter(pk__in=ids).delete()
        self.stdout.write(self.style.SUCCESS(f"Deleted {len(ids)} businesses and their records."))
