"""Peers the panel keeps on servers for itself, not for users, such as the relay probe.

The keys app does not know who owns them: reconciliation and import ask `service_peers`, and
the address of a new key never takes one of theirs.
"""

from collections.abc import Callable, Collection
from ipaddress import IPv4Address

from apps.keys.models import DISABLED_STATUSES, AccessKey

# Public key → tunnel address of the service peers of a key source.
type Lookup = Callable[[str], dict[str, str]]
# Public keys among those given that are service peers of any source.
type Finder = Callable[[Collection[str]], set[str]]


class ServicePeers:
    """Peers the panel puts on servers for itself, not for users: reconciliation skips them.

    The app that owns such a peer registers a lookup of their public keys and tunnel addresses
    by key source::

        @service_peers.register
        def relay_peers(source: str) -> dict[str, str]: ...

    and a finder of them by public key, for files a server no longer runs::

        @service_peers.register_finder
        def known_relay_peers(public_keys: Collection[str]) -> set[str]: ...
    """

    def __init__(self) -> None:
        self._lookups: list[Lookup] = []
        self._finders: list[Finder] = []

    def register(self, lookup: Lookup) -> Lookup:
        self._lookups.append(lookup)
        return lookup

    def register_finder(self, finder: Finder) -> Finder:
        self._finders.append(finder)
        return finder

    def among(self, public_keys: Collection[str]) -> set[str]:
        """Those of `public_keys` that are service peers, of whichever source: e.g. in a snapshot
        of the files of a group the server has left since."""
        return set().union(*(finder(public_keys) for finder in self._finders))

    def of(self, source: str) -> set[str]:
        """Public keys of the service peers of `source`."""
        return {public_key for found in self._found(source) for public_key in found}

    def addresses(self, source: str) -> list[IPv4Address]:
        """Tunnel addresses of the service peers of `source`: no key may take them."""
        return [IPv4Address(address) for found in self._found(source) for address in found.values()]

    def _found(self, source: str) -> list[dict[str, str]]:
        return [lookup(source) for lookup in self._lookups]


service_peers = ServicePeers()


def reserved_addresses(source: str, exclude: Collection[int] = ()) -> list[IPv4Address]:
    """Addresses a new peer of `source` must not take, though the server may not have them:
    disabled keys keep theirs to come back with them, service peers keep theirs on a group
    member that does not have them yet. `exclude` are primary keys of keys that lose theirs.
    """
    addresses = (
        AccessKey.objects.filter(source=source, status__in=DISABLED_STATUSES)
        .exclude(client_ip=None)
        .exclude(pk__in=exclude)
        .values_list("client_ip", flat=True)
    )
    return [IPv4Address(ip) for ip in addresses] + service_peers.addresses(source)
