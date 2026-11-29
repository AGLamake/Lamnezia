"""A fake probe point in Russia: answers the script of russia_probe.py as its network allows."""

import shlex
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field

from apps.servers.models import Server
from apps.servers.services.russia_probe import CONTROL
from apps.ssh.errors import ErrorCode, SshConnectionError
from apps.ssh.services import CommandResult, CommandRunner, RemoteHost, RemoteProcess, Stdin
from apps.ssh.tests.fakes import TIMEOUTS, FakeProcess, result


@dataclass
class FakePoint(CommandRunner):
    """`blocked`: hosts nothing reaches; `closed`: ports per host that refuse a connection.

    `abroad` False is a point whose own network reaches nothing abroad; `down` a point the panel
    cannot log in to.
    """

    blocked: set[str] = field(default_factory=set)
    closed: dict[str, set[int]] = field(default_factory=dict)
    abroad: bool = True
    down: bool = False
    scripts_run: list[str] = field(default_factory=list)

    def run(
        self, command: str, *, stdin: Stdin = b"", timeout: float | None = None
    ) -> CommandResult:
        if command == "id -u":
            return result(stdout=b"0\n")
        argv = shlex.split(command)
        assert argv[:2] == ["sh", "-c"], command
        self.scripts_run.append(argv[2])
        checks = [line for line in argv[2].splitlines() if line.startswith("check ")]
        lines = [self._answer(*shlex.split(line)[1:-1]) for line in checks]
        return result(stdout="".join(lines).encode())

    def start(self, command: str) -> RemoteProcess:
        return FakeProcess(["lamnezia-locked"])

    def _answer(self, key: str, host: str, *ports: str) -> str:
        reached = self.abroad if key == CONTROL else host not in self.blocked
        closed = self.closed.get(host, set())
        lines = [f"{key} ping {'ok' if reached else 'fail'}"]
        lines += [
            f"{key} tcp {port} {'ok' if reached and int(port) not in closed else 'fail'}"
            for port in ports
        ]
        return "".join(f"{line}\n" for line in lines)


class FakePoints:
    """The `connect` of a round: each point by its server name."""

    def __init__(self) -> None:
        self.points: dict[str, FakePoint] = {}

    def add(self, server: Server, **network: object) -> FakePoint:
        point = FakePoint(**network)  # type: ignore[arg-type]
        self.points[server.name] = point
        return point

    @contextmanager
    def connect(self, server: Server) -> Iterator[RemoteHost]:
        point = self.points[server.name]
        if point.down:
            raise SshConnectionError(ErrorCode.HOST_UNREACHABLE)
        yield RemoteHost(point, TIMEOUTS)
