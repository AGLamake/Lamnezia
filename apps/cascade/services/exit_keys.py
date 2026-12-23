"""Whose traffic a client of a cascade agent is: the keys behind its addresses in the tunnel."""

from collections.abc import Collection
from ipaddress import IPv4Address

from amnezia_core.cascade_files import Client
from apps.cascade.services.config import ENTRY_NUMBERS, entry_instances
from apps.keys.models import AccessKey, KeyStatus
from apps.servers.models import Server
from apps.traffic.models import TrafficSource


def keys_by_client(server_id: int, clients: Collection[Client]) -> dict[Client, int]:
    """The key of each client of the server's entries that has one in the panel."""
    if not clients:
        return {}
    sources = {
        instance.source: ENTRY_NUMBERS[instance.container]
        for instance in entry_instances(Server(pk=server_id))
    }
    # A member of a server group holds the keys of the leading server.
    held = TrafficSource.objects.filter(source__in=sources).exclude(key_source="")
    for source, key_source in held.values_list("source", "key_source"):
        sources[key_source] = sources.pop(source)
    keys = AccessKey.objects.filter(
        source__in=sources, client_ip__in=[str(client.address) for client in clients]
    ).exclude(status=KeyStatus.REVOKED)
    found = {
        Client(sources[source], IPv4Address(address)): pk
        for source, address, pk in keys.values_list("source", "client_ip", "pk")
    }
    return {client: found[client] for client in clients if client in found}
