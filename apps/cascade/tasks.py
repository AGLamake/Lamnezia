"""Background tasks of the cascade: writing changed settings and reading the agent state."""

from datetime import timedelta

from celery import shared_task
from django.conf import settings

from apps.cascade.models import CascadeAgent
from apps.cascade.services.deployment import sync_agents
from apps.cascade.services.monitor import CascadeMonitor
from apps.servers.services.poll_guard import PollGuard


@shared_task(name="cascade.sync")
def sync(servers: list[int] | None = None) -> None:
    """The agents on these servers after a change of their settings; every agent by the minute."""
    sync_agents(servers)


@shared_task(name="cascade.monitor")
def monitor() -> None:
    """A task per agent: a server that does not answer delays only its own reading."""
    installed = CascadeAgent.objects.filter(installed_at__isnull=False)
    for agent_id in installed.values_list("pk", flat=True):
        monitor_agent.apply_async((agent_id,), expires=settings.CASCADE_MONITOR_INTERVAL)


@shared_task(name="cascade.monitor_agent")
def monitor_agent(agent_id: int) -> None:
    """Skipped while the previous reading of the agent is still under way."""
    agent = CascadeAgent.objects.select_related("server").filter(pk=agent_id).first()
    if agent is not None:
        monitor = CascadeMonitor(timedelta(seconds=settings.CASCADE_MONITOR_INTERVAL))
        PollGuard.over_ssh(f"cascade:{agent_id}").run(lambda: monitor.poll(agent))
