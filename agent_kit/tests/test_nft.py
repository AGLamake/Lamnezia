"""nftables of an agent: the replaced table, the network sets and the counters."""

import json
import subprocess
from typing import Any

import pytest

from agent_kit import nft
from agent_kit.nft import CounterTotals, network_set, parse_counters, parse_networks


def test_a_table_is_declared_and_deleted_before_its_new_rules() -> None:
    text = nft.table("agent", ["\tcounter a { }"])

    assert text.splitlines() == [
        "table ip agent",
        "delete table ip agent",
        "table ip agent {",
        "\tcounter a { }",
        "}",
    ]


def test_an_empty_set_has_no_elements() -> None:
    assert not any("elements" in line for line in network_set("ru", []))
    assert "\t\telements = { 5.8.0.0/16,\n\t\t\t5.9.0.0/16 }" in network_set(
        "ru", ["5.8.0.0/16", "5.9.0.0/16"]
    )


def test_parse_networks_merges_and_skips_comments() -> None:
    assert parse_networks("5.9.0.0/16\n5.8.0.0/16 # x\n\n10.0.0.0/8\n") == (
        "5.8.0.0/15",
        "10.0.0.0/8",
    )


@pytest.mark.parametrize("text", ["", "# only a comment\n", "5.8.0.0/16\nexample.ru\n"])
def test_parse_networks_refuses_an_empty_or_broken_list(text: str) -> None:
    with pytest.raises(ValueError):
        parse_networks(text)


def test_parse_counters_reads_nft_json() -> None:
    text = json.dumps(
        {
            "nftables": [
                {"metainfo": {"version": "1.0.9"}},
                {"counter": {"name": "from_clients_1", "packets": 3, "bytes": 120}},
                {"counter": {"name": "to_clients_1", "packets": 2, "bytes": 80}},
            ]
        }
    )

    assert parse_counters(text) == {"from_clients_1": 120, "to_clients_1": 80}
    assert parse_counters("") == {}


def test_no_table_has_no_counters(monkeypatch: pytest.MonkeyPatch) -> None:
    def run(command: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess(command, 1, "", "No such file or directory")

    monkeypatch.setattr(subprocess, "run", run)

    assert nft.read_counters("agent") == {}


def test_rules_go_to_nft_in_one_transaction(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[tuple[list[str], dict[str, Any]]] = []
    monkeypatch.setattr(subprocess, "run", lambda command, **kw: calls.append((command, kw)))

    nft.apply("rules")

    assert calls == [(["nft", "-f", "-"], {"input": "rules", "text": True, "check": True})]


def test_totals_survive_a_replacement_of_the_rules() -> None:
    totals = CounterTotals()
    totals.keep({"a": 100})
    totals.keep({"a": 20, "b": 5})

    assert totals.total("a", {"a": 3}) == 123
    assert totals.total("b", {}) == 5
    assert totals.total("unknown", {}) == 0
