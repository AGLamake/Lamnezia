"""Cascade rules as nftables and policy routing of the agent's network namespace.

The first packet of a connection meets the rules in order, and the choice stays in the connection
mark: the low byte is the entry, the next 20 bits the exit. Later packets of the client take the
exit bits as the packet mark, answers take the entry byte, and `ip rule` turns either into a
routing table. So a new set of rules moves new connections only. After an exit failed or is gone
the agent deletes its connections by `exit_mark` and `EXIT_MASK`; they start again by the rules.

With domain rules the DNS queries of their clients are redirected to the resolvers of the agent,
which fill the sets of those rules (`cascade_dns`).

Nothing leaks past the rules: a packet of a client without a mark, or with the mark of an exit
that has no interface, meets an unreachable route.
"""

from collections.abc import Collection, Iterable, Mapping

from agent_kit import nft
from amnezia_core.cascade import CascadeConfig, Entry, RelayCheck
from amnezia_core.cascade_dns import resolves, source
from amnezia_core.cascade_dns_nft import passing, redirect_chains
from amnezia_core.cascade_exits import Exit
from amnezia_core.cascade_rule_nft import (
    DIRECT_MARK,
    ENTRY_MASK,
    EXIT_MASK,
    TABLE,
    RuleData,
    RulePart,
    chain,
    exit_mark,
)

# The interface of the agent container to the internet.
UPLINK = "eth0"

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


def ruleset(
    config: CascadeConfig,
    data: Mapping[int, RuleData],
    working: Collection[int],
    without_udp: Collection[int] = (),
    *,
    resolving: bool = False,
) -> str:
    """The whole table for one `nft -f`. `working` are the numbers of the exits that pass their
    checks; for the UDP traffic of a rule those `without_udp` are as failed ones. `resolving`:
    the resolvers run, so the queries of the clients of domain rules are redirected to them.

    CascadeFormatError when a rule has no clients or networks read yet: applied without them it
    would let their traffic past.
    """
    parts = _parts(config, data, working, without_udp)
    links = [way.link for way in config.exits]
    asked = resolving and resolves(config)
    lookups = passing(config, parts) if asked else []
    body = [
        *nft.network_set("private_nets", _PRIVATE_NETWORKS),
        *(line for part in parts for line in part.sets()),
        *chain("chosen", [f"meta mark set ct mark and {EXIT_MASK:#x}"]),
        *chain("directly", [f"ct mark set ct mark or {DIRECT_MARK:#x} goto chosen"]),
        *(line for part in parts for line in chain(part.name, part.verdicts())),
        *chain("zones", _zones(config.entries), "filter hook prerouting priority raw"),
        *chain("steer", _steer(config, parts, lookups), "filter hook prerouting priority mangle"),
        *chain("pass", _FORWARD, "filter hook forward priority filter", policy="drop"),
        *chain(
            "own",
            [*_INPUT, *([_REDIRECTED] if asked else [])],
            "filter hook input priority filter",
            policy="drop",
        ),
        *(redirect_chains(config, parts, working, without_udp, ENTRY_MASK) if asked else []),
        *chain(
            "leave",
            [f"oifname {{ {', '.join(_quoted([UPLINK, *links]))} }} masquerade"],
            "nat hook postrouting priority srcnat",
        ),
    ]
    return nft.table(TABLE, body)


def rebalancing(
    config: CascadeConfig,
    data: Mapping[int, RuleData],
    working: Collection[int],
    without_udp: Collection[int] = (),
) -> str:
    """Only the ways of the balanced rules, for one `nft -f` over a table `ruleset` made with the
    same exits: the lists of networks, which may be long, stay loaded."""
    parts = _parts(config, data, working, without_udp)
    return "".join(f"{line}\n" for part in parts for line in part.rebalancing(TABLE))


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
    if resolves(config):
        for way in config.exits:
            lines += _query_source(way)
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


def _query_source(way: Exit) -> list[str]:
    """What the resolver sends from this address leaves through the exit."""
    address = source(way.number)
    return [
        f"addr add {address}/32 dev lo",
        f"rule add pref {_EXIT_PREFERENCE} from {address} lookup {_exit_table(way)}",
    ]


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
# Only the DNS queries of clients are redirected to the agent.
_REDIRECTED = 'iifname "lcx*" ct status dnat accept'


def _parts(
    config: CascadeConfig,
    data: Mapping[int, RuleData],
    working: Collection[int],
    without_udp: Collection[int],
) -> list[RulePart]:
    usable = {way.number: way for way in config.exits if way.enabled and way.number in working}
    return [
        RulePart(rule, data.get(rule.number, RuleData()), usable, without_udp)
        for rule in config.rules
    ]


def _zones(entries: Iterable[Entry]) -> list[str]:
    """A conntrack zone per entry: clients of two entries may have the same address and port."""
    return [f'iifname "{entry.link}" ct original zone set {entry.number}' for entry in entries]


def _steer(config: CascadeConfig, parts: Iterable[RulePart], lookups: Iterable[str]) -> list[str]:
    return [
        f'iifname != "lcx*" meta mark set ct mark and {ENTRY_MASK:#x} accept',
        "ct state invalid drop",
        f"ip daddr {_LINK_LOCAL} drop",
        f"ct mark and {EXIT_MASK:#x} != 0x0 goto chosen",
        *(f'iifname "{entry.link}" ct mark set {entry.number:#x}' for entry in config.entries),
        "ct mark 0x0 drop",
        *_pings(config.entries, config.relay_checks),
        *lookups,
        "ip daddr @private_nets goto directly",
        *(line for part in parts for line in part.matches()),
        "goto directly",
    ]


def _pings(entries: Iterable[Entry], pings: Iterable[RelayCheck]) -> list[str]:
    """The checks of a relay, which go past the rules."""
    links = {entry.number: entry.link for entry in entries}
    return [
        f'iifname "{links[ping.entry]}" ip saddr {ping.source} ip daddr {ping.target} '
        "icmp type echo-request goto directly"
        for ping in pings
    ]


def _quoted(names: Iterable[str]) -> list[str]:
    return [f'"{name}"' for name in names]
