"""Drops the own copies of the lists; apart from 0013, as PostgreSQL alters no table with
changes of the same transaction pending."""

import django.db.models.deletion
from django.db import migrations, models

_COPIED = (
    "url",
    "kind",
    "networks",
    "size",
    "updated_at",
    "checked_at",
    "failure",
    "error",
)


class Migration(migrations.Migration):
    dependencies = [("relays", "0013_split_source_lists")]

    operations = [
        migrations.RemoveConstraint(model_name="splitsource", name="split_source_unique"),
        *(migrations.RemoveField(model_name="splitsource", name=name) for name in _COPIED),
        migrations.AlterField(
            model_name="splitsource",
            name="network_list",
            field=models.ForeignKey(
                on_delete=django.db.models.deletion.PROTECT,
                related_name="split_sources",
                to="netlists.networklist",
                verbose_name="network list",
            ),
        ),
        migrations.AddConstraint(
            model_name="splitsource",
            constraint=models.UniqueConstraint(
                fields=("group", "network_list"), name="split_source_once"
            ),
        ),
    ]
