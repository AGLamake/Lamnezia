# Changelog

All notable changes to this project are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Added

- **Cascade rules by domain**: a rule takes domains, with their subdomains, besides networks. The
  agent answers the DNS of the clients of such rules and keeps no query log, looks the domains up
  through the exit of the rule, and reads no SNI. Clients with their own DoH or DoT, AmneziaDNS and
  split groups are matched only by the addresses the server finds itself. Agents need a reinstall.

- **Cascade in server groups**: **Copy the rules to the group** gives the other members the rules of
  a server, and the section says when they differ. Rules for keys and plans on a member take the
  keys of the group. A split group takes no such rules, and the ping the relay checks a split member
  with goes past the rules.

- **Server survival**: a wiki page in English and Russian on how servers are blocked from Russia and
  what in the panel helps against it, with every claim marked as confirmed, observation or opinion
  and linked to its source. The relay and XRay guides link to it.

- **Russian addresses of a server**: the **Cascade** section chooses what happens to the traffic of
  the AmneziaWG and WireGuard clients to Russia: as usual, dropped, or through an exit such as WARP,
  and blocked while that exit fails. The list of networks is the one split routing takes and is
  updated with it. With “drop” some Russian sites stop opening. The ground for the measure is
  observations of users, not proof. XRay clients are not covered, and a relay cannot do it.

- **Cascade agent on a server**: the **Cascade** section of the server page installs, updates and
  removes an agent which takes the traffic of the AmneziaWG and WireGuard clients and sends it on by
  the rules of the panel. A guard on the server keeps the clients from going out with its address
  while the agent is down. The panel shows the state of the agent, writes its files again when they
  differ and notifies with `cascade_down`, `cascade_up`, `cascade_settings_differ` and
  `cascade_settings_match`. Without rules the clients go straight out.

- **Cloudflare WARP as a cascade exit**: one button registers the server in WARP and sends through it
  all traffic, the traffic no other rule takes, or the traffic of the rules whose exits fail. While
  WARP does not work, its traffic is blocked instead of going straight out. XRay clients are not
  covered.

- **Sharing and limits of the cascade exits**: a rule can share its clients among several exits: a new
  client goes to the least loaded one and stays there. An exit can have a limit of traffic per month,
  which switches it off or only notifies with `cascade_exit_limit`, and a speed limit.
  **Servers → Exits** shows the traffic of the month and the load.

- **Traffic of the cascade by the hour**: the panel keeps the traffic of each exit and of each key on
  an exit by the hour for 62 days, both ways. Only the volumes are kept, not what the clients visit.
  A restart of the agent does not break the count.

- **Cascade rules in the panel**: the **Cascade** section of the server page adds, changes, orders and
  deletes the rules: whose traffic, to which networks, through which exits and what to do while they
  fail. **Servers → Exits** shows the state of every exit on each server. The page of a key names
  its exit, the page of a plan lists its rules. `cascade_exit_down` and `cascade_exit_up` tell of an
  exit that fails and works again.

- **Cascade rules for keys and plans**: a rule is for all clients of the server, for chosen keys or
  for the clients with a plan. The agent gets the addresses again when a key, its address or the
  plan of a user changes, and a reissued or moved key stays in its rules. A plan with a rule cannot
  be deleted.

- **Cascade exits**: the **Cascade** section makes AmneziaWG or WireGuard on another server of the
  panel an exit with one button, with a service peer for each server that uses it, or imports a
  client config, a `.conf` file or a `vpn://` link of someone else's server. Removing the exit takes
  its service peers off. A protocol that is an exit is neither removed nor joined to a group.

- **SOCKS5 proxies as cascade exits**, with or without a login, which is kept encrypted. The agent
  checks whether the proxy carries UDP; if it does not, UDP follows what the rule says for a failed
  exit. Installed agents need a reinstall for the new image.

- **Network lists** shared by the split routing of the relays and the cascade rules: countries,
  autonomous systems, addresses of lists and own networks. The sources of the groups move to them
  with the networks already downloaded; groups with the same source now share one list. The panel
  refreshes the lists in use once a day and notifies with `cascade_list_stale` when a list of the
  cascade rules does not update.

- **XHTTP transport for XRay**: chosen when installing and on the settings page, with the defaults of
  the Amnezia app; servers which already use it are imported instead of being refused. Keys,
  `vless://` links and the Clash/Mihomo profile carry its settings; sing-box has no XHTTP, so its
  profile leaves these keys out. An XHTTP key needs Amnezia 5.0 or newer, and the panel, the user
  portal and the bots say so when they show it.

- **Restart and reboot buttons**: **Restart the relay** on the server card waits for the agent and
  its client interfaces to come back; **Reboot the server** waits for SSH and the containers which
  ran. Both run in the background after a confirmation and are recorded in the audit log. The
  machine of the panel gets a hint instead of the reboot button.

- **Client interface of the relay in the panel**: the relay card and the group page show whether a
  group in split routing takes clients. A lost interface turns the status red, goes to **Needs
  attention** and notifies with `relay_clients_refused`, and `relay_clients_accepted` when it is
  back; a restoration between two readings is told once. With an older relay agent the state is
  unknown.

- **Quarantine of a blocked server** in the group settings, off by default: when a member is
  blocked from Russia and another member is live, the relay moves the clients to it and skips the
  blocked server for 7 days (or as set); the mode with a stop also stops its protocols, but the
  leading one of a group. Then the server comes back if Russia reaches it, or the quarantine goes
  on. After 3 blocks and prolongations the panel advises to change the IP address or take the
  server out. Notifications `server_quarantined`, `quarantine_prolonged`, `quarantine_ended`,
  `quarantine_repeated`; lag reason `quarantine`. The terms are guesses.

- **Reachability from Russia**: servers in Russia marked as probe points, and relays of server
  groups, check the other servers every 5 minutes over SSH: ping and TCP to SSH and the protocol
  ports. A server is **blocked from Russia** after 3 failed rounds in a row and unblocked after 3
  good ones; a round counts only when the point reaches a control abroad and the panel sees the
  server online. **Port unreachable from Russia** and **unknown** are shown apart. The server card
  keeps the history of blocks and their count; `russia_blocked` and `russia_unblocked` notify.

- **Exit address of VPN clients**: on the server card, clients of every protocol can go out to the
  internet from another IPv4 address of the server and keep connecting to the main one. The address
  is checked before the change, the rule survives reboots through a systemd timer, and a change
  that does not take is rolled back. Every other container in docker0 and `amnezia-dns-net`, a
  relay among them, goes out from that address too.

- **Relay notifications for the staff**: `relay_resolver_failed` when the resolver of a relay has
  not worked for 10 minutes, `relay_resolver_works` when it is back; `copy_lacks_peers` when the
  leader of a split group has peers outside the panel that the clone lacks.
- **Add all to the panel** on the differences page makes the peers the clone lacks keys without an
  owner at once.
- The relay card and the group page say what an agent of an older release does not do (every DNS
  query, the bytes going straight out) and name a relay of an older image; the relay card shows the
  list mode of each split group.

- **Second protocol**: the key issue form adds a VLESS key to an AWG one or the other way round,
  on the same server or another, in one action; **Issue a second protocol by default** in the
  settings picks it beforehand. The subscription link gives the AWG keys too, as `vpn://` links.

- **Speed test in the portal**: the user stops their own test with **Stop**, and sends the
  outcomes of their latest test to the support as a request with one button, only if they choose.
- `LAMNEZIA_SPEED_TEST_RETENTION_DAYS` sets how long the outcomes of speed tests are kept (90 days
  by default, as before).

- **Check the machine** on the panel move form runs the checks of the first step alone as an
  operation: the panel keeps working and nothing on the machine changes. The disk check counts
  twice the database and files of the panel on top of 3 GB and names the figure.
- **Restore in the audit log**: a panel restore names the archive and where it came from (the
  page, the rollback of an update or the command); the restored journal records the restore too.
- **Panel settings differ after a restore** (`panel_settings_differ`): the administrators learn
  which settings of the archive differ from the `.env` of the panel.
- The **Panel archive** page names the upload limit of the reverse proxy
  (`LAMNEZIA_PANEL_ARCHIVE_UPLOAD_MB`) and the command for a larger archive.

- **Masking check on a schedule**: the panel checks every ready server that answers once a day
  (`LAMNEZIA_STEALTH_CHECK_INTERVAL`, `0` turns it off), and **Needs attention** names a server
  whose latest check found something to fix, with how many items. The server settings get **Own
  ports**: ports of your own services that the check does not count as extra.
- **Widely used SNI**: **Settings** take more domains to treat as widely used SNI, besides the
  built-in list. The server card warns when XRay has such an SNI, and the install wizard warns
  while the masking site is one of them.
- **Server card**: traffic in 24 hours and active keys are always shown, not only with the
  thresholds of the load on the address; the metadata block says for which Docker bridges IPv6
  is closed and whether the rules are in iptables or nftables; the speed limit card warns when
  the latest reading found the applied limits gone from the container.
- **Needs attention**: a server or a relay that answers, while its outage reported over a day
  ago is still open.

- **Staff and API tokens**: **Change the password at the next sign-in** when adding a staff member
  (on by default). The permission builder of API tokens starts with one row and **Add a row** adds
  more. **Events in the log** next to a token opens the audit log filtered by its prefix. API calls
  are a row of **Statistics → Storage**.
- **Masking check**: a background check from the server card reports what gives the server
  away — unused IPv6, extra open ports, nothing on 443, Tor or a public proxy on the same IP, the
  panel on the server address, AmneziaWG parameters at their defaults or shared with another
  server, fixed H1–H4 where a range is possible, MUX in XRay — with what to do for each item.
- **Load on the address**: thresholds of active keys and of GB per day per server in
  **Settings → Server load**, empty (off) by default. A server at a threshold is in **Needs
  attention**, its card says so, and `address_busy` / `address_calm` notify the staff.
- **Reality SNI from the neighbours of the server**: the XRay settings page scans the /24 of the
  server for neighbours that answer TLS 1.3 with h2 and offers their domains; **Apply the domain**
  makes one the masking site and the SNI. The scan runs on the server with a rate limit and warns
  that the hoster may take it for a port scan. The page warns of a widely used SNI, the default
  `www.googletagmanager.com` among them, and of an SNI another server of the panel uses.
- **Peers missing from the clone of a split group**: on **Keys → Differences with servers** the
  peers of the leading server that the panel does not hold as active keys (added outside the
  panel, or off in the panel) are marked "not in the clone" when the server leads a split group:
  the relay clone takes its peers from the panel, so their clients do not work through the relay.
- **Split traffic through the channel and straight out**: the relay card and the group page of a
  split group show how much traffic of the clients goes abroad through the channel and how much
  straight from Russia, with a chart by hour for the day and by six hours for the week. Needs
  **Update** of the relay agent, which now counts the traffic that leaves the relay past the
  uplink.
- **A split group can answer all DNS of its clients**: the **Answer all DNS** button on the group
  page sends every query of the clients to port 53 (UDP and TCP) to the relay's resolver, not only
  those to the keys' DNS addresses, so a DNS server set on a device answers from the relay too.
  DNS-over-HTTPS and DNS-over-TLS stay as they are. Off by default; needs **Update** of the relay
  agent.
- **The relay looks up the own domains through its own resolver**: the agent asks the resolver
  that answers the split groups' clients, not the DNS of Docker, so the addresses match what the
  clients get. When the resolver fails the lookups, the relay card and the group page show *own
  domains not resolved* with the reason; the domains keep their last addresses and the lookup is
  tried again in a minute. Needs **Update** of the relay agent.
- **State of the relay's DNS resolver**: the relay card and the page of a split group show whether
  the resolver of the split groups' clients works, failed (with the reason), is missing from the
  image or is off. Only the state is reported, never the queries. A relay agent of an older release
  shows the state as unknown until **Update**.
- **The relay card says when the relay needs a reinstall**: split routing needs the new relay
  image, and **Update** brings only the agent. The panel now remembers the image a relay was
  installed with; a relay of an older image shows **needs reinstall** with a **Reinstall** button,
  and a switch to split routing on it, or on a relay whose agent is older than the panel, is refused
  with the reason and a link to the relay card. On upgrade every installed relay shows **needs
  reinstall** once, since the panel does not know its image yet; forwarding keeps working without it.
- **Whitelist for split routing**: the network list of a split group now has a mode. In the
  blacklist (as before) the networks of the list go straight out and everything else abroad; in
  the whitelist only the networks of the list and the own entries abroad go abroad, and DNS
  queries the relay's resolver does not answer go abroad too. **Change the mode** turns off the
  sources of the group, since a list chosen for one mode is wrong in the other. Existing groups
  stay in the blacklist. Nothing to do on upgrade: the relay gets the new agent with its next sync.
- **Why a VPN interface was lost**: before the panel restarts a container without its interface,
  the operation log keeps the tail of `docker logs` and the OOM killer lines of `dmesg`; a
  container the restarts did not bring back is listed in **Needs attention** on the dashboard.
  Nothing to do on upgrade.
- **The installer checks that Docker and cron survive a reboot**: with systemd it warns when Docker
  is not enabled at boot (`systemctl enable docker`); without systemd the list of what does not
  work gets Docker when no init script starts it, and the certificate renewal only when cron does
  not run. Nothing to do on upgrade.
- **Audit log filters for the API**: **API events** shows only the `api.*` events or hides them,
  and **API token** keeps the events of a token by the beginning of its value. Nothing to do on
  upgrade.
- **A letter to a user links to their notification settings**: under the frame of the HTML letter
  and as the last line of the text, to the **Notifications** section of the profile. Letters to the
  staff channels go without it. Nothing to do on upgrade.
- **The installer's administrator password is for the first sign-in only**: the administrator
  that an unattended `install.sh` creates is marked to change the password, and until they do the
  panel opens only the page to choose a new one; the page and `install-summary.txt` remind to
  delete the file afterwards. `createadmin --temporary` does the same for scripts. Nothing to do
  on upgrade.
- **Remove an unsent chat message**: a message marked "Not sent" in a support chat has a
  **Remove** button next to **Retry**. It takes the card away and puts its text back in the reply
  box if the box is empty, so the text is not lost. Nothing to do on upgrade.
- **A panel move checks the new machine before the freeze and takes the ready image**: the move
  starts in the state *checking the new machine*, and the panel accepts changes until the system,
  free disk (3 GB on `/`), memory with swap (900 MB) and ports fit; a machine that does not fit
  fails the move with the reason on the move page and the panel never becomes read-only. A panel of a release passes `--image X.Y.Z` to `install.sh` on the new
  machine, and with `--moving` a failed pull falls back to building the image.

- **A panel move survives a deploy and a dropped SSH connection**: while the preparation, the
  confirmation or the cancel of a move runs, the panel keeps the flag `request/moving` in the
  folder of the update unit, and `lamnezia-deploy.sh` refuses to deploy (exit code 75) or to apply
  an update from the panel. `install.sh` on the new machine runs apart from the SSH session
  (`systemd-run`, or `setsid` without systemd), and the panel follows its log. A preparation that
  stops reporting for 15 minutes (`RELOCATION_HEARTBEAT_TIMEOUT`) fails by itself, and the panel
  accepts changes again instead of staying frozen for the hour of the stale operation check.

- **API token permissions and changes through the API**: each staff member issues their own
  tokens on **System → API tokens**, with permissions built from rows: a resource (servers, users,
  keys, traffic, operation status), read or manage, and optionally one server, user or key of
  their zone. Every call checks the permissions and the owner's zone at that moment: no permission
  answers 403, an object outside them 404. A manage permission adds `POST keys`,
  `POST keys/<id>/revoke`, `POST users/<id>/extend` and `POST users/<id>/plan`; they only start
  operations and answer 202, and `operations/<id>` shows their status. Existing tokens read every
  resource as before. The API description is now version 1.1.
- **Retention of API calls in the audit log**: **API call** records are deleted once a day after
  `LAMNEZIA_API_CALL_RETENTION_DAYS` (30 by default), so monitoring that calls the API every minute
  does not fill the log. Other events, calls with a disabled token included, stay.
- **Restore the archive after a rolled back update**: when the host rolls a panel update back,
  the **Panel update** page offers to restore the archive made before that update. It asks for the
  archive password and a confirmation, runs as the usual panel restore operation, is for
  administrators only and goes to the audit log.
- **History of speed tests by port**: a browser speed test sends the outcome of every port to the
  panel, and the server card sums up the tests of the last 90 days by port: how many, how many got
  no answer and the average download and upload speed. Only the port and the speeds are kept, not
  who measured nor their address or network; results older than 90 days are removed daily.
- **Restore a panel archive into a running panel**: **System → Panel archive → Restore from an
  archive** (or `manage.py panel_archive restore FILE`) replaces the data of an installed panel
  with an archive. The password, the file and the version are checked first, and a wrong one
  changes nothing; then the current state goes into a safety archive, the database is replaced in
  one transaction, and the safety archive is put back if the data cannot be brought up to this
  version. The `.env` of the panel stays: the secrets are re-encrypted with its key, and the
  settings that differ are named in the log. Everyone signs in again afterwards.
- **Browsers with notifications in the profile**: the profile lists the browsers that get the
  user's notifications, with the browser and system, the date of the subscription and the last
  delivery, and turns them off one by one. The push address is not shown.
- **Speed test by port for users**: with **Users test port speed** on in the settings, a user
  measures in the browser the ports of a server they have a key on, from the list the
  administrator allows. A test runs ten minutes, one user starts at most three tests of a server an
  hour, and a server runs one test at a time. Off by default; the user's IP address is not
  recorded.
- **Browser push for moderators and owners**: the **Browser push** channel now reaches every
  active staff member who turned browser notifications on, each within their zone. An
  administrator gets every routed event; a moderator or an owner gets only the events about their
  servers and users, and none from a section of the panel where they have **No access**.
- **Browser notifications survive a renewed subscription**: when the browser changes its push
  subscription, the service worker sends the new one to the panel in place of the old one, so
  notifications do not stop until the next visit to the profile. Only the user's own subscription
  is replaced, and only by a request the browser marks as sent by the panel itself.
- **Release notes on the update page**: **System → Panel update** shows the text of the new
  release from GitHub as Markdown, with raw HTML removed; a long text is folded.
- **Install on a host without systemd**: `install.sh` no longer stops at `systemctl` in a
  container, WSL or a VPS image without systemd. It skips the certificate retry, the stop timer
  after a panel move and the update unit, and at the end lists what does not work and how to do it
  by hand. A host with systemd installs as before.

- **Panel move: warning when the host has no stop timer**: if the request to stop the old copy
  waits longer than five minutes, the move progress screen says the host probably has no
  `lamnezia-stop` timer and shows how to stop the copy by hand or rerun `install.sh`.

- **Panel move: "Panel domain switched" notification** (`panel_domain_switched`): the old copy
  tells once per move, with a link to the move progress screen, when every resolver leads the
  panel domain to the new machine. The read-only old panel delivers notifications now. Subscribe
  a channel to the event in **Notifications** if needed.

- **Portal: "Needs app 3.1+" in the key list**: on **My access** a key of an AmneziaWG 3.1 server
  is marked, and its page lists the app versions that read such keys.

- **Panel move: the domain through several resolvers**: the check of the panel domain asks the
  resolvers of `LAMNEZIA_DOMAIN_RESOLVERS` (by default the system one, `1.1.1.1` and `8.8.8.8`),
  and the move progress screen shows what each one answers. A resolver that does not answer is
  marked unreachable and does not count; the domain points to the new machine only when every
  resolver that answers leads there.

- **Relay settings mismatch notifications**: *Relay has other settings*
  (`relay_settings_differ`) comes once when a relay forwards or publishes other groups than the
  panel wrote, and *Relay settings match again* (`relay_settings_match`) once when it matches
  again. A mismatch the next write does not mend shows in **Needs attention** with a link to the
  relay. Subscribe a channel to the events in **Notifications** if needed.

- **Panel archives on schedule and in an external storage**: with
  `LAMNEZIA_PANEL_ARCHIVE_PASSWORD` in `.env` the panel makes an archive every
  `LAMNEZIA_PANEL_ARCHIVE_INTERVAL` hours (24 by default); the password does not go into the
  archive. `LAMNEZIA_PANEL_ARCHIVE_REMOTE` sends a copy of every archive to an S3-compatible
  storage or over SFTP. A failed archive or copy shows on **System → Panel archive** and comes
  as the new **Panel archive failed** notification (`panel_archive_failed`). Off by default.
- **MTU in the AmneziaWG settings** of a protocol and of a server group: from 576 to 65535, 1376
  by default. It goes into the client settings of the `vpn://` key as the Amnezia app keeps it,
  changes only the client profiles and does not touch the server.
- **Keys reissued notification** (`keys_reissued`): the owner hears that their keys on a server
  are reissued and must be imported into the Amnezia app again, unless they reissued the key
  themselves. Subscribe a channel to it in **Notifications** if needed.
- **Staff section**: staff members are created and set up in the panel instead of the Django admin
  site — role, level of each section, servers, plans and quotas. A server administrator creates
  only moderators and gives them only their own servers, plans and users and levels no higher than
  their own. The pages of a server, a plan and a user get a **Staff** block; links "from the plan"
  are marked and cannot be removed by hand. A new bulk action links the ticked users to a staff
  member within their user quota. Upgrading needs only the migrations.
- **Plan staff serve its users**: a user given a plan — by hand, by payment, by a bulk change or
  with the trial plan at registration — is linked to the plan's staff members, marked "from the
  plan". Another plan or no plan replaces or drops these links, a change of the plan's staff
  relinks its users, and links made by hand stay. A moderator with the user quota used up is
  skipped and the audit journal says so. Nothing to do on upgrade.
- **Server administrator**: a new staff role that runs its own servers whole — adds them, installs
  protocols, changes settings, restores backups — and creates plans on them; it sees the orders,
  statistics, dashboard and audit log of its zone only, and gives section levels to its
  moderators. Anything of another server administrator answers 404 and is not counted anywhere. A
  server is deleted from the panel by an administrator or its only server administrator, once it
  has no protocols or services; a server administrator of a shared server can leave its list. Two-
  factor login is required for the role, like for administrators. Server groups and relays stay
  with administrators. Upgrading needs only the migrations.
- **Access to sections**: each section of the admin interface has a level for a staff member —
  none, view or manage. The menu, the inbox tabs, the buttons and the quick search (Ctrl+K) show
  only what the member may open; on "view" pages have no action buttons and no key secrets, and
  any change answers 403. Levels never go above the ceiling of the role or above the rights of
  whoever gives them. A moderator's defaults are exactly their 1.0.0 access; the start page leads
  to the first section the member may open. Upgrading needs only the migrations.
- **Articles in the panel**: administrators edit FAQ articles and useful materials under
  **Articles** without the Django admin. They can add, edit, delete, publish or hide entries,
  order them, preview the Markdown and restore deleted built-in entries. Every change goes to the
  audit log.
- **Counters on the inbox tabs**: the **Requests** and **Chats** tabs show how many unread
  messages of their kind wait in the staff member's zone and update live, like the menu counter.
- **Telegram route in the Bots block**: the Telegram card in Settings → Integrations shows the
  proxy (without its password) and the self-hosted Bot API server when they are set.
- **Proxy for Discord and for the material link check**: `LAMNEZIA_DISCORD_PROXY` takes the
  Discord bot (API and gateway), its direct messages and the notification webhooks on discord.com
  through a proxy, like `LAMNEZIA_TELEGRAM_PROXY`; webhooks to other hosts go directly, with their
  address check. `LAMNEZIA_MATERIALS_PROXY` does the same for the weekly check of the useful
  material links. Without the settings nothing changes; the proxy password is never logged.
- **Installation without a domain**: `install.sh` without `--domain` (or with an empty answer)
  opens the panel by the server's public IPv4 address. The bundled Caddy gets a short-lived
  Let's Encrypt certificate for the IP address and renews it itself (`LAMNEZIA_CADDY_TLS=ip`,
  set by the script). The nginx + certbot way still needs a domain and stops with a clear
  error. A panel move of such a panel takes the IP address of the new machine. Caddy now also
  answers connections without a server name (`default_sni`). Switching to a domain later: edit
  `LAMNEZIA_DOMAIN` in `.env` and run `install.sh` again.
- **Notification that a key works**: the owner of a new key hears once (`key_connected`) when the
  first traffic reading after the issue sees it in use — a handshake or counters that grew, on any
  member of a server group. A key reissued for the same device does not tell again; imported keys
  do not tell. Administrators get it only when they route it to a channel. **Upgrade**: a
  migration; keys issued before it count as connected and do not tell.
- **Restart of a WireGuard-family container that lost its interface**: the monitor reading now
  checks the VPN interface inside running AmneziaWG, legacy AmneziaWG and WireGuard containers.
  After 3 readings in a row without it, the panel restarts the container with a background
  operation under the server lock, at most 3 times with a pause of 5, 10 and 20 minutes, and then
  only notifies. New notification events `interface_lost`, `interface_restored` and
  `interface_repair_failed`; the server card shows the missing interface and the restarts. Nothing
  is restarted while an operation on the server runs, and a container stopped by the
  administrator is left alone. **Upgrade**: a migration.
- **VPN clients cannot reach the cloud metadata service**: a rule in the `DOCKER-USER` chain of the
  server drops traffic from the Docker bridges of the Amnezia containers to `169.254.0.0/16`, where
  clouds serve the server's data and the tokens of its service account; the host itself still
  reaches it, and the containers do not change. A systemd timer puts the rule back after reboots.
  An install closes the server on its own, an import starts a separate operation for it; the server
  card shows the state and can open the service for a hoster whose local services clients need.
  **Upgrade**: a migration; servers already in the panel are closed by their next install or
  import, or by *Close* on the card.
- **Several moderators per user**: a user may be served by several moderators (Django admin,
  **Staff members of the user**) and is then in the zone of each; all of them see the user's
  requests, and a request can be assigned to any of them or to an administrator. The user quota
  of each moderator still limits linking users by hand and by invite; a key of a shared user
  counts for the key quota of each moderator. A plan can name its staff members too (`Plan.staff`),
  for the plan-based serving that comes later. The API adds `moderator_ids` to users;
  `moderator_id` stays and gives the first moderator. **Upgrade from 1.0.0**: migrations only —
  each user's moderator becomes their single staff member, and the users, servers, quotas and
  requests of every moderator stay the same.
- **Screens and notifications of split routing**: the group page and the relay card show the mode
  the agent keeps a split group in (split routing or emergency forwarding, and since when), the
  active exit and whether the uplink works; the relay card also shows the CPU load of the relay
  server, and the network list tells how many networks the relay applies and when a list was last
  taken. New notifications `split_emergency` and `split_restored` come when the agent moves a
  split group to forwarding and back by itself. The wiki describes split routing, the server
  requirements and its limitations.
- **Traffic and limits of split routing from the clone**: in split routing the panel reads the
  traffic and online status of the group's clients from the clone on the relay and counts them
  for the keys of the leading server; the uplink peer on the members counts for the exit load of
  the group (`uplink:<group>`), not for the keys, so nothing is counted twice. A switch of routing
  reads the clone too; keys count on the clone from zero, and its counters are left at zero when
  the group is forwarded again. A key turned off by its traffic limit leaves the clone within
  seconds, and the speed limits of the leading server's keys go onto the clone as `tc` rules. The
  relay needs **Reinstall** once for the new agent.
- **DNS resolver of split routing**: in split routing the relay intercepts the DNS queries of the
  group's clients to the keys' DNS addresses and answers them with its own resolver, which asks
  1.1.1.1 over DNS-over-TLS straight from the relay. The resolver logs no queries or answers and
  runs only while some group is split; forwarding intercepts nothing. Keys do not change; the
  relay needs **Reinstall** once for the new image.
- **Network list of split routing**: the group page of a split group shows its network list. A
  group gets the RIPE NCC delegations to Russia as its first source; more sources are added by
  address in one of three formats (networks one per line, the site list of the Amnezia
  application, RIPE NCC delegations), and turned off or deleted. The panel downloads every source
  once a day and gives the relay the merged list; the relay never downloads lists. A list that did
  not download, did not read or has less than half of the networks before is not taken, and the
  administrators get `split_list_stale` once a day. Own entries — IPv4 networks or domains, sent
  straight from the relay or abroad through the uplink — win over the lists; the relay agent looks
  up the domains every 10 minutes and logs no names. A missing list file on the relay now means
  an empty list.
- **Signed release provenance**: a release publishes signed build provenance attestations for the
  image and for its files, and a signed SBOM of the image. A release also carries the code of the
  tag as `lamnezia-X.Y.Z.tar.gz`. `gh attestation verify` checks a downloaded image or file.
- **Another server address for a key**: a server takes other IPs or domains, and a background
  check compares the SSH key shown at each with the server's. A key can send its client to a
  checked address: it goes to the `Endpoint` of the config and the `hostName` of `vpn://`, the
  peer on the server stays, and the owner is told to import the key again. A reissued key keeps
  the address; keys of a server group are not offered other addresses. Removing an address moves
  its keys back to the server's own one.
- **Speed limit of the server**: the settings of an AmneziaWG or WireGuard protocol take a total
  download and upload limit. Inside it the speed is shared equally between those who download
  now, and the speed limits of plans work inside it. The limit is shown on the server card; in a
  group it is set on the leading server.
- **Split routing of a group**: the group page switches a group behind an installed relay between
  forwarding and split routing, as a background operation. It reads the traffic counters of the
  members first, gives every member a second service peer for the uplink by the protocol of
  changes (members that do not answer catch up later) and writes the clone of the leading server
  and the peers of the group's keys to the relay; each client makes one new handshake. Issuing,
  revoking and editing keys of a split group reach the clone too. Going back to forwarding takes
  the uplink peer off the members after the relay stops using it.
- **Split routing in the relay agent**: a group of the relay can run split instead of forwarding
  its port. The relay answers the clients with a copy of the group's interface, sends traffic to
  the networks of the group's list and to private networks out directly and the rest to the
  active member over an AmneziaWG uplink; a switch of the member only changes the uplink's
  address. When the uplink fails while a member answers, the group falls back to forwarding and
  returns after good uplink checks in a row (`recovery`, 6 by default). The config and state
  formats carry the routing, the clone, the uplink and the mode; an empty or broken network list
  is not applied. The relay image gets `iproute2` and a loose reverse path check. Panel settings
  come later.
- **I1 masking templates for AmneziaWG**: instead of the same packet of the Amnezia app on every
  server, I1 is built from a template: STUN (WebRTC), QUIC Initial, a DNS query with EDNS0, SIP
  INVITE or a DNS answer for icloud.com with a real Apple address. Per-server fields differ, and
  only tags the kernel module also knows are used. The template is chosen on install (random by
  default), on the move to 3.1 (the app's I1 is replaced, an own one stays) and in **Settings**,
  which reminds to replace the app's I1; for a group it is a group setting.
- **Install without questions**: without a terminal (cloud-init) or with `LAMNEZIA_UNATTENDED=1`
  `install.sh` asks nothing and takes its options from `LAMNEZIA_DOMAIN`, `LAMNEZIA_EMAIL`,
  `LAMNEZIA_PROXY`, `LAMNEZIA_IMAGE`, `LAMNEZIA_DIR` and `LAMNEZIA_REF`. A new installation then
  also gets its first administrator with a generated password; the panel address and the password
  go to `install-summary.txt` (mode 0600) in the installation directory, not to the output. An
  example of cloud-init user data is in `deploy/cloud-init/`. With a terminal nothing changes.
- **Device limit for the subscription link**: the panel remembers the devices that fetch the
  subscription link with a device ID (`x-hwid`, sent by Happ and others) and shows them on the
  portal and the user card, where each can be forgotten. A plan's **Subscription devices at most**
  refuses a new device over the limit with `403` and an explanation; empty means no limit, as
  before. **Settings → Subscription without a device ID** decides whether clients without the ID
  get the link (yes by default). Only a hash of the ID is kept; the XRay server is not touched.
- **Subscription link for Clash/Mihomo and sing-box**: the XRay subscription link gives
  Clash/Mihomo clients a Mihomo profile in YAML and sing-box clients a sing-box profile in JSON,
  chosen by the client's `User-Agent` or by `?format=clash|singbox|raw`. Other clients get the
  `vless://` links as before. The response also carries the portal keys page
  (`profile-web-page-url`) and support (`support-url`).
- **Telegram forum topics for notifications**: a Telegram channel takes `chat_id:topic_id`, e.g.
  `-1001234567890:42`, and posts to that topic of a supergroup, so servers and support can go to
  different topics. A plain chat ID works as before and posts to General.
- **Proxy for outgoing requests**: where Telegram or GitHub is blocked, `LAMNEZIA_TELEGRAM_PROXY`
  sends the bot and the Telegram notifications through an `http://` or `socks5://` proxy, and
  `LAMNEZIA_TELEGRAM_API_SERVER` points them to a self-hosted Bot API server;
  `LAMNEZIA_GITHUB_PROXY` does the same for the Amnezia release links and the panel update check.
  Without them nothing changes. The VPN servers and webhooks are reached directly as before, and the
  proxy password is never logged.
- **API for integrations**: billing, bots and monitoring read the panel at `/api/v1/` with a
  token: servers and their state, users with plans, limits and usage, keys without key material,
  and traffic by hour or day and per key. An administrator creates tokens in **System → API
  tokens**; a token acts as an administrator or a moderator and sees what they see, the value is
  shown once and only its hash is kept, a token can have an expiry and is disabled for good.
  Every call goes to the audit log, the rate is limited by `LAMNEZIA_API_RATE_LIMIT` (120 a
  minute), and the description is OpenAPI 3.1 at `/api/v1/openapi.json`. Version 1 only reads.
- **Report to the staff**: in **Settings → Report to the staff** an administrator turns on a
  daily or weekly summary (off by default): servers and relays down, traffic of the period and
  the most active keys, access ending within a week, failed operations, the age of backups and
  of the panel archive, applications and new support requests. It is built from what the panel
  already knows, with no request to the servers. The channels subscribed to `staff_report` get
  the whole panel, each moderator gets their own zone (`zone_report`) by email or in their
  messenger. **Send now** sends it at once for a check.
- **Sign-in alerts**: a sign-in from a network or browser the account has not used before is
  reported to its owner (`sign_in_new_place`) with the browser, the address and a link to the
  sessions of the profile. Administrators and moderators always get it, a portal user turns it on
  in **Profile → Notifications**. The panel keeps only a keyed hash of the network (/24 or /64)
  and the browser name to compare with. A lockout after wrong passwords is reported to the
  channels subscribed to `sign_in_locked`, once per lockout, with the name and the address and
  never the password.
- **Server load alerts**: the monitor tells administrators when the CPU, memory or disk of a
  server stays at or above a threshold (`server_load_high`) and when it is back to normal
  (`server_load_normal`). **Settings → Server load** sets the thresholds (90% each by default,
  0 turns one off), how many readings in a row count (3) and how often a lasting high load is
  repeated (6 hours), so a short spike or a load swinging around the threshold wakes nobody.
  The server card and **Needs attention** show the high load too.
- **Notification about dropped AmneziaWG 3.1 settings**: when the amneziawg kernel module on a
  server is older than 3.1 and amnezia-awg2 runs without the 3.1 settings, administrators get one
  `awg3_dropped` notification telling them to update or remove the module on the host and restart
  amnezia-awg2, and one `awg3_restored` when the settings are back. Both are ticked per channel like
  the other monitor events.
- **Traffic runs out soon**: a user with a traffic limit hears once per period of that limit that
  they have used a share of it (`traffic_low`, 80% by default, **Settings → Traffic warning**,
  0 turns it off), before the keys go off. The plan, the user's own limits and the traffic of group
  servers count; a new period, another plan or a changed limit warns again. When the traffic of
  some keys is not counted now, the message says the real share may be higher. It links to the
  usage page of the portal and can be routed to channels like the other events.
- **Hosting and payment link of a server**: the server form takes an optional link to the hosting
  provider or its billing page (`http://` and `https://` only). The server card shows it under
  *VPS paid until* and opens it in a new tab, and the VPS payment reminder on the dashboard has a
  button with the same link.
- **HTML notification letters**: notification letters to users and to email channels now carry an
  HTML version in the same frame as the account letters — the event's title, its text and the link
  to its page as an **Open in the panel** button; the plain text stays as it was. The offer to link
  Telegram or Discord in the letters about the end of access and the limit is a block of its own
  with a **Link** button to the profile.
- **Panel update from the interface**: twice a day the panel asks GitHub for the latest release
  (only its tag, nothing is sent) and shows administrators the running and the new version with a
  link to the CHANGELOG; `LAMNEZIA_UPDATE_CHECK=False` turns the check off. On **System → Panel
  update** an administrator updates the panel: it makes a panel archive and leaves a request that the
  new `lamnezia-update` unit on the host picks up. The host takes only a newer release tag of the
  installation's branch, checks it against the manifest published with the release, waits for
  `/healthz` and goes back to the previous version when the panel does not come up. The panel gets
  no Docker or SSH access to the host. Existing installations get the unit by running `install.sh`
  of this version once; until then the page only tells about the new release.
- **Messages show before the answer**: a message in the support chat, a request or the inbox
  appears in the thread at once, muted and marked *Sending…*, and the field is cleared for the next
  one; a screenshot shows after the upload. A message that could not be sent stays marked
  **Not sent** with a **Retry** button and its text kept; a retry is never saved twice.
- **Telegram straight from the offer card**: **Link Telegram** on the card that offers to link a
  messenger opens the bot by its `t.me` link with a link code in a new tab, without the profile;
  the card waits for the confirmation in the bot and goes away once the account is linked.
- **Speed test by port in the browser**: the speed test can now run right on its page. The
  temporary container serves WebTransport (HTTP/3 over UDP) with its own short-lived certificate,
  and the page, opened on a device in the network to check, measures download and upload to every
  port with no `iperf3` on the device. Needs Chrome, Edge or Firefox and a server with an IPv4
  address or a domain; *iperf3 on a device* stays as the other way to measure.
- **Notifications in the browser (Web Push)**: in **Profile → Notifications** a user turns on
  notifications in this browser or the installed app (Android; iPhone and iPad from iOS 16.4 when
  added to the Home Screen) and gets there the same events as by email or messenger; a click opens
  the page they are about. Administrators get routed events through the new **Browser push**
  channel. The panel makes its own VAPID keys and keeps the private one encrypted; pushes go only
  from the background worker, and subscriptions the push service reports as gone are deleted.
  Signing out turns notifications off in that browser.
- **Messenger offer in letters**: the letters about the end of access and the limit tell a user
  without linked messengers that notifications can come to Telegram or Discord, with a link to the
  profile, when the administrator has set up a bot.
- **Pictures sent as files in Telegram**: an image sent to the bot as a file, not as a photo, goes to
  support like a photo does.
- **Who took an incident**: an incident remembers the staff member who took it, and its card in the
  bot names them even after its requests are closed.
- **Staff commands in the Telegram menu**: a staff member's own chat with the bot lists
  `/admin`, `/overview`, `/today` and `/incidents`; users do not see them.
- **Automatic stop of the old panel after a move**: once a confirmed move's domain points to the new
  machine and the copy there answers, the old read-only copy asks its host to stop it; the
  *stop the old copy* operation marks it in the journal, and the new `lamnezia-stop.timer` of
  `install.sh` runs `docker compose down`. The option is on by default and can be turned off in the
  move form or on the move progress screen. Older installs need `install.sh` run again for the timer.
- **Payment totals in the orders list**: above the administrator's orders the paid ones among those
  found are summed by currency, so a date filter gives the takings of the period.
- **Who created an invite**: the administrator's list of invites in **Registration** names the
  staff member who created each one.
- **`LAMNEZIA_ORDER_EXPIRES_HOURS`** (24): how long an order waits for payment before it is marked
  expired.
- **XRay shortId change notice**: when the panel finds a new Reality shortId on an XRay server, the
  owners of keys shown before get the new `short_id_changed` notification: the keys added to the
  app no longer connect and must be imported again.
- **Prepare all imported XRay keys**: a button on the XRay row of the server card builds the
  profiles of every imported key in one background operation.
- **Move progress screen**: starting, confirming or cancelling a panel move opens a screen with the
  steps of the move's operations; after the hand-over it shows the time since the confirmation and
  whether the A record of the panel domain points to the new machine. A background job checks the
  domain once a minute, also on the read-only old panel, until it has switched.
- **App versions for AmneziaWG 3.1 keys**: the portal key page and the bot key card (and the key
  itself in the bot) list the minimum Amnezia VPN and AmneziaWG versions per platform for a key of
  an AmneziaWG 3.1 server; other keys show no hint.
- **Panel move**: **System → Panel move** moves the panel to another machine added as a server. A
  background operation installs the same code version there, restores a panel archive with a
  one-time password and checks the copy; after the confirmation the copy accepts changes and the
  old panel stays read-only. Only DNS is switched by hand. From the start the panel is read-only:
  changes answer `503`, background jobs and bots pause. A relay on the new machine is checked
  before and after the install and started again if needed; without nginx, Caddy ports are checked
  first. A cancel removes the copy. `install.sh --moving` retries the nginx certificate every 10
  minutes until the domain points to the new machine.
- **Panel archive and restore**: **System → Panel archive** (or `manage.py panel_archive create`)
  makes one file encrypted with a password holding the database, `.env` with the secrets key and
  the uploaded files; `install.sh --restore FILE` installs a new server from it with the same
  servers, keys and SSH credentials. Archives are kept in the new `archives` volume, the newest
  `LAMNEZIA_PANEL_ARCHIVE_KEEP` (3) stay; downloads and removals are audited. The image now has
  the PostgreSQL 17 client and is based on Debian trixie.
- **AmneziaWG 3.1 diagnostics**: when `awg-quick up` refuses the config, the error says whether the
  image does not know a parameter (move the server to 3.1) or S1–S4 are below 12 next to
  `HeaderProtectionKey`; the refused line goes to the log with the parameter name only. After
  every start the panel compares `awg show awg0` with `awg0.conf`: a kernel module older than 3.1
  that dropped the 3.1 parameters fails the change, and the monitor marks the server card.
- **Old images are removed**: the move to AmneziaWG 3.1 and the rebuild of AmneziaDNS remove the
  image left without a name.
- **TSO/GSO workaround after the move from legacy AmneziaWG**: a server with the workaround on
  applies it to the new `amnezia-awg2` at once.
- **Wiki page about server groups and the relay**, moved out of *Servers and import*, with the
  measured switching times: 12-14 s to switch and 17-22 s without connection when the active
  member fails, 11-14 s for a planned switch, with the default timers.
- **Incomplete traffic in usage and the forecast**: when the traffic of some keys of a user is
  unknown, the portal **Usage** page warns that its numbers and forecast may be below the real ones,
  and the **Limit runs out** list of the statistics marks the user *incomplete data*.
- **Domain check under way**: until the background DNS check of a group domain has answered, the
  group page says the domain is being checked.
- **Snapshot before undoing a failed join**: **Take out of the group** first keeps the group files
  of the server as a snapshot "before taking a joining server out of its group", so the rollback
  can be undone. Restoring such a snapshot warns that the server gets the group key back.
- **Reason of a lag and the catch-up under way**: the `member_lagging` notification names why the
  member lags, and webhooks get it as `reason` (`unreachable`, `missed`, `drift`, `stayed`). The
  member list of a group links to a queued or running catch-up of a lagging member.
- **Last planned switch on the group page**: when it was started, its status with a link to the
  operation and the reason of a failure.
- **A failed group join can be retried or undone**: a member stuck joining is marked "join failed"
  and gets **Retry joining** and **Take out of the group**. Taking it out puts back the snapshot
  taken before the join, or a clean AmneziaWG if the server had no clients; a server that still
  runs its own key keeps its files. **Keep in the group** after a failed leave starts the catch-up
  at once. The menu counter of groups to look at counts failed joins.
- **Full-size load chart of a relay**: the relay card stacks the load from the clients and to them
  in bytes per second, with a **24 hours** / **7 days** switch. `bar_chart` takes `rate=True` for
  values in bytes per second.
- **Hints on the group page**: the member list says why a member lags (unreachable during a change,
  missed a change, files differ from the leading server, stayed after a failed leave). Joins and
  installs under way and the key operations that hold a handover are listed with links to their
  operations. **Leave the group** on the leading server offers **Make … leading** for the members
  that may take the lead. The relay server of a group is no longer offered to join it. The menu
  gets a **Server groups** item with a counter of groups to look at. Members that lagged before the
  upgrade show no reason until they lag again.
- **Relay settings and instant sync**: the relay card sets the probe interval and the number of
  failed probes before a switch; saving writes them by a background update, without a reinstall.
  A change of the members, the port of a group, a member address or member keys updates the relay
  right away instead of at the next minute. A member name in DNS that moves to another IP updates
  the relay at the next check, and the card says why a sync skips a relay. After the upgrade every
  installed relay gets one update.
- **Short timers of a group**: a checkbox in the protocol settings of a group sets
  `KeepaliveTimeout = 3-5` and `RekeyTimeout = 2-3` on every member and in the keys, so clients
  behind a relay reconnect in 7-9 seconds after a switch instead of 18-22. Off by default: on lossy
  mobile networks clients make more handshakes. Old keys keep connecting, so a change of the timers
  alone, here or in the settings of a server, asks for no confirmation and tells no owner to import
  the key again.
- **Planned relay switch**: **Switch to this server** on the group page sends the clients of a
  group behind a relay to the chosen member, for maintenance of the active one. The relay agent
  switches only if that member answers its probe right then, otherwise it keeps the active one;
  clients reconnect in about 20 seconds and `relay_switched` is sent. The agent goes on failing
  over by itself; an agent of an older release needs an update of the relay first.
- **Protocol snapshots**: the list shows the port and the number of clients of each snapshot, and
  an administrator can delete a snapshot. Restoring a snapshot taken before leaving a group warns
  first, does not add again peers whose keys live on another server, turns off returned keys over
  the owner's plan and tells the owners their keys changed.
- **Editing a server group**: the name, the domain and the relay of a group change on its page.
  A new domain moves the keys of the group at once, and a relay taken off or removed sends them
  back to the leading server; owners are told to import their keys again.
- **Server groups in plans**: a plan gives whole server groups, and its users get the key of the
  group, named by the group, on each member whoever leads it. Servers of a group are no longer
  offered one by one; plans that named such a server get its group, and a deleted group leaves its
  leading server in its plans.
- **Relay trouble on the dashboard**: the "Needs attention" list of an administrator names the
  server groups where no member answers the relay at its last reading and the relays whose state
  cannot be read, with links to the group and server pages. It uses the stored reading, without SSH.
- **Recovery notifications** paired with the trouble events: `server_up`, `member_reachable`,
  `group_reachable`, `relay_up` and `member_caught_up` come once when the trouble is over, only
  after `server_down`, `member_unreachable`, `group_unreachable`, `relay_down` or `member_lagging`.
  The panel remembers an outage or a lag apart from notifications, so `server_up`, `relay_up` and
  `member_caught_up` come even when no channel is subscribed to the trouble event.
- **Relay load chart**: the relay card shows the load from the clients and to them for the last
  day by hour and the last week by six hours. The monitor keeps every reading, thinned and deleted
  like the server readings; the history is listed in the Storage section of the statistics.
- **A failed leave of a server group** can be retried or undone on the group page: the retry
  brings the server to a clean standalone AmneziaWG, and "Keep in the group" takes it back as a
  lagging member that the catch-up brings to the files of the group.
- **Restoring a snapshot** of an AmneziaWG server from the backup section of its card: a background
  operation saves the current files as a snapshot, puts the snapshot files back with a rollback if
  the interface does not come up, and the panel reads the keys again, so the old keys connect.
  A group member is refused until it leaves the group.
- **Server groups**: AmneziaWG 3.1 servers join a group as clones of its leading server, so one
  key works on each of them. Joining and leaving run as background operations with a snapshot of
  the server files; a server is either standalone or in one group. A server without AmneziaWG
  joins by an installation straight with the files of the group, after a check that the port of
  the group is free.
- **Keys of a server group** change on every member that answers. A member that misses a change
  is marked lagging, left out of the relay list and caught up by a periodic operation
  (`LAMNEZIA_GROUP_CATCH_UP_INTERVAL`). Users of a joining server get keys of the group.
  After a key change every member it reached gets a fresh backup copy. A member whose peers or
  clients differ from the leading server (edited in the Amnezia app or by hand) is marked lagging
  every `LAMNEZIA_RECONCILE_INTERVAL`, and catch-up gives it the group files back.
- **Protocol settings of a server group** (DNS, subnet, AmneziaWG parameters) change on the group
  page and apply on every member that answers; a member that misses them lags and catch-up brings
  them, moving its container into a new subnet if needed. The card of a member shows them read only.
- **Relay of a server group**, installed with one button on any server, the panel's machine too.
  Its ports are checked before the installation; its agent probes the members through a service
  peer and switches clients to a live one by itself, even while the panel is down. The panel
  updates the relay when its groups change (`LAMNEZIA_RELAY_SYNC_INTERVAL`).
- **Relay monitoring**: the panel reads the agent state (`LAMNEZIA_RELAY_MONITOR_INTERVAL`). The
  group page shows the active member and who the relay and the panel reach; the relay card shows
  the channel load. New events: `relay_switched`, `member_unreachable`, `group_unreachable`,
  `relay_down` and `member_lagging` (`LAMNEZIA_GROUP_LAG_ALERT`).
- **Keys of a group go through the relay**: with the relay installed, their `vpn://` links and
  `.conf` files carry the domain of the group (or the relay address) and its port, and the group
  page checks the DNS records of the domain. Owners of moved keys and of keys revoked at a join
  get the new event `keys_updated`. Traffic, online status and limits of a group key are summed
  over all members.
- **Lead handover in a server group**: the "Make leading" button passes the lead to a member that
  is a clone of the group, checked before the handover. Keys of the group and their traffic
  history move to the new leading server, which then issues keys; the former leader may leave. A
  leading server that does not answer is left behind as lagging.

### Changed

- **Development**: the modules a second agent on servers will need (nftables, AmneziaWG channels,
  own domains, the resolver, the state file) moved out of the relay agent into `agent_kit/`. The
  panel packs the agent and these modules into one file; relays take it by themselves after the
  panel is updated, without a reinstall.

- "Not in the clone" on the differences page comes from the clone file the monitor reads on the
  relay, not from the keys of the panel.
- The load thresholds of an address count the keys and traffic of a group behind a running relay
  for the relay address.
- A mismatch of the relay settings is written over at once, not at the next sync.

- **Development**: Dependabot also proposes updates of the Python dependencies (uv) and of the
  panel's base image. On Windows the tests find sh, bash and GNU tar of Git for Windows from any
  shell, so the tests of shell scripts no longer skip themselves under PowerShell. A test stops
  a change of the relay image that does not raise its version.

- Ports browsers never connect to (the "bad ports" of the Fetch Standard) are refused in the
  ports for the users' speed test and are not offered in the portal.

- After a panel restore, operations the archive caught unfinished are closed as failed and every
  server is polled at once. `install.sh --restore` signs everyone out; the copy of a panel move
  keeps the sessions.
- The Deploy workflow tries the update again every 5 minutes, for up to 30 minutes, while a
  panel move holds it (exit code 75).

- **API reads follow the owner's sections**: a token reads servers, users, keys and traffic only
  while its owner sees **Servers**, **Users**, **Keys** and **Statistics** in the panel, as
  managing already followed **Manage**. A moderator's token no longer reads servers until the
  moderator is given **Servers**.
- **Service copies no longer sit in the panel memory**: the copy of the Tor site, the SFTP uploads
  and the other services comes from the server into a temporary file and is checked, hashed and
  encrypted from it a chunk at a time, so the memory a read takes no longer grows with the size of
  the copy. Nothing to do on upgrade.
- **Imported XRay keys waiting for a profile are counted faster**: a key now stores whether its
  profile is built, so the server card counts the waiting keys with one database query instead of
  decrypting every profile. An update marks the existing keys.
- **Browser speed test refuses ports browsers block**: a port browsers never connect to (22, 25,
  53, 5060, 6667 and the other "bad ports" of the Fetch Standard) is refused in the browser mode
  with a hint to use iperf3, and the default ports skip them.
- **Test notification in the browser is limited**: **Send a test** in the profile works once in
  30 seconds per user; a press sooner shows when to try again.
- **Moderator quotas within the server administrator's**: the quotas of a moderator a server
  administrator made (users and keys) can no longer be set above that administrator's own, or
  empty while theirs is set, on the staff page or in the admin site. If the server administrator's
  quota is lowered later, the moderator is held to the lower of the two.

- **Service copies: files read once after a change**: after a new secret or new settings the
  panel no longer asks the server for a checksum before the copy, so the server reads the files
  of the service once instead of twice. The checksum comes from the copy itself, and a copy of
  the same files keeps the saved file. The hourly copy still checks first and sends nothing while
  the files are unchanged.

- **Service copies are encrypted in chunks**: AES-256-GCM over 64 KiB chunks instead of Fernet
  over the whole file, so saving and restoring a large copy no longer needs it twice in memory.
  A damaged, cut or reordered file is refused with the reason. Copies encrypted by an older panel
  are still restored and are replaced at the next read of the service.
- **Published ports of the relay container are checked**: on every reading the relay monitor
  also reads the UDP ports the container publishes, over the same SSH connection. A port of a
  group the container does not publish, or a port it publishes for no group, shows on the relay
  card as a difference, and the next sync starts the container again with the right ports.
- **Panel archive format 2**: new archives carry a password check and an HMAC-SHA256 signature,
  so the panel, `panel_archive verify` and `install.sh --restore` tell a wrong password from a
  damaged or incomplete file (the new error "The archive is damaged"). The installer still needs
  only openssl and coreutils. Archives of format 1 are still checked and restored.
- **Leaving the active member of a relayed group**: a member the relay sends the clients to is
  first switched away from by a planned switch to the next available member, so the clients
  reconnect in 11–14 seconds instead of about 20 after a failure. With no other member to take
  them or a refused switch, the leave goes on as before and its log warns about the outage.
- **Staff in the bots and invites**: every staff command of the bots needs its section level —
  summaries the overview, incidents the inbox at view, **Take** and replies the inbox at manage,
  **Close** the servers at manage — and shows only the zone; a command not allowed is not offered,
  and at view an incident card has no buttons. A server administrator closes the incidents of
  their servers. A server administrator's invite links the newcomer to them like a moderator's,
  both see only their own invites and offer only the plans they may give; the inbox filters list
  only the servers, plans and assignees of the zone. Roles have their own wiki page **Roles and
  access**. With the defaults a moderator keeps the access of 1.0.0; upgrading needs only the
  migrations.
- **Upload speed limits are shaped, not policed**: upload goes through an IFB device with the same
  HTB classes as download, so packets over the limit wait instead of being dropped. The operation
  loads the `ifb` module on the host and keeps it loaded after a reboot; without the module upload
  is policed as before and the server card says so. With no limits at all `tc` is not installed.
- **A change of I1–I5 alone** asks for no confirmation and no longer restarts AmneziaWG: the server
  does not read these packets, so only the config and the key profiles are updated and old profiles
  keep working. I1–I5 with `<c>` (unknown to the kernel module) or larger than 1400 bytes are refused.

- **Image built from tracked files only**: `.dockerignore` is a whitelist of what git tracks, so a
  local build of a working copy no longer takes in its untracked files, notes or scripts; compiled
  translations and caches in subfolders stay out too. The CI and release builds are unchanged.
- **Tests in a random order on all cores**: pytest-randomly and pytest-xdist are development
  dependencies; `make test` and CI run `pytest -n auto`.
- **WebSockets closed during a panel move**: while the panel is read-only, a new WebSocket is
  refused and a message on one opened before closes it unread, so no consumer can change data
  behind the move; the support pages fall back to polling. `/ws/ping` keeps answering.
- **No useless reminder**: an answer reminder is not created when the only channel the user has
  left is the one the answer already reached.
- **Big pictures not downloaded**: a picture over 5 MB sent to a bot is refused by its size before
  it is downloaded, in Telegram and in Discord.
- **No Plans link for moderators**: the admin menu of a moderator no longer links the plans page,
  which only administrators may open.
- **Subscription address in the portal app**: the `/sub/<token>` handler moved from `apps/keys`
  to `apps/portal`; the address stays the same.
- **Service copies are files**: the copy of a service (the Tor site, SFTP uploads, proxies) is now
  an encrypted file in the `media` volume under a key of its own, not a value in the database. The
  files are fingerprinted on the server first: unchanged since the last copy, they are not sent
  again, and the backup section says when they were checked. Files larger than the limit are not
  copied, the last copy stays, and the backup section shows a warning with their size. Copies made
  by an older panel stay readable until the next one replaces them.
- **The Tor site copy holds the WordPress core**: the whole `/var/www/html` is copied, so a restore
  brings back the core version the site ran, not the one of the image.
- **DNS rebuild step name**: the operation now calls the step "Start the new container" instead of
  "Start the container on the new port".
- **Panel move refuses the panel's own machine**: the form rejects a server whose address is the
  panel domain, the address the panel is opened at, or an IP address these names point to. The
  preparation checks again over SSH, before any change: the address the panel connects from, and
  the IP of its domain, must not be an address of the machine or of its containers.
- **A relay sync after a change touches only the relays of the changed groups** (and the old relay
  of a group that moved), with one `relays.sync` task per transaction however many records it
  saves. `relays.sync` takes the relay servers to compare; the sync by the minute still compares
  every relay.
- **Group keys in metrics and statistics**: `lamnezia_peers` and `lamnezia_peers_online` count a key
  of a server group once, under the leading server, instead of once per member. A member the panel
  cannot read marks the traffic of the group keys as unknown and is listed in **Traffic is not
  counted on some servers**.
- **Group guards and a faster group page**: the protocol settings operation refuses a group member
  even when started past its card. A joining server takes the DNS of the group. The DNS check of
  the group domain runs in the background and is cached for 10 minutes, so the group page no longer
  waits for DNS. The shared handling of AmneziaWG files moved to `apps/protocols`, and backups no
  longer depend on the groups.
- **Translations for developers**: `makemessages` and `compilemessages` run without `.env` and the
  keys, and a bare `manage.py makemessages` has the project flags built in, so it writes the same
  catalogs as `make messages`. A fresh clone needs one `compilemessages` before the tests.

- **A relay and a member of its group on one machine** are refused before anything is installed,
  with a clear error: the relay server cannot lead, join or get AmneziaWG of the group, and a relay
  whose server runs a member of its group is not installed, updated or retried by the sync. A
  group port taken by AmneziaWG on the relay server gets a hint on what to do.
- **Relay service peers and state**: a key issued while the relay is being installed never gets
  the address of the service peer. The agent keeps its choice in the `lamnezia-relay-data` volume,
  so a new container after a port change stays on the active member. Removing the relay takes the
  service peers off the members; one that does not answer loses it on its catch-up.
- **Server group members** get the clientsTable record of a new key byte for byte as the leading
  server writes it. Catch-up of a member that already has every key of the group rewrites only
  clientsTable and does not restart AmneziaWG. A batch reissue changes each member under one lock
  with one `syncconf` instead of one per key.

### Fixed

- **Domain rules of the cascade after a restart of the agent**: the addresses of subdomains were
  lost, and a client that remembered one went past the rule until its next DNS query. The agent now
  keeps the addresses, without names, and puts them back before it lets the clients through.

- **SSH output cut without an error**: long answers of a server (files, lists, configs) could come
  back without their end when the exit code overtook the last data. The panel now reads to the end of
  the output, and reports an error when the end does not come. The cascade agent is no longer
  restarted on every rule change because its file was read in part.

- **Sync after a change outside a transaction**: saving a cascade or relay setting outside a
  transaction, such as the speed limit of an exit, now syncs its server at once. Before, the sync
  went out empty and the agent got the change only at the next minute.

- **Exit address with the cascade**: what AmneziaWG and WireGuard clients send directly through the
  cascade agent left from the main address of the server. The rule now covers the network of the agent,
  so this traffic, and the tunnels of the agent to its exits, go out from the exit address. Servers
  with an exit address get the new script within an hour.
- **Leak guard of the cascade and the old nftables of Debian 12**: with the cascade installed every
  `nft` command on the server crashed, so removing the cascade left its guard on the server without
  a word, and the clients without a way out. Agents get the fix with **Update the cascade**.

- **A relay interface that is gone comes back**: the relay agent checks its interfaces every
  round and builds a lost one again, with its peers, route and speed limits. Before, a killed
  `amneziawg-go` of the clients' interface (the kernel does that when memory runs out) left the
  clients of a split group without a connection until the relay was updated by hand.

- The probe peer of a group is no longer counted among the keys of the leading server.
- Removing a relay resets the counters of its clones, so a reinstall shows no false rollback.
- Relay troubles are keyed by server id (open ones are migrated), so renaming a relay does not
  repeat them.
- A leading server whose online state is unknown no longer starts an update every minute.
- The lookup error right after the relay resolver starts is not shown.

- **Split routing**: a clone on the relay whose counters the panel could not read shows among the
  sources without traffic on the statistics page. A change of routing connects to the members of
  the group once, not twice. A refused removal of the uplink peer after the relay took its config
  no longer fails the change: the next relay update removes it. A network list source shows why
  it failed in the panel's language, with the technical details. The relay agent stops its
  resolver and lookups when the container stops.
- A panel move operation that no worker takes fails after 10 minutes, and the move screen warns
  after a minute that the queue stands. A confirmation or a cancel whose worker died fails when
  its flag runs out, not after an hour.
- The panel move reads the install log on through a dropped SSH connection; five failed reads in
  a row fail the move.
- Writing the archive of a panel move keeps the move heartbeat, so a large panel is not taken for
  a dead worker.
- Two panel archives started in the same second no longer overwrite each other: the second gets
  `-2`.
- An upload to a server is sent a chunk at a time instead of read into memory, and a service copy
  download that grows past its limit is cut off at once.

- A slow poll (traffic, health, relays) is not started while the previous one still runs.
- The traffic poll checks the XRay speed limits too: a missing nft file or a table not loaded
  after the container was re-created is applied again, as for WireGuard-family containers.
- The cloud metadata block is put on a server that did not answer when the panel tried it, once
  the server answers again, instead of never.
- Before restarting a container with a lost interface, the operation log keeps only the OOM
  killer lines of `dmesg` written since the interface was lost, not older ones.
- **Masking check**: extra open ports are compared by port and transport (UDP 443 of AmneziaWG
  does not cover TCP 443), from what the protocols and services of the server really use.
  docker-proxy on a local or Docker address is not counted.

- **Staff, staff notifications and the API**: the admin site checks the quotas against a role
  changed in the same form. A moderator an administrator made and gave a server administrator's
  server has that administrator's quotas as a ceiling. A Telegram link moved to another chat takes
  the staff menu off the old one. `key_connected` reaches the staff of the server the key's protocol
  runs on (`server_id` in its details) instead of matching the instance title to a server name.
  The staff member an event is about no longer gets it twice in the browser. A retry of an
  operation an API token started is visible to that token. **Turn off** in the profile list for
  this very browser also drops the browser's own push subscription.
- **Traffic of split groups**: a key issued in a group counts from its first byte on every member
  the panel has read before, also on a member with no peers yet. A switch back to forwarding whose
  relay update failed keeps reading the clone until the relay forwards the group, and the update
  that does it reads the clone first, so no traffic of the clone is lost. The uplink peer on the
  members no longer counts as a client in the server check of a support request.
- **A relay gets the service peer it missed**: when the leading server of a group was down at an
  install or update of the relay, the probe peer (or the uplink peer of a split group) was left for
  later, but the sync saw no change and never tried again. Now the first sync after the monitor
  hears the leading server again runs an update that adds the missing peer. A relay whose groups
  have all their peers costs no extra connections. Nothing to do on upgrade.
- **The Telegram staff menu follows the role and the link**: a member who got the administrator
  or moderator role or linked Telegram saw `/admin`, `/overview`, `/today` and `/incidents` only
  after the bots restarted, and a member who lost the role kept them; the panel now sets the menu
  of that chat right away. Nothing to do on upgrade.
- **One notice per owner when settings reissue the imported keys**: a change of group or protocol
  settings with **Reissue the keys imported from the server** told the owner of such a key both
  **Keys reissued** and **Keys must be imported again**; now only **Keys reissued** comes. Nothing
  to do on upgrade.
- **Speed limits follow the clients of a relayed group**: they were set only on the leading
  server and the clone, so a group forwarded to another member, after a switch or in the
  emergency forward of a split group, had no speed limits. Now the active member gets the limits
  of the group keys and the total limit of the leading server until the clients leave it.
  Nothing to do on upgrade.
- **A new server address no longer takes group keys off the relay**: the keys of a group's
  leading server behind a running relay stayed on the group address only until the server got a
  new **Host**; **Keys after the address change** moved them to the server itself. Nothing to do
  on upgrade.
- **An outage of a slow server or relay could stay open for good**: a reading that waited long
  for a server, while newer readings got answers, kept the answer it started with. Its outage
  then carried an older moment than the next readings looked for: **Server answers again**
  never came, and the server stayed in the open troubles. A failed slow reading also wrote the
  older answer back over the newer one. Now any answer ends every outage of the server or relay,
  and a failed reading keeps the newest answer. An outage left open this way ends at the next
  answer after the upgrade, with one **answers again** notice. Nothing to do on upgrade.
- **The first administrator of an unattended install could not sign in**: the required
  two-factor setup and the required new password sent each other back and forth until the
  browser stopped on too many redirects. The second factor comes first again, the new password
  next. Nothing to do on upgrade.
- **Cloud metadata block on nftables, for IPv6 and on old servers**: with Docker on its native
  nftables backend, which has no `DOCKER-USER`, the rule goes to a table of its own
  (`inet lamnezia_metadata`); the IPv6 metadata address `fd00:ec2::254` is closed too, in
  `ip6tables` or the same table. Every hour the panel closes servers added before the block, or
  closed by an older script, by the operation **Close the cloud metadata service after an import or
  a panel update**, once per script version; servers opened on the card stay open. Nothing to do
  on upgrade.

- **The uplink of a split group no longer bounces between members on a lossy link**: the relay agent
  moves the uplink to another member only after 30 seconds with no check passing through it, and
  tries a member it left again only after `recovery` good checks in a row. A way abroad that drops
  a third of the packets in bursts of a few seconds switched the uplink and sent a "relay switched"
  notification every minute or two.

- **Speed limits after a re-created container or a reboot**: every traffic poll checks that the
  speed script, the `tc` rules and the IFB device are still in an AmneziaWG or WireGuard container
  and applies the limits again when they are gone. A host without the `ifb` module is written to
  the audit journal and shown in **Needs attention**. Nothing to do on upgrade.
- **Troubles of a deleted relay**: removing a relay, or the server it runs on, takes its outage and
  settings mismatch off the list of troubles by the relay's own key; deleting another server whose
  number equals the relay's no longer drops them.
- **Relay load charts**: the **24 hours** / **7 days** switch works without JavaScript, and an
  interval without readings is drawn as a pale "No data" gap instead of a bar of zero, so missing
  data no longer looks like no traffic. Nothing to do on upgrade.
- **Server groups on the portal**: **Servers** on the portal and the bot show a group as one line
  with its name, working while its relay or one of its servers answers; the names of its servers
  are not shown. Nothing to do on upgrade.
- **Snapshot restore and foreign peers**: peers that are not clients of the server — keys living
  on another server and the panel's service peers, such as the relay probe — are taken out of
  `awg0.conf` and `clientsTable` before a snapshot is written back, so their clients no longer
  connect with the traffic not counted. The number of clients on the snapshot card no longer
  counts service peers. Nothing to do on upgrade.
- **Unknown traffic of server groups**: a server that does not answer over SSH now makes the
  traffic of its keys unknown, and a member of a group the traffic of every key of the group,
  even before its first reading; the warning on **Statistics** lists it. A new key on a member
  read before counts from its first byte. Limits apply to the counted traffic and catch up with
  the gap once the server answers; the wiki describes it. Upgrading needs only the migrations.
- **A key issued while a relay installs**: a key of a group saved at the moment the relay
  started counting as installed kept the address of the server until the next relay update;
  the move of the keys now waits for a key being saved and moves it too.
- **Relay agent of a new version**: a panel version with a changed relay agent now
  delivers it to installed relays without a reinstall: the sync updates each relay once after the
  upgrade, and nothing more while the agent and the settings stay the same.
- **Relay update after a busy server**: an update of a relay or of its service peers that found a
  server busy with another operation, such as a settings change of the group, runs again as soon
  as that operation is over instead of waiting for the sync by the minute. One finished operation
  gives one more try at most, and the relay operation never retries itself.
- **Deleting a relay server**: a server with the relay of server groups is no longer deleted from
  the panel, which left the keys of the groups on the address of the relay; the refusal asks to
  remove the relay first, which moves the keys back to the leading servers and takes the service
  peers off the members. Removing the relay of a server that does not answer now works too: the
  container stays on that server, and the keys and service peers are handled as usual.

- **Relay stopped forwarding after the split routing update**: the agent named an nft chain
  `mark`, which is an nft keyword, so the whole rule set failed to load and no group was
  forwarded. The chain is now called `steer`; updating the agent brings the relay back.
- **"Unreachable from the relay" every few minutes**: a group member that answered the relay
  only now and then was told unreachable after each run of failed probes and reachable after each
  answer. Now `member_unreachable` comes once per outage, and the outage ends with
  `member_reachable` only after the member has answered every probe seen for 5 minutes.
- **A panel move stuck after a partial confirmation**: when the new machine went down in the middle
  of the confirmation, the cancel refused and only a retry was left. The move screen now names the
  state and offers **Retry the confirmation** and **Cancel without the new machine**: the latter
  lets this panel accept changes again without touching the new machine and warns that the copy
  there may run as a second panel until it is removed by hand.
- **A relay member that answers the relay but not the clients**: the agent probed a member through
  one long-lived flow, so a filter on the way that dropped new UDP flows let the probe through while
  the clients got nothing, and the panel showed the member as reachable and active. Each probe now
  goes from a new random port. The agent also counts clients that send to the active member without
  an answer: when several do for a few rounds in a row, the group page marks the member **clients get
  no answer** and the relay card notes it. The agent does not switch on it. Press **Update** on the
  relay card to get the new agent.
- **A relay with replaced settings is noticed and repaired**: the panel compared a relay only with
  what it had written itself, so a relay whose config.json someone replaced (another group, other
  members) went unnoticed, and its card showed the foreign group with an empty server list. Every
  reading now compares the groups and members on the relay with the panel's; a difference shows on
  the relay card, and the next sync writes the relay again, starting the container again when a
  port of a group is not published.
- **Title of a "server does not work" request with a topic**: such a request showed as
  "Server Helsinki is slow does not work"; it now shows its topic, the server separately, and keeps
  "Server … does not work" only for the quick report without a topic.
- **`git pull` after running the installer again**: on an existing installation `install.sh` left
  the code on no branch, so `git pull` from the upgrade guide failed. It now keeps a local branch
  tracking `origin/<ref>` (`releases` by default); a tag in `LAMNEZIA_REF` still installs that fixed
  version.
- **Demo data ready for screenshots**: after `seed_demo` the portal shows traffic for the period
  (the plans now start a few days back), the demo chat has a support reply, and tickets and chat
  messages are written in the panel language.
- **The limits turned on the keys of a blocked user**: in a new period or after an extension the
  scheduled limit run turned back on the keys of a user blocked meanwhile; they now stay off.
- **Moderator key quota race**: two keys issued at once from the admin interface could both pass a
  moderator's key quota; the quota is now checked again with the moderator's row locked.
- **A restore cut off right after the container was created was refused**: the container is now
  labelled at `docker run`, so a restore run again removes it even when the worker stopped before
  the files went in.
- **Building the profiles of imported XRay keys failed at the end**: the profiles were saved, but
  the operation was marked failed.
- **A failed service peer made the leading server lag**: when a relay update met the leading server
  busy with another operation (for example a change of the group settings), the leader was marked
  lagging and the relay got a config without the group, so every client lost connection; a group of
  one member could never catch up. A failure on the leading server now fails the relay operation
  and the relay keeps its members; a leading server that does not answer is not marked lagging.
  Only another member that fails lags, as in key changes.
- **The relay did not switch right after a member came back**: before a switch the agent probed
  the candidate a second time within milliseconds, and the member dropped that handshake, so on a
  short link the clients stayed without connection as long as the active member was down. The
  switch now takes the member that answered in the same round of probes. An installed relay gets
  the fixed agent after **Update** on its server card.
- **Relay install or update broke on a busy member** ("log() is only allowed inside a step") when
  another operation held the lock of a member while the service peer was being placed. The member
  is now left lagging for its catch-up with the reason in a step of its own.
- **Outage of a deleted server or relay stayed remembered**: deleting a server or a relay now
  forgets its open `server_down` / `relay_down` trouble.
- **Relay update failed with "Unexpected error" after every step succeeded** when the
  leading server of a group had imported keys: such keys have no profile and now keep their
  address. Saving the relay state is now a step of its own, so an error there is shown on it.
- A key of a server group issued while its relay was being installed kept the address of the
  leading server; it now takes the address the group has when the key is saved.
- **Relay install or update with no member of a group answering** no longer fails with an
  internal error: the service peer of that group is left for the next sync, and the operation log
  says why.

### Security

- **Signed releases for the update from the panel**: the release workflow signs the release
  manifest with an SSH key (`lamnezia-release.txt.sig`), and `lamnezia-deploy release` checks the
  signature against `deploy/update/release-signers` of the running version before it changes
  anything. An unsigned release or one with a wrong signature is refused with the reason on
  **System → Panel update**. The manifest now also names the version.

- **Proxy settings forms without secrets**: the settings page of SOCKS5 no longer puts the current
  password in its field, nor the page of MTProxy and Telemt the additional secrets. An empty field
  keeps them, **Remove the additional secrets** clears the extra secrets, and **Show the current
  value** under the field asks for them, written to the audit log (*Show service password*, *Show
  additional proxy secrets*), as on the server card.
- **Additional MTProxy and Telemt secrets encrypted in operations**: installing a Telegram proxy
  and changing its settings keep the additional secrets encrypted in the operation parameters, as
  the SOCKS5 password, and no longer write them to the audit log. `rotate_encryption_key`
  re-encrypts them, so a retry after the rotation works; operations started earlier are retried
  as before.
- **Additional MTProxy and Telemt secrets encrypted in the database**: the service keeps them in
  an encrypted column instead of its settings, and `rotate_encryption_key` re-encrypts them. A
  migration moves them there, seals the plain ones left in older operations so a retry still
  works, and drops them from older audit records.
- **SOCKS5 password field**: the password field of the SOCKS5 settings is a password input, and a
  rejected form no longer puts the typed password back in the page.
- **Useful material links and private networks**: the weekly link check does not open a link or
  follow a redirect into a private network (`127.0.0.1`, `10.0.0.0/8`, `169.254.169.254` and the
  like), as webhooks; such a link is marked broken. **Settings → Integrations → Notifications to
  private networks** allows it.
- **Reminder to delete install-summary.txt**: while the file of an unattended install still holds
  the first password, **Needs attention** of the administrator asks to delete it. The update agent
  (`lamnezia-summary.path`, `lamnezia-deploy summary`) tells the panel when the file goes away;
  an installation from before this version gets the unit with the next run of `install.sh`.
- **Proxy settings on the error page**: the Django error page (`LAMNEZIA_DEBUG`) and error mails
  hide `TELEGRAM_PROXY`, `GITHUB_PROXY` and other settings with PROXY in the name, as they may
  hold a proxy password.
- **Service secrets on request**: the SOCKS5 password and the `tg://`/`t.me` links of Telegram
  proxies are no longer in the server card page. **Show** asks the panel for them (`no-store`), and
  every look is written to the audit log (*Show service password*, *Show Telegram proxy links*),
  as for SFTP.
- **Webhooks and DNS rebinding**: webhook and Discord sends connect to the address the private
  network check passed, with the Host header and the TLS certificate checked by name, so a name
  that changes its address after the check gets no request. A name that does not resolve is tried
  again later.
- **Secrets of operations, one filter**: every operation that is given a secret (the SOCKS5
  password, the AmneziaWG HeaderProtectionKey, the panel archive password) keeps it out of the
  audit log, the step log and the operation page, also in its encrypted form; the parameters reach
  the audit log through one filter only.

## [1.0.0] - 2026-11-13

The first release: a self-hosted web panel for Amnezia VPN servers, compatible with the Amnezia
app (`clientsTable`, server configs and `vpn://` links are kept in its format).

### Added

- **Servers**: add a VPS over SSH (password or key, stored encrypted), check it, import what the
  Amnezia app installed together with its clients, monitor CPU, memory, disk and containers,
  maintenance mode, VPS term reminders.
- **Protocols**: install, configure, restart, stop and remove AmneziaWG 2.0 and 3.1, legacy
  AmneziaWG, WireGuard, XRay (VLESS Reality), OpenVPN and IPsec from the interface; move
  AmneziaWG 2.0 servers and legacy clients to 3.1; reissue the IPsec certificate for a new IP.
- **Services and proxies**: AmneziaDNS, SFTP, a Tor website, SOCKS5, MTProxy, Telemt and the
  transparent proxy.
- **Keys**: issue, show as a `vpn://` link, QR code or config file, disable, revoke and reissue;
  clients added in the Amnezia app are picked up and differences with the server are shown;
  a subscription link for XRay.
- **Users and plans**: plans with traffic per period, total traffic, key count, access term and
  servers; personal limits; keys turn off at a limit and back on within it; bulk actions.
- **Moderators**: a zone of their own users and servers with quotas.
- **Registration**: by invitation, open, or open with approval; email confirmation and sign-in by
  email link.
- **Traffic and statistics**: per key, user and server, charts, top consumers, inactive keys,
  CSV export and a Prometheus endpoint; XRay speed limits per plan.
- **Client portal**: keys, limits, server status, install guides with links to Amnezia releases,
  a reachability check from the browser, support requests and a live chat; installs as an app.
- **Support and incidents**: inbox for staff, reminders, "server does not work" reports grouped
  into incidents.
- **Telegram and Discord**: users link their accounts and sign in with them; the bots give keys,
  status and guides, open support requests, bring the staff's answers and have staff commands.
- **Notifications**: email, Telegram, Discord and signed webhooks, with per-channel event routing.
- **Payments**: payment services as plugins (`LAMNEZIA_PLUGINS`), orders in the admin interface.
- **Security**: roles, two-factor login for staff, login lockouts, encrypted SSH secrets, audit
  log, no logging of the resources users visit.
- **Operations**: every server change is a background operation with a live log under a server
  lock; backups of the panel and of the server files; releases with ready images, `install.sh`
  and automatic updates from GitHub. Development goes on the `dev` branch, `releases` holds only
  releases, and `install.sh` takes the latest one.
- **Interface** in Russian and English, light, dark and system theme, adaptive layouts.
