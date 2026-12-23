"""Service peers of managed exits: the agent of each server goes through a panel server as a peer
of its own there.

The keys app knows these peers from here, so it neither imports nor reports them as clients.
"""

from collections.abc import Collection, Iterator
from contextlib import ExitStack, contextmanager
from ipaddress import IPv4Address, IPv4Network

from django.db import transaction
from django.db.models import RestrictedError
from django.utils.translation import gettext as _

from amnezia_core.containers import WG_CONTAINERS
from amnezia_core.keys import KeyPair
from apps.cascade.errors import CascadeError, CascadeErrorCode
from apps.cascade.models import CascadeAgent, Exit, ExitPeer
from apps.keys.services.peers import PeerManager
from apps.keys.services.service_peers import reserved_addresses, service_peers
from apps.operations.services.context import OperationContext
from apps.protocols.models import ProtocolInstance
from apps.servers.services.connection import connect
from apps.ssh.errors import CatalogError
from apps.traffic.services.targets import peer_owners

# The name the Amnezia app shows in the client list of the exit server.
PEER_NAME = "Lamnezia cascade"


class ExitPeers:
    """Puts the service peers of one exit on its server and takes them off."""

    def __init__(self, way: Exit, ctx: OperationContext) -> None:
        if way.instance is None:
            raise ValueError(f"The exit {way.pk} is not on a panel server.")
        self._exit = way
        self._instance: ProtocolInstance = way.instance
        self._ctx = ctx

    def place(self, agent: CascadeAgent) -> None:
        """Put the peer of the agent, or put it again; safe to repeat."""
        if self._instance.removed:
            raise CascadeError(CascadeErrorCode.EXIT_REMOVED, str(self._exit))
        peer = self._peer_of(agent)
        with self._manager() as manager:
            if peer.address is not None:
                manager.enable(peer.to_peer(), PEER_NAME)
                return
            added = manager.add(
                peer.public_key, PEER_NAME, reserved=reserved_addresses(self._instance.source)
            )
        peer.host_number = self._place_of(added.addresses[0])
        peer.save(update_fields=["host_number"])

    def withdraw(self, peer: ExitPeer) -> None:
        """Take one peer off; if the server does not let it, the peer stays until the exit goes."""
        try:
            if not self._instance.removed:
                with self._manager() as manager:
                    manager.revoke(peer.public_key)
        except CatalogError as error:
            with self._ctx.step(_("Leave the service peer until the exit is removed")):
                self._ctx.log(error.message)
        else:
            peer.delete()

    def remove(self, *, forget: bool = False) -> None:
        """Take every peer off the server, then delete the exit. With `forget` the server is not
        asked and keeps them."""
        check_unused(self._exit)
        peers = list(self._exit.peers.all())
        if forget:
            with self._ctx.step(_("Leave the service peers on the exit server")):
                self._ctx.log(_("Service peers left: %(count)d.") % {"count": len(peers)})
        elif peers and not self._instance.removed:
            with self._manager() as manager:
                for peer in peers:
                    manager.revoke(peer.public_key)
                    peer.delete()
        with self._ctx.step(_("Delete the exit from the panel")):
            delete_exit(self._exit)

    def _peer_of(self, agent: CascadeAgent) -> ExitPeer:
        pair = KeyPair.generate()
        keys = {"private_key": pair.private_key, "public_key": pair.public_key}
        peer, _created = ExitPeer.objects.get_or_create(exit=self._exit, agent=agent, defaults=keys)
        return peer

    def _place_of(self, address: IPv4Address) -> int:
        network = IPv4Network(self._instance.subnet)
        if address not in network:
            raise CascadeError(CascadeErrorCode.EXIT_SUBNET, str(self._exit))
        return int(address) - int(network.network_address)

    @contextmanager
    def _manager(self) -> Iterator[PeerManager]:
        with ExitStack() as stack:
            title = _("Connect to the exit server %(server)s")
            with self._ctx.step(title % {"server": self._instance.server}):
                host = stack.enter_context(connect(self._instance.server))
            yield PeerManager(host, self._ctx, WG_CONTAINERS[self._instance.container])


def check_unused(way: Exit) -> None:
    if way.steps.exists():
        raise CascadeError(CascadeErrorCode.EXIT_IN_USE, str(way))


def delete_exit(way: Exit) -> None:
    """Delete the exit from the panel; CascadeError EXIT_IN_USE when a rule uses it."""
    try:
        with transaction.atomic():
            way.delete()
    except RestrictedError as error:
        raise CascadeError(CascadeErrorCode.EXIT_IN_USE, str(way)) from error


def lacking_exits(agent: CascadeAgent) -> list[Exit]:
    """Managed exits the rules of the server use without a service peer for its agent. An exit
    on the server itself never gets one, nor does one whose protocol is removed."""
    placed = ExitPeer.objects.filter(agent=agent, host_number__isnull=False)
    return list(
        Exit.objects.filter(
            rules__server=agent.server_id,
            instance__isnull=False,
            instance__container_removed_at__isnull=True,
        )
        .exclude(instance__server=agent.server_id)
        .exclude(pk__in=placed.values("exit_id"))
        .select_related("instance__server")
        .distinct()
        .order_by("pk")
    )


@service_peers.register
def exit_peers(source: str) -> dict[str, str]:
    """The service peers of the exit on the instance of `source`, by public key."""
    instance_id = ProtocolInstance.pk_of(source)
    if instance_id is None:
        return {}
    found = ExitPeer.objects.filter(exit__instance=instance_id).select_related("exit__instance")
    return {peer.public_key: str(peer.address) for peer in found if peer.address is not None}


@service_peers.register_finder
def known_exit_peers(public_keys: Collection[str]) -> set[str]:
    """The service peers of any exit among `public_keys`."""
    found = ExitPeer.objects.filter(public_key__in=public_keys)
    return set(found.values_list("public_key", flat=True))


@peer_owners.register
def exit_peer_owners() -> Iterator[tuple[str, str]]:
    """The traffic of a service peer is the traffic of its exit, not of a key."""
    for public_key, exit_id in ExitPeer.objects.values_list("public_key", "exit_id"):
        yield public_key, f"exit:{exit_id}"
