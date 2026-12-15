from django.core.management.base import BaseCommand
from django.template.loader import render_to_string

from scout.services import digest


class Command(BaseCommand):
    help = "Send the daily digest now, or print it with --preview."

    def add_arguments(self, parser):
        parser.add_argument("--preview", action="store_true", help="Print the digest without sending or marking anything")
        parser.add_argument("--to", help="Send to this address instead of DIGEST_TO")

    def handle(self, *args, **opts):
        if opts["preview"]:
            self.stdout.write(render_to_string("scout/email/digest.txt", digest.build()))
            return
        log = digest.send(recipient=opts["to"])
        if log.ok:
            self.stdout.write(self.style.SUCCESS(f"Sent to {log.recipient} with {log.opportunities} opportunities."))
        else:
            self.stdout.write(self.style.ERROR("Not sent: " + log.error))
