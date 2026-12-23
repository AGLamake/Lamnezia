"""Whether the internet answers through an exit: packets with its mark to a public resolver."""

import socket
import ssl

# A public resolver, reached by number.
RESOLVER = "1.1.1.1"
HTTPS, DNS = 443, 53
TIMEOUT = 4
# A datagram may be lost, so the question is asked again before the answer is "no".
UDP_TRIES, UDP_TIMEOUT = 3, 1.5
# `socket.SO_MARK`, which Python names on Linux only.
_SO_MARK = 36
# A DNS question for the name servers of the root: its number, flags, one question, ".", NS, IN.
_NUMBER = b"\x4c\x7a"
_QUESTION = _NUMBER + bytes.fromhex("0100 0001 0000 0000 0000 00 0002 0001")


def connects(mark: int) -> bool:
    """Whether the resolver takes a TCP connection with this packet mark.

    An answer through an AmneziaWG tunnel also proves its handshake is fresh.
    """
    try:
        _connection(mark).close()
    except OSError:
        return False
    return True


def answers(mark: int) -> bool:
    """Whether the resolver itself says something over TCP. The tunnel to a proxy takes every
    connection at once, before it has asked the proxy, so a connection proves nothing there."""
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    # Only the answer matters: nothing is sent, and the image has no certificates to compare.
    context.check_hostname = False
    context.verify_mode = ssl.CERT_NONE
    try:
        with _connection(mark) as connection, context.wrap_socket(connection):
            return True
    except OSError:
        return False


def answers_udp(mark: int) -> bool:
    """Whether the resolver answers a question over UDP."""
    with _socket(socket.SOCK_DGRAM, mark, UDP_TIMEOUT) as question:
        for _ in range(UDP_TRIES):
            try:
                question.connect((RESOLVER, DNS))
                question.send(_QUESTION)
                if question.recv(512).startswith(_NUMBER):
                    return True
            except OSError:
                continue
    return False


def _connection(mark: int) -> socket.socket:
    connection = _socket(socket.SOCK_STREAM, mark, TIMEOUT)
    try:
        connection.connect((RESOLVER, HTTPS))
    except OSError:
        connection.close()
        raise
    return connection


def _socket(kind: socket.SocketKind, mark: int, timeout: float) -> socket.socket:
    made = socket.socket(socket.AF_INET, kind)
    made.settimeout(timeout)
    made.setsockopt(socket.SOL_SOCKET, _SO_MARK, mark)
    return made
