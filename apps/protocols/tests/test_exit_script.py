"""The script of the exit address run by a real shell against made-up Docker networks."""

import shlex
import shutil
import subprocess
from pathlib import Path

import pytest

from agent_kit.tests.nft_check import check_ruleset
from apps.cascade.services import image
from apps.protocols.services import exit_address_scripts as scripts

pytestmark = pytest.mark.skipif(shutil.which("sh") is None, reason="needs a POSIX shell")

ADDRESS = "203.0.113.20"
BRIDGE = "172.17.0.0/16"
AMNEZIA = "172.29.172.0/24"
CASCADE = "172.19.0.0/16"


class Host:
    """A directory that keeps the subnet of each network and the loaded ruleset."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self.network("bridge", BRIDGE)
        self.network("amnezia-dns-net", AMNEZIA)

    def network(self, name: str, subnet: str) -> None:
        (self.root / name).write_text(f"{subnet} \n", newline="\n")

    def remove(self, name: str) -> None:
        (self.root / name).unlink()

    def run(self) -> str:
        """One run of the timer; the ruleset on the host after it."""
        sh = str(shutil.which("sh"))
        rules = shlex.quote((self.root / "rules.nft").as_posix())
        root = shlex.quote(self.root.as_posix())
        fakes = (
            f'docker() {{ cat {root}/"$5" 2>/dev/null || {{ echo; return 1; }}; }}\n'
            f"ip() {{ echo '2: eth0    inet {ADDRESS}/24 scope global eth0'; }}\n"
            "nft() {\n"
            '  case "$1" in\n'
            f"    -f) cat > {rules} ;;\n"
            f"    list) cat {rules} 2>/dev/null ;;\n"
            f"    delete) rm -f {rules} ;;\n"
            "  esac\n"
            "}\n"
        )
        script = fakes + scripts.script(ADDRESS, "eth0")
        done = subprocess.run(
            [sh], input=script.encode(), capture_output=True, check=False, timeout=30
        )
        assert done.returncode == 0, done.stderr.decode()
        assert not done.stderr, done.stderr.decode()
        return (self.root / "rules.nft").read_text()


def sources(*subnets: str) -> str:
    return f"ip saddr {{ {','.join(sorted(subnets))} }} oifname"


def test_the_rule_follows_the_network_of_the_cascade(tmp_path: Path) -> None:
    host = Host(tmp_path)

    assert sources(BRIDGE, AMNEZIA) in host.run()

    host.network(image.NETWORK, CASCADE)
    assert sources(BRIDGE, AMNEZIA, CASCADE) in host.run()

    host.network(image.NETWORK, "172.20.0.0/16")
    changed = host.run()
    assert sources(BRIDGE, AMNEZIA, "172.20.0.0/16") in changed
    assert CASCADE not in changed

    host.remove(image.NETWORK)
    assert sources(BRIDGE, AMNEZIA) in host.run()


def test_nft_accepts_the_rule(tmp_path: Path) -> None:
    host = Host(tmp_path)
    host.network(image.NETWORK, CASCADE)

    check_ruleset(host.run())
