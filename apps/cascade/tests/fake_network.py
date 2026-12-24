"""Network namespaces in memory: the `ip`, `nft` and `conntrack` commands of the cascade agent.

After every command the fake looks which way the packets of the clients take in the containers it
watches, so a test sees a leak that lasts for one command only.
"""

import re
import subprocess
from dataclasses import dataclass, field
from typing import Any

import pytest

from amnezia_core.cascade_load import SENT, counting_table
from apps.cascade.agent.docker import Container, DockerError
from apps.cascade.agent.guard import TABLE
from apps.cascade.agent.netns import HOST_PID, Namespace, Veth

HELD, AGENT, PAST = "held", "agent", "past the agent"
CLIENTS = ("from", "10.8.1.0/24", "iif", "awg0")
_NAMES_SET = re.compile(r"\tset names_(\d+) \{\n(.*?)\n\t\}", re.DOTALL)
_ELEMENT = re.compile(r"([\d.]+) timeout (\d+)s")


@dataclass
class Space:
    """One namespace: `ip rule` lines, routes by table and network, ends of veth pairs."""

    identity: int
    rules: list[tuple[int, tuple[str, ...]]] = field(default_factory=list)
    routes: dict[tuple[str, str], tuple[str, str]] = field(default_factory=dict)
    # The name of an interface, and the namespace and the name of its other end.
    pairs: dict[str, tuple[int | None, str]] = field(default_factory=dict)
    veths: tuple[Veth, ...] = ()
    nft: str = ""
    # The table that counts the clients, and the changes made to the rules since their last load.
    counting: str = ""
    rebalanced: list[str] = field(default_factory=list)

    def way(self) -> str:
        """Where a packet of a client goes, by the first of the rules that has an answer."""
        for _preference, rule in sorted(self.rules):
            if rule == (*CLIENTS, "unreachable"):
                return HELD
            if rule == (*CLIENTS, "lookup", "7100") and ("7100", "default") in self.routes:
                return AGENT
        return PAST


class FakeNetwork:
    """The namespaces by PID, None for the agent's own. `broken`: a command that contains this
    text fails."""

    def __init__(self) -> None:
        self.spaces: dict[int | None, Space] = {None: _own(), HOST_PID: Space(1)}
        self.commands: list[tuple[int | None, str]] = []
        self.ways: dict[int, list[str]] = {}
        self.broken = ""
        # Bytes by the mark of the connections and the address of the client, to the exits and
        # back.
        self.counted: dict[tuple[int, str], int] = {}
        self.received: dict[tuple[int, str], int] = {}
        # The indexes of the interfaces of exits that are up.
        self.indexes: dict[str, int] = {}
        # What the domains of each rule have resolved to: seconds left by address.
        self.names: dict[int, dict[str, int]] = {}

    def container(self, pid: int) -> Space:
        """A container that has just started."""
        self.spaces[pid] = Space(pid)
        self.ways[pid] = []
        return self.spaces[pid]

    def stop(self, pid: int) -> None:
        """The namespace is gone, and with it both ends of its pairs."""
        for name in list(self.spaces[pid].pairs):
            self._unlink(self.spaces[pid], name)
        del self.spaces[pid]

    def stop_agent(self) -> None:
        """The container of the agent is started again: its namespace is a new one."""
        for name in list(self.spaces[None].pairs):
            self._unlink(self.spaces[None], name)
        self.spaces[None] = _own()

    def ran(self, text: str) -> list[str]:
        return [command for _pid, command in self.commands if text in command]

    def install(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(Namespace, "run", lambda space, *command: self.run(space.pid, command))
        monkeypatch.setattr(Namespace, "ok", lambda space, *command: self.ok(space.pid, command))
        monkeypatch.setattr(Namespace, "read", lambda space, *line: self.read(space.pid, line))
        monkeypatch.setattr(Namespace, "load", lambda space, rules: self.load(space.pid, rules))
        monkeypatch.setattr(Namespace, "identity", lambda space: self._space(space.pid).identity)
        monkeypatch.setattr(Namespace, "veths", lambda space: self._space(space.pid).veths)

    def run(self, pid: int | None, command: tuple[str, ...]) -> str:
        line = " ".join(command)
        self.commands.append((pid, line))
        if self.broken and self.broken in line:
            raise subprocess.CalledProcessError(2, command)
        self._change(pid, command)
        for watched, ways in self.ways.items():
            if watched in self.spaces:
                ways.append(self.spaces[watched].way())
        return ""

    def ok(self, pid: int | None, command: tuple[str, ...]) -> bool:
        try:
            self.run(pid, command)
        except subprocess.CalledProcessError:
            return False
        return True

    def read(self, pid: int | None, command: tuple[str, ...]) -> Any:
        space = self._space(pid)
        match command:
            case ("ip", "-j", "rule", "show"):
                return [_rule(*rule) for rule in space.rules]
            case ("ip", "-j", "route", "show", "table", table):
                return [
                    {"gateway": gateway, "dev": link, "flags": []}
                    for (name, _), (gateway, link) in space.routes.items()
                    if name == table
                ]
            case ("ip", "-j", "-s", "link", "show"):
                return [
                    {"ifname": "ce7", "stats64": {"tx": {"bytes": 10}, "rx": {"bytes": 20}}},
                    {"ifname": "lo"},
                ]
            case ("ip", "-j", "link", "show", "dev", link):
                return [{"ifindex": self.indexes[link]}] if link in self.indexes else []
            case ("nft", "-j", "list", "set", "ip", _table, name) if name.startswith("names_"):
                _demand(f"set {name} {{" in space.nft, command)
                return _timed(self.names.get(int(name.removeprefix("names_")), {}))
            case ("nft", "-j", "list", "set", "ip", _table, name):
                return _set(self.counted if name == SENT else self.received)
        raise AssertionError(command)

    def load(self, pid: int | None, rules: str) -> None:
        self.run(pid, ("nft", "-f", "-"))
        space = self._space(pid)
        if rules.startswith("flush"):
            space.rebalanced.append(rules)
        elif rules == counting_table():
            space.counting = rules
        else:
            space.nft, space.rebalanced = rules, []
            self.names = _loaded_names(rules) if pid is None else self.names

    def _space(self, pid: int | None) -> Space:
        if pid not in self.spaces:
            raise ProcessLookupError(pid)
        return self.spaces[pid]

    def _change(self, pid: int | None, command: tuple[str, ...]) -> None:
        space = self._space(pid)
        match command:
            case ("ip", "rule", "add", "pref", preference, *rule):
                space.rules.append((int(preference), tuple(rule)))
            case ("ip", "rule", "del", "pref", preference):
                found = [rule for rule in space.rules if rule[0] == int(preference)]
                _demand(found, command)
                space.rules.remove(found[0])
            case ("ip", "link", "add", name, "type", "veth", "peer", "name", inner, "netns", peer):
                space.pairs[name] = (int(peer), inner)
                self.spaces[int(peer)].pairs[inner] = (pid, name)
            case ("ip", "link", "del", name):
                _demand(name in space.pairs, command)
                self._unlink(space, name)
            case ("ip", "route", "replace", network, "via", gateway, "dev", link, "table", table):
                _demand(link in space.pairs, command)
                space.routes[table, network] = (gateway, link)
            case ("nft", "list", "chain", *_):
                _demand(TABLE in space.nft, command)

    def _unlink(self, space: Space, name: str) -> None:
        peer, other = space.pairs[name]
        for each, link in ((space, name), (self.spaces[peer], other)):
            del each.pairs[link]
            each.routes = {key: way for key, way in each.routes.items() if way[1] != link}


def _set(counted: dict[tuple[int, str], int]) -> Any:
    """The answer of `nft -j list set` for a set of counters."""
    elements = [
        {"elem": {"val": {"concat": [mark, ip]}, "counter": {"bytes": total}}}
        for (mark, ip), total in counted.items()
    ]
    return {"nftables": [{"set": {"elem": elements}}]}


def _loaded_names(rules: str) -> dict[int, dict[str, int]]:
    """The addresses a new table puts into the sets of the domain rules."""
    return {
        int(number): {address: int(left) for address, left in _ELEMENT.findall(body)}
        for number, body in _NAMES_SET.findall(rules)
    }


def _timed(found: dict[str, int]) -> Any:
    """The answer of `nft -j list set` for a set with timeouts."""
    elements = [{"elem": {"val": address, "expires": left}} for address, left in found.items()]
    return {"nftables": [{"set": {"elem": elements}}]}


class FakeDocker:
    """The running containers; `down`: Docker does not answer."""

    def __init__(self) -> None:
        self.containers: dict[str, int] = {}
        self.down = False

    def running(self) -> tuple[Container, ...]:
        if self.down:
            raise DockerError("Docker does not answer: refused")
        return tuple(Container(name, pid) for name, pid in self.containers.items())


def _own() -> Space:
    return Space(1000, rules=[(0, ("lookup", "local"))])


def _demand(condition: object, command: tuple[str, ...]) -> None:
    if not condition:
        raise subprocess.CalledProcessError(2, command)


def _rule(preference: int, rule: tuple[str, ...]) -> dict[str, Any]:
    words = dict(zip(rule[::2], rule[1::2], strict=False))
    network, _, length = words.get("from", "all").partition("/")
    shown: dict[str, Any] = {"priority": preference, "src": network}
    if length:
        shown["srclen"] = int(length)
    return shown | ({"iif": words["iif"]} if "iif" in words else {})
