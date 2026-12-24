"""The loop of the cascade agent: the config, the exits, the rules, the containers, the state.

The order keeps the traffic of the clients from passing the rules: first the routes that hold it
and nftables, then the exits, and only then the links to the containers. Without nftables loaded
no container is attached, and the guard on the host keeps its clients in.
"""

import subprocess
import threading
import time
from collections.abc import Callable, Mapping
from dataclasses import replace
from pathlib import Path

from agent_kit.files import ChangedFiles, write_state
from amnezia_core.cascade import FORMAT_VERSION, CascadeConfig
from amnezia_core.cascade_rule_nft import RuleData
from amnezia_core.cascade_state import CascadeState
from amnezia_core.errors import CascadeFormatError
from apps.cascade.agent.attachments import Attachment, Attachments
from apps.cascade.agent.balancer import Balancer
from apps.cascade.agent.checks import Checks, Watch
from apps.cascade.agent.docker import DockerError
from apps.cascade.agent.kept_names import KeptNames
from apps.cascade.agent.names import Names
from apps.cascade.agent.report import client_part, entry_part, exit_part, rule_part
from apps.cascade.agent.resolvers import Resolvers
from apps.cascade.agent.router import Router
from apps.cascade.agent.rule_files import RuleFiles

CONFIG = "config.json"
STATE = "state.json"
# Seconds between looks at the files of the panel; events and checks wake the agent at once.
POLL = 1.0
# Seconds before the next try after a failure.
RETRY = 5.0
# Seconds the first containers wait for the first check of the exits. Without the wait every
# connection open during a restart of the agent would settle on the way for failed exits.
START_GRACE = 10.0

_FAILURES = (OSError, subprocess.SubprocessError, DockerError, CascadeFormatError)


class Agent:
    """One `step` does what is due. A config that cannot be applied leaves the previous one."""

    def __init__(  # noqa: PLR0913  its parts, replaced in tests
        self,
        folder: Path,
        router: Router,
        checks: Checks,
        attachments: Attachments,
        *,
        clock: Callable[[], float] = time.time,
        log: Callable[[str], None] = print,
        names: Names | None = None,
    ) -> None:
        self._folder = folder
        self._router = router
        self._checks = checks
        self._attachments = attachments
        self._clock = clock
        self._log = log
        self._changes = ChangedFiles(folder)
        self._files = RuleFiles(folder)
        self._names = names or Names(Resolvers(folder, clock, log), clock)
        self._kept = KeptNames(folder, clock, log)
        self._balancer = Balancer(router)
        # The counters of this run start from zero: the panel is told since when.
        self._started = int(clock())
        self._restore()
        # Read but not applied yet, and the one in force.
        self._pending: CascadeConfig | None = None
        self._config: CascadeConfig | None = None
        self._error = ""
        # The exits the loaded rules use; None until the first rules are loaded.
        self._routed: frozenset[int] | None = None
        self._without_udp: frozenset[int] = frozenset()
        self._stale = False
        self._attach_from = 0.0
        self._containers = threading.Event()
        self._sync_due = 0.0
        self._report_due = 0.0

    def close(self) -> None:
        """Keep the addresses of the domain rules for the next start and stop the resolvers."""
        try:
            self._keep(self._router.resolved())
        except _FAILURES as error:
            self._log(f"{type(error).__name__}: {error}")
        finally:
            self._names.close()

    def containers_changed(self) -> None:
        """Look at the containers in the next step; called from the thread of the events."""
        self._containers.set()

    def step(self) -> bool:
        """Do what is due and report; False if something failed and is to be tried again."""
        now = self._clock()
        problem = ""
        acted = True
        try:
            acted = self._work(now)
        except _FAILURES as error:
            problem = f"{type(error).__name__}: {error}"
            self._log(problem)
        if acted or now >= self._report_due:
            self._report_due = now + self._interval
            try:
                self._report(int(now), problem or self._error or self._files.error)
            except _FAILURES as error:
                problem = f"the state is not written: {error}"
                self._log(problem)
        return not problem

    def _work(self, now: float) -> bool:
        """Do what is due; True if there was anything."""
        acted = self._reload()
        if self._config is None:
            return acted
        acted |= self._checks.poll()
        if self._names.stale():
            self._stale = acted = True
        ways = (self._checks.working, self._checks.without_udp)
        if self._stale or ways != (self._routed, self._without_udp):
            self._route(self._config, now)
            acted = True
        self._names.poll()
        settled = self._settled(now)
        if settled and (self._containers.is_set() or now >= self._sync_due):
            # Cleared first: an event during the work asks for another look, and so does a failure.
            self._containers.clear()
            self._sync_due = 0.0
            self._attachments.sync(self._config.entries)
            self._sync_due = now + self._interval
            acted = True
        if settled and self._balancer.measure(self._config, now):
            self._rebalance(self._config, now)
            acted = True
        return acted

    def _settled(self, now: float) -> bool:
        """The exits are known: those that do not work have failed, not just started."""
        return self._checks.settled or now >= self._attach_from

    def _restore(self) -> None:
        """Take the exits of the clients from the state the agent left before it was stopped."""
        try:
            state = CascadeState.parse((self._folder / STATE).read_text(encoding="utf-8"))
        except (OSError, ValueError, CascadeFormatError):
            return
        self._balancer.restore({rule.number: dict(rule.shares) for rule in state.rules})

    def _reload(self) -> bool:
        """Take the changed files of the panel; True if there were any."""
        changed = self._changes.changed(CONFIG)
        if changed:
            self._read_config()
        wanted = self._pending or self._config
        if wanted is None:
            return changed
        if self._files.refresh(wanted.rules):
            changed = self._stale = True
        if changed and self._pending is not None:
            self._accept(self._pending)
        return changed

    def _read_config(self) -> None:
        self._pending, self._error = None, ""
        try:
            text = (self._folder / CONFIG).read_text(encoding="utf-8")
            self._pending = CascadeConfig.from_json(text)
        except FileNotFoundError:
            return
        except (OSError, ValueError, CascadeFormatError) as error:
            self._error = f"{CONFIG}: {error}"
            self._log(self._error)

    def _accept(self, config: CascadeConfig) -> None:
        """Put a config in force once every rule has its files."""
        try:
            self._router.check(config, self._files.data(config.rules))
        except CascadeFormatError as error:
            self._error = str(error)
            self._log(self._error)
            return
        if self._config is None:
            self._attach_from = self._clock() + START_GRACE
        self._config, self._pending, self._error = config, None, ""
        self._checks.configure(config)
        self._stale = True
        self._sync_due = 0.0

    def _route(self, config: CascadeConfig, now: float) -> None:
        """Load the rules, then drop the connections of the exits they no longer use."""
        working, without_udp = self._checks.working, self._checks.without_udp
        data = self._files.data(config.rules)
        if self._settled(now):
            self._balancer.place(config, data, working, now)
        filled = self._balancer.fill(data)
        if self._routed is None:
            # Before the first container is attached: its clients may remember these addresses.
            filled = self._kept.fill(filled)
        self._router.apply(
            config,
            filled,
            working,
            without_udp,
            lambda: self._names.serve(config, data, working, without_udp),
        )
        before = self._routed or frozenset()
        lost_udp = (without_udp - self._without_udp) & before
        self._routed, self._without_udp, self._stale = working, without_udp, False
        self._router.forget(before - working)
        self._router.forget(lost_udp, udp_only=True)

    def _rebalance(self, config: CascadeConfig, now: float) -> None:
        data = self._files.data(config.rules)
        working, without_udp = self._checks.working, self._checks.without_udp
        # Loaded again as a whole if this fails: the shares are already the new ones.
        self._stale = self._balancer.place(config, data, working, now)
        if self._stale:
            self._router.rebalance(config, self._balancer.fill(data), working, without_udp)
            self._stale = False

    def _keep(self, resolved: Mapping[int, RuleData]) -> None:
        """Until the first rules are loaded the file is still that of the last run."""
        if self._routed is not None:
            self._kept.save(resolved)

    def _rule_part(
        self, number: int, read: RuleData, resolved: Mapping[int, RuleData]
    ) -> dict[str, object]:
        if number in resolved:
            read = replace(read, addresses=resolved[number].addresses)
        return rule_part(number, read, self._balancer.shares(number))

    @property
    def _interval(self) -> int:
        return (self._config or CascadeConfig(())).check_interval

    def _report(self, now: int, error: str) -> None:
        config = self._config or CascadeConfig(())
        data = self._files.data(config.rules)
        traffic = self._router.traffic() if config.exits else {}
        entries = [
            entry_part(entry.number, self._attachments.states.get(entry.number, Attachment()))
            for entry in config.entries
        ]
        exits = [
            exit_part(
                way,
                self._checks.watches.get(way.number, Watch()),
                traffic.get(way.link, (0, 0)),
            )
            for way in config.exits
        ]
        resolved = self._router.resolved()
        rules = [self._rule_part(number, read, resolved) for number, read in data.items()]
        try:
            self._keep(resolved)
        except OSError as failure:
            error = error or f"the addresses of the domain rules are not kept: {failure}"
        state: dict[str, object] = {
            "version": FORMAT_VERSION,
            "updated_at": now,
            "started": self._started,
            "guard": self._attachments.guarded,
            "error": error,
            "entries": entries,
            "exits": exits,
            "rules": rules,
            **self._names.state(),
        }
        if config.exits:
            try:
                counted = self._router.counted()
            except _FAILURES as failure:
                # Without the list the panel keeps the counters it has.
                state["error"] = error or f"the traffic of the clients is not counted: {failure}"
            else:
                state["clients"] = [client_part(slot, counted[slot]) for slot in sorted(counted)]
        else:
            state["clients"] = []
        write_state(self._folder / STATE, state)
