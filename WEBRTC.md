# Direct connections in Relay 0.7.0

Update both the Linux companion and Android app to 0.7.0. Internet invitations,
laptop approval, screen selection, and desktop input permission remain required.
No client needs Tailscale or an account. The CachyOS public relay is unchanged.

After sharing starts, Relay continues showing relay video while negotiating a
direct browser-to-Android WebRTC connection. The dashboard shows **Direct
connection** after Android receives video and its control channel is ready.
Video then uses WebRTC and legacy video encoding is paused. The encrypted relay
connection remains open for signaling, session state, and fallback.

If direct negotiation fails after eight seconds, or an established connection
is disconnected for three seconds, Relay returns to **Relay connection** without
pairing again. Screen capture stays open. A new sharing session permits a new
direct attempt; failed attempts are not retried endlessly in one share.

STUN uses `stun:stun.l.google.com:19302`. There is no TURN service in this version.
Networks that prevent direct communication will keep using the existing relay;
that path can still have noticeably higher latency. Same Wi-Fi mode and older
clients continue using the existing H.264/JPEG transport.

## Controls and safety

Offer/answer and ICE candidates travel inside the existing fingerprint-verified
TLS pairing tunnel. They are scoped to one live share and negotiation ID, with
bounded message sizes and queues. They are not written to logs. Direct video is
protected by WebRTC DTLS-SRTP, and the DataChannel is reliable and ordered.

Direct controls still require the current input grant and foreground phone
session. Input batches are numbered, validated by the companion, and acknowledged
after execution. Uncertain clicks and text are never replayed over the fallback
path. Transport changes release held inputs. Stop sharing, disconnect, desktop
permission revocation, and putting Android in the background stop direct access.

## Build

The Android build uses `io.github.webrtc-sdk:android:150.7871.04` from Maven Central,
pinned to SHA-256
`1872dda4e3bf7d6ea6f7c6e11861332081c57081a1e62fc82fab72415c69c84c`.
Set `RELAY_WEBRTC_AAR` alongside the existing ZXing/WebSocket JAR paths. The shell
builder extracts classes and packages all four native ABIs from the AAR. Android
8.0 remains the minimum supported version. Keep the original release signing key.

On this development laptop, `scripts/build-local-android.sh` downloads dependencies
into the build cache, prompts privately for the keystore password, and produces
`dist/0.8.0/Relay-pairing.apk` and `~/Pictures/Relay-pairing-0.8.0.apk`. Its default SDK
location is `~/.local/share/reads-toolchain/android-sdk`; override `ANDROID_HOME`,
`ANDROID_BUILD_TOOLS`, and `JAVA_HOME` on other systems. Do not distribute test-key
APKs as updates to existing installations.

## Relay Preview (separate installation)

When the original APK keystore password is unavailable, run
`scripts/build-preview-android.sh`. It produces **Relay Preview 0.8.0** with package
`com.relaydesktop.remote.preview`, installs no phone apps automatically, and copies
`Relay-Preview-0.8.0.apk` into Pictures. The original Relay package and data are
separate. Pair Preview normally with desktop 0.7.0; only one phone session can be
active on a companion at a time.

Preview uses its own persistent signing key at
`~/.local/share/relay-preview-signing/preview.pk8` and certificate
`preview-cert.pem`. The directory is mode 0700 and the files are mode 0600. The
private key is protected by filesystem permissions rather than a keystore
password. Keep both files private and preserve them for future Preview updates.
They are outside the repository and must not be committed or shared with the APK.
The builder reuses these files and refuses to overwrite an incomplete key pair.
The original `relay-signing.p12` is not modified.

Preview verification: both original Relay and Preview installed together on the
read-only API 36 emulator, and Preview launched successfully. Rebuilding reused
the same Preview certificate. The original APK SHA-256 remained unchanged.

## Verified development results

On 2026-11-30, a native Android API 36 emulator paired through the public CachyOS
Funnel and received moving canvas video directly from Chromium. Browser statistics
confirmed an established WebRTC peer and encoded RTP video. Native DataChannel
input reached the companion's test input backend and received status 200.
Closing the direct channel restored relay mode. The emulator ran without Tailscale;
the input backend and capture were synthetic, so these checks do not prove GNOME
portal behavior or physical-phone mobile-data latency. The read-only emulator was
closed after testing. No test-key APK was distributed as a release update.

The backend suite has 37 passing tests; both Node regression checks pass. A build
alone is not accepted as evidence of direct operation. Physical-phone performance
and same-network versus mobile-data benchmarks remain manual acceptance items.

## Verification

```sh
.venv/bin/python -m unittest discover -s companion -v
node web/test-auto-connect.cjs
node web/test-rtc.cjs
```

Automated checks cover session binding, stale signaling, bounded queues, DTLS
fingerprint presence, grant/foreground checks, input replay rejection, timeout,
fallback, and compatibility with the old flow. Native/runtime and performance
results must be reported separately from compilation and these checks.

For manual acceptance, use a phone on mobile data and a laptop on another network,
with Tailscale off on both clients. Check the Direct/Relay status, moving screen,
keyboard/touchpad, fullscreen, zoom, backgrounding, Disable controls, and Stop
sharing. Compare two minutes of the same activity and at least 100 input samples
on each path. A test that stays on Relay does not prove direct performance. FPS,
input acknowledgement RTT, and input-to-visible-screen delay are different metrics.

## Android 0.7.1: clear typing after Enter

Text remains visible while typing. The app Enter button, hardware/soft Enter key,
IME newline commit, and mobile Send/Done action submit Enter to the laptop and
clear only the phone buffer. The next message starts fresh without Backspace
events for the previous message. A rejected Enter queue retains the local draft.
Desktop 0.7.0 remains compatible; no server changes are needed.

Update Preview with `scripts/build-preview-android.sh`; output is
`~/Pictures/Relay-Preview-0.7.1.apk`, signed with the same Preview identity.
An emulator-only instrumentation regression check is available through
`scripts/test-android-keyboard.sh` after installing this APK on a disposable
emulator. It does not connect to or type into a real laptop application.

API 36 instrumentation verified all Enter paths, one Enter per event, no remote
Backspace during clearing, a fresh next message, and retaining the draft when
the outgoing queue rejects Enter. Preview 0.7.1 has the same certificate as 0.7.0.
