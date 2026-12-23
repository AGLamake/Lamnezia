"""Beat tasks of the protocols: old outcomes of speed tests, the metadata block and the exit
address rule of old servers."""

from celery import shared_task
from django.utils import timezone

from apps.core.models import Cleanup
from apps.protocols.services import exit_address, metadata_block
from apps.protocols.services.speed_results import kept, prune


@shared_task(name="protocols.prune_speed_results")
def prune_speed_results() -> int:
    return Cleanup.record("protocols.prune_speed_results", prune(timezone.now() - kept()))


@shared_task(name="protocols.metadata_catch_up")
def metadata_catch_up() -> int:
    """Close the servers without the current metadata block script; the operations started."""
    return len(metadata_block.catch_up())


@shared_task(name="protocols.exit_address_catch_up")
def exit_address_catch_up() -> int:
    """Bring the current script of the exit address to the servers; the operations started."""
    return len(exit_address.catch_up())
