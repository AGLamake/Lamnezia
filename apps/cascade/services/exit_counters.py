"""Byte counters of a cascade agent, by exit and by client, and what grew between two readings."""

from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime
from ipaddress import IPv4Address
from typing import Any

from amnezia_core.cascade_files import Client
from amnezia_core.cascade_load import Slot
from amnezia_core.cascade_state import CascadeState


@dataclass(frozen=True)
class Volume:
    """Bytes to an exit and back."""

    bytes_out: int = 0
    bytes_in: int = 0

    @property
    def total(self) -> int:
        return self.bytes_out + self.bytes_in

    def __add__(self, other: "Volume") -> "Volume":
        return Volume(self.bytes_out + other.bytes_out, self.bytes_in + other.bytes_in)

    def since(self, before: "Volume") -> "Volume":
        """A counter smaller than before has started again from zero."""
        return Volume(
            _passed(before.bytes_out, self.bytes_out), _passed(before.bytes_in, self.bytes_in)
        )


@dataclass(frozen=True)
class AgentCounters:
    """The counters of one reading. `started` tells which run of the agent counted them: the
    counters of another run began from zero, however large they are by now."""

    at: datetime | None = None
    started: datetime | None = None
    exits: Mapping[int, Volume] = field(default_factory=dict)
    clients: Mapping[Slot, Volume] = field(default_factory=dict)

    @classmethod
    def load(cls, kept: Mapping[str, Any]) -> "AgentCounters":
        """The counters as `to_json` wrote them; empty before the first reading."""
        at, started = kept.get("at"), kept.get("started")
        return cls(
            at=datetime.fromisoformat(at) if at else None,
            started=datetime.fromisoformat(started) if started else None,
            exits={int(number): Volume(*ways) for number, ways in kept.get("exits", {}).items()},
            clients={
                (Client(entry, IPv4Address(address)), number): Volume(sent, received)
                for entry, address, number, sent, received in kept.get("clients", ())
            },
        )

    def read(self, state: CascadeState) -> "AgentCounters":
        """The counters of the next reading; clients the agent has not counted stay as they were."""
        if state.clients is None:
            clients = self._of_run(state.started).clients
        else:
            clients = {
                (item.client, item.exit): Volume(item.bytes_out, item.bytes_in)
                for item in state.clients
            }
        exits = {way.number: Volume(way.bytes_out, way.bytes_in) for way in state.exits}
        return AgentCounters(state.updated_at, state.started, exits, clients)

    def exits_since(self, before: "AgentCounters") -> dict[int, Volume]:
        base = before._of_run(self.started).exits
        return {number: now.since(base.get(number, Volume())) for number, now in self.exits.items()}

    def clients_since(self, before: "AgentCounters") -> dict[Slot, Volume]:
        base = before._of_run(self.started).clients
        return {slot: now.since(base.get(slot, Volume())) for slot, now in self.clients.items()}

    def knows(self, number: int, started: datetime | None) -> bool:
        """Whether the exit has a counter of the same run to compare with."""
        return number in self._of_run(started).exits

    def to_json(self) -> dict[str, object]:
        return {
            "at": self.at.isoformat() if self.at else None,
            "started": self.started.isoformat() if self.started else None,
            "exits": {
                str(number): [item.bytes_out, item.bytes_in] for number, item in self.exits.items()
            },
            "clients": [
                [client.entry, str(client.address), number, item.bytes_out, item.bytes_in]
                for (client, number), item in self.clients.items()
            ],
        }

    def _of_run(self, started: datetime | None) -> "AgentCounters":
        return self if self.started == started else AgentCounters()


def _passed(before: int, now: int) -> int:
    return now - before if now >= before else now
