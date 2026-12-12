from django.db import migrations


def seed(apps, schema_editor):
    from scout.services.outreach import DEFAULT_TEMPLATES

    MessageTemplate = apps.get_model("scout", "MessageTemplate")
    for t in DEFAULT_TEMPLATES:
        MessageTemplate.objects.get_or_create(name=t["name"], defaults=t)


class Migration(migrations.Migration):
    dependencies = [("scout", "0001_initial")]
    operations = [migrations.RunPython(seed, migrations.RunPython.noop)]
