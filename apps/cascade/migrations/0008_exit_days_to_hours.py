"""The days of the exits become hours at their midnights, so a month keeps what is used."""

from datetime import datetime, time

from django.db import migrations
from django.utils import timezone


def to_hours(apps, schema_editor):
    day_model = apps.get_model("cascade", "ExitDay")
    hour_model = apps.get_model("cascade", "ExitTrafficHourly")
    # A day does not know which way its bytes went; only their sum is used.
    hour_model.objects.bulk_create(
        hour_model(
            exit_id=day.exit_id,
            hour=timezone.make_aware(datetime.combine(day.day, time())),
            bytes_in=day.used,
        )
        for day in day_model.objects.all()
    )


class Migration(migrations.Migration):
    dependencies = [("cascade", "0007_exit_traffic_hourly")]

    operations = [migrations.RunPython(to_hours, migrations.RunPython.noop)]
