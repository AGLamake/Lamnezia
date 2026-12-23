# Servers and import

A server is a VPS that the panel manages over SSH. Servers are visible to administrators only:
**Servers** in the side menu.

## Adding a server

**Servers → Add a server**, then fill in:

- **Name** and **location** (country or any label, e.g. «Germany, Hetzner») — to tell servers apart.
- **Host** — a domain name or an IP address, without `root@`, port or `ssh://`; **SSH port** — 22 by
  default.
- **SSH user** — `root`, or a user with sudo **without a password** (`NOPASSWD` in sudoers), as the
  Amnezia app requires.
- **Login with** — an SSH key (OpenSSH or PEM: Ed25519, ECDSA, RSA; plus the passphrase if the key has
  one) or a password. A key is recommended.
- **VPS paid until** — optional, a reminder about the hosting payment. The server card shows how
  many days are left, or how many days the payment is overdue.
- **Hosting or payment page** — optional, an `http://` or `https://` link to the hosting provider's
  site or its billing page. The server card shows it under the payment date (**Hosting and
  payment**) and opens it in a new tab; the payment reminder on the dashboard gives the same link.
  Only administrators see it.
- **Under maintenance** — users see the server as under maintenance on their
  [status page](Portal.md#servers); new keys are not issued on it in the portal, the bots and the
  panel, while existing keys keep working and can be reissued. The server list marks it with a
  *maintenance* badge.

The panel stores the password, key and passphrase encrypted with `LAMNEZIA_ENCRYPTION_KEY` and never
shows them again: when editing a server, leave these fields empty to keep the saved values.

### New address of a server

The `vpn://` link of every key carries the server address. When the **Host** of a server with
keys changes, the panel opens **Keys after the address change**: the keys issued by the panel get
the new address in their profile at once (nothing changes on the server), and the keys imported
from the server, which have no profile in the panel, are reissued if **Reissue the keys imported
from the server** is ticked. The owners get the **Keys must be imported again** notification. **Later** keeps the keys as they are; the change is written to the audit log
(`protocols.readdress`). The reissue is one `keys.reissue` operation per protocol of the server
([Protocols](Protocols.md)). Keys of a group's leading server behind a running relay stay on the
address of the group.

A new host or SSH port also makes the panel forget the SSH fingerprint saved for the old one; the
audit log keeps it (`servers.forget_host_key`, with the old host and port). The next check trusts
the key of the new address.

**IPsec.** The IPsec server certificate is issued for the server IP, and clients refuse a server
whose IP is not in it. If the server has IPsec, the page warns about it and offers **Reissue the
IPsec server certificate for the new address** (ticked by default). The server card shows the IP
the certificate is issued for, a warning when the server address is another IP, and a **Reissue**
button. The reissue (`protocols.ipsec_reissue`) is a background operation under the server lock:
the same CA signs a certificate for the server IP (resolved if the server is given by a name),
ikev2.conf names it, IPsec restarts and the old certificate is deleted. The CA and the client
certificates stay, so the keys issued by the panel only get the new IP in their profile; the
owners are notified and import the keys again. The keys imported from the server are reissued
only if that box is ticked. A failed operation can be run again: finished steps are not repeated.

### Other addresses of a server

If a provider blocks the server address for some users, their keys can get another IP or domain
of the same server. Server card → **Other addresses** → **Add**: the panel saves the address and
starts the `servers.check_address` check. The check connects to the address on the SSH port of
the server, reads the SSH key shown there (without logging in) and compares it with the
fingerprint saved for the server. A match means the address *leads to the server*; otherwise it
is marked *check failed* with the reason. So the SSH of the server must answer on that address
too, and the server must have a saved fingerprint: check the server first. **Check** runs the
check again; an address that stopped answering is no longer offered to keys.

Keys are offered only checked addresses; the address is chosen on the key page, see
[Keys](Keys.md#other-actions). Keys of a server group keep the address of the group. **Remove**
is written to the audit log (`servers.remove_address`, adding is `servers.add_address`); if some
keys were sent to the removed address, the panel opens **Keys after the address change** and they
move to the server's own address.

### Exit address of VPN clients

Other addresses above are where clients *connect*. The exit address is the opposite: clients
keep connecting to the main address, and their traffic goes out to the internet from another IPv4
address of the same server. It works for every protocol (AmneziaWG, WireGuard, OpenVPN, IPsec,
XRay). Keys, `vpn://` links and the Amnezia files do not change.

The server card has **Exit address of VPN clients** once the server has Amnezia containers:

- **Check** reads the addresses of the external interface of the server and the rule at work
  (`protocols.exit.check`);
- **Use as exit address** offers only the addresses the latest check found. Before writing
  anything, the operation checks that the address is still on the interface and that the server
  reaches the internet from it (`curl --interface <address>` to `1.1.1.1` and `8.8.8.8`). If either
  check fails, nothing is changed. nftables and curl are installed if missing; the server needs
  systemd. After the rule is applied, the panel reads it back. If the rule did not take, the
  previous exit address is put back, or the rule is removed if there was none;
- **Reset** removes the rule and its timer, and clients go out from the main address again.

The change and the reset are written to the audit log (`protocols.exit.set` with the address,
`protocols.exit.reset`) and take the server lock like any other change of the server.

On the server, the rule is a source NAT in a table of its own, `ip lamnezia_exit`. Its chain runs
before the Docker masquerade (priority 99) for the subnets of the `bridge` (docker0) and
`amnezia-dns-net` Docker networks, which are read on the server each time. The systemd timer
`lamnezia-exit.timer` checks the rule every minute and puts it back after a reboot, a Docker
restart or a firewall reload. The script and the units are in `/opt/lamnezia/exit/`. If the
address disappears from the interface, the script removes the rule so clients keep the internet
through the main address, and the card shows *rule not at work*.

> **Note.** The rule covers whole Docker bridges, so every other container in docker0 and
> `amnezia-dns-net` goes out from the exit address too, including the relay of a server group on
> this server.

## Server check

After the server is added, and after its address or credentials change, the panel checks it in the
background. The check changes nothing on the server:

1. **Connect** over SSH. On the first connection the panel remembers the server host key; if the key
   changes later, the connection is refused (the server was reinstalled or the connection is
   intercepted). The server card shows the saved fingerprint. If the VPS was reinstalled, press
   **Forget** next to it: the panel forgets the fingerprint, writes this to the audit log
   (`servers.forget_host_key`, with the old fingerprint) and checks the server again, trusting
   the key it shows now.
2. **Root access**: the user is root or has passwordless sudo.
3. **Operating system** and kernel.
4. **Docker** version.
5. **Free disk space** in `/var/lib/docker` (or `/` before Docker is installed).

If the connection or root access fails, the server gets the status «check failed», and its page shows
the reason and what to do, e.g. «The server rejected the login. Check the user name and the password or
key». Fix the server settings or the server itself and press **Check again**.

The other findings are only warnings, the server is still «ready»:

- the OS is not Debian or Ubuntu — the panel cannot install protocols there (importing an existing
  server still works);
- Docker is not installed — the panel installs it together with a protocol;
- less than 1 GB is free — a protocol may fail to install.

Every check is recorded in **Operations** with its steps and log.

## Masking check

Server card → **Masking check** → **Check** looks for what lets a censor tell the server is a
VPN. It is a background operation: it reads the addresses, listening ports and running
containers of the server and the `server.json` of XRay, compares them with what the panel
knows, and changes nothing on the server. The card keeps the latest report; each item is
**fine**, **to fix** with what was found and what to do, or **not checked** when it does not
apply (no AmneziaWG, no XRay, `ss` missing, the panel address does not resolve).

The panel also checks on its own every ready server that answers, once a day
(`LAMNEZIA_STEALTH_CHECK_INTERVAL` in [Configuration](Configuration.md), `0` turns it off).
A server whose latest check found something to fix is in **Needs attention** with the number
of items.

| Item | Warns when | What to do |
|---|---|---|
| IPv6 | the server has a global IPv6 address that neither its address nor its **Other addresses** use | turn IPv6 off (`sysctl net.ipv6.conf.all.disable_ipv6=1`) or add the address for the keys |
| Open ports | something listens on a public address on a port and transport (TCP or UDP) that no protocol, service, probe or relayed group of the panel uses (SSH, 80 and 443 are expected); docker-proxy on a local or Docker address is not counted | stop the service, close the port in the firewall, or list it in **Own ports** of the server settings (`8080/tcp, 9000/udp`; a bare port means both) |
| Site on port 443 | nothing listens on TCP 443 | put XRay on 443 (Reality answers as its masking site) or a web server with a plain site |
| Tor and public proxies | a SOCKS5, MTProxy or Telemt container runs, or Tor listens on a public port | move the proxy to another server or close it to strangers |
| Panel address | the address of `SITE_URL` is one of the server's | move the panel to another server or address |
| AmneziaWG defaults | Jmin, Jmax, S1–S4 or H1–H4 keep the values every new server gets | set your own in the protocol settings; clients import their keys again |
| AmneziaWG parameters of other servers | another server has the same obfuscation values (members of one [group](Server-groups.md) share them by design and are skipped) | give each server its own values |
| AmneziaWG header ranges | H1–H4 of AmneziaWG 2.0 are single numbers | set ranges that do not overlap |
| MUX in XRay | `server.json` has `mux` enabled or `xmux` | remove the block and restart the container |

New servers get the defaults of the Amnezia app, so the AmneziaWG items warn on them until the
values are changed.

## Import from a server set up in the Amnezia app

On the server page press **Import from the server**. The panel:

1. lists the running Amnezia containers (`docker ps`, as the Amnezia app does);
2. for **amnezia-awg2** (AmneziaWG 2.0) reads `awg0.conf`, `clientsTable` (both the current and the
   old format) and the preshared key, and saves the protocol with its port, subnet and parameters;
   **amnezia-awg** (AmneziaWG legacy) and **amnezia-wireguard** are read the same way from `wg0.conf`;
   for **amnezia-xray** (VLESS Reality over RAW or XHTTP) it reads `server.json`, `clientsTable` and the
   Reality public key; the client the app made for itself while installing becomes a key too,
   named «Installer's client»; the panel never revokes or disables it, since the app needs it;
   for **amnezia-openvpn** it reads `server.conf`, the certificates in force in `pki/index.txt`,
   `clientsTable` and the CA certificate; the server's own certificate and revoked ones are skipped;
   for **amnezia-ipsec** it reads `ikev2.conf`, the client certificates of the NSS
   database that are not in the revocation list, `clientsTable` and the CA certificate;
   for the proxies it reads the SOCKS5 account from `3proxy.cfg` and the secret of a
   Telegram proxy from `/data/secret` with its mode, domain and public host, as the app;
3. turns every client into a key **without an owner**, named as in the Amnezia app.

The import only reads: it does not change files on the server and does not even take the panel's
server lock, so the Amnezia app keeps seeing the same clients. Imported keys have no private part
(only the client device has it): they cannot be shown or sent again, only given to a user, disabled or
revoked — see [Keys](Keys.md). Imported XRay keys can be shown: the panel builds their profile
from `server.json`.

Other containers (XRay over mKCP and so on) are listed as «found, not
supported».
What can be done with an imported protocol: [Protocols](Protocols.md).

Importing again is safe: the protocol settings are refreshed and only clients the panel does not know
yet are added; keys already in the panel, with their names and owners, stay as they are. After the
import keys can be issued on the server, and its traffic is collected.

## Monitoring

Every `LAMNEZIA_MONITOR_INTERVAL` seconds (a minute by default) the `beat` service reads every server
with one SSH command: CPU load, memory, disk space of `/`, time since boot and the state of the Amnezia
containers (`docker ps -a`). The reading changes nothing on the server. Each server is read by a
background job of its own, so a server that does not answer does not delay the others.

[![Server page](../../images/server-en.png)](../../images/server-en.png)

- **online** — the server answered within the last two intervals. One missed reading is not an outage
  yet: a server is shown **offline** after two intervals without an answer, together with the reason
  (e.g. «The server did not answer in time») and when it last answered.
- **no data yet** — the server was added and has not been read yet.
- CPU load is measured between two readings, so the first reading after adding a server or after a
  reboot shows «—».
- An Amnezia container that is not running (stopped, exited, restarting) is listed in red. The
  server card shows the state of every protocol and service container from the latest reading
  next to its buttons; a stopped container has **Start** instead of **Restart** and **Stop**.
- **High load: CPU above the threshold since …** — a resource has stayed above its threshold in
  **Settings → Server load** for several readings in a row; the server is also in **Needs
  attention** until the load is back to normal ([Notifications](Notifications.md)).
- **Much load on the address: active keys 120, at or above the threshold since …** — the server has reached a threshold of **Settings → Server load** for active keys or traffic in a day (both off by default); the server is also in **Needs attention** ([Notifications](Notifications.md)).
- **No VPN interface, clients have no connection: amnezia-awg2** — the container runs, but its
  interface is gone, e.g. the kernel killed amneziawg-go when memory ran out. The reading checks
  `awg show` / `wg show` inside every running WireGuard-family container (AmneziaWG, legacy
  AmneziaWG, WireGuard). After 3 readings in a row without the interface the panel restarts the
  container with a background operation under the server lock, at most 3 times with a pause of
  5, 10 and 20 minutes; the card shows how many restarts it took. Before each restart the
  operation log keeps the last 30 lines of `docker logs` (when the container log is on) and the
  OOM killer lines of `dmesg` written since the interface was lost, since the restart wipes the reason. If the interface is still not
  back, the panel stops, says so on the card and keeps the container in **Needs attention**
  until the interface returns or the container is stopped. Nothing is restarted while an operation on the
  server, its protocols or services is running, and a container stopped by the administrator is
  not touched ([Notifications](Notifications.md)).

The servers are shown as cards on the **Overview** (moderators see the servers of their zone, without links to the
server pages), the status is also in the server list. Above the cards the overview shows the key
numbers (servers online, active keys, clients, online now), the traffic for 7 days and the
**Needs attention** list: servers that do not answer, servers and relays that answer while
their outage reported over a day ago is still open, servers whose masking check found something
to fix, server groups where no member answers the
relay at its last reading, relays whose state cannot be read and relays that keep other settings
after the panel wrote them again (with a link to the group or
server page, administrators only), VPS payments due within 7 days or overdue (administrators only),
operations failed in the last day, unread messages, applications and article
suggestions waiting, hidden materials with a broken link. The same counters are next to the menu
items. The crossed-out eye next to an item hides it until tomorrow (for this staff member, in their
session); **Show hidden until tomorrow** under the list brings everything back. Instead of the
servers online a moderator sees **My clients** and **Access ends in 7 days** — their clients whose
access is due for renewal soon. The server page shows the latest reading and the last
7 days: availability (the share of answered readings), average CPU, peak memory and least free disk per
day. Older readings are deleted automatically.

## Reachability probe

A browser cannot send arbitrary UDP, and AmneziaWG ignores packets from strangers, so a browser
cannot probe the AWG port itself. The **Reachability probe** section of the server page solves this:
**Install** puts a small STUN responder (the `lamnezia-probe` container) on a separate UDP port,
3478 by default. Users' browsers ask it over WebRTC and show a hint when the server does not answer
from their network (see [Portal](Portal.md)).

- Port: 1024–65535, not the SSH port and not an Amnezia container port. Open it in the firewall of
  the server and of the hosting provider **before** installing.
- After starting it the panel sends a STUN request to the server itself. Without an answer the
  container is removed and the operation fails with a hint to open the port: otherwise every user
  would see "unreachable".
- The container is unprivileged, read-only and has no logs (`--log-driver none`): the responder
  keeps no record of who asked.
- **Remove** takes down the container and the files in `/opt/lamnezia/probe`. Without the responder
  users' browsers do not probe the server.
- The server monitor watches the container. When a reading finds it stopped, the section warns
  about it and users' browsers stop probing the server until it runs again, so nobody sees a
  false "unreachable". The probe does not count as a stopped VPN container for users.

The probe tells whether UDP reaches the host, not the AWG port itself: if the provider blocks only
the AWG port or detects the protocol by DPI, it still shows "reachable". It also shows "unreachable" when only the probe port is closed
in a cloud firewall, or when the client's network blocks STUN; with WebRTC turned off in the
browser the result is "unknown".

## Reachability from Russia

A server abroad is often blocked from Russia while it works for everyone else, the panel included.
The panel tells it apart from an outage with **probe points**: servers in Russia that check the
others every 5 minutes over SSH. A point is every server marked **Probe point from Russia** in its
settings and every server with a relay of a server group installed. Two points at different
providers are more reliable than one.

- A point only connects out: it pings each server (3 packets) and connects to its SSH port and
  the TCP ports of its protocols and services. UDP is not checked: AmneziaWG does not answer
  strangers, and Russian data centres often drop UDP going abroad by themselves.
- A round counts only when the point reaches a control abroad (1.1.1.1 or 8.8.8.8 on port 443) in
  the same run, and a server is judged only while the panel's own monitor sees it online. A point
  that fails or a server that is down for everyone never makes a block.
- **Blocked from Russia**: no point heard anything from the server for 3 rounds in a row (15
  minutes). It is lifted after 3 good rounds. The block starts and ends at the first round of its
  run, and `russia_blocked` / `russia_unblocked` are sent (see [Notifications](Notifications.md)).
- **Port unreachable from Russia**: the server answers, but some TCP port answered no point for 3
  rounds. The card names the ports; no notification is sent.
- **Unknown**: there is no probe point. A point itself is not checked.

The **Reachability from Russia** section of the server card shows the state and since when, the
last round with the points that counted, the latest blocks with their start and end, and how many
times the server was blocked. The browser checks of the portal (above) are not used: by design
their results never reach the panel.

## Reboot of a server

The **Reboot** section of the server page reboots the whole machine after a confirmation: every VPN
on it goes down. A background operation remembers the running containers, reboots the server, waits
until it answers over SSH again (up to 10 minutes) and checks that the same containers run (up to 3
more minutes). The action is recorded in the audit log; the rights are those of the relay
installation (the Servers section, the whole zone).

The machine the panel itself runs on gets a hint instead of the button: the panel could not follow
its own reboot. Reboot it over SSH or in the control panel of the hosting provider.

## Cascade

The **Cascade** section of the server page installs an agent that takes the traffic of the
AmneziaWG and WireGuard clients of the server and sends it on by the rules of the panel: through
an exit, straight out or nowhere. The panel has no screens for rules yet; without rules the clients
go straight out as before. XRay clients are not served.

A rule is for all clients of the server, for chosen keys or for the clients with a plan. The agent
knows a key by its address in the tunnel, and the panel sends it the new addresses by itself when
the keys or the plan of a user change. A key that is reissued or moved to AmneziaWG 3.1 stays in
its rules. A rule with no clients left applies to nobody. A new key, or one with another address or
plan, gets into its rule in a few seconds; until then its traffic follows the other rules and
without them goes straight out. A plan that has a rule cannot be deleted.

**Requirements**: Linux 5.10 or newer, systemd and `/dev/net/tun`. The panel checks them before it
changes anything and installs nftables if the server has none. The rights are those of the relay
installation.

- **Install** builds the agent in the container `lamnezia-cascade`. The clients lose the connection
  for a few seconds while their container is attached. Keys do not change.
- **Leak guard.** A systemd unit on the server closes the way out of the Docker networks to
  containers without the cascade, so that clients never go out with the address of the server while
  the agent is down. Other containers in the same Docker networks cannot open new connections to
  the outside meanwhile. If there are such containers, the installation stops and lists them;
  **Install anyway** confirms them.
- **Update** writes the settings again. The panel does that by itself after a change of the
  protocols, exits or rules and after its own update.
- **Remove** detaches the clients first, then removes the agent, its files and the guard. If the
  agent does not work, the VPN containers are restarted instead. A server with the cascade is not
  deleted from the panel until the cascade is removed.

If the server does not answer, **Remove** only forgets the cascade in the panel: the agent and the
guard stay on the server. Once it answers, install the cascade again and remove it.

The panel reads the state of the agent every minute and compares its files with those it wrote.
When they differ, it writes them again at once. Trouble is shown in the section and in **Needs
attention** and comes as [notifications](Notifications.md#events-and-routing).

### Exits

Once the cascade is installed, its section has the list **Exits**, shared by all servers of the
panel. There are three ways to add an exit.

- **A server of the panel.** Choose AmneziaWG or WireGuard on another server and press **Make it an
  exit**. The panel adds a service peer to that server; the Amnezia app shows it among the clients
  as `Lamnezia cascade`. It is not in the key list of the panel, and its traffic does not count as
  that of the clients. When one more server with the cascade uses the exit, the panel adds a
  separate peer for it. If the address, port or subnet of the exit server changes, the agents get
  the new settings by themselves.
- **Someone else's server.** Paste a client config or a `vpn://` link into **Import an exit**, or
  choose a `.conf` file. The panel checks the keys, the addresses and the AmneziaWG parameters but
  does not connect to the server. IPv4 is needed. Such a key must work nowhere else, neither on a
  device nor in the rules of two servers at once, or the connections knock each other out.
- **A SOCKS5 proxy.** Give its address and port in **Add a SOCKS5 proxy**, and the login and password
  if the proxy asks for them. The panel keeps them encrypted and never shows them again; on the
  cascade server they are in files that only root reads. SOCKS5 itself encrypts nothing: the login,
  the password and the addresses of the sites are visible on the way to the proxy.

UDP goes through a proxy only if the proxy supports it. The agent checks this itself, apart from
whether the proxy works. A proxy without UDP still serves the other traffic, and with UDP the agent
does what the rule says for a failed exit: blocks it, sends it directly or through the next exit. The
cascade section shows it as "works, but does not carry UDP".

If the cascade was installed before SOCKS5 proxies appeared, press **Reinstall**: they need the new
image. While it is built the server downloads the hev-socks5-tunnel program from github.com.

Servers in [groups](Server-groups.md) cannot be made exits, and an exit cannot join a group. A
protocol that is an exit is not removed until the exit is.

**Put the peer again** brings the service peer back with its address if it was deleted on the
server. **Remove the exit** takes all its service peers off and deletes the exit from the panel; an
exit that a rule uses is not removed. If the exit server does not answer, there is the button
**Remove from the panel only**: the peers stay on that server, delete them later in the Amnezia app.

Do not send two servers with the cascade through each other: the traffic would go in circles.

## Server groups

Groups of AmneziaWG 3.1 servers that share one key, and the relay in front of them, have
their own page: [Server groups and relay](Server-groups.md).

## Server access

The panel connects to servers over SSH as `root` or as a user with passwordless sudo
(`NOPASSWD` in sudoers), like the Amnezia app does. On the first connection the panel remembers the
server host key. If the key changes later, the connection is refused: after reinstalling a server,
delete its record in the Django admin site `/admin/` → **Ssh → Known hosts**.

While the panel changes a server, it holds the lock `/opt/amnezia/.lamnezia.lock`, so two panel
operations never edit one server at the same time. The Amnezia app does not know this lock:
do not edit the same server in the app and in the panel at the same moment.

## Operations

Everything the panel does on servers runs in the background (the `worker` service) and is written
to the operation journal: **Operations** in the admin interface. The page of an operation shows
its steps and their log while it runs. If an operation fails, it shows the failed step, what went
wrong, what to do, and a **Retry** button that runs it again with the same parameters. The name of
the object under the operation title links to its page: the key for a key operation, the server for
the rest (a protocol or a service leads to its server).

The journal can be searched by the object name and filtered by status; the search and the page
stay in the URL, so a filtered list can be shared. While an operation on the page runs, the table
refreshes itself every few seconds.

**Servers** has a search by name, address or location and a status filter. The rows of the list and
the server cards on the dashboard have two quick buttons: **Check again** and **Edit**.

**Ctrl+K** (⌘K on a Mac), or the search button in the menu, opens quick search: type a part of a
server, user or key name and press Enter to open the first result, or walk the results with the
arrows. A moderator finds only their users and keys, and no servers.

Under every list (operations, audit journal, users, keys, notifications, payments) you can choose
how many rows a page shows: 25, 50 or 100. The choice is kept in the session and applies to every
list.

The theme button in the menu opens **Appearance**: light, dark or as the system, and **Page width** —
normal or wide. Every admin page has the same width; the choice is kept in the browser.

If the worker stops in the middle of an operation, the `beat` service marks it as interrupted after
`LAMNEZIA_OPERATION_TIMEOUT` seconds, and it can be retried.
