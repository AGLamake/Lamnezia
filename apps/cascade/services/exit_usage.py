"""Traffic of the exits: the bytes a reading of an agent adds to the day, the speeds, and the news
of a used up month."""

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date, datetime, timedelta

from django.db.models import F
from django.utils import timezone

from amnezia_core.cascade_state import CascadeState, ExitState
from apps.cascade.models import CascadeAgent, Exit, ExitDay, LimitAction
from apps.cascade.receivers import request_sync
from apps.notifications.events import Event
from apps.notifications.services.delivery import emit

GIGABYTE = 1024**3
# A month and the one before it, so another first day of the month still finds its traffic.
_KEPT = timedelta(days=62)


@dataclass(frozen=True)
class Growth:
    """What passed through an exit between two readings: bytes both ways and the speed of the
    busier way in Mbit/s; the first reading has no speed."""

    total: int
    speed: float | None


def count_traffic(agent: CascadeAgent, state: CascadeState, names: Mapping[int, str]) -> None:
    """Add the traffic since the last reading to the days of the exits in `names` and put the new
    counters on `agent`. Save it in the same transaction, or the traffic is counted again."""
    grown = growth(agent, state)
    agent.exit_counters = _counters(state)
    # In one order: two agents may count the same exits at once.
    for number in sorted(grown.keys() & names.keys()):
        if grown[number].total:
            _add(number, grown[number].total)


def growth(agent: CascadeAgent, state: CascadeState) -> dict[int, Growth]:
    """By exit, against the counters kept on `agent`."""
    before = agent.exit_counters.get("exits", {})
    last = agent.exit_counters.get("at")
    seconds = (state.updated_at - datetime.fromisoformat(last)).total_seconds() if last else 0.0
    return {way.number: _growth(way, before.get(str(way.number)), seconds) for way in state.exits}


def _growth(way: ExitState, before: list[int] | None, seconds: float) -> Growth:
    """A counter smaller than before has started again from zero, with the tunnel."""
    now = (way.bytes_out, way.bytes_in)
    passed = [
        new - old if new >= old else new for new, old in zip(now, before or (0, 0), strict=True)
    ]
    known = before is not None and seconds > 0
    return Growth(sum(passed), max(passed) * 8 / seconds / 1e6 if known else None)


def _counters(state: CascadeState) -> dict[str, object]:
    exits = {str(way.number): [way.bytes_out, way.bytes_in] for way in state.exits}
    return {"at": state.updated_at.isoformat(), "exits": exits}


def _add(number: int, total: int) -> None:
    today = timezone.localdate()
    day, created = ExitDay.objects.get_or_create(exit_id=number, day=today)
    ExitDay.objects.filter(pk=day.pk).update(used=F("used") + total)
    if created:
        _forget_old(number, today)
    way = Exit.objects.get(pk=number)
    if way.used_up:
        _tell_used_up(way, way.used - total)


def _forget_old(number: int, today: date) -> None:
    ExitDay.objects.filter(exit=number, day__lt=today - _KEPT).delete()


def _tell_used_up(way: Exit, before: int) -> None:
    """Tell it once for the month and the limit, and take the exit from its servers at once."""
    assert way.monthly_limit is not None
    if way.limit_action == LimitAction.SWITCH_OFF and before < way.monthly_limit:
        request_sync(way.rules.values_list("server_id", flat=True))
    data = {
        "exit": way.name,
        "limit_gb": round(way.monthly_limit / GIGABYTE, 3),
        "until": way.period_end.isoformat(),
    }
    key = f"{Event.CASCADE_EXIT_LIMIT}:{way.pk}:{way.period_start}:{way.monthly_limit}"
    emit(Event.CASCADE_EXIT_LIMIT, data, key=key)
