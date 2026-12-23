"""The files of the rules: taken when changed, kept when broken."""

import os
from ipaddress import IPv4Address, IPv4Network
from pathlib import Path

import pytest

from amnezia_core.cascade import Action, Rule
from amnezia_core.cascade_files import (
    Client,
    clients_file,
    clients_text,
    domains_file,
    domains_text,
    networks_file,
    networks_text,
)
from apps.cascade.agent.rule_files import RuleFiles

RULE = Rule(1, Action.DIRECT, selected=True, networks=True)
ANN = Client(1, IPv4Address("10.8.1.2"))
NETWORK = IPv4Network("5.9.0.0/16")


@pytest.fixture
def files(tmp_path: Path) -> RuleFiles:
    write(tmp_path, clients_file(1), clients_text([ANN]), 1)
    write(tmp_path, networks_file(1), networks_text([NETWORK]), 1)
    return RuleFiles(tmp_path)


def write(folder: Path, name: str, text: str, moment: int) -> None:
    (folder / name).write_text(text, encoding="utf-8")
    os.utime(folder / name, (moment, moment))


def test_the_files_are_read_when_they_change(files: RuleFiles, tmp_path: Path) -> None:
    assert files.refresh([RULE])
    assert not files.refresh([RULE])
    data = files.data([RULE])[1]
    assert (data.clients, data.networks) == ((ANN,), (NETWORK,))

    write(tmp_path, clients_file(1), clients_text([]), 2)

    assert files.refresh([RULE])
    assert files.data([RULE])[1].clients == ()


def test_a_broken_file_keeps_the_former_data_and_is_named(files: RuleFiles, tmp_path: Path) -> None:
    files.refresh([RULE])
    write(tmp_path, clients_file(1), "10.8.1.2 is not a client", 2)
    (tmp_path / networks_file(1)).unlink()

    files.refresh([RULE])

    data = files.data([RULE])[1]
    assert (data.clients, data.networks) == ((ANN,), (NETWORK,))
    assert clients_file(1) in files.error
    assert networks_file(1) in files.error
    assert "10.8.1.2" not in files.error  # the state never repeats what a file has


def test_a_rule_that_is_gone_takes_its_error_along(files: RuleFiles, tmp_path: Path) -> None:
    write(tmp_path, clients_file(1), "broken", 2)
    files.refresh([RULE])
    assert files.error

    files.refresh([])

    assert files.error == ""


def test_a_file_never_read_is_not_an_empty_one(tmp_path: Path) -> None:
    files = RuleFiles(tmp_path)
    files.refresh([RULE])

    assert files.data([RULE])[1].clients is None


def test_the_domains_are_read_and_a_broken_line_is_not_repeated(tmp_path: Path) -> None:
    rule = Rule(2, Action.DIRECT, domains=True)
    files = RuleFiles(tmp_path)
    write(tmp_path, domains_file(2), domains_text(["example.org"]), 1)

    assert files.refresh([rule])
    assert files.data([rule])[2].domains == ("example.org",)

    write(tmp_path, domains_file(2), "secret name\n", 2)
    files.refresh([rule])

    assert files.data([rule])[2].domains == ("example.org",)
    assert domains_file(2) in files.error
    assert "secret" not in files.error
