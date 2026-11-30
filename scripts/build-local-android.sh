#!/usr/bin/env bash
# Build an update using the existing signing key; never persist the password.
set -euo pipefail
project=$(cd "$(dirname "$0")/.." && pwd)
cache="${XDG_CACHE_HOME:-$HOME/.cache}/relay-android-build"
mkdir -p "$cache"
export ANDROID_HOME="${ANDROID_HOME:-$HOME/.local/share/reads-toolchain/android-sdk}"
java_bin="${JAVA_HOME:-$HOME/.local/share/reads-toolchain/java17}/bin"
[[ -x "$java_bin/java" ]] && export PATH="$java_bin:$PATH"
export ANDROID_BUILD_TOOLS="${ANDROID_BUILD_TOOLS:-$ANDROID_HOME/build-tools/36.0.0}"
export RELAY_ZXING_JAR="$cache/core-3.5.3.jar"
export RELAY_WEBSOCKET_JAR="$cache/nv-websocket-client-2.14.jar"
export RELAY_WEBRTC_AAR="$cache/webrtc-150.7871.04.aar"
export RELAY_KEYSTORE="${RELAY_KEYSTORE:-$project/relay-signing.p12}"
if [[ ! -f $RELAY_KEYSTORE ]]; then
    printf 'Keystore tidak ditemukan: %s\n' "$RELAY_KEYSTORE" >&2
    exit 1
fi
printf 'Keystore: %s\n' "$RELAY_KEYSTORE"
read -rsp 'Password keystore APK Relay (saat key dibuat): ' RELAY_STORE_PASS
printf '\n'
export RELAY_STORE_PASS
trap 'unset RELAY_STORE_PASS' EXIT
if ! keytool -list -keystore "$RELAY_KEYSTORE" -storepass:env RELAY_STORE_PASS >/dev/null 2>&1; then
    printf '%s\n' 'Keystore tidak dapat dibuka dengan password tersebut. Periksa password dan file keystore APK lama. Build belum dijalankan; key tidak diubah.' >&2
    exit 1
fi
[[ -f $RELAY_ZXING_JAR ]] || curl -fsSL -o "$RELAY_ZXING_JAR" https://repo.maven.apache.org/maven2/com/google/zxing/core/3.5.3/core-3.5.3.jar
[[ -f $RELAY_WEBSOCKET_JAR ]] || curl -fsSL -o "$RELAY_WEBSOCKET_JAR" https://repo.maven.apache.org/maven2/com/neovisionaries/nv-websocket-client/2.14/nv-websocket-client-2.14.jar
[[ -f $RELAY_WEBRTC_AAR ]] || curl -fsSL -o "$RELAY_WEBRTC_AAR" https://repo.maven.apache.org/maven2/io/github/webrtc-sdk/android/150.7871.04/android-150.7871.04.aar
bash "$project/android/build.sh" "$project/dist/0.7.1/Relay-pairing.apk"
# Reject a different signer before presenting the APK as an in-place update.
if [[ -f "$HOME/Pictures/Relay-pairing.apk" ]]; then
    python3 - "$ANDROID_BUILD_TOOLS/apksigner" "$HOME/Pictures/Relay-pairing.apk" "$project/dist/0.7.1/Relay-pairing.apk" <<'CHECK'
import re,subprocess,sys
def certificate(path):
    output=subprocess.check_output([sys.argv[1],"verify","--print-certs",path],text=True)
    return re.search(r"Signer #1 certificate SHA-256 digest: (\w+)",output).group(1)
if certificate(sys.argv[2]) != certificate(sys.argv[3]):
    raise SystemExit("Signing certificate differs from the previous APK; update was not copied to Pictures.")
CHECK
fi
# Keep the previous APK; don't replace the user's older artifact silently.
install -m 644 "$project/dist/0.7.1/Relay-pairing.apk" "$HOME/Pictures/Relay-pairing-0.7.1.apk"
printf 'APK update: %s\n' "$HOME/Pictures/Relay-pairing-0.7.1.apk"
