from django.db import migrations


def seed(apps, schema_editor):
    from scout.services.outreach import OPPORTUNITY_TEMPLATES

    MessageTemplate = apps.get_model("scout", "MessageTemplate")
    for t in OPPORTUNITY_TEMPLATES:
        MessageTemplate.objects.get_or_create(name=t["name"], defaults=t)


class Migration(migrations.Migration):
    dependencies = [("scout", "0004_digestlog_sourcestate_lead_created_at_and_more")]
    operations = [migrations.RunPython(seed, migrations.RunPython.noop)]
