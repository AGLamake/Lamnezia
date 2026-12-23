import ast
import json
import sys
from dataclasses import replace
from ipaddress import IPv4Address, IPv4Interface, IPv4Network
from pathlib import Path
from typing import Any

import pytest

from amnezia_core import cascade
from amnezia_core.cascade import (
    Action,
    CascadeConfig,
    Entry,
    OnFailure,
    RelayCheck,
    Rule,
)
from amnezia_core.cascade_exits import AwgExit, Endpoint, Exit, SocksExit
from amnezia_core.cascade_files import (
    Client,
    clients_file,
    clients_text,
    domains_file,
    networks_file,
    networks_text,
    parse_clients,
)
from amnezia_core.errors import CascadeFormatError
from amnezia_core.keys import KeyPair

KEY = KeyPair.generate()
PSK = "u+xLktHw90auwUVtjZEJVpNCbfbFK8GNmGegY/Z0XYs="
SUBNET = IPv4Network("10.8.1.0/24")


def awg(**changes: Any) -> AwgExit:
    values: dict[str, Any] = {
        "endpoint": Endpoint("exit.example.com", 55424),
        "private_key": KEY.private_key,
        "address": IPv4Interface("10.8.1.7/32"),
        "server_public_key": KEY.public_key,
        "preshared_key": PSK,
        "awg_params": {"Jc": "4", "I1": "<b 0x01><r 2>"},
    }
    return AwgExit(**values | changes)


def socks(username: str = "user", password: str = "proxy-password") -> SocksExit:
    return SocksExit(Endpoint("203.0.113.5", 1080), username, password)


def config(**changes: Any) -> CascadeConfig:
    values: dict[str, Any] = {
        "entries": (
            Entry(1, "amnezia-awg2", "awg0", SUBNET),
            Entry(2, "amnezia-awg", "wg0", SUBNET),
        ),
        "exits": (Exit(7, awg()), Exit(300, socks(), enabled=False)),
        "rules": (
            Rule(12, Action.BLOCK, networks=True, domains=True),
            Rule(3, Action.DIRECT, everywhere=True, selected=True),
            Rule(4, Action.EXITS, (7, 300), on_failure=OnFailure.NEXT, everywhere=True),
        ),
    }
    return CascadeConfig(**values | changes)


class TestConfig:
    def test_round_trip_keeps_the_order_of_the_rules(self) -> None:
        read = CascadeConfig.from_json(config().to_json())

        assert read == config()
        assert [rule.number for rule in read.rules] == [12, 3, 4]

    def test_a_config_of_an_older_panel_has_no_speed_limit(self) -> None:
        data = json.loads(config().to_json())
        del data["exits"][0]["speed_limit"]

        assert CascadeConfig.from_json(json.dumps(data)) == config()

    def test_exit_layout(self) -> None:
        data = json.loads(config().to_json())

        assert data["version"] == 1
        assert data["exits"][1] == {
            "number": 300,
            "kind": "socks5",
            "enabled": False,
            "speed_limit": 0,
            "host": "203.0.113.5",
            "port": 1080,
            "username": "user",
            "password": "proxy-password",
        }

    def test_repr_hides_the_secrets(self) -> None:
        text = repr(config())

        assert not [secret for secret in (KEY.private_key, PSK, "proxy-password") if secret in text]

    def test_a_foreign_server_may_have_no_preshared_key(self) -> None:
        plain = config(exits=(Exit(7, awg(preshared_key="", awg_params={})),), rules=())

        assert CascadeConfig.from_json(plain.to_json()) == plain

    def test_names_and_addresses_of_the_interfaces(self) -> None:
        entry = config().entries[1]

        assert [entry.link, *(way.link for way in config().exits)] == ["lcx2", "ce7", "cs300"]
        assert (str(entry.agent_address), str(entry.container_address)) == (
            "10.255.2.1",
            "10.255.2.2",
        )

    @pytest.mark.parametrize(
        "spoil",
        [
            lambda data: data.update(version=2),
            lambda data: data.pop("rules"),
            lambda data: data.update(failures=0),
            lambda data: data["entries"][0].update(number=2),
            lambda data: data["entries"][0].update(number=255),
            lambda data: data["entries"][0].update(container="amnezia-awg"),
            lambda data: data["entries"][0].update(container="a; reboot"),
            lambda data: data["entries"][0].update(interface='awg0" accept'),
            lambda data: data["entries"][0].update(subnet="10.255.0.0/24"),
            lambda data: data["entries"][0].update(subnet="10.8.1.1/24"),
            lambda data: data["exits"][0].update(number=0xFFFFF),
            lambda data: data["exits"][0].update(kind="warp"),
            lambda data: data["exits"][0].update(host="exit example"),
            lambda data: data["exits"][0].update(port=0),
            lambda data: data["exits"][0].update(private_key="nope"),
            lambda data: data["exits"][0].update(address="10.8.1.300"),
            lambda data: data["exits"][0].update(mtu=9000),
            lambda data: data["exits"][0]["awg_params"].update(Jc=4),
            lambda data: data["exits"][0]["awg_params"].update(I1="1\nPrivateKey = x"),
            lambda data: data["exits"][0].update(enabled="yes"),
            lambda data: data["exits"][0].update(speed_limit=100_001),
            lambda data: data["exits"][1].update(password="a\nb"),
            lambda data: data["exits"][1].update(password=""),
            lambda data: data["exits"][1].update(password="я" * 128),
            lambda data: data["rules"][2].update(exits=[7, 8]),
            lambda data: data["rules"][2].update(exits=["7", "300"]),
            lambda data: data["rules"][2].update(on_failure="other"),
        ],
    )
    def test_rejects_a_spoiled_file(self, spoil: Any) -> None:
        data = json.loads(config().to_json())
        spoil(data)

        with pytest.raises(CascadeFormatError):
            CascadeConfig.from_json(json.dumps(data))

    @pytest.mark.parametrize("text", ["rules: []", "[]"])
    def test_rejects_what_is_not_a_json_object(self, text: str) -> None:
        with pytest.raises(CascadeFormatError):
            CascadeConfig.from_json(text)


@pytest.mark.parametrize(
    "fields",
    [
        {"number": 0, "action": Action.BLOCK, "everywhere": True},
        # Neither all traffic nor a list: a rule that lost its lists must not take everything.
        {"action": Action.BLOCK},
        {"action": Action.BLOCK, "everywhere": True, "networks": True},
        {"action": Action.EXITS, "everywhere": True},
        {"action": Action.DIRECT, "everywhere": True, "exits": (1,)},
        {"action": Action.EXITS, "everywhere": True, "exits": (1, 1), "balance": True},
        {"action": Action.EXITS, "everywhere": True, "exits": (1, 2)},
        {"action": Action.EXITS, "everywhere": True, "exits": (1,), "balance": True},
        {"action": Action.EXITS, "everywhere": True, "exits": (1,), "on_failure": OnFailure.NEXT},
        {
            "action": Action.EXITS,
            "everywhere": True,
            "exits": (1, 2),
            "balance": True,
            "on_failure": OnFailure.NEXT,
        },
    ],
)
def test_a_rule_that_says_two_things_or_nothing_is_refused(fields: dict[str, Any]) -> None:
    with pytest.raises(CascadeFormatError):
        Rule(**{"number": 1} | fields)


class TestRuleFiles:
    def test_every_file_of_a_rule_has_its_own_name(self) -> None:
        names = {
            name(rule) for name in (clients_file, networks_file, domains_file) for rule in (1, 2)
        }

        assert len(names) == 6

    def test_clients_are_sorted_by_entry_and_address(self) -> None:
        clients = [
            Client(2, IPv4Address("10.8.1.2")),
            Client(1, IPv4Address("10.8.1.10")),
            Client(1, IPv4Address("10.8.1.9")),
            Client(1, IPv4Address("10.8.1.9")),
        ]

        text = clients_text(clients)

        assert text == "1 10.8.1.9\n1 10.8.1.10\n2 10.8.1.2\n"
        assert parse_clients(text) == tuple(sorted(set(clients)))

    def test_a_rule_may_lose_its_last_client(self) -> None:
        assert parse_clients(clients_text([])) == ()

    @pytest.mark.parametrize("text", ["10.8.1.2\n", "one 10.8.1.2\n", "1 10.8.1.2/24\n", "\n"])
    def test_a_broken_line_of_clients_is_refused(self, text: str) -> None:
        with pytest.raises(CascadeFormatError):
            parse_clients(text)

    def test_networks_are_merged(self) -> None:
        networks = [IPv4Network("5.9.0.0/16"), IPv4Network("5.8.0.0/16"), IPv4Network("5.8.1.0/24")]

        assert networks_text(networks) == "5.8.0.0/15\n"

    def test_an_empty_network_list_is_refused(self) -> None:
        with pytest.raises(CascadeFormatError):
            networks_text([])


AGENT_MODULES = (
    "cascade",
    "cascade_balance",
    "cascade_dns",
    "cascade_dns_nft",
    "cascade_exits",
    "cascade_files",
    "cascade_load",
    "cascade_nft",
    "cascade_rule_nft",
    "cascade_state",
    "domain_names",
    "errors",
    "json_fields",
)


@pytest.mark.parametrize("name", AGENT_MODULES)
def test_the_agent_can_run_the_module(name: str) -> None:
    """The agent has no packages and Python 3.11, and only these modules of the panel."""
    path = Path(cascade.__file__).with_name(f"{name}.py")
    tree = ast.parse(path.read_text(encoding="utf-8"), feature_version=(3, 11))
    imported = {
        name
        for node in ast.walk(tree)
        if isinstance(node, ast.Import | ast.ImportFrom)
        for name in (
            [node.module or ""]
            if isinstance(node, ast.ImportFrom)
            else [alias.name for alias in node.names]
        )
    }

    allowed = {f"amnezia_core.{module}" for module in AGENT_MODULES}
    foreign = {name for name in imported if name.split(".")[0] not in sys.stdlib_module_names}
    assert foreign <= allowed | {"agent_kit"}


def test_the_checks_of_relays_are_written_and_read() -> None:
    check = RelayCheck(1, IPv4Address("10.8.1.254"), IPv4Address("1.1.1.1"))

    text = config(relay_checks=(check,)).to_json()

    assert CascadeConfig.from_json(text).relay_checks == (check,)
    assert "relay_checks" not in config().to_json()
    with pytest.raises(CascadeFormatError, match="relay check"):
        config(relay_checks=(replace(check, entry=9),))
