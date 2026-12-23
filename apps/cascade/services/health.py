"""What the panel keeps of the agent state for the server card: the guard, entries and exits."""

from collections.abc import Mapping
from dataclasses import asdict, dataclass
from typing import Any

from amnezia_core.cascade import DEFAULT_FAILURES
from amnezia_core.cascade_state import CascadeState, ExitState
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

    @classmethod
    def of(cls, way: ExitState, name: str) -> "ExitHealth":
        # The agent starts an exit as not alive, and a single failed check is no verdict.
        judged = way.alive or way.changed_at is not None or way.failures >= DEFAULT_FAILURES
        return cls(name, way.alive, way.udp, way.number, judged)

    @property
    def down(self) -> bool:
        return self.checked and not self.alive


@dataclass(frozen=True)
class CascadeHealth:
    """`error` is why the agent could not apply the last config or rules."""

    guard: bool
    error: str = ""
    entries: tuple[EntryHealth, ...] = ()
    exits: tuple[ExitHealth, ...] = ()

    @classmethod
    def of(
        cls, state: CascadeState, containers: Mapping[int, str], exits: Mapping[int, str]
    ) -> "CascadeHealth":
        """The state with the numbers of its entries and exits named; a number the panel does not
        know is left out."""
        return cls(
            guard=state.guard,
            error=state.error,
            entries=tuple(
                EntryHealth(containers[entry.number], entry.attached, entry.error)
                for entry in state.entries
                if entry.number in containers
            ),
            exits=tuple(
                ExitHealth.of(way, exits[way.number]) for way in state.exits if way.number in exits
            ),
        )

    @property
    def works(self) -> bool:
        """The clients of every entry go through the agent, and nothing leaks past it."""
        return self.guard and not self.error and all(entry.attached for entry in self.entries)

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
        )
