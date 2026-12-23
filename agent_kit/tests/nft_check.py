"""The real `nft -c` for the rulesets of the agents, skipped where it cannot run."""

import os
import shutil
import subprocess
from typing import NoReturn

import pytest


def check_ruleset(text: str) -> None:
    """Fail unless nft accepts the ruleset."""
    nft = shutil.which("nft")
    if nft is None:
        _skip("nft is not installed")
    check = subprocess.run(
        [nft, "-c", "-f", "-"], input=text, capture_output=True, text=True, check=False
    )
    if "Operation not permitted" in check.stderr:
        _skip("nft needs CAP_NET_ADMIN")
    assert check.returncode == 0, check.stderr


def _skip(reason: str) -> NoReturn:
    """Skip the nft check, unless CI demands it (LAMNEZIA_REQUIRE_NFT=1) and a skip must fail."""
    if os.environ.get("LAMNEZIA_REQUIRE_NFT") == "1":
        pytest.fail(f"{reason}, but LAMNEZIA_REQUIRE_NFT=1")
    pytest.skip(reason)
