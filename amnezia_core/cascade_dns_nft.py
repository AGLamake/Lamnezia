"""The nftables part of the cascade resolver: whose DNS queries go to it, and its sets.

Only the clients who have a domain rule are redirected, whatever server they ask. A client that
asks over HTTPS or TLS, or has AmneziaDNS, goes past: its domains are not seen.
"""

from collections.abc import Collection, Sequence
from ipaddress import IPv4Address
from typing import Any

from amnezia_core.cascade import CascadeConfig
from amnezia_core.cascade_dns import DIRECT, DNS_PORT, general_ways, port
from amnezia_core.cascade_rule_nft import RulePart, chain

_FROM_CLIENTS = 'iifname "lcx*" '
_PROTOCOLS = ("udp", "tcp")


def passing(config: CascadeConfig, parts: Sequence[RulePart]) -> list[str]:
    """The lines of the steer chain that let the redirected queries through to the resolver: a
    query with the mark of an exit would leave through it instead."""
    return [
        f"{who}{protocol} dport {DNS_PORT} accept"
        for who in _askers(config, parts)
        for protocol in _PROTOCOLS
    ]


def redirect_chains(
    config: CascadeConfig,
    parts: Sequence[RulePart],
    working: Collection[int],
    without_udp: Collection[int],
    entry_mask: int,
) -> list[str]:
    """The redirect to the resolver of the client's way, the way in for the redirected queries
    and the way back for the answers, by the entry of the client."""
    named = {rule.number: part for rule, part in zip(config.rules, parts, strict=True)}
    ways = [
        (named[rule.number].who(), found)
        for rule, found in general_ways(config, working, without_udp)
    ]
    if not ways or ways[-1][0]:
        ways.append(("", DIRECT))
    intercept = [
        f"{_FROM_CLIENTS}{who}{protocol} dport {DNS_PORT} goto dns_way"
        for who in _askers(config, parts)
        for protocol in _PROTOCOLS
    ]
    lookup = [
        f"{who}{protocol} dport {DNS_PORT} redirect to :{port(found)}"
        for who, found in ways
        for protocol in _PROTOCOLS
    ]
    return [
        *chain("dns_way", lookup),
        *chain("dns", intercept, "nat hook prerouting priority dstnat"),
        *chain(
            "dns_back",
            [f"ct mark and {entry_mask:#x} != 0x0 meta mark set ct mark and {entry_mask:#x}"],
            "route hook output priority mangle",
        ),
    ]


def _askers(config: CascadeConfig, parts: Sequence[RulePart]) -> list[str]:
    """The matches of the clients of the domain rules; one empty match when that is everyone."""
    found = [part.who() for rule, part in zip(config.rules, parts, strict=True) if rule.domains]
    return [""] if "" in found else found


def resolved_addresses(answer: Any) -> dict[IPv4Address, int]:
    """The addresses of `nft -j list set` with the seconds each has left; empty when there is
    no such set."""
    items = answer.get("nftables", ()) if isinstance(answer, dict) else ()
    found = {}
    for item in items:
        for element in item.get("set", {}).get("elem", ()):
            value = element["elem"]
            found[IPv4Address(value["val"])] = int(value.get("expires", value.get("timeout", 0)))
    return found
