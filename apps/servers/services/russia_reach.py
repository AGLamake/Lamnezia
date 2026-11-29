"""Blocks from Russia: rounds of checks from the probe points and the verdict they lead to.

The probe points are the servers marked as such and the servers with a relay installed. A round
runs the script of russia_probe.py on every point over SSH. A point counts in the round only when
it reached the control abroad; a server is judged only when the panel itself sees it online, so
a failing point or a server down for everyone is never taken for a block. A server is blocked
when every counted point heard nothing from it, its ports are unreachable when it answered but
some TCP port of a protocol answered no point. The verdict changes after `ROUNDS` rounds in a row
with the same outcome, and back the same way. Without probe points the verdict is unknown.
"""

import logging
from collections.abc import Callable, Iterable, Sequence
from contextlib import AbstractContextManager
from dataclasses import dataclass
from datetime import datetime

from django.db import transaction
from django.db.models import Q, QuerySet
from django.utils import timezone

from apps.notifications.events import Event
from apps.notifications.services.delivery import emit
from apps.protocols.services.installation import used_ports
from apps.protocols.services.installer import installers
from apps.servers.models import RussiaBlock, RussiaReach, RussiaReachState, Server
from apps.servers.services.connection import connect
from apps.servers.services.russia_probe import PointReading, ProbeTarget, TargetResult, script
from apps.ssh.errors import SshError
from apps.ssh.services import RemoteHost

logger = logging.getLogger(__name__)

ROUNDS = 3
# The spells the server card lists.
CARD_SPELLS = 5
_SPELLS = (RussiaReach.BLOCKED, RussiaReach.PORT)

Connect = Callable[[Server], AbstractContextManager[RemoteHost]]


def probe_points() -> QuerySet[Server]:
    """Servers that check the others from Russia: marked ones and those with a relay."""
    return Server.objects.filter(
        Q(russia_probe=True) | Q(relay_role__installed_at__isnull=False)
    ).distinct()


def tcp_ports(server: Server) -> tuple[int, ...]:
    """The SSH port and the TCP ports of the protocols and services the panel knows."""
    ports = {server.port}
    ports.update(port for port, transport in used_ports(server) if transport == "tcp")
    for service in server.services.all():
        installer = installers.find(service.container)
        if installer and service.port:
            published = installer.ports_of(service.port, {})
            ports.update(port for port, transport in published if transport == "tcp")
    return tuple(sorted(ports))


@dataclass(frozen=True)
class Outcome:
    """What the counted points of a round saw of a server together."""

    status: RussiaReach
    ports: tuple[int, ...] = ()


def judge(results: Sequence[TargetResult]) -> Outcome:
    """Blocked when no point heard anything; ports when every point that heard missed them."""
    heard = [result for result in results if not result.silent]
    if not heard:
        return Outcome(RussiaReach.BLOCKED)
    closed = frozenset.intersection(*(result.closed for result in heard))
    if closed:
        return Outcome(RussiaReach.PORT, tuple(sorted(closed)))
    return Outcome(RussiaReach.REACHABLE)


class RussiaRound:
    """One round: every point checks every other server, then each verdict takes the outcome."""

    def __init__(
        self, connect: Connect = connect, clock: Callable[[], datetime] = timezone.now
    ) -> None:
        self._connect = connect
        self._clock = clock

    def run(self) -> int:
        """The number of points that counted in the round."""
        points = list(probe_points())
        targets = list(
            Server.objects.exclude(pk__in=[point.pk for point in points]).select_related(
                "latest_sample"
            )
        )
        now = self._clock()
        if not points:
            for server in targets:
                ReachWatch(server).unknown(now)
            return 0
        probes = self._probes(targets)
        readings = {
            point.name: reading
            for point in points
            if (reading := self._read(point, probes.values())) is not None
        }
        for server in targets:
            key = str(server.pk)
            results = [
                reading.results[key] for reading in readings.values() if key in reading.results
            ]
            # A server down for the panel too is an outage, not a block.
            if key in probes and results and server.online is True:
                names = [name for name, reading in readings.items() if key in reading.results]
                ReachWatch(server).record(judge(results), names, now)
        return len(readings)

    def _probes(self, targets: Iterable[Server]) -> dict[str, ProbeTarget]:
        probes = {}
        for server in targets:
            try:
                probes[str(server.pk)] = ProbeTarget(str(server.pk), server.host, tcp_ports(server))
            except ValueError:
                logger.warning(
                    "server %s has an address the probe points cannot check", server.name
                )
        return probes

    def _read(self, point: Server, targets: Iterable[ProbeTarget]) -> PointReading | None:
        """The reading of a point that reached the control abroad; None otherwise."""
        try:
            with self._connect(point) as host:
                reading = PointReading.parse(host.run(script(targets)))
        except SshError as error:
            logger.warning("probe point %s did not answer: %s", point.name, error.code)
            return None
        if not reading.control:
            logger.warning("probe point %s reached no control abroad: not counted", point.name)
            return None
        return reading


class ReachWatch:
    """Keeps the verdict on a server, its run of rounds and its spells of blocks."""

    def __init__(self, server: Server) -> None:
        self._server = server
        self._state, _ = RussiaReachState.objects.get_or_create(server=server)

    @transaction.atomic
    def record(self, outcome: Outcome, points: list[str], now: datetime) -> None:
        state = self._state
        if outcome.status == state.run_outcome:
            state.run_length = min(state.run_length + 1, ROUNDS)
        else:
            state.run_outcome, state.run_length, state.run_since = outcome.status, 1, now
        state.checked_at, state.points = now, points
        if state.run_length >= ROUNDS:
            if outcome.status != state.status:
                self._change(outcome)
            elif outcome.status == RussiaReach.PORT and list(outcome.ports) != state.ports:
                state.ports = list(outcome.ports)
                self._open().update(ports=state.ports)
        state.save()

    @transaction.atomic
    def unknown(self, now: datetime) -> None:
        """No probe point left: nothing tells how the spell going on ends."""
        state = self._state
        if state.status != RussiaReach.UNKNOWN:
            self._open().update(ended_at=now)
            state.status, state.since, state.ports = RussiaReach.UNKNOWN, now, []
        state.run_outcome, state.run_length, state.run_since, state.points = "", 0, None, []
        state.save()

    def _change(self, outcome: Outcome) -> None:
        state = self._state
        since = state.run_since
        assert since is not None
        spell = self._open().first()
        if spell is not None:
            spell.ended_at = since
            spell.save(update_fields=["ended_at"])
            if spell.kind == RussiaReach.BLOCKED:
                self._tell_unblocked(spell, since)
        if outcome.status in _SPELLS:
            RussiaBlock.objects.create(
                server=self._server,
                kind=outcome.status,
                ports=list(outcome.ports),
                started_at=since,
            )
        if outcome.status == RussiaReach.BLOCKED:
            self._tell_blocked(since)
        state.status, state.since, state.ports = outcome.status, since, list(outcome.ports)

    def _open(self) -> QuerySet[RussiaBlock]:
        return RussiaBlock.objects.filter(server=self._server, ended_at=None)

    def _tell_blocked(self, since: datetime) -> None:
        server = self._server
        repeats = server.russia_blocks.filter(kind=RussiaReach.BLOCKED).count()
        emit(
            Event.RUSSIA_BLOCKED,
            {
                "server": server.name,
                "host": server.host,
                "since": since.isoformat(),
                "repeats": repeats,
            },
            key=f"{Event.RUSSIA_BLOCKED}:{server.pk}:{since.isoformat()}",
        )

    def _tell_unblocked(self, spell: RussiaBlock, until: datetime) -> None:
        server = self._server
        emit(
            Event.RUSSIA_UNBLOCKED,
            {
                "server": server.name,
                "host": server.host,
                "since": spell.started_at.isoformat(),
                "until": until.isoformat(),
            },
            key=f"{Event.RUSSIA_UNBLOCKED}:{server.pk}:{spell.started_at.isoformat()}",
        )


@dataclass(frozen=True)
class ReachCard:
    """What the server card shows: the verdict, the latest spells and how many blocks there were.

    `point` tells the server is a probe point itself and is not checked; `points` that any
    probe point exists, so an unknown verdict says what to set up.
    """

    point: bool
    points: bool
    state: RussiaReachState | None
    spells: list[RussiaBlock]
    repeats: int

    @classmethod
    def of(cls, server: Server) -> "ReachCard":
        points = probe_points()
        return cls(
            point=points.filter(pk=server.pk).exists(),
            points=points.exists(),
            state=RussiaReachState.objects.filter(server=server).first(),
            spells=list(server.russia_blocks.all()[:CARD_SPELLS]),
            repeats=server.russia_blocks.filter(kind=RussiaReach.BLOCKED).count(),
        )

    @property
    def status(self) -> RussiaReach:
        return RussiaReach(self.state.status) if self.state else RussiaReach.UNKNOWN
