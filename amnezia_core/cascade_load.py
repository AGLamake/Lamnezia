"""Bytes of each client through each exit, counted by nftables, and the speeds they make.

A client is known by its entry and tunnel address; where its traffic goes is not looked at.
"""

import math
from collections.abc import Mapping
from ipaddress import IPv4Address
from typing import Any

from agent_kit import nft
from amnezia_core.cascade_files import Client
from amnezia_core.cascade_rule_nft import DIRECT_MARK, ENTRY_MASK, EXIT_MASK, exit_number

TABLE = "lamnezia_cascade_load"
# The sets of the counters: from the clients to the exits and back.
SENT, RECEIVED = "sent", "received"
# Seconds over which a speed is averaged: a short burst is not a load.
_AVERAGED = 60.0

# A client on one of the exits.
Slot = tuple[Client, int]


def counting_table() -> str:
    """A table of its own: replacing the rules does not reset the counters. A client that has
    been silent for an hour leaves its sets. The forward chain is after the one of the rules."""
    through_exit = f"ct mark and {EXIT_MASK:#x} != {{ 0x0, {DIRECT_MARK:#x} }}"
    sets = [
        line
        for name in (SENT, RECEIVED)
        for line in (
            f"\tset {name} {{",
            "\t\ttype mark . ipv4_addr",
            "\t\tsize 65535",
            "\t\tflags dynamic,timeout",
            "\t\ttimeout 1h",
            "\t}",
        )
    ]
    return nft.table(
        TABLE,
        [
            *sets,
            "\tchain count {",
            "\t\ttype filter hook forward priority filter + 1; policy accept;",
            _count("iifname", through_exit, SENT, "saddr"),
            _count("oifname", through_exit, RECEIVED, "daddr"),
            "\t}",
        ],
    )


def _count(interface: str, through_exit: str, name: str, address: str) -> str:
    """The rule which adds a packet of a client to the counter of its way."""
    return (
        f'\t\t{interface} "lcx*" {through_exit} update @{name} {{ ct mark . ip {address} counter }}'
    )


def counted_bytes(answer: Any) -> dict[Slot, int]:
    """Bytes of one direction from `nft -j list set`; empty when there is no such set."""
    items = answer.get("nftables", ()) if isinstance(answer, dict) else ()
    found: dict[Slot, int] = {}
    for item in items:
        for element in item.get("set", {}).get("elem", ()):
            mark, address = element["elem"]["val"]["concat"]
            client = Client(mark & ENTRY_MASK, IPv4Address(address))
            found[client, exit_number(mark)] = int(element["elem"]["counter"]["bytes"])
    return found


class Traffic:
    """The speed of each client through each exit, bytes per second, averaged."""

    def __init__(self) -> None:
        self.bytes: Mapping[Slot, int] = {}
        self.speeds: dict[Slot, float] = {}
        self._measured_at: float | None = None

    def record(self, counted: Mapping[Slot, int], now: float) -> None:
        """Take new counters. The first ones have no speed: when they began is not known."""
        before, self.bytes = self.bytes, counted
        elapsed = now - self._measured_at if self._measured_at is not None else 0.0
        self._measured_at = now
        if elapsed <= 0:
            self.speeds = {slot: self.speeds.get(slot, 0.0) for slot in counted}
            return
        keep = math.exp(-elapsed / _AVERAGED)
        self.speeds = {
            slot: self.speeds.get(slot, 0.0) * keep
            + _grown(before.get(slot, 0), total) / elapsed * (1 - keep)
            for slot, total in counted.items()
        }


def _grown(before: int, now: int) -> int:
    """A counter smaller than before has started again from zero."""
    return now - before if now >= before else now
