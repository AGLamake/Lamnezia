"""A pair of keys for one device, AWG and VLESS: if one protocol is blocked, the other one stays.

The developers of the Amnezia app give their users such a pair; see docs/wiki, "Keys".
"""

from collections.abc import Iterable
from enum import StrEnum

from amnezia_core.containers import AWG2, AWG_LEGACY
from amnezia_core.xray import XRAY_CONTAINER
from apps.keys.services.instances import instances


class PairFamily(StrEnum):
    AWG = "awg"
    XRAY = "xray"


AWG_CONTAINERS = frozenset({AWG2.name, AWG_LEGACY.name})
_FAMILIES = {
    **dict.fromkeys(AWG_CONTAINERS, PairFamily.AWG),
    XRAY_CONTAINER: PairFamily.XRAY,
}


class ProtocolPair:
    """Which instances among `sources` make a pair: one of each family, same server or not."""

    def __init__(self, sources: Iterable[str]) -> None:
        wanted = list(sources)
        families = {
            instance.source: family
            for instance in instances
            if (family := _FAMILIES.get(instance.container.name)) is not None
        }
        self._families = {source: families[source] for source in wanted if source in families}

    @property
    def possible(self) -> bool:
        """Both families are among the sources."""
        return set(self._families.values()) == set(PairFamily)

    def titles(self, titles: dict[str, str]) -> dict[str, str]:
        """The entries of `titles` that can be one half of a pair."""
        return {source: title for source, title in titles.items() if source in self._families}

    def pairs(self, first: str, second: str) -> bool:
        families = {self._families.get(first), self._families.get(second)}
        return families == set(PairFamily)

    def partner(self, source: str) -> str | None:
        """The first instance of the other family, offered with `source` by default."""
        return next(
            (other for other in self._families if self.pairs(source, other)),
            None,
        )
