"""Changes the cascade agents should learn at once: protocols, exits, rules, their clients and
network lists.

One sync goes out per transaction, after it commits. An operation that is over also lets the
cascade operations that found its server busy go again.
"""

from collections.abc import Iterable
from typing import Any

from django.db.models import Model, QuerySet
from django.db.models.signals import post_delete, post_save, pre_delete, pre_save

from apps.cascade.models import (
    CascadeAgent,
    CascadeRule,
    Exit,
    ExitPeer,
    RuleAudience,
    RuleExit,
    RuleKey,
    RuleList,
)
from apps.cascade.services.deployment import blocked_by
from apps.keys.models import AccessKey
from apps.keys.signals import key_replaced
from apps.netlists.services.update import update_soon
from apps.operations.models import Operation
from apps.operations.services.server_work import ServerSyncBatch
from apps.plans.models import UserLimits
from apps.protocols.models import ProtocolInstance
from apps.servers.models import Server

# The fields of a protocol that an entry of the agent is made of.
_INSTANCE_FIELDS = frozenset({"container", "subnet", "container_removed_at"})
# Those a managed exit is made of.
_EXIT_FIELDS = _INSTANCE_FIELDS | {"port", "params", "mtu", "public_key", "preshared_key"}
# Those of a key that the clients of a rule are made of.
_KEY_FIELDS = frozenset({"client_ip", "source", "status", "user"})


class SyncBatch(ServerSyncBatch):
    """The servers with a cascade agent one transaction changed."""

    def send(self, servers: list[int]) -> None:
        from apps.cascade.tasks import sync  # noqa: PLC0415  the tasks module imports the services

        sync.delay(servers)


def request_sync(servers: Iterable[int]) -> None:
    """Queue a sync of the installed agents on these servers after the current transaction."""
    installed = CascadeAgent.objects.filter(server_id__in=servers, installed_at__isnull=False)
    found = set(installed.values_list("server_id", flat=True))
    if found:
        SyncBatch.add(found)


def on_instance_changed(
    sender: type[ProtocolInstance],
    instance: ProtocolInstance,
    update_fields: Iterable[str] | None = None,
    **kwargs: Any,
) -> None:
    if update_fields is None or not _INSTANCE_FIELDS.isdisjoint(update_fields):
        request_sync([instance.server_id])
    if update_fields is None or not _EXIT_FIELDS.isdisjoint(update_fields):
        _sync_users(Exit.objects.filter(instance=instance.pk))


def on_server_saved(
    sender: type[Server],
    instance: Server,
    update_fields: Iterable[str] | None = None,
    **kwargs: Any,
) -> None:
    """The exits through the server are reached by its address."""
    if update_fields is None or "host" in update_fields:
        _sync_users(Exit.objects.filter(instance__server=instance))


def on_exit_peer_saved(sender: type[ExitPeer], instance: ExitPeer, **kwargs: Any) -> None:
    if instance.agent is not None:
        request_sync([instance.agent.server_id])


def _sync_users(exits: QuerySet[Exit]) -> None:
    rules = CascadeRule.objects.filter(exits__in=exits)
    request_sync(rules.values_list("server_id", flat=True))


def on_exit_saved(sender: type[Exit], instance: Exit, **kwargs: Any) -> None:
    """An exit a rule uses cannot be deleted, so only saving one matters."""
    _sync_users(Exit.objects.filter(pk=instance.pk))


def on_rule_saving(sender: type[CascadeRule], instance: CascadeRule, **kwargs: Any) -> None:
    """A rule moving to another server leaves the old one: that server is synced too."""
    if instance.pk:
        old = CascadeRule.objects.filter(pk=instance.pk)
        request_sync(old.values_list("server_id", flat=True))


def on_rule_changed(sender: type[CascadeRule], instance: CascadeRule, **kwargs: Any) -> None:
    request_sync([instance.server_id])


def on_rule_part_changed(
    sender: type[Model], instance: RuleExit | RuleKey | RuleList, **kwargs: Any
) -> None:
    rules = CascadeRule.objects.filter(pk=instance.rule_id)
    request_sync(rules.values_list("server_id", flat=True))


def on_rule_list_added(
    sender: type[RuleList], instance: RuleList, created: bool, **kwargs: Any
) -> None:
    """A list only a rule uses now has not been downloaded before."""
    if created:
        update_soon()


def _sync_choosers(sources: Iterable[str]) -> None:
    """Sync the servers of these instances that have a rule for some of their clients only."""
    instances = [pk for pk in map(ProtocolInstance.pk_of, sources) if pk is not None]
    rules = CascadeRule.objects.filter(server__instances__in=instances)
    request_sync(rules.exclude(audience=RuleAudience.ALL).values_list("server_id", flat=True))


def on_key_changed(
    sender: type[AccessKey],
    instance: AccessKey,
    update_fields: Iterable[str] | None = None,
    **kwargs: Any,
) -> None:
    if update_fields is None or not _KEY_FIELDS.isdisjoint(update_fields):
        _sync_choosers([instance.source])


def on_key_replaced(sender: object, old: AccessKey, new: AccessKey, **kwargs: Any) -> None:
    """The rules of a key go on with the new one. The old one stays in them: it may still work."""
    for rule in old.cascade_rules.all():
        RuleKey.objects.create(rule=rule, key=new)


def on_limits_changed(
    sender: type[UserLimits],
    instance: UserLimits,
    update_fields: Iterable[str] | None = None,
    **kwargs: Any,
) -> None:
    if update_fields is None or "plan" in update_fields:
        keys = AccessKey.objects.filter(user=instance.user_id)
        _sync_choosers(set(keys.values_list("source", flat=True)))


def on_operation_saved(
    sender: type[Operation],
    instance: Operation,
    update_fields: Iterable[str] | None = None,
    **kwargs: Any,
) -> None:
    if update_fields is not None and "finished_at" in update_fields:
        request_sync(blocked_by(instance))


def connect() -> None:
    uid = "cascade.sync"
    for signal, name in ((post_save, "save"), (post_delete, "delete")):
        signal.connect(
            on_instance_changed, sender=ProtocolInstance, dispatch_uid=f"{uid}.instance.{name}"
        )
        signal.connect(on_rule_changed, sender=CascadeRule, dispatch_uid=f"{uid}.rule.{name}")
        signal.connect(on_rule_part_changed, sender=RuleExit, dispatch_uid=f"{uid}.step.{name}")
        signal.connect(on_rule_part_changed, sender=RuleKey, dispatch_uid=f"{uid}.rule.key.{name}")
        signal.connect(on_rule_part_changed, sender=RuleList, dispatch_uid=f"{uid}.list.{name}")
        signal.connect(on_key_changed, sender=AccessKey, dispatch_uid=f"{uid}.key.{name}")
    key_replaced.connect(on_key_replaced, dispatch_uid="cascade.key.replaced")
    post_save.connect(on_limits_changed, sender=UserLimits, dispatch_uid=f"{uid}.plan.save")
    # Before the deletion: after it the keys of a deleted user have no owner to find them by.
    pre_delete.connect(on_limits_changed, sender=UserLimits, dispatch_uid=f"{uid}.plan.delete")
    post_save.connect(on_rule_list_added, sender=RuleList, dispatch_uid="cascade.lists.added")
    pre_save.connect(on_rule_saving, sender=CascadeRule, dispatch_uid=f"{uid}.rule.saving")
    post_save.connect(on_exit_saved, sender=Exit, dispatch_uid=f"{uid}.exit")
    post_save.connect(on_exit_peer_saved, sender=ExitPeer, dispatch_uid=f"{uid}.exit.peer")
    post_save.connect(on_server_saved, sender=Server, dispatch_uid=f"{uid}.exit.server")
    post_save.connect(on_operation_saved, sender=Operation, dispatch_uid=f"{uid}.operation")
