"""Background work on a role of a server, such as its relay or its cascade agent: whether an
operation of the role is under way, which of them to repeat, and one sync per transaction."""

from abc import ABC, abstractmethod
from collections.abc import Iterable
from typing import Self

from django.db import transaction

from apps.operations.models import Operation, OperationStatus
from apps.ssh.errors import ErrorCode


class ServerOperations:
    """The operations of one role; each names its server in the `server_id` parameter."""

    def __init__(self, kinds: Iterable[str]) -> None:
        self._kinds = frozenset(kinds)

    def busy(self, server_id: int) -> bool:
        """An operation on the role runs or waits: a sync would race with it."""
        return Operation.objects.filter(
            kind__in=self._kinds,
            status__in=(OperationStatus.PENDING, OperationStatus.RUNNING),
            params__server_id=server_id,
        ).exists()

    def blocked_by(self, operation: Operation) -> set[int]:
        """The servers whose last operation of the role found a server busy while `operation` ran.

        That operation may have held the lock; now that it is over, a sync need not wait for the
        next minute. An operation of the role never answers for itself: an update that finds a
        server busy again waits for the next operation to finish, so it is not repeated in a
        loop, and one finished operation gives each server one more try at most.
        """
        if operation.kind in self._kinds or operation.started_at is None:
            return set()
        own = Operation.objects.filter(kind__in=self._kinds)
        failed = own.filter(
            status=OperationStatus.FAILED,
            error_code=ErrorCode.SERVER_BUSY,
            finished_at__gte=operation.started_at,
        )
        servers = set()
        for server_id in set(failed.values_list("params__server_id", flat=True)):
            last = own.filter(params__server_id=server_id).latest("created_at", "pk")
            if last.status == OperationStatus.FAILED and last.error_code == ErrorCode.SERVER_BUSY:
                servers.add(server_id)
        return servers


class ServerSyncBatch(ABC):
    """The servers one transaction changed; on commit it sends one sync for all of them.

    The batch waits among the commit callbacks of the transaction, so a rolled back transaction
    or savepoint drops it with its other callbacks. Each role has a batch class of its own.
    """

    def __init__(self) -> None:
        self.servers: set[int] = set()
        self.sent = False

    def __call__(self) -> None:
        self.sent = True
        self.send(sorted(self.servers))

    @abstractmethod
    def send(self, servers: list[int]) -> None:
        """Start the sync of these servers in the background."""

    @classmethod
    def add(cls, servers: set[int]) -> None:
        """Add the servers to the batch of the current transaction, queueing one if it has none."""
        if waiting := cls._waiting():
            waiting.servers |= servers
            return
        batch = cls()
        batch.servers |= servers
        # Outside a transaction on_commit runs the batch at once, so it must already hold them.
        transaction.on_commit(batch)

    @classmethod
    def _waiting(cls) -> Self | None:
        callbacks = (func for _, func, _ in transaction.get_connection().run_on_commit)
        batches = (func for func in callbacks if isinstance(func, cls))
        return next((batch for batch in batches if not batch.sent), None)
