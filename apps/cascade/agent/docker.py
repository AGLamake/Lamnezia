"""Docker as the agent sees it: the running containers and the moments they change.

The socket gives full control of the host. The agent only reads: no request here changes anything.
"""

import http.client
import json
import socket
import time
import urllib.parse
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from typing import Any

SOCKET = "/var/run/docker.sock"
TIMEOUT = 10
# Seconds before the events are asked for again after Docker closed the stream.
RETRY = 1

# A container has a new network namespace after a start and new interfaces after a connect.
_EVENTS = {
    "type": ["container", "network"],
    "event": ["start", "die", "connect", "disconnect"],
}
# `socket.AF_UNIX`, which Python on Windows does not name.
_AF_UNIX = 1


class DockerError(Exception):
    """Docker does not answer, or answers with an error."""


@dataclass(frozen=True)
class Container:
    """A running container and the host PID of its main process."""

    name: str
    pid: int


def _unix_socket() -> socket.socket:
    connection = socket.socket(_AF_UNIX, socket.SOCK_STREAM)
    try:
        connection.settimeout(TIMEOUT)
        connection.connect(SOCKET)
    except OSError:
        connection.close()
        raise
    return connection


class Docker:
    """The Docker API; `connect` opens a connection to it."""

    def __init__(self, connect: Callable[[], socket.socket] = _unix_socket) -> None:
        self._connect = connect

    def running(self) -> tuple[Container, ...]:
        """The running containers; DockerError when the list cannot be read."""
        inspected = (
            self._get(f"/containers/{item['Id']}/json") for item in self._get("/containers/json")
        )
        return tuple(
            Container(data["Name"].removeprefix("/"), data["State"]["Pid"])
            for data in inspected
            if data is not None and data["State"]["Pid"]
        )

    def watch(self, changed: Callable[[], None]) -> None:
        """Call `changed` for every event, forever. After a break too: events may be lost."""
        while True:
            try:
                for _event in self.events():
                    changed()
            except (OSError, http.client.HTTPException):
                pass
            time.sleep(RETRY)
            changed()

    def events(self) -> Iterator[bytes]:
        """The events as they come, one JSON line each, until Docker closes the stream."""
        filters = urllib.parse.quote(json.dumps(_EVENTS))
        connection = self._request(f"/events?filters={filters}")
        try:
            assert connection.sock is not None
            connection.sock.settimeout(None)
            response = connection.getresponse()
            while line := response.readline():
                yield line
        finally:
            connection.close()

    def _get(self, path: str) -> Any:
        """The answer; None for a container that is gone by now."""
        try:
            connection = self._request(path)
            try:
                response = connection.getresponse()
                body = response.read()
            finally:
                connection.close()
        except (OSError, http.client.HTTPException) as error:
            raise DockerError(f"Docker does not answer: {error}") from error
        if response.status == http.HTTPStatus.NOT_FOUND:
            return None
        if response.status != http.HTTPStatus.OK:
            raise DockerError(f"Docker answered {response.status}.")
        return json.loads(body)

    def _request(self, path: str) -> http.client.HTTPConnection:
        connection = http.client.HTTPConnection("docker")
        connection.sock = self._connect()
        connection.request("GET", path)
        return connection
