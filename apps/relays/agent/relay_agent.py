"""Agent of the fallback relay: probes the members of each group and moves the port to a live one.

docs/FALLBACK.md section 5. It runs in the relay container on its own and needs only the Python
standard library and `agent_kit`, the modules shared with the other agents, which the panel packs
with it into one file. The panel writes `config.json` next to it, the agent re-reads it when it
changes and writes `state.json`, which the panel reads over SSH. For planned maintenance the
panel may put `switch.json` next to them: the agent takes it once, moves the group to the asked
member only if it answers a probe and writes the answer into the state. The file formats are
those of `amnezia_core.relay`.

Each group has one service interface `lr<port>`; a probe moves it to a new random source port,
re-adds the server peer with the member's address and waits for a new handshake. The new port
makes each probe a new flow, like a client that connects: a filter on the way may pass a flow
it already knows and drop every new one. Forwarding is nftables DNAT plus masquerade, replaced
in one `nft -f` transaction; the conntrack entries of the group port are dropped right after a
switch, or the clients would stay on the old member.

The agent also reads the conntrack entries of the clients: when several clients reach the
active member and none gets an answer, round after round, the state says so. It does not switch
on that: clients with keys the servers no longer know go unanswered by every member.

A group in split routing (docs/SPLIT.md) is not forwarded: a clone of the group `lg<port>`
listens on its port, packets to private networks leave the relay directly, and the list mode
of the group decides the rest. In the blacklist mode packets to the networks of its list leave
directly and the rest gets a firewall mark and goes over the uplink `lu<port>`, a client of the
group on the active member; in the whitelist mode only packets to the networks of its list get
the mark, and a DNS query the relay's resolver does not answer goes over the uplink too. A new
active member only changes the uplink's endpoint, so the clients' sessions stay. When the uplink
fails on every live member, the group falls back to forwarding (`Lane`). The own domains of a
split group are resolved here, in the background every few minutes (`Domains`): their addresses
go straight out or always over the uplink. The names and addresses are not logged.

The clients of a split group ask its keys' DNS addresses; the relay answers those queries with
its own resolver (`Resolver`), which asks 1.1.1.1 over DNS-over-TLS straight from the relay: the
answers are those for Russia, and the network does not see the names. The resolver writes no
log of queries or answers, and runs only while some group is split. The agent looks up the own
domains through the same resolver, never the DNS of Docker. The state tells only its status:
off, running, failed with the reason, or missing from the image, and why the last lookups of
the own domains failed.

Every round the agent checks its interfaces before it probes: a userspace AmneziaWG interface
is gone with its process, which the kernel may kill when memory runs out. A lost one is built
again like at start, and the state says whether a split group's clients have their clone and
when it was last restored.

The speed limits of the keys of a split group are a tc script the panel writes next to the
clone peers; the agent runs it on the clone after every change of the clone or of the script.
"""

import functools
import ipaddress
import json
import signal
import subprocess
import sys
import time
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

from agent_kit import awg, nft
from agent_kit.awg import AwgChannel
from agent_kit.commands import ok, run, write_secret
from agent_kit.dns import DNS_PORT
from agent_kit.domains import Domains
from agent_kit.files import ChangedFiles, write_state
from agent_kit.health import Health
from agent_kit.nft import CounterTotals, network_set, parse_networks
from agent_kit.resolver import Resolver

FORMAT_VERSION = 1
FOLDER = Path("/opt/amnezia/relay")
TABLE = "lamnezia_relay"
# The nft counters of a port, named `<counter>_<port>`: all the bytes of its clients, and of a
# split group the part of them that goes straight out of the relay, not through its uplink.
FROM_CLIENTS = "from_clients"
TO_CLIENTS = "to_clients"
DIRECT_FROM_CLIENTS = "direct_from_clients"
DIRECT_TO_CLIENTS = "direct_to_clients"
COUNTERS = (FROM_CLIENTS, TO_CLIENTS, DIRECT_FROM_CLIENTS, DIRECT_TO_CLIENTS)
# A live member answers in 0.1-0.3 s, a blocked one not in 3 s (docs/research/relay-fallback.md).
PROBE_TIMEOUT = 1.0
_PROBE_POLL = 0.1
# Seconds the uplink must go unanswered before it leaves its member: the way abroad may drop
# everything for a few seconds now and then on every member alike.
UPLINK_SILENCE = 30
# Unanswered clients needed to call the active member silent: one is likely a deleted key.
SILENT_CLIENTS = 2
DIRECTIONS = 2  # a conntrack entry lists the original and the reply direction

# Defaults of `amnezia_core.relay` for a config of an older panel.
DEFAULT_RECOVERY = 6
DEFAULT_UPLINK_CHECK = "1.1.1.1"

# Routing of a group (`amnezia_core.relay.Routing`), also the mode a split group is in.
FORWARD = "forward"
SPLIT = "split"
UPLINK_KINDS = ("awg",)
# List modes of a split group (`amnezia_core.split_lists.ListMode`).
EXCLUDE = "exclude"
INCLUDE = "include"
# Firewall mark and route table of a split group: the base plus the port, clear of the main ones.
MARK_BASE = 0x10000
# Never sent over the uplink: private, loopback, link-local and multicast networks.
LOCAL_NETWORKS = (
    "0.0.0.0/8", "10.0.0.0/8", "100.64.0.0/10", "127.0.0.0/8",
    "169.254.0.0/16", "172.16.0.0/12", "192.168.0.0/16", "224.0.0.0/3",
)  # fmt: skip

# Directions of an own domain (`amnezia_core.split_lists.Direction`).
LOCAL = "local"
ABROAD = "abroad"

# Answers to a switch request of the panel (`amnezia_core.relay.SwitchOutcome`).
SWITCHED = "switched"
ALREADY_ACTIVE = "already_active"
UNREACHABLE = "unreachable"
UNKNOWN_GROUP = "unknown_group"
UNKNOWN_BACKEND = "unknown_backend"


@dataclass(frozen=True)
class Backend:
    host: str
    port: int

    def __str__(self) -> str:
        return f"{self.host}:{self.port}"

    def to_dict(self) -> dict[str, Any]:
        return {"host": self.host, "port": self.port}

    @classmethod
    def from_dict(cls, data: Any) -> "Backend":
        if not isinstance(data, dict):
            raise ValueError("a backend must be an object")
        return cls(str(data["host"]), int(data["port"]))


@dataclass(frozen=True)
class Split:
    """The clone and the uplink peer of a split group (`amnezia_core.relay.SplitRouting`)."""

    clone: Mapping[str, Any]
    uplink: Mapping[str, Any]
    kind: str = "awg"
    dns: tuple[str, ...] = ()
    list_mode: str = EXCLUDE
    dns_all: bool = False

    @property
    def subnet(self) -> str:
        return str(ipaddress.IPv4Interface(self.clone["address"]).network)

    @classmethod
    def from_dict(cls, data: Any) -> "Split":
        if not isinstance(data, dict):
            raise ValueError("split must be an object")
        dns = tuple(str(ipaddress.IPv4Address(address)) for address in data.get("dns", []))
        split = cls(
            dict(data["clone"]),
            dict(data["uplink"]),
            str(data.get("kind", "awg")),
            dns,
            str(data.get("list_mode", EXCLUDE)),
            data.get("dns_all") is True,
        )
        if split.kind not in UPLINK_KINDS:
            raise ValueError(f"unknown uplink kind {split.kind!r}")
        if split.list_mode not in (EXCLUDE, INCLUDE):
            raise ValueError(f"unknown list mode {split.list_mode!r}")
        ipaddress.IPv4Interface(split.clone["address"])
        ipaddress.IPv4Interface(split.uplink["address"])
        return split


@dataclass(frozen=True)
class Group:
    """A group from the config: its port, the members by priority, the service peer and, for
    a split group, its clone and uplink."""

    port: int
    backends: tuple[Backend, ...]
    service: Mapping[str, Any]
    split: Split | None = None

    @property
    def interface(self) -> str:
        return f"lr{self.port}"

    @property
    def clone_interface(self) -> str:
        return f"lg{self.port}"

    @property
    def uplink_interface(self) -> str:
        return f"lu{self.port}"

    @property
    def mark(self) -> int:
        return MARK_BASE + self.port


@dataclass(frozen=True)
class Settings:
    groups: tuple[Group, ...]
    check_interval: int
    failures: int
    recovery: int = DEFAULT_RECOVERY
    uplink_check: str = DEFAULT_UPLINK_CHECK

    @classmethod
    def parse(cls, text: str) -> "Settings":
        """The config the panel wrote; ValueError if it is not one this agent knows."""
        try:
            data = json.loads(text)
            if data.get("version") != FORMAT_VERSION:
                raise ValueError(f"unknown config version {data.get('version')!r}")
            check = ipaddress.IPv4Address(data.get("uplink_check", DEFAULT_UPLINK_CHECK))
            return cls(
                groups=tuple(_group(item) for item in data["groups"]),
                check_interval=int(data["check_interval"]),
                failures=int(data["failures"]),
                recovery=int(data.get("recovery", DEFAULT_RECOVERY)),
                uplink_check=str(check),
            )
        except (KeyError, TypeError, AttributeError) as error:
            raise ValueError(f"bad config: {error!r}") from error


def _group(item: Mapping[str, Any]) -> Group:
    routing = item.get("routing", FORWARD)
    if routing not in (FORWARD, SPLIT):
        raise ValueError(f"unknown routing {routing!r}")
    return Group(
        int(item["port"]),
        tuple(Backend.from_dict(backend) for backend in item["backends"]),
        dict(item["service"]),
        Split.from_dict(item["split"]) if routing == SPLIT else None,
    )


@dataclass(frozen=True)
class Flow:
    """A conntrack entry of a client: the member it was sent to and whether that one answered."""

    client: str
    member: str
    answered: bool


class Watch:
    """The sticky choice of one group: stay on the active member while it lives.

    After `limit` failed probes in a row the group moves to the first member by priority that
    answered the probe of this same round. It is not probed once more: a member drops a second
    handshake that comes within milliseconds of the first, and on a short link the switch would
    then never happen. A member of higher priority that comes back does not take the group over:
    every switch drops the sessions of all clients.
    """

    def __init__(self, group: Group, limit: int, active: Backend | None = None) -> None:
        self.group = group
        self.limit = limit
        self.active = active
        self.switched_at: int | None = None
        self.health: dict[Backend, Health] = {}
        # Rounds in a row in which clients reached the active member and none got an answer.
        self.silent = 0
        self.update(group, limit)

    def update(self, group: Group, limit: int) -> None:
        """Take a new member list; what is known of the members that stay is kept."""
        self.group, self.limit = group, limit
        self.health = {backend: self.health.get(backend, Health()) for backend in group.backends}

    @property
    def live(self) -> list[Backend]:
        """Members that answered their last probe, by priority."""
        return [backend for backend in self.group.backends if self.health[backend].alive]

    def check(self, probe: Callable[[Backend], bool], now: int) -> bool:
        """Probe every member; True if the group moved to another one."""
        for backend in self.group.backends:
            self.health[backend].record(probe(backend), now)
        if self.active in self.health and self.health[self.active].failures < self.limit:
            return False
        for candidate in self.live:
            if candidate != self.active:
                self.move(candidate, now)
                return True
        return False

    def observe(self, flows: Iterable[Flow]) -> None:
        """Count the round as silent when `SILENT_CLIENTS` clients wait for the active member
        and it answers none of its clients."""
        if self.active is None:
            self.silent = 0
            return
        to_active = [flow for flow in flows if flow.member == self.active.host]
        waiting = {flow.client for flow in to_active if not flow.answered}
        answered = any(flow.answered for flow in to_active)
        silent = len(waiting) >= SILENT_CLIENTS and not answered
        self.silent = self.silent + 1 if silent else 0

    def switch_to(self, backend: Backend, probe: Callable[[Backend], bool], now: int) -> str:
        """A switch the panel asked for: taken only if the member answers a probe right now."""
        if backend not in self.health:
            return UNKNOWN_BACKEND
        if backend == self.active:
            return ALREADY_ACTIVE
        alive = probe(backend)
        self.health[backend].record(alive, now)
        if not alive:
            return UNREACHABLE
        self.move(backend, now)
        return SWITCHED

    def move(self, backend: Backend, now: int) -> None:
        self.active, self.switched_at, self.silent = backend, now, 0

    def state(self, traffic: tuple[int, int]) -> dict[str, Any]:
        return {
            "port": self.group.port,
            "active": self.active.to_dict() if self.active else None,
            "switched_at": self.switched_at,
            "unanswered": self.silent >= self.limit,
            "backends": [
                {**backend.to_dict(), **vars(health)} for backend, health in self.health.items()
            ],
            "bytes_from_clients": traffic[0],
            "bytes_to_clients": traffic[1],
        }


class Lane:
    """The way out of a split group: the uplink to a member, or the emergency forward.

    docs/SPLIT.md 4.3. The uplink points at the active member of the group. After `limit`
    failed checks in a row, which span at least `UPLINK_SILENCE` seconds, it moves to the next
    member that answers probes and has not failed the uplink yet. When none is left but a member
    still answers a probe, the group falls back to forwarding its port to that member; when no
    member answers at all it stays split, so Russian sites still work. In the forward fallback
    the uplink is checked on: after a failure it tries the next live member, and `recovery` good
    checks in a row split the group again. A failed member is forgotten only after `recovery`
    good checks in a row too: a lossy way out on every member does not bounce between them.
    """

    POINT = "point"
    REROUTE = "reroute"

    def __init__(self, limit: int, recovery: int, mode: str = SPLIT) -> None:
        self.limit, self.recovery, self.mode = limit, recovery, mode
        self.changed_at: int | None = None
        self.endpoint: Backend | None = None
        self.health = Health()
        self.successes = 0
        # When the failed checks in a row began; None after a good one.
        self.failing_since: int | None = None
        # Members whose uplink failed since the last `recovery` good checks in a row.
        self.failed: set[Backend] = set()

    @property
    def split(self) -> bool:
        return self.mode == SPLIT

    def update(self, limit: int, recovery: int) -> None:
        self.limit, self.recovery = limit, recovery

    def point(self, backend: Backend) -> None:
        self.endpoint = backend
        self._restart()

    def record(self, alive: bool, watch: Watch, now: int) -> str | None:
        """Count one check of the uplink: POINT when it must go to `endpoint`, REROUTE when the
        mode changed and with it the group's rules."""
        self.health.record(alive, now)
        if alive:
            self.failing_since = None
            return self._succeed(watch, now)
        self.successes = 0
        if self.failing_since is None:
            self.failing_since = now
        if not self.split:
            return self._try_next(watch)
        if self.health.failures < self.limit or now - self.failing_since < UPLINK_SILENCE:
            return None
        return self._leave(watch, now)

    def state(self) -> dict[str, Any]:
        return {
            "endpoint": self.endpoint.to_dict() if self.endpoint else None,
            "alive": self.health.alive,
            "checked_at": self.health.checked_at,
        }

    def _succeed(self, watch: Watch, now: int) -> str | None:
        """A good check; in the forward fallback the last of `recovery` splits the group."""
        self.successes += 1
        if self.successes >= self.recovery:
            self.failed.clear()
        if self.split or self.successes < self.recovery or self.endpoint is None:
            return None
        if watch.active != self.endpoint:
            watch.move(self.endpoint, now)
        self._change(SPLIT, now)
        return self.REROUTE

    def _leave(self, watch: Watch, now: int) -> str | None:
        """The uplink failed `limit` times: the next member, or the forward fallback."""
        if self.endpoint is not None:
            self.failed.add(self.endpoint)
        live = watch.live
        candidate = next((backend for backend in live if backend not in self.failed), None)
        if candidate is not None:
            watch.move(candidate, now)
            self.point(candidate)
            return self.POINT
        self.failed.clear()
        if not live:
            return None
        if watch.active not in live:
            watch.move(live[0], now)
        self._change(FORWARD, now)
        return self.REROUTE

    def _try_next(self, watch: Watch) -> str | None:
        """In the forward fallback, point the uplink at the live member after the current one."""
        live = watch.live
        if not live:
            return None
        after = live.index(self.endpoint) + 1 if self.endpoint in live else 0
        candidate = live[after % len(live)]
        if candidate == self.endpoint:
            return None
        self.point(candidate)
        return self.POINT

    def _change(self, mode: str, now: int) -> None:
        self.mode, self.changed_at = mode, now
        self._restart()

    def _restart(self) -> None:
        """Count the checks anew: the uplink goes another way."""
        self.health.failures = self.successes = 0
        self.failing_since = None


@dataclass(frozen=True)
class SplitRoute:
    """The nftables part of a split group: its clone's subnet, the networks of its list (sent
    directly in the blacklist mode, the only ones over the uplink in the whitelist mode), the
    addresses of its own domains, sent directly (`local`) or always over the uplink (`abroad`),
    and the DNS addresses whose queries the relay's resolver answers, or all with `dns_all`."""

    port: int
    subnet: str
    networks: tuple[str, ...] = ()
    local: tuple[str, ...] = ()
    abroad: tuple[str, ...] = ()
    dns: tuple[str, ...] = ()
    list_mode: str = EXCLUDE
    dns_all: bool = False


def ruleset(routes: Mapping[int, Backend | None], splits: Sequence[SplitRoute] = ()) -> str:
    """The whole nftables table for one `nft -f`: the active member of each forwarded port and
    the marks of each split group.

    The table is replaced atomically, and a new network list with it. Masquerade keeps the relay
    in the path: without it the member answers the client directly. A packet from a split
    group's clone to an address out of the private networks and its local domains gets the
    group's mark, which routes it into the uplink, when the address is out of its list in the
    blacklist mode, or in its list in the whitelist mode; so does one to an address of its
    abroad domains, whatever the list says. A DNS query from the clone to one of the group's DNS
    addresses is redirected to the relay's resolver; the local routing table comes before the
    mark, so the query stays on the relay.
    With `dns_all` every query from the clone to port 53 is redirected, whatever its address: a
    DNS server set on a device would answer from abroad. DoH and DoT use other ports and stay.
    In the whitelist mode any other DNS query is marked: plain DNS straight out of the relay
    would show the names to the Russian network and take its answers.
    """
    ports = sorted({*routes, *(split.port for split in splits)})
    split_ports = {split.port for split in splits}
    counters = [
        f"\tcounter {name}_{port} {{ }}"
        for port in ports
        for name in (COUNTERS if port in split_ports else (FROM_CLIENTS, TO_CLIENTS))
    ]
    sets: list[str] = network_set("local", LOCAL_NETWORKS) if splits else []
    dnat: list[str] = []
    marks: list[str] = []
    masquerade: list[str] = []
    count: list[str] = []
    for port, backend in sorted(routes.items()):
        if backend is None:
            continue
        member = f"ip daddr {backend.host} udp dport {backend.port}"
        dnat.append(f"\t\tudp dport {port} dnat to {backend}")
        masquerade.append(f"\t\t{member} masquerade")
        count.append(f'\t\t{member} counter name "from_clients_{port}"')
        count.append(
            f'\t\tip saddr {backend.host} udp sport {backend.port} counter name "to_clients_{port}"'
        )
    for split in sorted(splits, key=lambda item: item.port):
        port, clone, uplink = split.port, f"lg{split.port}", f"lu{split.port}"
        if split.dns_all or split.dns:
            servers = "" if split.dns_all else "ip daddr { " + ", ".join(split.dns) + " } "
            dnat += [
                f'\t\tiifname "{clone}" {servers}{proto} dport {DNS_PORT} redirect to :{DNS_PORT}'
                for proto in ("udp", "tcp")
            ]
        sets += network_set(f"ru_{port}", split.networks)
        sets += network_set(f"dl_{port}", split.local)
        sets += network_set(f"da_{port}", split.abroad)
        mark = f"meta mark set {MARK_BASE + port}"
        listed = "" if split.list_mode == INCLUDE else "!= "
        marks.append(f'\t\tiifname "{clone}" ip daddr != @local ip daddr @da_{port} {mark}')
        marks.append(
            f'\t\tiifname "{clone}" ip daddr != @local ip daddr {listed}@ru_{port} '
            f"ip daddr != @dl_{port} {mark}"
        )
        if split.list_mode == INCLUDE:
            marks += [
                f'\t\tiifname "{clone}" ip daddr != @local {proto} dport {DNS_PORT} {mark}'
                for proto in ("udp", "tcp")
            ]
        masquerade.append(f'\t\tip saddr {split.subnet} oifname != "{clone}" masquerade')
        count.append(f'\t\tiifname "{clone}" counter name "from_clients_{port}"')
        count.append(f'\t\toifname "{clone}" counter name "to_clients_{port}"')
        count.append(
            f'\t\tiifname "{clone}" oifname != "{uplink}" '
            f'counter name "{DIRECT_FROM_CLIENTS}_{port}"'
        )
        count.append(
            f'\t\tiifname != "{uplink}" oifname "{clone}" counter name "{DIRECT_TO_CLIENTS}_{port}"'
        )
        count.append(f'\t\toifname "{uplink}" tcp flags syn tcp option maxseg size set rt mtu')
    body = [
        *counters,
        *sets,
        "\tchain prerouting {",
        "\t\ttype nat hook prerouting priority dstnat; policy accept;",
        *dnat,
        "\t}",
        "\tchain steer {",
        "\t\ttype filter hook prerouting priority mangle; policy accept;",
        *marks,
        "\t}",
        "\tchain postrouting {",
        "\t\ttype nat hook postrouting priority srcnat; policy accept;",
        *masquerade,
        "\t}",
        "\tchain forward {",
        "\t\ttype filter hook forward priority filter; policy accept;",
        *count,
        "\t}",
    ]
    return nft.table(TABLE, body)


class Network(Protocol):
    """What the agent does to the container network; `Shell` runs the real commands."""

    def prepare(self, group: Group) -> None:
        """Bring up the service interface of the group with its service peer keys."""

    def running(self, interface: str, port: int | None = None) -> bool:
        """Whether the interface is there and its process answers; with `port`, listens on it."""
        ...

    def drop(self, port: int) -> None:
        """Remove every interface of a group that left the config."""

    def probe(self, group: Group, backend: Backend) -> bool:
        """A new handshake of the service peer with the member, from a new source port."""
        ...

    def flows(self, port: int) -> list[Flow]:
        """The conntrack entries of the clients of a group port."""
        ...

    def forward(self, rules: str) -> None:
        """Replace the forwarding rules in one transaction."""

    def forget(self, port: int) -> None:
        """Drop the conntrack entries of the group port: its clients follow the new rule."""

    def counters(self) -> dict[str, int]:
        """Bytes of each named counter (`COUNTERS` and a port) since the rules were last
        replaced."""
        ...

    def clone(self, group: Group) -> None:
        """Bring up or refresh the clone and the uplink of a split group and route its marked
        packets into the uplink; the sessions of the clone's clients stay."""

    def unclone(self, port: int) -> None:
        """Remove the clone, the uplink and their route: the group is forwarded again."""

    def limit(self, script: Path) -> None:
        """Run the tc script with the speed limits of a clone."""

    def point(self, group: Group, backend: Backend) -> None:
        """Point the uplink at the member; only its endpoint changes."""

    def uplink_alive(self, group: Group, target: str) -> bool:
        """Whether the target answers through the uplink now."""
        ...


class Traffic(CounterTotals):
    """Bytes of the clients of each port, from the named counters (`COUNTERS` and a port)."""

    def clients(self, port: int, current: Mapping[str, int]) -> tuple[int, int]:
        """Bytes from and to the clients of the port."""
        return self._pair(FROM_CLIENTS, TO_CLIENTS, port, current)

    def direct(self, port: int, current: Mapping[str, int]) -> tuple[int, int]:
        """Bytes from and to the clients of a split group that went straight out of the relay."""
        return self._pair(DIRECT_FROM_CLIENTS, DIRECT_TO_CLIENTS, port, current)

    def _pair(
        self, outgoing: str, incoming: str, port: int, current: Mapping[str, int]
    ) -> tuple[int, int]:
        return self.total(f"{outgoing}_{port}", current), self.total(f"{incoming}_{port}", current)


def parse_domains(text: str) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """The local and the abroad domains of a split group; ValueError if a line is bad.

    One domain per line after its direction (`amnezia_core.relay.DomainList`).
    """
    found: dict[str, set[str]] = {LOCAL: set(), ABROAD: set()}
    for number, line in enumerate(text.splitlines(), start=1):
        entry = line.split("#", 1)[0].split()
        if not entry:
            continue
        if len(entry) != 2 or entry[0] not in found:  # noqa: PLR2004 - direction and name
            raise ValueError(f"line {number} is not a direction and a domain")
        found[entry[0]].add(entry[1])
    return tuple(sorted(found[LOCAL])), tuple(sorted(found[ABROAD]))


class Agent:
    """One pass of `tick` reads a changed config, probes every group and writes the state.

    A config the agent cannot read keeps the previous one: the relay goes on forwarding. The
    peers, the network list and the own domains of a split group are files of their own, taken
    when they change; an empty or broken list keeps the one the group has, a missing one is
    empty: the panel removed it.
    """

    def __init__(  # noqa: PLR0913  the domains and the resolver are replaced in tests
        self,
        network: Network,
        folder: Path = FOLDER,
        clock: Callable[[], float] = time.time,
        log: Callable[[str], None] = print,
        *,
        domains: Domains | None = None,
        resolver: Resolver | None = None,
    ) -> None:
        self._network = network
        self._folder = folder
        self._config = folder / "config.json"
        self._state = folder / "state.json"
        self._request = folder / "switch.json"
        self._clock = clock
        self._log = log
        self._loaded: float | None = None
        self.settings = Settings((), 5, 3)
        self._watches: dict[int, Watch] = {}
        self._lanes: dict[int, Lane] = {}
        self._networks: dict[int, tuple[str, ...]] = {}
        self._resolver = resolver if resolver is not None else Resolver(folder, clock, log)
        self._domains = (
            domains if domains is not None else Domains(clock, ready=self._resolver.ready)
        )
        self._files = ChangedFiles(folder)
        # Ports whose routing changed: their clients' conntrack entries go with the new rules.
        self._rerouted: set[int] = set()
        self._traffic = Traffic()
        # Split ports whose clone or uplink was not built whole, and when a lost clone came back.
        self._unbuilt: set[int] = set()
        self._restored: dict[int, int] = {}
        self._dirty = True
        self._remembered, self._modes = self._previous_choice()
        self._answer: dict[str, str] | None = None

    def tick(self) -> None:
        self._reload()
        self._take_split_files()
        if self._domains.poll() or self._resolver.stale():
            self._dirty = True
        now = int(self._clock())
        gone = self._repair(now)
        moved = set(self._rerouted)
        requested = self._take_request()
        asked = self._switch(*requested, now, gone) if requested is not None else None
        for port, watch in self._watches.items():
            if port in gone:
                continue  # no service interface to probe the members with
            before = watch.active
            switched = watch.check(functools.partial(self._network.probe, watch.group), now)
            if switched:
                self._log(f"group {port}: {before or 'none'} -> {watch.active}")
            switched = switched or port == asked
            lane = self._lanes.get(port)
            if lane is not None and port not in self._unbuilt:
                switched = self._steer(watch, lane, switched, now)
            if switched:
                moved.add(port)
            else:
                watch.observe(self._network.flows(port))
        if moved or self._dirty:
            self._traffic.keep(self._network.counters())
            self._network.forward(self._rules())
            for port in sorted(moved):
                self._network.forget(port)
            self._dirty = False
            self._rerouted.clear()
        self._write_state(now)

    def run(self) -> None:
        """Tick until the process is told to stop, then stop the resolver and the lookups."""
        try:
            while True:
                started = self._clock()
                try:
                    self.tick()
                except (OSError, subprocess.SubprocessError) as error:
                    self._log(f"tick failed: {error}")
                    self._dirty = True
                time.sleep(max(0.0, self.settings.check_interval - (self._clock() - started)))
        finally:
            self.close()

    def close(self) -> None:
        self._resolver.stop()
        self._domains.close()

    def _reload(self) -> None:
        try:
            changed = self._config.stat().st_mtime
        except FileNotFoundError:
            return
        if changed == self._loaded:
            return
        self._loaded = changed
        try:
            settings = Settings.parse(self._config.read_text(encoding="utf-8"))
        except ValueError as error:
            self._log(f"config ignored: {error}")
            return
        self._apply(settings)

    def _apply(self, settings: Settings) -> None:
        ports = {group.port for group in settings.groups}
        for port in set(self._watches) - ports:
            self._network.drop(port)
            del self._watches[port]
            self._forget_split(port)
        for group in settings.groups:
            self._network.prepare(group)
            watch = self._watches.get(group.port)
            if watch is None:
                active = self._remembered.get(group.port)
                self._watches[group.port] = Watch(group, settings.failures, active)
            else:
                watch.update(group, settings.failures)
            self._route(group, settings)
        self.settings = settings
        self._dirty = True

    def _route(self, group: Group, settings: Settings) -> None:
        """Set the group up for the routing its config asks; the clone is (re)applied next."""
        port, lane = group.port, self._lanes.get(group.port)
        if group.split is None:
            if lane is not None:
                self._network.unclone(port)
                self._forget_split(port)
                self._rerouted.add(port)
            return
        if lane is None:
            mode = self._modes.pop(port, SPLIT)
            self._lanes[port] = Lane(settings.failures, settings.recovery, mode)
            self._rerouted.add(port)
            self._files.forget(_networks_file(port))
            self._files.forget(_domains_file(port))
        else:
            lane.update(settings.failures, settings.recovery)
        self._files.forget(_peers_file(port))

    def _forget_split(self, port: int) -> None:
        self._lanes.pop(port, None)
        self._networks.pop(port, None)
        self._domains.drop(port)
        self._unbuilt.discard(port)
        self._restored.pop(port, None)

    def _take_split_files(self) -> None:
        """Apply a changed peers file, network list or domain list of each split group."""
        for port, lane in self._lanes.items():
            group = self._watches[port].group
            cloned = self._files.changed(_peers_file(port)) and self._clone(group, lane)
            # A clone created anew has no tc rules: the limits go on again after every clone.
            if self._files.changed(_speed_file(port)) or cloned:
                self._take_speed(port)
            if self._files.changed(_networks_file(port)):
                self._take_networks(port)
            if self._files.changed(_domains_file(port)):
                self._take_domains(port)

    def _clone(self, group: Group, lane: Lane) -> bool:
        """Build or refresh the clone and the uplink of a split group; False if not all of it."""
        try:
            self._network.clone(group)
            if lane.endpoint is not None:
                self._network.point(group, lane.endpoint)
        except (OSError, subprocess.SubprocessError) as error:
            self._log(f"group {group.port}: clone not applied: {error}")
            self._unbuilt.add(group.port)
            return False
        self._unbuilt.discard(group.port)
        return True

    def _repair(self, now: int) -> set[int]:
        """Build again every interface that is gone; the ports whose service interface still is.

        A group that fails is tried again the next round and does not hold the others up.
        """
        gone = set()
        for port, watch in self._watches.items():
            group = watch.group
            if not self._network.running(group.interface):
                try:
                    self._network.prepare(group)
                    self._log(f"group {port}: {group.interface} restored")
                except (OSError, subprocess.SubprocessError) as error:
                    self._log(f"group {port}: {group.interface} not restored: {error}")
                    gone.add(port)
            lane = self._lanes.get(port)
            if lane is not None:
                self._repair_clone(group, lane, now)
        return gone

    def _repair_clone(self, group: Group, lane: Lane, now: int) -> None:
        port = group.port
        lost = not self._network.running(group.clone_interface, port)
        whole = not lost and port not in self._unbuilt
        if whole and self._network.running(group.uplink_interface):
            return
        if not self._clone(group, lane):
            return
        self._take_speed(port)  # a new interface has no tc rules
        if lost:
            self._restored[port] = now
        self._log(f"group {port}: clone and uplink restored")

    def _take_speed(self, port: int) -> None:
        script = self._folder / _speed_file(port)
        if not script.exists():
            return
        try:
            self._network.limit(script)
        except (OSError, subprocess.SubprocessError) as error:
            self._log(f"group {port}: speed limits not applied: {error}")

    def _take_networks(self, port: int) -> None:
        try:
            text = (self._folder / _networks_file(port)).read_text(encoding="utf-8")
            networks = parse_networks(text)
        except FileNotFoundError:
            networks = ()
        except ValueError as error:
            self._log(f"group {port}: network list ignored: {error}")
            return
        if networks != self._networks.get(port):
            self._networks[port] = networks
            self._dirty = True

    def _take_domains(self, port: int) -> None:
        try:
            text = (self._folder / _domains_file(port)).read_text(encoding="utf-8")
            local, abroad = parse_domains(text)
        except FileNotFoundError:
            local, abroad = (), ()
        except ValueError as error:
            self._log(f"group {port}: domain list ignored: {error}")
            return
        if self._domains.set(port, local, abroad):
            self._dirty = True

    def _steer(self, watch: Watch, lane: Lane, switched: bool, now: int) -> bool:
        """One round of a split group: keep the uplink on its member and count its check.

        True when the group's rules change: its mode changed, or in the forward fallback the
        group moved to another member.
        """
        group = watch.group
        reroute = switched and not lane.split
        if watch.active is not None and (
            lane.endpoint is None or (lane.split and lane.endpoint != watch.active)
        ):
            lane.point(watch.active)
            self._network.point(group, watch.active)
            return reroute  # the new handshake is under way: the next round checks it
        if lane.endpoint is None:
            return reroute
        alive = self._network.uplink_alive(group, self.settings.uplink_check)
        change = lane.record(alive, watch, now)
        if change == Lane.POINT and lane.endpoint is not None:
            self._log(f"group {group.port}: uplink -> {lane.endpoint}")
            self._network.point(group, lane.endpoint)
        elif change == Lane.REROUTE:
            self._log(f"group {group.port}: {lane.mode} mode, member {watch.active}")
            return True
        return reroute

    def _rules(self) -> str:
        """The rules of every group; the resolver runs before its queries are redirected."""
        routes: dict[int, Backend | None] = {}
        split: dict[int, Split] = {}
        for port, watch in self._watches.items():
            lane = self._lanes.get(port)
            if lane is not None and lane.split and watch.group.split is not None:
                split[port] = watch.group.split
            else:
                routes[port] = watch.active
        serving = self._resolver.serve([group.subnet for group in split.values()])
        splits = [self._split_route(port, group, serving) for port, group in split.items()]
        return ruleset(routes, splits)

    def _split_route(self, port: int, split: Split, serving: bool) -> SplitRoute:
        local, abroad = self._domains.addresses(port)
        dns = split.dns if serving else ()
        networks = self._networks.get(port, ())
        dns_all = serving and split.dns_all
        return SplitRoute(
            port, split.subnet, networks, local, abroad, dns, split.list_mode, dns_all
        )

    def _take_request(self) -> tuple[str, int, Backend] | None:
        """The switch request of the panel, removed so it is done once; a bad one is dropped."""
        try:
            text = self._request.read_text(encoding="utf-8")
        except FileNotFoundError:
            return None
        self._request.unlink(missing_ok=True)
        try:
            data = json.loads(text)
            if data.get("version") != FORMAT_VERSION:
                raise ValueError(f"unknown request version {data.get('version')!r}")
            return str(data["id"]), int(data["port"]), Backend.from_dict(data["backend"])
        except (ValueError, KeyError, TypeError, AttributeError) as error:
            self._log(f"switch request ignored: {error!r}")
            return None

    def _switch(
        self, request: str, port: int, backend: Backend, now: int, gone: set[int]
    ) -> int | None:
        """Do the switch the panel asked for; the moved port, if any."""
        watch = self._watches.get(port)
        before = watch.active if watch else None
        if watch is None:
            outcome = UNKNOWN_GROUP
        else:
            probe = functools.partial(self._network.probe, watch.group)
            outcome = watch.switch_to(backend, (lambda _: False) if port in gone else probe, now)
        self._log(f"group {port}: switch to {backend} asked: {outcome}")
        self._answer = {"id": request, "outcome": outcome}
        if outcome != SWITCHED:
            return None
        self._log(f"group {port}: {before or 'none'} -> {backend}")
        return port

    def _previous_choice(self) -> tuple[dict[int, Backend], dict[int, str]]:
        """The active members and split modes of the last run: a restarted agent stays on them."""
        try:
            groups = json.loads(self._state.read_text(encoding="utf-8"))["groups"]
            active = {
                int(group["port"]): Backend.from_dict(group["active"])
                for group in groups
                if group.get("active")
            }
            modes = {
                int(group["port"]): group["mode"]
                for group in groups
                if group.get("routing") == SPLIT and group.get("mode") in (SPLIT, FORWARD)
            }
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            return {}, {}
        return active, modes

    def _write_state(self, now: int) -> None:
        current = self._network.counters()
        groups = [
            {
                **watch.state(self._traffic.clients(port, current)),
                **self._split_state(port, current),
            }
            for port, watch in sorted(self._watches.items())
        ]
        data: dict[str, Any] = {
            "version": FORMAT_VERSION,
            "updated_at": now,
            "groups": groups,
            "resolver": self._resolver_state(),
        }
        if self._answer is not None:
            data["switch"] = self._answer
        write_state(self._state, data)

    def _resolver_state(self) -> dict[str, str]:
        state = self._resolver.state()
        if self._domains.failure:
            state["lookup_error"] = self._domains.failure
        return state

    def _split_state(self, port: int, current: Mapping[str, int]) -> dict[str, Any]:
        lane = self._lanes.get(port)
        if lane is None:
            return {"routing": FORWARD, "mode": FORWARD}
        direct = self._traffic.direct(port, current)
        group = self._watches[port].group
        return {
            "client_alive": self._network.running(group.clone_interface, port),
            "restored_at": self._restored.get(port),
            "bytes_direct_from_clients": direct[0],
            "bytes_direct_to_clients": direct[1],
            "routing": SPLIT,
            "mode": lane.mode,
            "mode_changed_at": lane.changed_at,
            "uplink": lane.state(),
            "networks": len(self._networks.get(port, ())),
        }


def _peers_file(port: int) -> str:
    return f"peers-{port}.conf"


def _speed_file(port: int) -> str:
    return f"speed-{port}.sh"


def _networks_file(port: int) -> str:
    return f"networks-{port}.txt"


def _domains_file(port: int) -> str:
    return f"domains-{port}.txt"


class Shell:
    """The real container network: amneziawg-go, awg, ip, nft, conntrack and ping."""

    def __init__(self, folder: Path = FOLDER, timeout: float = PROBE_TIMEOUT) -> None:
        self._folder = folder
        self._timeout = timeout
        self._uplinks = {"awg": AwgChannel(folder)}

    def prepare(self, group: Group) -> None:
        name, service = group.interface, group.service
        awg.create(name)
        text = awg.interface_config(service["private_key"], service["awg_params"])
        write_secret(self._folder / f"{name}.conf", text)
        write_secret(self._folder / f"{name}.psk", f"{service['preshared_key']}\n")
        run("awg", "setconf", name, str(self._folder / f"{name}.conf"))
        run("ip", "link", "set", name, "up")

    def running(self, interface: str, port: int | None = None) -> bool:
        return awg.running(interface, port)

    def drop(self, port: int) -> None:
        awg.remove(f"lr{port}")
        self.unclone(port)

    def probe(self, group: Group, backend: Backend) -> bool:
        name, key = group.interface, str(group.service["server_public_key"])
        ok("awg", "set", name, "peer", key, "remove")
        psk = str(self._folder / f"{name}.psk")
        # Listen port 0 binds a new random port, so the handshake is a new flow.
        run(
            "awg", "set", name, "listen-port", "0", "peer", key, "preshared-key", psk,
            "endpoint", str(backend), "persistent-keepalive", "25",
        )  # fmt: skip
        deadline = time.monotonic() + self._timeout
        while time.monotonic() < deadline:
            if awg.handshaken(run("awg", "show", name, "latest-handshakes")):
                return True
            time.sleep(_PROBE_POLL)
        return False

    def forward(self, rules: str) -> None:
        nft.apply(rules)

    def forget(self, port: int) -> None:
        # conntrack exits 1 when there was nothing to delete.
        ok("conntrack", "-D", "-p", "udp", "--orig-port-dst", str(port))

    def flows(self, port: int) -> list[Flow]:
        found = subprocess.run(
            ["conntrack", "-L", "-p", "udp", "--orig-port-dst", str(port)],
            capture_output=True, text=True, check=False,
        )  # fmt: skip
        return parse_flows(found.stdout)

    def counters(self) -> dict[str, int]:
        return nft.read_counters(TABLE)

    def clone(self, group: Group) -> None:
        split, name = _split_of(group), group.clone_interface
        awg.create(name)
        text = awg.interface_config(
            split.clone["private_key"], split.clone["awg_params"], listen_port=group.port
        )
        try:
            peers = (self._folder / _peers_file(group.port)).read_text(encoding="utf-8")
        except FileNotFoundError:
            peers = ""
        write_secret(self._folder / f"{name}.conf", f"{text}\n{peers}")
        # syncconf keeps the sessions of the peers that stay.
        run("awg", "syncconf", name, str(self._folder / f"{name}.conf"))
        run("ip", "address", "replace", str(split.clone["address"]), "dev", name)
        run("ip", "link", "set", name, "up")
        self._uplinks[split.kind].open(group.uplink_interface, split.uplink)
        mark = str(group.mark)
        run("ip", "route", "replace", "default", "dev", group.uplink_interface, "table", mark)
        if f"fwmark {hex(group.mark)} lookup {mark}" not in run("ip", "rule", "show"):
            run("ip", "rule", "add", "fwmark", mark, "lookup", mark)

    def unclone(self, port: int) -> None:
        awg.remove(f"lg{port}")
        awg.remove(f"ifb_lg{port}")
        for uplink in self._uplinks.values():
            uplink.close(f"lu{port}")
        mark = str(MARK_BASE + port)
        ok("ip", "rule", "del", "fwmark", mark, "lookup", mark)

    def limit(self, script: Path) -> None:
        run("sh", str(script))

    def point(self, group: Group, backend: Backend) -> None:
        split = _split_of(group)
        self._uplinks[split.kind].point(group.uplink_interface, split.uplink, str(backend))

    def uplink_alive(self, group: Group, target: str) -> bool:
        return self._uplinks[_split_of(group).kind].alive(group.uplink_interface, target)


def _split_of(group: Group) -> Split:
    if group.split is None:
        raise ValueError(f"group {group.port} is not split")
    return group.split


def parse_flows(text: str) -> list[Flow]:
    """Client entries from `conntrack -L` text; the probes of the agent are left out.

    A client entry went through DNAT: its answer comes from another address than the one it was
    sent to. A probe goes from the relay straight to the member.
    """
    flows = []
    for line in text.splitlines():
        pairs = [token.split("=", 1) for token in line.split() if "=" in token]
        sources = [value for key, value in pairs if key == "src"]
        targets = [value for key, value in pairs if key == "dst"]
        if len(sources) != len(targets) or len(sources) < DIRECTIONS:
            continue
        (client, member), (sent_to, _) = sources[:2], targets[:2]
        if sent_to != member:
            flows.append(Flow(client, member, "[UNREPLIED]" not in line))
    return flows


def _exit(_signal: int, _frame: object) -> None:
    """`docker stop` sends SIGTERM: leave through `Agent.run`, which closes what it started."""
    sys.exit(0)


if __name__ == "__main__":  # pragma: no cover - runs in the relay container
    signal.signal(signal.SIGTERM, _exit)
    agent = Agent(Shell(), log=lambda line: print(line, file=sys.stderr, flush=True))
    agent.run()
