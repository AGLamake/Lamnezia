"""Russian addresses of a server: the choice to leave them, drop them or send them through an exit.

The choice is one rule of the cascade, for all clients and the RIPE NCC delegations to Russia,
the list split routing takes too. It is kept first, so no other rule takes these addresses.
"""

from django.db import models, transaction
from django.utils.translation import gettext_lazy as _

from apps.accounts.models import User
from apps.cascade.models import CascadeRule, Exit, FailurePolicy, RuleAction, RuleAudience
from apps.cascade.services.rules import (
    RuleDraft,
    delete_rule,
    lock_rules,
    place_rule,
    save_rule,
)
from apps.netlists.models import RIPE_DELEGATIONS_URL, ListFormat, ListKind, NetworkList
from apps.servers.models import Server


class RuMode(models.TextChoices):
    AS_IS = "as_is", _("as usual")
    DROP = "drop", _("drop")
    EXIT = "exit", _("through an exit of the cascade")


def ru_rules(server_id: int) -> list[CascadeRule]:
    """The rules that drop the Russian addresses of all clients or send them through exits, in
    order. A rule with other networks or domains besides them is the administrator's own."""
    found = CascadeRule.objects.filter(
        server=server_id,
        audience=RuleAudience.ALL,
        everywhere=False,
        action__in=(RuleAction.BLOCK, RuleAction.EXITS),
        lists__url=RIPE_DELEGATIONS_URL,
        lists__format=ListFormat.RIPE,
    ).order_by("position", "pk")
    return [
        rule
        for rule in found
        if not (rule.networks or rule.domains) and rule.list_uses.count() == 1
    ]


def mode_of(rule: CascadeRule | None) -> RuMode:
    if rule is None:
        return RuMode.AS_IS
    return RuMode.DROP if rule.action == RuleAction.BLOCK else RuMode.EXIT


@transaction.atomic
def set_ru_mode(
    server: Server, mode: RuMode, way: Exit | None, *, user: User, ip: str | None = None
) -> None:
    """Make the rules say what the mode does; `way` is the exit of the mode that needs one.
    While that exit does not work, the addresses are blocked rather than sent straight out."""
    lock_rules(server.pk)
    found = ru_rules(server.pk)
    if mode == RuMode.AS_IS:
        for rule in found:
            delete_rule(rule, user=user, ip=ip)
        return
    exits = (way,) if mode == RuMode.EXIT and way is not None else ()
    draft = RuleDraft(
        audience=RuleAudience.ALL,
        action=RuleAction.EXITS if mode == RuMode.EXIT else RuleAction.BLOCK,
        on_failure=FailurePolicy.BLOCK,
        everywhere=False,
        lists=(NetworkList(kind=ListKind.URL, url=RIPE_DELEGATIONS_URL, format=ListFormat.RIPE),),
        exits=exits,
    )
    rule = found[0] if found else CascadeRule(server=server)
    place_rule(save_rule(rule, draft, user=user, ip=ip), first=True, user=user)


def keep_first(server_id: int, *, user: User | None) -> None:
    """Put the rule of the mode back before a rule that was just placed above it."""
    found = ru_rules(server_id)
    if found:
        place_rule(found[0], first=True, user=user)
