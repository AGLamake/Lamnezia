"""Moves the network lists of the split groups to the lists shared by the whole panel."""

import django.db.models.deletion
from django.db import migrations, models

_KEPT = ("networks", "size", "updated_at", "checked_at", "failure", "error")


def share_lists(apps, schema_editor):
    """One list per address and format: groups with the same list get the copy taken last."""
    source_model = apps.get_model("relays", "SplitSource")
    list_model = apps.get_model("netlists", "NetworkList")
    copies = {}
    for source in source_model.objects.defer("networks").order_by("pk"):
        copies.setdefault((source.url, source.kind), []).append(source)
    for (url, list_format), sources in copies.items():
        best = source_model.objects.get(pk=max(sources, key=_freshness).pk)
        shared = list_model.objects.create(
            kind="url", url=url, format=list_format, **{name: getattr(best, name) for name in _KEPT}
        )
        # `auto_now_add` puts the time of the migration there.
        list_model.objects.filter(pk=shared.pk).update(created_at=best.created_at)
        pks = [source.pk for source in sources]
        source_model.objects.filter(pk__in=pks).update(network_list=shared)


def _freshness(source):
    taken = source.updated_at.timestamp() if source.updated_at else 0
    return taken, source.enabled


class Migration(migrations.Migration):
    dependencies = [
        ("netlists", "0001_initial"),
        ("relays", "0012_relay_clone_keys_resolver_failing_since"),
    ]

    operations = [
        migrations.AddField(
            model_name="splitsource",
            name="network_list",
            field=models.ForeignKey(
                null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name="split_sources",
                to="netlists.networklist",
                verbose_name="network list",
            ),
        ),
        migrations.RunPython(share_lists, migrations.RunPython.noop),
    ]
