"""Import of a client config of someone else's AmneziaWG or WireGuard server as a cascade exit.

Takes the text of a `.conf` file or a `vpn://` link of the Amnezia app. Only the values the agent
needs are read: AllowedIPs and DNS are ignored, and commands such as PostUp are never run.
"""

import json
from collections.abc import Callable
from enum import StrEnum
from ipaddress import IPv4Interface, ip_interface
from typing import Any

from amnezia_core.awg import AWG_INTERFACE_PARAMS
from amnezia_core.awg_params import check_awg_params
from amnezia_core.cascade_exits import DEFAULT_MTU, AwgExit, Endpoint
from amnezia_core.containers import WG_CONTAINERS
from amnezia_core.errors import (
    AmneziaFormatError,
    CascadeFormatError,
    InvalidKeyError,
    VpnLinkError,
)
from amnezia_core.keys import decode_key
from amnezia_core.vpn_link import VPN_SCHEME, decode_vpn_link
from amnezia_core.wg_config import Section, WgConfig


class ImportProblem(StrEnum):
    BAD_LINK = "bad_link"  # the vpn:// link does not decode
    NO_WIREGUARD = "no_wireguard"  # the link has no AmneziaWG or WireGuard
    NO_CLIENT = "no_client"  # the link opens the server itself, without a client config
    NOT_A_CONFIG = "not_a_config"  # no [Interface] and exactly one [Peer]
    BAD_KEY = "bad_key"
    BAD_ADDRESS = "bad_address"
    BAD_ENDPOINT = "bad_endpoint"
    BAD_VALUE = "bad_value"  # MTU or an obfuscation parameter


class AwgImportError(AmneziaFormatError):
    """A client config cannot be an exit. `field` names the wrong line, never its value: the
    config has private keys."""

    def __init__(self, problem: ImportProblem, field: str = "") -> None:
        self.problem = problem
        self.field = field
        super().__init__(f"{problem}: {field}" if field else str(problem))


def read_awg_exit(text: str) -> AwgExit:
    """The exit of a `.conf` file or a `vpn://` link; AwgImportError says what is wrong."""
    text = text.strip().removeprefix("\ufeff")
    mtu = ""
    if text.startswith(VPN_SCHEME):
        text, mtu = _client_config(text)
    interface, peer = _sections(text)
    params = {name: value for name in AWG_INTERFACE_PARAMS if (value := interface.get(name))}
    problems = check_awg_params(params)
    if problems:
        raise AwgImportError(ImportProblem.BAD_VALUE, problems[0].param)
    try:
        return AwgExit(
            endpoint=_endpoint(peer.get("Endpoint") or ""),
            private_key=_key(interface, "PrivateKey"),
            address=_address(interface),
            server_public_key=_key(peer, "PublicKey"),
            preshared_key=_key(peer, "PresharedKey") if peer.get("PresharedKey") else "",
            awg_params=params,
            mtu=_number(interface.get("MTU") or mtu or str(DEFAULT_MTU), "MTU"),
        )
    except CascadeFormatError as error:  # everything else is checked above
        raise AwgImportError(ImportProblem.BAD_VALUE, "MTU") from error


def _client_config(link: str) -> tuple[str, str]:
    """The native config and the MTU the link keeps next to it."""
    try:
        server = decode_vpn_link("".join(link.split()))
    except VpnLinkError as error:
        raise AwgImportError(ImportProblem.BAD_LINK) from error
    protocol = _protocol(server)
    try:
        client = json.loads(protocol.get("last_config") or "{}")
    except (TypeError, json.JSONDecodeError) as error:
        raise AwgImportError(ImportProblem.BAD_LINK) from error
    config = client.get("config") if isinstance(client, dict) else None
    if not isinstance(config, str) or not config:
        raise AwgImportError(ImportProblem.NO_CLIENT)
    return config, str(client.get("mtu") or "")


def _protocol(server: dict[str, Any]) -> dict[str, Any]:
    """The AmneziaWG or WireGuard settings of a link: of its default container if it is one."""
    containers = server.get("containers")
    found = {
        entry["container"]: entry
        for entry in (containers if isinstance(containers, list) else [])
        if isinstance(entry, dict) and entry.get("container") in WG_CONTAINERS
    }
    default = server.get("defaultContainer")
    for kind in sorted(WG_CONTAINERS.values(), key=lambda kind: kind.name != default):
        protocol = found.get(kind.name, {}).get(kind.protocol)
        if isinstance(protocol, dict):
            return protocol
    raise AwgImportError(ImportProblem.NO_WIREGUARD)


def _sections(text: str) -> tuple[Section, Section]:
    config = WgConfig.parse(text.replace("\r\n", "\n"))
    interfaces, peers = config.sections_named("Interface"), config.sections_named("Peer")
    if len(interfaces) != 1 or len(peers) != 1:
        raise AwgImportError(ImportProblem.NOT_A_CONFIG)
    return interfaces[0], peers[0]


def _key(section: Section, name: str) -> str:
    key = section.get(name) or ""
    try:
        decode_key(key)
    except (InvalidKeyError, ValueError) as error:
        raise AwgImportError(ImportProblem.BAD_KEY, name) from error
    return key


def _address(interface: Section) -> IPv4Interface:
    """The first IPv4 address: the cascade carries IPv4 only."""
    values = [part.strip() for line in interface.get_all("Address") for part in line.split(",")]
    for value in filter(None, values):
        address = _parsed(ip_interface, value, ImportProblem.BAD_ADDRESS, "Address")
        if isinstance(address, IPv4Interface):
            return address
    raise AwgImportError(ImportProblem.BAD_ADDRESS, "Address")


def _endpoint(value: str) -> Endpoint:
    host, _, port = value.rpartition(":")
    try:
        return Endpoint(host, _number(port, "Endpoint"))
    except AmneziaFormatError as error:
        raise AwgImportError(ImportProblem.BAD_ENDPOINT, "Endpoint") from error


def _number(value: str, name: str) -> int:
    return _parsed(int, value, ImportProblem.BAD_VALUE, name)


def _parsed[T](parse: Callable[[str], T], value: str, problem: ImportProblem, name: str) -> T:
    try:
        return parse(value)
    except ValueError as error:
        raise AwgImportError(problem, name) from error
