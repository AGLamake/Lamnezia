"""The domain rules of the cascade agent: the resolvers of the clients and its own lookups.

The domains of the rules are looked up through the resolvers every ten minutes, the way of
their rule, so the sets are filled also for clients who ask somewhere else. What the clients
ask stays inside dnsmasq; neither is logged or written to the state.
"""

from collections.abc import Callable, Collection, Mapping
from concurrent.futures import ThreadPoolExecutor

from agent_kit.dns import resolve
from agent_kit.domains import RESOLVE_WORKERS, Domains, Pool
from amnezia_core.cascade import CascadeConfig
from amnezia_core.cascade_dns import dnsmasq_configs
from amnezia_core.cascade_rule_nft import RuleData
from apps.cascade.agent.resolvers import Resolvers


class Names:
    """Keeps the resolvers as the rules need them and looks the domains of the rules up."""

    def __init__(
        self,
        resolvers: Resolvers,
        clock: Callable[[], float],
        lookup: Callable[[str], tuple[str, ...]] = resolve,
        pool: Pool | None = None,
    ) -> None:
        self._resolvers = resolvers
        self._clock = clock
        self._lookup = lookup
        self._pool = pool if pool is not None else ThreadPoolExecutor(RESOLVE_WORKERS)
        self._domains = self._new_domains()
        self._looked_up = 0

    def serve(
        self,
        config: CascadeConfig,
        data: Mapping[int, RuleData],
        working: Collection[int],
        without_udp: Collection[int],
    ) -> bool:
        """Run the resolvers for these rules and exits; True while the clients can be
        redirected to them."""
        domains = {number: found.domains for number, found in data.items()}
        running = self._resolvers.serve(dnsmasq_configs(config, domains, working, without_udp))
        if running and self._resolvers.generation != self._looked_up:
            # New resolvers: the domains are looked up at once, not in ten minutes.
            self._looked_up = self._resolvers.generation
            self._domains = self._new_domains()
            names = {name for rule in config.rules if rule.domains for name in domains[rule.number]}
            self._domains.set(0, tuple(sorted(names)), ())
        return running

    def stale(self) -> bool:
        return self._resolvers.stale()

    def poll(self) -> None:
        self._domains.poll()

    def state(self) -> dict[str, str]:
        """The fields of the state file: whether the resolvers run and how lookups went."""
        status, error = self._resolvers.state()
        return {"resolver": status, "resolver_error": error or self._domains.failure}

    def close(self) -> None:
        self._pool.shutdown(wait=False, cancel_futures=True)
        self._resolvers.stop()

    def _new_domains(self) -> Domains:
        return Domains(self._clock, self._lookup, self._pool, ready=self._resolvers.ready)
