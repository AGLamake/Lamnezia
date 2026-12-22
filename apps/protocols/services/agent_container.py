"""The container of an agent the panel puts on a server: start, the agent file, removal.

The agent and its files live in a volume of the container, so a container started again keeps
them; the agent is one file (`agent_bundle`), which the image runs as soon as it is there.
"""

import shlex
from collections.abc import Sequence

from django.utils.translation import gettext as _

from apps.operations.services.context import OperationContext
from apps.protocols.services.container import ProtocolContainer, log_arguments
from apps.ssh.errors import RemoteFileNotFoundError
from apps.ssh.services import RemoteHost

AGENT_FILE = "agent.py"


class AgentContainer(ProtocolContainer):
    """Image, container and volume of one agent; its files are in `folder` of the container."""

    def __init__(self, host: RemoteHost, ctx: OperationContext, name: str, folder: str) -> None:
        super().__init__(host, ctx, name)
        self.folder = folder
        self.volume = f"{name}-data"

    @property
    def exists(self) -> bool:
        return bool(self.state())

    @property
    def running(self) -> bool:
        return self.state() == "running"

    def start_again(self) -> None:
        """Start the stopped container as it is, e.g. after Docker was reinstalled."""
        self._host.docker("start", self.name)

    def replace(self, options: Sequence[str]) -> None:
        """Start the container from its image with these `docker run` options; the old one goes
        first, the volume stays."""
        self.remove()
        self.run_container(self.run_arguments(options))

    def run_arguments(self, options: Sequence[str]) -> list[str]:
        return [
            "docker", "run", "-d", "--name", self.name, "--restart", "always",
            *options, "-v", f"{self.volume}:{self.folder}", *log_arguments(logs=True),
            self.name,
        ]  # fmt: skip

    def put_agent(self, agent: bytes) -> None:
        """Write the agent if it changed; a running one is restarted to load the new code."""
        path = f"{self.folder}/{AGENT_FILE}"
        try:
            current: bytes | None = self.shell.read_file(path)
        except RemoteFileNotFoundError:
            current = None
        if current == agent:
            self._ctx.log(_("The agent is up to date."))
            return
        self.shell.write_file_atomic(path, agent, mode=0o600)
        if current is not None:
            self.restart()
        self._ctx.log(_("The agent is updated."))

    def remove_all(self) -> None:
        """Drop the container, its image and the volume with the agent and its state."""
        self.remove()
        self._host.sh(shlex.join(["docker", "rmi", "-f", self.name]))
        self._host.sh(shlex.join(["docker", "volume", "rm", "-f", self.volume]))
