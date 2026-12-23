# Lamnezia cascade: sends the clients of the Amnezia containers out through exits.
# amneziawg-go and awg connect to the exits; nftables and iproute2 route, here and in the
# containers of the entries; conntrack drops the connections of a failed exit.
FROM amneziavpn/amneziawg-go:latest

RUN apk add --no-cache python3 nftables conntrack-tools dumb-init iproute2 util-linux-misc

# The panel writes agent.py and config.json into the folder after `docker run`; until then the
# container waits, and a restart picks up a new agent.
RUN mkdir -p /opt/amnezia/cascade && chmod 700 /opt/amnezia/cascade
RUN printf '%s\n' '#!/bin/sh' \
    'until [ -f /opt/amnezia/cascade/agent.py ]; do sleep 1; done' \
    'exec python3 -u /opt/amnezia/cascade/agent.py' > /opt/amnezia/start.sh \
    && chmod a+x /opt/amnezia/start.sh

ENTRYPOINT [ "dumb-init", "/opt/amnezia/start.sh" ]
