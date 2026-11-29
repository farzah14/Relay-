#!/usr/bin/env bash
set -euo pipefail

project=$(cd "$(dirname "$0")" && pwd)
sdk=${ANDROID_HOME:-${ANDROID_SDK_ROOT:-}}
platform=${ANDROID_JAR:-$sdk/platforms/android-35/android.jar}
tools=${ANDROID_BUILD_TOOLS:-$sdk/build-tools/35.0.0}
zxing=${RELAY_ZXING_JAR:?Set RELAY_ZXING_JAR to ZXing core 3.5.3}
websocket=${RELAY_WEBSOCKET_JAR:?Set RELAY_WEBSOCKET_JAR to nv-websocket-client 2.14}
key=${RELAY_KEYSTORE:?Set RELAY_KEYSTORE to your Android signing keystore}
output=${1:-$project/../dist/Relay-pairing.apk}
mkdir -p "$(dirname "$output")"

work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
mkdir "$work/classes" "$work/dex" "$work/generated"
"$tools/aapt2" compile --dir "$project/res" -o "$work/resources.zip"
"$tools/aapt2" link -I "$platform" --manifest "$project/AndroidManifest.xml" -A "$project/assets" \
    --java "$work/generated" --version-code 10 --version-name 0.5.4 -o "$work/unsigned.apk" "$work/resources.zip"
mapfile -d '' sources < <(find "$project/src" "$work/generated" -name '*.java' -print0)
if [[ -n ${RELAY_ECJ_JAR:-} ]]; then
    java -jar "$RELAY_ECJ_JAR" -encoding UTF-8 -source 8 -target 8 \
        -classpath "$platform:$zxing:$websocket" -d "$work/classes" "${sources[@]}"
else
    javac -encoding UTF-8 --release 8 -classpath "$platform:$zxing:$websocket" -d "$work/classes" "${sources[@]}"
fi

(cd "$work/classes" && zip -q -r "$work/classes.jar" .)
"$tools/d8" --lib "$platform" --min-api 26 --output "$work/dex" "$work/classes.jar" "$zxing" "$websocket"
zip -q -j "$work/unsigned.apk" "$work/dex/classes.dex"
"$tools/zipalign" -f 4 "$work/unsigned.apk" "$work/aligned.apk"

signing=(--ks "$key")
if [[ -n ${RELAY_STORE_PASS:-} ]]; then
    signing+=(--ks-pass env:RELAY_STORE_PASS --key-pass env:RELAY_STORE_PASS)
fi
"$tools/apksigner" sign "${signing[@]}" --v4-signing-enabled false --out "$output" "$work/aligned.apk"
"$tools/apksigner" verify "$output"
