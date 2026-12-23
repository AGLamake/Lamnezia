"""Installing, updating and removing the cascade agent of a server, and the periodic sync.

Until the agent has attached a container, the leak guard keeps its clients from going out with the
address of the server; a removal therefore lets the agent detach the containers first and takes
the guard off last (docs/research/cascade.md).
"""

from collections.abc import Collection, Iterable, Iterator
from contextlib import ExitStack, contextmanager

from django.db import transaction
from django.utils import timezone
from django.utils.translation import gettext as _

from apps.accounts.models import User
from apps.audit.services import journal as audit
from apps.cascade.errors import CascadeError, CascadeErrorCode
from apps.cascade.models import SYNC_ERROR_LENGTH, CascadeAgent, Exit
from apps.cascade.services.config import ENTRY_NUMBERS, CascadePlan
from apps.cascade.services.container import CascadeContainer
from apps.cascade.services.exit_peers import ExitPeers, lacking_exits
from apps.cascade.services.host import CascadeHost
from apps.cascade.services.image import IMAGE_VERSION, agent_digest
from apps.operations.models import Operation
from apps.operations.services.context import OperationContext
from apps.operations.services.launcher import launch
from apps.operations.services.server_work import ServerOperations
from apps.protocols.services.host_setup import HostSetup
from apps.servers.models import Server
from apps.servers.services.connection import connect
from apps.ssh.errors import SshError
from apps.ssh.services import RemoteHost

INSTALL_KIND = "cascade.install"
UPDATE_KIND = "cascade.update"
REMOVE_KIND = "cascade.remove"
_OPERATIONS = ServerOperations((INSTALL_KIND, UPDATE_KIND, REMOVE_KIND))


class CascadeDeployment:
    """One operation on the cascade agent of a server."""

    def __init__(self, agent: CascadeAgent, ctx: OperationContext) -> None:
        self._agent = agent
        self._ctx = ctx

    def install(self, confirmed: Collection[str] = ()) -> None:
        """Check the server, prepare it, set the guard, then start the agent with its files.

        `confirmed` are the other containers the administrator agreed to leave without new
        connections while the agent is down.
        """
        self._place_exits()
        self._plan()
        with ExitStack() as stack:
            remote = self._connect(stack)
            setup = HostSetup(remote, self._ctx)
            setup.check_os()
            host = CascadeHost(remote, self._ctx)
            host.check()
            with self._lock(remote):
                setup.prepare()
                self._confirm(host, confirmed)
                host.install_nft()
                container = CascadeContainer(remote, self._ctx)
                container.build()
                host.enable_guard()
                container.start()
                plan = self._plan()
                container.write(plan)
        self._agent.installed_at = timezone.now()
        self._agent.image_version = IMAGE_VERSION
        self._synced(plan)

    def update(self) -> None:
        """Write the guard, the settings and the agent of now."""
        self._place_exits()
        with ExitStack() as stack:
            remote = self._connect(stack)
            with self._lock(remote):
                container = CascadeContainer(remote, self._ctx)
                container.ensure_running()
                CascadeHost(remote, self._ctx).enable_guard()
                plan = self._plan()
                container.write(plan)
        self._synced(plan)

    def remove(self) -> None:
        """Take the agent and the guard off the server. A server that does not answer keeps them,
        and its clients stay without a way out until the cascade is installed again."""
        with ExitStack() as stack:
            try:
                remote = self._connect(stack)
            except SshError as error:
                with self._ctx.step(_("Leave the container on the server that does not answer")):
                    self._ctx.log(error.message)
            else:
                with self._lock(remote):
                    self._remove_from(remote)
        for peer in self._agent.exit_peers.select_related("exit__instance__server"):
            ExitPeers(peer.exit, self._ctx).withdraw(peer)
        self._agent.delete()

    def _place_exits(self) -> None:
        """Put the service peers the rules of the server lack; before this server is locked, as
        an exit server is locked meanwhile."""
        for way in lacking_exits(self._agent):
            ExitPeers(way, self._ctx).place(self._agent)

    def _remove_from(self, remote: RemoteHost) -> None:
        container = CascadeContainer(remote, self._ctx)
        host = CascadeHost(remote, self._ctx)
        attached = self._agent.installed or container.exists
        released = container.release()
        container.remove()
        host.disable_guard()
        if attached and not released:
            instances = self._agent.server.instances.filter(
                container__in=ENTRY_NUMBERS, container_removed_at__isnull=True
            )
            host.restart(instances.values_list("container", flat=True))

    def _connect(self, stack: ExitStack) -> RemoteHost:
        with self._ctx.step(_("Connect to the server")):
            return stack.enter_context(connect(self._agent.server))

    @contextmanager
    def _lock(self, host: RemoteHost) -> Iterator[None]:
        with ExitStack() as stack:
            with self._ctx.step(_("Wait for other operations on the server")):
                stack.enter_context(host.lock())
            yield

    def _plan(self) -> CascadePlan:
        with self._ctx.step(_("Prepare the settings of the cascade")):
            plan = CascadePlan.of(self._agent.server)
            for entry in plan.config.entries:
                self._ctx.log(f"{entry.container} · {entry.subnet}")
            return plan

    def _confirm(self, host: CascadeHost, confirmed: Collection[str]) -> None:
        """Stop unless the administrator agreed to every other container the guard touches."""
        with self._ctx.step(_("Look for other containers")):
            found = host.foreign_containers(ENTRY_NUMBERS)
            waiting = sorted(set(found) - set(confirmed) - set(self._agent.confirmed))
            for name in waiting:
                self._ctx.log(name)
            self._agent.foreign = waiting
            if not waiting:
                self._agent.confirmed = found
            self._agent.save(update_fields=["foreign", "confirmed"])
            if waiting:
                raise CascadeError(CascadeErrorCode.FOREIGN_CONTAINERS, ", ".join(waiting))

    def _synced(self, plan: CascadePlan) -> None:
        with self._ctx.step(_("Save the state of the cascade")):
            self._agent.synced = plan.digest
            self._agent.synced_at = timezone.now()
            self._agent.agent_digest = agent_digest()
            self._agent.sync_error = ""
            fields = ["installed_at", "image_version", "agent_digest"]
            self._agent.save(update_fields=[*fields, "synced", "synced_at", "sync_error"])


def start(
    kind: str,
    server: Server,
    *,
    user: User,
    ip: str | None = None,
    confirmed: Iterable[str] = (),
) -> Operation:
    """Launch an operation on the cascade of the server; install gives it the role first."""
    params: dict[str, object] = {"server_id": server.pk}
    with transaction.atomic():
        if kind == INSTALL_KIND:
            CascadeAgent.objects.get_or_create(server=server)
            params["confirmed"] = sorted(confirmed)
        elif not CascadeAgent.objects.filter(server=server).exists():
            raise CascadeError(CascadeErrorCode.NOT_INSTALLED, str(server))
        operation = launch(kind, params, user=user, subject=str(server))
        audit.log(kind, actor=user, target=server, data={"operation": operation.pk}, ip=ip)
    return operation


def sync_agents(servers: Iterable[int] | None = None) -> None:
    """Start an update of every installed agent whose settings changed since they were written.

    `servers` limits the sync to the agents on them. Settings that make no config are not tried
    every minute: the reason is kept for the server card and the agent keeps the previous ones.
    """
    agents = CascadeAgent.objects.filter(installed_at__isnull=False).select_related("server")
    if servers is not None:
        agents = agents.filter(server_id__in=servers)
    for agent in agents:
        if not _OPERATIONS.busy(agent.server_id):
            _sync(agent)


def _sync(agent: CascadeAgent) -> None:
    problem, digest = "", agent.synced
    try:
        digest = CascadePlan.of(agent.server).digest
    except CascadeError as error:
        problem = error.detail
    lacking = lacking_exits(agent)
    silent = [way for way in lacking if not _online(way)]
    if silent:
        problem = f"The server of the exit {silent[0]} does not answer."
    problem = problem[:SYNC_ERROR_LENGTH]
    changed = problem != agent.sync_error
    if changed:
        agent.sync_error = problem
        agent.save(update_fields=["sync_error"])
    # An update puts the service peers that lack; when it fails, it is not repeated by the minute.
    placing = bool(lacking) and not silent and changed
    if not placing and (problem or digest == agent.synced):
        return
    with transaction.atomic():
        # A sync by the minute and one by a change must not start two updates.
        CascadeAgent.objects.select_for_update().filter(pk=agent.pk).first()
        if not _OPERATIONS.busy(agent.server_id):
            launch(UPDATE_KIND, {"server_id": agent.server_id}, subject=str(agent.server))


def _online(way: Exit) -> bool:
    return way.instance is not None and way.instance.server.online is True


def blocked_by(operation: Operation) -> set[int]:
    """The servers whose last cascade operation found the server busy while `operation` ran."""
    return _OPERATIONS.blocked_by(operation)
