"""Saving, moving and deleting the rules of a server. Every change goes to the agent by itself
(receivers.py)."""

from collections.abc import Iterable
from dataclasses import dataclass

from django.db import transaction
from django.db.models import Max

from apps.accounts.models import User
from apps.audit.services import journal as audit
from apps.cascade.models import (
    CascadeRule,
    Exit,
    FailurePolicy,
    RuleAudience,
    RuleExit,
    RuleKey,
    RuleList,
)
from apps.keys.models import AccessKey
from apps.netlists.models import ListFormat, ListKind, NetworkList
from apps.netlists.services.lists import discard_unused, list_at
from apps.plans.models import Plan
from apps.servers.models import Server

# How many exits one rule tries or shares its clients among.
MAX_EXITS = 5


@dataclass(frozen=True)
class RuleDraft:
    """What a rule should be. A list of `lists` may be new: the one the panel has for the same
    country, autonomous system or address is taken then."""

    audience: str
    action: str
    on_failure: str
    everywhere: bool
    plan: Plan | None = None
    keys: tuple[AccessKey, ...] = ()
    networks: tuple[str, ...] = ()
    domains: tuple[str, ...] = ()
    lists: tuple[NetworkList, ...] = ()
    exits: tuple[Exit, ...] = ()
    balance: bool = False


@transaction.atomic
def save_rule(
    rule: CascadeRule, draft: RuleDraft, *, user: User | None, ip: str | None = None
) -> CascadeRule:
    """Make the rule what the draft says; a new one takes the last place of its server."""
    lock_rules(rule.server_id)
    added = rule.pk is None
    if added:
        rule.position = _last_position(rule.server_id) + 1
    rule.audience, rule.plan = draft.audience, draft.plan
    rule.everywhere, rule.networks = draft.everywhere, list(draft.networks)
    rule.domains = list(draft.domains)
    rule.action, rule.on_failure = draft.action, draft.on_failure
    rule.balance = draft.balance
    rule.save()
    _save_parts(rule, draft)
    action = "cascade.rule_add" if added else "cascade.rule_change"
    audit.log(action, actor=user, target=rule, data={"action": rule.action}, ip=ip)
    return rule


@transaction.atomic
def move_rule(rule: CascadeRule, *, up: bool, user: User, ip: str | None = None) -> None:
    """Swap the rule with its neighbour; nothing happens at the end of the list."""
    lock_rules(rule.server_id)
    rules = _ordered(rule.server_id)
    place = rules.index(rule)
    other = place - 1 if up else place + 1
    if not 0 <= other < len(rules):
        return
    rules[place], rules[other] = rules[other], rules[place]
    _number(rules)
    audit.log("cascade.rule_move", actor=user, target=rules[other], data={"up": up}, ip=ip)


@transaction.atomic
def place_rule(rule: CascadeRule, *, first: bool, user: User | None) -> None:
    """Put the rule before or after all others of its server."""
    lock_rules(rule.server_id)
    before = _ordered(rule.server_id)
    others = [item for item in before if item != rule]
    after = [rule, *others] if first else [*others, rule]
    if after != before:
        _number(after)
        audit.log("cascade.rule_move", actor=user, target=rule, data={"up": first})


@transaction.atomic
def add_spare(rule: CascadeRule, way: Exit, *, user: User | None) -> None:
    """Let the rule try one more exit after its own ones, and block when none works."""
    last = rule.steps.aggregate(last=Max("position"))["last"] or 0
    RuleExit.objects.create(rule=rule, exit=way, position=last + 1)
    rule.on_failure = FailurePolicy.NEXT
    rule.save(update_fields=["on_failure"])
    audit.log("cascade.rule_change", actor=user, target=rule, data={"action": rule.action})


@transaction.atomic
def delete_rule(rule: CascadeRule, *, user: User, ip: str | None = None) -> None:
    lists = _list_ids(rule)
    audit.log("cascade.rule_delete", actor=user, target=rule, ip=ip)
    rule.delete()
    for pk in lists:
        discard_unused(pk)


def lock_rules(server_id: int) -> None:
    """One change of the rules of a server at a time, until the transaction ends."""
    Server.objects.select_for_update().only("pk").get(pk=server_id)


def _save_parts(rule: CascadeRule, draft: RuleDraft) -> None:
    before = _list_ids(rule)
    for parts in (rule.key_uses, rule.list_uses, rule.steps):
        parts.all().delete()
    if draft.audience == RuleAudience.KEYS:
        for key in draft.keys:
            RuleKey.objects.create(rule=rule, key=key)
    # Two entries may name one list: an address typed again is the list chosen above it.
    for network_list in {found.pk: found for found in map(_shared, draft.lists)}.values():
        RuleList.objects.create(rule=rule, network_list=network_list)
    for position, way in enumerate(draft.exits, start=1):
        RuleExit.objects.create(rule=rule, exit=way, position=position)
    for pk in before - _list_ids(rule):
        discard_unused(pk)


def _shared(wanted: NetworkList) -> NetworkList:
    if wanted.kind == ListKind.URL:
        return list_at(wanted.url, ListFormat(wanted.format))
    if wanted.kind == ListKind.OWN:
        return wanted
    found, _created = NetworkList.objects.get_or_create(kind=wanted.kind, code=wanted.code)
    return found


def _list_ids(rule: CascadeRule) -> set[int]:
    return set(rule.list_uses.values_list("network_list_id", flat=True))


def _ordered(server_id: int) -> list[CascadeRule]:
    return list(CascadeRule.objects.filter(server=server_id).order_by("position", "pk"))


def _number(rules: Iterable[CascadeRule]) -> None:
    for position, rule in enumerate(rules, start=1):
        if rule.position != position:
            rule.position = position
            rule.save(update_fields=["position"])


def _last_position(server_id: int) -> int:
    found = CascadeRule.objects.filter(server=server_id).aggregate(last=Max("position"))
    return found["last"] or 0
