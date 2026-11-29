#!/usr/bin/env bash
set -euo pipefail

project=$(cd "$(dirname "$0")/.." && pwd)
version=0.6.1
output=$(realpath -m "${1:-$project/dist}")
python=${PYTHON:-python3}
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT

if [[ $(uname -s) != Linux || $(uname -m) != x86_64 ]]; then
    printf '%s\n' 'Build Relay Desktop on x86_64 Linux.' >&2
    exit 1
fi

# The bootloader and bundled Python retain the build system's glibc baseline.
glibc=$(getconf GNU_LIBC_VERSION)
glibc=${glibc#glibc }

mkdir -p "$output"
cd "$project"
"$python" -m PyInstaller --noconfirm --name Relay-Desktop --onedir --noupx \
    --distpath "$work/portable" --workpath "$work/build" --specpath "$work" \
    --add-data "$project/web:web" --collect-submodules Xlib companion/browser.py
desktop="$work/portable/Relay-Desktop"

package="$work/package"
install -d "$package/DEBIAN" "$package/opt/relay" "$package/usr/share/applications" \
    "$package/usr/share/icons/hicolor/512x512/apps"
cp -a "$desktop/." "$package/opt/relay/"
install -m 644 packaging/relay-desktop.desktop "$package/usr/share/applications/"
install -m 644 web/relay.png "$package/usr/share/icons/hicolor/512x512/apps/relay-desktop.png"
cat > "$package/DEBIAN/control" <<EOF
Package: relay-desktop
Version: $version
Architecture: amd64
Maintainer: Relay Desktop
Depends: libc6 (>= $glibc), ca-certificates
Section: utils
Priority: optional
Description: Pair and control your Linux desktop from Relay on Android
EOF
dpkg-deb --root-owner-group --build "$package" "$work/Relay-Desktop-amd64.deb"

cat > "$desktop/Relay Desktop" <<'EOF'
#!/bin/sh
exec "$(dirname "$(readlink -f "$0")")/Relay-Desktop" "$@"
EOF
chmod 755 "$desktop/Relay Desktop"
install -m 644 README.md "$desktop/README.md"
(cd "$work/portable" && zip -q -r --symlinks "$work/Relay-Desktop-Linux-x86_64.zip" Relay-Desktop)
install -m 644 "$work/Relay-Desktop-amd64.deb" "$work/Relay-Desktop-Linux-x86_64.zip" "$output/"
