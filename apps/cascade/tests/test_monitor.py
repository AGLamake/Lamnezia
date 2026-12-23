"""The cascade monitor: the state on the card, outages and files that differ from the panel."""

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import datetime, timedelta
from typing import Any

import pytest
from django.utils import timezone

from apps.cascade.models import CascadeAgent, CascadeRule, Exit, RuleAction, RuleExit
from apps.cascade.services.deployment import INSTALL_KIND, UPDATE_KIND
from apps.cascade.services.health import EntryHealth
from apps.cascade.services.monitor import BAD_STATE, STALE, CascadeMonitor
from apps.cascade.services.problems import cascade_problems
from apps.cascade.tests.conftest import socks_exit
from apps.cascade.tests.fake_server import CONFIG, STATE, FakeCascadeServer, entry, state
from apps.notifications.events import Event
from apps.notifications.models import Notification, Trouble
from apps.notifications.tests.factories import ChannelFactory
from apps.operations.models import Operation
from apps.protocols.tests.awg_case import OnCommit
from apps.servers.models import Server
from apps.ssh.errors import ErrorCode, SshConnectionError
from apps.ssh.services import RemoteHost

pytestmark = pytest.mark.django_db

INTERVAL = timedelta(seconds=60)
EVENTS = [
    Event.CASCADE_DOWN,
    Event.CASCADE_UP,
    Event.CASCADE_SETTINGS_DIFFER,
    Event.CASCADE_SETTINGS_MATCH,
    Event.CASCADE_EXIT_DOWN,
    Event.CASCADE_EXIT_UP,
]


@pytest.fixture
def agent(server: Server, run: Callable[..., Operation]) -> CascadeAgent:
    ChannelFactory(events=EVENTS)
    run(INSTALL_KIND)
    return CascadeAgent.objects.get(server=server)


@pytest.fixture
def poll(
    agent: CascadeAgent,
    cascade_fake: FakeCascadeServer,
    django_capture_on_commit_callbacks: OnCommit,
) -> Callable[..., CascadeAgent]:
    """One reading; `later` moves the clock, `silent` makes the server not answer."""

    def poll(*, later: timedelta = timedelta(), silent: bool = False) -> CascadeAgent:
        @contextmanager
        def connect(_server: Server) -> Iterator[RemoteHost]:
            if silent:
                raise SshConnectionError(ErrorCode.CONNECTION_TIMEOUT)
            yield cascade_fake.host()

        def clock() -> datetime:
            return timezone.now() + later

        with django_capture_on_commit_callbacks(execute=True):
            CascadeMonitor(INTERVAL, connect, clock).poll(CascadeAgent.objects.get(pk=agent.pk))
        return CascadeAgent.objects.get(pk=agent.pk)

    return poll


def told() -> list[str]:
    return list(Notification.objects.order_by("pk").values_list("event", flat=True))


def test_a_reading_is_kept_for_the_card(poll: Callable[..., CascadeAgent]) -> None:
    read = poll()

    assert read.state is not None and read.state.works
    assert read.state.entries == (EntryHealth("amnezia-awg2", attached=True),)
    assert read.read_at and not read.read_error and not read.mismatch
    assert not told() and not cascade_problems()


def test_a_container_not_attached_needs_attention(
    cascade_fake: FakeCascadeServer, poll: Callable[..., CascadeAgent]
) -> None:
    cascade_fake.files[STATE] = state(entries=[entry(1, attached=False, error="no container")])

    read = poll()

    assert read.state is not None and not read.state.works
    assert [problem.level for problem in cascade_problems()] == ["danger"]


def test_an_outage_is_told_once_and_so_is_its_end(
    cascade_fake: FakeCascadeServer, poll: Callable[..., CascadeAgent]
) -> None:
    poll()
    poll(silent=True)
    assert not told()

    poll(silent=True, later=3 * INTERVAL)
    assert poll(silent=True, later=4 * INTERVAL).read_error == ErrorCode.CONNECTION_TIMEOUT
    assert told() == [Event.CASCADE_DOWN]

    assert poll().read_error == ""
    assert told() == [Event.CASCADE_DOWN, Event.CASCADE_UP]


@pytest.mark.parametrize(
    ("content", "code"),
    [
        (b"{", BAD_STATE),
        (b"\xff\xfe", BAD_STATE),
        (state(at=timezone.now() - timedelta(days=1)), STALE),
    ],
    ids=["cut", "not text", "old"],
)
def test_a_state_not_to_trust_is_a_failed_reading(
    cascade_fake: FakeCascadeServer,
    poll: Callable[..., CascadeAgent],
    content: bytes,
    code: str,
) -> None:
    cascade_fake.files[STATE] = content

    assert poll().read_error == code


def test_a_changed_config_is_found_and_written_again(
    cascade_fake: FakeCascadeServer, poll: Callable[..., CascadeAgent]
) -> None:
    wanted = cascade_fake.files[CONFIG]
    cascade_fake.files[CONFIG] = b"{}"
    cascade_fake.files[STATE] = state(entries=[entry(1)])

    broken = poll()

    assert broken.settings_mismatch.changed == ("config.json",)
    assert cascade_fake.files[CONFIG] == wanted  # the sync ran at once
    assert Operation.objects.filter(kind=UPDATE_KIND).count() == 1
    assert not poll().mismatch
    assert told() == [Event.CASCADE_SETTINGS_DIFFER, Event.CASCADE_SETTINGS_MATCH]


def test_a_mismatch_that_stays_is_not_written_every_minute(
    cascade_fake: FakeCascadeServer, poll: Callable[..., CascadeAgent]
) -> None:
    for _ in range(3):
        cascade_fake.files[CONFIG] = b"{}"
        cascade_fake.files[STATE] = state(entries=[entry(1)])
        read = poll()

    assert Operation.objects.filter(kind=UPDATE_KIND).count() == 1
    assert read.mismatch_stays
    assert [problem.level for problem in cascade_problems()] == ["warning"]
    assert told() == [Event.CASCADE_SETTINGS_DIFFER]


def test_a_state_older_than_the_last_update_judges_nothing(
    agent: CascadeAgent, cascade_fake: FakeCascadeServer, poll: Callable[..., CascadeAgent]
) -> None:
    cascade_fake.files[CONFIG] = b"{}"
    cascade_fake.files[STATE] = state(at=timezone.now() - timedelta(seconds=30))

    assert not poll().mismatch


def test_a_cascade_removed_while_it_was_read_is_left_alone(
    agent: CascadeAgent, cascade_fake: FakeCascadeServer
) -> None:
    @contextmanager
    def connect(_server: Server) -> Iterator[RemoteHost]:
        yield cascade_fake.host()
        CascadeAgent.objects.filter(pk=agent.pk).delete()

    CascadeMonitor(INTERVAL, connect).poll(agent)

    assert not CascadeAgent.objects.exists()


def test_removing_the_agent_forgets_its_outage(
    agent: CascadeAgent, poll: Callable[..., CascadeAgent]
) -> None:
    poll(silent=True, later=3 * INTERVAL)
    assert Trouble.objects.exists()

    agent.delete()

    assert not Trouble.objects.exists()


@pytest.fixture
def oslo(server: Server, agent: CascadeAgent) -> Exit:
    """An exit a rule of the server uses."""
    way = socks_exit("Oslo")
    rule = CascadeRule.objects.create(server=server, action=RuleAction.EXITS)
    RuleExit.objects.create(rule=rule, exit=way)
    return way


def exit_state(way: Exit, *, alive: bool, failures: int = 0, **fields: Any) -> bytes:
    times = {"changed_at": None, "checked_at": None}
    found = {"number": way.pk, "alive": alive, "udp": alive, "failures": failures, **times}
    return state(exits=[{**found, "bytes_out": 0, "bytes_in": 0, **fields}])


def test_a_failed_exit_is_told_once_and_so_is_its_return(
    cascade_fake: FakeCascadeServer, poll: Callable[..., CascadeAgent], oslo: Exit
) -> None:
    cascade_fake.files[STATE] = exit_state(oslo, alive=False, failures=1)
    poll()
    assert not told() and not cascade_problems()

    cascade_fake.files[STATE] = exit_state(oslo, alive=False, failures=3)
    poll()
    poll()
    assert told() == [Event.CASCADE_EXIT_DOWN]
    assert "Oslo" in Notification.objects.get().data["exit"]
    assert [problem.level for problem in cascade_problems()] == ["warning"]

    cascade_fake.files[STATE] = exit_state(oslo, alive=True)
    poll()
    poll()
    assert told() == [Event.CASCADE_EXIT_DOWN, Event.CASCADE_EXIT_UP]
    assert not Trouble.objects.exists()


def test_a_failed_exit_the_rules_drop_is_forgotten(
    cascade_fake: FakeCascadeServer, poll: Callable[..., CascadeAgent], oslo: Exit
) -> None:
    cascade_fake.files[STATE] = exit_state(oslo, alive=False, failures=3)
    poll()
    CascadeRule.objects.all().delete()
    poll()
    assert told() == [Event.CASCADE_EXIT_DOWN]
    assert not Trouble.objects.exists()


def test_a_reading_counts_the_traffic_once(
    cascade_fake: FakeCascadeServer, poll: Callable[..., CascadeAgent], oslo: Exit
) -> None:
    cascade_fake.files[STATE] = exit_state(oslo, alive=True, bytes_out=10, bytes_in=20)
    poll()
    read = poll()
    assert oslo.used == 30
    assert str(oslo.pk) in read.exit_counters["exits"]
