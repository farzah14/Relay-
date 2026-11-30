# Relay Desktop

Relay pairs an Android phone with a Linux or Windows computer on the same Wi-Fi or through a hosted internet relay. The computer can share a live screen and give the paired phone permission to use a touchpad and keyboard.

## Install and run on Windows

The Windows preview targets Windows 11 on 64-bit Intel/AMD computers. Open a successful [Build Relay Artifacts run](https://github.com/farzah14/Relay-/actions/workflows/build.yml) and extract `relay-windows-desktop`. It contains `Relay-Desktop-Windows-x64-Setup.exe` and `SHA256SUMS-windows.txt`. The installer is unsigned; organization security policies may block it.

Verify the installer SHA-256 using `Get-FileHash -Algorithm SHA256 .\Relay-Desktop-Windows-x64-Setup.exe` and compare it to `SHA256SUMS-windows.txt`. Run the installer and open **Relay Desktop** from the Start menu. Python is not required. Keep the console and browser dashboard open, pair your Android phone, and approve screen sharing in the browser. Click **Enable controls** separately to let the phone control the active Windows app, which may differ from the shared window. Windows input uses relative touchpad movement; direct position taps are unavailable. Relay runs in view-only mode when opened as administrator. Elevated applications, UAC prompts, and the secure desktop cannot be controlled.

Same-Wi-Fi pairing uses an active physical network adapter, not a VPN or virtual adapter. Windows Firewall may need to allow inbound connections on the trusted private network; Relay does not change firewall rules. If no compatible LAN address is available, use **Over the internet**. If the default browser does not open, the console displays a local recovery URL. Click **Quit Relay** before updating or uninstalling. Uninstall from **Settings → Apps → Installed apps**; relay settings remain in `%LOCALAPPDATA%\Relay Desktop\internet.json`.

To build the installer on Windows x64, install Python 3.12 x64 and Inno Setup 6.3 or newer, then run:

```powershell
python -m pip install -r packaging/desktop-build-requirements.txt
./packaging/build-windows.ps1
```

The installer and checksum are written to `dist/<version>/`. CI builds the Windows artifact but interactive Windows and phone testing is required before release.

## Install and run on Linux

Relay Desktop targets 64-bit Intel/AMD (`x86_64`) Linux distributions with glibc 2.35 or newer.

### Debian, Ubuntu, and Linux Mint (`.deb`)

Install `Relay-Desktop-amd64.deb` using your graphical software installer or `apt`:

```sh
sudo apt install ./Relay-Desktop-amd64.deb
```

Open **Relay Desktop** from the application menu. To remove it:

```sh
sudo apt remove relay-desktop
```

### Portable ZIP and user-local menu install (Ubuntu, Fedora, Arch, Mint)

Extract `Relay-Desktop-Linux-x86_64.zip`. You can run it directly from the extracted folder (`./Relay Desktop` or `./Relay-Desktop`), or install it for your user without root:

```sh
./install.sh
```

This copies the bundle to `${XDG_DATA_HOME:-$HOME/.local/share}/relay-desktop` and registers **Relay Desktop** and its icon in your user application menu so you can delete the extracted download folder. Paths containing spaces and custom `XDG_DATA_HOME` / `XDG_CONFIG_HOME` directories are supported. Run `./install.sh` from a newer release to upgrade in place (the previous install is kept if staging or copying fails).

If the system `relay-desktop` `.deb` package is already installed, remove or update the system package first (`sudo apt remove relay-desktop`) before installing the user-local edition.

To remove the user-local installation while preserving your saved Relay settings in `${XDG_CONFIG_HOME:-$HOME/.config}/relay/`:

```sh
~/.local/share/relay-desktop/install.sh --uninstall
```

Relay opens a local pairing dashboard in your default browser and shows a **Desktop compatibility** status bar (session type, control readiness, and any detected issues) before pairing. If launching the browser automatically fails, Relay prints the local `http://127.0.0.1:<port>/#<token>` recovery URL to the terminal so you can open it manually in Firefox, Chrome, or Chromium. Keep the page open during pairing. On Android, install `Relay-Preview-0.8.0.apk` (or `Relay-pairing.apk` when built from source).

## Desktop requirements and troubleshooting

Relay checks your session type (`XDG_SESSION_TYPE`, falling back to `WAYLAND_DISPLAY` then `DISPLAY`) and probes input capabilities without opening a permission dialog. If remote controls are unavailable, pairing and view-only screen sharing remain usable. Relay never automatically modifies firewall rules or desktop portal configuration.

- **Browser screen sharing vs. remote control:** Screen video comes from your browser (`getDisplayMedia`) and PipeWire/portal capture on Wayland. Remote touchpad and keyboard control is a separate capability (`RemoteDesktop` portal on Wayland, `XTest` on X11). If the browser screen picker fails or is cancelled, remote controls cannot start; if remote control permission is declined or unsupported, live screen viewing continues in view-only mode.
- **Ubuntu (GNOME Wayland):** Requires `xdg-desktop-portal`, `xdg-desktop-portal-gnome`, and `pipewire` (installed by default on standard Ubuntu Desktop). Approve both the browser screen-sharing prompt and the GNOME remote interaction dialog.
- **Fedora (GNOME & KDE Plasma Wayland):** Requires `pipewire` plus `xdg-desktop-portal-gnome` (GNOME) or `xdg-desktop-portal-kde` (KDE Plasma). On Fedora, `firewalld` blocks incoming LAN ports by default (see LAN firewall guidance below).
- **Arch-family (KDE Plasma Wayland & Xfce X11):** On KDE Wayland, install `xdg-desktop-portal`, `xdg-desktop-portal-kde`, and `pipewire`/`wireplumber`. On Xfce X11, ensure the X.Org `XTest` extension is active.
- **Linux Mint (Cinnamon X11):** Uses X11 screen capture and `XTest` for pointer/keyboard control. If `ufw` is enabled, see LAN firewall guidance below.
- **Missing Wayland clipboard portal:** Clipboard access is optional. If the portal does not expose `org.freedesktop.portal.Clipboard`, Relay automatically falls back to typing up to 80 ASCII characters directly.
- **Snap / Flatpak browser sandboxes:** If Firefox or Chromium is strictly sandboxed without working portal access, browser screen sharing may fail with `NotReadableError` or `NotAllowedError`. Test with the distro-packaged browser or verify `xdg-desktop-portal` is running in your user session.

### LAN firewall requirements and internet fallback

For **Same Wi-Fi** pairing, Relay Desktop listens on an ephemeral TCP port on your computer's private IPv4 address (shown as **Computer address** in the dashboard). If your computer's firewall (`firewalld`, `ufw`, or `nftables`) blocks inbound LAN traffic from your phone:

- Either permit incoming TCP connections on your trusted home/LAN network profile (or temporarily test with your firewall rule for the displayed port), **or**
- Switch to the **Over the internet** tab in the dashboard, create an invitation, and connect via the hosted relay without opening any local firewall ports.

## Compact remote keyboard

Relay Desktop and Android Preview 0.8.0 add compact Tab/Delete/navigation buttons and a **More** section with one-tap editing, browser, terminal, and app-switching shortcuts.

## Direct internet connections

Relay 0.7.0 can send video and controls directly using WebRTC after internet pairing. If the network prevents a direct connection, it automatically keeps or restores the existing relay connection. Update both desktop and Android.

## View your laptop screen live

In Relay Desktop 0.7.0, click **Approve and share** when your phone requests pairing. Relay opens the browser screen picker immediately and requests controls automatically once the live screen and a compatible phone are ready. Browser and desktop permission dialogs still need your approval. If you cancel screen selection, the phone stays paired and you can retry with **Share screen**. Choose a screen, window, or tab in the browser's picker. The **Live screen** view on Android updates while sharing. Click **Stop sharing** on the laptop to clear the phone's view.

On Wayland, the browser and desktop need a working screen-sharing portal. For viewing over the internet, use a hosted relay version that already supports live viewing.

For an internet invitation, choose **Over the internet**, then **Create invitation** and **Copy invitation**. Public relays register each laptop automatically. The default relay is hosted on CachyOS; availability depends on the server staying online. **Change relay** supports another WSS address; leave the token empty for automatic registration, or enter a legacy self-hosted token. Paste the invitation into Relay on Android. The hosted relay setup is below.

## Use the phone as a touchpad and keyboard

1. Install Relay Desktop and Android 0.8.0, pair the phone, and start screen sharing. The live connection targets up to 20 frames per second. When acknowledgements slow down, Relay reduces the JPEG size and limits the amount of video waiting for delivery. Either device can still pair with Relay 0.4.0 using the earlier polling mode.
2. Relay Desktop 0.7.0 requests controls automatically after sharing starts. On Wayland, allow remote interaction in the desktop permission dialog and approve it. If automatic setup did not succeed, click **Enable controls** to retry. If permission is declined, you can keep watching the live screen and try granting access again.
3. Open **Touchpad**, then slide to move the cursor or tap to left-click. Use **Right click** or the scroll buttons as needed. Tap **Drag**, then slide on the pad and lift your finger to release.
4. Open **Keyboard** and type to send text live to the focused laptop app. Android 0.7.1 clears the phone’s text field when you press its Enter button or the mobile keyboard’s Enter/Send action. Clearing the local field does not delete text on the laptop. In clipboard mode, this replaces the laptop clipboard and sends the standard paste shortcut to the focused app. If the Wayland clipboard portal is unavailable, Relay can type up to 80 ASCII characters per send with keyboard permission. Enter, Backspace, Esc, and the arrow buttons work immediately when keyboard access is available.
5. Click **Disable controls** to keep viewing with input disabled; Relay will not enable them again automatically during that share. **Stop sharing** and **Disconnect** also revoke input. If drag updates stop reaching the laptop, Relay releases the mouse button after 2.5 seconds.

X11 requires the XTest extension. Wayland requires a desktop that exposes pointer or keyboard devices through the XDG Remote Desktop portal. The clipboard portal is optional. Relay shows the phone which capabilities were granted. Android releases before 0.4.0 can view the live screen and need an update to use controls.

Tap the **Fullscreen** icon on Android to fill the available screen while preserving the laptop image's proportions. Pinch with two fingers to zoom up to 4×, and move both fingers to pan the enlarged image. With controls enabled, tap the shared image to click and hold your finger down to drag. Share the entire monitor on single-monitor X11 to click at the matching point. On Wayland and with other capture sources, swipe the image to move the cursor and tap to click where the cursor is. Tap **⋮** to reveal the toolbar. In portrait, the selected control panel opens below the picture. In landscape, it opens beside the picture. **Back** closes the control panel and then exits fullscreen.

## Run the Linux companion from source

Use Python 3.9 or later and a browser with screen sharing support in your desktop session. On Debian or Ubuntu, install the virtual environment package if needed.

```sh
sudo apt install python3-venv
```

Open a terminal in the extracted Relay folder and run:

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -r companion/requirements.txt
.venv/bin/python companion/browser.py
```

If you already have the companion set up, run the `pip install` command again with the new bundle.

The browser dashboard displays the computer's address, a computer ID, a pairing code, and a QR code.

## Pair an Android phone

1. Open `Relay-Preview-0.8.0.apk` (or `dist/Relay-pairing.apk` if built from source) on an Android 8.0 or later phone. If the previous Relay preview is installed, choose **Update**.
2. Connect your phone and computer to the same Wi-Fi network.
3. Open Relay on the phone and tap **Scan QR code**. Center the QR code and its white border in the camera frame. For manual pairing, copy the address, computer ID, and code from the Relay Desktop dashboard.
4. Click **Approve and share** in Relay Desktop and choose what to share in the browser picker. On Windows, click **Enable controls** separately; on Wayland, approve the desktop permission prompt if shown. Screen viewing works without remote controls.
5. Disconnect from either device to end the session.

The QR code includes the full certificate fingerprint and manual entry uses the displayed computer ID. Pairing codes expire after five minutes. With the phone app in the background, the connection expires after 45 seconds without a heartbeat.

## Pair over the internet

Internet pairing requires a hosted relay. Deploy it on an internet-accessible server or use a relay configured for you. The computer can then connect to the relay from home, while the Android phone connects from mobile data or another Wi-Fi network.

### Public relay on CachyOS with Tailscale Funnel

The public relay runs on CachyOS with Tailscale Funnel. This mode needs no separate domain or router port forwarding. Users need neither Tailscale nor an account, and each session still needs laptop approval.

### Host the relay with a domain (legacy shared-token mode)

1. Point a DNS name you control at a server with Docker Compose and allow inbound TCP ports 80 and 443 on that server. Caddy will provision the HTTPS certificate for the relay.
2. Copy `deploy/relay.env.example` to `deploy/relay.env`. Set `RELAY_DOMAIN` to the DNS name, and generate the registration token with `openssl rand -hex 32`. Enter it as `RELAY_HOST_TOKEN` in the environment file and keep that file private.
3. From the extracted Relay folder on the server, start the relay.

   ```sh
   docker compose --env-file deploy/relay.env -f deploy/compose.yaml up -d --build
   ```

The relay uses a single DNS name and a registration token for companions. Keep the registration token on the server and authorized computers. The Android app receives the separate one-time invitation created by the companion.

### Connect and invite a phone

1. In the Relay Desktop browser dashboard, choose **Over the internet**. If needed, configure the relay address and registration token. Choose **Create invitation**, then **Copy invitation**.
2. Share the full invitation with the intended phone user. On Android, open **Over the internet**, paste the invitation, and tap **Request pairing**.
3. In the dashboard, verify the requesting device name and click **Approve and share**. Either device can disconnect. If the connection ends, create a new invitation.

The invitation can be used once and expires in five minutes. Both devices need internet access. Keep the computer awake and Relay Desktop running.

## Build the Android app from source

Install a JDK, Android SDK Platform 35, and Build Tools 35.0.0. Download the two library JARs and use an Android signing keystore. [ZXing core 3.5.3](https://repo.maven.apache.org/maven2/com/google/zxing/core/3.5.3/core-3.5.3.jar) · [nv-websocket-client 2.14](https://repo.maven.apache.org/maven2/com/neovisionaries/nv-websocket-client/2.14/nv-websocket-client-2.14.jar)

```sh
export ANDROID_HOME=/path/to/android-sdk
export RELAY_ZXING_JAR=/path/to/core-3.5.3.jar
export RELAY_WEBSOCKET_JAR=/path/to/nv-websocket-client-2.14.jar
export RELAY_WEBRTC_AAR=/path/to/android-150.7871.04.aar
export RELAY_KEYSTORE=/path/to/relay-signing.p12
./android/build.sh
```

The APK is written to `dist/Relay-pairing.apk`. Use the keystore from the previous Android release so installed copies can update in place.

## Build the Linux installer and portable ZIP

Release builds run inside a containerized Ubuntu 22.04 (`x86_64`, glibc 2.35) environment using Docker or Podman, audit all bundled ELF binaries for unresolved shared libraries and `GLIBC_>2.35` requirements, and write `Relay-Desktop-amd64.deb`, `Relay-Desktop-Linux-x86_64.zip`, `SHA256SUMS`, and `build-metadata.json` into `dist/<version>/` (also built automatically by `.github/workflows/build.yml` on pushes to `main`):

```sh
./packaging/build-linux.sh
(cd dist/0.8.0 && sha256sum -c SHA256SUMS)
```

For local host development builds (written to `dist/dev/` and marked non-release):

```sh
PYTHON=.venv/bin/python ./packaging/build-linux.sh --host-dev
```

Run the backend, browser, desktop-entry, and isolated X11 checks from the repository root:

```sh
.venv/bin/python -m unittest discover -s companion -v
node web/test-auto-connect.cjs
node web/test-rtc.cjs
.venv/bin/python companion/check_x11_shortcuts.py
desktop-file-validate packaging/relay-desktop.desktop
bash -n packaging/build-linux.sh packaging/install.sh
```

## Verification

- Current automated suite: 53 backend tests (`companion/test_*.py`, covering pairing, streaming, WebRTC signaling, shortcuts, session selection, Wayland/X11 capability probes, view-only fallback, browser launch recovery, and `install.sh` install/upgrade/recovery/uninstall), both Node browser checks (`web/test-auto-connect.cjs`, `web/test-rtc.cjs`), `desktop-file-validate`, and the isolated `Xvfb`/`XTest` check (`companion/check_x11_shortcuts.py`) pass.
- Containerized Ubuntu 22.04 release artifact verification (`ubuntu:22.04`, `debian:13`, Fedora, Arch) and live graphical desktop/browser sessions remain `NOT_RUN` locally where Docker is inactive.
- Historical baseline (0.5.x): Relay 0.5.3 delivered about 20 fps with a changing X11 desktop over local HTTPS and the local internet relay (7.2 fps to 20 fps in a synthetic 24 KB / 120 ms ack-delay run).
- Historical baseline (0.4.0–0.5.1): Android 9/15 runtime tests covered fullscreen/disconnect, pinch zoom, and panning; X.Org 21.1.16 (`Xvfb`) and GNOME Shell 48.7 / GNOME portal 48.0 passed synthetic and D-Bus integration checks.
