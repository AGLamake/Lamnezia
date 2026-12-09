"""Quarantine of a member server blocked from Russia: the relay skips it for a while.

docs/research/SURVIVAL.md section 1: a blocked address is said to come back after some days and
to be banned for good after a few blocks; both are guesses. A group turns the quarantine on
(`ServerGroup.quarantine`). When the probe points find a member server blocked
(apps/servers/services/russia_reach.py), its members in such groups have the relay send their
clients to a live member, by the planned switch, and leave the relay config. In the mode with a
stop, the protocol containers of the server stop too; the leading instance of a group keeps
running, since the keys of the group are written to it. At the end of the term the probe points
decide: a server reachable again comes back, a blocked one stays as long again, an unknown
verdict is waited for. After `ADVICE_AFTER` blocks and prolongations the staff are advised to
change the address of the server or take it out.
"""

import logging
from contextlib import ExitStack
from datetime import datetime, timedelta
from functools import partial

from django.db import transaction
from django.db.models import QuerySet
from django.utils import timezone
from django.utils.translation import gettext as _

from apps.groups.models import (
    GroupMember,
    LagReason,
    MemberState,
    Quarantine,
    QuarantineMode,
    ServerGroup,
)
from apps.groups.services.replication import backends, start_catch_up
from apps.notifications.events import Event
from apps.notifications.services.delivery import emit
from apps.operations.models import Operation, OperationStatus
from apps.operations.services.context import OperationContext
from apps.operations.services.launcher import launch
from apps.protocols.models import ProtocolInstance
from apps.protocols.services.container import ProtocolContainer
from apps.protocols.services.lifecycle import ContainerLifecycle
from apps.relays.errors import RelayError
from apps.relays.models import Relay
from apps.relays.services.switch import RelaySwitch
from apps.servers.models import RussiaBlock, RussiaReach, RussiaReachState, Server
from apps.servers.services.connection import connect
from apps.ssh.errors import SshError
from apps.ssh.services import RemoteHost

logger = logging.getLogger(__name__)

START_KIND = "groups.quarantine"
END_KIND = "groups.quarantine_end"
# Blocks of a server and prolongations of its quarantines after which the staff are advised.
ADVICE_AFTER = 3
# A failed end is tried again after this long, not on every pass.
END_RETRY = timedelta(hours=1)
# Verdicts that let a server come back; a stopped protocol leaves its TCP port closed.
_BACK = (RussiaReach.REACHABLE, RussiaReach.PORT)
_UNFINISHED = (OperationStatus.PENDING, OperationStatus.RUNNING)
_STRENGTH: dict[str, int] = {QuarantineMode.OFF: 0, QuarantineMode.KEYS: 1, QuarantineMode.STOP: 2}


def _relayed_members(server: Server) -> QuerySet[GroupMember]:
    """Joined members on `server` in groups with the quarantine on and a running relay."""
    return (
        GroupMember.objects.filter(
            instance__server=server,
            state=MemberState.MEMBER,
            group__relay__relay_role__installed_at__isnull=False,
        )
        .exclude(group__quarantine=QuarantineMode.OFF)
        .select_related("group", "instance__server")
    )


def _relay(group: ServerGroup) -> Relay | None:
    installed = Relay.objects.filter(installed_at__isnull=False).select_related("server")
    return installed.filter(server_id=group.relay_id).first() if group.relay_id else None


def live_target(member: GroupMember) -> GroupMember | None:
    """The first other member the relay may take the clients of `member` to: on another server,
    not blocked from Russia and not down for the relay. None when there is none."""
    group = member.group
    relay = _relay(group)
    health = relay.group_health(group.port) if relay else None
    blocked = set(
        RussiaReachState.objects.filter(status=RussiaReach.BLOCKED).values_list(
            "server_id", flat=True
        )
    )
    for other in backends(group):
        server = other.instance.server_id
        if server == member.instance.server_id or server in blocked:
            continue
        if health is None or health.reachable(other.pk) is not False:
            return other
    return None


def open_quarantine(server: Server) -> Quarantine | None:
    return Quarantine.objects.filter(server=server, ended_at=None).first()


def repeats(server: Server) -> int:
    """Blocks of the server from Russia and prolongations of its quarantines."""
    blocks = server.russia_blocks.filter(kind=RussiaReach.BLOCKED).count()
    prolonged = sum(server.quarantines.values_list("prolonged", flat=True))
    return blocks + prolonged


class QuarantineWatch:
    """The periodic pass: quarantines to start for new blocks, and those due to end or go on."""

    def __init__(self, now: datetime | None = None) -> None:
        self._now = now or timezone.now()

    def run(self) -> None:
        for block in self._new_blocks():
            self._start(block)
        for quarantine in Quarantine.objects.filter(ended_at=None, until__lte=self._now):
            self._due(quarantine)

    def _new_blocks(self) -> QuerySet[RussiaBlock]:
        """Blocks going on now of servers blocked from Russia that no quarantine has taken."""
        return RussiaBlock.objects.filter(
            kind=RussiaReach.BLOCKED,
            ended_at=None,
            server__russia_reach__status=RussiaReach.BLOCKED,
            quarantines=None,
        ).select_related("server")

    @transaction.atomic
    def _start(self, block: RussiaBlock) -> None:
        server = block.server
        if open_quarantine(server) is not None:
            return
        members = [member for member in _relayed_members(server) if live_target(member)]
        if not members:
            # Nothing to move to: the clients stay where the relay keeps them.
            return
        groups = [member.group for member in members]
        mode = max((group.quarantine for group in groups), key=lambda mode: _STRENGTH[mode])
        days = max(group.quarantine_days for group in groups)
        quarantine = Quarantine.objects.create(
            server=server,
            block=block,
            mode=mode,
            days=days,
            started_at=self._now,
            until=self._now + timedelta(days=days),
        )
        params = {"quarantine_id": quarantine.pk, "server_id": server.pk}
        launch(START_KIND, params, subject=str(server))
        emit(
            Event.SERVER_QUARANTINED,
            {
                "server": server.name,
                "host": server.host,
                "groups": [group.name for group in groups],
                "mode": mode,
                "until": quarantine.until.isoformat(),
            },
            key=f"{Event.SERVER_QUARANTINED}:{quarantine.pk}",
        )
        _advise(server)

    def _due(self, quarantine: Quarantine) -> None:
        state = RussiaReachState.objects.filter(server_id=quarantine.server_id).first()
        status = state.status if state else RussiaReach.UNKNOWN
        if status == RussiaReach.BLOCKED:
            self._prolong(quarantine)
        elif status in _BACK and not _ending(quarantine, self._now):
            params = {"quarantine_id": quarantine.pk, "server_id": quarantine.server_id}
            launch(END_KIND, params, subject=str(quarantine.server))

    @transaction.atomic
    def _prolong(self, quarantine: Quarantine) -> None:
        quarantine.until = self._now + timedelta(days=quarantine.days)
        quarantine.prolonged += 1
        quarantine.save(update_fields=["until", "prolonged"])
        server = quarantine.server
        emit(
            Event.QUARANTINE_PROLONGED,
            {
                "server": server.name,
                "host": server.host,
                "until": quarantine.until.isoformat(),
                "repeats": repeats(server),
            },
            key=f"{Event.QUARANTINE_PROLONGED}:{quarantine.pk}:{quarantine.prolonged}",
        )
        _advise(server)


def _ending(quarantine: Quarantine, now: datetime) -> bool:
    """An end of the quarantine is under way or failed a short while ago."""
    ends = Operation.objects.filter(kind=END_KIND, params__quarantine_id=quarantine.pk)
    return (
        ends.filter(status__in=_UNFINISHED).exists()
        or ends.filter(created_at__gt=now - END_RETRY).exists()
    )


def _advise(server: Server) -> None:
    count = repeats(server)
    if count >= ADVICE_AFTER:
        emit(
            Event.QUARANTINE_REPEATED,
            {"server": server.name, "host": server.host, "repeats": count},
            key=f"{Event.QUARANTINE_REPEATED}:{server.pk}:{count}",
        )


class QuarantineStart:
    """The operation of a new quarantine: the clients move, the members leave the relay and, in
    the mode with a stop, the protocols of the server stop."""

    def __init__(self, quarantine: Quarantine, ctx: OperationContext) -> None:
        self._quarantine = quarantine
        self._server = quarantine.server
        self._ctx = ctx

    def run(self) -> None:
        held = [member for member in _relayed_members(self._server) if self._hold(member)]
        if self._quarantine.mode == QuarantineMode.STOP:
            self._stop(held)

    def _hold(self, member: GroupMember) -> bool:
        """Move the clients of the member away and take it off the relay; False when no live
        member is left to take them."""
        title = _("Move the clients of the group %(group)s") % {"group": member.group}
        with self._ctx.step(title):
            target = live_target(member)
            if target is None:
                self._ctx.log(_("No other server of the group is live: the server stays."))
                return False
            relay = self._switching(member, target)
        if relay is not None:
            self._switch(relay, target)
        with self._ctx.step(
            _("Take the server off the relay of %(group)s") % {"group": member.group}
        ):
            member.quarantine = self._quarantine
            member.save(update_fields=["quarantine"])
            self._ctx.log(_("The relay skips this server until the quarantine ends."))
        return True

    def _switching(self, member: GroupMember, target: GroupMember) -> Relay | None:
        """The relay to switch to `target`, when it sends the clients to `member` now."""
        relay = _relay(member.group)
        health = relay.group_health(member.group.port) if relay else None
        if health is None or health.active is None or health.active.id != member.pk:
            self._ctx.log(_("The relay sends the clients to another server: no switch needed."))
            return None
        self._ctx.log(_("Switch the clients to %(server)s.") % {"server": target.instance.server})
        return relay

    def _switch(self, relay: Relay, target: GroupMember) -> None:
        try:
            RelaySwitch(relay, target, self._ctx).run()
        except (RelayError, SshError) as error:
            with self._ctx.step(_("Leave the switch to the relay")):
                # The relay drops the server with the next sync and moves the clients itself.
                self._ctx.log(error.message)

    def _stop(self, held: list[GroupMember]) -> None:
        """Stop the running protocols of the server but the leading ones of a group and the
        members the relay still sends clients to; a stopped member lags until the end."""
        kept = set(
            GroupMember.objects.filter(instance__server=self._server).values_list(
                "instance_id", flat=True
            )
        ) - {member.instance_id for member in held if not member.leading}
        instances = ProtocolInstance.objects.filter(
            server=self._server, container_removed_at=None
        ).exclude(pk__in=kept)
        stopped: list[int] = list(self._quarantine.stopped)
        with ExitStack() as stack:
            with self._ctx.step(_("Connect to the server")):
                host = stack.enter_context(connect(self._server))
            for instance in instances:
                if self._stop_one(host, instance):
                    stopped.append(instance.pk)
                    self._quarantine.stopped = stopped
                    self._quarantine.save(update_fields=["stopped"])
        GroupMember.objects.filter(instance_id__in=stopped).update(
            lagging_since=timezone.now(), lagging_reason=LagReason.QUARANTINE
        )
        for member in held:
            if member.leading:
                with self._ctx.step(_("Keep %(instance)s running") % {"instance": member.instance}):
                    self._ctx.log(_("The keys of the group are written to its leading server."))

    def _stop_one(self, host: RemoteHost, instance: ProtocolInstance) -> bool:
        with self._ctx.step(_("Stop %(instance)s") % {"instance": instance}):
            if ProtocolContainer(host, self._ctx, instance.container).state() != "running":
                self._ctx.log(_("The container is not running."))
                return False
        ContainerLifecycle(host, instance, self._ctx).stop()
        return True


class QuarantineEnd:
    """The operation that ends a quarantine: the stopped protocols start, the members go back
    behind the relay, and those that were stopped catch up with their groups first."""

    def __init__(self, quarantine: Quarantine, ctx: OperationContext) -> None:
        self._quarantine = quarantine
        self._server = quarantine.server
        self._ctx = ctx

    def run(self) -> None:
        if self._quarantine.stopped:
            self._start_protocols()
        with self._ctx.step(_("Bring the server back to its groups")):
            caught_up = self._release()
            for member in caught_up:
                self._ctx.log(
                    _("%(group)s: the server catches up with the group first.")
                    % {"group": member.group}
                )
        server = self._server
        emit(
            Event.QUARANTINE_ENDED,
            {
                "server": server.name,
                "host": server.host,
                "since": self._quarantine.started_at.isoformat(),
            },
            key=f"{Event.QUARANTINE_ENDED}:{self._quarantine.pk}",
        )

    def _start_protocols(self) -> None:
        instances = ProtocolInstance.objects.filter(
            pk__in=self._quarantine.stopped, container_removed_at=None
        )
        with ExitStack() as stack:
            with self._ctx.step(_("Connect to the server")):
                host = stack.enter_context(connect(self._server))
            for instance in instances:
                ContainerLifecycle(host, instance, self._ctx).restart()

    @transaction.atomic
    def _release(self) -> list[GroupMember]:
        quarantine = Quarantine.objects.select_for_update().get(pk=self._quarantine.pk)
        members = list(quarantine.members.select_related("group", "instance"))
        stopped = [member for member in members if member.lagging_reason == LagReason.QUARANTINE]
        for member in members:
            member.quarantine = None
            fields = ["quarantine"]
            if member in stopped:
                member.lagging_reason = LagReason.MISSED
                fields.append("lagging_reason")
            member.save(update_fields=fields)
        for member in stopped:
            transaction.on_commit(partial(start_catch_up, member))
        quarantine.ended_at = timezone.now()
        quarantine.save(update_fields=["ended_at"])
        return stopped
