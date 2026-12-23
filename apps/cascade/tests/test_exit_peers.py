"""Exits through a panel server: their service peers there, and the settings the agent gets."""

from collections.abc import Callable

import pytest

from amnezia_core.cascade import CascadeConfig
from amnezia_core.cascade_exits import AwgExit
from amnezia_core.keys import KeyPair
from apps.accounts.models import User
from apps.cascade.errors import CascadeError, CascadeErrorCode
from apps.cascade.models import CascadeAgent, Exit, ExitPeer
from apps.cascade.services.config import CascadePlan
from apps.cascade.services.deployment import INSTALL_KIND, REMOVE_KIND, UPDATE_KIND, sync_agents
from apps.cascade.services.exit_peers import PEER_NAME, delete_exit, lacking_exits
from apps.cascade.services.exits import create_managed, exit_candidates, remove_exit, start_place
from apps.cascade.tests.exit_case import ExitServer, installed
from apps.cascade.tests.fake_server import CONFIG, FakeCascadeServer
from apps.cascade.tests.test_config import through
from apps.groups.models import ServerGroup
from apps.groups.services.membership import create_group
from apps.keys.services.service_peers import service_peers
from apps.operations.models import Operation, OperationStatus
from apps.protocols.models import ProtocolInstance
from apps.protocols.tests.awg_case import OnCommit, Start
from apps.servers.models import Server
from apps.servers.tests.factories import ServerFactory
from apps.ssh.errors import ErrorCode
from apps.traffic.services.targets import peer_owners

pytestmark = pytest.mark.django_db

Run = Callable[..., Operation]
Place = Callable[[], ExitPeer]


@pytest.fixture
def agent(server: Server) -> CascadeAgent:
    return installed(server)


@pytest.fixture
def way(exit_server: ExitServer) -> Exit:
    return exit_server.exit()


@pytest.fixture
def place(agent: CascadeAgent, way: Exit, admin: User, start: Start) -> Place:
    """Put the service peer of the agent on the exit server."""

    def runner() -> ExitPeer:
        succeeded(start(lambda: start_place(agent, way, user=admin)))
        return ExitPeer.objects.get(exit=way, agent=agent)

    return runner


@pytest.fixture
def take_off(server: Server, way: Exit, admin: User, start: Start) -> Run:
    """Remove the exit; with `forget`, from the panel only."""

    def launch(*, forget: bool) -> Operation:
        operation = remove_exit(server, way, user=admin, forget=forget)
        assert operation is not None
        return operation

    return lambda *, forget=False: start(lambda: launch(forget=forget))


@pytest.fixture
def in_use(server: Server, way: Exit, run: Run) -> Exit:
    """The exit of a rule on a server with the cascade."""
    through(server, way)
    succeeded(run(INSTALL_KIND))
    return way


def succeeded(operation: Operation) -> None:
    assert operation.status == OperationStatus.SUCCEEDED, operation.error_message


def awg_exit(server: Server) -> AwgExit:
    settings = CascadePlan.of(server).config.exits[0].way
    assert isinstance(settings, AwgExit)
    return settings


def test_one_button_makes_an_exit_with_its_service_peer(
    agent: CascadeAgent, exit_server: ExitServer, admin: User, start: Start
) -> None:
    clients = exit_server.peers

    succeeded(start(lambda: create_managed(agent, exit_server.instance.pk, user=admin)))

    way = Exit.objects.get()
    peer = way.peers.get()
    assert way.name == exit_server.instance.server.name
    assert exit_server.peers == {**clients, peer.public_key: str(peer.address)}
    assert str(peer.address) not in clients.values()
    assert PEER_NAME in exit_server.clients_table


def test_the_agent_goes_by_the_settings_of_the_exit_server(
    server: Server, way: Exit, exit_server: ExitServer, place: Place
) -> None:
    through(server, way)
    peer = place()

    found, instance = awg_exit(server), exit_server.instance

    assert str(found.endpoint) == f"{instance.server.host}:{instance.port}"
    assert str(found.address) == f"{peer.address}/32"
    assert KeyPair.from_private_key(found.private_key).public_key == peer.public_key
    assert (found.server_public_key, found.preshared_key) == (
        instance.public_key,
        instance.preshared_key,
    )
    assert found.awg_params["Jc"] == instance.params["Jc"]


def test_putting_the_peer_again_changes_nothing(place: Place, exit_server: ExitServer) -> None:
    first, peers = place(), exit_server.peers

    again = place()

    assert (again.pk, again.address, exit_server.peers) == (first.pk, first.address, peers)


def test_a_peer_lost_on_the_server_comes_back_with_its_address(
    place: Place, exit_server: ExitServer
) -> None:
    clients, lost = exit_server.awg.container_files.copy(), place()
    exit_server.awg.container_files.update(clients)
    assert lost.public_key not in exit_server.peers

    place()

    assert exit_server.peers[lost.public_key] == str(lost.address)


def test_the_address_follows_the_subnet_of_the_server(place: Place) -> None:
    peer = place()
    before = str(peer.address)

    ProtocolInstance.objects.filter(managed_exit=peer.exit_id).update(subnet="10.44.0.0/24")

    peer = ExitPeer.objects.get()
    assert str(peer.address) == f"10.44.0.{before.rsplit('.', 1)[1]}"


def test_a_removed_container_turns_the_exit_off_and_takes_no_peer(
    agent: CascadeAgent, way: Exit, place: Place, admin: User, start: Start
) -> None:
    through(agent.server, way)
    peer = place()
    ProtocolInstance.objects.filter(managed_exit=way).update(
        container_removed_at=agent.installed_at
    )

    operation = start(lambda: start_place(agent, way, user=admin))

    assert operation.error_code == CascadeErrorCode.EXIT_REMOVED
    assert not ExitPeer.objects.get(pk=peer.pk).to_core().enabled
    assert lacking_exits(agent) == []


def test_an_address_out_of_the_known_subnet_is_not_trusted(
    agent: CascadeAgent, way: Exit, admin: User, start: Start
) -> None:
    ProtocolInstance.objects.filter(managed_exit=way).update(subnet="10.44.0.0/24")

    operation = start(lambda: start_place(agent, way, user=admin))

    assert operation.error_code == CascadeErrorCode.EXIT_SUBNET
    assert ExitPeer.objects.get().host_number is None


def test_removing_the_exit_takes_off_every_service_peer(
    exit_server: ExitServer, place: Place, take_off: Run
) -> None:
    clients = exit_server.peers
    place()
    ExitPeer.objects.update(agent=None)  # left over from a removed cascade
    place()
    assert len(exit_server.peers) == len(clients) + 2

    succeeded(take_off())

    assert exit_server.peers == clients
    assert PEER_NAME not in exit_server.clients_table
    assert not Exit.objects.exists()


def test_a_silent_server_keeps_the_exit_unless_it_is_forgotten(
    exit_server: ExitServer, place: Place, take_off: Run
) -> None:
    place()
    exit_server.down = True

    failed = take_off()
    assert failed.error_code == ErrorCode.HOST_UNREACHABLE
    assert ExitPeer.objects.count() == 1

    succeeded(take_off(forget=True))
    assert not Exit.objects.exists()


def test_an_exit_of_a_rule_is_not_removed(server: Server, way: Exit, admin: User) -> None:
    through(server, way)

    removals: list[Callable[[], object]] = [
        lambda: remove_exit(server, way, user=admin),
        lambda: delete_exit(way),
    ]
    for removal in removals:
        with pytest.raises(CascadeError) as error:
            removal()
        assert error.value.code == CascadeErrorCode.EXIT_IN_USE
    assert not Operation.objects.exists()


def test_operations_on_a_removed_exit_do_nothing(
    agent: CascadeAgent, way: Exit, admin: User, start: Start
) -> None:
    def launched(launch: Callable[[], Operation]) -> Operation:
        operation = launch()
        Exit.objects.all().delete()
        return operation

    succeeded(start(lambda: launched(lambda: start_place(agent, way, user=admin))))


def test_only_a_free_protocol_of_another_server_may_be_an_exit(
    server: Server, exit_server: ExitServer, admin: User
) -> None:
    assert list(exit_candidates(server)) == [exit_server.instance]
    assert exit_server.instance not in exit_candidates(exit_server.instance.server)

    create_group(ServerGroup(name="Europe"), exit_server.instance, actor=admin)
    assert not exit_candidates(server)


def test_a_protocol_is_an_exit_once(
    agent: CascadeAgent, way: Exit, exit_server: ExitServer, admin: User
) -> None:
    with pytest.raises(CascadeError) as error:
        create_managed(agent, exit_server.instance.pk, user=admin)

    assert error.value.code == CascadeErrorCode.EXIT_TAKEN


def test_a_taken_name_gets_a_number(
    agent: CascadeAgent, way: Exit, exit_server: ExitServer, admin: User
) -> None:
    other = ProtocolInstance.objects.get(pk=exit_server.instance.pk)
    other.pk, other.server = None, ServerFactory(name=way.name)
    other.save()

    create_managed(agent, other.pk, user=admin)

    assert Exit.objects.get(instance=other).name == f"{way.name} 2"


def test_the_keys_and_the_traffic_know_the_service_peers(
    place: Place, exit_server: ExitServer, way: Exit
) -> None:
    peer = place()

    assert service_peers.of(exit_server.instance.source) == {peer.public_key}
    assert service_peers.addresses(exit_server.instance.source) == [peer.address]
    assert service_peers.of("servers:1") == set()
    assert service_peers.among([peer.public_key, "other"]) == {peer.public_key}
    assert dict(peer_owners)[peer.public_key] == f"exit:{way.pk}"


def test_the_agent_gets_no_exit_without_a_peer_or_to_its_own_server(
    server: Server, way: Exit, exit_server: ExitServer
) -> None:
    for entry, reason in ((server, "no service peer"), (exit_server.instance.server, "itself")):
        through(entry, way)
        with pytest.raises(CascadeError) as error:
            CascadePlan.of(entry)
        assert reason in error.value.detail


def test_installing_puts_the_peers_of_the_rules(
    server: Server, way: Exit, exit_server: ExitServer, cascade_fake: FakeCascadeServer, run: Run
) -> None:
    through(server, way)

    succeeded(run(INSTALL_KIND))

    config = CascadeConfig.from_json(cascade_fake.files[CONFIG].decode())
    assert [item.number for item in config.exits] == [way.pk]
    assert way.peers.get().public_key in exit_server.peers


@pytest.mark.parametrize("down", [False, True])
def test_removing_the_cascade_takes_its_peers_off(
    server: Server, way: Exit, exit_server: ExitServer, run: Run, *, down: bool
) -> None:
    rule = through(server, way)
    clients = exit_server.peers
    succeeded(run(INSTALL_KIND))
    rule.delete()
    exit_server.down = down

    succeeded(run(REMOVE_KIND))

    assert not CascadeAgent.objects.exists()
    if down:
        assert way.peers.get().agent is None  # goes with the exit
    else:
        assert exit_server.peers == clients
        assert not way.peers.exists()


def test_a_rule_through_a_new_exit_starts_one_update(
    agent: CascadeAgent, way: Exit, monkeypatch: pytest.MonkeyPatch
) -> None:
    through(agent.server, way)
    monkeypatch.setattr(Server, "online", True)

    sync_agents()
    assert Operation.objects.filter(kind=UPDATE_KIND).count() == 1

    # The update failed: it is not repeated by the minute.
    Operation.objects.update(status=OperationStatus.FAILED, finished_at=agent.installed_at)
    sync_agents()
    assert Operation.objects.filter(kind=UPDATE_KIND).count() == 1


def test_an_exit_server_that_does_not_answer_is_waited_for(
    agent: CascadeAgent, way: Exit, monkeypatch: pytest.MonkeyPatch
) -> None:
    through(agent.server, way)
    monkeypatch.setattr(Server, "online", False)

    sync_agents()

    agent.refresh_from_db()
    assert "does not answer" in agent.sync_error
    assert not Operation.objects.exists()

    monkeypatch.setattr(Server, "online", True)
    sync_agents()
    assert Operation.objects.filter(kind=UPDATE_KIND).exists()


@pytest.mark.parametrize("changed", ["host", "port"])
def test_a_change_of_the_exit_server_reaches_the_agent(
    in_use: Exit,
    exit_server: ExitServer,
    cascade_fake: FakeCascadeServer,
    django_capture_on_commit_callbacks: OnCommit,
    *,
    changed: str,
) -> None:
    instance = exit_server.instance

    with django_capture_on_commit_callbacks(execute=True):
        if changed == "host":
            instance.server.host = "203.0.113.99"
            instance.server.save(update_fields=["host"])
        else:
            instance.port = 40404
            instance.save(update_fields=["port"])

    settings = CascadeConfig.from_json(cascade_fake.files[CONFIG].decode()).exits[0].way
    assert isinstance(settings, AwgExit)
    assert str(settings.endpoint) == f"{instance.server.host}:{instance.port}"
