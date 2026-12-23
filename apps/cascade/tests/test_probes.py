"""What counts as an answer of the internet, on sockets of this computer."""

import socket
import threading
from collections.abc import Callable, Iterator

import pytest

from apps.cascade.agent import probes
from apps.cascade.agent.probes import answers, answers_udp, connects

MARK = 0x700


@pytest.fixture(autouse=True)
def _local(monkeypatch: pytest.MonkeyPatch) -> None:
    """Instead of the resolver, and without the mark, which needs root."""

    def unmarked(kind: socket.SocketKind, mark: int, timeout: float) -> socket.socket:
        assert mark == MARK
        made = socket.socket(socket.AF_INET, kind)
        made.settimeout(timeout)
        return made

    monkeypatch.setattr(probes, "_socket", unmarked)
    monkeypatch.setattr(probes, "RESOLVER", "127.0.0.1")
    monkeypatch.setattr(probes, "TIMEOUT", 0.5)
    monkeypatch.setattr(probes, "UDP_TIMEOUT", 0.2)


@pytest.fixture
def listener(monkeypatch: pytest.MonkeyPatch) -> Iterator[socket.socket]:
    """Takes connections and says nothing, as the tunnel to a dead proxy does."""
    with socket.create_server(("127.0.0.1", 0)) as server:
        monkeypatch.setattr(probes, "HTTPS", server.getsockname()[1])
        yield server


@pytest.fixture
def resolver(monkeypatch: pytest.MonkeyPatch) -> Iterator[socket.socket]:
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as server:
        server.bind(("127.0.0.1", 0))
        server.settimeout(5)
        monkeypatch.setattr(probes, "DNS", server.getsockname()[1])
        yield server


def test_a_silent_connection_is_no_answer(listener: socket.socket) -> None:
    assert connects(MARK)
    assert not answers(MARK)


def test_nobody_listens(listener: socket.socket) -> None:
    listener.close()

    assert not connects(MARK)
    assert not answers(MARK)


def _serve(server: socket.socket, reply: Callable[[int, bytes], bytes]) -> threading.Thread:
    """Answer each question with `reply` of its number in order and its text."""

    def work() -> None:
        for number in range(probes.UDP_TRIES):
            question, client = server.recvfrom(512)
            if answer := reply(number, question):
                server.sendto(answer, client)
                if answer[:2] == question[:2]:
                    return

    thread = threading.Thread(target=work, daemon=True)
    thread.start()
    return thread


def test_a_lost_datagram_is_asked_again(resolver: socket.socket) -> None:
    thread = _serve(resolver, lambda number, question: question if number else b"")

    assert answers_udp(MARK)
    thread.join(5)


@pytest.mark.parametrize("reply", [b"", b"xx"])
def test_silence_and_a_foreign_answer_are_no_answer(resolver: socket.socket, reply: bytes) -> None:
    thread = _serve(resolver, lambda _number, _question: reply)

    assert not answers_udp(MARK)
    thread.join(5)
