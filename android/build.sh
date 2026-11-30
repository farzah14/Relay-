#!/usr/bin/env bash
set -euo pipefail

project=$(cd "$(dirname "$0")" && pwd)
sdk=${ANDROID_HOME:-${ANDROID_SDK_ROOT:-}}
platform=${ANDROID_JAR:-$sdk/platforms/android-35/android.jar}
tools=${ANDROID_BUILD_TOOLS:-$sdk/build-tools/35.0.0}
zxing=${RELAY_ZXING_JAR:?Set RELAY_ZXING_JAR to ZXing core 3.5.3}
websocket=${RELAY_WEBSOCKET_JAR:?Set RELAY_WEBSOCKET_JAR to nv-websocket-client 2.14}
rtc=${RELAY_WEBRTC_AAR:?Set RELAY_WEBRTC_AAR to webrtc-sdk android 150.7871.04}
key=${RELAY_KEYSTORE:-}
private_key=${RELAY_SIGNING_KEY:-}
certificate=${RELAY_SIGNING_CERT:-}
if [[ -n $private_key || -n $certificate ]]; then
    [[ -f $private_key && -f $certificate && -z $key ]] || { echo 'Set both RELAY_SIGNING_KEY and RELAY_SIGNING_CERT, without RELAY_KEYSTORE.' >&2; exit 1; }
else
    [[ -f $key ]] || { echo 'Set RELAY_KEYSTORE to your Android signing keystore.' >&2; exit 1; }
fi
output=${1:-$project/../dist/Relay-pairing.apk}
mkdir -p "$(dirname "$output")"

work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
mkdir "$work/classes" "$work/dex" "$work/generated"
python3 -c 'import hashlib,sys; assert hashlib.sha256(open(sys.argv[1],"rb").read()).hexdigest()=="1872dda4e3bf7d6ea6f7c6e11861332081c57081a1e62fc82fab72415c69c84c"' "$rtc"
unzip -q "$rtc" -d "$work/rtc"
rtcjar="$work/rtc/classes.jar"
mkdir "$work/lib"
cp -a "$work/rtc/jni/." "$work/lib/"
"$tools/aapt2" compile --dir "$project/res" -o "$work/resources.zip"
manifest="$project/AndroidManifest.xml"
if [[ ${RELAY_PREVIEW:-0} == 1 ]]; then
    manifest="$work/AndroidManifest.xml"
    python3 - "$project/AndroidManifest.xml" "$manifest" <<'MANIFEST'
import sys,xml.etree.ElementTree as ET
ET.register_namespace('android','http://schemas.android.com/apk/res/android')
android='{http://schemas.android.com/apk/res/android}'
tree=ET.parse(sys.argv[1]);root=tree.getroot();original=root.get('package')
root.set('package',original+'.preview')
application=root.find('application');application.set(android+'label','Relay Preview')
for activity in application.findall('activity'):
    name=activity.get(android+'name')
    if name.startswith('.'):activity.set(android+'name',original+name)
tree.write(sys.argv[2],encoding='utf-8',xml_declaration=True)
MANIFEST
fi
"$tools/aapt2" link -I "$platform" --manifest "$manifest" --custom-package com.relaydesktop.remote -A "$project/assets" \
    --java "$work/generated" --version-code 12 --version-name 0.7.1 -o "$work/unsigned.apk" "$work/resources.zip"
mapfile -d '' sources < <(find "$project/src" "$work/generated" -name '*.java' -print0)
if [[ -n ${RELAY_ECJ_JAR:-} ]]; then
    java -jar "$RELAY_ECJ_JAR" -encoding UTF-8 -source 8 -target 8 \
        -classpath "$platform:$zxing:$websocket:$rtcjar" -d "$work/classes" "${sources[@]}"
else
    javac -encoding UTF-8 --release 8 -classpath "$platform:$zxing:$websocket:$rtcjar" -d "$work/classes" "${sources[@]}"
fi

(cd "$work/classes" && zip -q -r "$work/classes.jar" .)
"$tools/d8" --lib "$platform" --min-api 26 --output "$work/dex" "$work/classes.jar" "$zxing" "$websocket" "$rtcjar"
zip -q -j "$work/unsigned.apk" "$work/dex/classes.dex"
(cd "$work" && zip -q -r unsigned.apk lib)
"$tools/zipalign" -f 4 "$work/unsigned.apk" "$work/aligned.apk"

if [[ -n $private_key ]]; then
    signing=(--key "$private_key" --cert "$certificate")
else
    signing=(--ks "$key")
    if [[ -n ${RELAY_STORE_PASS:-} ]]; then
        signing+=(--ks-pass env:RELAY_STORE_PASS --key-pass env:RELAY_STORE_PASS)
    fi
fi
"$tools/apksigner" sign "${signing[@]}" --v4-signing-enabled false --out "$work/signed.apk" "$work/aligned.apk"
"$tools/apksigner" verify "$work/signed.apk"
install -m 644 "$work/signed.apk" "$output"
