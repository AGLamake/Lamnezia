"""The addresses of the domain rules over a restart of the agent: the file and the first table."""

import json
import os
from dataclasses import replace
from ipaddress import IPv4Address
from pathlib import Path

import pytest

from amnezia_core.cascade import Action, Rule
from amnezia_core.cascade_files import domains_file, domains_text
from amnezia_core.cascade_rule_nft import NAME_TIMEOUT, RuleData
from apps.cascade.agent.kept_names import FILE, KeptNames
from apps.cascade.tests.fake_network import AGENT, HELD
from apps.cascade.tests.test_agent_domains import CONFIG, SECRET, DomainBench, bench

__all__ = ["bench"]

DOMAINS = ("a.example", "b.example")
ADDRESS = IPv4Address("5.5.5.5")
NOW = 1000


def kept(folder: Path, now: float = NOW, log: list[str] | None = None) -> KeptNames:
    return KeptNames(folder, lambda: now, (log if log is not None else []).append)


def addresses(names: KeptNames, *domains: str, rule: int = 1) -> dict[IPv4Address, int]:
    return dict(names.fill({rule: RuleData(domains=domains)})[rule].addresses)


@pytest.fixture
def saved(tmp_path: Path) -> Path:
    data = RuleData(domains=DOMAINS, addresses={ADDRESS: 100, IPv4Address("6.6.6.6"): 10})
    kept(tmp_path).save({1: data})
    return tmp_path


def test_the_addresses_come_back_with_the_time_they_have_left(saved: Path) -> None:
    assert addresses(kept(saved, NOW + 40), *DOMAINS) == {ADDRESS: 60}
    assert addresses(kept(saved, NOW + 100), *DOMAINS) == {}


def test_a_clock_set_back_gives_no_more_than_a_full_term(saved: Path) -> None:
    assert addresses(kept(saved, NOW - 10 * NAME_TIMEOUT), *DOMAINS)[ADDRESS] == NAME_TIMEOUT


def test_other_domains_and_other_rules_get_nothing(saved: Path) -> None:
    assert addresses(kept(saved), "a.example") == {}
    assert addresses(kept(saved)) == {}
    assert addresses(kept(saved), *DOMAINS, rule=2) == {}


def test_a_rule_that_is_gone_leaves_the_file(saved: Path) -> None:
    kept(saved).save({})

    assert json.loads((saved / FILE).read_text(encoding="utf-8")) == {}


def test_the_file_has_no_names(saved: Path) -> None:
    text = (saved / FILE).read_text(encoding="utf-8")

    assert str(ADDRESS) in text
    assert not any(name in text for name in DOMAINS)


@pytest.mark.skipif(os.name == "nt", reason="Windows has no such modes")
def test_only_root_reads_the_file(saved: Path) -> None:
    assert (saved / FILE).stat().st_mode & 0o777 == 0o600


@pytest.mark.parametrize(
    "text",
    [
        "{",
        "[]",
        '{"1": 5}',
        '{"1": {"domains": "x"}}',
        '{"x": {"domains": "x", "addresses": {}}}',
        '{"1": {"domains": "x", "addresses": {"none": 5}}}',
        '{"1": {"domains": "x", "addresses": {"5.5.5.5": null}}}',
    ],
)
def test_a_broken_file_is_left_out(text: str, tmp_path: Path) -> None:
    (tmp_path / FILE).write_text(text, encoding="utf-8")
    log: list[str] = []

    assert addresses(kept(tmp_path, log=log), *DOMAINS) == {}
    assert len(log) == 1


def restart(bench: DomainBench) -> None:
    bench.agent.close()
    bench.network.stop_agent()
    bench.network.names.clear()
    bench.network.commands.clear()
    bench.agent = bench.start()


def test_a_restart_keeps_the_addresses_before_the_clients_are_let_through(
    bench: DomainBench, monkeypatch: pytest.MonkeyPatch
) -> None:
    bench.network.names[1] = {"7.7.7.7": 100}
    restart(bench)
    # The way of the clients at each load of the rules, and whether the address was in them.
    loads: list[tuple[str, bool]] = []
    load = bench.network.load

    def note(pid: int | None, rules: str) -> None:
        if pid is None and "set names_1 {" in rules:
            loads.append((bench.way(), "7.7.7.7 timeout 100s" in rules))
        load(pid, rules)

    monkeypatch.setattr(bench.network, "load", note)
    bench.turn()

    assert loads[0] == (HELD, True)
    assert bench.way() == AGENT


def test_an_agent_killed_without_warning_has_what_it_last_reported(bench: DomainBench) -> None:
    bench.network.names[1] = {"7.7.7.7": 100}
    bench.turn()
    bench.network.stop_agent()
    bench.network.names.clear()
    bench.agent = bench.start()
    bench.turn()

    assert "7.7.7.7 timeout" in bench.table()


def test_an_agent_stopped_before_its_first_rules_leaves_the_file(bench: DomainBench) -> None:
    bench.network.names[1] = {"7.7.7.7": 100}
    restart(bench)
    restart(bench)
    bench.turn()

    assert "7.7.7.7 timeout" in bench.table()


def test_domains_changed_while_the_agent_was_down_drop_the_addresses(bench: DomainBench) -> None:
    bench.network.names[1] = {"7.7.7.7": 100}
    restart(bench)
    bench.domains("other.example")
    bench.turn()

    assert "7.7.7.7" not in bench.table()


def test_a_removed_rule_leaves_no_addresses(bench: DomainBench) -> None:
    bench.network.names[1] = {"7.7.7.7": 100}
    bench.turn()
    assert "7.7.7.7" in (bench.folder / FILE).read_text(encoding="utf-8")

    bench.write(domains_file(2), domains_text([SECRET]))
    bench.configure(replace(CONFIG, rules=(Rule(2, Action.BLOCK, domains=True),)))

    assert "7.7.7.7" not in (bench.folder / FILE).read_text(encoding="utf-8")
    assert "7.7.7.7" not in bench.table()


def test_a_file_that_cannot_be_written_is_told_to_the_panel(
    bench: DomainBench, monkeypatch: pytest.MonkeyPatch
) -> None:
    def full(self: KeptNames, resolved: object) -> None:
        raise OSError("no space")

    monkeypatch.setattr(KeptNames, "save", full)
    bench.turn()

    assert "no space" in bench.state().error
    bench.agent.close()
    assert all(process.ended for _text, process in bench.starter.started)
