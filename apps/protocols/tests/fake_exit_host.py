"""A fake host for the exit address: the interface and its addresses, the rule and its timer."""

import re
import shlex
from dataclasses import dataclass, field

from apps.protocols.services import exit_address_scripts as scripts
from apps.ssh.services import CommandResult, CommandRunner, RemoteHost, RemoteProcess, Stdin
from apps.ssh.tests.fakes import TIMEOUTS, FakeProcess, result, stdin_bytes

SUBNETS = ("172.17.0.0/16", "172.29.172.0/24")
_PROBED = re.compile(r"--interface (\S+)")
_SETTING = re.compile(r"^(ADDRESS|INTERFACE)=(\S+)$", re.MULTILINE)


@dataclass
class FakeExitHost(CommandRunner):
    """A Debian host that answers the scripts of exit_address_scripts.py as the real ones would.

    `addresses` are the IPv4 addresses on `interface`; `offline` those the host does not reach
    the internet from; `stuck` those nftables refuses to put into the rule. `snat` is the
    address the rule sends the bridges out from, empty without the rule.
    """

    interface: str = "eth0"
    addresses: list[str] = field(default_factory=lambda: ["203.0.113.10", "203.0.113.20"])
    offline: set[str] = field(default_factory=set)
    stuck: set[str] = field(default_factory=set)
    systemd: bool = True
    missing: list[str] = field(default_factory=list)
    installs: bool = True
    files: dict[str, bytes] = field(default_factory=dict)
    timer_active: bool = False
    snat: str = ""
    locks: int = 0
    scripts_run: list[str] = field(default_factory=list)

    def host(self) -> RemoteHost:
        return RemoteHost(self, TIMEOUTS)

    def reboot(self) -> None:
        """The rule is gone; the units stay on the disk."""
        self.snat = ""

    def tick(self) -> None:
        """A run of the timer: the service runs the installed script."""
        if self.timer_active and scripts.SERVICE_PATH in self.files:
            self._apply()

    def run(
        self, command: str, *, stdin: Stdin = b"", timeout: float | None = None
    ) -> CommandResult:
        stdin = stdin_bytes(stdin)
        if command == "id -u":
            return result(stdout=b"0\n")
        argv = shlex.split(command)
        assert argv[:2] == ["sh", "-c"], command
        self.scripts_run.append(argv[2])
        return self._script(argv[2], stdin)

    def start(self, command: str) -> RemoteProcess:
        self.locks += 1
        return FakeProcess(["lamnezia-locked"])

    def _script(self, script: str, stdin: bytes) -> CommandResult:
        if script in (scripts.HAS_SYSTEMD, scripts.MISSING_COMMANDS) or "apt-get" in script:
            return self._tools(script)
        if "target=" in script:
            self.files[shlex.split(script.split("target=", 1)[1])[0]] = stdin
            return result()
        if script == scripts.ENABLE:
            assert self.files[scripts.TIMER_PATH] == scripts.TIMER.encode()
            assert self.files[scripts.SERVICE_PATH] == scripts.SERVICE.encode()
            self.timer_active = True
            return result(stdout=self._apply().encode())
        if script == scripts.DISABLE:
            self.timer_active = False
            self.snat = ""
            for path in (scripts.SCRIPT_PATH, scripts.SERVICE_PATH, scripts.TIMER_PATH):
                self.files.pop(path, None)
            return result()
        if script == scripts.STATUS:
            return result(stdout=self._status().encode())
        if probed := _PROBED.search(script):
            return result(stdout=self._probe(probed.group(1)).encode())
        raise AssertionError(f"unexpected script: {script}")

    def _tools(self, script: str) -> CommandResult:
        if script == scripts.HAS_SYSTEMD:
            return result(0 if self.systemd else 1)
        if script == scripts.MISSING_COMMANDS:
            return result(stdout="".join(f"{command}\n" for command in self.missing).encode())
        if not self.installs:
            return result(100, stderr=b"E: Unable to locate package nftables\n")
        self.missing = []
        return result()

    def _apply(self) -> str:
        settings = dict(_SETTING.findall(self.files[scripts.SCRIPT_PATH].decode()))
        address, interface = settings["ADDRESS"], settings["INTERFACE"]
        if interface != self.interface or address not in self.addresses:
            self.snat = ""
            return f"{address} is not on {interface}: the clients go out from the main address\n"
        if address in self.stuck or self.snat == address:
            return ""
        self.snat = address
        return f"{interface}: {','.join(SUBNETS)} go out from {address}\n"

    def _probe(self, address: str) -> str:
        on = address in self.addresses
        egress = on and address not in self.offline
        return f"on {'yes' if on else 'no'}\negress {'yes' if egress else 'no'}\n"

    def _status(self) -> str:
        lines = [f"interface {self.interface}\n"]
        lines += [f"address {address}\n" for address in self.addresses]
        lines.append(f"timer {'active' if self.timer_active else 'inactive'}\n")
        if self.snat:
            lines += [f"snat {self.snat}\n", f"subnets {','.join(SUBNETS)}\n"]
        return "".join(lines)
