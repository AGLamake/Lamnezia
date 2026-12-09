"""The quarantine of a member blocked from Russia: the clients move, it is off the relay, back."""

import functools
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import datetime, timedelta

import pytest
from django.utils import timezone

from amnezia_core.relay import SwitchOutcome
from apps.groups.models import GroupMember, LagReason, Quarantine, QuarantineMode, ServerGroup
from apps.groups.services import quarantine as quarantines
from apps.groups.services.quarantine import ADVICE_AFTER, QuarantineWatch
from apps.groups.services.replication import backends
from apps.groups.tests.conftest import JOINER_HOST, LEADER_HOST, Fakes, succeeded
from apps.notifications.events import Event
from apps.notifications.models import Notification
from apps.notifications.tests.factories import ChannelFactory
from apps.operations.models import Operation
from apps.protocols.tests.awg_case import OnCommit
from apps.relays.models import Relay
from apps.relays.services import switch
from apps.relays.tests.fake_relay import FakeRelayServer
from apps.relays.tests.test_switch import FakeAgent, relay
from apps.servers.models import RussiaBlock, RussiaReach, RussiaReachState, Server
from apps.ssh.services import RemoteHost

pytestmark = pytest.mark.django_db

__all__ = ["relay"]

EVENTS = [
    Event.SERVER_QUARANTINED,
    Event.QUARANTINE_PROLONGED,
    Event.QUARANTINE_ENDED,
    Event.QUARANTINE_REPEATED,
]

Watch = Callable[..., list[Operation]]


@pytest.fixture
def watch(
    relay: Relay,
    relay_fake: FakeRelayServer,
    servers: Fakes,
    django_capture_on_commit_callbacks: OnCommit,
    monkeypatch: pytest.MonkeyPatch,
) -> Watch:
    """Run a pass of the watch at `now` and the operations it starts, as the worker would."""

    @contextmanager
    def connect(server: Server) -> Iterator[RemoteHost]:
        yield servers[server.host].host()

    monkeypatch.setattr("apps.groups.services.quarantine.connect", connect)
    agent = FakeAgent(relay_fake, SwitchOutcome.SWITCHED)
    patched = functools.partial(switch.RelaySwitch, pause=agent.pause, clock=agent.clock)
    monkeypatch.setattr(quarantines, "RelaySwitch", patched)
    ChannelFactory(events=EVENTS)

    def run(now: datetime | None = None) -> list[Operation]:
        before = set(Operation.objects.values_list("pk", flat=True))
        with django_capture_on_commit_callbacks(execute=True):
            QuarantineWatch(now).run()
        return list(Operation.objects.exclude(pk__in=before).order_by("pk"))

    return run


def turn_on(mode: QuarantineMode, days: int = 7) -> ServerGroup:
    group = ServerGroup.objects.get()
    group.quarantine, group.quarantine_days = mode, days
    group.save(update_fields=["quarantine", "quarantine_days"])
    return group


def block(host: str, status: str = RussiaReach.BLOCKED) -> Server:
    server = Server.objects.get(host=host)
    RussiaReachState.objects.update_or_create(server=server, defaults={"status": status})
    if status == RussiaReach.BLOCKED:
        RussiaBlock.objects.create(server=server, kind=status, started_at=timezone.now())
    else:
        RussiaBlock.objects.filter(server=server, ended_at=None).update(ended_at=timezone.now())
    return server


def member_on(host: str) -> GroupMember:
    return GroupMember.objects.select_related("instance").get(instance__server__host=host)


def test_off_by_default_nothing_happens(watch: Watch) -> None:
    block(JOINER_HOST)

    assert watch() == []
    assert not Quarantine.objects.exists()


def test_keys_mode_takes_the_member_off_the_relay_and_keeps_it_running(
    watch: Watch, servers: Fakes
) -> None:
    turn_on(QuarantineMode.KEYS)
    block(JOINER_HOST)

    (operation,) = [op for op in watch() if op.kind == quarantines.START_KIND]

    succeeded(operation)
    joiner = member_on(JOINER_HOST)
    assert joiner.quarantine is not None and not joiner.lagging
    assert joiner not in backends(joiner.group)
    assert servers[JOINER_HOST].container_state == "running"
    assert Notification.objects.filter(event=Event.SERVER_QUARANTINED).exists()


def test_stop_mode_stops_the_protocols_but_the_leading_one(watch: Watch, servers: Fakes) -> None:
    turn_on(QuarantineMode.STOP)
    block(JOINER_HOST)

    (operation,) = [op for op in watch() if op.kind == quarantines.START_KIND]

    succeeded(operation)
    joiner = member_on(JOINER_HOST)
    assert joiner.lagging_reason == LagReason.QUARANTINE
    assert servers[JOINER_HOST].container_state == "exited"
    assert Quarantine.objects.get().stopped == [joiner.instance_id]
    assert servers[LEADER_HOST].container_state == "running"


def test_a_blocked_leader_keeps_running_and_the_clients_switch(
    watch: Watch, servers: Fakes, relay: Relay
) -> None:
    turn_on(QuarantineMode.STOP)
    block(LEADER_HOST)

    (operation,) = [op for op in watch() if op.kind == quarantines.START_KIND]

    succeeded(operation)
    health = Relay.objects.get(pk=relay.pk).group_health(member_on(LEADER_HOST).group.port)
    assert health is not None and health.active is not None
    assert health.active.id == member_on(JOINER_HOST).pk
    assert servers[LEADER_HOST].container_state == "running"
    assert Quarantine.objects.get().stopped == []


def test_no_live_member_no_quarantine(watch: Watch) -> None:
    turn_on(QuarantineMode.KEYS)
    block(LEADER_HOST)
    block(JOINER_HOST)

    assert watch() == []
    assert not Quarantine.objects.exists()


def test_the_server_comes_back_when_reachable_and_catches_up(watch: Watch, servers: Fakes) -> None:
    turn_on(QuarantineMode.STOP, days=3)
    block(JOINER_HOST)
    watch()

    assert watch(timezone.now() + timedelta(days=4)) == []  # still blocked: goes on
    quarantine = Quarantine.objects.get()
    assert quarantine.prolonged == 1 and quarantine.ended_at is None
    assert Notification.objects.filter(event=Event.QUARANTINE_PROLONGED).exists()

    block(JOINER_HOST, RussiaReach.REACHABLE)
    operations = watch(timezone.now() + timedelta(days=8))

    for operation in operations:
        succeeded(operation)
    assert operations[0].kind == quarantines.END_KIND
    quarantine.refresh_from_db()
    assert quarantine.ended_at is not None
    joiner = member_on(JOINER_HOST)
    assert joiner.quarantine is None and not joiner.lagging
    assert servers[JOINER_HOST].container_state == "running"
    assert joiner in backends(joiner.group)
    assert Notification.objects.filter(event=Event.QUARANTINE_ENDED).exists()


def test_an_unknown_verdict_waits(watch: Watch) -> None:
    turn_on(QuarantineMode.KEYS)
    block(JOINER_HOST)
    watch()
    block(JOINER_HOST, RussiaReach.UNKNOWN)

    assert watch(timezone.now() + timedelta(days=8)) == []
    assert Quarantine.objects.get().ended_at is None


def test_repeated_blocks_bring_the_advice(watch: Watch) -> None:
    turn_on(QuarantineMode.KEYS, days=1)
    block(JOINER_HOST)
    watch()
    for day in range(2, ADVICE_AFTER + 1):
        watch(timezone.now() + timedelta(days=day * 2))

    advice = Notification.objects.get(event=Event.QUARANTINE_REPEATED)
    assert advice.data["repeats"] == ADVICE_AFTER
