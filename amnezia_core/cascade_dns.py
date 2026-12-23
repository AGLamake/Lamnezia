"""The resolver of a cascade: dnsmasq configs which fill the nftables sets of domain rules.

The agent runs one dnsmasq for every way the queries of the clients take: straight out, or
through an exit. It listens for the redirected queries of the clients who have a domain rule,
and puts the addresses it answers with into the sets of the rules. It keeps no log and no
cache: the names the clients ask for are the resources they visit.

The queries for the domains of a rule go the way of the traffic of that rule. A query leaves
through an exit when it is sent from the source address of that exit (`policy_rules`).
"""

from collections.abc import Collection, Mapping, Sequence
from ipaddress import IPv4Address

from amnezia_core.cascade import Action, CascadeConfig, OnFailure, Rule
from amnezia_core.cascade_rule_nft import TABLE, names_set
from amnezia_core.errors import CascadeFormatError

DNS_PORT = 53
# The way past the exits.
DIRECT = 0
UPSTREAMS = ("1.1.1.1", "1.0.0.1")
# The resolver of a way through an exit listens on this port plus the number of the exit.
_WAY_PORT = 5300
_LAST_PORT = 65535
# Addresses of the benchmark network, which nothing else uses, for the queries through exits.
_SOURCES = IPv4Address("198.18.0.0")


def resolves(config: CascadeConfig) -> bool:
    """Whether some rule has domains, so the clients need the resolver."""
    return any(rule.domains for rule in config.rules)


def source(exit_number: int) -> IPv4Address:
    """The address the queries through the exit are sent from."""
    return _SOURCES + exit_number


def port(way: int) -> int:
    """Where the resolver of the way listens."""
    found = _WAY_PORT + way if way else DNS_PORT
    if found > _LAST_PORT:
        raise CascadeFormatError(f"Exit {way} has too high a number for its resolver.")
    return found


def way(
    config: CascadeConfig, rule: Rule, working: Collection[int], without_udp: Collection[int]
) -> int:
    """The exit the queries of a rule go through, or DIRECT.

    As the traffic: the first working exit, or with none of them straight out if the rule says
    so and into the failed exit otherwise. DNS needs UDP: when the working exits of a rule do
    not carry it, the queries go straight out.
    """
    if rule.action is not Action.EXITS:
        return DIRECT
    enabled = {found.number for found in config.exits if found.enabled}
    alive = [number for number in rule.exits if number in enabled and number in working]
    for number in alive:
        if number not in without_udp:
            return number
    if alive or rule.on_failure is OnFailure.DIRECT:
        return DIRECT
    return rule.exits[0]


def general_ways(
    config: CascadeConfig, working: Collection[int], without_udp: Collection[int]
) -> list[tuple[Rule, int]]:
    """The ways of the queries for all other names, by the rules that take all traffic: the
    first of them a client matches decides. With no rule for everyone the rest go DIRECT."""
    found = []
    for rule in config.rules:
        if rule.everywhere:
            found.append((rule, way(config, rule, working, without_udp)))
            if not rule.selected:
                break
    return found


def dnsmasq_configs(
    config: CascadeConfig,
    domains: Mapping[int, Sequence[str]],
    working: Collection[int],
    without_udp: Collection[int] = (),
) -> dict[int, str]:
    """The config of every resolver by its port; none when no rule has domains. `domains` are
    those of each rule with them, already checked (`cascade_files.parse_domains`)."""
    if not resolves(config):
        return {}
    ways = {DIRECT, *(found for _rule, found in general_ways(config, working, without_udp))}
    lines = _domain_lines(config, domains, working, without_udp)
    return {port(found): _config(found, lines) for found in sorted(ways)}


def _config(general: int, domain_lines: Sequence[str]) -> str:
    lines = [
        f"port={port(general)}",
        "keep-in-foreground",
        f"pid-file=/run/dnsmasq-{port(general)}.pid",
        # Nothing of the queries is written anywhere, and nothing is kept in memory.
        "log-facility=/dev/null",
        "cache-size=0",
        "no-resolv",
        "no-hosts",
        "no-poll",
        # Never answers on the uplink; the input chain of the table closes it too.
        "except-interface=eth0",
        "dns-forward-max=1000",
        *(f"server={upstream}" for upstream in _upstreams(general)),
        *domain_lines,
    ]
    return "\n".join(lines) + "\n"


def _upstreams(found: int) -> list[str]:
    return [f"{upstream}@{source(found)}" if found else upstream for upstream in UPSTREAMS]


def _domain_lines(
    config: CascadeConfig,
    domains: Mapping[int, Sequence[str]],
    working: Collection[int],
    without_udp: Collection[int],
) -> list[str]:
    """For each domain the upstreams of the first rule that has it and the sets of all that
    do. dnsmasq takes the longest match only, so a subdomain also gets the rules above it."""
    owners: dict[str, list[Rule]] = {}
    for rule in config.rules:
        for name in domains.get(rule.number, ()) if rule.domains else ():
            owners.setdefault(name, []).append(rule)
    order = {rule.number: place for place, rule in enumerate(config.rules)}
    lines = []
    for name in sorted(owners):
        labels = name.split(".")
        found = {
            rule.number: rule
            for start in range(len(labels) - 1)
            for rule in owners.get(".".join(labels[start:]), ())
        }
        rules = sorted(found.values(), key=lambda rule: order[rule.number])
        chosen = way(config, rules[0], working, without_udp)
        lines += [f"server=/{name}/{upstream}" for upstream in _upstreams(chosen)]
        sets = ",".join(f"4#ip#{TABLE}#{names_set(rule.number)}" for rule in rules)
        lines.append(f"nftset=/{name}/{sets}")
    return lines
