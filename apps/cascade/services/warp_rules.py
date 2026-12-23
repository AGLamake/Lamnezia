"""Which traffic of a server goes through its WARP exit: the modes and the rules they make."""

from django.db import models, transaction
from django.db.models import QuerySet
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy

from apps.accounts.models import User
from apps.cascade.errors import CascadeError, CascadeErrorCode
from apps.cascade.models import CascadeRule, Exit, FailurePolicy, RuleAction, RuleAudience
from apps.cascade.services.ru_addresses import keep_first
from apps.cascade.services.rules import (
    MAX_EXITS,
    RuleDraft,
    add_spare,
    lock_rules,
    place_rule,
    save_rule,
)
from apps.operations.services.context import OperationContext


class WarpMode(models.TextChoices):
    ADD = "add", gettext_lazy("only add the exit, no rules")
    ALL = "all", gettext_lazy("all traffic")
    REST = "rest", gettext_lazy("traffic no other rule takes")
    SPARE = "spare", gettext_lazy("spare exit of the rules")


def check_mode(server_id: int, mode: WarpMode) -> None:
    """CascadeError when the rules of the server leave the mode no place."""
    if mode == WarpMode.REST and _catch_all(server_id).exclude(pk__in=_own(server_id)).exists():
        raise CascadeError(CascadeErrorCode.WARP_REST_TAKEN)
    if mode == WarpMode.SPARE and not any(map(_takes_spare, _through_others(server_id))):
        raise CascadeError(CascadeErrorCode.WARP_NO_RULES)


@transaction.atomic
def apply_mode(way: Exit, server_id: int, mode: WarpMode, ctx: OperationContext) -> None:
    """Make the rules of the mode; safe to repeat. While WARP fails, its traffic is blocked."""
    lock_rules(server_id)
    check_mode(server_id, mode)
    if mode == WarpMode.SPARE:
        _add_to_rules(way, server_id, ctx)
    elif mode != WarpMode.ADD:
        rule = _own_rule(way, server_id, ctx.user)
        place_rule(rule, first=mode == WarpMode.ALL, user=ctx.user)
        keep_first(server_id, user=ctx.user)
        rule.refresh_from_db(fields=["position"])
        ctx.log(_("The rule for WARP is number %(number)d.") % {"number": rule.position})


def _own_rule(way: Exit, server_id: int, user: User | None) -> CascadeRule:
    """The rule that sends everything through WARP alone."""
    rule = _own(server_id).first() or CascadeRule(server_id=server_id)
    if rule.pk and rule.on_failure == FailurePolicy.BLOCK:
        return rule
    draft = RuleDraft(
        audience=RuleAudience.ALL,
        action=RuleAction.EXITS,
        on_failure=FailurePolicy.BLOCK,
        everywhere=True,
        exits=(way,),
    )
    return save_rule(rule, draft, user=user)


def _add_to_rules(way: Exit, server_id: int, ctx: OperationContext) -> None:
    own = _own(server_id).first()
    if own is not None:  # above the others it would leave them no traffic
        place_rule(own, first=False, user=ctx.user)
    for rule in _through_others(server_id):
        place = {"number": rule.position}
        if rule.steps.filter(exit=way).exists():
            ctx.log(_("Rule %(number)d has WARP already.") % place)
        elif _takes_spare(rule):
            add_spare(rule, way, user=ctx.user)
            ctx.log(_("Rule %(number)d goes through WARP when its exits fail.") % place)
        else:
            ctx.log(
                _("Rule %(number)d is left as it is: it shares its clients or is full.") % place
            )


def _takes_spare(rule: CascadeRule) -> bool:
    """A balanced rule would share its clients with WARP instead of keeping it for a failure."""
    return not rule.balance and (
        rule.steps.count() < MAX_EXITS or rule.steps.filter(exit__server=rule.server_id).exists()
    )


def _catch_all(server_id: int) -> QuerySet[CascadeRule]:
    return CascadeRule.objects.filter(
        server=server_id, audience=RuleAudience.ALL, everywhere=True
    ).order_by("position", "pk")


def _own(server_id: int) -> QuerySet[CascadeRule]:
    """The rules for all traffic through the WARP of the server and nothing else."""
    others = Exit.objects.exclude(server=server_id)
    return (
        _catch_all(server_id)
        .filter(action=RuleAction.EXITS, exits__server=server_id)
        .exclude(exits__in=others)
    )


def _through_others(server_id: int) -> QuerySet[CascadeRule]:
    others = Exit.objects.filter(server=None)
    rules = CascadeRule.objects.filter(server=server_id, action=RuleAction.EXITS, exits__in=others)
    return rules.distinct().order_by("position", "pk")
