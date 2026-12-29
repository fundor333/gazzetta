#!/usr/bin/env bash
# Set up gazzetta inside a Debian 13 (or Ubuntu 24.04+) LXC container: the daily run as a systemd
# timer, and nginx serving the web pages on port 80. Run it as root inside the container.
#
# Run it again to update gazzetta: config, secrets, data and the chosen time are kept.
#
#   GAZZETTA_TIME   time of the daily run, HH:MM (default 05:30, or the one already set)
#   GAZZETTA_TZ     time zone of GAZZETTA_TIME (default Europe/Rome)
#   GAZZETTA_REF    branch or tag to install (default main)
#   GAZZETTA_REPO   git repository
set -euo pipefail

REPO="${GAZZETTA_REPO:-https://github.com/fundor333/gazzetta.git}"
REF="${GAZZETTA_REF:-main}"
RUN_TIME="${GAZZETTA_TIME:-}"
RUN_TZ="${GAZZETTA_TZ:-Europe/Rome}"
UV_VERSION="0.12.23"

APP_DIR=/opt/gazzetta
CONFIG_DIR=/etc/gazzetta
DATA_DIR=/var/lib/gazzetta
WEB_DIR=/var/www/gazzetta
TIMER=/etc/systemd/system/gazzetta.timer

# pct exec starts commands without /usr/local/bin, where uv and the gazzetta command are.
export PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin
export LC_ALL=C.UTF-8 DEBIAN_FRONTEND=noninteractive

install_packages() {
    apt-get update -q
    apt-get install -qy --no-install-recommends ca-certificates curl git nginx-light python3 tzdata
    if [[ "$(uv --version 2>/dev/null || true)" != "uv ${UV_VERSION}"* ]]; then
        curl -LsSf "https://astral.sh/uv/${UV_VERSION}/install.sh" |
            env UV_INSTALL_DIR=/usr/local/bin UV_NO_MODIFY_PATH=1 sh
    fi
}

install_app() {
    [[ -d "$APP_DIR/.git" ]] || git init -q "$APP_DIR"
    git -C "$APP_DIR" fetch -q --depth 1 "$REPO" "$REF"
    git -C "$APP_DIR" checkout -q --force --detach FETCH_HEAD
    (cd "$APP_DIR" && UV_PYTHON=/usr/bin/python3 uv sync --locked --no-dev --no-editable)
}

create_folders() {
    id gazzetta &>/dev/null ||
        useradd --system --user-group --home-dir "$DATA_DIR" --shell /usr/sbin/nologin gazzetta
    # gazzetta rewrites feeds.toml in its config folder, so the folder is its own.
    install -d -o gazzetta -g gazzetta -m 750 "$CONFIG_DIR" "$DATA_DIR"
    install -d -o gazzetta -g gazzetta -m 755 "$WEB_DIR"
}

write_command() {
    # These win over config.toml, so a config copied from another machine works unchanged.
    cat >"$CONFIG_DIR/lxc.env" <<ENV
GAZZETTA_CONFIG=$CONFIG_DIR/config.toml
GAZZETTA_DATA_DIR=$DATA_DIR
GAZZETTA_OUTPUT_DIR=$WEB_DIR
GAZZETTA_DELIVERY__WEB__ENABLED=true
ENV
    # The gazzetta command for root: same user and settings as the daily run.
    cat >/usr/local/bin/gazzetta <<WRAPPER
#!/bin/sh
set -a
. $CONFIG_DIR/lxc.env
set +a
cd $DATA_DIR
exec runuser -u gazzetta -- env HOME=$DATA_DIR $APP_DIR/.venv/bin/gazzetta "\$@"
WRAPPER
    chmod 755 /usr/local/bin/gazzetta
}

write_units() {
    cat >/etc/systemd/system/gazzetta.service <<UNIT
[Unit]
Description=gazzetta: pick the day's articles and publish them
Wants=network-online.target
After=network-online.target

[Service]
Type=oneshot
User=gazzetta
WorkingDirectory=$DATA_DIR
EnvironmentFile=$CONFIG_DIR/lxc.env
ExecStart=$APP_DIR/.venv/bin/gazzetta run
TimeoutStartSec=45min
Nice=10
NoNewPrivileges=true
UNIT
    if [[ -n "$RUN_TIME" || ! -f "$TIMER" ]]; then
        cat >"$TIMER" <<UNIT
[Unit]
Description=Run gazzetta every day

[Timer]
OnCalendar=*-*-* ${RUN_TIME:-05:30}:00 $RUN_TZ
# Run at boot if the container was off at that time.
Persistent=true

[Install]
WantedBy=timers.target
UNIT
    fi
    systemctl daemon-reload
    systemctl enable -q gazzetta.timer
    systemctl restart gazzetta.timer
}

write_site() {
    cat >/etc/nginx/sites-available/gazzetta <<NGINX
server {
    listen 80 default_server;
    listen [::]:80 default_server;
    server_name _;
    root $WEB_DIR;
    index index.html;
    charset utf-8;
    # The front page changes every day: browsers must check for a new one.
    add_header Cache-Control "no-cache";
}
NGINX
    rm -f /etc/nginx/sites-enabled/default
    ln -sf ../sites-available/gazzetta /etc/nginx/sites-enabled/gazzetta
    nginx -t -q
    systemctl enable -q nginx
    systemctl reload-or-restart nginx
}

main() {
    if ((EUID != 0)); then
        echo "Run this script as root." >&2
        exit 1
    fi
    if [[ -n "$RUN_TIME" && ! "$RUN_TIME" =~ ^([01][0-9]|2[0-3]):[0-5][0-9]$ ]]; then
        echo "GAZZETTA_TIME must be HH:MM, e.g. 05:30 (got: $RUN_TIME)" >&2
        exit 1
    fi
    install_packages
    install_app
    create_folders
    write_command
    [[ -f "$CONFIG_DIR/config.toml" ]] || gazzetta init
    write_units
    write_site
    echo
    echo "gazzetta is installed. Next daily run:"
    systemctl list-timers gazzetta.timer --no-pager | sed -n 1,2p
    echo "Config: $CONFIG_DIR/config.toml and secrets.toml; then: gazzetta doctor"
    echo "Web pages: http://$(hostname -I | awk '{print $1}')/ (after the first run)"
}

main "$@"
