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

The incoming speed is limited through the `ifb` module of the kernel. Without it the agent drops the
extra packets instead, and the real speed may be well below the limit; the page of the exits says so.

## Rules

**Add a rule** is in the **Cascade** section of the server page. The rules work from top to bottom:
the first one that matches both the client and the address decides, and traffic no rule matches goes
straight out. A new rule goes to the end; **Move up** and **Move down** change the order. A rule for
all clients and all traffic leaves nothing for the rules below it, so keep it last.

- **Whose traffic**: all clients of the server, chosen keys, or the clients with a plan.
- **Where to**: all traffic, or chosen networks. Those are countries (`RU, KZ`), autonomous systems
  (`AS13335`), own networks, lists the panel already has and the address of one more list. The rule
  matches an address found in any of them.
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

## Where the rules are seen

- The page of a key has the row **Exit**: the rules that decide for this key, in order, and
  the exit it uses now when the rule shares the clients.
- The page of a plan lists the rules for its clients, with links.
- The [audit log](Audit.md) keeps who added, changed, moved or deleted a rule and
  who changed the limits of an exit.
