"""What is wrong with the cascade agents now, for the "Needs attention" list of the dashboard."""

from dataclasses import dataclass

from django.db.models import QuerySet
from django.utils.translation import gettext as _

from apps.cascade.models import CascadeAgent, Exit


@dataclass(frozen=True)
class CascadeProblem:
    """`key` names the problem of the agent, so it can be hidden on the dashboard."""

    server_id: int
    level: str
    text: str
    key: str


def cascade_problems() -> list[CascadeProblem]:
    """One problem per installed agent at most, the one to look at first."""
    agents = CascadeAgent.objects.filter(installed_at__isnull=False).select_related("server")
    found = (_problem(agent) for agent in agents.order_by("server__name"))
    return [problem for problem in found if problem is not None]


def _problem(agent: CascadeAgent) -> CascadeProblem | None:
    name = {"name": agent.server.name}
    state = agent.state
    if agent.read_error:
        level, kind = "danger", "unread"
        text = _("Cascade on %(name)s: its state cannot be read") % name
    elif state is not None and not state.works:
        level, kind = "danger", "broken"
        text = _("Cascade on %(name)s has errors: clients may have no way out") % name
    elif agent.sync_error:
        level, kind = "warning", "unsynced"
        text = _("Cascade on %(name)s: the changed settings cannot be written") % name
    elif agent.mismatch_stays:
        level, kind = "warning", "mismatch"
        text = _("Cascade on %(name)s: other settings stay after the panel wrote them again") % name
    elif state is not None and state.exits_down:
        names = ", ".join(way.name for way in state.exits_down)
        numbers = "-".join(str(way.number) for way in state.exits_down)
        level, kind = "warning", f"exit-{numbers}"
        text = _("Cascade on %(name)s: exits do not work: %(exits)s") % {**name, "exits": names}
    elif spent := [way for way in _exits_of(agent) if way.switched_off]:
        names = ", ".join(way.name for way in spent)
        numbers = "-".join(str(way.pk) for way in spent)
        level, kind = "warning", f"limit-{numbers}"
        text = _("Cascade on %(name)s: exits used up their traffic of the month: %(exits)s")
        text %= {**name, "exits": names}
    else:
        return None
    return CascadeProblem(agent.server_id, level, text, f"cascade-{kind}:{agent.pk}")


def _exits_of(agent: CascadeAgent) -> QuerySet[Exit]:
    """The limited exits the rules of the server use."""
    found = Exit.objects.filter(rules__server=agent.server_id, monthly_limit__isnull=False)
    return found.distinct().order_by("name")
