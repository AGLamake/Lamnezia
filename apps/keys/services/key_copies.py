"""Copies of the active keys of a server made from the panel, such as a relay clone.

The copy is not read from the server, so a peer the panel does not hold as an active key stays
only on the server: the copy lacks it, and its client does not work through the copy. The keys
app does not know who makes copies: the app that does registers them, and the differences page
marks the peers they lack.
"""

from collections import defaultdict
from dataclasses import dataclass

from apps.core.services.providers import Providers
from apps.keys.models import DriftKind

# Differences whose peer is on the server but not among the active keys of the panel.
LACKED_KINDS = frozenset({DriftKind.UNKNOWN_PEER, DriftKind.UNEXPECTED})


@dataclass(frozen=True)
class KeyCopy:
    """A copy named `name` of the keys of `source`; `public_keys` are the peers the copy holds
    as last read where it lives, None before a reading."""

    source: str
    name: str
    public_keys: frozenset[str] | None = None

    def lacks(self, kind: str, public_key: str) -> bool:
        """The peer of a difference works on the server but not through the copy."""
        if kind not in LACKED_KINDS:
            return False
        return self.public_keys is None or public_key not in self.public_keys


class KeyCopies(Providers[KeyCopy]):
    """Copies of the keys of the sources.

    Usage: ``@key_copies.register`` on a function that yields them.
    """

    def by_source(self) -> dict[str, list[KeyCopy]]:
        """The copies of each source that has any, by name."""
        copies: dict[str, list[KeyCopy]] = defaultdict(list)
        for copy in self:
            copies[copy.source].append(copy)
        return {source: sorted(found, key=lambda c: c.name) for source, found in copies.items()}


key_copies = KeyCopies()
