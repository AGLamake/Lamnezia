"""Reading a client config of someone else's server as a cascade exit."""

import json
from collections.abc import Callable
from ipaddress import IPv4Address
from itertools import count
from typing import Any

import pytest

from amnezia_core.awg import AwgServerConfig
from amnezia_core.awg_export import AwgClientProfile, AwgServerSettings
from amnezia_core.awg_import import AwgImportError, ImportProblem, read_awg_exit
from amnezia_core.cascade_exits import AwgExit
from amnezia_core.containers import AWG2, WG_CONTAINERS, WIREGUARD, WgContainer
from amnezia_core.keys import KeyPair, generate_preshared_key
from amnezia_core.vpn_link import encode_vpn_link

CLIENT, SERVER = KeyPair.generate(), KeyPair.generate()
PSK = generate_preshared_key()

PLAIN = f"""[Interface]
PrivateKey = {CLIENT.private_key}
Address = 10.0.0.2/24

[Peer]
PublicKey = {SERVER.public_key}
AllowedIPs = 0.0.0.0/0
Endpoint = exit.example.com:51820
"""


@pytest.fixture
def profile(read_fixture: Callable[[str], str]) -> Callable[[WgContainer], AwgClientProfile]:
    settings = AwgServerSettings.from_config(AwgServerConfig.parse(read_fixture("awg0.conf")))

    def build(container: WgContainer) -> AwgClientProfile:
        return AwgClientProfile(
            host="198.51.100.4",
            server=settings,
            server_public_key=SERVER.public_key,
            preshared_key=PSK,
            keys=CLIENT,
            client_ip=IPv4Address("10.8.1.3"),
            mtu="1280",
            container=container,
        )

    return build


@pytest.mark.parametrize("container", WG_CONTAINERS.values(), ids=lambda kind: kind.name)
def test_the_exports_of_the_app_are_read(
    profile: Callable[[WgContainer], AwgClientProfile], container: WgContainer
) -> None:
    client = profile(container)

    by_file = read_awg_exit(client.conf_file())
    by_link = read_awg_exit(encode_vpn_link(client.vpn_config()))

    assert str(by_link.endpoint) == f"198.51.100.4:{client.server.port}"
    assert (by_link.private_key, by_link.server_public_key) == (
        CLIENT.private_key,
        SERVER.public_key,
    )
    assert by_link.preshared_key == PSK
    assert str(by_link.address) == "10.8.1.3/32"
    assert by_link.mtu == 1280  # the link keeps it next to the config
    assert ("Jc" in by_link.awg_params) == container.obfuscated
    assert by_file.awg_params == by_link.awg_params


def test_a_plain_wireguard_config_needs_no_preshared_key() -> None:
    found = read_awg_exit(PLAIN)

    assert (found.preshared_key, dict(found.awg_params)) == ("", {})
    assert str(found.address) == "10.0.0.2/24"


def test_a_file_from_windows_with_comments_and_commands_is_read() -> None:
    text = PLAIN.replace("[Peer]", "MTU = 1300 # mobile\nPostUp = rm -rf /\n[Peer]")

    found = read_awg_exit("\ufeff" + text.replace("\n", "\r\n"))

    assert found.mtu == 1300
    assert "rm -rf" not in json.dumps(found.to_dict())


def test_an_ipv6_address_is_passed_over() -> None:
    text = PLAIN.replace("10.0.0.2/24", "fd00::2/128, 10.0.0.2/32")

    assert str(read_awg_exit(text).address) == "10.0.0.2/32"


@pytest.mark.parametrize(
    ("old", "new", "problem", "field"),
    [
        ("[Peer]", "[Other]", ImportProblem.NOT_A_CONFIG, ""),
        ("[Interface]", "", ImportProblem.NOT_A_CONFIG, ""),
        ("Endpoint", "[Peer]\nEndpoint", ImportProblem.NOT_A_CONFIG, ""),
        (CLIENT.private_key, "c2hvcnQ=", ImportProblem.BAD_KEY, "PrivateKey"),
        (CLIENT.private_key, "ключ", ImportProblem.BAD_KEY, "PrivateKey"),
        (f"PublicKey = {SERVER.public_key}", "", ImportProblem.BAD_KEY, "PublicKey"),
        ("AllowedIPs", "PresharedKey = x\nAllowedIPs", ImportProblem.BAD_KEY, "PresharedKey"),
        ("10.0.0.2/24", "10.0.0/24", ImportProblem.BAD_ADDRESS, "Address"),
        ("10.0.0.2/24", "fd00::2/128", ImportProblem.BAD_ADDRESS, "Address"),
        ("exit.example.com:51820", "exit.example.com", ImportProblem.BAD_ENDPOINT, "Endpoint"),
        ("exit.example.com", "[2001:db8::1]", ImportProblem.BAD_ENDPOINT, "Endpoint"),
        (":51820", ":70000", ImportProblem.BAD_ENDPOINT, "Endpoint"),
        ("[Peer]", "MTU = 9000\n[Peer]", ImportProblem.BAD_VALUE, "MTU"),
        ("[Peer]", "MTU = big\n[Peer]", ImportProblem.BAD_VALUE, "MTU"),
        ("[Peer]", "Jc = many\n[Peer]", ImportProblem.BAD_VALUE, "Jc"),
    ],
    ids=map(str, count()),  # the keys are random, xdist needs the same names
)
def test_a_bad_config_names_the_line_without_its_value(
    old: str, new: str, problem: ImportProblem, field: str
) -> None:
    with pytest.raises(AwgImportError) as caught:
        read_awg_exit(PLAIN.replace(old, new, 1))

    assert (caught.value.problem, caught.value.field) == (problem, field)
    assert CLIENT.private_key not in str(caught.value)


def link(**server: Any) -> str:
    return encode_vpn_link({"hostName": "198.51.100.4", **server})


@pytest.mark.parametrize(
    ("text", "problem"),
    [
        ("", ImportProblem.NOT_A_CONFIG),
        ("vpn://%%%", ImportProblem.BAD_LINK),
        (link(), ImportProblem.NO_WIREGUARD),
        (link(containers=[{"container": "amnezia-xray", "xray": {}}]), ImportProblem.NO_WIREGUARD),
        (link(containers=[{"container": AWG2.name, "awg": {}}]), ImportProblem.NO_CLIENT),
        (
            link(containers=[{"container": AWG2.name, "awg": {"last_config": "{"}}]),
            ImportProblem.BAD_LINK,
        ),
    ],
)
def test_a_link_without_a_client_config_is_refused(text: str, problem: ImportProblem) -> None:
    with pytest.raises(AwgImportError) as caught:
        read_awg_exit(text)

    assert caught.value.problem == problem


def test_the_default_container_of_a_link_goes_first() -> None:
    def entry(kind: WgContainer, config: str) -> dict[str, Any]:
        settings = {"last_config": json.dumps({"config": config})}
        return {"container": kind.name, kind.protocol: settings}

    other = PLAIN.replace("10.0.0.2", "10.0.0.9")
    containers = [entry(AWG2, other), entry(WIREGUARD, PLAIN)]

    chosen: AwgExit = read_awg_exit(link(containers=containers, defaultContainer=WIREGUARD.name))

    assert str(chosen.address) == "10.0.0.2/24"
