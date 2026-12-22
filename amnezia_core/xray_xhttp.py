"""XHTTP transport of XRay: `xhttpSettings` of server.json and clients, the app's own settings.

Mirrors XrayXhttpConfig of upstream (xrayProtocolConfig.cpp). Values are kept as the settings
page of the app keeps them: strings such as `Stream-one` or `Path`, an empty one meaning the
default of xray.
"""

import re
from collections.abc import Mapping
from dataclasses import dataclass, field, fields
from typing import Any

from amnezia_core.xray_xhttp_blocks import (
    NO_RANGE,
    PLACEMENTS,
    Range,
    XmuxSettings,
    XPaddingSettings,
    filled,
    flag,
    mapping,
    number,
    number_text,
    parse_range,
    range_json,
    range_of,
    shown,
    text,
)

XHTTP = "xhttp"
# Older cores refuse these settings or, worse, take them and serve no client.
MIN_XRAY_VERSION = (26, 3, 27)
_VERSION = re.compile(r"^Xray (\d+)\.(\d+)\.(\d+)", re.MULTILINE)


def runs_xhttp(version_output: str) -> bool:
    """`xray version` tells a core that works with the XHTTP settings of the app."""
    found = _VERSION.search(version_output)
    return found is not None and tuple(map(int, found.groups())) >= MIN_XRAY_VERSION


_DEFAULT_PATH = "/"
_DEFAULT_METHOD = "POST"
_PACKET_UP = "packet-up"
# Values of xray the app shows capitalized; any other value is kept as it is.
_MODES = frozenset({"auto", _PACKET_UP, "stream-up", "stream-one"})
_DATA_PLACEMENTS = frozenset({"body", "auto", "header", "cookie"})
# Text fields and ranges of XhttpSettings -> their names in the app's settings.
_TEXTS = {
    "mode": "xhttp_mode",
    "host": "xhttp_host",
    "path": "xhttp_path",
    "session_placement": "xhttp_session_placement",
    "session_key": "xhttp_session_key",
    "seq_placement": "xhttp_seq_placement",
    "seq_key": "xhttp_seq_key",
    "uplink_data_placement": "xhttp_uplink_data_placement",
    "uplink_data_key": "xhttp_uplink_data_key",
    "uplink_method": "xhttp_uplink_method",
    "uplink_chunk_size": "xhttp_uplink_chunk_size",
    "max_buffered_posts": "xhttp_sc_max_buffered_posts",
}
_RANGES = {
    "min_posts_interval_ms": "xhttp_sc_min_posts_interval_ms",
    "max_each_post_bytes": "xhttp_sc_max_each_post_bytes",
    "stream_up_server_secs": "xhttp_sc_stream_up_server_secs",
}


@dataclass(frozen=True)
class XhttpSettings:
    """XHTTP as the app sets it up; the defaults are those of applyDefaults()."""

    mode: str = "Stream-one"
    host: str = "www.googletagmanager.com"
    path: str = ""
    disable_grpc: bool = True
    disable_sse: bool = True
    session_placement: str = "Path"
    session_key: str = ""
    seq_placement: str = "Path"
    seq_key: str = ""
    uplink_data_placement: str = "Body"
    uplink_data_key: str = ""
    uplink_method: str = _DEFAULT_METHOD
    uplink_chunk_size: str = ""
    max_buffered_posts: str = ""
    max_each_post_bytes: Range = ("1000000", "1000000")
    min_posts_interval_ms: Range = ("100", "800")
    stream_up_server_secs: Range = ("1", "100")
    padding: XPaddingSettings = field(default_factory=XPaddingSettings)
    xmux: XmuxSettings = field(default_factory=XmuxSettings)

    @classmethod
    def from_server(cls, data: object) -> "XhttpSettings":
        """`xhttpSettings` of server.json as applyStreamSettingsFromJson reads it.

        What only clients need is not in the file: they get the defaults.
        """
        xhttp = mapping(data)
        chunk = xhttp.get("uplinkChunkSize", xhttp.get("xhttpUplinkChunkSize"))
        session = text(xhttp, "sessionIDPlacement", "sessionPlacement", "scSessionPlacement")
        uplink_data = text(xhttp, "uplinkDataPlacement", "scUplinkDataPlacement")
        mode = text(xhttp, "mode") or "auto" if "mode" in xhttp else cls.mode
        return cls(
            mode=shown(mode, _MODES),
            host=text(xhttp, "host") or cls.host,
            path=text(xhttp, "path"),
            disable_grpc=flag(xhttp, "noGRPCHeader", default=False),
            disable_sse=flag(xhttp, "noSSEHeader", default=False),
            session_placement=shown(session or cls.session_placement, PLACEMENTS),
            session_key=text(xhttp, "sessionIDKey", "sessionKey"),
            seq_placement=shown(
                text(xhttp, "seqPlacement", "scSeqPlacement") or cls.seq_placement, PLACEMENTS
            ),
            seq_key=text(xhttp, "seqKey"),
            uplink_data_placement=shown(uplink_data or cls.uplink_data_placement, _DATA_PLACEMENTS),
            uplink_data_key=text(xhttp, "uplinkDataKey"),
            uplink_method=text(xhttp, "uplinkHTTPMethod", "method") or cls.uplink_method,
            uplink_chunk_size=parse_range(chunk, NO_RANGE)[0],
            max_buffered_posts=number_text(xhttp, "scMaxBufferedPosts"),
            max_each_post_bytes=parse_range(
                xhttp.get("scMaxEachPostBytes"), cls.max_each_post_bytes
            ),
            min_posts_interval_ms=parse_range(
                xhttp.get("scMinPostsIntervalMs"), cls.min_posts_interval_ms
            ),
            stream_up_server_secs=parse_range(
                xhttp.get("scStreamUpServerSecs"), cls.stream_up_server_secs
            ),
            padding=XPaddingSettings.from_xray(xhttp),
            xmux=XmuxSettings.from_xray(mapping(xhttp.get("xmux"))),
        )

    def server_json(self) -> dict[str, Any]:
        """`xhttpSettings` of server.json, without the settings only clients read."""
        path = self.path.strip() or _DEFAULT_PATH
        data: dict[str, Any] = {
            "host": self.host,
            "path": path if path.startswith("/") else f"/{path}",
            "mode": self._mode,
        }
        if self.disable_grpc:
            data["noGRPCHeader"] = True
        if self.disable_sse:
            data["noSSEHeader"] = True
        data |= self._placements()
        if self.max_buffered_posts:
            data["scMaxBufferedPosts"] = number(self.max_buffered_posts)
        data["scMaxEachPostBytes"] = "-".join(self.max_each_post_bytes)
        data["scStreamUpServerSecs"] = "-".join(self.stream_up_server_secs)
        return data | self.padding.to_xray()

    def client_json(self) -> dict[str, Any]:
        """`xhttpSettings` of a client config."""
        method = self.uplink_method.upper()
        if method == "GET" and self._mode != _PACKET_UP:
            method = _DEFAULT_METHOD
        data = self.server_json() | {
            "uplinkHTTPMethod": method,
            "scMinPostsIntervalMs": "-".join(self.min_posts_interval_ms),
        }
        if self.uplink_chunk_size not in ("", "0"):
            data["uplinkChunkSize"] = number(self.uplink_chunk_size)
        if xmux := self.xmux.to_xray():
            data["xmux"] = xmux
        return data

    @classmethod
    def from_json(cls, data: Mapping[str, Any]) -> "XhttpSettings":
        """The `xhttp` object the app keeps, as `to_json` writes it."""
        defaults: dict[str, Any] = {item.name: item.default for item in fields(cls)}
        texts: dict[str, Any] = {
            name: text(data, key) or defaults[name] for name, key in _TEXTS.items()
        }
        ranges: dict[str, Any] = {
            name: range_of(data, key, defaults[name]) for name, key in _RANGES.items()
        }
        return cls(
            **texts,
            **ranges,
            disable_grpc=flag(data, "xhttp_disable_grpc", default=True),
            disable_sse=flag(data, "xhttp_disable_sse", default=False),
            padding=XPaddingSettings.from_json(mapping(data.get("xPadding"))),
            xmux=XmuxSettings.from_json(mapping(data.get("xmux"))),
        )

    def to_json(self) -> dict[str, Any]:
        """XrayXhttpConfig::toJson: the settings the app shows and stores."""
        texts = {key: getattr(self, name) for name, key in _TEXTS.items()}
        for name, key in _RANGES.items():
            texts |= range_json(key, getattr(self, name))
        return {
            **filled(texts),
            "xhttp_disable_grpc": self.disable_grpc,
            "xhttp_disable_sse": self.disable_sse,
            "xmux": self.xmux.to_json(),
            "xPadding": self.padding.to_json(),
        }

    @property
    def _mode(self) -> str:
        return self.mode.strip().lower() or "auto"

    def _placements(self) -> dict[str, str]:
        """Where the session id, the packet number and the data of a request go."""
        data = self.uplink_data_placement.lower()
        texts = {
            "sessionIDPlacement": _placement(self.session_placement),
            "seqPlacement": _placement(self.seq_placement),
            "sessionIDKey": self.session_key,
            "seqKey": self.seq_key,
            "uplinkDataKey": self.uplink_data_key,
        }
        if self._mode == _PACKET_UP or data not in ("header", "cookie"):
            texts["uplinkDataPlacement"] = data
        return filled(texts)


def _placement(value: str) -> str:
    return "" if value.lower() == "none" else value.lower()
