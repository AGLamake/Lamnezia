"""Creating and removing exits: through a panel server with a service peer, by a client config of
someone else's server, or through a SOCKS5 proxy. Cloudflare WARP is set up in warp.py."""

import json
from itertools import count

from django.db import transaction
from django.db.models import QuerySet

from amnezia_core.cascade_exits import AwgExit, SocksExit
from amnezia_core.containers import WG_CONTAINERS
from apps.accounts.models import User
from apps.audit.services import journal as audit
from apps.cascade.errors import CascadeError, CascadeErrorCode
from apps.cascade.models import CascadeAgent, Exit, ExitKind
from apps.cascade.services.exit_peers import check_unused, delete_exit
from apps.operations.models import Operation
from apps.operations.services.launcher import launch
from apps.protocols.models import ProtocolInstance
from apps.servers.models import Server

PLACE_KIND = "cascade.exit_place"
REMOVE_EXIT_KIND = "cascade.exit_remove"
IMPORT_ACTION = "cascade.exit_import"
PROXY_ACTION = "cascade.exit_proxy"
_NAME_LENGTH = 90  # room for a number after it


def exit_candidates(server: Server) -> QuerySet[ProtocolInstance]:
    """Protocols on other servers that may become an exit for the clients of `server`. The peers
    of a group are the same on every member, so a member is not one; the agent has IPv4 only."""
    return (
        ProtocolInstance.objects.filter(
            container__in=WG_CONTAINERS,
            container_removed_at__isnull=True,
            group_member__isnull=True,
            managed_exit__isnull=True,
        )
        .exclude(server=server)
        .exclude(server__host__contains=":")
        .select_related("server")
        .order_by("server__name", "container")
    )


@transaction.atomic
def create_managed(
    agent: CascadeAgent, instance_id: int, *, user: User, ip: str | None = None
) -> Operation:
    """Make a protocol of another panel server an exit and start putting the service peer there."""
    candidates = exit_candidates(agent.server).select_for_update(of=("self",))
    instance = candidates.filter(pk=instance_id).first()
    if instance is None:
        raise CascadeError(CascadeErrorCode.EXIT_TAKEN, str(instance_id))
    way = Exit.objects.create(
        name=free_name(instance.server.name), kind=ExitKind.MANAGED, instance=instance
    )
    return start_place(agent, way, user=user, ip=ip)


@transaction.atomic
def start_place(agent: CascadeAgent, way: Exit, *, user: User, ip: str | None = None) -> Operation:
    """Put the service peer of the agent on the exit server, or put it again."""
    return _start(PLACE_KIND, agent.server, way, user=user, ip=ip)


@transaction.atomic
def save_exit(name: str, way: AwgExit | SocksExit, *, user: User, ip: str | None = None) -> Exit:
    """Save an exit by a client config or a proxy; nothing changes on a server until a rule uses
    it."""
    proxy = isinstance(way, SocksExit)
    created = Exit.objects.create(
        name=name,
        kind=ExitKind.SOCKS5 if proxy else ExitKind.AWG_CONFIG,
        host=way.endpoint.host,
        port=way.endpoint.port,
        settings=json.dumps(way.to_dict()),
    )
    action = PROXY_ACTION if proxy else IMPORT_ACTION
    audit.log(action, actor=user, target=created, data={"host": created.host}, ip=ip)
    return created


@transaction.atomic
def remove_exit(
    server: Server, way: Exit, *, user: User, ip: str | None = None, forget: bool = False
) -> Operation | None:
    """Remove the exit: through a panel server by an operation that takes its service peers off,
    WARP by one that ends its registration, any other at once. `forget` leaves the peers on a
    server that does not answer."""
    check_unused(way)
    if way.instance is not None or way.kind == ExitKind.WARP:
        return _start(REMOVE_EXIT_KIND, server, way, user=user, ip=ip, forget=forget)
    audit.log(REMOVE_EXIT_KIND, actor=user, target=way, ip=ip)
    delete_exit(way)
    return None


def _start(
    kind: str, server: Server, way: Exit, *, user: User, ip: str | None, **params: object
) -> Operation:
    operation = launch(
        kind, {"server_id": server.pk, "exit_id": way.pk, **params}, user=user, subject=str(way)
    )
    audit.log(kind, actor=user, target=way, data={"operation": operation.pk}, ip=ip)
    return operation


def free_name(name: str) -> str:
    """The name of the server, numbered when an exit has it already."""
    name = name[:_NAME_LENGTH]
    taken = set(Exit.objects.filter(name__startswith=name).values_list("name", flat=True))
    numbered = (f"{name} {number}" for number in count(2))
    return name if name not in taken else next(free for free in numbered if free not in taken)
