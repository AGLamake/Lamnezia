"""Traffic of the exits: the bytes a reading of an agent adds to the hours of the exits and of
their keys, the speeds, and the news of a used up month."""

from collections.abc import Collection, Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta

from django.db import transaction
from django.db.models import F
from django.utils import timezone

from amnezia_core.cascade_load import Slot
from amnezia_core.cascade_state import CascadeState
from apps.cascade.models import (
    CascadeAgent,
    Exit,
    ExitKeyTrafficHourly,
    ExitTrafficHourly,
    HourlyTraffic,
    LimitAction,
)
from apps.cascade.receivers import request_sync
from apps.cascade.services.exit_counters import AgentCounters, Volume
from apps.cascade.services.exit_keys import keys_by_client
from apps.notifications.events import Event
from apps.notifications.services.delivery import emit

GIGABYTE = 1024**3
# A month and the one before it, so another first day of the month still finds its traffic.
_KEPT = timedelta(days=62)


@dataclass(frozen=True)
class Growth:
    """What passed through an exit between two readings: bytes both ways and the speed of the
    busier way in Mbit/s; the first reading of a run of the agent has no speed."""

    total: int
    speed: float | None


def growth(agent: CascadeAgent, state: CascadeState) -> dict[int, Growth]:
    """By exit, against the counters kept on `agent`."""
    before = AgentCounters.load(agent.exit_counters)
    seconds = (state.updated_at - before.at).total_seconds() if before.at else 0.0
    found = {}
    for number, passed in before.read(state).exits_since(before).items():
        busier = max(passed.bytes_out, passed.bytes_in)
        known = before.knows(number, state.started) and seconds > 0
        found[number] = Growth(passed.total, busier * 8 / seconds / 1e6 if known else None)
    return found


@transaction.atomic
def count_traffic(
    agent: CascadeAgent, state: CascadeState, names: Mapping[int, str], at: datetime
) -> None:
    """Add the traffic since the last reading to the hour of `at` for the exits in `names` and
    for the keys on them, and keep the new counters on `agent`."""
    # Locked: two readings of one agent must not add the same bytes.
    kept = (
        CascadeAgent.objects.select_for_update()
        .filter(pk=agent.pk)
        .values_list("exit_counters", flat=True)
        .first()
    )
    if kept is None:
        return
    before = AgentCounters.load(kept)
    # A reading older than the one counted: the counters are cumulative, the next one has it all.
    if before.at and state.updated_at <= before.at:
        return
    now = before.read(state)
    agent.exit_counters = now.to_json()
    agent.save(update_fields=["exit_counters"])
    # Local hours, so that a month starts at a midnight in every time zone.
    hour = timezone.localtime(at).replace(minute=0, second=0, microsecond=0)
    exits = {
        number: passed
        for number, passed in now.exits_since(before).items()
        if number in names and passed.total
    }
    _add_exits(hour, exits)
    _add_keys(hour, agent.server_id, now.clients_since(before), names)


def _add_exits(hour: datetime, passed: Mapping[int, Volume]) -> None:
    ways = Exit.objects.in_bulk(passed)
    used = {number: way.used for number, way in ways.items()}
    going_on = ExitTrafficHourly.objects.filter(hour=hour, exit__in=ways)
    opened = ways.keys() - set(going_on.values_list("exit_id", flat=True))
    _add(ExitTrafficHourly, hour, {(number,): item for number, item in passed.items()})
    if opened:
        _forget_old(opened, hour)
    for number, way in ways.items():
        if way.used_up:
            _tell_used_up(way, used[number])


def _add_keys(
    hour: datetime, server_id: int, passed: Mapping[Slot, Volume], names: Mapping[int, str]
) -> None:
    found = {slot: item for slot, item in passed.items() if slot[1] in names and item.total}
    keys = keys_by_client(server_id, {client for client, _number in found})
    volumes: dict[tuple[int, ...], Volume] = {}
    for (client, number), item in found.items():
        if key := keys.get(client):
            volumes[number, key] = volumes.get((number, key), Volume()) + item
    _add(ExitKeyTrafficHourly, hour, volumes)


def _add(
    model: type[HourlyTraffic], hour: datetime, volumes: Mapping[tuple[int, ...], Volume]
) -> None:
    """Add to the rows of the hour, one per `model.grouped_by`, with a few queries for all."""
    if not volumes:
        return
    names = model.grouped_by
    # In one order: two agents may add to the same rows at once.
    missing = [model(hour=hour, **dict(zip(names, key, strict=True))) for key in sorted(volumes)]
    model._default_manager.bulk_create(missing, ignore_conflicts=True)
    wanted = {f"{name}__in": {key[i] for key in volumes} for i, name in enumerate(names)}
    changed = []
    for row in model._default_manager.filter(hour=hour, **wanted).order_by(*names):
        if added := volumes.get(tuple(getattr(row, name) for name in names)):
            row.bytes_out = F("bytes_out") + added.bytes_out
            row.bytes_in = F("bytes_in") + added.bytes_in
            changed.append(row)
    model._default_manager.bulk_update(changed, ["bytes_out", "bytes_in"])


def _forget_old(exits: Collection[int], hour: datetime) -> None:
    for model in (ExitTrafficHourly, ExitKeyTrafficHourly):
        model._default_manager.filter(exit__in=exits, hour__lt=hour - _KEPT).delete()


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
