# Keys

A key is one client (peer) of a protocol on a server. Keys are managed in **Keys** in the admin
interface (`/keys/`, administrators and moderators; a moderator only within their
[zone](Roles-and-access.md)).

## Issuing

**Issue a key**: choose the user, the server and protocol, and a device name. The panel creates the
client keys, adds the peer on the server and records the user in `clientsTable`, so the key is
also visible in the Amnezia app. The page of the operation shows the progress; if it fails,
press **Retry**: the same key is added again, nothing is duplicated. Servers under maintenance
are not offered for new keys.

The client private key is stored encrypted with `LAMNEZIA_ENCRYPTION_KEY`, together with the
server settings needed to show the key later.

### A second protocol

If one protocol gets blocked, a key of another one keeps the user connected; the developers of the
Amnezia app give their users such a pair. **Second protocol** on the issue form adds a VLESS key
to an AWG one or the other way round, on the same server or on another: both keys get the same
owner and device name and are issued by two operations at once. The field is there when the zone
has both an AmneziaWG (AWG 2.0 or legacy) and an XRay instance to issue on; plain WireGuard,
OpenVPN and IPsec do not make a pair. A moderator's quota must have room for both keys.
**Issue a second protocol by default** in [Settings](Configuration.md#panel-settings) picks the
first instance of the other protocol in the field beforehand. The subscription link gives both
keys, see [Subscription link](Portal.md#subscription-link).

## Showing a key

**Show key** gives the `vpn://` link for the Amnezia app, the QR code (a series of codes for
large configs) and a `.conf` file for the AmneziaWG app; an XRay key has a `vless://` link for
other XRay clients instead of the `.conf` (with XHTTP, a warning that the key needs Amnezia 5.0 or
newer), an OpenVPN key has an `.ovpn` file, and an IPsec key has a `.sswan` file for strongSwan on
Android and a `.mobileconfig` profile for iPhone, iPad and Mac. Every look at a key by an administrator
is written to the audit log. **Allow the owner to open it again** resets the first view of the key
for the "show once" policy.

Keys imported from a server were not created by the panel and have no private part: they cannot be
shown, only revoked or re-issued. Imported XRay keys are the exception: the panel knows their UUID,
so the first time such a key is opened it reads the server settings from `server.json` in the
background and the key can be shown a few seconds later; a key in a subscription link joins the
feed on one of the next refreshes. To prepare them all at once, use **Prepare all imported keys**
on the XRay row of the server card: one background operation builds the profiles of every
imported key that has none yet.

The Reality shortId is part of every XRay key. The panel keeps the one it last read from
`server.json`; when the shortId changes on the server (for example the protocol was set up anew in
the Amnezia app), the panel notices it on the next key issue or periodic check and updates the
stored profiles, so the keys shown afterwards carry the new one. The keys already added to the app
keep the old shortId and no longer connect: their owners get the **XRay keys must be imported
again** notification (`short_id_changed`). A subscription link picks the change up by itself.

The subscription link gives the XRay keys as `vless://` links or, for Clash/Mihomo and sing-box
clients, as a profile of their own format (sing-box gets no XHTTP keys); see [Subscription link](Portal.md#subscription-link). The plan may limit the devices that
fetch the link, see [Devices](Portal.md#devices).

## Other actions

- **Disable / Enable** — the peer is taken out of the server config and put back with the same
  address and keys, so the client config keeps working.
- **Revoke** — the peer and its `clientsTable` record are removed; the panel forgets the secrets.
  Until the operation ends the key is *revoking*: it no longer counts towards the limits, and a
  second **Revoke** starts nothing.
- **Reissue** — a new key for the same owner, server and device, made by one `keys.reissue`
  operation; the old key is *revoking* at once. If the new key cannot be made, the old one gets
  its status back.
- **Give to a user** — for keys without an owner (for example imported ones); the owner is also
  written to `clientsTable` on the server.
- **Server address** — if the server has checked
  [other addresses](Servers-and-import.md#other-addresses-of-a-server), the key can send its client
  to one of them: the address goes to the `Endpoint` of the config and to the `hostName` of the
  `vpn://` link. The peer on the server stays as it is, the owner gets the **Keys must be imported
  again** notification, and the change is written to the audit log (`keys.change_address`). A
  reissued key keeps the chosen address. Keys of a server group have no choice.

Every action but the address change is a background operation and appears in **Operations**.

**Disable**, **Enable** and **Revoke** also work on several keys at once: tick them in **Keys**,
choose the action above the table and press **Apply**. Each key gets its own operation, and the
panel opens **Operations**; keys whose status does not allow the action are skipped and counted.
A moderator can tick only the keys of their users.

## Differences with servers

The Amnezia app edits the same files as the panel. Every `LAMNEZIA_RECONCILE_INTERVAL` seconds
(15 minutes by default) and on **Keys → Differences with servers → Check now** the panel reads each
server and compares it with its keys. Reading changes nothing on the server.

| Difference | What happened | Actions |
|---|---|---|
| added outside the panel | a client was added in the Amnezia app or by hand | **Add to the panel** — an ownerless key, like an imported one; **Remove from the server** |
| removed outside the panel | an active key has no client on the server | **Restore on the server** — with the same address, the device keeps working; **Mark as revoked** |
| off in the panel, but on the server | a disabled or revoked key is still on the server | **Remove from the server**; **Mark as active** |

Before acting the panel reads the server again: if the difference is already gone, nothing is
changed; if it has turned into another one, the operation stops and asks to check again. Every
action is recorded in the audit journal.

Sources with differences are shown as cards with a table; those that match the panel share one short
card — a line per server and protocol with a **Check now** button.

When a server leads a group in [split routing](Server-groups.md#split-routing), the clone on the
relay takes its peers from the active keys of the panel, not from the server files. So the peers
"added outside the panel" and "off in the panel, but on the server" are marked "not in the clone":
they are on the server, but their clients do not work through the relay. After **Add to the
panel** or **Mark as active** the relay gets the peer at the next sync.
