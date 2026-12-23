"""The files the agent of a server should have, made from its protocols, exits,
rules, their clients and network lists."""

import json
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from ipaddress import IPv4Network

from django.db.models import QuerySet
from django.utils.crypto import salted_hmac

from amnezia_core.cascade import CascadeConfig, Entry
from amnezia_core.cascade_files import (
    clients_file,
    clients_text,
    domains_file,
    domains_text,
    networks_file,
    networks_text,
)
from amnezia_core.containers import WG_CONTAINERS
from apps.cascade.errors import CascadeError, CascadeErrorCode
from apps.cascade.models import CascadeRule, Exit
from apps.cascade.services import guard_scripts
from apps.cascade.services.clients import clients_of
from apps.cascade.services.groups import held_sources, relay_checks
from apps.cascade.services.image import agent_digest
from apps.protocols.models import ProtocolInstance
from apps.servers.models import Server

CONFIG_FILE = "config.json"

# The number of an entry never changes: the marks of open connections and the links hold it.
ENTRY_NUMBERS = {"amnezia-awg2": 1, "amnezia-awg": 2, "amnezia-wireguard": 3}


@dataclass(frozen=True)
class CascadePlan:
    """The config and the rule files of one server by name; the config holds secrets."""

    config: CascadeConfig
    rule_files: Mapping[str, bytes] = field(default_factory=dict)

    @classmethod
    def of(cls, server: Server) -> "CascadePlan":
        """What the panel has now; CascadeError BAD_CONFIG names what the agent would not take."""
        rules = list(
            CascadeRule.objects.filter(server=server)
            .order_by("position", "pk")
            .prefetch_related("steps", "lists")
        )
        found = Exit.objects.filter(rules__in=rules).select_related("instance__server")
        exits = found.distinct().order_by("pk")
        instances = {ENTRY_NUMBERS[item.container]: item.pk for item in entry_instances(server)}
        try:
            config = CascadeConfig(
                relay_checks=relay_checks(instances),
                entries=entries(server),
                exits=tuple(way.to_core_for(server.pk) for way in exits),
                rules=tuple(rule.to_core() for rule in rules),
            )
            files = _rule_files(server, rules)
        except ValueError as error:  # CascadeFormatError is one too; neither quotes a secret
            raise CascadeError(CascadeErrorCode.BAD_CONFIG, str(error)) from error
        return cls(config, files)

    @property
    def files(self) -> dict[str, bytes]:
        return {**self.rule_files, CONFIG_FILE: self.config.to_json().encode()}

    @property
    def digest(self) -> str:
        """Changes with the files, the agent and the guard of the panel, so a new release reaches
        the server too. Keyed, as the config has passwords short enough to guess from a hash."""
        files = {name: data.decode() for name, data in self.files.items()}
        content = json.dumps([files, agent_digest(), guard_scripts.FILES], sort_keys=True)
        return salted_hmac("cascade.plan", content, algorithm="sha256").hexdigest()


def _rule_files(server: Server, rules: Iterable[CascadeRule]) -> dict[str, bytes]:
    numbers = {
        source: ENTRY_NUMBERS[instance.container]
        for source, instance in held_sources(entry_instances(server)).items()
    }
    files = {}
    for rule in rules:
        if rule.selected:
            files[clients_file(rule.pk)] = clients_text(clients_of(rule, numbers)).encode()
        if rule.by_networks:
            files[networks_file(rule.pk)] = networks_text(rule.all_networks).encode()
        if not rule.everywhere and rule.domains:
            files[domains_file(rule.pk)] = domains_text(rule.domains).encode()
    return files


def entry_instances(server: Server) -> QuerySet[ProtocolInstance]:
    """The containers of the server that are entries of its cascade."""
    return ProtocolInstance.objects.filter(
        server=server, container__in=ENTRY_NUMBERS, container_removed_at__isnull=True
    )


def entries(server: Server) -> tuple[Entry, ...]:
    """The WireGuard family containers of the server the panel manages."""
    found = (
        Entry(
            number=ENTRY_NUMBERS[instance.container],
            container=instance.container,
            interface=WG_CONTAINERS[instance.container].interface,
            subnet=IPv4Network(instance.subnet),
        )
        for instance in entry_instances(server)
    )
    return tuple(sorted(found, key=lambda entry: entry.number))
