"""Exits of the cascade: an AmneziaWG server or a SOCKS5 proxy the clients' traffic goes through."""

import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from enum import StrEnum
from ipaddress import IPv4Interface
from typing import Any

from amnezia_core.errors import CascadeFormatError
from amnezia_core.json_fields import Fields

# MTU of a client config of the Amnezia app (protocolConstants.h, `defaultMtu`).
DEFAULT_MTU = 1376

# The number of an exit takes the next 20 bits of the mark; the last value means "direct".
MAX_EXIT = 0xFFFFE

# Mbit/s.
MAX_SPEED = 100_000

_MAX_PORT = 65535
_MIN_MTU, MAX_MTU = 576, 1500
# Bytes of a login and of a password in SOCKS5 (RFC 1929).
_MAX_LOGIN = 255
_KEY = re.compile(r"[A-Za-z0-9+/]{43}=")
_HOST = re.compile(r"(?!-)[A-Za-z0-9.-]{1,253}(?<!-)")
_PARAMETER = re.compile(r"[A-Za-z][A-Za-z0-9]*")


def check(condition: object, message: str) -> None:
    """Refuse a value of the cascade config unless the condition holds."""
    if not condition:
        raise CascadeFormatError(message)


@dataclass(frozen=True)
class Endpoint:
    """Where an exit is reached: an IPv4 address or a domain name, and a port."""

    host: str
    port: int

    def __post_init__(self) -> None:
        check(_HOST.fullmatch(self.host), "An exit has a bad host.")
        check(1 <= self.port <= _MAX_PORT, f"Port {self.port} is out of range.")

    def __str__(self) -> str:
        return f"{self.host}:{self.port}"


@dataclass(frozen=True)
class AwgExit:
    """An AmneziaWG server the agent connects to as its client. A config of someone else's
    server may have no preshared key and no obfuscation parameters."""

    endpoint: Endpoint
    private_key: str = field(repr=False)
    address: IPv4Interface
    server_public_key: str
    preshared_key: str = field(default="", repr=False)
    awg_params: Mapping[str, str] = field(default_factory=dict)
    mtu: int = DEFAULT_MTU

    KIND = "awg"
    LINK = "ce"

    def __post_init__(self) -> None:
        keys = [self.private_key, self.server_public_key]
        keys += [self.preshared_key] if self.preshared_key else []
        check(all(_KEY.fullmatch(key) for key in keys), "An exit has a bad key.")
        # They become lines of the interface config: a line break would add a line of its own.
        check(
            all(
                _PARAMETER.fullmatch(name) and value.isprintable()
                for name, value in self.awg_params.items()
            ),
            "An exit has a bad obfuscation parameter.",
        )
        check(_MIN_MTU <= self.mtu <= MAX_MTU, f"MTU {self.mtu} is out of range.")

    def to_dict(self) -> dict[str, Any]:
        return {
            "private_key": self.private_key,
            "address": str(self.address),
            "server_public_key": self.server_public_key,
            "preshared_key": self.preshared_key,
            "awg_params": dict(self.awg_params),
            "mtu": self.mtu,
        }

    @classmethod
    def read(cls, endpoint: Endpoint, data: Fields) -> "AwgExit":
        return cls(
            endpoint=endpoint,
            private_key=data.string("private_key"),
            address=data.interface("address"),
            server_public_key=data.string("server_public_key"),
            preshared_key=data.string("preshared_key"),
            awg_params=data.strings("awg_params"),
            mtu=data.integer("mtu"),
        )


@dataclass(frozen=True)
class SocksExit:
    """A SOCKS5 proxy, open or with a login. Whether it carries UDP the agent finds out itself."""

    endpoint: Endpoint
    username: str = field(default="", repr=False)
    password: str = field(default="", repr=False)

    KIND = "socks5"
    LINK = "cs"

    def __post_init__(self) -> None:
        check(
            self.username.isprintable() and self.password.isprintable(),
            "The proxy login has a control character.",
        )
        check(
            max(len(self.username.encode()), len(self.password.encode())) <= _MAX_LOGIN,
            "The proxy login is too long.",
        )
        check(
            bool(self.username) == bool(self.password),
            "The proxy login needs both a name and a password.",
        )

    def to_dict(self) -> dict[str, Any]:
        return {"username": self.username, "password": self.password}

    @classmethod
    def read(cls, endpoint: Endpoint, data: Fields) -> "SocksExit":
        return cls(endpoint, data.string("username"), data.string("password"))


class ExitKind(StrEnum):
    AWG = AwgExit.KIND
    SOCKS5 = SocksExit.KIND


@dataclass(frozen=True)
class Exit:
    """A way out for the clients. Open connections keep the number of their exit, so a number is
    never given to another exit; the panel uses the primary key.

    The panel turns off an exit over its traffic limit: its rules then act as if it had failed.
    """

    number: int
    way: AwgExit | SocksExit
    enabled: bool = True
    # Mbit/s each way; 0 is no limit.
    speed_limit: int = 0

    def __post_init__(self) -> None:
        check(1 <= self.number <= MAX_EXIT, f"Exit number {self.number} is out of range.")
        check(
            0 <= self.speed_limit <= MAX_SPEED, f"Speed limit {self.speed_limit} is out of range."
        )

    @property
    def link(self) -> str:
        """The agent's interface that leads to the exit."""
        return f"{self.way.LINK}{self.number}"

    def to_dict(self) -> dict[str, Any]:
        return {
            "number": self.number,
            "kind": self.way.KIND,
            "enabled": self.enabled,
            "speed_limit": self.speed_limit,
            "host": self.way.endpoint.host,
            "port": self.way.endpoint.port,
            **self.way.to_dict(),
        }

    @classmethod
    def read(cls, data: Fields) -> "Exit":
        kind = data.choice(ExitKind, "kind")
        endpoint = Endpoint(data.string("host"), data.integer("port"))
        way = (AwgExit if kind is ExitKind.AWG else SocksExit).read(endpoint, data)
        limit = data.integer("speed_limit") if data.has("speed_limit") else 0
        return cls(data.integer("number"), way, data.boolean("enabled"), limit)
