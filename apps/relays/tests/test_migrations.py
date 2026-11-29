"""Migrations of the relays that move data: open outages keyed by the relay server."""

from collections.abc import Iterator

import pytest
from django.db import connection
from django.db.migrations.executor import MigrationExecutor

from apps.notifications.models import Trouble

BEFORE = [("relays", "0010_split_source_failure")]


@pytest.fixture
def executor() -> Iterator[MigrationExecutor]:
    executor = MigrationExecutor(connection)
    leaves = executor.loader.graph.leaf_nodes()
    executor.migrate(BEFORE)
    executor.loader.build_graph()
    yield executor
    executor.loader.build_graph()
    executor.migrate(leaves)


@pytest.mark.django_db(transaction=True)
def test_open_relay_outages_move_to_the_key_of_their_server(executor: MigrationExecutor) -> None:
    others = [node for node in executor.loader.graph.leaf_nodes() if node[0] != "relays"]
    old = executor.loader.project_state(others + BEFORE).apps
    servers = old.get_model("servers", "Server")
    relays = old.get_model("relays", "Relay")
    troubles = old.get_model("notifications", "Trouble")
    first, second = (servers.objects.create(name=n, host=f"203.0.113.{n}") for n in (1, 2))
    # The relay of the first server has the pk of the second: the old keys would collide.
    one = relays.objects.create(pk=second.pk, server=first)
    two = relays.objects.create(pk=second.pk + 1, server=second)
    for relay in (one, two):
        troubles.objects.create(key=f"relay_down:{relay.pk}:never")
    troubles.objects.create(key="relay_down:999:never")
    troubles.objects.create(key=f"relay_settings_differ:{first.pk}:never")

    executor.loader.build_graph()
    executor.migrate(executor.loader.graph.leaf_nodes())

    assert set(Trouble.objects.values_list("key", flat=True)) == {
        f"relay_down:{first.pk}:never",
        f"relay_down:{second.pk}:never",
        f"relay_settings_differ:{first.pk}:never",
    }
