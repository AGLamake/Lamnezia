"""Traffic of the exits and of their keys: counting by readings, the month of an exit and its
limit."""

from collections.abc import Callable
from datetime import UTC, date, datetime, time, timedelta
from ipaddress import IPv4Address

import pytest
from django.utils import timezone

from amnezia_core.cascade_files import Client
from amnezia_core.cascade_state import CascadeState, ClientState, ExitState
from apps.cascade.models import (
    CascadeAgent,
    CascadeRule,
    Exit,
    ExitKeyTrafficHourly,
    ExitTrafficHourly,
    LimitAction,
    RuleAction,
)
from apps.cascade.services.exit_usage import GIGABYTE, count_traffic, growth
from apps.cascade.services.problems import cascade_problems
from apps.cascade.tests.conftest import socks_exit
from apps.cascade.tests.exit_case import installed
from apps.keys.models import AccessKey, KeyStatus
from apps.notifications.events import Event
from apps.notifications.models import Notification
from apps.notifications.tests.factories import ChannelFactory
from apps.servers.models import Server
from apps.servers.tests.factories import ServerFactory
from apps.traffic.models import TrafficSource

pytestmark = pytest.mark.django_db

START = datetime(2026, 12, 20, 12, tzinfo=UTC)
ANN = Client(1, IPv4Address("10.8.1.2"))


@pytest.fixture
def oslo(server: Server) -> Exit:
    way = socks_exit("Oslo")
    rule = CascadeRule.objects.create(server=server, action=RuleAction.EXITS)
    rule.steps.create(exit=way)
    return way


@pytest.fixture
def agent(server: Server) -> CascadeAgent:
    return installed(server)


@pytest.fixture
def synced(monkeypatch: pytest.MonkeyPatch) -> list[int]:
    """The servers asked for a sync."""
    asked: list[int] = []
    monkeypatch.setattr("apps.cascade.services.exit_usage.request_sync", asked.extend)
    return asked


@pytest.fixture
def on(monkeypatch: pytest.MonkeyPatch) -> Callable[[date], None]:
    """Make it another day."""

    def on(day: date) -> None:
        monkeypatch.setattr(timezone, "localdate", lambda: day)

    return on


def reading(  # noqa: PLR0913  one reading of one exit
    way: Exit,
    out: int,
    back: int,
    minute: int = 0,
    *,
    started: int = 0,
    clients: tuple[tuple[Client, int, int], ...] | None = (),
) -> CascadeState:
    """`started` numbers the run of the agent; `clients` are the bytes of each both ways."""
    found = ExitState(
        number=way.pk,
        alive=True,
        udp=True,
        changed_at=None,
        checked_at=None,
        failures=0,
        bytes_out=out,
        bytes_in=back,
    )
    return CascadeState(
        START + timedelta(minutes=minute),
        guard=True,
        error="",
        entries=(),
        exits=(found,),
        rules=(),
        started=START + timedelta(seconds=started),
        clients=None
        if clients is None
        else tuple(ClientState(client, way.pk, sent, got) for client, sent, got in clients),
    )


def count(  # noqa: PLR0913  as `reading`
    agent: CascadeAgent,
    way: Exit,
    out: int,
    back: int,
    minute: int = 0,
    *,
    started: int = 0,
    clients: tuple[tuple[Client, int, int], ...] | None = (),
) -> None:
    """Read by the panel at noon of today, `minute` minutes later."""
    noon = timezone.make_aware(datetime.combine(timezone.localdate(), time(12)))
    state = reading(way, out, back, minute, started=started, clients=clients)
    count_traffic(agent, state, {way.pk: way.name}, noon + timedelta(minutes=minute))


def key_at(
    server: Server, address: str, *, source: str = "", status: KeyStatus = KeyStatus.ACTIVE
) -> AccessKey:
    return AccessKey.objects.create(
        source=source or server.instances.get().source,
        client_ip=address,
        public_key=f"{status} key of {address}",
        status=status,
    )


def key_bytes(key: AccessKey) -> list[tuple[int, int]]:
    rows = ExitKeyTrafficHourly.objects.filter(key=key).order_by("hour")
    return list(rows.values_list("bytes_out", "bytes_in"))


def test_each_reading_adds_what_is_new(agent: CascadeAgent, oslo: Exit) -> None:
    count(agent, oslo, 10, 20)
    count(agent, oslo, 15, 40, minute=1)
    count(agent, oslo, 15, 40, minute=2)
    assert oslo.used == 55


def test_a_counter_that_started_again_counts_from_zero(agent: CascadeAgent, oslo: Exit) -> None:
    count(agent, oslo, 100, 200)
    count(agent, oslo, 5, 7, minute=1)
    assert oslo.used == 312


def test_the_servers_of_an_exit_add_up(agent: CascadeAgent, oslo: Exit) -> None:
    count(agent, oslo, 10, 20)
    count(installed(ServerFactory()), oslo, 1, 2)
    assert oslo.used == 33


def test_an_exit_the_rules_left_is_not_counted(agent: CascadeAgent, oslo: Exit) -> None:
    count_traffic(agent, reading(oslo, 10, 20, clients=((ANN, 1, 2),)), {}, START)
    assert oslo.used == 0


def test_the_speed_is_of_the_busier_way(agent: CascadeAgent, oslo: Exit) -> None:
    assert growth(agent, reading(oslo, 0, 0))[oslo.pk].speed is None
    count(agent, oslo, 0, 0)
    found = growth(agent, reading(oslo, 750_000, 15_000_000, minute=1))[oslo.pk]
    assert found.speed == pytest.approx(2.0)


def test_the_traffic_is_kept_by_the_hour_and_the_way(agent: CascadeAgent, oslo: Exit) -> None:
    count(agent, oslo, 10, 20)
    count(agent, oslo, 15, 50, minute=59)
    count(agent, oslo, 16, 50, minute=60)

    rows = oslo.hours.order_by("hour").values_list("bytes_out", "bytes_in")
    assert list(rows) == [(15, 50), (1, 0)]


def test_the_traffic_of_a_key_on_an_exit(server: Server, agent: CascadeAgent, oslo: Exit) -> None:
    ann = key_at(server, "10.8.1.2")
    count(agent, oslo, 0, 0, clients=((ANN, 10, 100),))
    count(agent, oslo, 0, 0, minute=1, clients=((ANN, 25, 130),))

    assert key_bytes(ann) == [(25, 130)]


def test_only_the_key_that_has_the_address_now_gets_the_traffic(
    server: Server, agent: CascadeAgent, oslo: Exit
) -> None:
    gone = key_at(server, "10.8.1.2", status=KeyStatus.REVOKED)
    ann = key_at(server, "10.8.1.2")
    stranger = Client(1, IPv4Address("10.8.1.9"))
    count(agent, oslo, 0, 0, clients=((ANN, 1, 2), (stranger, 3, 4)))

    assert key_bytes(ann) == [(1, 2)] and not key_bytes(gone)
    assert ExitKeyTrafficHourly.objects.count() == 1


def test_the_clients_of_a_group_member_are_keys_of_the_leader(
    server: Server, agent: CascadeAgent, oslo: Exit
) -> None:
    ann = key_at(server, "10.8.1.2", source="leader")
    TrafficSource.objects.create(
        source=server.instances.get().source, key_source="leader", checked_at=START
    )
    count(agent, oslo, 0, 0, clients=((ANN, 1, 2),))

    assert key_bytes(ann) == [(1, 2)]


def test_an_agent_started_again_counts_from_zero(
    server: Server, agent: CascadeAgent, oslo: Exit
) -> None:
    ann = key_at(server, "10.8.1.2")
    count(agent, oslo, 10, 10, clients=((ANN, 10, 10),))
    # The new counters have already passed the old ones.
    count(agent, oslo, 30, 40, minute=1, started=50, clients=((ANN, 30, 40),))

    assert oslo.used == 90
    assert key_bytes(ann) == [(40, 50)]


def test_clients_the_agent_could_not_count_are_not_counted_twice(
    server: Server, agent: CascadeAgent, oslo: Exit
) -> None:
    ann = key_at(server, "10.8.1.2")
    count(agent, oslo, 0, 0, clients=((ANN, 10, 10),))
    count(agent, oslo, 0, 0, minute=1, clients=None)
    count(agent, oslo, 0, 0, minute=2, clients=((ANN, 12, 10),))

    assert key_bytes(ann) == [(12, 10)]


def test_a_reading_older_than_the_counted_one_adds_nothing(agent: CascadeAgent, oslo: Exit) -> None:
    count(agent, oslo, 10, 20, minute=1)
    count(agent, oslo, 5, 10)

    assert oslo.used == 30
    assert growth(agent, reading(oslo, 11, 20, minute=2))[oslo.pk].total == 1


def test_hours_older_than_two_months_go(server: Server, agent: CascadeAgent, oslo: Exit) -> None:
    ann = key_at(server, "10.8.1.2")
    old = START - timedelta(days=90)
    oslo.hours.create(hour=old, bytes_out=1)
    oslo.key_hours.create(key=ann, hour=old, bytes_out=1)
    count(agent, oslo, 1, 0, clients=((ANN, 1, 0),))

    assert oslo.hours.count() == oslo.key_hours.count() == 1


@pytest.mark.parametrize(
    ("today", "first", "start", "end"),
    [
        (date(2026, 12, 23), 1, date(2026, 12, 1), date(2027, 1, 1)),
        (date(2026, 12, 23), 23, date(2026, 12, 23), date(2027, 1, 23)),
        (date(2027, 1, 5), 28, date(2026, 12, 28), date(2027, 1, 28)),
        (date(2027, 3, 1), 28, date(2027, 2, 28), date(2027, 3, 28)),
    ],
    ids=["first", "today", "new-year", "february"],
)
def test_the_month_of_an_exit(
    on: Callable[[date], None], today: date, first: int, start: date, end: date
) -> None:
    on(today)
    way = Exit(limit_day=first)
    assert (way.period_start, way.period_end) == (start, end)


def test_a_new_month_starts_from_zero_and_old_days_go(
    agent: CascadeAgent, oslo: Exit, on: Callable[[date], None]
) -> None:
    on(date(2026, 10, 1))
    count(agent, oslo, 10, 0)
    on(date(2026, 12, 31))
    count(agent, oslo, 30, 0, minute=1)
    on(date(2027, 1, 1))
    assert oslo.used == 0
    count(agent, oslo, 35, 0, minute=2)
    assert oslo.used == 5
    hours = ExitTrafficHourly.objects.order_by("hour").values_list("hour", "bytes_out")
    days = [(timezone.localtime(hour).date(), sent) for hour, sent in hours]
    assert days == [(date(2026, 12, 31), 20), (date(2027, 1, 1), 5)]


def test_a_used_up_limit_switches_the_exit_off(
    agent: CascadeAgent, oslo: Exit, synced: list[int], on: Callable[[date], None]
) -> None:
    ChannelFactory(events=[Event.CASCADE_EXIT_LIMIT])
    on(date(2026, 12, 23))
    Exit.objects.filter(pk=oslo.pk).update(monthly_limit=GIGABYTE)
    count(agent, oslo, GIGABYTE - 1, 0)
    oslo.refresh_from_db()
    assert oslo.to_core().enabled and not synced and not cascade_problems()

    count(agent, oslo, GIGABYTE, 0, minute=1)
    count(agent, oslo, GIGABYTE + 5, 0, minute=2)

    assert not oslo.to_core().enabled
    assert synced == [agent.server_id]
    told = Notification.objects.get()
    assert told.data == {"exit": "Oslo", "limit_gb": 1.0, "until": "2027-01-01"}
    problem = cascade_problems()[0]
    assert problem.level == "warning" and "Oslo" in problem.text

    oslo.monthly_limit = 2 * GIGABYTE
    assert oslo.to_core().enabled
    oslo.monthly_limit = GIGABYTE
    on(date(2027, 1, 1))
    assert oslo.to_core().enabled


def test_a_limit_that_only_tells_keeps_the_exit(
    agent: CascadeAgent, oslo: Exit, synced: list[int]
) -> None:
    ChannelFactory(events=[Event.CASCADE_EXIT_LIMIT])
    limits = {"monthly_limit": GIGABYTE, "limit_action": LimitAction.NOTIFY}
    Exit.objects.filter(pk=oslo.pk).update(**limits)
    count(agent, oslo, GIGABYTE, 0)
    oslo.refresh_from_db()
    assert oslo.to_core().enabled
    assert not synced and not cascade_problems()
    assert Notification.objects.count() == 1
