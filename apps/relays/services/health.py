"""Health of a relay's groups as the panel keeps it, and what changed between two readings.

The agent names members by address; the monitor matches them to group members, so the panel
keeps member ids and names. Comparing a reading with the previous one gives the events of
docs/FALLBACK.md section 7: a switch, a member the relay cannot reach, a group with none left,
and the pairs of the last two: the member and the group reachable again. A split group also
keeps its mode, uplink and network count (docs/SPLIT.md 4.6), and the agent moving it to the
emergency forward and back is a change too. So is a split group whose client interface is gone
from the relay, and its return. The reading keeps the status of the relay's resolver as the
agent tells it, nothing of its queries.

A member the relay cannot reach opens an outage that goes on from reading to reading. It ends
only after the member has failed no probe seen for `STEADY_SECONDS`: a member that answers one
probe in a few would otherwise be told down and up again every few minutes.
"""

from collections.abc import Iterator, Mapping
from dataclasses import dataclass, field, replace
from datetime import datetime
from typing import Any

from amnezia_core.relay import (
    DEFAULT_FAILURES,
    Backend,
    BackendState,
    GroupState,
    RelayState,
    ResolverState,
    Routing,
    UplinkState,
)

# How long a member that was down must answer every probe seen before its outage is over.
STEADY_SECONDS = 5 * 60


@dataclass(frozen=True)
class Member:
    """A group member as the relay knows it: the id and the server name at the reading."""

    id: int
    name: str


@dataclass(frozen=True)
class Outage:
    """A member the relay lost: since when, and the last reading in which it failed a probe."""

    member: Member
    since: int
    failed_at: int

    def to_dict(self) -> dict[str, Any]:
        return {"member": vars(self.member), "since": self.since, "failed_at": self.failed_at}

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "Outage":
        return cls(Member(**data["member"]), int(data["since"]), int(data["failed_at"]))


@dataclass(frozen=True)
class Uplink:
    """The uplink of a split group: the member it points to (None when it points nowhere or to
    an address no member has now) and whether its last check passed."""

    member: Member | None
    alive: bool

    @classmethod
    def of(cls, state: UplinkState, members: Mapping[Backend, Member]) -> "Uplink":
        endpoint = state.endpoint
        return cls(members.get(endpoint) if endpoint else None, state.alive)

    def to_dict(self) -> dict[str, Any]:
        return {"member": vars(self.member) if self.member else None, "alive": self.alive}

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "Uplink":
        member = data.get("member")
        return cls(Member(**member) if member else None, bool(data["alive"]))


@dataclass(frozen=True)
class SplitTraffic:
    """Bytes per second of the clients of split groups, both directions together: abroad
    through the channel, and straight out of the relay to Russian addresses."""

    abroad: float
    direct: float

    def __add__(self, other: "SplitTraffic") -> "SplitTraffic":
        return SplitTraffic(self.abroad + other.abroad, self.direct + other.direct)

    @classmethod
    def between(cls, now: GroupState, before: "GroupHealth", seconds: int) -> "SplitTraffic | None":
        """The traffic between two readings `seconds` apart; None when the agent does not count
        the direct part or restarted, which a counter going down tells."""
        direct_now, direct_before = _direct(now), _direct(before)
        if seconds <= 0 or direct_now is None or direct_before is None:
            return None
        deltas = (
            now.bytes_from_clients - before.bytes_from_clients,
            now.bytes_to_clients - before.bytes_to_clients,
            direct_now[0] - direct_before[0],
            direct_now[1] - direct_before[1],
        )
        if min(deltas) < 0:
            return None
        total, direct = deltas[0] + deltas[1], deltas[2] + deltas[3]
        return cls(max(total - direct, 0) / seconds, direct / seconds)

    @classmethod
    def from_dict(cls, data: Mapping[str, Any] | None) -> "SplitTraffic | None":
        return cls(float(data["abroad"]), float(data["direct"])) if data else None


@dataclass(frozen=True)
class GroupHealth:
    """One group: its active member, when it last switched, who answers and who does not.

    `unanswered`: the active member answers the relay but none of the clients.
    `outages`: the members lost and not steady again yet (see the module docstring).
    `routing` is what the panel asks, `mode` what the agent does; `mode_changed_at` is when it
    last changed the mode, `networks` the size of the list it applies (split groups only).
    `client_alive` tells whether the interface the clients connect to is there (split groups; None
    from an older agent), `restored_at` when the agent last brought it back.
    `bytes_direct_*` is the part of the bytes that went straight out of the relay, and
    `traffic` the traffic since the reading before (split groups of a recent agent only).
    """

    port: int
    active: Member | None
    switched_at: int | None
    alive: tuple[Member, ...]
    down: tuple[Member, ...]
    bytes_from_clients: int
    bytes_to_clients: int
    unanswered: bool = False
    outages: tuple[Outage, ...] = ()
    routing: Routing = Routing.FORWARD
    mode: Routing = Routing.FORWARD
    mode_changed_at: int | None = None
    uplink: Uplink | None = None
    networks: int = 0
    bytes_direct_from_clients: int | None = None
    bytes_direct_to_clients: int | None = None
    traffic: SplitTraffic | None = None
    client_alive: bool | None = None
    restored_at: int | None = None

    @classmethod
    def of(
        cls,
        state: GroupState,
        members: Mapping[Backend, Member],
        before: "GroupHealth | None" = None,
        now: int = 0,
        then: int = 0,
    ) -> "GroupHealth":
        """A member the relay probes without the needed failures in a row is still alive.

        An address that no member has now (a member left) is not counted. `before` is the
        previous reading of the group, whose outages go on; `now` is the moment of this one,
        `then` that of `before`.
        """
        known = [(members[b.backend], b) for b in state.backends if b.backend in members]
        alive = [member for member, b in known if _up(b)]
        down = [member for member, b in known if _down(b)]
        failed = {member.id for member, b in known if not _answered(b)}
        others = [member for member, b in known if not _down(b)]
        return cls(
            port=state.port,
            active=members.get(state.active) if state.active else None,
            switched_at=_seconds(state.switched_at),
            alive=tuple(alive),
            down=tuple(down),
            bytes_from_clients=state.bytes_from_clients,
            bytes_to_clients=state.bytes_to_clients,
            unanswered=state.unanswered,
            outages=_outages(down, others, failed, before, now),
            routing=state.routing,
            mode=state.mode,
            mode_changed_at=_seconds(state.mode_changed_at),
            uplink=Uplink.of(state.uplink, members) if state.uplink else None,
            networks=state.networks,
            bytes_direct_from_clients=state.bytes_direct_from_clients,
            bytes_direct_to_clients=state.bytes_direct_to_clients,
            traffic=SplitTraffic.between(state, before, now - then) if before else None,
            client_alive=state.client_alive,
            restored_at=_seconds(state.restored_at),
        )

    @property
    def all_down(self) -> bool:
        return bool(self.down) and not self.alive

    @property
    def split(self) -> bool:
        return self.routing is Routing.SPLIT

    @property
    def emergency(self) -> bool:
        """A split group the agent forwards because its uplink fails and a member answers."""
        return self.split and self.mode is Routing.FORWARD

    @property
    def by_interface(self) -> bool:
        """The clients connect to the client interface: the emergency forward goes past it."""
        return self.split and self.mode is Routing.SPLIT

    @property
    def refuses_clients(self) -> bool:
        return self.by_interface and self.client_alive is False

    @property
    def clients_unknown(self) -> bool:
        return self.by_interface and self.client_alive is None

    @property
    def takes_clients(self) -> bool:
        """The relay is known to take the clients: by the interface or forwarding them."""
        return self.client_alive is True or not self.by_interface

    def restored_since(self, before: "GroupHealth") -> bool:
        """The agent brought the client interface back after `before` was read."""
        return self.by_interface and self.restored_at not in (None, before.restored_at)

    def lost(self) -> set[int]:
        """Ids of the members with an outage going on."""
        return {outage.member.id for outage in self.outages}

    def reachable(self, member_id: int) -> bool | None:
        """True or False as the relay saw the member; None when it does not probe it."""
        if any(member.id == member_id for member in self.alive):
            return True
        if any(member.id == member_id for member in self.down):
            return False
        return None

    def to_dict(self) -> dict[str, Any]:
        return {
            "port": self.port,
            "active": vars(self.active) if self.active else None,
            "switched_at": self.switched_at,
            "alive": [vars(member) for member in self.alive],
            "down": [vars(member) for member in self.down],
            "bytes_from_clients": self.bytes_from_clients,
            "bytes_to_clients": self.bytes_to_clients,
            "unanswered": self.unanswered,
            "outages": [outage.to_dict() for outage in self.outages],
            "routing": str(self.routing),
            "mode": str(self.mode),
            "mode_changed_at": self.mode_changed_at,
            "uplink": self.uplink.to_dict() if self.uplink else None,
            "networks": self.networks,
            "bytes_direct_from_clients": self.bytes_direct_from_clients,
            "bytes_direct_to_clients": self.bytes_direct_to_clients,
            "traffic": vars(self.traffic) if self.traffic else None,
            "client_alive": self.client_alive,
            "restored_at": self.restored_at,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any], updated_at: int) -> "GroupHealth":
        """A reading stored before outages were kept has one for each member down then; one
        stored before split routing is a forwarded group."""
        active, uplink = data.get("active"), data.get("uplink")
        down = tuple(Member(**item) for item in data.get("down", ()))
        if "outages" in data:
            outages = tuple(Outage.from_dict(item) for item in data["outages"])
        else:
            outages = tuple(Outage(member, updated_at, updated_at) for member in down)
        return cls(
            port=int(data["port"]),
            active=Member(**active) if active else None,
            switched_at=data.get("switched_at"),
            alive=tuple(Member(**item) for item in data.get("alive", ())),
            down=down,
            bytes_from_clients=int(data.get("bytes_from_clients", 0)),
            bytes_to_clients=int(data.get("bytes_to_clients", 0)),
            unanswered=bool(data.get("unanswered", False)),
            outages=outages,
            routing=Routing(data.get("routing", Routing.FORWARD)),
            mode=Routing(data.get("mode", Routing.FORWARD)),
            mode_changed_at=data.get("mode_changed_at"),
            uplink=Uplink.from_dict(uplink) if uplink else None,
            networks=int(data.get("networks", 0)),
            bytes_direct_from_clients=_optional_int(data.get("bytes_direct_from_clients")),
            bytes_direct_to_clients=_optional_int(data.get("bytes_direct_to_clients")),
            traffic=SplitTraffic.from_dict(data.get("traffic")),
            client_alive=data.get("client_alive"),
            restored_at=data.get("restored_at"),
        )


@dataclass(frozen=True)
class Switched:
    port: int
    before: Member
    after: Member
    at: int


@dataclass(frozen=True)
class MemberDown:
    """A member the relay lost, once per outage."""

    port: int
    member: Member


@dataclass(frozen=True)
class AllDown:
    port: int


@dataclass(frozen=True)
class MemberUp:
    """The outage of a member is over: it has answered steadily since."""

    port: int
    member: Member


@dataclass(frozen=True)
class GroupUp:
    """A group that had no member left has one that answers again."""

    port: int


@dataclass(frozen=True)
class ModeChanged:
    """The agent moved a split group to the emergency forward (`emergency`) or back to split
    routing; `active` is the member it forwards to, `at` when it changed the mode."""

    port: int
    emergency: bool
    active: Member | None
    at: int


@dataclass(frozen=True)
class ClientsRefused:
    """The client interface of a split group is gone: the clients cannot connect."""

    port: int


@dataclass(frozen=True)
class ClientsAccepted:
    """A group that took no clients takes them again; `restored_at` is set when the agent
    brought the interface back, which may happen between two readings."""

    port: int
    restored_at: int | None


type Change = (
    Switched
    | MemberDown
    | AllDown
    | MemberUp
    | GroupUp
    | ModeChanged
    | ClientsRefused
    | ClientsAccepted
)


@dataclass(frozen=True)
class RelayHealth:
    """Every group of one reading, the moment the agent wrote it (Unix seconds) and the status
    of the relay's resolver."""

    updated_at: int
    groups: dict[int, GroupHealth] = field(default_factory=dict)
    resolver: ResolverState = field(default_factory=ResolverState)

    @classmethod
    def of(
        cls,
        state: RelayState,
        members: Mapping[int, Mapping[Backend, Member]],
        previous: "RelayHealth | None" = None,
    ) -> "RelayHealth":
        """`members`: the members of each group port by the address the relay probes;
        `previous`: the reading before, whose outages go on."""
        now = int(state.updated_at.timestamp())
        before = previous.groups if previous else {}
        groups = {
            group.port: GroupHealth.of(
                group,
                members.get(group.port, {}),
                before.get(group.port),
                now,
                previous.updated_at if previous else 0,
            )
            for group in state.groups
        }
        return cls(now, groups, state.resolver)

    @classmethod
    def load(cls, data: Mapping[str, Any]) -> "RelayHealth | None":
        """The stored health; None before the first reading or for a form this code cannot read.
        A reading stored before the resolver was told has it `unknown`."""
        try:
            updated_at = int(data["updated_at"])
            groups = (GroupHealth.from_dict(item, updated_at) for item in data["groups"])
            resolver = ResolverState.from_dict(data.get("resolver"))
            return cls(updated_at, {group.port: group for group in groups}, resolver)
        except (KeyError, TypeError, ValueError):
            return None

    def to_dict(self) -> dict[str, Any]:
        return {
            "updated_at": self.updated_at,
            "groups": [group.to_dict() for _port, group in sorted(self.groups.items())],
            "resolver": self.resolver.to_dict(),
        }

    def changes(self, previous: "RelayHealth | None") -> Iterator[Change]:
        """What happened since `previous`; with none, only the members that are down now.

        The first active member after an installation is no switch. A member is told down when
        its outage opens and up when it ends while the member is still in the group; a group
        comes up only after it was down in `previous`. So each up follows the down told before.
        A mode change is told only for a group split in both readings: the panel moving a group
        between forward and split routing is no change of the agent. A client interface the
        agent brought back between the two readings is told only as taking clients again.
        """
        for port, group in self.groups.items():
            before = previous.groups.get(port) if previous else None
            if (
                before is not None
                and before.active is not None
                and group.active is not None
                and before.active.id != group.active.id
                and group.switched_at is not None
            ):
                yield Switched(port, before.active, group.active, group.switched_at)
            was_lost, lost = before.lost() if before else set(), group.lost()
            for outage in group.outages:
                if outage.member.id not in was_lost:
                    yield MemberDown(port, outage.member)
            if group.all_down and not (before and before.all_down):
                yield AllDown(port)
            for member in group.alive:
                if member.id in was_lost and member.id not in lost:
                    yield MemberUp(port, member)
            if before is not None and before.all_down and group.alive:
                yield GroupUp(port)
            if before is not None and before.split and group.split and before.mode != group.mode:
                at = group.mode_changed_at or self.updated_at
                yield ModeChanged(port, group.emergency, group.active, at)
            yield from _client_changes(before, group)

    def rates(self, previous: "RelayHealth | None") -> tuple[float, float] | None:
        """Bytes per second from and to the clients since `previous`; None when unknown.

        The agent counts from its start, so a smaller number means it restarted.
        """
        if previous is None or self.updated_at <= previous.updated_at:
            return None
        now, then = self._bytes(), previous._bytes()
        if now[0] < then[0] or now[1] < then[1]:
            return None
        seconds = self.updated_at - previous.updated_at
        return (now[0] - then[0]) / seconds, (now[1] - then[1]) / seconds

    @property
    def split_traffic(self) -> SplitTraffic | None:
        """The traffic of the clients of every split group the reading knows it of."""
        known = [group.traffic for group in self.groups.values() if group.traffic]
        return sum(known[1:], known[0]) if known else None

    def _bytes(self) -> tuple[int, int]:
        groups = self.groups.values()
        return sum(g.bytes_from_clients for g in groups), sum(g.bytes_to_clients for g in groups)


def _client_changes(before: GroupHealth | None, group: GroupHealth) -> Iterator[Change]:
    if group.refuses_clients:
        if not (before and before.refuses_clients):
            yield ClientsRefused(group.port)
    elif before is None:
        return
    elif before.refuses_clients:
        if group.takes_clients:
            yield ClientsAccepted(group.port, group.restored_at)
    elif before.by_interface and group.restored_since(before):
        yield ClientsAccepted(group.port, group.restored_at)


def _direct(reading: GroupState | GroupHealth) -> tuple[int, int] | None:
    """The direct bytes from and to the clients; None when the agent does not count them."""
    outgoing, incoming = reading.bytes_direct_from_clients, reading.bytes_direct_to_clients
    return None if outgoing is None or incoming is None else (outgoing, incoming)


def _optional_int(value: Any) -> int | None:
    return int(value) if value is not None else None


def _seconds(moment: datetime | None) -> int | None:
    return int(moment.timestamp()) if moment else None


def _outages(
    down: list[Member],
    others: list[Member],
    failed: set[int],
    before: GroupHealth | None,
    now: int,
) -> tuple[Outage, ...]:
    """Each member down opens an outage or goes on with its own; any other member keeps its
    outage until it has failed no probe seen for `STEADY_SECONDS` (one not probed yet has not
    answered). A member that left drops its own."""
    going = {outage.member.id: outage for outage in before.outages} if before else {}
    outages = [
        replace(going[m.id], member=m, failed_at=now) if m.id in going else Outage(m, now, now)
        for m in down
    ]
    for member in others:
        outage = going.get(member.id)
        if outage is None:
            continue
        failed_at = now if member.id in failed else outage.failed_at
        if now - failed_at < STEADY_SECONDS:
            outages.append(replace(outage, member=member, failed_at=failed_at))
    return tuple(outages)


def _answered(backend: BackendState) -> bool:
    """The last probe of the member got an answer."""
    return backend.alive and backend.checked_at is not None


def _down(backend: BackendState) -> bool:
    return not backend.alive and backend.failures >= DEFAULT_FAILURES


def _up(backend: BackendState) -> bool:
    return backend.checked_at is not None and not _down(backend)
