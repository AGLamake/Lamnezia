"""The Docker API client against a server on a local port."""

import json
import socket
import threading
import urllib.parse
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

import pytest

from apps.cascade.agent import docker as module
from apps.cascade.agent.docker import Container, Docker, DockerError

EVENT = b'{"Action":"start"}\n'


class FakeApi(ThreadingHTTPServer):
    """Answers by path; the events are sent and then the stream is closed."""

    daemon_threads = True

    def __init__(self) -> None:
        super().__init__(("127.0.0.1", 0), _Handler)
        self.answers: dict[str, tuple[int, Any]] = {}
        self.asked: list[tuple[str, str]] = []

    def connect(self) -> socket.socket:
        return socket.create_connection(("127.0.0.1", self.server_port), 5)


class _Handler(BaseHTTPRequestHandler):
    server: FakeApi

    def do_GET(self) -> None:
        self.server.asked.append((self.command, self.path))
        path = self.path.partition("?")[0]
        status, answer = self.server.answers.get(path, (404, {}))
        body = answer if isinstance(answer, bytes) else json.dumps(answer).encode()
        self.send_response(status)
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format: str, *args: Any) -> None:
        """Nothing in the output of the tests."""


@pytest.fixture
def api() -> Iterator[FakeApi]:
    server = FakeApi()
    threading.Thread(target=server.serve_forever, args=(0.01,), daemon=True).start()
    yield server
    server.shutdown()
    server.server_close()


def test_the_running_containers(api: FakeApi) -> None:
    api.answers = {
        "/containers/json": (200, [{"Id": "a"}, {"Id": "gone"}, {"Id": "stopped"}]),
        "/containers/a/json": (200, {"Name": "/amnezia-awg2", "State": {"Pid": 50}}),
        "/containers/stopped/json": (200, {"Name": "/old", "State": {"Pid": 0}}),
    }

    assert Docker(api.connect).running() == (Container("amnezia-awg2", 50),)
    assert {method for method, _path in api.asked} == {"GET"}


def test_an_error_of_docker_is_not_an_empty_list(api: FakeApi) -> None:
    api.answers = {"/containers/json": (500, {})}

    with pytest.raises(DockerError, match="500"):
        Docker(api.connect).running()


def test_docker_that_does_not_answer() -> None:
    def refuse() -> socket.socket:
        raise ConnectionRefusedError

    with pytest.raises(DockerError):
        Docker(refuse).running()


def test_the_events_of_containers_and_networks(api: FakeApi) -> None:
    api.answers = {"/events": (200, EVENT * 2)}

    assert list(Docker(api.connect).events()) == [EVENT] * 2
    query = urllib.parse.parse_qs(urllib.parse.urlsplit(api.asked[0][1]).query)
    assert json.loads(query["filters"][0]) == {
        "type": ["container", "network"],
        "event": ["start", "die", "connect", "disconnect"],
    }


def test_a_broken_stream_is_a_change_and_is_opened_again(
    api: FakeApi, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(module, "RETRY", 0)
    api.answers = {"/events": (200, EVENT)}
    changes = 0

    def changed() -> None:
        nonlocal changes
        changes += 1
        if changes == 4:
            raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        Docker(api.connect).watch(changed)

    assert len(api.asked) == 2  # each stream: one event and one break
