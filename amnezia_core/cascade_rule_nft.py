"""One rule of the cascade in nftables: its sets, its chain and the marks of connections."""

from collections.abc import Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from ipaddress import IPv4Address, IPv4Network, collapse_addresses

from agent_kit import nft
from amnezia_core.cascade import Action, OnFailure, Rule
from amnezia_core.cascade_exits import MAX_EXIT, Exit
from amnezia_core.cascade_files import Client
from amnezia_core.errors import CascadeFormatError

ENTRY_MASK = 0xFF
EXIT_MASK = 0xFFFFF00
_EXIT_SHIFT = 8
DIRECT_MARK = (MAX_EXIT + 1) << _EXIT_SHIFT


def exit_mark(number: int) -> int:
    """The exit bits of the connections that go through the exit."""
    return number << _EXIT_SHIFT


def exit_number(mark: int) -> int:
    """The exit in the mark of a connection."""
    return (mark & EXIT_MASK) >> _EXIT_SHIFT


@dataclass(frozen=True)
class RuleData:
    """What the files of a rule hold: its clients, its networks and the addresses its domains
    resolved to. `shares` maps the clients of a balanced rule to their exits, and
    `newcomers` is the exit for those who have none yet."""

    clients: tuple[Client, ...] | None = None
    networks: tuple[IPv4Network, ...] = ()
    addresses: tuple[IPv4Address, ...] = ()
    shares: Mapping[Client, int] = field(default_factory=dict)
    newcomers: int | None = None


class RulePart:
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
        for name, elements in self._shares().items():
            lines += _set(f"map {name}", "mark . ipv4_addr : mark", elements)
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

    def rebalancing(self, table: str) -> list[str]:
        """The commands that replace the shares and the chain of a balanced rule."""
        if not self._rule.balance:
            return []
        lines = [f"flush chain ip {table} {self.name}"]
        lines += [f"add rule ip {table} {self.name} {line}" for line in self.verdicts()]
        for name, elements in self._shares().items():
            lines.append(f"flush map ip {table} {name}")
            if elements:
                lines.append(f"add element ip {table} {name} {{ {', '.join(elements)} }}")
        return lines

    @property
    def _splits_udp(self) -> bool:
        return self._udp_exits != self._exits

    def _ways(self, shares: str, exits: Sequence[Exit]) -> list[str]:
        if not exits:
            failed = self._rule.on_failure is OnFailure.DIRECT
            return ["goto directly"] if failed else ["drop"]
        numbers = [way.number for way in exits]
        newcomers = self._data.newcomers if self._data.newcomers in numbers else None
        lines = [f"ct mark set ct mark or {exit_mark(newcomers or numbers[0]):#x} goto chosen"]
        if self._rule.balance:
            shared = f"ct mark set ct mark . ip saddr map @{self._set(shares)} goto chosen"
            lines.insert(0, shared)
        return lines

    def _shares(self) -> dict[str, list[str]]:
        """The maps of a balanced rule by name: the exit of each client as the whole mark."""
        if not self._rule.balance:
            return {}
        maps = {self._set("shares"): self._elements(self._exits)}
        if self._splits_udp:
            maps[self._set("udp_shares")] = self._elements(self._udp_exits, self._exits)
        return maps

    def _elements(self, exits: Sequence[Exit], alive: Sequence[Exit] = ()) -> list[str]:
        """A client of a failed exit is left out until the agent moves it. A client whose exit is
        only `alive`, without UDP, has its UDP on the first of the exits: always the same one."""
        numbers = [way.number for way in exits]
        spare = {way.number: numbers[0] for way in alive} if numbers else {}
        ways = spare | {number: number for number in numbers}
        return [
            f"{_client(client)} : {exit_mark(ways[number]) | client.entry:#x}"
            for client, number in sorted(self._data.shares.items())
            if number in ways
        ]

    def _set(self, name: str) -> str:
        return f"{name}_{self._rule.number}"


def _client(client: Client) -> str:
    return f"{client.entry:#x} . {client.address}"


def _set(head: str, kind: str, elements: Sequence[str]) -> list[str]:
    lines = [f"\t{head} {{", f"\t\ttype {kind}"]
    if elements:
        lines.append("\t\telements = { " + ",\n\t\t\t".join(elements) + " }")
    return [*lines, "\t}"]


def chain(name: str, rules: Iterable[str], hook: str = "", policy: str = "accept") -> list[str]:
    head = [f"\t\ttype {hook}; policy {policy};"] if hook else []
    return [f"\tchain {name} {{", *head, *(f"\t\t{rule}" for rule in rules), "\t}"]
