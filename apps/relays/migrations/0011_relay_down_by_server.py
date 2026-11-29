"""Open relay outages are keyed by the relay server, as its settings mismatch is."""

from django.db import migrations

PREFIX = "relay_down:"
# Keys are unique: every key moves aside first, so one outage never takes another's new key.
ASIDE = "relay_down~:"


def _rekey(apps, forward: bool) -> None:
    relays = dict(apps.get_model("relays", "Relay").objects.values_list("pk", "server_id"))
    if not forward:
        relays = {server: relay for relay, server in relays.items()}
    troubles = apps.get_model("notifications", "Trouble").objects
    moved = []
    for trouble in troubles.filter(key__startswith=PREFIX):
        object_id, _sep, moment = trouble.key.removeprefix(PREFIX).partition(":")
        target = relays.get(int(object_id)) if object_id.isdigit() else None
        if target is None:
            trouble.delete()
            continue
        trouble.key = f"{ASIDE}{target}:{moment}"
        trouble.save(update_fields=["key"])
        moved.append(trouble)
    for trouble in moved:
        trouble.key = PREFIX + trouble.key.removeprefix(ASIDE)
        trouble.save(update_fields=["key"])


def by_server(apps, schema_editor) -> None:
    _rekey(apps, forward=True)


def by_relay(apps, schema_editor) -> None:
    _rekey(apps, forward=False)


class Migration(migrations.Migration):
    dependencies = [
        ("notifications", "0006_trouble"),
        ("relays", "0010_split_source_failure"),
    ]

    operations = [migrations.RunPython(by_server, by_relay)]
