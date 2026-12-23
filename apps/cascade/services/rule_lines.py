"""The rules in words, as the pages of a server, a key, a plan and the exits show them."""

from collections.abc import Iterable, Iterator
from dataclasses import dataclass, replace
from itertools import groupby

from django.db.models import Prefetch, QuerySet
from django.utils.translation import gettext as _
from django.utils.translation import ngettext

from amnezia_core.containers import WG_CONTAINERS
from apps.cascade.models import CascadeAgent, CascadeRule, FailurePolicy, RuleAction, RuleAudience
from apps.keys.models import AccessKey, KeyStatus
from apps.netlists.models import NetworkList
from apps.plans.models import Plan, UserLimits
from apps.protocols.models import ProtocolInstance

_NAMED_KEYS = 3


@dataclass(frozen=True)
class RuleLine:
    """A rule and its number on the server: the first rule that matches decides."""

    rule: CascadeRule
    number: int
    # The exit a balanced rule gave to the client the line is shown for.
    given: str = ""

    @property
    def who(self) -> str:
        if self.rule.plan is not None:
            return _("clients with the plan “%(plan)s”") % {"plan": self.rule.plan.name}
        if self.rule.audience == RuleAudience.ALL:
            return _("all clients")
        names = [key.name for key in self.rule.keys.all()]
        if not names:
            return _("no key left: matches nobody")
        more = f" +{len(names) - _NAMED_KEYS}" if len(names) > _NAMED_KEYS else ""
        return _("keys: %(names)s") % {"names": ", ".join(names[:_NAMED_KEYS]) + more}

    @property
    def where(self) -> str:
        if self.rule.everywhere:
            return _("all traffic")
        parts = [str(network_list) for network_list in self.rule.lists.all()]
        own = len(self.rule.networks)
        if own:
            counted = ngettext("%(count)d own network", "%(count)d own networks", own)
            parts.append(counted % {"count": own})
        if named := len(self.rule.domains):
            counted = ngettext("%(count)d domain", "%(count)d domains", named)
            parts.append(counted % {"count": named})
        return ", ".join(parts)

    @property
    def outcome(self) -> str:
        if self.rule.action != RuleAction.EXITS:
            return self.rule.get_action_display()
        between = " / " if self.rule.balance else " → "
        return between.join(step.exit.name for step in self.rule.steps.all())

    @property
    def failure(self) -> str:
        """What happens while the exits do not work; empty for a rule without exits."""
        uses_exits = self.rule.action == RuleAction.EXITS
        return str(FailurePolicy(self.rule.on_failure).label) if uses_exits else ""

    @property
    def missing(self) -> list[NetworkList]:
        """The lists never taken yet: until they are, no change reaches the agent."""
        return [item for item in self.rule.lists.all() if not item.size]

    def matches(self, key: AccessKey, plan_id: int | None) -> bool:
        if self.rule.audience == RuleAudience.PLAN:
            return self.rule.plan_id == plan_id
        return self.rule.audience == RuleAudience.ALL or key in self.rule.keys.all()


@dataclass(frozen=True)
class KeyRoute:
    """The rules that decide for a key, in order, up to the one that takes all of its traffic."""

    lines: list[RuleLine]

    @property
    def rest(self) -> bool:
        """Whether some of the traffic matches no rule, so it goes straight out."""
        return not self.lines or not self.lines[-1].rule.everywhere


def server_lines(server_id: int) -> list[RuleLine]:
    return list(_lines(CascadeRule.objects.filter(server=server_id)))


def plan_lines(plan: Plan) -> list[RuleLine]:
    """The rules for the clients with the plan, on every server."""
    servers = plan.cascade_rules.values("server")
    lines = _lines(CascadeRule.objects.filter(server__in=servers))
    return [line for line in lines if line.rule.plan_id == plan.pk]


def exit_lines() -> dict[int, list[RuleLine]]:
    """The rules that go through each exit, by its id."""
    found: dict[int, list[RuleLine]] = {}
    for line in _lines(CascadeRule.objects.all()):
        for step in line.rule.steps.all():
            found.setdefault(step.exit_id, []).append(line)
    return found


def key_route(key: AccessKey) -> KeyRoute | None:
    """None if the cascade does not serve the key."""
    pk = ProtocolInstance.pk_of(key.source)
    if pk is None:
        return None
    instances = ProtocolInstance.objects.filter(pk=pk, container__in=WG_CONTAINERS)
    instance = instances.first()
    if instance is None or key.status == KeyStatus.REVOKED:
        return None
    agents = CascadeAgent.objects.filter(server=instance.server_id, installed_at__isnull=False)
    agent = agents.first()
    if agent is None:
        return None
    plan_id = UserLimits.objects.filter(user=key.user_id).values_list("plan_id", flat=True).first()
    lines = _deciding(server_lines(instance.server_id), key, plan_id)
    client = instance.container, str(key.client_ip)
    return KeyRoute([replace(line, given=_given(line.rule, agent, client)) for line in lines])


def _given(rule: CascadeRule, agent: CascadeAgent, client: tuple[str, str]) -> str:
    """The exit of the client by the last reading; empty for a rule that shares nothing."""
    state = agent.state
    given = state.share(rule.pk, *client) if state and rule.balance else None
    return next((step.exit.name for step in rule.steps.all() if step.exit_id == given), "")


def _deciding(lines: Iterable[RuleLine], key: AccessKey, plan_id: int | None) -> Iterator[RuleLine]:
    for line in lines:
        if line.matches(key, plan_id):
            yield line
            if line.rule.everywhere:
                return


def _lines(rules: QuerySet[CascadeRule]) -> Iterator[RuleLine]:
    # The networks of a country are long, and only their number is shown.
    lists = Prefetch("lists", NetworkList.objects.defer("networks"))
    ordered = (
        rules.select_related("server", "plan")
        .prefetch_related("keys", lists, "steps__exit")
        .order_by("server__name", "server", "position", "pk")
    )
    for _server, of_server in groupby(ordered, key=lambda rule: rule.server_id):
        for number, rule in enumerate(of_server, start=1):
            yield RuleLine(rule, number)
