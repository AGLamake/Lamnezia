"""The same cascade rules on every server of a group: copying the rules of one member to the
others, and whether their rules differ.

Rules belong to a server, and each member of a group has its own agent; its clients keep their
ways after a switch of the relay only while the rules are the same. The exits are shared and each
agent gets a service peer of its own there (the sync places it).
"""

from collections.abc import Sequence
from dataclasses import dataclass, replace

from django.db import transaction
from django.utils.translation import gettext as _

from apps.accounts.models import User
from apps.cascade.models import CascadeAgent, CascadeRule, Exit, RuleAudience
from apps.cascade.services.groups import split_group
from apps.cascade.services.rules import RuleDraft, delete_rule, lock_rules, save_rule
from apps.groups.models import GroupMember, ServerGroup
from apps.servers.models import Server


@dataclass(frozen=True)
class Copied:
    """The servers that took the rules, and those that could not with the reason."""

    servers: tuple[Server, ...] = ()
    skipped: tuple[tuple[Server, str], ...] = ()


def group_of(server_id: int) -> ServerGroup | None:
    """The group a protocol of the server is in."""
    return ServerGroup.objects.filter(members__instance__server=server_id).first()


def other_members(group: ServerGroup, server_id: int) -> list[Server]:
    members = GroupMember.objects.filter(group=group).exclude(instance__server=server_id)
    pks = members.values_list("instance__server_id", flat=True)
    return list(Server.objects.filter(pk__in=pks).order_by("name", "pk"))


def rules_differ(server_id: int, others: Sequence[Server]) -> bool:
    """Whether some other server of the group with the cascade has other rules."""
    own = _signature(server_id)
    installed = CascadeAgent.objects.filter(
        server__in=others, installed_at__isnull=False
    ).values_list("server_id", flat=True)
    return any(_signature(pk) != own for pk in installed)


@transaction.atomic
def copy_rules(server: Server, *, user: User, ip: str | None = None) -> Copied:
    """Replace the rules of the other members of the group with those of the server."""
    group = group_of(server.pk)
    if group is None:
        return Copied()
    targets = other_members(group, server.pk)
    # In the order of the keys, so two copies at once do not wait for each other.
    for pk in sorted([server.pk, *(target.pk for target in targets)]):
        lock_rules(pk)
    drafts = [_draft(rule) for rule in _rules(server.pk)]
    split = split_group(server.pk) is not None
    done: list[Server] = []
    skipped: list[tuple[Server, str]] = []
    for target in targets:
        fitted = [_fitted(draft, target) for draft in drafts]
        reason = _refusal(target, drafts, fitted, split=split)
        if reason:
            skipped.append((target, reason))
            continue
        _replace(target, [draft for draft in fitted if draft], user=user, ip=ip)
        done.append(target)
    return Copied(tuple(done), tuple(skipped))


def _refusal(
    target: Server, drafts: list[RuleDraft], fitted: list[RuleDraft | None], *, split: bool
) -> str:
    """Why the target cannot take the rules; empty when it can."""
    if not CascadeAgent.objects.filter(server=target, installed_at__isnull=False).exists():
        return _("the cascade is not installed")
    if split and any(draft.audience != RuleAudience.ALL for draft in drafts):
        return _("a split group takes rules for all clients only")
    if None in fitted:
        return _("a rule needs an exit this server cannot use (its own, or WARP it lacks)")
    return ""


def _fitted(draft: RuleDraft, target: Server) -> RuleDraft | None:
    """The draft with the exits the target takes: its own WARP for the WARP of the source; None
    when an exit leads to the target or it has no WARP."""
    exits: list[Exit] = []
    for named in draft.exits:
        way = named if named.server_id is None else Exit.objects.filter(server=target).first()
        if way is None:
            return None
        if way.instance is not None and way.instance.server_id == target.pk:
            return None
        exits.append(way)
    return replace(draft, exits=tuple(exits))


def _replace(target: Server, drafts: list[RuleDraft], *, user: User, ip: str | None) -> None:
    old = _rules(target.pk)
    # The new rules first: a list both sets name must not be discarded in between.
    for draft in drafts:
        save_rule(CascadeRule(server=target), draft, user=user, ip=ip)
    for rule in old:
        delete_rule(rule, user=user, ip=ip)


def _rules(server_id: int) -> list[CascadeRule]:
    found = CascadeRule.objects.filter(server=server_id).order_by("position", "pk")
    return list(found.select_related("plan").prefetch_related("keys", "lists", "steps__exit"))


def _draft(rule: CascadeRule) -> RuleDraft:
    steps = sorted(rule.steps.all(), key=lambda step: step.position)
    return RuleDraft(
        audience=rule.audience,
        action=rule.action,
        on_failure=rule.on_failure,
        everywhere=rule.everywhere,
        plan=rule.plan,
        keys=tuple(rule.keys.all()),
        networks=tuple(rule.networks),
        domains=tuple(rule.domains),
        lists=tuple(rule.lists.all()),
        exits=tuple(step.exit for step in steps),
        balance=rule.balance,
    )


def _signature(server_id: int) -> list[tuple[object, ...]]:
    """What the rules of the server say; WARP is the same on every server."""
    found: list[tuple[object, ...]] = []
    for rule in _rules(server_id):
        draft = _draft(rule)
        exits = tuple("warp" if way.server_id else way.pk for way in draft.exits)
        lists = sorted(item.pk for item in draft.lists)
        keys = sorted(key.pk for key in draft.keys)
        found.append(
            (
                draft.audience,
                draft.plan and draft.plan.pk,
                keys,
                draft.everywhere,
                draft.networks,
                draft.domains,
                lists,
                draft.action,
                draft.on_failure,
                draft.balance,
                exits,
            )
        )
    return found
