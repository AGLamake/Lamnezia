"""The server side of the cascade: what the host must have, and the leak guard on it."""

import re
import shlex
from collections.abc import Iterable

from django.utils.translation import gettext as _

from apps.cascade.errors import CascadeError, CascadeErrorCode
from apps.cascade.services import guard_scripts
from apps.operations.services.context import OperationContext
from apps.protocols.services.host_scripts import AMNEZIA_NETWORK, APT_TIMEOUT, install_packages
from apps.protocols.services.host_setup import log_tail
from apps.protocols.services.offload_scripts import HAS_SYSTEMD
from apps.ssh.services import RemoteHost

MIN_KERNEL = (5, 10)
_RELEASE = re.compile(r"(\d+)\.(\d+)")
_HAS_NFT = "command -v nft >/dev/null 2>&1"
_HAS_TUN = "[ -c /dev/net/tun ] || { modprobe tun 2>/dev/null; [ -c /dev/net/tun ]; }"


class CascadeHost:
    """Checks and changes of the host for the cascade; changes run under the server lock."""

    def __init__(self, host: RemoteHost, ctx: OperationContext) -> None:
        self._host = host
        self._ctx = ctx

    def check(self) -> None:
        """Refuse a server that cannot run the cascade before anything is changed on it."""
        with self._ctx.step(_("Check what the cascade needs")):
            if not self._host.sh(HAS_SYSTEMD).ok:
                raise CascadeError(CascadeErrorCode.NO_SYSTEMD, "no /run/systemd/system")
            release = self._host.run("uname -r").strip()
            version = _RELEASE.match(release)
            if version is None or (int(version[1]), int(version[2])) < MIN_KERNEL:
                raise CascadeError(CascadeErrorCode.OLD_KERNEL, release)
            if not self._host.sh(_HAS_TUN).ok:
                raise CascadeError(CascadeErrorCode.NO_TUN)
            self._ctx.log(f"Linux {release}")

    def foreign_containers(self, entries: Iterable[str]) -> list[str]:
        """Running containers in the networks the guard closes that the agent does not serve."""
        names = self._host.docker(
            "ps",
            "--filter", "network=bridge",
            "--filter", f"network={AMNEZIA_NETWORK}",
            "--format", "{{.Names}}",
        ).split()  # fmt: skip
        return sorted(set(names) - set(entries))

    def install_nft(self) -> None:
        with self._ctx.step(_("Install nftables")):
            if self._host.sh(_HAS_NFT).ok:
                self._ctx.log(_("Everything is already installed."))
                return
            result = self._host.sh(install_packages(["nftables"]), timeout=APT_TIMEOUT)
            if not result.ok or not self._host.sh(_HAS_NFT).ok:
                log_tail(self._ctx, result)
                raise CascadeError(CascadeErrorCode.NO_NFT, f"exit {result.exit_code}")

    def enable_guard(self) -> None:
        """Put the guard of this release on the host; the agent loads its rules."""
        with self._ctx.step(_("Set the leak guard")):
            for path, content, mode in guard_scripts.FILES:
                self._host.write_file_atomic(path, content.encode(), mode)
            self._host.run(guard_scripts.ENABLE)

    def disable_guard(self) -> None:
        with self._ctx.step(_("Remove the leak guard")):
            self._host.run(guard_scripts.DISABLE)

    def restart(self, containers: Iterable[str]) -> None:
        """Restart containers the agent did not release: they come back with clean routing."""
        with self._ctx.step(_("Restart the containers the agent did not detach")):
            for name in containers:
                result = self._host.sh(shlex.join(["docker", "restart", name]))
                if result.ok:
                    self._ctx.log(name)
                else:
                    log_tail(self._ctx, result)
