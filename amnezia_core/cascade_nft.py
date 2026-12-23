"""Cascade rules as nftables and policy routing of the agent's network namespace.

The first packet of a connection meets the rules in order, and the choice stays in the connection
mark: the low byte is the entry, the next 20 bits the exit. Later packets of the client take the
exit bits as the packet mark, answers take the entry byte, and `ip rule` turns either into a
routing table. So a new set of rules moves new connections only. After an exit failed or is gone
the agent deletes its connections by `exit_mark` and `EXIT_MASK`; they start again by the rules.

Nothing leaks past the rules: a packet of a client without a mark, or with the mark of an exit
that has no interface, meets an unreachable route.
"""

from collections.abc import Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from ipaddress import IPv4Address, IPv4Network, collapse_addresses

from agent_kit import nft
from amnezia_core.cascade import (
    Action,
    CascadeConfig,
    Entry,
    OnFailure,
    Rule,
)
from amnezia_core.cascade_exits import MAX_EXIT, Exit
from amnezia_core.cascade_files import Client
from amnezia_core.errors import CascadeFormatError

TABLE = "lamnezia_cascade"
# The interface of the agent container to the internet.
UPLINK = "eth0"

ENTRY_MASK = 0xFF
EXIT_MASK = 0xFFFFF00
_EXIT_SHIFT = 8
DIRECT_MARK = (MAX_EXIT + 1) << _EXIT_SHIFT

_ENTRY_TABLES = 7200
_EXIT_TABLES = 10000
# Rules of one kind share a preference; all come before the main table (32766).
_ENTRY_PREFERENCE = 200
_EXIT_PREFERENCE = 300
# An exit may give the agent the address some client of an entry has: the answers to that client
# take the way of their entry before they can match a local address.
_LOCAL_PREFERENCE = 350
_UNREACHABLE_PREFERENCE = 400

_LINK_LOCAL = "169.254.0.0/16"
# Private and special networks, always past the rules.
_PRIVATE_NETWORKS = (
    "0.0.0.0/8", "10.0.0.0/8", "100.64.0.0/10", "127.0.0.0/8",
    "172.16.0.0/12", "192.168.0.0/16", "224.0.0.0/3",
)  # fmt: skip


def exit_mark(number: int) -> int:
    """The exit bits of the connections that go through the exit."""
    return number << _EXIT_SHIFT


@dataclass(frozen=True)
class RuleData:
    """What the files of a rule hold: its clients, its networks and the addresses its domains
    resolved to. `shares` maps the clients of a balanced rule to their exits."""

    clients: tuple[Client, ...] | None = None
    networks: tuple[IPv4Network, ...] = ()
    addresses: tuple[IPv4Address, ...] = ()
    shares: Mapping[Client, int] = field(default_factory=dict)


def ruleset(
    config: CascadeConfig,
    data: Mapping[int, RuleData],
    working: Collection[int],
    without_udp: Collection[int] = (),
) -> str:
    """The whole table for one `nft -f`. `working` are the numbers of the exits that pass their
    checks; for the UDP traffic of a rule those `without_udp` are as failed ones.

    CascadeFormatError when a rule has no clients or networks read yet: applied without them it
    would let their traffic past.
    """
    usable = {way.number: way for way in config.exits if way.enabled and way.number in working}
    parts = [
        _RulePart(rule, data.get(rule.number, RuleData()), usable, without_udp)
        for rule in config.rules
    ]
    links = [way.link for way in config.exits]
    body = [
        *nft.network_set("private_nets", _PRIVATE_NETWORKS),
        *(line for part in parts for line in part.sets()),
        *_chain("chosen", [f"meta mark set ct mark and {EXIT_MASK:#x}"]),
        *_chain("directly", [f"ct mark set ct mark or {DIRECT_MARK:#x} goto chosen"]),
        *(line for part in parts for line in _chain(part.name, part.verdicts())),
        *_chain("zones", _zones(config.entries), "filter hook prerouting priority raw"),
        *_chain("steer", _steer(config.entries, parts), "filter hook prerouting priority mangle"),
        *_chain("pass", _FORWARD, "filter hook forward priority filter", policy="drop"),
        *_chain("own", _INPUT, "filter hook input priority filter", policy="drop"),
        *_chain(
            "leave",
            [f"oifname {{ {', '.join(_quoted([UPLINK, *links]))} }} masquerade"],
            "nat hook postrouting priority srcnat",
        ),
    ]
    return nft.table(TABLE, body)


def policy_rules(config: CascadeConfig) -> tuple[str, ...]:
    """Lines for `ip -batch` the agent runs first, before nftables, the exits and the links.

    Every table gets a last-resort unreachable route, so an exit without its interface, or one
    not up yet, holds its traffic. They go to a clean namespace: `ip rule add` adds duplicates.
    """
    lines = [f"rule add pref {_LOCAL_PREFERENCE} lookup local", "rule del pref 0"]
    lines += [
        f"rule add pref {_UNREACHABLE_PREFERENCE} iif {entry.link} unreachable"
        for entry in config.entries
    ]
    lines.append(
        f"rule add pref {_EXIT_PREFERENCE} fwmark {DIRECT_MARK:#x}/{EXIT_MASK:#x} lookup main"
    )
    for entry in config.entries:
        lines += _marked_table(
            _ENTRY_PREFERENCE, f"{entry.number:#x}/{ENTRY_MASK | EXIT_MASK:#x}", _entry_table(entry)
        )
    for way in config.exits:
        mark = f"{exit_mark(way.number):#x}/{EXIT_MASK:#x}"
        lines += _marked_table(_EXIT_PREFERENCE, mark, _exit_table(way))
    return tuple(lines)


def entry_route(entry: Entry) -> str:
    """The way back to the clients of an entry, once its link is up; a line for `ip -batch`."""
    return (
        f"route replace {entry.subnet} via {entry.container_address} dev {entry.link} "
        f"table {_entry_table(entry)}"
    )


def exit_route(way: Exit) -> str:
    """The way out through an exit, once its interface is up; a line for `ip -batch`."""
    return f"route replace default dev {way.link} metric 1 table {_exit_table(way)}"


def _entry_table(entry: Entry) -> int:
    return _ENTRY_TABLES + entry.number


def _exit_table(way: Exit) -> int:
    return _EXIT_TABLES + way.number


def _marked_table(preference: int, mark: str, table: int) -> list[str]:
    return [
        f"route replace unreachable default metric 9999 table {table}",
        f"rule add pref {preference} fwmark {mark} lookup {table}",
    ]


# A client may open connections, everyone else only answers them. The second line repeats what
# the routing tables hold: only traffic sent directly leaves by the uplink.
_FORWARD = (
    "tcp flags syn tcp option maxseg size set rt mtu",
    f'iifname "lcx*" oifname "{UPLINK}" ct mark and {EXIT_MASK:#x} != {DIRECT_MARK:#x} drop',
    'iifname "lcx*" accept',
    "ct state established,related accept",
)


# Nothing opens a connection to the agent itself: neither a client nor a foreign exit.
_INPUT = ('iifname "lo" accept', "ct state established,related accept")


def _zones(entries: Iterable[Entry]) -> list[str]:
    """A conntrack zone per entry: clients of two entries may have the same address and port."""
    return [f'iifname "{entry.link}" ct original zone set {entry.number}' for entry in entries]


def _steer(entries: Iterable[Entry], parts: "Iterable[_RulePart]") -> list[str]:
    return [
        f'iifname != "lcx*" meta mark set ct mark and {ENTRY_MASK:#x} accept',
        "ct state invalid drop",
        f"ip daddr {_LINK_LOCAL} drop",
        f"ct mark and {EXIT_MASK:#x} != 0x0 goto chosen",
        *(f'iifname "{entry.link}" ct mark set {entry.number:#x}' for entry in entries),
        "ct mark 0x0 drop",
        "ip daddr @private_nets goto directly",
        *(line for part in parts for line in part.matches()),
        "goto directly",
    ]


class _RulePart:
    """One rule in the table: its sets, the lines that match its traffic and its own chain,
    which decides the way. Until the choice is made the connection mark is the bare entry."""

    def __init__(
        self,
        rule: Rule,
        data: RuleData,
        usable: Mapping[int, Exit],
        without_udp: Collection[int],
    ) -> None:
        if rule.selected and data.clients is None:
            raise CascadeFormatError(f"Rule {rule.number} has no clients read.")
        if rule.networks and not data.networks:
            raise CascadeFormatError(f"Rule {rule.number} has no networks read.")
        self._rule = rule
        self._data = data
        self._exits = [usable[number] for number in rule.exits if number in usable]
        self._udp_exits = [way for way in self._exits if way.number not in without_udp]
        self.name = f"rule_{rule.number}"

    def sets(self) -> list[str]:
        rule, data, lines = self._rule, self._data, list[str]()
        if rule.selected:
            clients = [_client(client) for client in sorted(set(data.clients or ()))]
            lines += _set(f"set {self._set('clients')}", "mark . ipv4_addr", clients)
        if rule.networks:
            networks = [str(network) for network in collapse_addresses(data.networks)]
            lines += nft.network_set(self._set("nets"), networks)
        if rule.domains:
            addresses = [str(address) for address in sorted(set(data.addresses))]
            lines += _set(f"set {self._set('names')}", "ipv4_addr", addresses)
        if rule.balance:
            lines += self._share_map("shares", self._exits)
            if self._splits_udp:
                lines += self._share_map("udp_shares", self._udp_exits)
        return lines

    def matches(self) -> list[str]:
        """The lines that send the traffic of the rule to its chain."""
        rule = self._rule
        who = f"ct mark . ip saddr @{self._set('clients')} " if rule.selected else ""
        if rule.everywhere:
            return [f"{who}goto {self.name}"]
        kinds = [("nets", rule.networks), ("names", rule.domains)]
        return [
            f"{who}ip daddr @{self._set(kind)} goto {self.name}" for kind, used in kinds if used
        ]

    def verdicts(self) -> list[str]:
        """The lines of the rule's chain; UDP has its own when some exit does not carry it."""
        if self._rule.action is Action.DIRECT:
            return ["goto directly"]
        if self._rule.action is Action.BLOCK:
            return ["drop"]
        lines = self._ways("shares", self._exits)
        if not self._splits_udp:
            return lines
        udp = [f"meta l4proto udp {line}" for line in self._ways("udp_shares", self._udp_exits)]
        return [*udp, *lines]

    @property
    def _splits_udp(self) -> bool:
        return self._udp_exits != self._exits

    def _ways(self, shares: str, exits: Sequence[Exit]) -> list[str]:
        if not exits:
            failed = self._rule.on_failure is OnFailure.DIRECT
            return ["goto directly"] if failed else ["drop"]
        # The first exit also takes a client the agent has not given a share yet.
        lines = [f"ct mark set ct mark or {exit_mark(exits[0].number):#x} goto chosen"]
        if self._rule.balance:
            shared = f"ct mark set ct mark . ip saddr map @{self._set(shares)} goto chosen"
            lines.insert(0, shared)
        return lines

    def _share_map(self, name: str, exits: Sequence[Exit]) -> list[str]:
        """The exit of each client as the whole connection mark; one that does not work is left
        out, and its clients go to the first exit until the agent moves them."""
        numbers = {way.number for way in exits}
        elements = [
            f"{_client(client)} : {exit_mark(number) | client.entry:#x}"
            for client, number in sorted(self._data.shares.items())
            if number in numbers
        ]
        return _set(f"map {self._set(name)}", "mark . ipv4_addr : mark", elements)

    def _set(self, name: str) -> str:
        return f"{name}_{self._rule.number}"


def _client(client: Client) -> str:
    return f"{client.entry:#x} . {client.address}"


def _set(head: str, kind: str, elements: Sequence[str]) -> list[str]:
    lines = [f"\t{head} {{", f"\t\ttype {kind}"]
    if elements:
        lines.append("\t\telements = { " + ",\n\t\t\t".join(elements) + " }")
    return [*lines, "\t}"]


def _chain(name: str, rules: Iterable[str], hook: str = "", policy: str = "accept") -> list[str]:
    head = [f"\t\ttype {hook}; policy {policy};"] if hook else []
    return [f"\tchain {name} {{", *head, *(f"\t\t{rule}" for rule in rules), "\t}"]


def _quoted(names: Iterable[str]) -> list[str]:
    return [f'"{name}"' for name in names]
