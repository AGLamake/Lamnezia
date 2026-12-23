"""Files of a cascade rule in the agent folder: its clients, networks and domains."""

from collections.abc import Iterable
from dataclasses import dataclass
from ipaddress import IPv4Address, IPv4Network, collapse_addresses

from amnezia_core.domain_names import domain_name
from amnezia_core.errors import CascadeFormatError


def clients_file(rule: int) -> str:
    return f"clients-{rule}.txt"


def networks_file(rule: int) -> str:
    return f"networks-{rule}.txt"


def domains_file(rule: int) -> str:
    """The file has one domain name per line."""
    return f"domains-{rule}.txt"


def domains_text(domains: Iterable[str]) -> str:
    """One name per line, checked and sorted; an empty list is an error, as for networks."""
    names = sorted({_name(value) for value in domains})
    if not names:
        raise CascadeFormatError("The domains of a rule must not be empty.")
    return "".join(f"{name}\n" for name in names)


def parse_domains(text: str) -> tuple[str, ...]:
    """The domains of a rule, checked again: they go into the config of the resolver."""
    lines = (line.strip() for line in text.splitlines())
    names = {_name(line) for line in lines if line}
    if not names:
        raise CascadeFormatError("The domains of a rule must not be empty.")
    return tuple(sorted(names))


def _name(value: str) -> str:
    try:
        return domain_name(value)
    except ValueError as error:
        # Without the name: errors of the agent go to its log and state.
        raise CascadeFormatError("A line is not a domain name.") from error


@dataclass(frozen=True, order=True)
class Client:
    """A key as the agent sees it: the entry it connects to and its tunnel address."""

    entry: int
    address: IPv4Address


def clients_text(clients: Iterable[Client]) -> str:
    """One client per line, `<entry> <address>`, sorted: the same clients give the same file."""
    return "".join(f"{client.entry} {client.address}\n" for client in sorted(set(clients)))


def parse_clients(text: str) -> tuple[Client, ...]:
    """The clients of a rule; an empty file is a rule whose last key is gone."""
    clients = set()
    for number, line in enumerate(text.splitlines(), start=1):
        try:
            entry, address = line.split()
            clients.add(Client(int(entry), IPv4Address(address)))
        except ValueError as error:
            raise CascadeFormatError(f"Line {number} is not an entry and an address.") from error
    return tuple(sorted(clients))


def networks_text(networks: Iterable[IPv4Network]) -> str:
    """One network per line, merged, as `agent_kit.nft.parse_networks` reads it.

    An empty list is an error: a rule without its networks would let their traffic past it.
    """
    merged = list(collapse_addresses(networks))
    if not merged:
        raise CascadeFormatError("The networks of a rule must not be empty.")
    return "".join(f"{network}\n" for network in merged)
