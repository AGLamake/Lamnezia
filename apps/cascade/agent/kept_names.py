"""The file that keeps the addresses of the domain rules while the agent is restarted.

A subdomain gets into the set of its rule only when a client asks for it, and a client that
still remembers the answer does not ask again. Without the file its connections would pass the
rule after a restart. It holds no names: a rule is known by the hash of its domains, so its
number given to other domains gets nothing.
"""

import hashlib
import json
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from ipaddress import IPv4Address
from pathlib import Path
from typing import Any

from agent_kit.commands import write_secret
from amnezia_core.cascade_rule_nft import NAME_TIMEOUT, RuleData

FILE = "names.json"


@dataclass(frozen=True)
class _Kept:
    """The addresses of one rule, each with the time it leaves the set."""

    domains: str
    addresses: Mapping[IPv4Address, int]


class KeptNames:
    """What the sets of the domain rules held, for the first table after a restart."""

    def __init__(
        self, folder: Path, clock: Callable[[], float], log: Callable[[str], None]
    ) -> None:
        self._path = folder / FILE
        self._clock = clock
        self._kept: dict[int, _Kept] = {}
        try:
            self._kept = _parse(self._path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            pass
        except (OSError, ValueError) as error:
            log(f"{FILE}: {type(error).__name__}")

    def fill(self, data: Mapping[int, RuleData]) -> dict[int, RuleData]:
        """The data with the kept addresses that have time left, for the rules with the same
        domains as before."""
        filled = dict(data)
        for number, read in data.items():
            kept = self._kept.get(number)
            if kept and read.domains and kept.domains == _digest(read.domains):
                filled[number] = replace(read, addresses=self._left(kept))
        return filled

    def save(self, resolved: Mapping[int, RuleData]) -> None:
        """Replace the file with the sets of now; the rules that are gone leave it."""
        now = int(self._clock())
        rules = {
            str(number): {
                "domains": _digest(read.domains),
                "addresses": {str(address): now + left for address, left in read.addresses.items()},
            }
            for number, read in resolved.items()
        }
        temporary = self._path.with_suffix(".tmp")
        write_secret(temporary, json.dumps(rules) + "\n")
        temporary.replace(self._path)

    def _left(self, kept: _Kept) -> dict[IPv4Address, int]:
        """The seconds left; a clock set back does not give an address more than a full term."""
        now = int(self._clock())
        return {
            address: min(until - now, NAME_TIMEOUT)
            for address, until in kept.addresses.items()
            if until > now
        }


def _digest(domains: Sequence[str]) -> str:
    return hashlib.sha256("\n".join(sorted(domains)).encode()).hexdigest()


def _parse(text: str) -> dict[int, _Kept]:
    """ValueError when the text is not such a file."""
    try:
        return {int(number): _rule(kept) for number, kept in json.loads(text).items()}
    except (AttributeError, KeyError, TypeError) as error:
        raise ValueError("not a file of kept addresses") from error


def _rule(kept: Any) -> _Kept:
    addresses = {IPv4Address(address): int(end) for address, end in kept["addresses"].items()}
    return _Kept(str(kept["domains"]), addresses)
