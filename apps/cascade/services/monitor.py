"""Cascade monitoring: the agent state read over SSH, kept with the agent, and its notifications.

A state the panel cannot read for two intervals is reported once per outage, with a pair when it
is read again. The files on the server are compared with those the panel wrote over the same
connection (services/mismatch.py): a new mismatch drops the synced digest, and a sync writes the
files again at once. A mismatch is told once when it shows and once when it is over. So is an exit
of the rules that stops working.
"""

import logging
from collections.abc import Callable, Iterable, Mapping
from contextlib import AbstractContextManager
from dataclasses import dataclass
from datetime import datetime, timedelta

from django.db import transaction
from django.utils import timezone

from amnezia_core.cascade_state import CascadeState
from amnezia_core.errors import CascadeFormatError
from apps.cascade.errors import CascadeError
from apps.cascade.models import CascadeAgent, Exit
from apps.cascade.services.config import ENTRY_NUMBERS, CascadePlan
from apps.cascade.services.container import file_sums, read_state
from apps.cascade.services.deployment import sync_agents
from apps.cascade.services.exit_usage import count_traffic, growth
from apps.cascade.services.health import CascadeHealth, ExitHealth
from apps.cascade.services.image import NAME
from apps.cascade.services.mismatch import CascadeMismatch
from apps.notifications.events import Event
from apps.notifications.services.trouble import (
    forget_trouble,
    open_troubles,
    report_recovery,
    report_trouble,
)
from apps.servers.models import Server
from apps.servers.services.connection import connect
from apps.ssh.errors import SshError
from apps.ssh.services import RemoteHost

logger = logging.getLogger(__name__)

Connect = Callable[[Server], AbstractContextManager[RemoteHost]]

# Reading errors besides the SSH codes.
BAD_STATE = "bad_state"
STALE = "stale"

_CONTAINERS = {number: container for container, number in ENTRY_NUMBERS.items()}


@dataclass(frozen=True)
class Reading:
    """The agent state and the sums of its files, read after the state."""

    state: CascadeState
    sums: Mapping[str, str]


class StateUnreadableError(Exception):
    """The agent answered, but its state is not one to trust: `code` says why."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


class CascadeMonitor:
    """Reads the agent state of one server; `interval` is how often the beat asks."""

    def __init__(
        self,
        interval: timedelta,
        connect: Connect = connect,
        clock: Callable[[], datetime] = timezone.now,
    ) -> None:
        self._interval = interval
        self._connect = connect
        self._clock = clock

    def poll(self, agent: CascadeAgent) -> None:
        try:
            reading = self._read(agent.server)
        except SshError as error:
            self._failed(agent, str(error.code))
        except StateUnreadableError as error:
            self._failed(agent, error.code)
        else:
            self._record(agent, reading)

    def _read(self, server: Server) -> Reading:
        with self._connect(server) as host:
            shell = host.container(NAME)
            try:
                state = read_state(shell)
            except CascadeFormatError as error:
                raise StateUnreadableError(BAD_STATE) from error
            # The agent writes every few seconds: an old file means it stopped.
            if self._clock() - state.updated_at > 2 * self._interval:
                raise StateUnreadableError(STALE)
            return Reading(state, file_sums(shell))

    def _record(self, agent: CascadeAgent, reading: Reading) -> None:
        # An update may have finished while the server was read, or the cascade was removed.
        if not CascadeAgent.objects.filter(pk=agent.pk).exists():
            return
        agent.refresh_from_db(fields=["synced", "synced_at", "mismatch", "exit_counters"])
        troubles = CascadeTroubles(agent)
        troubles.answers()
        exits = Exit.objects.filter(rules__server=agent.server).values_list("pk", "name")
        names = dict(exits)
        speeds = {number: item.speed for number, item in growth(agent, reading.state).items()}
        health = CascadeHealth.of(reading.state, _CONTAINERS, names, speeds)
        troubles.exits(health.exits, self._clock())
        agent.health = health.to_dict()
        agent.read_at, agent.read_error = self._clock(), ""
        compared = _compare(agent, reading, troubles)
        with transaction.atomic():
            count_traffic(agent, reading.state, names)
            fields = ["health", "read_at", "read_error", "exit_counters"]
            agent.save(update_fields=[*fields, *compared])
        if "synced" in compared:
            # A new mismatch is written over now, not at the next sync of the minute.
            sync_agents([agent.server_id])

    def _failed(self, agent: CascadeAgent, code: str) -> None:
        logger.warning("cascade %s state not read: %s", agent.server.name, code)
        if not CascadeAgent.objects.filter(pk=agent.pk).update(read_error=code):
            return
        last = agent.read_at or agent.installed_at
        if last is not None and self._clock() - last > 2 * self._interval:
            CascadeTroubles(agent).silent()


def _compare(agent: CascadeAgent, reading: Reading, troubles: "CascadeTroubles") -> list[str]:
    """Set the mismatch of the reading on `agent` and return the fields it changed.

    A mismatch the agent did not have drops `synced`, so the next sync writes the files again.
    The same mismatch after that is left to the card: a server that keeps it is not updated
    every minute. The files are not judged while an update is due, or was finished after the
    agent wrote the state.
    """
    try:
        plan = CascadePlan.of(agent.server)
    except CascadeError:
        return []
    written = agent.synced_at
    if plan.digest != agent.synced or (written and reading.state.updated_at < written):
        return []
    found = CascadeMismatch.of(plan.files, reading.sums)
    if not found:
        troubles.settings_match()
    else:
        troubles.settings_differ()
    changed = ["mismatch"]
    if found and found != agent.settings_mismatch:
        logger.warning("cascade %s differs from what the panel wrote", agent.server.name)
        agent.synced = ""
        changed.append("synced")
    agent.mismatch = found.to_dict()
    return changed


class CascadeTroubles:
    """The notifications of one agent; each trouble is told once, and once when it is over."""

    def __init__(self, agent: CascadeAgent) -> None:
        self._server_id = agent.server_id
        self._data = {"server": agent.server.name, "host": agent.server.host}
        self._last_seen = agent.read_at.isoformat() if agent.read_at else ""

    def silent(self) -> None:
        """The key holds the last reading, which changes only after a new one."""
        report_trouble(
            Event.CASCADE_DOWN,
            {**self._data, "last_seen": self._last_seen},
            key=f"{Event.CASCADE_DOWN}:{self._server_id}:{self._last_seen or 'never'}",
        )

    def answers(self) -> None:
        for moment, key in self._open(Event.CASCADE_DOWN):
            last_seen = "" if moment == "never" else moment
            report_recovery(
                key,
                Event.CASCADE_UP,
                {**self._data, "last_seen": last_seen},
                key=f"{Event.CASCADE_UP}:{self._server_id}:{moment}",
            )

    def settings_differ(self) -> None:
        """Another difference while one goes on is not told again."""
        if self._open(Event.CASCADE_SETTINGS_DIFFER):
            return
        key = f"{Event.CASCADE_SETTINGS_DIFFER}:{self._server_id}:{self._last_seen}"
        report_trouble(Event.CASCADE_SETTINGS_DIFFER, self._data, key=key)

    def settings_match(self) -> None:
        for moment, key in self._open(Event.CASCADE_SETTINGS_DIFFER):
            report_recovery(
                key,
                Event.CASCADE_SETTINGS_MATCH,
                self._data,
                key=f"{Event.CASCADE_SETTINGS_MATCH}:{self._server_id}:{moment}",
            )

    def exits(self, found: Iterable[ExitHealth], now: datetime) -> None:
        """Tell the exits that stopped or started working by the reading made `now`. An exit the
        rules use no more is forgotten."""
        ways = {way.number: way for way in found}
        failing = set()
        for started, key in self._open(Event.CASCADE_EXIT_DOWN):
            number, _sep, since = started.partition(":")
            way = ways.get(int(number))
            failing.add(int(number))
            if way is None:
                forget_trouble(key)
            elif way.alive:
                report_recovery(
                    key,
                    Event.CASCADE_EXIT_UP,
                    {**self._data, "exit": way.name, "since": since},
                    key=f"{Event.CASCADE_EXIT_UP}:{self._server_id}:{started}",
                )
        for way in ways.values():
            if way.down and way.number not in failing:
                since = now.isoformat()
                report_trouble(
                    Event.CASCADE_EXIT_DOWN,
                    {**self._data, "exit": way.name, "since": since},
                    key=f"{Event.CASCADE_EXIT_DOWN}:{self._server_id}:{way.number}:{since}",
                )

    def _open(self, event: Event) -> list[tuple[str, str]]:
        """The moment each open trouble of the kind started with, and its key."""
        prefix = f"{event}:{self._server_id}:"
        return [(key.removeprefix(prefix), key) for key in open_troubles(prefix)]
