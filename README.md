# Relay pairing preview

Relay pairs an installed Android app with a Linux companion on the same Wi-Fi or through a configured internet relay. This build implements pairing, approval on the computer, and disconnect from either device. The [implementation plan](PLAN.md) covers live screen viewing, pointer control, and typing in the following milestones.

## Open the pairing website on Linux

On a 64-bit Intel or AMD Linux laptop, install `Relay-Desktop-amd64.deb` using the graphical software installer on Ubuntu, Debian, or Linux Mint. Open **Relay Desktop** from the app menu. For the portable edition, extract `Relay-Desktop-Linux-x86_64.zip` and open **Relay Desktop** from the extracted folder.

Relay opens a local pairing page in your default browser. Use it to see the QR code, copy the Computer ID, approve a phone, or quit Relay. Keep the page open during pairing. On Android, continue using the Relay APK.

## View your laptop screen live

Update both Relay Desktop and the Android app to the live-view release. Pair as usual, then click **Share screen** on the laptop's Relay page. Choose a screen, window, or tab in the browser's picker. The **Live screen** view on Android updates while sharing. Click **Stop sharing** on the laptop to clear the phone's view.

Screen selection uses the browser's screen-sharing support. On Wayland, the browser and desktop need a working screen-sharing portal. For viewing over the internet, update the hosted relay using the current deployment files and rebuild its container.

For an internet invitation, choose **Over the internet** in the browser. Enter your hosted relay address and its registration token, save the settings, then choose **Create invitation** and **Copy invitation**. Paste the invitation into Relay on Android. The hosted relay setup is below.

## Run the Linux companion from source

Use Python 3.9 or later, Tk, and OpenSSL in your desktop session. On Debian or Ubuntu, install the prerequisites if needed.

```sh
sudo apt install python3-venv python3-tk openssl
```

Open a terminal in the extracted Relay folder and run:

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -r companion/requirements.txt
.venv/bin/python companion/desktop.py
```

If you already have the companion set up, run the `pip install` command again with the new bundle.

The companion displays the computer's address, a computer ID, a pairing code, and a QR code. If the window shows a VPN address or another interface, restart it with `--address` followed by your Wi-Fi IPv4 address. The default port is 8765.

## Pair an Android phone

1. Open `Relay-pairing.apk` on an Android 8.0 or later phone. If the previous Relay preview is installed, choose **Update**.
2. Connect your phone and computer to the same Wi-Fi network.
3. Open Relay on the phone and tap **Scan QR code**. You can also tap **Enter details manually** and copy the address, computer ID, and code from the Linux window.
4. Select **Approve** on Linux. Both devices should show that they are paired.
5. Disconnect from either device to end the session.

The QR code includes the full certificate fingerprint and manual entry uses the displayed computer ID. Pairing codes expire after five minutes. With the phone app in the background, the connection expires after 45 seconds without a heartbeat.

## Pair over the internet

Internet pairing requires a hosted relay. Deploy it on an internet-accessible server or use a relay configured for you. The computer can then connect to the relay from home, while the Android phone connects from mobile data or another Wi-Fi network.

### Host the relay

1. Point a DNS name you control at a server with Docker Compose and allow inbound TCP ports 80 and 443 on that server. Caddy will provision the HTTPS certificate for the relay.
2. Copy `deploy/relay.env.example` to `deploy/relay.env`. Set `RELAY_DOMAIN` to the DNS name, and generate the registration token with `openssl rand -hex 32`. Enter it as `RELAY_HOST_TOKEN` in the environment file and keep that file private.
3. From the extracted Relay folder on the server, start the relay.

   ```sh
   docker compose --env-file deploy/relay.env -f deploy/compose.yaml up -d --build
   ```

The relay uses a single DNS name and a registration token for companions. Keep the registration token on the server and authorized computers. The Android app receives the separate one-time invitation created by the companion.

### Connect and invite a phone

On the Linux computer you want to pair with, start the companion using the relay’s address and registration token.

```bash
export RELAY_URL=wss://relay.example.com
read -rsp 'Relay registration token: ' RELAY_HOST_TOKEN
export RELAY_HOST_TOKEN
printf '\n'
.venv/bin/python companion/desktop.py
```

1. In the Linux companion, choose **Over the internet**, **Create invitation**, then **Copy invitation**.
2. Share the full invitation with the intended phone user. On Android, open **Over the internet**, paste the invitation, and tap **Request pairing**.
3. On Linux, check the requesting device name and choose **Approve**. Either device can disconnect. If the connection ends, create a new invitation.

The invitation can be used once and expires in five minutes. The relay requires an outward internet connection from both devices. Leave the Linux computer awake with the companion running. Saved phones and unattended reconnect are planned separately. [Internet pairing plan](INTERNET-PAIRING-PLAN.md)

## Build the Android app from source

Install a JDK, Android SDK Platform 35, and Build Tools 35.0.0. Download the two library JARs and use an Android signing keystore. [ZXing core 3.5.3](https://repo.maven.apache.org/maven2/com/google/zxing/core/3.5.3/core-3.5.3.jar) · [nv-websocket-client 2.14](https://repo.maven.apache.org/maven2/com/neovisionaries/nv-websocket-client/2.14/nv-websocket-client-2.14.jar)

```sh
export ANDROID_HOME=/path/to/android-sdk
export RELAY_ZXING_JAR=/path/to/core-3.5.3.jar
export RELAY_WEBSOCKET_JAR=/path/to/nv-websocket-client-2.14.jar
export RELAY_KEYSTORE=/path/to/relay-signing.p12
./android/build.sh
```

The APK is written to `dist/Relay-pairing.apk`. Run the Linux pairing tests with:

```sh
python3 -m unittest discover -s companion -v
```
