# §6. Discovery, Login and Access

[[[discovery-trust-access]]]

> [!NOTE]
> Until 2026-10-16 this file specified a *swarm*: a swarm ID, pairing between nodes by device ID, a propagated
> membership and user registry, and a serve-after-resync gate. Nodes no longer talk to each other, so none of that
> remains ([[appendices.post-mortem#architecture]]). The sections keep their anchors — code and other specs point at
> them — and say what replaced each.

## §6.1 Two separate questions

[[[discovery-trust-access#separate-gates]]]

- **"Where is a node?"** → answered by **discovery** ([[discovery-trust-access#discovery]]), between the agent and the
  nodes on the LAN.
- **"Who is this person, and what may they see?"** → answered by the **web login**
  ([[discovery-trust-access#user-auth]])
  and **access rules** ([[discovery-trust-access#access-control]]), between a browser and the node serving it.

There is no third question. The agent needs no login to its own files — the operating system already lets the user read
and write them — and a node trusts no other node, because it never asks one for anything.

## §6.2 No swarm, no swarm ID

[[[discovery-trust-access#swarm-id]]]

Retired. A swarm ID gated which announcements a node would answer so that two households' identical installs on one
LAN never saw each other. With no node-to-node traffic there is nothing to gate: an agent lists the nodes it discovers
and the user picks the one to use ([[nodes#node-actions]]); a stranger's node in that list is a name the user does not
pick. Two installs on one LAN need no separation beyond their own ports and mDNS names.

## §6.3 Discovery

[[[discovery-trust-access#discovery]]]

**Zeroconf (mDNS/Bonjour)**, between the **agent and the nodes only**. A node advertises itself under a service name
built from its machine and its user, with its port; the agent's node list (the remote serving node and the borrow
target settings) is read from those announcements, or a node is typed in by address. A browser never browses mDNS:
Safari on an iPad cannot. It gets a plain URL, which the agent shows beside *Open remote node*, and the node's CLI
prints — the `.local` name resolves on every platform that has Bonjour. For the agent's own node the URL comes as a QR
code that logs the device in as well ([[discovery-trust-access#user-auth]]).

## §6.4 Node identity and pairing

[[[discovery-trust-access#node-identity-pairing]]]

Retired. Pairing by device ID, mutual TLS between nodes and trust-on-first-use existed for a network of peers; there
are no peers. What remains is the browser's trust in one node's HTTPS certificate when the web pages come: a
self-signed certificate the node makes itself, accepted once per device, which the iPad's video element honors
([[nodes#web-playback]]). The `NodeKey` the access seam carried for an owning node went with the teardown
(#510, [[nodes#access-seam]]).

## §6.5 Membership model

[[[discovery-trust-access#membership-model]]]

Retired. There is no membership: a machine is part of the household's rehuco by mounting the share, and nothing records
that. Users exist per node, by the one-time passwords issued on it ([[discovery-trust-access#user-auth]]).

## §6.6 Registry home

[[[discovery-trust-access#registry-home]]]

Retired. The propagated registry (`.rehusw`: membership, users, hashes, access rules) and the instance registry had to
live somewhere and resync from somewhere; neither exists. The `.rehusw` file is gone from
[[data-model#local-file-trio]]. What a node knows — its users, their sessions, its access rules, its borrow store — is
its own, in its folder under the app folder ([[packaging-deployment#app-folders]]), and is not copied anywhere.

## §6.7 Admin is a web role

[[[discovery-trust-access#admin-portability]]]

The agent holds no identity beyond the OS user running it ([[field-schema#per-user-shared]] names the user's sidecar).
**Admin** is a role on a node's web login, granted when the one-time password is issued
([[discovery-trust-access#user-auth]]): an admin sees every user's jobs and borrows on that node and may return a borrow
for everyone ([[nodes#node-status]], [[borrowing#agent-ui]]). It is per node, like every user: a household member who
is admin on the machine at home is whatever the traveling machine's node says they are there. The open question of a
revocable master identity is void.

## §6.8 User login: a one-time password

[[[discovery-trust-access#user-auth]]]

- [#422: feat(node): web login — a one-time password issued to the agent or from the CLI, the login link, device sessions, the admin role](https://github.com/borco/rehuco/issues/422)
- [#796: feat(agent): Connect a Device… — a QR code of a one-time login link, on the toolbar and in the settings, with a QR expiration slider](https://github.com/borco/rehuco/issues/796)

A browser user logs in to the web pages, and nothing else needs a login:

- **The agent needs none.** It edits files the OS already lets its user read; the username per-user state is filed
  under is the OS login or the Identity page's setting, not a credential ([[field-schema#per-user-shared]]).
- **The web pages do**, by a **one-time password** issued for a username. The node exchanges it, once, for a long-lived
  session of that **device** (a cookie), remembered until it is revoked by the CLI or ends (below). A password already
  used, expired or withdrawn is refused. It is issued in one of two ways:
  - **by the agent, as a QR code.** *Connect a Device…* ([[nodes#node-actions]]) asks the agent's own node for a
    password for the agent's current username, and shows a **login link** that carries it,
    `https://<host>:<port>/login?otp=…`, as a QR code. The device that opens the link is logged in as that user, a
    plain one, never an admin, with nothing typed. The link holds no username, and names the address the node is
    reached at from the network;
  - **by the node's CLI**, for any username: `rehuco-node otp --user <name> [--admin] --minutes <n>` prints one good for
    `n` minutes, typed once into the login page.
- **The QR code's popup** shows the code, the username, the time left (*Expires in 1:42*, or *Does not expire*) and
  *Cancel*. It closes when the password is used, when it expires, or on *Cancel*, which withdraws the password. **QR
  expiration**, on the Local Node page, is a slider from 0 to 10 minutes, 2 at first; at 0 the password never expires,
  and is good until it is used or canceled.
  - **The password is shown as text too** (the owner's word, 2026-12-27), for a device that opened the site without
    being logged in: it is typed on the login page. It is the one the codes carry, so using it either way spends it.
  - **A machine reachable at several addresses gets one code for each** (the owner's design, 2026-12-26), side by side
    and spaced widely enough that a camera reads one at a time, each with its interface's name, address and port under
    it; the user picks which to scan. Localhost gets none, nor does an address the node does not listen on. It stays one
    popup with one username, one time left and one *Cancel*: the codes carry the same one-time password and differ only
    in the address, so scanning one spends them all.

    ```text
    Connect a Device: ioan                          Expires in 1:42

    ▓▓▓▓▓▓▓▓▓▓▓▓                       ▓▓▓▓▓▓▓▓▓▓▓▓
    ▓▓  QR 1  ▓▓                       ▓▓  QR 2  ▓▓
    ▓▓▓▓▓▓▓▓▓▓▓▓                       ▓▓▓▓▓▓▓▓▓▓▓▓
    Ethernet                           Wi-Fi
    192.168.1.103:8348                 10.0.0.12:8348

    Or type this code on the login page:  K7QF-3M9T        [Cancel]
    ```

- **A device logs in again every few days** (the owner's word, 2026-12-25). **Re-authenticate every**, beside *QR
  expiration*, is a slider from 1 to 30 days, 15 at first. A device's session ends that many days after it logged in,
  however much it was used meanwhile; the next page it opens is the login page, and it scans a new code. The node
  checks a session's age against the setting as it is now, so lowering it logs out the devices past the new limit. The
  cookie's own lifetime is only a hint to the browser.
- **The username is the sidecar's name.** What the tutorial page writes — progress, *viewed*, timestamps — goes into
  `<stem>.user-<name>.rehuser` for that name ([[data-model#single-file]]), through the same lock and merge as the
  agent's own writes ([[sync#overview]]). The username of a per-user write comes from the session, never from the
  request. So such a write takes a device's session, sent as a POST: the agent's token names no user and is refused
  there, and the agent writes its own progress to the files itself (the owner's word, 2026-12-27; built in #441,
  [[nodes#web-pages]]).
- **No password store, nothing propagated.** The node keeps only its issued sessions and their roles; there are no
  hashes to protect and no other node to copy them to.
- **The agent's own node asks nothing of it.** The agent that starts the node hands it a machine-local token for that
  session, so working through one's own machine's node — *Open local node* — asks for nothing; any other machine's
  node takes the login above.

**As implemented (#422, #440)**, in the node; the QR code and the two sliders are below (#796), the home page is in
[[nodes#web-pages]]:

- **Passwords and sessions are in `node/logins.db`**, SQLite, as SHA-256 hashes only. The running node and the CLI share
  it, so a password printed is good at once, and a session ended is refused at the device's next request.
- **The agent asks over HTTPS, with its token**: `POST /otp` with `username` and `lifetime_seconds` (0 to 600, 0 for no
  end) answers `id` and `otp`; `GET /otp/<id>` answers its `state`, one of `pending`, `used`, `expired` and
  `withdrawn`; `DELETE /otp/<id>` withdraws it and answers the state it is left in, `used` when a device was faster. No
  session may make these requests, an admin's included.
- **A login link's password ends with the node's run** (the owner's word, 2026-12-26): the popup that showed it is gone
  with it, so one that never expires is not left behind. The CLI's passwords outlive a restart.
- **A password can be typed**, a link's as well as the CLI's: eight letters and digits, as `K7QF-3M9T`, with no I, L, O
  or U. Case, the dash and spaces do not matter, `O` reads as 0 and `I` and `L` as 1. There is no lockout: 40 random
  bits outlast any guessing.
- **`rehuco-node sessions`** lists the devices logged in, by number, and **`rehuco-node logout`** ends the sessions of a
  number, of `--user <name>` however it is spelled, or `--all`.
- **Each login is logged** at info level in the node's log (#796): the user, the session's number and the password it
  used up, which is good for nothing by then. A refused password is not logged, as it may still be good, and a session's
  token never is.
- **A browser has one session** (#796): logging in again, as the same user or another, ends the one it had, so it is
  counted and listed once. Two browsers on one device have two.
- **The login page** (#440) is `/login`: one field for a password, sent as a POST. A refused one shows the page again,
  saying so. A device with a session goes straight to `/`.
- **`GET /login?otp=…`** does what the page's form does: it sets the cookie and redirects to `/`, so the address left in
  the browser holds no password. The cookie is `rehuco_session_<port>`, since a browser shares cookies between the ports
  of one host; it is kept for 30 days, out of reach of scripts, and sent over HTTPS only. A page a browser opens with no
  session, or with one that ended, redirects to `/login`; any other request is `401`.
- **Re-authenticate every** is read at each request from `node/reauthenticate_days` in the agent's settings file, 15
  while it is not there. A session past it is refused, not deleted: raising the setting lets it in again.
- **`public` is refused as a username**, being the scope shared by everyone ([[field-schema#per-user-shared]]). Two
  names that fold alike are not told apart yet, and share their files.
- **Not built**: the short-lived signed URL for a player that sends no cookie, such as VLC. It comes with the first page
  that needs it.

**As implemented (#796)**, in the agent:

- ***Connect a Device…* is enabled** while the node runs and listens on an address other than localhost, so a network
  the firewall keeps out leaves it disabled. The toolbar's button and the Local Node page's are one action.
- **The popup blocks the whole application**, so there is one at a time. *Cancel*, Esc and the window's own close
  withdraw the password, and one that could not be withdrawn is an error on the window's banner, since it may still log
  a device in.
- **It follows the node**: changed addresses redraw the codes, a node that stops closes the popup, and one left with
  localhost alone closes it and has the password withdrawn.
- **While it is open, and only then**, the agent asks each second what became of the password. A question the node does
  not answer is asked again.
- **The agent trusts the node's own certificate file and no other**, so its token goes to that node alone.
- **Both sliders are staged** like the page's other settings, and the popup uses the saved expiration.

## §6.9 Guests and sharing with others

[[[discovery-trust-access#cross-swarm-sharing]]]

- **A guest** is an ordinary web user: an OTP issued for a name with view-only rules, on a device that becomes a browser
  of this node and nothing more.
- **Sharing content** with someone who runs their own rehuco is a copy: the resource's files and `.rehu`, **stripped of
  every `.rehuser` sidecar, `.lock` and `.borrow`**, which are this household's own bookkeeping. The UUID stays
  (harmless, occasionally useful for a later compare). There is no federation of any kind.

## §6.10 Access control

[[[discovery-trust-access#access-control]]]

Access rules say which **web users** may see which resources. They are the node's own configuration, authored by an
admin on that node's machine, and apply to what that node serves; the files themselves are governed by the share's
permissions, which rehuco neither sets nor overrides.

**Enforcement is at the node, never in the browser.** The web client is a dumb browser
([[borrowing#vacation-topology]]), so the only trustworthy filter is the node answering the request: it knows who the
user is (the session), holds the rules, and **filters the catalog before sending anything back**. The user never
receives a full list with disallowed items merely hidden.

**Grant types** (per [[requirements#overview]]): full access, per-resource, or by-tag. Tag-based grants are **evaluated
dynamically at query time**, not expanded into a static list — a resource retagged later enters or leaves the user's
view with no grant edit.

**The agent is not access-controlled.** Opening a file the OS lets the user read is never gated
([[nodes#local-vs-swarm]]).

## §6.11 Serve-after-resync

[[[discovery-trust-access#serve-after-resync]]]

Retired. The gate kept a node from serving on access rules it might have missed while offline; rules are now the
node's own and never change behind its back. A node serves as soon as it runs.

**What stays of its accepted limitation:** a copy in hand cannot be revoked. A resource borrowed onto a machine stays on
that machine until returned, whatever an admin decides at home meanwhile — the fundamental property of any system that
permits offline use, and an explicit non-goal to defend against at household scale. A borrow is visible to every
agent through its `.borrow` record, and an admin may return it for everyone the next time the machine is reachable
([[borrowing#recording-borrows]]).

## §6.12 Bringing a node up, and what can be configured from where

[[[discovery-trust-access#remote-admin]]]

- **The local node is a checkbox and a network choice** on *Settings* > *Local Node*. *Run the local node while
  rehuco is running*, on by default, is also a toggle on the main toolbar ([[nodes#node-actions]]); the agent starts and
  stops the node ([[nodes#two-roles]]). *Open local node* is always present. Beneath the checkbox, **Serve web pages**,
  on by default, says whether the node opens a port at all: off, it runs and listens nowhere, and nothing about the
  firewall is checked or asked. Under it, **Listen on** (the owner's design, 2026-12-25) says where the node listens:

  ```text
  [x] Run the local node while rehuco is running      Local Node: Running, 2 web clients
  [x] Serve web pages
      Listen on:
      (*) Localhost (127.0.0.1)
      ( ) Ethernet (192.168.1.103)
      ( ) All (every address of this machine)
      ( ) [ 192.168.1.103, 10.0.0.0/24       ]
      Port:      [ 8348 ]
      Firewall:  [Add rule] [Remove rule] [Verify rule]
      Certificate: created 2026-12-25 14:02, expires 2028-12-24 (in 2 years)
                   [Inspect...] [Recreate...] [Delete]
      [Connect a Device...]   QR expiration:         0 --|------- 10 min
                              Re-authenticate every: 1 ----|---- 30 days
  Local Node: Running, 2 web clients (pid 1234), at https://192.168.1.103:8348
  ```

  Each address on the status line is a link that opens in the default browser; a node that serves nothing shows none.
  Until there are pages it opens `/status`. A browser refuses a few ports outright, 6000 among them, though the node can
  listen on them.

  - **Localhost**, the default, serves this machine alone. Any other choice is **network access on**, and is what opens
    the firewall ([[discovery-trust-access#node-port-firewall]]).
  - **One entry for each network this machine is on**, named by its interface, with its address there, read by the
    agent. The choice is kept as the network, not the address, so an address the router changes does not lose it.
  - **All** is every address this machine has. Whatever is chosen, the node listens on localhost and on each chosen
    address one by one, never on `0.0.0.0`; only IPv4 is supported. On Windows an address on a network that is not
    Private is left out, and the status says so.
  - **The last entry is typed**: addresses and subnets, separated by commas. A subnet stands for this machine's
    addresses in it: the choice says where the node listens, not which clients it answers. Text that is neither an
    address nor a subnet is refused, with the reason under the field.
  - **A choice this machine has no address for**, off that network at the moment, leaves the node on localhost, and its
    status says so.
- **The certificate is shown and managed here**: when it was made, when it ends and how long that is from now.
  *Inspect…* shows whom it is issued to, the names and addresses it is good for, its SHA-256 fingerprint and its file.
  *Recreate…* asks how long the new one lasts: 90 days, 1 year, 2 years (the default) or 825 days, the most Apple's rule
  for TLS server certificates allows. *Delete* is offered only while the node is not running; its next start makes a new
  one. Both say first that every device will warn again. The node makes the first one by itself, for 2 years, and
  replaces one by itself only when it is near its end or does not name an address the node listens on, the new one
  lasting as long as the old.
- **Another machine's node is configured on that machine**, by the agent running there. There is no remote
  configuration of nodes: anything that names a program or a script to run (the ffprobe path, the VLC path, scraper
  scripts), folder locations, the borrow store, the users and their rules are that machine's own, and configuring them
  from elsewhere would be remote code execution.
- **Nothing is exposed by surprise.** A fresh install listens on localhost only. The node listens on the network only
  once one is chosen and the firewall lets it in ([[discovery-trust-access#node-port-firewall]]), and there it answers a
  device without a session with nothing but the login page and its status ([[discovery-trust-access#user-auth]]).
- **The borrow store lives where the node's machine says.** A folder of that machine's choosing, never the app's own
  folder ([[packaging-deployment#app-folders]]), since one borrow can be many gigabytes ([[borrowing#agent-ui]]).

## §6.13 The node's port and the firewall

[[[discovery-trust-access#node-port-firewall]]]

- [#418: spike: a FastAPI + HTMX + Pico follow-mode page](https://github.com/borco/rehuco/issues/418)
- [#515: feat(node): an HTTPS skeleton over the mount — FastAPI app, the agent's local token, the port and firewall rule, the client count](https://github.com/borco/rehuco/issues/515)

**The port is fixed and configurable, never picked.** A browser keys a bookmark, a home-screen web app, its
`localStorage` and a certificate exception by scheme, host and port ([[nodes#web-pages]]), so a port that moved between
runs would break each of them without a word. The node's port is a setting of the user's on that machine, 8348 by
default; a second user on the box sets another once ([[nodes#two-roles]]). A port in use is an error the node reports
in its status, never a reason to move to a free one, which would leave the browsers and the firewall rule behind. The
`.local` name keeps the URL stable across a changed address; the port is what the user keeps stable.

**Opening the firewall takes the administrator once, and the agent asks for it itself.** Choosing a network is not
enough on Windows: listening there only opens the node's own end, and Windows drops every connection from another
device until an *Allow* rule exists, which a program running as the user cannot write. Measured on Windows (#418):
every way of adding an inbound rule, by program or by port, through `New-NetFirewallRule` or `netsh`, is refused
without elevation. The prompt Windows shows when a program first listens is no better: it writes a rule for the program
on every port, and a canceled prompt leaves a *Block* rule behind that outranks any later *Allow*, with no further
prompt. So the agent never lets that prompt appear, and the rule follows *Listen on*
([[discovery-trust-access#remote-admin]]), not the node:

- **The rule wanted** is an enabled *Allow*, inbound, for the agent's own executable *and* the node's port over TCP, on
  the Private profile, from the local subnet only. A *Block* for that executable on the same profile counts as missing,
  since it would win; adding the rule removes it, in the same elevated step, and the agent's prompt says so first.
  Reading the rules needs no elevation. A device reaching the machine through a VPN is outside the local subnet, and is
  kept out.
- **Choosing a network the first time adds it**: the agent's own prompt says what the node is for, the port, and that
  only private networks and the local subnet are opened; accepting runs the one elevated step, the system's UAC prompt,
  which writes the rule under one named group. A node on localhost never checks or asks, so the default start of a fresh
  install opens nothing and shows no prompt.
- **A start with network access on verifies it**, and a rule found missing — removed by hand, or never accepted —
  brings the same prompt back. Declining leaves the node on localhost, serving this machine, its status saying it is
  not reachable from the network.
- **Three buttons under the network choice**: *Add rule* and *Remove rule*, each one elevated step, and *Verify rule*,
  which needs none and says whether the rule is there, enabled and matching, and whether a *Block* overrides it. A port
  change asks for the new rule, which replaces the old one.
- **Windows' permission prompt shows what will run.** The elevated PowerShell is given the commands as readable text,
  never encoded, so the prompt's details hold the rule itself. The uninstaller's question also has them under
  *Show Details…*.
- **The uninstaller asks** whether to remove the rule, *No* by default, since the same script runs for an update. It
  asks only when there is a rule, and never in a silent uninstall.
- **A Public network stays closed.** On a network Windows calls Public the Private rule does not apply, and the status
  says so rather than widening the rule.

The check and the prompt are Windows'. macOS's application firewall and Linux's `ufw` are off unless the user turned
them on, and are theirs to manage.
