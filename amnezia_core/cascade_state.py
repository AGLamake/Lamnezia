"""State file of the cascade agent: its entries, exits and rules as it last saw them.

The state never names what the users visit: of the networks and domains it has only counts.
"""

from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from ipaddress import IPv4Address

from amnezia_core.cascade import FORMAT_VERSION
from amnezia_core.cascade_files import Client
from amnezia_core.errors import CascadeFormatError
from amnezia_core.json_fields import Fields


@dataclass(frozen=True)
class EntryState:
    """Whether the traffic of an entry goes through the agent, since when, and why not."""

    number: int
    attached: bool
    attached_at: datetime | None
    error: str

    @classmethod
    def read(cls, data: Fields) -> "EntryState":
        return cls(
            data.integer("number"),
            data.boolean("attached"),
            data.moment("attached_at"),
            data.string("error"),
        )


class Limiting(StrEnum):
    """What the agent did about the speed limit of an exit. Without the `ifb` module of the
    kernel the traffic to the clients is not queued: what is over the limit is dropped."""

    OFF = "off"
    SHAPED = "shaped"
    POLICED = "policed"
    FAILED = "failed"


@dataclass(frozen=True)
class ExitState:
    """An exit: whether the rules use it, and for UDP too, when that changed last, its checks
    and its bytes."""

    number: int
    alive: bool
    udp: bool
    changed_at: datetime | None
    checked_at: datetime | None
    failures: int
    bytes_out: int
    bytes_in: int
    limiting: Limiting = Limiting.OFF

    @classmethod
    def read(cls, data: Fields) -> "ExitState":
        return cls(
            number=data.integer("number"),
            alive=data.boolean("alive"),
            udp=data.boolean("udp"),
            changed_at=data.moment("changed_at"),
            checked_at=data.moment("checked_at"),
            failures=data.integer("failures"),
            bytes_out=data.integer("bytes_out"),
            bytes_in=data.integer("bytes_in"),
            limiting=(data.choice(Limiting, "limiting") if data.has("limiting") else Limiting.OFF),
        )


@dataclass(frozen=True)
class RuleState:
    """How many clients, networks and addresses of its domains a rule is applied with, and the
    exits a balanced rule has given to the clients."""

    number: int
    clients: int
    networks: int
    addresses: int
    shares: tuple[tuple[Client, int], ...] = ()

    @classmethod
    def read(cls, data: Fields) -> "RuleState":
        return cls(
            data.integer("number"),
            data.integer("clients"),
            data.integer("networks"),
            data.integer("addresses"),
            tuple(map(_share, data.objects("shares"))) if data.has("shares") else (),
        )


@dataclass(frozen=True)
class CascadeState:
    """The agent's state file. `guard`: the leak guard of the host is loaded. `error` says why
    the last config or rules were not applied; the agent then keeps the previous ones."""

    updated_at: datetime
    guard: bool
    error: str
    entries: tuple[EntryState, ...]
    exits: tuple[ExitState, ...]
    rules: tuple[RuleState, ...]

    @classmethod
    def parse(cls, text: str) -> "CascadeState":
        data = Fields.document(text, FORMAT_VERSION, CascadeFormatError)
        updated_at = data.moment("updated_at")
        if updated_at is None:
            raise CascadeFormatError("'updated_at' is required.")
        return cls(
            updated_at=updated_at,
            guard=data.boolean("guard"),
            error=data.string("error"),
            entries=tuple(EntryState.read(item) for item in data.objects("entries")),
            exits=tuple(ExitState.read(item) for item in data.objects("exits")),
            rules=tuple(RuleState.read(item) for item in data.objects("rules")),
        )


def _share(data: Fields) -> tuple[Client, int]:
    address = IPv4Address(data.interface("address").ip)
    return Client(data.integer("entry"), address), data.integer("exit")
