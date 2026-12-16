"""A fake server that goes down on a reboot command and comes back with another boot id."""

from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field

from apps.protocols.tests.fakes import FakeDebianServer
from apps.servers.models import Server
from apps.ssh.errors import ErrorCode, SshConnectionError
from apps.ssh.services import CommandResult, RemoteHost, Stdin
from apps.ssh.tests.fakes import result


@dataclass
class FakeRebootServer(FakeDebianServer):
    """`down` connections fail after the reboot command; `lost` containers do not come back."""

    boot_id: str = "boot-1"
    containers: list[str] = field(default_factory=lambda: ["amnezia-awg2", "lamnezia-relay"])
    lost: list[str] = field(default_factory=list)
    down: int = 2
    reboots: int = 0
    refused: int = 0

    def run(
        self, command: str, *, stdin: Stdin = b"", timeout: float | None = None
    ) -> CommandResult:
        if "boot_id" in command:
            return result(stdout=f"{self.boot_id}\n".encode())
        if "docker ps" in command:
            names = [n for n in self.containers if not (self.reboots and n in self.lost)]
            return result(stdout="".join(f"{name}\n" for name in names).encode())
        if "systemctl reboot" in command:
            self.reboots += 1
            self.refused = self.down
            return result()
        return super().run(command, stdin=stdin, timeout=timeout)

    @contextmanager
    def connect(self, server: Server) -> Iterator[RemoteHost]:
        if self.reboots and self.refused:
            self.refused -= 1
            raise SshConnectionError(ErrorCode.CONNECTION_TIMEOUT)
        if self.reboots:
            self.boot_id = f"boot-{self.reboots + 1}"
        yield self.host()
