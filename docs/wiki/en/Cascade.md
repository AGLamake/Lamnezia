# Cascade

The **Cascade** section of the server page installs an agent that takes the traffic of the
AmneziaWG and WireGuard clients of the server and sends it on by the rules of the panel: through
an exit, straight out or nowhere. Without rules the clients go straight out as before. XRay clients
are not served.

To start: install the agent, add an [exit](#exits), then add a [rule](#rules).

## The agent on a server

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

## Exits

Once the cascade is installed, its section has the list **Exits**, shared by all servers of the
panel. There are four ways to add an exit.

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
- **Cloudflare WARP.** The server goes out through the network of Cloudflare, and the sites see its
  address. How to install it is [below](#cloudflare-warp).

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

### Cloudflare WARP

Choose a mode in **Cloudflare WARP** and press **Install WARP**. The panel registers the server in
WARP and adds the exit "WARP" with the name of the server; no account is needed. By installing WARP
you accept the [terms of Cloudflare](https://www.cloudflare.com/application/terms/). Each server has
its own registration, and only that server can use the exit. Nothing is installed on the server but
`curl`, if it is missing.

| Mode | What the panel does |
| --- | --- |
| **only add the exit, no rules** | You make the rules yourself. |
| **all traffic** | Puts a rule for all clients and all traffic through WARP first. The rules below it have no effect. |
| **traffic no other rule takes** | Puts the same rule last. If another rule already takes all the remaining traffic, the panel asks you to delete or narrow it. |
| **spare exit of the rules** | Adds WARP as the last exit to the rules that go through other exits. Rules that share their clients or have five exits are not changed. |

You can change the mode later: choose another one and press **Apply**. The mode "spare exit" keeps
the rule made by "all traffic" or "traffic no other rule takes" but moves it to the end; delete it if
you do not need it.

**While WARP does not work, its traffic is blocked** and does not go out with the address of the
server, neither after a failure nor before the first check. With the spare exit the order is: the
exits of the rule → WARP → block. That includes the rules that went straight out on a failure before.
You can choose otherwise in the rule itself.

- **Register again** changes the registration and keeps the rules. Press it if WARP stopped working
  while other exits work.
- **Remove the exit** takes WARP out of the panel and deletes the registration at Cloudflare. Take it
  out of the rules first. If the server or Cloudflare does not answer, the registration stays at
  Cloudflare; that does no harm to the server.

The registration uses an undocumented API, that of the WARP app, so Cloudflare may change it.

**If the server cannot register**, make a WARP config for WireGuard elsewhere, for example with
[wgcf](https://github.com/ViRb3/wgcf), and paste it into **Import an exit**.

**If the provider blocks WireGuard to Cloudflare**, the exit is shown as not working. Then run a WARP
client for the MASQUE protocol with a SOCKS5 proxy yourself, for example
[usque](https://github.com/Diniboy1123/usque), and add it as a [SOCKS5 proxy](#exits). The panel does
not install it.

WARP is only for the AmneziaWG and WireGuard clients. The traffic of XRay clients does not go through
it.

### State of the exits

The agent checks the exits of its rules every 10 seconds. The panel reads the result every minute.
**Servers → Exits** shows each exit, its state on every server that uses it and its rules. **Check
now** reads the state from those servers at once. An exit no rule uses is not checked.

When an exit fails, the panel shows it in **Needs attention** and sends `cascade_exit_down`, then
`cascade_exit_up` once it works again ([notifications](Notifications.md#events-and-routing)).

### Traffic and speed limits

**Servers → Exits** shows the traffic of each exit this month and its load on every server.
**Limits** next to an exit sets:

- **Traffic per month**, in GB: both ways and through all servers together. The month starts on the
  day you choose, from 1 to 28. When the traffic is used up, the panel sends `cascade_exit_limit`
  and either switches the exit off or leaves it working, as you choose. The rules treat an exit that
  is switched off as a failed one. It comes back with the new month or a higher limit.
- **Speed limit**, in Mbit/s: for each way separately and on each server separately. Two servers
  that use one exit can take twice as much.

The panel reads the counters every minute, so an exit may pass a little more than its limit. Traffic
since the last reading is not counted when the agent restarts.

The panel also keeps the traffic by the hour, both ways: of each exit and of each key on an exit,
for 62 days. These are volumes only: neither the agent nor the panel records which addresses the
clients visit.

The incoming speed is limited through the `ifb` module of the kernel. Without it the agent drops the
extra packets instead, and the real speed may be well below the limit; the page of the exits says so.

## Russian addresses

Russian sites and services see the address of the server a visitor came from, and it may reach those
who block it. This measure rests on **observations, not on proof**: some users report that the blocks
of a server stopped once it no longer reached Russian resources, but there is no test with logs and a
control group. It does not guarantee against a block.

Once the cascade agent is installed, its section has the choice **Russian addresses**:

| Mode | What happens to the traffic to Russian addresses |
| --- | --- |
| **as usual** | No rule of its own: the other rules decide, and without them the traffic goes straight out. |
| **drop** | It is blocked. |
| **through an exit of the cascade** | It goes through the chosen exit, such as [Cloudflare WARP](#cloudflare-warp). While the exit does not work, it is blocked. |

**With “drop” some Russian sites and services stop opening** for the clients of this server (banks,
government services and others). Tell your users. If they need those sites, send them through an exit,
or set up split tunneling in the client so that they go past the VPN.

The panel does this with a rule for all clients and the Russian networks, and puts it first. It is in
the list of rules. If another rule is moved above it, the panel says so, as that rule takes these
addresses first; **Apply** moves the rule back to the top. “As usual” deletes it. A rule that has
other networks besides this list is yours, and the panel does not change it.

The list is the delegations of the RIPE NCC to Russia, the one split routing of a relay takes by
default. It is shared: the panel downloads it once a day, and both get the update. A Russian site on a
foreign host or CDN is not in it. Until the list is downloaded, the choice does not reach the server.

Limits:

- AmneziaWG and WireGuard clients only. **The cascade does not serve XRay**, whose traffic goes as
  before.
- **A relay cannot do this**, as it only forwards packets (DNAT). Set the mode on each server behind
  the relay. In a group in split mode the Russian addresses leave straight from the relay and never
  reach the member.
- Services on the same server, such as AmneziaDNS, reach the network by themselves, past the rules.

## Rules

**Add a rule** is in the **Cascade** section of the server page. The rules work from top to bottom:
the first one that matches both the client and the address decides, and traffic no rule matches goes
straight out. A new rule goes to the end; **Move up** and **Move down** change the order. A rule for
all clients and all traffic leaves nothing for the rules below it, so keep it last.

- **Whose traffic**: all clients of the server, chosen keys, or the clients with a plan.
- **Where to**: all traffic, or chosen networks and domains. Those are countries (`RU, KZ`),
  autonomous systems (`AS13335`), own networks, lists the panel already has, the address of one more
  list and [domains](#rules-by-domain). The rule matches an address found in any of them.
- **What to do**: send through exits, straight out, or block.
- **While the exit does not work**: block, go straight out, or take the next exit. With "straight
  out" the sites see the address of this server. The next exit needs two to five exits; they are
  tried in order, and when none works the traffic is blocked.
- **Share the clients among the exits**: spreads the clients over two to five exits instead of trying
  them in order. See [below](#sharing-the-clients).

The panel sends a changed rule to the server by itself. Open connections keep their way; new ones
follow the changed rules. The panel downloads the lists itself. Until a new list is downloaded, no
change of the rules reaches that server; the section says which list it waits for.

A server of the panel can be an exit of the rule only after it has the service peer for this
server. If the form says it has none, press **Add the peer** next to the exit.

The agent
knows a key by its address in the tunnel, and the panel sends it the new addresses by itself when
the keys or the plan of a user change. A key that is reissued or moved to AmneziaWG 3.1 stays in
its rules. A rule with no clients left applies to nobody. A new key, or one with another address or
plan, gets into its rule in a few seconds; until then its traffic follows the other rules and
without them goes straight out. A plan that has a rule cannot be deleted.

### Rules by domain

The **Domains** field takes one name per line (`example.com`, internationalized names too), up to
500 per rule. Subdomains are included. The agent does not read SNI and does not look into the
traffic: it learns the addresses of the domains from DNS.

- The agent takes over the DNS queries of the clients who have a domain rule and answers them with
  its own `dnsmasq`. The addresses of the domains of the rules go into nftables sets, and the rule
  applies to them. An address stays in its set for a day after the last answer with it.
- The agent also looks the domains of the rules up every 10 minutes, so a rule works before the
  first query of a client.
- The queries about the domains of a rule go the way of its traffic: through the exit. The other
  queries of a client go as all its traffic does by the rules for all traffic, and without such a
  rule straight out from the server. `1.1.1.1` and `1.0.0.1` are asked, without encryption.
- **There is no query log**: `dnsmasq` writes and caches nothing, and the names the clients ask for
  are kept nowhere. The agent keeps only the addresses from the sets, without names, in a file that
  only root can read, so that a restart does not lose them.

**Where a domain rule does not work, or only in part**:

- A client with its **own DNS over HTTPS or TLS** (DoH, DoT, "Private DNS" on Android, secure DNS in
  a browser) or with the **AmneziaDNS** service asks past the agent. Only the addresses the agent
  found itself apply to it: those of the exact domains of the rule, not of subdomains, and possibly
  others than the client gets when the site hands out addresses by the place of the query. Only
  plain DNS in the tunnel gives a reliable result.
- **A split group**: the clients ask the resolver of the relay, so only the lookups of the agents
  fill the sets on the members. The limits are the same as above.
- One address of a CDN serves many sites: other sites on the same address go through the exit too.
- **An exit without UDP** (some SOCKS proxies): DNS queries go straight out from the server, the
  traffic goes through the exit. A site may give an address chosen for the country of the server.
- When all exits of a rule fail and it blocks, the queries about its domains do not get through
  either.
- After a restart the agent puts back the addresses it knew, those of subdomains too, before it lets
  the clients through. After an install or a reinstall the sets are empty: the traffic of the domains
  follows the other rules for a few seconds, that of a subdomain until a client asks for its name.
  New addresses are not learned while the resolver is not running: the **Cascade** section then says
  why.

An agent in an older image needs a **reinstall**: that image has no `dnsmasq` with nftables support.

### Sharing the clients

A new client goes to the exit with the least load and stays there. The load is the speed over the
last minutes, measured against the speed limit of the exit when it has one. A client moves to
another exit only when:

- its exit fails or is switched off by the limit: its new connections go to the others at once;
- the loads stay far apart: no more than one client moves in 3 minutes, and its open connections stay
  where they are.

An exit that works again takes new clients, the others do not jump back to it. When none of the exits
works, the rule does what it says for a failed exit: blocks or sends straight out. An agent sees only
its own traffic, not the load other servers put on the same exit.

## Groups and a relay

In a [server group](Server-groups.md) the cascade is installed on every member and the rules belong
to each server. After the relay moves the clients to another member, that member's rules work. Keep
them the same:

- **Copy the rules to the group**, under the list of rules, replaces the rules of the other members
  with those of this server. It is a single copy: after another change press it again. The section
  says when the rules of the members differ.
- A member keeps its own rules, and the panel says why, when it has no cascade, is in a split group
  while a rule is for keys or a plan, or cannot take an exit of a rule. WARP is each server's own:
  a rule through WARP takes the WARP of the member, which has to be set up there first.
- A rule for keys or a plan on a member takes the keys of the group, though they were issued on the
  leading server.
- In **split** mode a member sees all clients as one, the relay. A rule there works only for all
  clients: the panel does not add rules for keys or plans, and does not split a group that has
  them. The relay checks a split member by a ping to `1.1.1.1`, which goes straight out past the
  rules, so a block rule does not take the member out of the group. The same applies to the pings
  of the clients to that address.

**A relay on a server with the cascade** (of another group) needs no settings: it works in a
network of its own and the cascade does not take its traffic, so nothing is counted twice. The
installation of the cascade lists the relay container among those it would affect, confirm it with
**Install anyway**. While the agent is down, the leak guard also stops the relay from forwarding,
and after the relay is reinstalled or updated the agent lets it through in a few seconds.

## Where the rules are seen

- The page of a key has the row **Exit**: the rules that decide for this key, in order, and
  the exit it uses now when the rule shares the clients.
- The page of a plan lists the rules for its clients, with links.
- The [audit log](Audit.md) keeps who added, changed, moved or deleted a rule and
  who changed the limits of an exit.
