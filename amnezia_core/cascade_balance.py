"""Sticky balancing of the clients of a cascade rule between its exits.

A client keeps its exit. It moves only when the exit fails, or when the loads of the exits have
differed for minutes and moving evens them out. Its open connections stay where they are.
"""

from collections import Counter, defaultdict
from collections.abc import Collection, Iterable, Mapping
from dataclasses import dataclass, field

from amnezia_core.cascade_exits import Exit
from amnezia_core.cascade_files import Client
from amnezia_core.cascade_load import Traffic

# Seconds the loads must differ before clients move, and between two moves.
PATIENCE = 180.0
# A smaller difference is not worth a move: bytes per second, and a part of the higher load.
_NOTICEABLE = 125_000.0
_UNEVEN = 0.3
# The highest load must fall at least to this part of itself.
_WORTH = 0.9


@dataclass
class Balance:
    """The exits of the clients of one rule. `newcomers` is the exit for those not seen yet."""

    shares: dict[Client, int] = field(default_factory=dict)
    newcomers: int | None = None
    _uneven_since: float | None = None
    _moved_at: float | None = None

    def update(
        self,
        exits: Iterable[Exit],
        traffic: Traffic,
        now: float,
        clients: Collection[Client] | None = None,
    ) -> None:
        """Look at the loads again. `exits` are those of the rule that work now, `clients` those
        of a rule for some of them. With no exit left the shares wait for one to come back."""
        ways = tuple(exits)
        if clients is not None:
            self.shares = {who: way for who, way in self.shares.items() if who in clients}
        if not ways:
            return
        self._adopt({way.number for way in ways}, traffic, clients)
        loads = _Loads(ways, self.shares, traffic)
        lost = [client for client in self.shares if self.shares[client] not in loads.numbers]
        if lost:
            self._moved_at, self._uneven_since = now, None
            for client in sorted(lost, key=lambda who: (-loads.speed(who), who)):
                loads.move(client, loads.lightest())
        elif self._due(loads, now) and loads.level():
            self._moved_at, self._uneven_since = now, None
        self.shares = loads.shares
        self.newcomers = loads.lightest()

    def _adopt(
        self, numbers: Collection[int], traffic: Traffic, clients: Collection[Client] | None
    ) -> None:
        """A new client stays on the exit it already uses."""
        for (client, number), _bytes in sorted(
            traffic.bytes.items(), key=lambda item: (-item[1], item[0])
        ):
            if number in numbers and (clients is None or client in clients):
                self.shares.setdefault(client, number)

    def _due(self, loads: "_Loads", now: float) -> bool:
        if not loads.uneven:
            self._uneven_since = None
            return False
        if self._uneven_since is None:
            self._uneven_since = now
        rested = self._moved_at is None or now - self._moved_at >= PATIENCE
        return rested and now - self._uneven_since >= PATIENCE


class _Loads:
    """Loads of the exits as they will be once the clients are on their own exits. The part of a
    client that still goes through its former exit is counted on the new one."""

    def __init__(
        self, exits: tuple[Exit, ...], shares: Mapping[Client, int], traffic: Traffic
    ) -> None:
        widest = max(way.speed_limit for way in exits)
        # An exit without a limit counts as wide as the widest of the others.
        self._widths = {
            way.number: way.speed_limit / widest if way.speed_limit else 1.0 for way in exits
        }
        self.numbers = tuple(self._widths)
        self.shares = dict(shares)
        self._speeds: defaultdict[Client, float] = defaultdict(float)
        self._totals: dict[int, float] = dict.fromkeys(self.numbers, 0.0)
        for (client, number), speed in traffic.speeds.items():
            own = shares.get(client, number)
            # Exits the rule does not have do not count, but the one that has just failed does.
            if number in self._totals or number == own:
                self._speeds[client] += speed
                self._put(own, speed)
        self._clients = Counter(self.shares.values())

    def speed(self, client: Client) -> float:
        return self._speeds[client]

    def lightest(self) -> int:
        """The exit with the least load; of nearly equal ones, that with the fewest clients."""
        return min(
            self.numbers,
            key=lambda number: (
                self._load(number) // _NOTICEABLE,
                self._clients[number] / self._widths[number],
            ),
        )

    @property
    def uneven(self) -> bool:
        high, low = self._ends()
        gap = self._load(high) - self._load(low)
        return gap > max(_NOTICEABLE, _UNEVEN * self._load(high))

    def move(self, client: Client, number: int) -> None:
        before = self.shares[client]
        speed = self.speed(client)
        self._put(before, -speed)
        self._put(number, speed)
        self._clients[before] -= 1
        self._clients[number] += 1
        self.shares[client] = number

    def level(self) -> bool:
        """Move as few clients as even the loads out; False, with nothing moved, when it would
        not help: a single busy client is no reason to move it back and forth."""
        moved, highest = list[tuple[Client, int]](), self._load(self._ends()[0])
        while self.uneven:
            high, low = self._ends()
            best = min(
                (client for client in self.shares if self.shares[client] == high),
                key=lambda client: (self._after(client, high, low), client),
                default=None,
            )
            if best is None or self._after(best, high, low) >= self._load(high):
                break
            moved.append((best, high))
            self.move(best, low)
        if self._load(self._ends()[0]) <= _WORTH * highest:
            return True
        for client, number in reversed(moved):
            self.move(client, number)
        return False

    def _after(self, client: Client, high: int, low: int) -> float:
        """The higher of the two loads once the client has moved."""
        speed = self.speed(client)
        return max(
            self._load(high) - speed / self._widths[high],
            self._load(low) + speed / self._widths[low],
        )

    def _ends(self) -> tuple[int, int]:
        """The exits with the highest and the lowest load."""
        return max(self.numbers, key=self._load), min(self.numbers, key=self._load)

    def _load(self, number: int) -> float:
        return self._totals[number] / self._widths[number]

    def _put(self, number: int, speed: float) -> None:
        if number in self._totals:
            self._totals[number] += speed
