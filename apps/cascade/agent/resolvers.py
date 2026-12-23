"""The dnsmasq processes of the cascade agent, one for each way the queries take.

Their output is dropped and their configs keep no log: a failure says only that a resolver
did not start or stopped, never what it was asked.
"""

import subprocess
from collections.abc import Callable, Mapping
from pathlib import Path

from agent_kit.commands import write_secret
from agent_kit.resolver import (
    RESOLVER_FAILED,
    RESOLVER_MISSING,
    RESOLVER_OFF,
    RESOLVER_RETRY,
    RESOLVER_RUNNING,
    RESOLVER_STOP_TIMEOUT,
    Process,
    dns_port_open,
)

_REFUSED = "it does not take its config, or has no nftset support"


def config_file(port: int) -> str:
    return f"dnsmasq-{port}.conf"


def start_dnsmasq(config: Path) -> Process:
    """dnsmasq in the foreground with its output dropped; OSError if it is not installed or
    does not take the config. What it prints about a config may quote its lines, so it is not
    passed on."""
    command = ["dnsmasq", "-C", str(config)]
    check = subprocess.run([*command, "--test"], capture_output=True, check=False)
    if check.returncode != 0:
        raise OSError(_REFUSED)
    return subprocess.Popen(
        command,
        stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )  # fmt: skip


class Resolvers:
    """The resolvers by port, all running or none: the queries are redirected only while every
    way has its resolver. After a failure they are started again in `RESOLVER_RETRY` seconds.
    `generation` grows with every start."""

    def __init__(
        self,
        folder: Path,
        clock: Callable[[], float],
        log: Callable[[str], None],
        start: Callable[[Path], Process] = start_dnsmasq,
        listening: Callable[[], bool] = dns_port_open,
    ) -> None:
        self.generation = 0
        self._folder = folder
        self._clock = clock
        self._log = log
        self._start = start
        self._listening = listening
        self._listened = False
        self._configs: dict[int, str] = {}
        self._processes: list[Process] = []
        self._retry_at = 0.0
        self._failure = ""
        self._missing = False

    def serve(self, configs: Mapping[int, str]) -> bool:
        """Run exactly these resolvers; True while they run."""
        if dict(configs) == self._configs and self._alive():
            return True
        self.stop()
        self._configs = dict(configs)
        if not configs:
            self._failure, self._missing = "", False
            return False
        if self._clock() < self._retry_at:
            return False
        try:
            for port, text in sorted(configs.items()):
                write_secret(self._folder / config_file(port), text)
                self._processes.append(self._start(self._folder / config_file(port)))
        except OSError as error:
            self._missing = isinstance(error, FileNotFoundError)
            reason = "dnsmasq is not installed" if self._missing else str(error)
            self._fail(f"resolver not started: {reason}")
            return False
        self._failure, self._missing = "", False
        self.generation += 1
        return True

    def stale(self) -> bool:
        """True when one stopped by itself or they are due to start again: the rules change."""
        for process in self._processes:
            if (code := process.poll()) is not None:
                self.stop()
                self._fail(f"resolver stopped with code {code}")
                return True
        return bool(self._configs) and not self._processes and self._clock() >= self._retry_at

    def ready(self) -> bool:
        """Running with the port open; once open, it is not checked again until a restart."""
        if not self._alive():
            return False
        self._listened = self._listened or self._listening()
        return self._listened

    def state(self) -> tuple[str, str]:
        """The status (`amnezia_core.relay.ResolverStatus`) and why it failed."""
        if not self._configs:
            return RESOLVER_OFF, ""
        if self._processes:
            return RESOLVER_RUNNING, ""
        if self._missing:
            return RESOLVER_MISSING, ""
        return RESOLVER_FAILED, self._failure

    def stop(self) -> None:
        processes, self._processes, self._listened = self._processes, [], False
        for process in processes:
            _end(process)

    def _alive(self) -> bool:
        return bool(self._processes) and all(item.poll() is None for item in self._processes)

    def _fail(self, message: str) -> None:
        self._retry_at = self._clock() + RESOLVER_RETRY
        if message != self._failure:
            self._log(message)
        self._failure = message


def _end(process: Process) -> None:
    if process.poll() is not None:
        return
    process.terminate()
    try:
        process.wait(RESOLVER_STOP_TIMEOUT)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait()
