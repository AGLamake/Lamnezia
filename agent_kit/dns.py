"""DNS lookups through the resolver an agent runs: a query for A records and its answer."""

import os
import socket
import struct

DNS_PORT = 53
# The agent asks the same resolver for its own domains, on the loopback of the container.
RESOLVER_ADDRESS = ("127.0.0.1", DNS_PORT)
LOOKUP_TIMEOUT = 3.0

# DNS message layout (RFC 1035 4.1): the header, a question's type and class, a record's head.
_HEADER_SIZE = 12
_QUESTION_TAIL = 4
_RECORD_HEAD = 10
_IPV4_SIZE = 4
_UDP_ANSWER_SIZE = 65535
_RECURSION_DESIRED = 0x0100
_TRUNCATED = 0x0200
_RCODE = 0x000F
_NXDOMAIN = 3
_POINTER = 0xC0
_TYPE_A = 1
_CLASS_IN = 1


class ResolverError(Exception):
    """The agent's resolver did not answer a lookup or failed it; never names the domain."""


def dns_query(name: str, ident: int) -> bytes:
    """A DNS query for the A records of a name, asking for recursion."""
    labels = b"".join(
        bytes([len(label)]) + label for label in name.rstrip(".").encode("idna").split(b".")
    )
    header = struct.pack("!6H", ident, _RECURSION_DESIRED, 1, 0, 0, 0)
    return header + labels + b"\0" + struct.pack("!2H", _TYPE_A, _CLASS_IN)


def dns_addresses(packet: bytes, ident: int) -> tuple[str, ...]:
    """The A records of an answer to the query `ident`; none for a name that does not exist.

    ResolverError for an answer to another query, a failure code or a broken packet.
    """
    try:
        answer_id, flags, questions, answers = struct.unpack_from("!4H", packet)
        if answer_id != ident:
            raise ResolverError("the resolver answered another query")
        code = flags & _RCODE
        if code == _NXDOMAIN:
            return ()
        if code:
            raise ResolverError(f"the resolver failed the lookup with code {code}")
        offset = _HEADER_SIZE
        for _ in range(questions):
            offset = _skip_name(packet, offset) + _QUESTION_TAIL
        found = set()
        for _ in range(answers):
            offset = _skip_name(packet, offset)
            kind, klass, _ttl, length = struct.unpack_from("!2HIH", packet, offset)
            offset += _RECORD_HEAD
            if kind == _TYPE_A and klass == _CLASS_IN and length == _IPV4_SIZE:
                found.add(socket.inet_ntoa(packet[offset : offset + length]))
            offset += length
    except (struct.error, IndexError, OSError) as error:
        raise ResolverError("the resolver sent a broken answer") from error
    return tuple(sorted(found))


def _skip_name(packet: bytes, offset: int) -> int:
    """The offset after a name: its labels up to the root or a compression pointer."""
    while True:
        length = packet[offset]
        if length & _POINTER == _POINTER:
            return offset + 2
        if length == 0:
            return offset + 1
        offset += length + 1


def resolve(
    name: str, server: tuple[str, int] = RESOLVER_ADDRESS, timeout: float = LOOKUP_TIMEOUT
) -> tuple[str, ...]:
    """The IPv4 addresses of a name, by the agent's resolver, the one its clients ask: never
    the DNS of Docker, whose answers may differ for a site with geo DNS. An answer cut short
    over UDP is asked again over TCP. ResolverError when the resolver does not answer."""
    ident = int.from_bytes(os.urandom(2), "big")
    query = dns_query(name, ident)
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as udp:
            udp.settimeout(timeout)
            udp.connect(server)
            udp.send(query)
            packet = udp.recv(_UDP_ANSWER_SIZE)
        if len(packet) >= _HEADER_SIZE and struct.unpack_from("!H", packet, 2)[0] & _TRUNCATED:
            packet = _ask_over_tcp(query, server, timeout)
    except OSError as error:
        raise ResolverError(f"the resolver does not answer: {error}") from error
    return dns_addresses(packet, ident)


def _ask_over_tcp(query: bytes, server: tuple[str, int], timeout: float) -> bytes:
    with socket.create_connection(server, timeout) as tcp:
        tcp.sendall(struct.pack("!H", len(query)) + query)
        (length,) = struct.unpack("!H", _receive(tcp, 2))
        return _receive(tcp, length)


def _receive(connection: socket.socket, size: int) -> bytes:
    data = b""
    while len(data) < size:
        chunk = connection.recv(size - len(data))
        if not chunk:
            raise ConnectionError("the resolver closed the connection")
        data += chunk
    return data
