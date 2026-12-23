"""Balanced rules of the agent: which exit each client has, by the traffic nftables counts."""

from collections.abc import Collection, Mapping
from dataclasses import replace

from amnezia_core.cascade import CascadeConfig, Rule
from amnezia_core.cascade_balance import Balance
from amnezia_core.cascade_files import Client
from amnezia_core.cascade_load import Traffic
from amnezia_core.cascade_rule_nft import RuleData
from apps.cascade.agent.router import Router

Shares = dict[Client, int]


class Balancer:
    """Keeps the shares of the balanced rules between the loads of the rules."""

    def __init__(self, router: Router) -> None:
        self._router = router
        self._traffic = Traffic()
        self._balances: dict[int, Balance] = {}
        self._due = 0.0

    def restore(self, shares: Mapping[int, Shares]) -> None:
        """The clients stay on the exits they had before the agent was started again."""
        self._balances = {rule: Balance(dict(found)) for rule, found in shares.items()}

    def shares(self, rule: int) -> Shares:
        found = self._balances.get(rule)
        return found.shares if found else {}

    def fill(self, data: Mapping[int, RuleData]) -> dict[int, RuleData]:
        """The data of the rules with the exits of their clients."""
        return {
            number: replace(read, shares=balance.shares, newcomers=balance.newcomers)
            if (balance := self._balances.get(number))
            else read
            for number, read in data.items()
        }

    def place(
        self,
        config: CascadeConfig,
        data: Mapping[int, RuleData],
        working: Collection[int],
        now: float,
    ) -> bool:
        """Give the clients their exits among those that work; True if anything has changed."""
        rules = _balanced(config)
        before = self._ways()
        self._balances = {rule.number: self._balances.get(rule.number, Balance()) for rule in rules}
        exits = {way.number: way for way in config.exits if way.number in working}
        for rule in rules:
            ways = [exits[number] for number in rule.exits if number in exits]
            clients = data[rule.number].clients if rule.selected else None
            self._balances[rule.number].update(
                ways, self._traffic, now, None if clients is None else frozenset(clients)
            )
        return before != self._ways()

    def measure(self, config: CascadeConfig, now: float) -> bool:
        """Read the counters once in an interval; True if it was time."""
        if now < self._due or not any(_balanced(config)):
            return False
        self._due = now + config.check_interval
        counted = self._router.counted()
        self._traffic.record({slot: sum(ways) for slot, ways in counted.items()}, now)
        return True

    def _ways(self) -> dict[int, tuple[Shares, int | None]]:
        return {
            number: (dict(balance.shares), balance.newcomers)
            for number, balance in self._balances.items()
        }


def _balanced(config: CascadeConfig) -> list[Rule]:
    return [rule for rule in config.rules if rule.balance]
