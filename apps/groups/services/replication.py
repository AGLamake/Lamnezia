"""Key changes reaching every member of a group, lagging members and their catch-up.

docs/FALLBACK.md section 6: a change goes to the members that answer; one that does not is
marked lagging, left out of the relay backends and caught up by a periodic operation. A member
whose peers or clients drift from the leading server (edited in the Amnezia app or by hand)
lags too: the catch-up gives it the group files back, and the keys of the panel stay as they are.
"""

import logging
from collections.abc import Iterable, Sequence
from functools import partial
from itertools import groupby
from operator import attrgetter

from django.db.models import QuerySet

from amnezia_core.awg_backup import AwgServerFiles
from amnezia_core.awg_group import AwgGroupIdentity, Divergence, Mismatch
from amnezia_core.errors import AmneziaFormatError
from apps.accounts.models import User
from apps.backups.services.snapshot import read_awg_files
from apps.groups.models import GroupMember, LagReason, MemberQuerySet, MemberState, ServerGroup
from apps.keys.services.replicas import GroupServer, key_groups
from apps.operations.models import Operation, OperationStatus
from apps.operations.services.launcher import launch
from apps.protocols.models import ProtocolInstance
from apps.servers.services.connection import connect
from apps.ssh.errors import SshError

logger = logging.getLogger(__name__)

CATCH_UP_KIND = "groups.catch_up"


def backends(group: ServerGroup) -> list[GroupMember]:
    """Members the relay sends clients to, in its order; a lagging one waits for its catch-up,
    one in quarantine for its end (services/quarantine.py)."""
    return list(_up_to_date(group.pk).filter(quarantine=None))


def up_to_date(group: ServerGroup) -> list[GroupMember]:
    """Members that have every change of the group, the leading one first, quarantine or not."""
    return list(_up_to_date(group.pk))


def _up_to_date(group_id: int) -> MemberQuerySet:
    return (
        GroupMember.objects.filter(group_id=group_id, state=MemberState.MEMBER, lagging_since=None)
        .select_related("instance__server")
        .order_by("-leading", "priority", "pk")
    )


class GroupReplicas:
    """The `KeyGroup` of keys issued on the leading server of a group."""

    def __init__(self, group_id: int) -> None:
        self._group_id = group_id
        self._servers: dict[GroupServer, int] = {}

    def members(self) -> Sequence[GroupServer]:
        """Members up to date now; those left out are checked again in `finish`."""
        self._servers = {
            GroupServer(str(member.instance.server), partial(connect, member.instance.server)): (
                member.pk
            )
            for member in _up_to_date(self._group_id)
        }
        return list(self._servers)

    def fall_behind(self, server: GroupServer) -> None:
        GroupMember.objects.filter(pk=self._servers[server]).fall_behind(LagReason.UNREACHABLE)

    def finish(self) -> None:
        """A member that joined or caught up during the change may lack it: it lags."""
        missed = _up_to_date(self._group_id).exclude(pk__in=self._servers.values())
        missed.fall_behind(LagReason.MISSED)


@key_groups.register
def group_of(source: str) -> GroupReplicas | None:
    """The group whose leading server issues the keys of `source`; None for a standalone one."""
    group_id = _led_group(source)
    return None if group_id is None else GroupReplicas(group_id)


def replica_instances(source: str) -> list[int]:
    """Instances of the up-to-date members that clone the leading server of `source`."""
    group_id = _led_group(source)
    if group_id is None:
        return []
    replicas = _up_to_date(group_id).filter(leading=False)
    return list(replicas.values_list("instance_id", flat=True))


def _led_group(source: str) -> int | None:
    instance_id = ProtocolInstance.pk_of(source)
    if instance_id is None:
        return None
    return (
        GroupMember.objects.filter(instance_id=instance_id, leading=True)
        .values_list("group_id", flat=True)
        .first()
    )


def check_replicas() -> None:
    """Mark lagging every up-to-date member whose peers or clients differ from the leader's.

    Only the servers are read: the drift of a member is never recorded and changes no key of
    the panel. A group whose leading server does not answer and a member that does not answer
    are left as they are.
    """
    leaders = {
        member.group_id: member
        for member in GroupMember.objects.filter(leading=True).select_related("instance__server")
    }
    replicas = (
        GroupMember.objects.filter(state=MemberState.MEMBER, lagging_since=None, leading=False)
        .select_related("instance__server")
        .order_by("group_id", "pk")
    )
    for group_id, members in groupby(replicas, key=attrgetter("group_id")):
        leader = leaders.get(group_id)
        files = None if leader is None else _read_files(leader)
        if files is None:
            continue
        identity = AwgGroupIdentity(files)
        for member in members:
            current = _read_files(member)
            if current is not None and _key_divergences(identity.compare(current)):
                logger.info("group member %s differs from its leading server", member.pk)
                GroupMember.objects.filter(pk=member.pk).fall_behind(LagReason.DRIFT)


# Peers and clients are the keys of the group; [Interface] changes go by the group settings.
_KEY_MISMATCHES = frozenset(Mismatch) - {
    Mismatch.PRIVATE_KEY,
    Mismatch.PRESHARED_KEY,
    Mismatch.INTERFACE,
}


def _key_divergences(divergences: Iterable[Divergence]) -> bool:
    return any(divergence.kind in _KEY_MISMATCHES for divergence in divergences)


def _read_files(member: GroupMember) -> AwgServerFiles | None:
    try:
        with connect(member.instance.server) as host:
            return read_awg_files(host)
    except (SshError, AmneziaFormatError) as error:
        logger.info("group member %s cannot be compared: %s", member.pk, type(error).__name__)
        return None


def catch_up_lagging() -> None:
    """Start a catch-up for every lagging member that answers and has none running yet; one
    stopped by its quarantine waits for the quarantine's end."""
    lagging = (
        GroupMember.objects.filter(state=MemberState.MEMBER, lagging_since__isnull=False)
        .exclude(lagging_reason=LagReason.QUARANTINE)
        .select_related("instance__server")
    )
    for member in lagging:
        if _catching_up(member):
            continue
        server = member.instance.server
        try:
            with connect(server):
                pass
        except SshError as error:
            logger.info("lagging member %s is still unreachable: %s", member.pk, error.code)
            continue
        start_catch_up(member)


def start_catch_up(member: GroupMember, *, user: User | None = None) -> Operation | None:
    """Start the catch-up of a lagging member, unless one is queued or running already."""
    if _catching_up(member):
        return None
    params = {"member_id": member.pk, "server_id": member.instance.server_id}
    return launch(CATCH_UP_KIND, params, user=user, subject=str(member))


def catch_ups(group: ServerGroup) -> dict[int, Operation]:
    """The queued or running catch-ups of the group members, by member id."""
    members = list(group.members.values_list("pk", flat=True))
    found = _unfinished_catch_ups().filter(params__member_id__in=members).order_by("created_at")
    return {operation.params["member_id"]: operation for operation in found}


def _catching_up(member: GroupMember) -> bool:
    return _unfinished_catch_ups().filter(params__member_id=member.pk).exists()


def _unfinished_catch_ups() -> QuerySet[Operation]:
    return Operation.objects.filter(
        kind=CATCH_UP_KIND, status__in=(OperationStatus.PENDING, OperationStatus.RUNNING)
    )
