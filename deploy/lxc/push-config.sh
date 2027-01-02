#!/usr/bin/env bash
# Copy the local gazzetta config to the LXC container made by create.sh. Run it on your computer.
# It shows what would change and asks before replacing anything; the old files are kept in the container.
#
#   PROXMOX      ssh address of the Proxmox VE host (default root@proxmox)
#   CTID         container id (default: the container called CT_HOSTNAME)
#   CT_HOSTNAME  host name of the container (default gazzetta)
#   CONFIG_DIR   local config folder (default ~/.config/gazzetta)
#   SECRETS=1    copy secrets.toml too; its content is never printed
#   YES=1        do not ask
set -euo pipefail

PROXMOX="${PROXMOX:-root@proxmox}"
CT_HOSTNAME="${CT_HOSTNAME:-gazzetta}"
CONFIG_DIR="${CONFIG_DIR:-$HOME/.config/gazzetta}"
REMOTE_DIR=/etc/gazzetta

tmp="$(mktemp -d /tmp/gazzetta.XXXXXX)"
# One connection for every command, so a password is asked only once.
on_host() { ssh -o ControlMaster=auto -o ControlPath="$tmp/ssh" -o ControlPersist=60 "$PROXMOX" "$@"; }
cleanup() {
    ssh -o ControlPath="$tmp/ssh" -O exit "$PROXMOX" 2>/dev/null || true
    rm -rf "$tmp"
}
trap cleanup EXIT

names=(config.toml feeds.toml)
[[ "${SECRETS:-}" != 1 ]] || names+=(secrets.toml)

CTID="${CTID:-$(on_host pct list </dev/null | awk -v name="$CT_HOSTNAME" 'NR > 1 && $NF == name {print $1}')}"
if [[ ! "$CTID" =~ ^[0-9]+$ ]]; then
    echo "No single container called $CT_HOSTNAME on $PROXMOX: set CTID." >&2
    exit 1
fi

mkdir "$tmp/old" "$tmp/new"
changed=()
for name in "${names[@]}"; do
    [[ -f "$CONFIG_DIR/$name" ]] || continue
    on_host "pct exec $CTID -- sh -c 'test ! -e $REMOTE_DIR/$name || cat $REMOTE_DIR/$name'" </dev/null >"$tmp/old/$name"
    cmp -s "$tmp/old/$name" "$CONFIG_DIR/$name" && continue
    changed+=("$name")
    cp "$CONFIG_DIR/$name" "$tmp/new/$name"
    if [[ "$name" == secrets.toml ]]; then
        echo "secrets.toml differs (content not shown)"
    else
        diff -u -L "container/$name" -L "local/$name" "$tmp/old/$name" "$tmp/new/$name" || true
    fi
done
if ((${#changed[@]} == 0)); then
    echo "Container $CTID already has this config."
    exit 0
fi

echo
if [[ "${YES:-}" != 1 ]]; then
    answer=""
    read -r -p "Replace ${changed[*]} in container $CTID? Lines with - are lost. [y/N] " answer || true
    if [[ ! "$answer" =~ ^[yY]$ ]]; then
        echo "Nothing changed."
        exit 0
    fi
fi

backup="$REMOTE_DIR/backup-$(date +%Y%m%d-%H%M%S)"
# COPYFILE_DISABLE and --no-xattrs: no macOS metadata in the archive.
COPYFILE_DISABLE=1 LC_ALL=C tar --no-xattrs -cf - -C "$tmp/new" "${changed[@]}" | on_host "pct exec $CTID -- sh -c '
    set -e
    umask 077
    mkdir $backup
    for name in ${changed[*]}; do
        test ! -e $REMOTE_DIR/\$name || cp -p $REMOTE_DIR/\$name $backup/
    done
    mkdir $backup/new
    tar -xf - --no-same-owner -C $backup/new
    for name in ${changed[*]}; do
        install -o gazzetta -g gazzetta -m 600 $backup/new/\$name $REMOTE_DIR/\$name
    done
    rm -r $backup/new
'"
echo "Copied ${changed[*]}. The previous files are in $backup."
echo
if ! on_host "pct exec $CTID -- /usr/local/bin/gazzetta doctor" </dev/null; then
    echo "gazzetta doctor found a problem: fix the config and push it again, or restore $backup." >&2
    exit 1
fi
echo "The next daily run uses this config. After a change in [delivery.web], write the pages again:"
echo "  ssh $PROXMOX pct exec $CTID -- /usr/local/bin/gazzetta web"
