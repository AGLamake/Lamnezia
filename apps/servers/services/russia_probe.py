"""The script a probe point in Russia runs: ping and TCP connects to the servers, and its reading.

Only outgoing connections from the point: a block from Russia is one-way and usually on the whole
address, so ping and SSH fail with the protocol ports. UDP is not checked: AmneziaWG does not
answer strangers, and the filter of a Russian data centre drops UDP going abroad by itself. Every
check runs at once, so a round takes as long as the slowest one, not their sum. In the same run
the point connects to a control abroad: without it the point's own network is in doubt.
"""

import re
import shlex
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field

CONTROL = "control"
# Anycast addresses abroad that answer on 443 from anywhere: one of them is enough.
CONTROL_TARGETS = (("1.1.1.1", 443), ("8.8.8.8", 443))
PING_PACKETS = 3
PING_WAIT = 2
CONNECT_TIMEOUT = 5
_MAX_PORT = 65535

_FUNCTIONS = f"""\
ping_check() {{
  if ping -c {PING_PACKETS} -W {PING_WAIT} -q "$1" >/dev/null 2>&1; then echo ok; else echo fail; fi
}}
tcp_check() {{
  if timeout {CONNECT_TIMEOUT} bash -c 'exec 3<>"/dev/tcp/$0/$1"' "$1" "$2" 2>/dev/null; then
    echo ok
  else
    echo fail
  fi
}}
check() {{
  key=$1 host=$2
  shift 2
  echo "$key ping $(ping_check "$host")" &
  for port in "$@"; do
    echo "$key tcp $port $(tcp_check "$host" "$port")" &
  done
  wait
}}
"""
_LINE = re.compile(r"^(\S+) (?:ping (ok|fail)|tcp (\d{1,5}) (ok|fail))$")
_HOST = re.compile(r"^[\w.:-]{1,255}$")


@dataclass(frozen=True)
class ProbeTarget:
    """A server to check: its key in the reading, its address and the TCP ports to connect to."""

    key: str
    host: str
    ports: tuple[int, ...]

    def __post_init__(self) -> None:
        if not _HOST.match(self.host) or not self.key.isdigit():
            raise ValueError(f"not a server address: {self.host!r}")
        if not self.ports or not all(0 < port <= _MAX_PORT for port in self.ports):
            raise ValueError(f"not TCP ports: {self.ports!r}")


@dataclass(frozen=True)
class TargetResult:
    """What one point saw of one server: the ping and every TCP port."""

    ping: bool = False
    tcp: Mapping[int, bool] = field(default_factory=dict)

    @property
    def silent(self) -> bool:
        """Nothing answered: the whole address is out of reach from the point."""
        return not self.ping and not any(self.tcp.values())

    @property
    def closed(self) -> frozenset[int]:
        return frozenset(port for port, ok in self.tcp.items() if not ok)


@dataclass(frozen=True)
class PointReading:
    """The results of one point in a round; `control` tells the point reached abroad."""

    control: bool
    results: Mapping[str, TargetResult]

    @classmethod
    def parse(cls, output: str) -> "PointReading":
        control = False
        pings: dict[str, bool] = {}
        ports: dict[str, dict[int, bool]] = {}
        for line in output.splitlines():
            match = _LINE.match(line.strip())
            if not match:
                continue
            key, ping, port, connected = match.groups()
            if key == CONTROL:
                control = control or "ok" in (ping, connected)
            elif ping:
                pings[key] = ping == "ok"
            else:
                ports.setdefault(key, {})[int(port)] = connected == "ok"
        results = {
            key: TargetResult(pings.get(key, False), ports.get(key, {}))
            for key in pings.keys() | ports.keys()
        }
        return cls(control, results)


def script(targets: Iterable[ProbeTarget]) -> str:
    """Checks the control and every target at once; one line per check."""
    lines = [_FUNCTIONS]
    for host, port in CONTROL_TARGETS:
        lines.append(f"check {CONTROL} {host} {port} &")
    for target in targets:
        args = " ".join([target.key, shlex.quote(target.host), *map(str, target.ports)])
        lines.append(f"check {args} &")
    lines.append("wait")
    return "\n".join(lines) + "\n"
