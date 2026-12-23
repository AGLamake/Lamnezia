"""Migrations of the relays that move data: open outages keyed by the relay server, and the lists of
the split groups."""

from collections.abc import Iterator
from datetime import UTC, datetime

import pytest
from django.db import connection
from django.db.migrations.executor import MigrationExecutor

from apps.netlists.models import NetworkList
from apps.notifications.models import Trouble
from apps.relays.models import SplitSource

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


@pytest.mark.django_db(transaction=True)
def test_the_lists_of_the_groups_are_shared_without_a_loss(executor: MigrationExecutor) -> None:
    before = [("relays", "0012_relay_clone_keys_resolver_failing_since")]
    executor.migrate(before)
    others = [node for node in executor.loader.graph.leaf_nodes() if node[0] == "groups"]
    old = executor.loader.project_state(others + before).apps
    first, second = (
        old.get_model("groups", "ServerGroup").objects.create(name=str(port), port=port)
        for port in (40000, 40001)
    )
    sources = old.get_model("relays", "SplitSource").objects
    early, late = datetime(2026, 12, 1, tzinfo=UTC), datetime(2026, 12, 2, tzinfo=UTC)
    url, own = "https://lists.example/ru.txt", "https://lists.example/own.json"
    stale = sources.create(
        group=first, url=url, kind="cidr", networks="1.0.0.0/24\n", size=1, updated_at=early
    )
    fresh = sources.create(
        group=second, url=url, kind="cidr", networks="2.0.0.0/24\n", size=1, updated_at=late
    )
    failed = sources.create(
        group=second,
        url=own,
        kind="lib4u",
        enabled=False,
        checked_at=late,
        failure="download",
        error="offline",
    )
    sources.filter(pk=failed.pk).update(created_at=early)

    executor.loader.build_graph()
    executor.migrate(executor.loader.graph.leaf_nodes())

    uses = {use.pk: use for use in SplitSource.objects.select_related("network_list")}
    assert {pk: (use.group_id, use.enabled) for pk, use in uses.items()} == {
        stale.pk: (first.pk, True),
        fresh.pk: (second.pk, True),
        failed.pk: (second.pk, False),
    }
    assert NetworkList.objects.count() == 2
    shared = uses[stale.pk].network_list
    assert shared == uses[fresh.pk].network_list
    assert (shared.url, shared.networks, shared.size) == (url, "2.0.0.0/24\n", 1)
    assert shared.updated_at == late
    kept = uses[failed.pk].network_list
    assert (kept.url, kept.format, kept.failure, kept.error) == (
        own,
        "lib4u",
        "download",
        "offline",
    )
    assert (kept.checked_at, kept.created_at) == (late, early)
