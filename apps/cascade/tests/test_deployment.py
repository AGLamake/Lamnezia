"""Installing, updating and removing the cascade agent, and the sync, on a fake server."""

import json
from collections.abc import Callable

import pytest
from django.db import transaction
from django.utils import timezone
from pytest import MonkeyPatch

from amnezia_core.cascade import CascadeConfig
from apps.accounts.models import Role, User
from apps.accounts.tests.factories import UserFactory
from apps.audit.models import AuditEvent
from apps.cascade.errors import CascadeError, CascadeErrorCode
from apps.cascade.models import CascadeAgent, CascadeRule, RuleAction
from apps.cascade.services import container, deployment
from apps.cascade.services.deployment import INSTALL_KIND, REMOVE_KIND, UPDATE_KIND, sync_agents
from apps.cascade.services.guard_scripts import FILES
from apps.cascade.services.image import FOLDER, NETWORK, agent_source
from apps.cascade.tests.conftest import instance_on
from apps.cascade.tests.fake_server import CONFIG, FakeCascadeServer
from apps.operations.models import Operation, OperationStatus
from apps.protocols.tests.awg_case import OnCommit
from apps.servers.models import Server
from apps.servers.services.staff import ServerStaff, ServerStaffError
from apps.ssh.errors import ErrorCode

pytestmark = pytest.mark.django_db

Run = Callable[..., Operation]


def config_of(fake: FakeCascadeServer) -> CascadeConfig:
    return CascadeConfig.from_json(fake.files[CONFIG].decode())


def block_rule(server: Server) -> CascadeRule:
    return CascadeRule.objects.create(server=server, action=RuleAction.BLOCK)


def test_install_sets_the_guard_before_the_agent_and_writes_the_settings(
    server: Server, cascade_fake: FakeCascadeServer, run: Run
) -> None:
    operation = run(INSTALL_KIND)

    assert operation.status == OperationStatus.SUCCEEDED, operation.error_message
    assert cascade_fake.log == ["guard on", "run", "write config.json", "write agent.py"]
    assert {path for path, _, _ in FILES} <= cascade_fake.host_files.keys()
    assert cascade_fake.files[f"{FOLDER}/agent.py"] == agent_source()
    assert [entry.container for entry in config_of(cascade_fake).entries] == ["amnezia-awg2"]
    assert cascade_fake.locks == 1
    agent = CascadeAgent.objects.get(server=server)
    assert agent.installed and not agent.agent_outdated and not agent.image_outdated
    assert AuditEvent.objects.filter(action=INSTALL_KIND).exists()


@pytest.mark.parametrize(
    ("fields", "code"),
    [
        ({"systemd": False}, CascadeErrorCode.NO_SYSTEMD),
        ({"tun": False}, CascadeErrorCode.NO_TUN),
        ({"kernel": "5.4.0-150-generic"}, CascadeErrorCode.OLD_KERNEL),
        ({"kernel": "4.19.0"}, CascadeErrorCode.OLD_KERNEL),
    ],
)
def test_a_server_that_cannot_run_the_cascade_is_refused_untouched(
    server: Server,
    cascade_fake: FakeCascadeServer,
    run: Run,
    fields: dict[str, object],
    code: CascadeErrorCode,
) -> None:
    for name, value in fields.items():
        setattr(cascade_fake, name, value)

    assert run(INSTALL_KIND).error_code == code

    assert not cascade_fake.log and not cascade_fake.locks
    assert not CascadeAgent.objects.get(server=server).installed


def test_nftables_is_installed_when_the_host_lacks_it(
    cascade_fake: FakeCascadeServer, run: Run
) -> None:
    cascade_fake.commands.discard("nft")

    assert run(INSTALL_KIND).status == OperationStatus.SUCCEEDED
    assert "nft" in cascade_fake.commands


def test_other_containers_wait_for_a_confirmation(
    server: Server, cascade_fake: FakeCascadeServer, run: Run
) -> None:
    cascade_fake.others += ["amnezia-xray", "blog"]

    assert run(INSTALL_KIND).error_code == CascadeErrorCode.FOREIGN_CONTAINERS
    assert not cascade_fake.log
    assert CascadeAgent.objects.get(server=server).foreign == ["amnezia-xray", "blog"]

    assert run(INSTALL_KIND, confirmed=["amnezia-xray"]).status == OperationStatus.FAILED
    assert CascadeAgent.objects.get(server=server).foreign == ["blog"]


def test_confirmed_containers_are_not_asked_about_again(
    server: Server, cascade_fake: FakeCascadeServer, run: Run
) -> None:
    cascade_fake.others.append("blog")

    assert run(INSTALL_KIND, confirmed=["blog"]).status == OperationStatus.SUCCEEDED
    assert run(INSTALL_KIND).status == OperationStatus.SUCCEEDED
    assert CascadeAgent.objects.get(server=server).foreign == []


def test_an_update_writes_rule_files_before_the_config_and_drops_stale_ones(
    server: Server, cascade_fake: FakeCascadeServer, run: Run
) -> None:
    run(INSTALL_KIND)
    cascade_fake.files[f"{FOLDER}/networks-99.txt"] = b"192.0.2.0/24\n"
    rule = CascadeRule.objects.create(
        server=server, action=RuleAction.BLOCK, everywhere=False, networks=["198.51.100.0/24"]
    )
    cascade_fake.log.clear()

    assert run(UPDATE_KIND).status == OperationStatus.SUCCEEDED

    assert cascade_fake.log == ["guard on", f"write networks-{rule.pk}.txt", "write config.json"]
    assert cascade_fake.mine == ["config.json", f"networks-{rule.pk}.txt"]


def test_an_update_starts_a_stopped_container_and_refuses_a_missing_one(
    cascade_fake: FakeCascadeServer, run: Run
) -> None:
    run(INSTALL_KIND)
    cascade_fake.state = "exited"
    assert run(UPDATE_KIND).status == OperationStatus.SUCCEEDED
    assert cascade_fake.state == "running"

    cascade_fake.state = ""
    assert run(UPDATE_KIND).error_code == CascadeErrorCode.NOT_INSTALLED


def test_removal_releases_the_clients_before_the_agent_and_the_guard_go(
    server: Server, cascade_fake: FakeCascadeServer, run: Run
) -> None:
    run(INSTALL_KIND)
    cascade_fake.log.clear()

    assert run(REMOVE_KIND).status == OperationStatus.SUCCEEDED

    assert cascade_fake.log == ["write config.json", "rm", "guard off"]
    assert NETWORK not in cascade_fake.networks
    assert not CascadeAgent.objects.filter(server=server).exists()


def test_containers_a_dead_agent_did_not_release_are_restarted(
    server: Server, cascade_fake: FakeCascadeServer, run: Run, monkeypatch: MonkeyPatch
) -> None:
    run(INSTALL_KIND)
    monkeypatch.setattr(container, "RELEASE_TIMEOUT", 0)
    cascade_fake.agent_works = False
    cascade_fake.log.clear()

    assert run(REMOVE_KIND).status == OperationStatus.SUCCEEDED

    assert cascade_fake.log[-3:] == ["rm", "guard off", "restart amnezia-awg2"]
    assert not CascadeAgent.objects.filter(server=server).exists()


def test_removing_an_install_that_never_started_restarts_nothing(
    server: Server, cascade_fake: FakeCascadeServer, run: Run
) -> None:
    CascadeAgent.objects.create(server=server)

    assert run(REMOVE_KIND).status == OperationStatus.SUCCEEDED
    assert not any(line.startswith("restart") for line in cascade_fake.log)


def test_a_server_that_does_not_answer_loses_the_role(
    server: Server, cascade_fake: FakeCascadeServer, run: Run
) -> None:
    run(INSTALL_KIND)
    cascade_fake.down = True

    assert run(REMOVE_KIND).status == OperationStatus.SUCCEEDED
    assert not CascadeAgent.objects.filter(server=server).exists()


def test_an_update_needs_an_agent(server: Server, admin: User) -> None:
    with pytest.raises(CascadeError):
        deployment.start(UPDATE_KIND, server, user=admin)


def test_a_changed_rule_reaches_the_agent_by_itself(
    server: Server,
    cascade_fake: FakeCascadeServer,
    run: Run,
    django_capture_on_commit_callbacks: OnCommit,
) -> None:
    run(INSTALL_KIND)

    with django_capture_on_commit_callbacks(execute=True):
        rule = block_rule(server)
    assert [item.number for item in config_of(cascade_fake).rules] == [rule.pk]

    with django_capture_on_commit_callbacks(execute=True):
        rule.delete()
    assert not config_of(cascade_fake).rules


def test_a_new_protocol_becomes_an_entry_by_itself(
    server: Server,
    cascade_fake: FakeCascadeServer,
    run: Run,
    django_capture_on_commit_callbacks: OnCommit,
) -> None:
    run(INSTALL_KIND)

    with django_capture_on_commit_callbacks(execute=True):
        instance_on(server, "amnezia-wireguard", subnet="10.8.3.0/24")

    assert [entry.number for entry in config_of(cascade_fake).entries] == [1, 3]


def test_sync_starts_nothing_while_the_settings_match_or_an_operation_runs(
    server: Server, run: Run
) -> None:
    run(INSTALL_KIND)
    sync_agents()
    assert not Operation.objects.filter(kind=UPDATE_KIND).exists()

    block_rule(server)
    Operation.objects.create(kind=REMOVE_KIND, params={"server_id": server.pk})
    sync_agents()
    assert not Operation.objects.filter(kind=UPDATE_KIND).exists()


def test_settings_the_agent_would_not_take_are_told_on_the_card(server: Server, run: Run) -> None:
    run(INSTALL_KIND)
    rule = CascadeRule.objects.create(server=server, action=RuleAction.BLOCK, everywhere=False)

    sync_agents()

    assert CascadeAgent.objects.get(server=server).sync_error
    assert not Operation.objects.filter(kind=UPDATE_KIND).exists()
    rule.delete()
    sync_agents()
    assert CascadeAgent.objects.get(server=server).sync_error == ""


def test_an_update_that_found_the_server_busy_goes_again(
    server: Server,
    cascade_fake: FakeCascadeServer,
    run: Run,
    django_capture_on_commit_callbacks: OnCommit,
) -> None:
    run(INSTALL_KIND)
    # Without signals: their sync would wait in the transaction of the test.
    CascadeRule.objects.bulk_create([CascadeRule(server=server, action=RuleAction.BLOCK)])
    other = Operation.objects.create(kind="other", started_at=timezone.now(), params={})
    Operation.objects.create(
        kind=UPDATE_KIND,
        params={"server_id": server.pk},
        status=OperationStatus.FAILED,
        error_code=ErrorCode.SERVER_BUSY,
        finished_at=timezone.now(),
    )

    with django_capture_on_commit_callbacks(execute=True), transaction.atomic():
        other.finished_at = timezone.now()
        other.save(update_fields=["finished_at"])

    assert config_of(cascade_fake).rules


def test_the_config_does_not_reach_the_step_log(server: Server, run: Run) -> None:
    operation = run(INSTALL_KIND)
    log = json.dumps(list(operation.steps.values()), default=str)
    assert "private_key" not in log


def test_a_server_with_the_cascade_is_not_deleted(server: Server, admin: User) -> None:
    CascadeAgent.objects.create(server=server)
    server.instances.all().delete()

    with pytest.raises(ServerStaffError, match="remove the cascade on its card"):
        ServerStaff(server, admin).delete()

    owner = UserFactory(role=Role.OWNER)
    server.moderators.add(owner)
    with pytest.raises(ServerStaffError, match="ask an administrator"):
        ServerStaff(server, owner).delete()
