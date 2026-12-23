"""The files of the rules in the agent folder, read again when they change."""

from collections.abc import Callable, Iterable
from ipaddress import IPv4Network
from pathlib import Path

from agent_kit.files import ChangedFiles
from agent_kit.nft import parse_networks
from amnezia_core.cascade import Rule
from amnezia_core.cascade_files import (
    Client,
    clients_file,
    domains_file,
    networks_file,
    parse_clients,
    parse_domains,
)
from amnezia_core.cascade_rule_nft import RuleData
from amnezia_core.errors import CascadeFormatError


class RuleFiles:
    """The clients, the networks and the domains of the rules. A file that is missing or cannot
    be read keeps what the agent has of it; `error` names it."""

    def __init__(self, folder: Path) -> None:
        self._folder = folder
        self._files = ChangedFiles(folder)
        self._clients: dict[str, tuple[Client, ...]] = {}
        self._networks: dict[str, tuple[IPv4Network, ...]] = {}
        self._domains: dict[str, tuple[str, ...]] = {}
        self._errors: dict[str, str] = {}

    @property
    def error(self) -> str:
        return "; ".join(self._errors.values())

    def refresh(self, rules: Iterable[Rule]) -> bool:
        """Read the changed files of the rules; True if there were any."""
        readers: dict[str, Callable[[str], None]] = {}
        for rule in rules:
            if rule.selected:
                readers[clients_file(rule.number)] = self._read_clients
            if rule.networks:
                readers[networks_file(rule.number)] = self._read_networks
            if rule.domains:
                readers[domains_file(rule.number)] = self._read_domains
        changed = [name for name in readers if self._files.changed(name)]
        self._errors = {name: text for name, text in self._errors.items() if name in readers}
        for name in changed:
            self._errors.pop(name, None)
            try:
                readers[name](name)
            except (OSError, ValueError, CascadeFormatError) as error:
                self._errors[name] = f"{name}: {type(error).__name__}"
        return bool(changed)

    def data(self, rules: Iterable[Rule]) -> dict[int, RuleData]:
        return {
            rule.number: RuleData(
                clients=self._clients.get(clients_file(rule.number)),
                networks=self._networks.get(networks_file(rule.number), ()),
                domains=self._domains.get(domains_file(rule.number), ()),
            )
            for rule in rules
        }

    def _read_clients(self, name: str) -> None:
        self._clients[name] = parse_clients(self._text(name))

    def _read_networks(self, name: str) -> None:
        self._networks[name] = tuple(map(IPv4Network, parse_networks(self._text(name))))

    def _read_domains(self, name: str) -> None:
        self._domains[name] = parse_domains(self._text(name))

    def _text(self, name: str) -> str:
        return (self._folder / name).read_text(encoding="utf-8")
