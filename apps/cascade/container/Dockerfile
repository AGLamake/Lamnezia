# Lamnezia cascade: sends the clients of the Amnezia containers out through exits.
# amneziawg-go and awg connect to the AmneziaWG exits, hev-socks5-tunnel to the proxies; nftables
# and iproute2 route, here and in the containers of the entries; conntrack drops the connections of
# a failed exit; dnsmasq resolves the domains of the rules and puts their addresses into the sets.
FROM amneziavpn/amneziawg-go:latest AS awg

# A newer Alpine than the one of that image: its dnsmasq cannot fill nftables sets.
FROM alpine:3.22

COPY --from=awg /usr/bin/amneziawg-go /usr/bin/awg /usr/bin/

RUN apk add --no-cache python3 nftables conntrack-tools dumb-init iproute2 util-linux-misc \
    dnsmasq-dnssec-nftset \
    && dnsmasq --version | grep -q ' nftset'

# The AmneziaWG image is for x86_64 only, and so is this file of the hev-socks5-tunnel release.
RUN wget -q -O /usr/bin/hev-socks5-tunnel \
    https://github.com/heiher/hev-socks5-tunnel/releases/download/2.21.0/hev-socks5-tunnel-linux-x86_64 \
    && echo "eaba5d5103eae79dd8f22de91601f9487f43fef91625ecde6d083b88b4ae4962  /usr/bin/hev-socks5-tunnel" \
    | sha256sum -c - \
    && chmod 755 /usr/bin/hev-socks5-tunnel

# The panel writes agent.py and config.json into the folder after `docker run`; until then the
# container waits, and a restart picks up a new agent.
RUN mkdir -p /opt/amnezia/cascade && chmod 700 /opt/amnezia/cascade
RUN printf '%s\n' '#!/bin/sh' \
    'until [ -f /opt/amnezia/cascade/agent.py ]; do sleep 1; done' \
    'exec python3 -u /opt/amnezia/cascade/agent.py' > /opt/amnezia/start.sh \
    && chmod a+x /opt/amnezia/start.sh

ENTRYPOINT [ "dumb-init", "/opt/amnezia/start.sh" ]
