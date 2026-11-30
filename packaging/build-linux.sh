#!/usr/bin/env bash
set -euo pipefail

project=$(cd "$(dirname "$0")/.." && pwd)
version=${RELAY_VERSION:-0.8.0}
mode=release
in_container=false
output_arg=""

usage() {
    cat <<'EOF'
Usage: packaging/build-linux.sh [--host-dev] [--version VERSION] [OUTPUT_DIR]

Default mode builds inside an Ubuntu 22.04 container (glibc 2.35 baseline) and writes
release artifacts to OUTPUT_DIR/VERSION (default: dist/0.8.0).
Use --host-dev for local development builds into OUTPUT_DIR/dev (not baseline-compatible).
EOF
}

while [[ $# -gt 0 ]]; do
    case "$1" in
        --host-dev) mode=host-dev; shift ;;
        --in-container) in_container=true; shift ;;
        --version) version=${2:?Missing version}; shift 2 ;;
        -h|--help) usage; exit 0 ;;
        -*) printf 'Unknown option: %s\n' "$1" >&2; usage >&2; exit 2 ;;
        *)
            if [[ -n "$output_arg" ]]; then
                printf 'Unexpected argument: %s\n' "$1" >&2; exit 2
            fi
            output_arg=$1; shift ;;
    esac
done

output=$(realpath -m "${output_arg:-$project/dist}")
baseline_glibc="2.35"

if [[ $(uname -s) != Linux || $(uname -m) != x86_64 ]]; then
    printf '%s\n' 'Build Relay Desktop on x86_64 Linux.' >&2
    exit 1
fi

run_container_build() {
    local engine=""
    if command -v docker >/dev/null 2>&1 && docker info >/dev/null 2>&1; then
        engine=docker
    elif command -v podman >/dev/null 2>&1; then
        engine=podman
    else
        printf '%s\n' \
            'Containerized Ubuntu 22.04 release build requires Docker (running) or Podman.' \
            'Start Docker/Podman, or pass --host-dev for a non-release local development build.' >&2
        exit 1
    fi

    local ctx
    ctx=$(mktemp -d)
    trap 'rm -rf "$ctx"' RETURN
    mkdir -p "$ctx/companion" "$ctx/packaging" "$output"
    cp "$project/companion/requirements.txt" "$ctx/companion/"
    cp "$project/packaging/desktop-build-requirements.txt" "$ctx/packaging/"
    cp "$project/packaging/Dockerfile.linux-build" "$ctx/Dockerfile"

    local git_commit=""
    if command -v git >/dev/null 2>&1; then
        git_commit=$(git -C "$project" rev-parse HEAD 2>/dev/null || true)
    fi

    local tag="relay-desktop-build:ubuntu2204"
    "$engine" build --platform linux/amd64 -t "$tag" "$ctx"
    "$engine" run --rm --platform linux/amd64 \
        -u "$(id -u):$(id -g)" \
        -e "RELAY_VERSION=$version" \
        -e "RELAY_GIT_COMMIT=$git_commit" \
        -e "PYTHON=python3" \
        -v "$project:/src:ro" \
        -v "$output:/out" \
        "$tag" \
        bash /src/packaging/build-linux.sh --in-container --version "$version" /out
}

if [[ "$mode" == release && "$in_container" == false && "${RELAY_CONTAINER_BASELINE:-}" != "ubuntu-22.04" ]]; then
    run_container_build
    exit 0
fi

python=${PYTHON:-python3}
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT

glibc=$(getconf GNU_LIBC_VERSION)
glibc=${glibc#glibc }

if [[ "$mode" == release ]]; then
    if [[ "${RELAY_CONTAINER_BASELINE:-}" != "ubuntu-22.04" || "$glibc" != "$baseline_glibc" ]]; then
        printf 'Release builds require the Ubuntu 22.04 glibc %s baseline (found glibc %s).\n' "$baseline_glibc" "$glibc" >&2
        printf '%s\n' 'Run without --in-container to use the container, or pass --host-dev.' >&2
        exit 1
    fi
    target_dir="$output/$version"
    baseline_compatible=true
else
    target_dir="$output/dev"
    baseline_compatible=false
    printf 'Warning: building host-dev artifact (glibc %s); not a baseline-%s release.\n' "$glibc" "$baseline_glibc" >&2
fi

mkdir -p "$target_dir"

"$python" -m PyInstaller --noconfirm --name Relay-Desktop --onedir --noupx \
    --distpath "$work/portable" --workpath "$work/build" --specpath "$work" \
    --paths "$project/companion" \
    --add-data "$project/web:web" \
    --collect-submodules Xlib \
    --hidden-import wayland_input \
    --hidden-import x11_input \
    "$project/companion/browser.py"

desktop="$work/portable/Relay-Desktop"

# Audit all bundled ELF binaries for unresolved shared libs and GLIBC symbol versions.
audit_json="$work/elf-audit.json"
"$python" - "$desktop" "$baseline_glibc" "$mode" "$audit_json" <<'PY'
import json
import os
import re
import subprocess
import sys
from pathlib import Path

root = Path(sys.argv[1])
baseline_str = sys.argv[2]
mode = sys.argv[3]
audit_out = Path(sys.argv[4])

def parse_ver(text):
    parts = [int(p) for p in text.split(".")]
    while len(parts) < 3:
        parts.append(0)
    return tuple(parts[:3])

baseline_ver = parse_ver(baseline_str)
env = os.environ.copy()
internal = str(root / "_internal")
env["LD_LIBRARY_PATH"] = f"{internal}:{env['LD_LIBRARY_PATH']}" if env.get("LD_LIBRARY_PATH") else internal

elf_files = []
for dirpath, _, filenames in os.walk(root):
    for name in sorted(filenames):
        path = Path(dirpath) / name
        if path.is_symlink() or not path.is_file():
            continue
        with path.open("rb") as fh:
            if fh.read(4) == b"\x7fELF":
                elf_files.append(path)

if not elf_files:
    raise SystemExit("ELF audit failed: no ELF binaries found in frozen bundle.")

max_glibc = (0, 0, 0)
max_glibc_str = "0.0"
unresolved = []
external_libs = set()
per_binary_max = {}

for binary in elf_files:
    rel = str(binary.relative_to(root))
    ldd = subprocess.run(["ldd", str(binary)], env=env, capture_output=True, text=True)
    for line in ldd.stdout.splitlines():
        line = line.strip()
        if "not found" in line:
            unresolved.append(f"{rel}: {line}")
        elif "=>" in line:
            lib, _, resolved = line.partition("=>")
            resolved = resolved.strip().split()[0] if resolved.strip() else ""
            if resolved and not resolved.startswith(str(root)):
                external_libs.add(lib.strip())

    readelf = subprocess.run(["readelf", "-V", "-W", str(binary)], capture_output=True, text=True)
    if readelf.returncode != 0:
        raise SystemExit(f"ELF audit failed: readelf error on {rel}: {readelf.stderr}")
    bin_max = (0, 0, 0)
    bin_max_str = ""
    for match in re.finditer(r"\bGLIBC_(\d+\.\d+(?:\.\d+)?)\b", readelf.stdout):
        ver_str = match.group(1)
        ver = parse_ver(ver_str)
        if ver > bin_max:
            bin_max = ver
            bin_max_str = ver_str
        if ver > max_glibc:
            max_glibc = ver
            max_glibc_str = ver_str
    if bin_max_str:
        per_binary_max[rel] = bin_max_str

if unresolved:
    raise SystemExit("ELF audit failed due to unresolved dependencies:\n" + "\n".join(unresolved))

if mode == "release" and max_glibc > baseline_ver:
    offenders = [f"{k} (GLIBC_{v})" for k, v in per_binary_max.items() if parse_ver(v) > baseline_ver]
    raise SystemExit(
        f"ELF audit failed: max GLIBC_{max_glibc_str} exceeds baseline {baseline_str}: " + ", ".join(offenders)
    )

audit_out.write_text(json.dumps({
    "elf_count": len(elf_files),
    "max_glibc": max_glibc_str,
    "unresolved": unresolved,
    "external_libraries": sorted(external_libs),
}, indent=2) + "\n")
PY

package="$work/package"
install -d "$package/DEBIAN" "$package/opt/relay" "$package/usr/share/applications" \
    "$package/usr/share/icons/hicolor/512x512/apps"
cp -a "$desktop/." "$package/opt/relay/"
install -m 644 "$project/packaging/relay-desktop.desktop" "$package/usr/share/applications/"
install -m 644 "$project/web/relay.png" "$package/usr/share/icons/hicolor/512x512/apps/relay-desktop.png"
if command -v desktop-file-validate >/dev/null 2>&1; then
    desktop-file-validate "$package/usr/share/applications/relay-desktop.desktop"
fi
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
dpkg-deb -I "$work/Relay-Desktop-amd64.deb" >/dev/null

cat > "$desktop/Relay Desktop" <<'EOF'
#!/bin/sh
exec "$(dirname "$(readlink -f "$0")")/Relay-Desktop" "$@"
EOF
chmod 755 "$desktop/Relay Desktop"
install -m 644 "$project/README.md" "$desktop/README.md"
install -m 644 "$project/web/relay.png" "$desktop/relay-desktop.png"
install -m 755 "$project/packaging/install.sh" "$desktop/install.sh"
(cd "$work/portable" && zip -q -r --symlinks "$work/Relay-Desktop-Linux-x86_64.zip" Relay-Desktop)

install -m 644 "$work/Relay-Desktop-amd64.deb" "$work/Relay-Desktop-Linux-x86_64.zip" "$target_dir/"
(
    cd "$target_dir"
    sha256sum Relay-Desktop-amd64.deb Relay-Desktop-Linux-x86_64.zip > SHA256SUMS
)

"$python" - "$project" "$target_dir/build-metadata.json" "$version" "$mode" "$baseline_compatible" "$glibc" "$audit_json" <<'PY'
import json
import os
import platform
import shutil
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

project, out_path, version, mode, baseline_compat, glibc, audit_path = sys.argv[1:8]
os_release = {}
os_file = Path("/etc/os-release")
if os_file.exists():
    for line in os_file.read_text().splitlines():
        if "=" in line and not line.startswith("#"):
            k, v = line.split("=", 1)
            os_release[k] = v.strip().strip('"')

pyinstaller_ver = subprocess.run([sys.executable, "-m", "PyInstaller", "--version"], capture_output=True, text=True)
git_commit = os.environ.get("RELAY_GIT_COMMIT", "").strip() or None
if git_commit is None and shutil.which("git"):
    git_rev = subprocess.run(["git", "-C", project, "rev-parse", "HEAD"], capture_output=True, text=True)
    if git_rev.returncode == 0:
        git_commit = git_rev.stdout.strip() or None

metadata = {
    "version": version,
    "build_mode": mode,
    "baseline_compatible": baseline_compat == "true",
    "baseline_glibc": "2.35",
    "host_glibc": glibc,
    "arch": platform.machine(),
    "os_release": os_release.get("PRETTY_NAME", platform.platform()),
    "python_version": platform.python_version(),
    "pyinstaller_version": pyinstaller_ver.stdout.strip(),
    "git_commit": git_commit,
    "built_at_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
    "elf_audit": json.loads(Path(audit_path).read_text()),
}
Path(out_path).write_text(json.dumps(metadata, indent=2) + "\n")
PY

printf 'Built Relay Desktop (%s) into %s\n' "$mode" "$target_dir"
