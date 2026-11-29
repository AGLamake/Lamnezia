from datetime import timedelta

from celery import shared_task
from django.conf import settings
from django.utils import timezone

from apps.core.models import Cleanup
from apps.servers.models import Server
from apps.servers.services import stealth
from apps.servers.services.monitor import ServerMonitor
from apps.servers.services.poll_guard import PollGuard
from apps.servers.services.russia_reach import RussiaRound, probe_points
from apps.servers.services.thinning import HistoryThinner
from apps.ssh.services.connection import SshTimeouts


def _monitor() -> ServerMonitor:
    return ServerMonitor(timedelta(days=settings.MONITOR_HISTORY_DAYS))


@shared_task(name="servers.monitor")
def monitor_servers() -> None:
    """A task per server: one that does not answer delays only its own reading."""
    for server_id in Server.objects.values_list("pk", flat=True):
        monitor_server.apply_async((server_id,), expires=settings.MONITOR_INTERVAL)
    _monitor().prune()


@shared_task(name="servers.monitor_server")
def monitor_server(server_id: int) -> None:
    """Skipped while the previous reading of the server is still under way."""
    server = Server.objects.select_related("latest_sample").filter(pk=server_id).first()
    if server is not None:
        PollGuard.over_ssh(f"server:{server_id}").run(lambda: _monitor().poll(server))


@shared_task(name="servers.check_stealth")
def check_stealth() -> int:
    """Starts the masking checks that are due; returns how many."""
    return len(stealth.start_due(timezone.now()))


@shared_task(name="servers.check_russia")
def check_russia() -> int | None:
    """A round of checks from the probe points in Russia; skipped while the last one still runs."""
    timeouts = SshTimeouts.from_settings()
    hold = (timeouts.connect + timeouts.command) * max(probe_points().count(), 1)
    return PollGuard("russia_reach", hold).run(RussiaRound().run)


@shared_task(name="servers.thin_history")
def thin_history() -> int:
    thinner = HistoryThinner(timedelta(days=settings.MONITOR_DETAIL_DAYS), timezone.now())
    return Cleanup.record("servers.thin_history", thinner.thin_all())
