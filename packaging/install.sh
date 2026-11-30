#!/usr/bin/env bash
set -euo pipefail

usage() {
    cat <<'EOF'
Usage: ./install.sh [--uninstall]

Installs Relay Desktop for the current user into ${XDG_DATA_HOME:-$HOME/.local/share}/relay-desktop
and registers it in the application menu without root privileges.
Use --uninstall to remove installer-owned files while keeping saved Relay configuration.
EOF
}

action=install
while [[ $# -gt 0 ]]; do
    case "$1" in
        --uninstall) action=uninstall; shift ;;
        -h|--help) usage; exit 0 ;;
        *) printf 'Unknown option: %s\n' "$1" >&2; usage >&2; exit 2 ;;
    esac
done

if [[ -z "${HOME:-}" ]]; then
    printf '%s\n' 'HOME must be set to install or uninstall Relay Desktop.' >&2
    exit 1
fi

data_home=${XDG_DATA_HOME:-"$HOME/.local/share"}
case "$data_home" in
    *$'\n'*|*$'\r'*)
        printf '%s\n' 'XDG_DATA_HOME cannot contain newline characters.' >&2
        exit 1 ;;
esac

install_dir="$data_home/relay-desktop"
apps_dir="$data_home/applications"
icons_dir="$data_home/icons/hicolor/512x512/apps"
desktop_file="$apps_dir/relay-desktop.desktop"
icon_file="$icons_dir/relay-desktop.png"
manifest_name=".relay-install-manifest"

refresh_desktop_caches() {
    if command -v update-desktop-database >/dev/null 2>&1; then
        update-desktop-database "$apps_dir" >/dev/null 2>&1 || true
    fi
    if command -v gtk-update-icon-cache >/dev/null 2>&1; then
        gtk-update-icon-cache -f -t "$data_home/icons/hicolor" >/dev/null 2>&1 || true
    fi
}

do_uninstall() {
    rm -f -- "$desktop_file" "$icon_file"
    if [[ -d "$install_dir" ]]; then
        local manifest="$install_dir/$manifest_name"
        if [[ -f "$manifest" ]]; then
            while IFS= read -r rel; do
                [[ -n "$rel" ]] || continue
                rm -f -- "$install_dir/$rel"
            done < "$manifest"
            rm -f -- "$manifest"
            find "$install_dir" -depth -type d -empty -delete 2>/dev/null || true
            rmdir "$install_dir" 2>/dev/null || true
        else
            # Fallback if manifest was removed: remove only known bundle entries.
            rm -f -- "$install_dir/Relay-Desktop" "$install_dir/Relay Desktop" \
                "$install_dir/README.md" "$install_dir/relay-desktop.png" "$install_dir/install.sh"
            rm -rf -- "$install_dir/_internal"
            rmdir "$install_dir" 2>/dev/null || true
        fi
    fi
    refresh_desktop_caches
    printf 'Removed user-local Relay Desktop installation. Saved configuration in %s was preserved.\n' \
        "${XDG_CONFIG_HOME:-$HOME/.config}/relay"
}

if [[ "$action" == uninstall ]]; then
    do_uninstall
    exit 0
fi

if [[ "${EUID:-$(id -u)}" -eq 0 ]]; then
    printf '%s\n' 'Run ./install.sh as your normal desktop user without sudo or root.' >&2
    exit 1
fi

check_system_package() {
    local sys_root=${RELAY_SYSTEM_ROOT:-}
    local deb_installed=false
    if command -v dpkg-query >/dev/null 2>&1; then
        local status
        status=$(dpkg-query -W -f='${Status}\n' relay-desktop 2>/dev/null || true)
        if [[ "$status" == "install ok installed" ]]; then
            deb_installed=true
        fi
    fi
    if [[ "$deb_installed" == true || -e "$sys_root/opt/relay/Relay-Desktop" || -e "$sys_root/usr/share/applications/relay-desktop.desktop" ]]; then
        printf '%s\n' \
            'A system-wide Relay Desktop package is already installed.' \
            'Update or remove the Debian package before installing the user-local edition (for example: sudo apt remove relay-desktop).' >&2
        exit 1
    fi
}

check_system_package

source_dir=$(cd "$(dirname "$0")" && pwd)
if [[ ! -f "$source_dir/Relay-Desktop" ]]; then
    printf 'Relay-Desktop binary not found in %s. Run install.sh from the extracted portable bundle.\n' "$source_dir" >&2
    exit 1
fi

icon_source=""
if [[ -f "$source_dir/relay-desktop.png" ]]; then
    icon_source="$source_dir/relay-desktop.png"
elif [[ -f "$source_dir/_internal/web/relay.png" ]]; then
    icon_source="$source_dir/_internal/web/relay.png"
else
    printf 'Relay Desktop icon not found in %s.\n' "$source_dir" >&2
    exit 1
fi

escape_desktop_exec() {
    local p=$1
    p=${p//\\/\\\\}
    p=${p//\"/\\\"}
    p=${p//\$/\\\$}
    p=${p//\`/\\\`}
    p=${p//%/%%}
    printf '"%s"' "$p"
}

escape_desktop_string() {
    local p=$1
    p=${p//\\/\\\\}
    printf '%s' "$p"
}

mkdir -p "$data_home" "$apps_dir" "$icons_dir"

stage_dir=$(mktemp -d "$data_home/.relay-desktop.staging.XXXXXX")
tmp_desktop=$(mktemp "$apps_dir/.relay-desktop.XXXXXX.desktop")
tmp_icon=$(mktemp "$icons_dir/.relay-desktop.XXXXXX.png")
backup_dir=""
swapped=false

cleanup() {
    local status=$?
    if [[ "$status" -ne 0 && "$swapped" == true && -n "$backup_dir" && -d "$backup_dir" && ! -e "$install_dir" ]]; then
        mv "$backup_dir" "$install_dir" 2>/dev/null || true
    fi
    rm -rf -- "$stage_dir" "$tmp_desktop" "$tmp_icon"
    if [[ "$status" -ne 0 && -n "$backup_dir" && -d "$backup_dir" && "$swapped" == false ]]; then
        rm -rf -- "$backup_dir"
    fi
}
trap cleanup EXIT

cp -a "$source_dir/." "$stage_dir/"
rm -f -- "$stage_dir/$manifest_name"
if [[ ! -f "$stage_dir/relay-desktop.png" ]]; then
    cp -a "$icon_source" "$stage_dir/relay-desktop.png"
fi
chmod 755 "$stage_dir/Relay-Desktop"
if [[ -f "$stage_dir/Relay Desktop" ]]; then
    chmod 755 "$stage_dir/Relay Desktop"
fi
if [[ -f "$stage_dir/install.sh" ]]; then
    chmod 755 "$stage_dir/install.sh"
fi

# Record installer-owned files before swapping into place.
(cd "$stage_dir" && find . -mindepth 1 \( -type f -o -type l \) | sed 's|^\./||' | LC_ALL=C sort) > "$stage_dir/$manifest_name"

cp -f -- "$icon_source" "$tmp_icon"
chmod 644 "$tmp_icon"

exec_entry=$(escape_desktop_exec "$install_dir/Relay-Desktop")
icon_entry=$(escape_desktop_string "$icon_file")
cat > "$tmp_desktop" <<EOF
[Desktop Entry]
Name=Relay Desktop
Comment=Share and control your Linux desktop from Relay on Android
Exec=$exec_entry
Icon=$icon_entry
Terminal=false
Type=Application
Categories=Utility;
EOF
chmod 644 "$tmp_desktop"

if command -v desktop-file-validate >/dev/null 2>&1; then
    desktop-file-validate "$tmp_desktop"
fi

if [[ -e "$install_dir" ]]; then
    backup_dir=$(mktemp -d "$data_home/.relay-desktop.backup.XXXXXX")
    rmdir "$backup_dir"
    mv "$install_dir" "$backup_dir"
fi

swapped=true
mv "$stage_dir" "$install_dir"
mv "$tmp_icon" "$icon_file"
mv "$tmp_desktop" "$desktop_file"

if [[ -n "$backup_dir" && -e "$backup_dir" ]]; then
    rm -rf -- "$backup_dir"
    backup_dir=""
fi
swapped=false

refresh_desktop_caches
printf 'Installed Relay Desktop to %s\n' "$install_dir"
printf 'Registered application menu entry at %s\n' "$desktop_file"
