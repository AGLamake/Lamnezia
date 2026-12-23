"""Files and scripts that put the leak guard of the cascade on a server.

The unit loads the rules before the network and Docker, with no container let through: after a
boot the clients wait for the agent, which keeps the rules from then on
(`apps/cascade/agent/guard.py`). It needs systemd: a server without it cannot have the cascade.
"""

from apps.cascade.agent.guard import TABLE, ruleset

UNIT = "lamnezia-cascade-guard"
GUARD_DIR = "/opt/lamnezia/cascade"
RULES_PATH = f"{GUARD_DIR}/guard.nft"
SERVICE_PATH = f"/etc/systemd/system/{UNIT}.service"

SERVICE = f"""[Unit]
Description=Lamnezia: keep the clients of the cascade off the address of the server
DefaultDependencies=no
After=local-fs.target systemd-modules-load.service
Before=network-pre.target docker.service
Wants=network-pre.target

[Service]
Type=oneshot
RemainAfterExit=yes
ExecStart=/usr/bin/env nft -f {RULES_PATH}

[Install]
WantedBy=multi-user.target
"""

# What the guard puts on the host: (path, content, mode).
FILES = (
    (RULES_PATH, ruleset(), 0o644),
    (SERVICE_PATH, SERVICE, 0o644),
)

# The unit is only enabled: the agent loads the rules now, with the ports of the other containers.
ENABLE = f"set -e\ncommand -v nft >/dev/null\nsystemctl daemon-reload\nsystemctl enable {UNIT}\n"

# After the agent is gone, or it would load the rules again.
DISABLE = (
    f"systemctl disable {UNIT} >/dev/null 2>&1 || true\n"
    f"rm -f {SERVICE_PATH}\n"
    "systemctl daemon-reload\n"
    f"rm -rf -- {GUARD_DIR}\n"
    f"nft delete table inet {TABLE} 2>/dev/null || true\n"
    f"nft delete table bridge {TABLE} 2>/dev/null || true\n"
)
