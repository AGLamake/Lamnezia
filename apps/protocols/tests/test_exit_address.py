"""The exit address: the scripts, the change and its rollback, the reset, the card."""

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from typing import Any

import pytest
from django.conf import settings
from django.test import Client
from django.utils import timezone

from amnezia_core.containers import AWG2
from apps.accounts.models import Role, User
from apps.accounts.tests.factories import UserFactory
from apps.audit.models import AuditEvent
from apps.operations.models import Operation, OperationStatus
from apps.operations.services.context import OperationContext
from apps.operations.tasks import run_operation
from apps.operations.tests.factories import OperationFactory
from apps.protocols.errors import SetupError, SetupErrorCode
from apps.protocols.models import ExitAddress, InstanceOrigin, ProtocolInstance
from apps.protocols.services import exit_address
from apps.protocols.services import exit_address_scripts as scripts
from apps.protocols.services.exit_address import ExitAddressSwitch
from apps.protocols.services.exit_address_scripts import ExitReading, ProbeReading
from apps.protocols.tests.fake_exit_host import SUBNETS, FakeExitHost
from apps.servers.models import Server, ServerSample
from apps.servers.tests.factories import ServerFactory
from apps.ssh.errors import ErrorCode, SshConnectionError
from apps.ssh.services import RemoteHost

pytestmark = pytest.mark.django_db

type OnCommit = Callable[..., Any]

MAIN = "203.0.113.10"
EXTRA = "203.0.113.20"


@pytest.fixture
def server() -> Server:
    return ServerFactory(name="Frankfurt")


@pytest.fixture
def host(monkeypatch: pytest.MonkeyPatch) -> FakeExitHost:
    fake = FakeExitHost()

    @contextmanager
    def connect(_server: Server) -> Iterator[RemoteHost]:
        yield fake.host()

    monkeypatch.setattr("apps.protocols.operations.connect", connect)
    return fake


@pytest.fixture
def admin_client(client: Client) -> Client:
    client.force_login(UserFactory(role=Role.ADMIN))
    return client


def switch(server: Server, host: FakeExitHost) -> tuple[ExitAddressSwitch, Operation]:
    operation = OperationFactory()
    return ExitAddressSwitch(server, host.host(), OperationContext(operation)), operation


def log_of(operation: Operation) -> str:
    return "\n".join(operation.steps.values_list("log", flat=True))


def awg_instance(server: Server) -> ProtocolInstance:
    return ProtocolInstance.objects.create(
        server=server,
        container=AWG2.name,
        port=55424,
        subnet="10.8.1.0/24",
        public_key="pub",
        private_key="priv",
        origin=InstanceOrigin.IMPORTED,
    )


# The scripts


def test_reading_keeps_the_interface_addresses_and_rule() -> None:
    reading = ExitReading.parse(
        "interface eth0\naddress 203.0.113.10\naddress 203.0.113.20\naddress 1.2.3.4; rm\n"
        "timer active\nsnat 203.0.113.20\nsubnets 172.17.0.0/16,172.29.172.0/24\n"
    )

    assert reading == ExitReading(
        "eth0", (MAIN, EXTRA), True, EXTRA, ("172.17.0.0/16", "172.29.172.0/24")
    )
    assert reading.sends_out(EXTRA)
    assert not reading.sends_out(MAIN)


def test_reading_without_the_timer_does_not_send_out() -> None:
    reading = ExitReading.parse("interface eth0\naddress 203.0.113.10\nsnat 203.0.113.10\n")

    assert not reading.sends_out(MAIN)
    assert ExitReading.parse("interface bad;name\n").interface == ""


def test_probe_reading() -> None:
    assert ProbeReading.parse("on yes\negress yes\n") == ProbeReading(True, True)
    assert ProbeReading.parse("on yes\negress no\n") == ProbeReading(True, False)
    assert ProbeReading.parse("") == ProbeReading(False, False)


@pytest.mark.parametrize("value", ["203.0.113.300", "1.2.3.4; reboot", "::1", "", "eth0"])
def test_only_an_ipv4_address_reaches_a_script(value: str) -> None:
    with pytest.raises(ValueError):
        scripts.probe(value)
    with pytest.raises(ValueError):
        scripts.script(value, "eth0")


def test_only_an_interface_name_reaches_the_script() -> None:
    with pytest.raises(ValueError):
        scripts.script(MAIN, "eth0; reboot")


def test_rule_runs_before_docker_masquerade_for_the_amnezia_bridges() -> None:
    script = scripts.script(EXTRA, "eth0")

    assert f"ADDRESS={EXTRA}\nINTERFACE=eth0\n" in script
    assert "type nat hook postrouting priority 99;" in script
    assert 'ip saddr { $subnets } oifname "$INTERFACE" snat to $ADDRESS' in script
    assert "for net in bridge amnezia-dns-net lamnezia-cascade-net" in script
    # Without the address on the interface the rule goes away instead of cutting the clients off.
    assert 'grep -qF " inet $ADDRESS/"' in script
    assert "nft delete table ip lamnezia_exit" in script
    assert "__" not in script


def test_probe_checks_the_interface_and_the_internet_from_the_address() -> None:
    probe = scripts.probe(EXTRA)

    assert f'grep -qF " inet "{EXTRA}/' in probe
    assert f"--interface {EXTRA}" in probe
    assert all(url in probe for url in scripts.PROBE_URLS)


def test_timer_starts_at_boot_and_repeats() -> None:
    assert "WantedBy=timers.target" in scripts.TIMER
    assert "OnBootSec=" in scripts.TIMER
    assert "OnUnitActiveSec=60s" in scripts.TIMER
    assert f"ExecStart=/bin/sh {scripts.SCRIPT_PATH}" in scripts.SERVICE
    assert "After=docker.service" in scripts.SERVICE


# Check, change and reset


def test_check_reads_the_addresses(server: Server, host: FakeExitHost) -> None:
    switcher, operation = switch(server, host)

    reading = switcher.check()

    assert reading.addresses == (MAIN, EXTRA)
    saved = ExitAddress.objects.get(server=server)
    assert saved.interface == "eth0"
    assert saved.addresses == [MAIN, EXTRA]
    assert saved.address is None
    assert saved.applied == ""
    assert saved.checked_at is not None
    assert "The VPN clients go out from the main address." in log_of(operation)
    assert host.locks == 0


def test_set_sends_the_clients_out_from_the_address(server: Server, host: FakeExitHost) -> None:
    switcher, operation = switch(server, host)

    reading = switcher.set(EXTRA)

    assert reading.sends_out(EXTRA)
    assert host.snat == EXTRA
    assert host.timer_active
    assert host.locks == 1
    assert host.files == {
        path: content.encode() for path, content, _mode in scripts.files(EXTRA, "eth0")
    }
    saved = ExitAddress.objects.get(server=server)
    assert saved.address == EXTRA
    assert saved.applied == EXTRA
    assert saved.subnets == list(SUBNETS)
    assert not saved.broken
    log = log_of(operation)
    assert f"{EXTRA} reaches the internet." in log
    assert f"eth0: {','.join(SUBNETS)} go out from {EXTRA}" in log


def test_set_installs_the_missing_tools(server: Server, host: FakeExitHost) -> None:
    host.missing = ["nft", "curl"]
    switcher, operation = switch(server, host)

    switcher.set(EXTRA)

    assert "Installing: nftables curl" in log_of(operation)
    assert host.snat == EXTRA


@pytest.mark.parametrize(
    ("prepare", "code"),
    [
        (lambda host: setattr(host, "systemd", False), SetupErrorCode.EXIT_NO_SYSTEMD),
        (
            lambda host: host.__dict__.update(missing=["nft"], installs=False),
            SetupErrorCode.EXIT_TOOLS_FAILED,
        ),
        (lambda host: host.addresses.remove(EXTRA), SetupErrorCode.EXIT_ADDRESS_MISSING),
        (lambda host: host.offline.add(EXTRA), SetupErrorCode.EXIT_ADDRESS_OFFLINE),
    ],
)
def test_a_refused_change_writes_nothing(
    server: Server,
    host: FakeExitHost,
    prepare: Callable[[FakeExitHost], object],
    code: SetupErrorCode,
) -> None:
    prepare(host)
    switcher, _operation = switch(server, host)

    with pytest.raises(SetupError) as raised:
        switcher.set(EXTRA)

    assert raised.value.code == code
    assert host.files == {}
    assert host.snat == ""
    assert not ExitAddress.objects.filter(server=server, address__isnull=False).exists()


def test_a_rule_that_does_not_take_brings_back_the_previous_address(
    server: Server, host: FakeExitHost
) -> None:
    host.addresses.append("203.0.113.30")
    switch(server, host)[0].set(EXTRA)
    host.stuck.add("203.0.113.30")
    switcher, operation = switch(server, host)

    with pytest.raises(SetupError) as raised:
        switcher.set("203.0.113.30")

    assert raised.value.code == SetupErrorCode.EXIT_NOT_APPLIED
    assert host.snat == EXTRA
    assert host.timer_active
    assert f"ADDRESS={EXTRA}\n".encode() in host.files[scripts.SCRIPT_PATH]
    assert ExitAddress.objects.get(server=server).address == EXTRA
    assert f"The clients go out from {EXTRA} again." in log_of(operation)


def test_a_first_rule_that_does_not_take_leaves_no_rule(server: Server, host: FakeExitHost) -> None:
    host.stuck.add(EXTRA)
    switcher, operation = switch(server, host)

    with pytest.raises(SetupError):
        switcher.set(EXTRA)

    assert host.files == {}
    assert not host.timer_active
    assert "The clients go out from the main address again." in log_of(operation)


def test_reset_removes_the_rule_and_the_units(server: Server, host: FakeExitHost) -> None:
    switch(server, host)[0].set(EXTRA)
    switcher, _operation = switch(server, host)

    reading = switcher.reset()

    assert reading.snat == ""
    assert host.files == {}
    assert not host.timer_active
    saved = ExitAddress.objects.get(server=server)
    assert saved.address is None
    assert saved.applied == ""


def test_timer_puts_the_rule_back_after_a_reboot(server: Server, host: FakeExitHost) -> None:
    switch(server, host)[0].set(EXTRA)

    host.reboot()
    assert host.snat == ""
    host.tick()

    assert host.snat == EXTRA


def test_card_tells_when_the_address_is_gone(server: Server, host: FakeExitHost) -> None:
    switch(server, host)[0].set(EXTRA)
    host.addresses.remove(EXTRA)
    host.tick()

    switch(server, host)[0].check()

    assert ExitAddress.objects.get(server=server).broken


# The card and the operations


def test_card_buttons_start_the_operations(
    django_capture_on_commit_callbacks: OnCommit,
    admin_client: Client,
    server: Server,
    host: FakeExitHost,
) -> None:
    awg_instance(server)
    page = admin_client.get(f"/servers/{server.pk}/").content.decode()
    assert "Exit address of VPN clients" in page
    assert "goes out from the exit address too" in page

    with django_capture_on_commit_callbacks(execute=True):
        admin_client.post(f"/protocols/exit/{server.pk}/check/")
    with django_capture_on_commit_callbacks(execute=True):
        admin_client.post(f"/protocols/exit/{server.pk}/set/", {"address": EXTRA})
    with django_capture_on_commit_callbacks(execute=True):
        admin_client.post(f"/protocols/exit/{server.pk}/reset/")

    operations = list(Operation.objects.order_by("pk"))
    assert [operation.kind for operation in operations] == [
        exit_address.CHECK_KIND,
        exit_address.SET_KIND,
        exit_address.RESET_KIND,
    ]
    assert all(operation.status == OperationStatus.SUCCEEDED for operation in operations)
    events = list(AuditEvent.objects.order_by("pk"))
    assert [event.action for event in events] == [exit_address.SET_KIND, exit_address.RESET_KIND]
    assert events[0].data["address"] == EXTRA
    assert host.snat == ""


def test_card_shows_the_reading(admin_client: Client, server: Server, host: FakeExitHost) -> None:
    awg_instance(server)
    switch(server, host)[0].set(EXTRA)

    page = admin_client.get(f"/servers/{server.pk}/").content.decode()

    assert f"Addresses on eth0: {MAIN}, {EXTRA}." in page
    assert f"{', '.join(SUBNETS)} go out from {EXTRA}." in page
    assert f'<option value="{EXTRA}" selected>' in page
    assert f"/protocols/exit/{server.pk}/reset/" in page


def test_an_address_the_check_did_not_find_is_refused(
    admin_client: Client, server: Server, host: FakeExitHost
) -> None:
    switch(server, host)[0].check()

    response = admin_client.post(f"/protocols/exit/{server.pk}/set/", {"address": "198.51.100.7"})

    assert response.status_code == 302
    assert not Operation.objects.filter(kind=exit_address.SET_KIND).exists()


def test_card_is_hidden_without_containers(admin_client: Client, server: Server) -> None:
    page = admin_client.get(f"/servers/{server.pk}/").content.decode()

    assert "Exit address of VPN clients" not in page


def test_unknown_action_is_not_found(admin_client: Client, server: Server) -> None:
    response = admin_client.post(f"/protocols/exit/{server.pk}/reboot/")

    assert response.status_code == 404
    assert not Operation.objects.exists()


def test_clients_cannot_change_the_exit_address(client: Client, server: Server) -> None:
    client.force_login(UserFactory())

    response = client.post(f"/protocols/exit/{server.pk}/reset/")

    assert response.status_code in (302, 403)
    assert not Operation.objects.exists()


# Servers with an older script


def old_record(server: Server, **fields: Any) -> ExitAddress:
    values = {"address": EXTRA, "interface": "eth0", "script_version": scripts.VERSION - 1}
    return ExitAddress.objects.create(server=server, **(values | fields))


def test_set_keeps_the_version_of_the_script(server: Server, host: FakeExitHost) -> None:
    switch(server, host)[0].set(EXTRA)

    assert ExitAddress.objects.get(server=server).script_version == scripts.VERSION
    assert exit_address.catch_up() == []


def test_catch_up_brings_the_new_script_once(
    django_capture_on_commit_callbacks: OnCommit, server: Server, host: FakeExitHost
) -> None:
    old_record(server)
    host.files[scripts.SCRIPT_PATH] = b"an older script"
    host.snat, host.timer_active = EXTRA, True

    with django_capture_on_commit_callbacks(execute=True):
        [operation] = exit_address.catch_up()

    operation.refresh_from_db()
    assert operation.status == OperationStatus.SUCCEEDED
    assert host.files[scripts.SCRIPT_PATH] == scripts.script(EXTRA, "eth0").encode()
    assert host.locks == 1
    assert ExitAddress.objects.get(server=server).applied == EXTRA
    assert exit_address.catch_up() == []


def test_catch_up_leaves_reset_and_silent_servers(server: Server) -> None:
    old_record(server, address=None)
    silent = ServerFactory(name="Silent")
    old_record(silent)
    sample = ServerSample.objects.create(server=silent, at=timezone.now(), error="host_unreachable")
    Server.objects.filter(pk=silent.pk).update(latest_sample=sample)

    assert exit_address.catch_up() == []


def test_a_refresh_after_a_reset_writes_nothing(server: Server, host: FakeExitHost) -> None:
    old_record(server, address=None)

    switch(server, host)[0].refresh()

    assert host.files == {}


def test_a_server_the_refresh_could_not_reach_is_caught_up_again(
    server: Server, monkeypatch: pytest.MonkeyPatch
) -> None:
    old_record(server)

    @contextmanager
    def unreachable(_server: Server) -> Iterator[RemoteHost]:
        raise SshConnectionError(ErrorCode.HOST_UNREACHABLE, server.host)
        yield  # pragma: no cover

    monkeypatch.setattr("apps.protocols.operations.connect", unreachable)
    [operation] = exit_address.catch_up()

    run_operation(operation.pk)

    operation.refresh_from_db()
    assert operation.status == OperationStatus.FAILED
    assert len(exit_address.catch_up()) == 1


def test_catch_up_runs_every_hour() -> None:
    schedule = settings.CELERY_BEAT_SCHEDULE["protocols-exit-address-catch-up"]
    assert schedule == {"task": "protocols.exit_address_catch_up", "schedule": 60 * 60}


def test_start_refuses_other_kinds(server: Server) -> None:
    user: User = UserFactory(role=Role.ADMIN)

    with pytest.raises(ValueError):
        exit_address.start("protocols.exit.reboot", server, user)
