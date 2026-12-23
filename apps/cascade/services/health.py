"""What the panel keeps of the agent state for the server card: the guard, entries and exits."""

from collections.abc import Mapping
from dataclasses import asdict, dataclass, field
from typing import Any

from amnezia_core.cascade import DEFAULT_FAILURES
from amnezia_core.cascade_state import CascadeState, ExitState, Limiting, RuleState
from amnezia_core.relay import ResolverStatus
from apps.protocols.models import CONTAINER_TITLES


@dataclass(frozen=True)
class EntryHealth:
    """A container whose clients the agent serves; `error` says why it is not attached."""

    container: str
    attached: bool
    error: str = ""

    @property
    def title(self) -> str:
        return str(CONTAINER_TITLES.get(self.container, self.container))


@dataclass(frozen=True)
class ExitHealth:
    """`checked` is off while the agent has not judged a new exit yet; `number` is the id of the
    exit."""

    name: str
    alive: bool
    udp: bool = True
    number: int = 0
    checked: bool = True
    # Mbit/s of the busier way between the last two readings; None if not known.
    speed: float | None = None
    limiting: str = Limiting.OFF

    @classmethod
    def of(cls, way: ExitState, name: str, speed: float | None = None) -> "ExitHealth":
        # The agent starts an exit as not alive, and a single failed check is no verdict.
        judged = way.alive or way.changed_at is not None or way.failures >= DEFAULT_FAILURES
        return cls(name, way.alive, way.udp, way.number, judged, speed, way.limiting)

    @property
    def down(self) -> bool:
        return self.checked and not self.alive


@dataclass(frozen=True)
class CascadeHealth:
    """`error` is why the agent could not apply the last config or rules; `resolver` is the
    status of the resolvers of the domain rules (`amnezia_core.relay.ResolverStatus`)."""

    guard: bool
    error: str = ""
    entries: tuple[EntryHealth, ...] = ()
    exits: tuple[ExitHealth, ...] = ()
    # The exits the balanced rules gave to the clients: by rule, then by container and address.
    shares: Mapping[str, Mapping[str, int]] = field(default_factory=dict)
    resolver: str = ResolverStatus.OFF
    resolver_error: str = ""

    @classmethod
    def of(
        cls,
        state: CascadeState,
        containers: Mapping[int, str],
        exits: Mapping[int, str],
        speeds: Mapping[int, float | None],
    ) -> "CascadeHealth":
        """The state with the numbers of its entries and exits named; a number the panel does not
        know is left out."""
        return cls(
            guard=state.guard,
            error=state.error,
            resolver=state.resolver,
            resolver_error=state.resolver_error,
            entries=tuple(
                EntryHealth(containers[entry.number], entry.attached, entry.error)
                for entry in state.entries
                if entry.number in containers
            ),
            exits=tuple(
                ExitHealth.of(way, exits[way.number], speeds.get(way.number))
                for way in state.exits
                if way.number in exits
            ),
            shares={
                str(rule.number): _shares(rule, containers) for rule in state.rules if rule.shares
            },
        )

    @property
    def works(self) -> bool:
        """The clients of every entry go through the agent, and nothing leaks past it."""
        attached = all(entry.attached for entry in self.entries)
        return self.guard and not self.error and attached and not self.domains_off

    @property
    def domains_off(self) -> bool:
        """The resolvers should run and do not: the domain rules match almost nothing."""
        return self.resolver in (ResolverStatus.MISSING, ResolverStatus.FAILED)

    def share(self, rule: int, container: str, address: str) -> int | None:
        """The exit a balanced rule gave to this client; None until it has one."""
        return self.shares.get(str(rule), {}).get(_client(container, address))

    @property
    def exits_down(self) -> list[ExitHealth]:
        return [way for way in self.exits if way.down]

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def load(cls, data: Mapping[str, Any]) -> "CascadeHealth | None":
        """The stored health; None before the first reading."""
        if not data:
            return None
        return cls(
            guard=data["guard"],
            error=data["error"],
            entries=tuple(EntryHealth(**item) for item in data["entries"]),
            exits=tuple(ExitHealth(**item) for item in data["exits"]),
            shares=data.get("shares", {}),
            resolver=data.get("resolver", ResolverStatus.OFF),
            resolver_error=data.get("resolver_error", ""),
        )


def _shares(rule: RuleState, containers: Mapping[int, str]) -> dict[str, int]:
    return {
        _client(containers[client.entry], str(client.address)): way
        for client, way in rule.shares
        if client.entry in containers
    }


def _client(container: str, address: str) -> str:
    return f"{container} {address}"
