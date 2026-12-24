from django.db import migrations

from apps.system.defaults import DEFAULT_DESCRIPTIONS, DEFAULT_SETTINGS


def seed_default_settings(apps, schema_editor):
    Setting = apps.get_model("system", "Setting")
    for key, value in DEFAULT_SETTINGS.items():
        Setting.objects.get_or_create(
            key=key,
            defaults={
                "value": value,
                "description": DEFAULT_DESCRIPTIONS.get(key, ""),
            },
        )


class Migration(migrations.Migration):
    dependencies = [
        ("system", "0001_initial"),
    ]

    operations = [
        migrations.RunPython(seed_default_settings, migrations.RunPython.noop),
    ]
