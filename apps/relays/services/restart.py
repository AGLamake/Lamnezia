"""Restart of the relay container by the button, until its agent reports again."""

from contextlib import ExitStack

from django.utils.translation import gettext as _

from amnezia_core.errors import AmneziaFormatError
from amnezia_core.relay import RelayState
from apps.operations.services.context import OperationContext
from apps.operations.services.waiting import wait_until
from apps.relays.errors import RelayError, RelayErrorCode
from apps.relays.models import Relay
from apps.relays.services.container import NAME, RelayContainer
from apps.relays.services.monitor import STATE_PATH
from apps.servers.services.connection import connect
from apps.ssh.errors import SshError
from apps.ssh.services import RemoteHost

# The agent writes its state after a round of checks: a minute for its start and three rounds.
_START_SECONDS = 60
_ROUNDS = 3
_POLL_SECONDS = 3


class RelayRestart:
    """`docker restart` of the relay, then a fresh state with every client interface up."""

    def __init__(self, relay: Relay, ctx: OperationContext) -> None:
        self._relay = relay
        self._ctx = ctx

    def run(self) -> None:
        with ExitStack() as stack:
            with self._ctx.step(_("Connect to the server")):
                host = stack.enter_context(connect(self._relay.server))
            with self._ctx.step(_("Wait for other operations on the server")):
                stack.enter_context(host.lock())
            since = self._restart(host)
            self._wait_for_agent(host, since)

    def _restart(self, host: RemoteHost) -> int:
        """Restart the container; the server's time right after, so older states do not count."""
        with self._ctx.step(_("Restart the relay container")):
            if not RelayContainer(host, self._ctx).exists:
                raise RelayError(RelayErrorCode.NOT_INSTALLED, NAME)
            host.docker("restart", NAME)
            return int(host.run("date +%s"))

    def _wait_for_agent(self, host: RemoteHost, since: int) -> None:
        with self._ctx.step(_("Wait for the relay agent")):
            timeout = _START_SECONDS + _ROUNDS * self._relay.check_interval
            ready = lambda: self._reports(host, since)  # noqa: E731
            if not wait_until(ready, timeout=timeout, interval=_POLL_SECONDS):
                raise RelayError(RelayErrorCode.NOT_BACK, NAME)
            self._ctx.log(_("The agent runs and the interfaces are up."))

    @staticmethod
    def _reports(host: RemoteHost, since: int) -> bool:
        try:
            content = host.container(NAME).read_file(STATE_PATH)
            state = RelayState.parse(content.decode(errors="replace"))
        except (SshError, AmneziaFormatError):
            return False
        fresh = state.updated_at.timestamp() >= since
        return fresh and all(group.client_alive is not False for group in state.groups)
