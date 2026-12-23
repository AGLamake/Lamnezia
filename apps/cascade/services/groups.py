"""The cascade on the servers of a server group: whose keys a member holds, the split routing
and the checks of the relay of the group."""

from collections.abc import Collection, Iterable, Iterator, Mapping
from ipaddress import IPv4Address

from amnezia_core.cascade import RelayCheck
from amnezia_core.relay import DEFAULT_UPLINK_CHECK
from apps.cascade.models import CascadeRule, RuleAudience
from apps.groups.models import GroupMember, GroupRouting, ServerGroup
from apps.groups.services.addressing import key_sources
from apps.protocols.models import ProtocolInstance
from apps.relays.models import PeerRole, ServicePeer
from apps.relays.services.routing import split_blockers


def held_sources(instances: Iterable[ProtocolInstance]) -> dict[str, ProtocolInstance]:
    """The source of the keys each instance holds -> the instance.

    A member of a group holds the keys issued on the leading server.
    """
    leaders = key_sources()
    return {leaders.get(instance.source, instance.source): instance for instance in instances}


def holders(sources: Collection[str]) -> set[int]:
    """The instances that hold the keys of these sources: their own and the group members."""
    found = set(sources)
    found |= {member for member, leader in key_sources().items() if leader in found}
    return {pk for pk in map(ProtocolInstance.pk_of, found) if pk is not None}


def split_group(server_id: int) -> ServerGroup | None:
    """The split group a protocol of the server is in; rules for keys and plans do not work
    there, as the server sees every client as the uplink of the relay."""
    return ServerGroup.objects.filter(
        routing=GroupRouting.SPLIT, members__instance__server=server_id
    ).first()


def relay_checks(entries: Mapping[int, int]) -> tuple[RelayCheck, ...]:
    """The pings of the relays through the entries, given as the instance of each entry number."""
    members = GroupMember.objects.filter(
        instance_id__in=entries.values(), group__relay__isnull=False
    )
    groups = dict(members.values_list("instance_id", "group_id"))
    uplinks = ServicePeer.objects.filter(group_id__in=groups.values(), role=PeerRole.UPLINK)
    addresses = dict(uplinks.values_list("group_id", "address"))
    return tuple(
        RelayCheck(number, IPv4Address(addresses[groups[instance]]), DEFAULT_UPLINK_CHECK)
        for number, instance in sorted(entries.items())
        if groups.get(instance) in addresses
    )


@split_blockers.register
def groups_with_chosen_clients() -> Iterator[tuple[int, str]]:
    """Members with a rule for keys or a plan: their group cannot be split."""
    chosen = CascadeRule.objects.exclude(audience=RuleAudience.ALL)
    members = GroupMember.objects.filter(instance__server__cascade_rules__in=chosen)
    yield from members.values_list("group_id", "instance__server__name").distinct()
