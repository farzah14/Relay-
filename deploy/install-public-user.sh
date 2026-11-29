#!/usr/bin/env bash
# Run as the Tailscale operator; requires systemd user lingering for boot startup.
set -euo pipefail
[[ $EUID -ne 0 ]] || { echo 'Run as your regular user.' >&2; exit 1; }
[[ $(loginctl show-user "$USER" -p Linger --value) == yes ]] || { echo 'Enable user lingering before installing.' >&2; exit 1; }
project=$(cd "$(dirname "$0")/.." && pwd)
command -v tailscale >/dev/null
command -v python3 >/dev/null
if [[ -n $(ss -H -ltn 'sport = :8766') ]] && ! systemctl --user is-active --quiet relay-public.service; then
    echo 'Port 8766 is occupied by another service; nothing was changed.' >&2
    exit 1
fi
# Select an unused public port. Never reset or overwrite existing Funnel/Serve routes.
status=$(tailscale serve status --json)
port=$(python3 -c 'import json,sys
c=json.loads(sys.argv[1] or "{}")
web=c.get("Web", {})
for hostport, entry in web.items():
 port=hostport.rsplit(":",1)[-1]
 if port in ("8443", "10000") and c.get("AllowFunnel", {}).get(hostport) and entry.get("Handlers", {}).get("/", {}).get("Proxy") == "http://127.0.0.1:8766":
  print(port)
  break
else:
 used=set(c.get("TCP", {})) | {key.rsplit(":",1)[-1] for key in web}
 print(next((port for port in ("8443", "10000") if port not in used), ""))' "$status")
[[ -n $port ]] || { echo 'Both 8443 and 10000 are occupied; existing services were preserved.' >&2; exit 1; }
target="$HOME/.local/share/relay-public"
install -d -m 700 "$target" "$HOME/.local/state/relay-public"
install -d -m 755 "$HOME/.config/systemd/user"
install -m 644 "$project/relay_service.py" "$target/relay_service.py"
python3 -m venv "$target/.venv"
wheel="$project/deploy/websockets-15.0.1-py3-none-any.whl"
python3 -c 'import hashlib,sys; assert hashlib.sha256(open(sys.argv[1],"rb").read()).hexdigest()=="f7a866fbc1e97b5c617ee4116daaa09b722101d4a3c170c787450ba409f9736f"' "$wheel"
"$target/.venv"/bin/pip install --no-index --no-deps "$wheel"
install -m 644 "$project/deploy/relay-public-user.service" "$HOME/.config/systemd/user/relay-public.service"
systemctl --user daemon-reload
systemctl --user enable --now relay-public.service
systemctl --user restart relay-public.service
python3 -c 'import time,urllib.request
for attempt in range(20):
 try:
  assert urllib.request.urlopen("http://127.0.0.1:8766/healthz",timeout=1).read()==b"ok\n"
  break
 except OSError:
  time.sleep(.5)
else: raise SystemExit("Relay health check failed; Funnel was not changed")'
tailscale funnel --bg --https="$port" http://127.0.0.1:8766
tailscale funnel status
printf 'Use the wss:// equivalent of the displayed HTTPS address in Relay. Selected port: %s\n' "$port"
