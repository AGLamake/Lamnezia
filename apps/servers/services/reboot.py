"""Reboot of a server by the button, until SSH and the containers that ran are back.

The panel cannot follow a reboot of its own machine: the page offers none for it, and the
operation refuses a server with the boot id of the machine it runs on itself.
"""

import shlex
from collections.abc import Callable
from contextlib import ExitStack
from enum import StrEnum
from pathlib import Path

from django.db import transaction
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy

from apps.accounts.models import User
from apps.audit.services import journal as audit
from apps.operations.models import Operation, OperationStatus
from apps.operations.services.context import OperationContext
from apps.operations.services.launcher import launch
from apps.operations.services.waiting import wait_until
from apps.relocation.services.panel_machine import PanelMachine
from apps.servers.models import Server
from apps.servers.services.connection import connect
from apps.ssh.errors import CatalogError, ErrorDescription, SshError
from apps.ssh.services import RemoteHost

REBOOT_KIND = "servers.reboot"
# The boot id of the kernel; a container of the panel sees the one of its machine.
LOCAL_BOOT_ID = Path("/proc/sys/kernel/random/boot_id")
_BACK_SECONDS = 600
_CONTAINER_SECONDS = 180
_POLL_SECONDS = 5
# The delay lets the SSH session close cleanly before the server goes down.
_REBOOT = (
    "systemd-run --on-active=3 systemctl reboot >/dev/null 2>&1"
    " || (nohup sh -c 'sleep 3; reboot' >/dev/null 2>&1 &)"
)
_RUNNING = "command -v docker >/dev/null 2>&1 || exit 0; " + shlex.join(
    ["docker", "ps", "--format", "{{.Names}}"]
)


class RebootErrorCode(StrEnum):
    PANEL_MACHINE = "reboot_panel_machine"
    NOT_BACK = "reboot_not_back"
    CONTAINERS_DOWN = "reboot_containers_down"


REBOOT_ERRORS: dict[RebootErrorCode, ErrorDescription] = {
    RebootErrorCode.PANEL_MACHINE: ErrorDescription(
        gettext_lazy("The panel runs on this server."),
        gettext_lazy(
            "The panel could not follow the reboot of its own machine. Reboot it over SSH or "
            "in the control panel of the hosting provider."
        ),
    ),
    RebootErrorCode.NOT_BACK: ErrorDescription(
        gettext_lazy("The server did not come back after the reboot."),
        gettext_lazy("Look at the server in the control panel of the hosting provider."),
    ),
    RebootErrorCode.CONTAINERS_DOWN: ErrorDescription(
        gettext_lazy("The server is back, but some containers did not start."),
        gettext_lazy("See the step log and restart them on the server page."),
    ),
}


class RebootError(CatalogError[RebootErrorCode]):
    """The reboot was refused or the server did not recover from it."""

    catalog = REBOOT_ERRORS


def on_panel_machine(server: Server, request_host: str = "") -> bool:
    """Whether one of the server's addresses is one of the panel's own."""
    machine = PanelMachine.current(request_host)
    hosts = [server.host, *server.addresses.values_list("host", flat=True)]
    return any(machine.includes(host) for host in hosts)


def start_reboot(server: Server, *, user: User, ip: str | None = None) -> Operation:
    """Launch the reboot; a press while one is unfinished returns that one."""
    with transaction.atomic():
        Server.objects.select_for_update().filter(pk=server.pk).first()
        unfinished = Operation.objects.filter(
            kind=REBOOT_KIND,
            status__in=(OperationStatus.PENDING, OperationStatus.RUNNING),
            params__server_id=server.pk,
        ).first()
        if unfinished is not None:
            return unfinished
        operation = launch(REBOOT_KIND, {"server_id": server.pk}, user=user, subject=str(server))
        audit.log(REBOOT_KIND, actor=user, target=server, data={"operation": operation.pk}, ip=ip)
    return operation


class ServerReboot:
    def __init__(self, server: Server, ctx: OperationContext) -> None:
        self._server = server
        self._ctx = ctx

    def run(self) -> None:
        with ExitStack() as stack:
            with self._ctx.step(_("Connect to the server")):
                host = stack.enter_context(connect(self._server))
            before, containers = self._reboot(host, stack)
        self._wait_for_server(before)
        self._wait_for_containers(containers)

    def _reboot(self, host: RemoteHost, stack: ExitStack) -> tuple[str, set[str]]:
        """Note what runs and reboot, under the server lock; the boot id from before."""
        with self._ctx.step(_("Wait for other operations on the server")):
            stack.enter_context(host.lock())
        with self._ctx.step(_("Reboot the server")):
            before = _boot_id(host)
            if before == _local_boot_id():
                raise RebootError(RebootErrorCode.PANEL_MACHINE, self._server.host)
            containers = _running(host)
            self._ctx.log(_("Running containers: %s") % (", ".join(sorted(containers)) or "—"))
            host.run(_REBOOT)
        return before, containers

    def _wait_for_server(self, before: str) -> None:
        with self._ctx.step(_("Wait for the server to come back")):
            back = lambda: self._ask(_boot_id) not in (None, before)  # noqa: E731
            if not wait_until(back, timeout=_BACK_SECONDS, interval=_POLL_SECONDS):
                raise RebootError(RebootErrorCode.NOT_BACK, self._server.host)

    def _wait_for_containers(self, wanted: set[str]) -> None:
        with self._ctx.step(_("Check the containers")):
            missing = set(wanted)

            def all_run() -> bool:
                running = self._ask(_running)
                if running is None:
                    return False
                missing.intersection_update(wanted - running)
                return wanted <= running

            if not wait_until(all_run, timeout=_CONTAINER_SECONDS, interval=_POLL_SECONDS):
                self._ctx.log(_("Not running: %s") % ", ".join(sorted(missing)))
                raise RebootError(RebootErrorCode.CONTAINERS_DOWN, ", ".join(sorted(missing)))
            self._ctx.log(_("All the containers run again."))

    def _ask[T](self, question: Callable[[RemoteHost], T]) -> T | None:
        """The answer over a new SSH session; None while the server does not give one."""
        try:
            with connect(self._server) as host:
                return question(host)
        except SshError:
            return None


def _local_boot_id() -> str | None:
    try:
        return LOCAL_BOOT_ID.read_text().strip()
    except OSError:
        return None


def _boot_id(host: RemoteHost) -> str:
    return host.run("cat /proc/sys/kernel/random/boot_id").strip()


def _running(host: RemoteHost) -> set[str]:
    return set(host.run(_RUNNING).split())
