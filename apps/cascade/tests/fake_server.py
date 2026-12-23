"""A fake server for the cascade: a Debian host with systemd that runs the docker commands of the
agent. Its agent is a stub that answers each config with a state, as the real one does."""

import json
import re
import shlex
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from hashlib import sha256
from typing import Any

from apps.cascade.services.guard_scripts import DISABLE, ENABLE
from apps.cascade.services.image import FOLDER, NAME, NETWORK
from apps.protocols.services.offload_scripts import HAS_SYSTEMD
from apps.protocols.tests.fakes import FakeDebianServer
from apps.ssh.services import CommandResult, Stdin
from apps.ssh.tests.fakes import result, stdin_bytes

_MISSING_EXIT = re.compile(r"\|\| exit (\d+);")
_VERBS = {"ps", "build", "run", "rm", "rmi", "restart", "start", "exec", "volume"}
CONFIG = f"{FOLDER}/config.json"
STATE = f"{FOLDER}/state.json"
_RULE_FILE = re.compile(r"(clients|networks|domains)-\d+\.txt")


def state(**fields: Any) -> bytes:
    """A state file; `at` is when the agent wrote it, now by default."""
    at = fields.pop("at", None) or datetime.now(UTC)
    document = {
        "version": 1,
        "updated_at": int(at.timestamp()) + 1,
        "guard": True,
        "error": "",
        "entries": [],
        "exits": [],
        "rules": [],
    }
    return json.dumps({**document, **fields}).encode()


def entry(number: int, *, attached: bool = True, error: str = "") -> dict[str, Any]:
    return {"number": number, "attached": attached, "attached_at": None, "error": error}


@dataclass
class FakeCascadeServer(FakeDebianServer):
    """`others` run in the networks the guard closes; `agent_works` is off for a dead agent and
    `down` on for a server that does not answer.

    `log` has what changed the server, in order.
    """

    commands: set[str] = field(default_factory=lambda: {"docker", "fuser", "lsof", "nft"})
    networks: set[str] = field(default_factory=lambda: {"bridge", "amnezia-dns-net"})
    others: list[str] = field(default_factory=lambda: ["amnezia-awg2"])
    systemd: bool = True
    tun: bool = True
    kernel: str = "6.1.0-28-amd64"
    agent_works: bool = True
    down: bool = False
    state: str = ""
    files: dict[str, bytes] = field(default_factory=dict)
    host_files: dict[str, bytes] = field(default_factory=dict)
    guard: bool = False
    log: list[str] = field(default_factory=list)

    def run(
        self, command: str, *, stdin: Stdin = b"", timeout: float | None = None
    ) -> CommandResult:
        stdin = stdin_bytes(stdin)
        argv = shlex.split(command)
        script = argv[2] if argv[:2] == ["sh", "-c"] else command
        answers: dict[str, Callable[[], CommandResult]] = {
            HAS_SYSTEMD: lambda: result(0 if self.systemd else 1),
            ENABLE: lambda: self._guard(on=True),
            DISABLE: lambda: self._guard(on=False),
            "uname -r": lambda: result(stdout=f"{self.kernel}\n".encode()),
            "command -v nft >/dev/null 2>&1": lambda: result(0 if "nft" in self.commands else 1),
        }
        if script in answers:
            return answers[script]()
        if "/dev/net/tun" in script and not script.startswith("docker "):
            return result(0 if self.tun else 1)
        words = shlex.split(script) if script.startswith("docker ") else []
        if words and (words[1] in _VERBS or NETWORK in words):
            return self._docker(words, stdin)
        if "apt-get" in script and " nftables" in script and not self.apt_error:
            self.commands.add("nft")
            return result()
        if "target=" in script:
            self.host_files[_target(script)] = stdin
            return result()
        return super().run(command, stdin=stdin, timeout=timeout)

    def _guard(self, *, on: bool) -> CommandResult:
        self.guard = on
        self.log.append(f"guard {'on' if on else 'off'}")
        return result()

    def _docker(self, words: list[str], stdin: bytes) -> CommandResult:
        verb = words[1]
        if verb == "ps" and "network=bridge" in words:
            return result(stdout="".join(f"{name}\n" for name in self.others).encode())
        if verb == "ps":
            return result(stdout=f"{self.state}\n".encode() if self.state else b"")
        if verb == "exec":
            assert words[2:4] == ["-i", NAME] and self.state == "running", words
            return self._in_container(words[6], stdin)
        if verb == "network":
            (self.networks.add if words[2] == "create" else self.networks.discard)(NETWORK)
            return result()
        if verb == "restart":
            self.log.append(f"restart {words[2]}")
        elif verb == "run":
            assert not self.state and NETWORK in self.networks and self.guard
            self.state = "running"
            self.log.append("run")
        elif verb == "start":
            self.state = "running"
            self.log.append("start")
        elif verb == "rm" and self.state:
            self.state = ""
            self.log.append("rm")
        elif verb == "volume":
            self.files.clear()
        return result()

    def _in_container(self, script: str, stdin: bytes) -> CommandResult:
        if "sha256sum" in script:
            sums = {name: sha256(self.files[f"{FOLDER}/{name}"]).hexdigest() for name in self.mine}
            return result(stdout="".join(f"{v}  {k}\n" for k, v in sums.items()).encode())
        if "target=" in script:
            path = _target(script)
            self.files[path] = stdin
            self.log.append(f"write {path.rsplit('/', 1)[1]}")
            if path == CONFIG and self.agent_works:
                entries = [entry(item["number"]) for item in json.loads(stdin)["entries"]]
                self.files[STATE] = state(entries=entries)
            return result()
        if script.startswith("rm -f -- "):
            for path in shlex.split(script.removeprefix("rm -f -- ")):
                self.files.pop(path, None)
            return result()
        if "cat -- " in script:
            content = self.files.get(script.rsplit("cat -- ", 1)[1])
            missing = _MISSING_EXIT.search(script)
            if content is None and missing:
                return result(int(missing[1]))
            return result(stdout=content or b"")
        raise AssertionError(f"unexpected container script: {script}")

    @property
    def mine(self) -> list[str]:
        """The names of the files the panel writes: the config and those of the rules."""
        names = sorted(path.rsplit("/", 1)[1] for path in self.files)
        return [name for name in names if name == "config.json" or _RULE_FILE.fullmatch(name)]


def _target(script: str) -> str:
    return shlex.split(script.split("target=", 1)[1].split("\n", 1)[0])[0]
