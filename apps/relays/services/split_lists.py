"""The network list of a split group: its sources, its mode and the files for the relay.

The sources are shared network lists the panel keeps fresh (apps/netlists). The relay gets the
merged list of a group and its own domains as files next to the clone peers; the relay itself
never downloads lists. A changed list asks for a relay sync, and the administrators hear once a
day of a source that has not been updated.

The list mode of a group says what its list holds: the networks sent straight out (blacklist)
or the only ones sent abroad (whitelist). A list chosen for one mode sends the wrong traffic in
the other, so a change of the mode turns the sources of the group off.
"""

from dataclasses import dataclass
from ipaddress import IPv4Network
from typing import Any

from django.db import transaction
from django.db.models import QuerySet

from amnezia_core.relay import DomainList, domains_file, networks_file
from amnezia_core.relay import NetworkList as ListFile
from amnezia_core.split_lists import Direction, ListMode, Target, listed_networks
from apps.accounts.models import User
from apps.audit.services import journal as audit
from apps.groups.models import GroupListMode, ServerGroup
from apps.netlists.models import RIPE_DELEGATIONS_URL, ListFormat, NetworkList
from apps.netlists.services.consumers import ListConsumer, StaleList, register
from apps.netlists.services.lists import list_at
from apps.notifications.events import Event
from apps.notifications.services.delivery import emit
from apps.relays.models import SplitSource
from apps.relays.receivers import request_sync

LIST_MODE_ACTION = "relays.split_list_mode"


def add_default_source(group: ServerGroup) -> SplitSource | None:
    """The RIPE NCC delegations to Russia for a blacklist group that has no source yet; a
    whitelist has no default."""
    if group.list_mode != GroupListMode.EXCLUDE or group.split_sources.exists():
        return None
    return add_source(group, RIPE_DELEGATIONS_URL, ListFormat.RIPE)


def add_source(group: ServerGroup, url: str, list_format: ListFormat) -> SplitSource:
    with transaction.atomic():
        network_list = list_at(url, list_format)
        return SplitSource.objects.create(group=group, network_list=network_list)


def change_list_mode(
    group: ServerGroup, mode: GroupListMode, *, user: User, ip: str | None = None
) -> int:
    """Give the group another list mode and turn its sources off; the number turned off.

    Saving the group asks for a relay sync, which writes the new mode and list. The own entries
    stay: their direction means the same in both modes.
    """
    with transaction.atomic():
        group = ServerGroup.objects.select_for_update().get(pk=group.pk)
        if group.list_mode == mode:
            return 0
        turned_off = group.split_sources.filter(enabled=True).update(enabled=False)
        group.list_mode = mode
        group.save(update_fields=["list_mode"])
        data = {"list_mode": str(mode), "sources_off": turned_off}
        audit.log(LIST_MODE_ACTION, actor=user, target=group, data=data, ip=ip)
    return turned_off


@dataclass(frozen=True)
class GroupList:
    """What the relay routes for a split group: the networks of its list mode, merged from the
    enabled sources and the own networks, and the own domains the agent resolves."""

    networks: tuple[IPv4Network, ...]
    domains: DomainList

    @classmethod
    def of(cls, group: ServerGroup) -> "GroupList":
        sources = [
            network
            for source in group.split_sources.filter(enabled=True).select_related("network_list")
            for network in source.network_list.stored
        ]
        networks: dict[str, list[IPv4Network]] = {Direction.LOCAL: [], Direction.ABROAD: []}
        domains: dict[str, list[str]] = {Direction.LOCAL: [], Direction.ABROAD: []}
        for entry in group.split_entries.all():
            target = Target.parse(entry.value)
            if target.network is not None:
                networks[entry.direction].append(target.network)
            else:
                domains[entry.direction].append(target.domain)
        mode = ListMode(group.list_mode)
        merged = listed_networks(
            mode, sources, networks[Direction.LOCAL], networks[Direction.ABROAD]
        )
        local, abroad = domains[Direction.LOCAL], domains[Direction.ABROAD]
        return cls(merged, DomainList(tuple(sorted(local)), tuple(sorted(abroad))))

    def files(self, port: int) -> dict[str, str]:
        """The list files of the group's port; a group without a list or domains has none. The
        agent then sends everything but the private networks over the uplink in the blacklist
        mode, and everything straight out in the whitelist mode."""
        files = {}
        if self.networks:
            files[networks_file(port)] = ListFile(self.networks).to_text()
        if self.domains:
            files[domains_file(port)] = self.domains.to_text()
        return files


class SplitGroups(ListConsumer):
    """The split groups as users of the network lists."""

    def needed(self) -> QuerySet[Any, int]:
        return SplitSource.objects.filter(enabled=True).values_list("network_list", flat=True)

    def changed(self, network_list: NetworkList) -> None:
        sources = network_list.split_sources.filter(enabled=True)
        request_sync(sources.values_list("group__relay_id", flat=True))

    def stale(self, stale: StaleList) -> None:
        """Once a day for each group."""
        sources = stale.network_list.split_sources.filter(enabled=True)
        for source in sources.select_related("group"):
            data = {
                "group": source.group.name,
                "source": stale.network_list.origin,
                "days": stale.days,
                "error": stale.error,
            }
            emit(Event.SPLIT_LIST_STALE, data, key=f"split_list_stale:{source.pk}:{stale.today}")


register("relays", SplitGroups())
