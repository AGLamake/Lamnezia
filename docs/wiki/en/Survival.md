# Server survival

How VPN servers are blocked from Russia now and what in the panel helps to stay connected longer.
No measure guarantees that a server is not blocked. Nobody publishes the rules of blocking, so much
of this page is assumption, and it is marked as such everywhere.

The marks:

- **[confirmed]** — a statement of the app's developer that agrees with independent reports, a fact
  from open code, or a press report about a document;
- **[observation]** — personal experience of an author or a commenter: no logs, usually one to four
  cases. It is not proof;
- **[opinion]** — an estimate, a hypothesis or a retelling without data.

Numbers in square brackets lead to the [sources](#sources), which are in Russian. The information was
collected in November 2026 and may be out of date.

## How servers are blocked

- **[confirmed]** The IP address of the server or its subnet is blocked, while the protocol keeps
  working. The Amnezia developer says neither the protocol nor the connection is blocked: servers are
  found and blocked ([3](#sources)); reports agree ([1](#sources), [2](#sources)).
- **[observation]** Neither ping nor SSH reaches a blocked address from Russia ([2](#sources)).
- **[observation]** The block is one-way: a blocked server abroad still opens Russian sites, but
  cannot be reached from Russia ([1](#sources), [2](#sources)). So sites opening from the server do
  not show that it is reachable from Russia.
- **[confirmed]** Large companies in Russia are told to detect VPNs of their users: compare the IP of
  the device with Russian addresses and the lists of Roskomnadzor, and check for a VPN with their own
  app on the device. This is the press retelling of a Ministry of Digital Development guide; its text
  is not public ([5](#sources)).
- **[opinion]** Russian apps pass the addresses of VPN servers to those who block. This is the main
  theory of VPN services, but there is no proof, as they say themselves ([2](#sources),
  [4](#sources)).
  - **[observation]** For: one commenter changed the IP every 3–7 days until they closed the way
    through the VPN to Russian addresses; after that the address held ([1](#sources)).
  - **[observation]** Against: the author of a test setup used Russian services through the VPN and
    noticed no dependence ([1](#sources)).
- **[opinion]** The decision is made on the sum of signs, and the traffic volume is one of the strong
  ones, says the Amnezia developer ([3](#sources)).
  - **[observation]** Against: a test server with 7.8 GB a day lived for 90 days, and another
    participant of the discussion sees no link with the volume ([1](#sources)).
- **[opinion]** A block is often temporary: the address comes back after days, weeks or months, and
  after repeated blocks it may not come back ([1](#sources), [2](#sources)). The terms differ.
- **[opinion]** Sometimes one address is blocked, sometimes a whole subnet of the hoster; it depends
  on the hoster and the wave ([1](#sources), [2](#sources), [4](#sources)).
- **[opinion]** A VLESS Reality connection over TCP "freezes" after about 16 KB. One author reports it
  without describing the method ([2](#sources)). The Amnezia developer says, on the contrary, that
  XRay suffered little in the June wave ([3](#sources)).

## Finding out that a server is blocked

Mark a server in Russia as a **Probe point from Russia** or install a
[relay](Server-groups.md#relay): every 5 minutes the panel checks the other servers and shows their
[Reachability from Russia](Servers-and-import.md#reachability-from-russia). Two points at different
providers are more reliable. Only ping and TCP are checked, not UDP; a data center does not see all
that a mobile subscriber sees. Turn on the `russia_blocked` notification
([events and routing](Notifications.md#events-and-routing)).

## A relay in Russia

A [relay](Server-groups.md#relay) is a server in Russia between the clients and the servers abroad
(a "Russian hop"). It is not the [Cascade](Cascade.md) section: that one steers the traffic after the
server the client has connected to.

- The clients know only the address of the relay. If a server abroad is blocked for it, the relay
  moves everyone to another member of the [group](Server-groups.md); the keys do not change.
- **[observation]** Several users write that a server abroad lives longer behind a Russian hop
  ([1](#sources), [2](#sources)). These compare 1–4 servers and are no proof.
- Limits: only AmneziaWG 3.1 groups, XRay cannot be protected this way. The relay is a single point of
  failure, and its address can be blocked too.

Which address the keys get is described in
[Keys of a group behind the relay](Server-groups.md#keys-of-a-group-behind-the-relay). Give the group
a **Domain**: then a change of the relay only needs a DNS change.

## Split routing

[Split routing](Server-groups.md#split-routing) on the relay: traffic to Russian networks leaves
straight from the Russian address of the relay, the rest goes abroad. The button **Switch to split
routing** is on the group page; nothing changes on the devices.

- Russian sites in the network list do not see the address of your server abroad.
- **[opinion]** If addresses do leak through Russian services, this lowers the risk. It is not proven.
- The network list is not exact: a Russian site on foreign hosting goes through the server abroad.
  Apps may also learn the external IP through foreign domains ([4](#sources), **[observation]**).

## Exit address and WARP

Both separate the address the clients connect to from the address the sites see.

**[Exit address of VPN clients](Servers-and-import.md#exit-address-of-vpn-clients)** is a block on the
server card: the client traffic of all protocols leaves from another IPv4 of the same server, the keys
do not change. The hoster must give a second address.

- **[observation]** One user had the exit address banned within a day while the entry address kept
  working ([1](#sources)).
- **[opinion]** Another thinks two addresses do not help: both get banned ([1](#sources)).
- While the [cascade](Cascade.md) agent is installed on the server, do not count on the exit address
  for AmneziaWG and WireGuard clients: their traffic leaves from the agent's own Docker network, which
  this rule does not cover. This follows from the settings of the panel and was not measured on a live
  server.

**[Cloudflare WARP](Cascade.md#cloudflare-warp)** is in the **Cascade** section of a server, the
button **Install WARP**. Sites see the address of Cloudflare. While WARP does not work, its traffic is
blocked. Only AmneziaWG and WireGuard clients. Some sites treat Cloudflare addresses worse, and the
registration uses an undocumented API that may stop working.

Instead of WARP the exit may be [another server or a proxy](Cascade.md#exits).

## Russian addresses

Without a relay, you can keep the address of the server out of sight of Russian services with
[Russian addresses](Cascade.md#russian-addresses) in the **Cascade** section: **drop** or **through a
cascade exit** (WARP, for example).

- **[observation]** The ground is single reports, not a test with a control group
  ([1](#sources)). There is no guarantee.
- With "drop" some Russian sites and apps stop opening — warn your users.
- Only AmneziaWG and WireGuard; the cascade does not serve XRay. A relay cannot do this, the setting
  is made on each server.

## Quarantine

[Quarantine of a blocked server](Server-groups.md#quarantine-of-a-blocked-server) is in **Edit** of a
group. A blocked member is taken out of the relay for a while, optionally with its protocols stopped;
after **Days of quarantine** (7 by default) the panel checks it again. It is off by default. It needs
a group behind a relay and at least one live member.

- **[opinion]** That "rest" helps to get the address back and that repeated blocks bring a permanent
  ban closer are hypotheses ([1](#sources), [2](#sources)). The 7 days follow from them; change the
  term by your own experience.

If the address does not come back, take a new one: change the **Host**
([new address of a server](Servers-and-import.md#new-address-of-a-server)) or
[restore the protocol on a new VPS](Backup.md#restoring-a-protocol-on-a-new-vps). When only some users
are blocked,
[other addresses of the server](Servers-and-import.md#other-addresses-of-a-server) help.

## SNI and XRay transport

- [SNI from the neighbours of the server](Protocols.md#reality-sni-from-the-neighbours): the XRay
  settings warn about a popular SNI or one shared by your servers, and **Scan the neighbours** looks
  for domains nearby. The hoster may take it for a port scan.
- **[opinion]** Which is better, a neighbour's domain or your own site on the same server
  (self-steal), is disputed. Both views are in the linked section.
- [XHTTP transport](Protocols.md#installing-xray-vless-reality) is one more option for networks where
  RAW does not pass, not a better RAW. **[confirmed]** The Amnezia app supports it ([6](#sources));
  its keys need version 5.0 or later. That it lives longer is not proven.

## Load on an address

**Settings → Server load** takes two thresholds: **Active keys per server** and **Traffic per server
in a day, GB**. Both are empty by default. Above a threshold the `address_busy` notification arrives
([events and routing](Notifications.md#events-and-routing)), and the rest is up to you: for example,
issue new keys on another server.

- **[opinion]** "Fewer users per address means less risk" is not proven: there are arguments for
  ([3](#sources)) and counterexamples ([1](#sources)).
- In a group behind a relay the clients go through one active member: adding members does not spread
  the load.

## A second protocol

Give users a pair of AmneziaWG and VLESS keys — the field
[Second protocol](Keys.md#a-second-protocol) or the setting **Issue a second protocol by default**.
If one protocol stops working, the other remains. **[confirmed]** Amnezia does so itself
([3](#sources)).

A second protocol on the same server does not help against a block of the whole IP: issue it on
another server, better at another hoster.

## Server hygiene

- Run the [masking check](Servers-and-import.md#masking-check) on the server card and fix what it
  finds: extra ports, IPv6, default AmneziaWG values, the same parameters on different servers, the
  panel on the address of a VPN server.
- Keep no Tor node or open proxies on the VPN address. **[observation]** One user was banned only
  after starting a Tor node on the same IP ([1](#sources)).
- See that no program on the clients goes past the tunnel. **[observation]** It happens to apps in
  some clients ([2](#sources)).
- Give the panel its own SSH key ([servers](Security.md#servers)) and keep the
  [cloud metadata service](Security.md#cloud-metadata-service) closed. This protects the server from
  a break-in, not from blocking.
- Protect the panel itself by the [checklist](Security.md#checklist).

## What to do first

1. A probe point in Russia and notifications — without them your users tell you about a block.
2. A pair of protocols on different servers.
3. The masking check and your own SNI.
4. With several servers and one in Russia — a group, a relay, split routing and quarantine.

## Sources

1. Habr, "How does DPI detect your VPN?", with comments, 19 November 2026:
   <https://habr.com/ru/articles/1109052/>
2. Habr, "A guide to building a VPN, autumn 2026", with comments, 7 November 2026:
   <https://habr.com/ru/articles/1103460/>
3. Meduza, interview with the Amnezia developer, 3 August 2026:
   <https://meduza.io/feature/2026/08/03/teoreticheski-oni-mogut-zablokirovat-lyuboy-servis-tselikom>
4. Meduza, a survey of VPN services about the wave of blocks, 19 August 2026:
   <https://meduza.io/feature/2026/08/19/novye-blokirovki-esli-i-otkatyat-to-ne-polnostyu-protsentov-na-pyatdesyat-a-polovinu-ostavyat-i-eto-stanet-novoy-normoy>
5. On the ministry guide, April 2026:
   [Meduza](https://meduza.io/news/2026/04/06/mintsifry-razoslalo-rossiyskim-kompaniyam-metodichku-po-poisku-vpn-na-ustroystvah-polzovateley-v-vedomstve-zayavili-chto-vyyavlenie-takih-servisov-v-ayfonah-problematichno),
   [SecurityLab](https://www.securitylab.ru/news/571207.php)
6. Source code of the Amnezia app: <https://github.com/amnezia-vpn/amnezia-client>
