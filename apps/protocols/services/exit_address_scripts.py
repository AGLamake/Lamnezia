"""Shell script and systemd units that send the VPN clients of a server out from another address.

The Amnezia containers, XRay among them, sit in the Docker bridges (the default `bridge` and
`amnezia-dns-net`); Docker's MASQUERADE gives their traffic the main address of the server. With
the cascade, what the AmneziaWG and WireGuard clients send directly leaves through the agent, which
hides them behind its own address in `lamnezia-cascade-net`, so that network is covered too, and
with it the tunnels of the agent to its exits. The
script puts a table of its own into nftables with a nat postrouting chain at priority 99, one
before srcnat (100) where Docker's rules are: the first nat chain that matches sets the address
of a connection, so the subnets of the bridges go out from the exit address on the external
interface. A test server confirmed it with Docker on iptables-nft and with a rule of
iptables-legacy. Answers on the published ports keep the entry address: they follow the
connection, not the chain. Every other container of these bridges goes out from the exit
address too.

`VERSION` counts the changes of the script, so the panel brings it to the servers with an older
one. The script adds the rule only while the address is on the interface, and removes it once the
address is gone, so the clients keep going out rather than lose the network. A systemd timer runs
it again after a reboot and when a network appears, changes or goes, so a cascade installed later
is covered within a minute; nothing in the Amnezia files changes.
"""

import ipaddress
import re
import shlex
from dataclasses import dataclass
from typing import Self

from apps.protocols.services.host_scripts import AMNEZIA_NETWORK, CASCADE_NETWORK

# Raise when the script or its units change: servers with an older one get the new one
# (exit_address.py).
VERSION = 2

UNIT = "lamnezia-exit"
TABLE = "lamnezia_exit"
# srcnat is 100: the chain runs before the MASQUERADE of Docker.
PRIORITY = 99
EXIT_DIR = "/opt/lamnezia/exit"
SCRIPT_PATH = f"{EXIT_DIR}/exit.sh"
SERVICE_PATH = f"/etc/systemd/system/{UNIT}.service"
TIMER_PATH = f"/etc/systemd/system/{UNIT}.timer"
SCRIPT_MODE = 0o755
UNIT_MODE = 0o644
# The rule is marked with the address and the subnets: the script rewrites it when either changes.
MARK = "lamnezia-exit"

HAS_SYSTEMD = "[ -d /run/systemd/system ] && command -v systemctl >/dev/null 2>&1"

# The Docker networks of the Amnezia containers and of the cascade agent; their subnets go out
# from the exit address. One that the server does not have is skipped.
NETWORKS = ("bridge", AMNEZIA_NETWORK, CASCADE_NETWORK)

# Commands the rule and the check need, and the Debian packages that provide them.
PACKAGES = {"nft": "nftables", "curl": "curl"}
MISSING_COMMANDS = (
    f"for cmd in {' '.join(PACKAGES)}; do\n"
    '  command -v "$cmd" >/dev/null 2>&1 || echo "$cmd"\n'
    "done\n"
)

# Addresses on the internet the check reaches over HTTPS from the exit address: no DNS needed.
PROBE_URLS = ("https://1.1.1.1/", "https://8.8.8.8/")
PROBE_TIMEOUT = 10

_DEFAULT_INTERFACE = (
    "ip -4 route show default | awk '{ for (i = 1; i < NF; i++) "
    'if ($i == "dev") { print $(i + 1); exit } }\''
)

_INTERFACE_LINE = "interface "
_ADDRESS_LINE = "address "
_TIMER_LINE = "timer "
_SNAT_LINE = "snat "
_SUBNETS_LINE = "subnets "
_ON_LINE = "on "
_EGRESS_LINE = "egress "

_INTERFACE = re.compile(r"^[\w.@-]{1,15}$")

_FUNCTIONS = (
    r"""
lamnezia_exit_subnets() {
  for net in __NETWORKS__; do
    docker network inspect -f '{{range .IPAM.Config}}{{.Subnet}} {{end}}' "$net" 2>/dev/null
  done | tr ' ' '\n' | grep -E '^[0-9]+\.[0-9]+\.[0-9]+\.[0-9]+/[0-9]+$' | sort -u | paste -sd, -
}

lamnezia_exit_apply() {
  if ! ip -4 -o addr show dev "$INTERFACE" | grep -qF " inet $ADDRESS/"; then
    nft delete table ip __TABLE__ 2>/dev/null \
      && echo "$ADDRESS is not on $INTERFACE: the clients go out from the main address"
    return 0
  fi
  subnets=$(lamnezia_exit_subnets)
  [ -n "$subnets" ] || return 0
  mark="__MARK__ $ADDRESS $subnets"
  nft list chain ip __TABLE__ postrouting 2>/dev/null | grep -qF "comment \"$mark\"" && return 0
  nft -f - <<EOF
table ip __TABLE__
delete table ip __TABLE__
table ip __TABLE__ {
  chain postrouting {
    type nat hook postrouting priority __PRIORITY__; policy accept;
    ip saddr { $subnets } oifname "$INTERFACE" snat to $ADDRESS comment "$mark"
  }
}
EOF
  echo "$INTERFACE: $subnets go out from $ADDRESS"
}
""".replace("__NETWORKS__", " ".join(NETWORKS))
    .replace("__TABLE__", TABLE)
    .replace("__PRIORITY__", str(PRIORITY))
    .replace("__MARK__", MARK)
)

# The manager logs every run of the service; only the lines of the script about a change pass.
SERVICE = f"""[Unit]
Description=Lamnezia: send the Amnezia containers out from the exit address
After=docker.service

[Service]
Type=oneshot
ExecStart=/bin/sh {SCRIPT_PATH}
SyslogLevel=notice
LogLevelMax=notice
"""

# A reboot drops the rule, an install adds a bridge: the timer brings it up to date within a minute.
TIMER = f"""[Unit]
Description=Lamnezia: keep the Amnezia containers going out from the exit address

[Timer]
OnBootSec=15s
OnUnitActiveSec=60s
AccuracySec=5s
Unit={UNIT}.service

[Install]
WantedBy=timers.target
"""

ENABLE = (
    "set -e\n"
    "systemctl daemon-reload\n"
    f"systemctl enable --now {UNIT}.timer >/dev/null 2>&1\n"
    f"sh {SCRIPT_PATH}\n"
)

DISABLE = (
    f"systemctl disable --now {UNIT}.timer >/dev/null 2>&1 || true\n"
    f"systemctl stop {UNIT}.service >/dev/null 2>&1 || true\n"
    f"rm -f {SERVICE_PATH} {TIMER_PATH}\n"
    "systemctl daemon-reload\n"
    f"systemctl reset-failed {UNIT}.service >/dev/null 2>&1 || true\n"
    f"if command -v nft >/dev/null 2>&1; then nft delete table ip {TABLE} 2>/dev/null || true; fi\n"
    f"rm -rf -- {EXIT_DIR}\n"
)

# `interface` is the interface of the default route and `address` each IPv4 address on it;
# `snat` is the address the rule sends the bridges out from, `subnets` the subnets it covers.
STATUS = (
    f"dev=$({_DEFAULT_INTERFACE})\n"
    f'echo "{_INTERFACE_LINE}$dev"\n'
    '[ -n "$dev" ] && ip -4 -o addr show dev "$dev" scope global'
    f' | awk \'{{ split($4, a, "/"); print "{_ADDRESS_LINE}" a[1] }}\'\n'
    f'echo "{_TIMER_LINE}$(systemctl is-active {UNIT}.timer 2>/dev/null || true)"\n'
    "command -v nft >/dev/null 2>&1"
    f" && nft list chain ip {TABLE} postrouting 2>/dev/null"
    f' | sed -n \'s/.* snat to \\([0-9.]*\\) comment "{MARK} [0-9.]* \\([^"]*\\)".*/'
    f"{_SNAT_LINE}\\1\\n{_SUBNETS_LINE}\\2/p'\n"
    "true\n"
)


def validated_address(address: str) -> str:
    """The address as an IPv4 string; raises ValueError for anything else."""
    return str(ipaddress.IPv4Address(address))


def validated_interface(interface: str) -> str:
    if not _INTERFACE.match(interface):
        raise ValueError(f"not an interface name: {interface!r}")
    return interface


def probe(address: str) -> str:
    """Whether the address is on the external interface and the server goes out from it."""
    address = shlex.quote(validated_address(address))
    urls = " ".join(PROBE_URLS)
    return (
        f"dev=$({_DEFAULT_INTERFACE})\n"
        f'if [ -n "$dev" ] && ip -4 -o addr show dev "$dev" | grep -qF " inet "{address}/; then\n'
        f'  echo "{_ON_LINE}yes"\n'
        f'else echo "{_ON_LINE}no"; fi\n'
        f"for url in {urls}; do\n"
        f'  if curl -sS -m {PROBE_TIMEOUT} -o /dev/null --interface {address} "$url"'
        " >/dev/null 2>&1; then\n"
        f'    echo "{_EGRESS_LINE}yes"; exit 0\n'
        "  fi\n"
        "done\n"
        f'echo "{_EGRESS_LINE}no"\n'
    )


def files(address: str, interface: str) -> tuple[tuple[str, str, int], ...]:
    """What the exit address puts on the host: (path, content, mode)."""
    return (
        (SCRIPT_PATH, script(address, interface), SCRIPT_MODE),
        (SERVICE_PATH, SERVICE, UNIT_MODE),
        (TIMER_PATH, TIMER, UNIT_MODE),
    )


def script(address: str, interface: str) -> str:
    return (
        "#!/bin/sh\n"
        "# Lamnezia: the containers of the Amnezia protocols go out from the exit address.\n"
        "# The panel rewrites this file and removes it.\n"
        f"ADDRESS={validated_address(address)}\n"
        f"INTERFACE={validated_interface(interface)}\n"
        f"{_FUNCTIONS}\n"
        "lamnezia_exit_apply\n"
    )


def install_list(missing: list[str]) -> list[str]:
    """Packages that provide the missing commands."""
    return [PACKAGES[command] for command in missing if command in PACKAGES]


@dataclass(frozen=True)
class ExitReading:
    """What STATUS printed: the external interface and its IPv4 addresses, whether the timer
    runs, the address the rule sends the bridges out from (empty without the rule) and the
    subnets it covers."""

    interface: str
    addresses: tuple[str, ...]
    timer_active: bool
    snat: str = ""
    subnets: tuple[str, ...] = ()

    @classmethod
    def parse(cls, text: str) -> Self:
        interface = snat = ""
        addresses: list[str] = []
        subnets: tuple[str, ...] = ()
        timer_active = False
        for line in map(str.strip, text.splitlines()):
            value = line.partition(" ")[2].strip()
            if line.startswith(_INTERFACE_LINE) and _INTERFACE.match(value):
                interface = value
            elif line.startswith(_ADDRESS_LINE) and _is_ipv4(value):
                addresses.append(value)
            elif line.startswith(_TIMER_LINE):
                timer_active = value == "active"
            elif line.startswith(_SNAT_LINE) and _is_ipv4(value):
                snat = value
            elif line.startswith(_SUBNETS_LINE):
                subnets = tuple(filter(None, value.replace(" ", "").split(",")))
        return cls(interface, tuple(dict.fromkeys(addresses)), timer_active, snat, subnets)

    def sends_out(self, address: str) -> bool:
        """The rule sends the bridges out from the address and the timer keeps it."""
        return self.timer_active and self.snat == address


@dataclass(frozen=True)
class ProbeReading:
    """What `probe` printed: the address is on the interface, and the server goes out from it."""

    on_interface: bool
    egress: bool

    @classmethod
    def parse(cls, text: str) -> Self:
        lines = {line.strip() for line in text.splitlines()}
        return cls(f"{_ON_LINE}yes" in lines, f"{_EGRESS_LINE}yes" in lines)


def _is_ipv4(value: str) -> bool:
    try:
        ipaddress.IPv4Address(value)
    except ValueError:
        return False
    return True
