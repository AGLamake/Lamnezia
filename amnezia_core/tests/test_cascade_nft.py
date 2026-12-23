import re
from collections.abc import Collection
from ipaddress import IPv4Address, IPv4Network
from typing import Any

import pytest

from agent_kit.tests.nft_check import check_ruleset
from amnezia_core.cascade import Action, CascadeConfig, OnFailure, RelayCheck, Rule
from amnezia_core.cascade_exits import Exit
from amnezia_core.cascade_files import Client
from amnezia_core.cascade_nft import (
    entry_route,
    exit_route,
    policy_rules,
    rebalancing,
    ruleset,
)
from amnezia_core.cascade_rule_nft import RuleData, exit_mark
from amnezia_core.errors import CascadeFormatError
from amnezia_core.tests.test_cascade import awg, config, socks

A, B, NO_UDP = 1, 2, 3
EXITS = (Exit(A, awg()), Exit(B, awg()), Exit(NO_UDP, socks()))
ALL = (A, B, NO_UDP)
ANN = Client(1, IPv4Address("10.8.1.2"))
BOB = Client(2, IPv4Address("10.8.1.2"))
NETWORKS = (IPv4Network("5.9.0.0/16"), IPv4Network("5.8.0.0/16"))
DOMAINS = ("example.com",)
TO_A, TO_B, TO_NO_UDP = (
    f"ct mark set ct mark or {mark} goto chosen" for mark in ("0x100", "0x200", "0x300")
)


def cascade_config(*rules: Rule, exits: tuple[Exit, ...] = EXITS) -> CascadeConfig:
    return config(exits=exits, rules=rules)


def to_exits(*exits: int, **fields: Any) -> Rule:
    return Rule(5, Action.EXITS, exits, everywhere=True, **fields)


def block(text: str, head: str) -> list[str]:
    """The lines of a chain, set or map of the ruleset."""
    found = re.search(rf"^\t{re.escape(head)} \{{\n(.*?)^\t\}}", text, re.MULTILINE | re.DOTALL)
    assert found is not None, head
    return [line.strip() for line in found[1].splitlines()]


def verdicts(rule: Rule, working: Collection[int] = ALL, **data: Any) -> list[str]:
    text = ruleset(cascade_config(rule), {rule.number: RuleData(**data)}, working, {NO_UDP})
    return block(text, f"chain rule_{rule.number}")


def every_kind() -> str:
    rules = (
        Rule(1, Action.BLOCK, networks=True, domains=True),
        Rule(2, Action.DIRECT, selected=True, networks=True),
        Rule(3, Action.EXITS, (A,), domains=True),
        Rule(4, Action.EXITS, (A, NO_UDP), balance=True, selected=True, everywhere=True),
        Rule(6, Action.EXITS, (NO_UDP, B), on_failure=OnFailure.NEXT, everywhere=True),
    )
    data = {
        1: RuleData(networks=NETWORKS, domains=DOMAINS, addresses={IPv4Address("9.9.9.9"): 600}),
        3: RuleData(domains=DOMAINS),
        2: RuleData(clients=(), networks=NETWORKS),
        4: RuleData(clients=(BOB, ANN), shares={BOB: NO_UDP, ANN: A}),
    }
    return ruleset(cascade_config(*rules), data, ALL, {NO_UDP})


class TestMatching:
    def test_rules_are_tried_in_their_order_and_the_rest_goes_directly(self) -> None:
        rules = [line for line in block(every_kind(), "chain steer") if "goto rule_" in line]

        assert rules == [
            "ip daddr @nets_1 goto rule_1",
            "ip daddr @names_1 goto rule_1",
            "ct mark . ip saddr @clients_2 ip daddr @nets_2 goto rule_2",
            "ip daddr @names_3 goto rule_3",
            "ct mark . ip saddr @clients_4 goto rule_4",
            "goto rule_6",
        ]
        assert block(every_kind(), "chain steer")[-1] == "goto directly"

    def test_an_open_connection_keeps_its_way_before_any_rule(self) -> None:
        steer = block(every_kind(), "chain steer")

        assert steer[1:9] == [
            'iifname != "lcx*" meta mark set ct mark and 0xff accept',
            "ct state invalid drop",
            "ip daddr 169.254.0.0/16 drop",
            "ct mark and 0xfffff00 != 0x0 goto chosen",
            'iifname "lcx1" ct mark set 0x1',
            'iifname "lcx2" ct mark set 0x2',
            "ct mark 0x0 drop",
            "ip daddr @private_nets goto directly",
        ]

    def test_the_same_address_on_two_entries_is_two_clients(self) -> None:
        assert block(every_kind(), "set clients_4") == [
            "type mark . ipv4_addr",
            "elements = { 0x1 . 10.8.1.2,",
            "0x2 . 10.8.1.2 }",
        ]
        assert 'iifname "lcx2" ct original zone set 2' in block(every_kind(), "chain zones")

    def test_a_rule_without_its_last_client_matches_nobody(self) -> None:
        assert block(every_kind(), "set clients_2") == ["type mark . ipv4_addr"]

    @pytest.mark.parametrize(
        "fields", [{"selected": True, "everywhere": True}, {"networks": True}, {"domains": True}]
    )
    def test_a_rule_without_its_files_is_refused(self, fields: dict[str, Any]) -> None:
        with pytest.raises(CascadeFormatError):
            ruleset(cascade_config(Rule(5, Action.BLOCK, **fields)), {}, ALL)

    def test_the_order_of_the_data_does_not_matter(self) -> None:
        rule = Rule(5, Action.BLOCK, selected=True, networks=True, domains=True)
        addresses = {IPv4Address("9.9.9.9"): 60, IPv4Address("1.1.1.1"): 90}
        there = RuleData((ANN, BOB), NETWORKS, DOMAINS, addresses)
        back = RuleData((BOB, ANN), NETWORKS[::-1], DOMAINS, dict(reversed(addresses.items())))

        texts = {ruleset(cascade_config(rule), {5: data}, ALL) for data in (there, back)}

        assert len(texts) == 1


class TestVerdicts:
    def test_direct_and_block(self) -> None:
        assert verdicts(Rule(5, Action.DIRECT, everywhere=True)) == ["goto directly"]
        assert verdicts(Rule(5, Action.BLOCK, everywhere=True)) == ["drop"]

    @pytest.mark.parametrize(
        ("rule", "working", "expected"),
        [
            (to_exits(A), {A}, [TO_A]),
            (to_exits(A), {B}, ["drop"]),
            (to_exits(A, on_failure=OnFailure.DIRECT), {B}, ["goto directly"]),
            (to_exits(A, B, on_failure=OnFailure.NEXT), {A, B}, [TO_A]),
            (to_exits(A, B, on_failure=OnFailure.NEXT), {B}, [TO_B]),
            (to_exits(A, B, on_failure=OnFailure.NEXT), {}, ["drop"]),
        ],
    )
    def test_a_failed_exit(self, rule: Rule, working: Collection[int], expected: list[str]) -> None:
        assert verdicts(rule, working) == expected

    def test_an_exit_turned_off_is_as_a_failed_one(self) -> None:
        off = cascade_config(to_exits(A), exits=(Exit(A, awg(), enabled=False),))

        assert block(ruleset(off, {}, ALL), "chain rule_5") == ["drop"]

    @pytest.mark.parametrize(
        ("rule", "udp"),
        [
            (to_exits(NO_UDP), "drop"),
            (to_exits(NO_UDP, on_failure=OnFailure.DIRECT), "goto directly"),
            (to_exits(NO_UDP, B, on_failure=OnFailure.NEXT), TO_B),
        ],
    )
    def test_udp_never_goes_to_a_proxy_without_it(self, rule: Rule, udp: str) -> None:
        assert verdicts(rule) == [f"meta l4proto udp {udp}", TO_NO_UDP]

    def test_balanced_clients_keep_their_exits(self) -> None:
        rule = to_exits(A, B, balance=True)
        data = {5: RuleData(shares={BOB: B, ANN: A})}
        text = ruleset(cascade_config(rule), data, ALL)

        assert block(text, "chain rule_5") == [
            "ct mark set ct mark . ip saddr map @shares_5 goto chosen",
            TO_A,
        ]
        assert block(text, "map shares_5") == [
            "type mark . ipv4_addr : mark",
            "elements = { 0x1 . 10.8.1.2 : 0x101,",
            "0x2 . 10.8.1.2 : 0x202 }",
        ]

    def test_a_share_of_a_failed_exit_is_dropped(self) -> None:
        rule = to_exits(A, B, balance=True)
        text = ruleset(cascade_config(rule), {5: RuleData(shares={BOB: B, ANN: A})}, {B})

        assert block(text, "map shares_5")[1:] == ["elements = { 0x2 . 10.8.1.2 : 0x202 }"]
        assert block(text, "chain rule_5")[-1] == TO_B

    def test_balanced_udp_has_shares_of_its_own(self) -> None:
        text = every_kind()

        assert block(text, "chain rule_4") == [
            "meta l4proto udp ct mark set ct mark . ip saddr map @udp_shares_4 goto chosen",
            f"meta l4proto udp {TO_A}",
            "ct mark set ct mark . ip saddr map @shares_4 goto chosen",
            TO_A,
        ]
        # Bob's exit has no UDP: his UDP is always on the first one that has it.
        assert block(text, "map udp_shares_4")[1:] == [
            "elements = { 0x1 . 10.8.1.2 : 0x101,",
            "0x2 . 10.8.1.2 : 0x102 }",
        ]

    @pytest.mark.parametrize(("newcomers", "way"), [(B, TO_B), (NO_UDP, TO_A), (None, TO_A)])
    def test_a_client_without_a_share_goes_to_the_exit_for_newcomers(
        self, newcomers: int | None, way: str
    ) -> None:
        # The third exit is not one of the rule.
        rule = to_exits(A, B, balance=True)

        assert verdicts(rule, newcomers=newcomers)[-1] == way

    def test_new_shares_do_not_load_the_networks_again(self) -> None:
        plain = Rule(1, Action.EXITS, (A,), networks=True)
        rule = Rule(4, Action.EXITS, (A, B), balance=True, networks=True)
        data = {
            1: RuleData(networks=NETWORKS),
            4: RuleData(networks=NETWORKS, shares={ANN: B}, newcomers=B),
        }

        assert rebalancing(cascade_config(plain, rule), data, ALL).splitlines() == [
            "flush chain ip lamnezia_cascade rule_4",
            "add rule ip lamnezia_cascade rule_4 "
            "ct mark set ct mark . ip saddr map @shares_4 goto chosen",
            f"add rule ip lamnezia_cascade rule_4 {TO_B}",
            "flush map ip lamnezia_cascade shares_4",
            "add element ip lamnezia_cascade shares_4 { 0x1 . 10.8.1.2 : 0x201 }",
        ]

    def test_the_new_shares_are_valid_after_the_rules(self) -> None:
        wanted = cascade_config(to_exits(A, NO_UDP, balance=True))
        data = {5: RuleData(shares={ANN: A, BOB: NO_UDP}, newcomers=NO_UDP)}
        empty = {5: RuleData()}

        check_ruleset(
            ruleset(wanted, empty, ALL, {NO_UDP})
            + rebalancing(wanted, data, ALL, {NO_UDP})
            + rebalancing(wanted, empty, ALL, {NO_UDP})
        )


class TestNoLeak:
    def test_only_direct_traffic_leaves_by_the_uplink(self) -> None:
        forward = block(every_kind(), "chain pass")

        assert forward[0] == "type filter hook forward priority filter; policy drop;"
        assert forward[2:] == [
            'iifname "lcx*" oifname "eth0" ct mark and 0xfffff00 != 0xfffff00 drop',
            'iifname "lcx*" accept',
            "ct state established,related accept",
        ]

    def test_nobody_connects_to_the_agent_itself(self) -> None:
        text = ruleset(cascade_config(), {}, ())

        assert block(text, "chain own") == [
            "type filter hook input priority filter; policy drop;",
            'iifname "lo" accept',
            "ct state established,related accept",
        ]

    def test_answers_match_their_entry_before_a_local_address(self) -> None:
        """An exit may give the agent the address a client of an entry has."""
        lines = policy_rules(cascade_config())
        order = [int(line.split()[3]) for line in lines if line.startswith("rule add")]
        local = int(lines[0].split()[3])

        assert lines[:2] == ("rule add pref 350 lookup local", "rule del pref 0")
        assert {"lcx" in line for line in lines if f"pref {max(order)} " in line} == {True}
        assert min(order) < local < max(order)

    def test_unreachable_comes_first_and_ends_every_table(self) -> None:
        lines = policy_rules(cascade_config(exits=(Exit(A, awg()),)))

        assert lines == (
            "rule add pref 350 lookup local",
            "rule del pref 0",
            "rule add pref 400 iif lcx1 unreachable",
            "rule add pref 400 iif lcx2 unreachable",
            "rule add pref 300 fwmark 0xfffff00/0xfffff00 lookup main",
            "route replace unreachable default metric 9999 table 7201",
            "rule add pref 200 fwmark 0x1/0xfffffff lookup 7201",
            "route replace unreachable default metric 9999 table 7202",
            "rule add pref 200 fwmark 0x2/0xfffffff lookup 7202",
            "route replace unreachable default metric 9999 table 10001",
            "rule add pref 300 fwmark 0x100/0xfffff00 lookup 10001",
        )

    def test_routes_of_an_entry_and_an_exit(self) -> None:
        assert (
            entry_route(config().entries[0])
            == "route replace 10.8.1.0/24 via 10.255.1.2 dev lcx1 table 7201"
        )
        assert exit_route(EXITS[2]) == "route replace default dev cs3 metric 1 table 10003"

    def test_the_mark_of_the_connections_of_an_exit(self) -> None:
        assert exit_mark(A) == 0x100


def test_no_exits_and_no_rules_is_a_valid_table() -> None:
    text = ruleset(cascade_config(exits=()), {}, ())

    assert 'oifname { "eth0" } masquerade' in text
    check_ruleset(text)


def test_every_kind_of_rule_passes_the_nft_syntax_check() -> None:
    check_ruleset(every_kind())


def test_the_ping_of_a_relay_goes_directly_before_any_rule() -> None:
    check = RelayCheck(1, IPv4Address("10.8.1.254"), IPv4Address("1.1.1.1"))
    wanted = config(
        exits=EXITS, rules=(Rule(1, Action.BLOCK, everywhere=True),), relay_checks=(check,)
    )

    text = ruleset(wanted, {}, ALL)

    steer = block(text, "chain steer")
    ping = (
        'iifname "lcx1" ip saddr 10.8.1.254 ip daddr 1.1.1.1 icmp type echo-request goto directly'
    )
    assert steer.index(ping) < steer.index("goto rule_1")
    check_ruleset(text)
