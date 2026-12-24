"""The agent's own network namespace: policy routing, nftables, connections, traffic."""

from collections.abc import Callable, Collection, Iterable, Mapping
from dataclasses import replace
from ipaddress import IPv4Address

from amnezia_core.cascade import CascadeConfig
from amnezia_core.cascade_dns_nft import resolved_addresses
from amnezia_core.cascade_load import (
    RECEIVED,
    SENT,
    TABLE,
    Slot,
    counted_bytes,
    counting_table,
)
from amnezia_core.cascade_nft import policy_rules, rebalancing, ruleset
from amnezia_core.cascade_rule_nft import EXIT_MASK, RuleData, exit_mark, names_set
from amnezia_core.cascade_rule_nft import TABLE as RULES_TABLE
from apps.cascade.agent.netns import Namespace


class Router:
    """Applies the rules of the cascade. It starts in a clean namespace: that of a container that
    has just started."""

    def __init__(self, own: Namespace | None = None) -> None:
        self._own = own or Namespace()
        # The lines of `policy_rules` in place, in their order.
        self._lines: list[str] = []
        self._counting = False
        # The domains of each rule in the loaded table.
        self._domains: dict[int, tuple[str, ...]] = {}

    @staticmethod
    def check(config: CascadeConfig, data: Mapping[int, RuleData]) -> None:
        """CascadeFormatError when a rule has not all of its files."""
        ruleset(config, data, ())

    def apply(
        self,
        config: CascadeConfig,
        data: Mapping[int, RuleData],
        working: Collection[int],
        without_udp: Collection[int] = (),
        resolve: Callable[[], bool] = lambda: False,
    ) -> None:
        """Put the rules in place: the routes that hold the traffic first, what is no longer
        needed goes last. After an error the next call goes on from the same line.

        `resolve` starts the resolvers once their source addresses are there; True if they run.
        """
        lines = policy_rules(config)
        for line in lines:
            if line not in self._lines:
                self._own.run("ip", *line.split())
                self._lines.append(line)
        resolving = resolve()
        kept = self._resolved(config, data)
        self._own.load(ruleset(config, kept, working, without_udp, resolving=resolving))
        self._domains = {rule.number: data[rule.number].domains for rule in config.rules}
        for line in [line for line in self._lines if line not in lines]:
            self._own.run("ip", *_undo(line))
            self._lines.remove(line)

    def addresses(self, rule: int) -> dict[IPv4Address, int]:
        """What the domains of a rule have resolved to, with the seconds each has left; empty
        while the loaded table has no set for the rule."""
        if not self._domains.get(rule):
            return {}
        command = ("nft", "-j", "list", "set", "ip", RULES_TABLE, names_set(rule))
        return resolved_addresses(self._own.read(*command))

    def resolved(self) -> dict[int, RuleData]:
        """The domains of the rules in the loaded table with the addresses in their sets."""
        return {
            number: RuleData(domains=domains, addresses=self.addresses(number))
            for number, domains in self._domains.items()
            if domains
        }

    def _resolved(self, config: CascadeConfig, data: Mapping[int, RuleData]) -> dict[int, RuleData]:
        """The data with the addresses in the sets now, which the new table would lose; those of
        a rule with other domains are dropped. A rule new to the table keeps those of `data`."""
        found = dict(data)
        for rule in config.rules:
            read = data[rule.number]
            if rule.domains and self._domains.get(rule.number) == read.domains:
                found[rule.number] = replace(read, addresses=self.addresses(rule.number))
        return found

    def rebalance(
        self,
        config: CascadeConfig,
        data: Mapping[int, RuleData],
        working: Collection[int],
        without_udp: Collection[int] = (),
    ) -> None:
        """Give the clients of the balanced rules other exits; the exits are those of the last
        `apply`. Open connections stay."""
        self._own.load(rebalancing(config, data, working, without_udp))

    def counted(self) -> dict[Slot, tuple[int, int]]:
        """Bytes out and in of the clients through the exits since the first call, which starts
        to count."""
        if not self._counting:
            self._own.load(counting_table())
            self._counting = True
        sent, received = (
            counted_bytes(self._own.read("nft", "-j", "list", "set", "ip", TABLE, name))
            for name in (SENT, RECEIVED)
        )
        return {
            slot: (sent.get(slot, 0), received.get(slot, 0))
            for slot in sent.keys() | received.keys()
        }

    def forget(self, exits: Iterable[int], *, udp_only: bool = False) -> None:
        """Drop the connections through these exits: they start again by the rules."""
        kind = ["-p", "udp"] if udp_only else []
        for number in sorted(exits):
            # It fails when there are none.
            self._own.ok("conntrack", "-D", *kind, "-m", f"{exit_mark(number)}/{EXIT_MASK}")

    def traffic(self) -> dict[str, tuple[int, int]]:
        """Bytes out and in of each interface since it came up."""
        links = self._own.read("ip", "-j", "-s", "link", "show")
        return {
            link["ifname"]: (link["stats64"]["tx"]["bytes"], link["stats64"]["rx"]["bytes"])
            for link in links
            if "stats64" in link
        }


def _undo(line: str) -> list[str]:
    """The command that takes a line of `policy_rules` back."""
    return line.replace(" add ", " del ", 1).replace(" replace ", " del ", 1).split()
