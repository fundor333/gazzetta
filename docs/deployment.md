# Deployment and operations

Gazzetta is a command that runs once a day and exits. It needs:

- network access to its sources of articles: your FreshRSS, the feeds of the
  [feed collection](configuration.md#the-feed-collection), or both;
- about 0.5 GB of disk;
- no GPU.

It runs on Linux and macOS.

## Install

**With uv**, outside Docker:

```sh
git clone <repository> ~/src/gazzetta
uv tool install ~/src/gazzetta    # puts the gazzetta command in ~/.local/bin
gazzetta init                     # writes config.toml and secrets.toml in ~/.config/gazzetta/
```

To update: `git -C ~/src/gazzetta pull && uv tool install --reinstall ~/src/gazzetta`.

**With Docker.** The image runs as an unprivileged user (uid 1000), and [`compose.yaml`][compose.yaml] mounts:

| Path in the container | Content |
|---|---|
| `/config/config.toml` | your config, read-only (`GAZZETTA_CONFIG` points to it) |
| `/config/secrets.toml` | optional: your secrets, read-only, if you uncomment its line |
| `/data` | database and models, in the `gazzetta-data` volume (`GAZZETTA_DATA_DIR`) |
| `/output` | Markdown and web files, from `./output` (`GAZZETTA_OUTPUT_DIR`) |

```sh
cp src/gazzetta/data/config.example.toml config.toml    # then edit it
cp .env.example .env                                  # then fill in the secrets (or use secrets.toml)
docker compose build
docker compose run --rm gazzetta doctor
```

Three things to know with Docker:

- The environment variables of the image win over `data_dir` and `output_dir` in the config.
- Folders you mount from the host, such as `./output`, must be writable by uid 1000.
- `/config` is read-only, so the [feed collection](configuration.md#the-feed-collection) cannot sit next to the
  config. Set `sources.feeds.file = "/data/feeds.toml"`, then manage it with
  `docker compose run --rm gazzetta feeds add URL`.

## Secrets

`gazzetta init` creates `~/.config/gazzetta/secrets.toml`, readable only by you. Write the FreshRSS API password in it
(if you use FreshRSS) and, if you use Telegram, the bot token:

```toml
# ~/.config/gazzetta/secrets.toml
[freshrss]
api_password = "..."

[delivery.telegram]
bot_token = "..."
```

Gazzetta reads it by itself, so systemd, cron and a manual run need nothing else. If you write the file by hand, run
`chmod 600 ~/.config/gazzetta/secrets.toml`: `gazzetta doctor` fails when other users can read it.

**Environment variables** work as well, and win over the file. The systemd unit loads them from
`~/.config/gazzetta/gazzetta.env` when that file exists, and [`deploy/crontab.example`][deploy/crontab.example] shows how
to load it from cron. Keep it `chmod 600` too:

```sh
# ~/.config/gazzetta/gazzetta.env
GAZZETTA_FRESHRSS__API_PASSWORD=...
GAZZETTA_DELIVERY__TELEGRAM__BOT_TOKEN=...
```

**With Docker Compose**, put the same lines in `.env`, next to `compose.yaml`. To use a secrets file instead:

1. create `secrets.toml` next to `config.toml`, before starting the container: when the source of a mount is
   missing, Docker creates a folder in its place;
2. make it readable by the container's user, uid 1000. With `chmod 600`, the file must belong to uid 1000;
3. uncomment its line in `compose.yaml`. The container reads `/config/secrets.toml`, next to `GAZZETTA_CONFIG`.

## Schedule the daily run

Run it before you start reading. The examples run at 05:30.

**systemd user timer** (Linux), with [`deploy/gazzetta.service`][deploy/gazzetta.service] and
[`deploy/gazzetta.timer`][deploy/gazzetta.timer]:

```sh
mkdir -p ~/.config/systemd/user
cp deploy/gazzetta.service deploy/gazzetta.timer ~/.config/systemd/user/
systemctl --user daemon-reload
systemctl --user enable --now gazzetta.timer
loginctl enable-linger "$USER"           # run even when you are not logged in
systemctl --user start gazzetta.service    # try it now
journalctl --user -u gazzetta.service      # read the logs
```

With `Persistent=true`, a morning missed because the machine was off runs at the next boot.

**cron.** [`deploy/crontab.example`][deploy/crontab.example] has three variants: the `uv tool` install, a checkout,
and Docker Compose. The logs go to `~/.local/state/gazzetta.log`, and that folder must exist.

**Docker Compose** alone:

```
30 5 * * *  cd /opt/gazzetta && docker compose run --rm gazzetta -q run
```

A failure exits with 1 (partial) or 2 (configuration), and systemd marks the unit as failed. The
[commands](commands.md) page lists the exit codes.

## In an LXC container (Proxmox)

[`deploy/lxc/`][deploy/lxc] sets up a small container that runs gazzetta every day and serves the web pages on port 80
with nginx. You need two scripts:

- `create.sh` runs on the Proxmox VE host: it creates an unprivileged Debian 13 container (2 cores, 2 GB of memory, 8 GB
  of disk) and runs `install.sh` in it;
- `install.sh` runs as root inside the container. With another LXC host, create a Debian 13 container yourself and run
  only this one.

```sh
scp deploy/lxc/*.sh root@proxmox:/root/
ssh root@proxmox
GAZZETTA_TIME=05:30 bash create.sh     # DHCP; or add IP=192.168.1.50/24 GATEWAY=192.168.1.1
```

`create.sh` prints the id of the container. It picks the Debian template for the architecture of the host and the active
storage with the most free space; `STORAGE=name` chooses another one. The other options (bridge, time zone...) are
listed at the top of each script.

If the installation stops after the container was created, do not run `create.sh` again, which would create another one.
Finish the job in the same container:

```sh
pct push <id> /root/install.sh /root/install.sh
pct exec <id> -- bash /root/install.sh
```

Then open a shell with `pct enter <id>`, edit `/etc/gazzetta/config.toml` and `/etc/gazzetta/secrets.toml`, and try it:

```sh
gazzetta doctor
gazzetta sync --backfill-days 90
systemctl start gazzetta.service       # the daily run, now
journalctl -u gazzetta.service         # its logs
```

The pages are at `http://<address of the container>/`; `pct exec <id> -- hostname -I` prints the address. The server has
no password and no TLS: keep it on your network, or put your reverse proxy in front of it.

**Give it a name.** With a reverse proxy such as Nginx Proxy Manager and a local DNS such as AdGuard Home:

1. reserve the address of the container in your DHCP server, so it does not change;
2. in the DNS, point the name (`gazzetta.example.lan`) to the reverse proxy, not to the container;
3. in the proxy, forward that name to `http`, the address of the container, port 80;
4. in the container, set `base_url` under `[delivery.web]` in `/etc/gazzetta/config.toml` to the public URL, then run
   `gazzetta web`.

| Path | Content |
|---|---|
| `/etc/gazzetta/` | `config.toml`, `secrets.toml`, `feeds.toml` |
| `/var/lib/gazzetta/` | database and models |
| `/var/www/gazzetta/` | web pages and Markdown archive, served by nginx |
| `/opt/gazzetta/` | the code |

`/etc/gazzetta/lxc.env` sets the data and output folders and turns the web channel on. It wins over `config.toml`. In the
container, the `gazzetta` command always runs as the `gazzetta` user, so give it absolute paths of files that user can
read.

**Change the time**: `GAZZETTA_TIME=07:00 bash /root/install.sh`. **Update gazzetta**: `bash /root/install.sh`, which
keeps the time, the config and the data.

**Edit the config on your computer.** `make push-config`, in a checkout of the repository, copies `config.toml` and
`feeds.toml` from `~/.config/gazzetta/` to the container. It shows the differences and asks before replacing the files,
keeps the old ones in `/etc/gazzetta/backup-<date>/`, then runs `gazzetta doctor`. The files are replaced, not merged:
what you changed only in the container is lost.

```sh
make push-config                                 # the container called gazzetta on root@proxmox
make push-config SECRETS=1                       # secrets.toml too, without printing it
make push-config PROXMOX=root@192.168.1.10 CTID=107
```

**Move an existing install.** Stop the daily run on the old machine first: two installs would each send their own picks to
Telegram and FreshRSS. Then, on the old machine:

```sh
mkdir gazzetta-move
cp -L ~/.config/gazzetta/*.toml gazzetta-move/
sqlite3 ~/.local/share/gazzetta/gazzetta.sqlite3 ".backup gazzetta-move/gazzetta.sqlite3"
tar -czf gazzetta-move.tgz gazzetta-move       # it holds your secrets: delete it when you are done
scp gazzetta-move.tgz root@proxmox:/root/
```

On the Proxmox host, `pct push <id> /root/gazzetta-move.tgz /root/gazzetta-move.tgz`. In the container:

```sh
cd /root && tar -xzf gazzetta-move.tgz
install -o gazzetta -g gazzetta -m 600 gazzetta-move/*.toml /etc/gazzetta/
install -o gazzetta -g gazzetta -m 600 gazzetta-move/gazzetta.sqlite3 /var/lib/gazzetta/
rm -r gazzetta-move gazzetta-move.tgz
gazzetta doctor && gazzetta web                # check, then write every page again
```

## Channels

### Web page and Atom feed

Enable `[delivery.web]` and serve `output_dir` with your web server. `gazzetta web --open` shows the pages from disk
first, without a server. With nginx:

```nginx
location /gazzetta/ {
    alias /home/you/.local/share/gazzetta/output/;
}
```

The output has four parts:

- `index.html` is the front page, laid out as a newspaper: the first pick is the lead story, the others follow in
  columns, and links to the recent editions close the page;
- `archive/index.html` lists every day with picks, by month;
- `archive/YYYY-MM-DD.html` is the page of one day, with links to the previous and next editions;
- `feed.xml` holds the last `feed_days` days.

The pages follow the light or dark theme of the system. Articles open in a new tab.

Each article shows the preview image its page declares (Open Graph, then Twitter card, then the first picture of the
article). Gazzetta downloads the page once to find the address of the image, when it writes the web pages. Images are
not copied: the browser loads them from the article's site, without sending the address of your page. They are the only
content loaded from other sites; set `images = false` to leave them out.

Each article also shows up to five tags. They are the ones its page declares (Open Graph, `p-category`, `rel="tag"`
links or keywords), read in the same download as the image, completed with the subjects found in its text. Those come
from a fixed vocabulary, compared with the article by the local embedding model, in the language set by `locale`. When
nothing fits, the categories you gave to its feed are shown. Set `max_tags` to show fewer, or `0` to hide them.

The links between pages are relative, so the site works under any address or path. To make them absolute, set `base_url` to the public URL, here
`https://your.host/gazzetta/`, and run `gazzetta web` to update the pages already written. The feed needs `base_url` to
link back to the site.

Files are replaced atomically, so the server never serves half a page.

You can subscribe to `feed.xml` in FreshRSS: with `base_url` set, gazzetta recognises its own feed at `<base_url>/feed.xml` and never ranks
it. If you subscribe through another address, add it to `ranking.exclude_feeds`.

### FreshRSS label

Enable `[delivery.freshrss_label]`: the picks get the `Gazzetta` label in FreshRSS, and in every app that syncs with it.
At each delivery, the label goes away from picks older than `retention_days`. The channel uses the same API password as
the sync.

### Telegram

1. Create a bot with [@BotFather](https://t.me/BotFather) and put its token in `GAZZETTA_DELIVERY__TELEGRAM__BOT_TOKEN`.
2. Send any message to the bot. To post in a channel instead, add the bot to it as an administrator allowed to post
   messages.
3. Open `https://api.telegram.org/bot<token>/getUpdates` and copy the chat id into `delivery.telegram.chat_id`:
   `message.chat.id` for a private chat, `my_chat_member.chat.id` or `channel_post.chat.id` for a channel. Copy it
   whole: channel and supergroup ids start with `-100`.
4. `gazzetta doctor` checks the token, finds the chat and, in a group or channel, checks that the bot can post there.
   `gazzetta deliver --channel telegram` sends today's picks.

The digest is split into as few messages as Telegram's 4096-character limit allows, with link previews off.

## Upgrades, backups and disk

- **Upgrades.** A new version migrates the database schema the first time it opens it.
- **Backups.** Everything that matters is in `data_dir/gazzetta.sqlite3`. Back it up with
  `sqlite3 gazzetta.sqlite3 ".backup gazzetta-backup.sqlite3"`, or copy it while gazzetta is not running. The `models/`
  folder can be downloaded again.
- **Disk.** The database grows with the items of your sources, because items are never deleted, and with the vectors of
  every model you try. `gazzetta reset --all --until D` drops the items older than a date (see
  [`gazzetta reset`](commands.md#gazzetta-reset)).
- **Moving.** Copy the database and the config folder (`config.toml`, `secrets.toml`, `feeds.toml`) to the new host.

## Troubleshooting

Start with `gazzetta doctor`, then rerun the failing command with `-v` for debug logs.

| Symptom | What to check |
|---|---|
| `FreshRSS refused the login` | API access is enabled in FreshRSS. `freshrss.api_password` in `secrets.toml` (or `GAZZETTA_FRESHRSS__API_PASSWORD`) is the API password, not the login one. `freshrss.username` is right. |
| `FreshRSS is not configured` (exit 2) | You set `freshrss.url` or `freshrss.username`, so gazzetta wants FreshRSS: `freshrss.url`, `freshrss.username` and the password must all be set where gazzetta runs. Cron and systemd do not read your shell profile. To run on the feed collection alone, leave both empty. |
| `No source of articles` (exit 2) | Neither FreshRSS nor the feed collection is set up. Configure FreshRSS, or add feeds with `gazzetta feeds add URL` or `gazzetta feeds import FILE`. Check that `feeds.toml` is the file gazzetta reads: `gazzetta feeds list` prints its path. |
| `feed collection: none of the N feeds could be read` | Every feed of `feeds.toml` failed to download or is not RSS/Atom. Run `gazzetta -v sync` to see each error. |
| `freshrss` fails in doctor with `delivery.freshrss_label is enabled` | The FreshRSS label channel needs FreshRSS. Disable it when you run on the feed collection alone. |
| TLS errors with a self-signed certificate | Set `freshrss.verify_tls = false`. |
| `No candidate items … run gazzetta sync first?` | The sync ran and fetched items. Check `window_hours` and `timezone`. |
| `No picks` | Everything was filtered out: items already read (`include_read`), excluded feeds, or text shorter than `min_text_chars`. |
| `Not enough examples to train the classifier` | Fewer than 5 positive or 5 negative examples. Sync appletune and the stars, and some FreshRSS history. |
| `telegram` fails with `chat not found` | The bot cannot see that chat. Write to the bot first, or add it to the group or channel. A channel or supergroup id starts with `-100`: the error suggests the full id when the prefix is missing. |
| `telegram` fails with `cannot post` or `not a member` | Add the bot to the group, or make it a channel administrator allowed to post messages. |
| The web page does not open by name | Try `http://<address of the container>/` first. If it works, `dig +short <name>` must print the address of the reverse proxy; when it prints nothing, the DNS record is missing. If the name resolves but the page times out or gives a 502, check the scheme, address and port the proxy forwards to. |
| `embedding model` fails | The first run downloads the model from Hugging Face. Later runs work offline. |

[deploy/lxc]: https://github.com/fundor333/gazzetta/tree/main/deploy/lxc
[compose.yaml]: https://github.com/fundor333/gazzetta/blob/main/compose.yaml
[deploy/gazzetta.service]: https://github.com/fundor333/gazzetta/blob/main/deploy/gazzetta.service
[deploy/gazzetta.timer]: https://github.com/fundor333/gazzetta/blob/main/deploy/gazzetta.timer
[deploy/crontab.example]: https://github.com/fundor333/gazzetta/blob/main/deploy/crontab.example
