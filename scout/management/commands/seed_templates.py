from django.core.management.base import BaseCommand

from scout.models import MessageTemplate
from scout.services.outreach import DEFAULT_TEMPLATES, OPPORTUNITY_TEMPLATES


class Command(BaseCommand):
    help = "Add the starter message templates (existing ones with the same name are left alone)."

    def handle(self, *args, **opts):
        added = 0
        for t in DEFAULT_TEMPLATES + OPPORTUNITY_TEMPLATES:
            _, created = MessageTemplate.objects.get_or_create(name=t["name"], defaults=t)
            added += created
        self.stdout.write(self.style.SUCCESS(f"Added {added} template(s)."))
