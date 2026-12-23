"""The cascade image and agent the panel ships: the Dockerfile, the `docker run` options, the
agent file and its digest."""

import functools
import hashlib
from pathlib import Path

import amnezia_core
import apps
from apps.protocols.services.agent_bundle import agent_bundle
from apps.protocols.services.host_scripts import CASCADE_NETWORK

NAME = "lamnezia-cascade"
# A network of its own: the guard closes the bridges of the Amnezia containers.
NETWORK = CASCADE_NETWORK
FOLDER = "/opt/amnezia/cascade"
# Raise it when the Dockerfile or RUN_OPTIONS change.
IMAGE_VERSION = 3

# To enter the network namespaces of the containers the agent needs the PIDs of the host, both
# SYS_ capabilities and no AppArmor profile. It reads from Docker the containers and their events.
# With any reverse path check the answers of the exits do not come back.
# An exit may give the agent the address a client of an entry has: accept_local lets that client in.
RUN_OPTIONS = (
    "--network", NETWORK,
    "--cap-add=NET_ADMIN", "--cap-add=SYS_ADMIN", "--cap-add=SYS_PTRACE",
    "--security-opt", "apparmor=unconfined",
    "--pid", "host",
    "--device", "/dev/net/tun",
    "--sysctl", "net.ipv4.ip_forward=1",
    "--sysctl", "net.ipv4.conf.all.rp_filter=0",
    "--sysctl", "net.ipv4.conf.default.rp_filter=0",
    "--sysctl", "net.ipv4.conf.default.accept_local=1",
    "-v", "/var/run/docker.sock:/var/run/docker.sock",
)  # fmt: skip

_HERE = Path(__file__).resolve().parent.parent
_APPS = Path(apps.__file__).resolve().parent
_CORE = Path(amnezia_core.__file__).resolve().parent


def dockerfile() -> str:
    return (_HERE / "container" / "Dockerfile").read_text(encoding="utf-8")


@functools.cache
def agent_source() -> bytes:
    """The agent file of this release: the agent and the modules it shares with the panel."""
    agent = _HERE / "agent"
    modules = [
        _APPS / "__init__.py",
        _HERE / "__init__.py",
        *(path for path in agent.glob("*.py") if path.name != "__main__.py"),
        *(
            _CORE / name
            for name in ("__init__.py", "domain_names.py", "errors.py", "json_fields.py")
        ),
        *_CORE.glob("cascade*.py"),
    ]
    return agent_bundle(agent / "__main__.py", modules)


def agent_digest() -> str:
    """SHA-256 of the agent of this release."""
    return hashlib.sha256(agent_source()).hexdigest()
