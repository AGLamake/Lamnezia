"""The containers of the entries, attached to the agent again after every start."""

import subprocess
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass

from amnezia_core.cascade import Entry
from apps.cascade.agent.docker import Container, Docker
from apps.cascade.agent.guard import Guard
from apps.cascade.agent.links import Links
from apps.cascade.agent.netns import HOST_PID, Namespace


@dataclass(frozen=True)
class Attachment:
    """Whether the clients of an entry go through the agent, since when, and why not."""

    since: int | None = None
    error: str = ""


class Attachments:
    """Brings the containers in line with the entries and tells the guard who has no cascade."""

    def __init__(
        self,
        docker: Docker,
        links: Links,
        guard: Guard,
        clock: Callable[[], float] = time.time,
        log: Callable[[str], None] = print,
    ) -> None:
        self._docker = docker
        self._links = links
        self._guard = guard
        self._clock = clock
        self._log = log
        self._entries: tuple[Entry, ...] | None = None
        self.states: Mapping[int, Attachment] = {}
        self.guarded = False

    def sync(self, entries: tuple[Entry, ...]) -> None:
        """Attach the entries that are not, release former ones, open the ports of the others.

        The guard comes last: a container that has just become an entry is held by its link
        before its port closes.
        """
        self.guarded = False
        namespaces = self._namespaces(self._docker.running())
        host = Namespace(HOST_PID).identity()
        self.states = {
            entry.number: self._attach(entry, namespaces.get(entry.container), host)
            for entry in entries
        }
        names = {entry.container for entry in entries}
        # Containers may share a namespace: one that shares it with an entry is that entry.
        taken = {host, Namespace().identity()}
        taken |= {identity for name, (_, identity) in namespaces.items() if name in names}
        others = [space for space, identity in namespaces.values() if identity not in taken]
        attached = [space for space, identity in namespaces.values() if identity in taken]
        if entries != self._entries:
            self._release(others)
            self._entries = entries
        self._guard.keep(self._guard.ports(others) - self._guard.ports(attached))
        self.guarded = True

    def _attach(self, entry: Entry, found: tuple[Namespace, int] | None, host: int) -> Attachment:
        if found is None:
            return Attachment(error="The container is not running.")
        space, identity = found
        if identity == host or space.pid is None:
            return Attachment(error="The container uses the network of the host.")
        try:
            if self._links.attached(entry, space.pid):
                known = self.states.get(entry.number, Attachment()).since
                return Attachment(int(self._clock()) if known is None else known)
            self._links.attach(entry, space.pid)
        except (OSError, subprocess.SubprocessError) as error:
            self._log(f"entry {entry.number}: {error}")
            return Attachment(error=str(error))
        self._log(f"entry {entry.number}: attached")
        return Attachment(int(self._clock()))

    def _release(self, others: Sequence[Namespace]) -> None:
        for space in others:
            if space.pid is not None and self._links.release(space.pid):
                self._log("a container without cascade is released")

    @staticmethod
    def _namespaces(running: Sequence[Container]) -> dict[str, tuple[Namespace, int]]:
        """The namespace of each container and its identity; one that has stopped is left out."""
        found = {}
        for container in running:
            space = Namespace(container.pid)
            try:
                found[container.name] = (space, space.identity())
            except OSError:
                continue
        return found
