"""The DNS resolver of an agent's clients: unbound without a log, started again when it fails."""

import socket
import subprocess
from collections.abc import Callable, Iterable, Sequence
from pathlib import Path
from typing import Protocol

from agent_kit.commands import write_secret
from agent_kit.dns import DNS_PORT, RESOLVER_ADDRESS

# The resolver of the clients: unbound asking Cloudflare over DNS-over-TLS.
RESOLVER_CONFIG = "resolver.conf"
RESOLVER_UPSTREAMS = ("1.1.1.1@853#cloudflare-dns.com", "1.0.0.1@853#cloudflare-dns.com")
RESOLVER_CERTIFICATES = "/etc/ssl/certs/ca-certificates.crt"
# Seconds before a resolver that did not start or stopped is started again.
RESOLVER_RETRY = 60
RESOLVER_STOP_TIMEOUT = 5
# Characters of a resolver failure kept in the state: unbound-checkconf may print a lot.
RESOLVER_ERROR_LIMIT = 300
# Status of the resolver (`amnezia_core.relay.ResolverStatus`).
RESOLVER_OFF = "off"
RESOLVER_RUNNING = "running"
RESOLVER_FAILED = "failed"
RESOLVER_MISSING = "missing"
# Seconds to wait for the port of a resolver just started before its first lookups.
PORT_CHECK_TIMEOUT = 0.5


def resolver_config(subnets: Iterable[str]) -> str:
    """The unbound config: answers the clients of these subnets only, asks the upstreams over
    DNS-over-TLS and logs nothing of the queries and answers, not even to the standard output.
    """
    # The agent itself asks on the loopback for the own domains of the groups.
    clients = ["127.0.0.0/8", *sorted(set(subnets))]
    allowed = [f"\taccess-control: {subnet} allow" for subnet in clients]
    upstreams = [f"\tforward-addr: {upstream}" for upstream in RESOLVER_UPSTREAMS]
    lines = [
        "server:",
        "\tinterface-automatic: yes",
        f"\tport: {DNS_PORT}",
        "\tdo-ip6: no",
        '\tusername: "unbound"',
        '\tchroot: ""',
        "\tdo-daemonize: no",
        "\tuse-syslog: no",
        '\tlogfile: "/dev/null"',
        "\tverbosity: 0",
        "\tlog-queries: no",
        "\tlog-replies: no",
        "\tlog-servfail: no",
        "\tlog-local-actions: no",
        "\tval-log-level: 0",
        "\tstatistics-interval: 0",
        "\thide-identity: yes",
        "\thide-version: yes",
        '\tmodule-config: "iterator"',
        f'\ttls-cert-bundle: "{RESOLVER_CERTIFICATES}"',
        "\taccess-control: 0.0.0.0/0 refuse",
        *allowed,
        "forward-zone:",
        '\tname: "."',
        "\tforward-tls-upstream: yes",
        *upstreams,
    ]
    return "\n".join(lines) + "\n"


class Process(Protocol):
    def poll(self) -> int | None: ...

    def terminate(self) -> None: ...

    def kill(self) -> None: ...

    def wait(self, timeout: float | None = None) -> int: ...


def start_unbound(config: Path) -> Process:
    """unbound in the foreground with no pid file and its output dropped; OSError if it is not
    installed or the config is bad."""
    check = subprocess.run(
        ["unbound-checkconf", str(config)], capture_output=True, text=True, check=False
    )
    if check.returncode != 0:
        raise OSError(f"bad config: {(check.stdout + check.stderr).strip()}")
    return subprocess.Popen(
        ["unbound", "-d", "-p", "-c", str(config)],
        stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )  # fmt: skip


def dns_port_open(server: tuple[str, int] = RESOLVER_ADDRESS) -> bool:
    """unbound accepts connections on its port: it has read its config and answers."""
    try:
        with socket.create_connection(server, PORT_CHECK_TIMEOUT):
            return True
    except OSError:
        return False


class Resolver:
    """The DNS resolver of the clients, running while there are subnets to serve.

    A resolver that did not start or stopped is started again after `RESOLVER_RETRY` seconds;
    until then the queries are not redirected and go where the keys send them. An old image has
    no unbound: the clients' DNS stays as it was, and the state says it is missing.
    A resolver just started is `ready` for the agent's own lookups once its port is open, so
    the first of them does not fail while unbound is still starting.
    """

    def __init__(
        self,
        folder: Path,
        clock: Callable[[], float],
        log: Callable[[str], None],
        start: Callable[[Path], Process] = start_unbound,
        listening: Callable[[], bool] = dns_port_open,
    ) -> None:
        self._config = folder / RESOLVER_CONFIG
        self._clock = clock
        self._log = log
        self._start = start
        self._listening = listening
        self._listened = False
        self._process: Process | None = None
        self._text: str | None = None
        self._wanted = False
        self._retry_at = 0.0
        self._failure: str | None = None
        self._missing = False

    def serve(self, subnets: Sequence[str]) -> bool:
        """Answer the clients of these subnets, or stop for none; True while it runs."""
        self._wanted = bool(subnets)
        if not subnets:
            self.stop()
            return False
        text = resolver_config(subnets)
        if self._process is not None and text == self._text:
            return True
        self.stop()
        if self._clock() < self._retry_at:
            return False
        write_secret(self._config, text)
        try:
            self._process = self._start(self._config)
        except FileNotFoundError:
            self._missing = True
            self._fail("resolver not started: unbound is not installed")
            return False
        except OSError as error:
            self._missing = False
            self._fail(f"resolver not started: {error}")
            return False
        self._text, self._failure, self._missing = text, None, False
        return True

    def stale(self) -> bool:
        """True when it stopped by itself or is due to start again: the rules change."""
        if self._process is not None and (code := self._process.poll()) is not None:
            self._process = self._text = None
            self._fail(f"resolver stopped with code {code}")
            return True
        return self._wanted and self._process is None and self._clock() >= self._retry_at

    def running(self) -> bool:
        return self._process is not None and self._process.poll() is None

    def ready(self) -> bool:
        """Running and its port open; once open, the port is not checked again until a restart."""
        if not self.running():
            return False
        self._listened = self._listened or self._listening()
        return self._listened

    def state(self) -> dict[str, str]:
        """The status for the state file and, when it failed, why; never what it answered."""
        if not self._wanted:
            return {"status": RESOLVER_OFF}
        if self._process is not None:
            return {"status": RESOLVER_RUNNING}
        if self._missing:
            return {"status": RESOLVER_MISSING}
        return {"status": RESOLVER_FAILED, "error": (self._failure or "")[:RESOLVER_ERROR_LIMIT]}

    def stop(self) -> None:
        process, self._process, self._text = self._process, None, None
        self._listened = False
        if process is None or process.poll() is not None:
            return
        process.terminate()
        try:
            process.wait(RESOLVER_STOP_TIMEOUT)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()

    def _fail(self, message: str) -> None:
        self._retry_at = self._clock() + RESOLVER_RETRY
        if message != self._failure:
            self._log(message)
        self._failure = message
