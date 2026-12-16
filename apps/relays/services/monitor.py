"""Relay monitoring: the agent state read over SSH, kept with the relay, and its notifications.

docs/FALLBACK.md section 7. A reading matches the members the agent names by address to the
group members and notifies of a switch, a member the relay cannot reach and a group with no
member left; a member is told once per outage, which ends only when it answers steadily
(services/health.py). A relay whose state the panel cannot read for two intervals is reported
once per outage, as a server that is down. A split group whose client interface is gone is told
as taking no clients, and again when it takes them. Members that lag behind their group too long are
reported too. Each of these but a switch has a pair told once when it is over; an outage and
a lag are remembered apart from notifications (notifications/services/trouble.py), so the pair
comes even when nobody hears of the trouble itself. The agent moving a split group to the
emergency forward and back is told as it happens (docs/SPLIT.md 4.3).
Every reading with a known load is kept for the load chart (services/load.py).
A reading is also compared with the groups the panel wrote and the ports the container
publishes, read over the same SSH connection (services/mismatch.py): a new mismatch drops the
synced digest, and a sync writes the relay again at once and starts the container on the right
ports. A mismatch is told once when it shows and once when the relay matches again. A resolver
that stays failed or missing is told to the staff (services/resolver_alarm.py).
A reading that moves the clients of a group to another member moves its speed limits there
(services/speed.py).
"""

import logging
from collections.abc import Callable
from contextlib import AbstractContextManager
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from ipaddress import IPv4Address

from django.utils import timezone

from amnezia_core.errors import AmneziaFormatError
from amnezia_core.relay import Backend, RelayState
from apps.groups.models import GroupMember, GroupRouting, MemberState, ServerGroup
from apps.notifications.events import Event
from apps.notifications.services.delivery import emit
from apps.notifications.services.trouble import (
    forget_trouble,
    open_troubles,
    report_recovery,
    report_trouble,
)
from apps.protocols.services.installer import ipv4_addresses
from apps.relays.models import Relay, RelaySample, SplitSample
from apps.relays.services.clone import read_clone_keys
from apps.relays.services.config import RelayPlan
from apps.relays.services.container import FOLDER, NAME, PORT_BINDINGS, published_udp
from apps.relays.services.deployment import sync_relays
from apps.relays.services.health import (
    AllDown,
    Change,
    ClientsAccepted,
    ClientsRefused,
    GroupUp,
    Member,
    MemberDown,
    MemberUp,
    ModeChanged,
    RelayHealth,
    Switched,
)
from apps.relays.services.mismatch import RelayMismatch
from apps.relays.services.resolver_alarm import ResolverAlarm
from apps.relays.services.speed import follow_clients
from apps.servers.models import Server
from apps.servers.services.connection import connect
from apps.ssh.errors import SshError
from apps.ssh.services import RemoteHost

logger = logging.getLogger(__name__)

Connect = Callable[[Server], AbstractContextManager[RemoteHost]]

STATE_PATH = f"{FOLDER}/state.json"
BAD_STATE = "bad_state"
STALE = "stale"

_READING_FIELDS = (
    "health",
    "read_at",
    "read_error",
    "rate_from_clients",
    "rate_to_clients",
    "clone_keys",
)


class StateUnreadableError(Exception):
    """The relay answered, but its state is not one to trust: `code` says why."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


class RelayMonitor:
    """Reads the agent state of one relay; `interval` is how often the beat asks."""

    def __init__(
        self,
        interval: timedelta,
        connect: Connect = connect,
        clock: Callable[[], datetime] = timezone.now,
    ) -> None:
        self._interval = interval
        self._connect = connect
        self._clock = clock

    def poll(self, relay: Relay) -> None:
        try:
            reading = self._read(relay.server)
        except SshError as error:
            self._failed(relay, str(error.code))
        except StateUnreadableError as error:
            self._failed(relay, error.code)
        else:
            self._record(relay, reading)

    def _read(self, server: Server) -> "Reading":
        with self._connect(server) as host:
            text = host.container(NAME).read_file(STATE_PATH)
            published = _published(host, server)
            clones = read_clone_keys(host, _split_ports(server))
        try:
            state = RelayState.parse(text.decode("utf-8"))
        except (AmneziaFormatError, UnicodeDecodeError) as error:
            raise StateUnreadableError(BAD_STATE) from error
        # The agent writes every few seconds: an old file means it stopped.
        if self._clock() - state.updated_at > 2 * self._interval:
            raise StateUnreadableError(STALE)
        return Reading(state, published, clones)

    def _record(self, relay: Relay, reading: "Reading") -> None:
        state = reading.state
        previous = RelayHealth.load(relay.health)
        _report_up(relay)
        health = RelayHealth.of(state, _members(relay.server), previous)
        rates = health.rates(previous)
        relay.health = health.to_dict()
        relay.read_at, relay.read_error = self._clock(), ""
        relay.rate_from_clients, relay.rate_to_clients = rates or (None, None)
        relay.clone_keys = reading.clones
        compared = _compare(relay, reading)
        ResolverAlarm(relay, relay.read_at).follow(state.resolver)
        relay.save(update_fields=[*_READING_FIELDS, *ResolverAlarm.FIELDS, *compared])
        if "synced" in compared:
            # A new mismatch is written over now, not at the next sync of the minute.
            sync_relays([relay.server_id])
        if rates is not None:
            RelaySample.objects.create(
                relay=relay, at=relay.read_at, rate_from_clients=rates[0], rate_to_clients=rates[1]
            )
        groups = {group.port: group for group in ServerGroup.objects.filter(relay=relay.server)}
        SplitSample.objects.bulk_create(
            SplitSample(
                group=groups[port],
                at=relay.read_at,
                rate_abroad=traffic.abroad,
                rate_direct=traffic.direct,
            )
            for port, group_health in health.groups.items()
            if (traffic := group_health.traffic) is not None and port in groups
        )
        for change in health.changes(previous):
            group = groups.get(change.port)
            if group is not None:
                _notify(change, group, relay, health.updated_at)
        follow_clients(previous, health)

    def _failed(self, relay: Relay, code: str) -> None:
        logger.warning("relay %s state not read: %s", relay.server.name, code)
        relay.read_error = code
        relay.save(update_fields=["read_error"])
        last = relay.read_at or relay.installed_at
        if last is not None and self._clock() - last > 2 * self._interval:
            _report_down(relay)


@dataclass(frozen=True)
class Reading:
    """The agent state, the UDP ports the container publishes (None when docker did not tell
    them, and the state alone is still kept) and the peers of the clone files by group port."""

    state: RelayState
    published: frozenset[int] | None
    clones: dict[str, list[str]] = field(default_factory=dict)


def _split_ports(server: Server) -> list[int]:
    """The ports of the groups the relay splits: each has a clone file there."""
    groups = ServerGroup.objects.filter(relay=server, routing=GroupRouting.SPLIT)
    return list(groups.values_list("port", flat=True))


def _published(host: RemoteHost, server: Server) -> frozenset[int] | None:
    """The UDP ports the relay container publishes, over the connection already open."""
    try:
        return published_udp(host.docker("inspect", "--format", PORT_BINDINGS, NAME))
    except SshError as error:
        logger.warning("relay %s ports not read: %s", server.name, error.code)
        return None


def _compare(relay: Relay, reading: Reading) -> list[str]:
    """Set the mismatch of the reading on `relay` and return the fields it changed.

    A mismatch the relay did not have drops `synced`: the next sync updates the relay, and the
    update starts the container again when its published ports differ. The same mismatch
    after that update is left to the card, so a relay that keeps it is not updated every minute.
    The kept mismatch stays while the state may lag behind the panel: an update is due, or the
    agent wrote the state before the last update.
    """
    plan = RelayPlan.of(relay.server)
    try:
        config = plan.config()
    except OSError:
        return []
    state, written = reading.state, relay.synced_at
    if plan.digest(config) != relay.synced or (written and state.updated_at < written):
        return []
    found = RelayMismatch.of(config, state)
    if reading.published is not None:
        found = found.with_published(plan.ports, reading.published)
    if found:
        _report_mismatch(relay)
    else:
        _report_match(relay)
    changed = ["mismatch"]
    if found and found != relay.settings_mismatch:
        logger.warning("relay %s differs from what the panel wrote", relay.server.name)
        relay.synced = ""
        changed.append("synced")
    relay.mismatch = found.to_dict()
    return changed


def _members(server: Server) -> dict[int, dict[Backend, Member]]:
    """The members of each group of the relay by every address their server name gives."""
    found: dict[int, dict[Backend, Member]] = {}
    members = GroupMember.objects.filter(group__relay=server).select_related(
        "group", "instance__server"
    )
    for member in members:
        server_of = member.instance.server
        try:
            addresses = ipv4_addresses(server_of.host)
        except OSError:
            continue
        known = Member(member.pk, server_of.name)
        for address in addresses:
            backend = Backend(IPv4Address(address), member.instance.port)
            found.setdefault(member.group.port, {})[backend] = known
    return found


def _notify(change: Change, group: ServerGroup, relay: Relay, at: int) -> None:
    """`at`: when the agent saw it, which names the occurrence."""
    relay_name = relay.server.name
    match change:
        case Switched(before=before, after=after, at=switched_at):
            emit(
                Event.RELAY_SWITCHED,
                {"group": group.name, "relay": relay_name, "from": before.name, "to": after.name},
                key=f"relay_switched:{group.pk}:{switched_at}",
            )
        case MemberDown(member=member):
            emit(
                Event.MEMBER_UNREACHABLE,
                {"group": group.name, "relay": relay_name, "server": member.name},
                key=f"member_unreachable:{member.id}:{at}",
            )
        case AllDown():
            emit(
                Event.GROUP_UNREACHABLE,
                {"group": group.name, "relay": relay_name},
                key=f"group_unreachable:{group.pk}:{at}",
            )
        case MemberUp(member=member):
            emit(
                Event.MEMBER_REACHABLE,
                {"group": group.name, "relay": relay_name, "server": member.name},
                key=f"member_reachable:{member.id}:{at}",
            )
        case GroupUp():
            emit(
                Event.GROUP_REACHABLE,
                {"group": group.name, "relay": relay_name},
                key=f"group_reachable:{group.pk}:{at}",
            )
        case ClientsRefused():
            emit(
                Event.RELAY_CLIENTS_REFUSED,
                {"group": group.name, "relay": relay_name},
                key=f"relay_clients_refused:{group.pk}:{at}",
            )
        case ClientsAccepted(restored_at=restored_at):
            emit(
                Event.RELAY_CLIENTS_ACCEPTED,
                {"group": group.name, "relay": relay_name},
                key=f"relay_clients_accepted:{group.pk}:{restored_at or at}",
            )
        case ModeChanged(emergency=True, active=active, at=changed_at):
            emit(
                Event.SPLIT_EMERGENCY,
                {"group": group.name, "relay": relay_name, "server": active and active.name},
                key=f"split_emergency:{group.pk}:{changed_at}",
            )
        case ModeChanged(at=changed_at):
            emit(
                Event.SPLIT_RESTORED,
                {"group": group.name, "relay": relay_name},
                key=f"split_restored:{group.pk}:{changed_at}",
            )


def _report_down(relay: Relay) -> None:
    """Once per outage: the key holds the last reading, which changes only after a new one."""
    last_seen = _last_seen(relay)
    report_trouble(
        Event.RELAY_DOWN,
        {"relay": relay.server.name, "host": relay.server.host, "last_seen": last_seen},
        key=f"{Event.RELAY_DOWN}:{relay.server_id}:{last_seen or 'never'}",
    )


def _report_up(relay: Relay) -> None:
    """Before a reading is kept: every outage of the relay ends.

    The outage is looked up by the relay, not by the last reading this one started with: a
    slow reading may start before the reading the outage was told with.
    """
    prefix = f"{Event.RELAY_DOWN}:{relay.server_id}:"
    for trouble in open_troubles(prefix):
        moment = trouble.removeprefix(prefix)
        report_recovery(
            trouble,
            Event.RELAY_UP,
            {
                "relay": relay.server.name,
                "host": relay.server.host,
                "last_seen": "" if moment == "never" else moment,
            },
            key=f"{Event.RELAY_UP}:{relay.server_id}:{moment}",
        )


def _report_mismatch(relay: Relay) -> None:
    """Once per mismatch: another difference while one goes on is not told again."""
    differ = f"{Event.RELAY_SETTINGS_DIFFER}:{relay.server_id}:"
    if open_troubles(differ):
        return
    report_trouble(
        Event.RELAY_SETTINGS_DIFFER,
        {"relay": relay.server.name, "host": relay.server.host},
        key=f"{differ}{_last_seen(relay)}",
    )


def _report_match(relay: Relay) -> None:
    """The mismatch going on is over."""
    differ = f"{Event.RELAY_SETTINGS_DIFFER}:"
    for key in open_troubles(f"{differ}{relay.server_id}:"):
        report_recovery(
            key,
            Event.RELAY_SETTINGS_MATCH,
            {"relay": relay.server.name, "host": relay.server.host},
            key=f"{Event.RELAY_SETTINGS_MATCH}:{key.removeprefix(differ)}",
        )


def _last_seen(relay: Relay) -> str:
    return relay.read_at.isoformat() if relay.read_at else ""


def report_lagging(threshold: timedelta, now: datetime | None = None) -> None:
    """Members that lag behind their group longer than `threshold`, once per lag."""
    since = (now or timezone.now()) - threshold
    lagging = GroupMember.objects.filter(lagging_since__lte=since).select_related(
        "group", "instance__server"
    )
    for member in lagging:
        assert member.lagging_since is not None
        moment = member.lagging_since.isoformat()
        data = {
            "group": member.group.name,
            "server": member.instance.server.name,
            "since": moment,
        }
        if member.lagging_reason:  # a member lagging since an older release has none
            data["reason"] = member.lagging_reason
        report_trouble(Event.MEMBER_LAGGING, data, key=f"member_lagging:{member.pk}:{moment}")


def report_caught_up() -> None:
    """Members found lagging that no longer lag since that moment, once per lag.

    The key of a lag names the member and the moment it started: `member_lagging:<id>:<moment>`.
    A member that left the group meanwhile is forgotten without a word: it no longer serves the
    group, so there is nothing for it to catch up with, and its leaving is seen by itself.
    """
    lagging, caught_up = f"{Event.MEMBER_LAGGING}:", f"{Event.MEMBER_CAUGHT_UP}:"
    for key in open_troubles(lagging):
        member_id, moment = key.removeprefix(lagging).split(":", 1)
        member = (
            GroupMember.objects.filter(pk=member_id)
            .select_related("group", "instance__server")
            .first()
        )
        if member is None:
            forget_trouble(key)
            continue
        if member.state != MemberState.MEMBER or _lags_since(member, moment):
            continue
        report_recovery(
            key,
            Event.MEMBER_CAUGHT_UP,
            {"group": member.group.name, "server": member.instance.server.name, "since": moment},
            key=f"{caught_up}{member_id}:{moment}",
        )


def _lags_since(member: GroupMember, moment: str) -> bool:
    return member.lagging_since is not None and member.lagging_since.isoformat() == moment
