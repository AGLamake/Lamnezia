"""The resolver of the cascade: domain names, dnsmasq configs and the redirect of queries."""

from collections.abc import Collection, Mapping, Sequence
from ipaddress import IPv4Address
from typing import Any

import pytest

from agent_kit.tests.nft_check import check_ruleset
from amnezia_core.cascade import Action, CascadeConfig, OnFailure, Rule
from amnezia_core.cascade_dns import dnsmasq_configs, way
from amnezia_core.cascade_dns_nft import resolved_addresses
from amnezia_core.cascade_exits import Exit
from amnezia_core.cascade_files import Client, domains_text, parse_domains
from amnezia_core.cascade_nft import policy_rules, ruleset
from amnezia_core.cascade_rule_nft import RuleData
from amnezia_core.errors import CascadeFormatError
from amnezia_core.tests.test_cascade import awg, config, socks
from amnezia_core.tests.test_cascade_nft import block

A, B, NO_UDP = 1, 2, 3
EXITS = (Exit(A, awg()), Exit(B, awg()), Exit(NO_UDP, socks()))
ALL = (A, B, NO_UDP)
ANN = Client(1, IPv4Address("10.8.1.2"))


def cascade_config(*rules: Rule) -> CascadeConfig:
    return config(exits=EXITS, rules=rules)


def through(number: int, *exits: int, **fields: Any) -> Rule:
    fields.setdefault("domains", not fields.get("everywhere"))
    return Rule(number, Action.EXITS, exits, **fields)


def configs(
    rules: tuple[Rule, ...],
    domains: Mapping[int, Sequence[str]],
    working: Collection[int] = ALL,
    without_udp: Collection[int] = (NO_UDP,),
) -> dict[int, str]:
    return dnsmasq_configs(cascade_config(*rules), domains, working, without_udp)


class TestDomainNames:
    def test_names_are_checked_and_written_in_one_form(self) -> None:
        text = domains_text(["Example.COM.", "пример.рф", "example.com"])

        assert text == "example.com\nxn--e1afmkfd.xn--p1ai\n"
        assert parse_domains(text) == ("example.com", "xn--e1afmkfd.xn--p1ai")

    @pytest.mark.parametrize(
        "value",
        [
            "localhost",
            "1.2.3.4",
            "exa mple.com",
            "example.com/1.2.3.4",
            "example.com\nserver=6.6.6.6",
            "a#b.com",
            "{ drop }.com",
            "*.example.com",
            "-example.com",
            "a_b.example.com",
            "a" * 64 + ".com",
        ],
    )
    def test_what_could_change_a_config_is_refused(self, value: str) -> None:
        with pytest.raises(CascadeFormatError) as refused:
            domains_text([value])

        assert value not in str(refused.value)

    @pytest.mark.parametrize("text", ["", "\n", "example.com\nbad name\n"])
    def test_a_bad_file_is_refused_without_its_lines(self, text: str) -> None:
        with pytest.raises(CascadeFormatError, match="domain") as refused:
            parse_domains(text)

        assert "bad name" not in str(refused.value)


class TestResolverConfig:
    def test_no_rule_with_domains_needs_no_resolver(self) -> None:
        assert configs((through(1, A, everywhere=True),), {}) == {}

    def test_nothing_of_the_queries_is_logged_or_kept(self) -> None:
        rules = (through(1, A), through(2, B, everywhere=True))

        for text in configs(rules, {1: ("example.com",)}).values():
            lines = text.splitlines()
            assert "log-facility=/dev/null" in lines
            assert "cache-size=0" in lines
            assert not [
                line
                for line in lines
                if line.startswith(("log-queries", "log-debug", "log-dhcp", "conf-", "dumpfile"))
            ]

    def test_queries_for_a_domain_go_through_the_exit_of_its_rule(self) -> None:
        text = configs((through(1, B),), {1: ("example.com",)})[53]

        assert "server=/example.com/1.1.1.1@198.18.0.2" in text.splitlines()
        assert "nftset=/example.com/4#ip#lamnezia_cascade#names_1" in text.splitlines()
        # Everything else goes straight out.
        assert "server=1.1.1.1" in text.splitlines()

    def test_a_subdomain_fills_the_sets_of_the_rules_above_it_too(self) -> None:
        rules = (through(1, A), through(2, B))
        domains = {1: ("video.example.com",), 2: ("example.com",)}

        lines = configs(rules, domains)[53].splitlines()

        assert (
            "nftset=/video.example.com/4#ip#lamnezia_cascade#names_1,"
            "4#ip#lamnezia_cascade#names_2" in lines
        )
        assert "nftset=/example.com/4#ip#lamnezia_cascade#names_2" in lines
        assert "server=/video.example.com/1.1.1.1@198.18.0.1" in lines

    def test_clients_of_an_all_traffic_rule_get_a_resolver_of_its_way(self) -> None:
        rules = (through(1, A), through(2, B, everywhere=True, selected=True))

        found = configs(rules, {1: ("example.com",)})

        assert set(found) == {53, 5302}
        assert "server=1.0.0.1@198.18.0.2" in found[5302].splitlines()
        assert "server=/example.com/1.0.0.1@198.18.0.1" in found[5302].splitlines()

    @pytest.mark.parametrize(
        ("rule", "working", "expected"),
        [
            (through(1, A), ALL, A),
            (through(1, A), (), A),
            (through(1, A, on_failure=OnFailure.DIRECT), (), 0),
            (through(1, A, B, on_failure=OnFailure.NEXT), (B,), B),
            # DNS needs UDP, which this exit does not carry.
            (through(1, NO_UDP), ALL, 0),
            (Rule(1, Action.BLOCK, domains=True), ALL, 0),
        ],
    )
    def test_the_way_of_the_queries_follows_the_rule(
        self, rule: Rule, working: tuple[int, ...], expected: int
    ) -> None:
        assert way(cascade_config(rule), rule, working, (NO_UDP,)) == expected


def resolving_table(*rules: Rule, working: Collection[int] = ALL) -> str:
    data = {
        rule.number: RuleData(
            clients=(ANN,) if rule.selected else None,
            domains=("example.com",) if rule.domains else (),
            addresses={IPv4Address("9.9.9.9"): 100} if rule.domains else {},
        )
        for rule in rules
    }
    return ruleset(cascade_config(*rules), data, working, resolving=True)


class TestRedirect:
    def test_only_clients_of_domain_rules_are_redirected(self) -> None:
        text = resolving_table(through(1, A, selected=True))

        assert block(text, "chain dns")[1:] == [
            'iifname "lcx*" ct mark . ip saddr @clients_1 udp dport 53 goto dns_way',
            'iifname "lcx*" ct mark . ip saddr @clients_1 tcp dport 53 goto dns_way',
        ]
        assert block(text, "chain dns_way") == [
            "udp dport 53 redirect to :53",
            "tcp dport 53 redirect to :53",
        ]

    def test_a_query_takes_no_exit_and_its_answer_goes_back_to_the_entry(self) -> None:
        text = resolving_table(through(1, A))
        steer = block(text, "chain steer")

        assert steer.index("udp dport 53 accept") < steer.index("ip daddr @names_1 goto rule_1")
        assert block(text, "chain dns_back")[-1] == (
            "ct mark and 0xff != 0x0 meta mark set ct mark and 0xff"
        )
        assert 'iifname "lcx*" ct status dnat accept' in block(text, "chain own")

    def test_the_way_of_a_client_is_that_of_its_first_all_traffic_rule(self) -> None:
        text = resolving_table(
            through(1, B, everywhere=True, selected=True),
            through(2, A),
            through(3, A, everywhere=True),
        )

        assert block(text, "chain dns_way") == [
            "ct mark . ip saddr @clients_1 udp dport 53 redirect to :5302",
            "ct mark . ip saddr @clients_1 tcp dport 53 redirect to :5302",
            "udp dport 53 redirect to :5301",
            "tcp dport 53 redirect to :5301",
        ]

    def test_without_the_resolver_the_queries_stay_where_the_clients_send_them(self) -> None:
        rule = through(1, A)
        data = {1: RuleData(domains=("example.com",))}

        text = ruleset(cascade_config(rule), data, ALL)

        assert "dport 53" not in text
        assert "dnat" not in text
        assert "set names_1" in text

    def test_resolved_addresses_keep_the_time_they_have_left(self) -> None:
        text = resolving_table(through(1, A))

        assert block(text, "set names_1") == [
            "type ipv4_addr",
            "flags timeout",
            "timeout 24h",
            "elements = { 9.9.9.9 timeout 100s }",
        ]

    def test_queries_leave_through_an_exit_by_their_source_address(self) -> None:
        lines = policy_rules(cascade_config(through(1, B)))

        assert "addr add 198.18.0.2/32 dev lo" in lines
        assert "rule add pref 300 from 198.18.0.2 lookup 10002" in lines
        assert not [line for line in policy_rules(cascade_config()) if "198.18." in line]

    def test_the_table_passes_the_nft_syntax_check(self) -> None:
        check_ruleset(
            resolving_table(
                Rule(1, Action.BLOCK, domains=True),
                through(2, B, everywhere=True, selected=True),
                through(3, A, selected=True),
                through(4, A, everywhere=True),
            )
        )


def test_the_addresses_of_a_set_are_read_with_their_time_left() -> None:
    answer = {
        "nftables": [
            {"metainfo": {}},
            {"set": {"elem": [{"elem": {"val": "9.9.9.9", "timeout": 86400, "expires": 5}}]}},
        ]
    }

    assert resolved_addresses(answer) == {IPv4Address("9.9.9.9"): 5}
    assert resolved_addresses([]) == {}
