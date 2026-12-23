"""Background task of the network lists: their daily update."""

from celery import shared_task
from django.utils import timezone

from apps.netlists.services.update import ListUpdate


@shared_task(name="netlists.update")
def update() -> None:
    """Hourly: the lists due for their daily update, and those that failed."""
    run = ListUpdate.from_settings(timezone.now())
    run.run(run.due())
