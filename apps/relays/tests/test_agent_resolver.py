"""The DNS resolver of a split group's clients on the relay and the redirect of their queries."""

from pathlib import Path

import pytest

from agent_kit.resolver import RESOLVER_RETRY, Resolver, resolver_config
from agent_kit.tests.fakes import Moment, Unbound
from amnezia_core.relay import RelayState, ResolverState, ResolverStatus, Routing
from apps.relays.tests.test_agent import PORT, A, B, C, FakeNetwork
from apps.relays.tests.test_agent_split import (
    SUBNET,
    started,
    until_forward,
    write_config,
)

UDP = f'iifname "lg{PORT}" ip daddr {{ 1.1.1.1, 1.0.0.1 }} udp dport 53 redirect to :53'
TCP = f'iifname "lg{PORT}" ip daddr {{ 1.1.1.1, 1.0.0.1 }} tcp dport 53 redirect to :53'


@pytest.fixture
def folder(tmp_path: Path) -> Path:
    write_config(tmp_path)
    return tmp_path


@pytest.fixture
def network() -> FakeNetwork:
    return FakeNetwork(alive={A, B, C})


@pytest.fixture
def unbound() -> Unbound:
    return Unbound()


def test_the_queries_to_the_key_dns_go_to_the_resolver(
    network: FakeNetwork, folder: Path, unbound: Unbound
) -> None:
    started(network, folder, unbound)

    assert UDP in network.rules and TCP in network.rules
    (config, process), *_ = unbound.started
    assert unbound.running == [process]
    assert f"access-control: {SUBNET} allow" in config


def test_with_dns_all_every_query_to_port_53_goes_to_the_resolver(
    network: FakeNetwork, folder: Path, unbound: Unbound
) -> None:
    write_config(folder, dns_all=True)

    started(network, folder, unbound)

    for proto in ("udp", "tcp"):
        assert f'iifname "lg{PORT}" {proto} dport 53 redirect to :53' in network.rules
    assert UDP not in network.rules and TCP not in network.rules
    assert "dport 853" not in network.rules and "dport 443 redirect" not in network.rules


def test_dns_all_is_off_until_the_group_asks(
    network: FakeNetwork, folder: Path, unbound: Unbound
) -> None:
    started(network, folder, unbound)

    assert f'iifname "lg{PORT}" udp dport 53 redirect' not in network.rules


def test_without_unbound_dns_all_redirects_nothing(network: FakeNetwork, folder: Path) -> None:
    write_config(folder, dns_all=True)

    started(network, folder, Unbound(missing=True))

    assert "dport 53" not in network.rules


def test_a_forwarded_group_has_no_redirect_and_no_resolver(
    network: FakeNetwork, folder: Path, unbound: Unbound
) -> None:
    write_config(folder, Routing.FORWARD)

    started(network, folder, unbound)

    assert "dport 53" not in network.rules
    assert not unbound.started


def test_the_emergency_forward_stops_the_resolver(
    network: FakeNetwork, folder: Path, unbound: Unbound
) -> None:
    agent = started(network, folder, unbound)

    until_forward(agent, folder, network)

    assert "dport 53" not in network.rules
    assert not unbound.running


def test_a_group_moved_back_to_forward_stops_the_resolver(
    network: FakeNetwork, folder: Path, unbound: Unbound
) -> None:
    agent = started(network, folder, unbound)
    write_config(folder, Routing.FORWARD, moment=2)

    agent.tick()

    assert "dport 53" not in network.rules
    assert not unbound.running


def test_without_unbound_the_dns_stays_as_it_was(network: FakeNetwork, folder: Path) -> None:
    started(network, folder, Unbound(missing=True))

    assert "dport 53" not in network.rules
    assert f"lg{PORT}" in network.rules


def test_a_stopped_resolver_is_started_again(
    network: FakeNetwork, folder: Path, unbound: Unbound
) -> None:
    agent = started(network, folder, unbound)
    unbound.running[0].code = 1

    agent.tick()
    assert "dport 53" not in network.rules
    for _ in range(RESOLVER_RETRY):
        agent.tick()
        if unbound.running:
            break

    assert len(unbound.started) == 2 and UDP in network.rules


def test_the_config_logs_no_query_or_answer() -> None:
    lines = [line.strip() for line in resolver_config([SUBNET]).splitlines()]

    for setting in ("log-queries", "log-replies", "log-servfail", "log-local-actions"):
        assert f"{setting}: no" in lines
    assert 'logfile: "/dev/null"' in lines
    assert "use-syslog: no" in lines and "verbosity: 0" in lines
    assert not [line for line in lines if line.startswith("log") and line.endswith("yes")]


def test_the_config_asks_over_tls_and_answers_only_the_clients() -> None:
    lines = [line.strip() for line in resolver_config([SUBNET, SUBNET]).splitlines()]

    assert "forward-tls-upstream: yes" in lines
    upstreams = [line for line in lines if line.startswith("forward-addr:")]
    assert upstreams and all(line.endswith("@853#cloudflare-dns.com") for line in upstreams)
    access = [line for line in lines if line.startswith("access-control:")]
    assert access == [
        "access-control: 0.0.0.0/0 refuse",
        "access-control: 127.0.0.0/8 allow",
        f"access-control: {SUBNET} allow",
    ]


def test_a_resolver_runs_only_while_its_process_lives(tmp_path: Path, unbound: Unbound) -> None:
    resolver = Resolver(tmp_path, Moment(), lambda line: None, unbound)
    assert not resolver.running()

    resolver.serve([SUBNET])
    assert resolver.running()
    unbound.running[0].code = 1
    assert not resolver.running()


def test_the_resolver_restarts_only_for_other_subnets(tmp_path: Path, unbound: Unbound) -> None:
    resolver = Resolver(tmp_path, Moment(), lambda line: None, unbound)

    assert resolver.serve([SUBNET]) and resolver.serve([SUBNET])
    assert len(unbound.started) == 1
    assert resolver.serve([SUBNET, "10.8.2.0/24"])

    assert len(unbound.started) == 2 and len(unbound.running) == 1
    assert not resolver.serve([]) and not unbound.running


def resolver_state(folder: Path) -> ResolverState:
    return RelayState.parse((folder / "state.json").read_text()).resolver


def test_the_state_tells_a_running_resolver(
    network: FakeNetwork, folder: Path, unbound: Unbound
) -> None:
    started(network, folder, unbound)

    assert resolver_state(folder) == ResolverState(ResolverStatus.RUNNING)


def test_the_state_tells_no_resolver_without_split_groups(
    network: FakeNetwork, folder: Path, unbound: Unbound
) -> None:
    write_config(folder, Routing.FORWARD)

    started(network, folder, unbound)

    assert resolver_state(folder) == ResolverState(ResolverStatus.OFF)


def test_the_state_tells_an_image_without_unbound(network: FakeNetwork, folder: Path) -> None:
    started(network, folder, Unbound(missing=True))

    assert resolver_state(folder) == ResolverState(ResolverStatus.MISSING)


def test_the_state_tells_why_the_resolver_failed(
    network: FakeNetwork, folder: Path, unbound: Unbound
) -> None:
    agent = started(network, folder, unbound)
    unbound.running[0].code = 1

    agent.tick()

    assert resolver_state(folder) == ResolverState(
        ResolverStatus.FAILED, "resolver stopped with code 1"
    )
