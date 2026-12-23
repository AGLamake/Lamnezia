"""Cloudflare WARP as an exit of one server: setting it up, registering it again and removing it."""

import json
from collections.abc import Iterator
from contextlib import ExitStack, contextmanager

from django.db import transaction
from django.utils.translation import gettext as _

from amnezia_core.cascade_exits import AwgExit
from apps.accounts.models import User
from apps.audit.services import journal as audit
from apps.cascade.errors import CascadeError, CascadeErrorCode
from apps.cascade.models import CascadeAgent, Exit, ExitKind
from apps.cascade.services.exit_peers import check_unused, delete_exit
from apps.cascade.services.exits import free_name
from apps.cascade.services.warp_api import WarpApi, WarpDevice
from apps.cascade.services.warp_rules import WarpMode, apply_mode, check_mode
from apps.operations.models import Operation
from apps.operations.services.context import OperationContext
from apps.operations.services.launcher import launch
from apps.protocols.services import host_scripts
from apps.protocols.services.host_setup import log_tail
from apps.servers.models import Server
from apps.servers.services.connection import connect
from apps.ssh.errors import CatalogError
from apps.ssh.services import RemoteHost

WARP_KIND = "cascade.warp"
RENEW_WARP_KIND = "cascade.warp_renew"
_HAS_CURL = "command -v curl >/dev/null 2>&1"


class WarpSetup:
    """One operation on the WARP exit of a server."""

    def __init__(self, server: Server, ctx: OperationContext) -> None:
        self._server = server
        self._ctx = ctx

    def set_up(self, mode: WarpMode) -> None:
        """Register the server if it has no WARP yet, then make the rules of the mode."""
        check_mode(self._server.pk, mode)
        way = self._found() or self._add()
        with self._ctx.step(_("Set the rules")):
            apply_mode(way, self._server.pk, mode, self._ctx)

    def renew(self, way: Exit) -> None:
        """Another registration for the same exit; its rules stay as they are."""
        with self._locked() as host:
            way.refresh_from_db()
            old = _device(way)
            _fill(way, *self._register(host))
            way.save(update_fields=["host", "port", "settings"])
            self._forget(host, old)

    def remove(self, way: Exit) -> None:
        """Delete the exit, then its registration; a server that does not answer keeps the exit
        in the panel no longer."""
        check_unused(way)
        device = _device(way)
        with self._ctx.step(_("Delete the exit from the panel")):
            delete_exit(way)
        try:
            with self._locked() as host:
                self._forget(host, device)
        except CatalogError as error:
            self._leave(error)

    def _found(self) -> Exit | None:
        return Exit.objects.filter(server=self._server).first()

    def _add(self) -> Exit:
        with self._locked() as host:
            # Another operation may have added it while this one waited for the server.
            found = self._found()
            if found is not None:
                return found
            way = Exit(
                name=free_name(f"WARP {self._server.name}"),
                kind=ExitKind.WARP,
                server=self._server,
            )
            _fill(way, *self._register(host))
            way.save()
            return way

    def _register(self, host: RemoteHost) -> tuple[WarpDevice, AwgExit]:
        self._install_curl(host)
        with self._ctx.step(_("Register in Cloudflare WARP")):
            try:
                device, way = WarpApi(host).register()
            except CascadeError as error:
                self._ctx.log(error.detail)
                raise
            self._ctx.log(_("WARP is reached at %(address)s.") % {"address": way.endpoint})
            return device, way

    def _install_curl(self, host: RemoteHost) -> None:
        if host.sh(_HAS_CURL).ok:
            return
        with self._ctx.step(_("Install curl")):
            script = host_scripts.install_packages(["curl"])
            result = host.sh(script, timeout=host_scripts.APT_TIMEOUT)
            if not result.ok:
                log_tail(self._ctx, result)
                raise CascadeError(CascadeErrorCode.WARP_NO_CURL)

    def _forget(self, host: RemoteHost, device: WarpDevice) -> None:
        """End the registration; one that stays harms nothing, so a refusal is only logged."""
        try:
            WarpApi(host).remove(device)
        except CatalogError as error:
            self._leave(error)

    def _leave(self, error: CatalogError) -> None:  # type: ignore[type-arg]
        with self._ctx.step(_("Leave the old registration at Cloudflare")):
            self._ctx.log(error.message)
            if isinstance(error, CascadeError):
                self._ctx.log(error.detail)

    @contextmanager
    def _locked(self) -> Iterator[RemoteHost]:
        with ExitStack() as stack:
            with self._ctx.step(_("Connect to the server")):
                host = stack.enter_context(connect(self._server))
            with self._ctx.step(_("Wait for other operations on the server")):
                stack.enter_context(host.lock())
            yield host


def start_setup(
    agent: CascadeAgent, mode: WarpMode, *, user: User, ip: str | None = None
) -> Operation:
    """Set up WARP on the server of the agent, or give the one it has another traffic."""
    check_mode(agent.server_id, mode)
    return _start(WARP_KIND, agent.server, {"mode": mode.value}, user=user, ip=ip)


def start_renewal(way: Exit, *, user: User, ip: str | None = None) -> Operation:
    return _start(RENEW_WARP_KIND, server_of(way), {"exit_id": way.pk}, user=user, ip=ip)


def server_of(way: Exit) -> Server:
    if way.server is None:
        raise ValueError(f"The exit {way.pk} is not WARP.")
    return way.server


@transaction.atomic
def _start(
    kind: str, server: Server, params: dict[str, object], *, user: User, ip: str | None
) -> Operation:
    operation = launch(kind, {"server_id": server.pk, **params}, user=user, subject=str(server))
    data = {**params, "operation": operation.pk}
    audit.log(kind, actor=user, target=server, data=data, ip=ip)
    return operation


def _fill(way: Exit, device: WarpDevice, settings: AwgExit) -> None:
    way.host, way.port = settings.endpoint.host, settings.endpoint.port
    registration = {"id": device.device_id, "token": device.token}
    way.settings = json.dumps({**settings.to_dict(), "registration": registration})


def _device(way: Exit) -> WarpDevice:
    registration = json.loads(way.settings)["registration"]
    return WarpDevice(registration["id"], registration["token"])
