# Public relay on CachyOS

The relay is deployed at `wss://cachyos-x8664.tail7c3342.ts.net:8443`.
The service runs as the `farzah` systemd user on CachyOS, with lingering enabled
for startup without an interactive login. The existing Funnel on port 443 was
preserved; only 8443 was added.

Verified on 2026-11-29: user service active/enabled, local health, both public
Funnel IPv4 health endpoints, and an end-to-end test forcing the public IP
rather than tailnet DNS. That test covered WSS registration, fingerprint-verified
inner TLS, pending approval, approved pairing, synthetic JPEG frame delivery,
and disconnect. Physical Android screen capture/input acceptance and capacity
benchmarking remain unverified. The relay and each user's laptop must stay online
and awake. Funnel imposes bandwidth limits.

## Use Relay

Install Linux companion 0.6.0 and use the existing Android 0.5.4 app.
Choose **Over the internet** on Linux, create/copy an invitation, paste it into
Android, and approve on Linux. Start screen sharing and enable controls separately.
Users need neither Tailscale nor a Relay account. No shared registration token
is required. Android source changes were unnecessary because enrollment happens
on the companion and the invitation protocol remains compatible.

The locally built beta Linux packages require glibc 2.43 or later. Rebuild on
Ubuntu 22.04, as described in the main README, for an older glibc baseline.

## Install or update the server

Extract the server bundle on CachyOS and run as the Tailscale operator:

```sh
bash deploy/install-public-user.sh
```

Requires Python with venv/pip, systemd user lingering, an authenticated Tailscale
daemon with the current user configured as operator, MagicDNS, HTTPS, and Funnel
permission. The installer reuses an existing Relay Funnel mapping or chooses
8443, then 10000. It preserves other services. If port 10000 is selected, update
`DEFAULT_RELAY` in `companion/internet.py` and rebuild before distributing clients.
For testing, Change relay accepts the WSS address with an empty token.
`RELAY_PUBLIC_URL` changes the initial default when no saved configuration exists.

The optional root-managed alternative is `sudo bash deploy/install-public.sh`.
Do not run both service variants on the same port. That alternative uses
`/opt/relay`, `/var/lib/relay`, and a system-level service instead of user paths.
If Funnel asks for tailnet approval, complete that setup and rerun the displayed
Funnel command; the service is already installed.

The backend binds only localhost:8766. Never publish the companion's dashboard
or LAN pairing port. Funnel terminates outer HTTPS; the existing pinned inner
TLS tunnel still encrypts screen and input between Android and the companion.

## Credentials and limits

Each laptop receives a random credential. SQLite holds only its SHA-256 hash.
The companion stores its credential in `$XDG_CONFIG_HOME/relay/internet.json`
(or `~/.config/relay/internet.json`) with mode 0600. Damaged saved settings need
explicit setup through Change relay. Revoked credentials are not automatically
replaced. No account recovery or remembered-phone access is implemented.

Defaults: 5 simultaneous rooms, one per credential, 5 registration attempts per
IP/hour, 100 globally/hour, five-minute invitations, 30-minute sessions, and
512 MiB combined tunnel traffic per session. Registration quotas are in memory
and reset on restart. Anonymous registration cannot stop someone creating a new
installation; these are beta resource limits, not verified user identities.
Only enable `--trusted-proxy` with a loopback-bound Funnel backend. Other proxies
must replace X-Forwarded-For before that option is safe.

## Operations (current user deployment)

```sh
systemctl --user status relay-public
journalctl --user -u relay-public -n 50
curl --fail http://127.0.0.1:8766/healthz
~/.local/share/relay-public/.venv/bin/python ~/.local/share/relay-public/relay_service.py \
  --database ~/.local/state/relay-public/devices.sqlite3 --revoke-device DEVICE_ID
```

Device IDs can be listed locally without exposing tokens:

```sh
~/.local/share/relay-public/.venv/bin/python -c \
  'import sqlite3,pathlib; print(sqlite3.connect(pathlib.Path.home()/".local/state/relay-public/devices.sqlite3").execute("SELECT id, revoked FROM devices").fetchall())'
```

Revocation closes existing sessions through a one-second polling watcher. Back
up the private database while the service is stopped. Never log invitations or
credentials. Rollback: stop/disable `relay-public` with `systemctl --user`, then
run `tailscale funnel --https=8443 off`. Never reset the whole Funnel configuration
on a shared host.

## Remaining acceptance

Use a physical Android phone on mobile data and a companion on another network,
with Tailscale disabled on both clients. Verify real screen sharing, controls,
disconnect, expiry, network loss, revocation, and server reboot. Measure practical
concurrency before advertising capacity; five rooms is a configured ceiling.
