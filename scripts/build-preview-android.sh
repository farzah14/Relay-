#!/usr/bin/env bash
# Separate install identity; keep its unique signing key private and stable.
set -euo pipefail
project=$(cd "$(dirname "$0")/.." && pwd)
cache="${XDG_CACHE_HOME:-$HOME/.cache}/relay-android-build"
state="${XDG_DATA_HOME:-$HOME/.local/share}/relay-preview-signing"
install -d -m 700 "$state"
chmod 700 "$state"
umask 077
exec 9>"$state/build.lock"
flock 9
export RELAY_SIGNING_KEY="$state/preview.pk8"
export RELAY_SIGNING_CERT="$state/preview-cert.pem"
if [[ ! -e $RELAY_SIGNING_KEY && ! -e $RELAY_SIGNING_CERT ]]; then
    work=$(mktemp -d "$state/generate.XXXXXX")
    trap 'rm -rf "$work"' EXIT
    (
        umask 077
        openssl req -x509 -newkey rsa:3072 -nodes -sha256 -days 3650 \
            -subj '/CN=Relay Preview/' -keyout "$work/private.pem" -out "$work/cert.pem" 2>/dev/null
        openssl pkcs8 -topk8 -inform PEM -outform DER -in "$work/private.pem" -nocrypt -out "$work/private.pk8"
        install -m 600 "$work/private.pk8" "$RELAY_SIGNING_KEY"
        install -m 600 "$work/cert.pem" "$RELAY_SIGNING_CERT"
    )
elif [[ ! -f $RELAY_SIGNING_KEY || ! -f $RELAY_SIGNING_CERT ]]; then
    echo 'Preview signing files incomplete; restore the matching key and certificate. Nothing was replaced.' >&2
    exit 1
fi
chmod 600 "$RELAY_SIGNING_KEY" "$RELAY_SIGNING_CERT"
export ANDROID_HOME="${ANDROID_HOME:-$HOME/.local/share/reads-toolchain/android-sdk}"
java_bin="${JAVA_HOME:-$HOME/.local/share/reads-toolchain/java17}/bin"
[[ -x "$java_bin/java" ]] && export PATH="$java_bin:$PATH"
export ANDROID_BUILD_TOOLS="${ANDROID_BUILD_TOOLS:-$ANDROID_HOME/build-tools/36.0.0}"
export RELAY_ZXING_JAR="$cache/core-3.5.3.jar"
export RELAY_WEBSOCKET_JAR="$cache/nv-websocket-client-2.14.jar"
export RELAY_WEBRTC_AAR="$cache/webrtc-150.7871.04.aar"
for dependency in "$RELAY_ZXING_JAR" "$RELAY_WEBSOCKET_JAR" "$RELAY_WEBRTC_AAR"; do
    [[ -f $dependency ]] || { echo 'Android dependencies missing from build cache.' >&2; exit 1; }
done
unset RELAY_KEYSTORE RELAY_STORE_PASS
export RELAY_PREVIEW=1
bash "$project/android/build.sh" "$project/dist/0.8.0/Relay-Preview-0.8.0.apk"
install -m 644 "$project/dist/0.8.0/Relay-Preview-0.8.0.apk" "$HOME/Pictures/Relay-Preview-0.8.0.apk"
printf 'Preview APK: %s\n' "$HOME/Pictures/Relay-Preview-0.8.0.apk"
