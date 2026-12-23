"""The exits of the panel for their page: the state on each server that uses one, and its rules."""

from dataclasses import dataclass

from apps.cascade.models import CascadeAgent, Exit
from apps.cascade.services.health import ExitHealth
from apps.cascade.services.rule_lines import RuleLine, exit_lines


@dataclass(frozen=True)
class ExitUse:
    """An exit as one agent sees it; `health` is None until the agent has told about it."""

    agent: CascadeAgent
    health: ExitHealth | None


@dataclass(frozen=True)
class ExitCard:
    exit: Exit
    uses: list[ExitUse]
    lines: list[RuleLine]


def exit_cards() -> list[ExitCard]:
    lines = exit_lines()
    installed = CascadeAgent.objects.filter(installed_at__isnull=False).select_related("server")
    agents = {agent.server_id: agent for agent in installed}
    return [
        ExitCard(way, _uses(way, lines.get(way.pk, []), agents), lines.get(way.pk, []))
        for way in Exit.objects.select_related("instance__server").order_by("name")
    ]


def _uses(way: Exit, lines: list[RuleLine], agents: dict[int, CascadeAgent]) -> list[ExitUse]:
    servers = dict.fromkeys(line.rule.server_id for line in lines)
    return [ExitUse(agents[pk], _health(way, agents[pk])) for pk in servers if pk in agents]


def _health(way: Exit, agent: CascadeAgent) -> ExitHealth | None:
    state = agent.state
    found = state.exits if state else ()
    return next((health for health in found if health.number == way.pk), None)
