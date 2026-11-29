from datetime import datetime, timedelta

import pytest
from django.test import Client
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import Role
from apps.accounts.tests.factories import UserFactory
from apps.notifications.events import Event
from apps.notifications.models import Notification
from apps.notifications.tests.factories import ChannelFactory
from apps.relays.models import Relay
from apps.servers import tasks
from apps.servers.forms import ServerForm
from apps.servers.models import RussiaBlock, RussiaReach, RussiaReachState, Server, ServerSample
from apps.servers.services.russia_probe import PointReading, ProbeTarget, script
from apps.servers.services.russia_reach import ROUNDS, ReachCard, RussiaRound, tcp_ports
from apps.servers.tests.factories import ServerFactory
from apps.servers.tests.fake_probe_point import FakePoint, FakePoints

pytestmark = pytest.mark.django_db

ROUND = timedelta(minutes=5)
HOST = "198.51.100.7"


@pytest.fixture(autouse=True)
def channel() -> None:
    ChannelFactory(events=[Event.RUSSIA_BLOCKED, Event.RUSSIA_UNBLOCKED])


def online(server: Server) -> Server:
    """A server the panel's own monitor has just heard from."""
    now = timezone.now()
    server.latest_sample = ServerSample.objects.create(server=server, at=now)
    server.last_seen_at = now
    server.save()
    return server


class Rounds:
    """Rounds five minutes apart from the points of `points`."""

    def __init__(self) -> None:
        self.points = FakePoints()
        self.at = timezone.now() - timedelta(days=1)

    def point(self, name: str = "Moscow", **network: object) -> FakePoint:
        server = online(ServerFactory(name=name, russia_probe=True))
        return self.points.add(server, **network)

    def run(self, count: int = 1) -> None:
        for _ in range(count):
            self.at += ROUND
            RussiaRound(self.points.connect, clock=self.now).run()

    def now(self) -> datetime:
        return self.at


@pytest.fixture
def rounds() -> Rounds:
    return Rounds()


@pytest.fixture
def server() -> Server:
    return online(ServerFactory(name="Germany", host=HOST, port=2222))


def state(server: Server) -> RussiaReachState:
    return RussiaReachState.objects.get(server=server)


def events() -> list[str]:
    return [n.event for n in Notification.objects.order_by("created_at", "pk")]


class TestScript:
    def test_every_target_is_checked_with_its_ports_after_the_controls(self) -> None:
        text = script([ProbeTarget("7", HOST, (22, 443))])

        assert "check control 1.1.1.1 443 &" in text
        assert f"check 7 {HOST} 22 443 &" in text
        assert text.endswith("wait\n")

    @pytest.mark.parametrize("host", ["1.2.3.4; reboot", "$(id)", "a b", ""])
    def test_an_address_that_is_not_one_is_refused(self, host: str) -> None:
        with pytest.raises(ValueError):
            ProbeTarget("7", host, (22,))

    def test_a_target_without_ports_is_refused(self) -> None:
        with pytest.raises(ValueError):
            ProbeTarget("7", HOST, ())

    def test_the_reading_tells_the_control_and_each_port(self) -> None:
        reading = PointReading.parse(
            "control ping fail\ncontrol tcp 443 ok\n7 ping ok\n7 tcp 22 ok\n7 tcp 443 fail\njunk\n"
        )

        assert reading.control
        assert reading.results["7"].ping
        assert reading.results["7"].closed == {443}
        assert not reading.results["7"].silent

    def test_a_point_that_reached_no_control_says_so(self) -> None:
        assert not PointReading.parse("control ping fail\ncontrol tcp 443 fail\n").control


def test_the_ssh_port_and_the_tcp_ports_of_the_protocols_are_checked(server: Server) -> None:
    server.containers = [
        {"name": "amnezia-xray", "port": 443, "transport": "tcp"},
        {"name": "amnezia-awg2", "port": 51820, "transport": "udp"},
    ]
    server.save()

    assert tcp_ports(server) == (443, 2222)


class TestBlock:
    def test_a_server_no_point_reaches_is_blocked_after_three_rounds(
        self, rounds: Rounds, server: Server
    ) -> None:
        rounds.point(blocked={HOST})

        rounds.run(ROUNDS - 1)
        assert state(server).status == RussiaReach.UNKNOWN
        rounds.run()

        current = state(server)
        assert current.status == RussiaReach.BLOCKED
        assert current.since == rounds.at - (ROUNDS - 1) * ROUND
        [spell] = RussiaBlock.objects.all()
        assert spell.kind == RussiaReach.BLOCKED
        assert spell.ended_at is None
        assert events() == ["russia_blocked"]

    def test_the_block_is_lifted_after_three_good_rounds(
        self, rounds: Rounds, server: Server
    ) -> None:
        point = rounds.point(blocked={HOST})
        rounds.run(ROUNDS)
        point.blocked.clear()

        rounds.run(ROUNDS - 1)
        assert state(server).status == RussiaReach.BLOCKED
        rounds.run()

        assert state(server).status == RussiaReach.REACHABLE
        [spell] = RussiaBlock.objects.all()
        assert spell.ended_at == rounds.at - (ROUNDS - 1) * ROUND
        assert events() == ["russia_blocked", "russia_unblocked"]

    def test_one_good_round_breaks_the_run(self, rounds: Rounds, server: Server) -> None:
        point = rounds.point(blocked={HOST})
        rounds.run(ROUNDS - 1)
        point.blocked.clear()
        rounds.run()
        point.blocked.add(HOST)
        rounds.run(ROUNDS - 1)

        assert state(server).status == RussiaReach.UNKNOWN
        assert state(server).run_length == ROUNDS - 1
        assert events() == []

    def test_a_block_counts_only_when_every_point_misses_the_server(
        self, rounds: Rounds, server: Server
    ) -> None:
        rounds.point("Moscow", blocked={HOST})
        rounds.point("Petersburg")

        rounds.run(ROUNDS)

        assert state(server).status == RussiaReach.REACHABLE
        assert state(server).points == ["Moscow", "Petersburg"]

    def test_repeats_are_counted_and_told(self, rounds: Rounds, server: Server) -> None:
        point = rounds.point(blocked={HOST})
        for _ in range(2):
            point.blocked.add(HOST)
            rounds.run(ROUNDS)
            point.blocked.clear()
            rounds.run(ROUNDS)

        assert RussiaBlock.objects.filter(kind=RussiaReach.BLOCKED).count() == 2
        last = Notification.objects.filter(event=Event.RUSSIA_BLOCKED).order_by("pk").last()
        assert last is not None
        assert last.data["repeats"] == 2
        assert ReachCard.of(server).repeats == 2


class TestControls:
    def test_a_point_that_reaches_nothing_abroad_does_not_count(
        self, rounds: Rounds, server: Server
    ) -> None:
        rounds.point(blocked={HOST}, abroad=False)

        rounds.run(ROUNDS * 2)

        assert not RussiaReachState.objects.filter(server=server).exists()
        assert events() == []

    def test_a_point_the_panel_cannot_log_in_to_does_not_count(
        self, rounds: Rounds, server: Server
    ) -> None:
        rounds.point(down=True)

        rounds.run(ROUNDS * 2)

        assert not RussiaReachState.objects.filter(server=server).exists()

    def test_a_server_down_for_the_panel_too_is_not_blocked(self, rounds: Rounds) -> None:
        down = ServerFactory(name="Down", host=HOST)
        rounds.point(blocked={HOST})

        rounds.run(ROUNDS * 2)

        assert not RussiaReachState.objects.filter(server=down).exists()
        assert events() == []

    def test_a_failing_point_neither_breaks_nor_extends_the_run(
        self, rounds: Rounds, server: Server
    ) -> None:
        point = rounds.point(blocked={HOST})
        rounds.run(ROUNDS - 1)
        point.abroad = False
        rounds.run(ROUNDS)
        point.abroad = True
        rounds.run()

        assert state(server).status == RussiaReach.BLOCKED


class TestPorts:
    def test_a_port_no_point_reaches_is_told_apart_from_a_block(
        self, rounds: Rounds, server: Server
    ) -> None:
        server.containers = [{"name": "amnezia-xray", "port": 443, "transport": "tcp"}]
        server.save()
        rounds.point(closed={HOST: {443}})

        rounds.run(ROUNDS)

        current = state(server)
        assert current.status == RussiaReach.PORT
        assert current.ports == [443]
        [spell] = RussiaBlock.objects.all()
        assert (spell.kind, spell.ports) == (RussiaReach.PORT, [443])
        assert events() == []

    def test_a_port_one_point_reaches_is_not_closed(self, rounds: Rounds, server: Server) -> None:
        server.containers = [{"name": "amnezia-xray", "port": 443, "transport": "tcp"}]
        server.save()
        rounds.point("Moscow", closed={HOST: {443}})
        rounds.point("Petersburg")

        rounds.run(ROUNDS)

        assert state(server).status == RussiaReach.REACHABLE


class TestPoints:
    def test_without_points_the_verdict_is_unknown_and_a_spell_ends(
        self, rounds: Rounds, server: Server
    ) -> None:
        rounds.point(blocked={HOST})
        rounds.run(ROUNDS)
        Server.objects.filter(russia_probe=True).update(russia_probe=False)

        rounds.run()

        assert state(server).status == RussiaReach.UNKNOWN
        assert RussiaBlock.objects.get().ended_at == rounds.at
        assert events() == ["russia_blocked"]

    def test_a_relay_is_a_point_and_is_not_checked(self, rounds: Rounds, server: Server) -> None:
        relay = online(ServerFactory(name="Relay"))
        Relay.objects.create(server=relay, installed_at=timezone.now())
        point = rounds.points.add(relay)

        rounds.run()

        assert state(server).points == ["Relay"]
        assert f" {HOST} " in point.scripts_run[0]
        assert not RussiaReachState.objects.filter(server=relay).exists()
        assert ReachCard.of(relay).point


def test_the_task_runs_a_round_from_the_points(
    monkeypatch: pytest.MonkeyPatch, server: Server
) -> None:
    points = FakePoints()
    points.add(online(ServerFactory(name="Moscow", russia_probe=True)))
    monkeypatch.setattr(
        tasks, "RussiaRound", lambda: RussiaRound(points.connect, clock=timezone.now)
    )

    assert tasks.check_russia() == 1
    assert state(server).status == RussiaReach.UNKNOWN
    assert state(server).run_outcome == RussiaReach.REACHABLE


class TestCard:
    @pytest.fixture
    def admin(self, client: Client) -> Client:
        client.force_login(UserFactory(role=Role.ADMIN))
        return client

    def page(self, client: Client, server: Server) -> str:
        return client.get(reverse("servers:detail", args=[server.pk])).content.decode()

    def test_without_points_the_card_says_what_to_set_up(
        self, admin: Client, server: Server
    ) -> None:
        assert "No probe point" in self.page(admin, server)

    def test_a_block_shows_its_start_and_the_history(
        self, admin: Client, rounds: Rounds, server: Server
    ) -> None:
        rounds.point(blocked={HOST})
        rounds.run(ROUNDS)

        page = self.page(admin, server)

        assert "blocked from Russia" in page
        assert "Blocked 1 time" in page

    def test_the_form_marks_a_probe_point(self, server: Server) -> None:
        assert "russia_probe" in ServerForm(instance=server).fields
