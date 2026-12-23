"""Commands in a network namespace: the agent's own, the host's or that of a container."""

import json
import os
import subprocess
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from agent_kit import commands

# The container runs with the PIDs of the host, where this is the init process.
HOST_PID = 1


@dataclass(frozen=True)
class Veth:
    """An end of a veth pair: `peer` is the index of the other end in its own namespace."""

    index: int
    name: str
    peer: int
    bridge: str = ""


@dataclass(frozen=True)
class Namespace:
    """The network namespace of a process; without a `pid`, the agent's own.

    Only the network changes: the programs and the files are those of the agent's image.
    """

    pid: int | None = None

    def run(self, *command: str) -> str:
        """The output of the command; CalledProcessError if it fails."""
        return commands.run(*self._enter, *command)

    def ok(self, *command: str) -> bool:
        return commands.ok(*self._enter, *command)

    def read(self, *command: str) -> Any:
        """What an `ip -j` command prints; an empty list when there is nothing to show."""
        try:
            return json.loads(self.run(*command) or "[]")
        except subprocess.CalledProcessError:
            return []

    def load(self, rules: str) -> None:
        """Load nftables rules in one transaction; a failed one leaves the old rules."""
        command = [*self._enter, "nft", "-f", "-"]
        subprocess.run(command, input=rules, text=True, capture_output=True, check=True)

    def identity(self) -> int:
        """The same number for the processes of one namespace; OSError if the process is gone."""
        return os.stat(f"/proc/{self.pid or 'self'}/ns/net").st_ino

    def veths(self) -> tuple[Veth, ...]:
        links = json.loads(self.run("ip", "-j", "link", "show", "type", "veth") or "[]")
        return tuple(
            Veth(link["ifindex"], link["ifname"], link["link_index"], link.get("master", ""))
            for link in links
            if "link_index" in link
        )

    @property
    def _enter(self) -> Sequence[str]:
        return () if self.pid is None else ("nsenter", "-t", str(self.pid), "-n")
