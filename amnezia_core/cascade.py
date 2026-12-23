"""Config of the cascade agent: entries, exits and the routing rules of a server.

The agent on an entry server takes the clients' traffic from the containers of the WireGuard
family (entries) and sends it out through exits: an AmneziaWG server or a SOCKS5 proxy. The rules
are tried in order and the first match decides. The panel writes the config; the clients, networks
and domains of a rule come in files of their own, so issuing a key does not rewrite the config.

`cascade_exits` describes the exits, `cascade_files` has the formats of those files, `cascade_nft`
turns it all into nftables and policy routing, `cascade_state` reads what the agent reports. These
modules and `json_fields` need only the standard library and Python 3.11: the agent runs them too.
"""

import json
import re
from collections.abc import Iterable
from dataclasses import dataclass
from enum import StrEnum
from ipaddress import IPv4Address, IPv4Network
from typing import Any

from amnezia_core.cascade_exits import Exit, check
from amnezia_core.errors import CascadeFormatError
from amnezia_core.json_fields import Fields

FORMAT_VERSION = 1
# Seconds between checks of an exit, failures in a row that take it out of use and good checks
# in a row that bring it back.
DEFAULT_CHECK_INTERVAL = 10
DEFAULT_FAILURES = 3
DEFAULT_RECOVERY = 3
# The number of an entry is an octet of its link and the low byte of the connection mark.
MAX_ENTRY = 254
# The links between the agent and the entries: 10.255.<entry>.0/30.
LINK_NETWORK = IPv4Network("10.255.0.0/16")

_CONTAINER = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]*")
_INTERFACE = re.compile(r"[A-Za-z0-9_-]{1,15}")


@dataclass(frozen=True)
class Entry:
    """A container whose clients the agent serves: its interface and the subnet of its clients.

    Two entries may have the same subnet: a client is known by its entry and address.
    """

    number: int
    container: str
    interface: str
    subnet: IPv4Network

    def __post_init__(self) -> None:
        check(1 <= self.number <= MAX_ENTRY, f"Entry number {self.number} is out of range.")
        check(_CONTAINER.fullmatch(self.container), "An entry has a bad container name.")
        check(_INTERFACE.fullmatch(self.interface), "An entry has a bad interface name.")
        check(
            not self.subnet.overlaps(LINK_NETWORK),
            f"The subnet of entry {self.number} overlaps the links of the agent.",
        )

    @property
    def link(self) -> str:
        """The agent's end of the veth pair with the container."""
        return f"lcx{self.number}"

    @property
    def agent_address(self) -> IPv4Address:
        return LINK_NETWORK[self.number * 256 + 1]

    @property
    def container_address(self) -> IPv4Address:
        return LINK_NETWORK[self.number * 256 + 2]

    def to_dict(self) -> dict[str, Any]:
        return {
            "number": self.number,
            "container": self.container,
            "interface": self.interface,
            "subnet": str(self.subnet),
        }

    @classmethod
    def read(cls, data: Fields) -> "Entry":
        return cls(
            data.integer("number"),
            data.string("container"),
            data.string("interface"),
            data.network("subnet"),
        )


class Action(StrEnum):
    EXITS = "exits"
    DIRECT = "direct"
    BLOCK = "block"


class OnFailure(StrEnum):
    """What a rule does while it has no working exit. `next` tries its exits in order and
    blocks when none works."""

    DIRECT = "direct"
    BLOCK = "block"
    NEXT = "next"


@dataclass(frozen=True)
class Rule:
    """Whose traffic to where goes which way.

    `selected`: only the clients of the rule's file, otherwise every client. `everywhere`: any
    address, otherwise the networks and the domains of the rule's files. Both are explicit, so
    an empty file never widens a rule to everyone or everything.
    With `balance` the clients are shared among the working exits.
    """

    number: int
    action: Action
    exits: tuple[int, ...] = ()
    balance: bool = False
    on_failure: OnFailure = OnFailure.BLOCK
    selected: bool = False
    everywhere: bool = False
    networks: bool = False
    domains: bool = False

    def __post_init__(self) -> None:
        name = f"Rule {self.number}"
        check(self.number >= 1, f"{name} has a bad number.")
        check(
            self.everywhere != (self.networks or self.domains),
            f"{name} needs either all traffic or networks and domains.",
        )
        check(
            bool(self.exits) == (self.action is Action.EXITS),
            f"{name} needs exits exactly when it sends the traffic to them.",
        )
        check(len(set(self.exits)) == len(self.exits), f"{name} lists an exit twice.")
        in_order = self.on_failure is OnFailure.NEXT
        check(not (self.balance and in_order), f"{name} both balances its exits and orders them.")
        check(
            (len(self.exits) > 1) == (self.balance or in_order),
            f"{name} needs several exits exactly when it balances or orders them.",
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "number": self.number,
            "action": str(self.action),
            "exits": list(self.exits),
            "balance": self.balance,
            "on_failure": str(self.on_failure),
            "selected": self.selected,
            "everywhere": self.everywhere,
            "networks": self.networks,
            "domains": self.domains,
        }

    @classmethod
    def read(cls, data: Fields) -> "Rule":
        return cls(
            number=data.integer("number"),
            action=data.choice(Action, "action"),
            exits=data.integers("exits"),
            balance=data.boolean("balance"),
            on_failure=data.choice(OnFailure, "on_failure"),
            selected=data.boolean("selected"),
            everywhere=data.boolean("everywhere"),
            networks=data.boolean("networks"),
            domains=data.boolean("domains"),
        )


@dataclass(frozen=True)
class RelayCheck:
    """The ping a relay of a server group sends through an entry to see that the server works:
    it goes straight out, past the rules, or a rule that blocks would take the server out."""

    entry: int
    source: IPv4Address
    target: IPv4Address

    def to_dict(self) -> dict[str, Any]:
        return {"entry": self.entry, "source": str(self.source), "target": str(self.target)}

    @classmethod
    def read(cls, data: Fields) -> "RelayCheck":
        return cls(data.integer("entry"), data.address("source"), data.address("target"))


@dataclass(frozen=True)
class CascadeConfig:
    """Everything the agent of a server needs, the rules in the order they are tried.

    The file holds private keys and passwords: the panel writes it readable by root only.
    """

    entries: tuple[Entry, ...]
    exits: tuple[Exit, ...] = ()
    rules: tuple[Rule, ...] = ()
    check_interval: int = DEFAULT_CHECK_INTERVAL
    failures: int = DEFAULT_FAILURES
    recovery: int = DEFAULT_RECOVERY
    relay_checks: tuple[RelayCheck, ...] = ()

    def __post_init__(self) -> None:
        check(
            min(self.check_interval, self.failures, self.recovery) >= 1,
            "check_interval, failures and recovery must be at least 1.",
        )
        numbered: tuple[tuple[str, Iterable[Entry | Exit | Rule]], ...] = (
            ("entries", self.entries),
            ("exits", self.exits),
            ("rules", self.rules),
        )
        for name, items in numbered:
            check(_distinct(item.number for item in items), f"Two {name} share a number.")
        check(
            _distinct(entry.container for entry in self.entries), "Two entries share a container."
        )
        known = {way_out.number for way_out in self.exits}
        for rule in self.rules:
            check(known.issuperset(rule.exits), f"Rule {rule.number} has an unknown exit.")
        entries = {entry.number for entry in self.entries}
        check(
            entries.issuperset(ping.entry for ping in self.relay_checks),
            "A relay check has an unknown entry.",
        )

    def to_json(self) -> str:
        data = {
            "version": FORMAT_VERSION,
            "check_interval": self.check_interval,
            "failures": self.failures,
            "recovery": self.recovery,
            "entries": [entry.to_dict() for entry in self.entries],
            "exits": [way_out.to_dict() for way_out in self.exits],
            "rules": [rule.to_dict() for rule in self.rules],
        }
        if self.relay_checks:
            data["relay_checks"] = [ping.to_dict() for ping in self.relay_checks]
        return json.dumps(data, indent=2) + "\n"

    @classmethod
    def from_json(cls, text: str) -> "CascadeConfig":
        data = Fields.document(text, FORMAT_VERSION, CascadeFormatError)
        pings = data.objects("relay_checks") if data.has("relay_checks") else ()
        return cls(
            relay_checks=tuple(map(RelayCheck.read, pings)),
            entries=tuple(Entry.read(item) for item in data.objects("entries")),
            exits=tuple(Exit.read(item) for item in data.objects("exits")),
            rules=tuple(Rule.read(item) for item in data.objects("rules")),
            check_interval=data.integer("check_interval"),
            failures=data.integer("failures"),
            recovery=data.integer("recovery"),
        )


def _distinct(values: Iterable[object]) -> bool:
    found = list(values)
    return len(set(found)) == len(found)
