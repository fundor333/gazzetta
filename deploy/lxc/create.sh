#!/usr/bin/env bash
# Create an unprivileged Debian 13 LXC container on a Proxmox VE host and set up gazzetta in it.
# Copy this script and install.sh to the same folder of the host, then run it there as root:
#
#   GAZZETTA_TIME=05:30 bash create.sh
#
#   CTID              container id (default: the next free one)
#   CT_HOSTNAME       host name (default gazzetta)
#   STORAGE           storage of the container disk (default: the active one with the most free space)
#   TEMPLATE_STORAGE  storage of the templates (default local)
#   BRIDGE        x    network bridge (default vmbr0)
#   IP, GATEWAY       e.g. IP=192.168.1.50/24 GATEWAY=192.168.1.1 (default: DHCP)
#   GAZZETTA_*        passed to install.sh, see there
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
TEMPLATE_STORAGE="${TEMPLATE_STORAGE:-local}"
IP="${IP:-dhcp}"

if ! command -v pct >/dev/null; then
    echo "pct not found: run this on the Proxmox VE host. In another LXC, run install.sh inside it." >&2
    exit 1
fi
if [[ ! -f "$HERE/install.sh" ]]; then
    echo "install.sh must be in the same folder as this script ($HERE)." >&2
    exit 1
fi

# Columns of pvesm status: name, type, status, total, used, available, %.
STORAGE="${STORAGE:-$(pvesm status --content rootdir | awk '$3 == "active" {print $6, $1}' | sort -n | awk 'END {print $2}')}"
if [[ -z "$STORAGE" ]]; then
    echo "No active storage accepts container disks: see pvesm status, or set STORAGE." >&2
    exit 1
fi
echo "Container disk on storage: $STORAGE"

CTID="${CTID:-$(pvesh get /cluster/nextid)}"
net="name=eth0,bridge=${BRIDGE:-vmbr0},ip=$IP"
[[ -z "${GATEWAY:-}" ]] || net+=",gw=$GATEWAY"

pveam update >/dev/null
# The catalogue lists templates of several architectures: keep only those of this host.
arch="$(dpkg --print-architecture)"
template="$(pveam available --section system |
    awk -v arch="$arch" '$2 ~ "^debian-13-standard_.*_" arch "[.]" {print $2}' | sort -V | tail -n 1)"
if [[ -z "$template" ]]; then
    echo "No Debian 13 template for $arch found by pveam." >&2
    exit 1
fi
pveam list "$TEMPLATE_STORAGE" | grep -qF "$template" || pveam download "$TEMPLATE_STORAGE" "$template"

# nesting=1: the systemd of Debian 13 needs it in an unprivileged container.
pct create "$CTID" "$TEMPLATE_STORAGE:vztmpl/$template" \
    --hostname "${CT_HOSTNAME:-gazzetta}" \
    --unprivileged 1 --features nesting=1 \
    --cores 2 --memory 2048 --swap 512 \
    --rootfs "$STORAGE:8" \
    --net0 "$net" \
    --onboot 1
pct start "$CTID"

echo "Waiting for the network of container $CTID..."
for _ in {1..30}; do
    if pct exec "$CTID" -- getent hosts deb.debian.org >/dev/null 2>&1; then
        online=1
        break
    fi
    sleep 2
done
if [[ -z "${online:-}" ]]; then
    echo "Container $CTID has no network or DNS: check BRIDGE, IP and GATEWAY." >&2
    exit 1
fi

pct push "$CTID" "$HERE/install.sh" /root/install.sh
settings=()
for name in GAZZETTA_TIME GAZZETTA_TZ GAZZETTA_REF GAZZETTA_REPO; do
    [[ -z "${!name:-}" ]] || settings+=("$name=${!name}")
done
pct exec "$CTID" -- env "${settings[@]}" bash /root/install.sh

echo "Container $CTID is ready. Open a shell in it with: pct enter $CTID"
