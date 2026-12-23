"""A panel server with a fake AmneziaWG on it for the tests of managed exits."""

from collections.abc import Iterator
from contextlib import contextmanager

import pytest
from django.utils import timezone

from amnezia_core.awg import AWG_CLIENTS_TABLE_PATH
from apps.cascade.models import CascadeAgent, Exit, ExitKind
from apps.groups.tests.conftest import LEADER_FILES, LEADER_HOST, fake_server, instance_of
from apps.protocols.models import ProtocolInstance
from apps.protocols.tests.awg_case import server_config
from apps.protocols.tests.fake_awg import FakeAwgServer
from apps.servers.models import Server
from apps.ssh.errors import ErrorCode, SshError
from apps.ssh.services import RemoteHost


class ExitServer:
    """The exit server, its record in the panel and what runs on it. `down` on for one that does
    not answer."""

    def __init__(self) -> None:
        self.awg: FakeAwgServer = fake_server(LEADER_FILES)
        self.instance: ProtocolInstance = instance_of(LEADER_HOST, LEADER_FILES)
        self.down = False

    def install(self, monkeypatch: pytest.MonkeyPatch) -> None:
        @contextmanager
        def connect(server: Server) -> Iterator[RemoteHost]:
            assert server.host == LEADER_HOST
            if self.down:
                raise SshError(ErrorCode.HOST_UNREACHABLE, server.host)
            yield self.awg.host()

        monkeypatch.setattr("apps.cascade.services.exit_peers.connect", connect)

    @property
    def peers(self) -> dict[str, str]:
        """The addresses of the peers on the server, by public key."""
        return {peer.public_key: str(peer.addresses[0]) for peer in server_config(self.awg).peers}

    @property
    def clients_table(self) -> str:
        return self.awg.container_files[AWG_CLIENTS_TABLE_PATH].decode()

    def exit(self) -> Exit:
        return Exit.objects.create(name="Frankfurt", kind=ExitKind.MANAGED, instance=self.instance)


def installed(server: Server, **fields: object) -> CascadeAgent:
    return CascadeAgent.objects.create(server=server, installed_at=timezone.now(), **fields)
