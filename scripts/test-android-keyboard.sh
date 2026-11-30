#!/usr/bin/env bash
# Runs against an already-installed Preview on a disposable emulator only.
set -euo pipefail
project=$(cd "$(dirname "$0")/.." && pwd)
serial="${ANDROID_SERIAL:-emulator-5554}"
[[ $serial == emulator-* ]] || { echo 'Use a disposable Android emulator, not a physical phone.' >&2; exit 1; }
sdk="${ANDROID_HOME:-$HOME/.local/share/reads-toolchain/android-sdk}"
tools="${ANDROID_BUILD_TOOLS:-$sdk/build-tools/36.0.0}"
java_bin="${JAVA_HOME:-$HOME/.local/share/reads-toolchain/java17}/bin"
export PATH="$java_bin:$PATH"
state="${XDG_DATA_HOME:-$HOME/.local/share}/relay-preview-signing"
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
mkdir "$work/classes"
javac --release 8 -classpath "$sdk/platforms/android-35/android.jar" -d "$work/classes" "$project/android/tests/keyboard/KeyboardProbe.java"
"$tools/aapt2" link -I "$sdk/platforms/android-35/android.jar" --manifest "$project/android/tests/keyboard/AndroidManifest.xml" -o "$work/test.apk"
"$tools/d8" --lib "$sdk/platforms/android-35/android.jar" --min-api 26 --output "$work" "$work/classes/relay/test/KeyboardProbe.class"
zip -q -j "$work/test.apk" "$work/classes.dex"
"$tools/apksigner" sign --key "$state/preview.pk8" --cert "$state/preview-cert.pem" "$work/test.apk"
adb -s "$serial" install -r "$work/test.apk"
result=$(adb -s "$serial" shell am instrument -w relay.keyboard.test/relay.test.KeyboardProbe)
printf '%s\n' "$result"
[[ $result == *'result=PASS:'* ]] || { echo 'Keyboard instrumentation failed.' >&2; exit 1; }
