"""nftables of an agent: a table replaced in one transaction, network sets, byte counters."""

import ipaddress
import json
import subprocess
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field


def table(name: str, body: Sequence[str]) -> str:
    """The text for one `nft -f` that replaces the whole IPv4 table.

    Declaring and deleting the table first replaces it atomically, with no moment without rules.
    """
    lines = [f"table ip {name}", f"delete table ip {name}", f"table ip {name} {{", *body, "}"]
    return "\n".join(lines) + "\n"


def network_set(name: str, networks: Sequence[str]) -> list[str]:
    """The lines of a set of IPv4 networks for the body of `table`; it may be empty."""
    lines = [f"\tset {name} {{", "\t\ttype ipv4_addr", "\t\tflags interval", "\t\tauto-merge"]
    if networks:
        lines.append("\t\telements = { " + ",\n\t\t\t".join(networks) + " }")
    return [*lines, "\t}"]


def parse_networks(text: str) -> tuple[str, ...]:
    """A network list, merged; ValueError if it is empty or a line is bad.

    One network per line, `#` starts a comment (`amnezia_core.relay.NetworkList`).
    """
    networks = []
    for line in text.splitlines():
        entry = line.split("#", 1)[0].strip()
        if entry:
            networks.append(ipaddress.IPv4Network(entry))
    if not networks:
        raise ValueError("the list is empty")
    return tuple(str(network) for network in ipaddress.collapse_addresses(networks))


def apply(rules: str) -> None:
    """Load the rules in one transaction; a failed one leaves the old rules in place."""
    subprocess.run(["nft", "-f", "-"], input=rules, text=True, check=True)


def read_counters(name: str) -> dict[str, int]:
    """Bytes of each named counter of the table; empty when there is no such table."""
    found = subprocess.run(
        ["nft", "-j", "list", "counters", "table", "ip", name],
        capture_output=True, text=True, check=False,
    )  # fmt: skip
    return parse_counters(found.stdout) if found.returncode == 0 else {}


def parse_counters(text: str) -> dict[str, int]:
    """Bytes by counter name from `nft -j list counters`."""
    items = json.loads(text or "{}").get("nftables", ())
    counters = [item["counter"] for item in items if isinstance(item, dict) and "counter" in item]
    return {str(counter.get("name", "")): int(counter.get("bytes", 0)) for counter in counters}


@dataclass
class CounterTotals:
    """Bytes of each named counter, kept across rule replacements, which reset the nft counters."""

    base: dict[str, int] = field(default_factory=dict)

    def keep(self, current: Mapping[str, int]) -> None:
        """Add the counters of the rules about to be replaced."""
        for name, counted in current.items():
            self.base[name] = self.base.get(name, 0) + counted

    def total(self, name: str, current: Mapping[str, int]) -> int:
        return self.base.get(name, 0) + current.get(name, 0)
