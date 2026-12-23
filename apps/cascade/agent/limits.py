"""Speed limits of the exits: `tc` on the interface of each exit, both ways."""

import subprocess
from collections.abc import Callable
from dataclasses import dataclass, replace

from amnezia_core.cascade_exits import Exit
from amnezia_core.cascade_state import Limiting
from apps.cascade.agent.checks import Answer, Tunnels
from apps.cascade.agent.netns import Namespace

_BYTES_PER_MBIT = 125_000
# The kernel joins packets of one connection up to this size.
_LARGEST_PACKET = 65536


@dataclass(frozen=True)
class _Applied:
    """What an interface has. After it was made again its index is another one."""

    index: int
    speed_limit: int
    limiting: Limiting


class LimitedTunnels:
    """Tunnels whose interfaces get the speed limit of their exit after a check has brought them
    up. An exit without its limit still works: the state says that the limit has failed."""

    def __init__(
        self,
        tunnels: Tunnels,
        own: Namespace | None = None,
        log: Callable[[str], None] = print,
    ) -> None:
        self._tunnels = tunnels
        self._own = own or Namespace()
        self._log = log
        self._applied: dict[int, _Applied] = {}

    def check(self, way: Exit) -> Answer:
        return replace(self._tunnels.check(way), limiting=self._limit(way))

    def close(self, way: Exit) -> None:
        self._applied.pop(way.number, None)
        self._own.ok("ip", "link", "del", _queue(way))
        self._tunnels.close(way)

    def _limit(self, way: Exit) -> Limiting:
        """Bring the limit in line with the config; repeated in the next check if it failed."""
        before = self._applied.get(way.number)
        if before is None and not way.speed_limit:
            return Limiting.OFF
        links = self._own.read("ip", "-j", "link", "show", "dev", way.link)
        if not links:
            return Limiting.OFF
        index = links[0]["ifindex"]
        if before and (before.index, before.speed_limit) == (index, way.speed_limit):
            return before.limiting
        self._applied.pop(way.number, None)
        self._clear(way)
        if not way.speed_limit:
            return Limiting.OFF
        try:
            limiting = self._apply(way)
        except (OSError, subprocess.SubprocessError) as error:
            self._log(f"exit {way.number}: no speed limit: {error}")
            self._clear(way)
            return Limiting.FAILED
        self._applied[way.number] = _Applied(index, way.speed_limit, limiting)
        return limiting

    def _apply(self, way: Exit) -> Limiting:
        self._shape(way.link, way.speed_limit)
        self._own.run("tc", "qdisc", "add", "dev", way.link, "handle", "ffff:", "ingress")
        queue = _queue(way)
        # Incoming traffic can only be queued on its way through another interface.
        if self._own.ok("ip", "link", "add", queue, "type", "ifb"):
            self._shape(queue, way.speed_limit)
            self._own.run("ip", "link", "set", queue, "up")
            self._incoming(way, "action", "mirred", "egress", "redirect", "dev", queue)
            return Limiting.SHAPED
        burst = max(way.speed_limit * _BYTES_PER_MBIT // 10, 2 * _LARGEST_PACKET)
        self._incoming(
            way, "police", "rate", f"{way.speed_limit}mbit", "burst", str(burst),
            "mtu", str(_LARGEST_PACKET), "drop", "flowid", ":1",
        )  # fmt: skip
        return Limiting.POLICED

    def _shape(self, link: str, limit: int) -> None:
        self._own.run(
            "tc", "qdisc", "add", "dev", link, "root", "handle", "1:", "htb", "default", "1"
        )
        rate = f"{limit}mbit"
        self._own.run(
            "tc", "class", "add", "dev", link, "parent", "1:", "classid", "1:1",
            "htb", "rate", rate, "ceil", rate,
        )  # fmt: skip

    def _incoming(self, way: Exit, *action: str) -> None:
        self._own.run(
            "tc", "filter", "add", "dev", way.link, "parent", "ffff:", "protocol", "all",
            "prio", "1", "u32", "match", "u32", "0", "0", *action,
        )  # fmt: skip

    def _clear(self, way: Exit) -> None:
        """Each command fails when there is nothing to remove."""
        self._own.ok("tc", "qdisc", "del", "dev", way.link, "root")
        self._own.ok("tc", "qdisc", "del", "dev", way.link, "ingress")
        self._own.ok("ip", "link", "del", _queue(way))


def _queue(way: Exit) -> str:
    """The `ifb` interface where the traffic from the exit waits."""
    return f"cq{way.number}"
