"""Registration of a WireGuard device in Cloudflare WARP, by requests curl sends on the server.

Cloudflare documents no such API; the requests are those of wgcf (github.com/ViRb3/wgcf).
"""

import json
import re
from dataclasses import dataclass, field
from ipaddress import IPv4Interface
from typing import Any

from django.utils import timezone

from amnezia_core.cascade_exits import AwgExit, Endpoint
from amnezia_core.errors import CascadeFormatError
from amnezia_core.keys import KeyPair
from apps.cascade.errors import CascadeError, CascadeErrorCode
from apps.ssh.services import RemoteHost

DEVICES_URL = "https://api.cloudflareclient.com/v0a2158/reg"
_HEADERS = (
    "User-Agent: okhttp/3.12.1",
    "CF-Client-Version: a-6.10-2158",
    "Content-Type: application/json",
)
_MTU = 1280
_TIMEOUT = 30  # seconds
# Everything about the request comes through stdin: other users of the server see command lines.
# The API is known to refuse clients whose TLS is not like that of the app.
_CURL = f"curl -sS -m {_TIMEOUT} --tls-max 1.2 --http1.1 -w '\\n%{{http_code}}' -K -"
# Both go into a request later on: a line break would add a line to the settings of curl.
_DEVICE = re.compile(r"[A-Za-z0-9.-]{1,100}")
_TOKEN = re.compile(r"[A-Za-z0-9._-]{1,500}")


@dataclass(frozen=True)
class WarpDevice:
    """A registered device; the token is what lets the panel remove it."""

    device_id: str
    token: str = field(repr=False)

    def __post_init__(self) -> None:
        if not (_DEVICE.fullmatch(self.device_id) and _TOKEN.fullmatch(self.token)):
            raise ValueError("The registration has a bad id or token.")


class WarpApi:
    """Requests from one server; CascadeError when Cloudflare does not do what is asked."""

    def __init__(self, host: RemoteHost) -> None:
        self._host = host

    def register(self) -> tuple[WarpDevice, AwgExit]:
        """Register a new device with a new key; Cloudflare's terms are accepted by this."""
        pair = KeyPair.generate()
        answer = self._request(
            "POST",
            DEVICES_URL,
            body={
                "key": pair.public_key,
                "install_id": "",
                "fcm_token": "",
                "tos": timezone.now().strftime("%Y-%m-%dT%H:%M:%SZ"),
                "model": "PC",
                "type": "Android",
                "locale": "en_US",
            },
        )
        try:
            return _read(json.loads(answer), pair)
        except (ValueError, KeyError, TypeError, IndexError, CascadeFormatError) as error:
            # Without the cause: its text could quote the answer, which has the token.
            detail = type(error).__name__
            raise CascadeError(CascadeErrorCode.WARP_ANSWER, detail) from None

    def remove(self, device: WarpDevice) -> None:
        self._request("DELETE", f"{DEVICES_URL}/{device.device_id}", token=device.token)

    def _request(
        self, method: str, url: str, *, token: str = "", body: dict[str, str] | None = None
    ) -> str:
        """The body of the answer."""
        lines = [f'request = "{method}"', f'url = "{url}"']
        lines += [f'header = "{header}"' for header in _HEADERS]
        if token:
            lines.append(f'header = "Authorization: Bearer {token}"')
        if body is not None:
            lines.append(f"data = {json.dumps(json.dumps(body))}")
        result = self._host.sh(_CURL, stdin="\n".join(lines).encode(), timeout=_TIMEOUT + 10)
        if not result.ok:
            raise CascadeError(CascadeErrorCode.WARP_UNREACHABLE, f"curl: exit {result.exit_code}")
        answer, _line, status = result.output.rpartition("\n")
        if not status.startswith("2"):
            raise CascadeError(CascadeErrorCode.WARP_REFUSED, f"HTTP {status}{_reason(answer)}")
        return answer


def _read(answer: dict[str, Any], pair: KeyPair) -> tuple[WarpDevice, AwgExit]:
    config = answer["config"]
    peer = config["peers"][0]
    # The address instead of the name: DNS may lie about the hosts of Cloudflare.
    host = peer["endpoint"]["v4"].partition(":")[0]
    port = int(peer["endpoint"]["host"].rpartition(":")[2])
    way = AwgExit(
        endpoint=Endpoint(host, port),
        private_key=pair.private_key,
        address=IPv4Interface(config["interface"]["addresses"]["v4"]),
        server_public_key=peer["public_key"],
        mtu=_MTU,
    )
    return WarpDevice(answer["id"], answer["token"]), way


def _reason(answer: str) -> str:
    """The numeric codes of a refusal; its text is not kept."""
    try:
        codes = [int(error["code"]) for error in json.loads(answer)["errors"]]
    except (ValueError, KeyError, TypeError):
        return ""
    return "".join(f", code {code}" for code in codes)
