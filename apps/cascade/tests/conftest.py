"""Fixtures of the cascade tests: a network and a Docker in memory for the agent, and a fake
server for the operations of the panel."""

import json
from collections.abc import Callable, Iterator
from contextlib import contextmanager

import pytest

from amnezia_core.keys import KeyPair
from apps.accounts.models import User
from apps.cascade.models import Exit, ExitKind
from apps.cascade.services.deployment import start as start_cascade
from apps.cascade.tests.exit_case import ExitServer
from apps.cascade.tests.fake_network import FakeDocker, FakeNetwork
from apps.cascade.tests.fake_server import FakeCascadeServer
from apps.groups.tests import conftest as groups
from apps.operations.models import Operation
from apps.protocols.models import InstanceOrigin, ProtocolInstance
from apps.protocols.tests.awg_case import Start
from apps.servers.models import Server
from apps.servers.tests.factories import ServerFactory
from apps.ssh.errors import ErrorCode, SshError
from apps.ssh.services import RemoteHost

# The fixtures of the group tests, by name for pytest.
admin, start = groups.admin, groups.start


@pytest.fixture
def network(monkeypatch: pytest.MonkeyPatch) -> FakeNetwork:
    fake = FakeNetwork()
    fake.install(monkeypatch)
    return fake


@pytest.fixture
def docker() -> FakeDocker:
    return FakeDocker()


@pytest.fixture
def server() -> Server:
    """A server with AmneziaWG 2.0, the entry number 1."""
    server: Server = ServerFactory()
    instance_on(server, "amnezia-awg2", subnet="10.8.1.0/24")
    return server


@pytest.fixture
def cascade_fake() -> FakeCascadeServer:
    return FakeCascadeServer()


@pytest.fixture
def exit_server(monkeypatch: pytest.MonkeyPatch) -> ExitServer:
    """Another server of the panel, to go out through."""
    fake = ExitServer()
    fake.install(monkeypatch)
    return fake


@pytest.fixture
def run(
    server: Server,
    cascade_fake: FakeCascadeServer,
    admin: User,
    start: Start,
    monkeypatch: pytest.MonkeyPatch,
) -> Callable[..., Operation]:
    """Run an operation of this kind on the cascade of the server."""

    @contextmanager
    def connect(server: Server) -> Iterator[RemoteHost]:
        if cascade_fake.down:
            raise SshError(ErrorCode.HOST_UNREACHABLE, server.host)
        yield cascade_fake.host()

    monkeypatch.setattr("apps.cascade.services.deployment.connect", connect)

    def runner(kind: str, confirmed: tuple[str, ...] | list[str] = ()) -> Operation:
        return start(lambda: start_cascade(kind, server, user=admin, confirmed=confirmed))

    return runner


def instance_on(server: Server, container: str, *, subnet: str) -> ProtocolInstance:
    pair = KeyPair.generate()
    return ProtocolInstance.objects.create(
        server=server,
        container=container,
        port=51820 + server.instances.count(),
        subnet=subnet,
        params={},
        public_key=pair.public_key,
        private_key=pair.private_key,
        origin=InstanceOrigin.IMPORTED,
    )


def socks_exit(name: str) -> Exit:
    settings = {"username": "lamp", "password": "s3cret", "udp": False}
    return Exit.objects.create(
        name=name,
        kind=ExitKind.SOCKS5,
        host="198.51.100.7",
        port=1080,
        settings=json.dumps(settings),
    )
