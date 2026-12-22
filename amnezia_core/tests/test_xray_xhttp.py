"""XHTTP settings: what the app writes to server.json, the client config and the vpn:// key."""

from dataclasses import replace
from typing import Any

import pytest

from amnezia_core.xray_xhttp import XhttpSettings, runs_xhttp
from amnezia_core.xray_xhttp_blocks import XmuxSettings, XPaddingSettings

# XrayServerConfig::streamSettingsJson for a server switched to XHTTP with nothing else touched.
DEFAULT_SERVER = {
    "host": "www.googletagmanager.com",
    "path": "/",
    "mode": "stream-one",
    "noGRPCHeader": True,
    "noSSEHeader": True,
    "sessionIDPlacement": "path",
    "seqPlacement": "path",
    "uplinkDataPlacement": "body",
    "scMaxEachPostBytes": "1000000-1000000",
    "scStreamUpServerSecs": "1-100",
    "xPaddingObfsMode": True,
    "xPaddingKey": "x_padding",
    "xPaddingHeader": "X-Padding",
    "xPaddingPlacement": "cookie",
    "xPaddingMethod": "repeat-x",
}
DEFAULT_CLIENT = {**DEFAULT_SERVER, "uplinkHTTPMethod": "POST", "scMinPostsIntervalMs": "100-800"}

# fullyConfigured() of the upstream test testXrayServerInbound.cpp.
FULL = XhttpSettings(
    mode="Stream-up",
    host="host.example.com",
    path="/p",
    uplink_method="PUT",
    uplink_chunk_size="4096",
    session_placement="Query",
    session_key="sid",
    seq_placement="Query",
    seq_key="page",
    uplink_data_placement="Auto",
    uplink_data_key="x_data",
    max_buffered_posts="77",
    max_each_post_bytes=("1000", "2000"),
    min_posts_interval_ms=("30", "60"),
    stream_up_server_secs=("5", "9"),
    padding=XPaddingSettings(
        bytes_range=("100", "1000"),
        key="_dc",
        header="Referer",
        placement="Query in header",
        method="Tokenish",
    ),
    xmux=XmuxSettings(max_concurrency=("16", "32"), keep_alive_period="45"),
)
FULL_SERVER = {
    "host": "host.example.com",
    "path": "/p",
    "mode": "stream-up",
    "noGRPCHeader": True,
    "noSSEHeader": True,
    "sessionIDPlacement": "query",
    "seqPlacement": "query",
    "sessionIDKey": "sid",
    "seqKey": "page",
    "uplinkDataPlacement": "auto",
    "uplinkDataKey": "x_data",
    "scMaxBufferedPosts": 77,
    "scMaxEachPostBytes": "1000-2000",
    "scStreamUpServerSecs": "5-9",
    "xPaddingObfsMode": True,
    "xPaddingBytes": "100-1000",
    "xPaddingKey": "_dc",
    "xPaddingHeader": "Referer",
    "xPaddingPlacement": "queryInHeader",
    "xPaddingMethod": "tokenish",
}
FULL_CLIENT = {
    **FULL_SERVER,
    "uplinkHTTPMethod": "PUT",
    "uplinkChunkSize": 4096,
    "scMinPostsIntervalMs": "30-60",
    "xmux": {"maxConcurrency": "16-32", "hKeepAlivePeriod": 45},
}


@pytest.mark.parametrize(
    ("settings", "server", "client"),
    [(XhttpSettings(), DEFAULT_SERVER, DEFAULT_CLIENT), (FULL, FULL_SERVER, FULL_CLIENT)],
)
def test_settings_are_written_as_the_app_writes_them(
    settings: XhttpSettings, server: dict[str, Any], client: dict[str, Any]
) -> None:
    assert settings.server_json() == server
    assert settings.client_json() == client


def test_app_settings_of_the_default_install() -> None:
    zero_ranges = {
        f"xmux_{name}_{side}": "0"
        for name in (
            "max_concurrency",
            "max_connections",
            "c_max_reuse_times",
            "h_max_request_times",
            "h_max_reusable_secs",
        )
        for side in ("min", "max")
    }
    assert XhttpSettings().to_json() == {
        "xhttp_mode": "Stream-one",
        "xhttp_host": "www.googletagmanager.com",
        "xhttp_disable_grpc": True,
        "xhttp_disable_sse": True,
        "xhttp_session_placement": "Path",
        "xhttp_seq_placement": "Path",
        "xhttp_uplink_data_placement": "Body",
        "xhttp_uplink_method": "POST",
        "xhttp_sc_min_posts_interval_ms_min": "100",
        "xhttp_sc_min_posts_interval_ms_max": "800",
        "xhttp_sc_max_each_post_bytes_min": "1000000",
        "xhttp_sc_max_each_post_bytes_max": "1000000",
        "xhttp_sc_stream_up_server_secs_min": "1",
        "xhttp_sc_stream_up_server_secs_max": "100",
        "xmux": {"xmux_enabled": True, **zero_ranges},
        "xPadding": {
            "xpadding_obfs_mode": True,
            "xpadding_placement": "Cookie",
            "xpadding_method": "Repeat-x",
        },
    }


@pytest.mark.parametrize("settings", [XhttpSettings(), FULL, XhttpSettings(disable_sse=False)])
def test_app_settings_are_read_back(settings: XhttpSettings) -> None:
    assert XhttpSettings.from_json(settings.to_json()) == settings


def test_server_json_gives_back_all_but_the_client_settings() -> None:
    assert XhttpSettings.from_server(XhttpSettings().server_json()) == replace(
        XhttpSettings(),
        path="/",
        padding=XPaddingSettings(key="x_padding", header="X-Padding"),
    )
    assert XhttpSettings.from_server(FULL_SERVER) == replace(
        FULL,
        uplink_method="POST",
        uplink_chunk_size="",
        min_posts_interval_ms=("100", "800"),
        xmux=XmuxSettings(),
    )


def test_settings_written_for_clients_too_are_read_from_server_json() -> None:
    assert XhttpSettings.from_server(FULL_CLIENT) == FULL


def test_sparse_server_json_describes_what_xray_does_with_it() -> None:
    settings = XhttpSettings.from_server({"path": "/secret"})

    client = settings.client_json()
    assert (client["path"], client["mode"]) == ("/secret", "stream-one")
    # Obfuscated padding is off in xray unless server.json turns it on.
    assert client["xPaddingObfsMode"] is False
    assert not {"xPaddingKey", "noGRPCHeader", "noSSEHeader", "xmux"} & client.keys()


def test_names_of_older_xray_versions_are_read() -> None:
    settings = XhttpSettings.from_server(
        {
            "mode": "",
            "method": "put",
            "sessionPlacement": "cookie",
            "sessionKey": "sid",
            "scSeqPlacement": "header",
            "scUplinkDataPlacement": "auto",
            "xhttpUplinkChunkSize": 2048,
            "scMaxEachPostBytes": {"from": 10, "to": 20},
            "scStreamUpServerSecs": 30,
            "xPadding": {"xPaddingBytes": "200", "xPaddingPlacement": "query"},
        }
    )

    client = settings.client_json()
    assert client["mode"] == "auto"
    assert client["uplinkHTTPMethod"] == "PUT"
    assert (client["sessionIDPlacement"], client["sessionIDKey"]) == ("cookie", "sid")
    assert (client["seqPlacement"], client["uplinkDataPlacement"]) == ("header", "auto")
    assert client["uplinkChunkSize"] == 2048
    assert (client["scMaxEachPostBytes"], client["scStreamUpServerSecs"]) == ("10-20", "30-30")
    assert client["xPaddingObfsMode"] is True
    assert (client["xPaddingBytes"], client["xPaddingPlacement"]) == ("200-200", "query")


@pytest.mark.parametrize("value", ["text", 5, None, [], {"xmux": "x", "path": 7, "host": None}])
def test_values_of_a_wrong_type_are_defaults(value: Any) -> None:
    assert XhttpSettings.from_server(value).client_json()["path"] == "/"


def test_get_and_header_data_need_the_packet_up_mode() -> None:
    settings = XhttpSettings(uplink_method="get", uplink_data_placement="Header")

    assert settings.client_json()["uplinkHTTPMethod"] == "POST"
    assert "uplinkDataPlacement" not in settings.server_json()

    packets = replace(settings, mode="Packet-up").client_json()
    assert (packets["uplinkHTTPMethod"], packets["uplinkDataPlacement"]) == ("GET", "header")


def test_path_padding_and_empty_placements_are_normalized() -> None:
    settings = XhttpSettings(
        path=" api ",
        session_placement="None",
        padding=XPaddingSettings(bytes_range=("2000", ""), method="Random"),
    )

    server = settings.server_json()
    assert server["path"] == "/api"
    assert "sessionIDPlacement" not in server
    assert (server["xPaddingBytes"], server["xPaddingMethod"]) == ("2000-2000", "repeat-x")


def test_xmux_sends_only_what_is_set() -> None:
    xmux = XmuxSettings(max_connections=("3", "3"), c_max_reuse_times=("0", "64"))

    assert XhttpSettings(xmux=xmux).client_json()["xmux"] == {
        "maxConnections": 3,
        "cMaxReuseTimes": "0-64",
    }
    assert "xmux" not in XhttpSettings(xmux=replace(xmux, enabled=False)).client_json()
    assert "xmux" not in XhttpSettings(xmux=xmux).server_json()


@pytest.mark.parametrize(
    ("output", "works"),
    [
        ("Xray 26.7.28 (Xray, Penetrates Everything.) 5ca6f4b (go1.26.5 linux/amd64)\n", True),
        ("Xray 26.3.27 (Xray, Penetrates Everything.)", True),
        ("Xray 26.2.6 (Xray, Penetrates Everything.)", False),
        ("Xray 1.8.11 (Xray, Penetrates Everything.)", False),
        ("sh: xray: not found", False),
    ],
)
def test_xhttp_needs_a_recent_core(output: str, works: bool) -> None:
    assert runs_xhttp(output) is works
