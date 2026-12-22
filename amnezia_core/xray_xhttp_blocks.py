"""Blocks of the XHTTP settings of XRay: padding and xmux, and how their values are read.

Mirrors XrayXPaddingConfig and XrayXmuxConfig of upstream (xrayProtocolConfig.cpp).
"""

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

Range = tuple[str, str]

NO_RANGE: Range = ("", "")
PLACEMENTS = frozenset({"path", "cookie", "header", "query"})
_ZERO_RANGE: Range = ("0", "0")
_DEFAULT_PADDING_KEY = "x_padding"
_DEFAULT_PADDING_HEADER = "X-Padding"
_DEFAULT_PADDING_BYTES = (100, 1000)
_PADDING_METHODS = frozenset({"repeat-x", "tokenish"})
_QUERY_IN_HEADER = "Query in header"
# Field of XmuxSettings -> its name in the app's settings and in xray.
_XMUX_RANGES = {
    "max_concurrency": ("xmux_max_concurrency", "maxConcurrency"),
    "max_connections": ("xmux_max_connections", "maxConnections"),
    "c_max_reuse_times": ("xmux_c_max_reuse_times", "cMaxReuseTimes"),
    "h_max_request_times": ("xmux_h_max_request_times", "hMaxRequestTimes"),
    "h_max_reusable_secs": ("xmux_h_max_reusable_secs", "hMaxReusableSecs"),
}


@dataclass(frozen=True)
class XPaddingSettings:
    """Random padding of the requests, by default hidden in a cookie."""

    obfs_mode: bool = True
    bytes_range: Range = NO_RANGE
    key: str = ""
    header: str = ""
    placement: str = "Cookie"
    method: str = "Repeat-x"

    @classmethod
    def from_xray(cls, xhttp: Mapping[str, Any]) -> "XPaddingSettings":
        """readPaddingFromObject; the nested block is of older versions of the app.

        Unlike the app, no `xPaddingObfsMode` means off, as xray itself takes it: a key with the
        padding turned on would not connect to such a server.
        """
        block = mapping(xhttp.get("xPadding"))
        source = block or xhttp
        placement = text(source, "xPaddingPlacement") or cls.placement
        if placement.lower() == "queryinheader":
            placement = _QUERY_IN_HEADER
        return cls(
            obfs_mode=flag(source, "xPaddingObfsMode", default=bool(block)),
            bytes_range=parse_range(source.get("xPaddingBytes"), NO_RANGE),
            key=text(source, "xPaddingKey"),
            header=text(source, "xPaddingHeader"),
            placement=shown(placement, PLACEMENTS),
            method=shown(text(source, "xPaddingMethod") or cls.method, _PADDING_METHODS),
        )

    def to_xray(self) -> dict[str, Any]:
        data: dict[str, Any] = {"xPaddingObfsMode": self.obfs_mode}
        if not self.obfs_mode:
            return data
        if any(self.bytes_range):
            low, high = (
                number(text) if text else default
                for text, default in zip(self.bytes_range, _DEFAULT_PADDING_BYTES, strict=True)
            )
            data["xPaddingBytes"] = f"{low}-{max(low, high)}"
        placement = self.placement.strip()
        in_header = placement.lower() in ("queryinheader", _QUERY_IN_HEADER.lower())
        method = self.method.strip().lower()
        return data | {
            "xPaddingKey": self.key or _DEFAULT_PADDING_KEY,
            "xPaddingHeader": self.header or _DEFAULT_PADDING_HEADER,
            "xPaddingPlacement": "queryInHeader" if in_header else placement.lower(),
            # Methods an early version of the app offered and xray does not know.
            "xPaddingMethod": "repeat-x" if method in ("random", "zero") else method,
        }

    @classmethod
    def from_json(cls, data: Mapping[str, Any]) -> "XPaddingSettings":
        return cls(
            obfs_mode=flag(data, "xpadding_obfs_mode", default=True),
            bytes_range=range_of(data, "xpadding_bytes", NO_RANGE),
            key=text(data, "xpadding_key"),
            header=text(data, "xpadding_header"),
            placement=text(data, "xpadding_placement") or cls.placement,
            method=text(data, "xpadding_method") or cls.method,
        )

    def to_json(self) -> dict[str, Any]:
        texts = {
            **range_json("xpadding_bytes", self.bytes_range),
            "xpadding_key": self.key,
            "xpadding_header": self.header,
            "xpadding_placement": self.placement,
            "xpadding_method": self.method,
        }
        return {"xpadding_obfs_mode": self.obfs_mode, **filled(texts)}


@dataclass(frozen=True)
class XmuxSettings:
    """Reuse of the connections by the client; zeros leave it to xray."""

    enabled: bool = True
    max_concurrency: Range = _ZERO_RANGE
    max_connections: Range = _ZERO_RANGE
    c_max_reuse_times: Range = _ZERO_RANGE
    h_max_request_times: Range = _ZERO_RANGE
    h_max_reusable_secs: Range = _ZERO_RANGE
    keep_alive_period: str = ""

    @classmethod
    def from_xray(cls, data: Mapping[str, Any]) -> "XmuxSettings":
        ranges: dict[str, Any] = {
            name: parse_range(data.get(key), _ZERO_RANGE) for name, (_, key) in _XMUX_RANGES.items()
        }
        return cls(**ranges, keep_alive_period=number_text(data, "hKeepAlivePeriod"))

    def to_xray(self) -> dict[str, Any]:
        """Only what is set; empty when the block must not be sent at all."""
        data: dict[str, Any] = {}
        if not self.enabled:
            return data
        for name, (_, key) in _XMUX_RANGES.items():
            low, high = (text or "0" for text in getattr(self, name))
            if (low, high) != _ZERO_RANGE:
                data[key] = int(low) if low == high and low.isdigit() else f"{low}-{high}"
        if self.keep_alive_period:
            data["hKeepAlivePeriod"] = number(self.keep_alive_period)
        return data

    @classmethod
    def from_json(cls, data: Mapping[str, Any]) -> "XmuxSettings":
        ranges: dict[str, Any] = {
            name: range_of(data, key, _ZERO_RANGE) for name, (key, _) in _XMUX_RANGES.items()
        }
        return cls(
            enabled=flag(data, "xmux_enabled", default=True),
            **ranges,
            keep_alive_period=text(data, "xmux_h_keep_alive_period"),
        )

    def to_json(self) -> dict[str, Any]:
        data: dict[str, Any] = {"xmux_enabled": self.enabled}
        for name, (key, _) in _XMUX_RANGES.items():
            data |= filled(range_json(key, getattr(self, name)))
        return data | filled({"xmux_h_keep_alive_period": self.keep_alive_period})


def mapping(value: object) -> Mapping[str, Any]:
    return value if isinstance(value, dict) else {}


def text(data: Mapping[str, Any], *keys: str) -> str:
    """The first filled string under `keys`; as in Qt, a value of another type is none."""
    values = (data.get(key) for key in keys)
    return next((value for value in values if isinstance(value, str) and value), "")


def flag(data: Mapping[str, Any], key: str, *, default: bool) -> bool:
    value = data.get(key)
    return value if isinstance(value, bool) else default


def filled(texts: Mapping[str, str]) -> dict[str, str]:
    return {key: text for key, text in texts.items() if text}


def shown(value: str, known: frozenset[str]) -> str:
    """A value of xray as the app shows it: `stream-one` -> `Stream-one`."""
    return value.capitalize() if value.lower() in known else value


def number(text: str) -> int:
    """QString::toInt: text that is not a number is 0."""
    try:
        return int(text)
    except ValueError:
        return 0


def number_text(data: Mapping[str, Any], key: str) -> str:
    """A number as the app keeps it; empty when the key is missing."""
    return str(number(str(data[key]))) if key in data else ""


def parse_range(value: object, default: Range) -> Range:
    """parseIntRange: `5`, `"5"`, `"5-9"` or the older `{"from": 5, "to": 9}`."""
    if isinstance(value, dict) and ("from" in value or "to" in value):
        return str(value.get("from", 0)), str(value.get("to", 0))
    if isinstance(value, bool) or not isinstance(value, int | float | str):
        return default
    text = value.strip() if isinstance(value, str) else str(int(value))
    dash = text.find("-", 1)
    if dash > 0:
        return text[:dash].strip() or default[0], text[dash + 1 :].strip() or default[1]
    return (text, text) if text else default


def range_of(data: Mapping[str, Any], key: str, default: Range) -> Range:
    low, high = text(data, f"{key}_min"), text(data, f"{key}_max")
    return low or default[0], high or default[1]


def range_json(key: str, value: Range) -> dict[str, str]:
    return {f"{key}_min": value[0], f"{key}_max": value[1]}
