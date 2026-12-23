"""The exit address of a server: its VPN clients go out from another IPv4 address of the host.

The rule and its timer are in services/exit_address_scripts.py. An administrator picks the
address on the server card from those the latest check found on the external interface. A change
checks the address before anything is written (it is on the interface and the server reaches the
internet from it) and puts the previous state back if the new rule does not take. Keys, `vpn://`
links and the Amnezia files keep the entry address. The panel keeps the latest reading in
`ExitAddress`, so the card shows it without connecting. A server with a script of an older version
gets the current one from an hourly task (`catch_up`).
"""

from collections.abc import Callable
from contextlib import ExitStack

from django.utils import timezone
from django.utils.translation import gettext as _

from apps.accounts.models import User
from apps.audit.services import journal as audit
from apps.operations.models import Operation
from apps.operations.services.context import OperationContext
from apps.operations.services.launcher import launch
from apps.protocols.errors import SetupError, SetupErrorCode
from apps.protocols.models import ExitAddress
from apps.protocols.services import exit_address_scripts as scripts
from apps.protocols.services import host_scripts
from apps.protocols.services.exit_address_scripts import ExitReading, ProbeReading
from apps.protocols.services.host_setup import log_tail
from apps.protocols.services.metadata_block import applies
from apps.servers.models import Server
from apps.ssh.errors import CatalogError
from apps.ssh.services import RemoteHost

CHECK_KIND = "protocols.exit.check"
SET_KIND = "protocols.exit.set"
RESET_KIND = "protocols.exit.reset"
KINDS = (CHECK_KIND, SET_KIND, RESET_KIND)
# Brings the current script to a server with an older one, for `catch_up`.
REFRESH_KIND = "protocols.exit.refresh"


class ExitAddressSwitch:
    """Changes and resets the exit address under the server lock (DESIGN.md 5.4).

    A change that fails after the check leaves the server as it was: the rule of the previous
    address, or none. Every action ends with a reading, saved for the server card.
    """

    def __init__(self, server: Server, host: RemoteHost, ctx: OperationContext) -> None:
        self._server = server
        self._host = host
        self._ctx = ctx

    def check(self) -> ExitReading:
        with self._ctx.step(_("Read the addresses of the server")):
            reading = self._read()
            self._report(reading)
        record(self._server, reading)
        return reading

    def set(self, address: str) -> ExitReading:
        """Send the clients out from the address; refused with no change if it does not work."""
        address = scripts.validated_address(address)
        with ExitStack() as stack:
            with self._ctx.step(_("Wait for other operations on the server")):
                stack.enter_context(self._host.lock())
            with self._ctx.step(_("Check systemd")):
                if not self._host.sh(scripts.HAS_SYSTEMD).ok:
                    raise SetupError(SetupErrorCode.EXIT_NO_SYSTEMD, "no /run/systemd/system")
            with self._ctx.step(_("Install nftables and curl")):
                self._install_tools()
            with self._ctx.step(_("Check the exit address")):
                before = self._read()
                self._probe(address)
            self._switch(before, lambda: self._apply(address, before.interface), address)
            # Under the lock: `refresh` reads the choice there.
            ExitAddress.objects.update_or_create(
                server=self._server,
                defaults={"address": address, "script_version": scripts.VERSION},
            )
        return self.check()

    def reset(self) -> ExitReading:
        """Send the clients out from the main address again."""
        with ExitStack() as stack:
            with self._ctx.step(_("Wait for other operations on the server")):
                stack.enter_context(self._host.lock())
            before = self._read()
            self._switch(before, self._remove, "")
            ExitAddress.objects.update_or_create(server=self._server, defaults={"address": None})
        return self.check()

    def refresh(self) -> None:
        """Write the current script for the chosen address; nothing for a server without one."""
        with ExitStack() as stack:
            with self._ctx.step(_("Wait for other operations on the server")):
                stack.enter_context(self._host.lock())
            chosen = ExitAddress.objects.filter(server=self._server, address__isnull=False).first()
            if chosen is None or chosen.address is None:
                return
            with self._ctx.step(_("Update the rule of the exit address")):
                interface = self._read().interface or chosen.interface
                self._apply(chosen.address, interface)
            ExitAddress.objects.filter(pk=chosen.pk).update(script_version=scripts.VERSION)
        self.check()

    def _switch(self, before: ExitReading, change: Callable[[], None], expected: str) -> None:
        """Make the change and see that the rule sends out from `expected` (empty: no rule);
        put the state of `before` back when it does not."""
        title = (
            _("Send the VPN clients out from %(address)s") % {"address": expected}
            if expected
            else _("Send the VPN clients out from the main address")
        )
        try:
            with self._ctx.step(title):
                change()
                after = self._read()
                if after.snat != expected or (expected and not after.timer_active):
                    raise SetupError(SetupErrorCode.EXIT_NOT_APPLIED, after.snat or "no rule")
        except CatalogError:
            self._restore(before)
            raise

    def _restore(self, before: ExitReading) -> None:
        """Put back the rule of the previous address, or none; a failure here is only logged,
        the error of the change is the one the operation shows."""
        with self._ctx.step(_("Put the previous exit address back")):
            try:
                if before.snat and before.interface:
                    self._apply(before.snat, before.interface)
                    self._ctx.log(
                        _("The clients go out from %(address)s again.") % {"address": before.snat}
                    )
                else:
                    self._remove()
                    self._ctx.log(_("The clients go out from the main address again."))
            except CatalogError as error:
                self._ctx.log(_("Could not put it back: %(error)s") % {"error": error.message})

    def _apply(self, address: str, interface: str) -> None:
        for path, content, mode in scripts.files(address, interface):
            self._host.write_file_atomic(path, content.encode(), mode)
        for line in self._host.run(scripts.ENABLE).splitlines():
            self._ctx.log(line)
        self._ctx.log(
            _("The %(unit)s timer puts the rule back after a reboot.")
            % {"unit": f"{scripts.UNIT}.timer"}
        )

    def _remove(self) -> None:
        self._host.run(scripts.DISABLE)

    def _probe(self, address: str) -> None:
        probe = ProbeReading.parse(self._host.run(scripts.probe(address)))
        if not probe.on_interface:
            raise SetupError(SetupErrorCode.EXIT_ADDRESS_MISSING, address)
        if not probe.egress:
            raise SetupError(SetupErrorCode.EXIT_ADDRESS_OFFLINE, address)
        self._ctx.log(_("%(address)s reaches the internet.") % {"address": address})

    def _install_tools(self) -> None:
        missing = self._host.run(scripts.MISSING_COMMANDS).split()
        if not missing:
            self._ctx.log(_("Everything is already installed."))
            return
        packages = scripts.install_list(missing)
        self._ctx.log(_("Installing: %(packages)s") % {"packages": " ".join(packages)})
        result = self._host.sh(
            host_scripts.install_packages(packages), timeout=host_scripts.APT_TIMEOUT
        )
        if not result.ok:
            log_tail(self._ctx, result)
            raise SetupError(SetupErrorCode.EXIT_TOOLS_FAILED, f"exit {result.exit_code}")

    def _read(self) -> ExitReading:
        return ExitReading.parse(self._host.run(scripts.STATUS))

    def _report(self, reading: ExitReading) -> None:
        if reading.interface:
            self._ctx.log(
                _("%(interface)s: %(addresses)s")
                % {"interface": reading.interface, "addresses": ", ".join(reading.addresses)}
            )
        if reading.snat:
            self._ctx.log(_("The VPN clients go out from %(address)s.") % {"address": reading.snat})
        else:
            self._ctx.log(_("The VPN clients go out from the main address."))


def record(server: Server, reading: ExitReading) -> ExitAddress:
    exit_address, _created = ExitAddress.objects.update_or_create(
        server=server,
        defaults={
            "interface": reading.interface,
            "addresses": list(reading.addresses),
            "applied": reading.snat if reading.timer_active else "",
            "subnets": list(reading.subnets),
            "checked_at": timezone.now(),
        },
    )
    return exit_address


def catch_up() -> list[Operation]:
    """Start bringing the current script to the servers with an exit address and an older one.

    A server the monitor last found silent waits for an hour it answers in, and so does one the
    operation could not reach (`missed`). A rule the server refuses is not tried again: the
    operation shows why, and the server card sets the address anew.
    """
    behind = ExitAddress.objects.filter(
        address__isnull=False, script_version__lt=scripts.VERSION
    ).select_related("server__latest_sample")
    started = []
    for chosen in behind.order_by("server_id"):
        server = chosen.server
        if server.online is False:
            continue
        ExitAddress.objects.filter(pk=chosen.pk).update(script_version=scripts.VERSION)
        started.append(launch(REFRESH_KIND, {"server_id": server.pk}, subject=server.name))
    return started


def missed(server: Server) -> None:
    """The operation did not reach the server: `catch_up` tries it again."""
    ExitAddress.objects.filter(server=server).update(script_version=0)


def shown(server: Server) -> bool:
    """The card is on a server with an Amnezia container or with an exit address set."""
    chosen = ExitAddress.objects.filter(server=server, address__isnull=False)
    return applies(server) or chosen.exists()


def start(
    kind: str, server: Server, user: User, *, address: str = "", ip: str | None = None
) -> Operation:
    """Start a check, a change or a reset; a change and a reset go to the audit journal."""
    if kind not in KINDS:
        raise ValueError(f"not an exit address operation: {kind!r}")
    params: dict[str, object] = {"server_id": server.pk}
    if kind == SET_KIND:
        params["address"] = scripts.validated_address(address)
    operation = launch(kind, params, user=user, subject=server.name)
    if kind != CHECK_KIND:
        data: dict[str, object] = {"operation": operation.pk}
        if kind == SET_KIND:
            data["address"] = params["address"]
        audit.log(kind, actor=user, target=server, data=data, ip=ip)
    return operation
