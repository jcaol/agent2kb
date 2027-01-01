# Read your KBs in a browser: agent2reader

agent2reader ([its repository](https://github.com/jcaol/agent2reader)) is a separate, open-source web app that shows agent2kb knowledge bases in a
browser and on a phone. It reads the same S3 storage the compiler writes to. This page covers
running it next to agent2kb; the app itself is documented in its own repository.

## Obsidian or agent2reader?

Use both, for different jobs:

| | Obsidian (with Remotely Save) | agent2reader |
|---|---|---|
| Best for | Working in the notes: editing, your own notes next to the wiki, plugins | Reading and finding: on a phone, on someone else's computer, for people who do not use Obsidian |
| Setup per device | Install Obsidian and the plugin, paste the S3 settings | Open an address and sign in; install it from the browser menu if you like |
| Its key can | Read **and write** its KB (it syncs both ways) | Only **read and list** |
| Offline | The whole vault | Every page except raw sources, once synced |
| Extras | Graph view, backlinks, any plugin | Search, a map of clusters and links, "new since your last visit", highlights, Ask (with your own LLM key) |

## What it shows

- A feed of articles, newest first, and separate tabs for concepts, weekly digests, saved
  answers and raw sources.
- Pages with working `[[wikilinks]]`, backlinks, the source and its original URL. Every page is
  marked as a primary source or AI-derived.
- Full-text search on the device, which works offline.
- A map: pages grouped into clusters by their links, with the bridges between topics and the
  topics that are mentioned but not written yet.
- **Ask**: a question answered from the most relevant pages, with citations. The question and
  those pages go from the browser to the LLM provider whose key *you* enter in its Settings.
  Nothing goes there unless you set a key.

## With the Docker stack (recommended)

The simplest way: the `reader` profile of [the Docker backend](docker.md) runs agent2reader in
the same stack and gives it its own keys.

**1. Turn it on.** `./scripts/docker-setup.sh` asks about it. By hand, in `.env`:

```bash
COMPOSE_PROFILES=reader             # with a domain: COMPOSE_PROFILES=reader,https
```

Put it in `.env`, not `--profile reader` on the command line: the service that makes the keys
(`kb-init`) reads that variable to know it should make them.

**2. Say where the image comes from.** One of:

| Option | In `.env` | First start |
|---|---|---|
| A published image | `A2READER_IMAGE=ghcr.io/jcaol/agent2reader:0.3.4` | about a minute |
| Built from its repository | `A2READER_SOURCE=https://github.com/jcaol/agent2reader.git#v0.3.4` | a few minutes |
| Built from a checkout you have | `A2READER_SOURCE=/path/to/agent2reader` | a few minutes |
| Already built on this machine | nothing (`agent2reader:local` exists) | at once |

agent2reader's repository ([github.com/jcaol/agent2reader](https://github.com/jcaol/agent2reader))
and its images appear with its first public release. Until then, use a checkout you have been
given; `./scripts/docker-setup.sh` checks which of these exist and offers only those.

With `A2READER_IMAGE` (or `A2KB_IMAGE`) set to a published image, do not pass `--build` to
`docker compose up`: it builds from source and gives the result the published image's name.
Update such an image with `docker compose pull`.

**3. Start and sign in.**

```bash
docker compose up -d
docker compose ps reader               # STATUS should become "healthy" within a minute
docker compose exec kb a2kb connect reader --show-secret
```

`a2kb connect reader` prints the address, the user (`reader`) and the password. Open the
address and sign in. Without `--show-secret` the password is hidden. Forgot it? Run the same
command again; it stays the same until you change it (below).

**4. Phones and other computers.** Browsers keep a sign-in cookie only over HTTPS or on
`localhost`. So from the server itself (or through an SSH tunnel,
`ssh -L 8780:127.0.0.1:8780 server`) `http://127.0.0.1:8780` works, but a phone needs HTTPS:

1. Point a DNS record for `read.<DOMAIN>` at the server (next to `s3.` and `mcp.`).
2. Set `DOMAIN=kb.example.com` and `COMPOSE_PROFILES=reader,https` in `.env`.
3. `docker compose up -d`. Caddy gets the certificate; the reader is recreated, so that it
   answers to the new name, and is at `https://read.<DOMAIN>`.

Keep the reader's own port on loopback in this setup (the default, `KB_BIND=127.0.0.1`), or
firewalled. It is still published next to Caddy, and behind a proxy the reader takes each
visitor's address, which its limit on sign-in attempts counts by, from the `X-Forwarded-For`
header: anyone who can reach port 8780 directly could forge it.

**With your own reverse proxy instead of Caddy**, leave `DOMAIN` empty, forward the proxy's
site to `http://127.0.0.1:8780` with the original `Host` header, and set its address:
`KB_PUBLIC_READER_URL=https://read.example.com`. The reader then answers to that host name and
trusts `X-Forwarded-For`, so the proxy must set or append to that header, and the port must stay
on loopback or be reachable only by the proxy, as above. A value with an `@` (a user name or
password), a query (`?...`) or a fragment (`#...`) is reported by `kb-init` and ignored. Do not
set the variable only to change the printed address of a reader without a proxy; use
`KB_PUBLIC_HOST` for that.

On the phone, open that address and choose **Add to Home Screen** (iOS: the Share menu;
Android: the browser menu). It then opens like an app and keeps the pages for offline reading.

### What the profile sets up

- A key per KB (`<kb>-reader`) that may only **read and list** that KB. It cannot write, delete
  or see another KB, and it is not the Obsidian key.
- One sign-in: user `reader`, a random password, and only the password's hash (PBKDF2) for the
  reader. The password itself is kept for `a2kb connect`.
- The `kb-reader` volume with `reader.yaml` (which KBs, where) and `reader.env` (the keys and
  the hash, mode 600). The reader container mounts only this volume, read-only, and runs with a
  read-only filesystem and no extra privileges. It never sees the admin, writer or Obsidian
  keys.
- The reader answers only to the addresses it expects (`127.0.0.1:<port>`, `localhost`,
  `KB_PUBLIC_HOST`, `read.<DOMAIN>`, the host of `KB_PUBLIC_READER_URL`), against DNS rebinding.
- It trusts `X-Forwarded-For` only when a proxy is in front: with `DOMAIN` and `https` in
  `COMPOSE_PROFILES`, or with `KB_PUBLIC_READER_URL`. With `--profile https` on the command line
  only, `kb-init` cannot see the proxy, and all visitors share one limit on sign-in attempts.

Both images run as user id 1000 (`kb` in agent2kb's image, `node` in the reader's): that is
how the reader can read the files `kb-init` writes with mode 600. A custom image for either
must keep that id.

### What it does not do

- **Save answers into the KB.** Its keys cannot write. Download an answer as Markdown
  (Ask → Download .md) instead, or ask with `a2kb query`, which can save into `outputs/`.
- **Show pages before they are compiled.** New sources appear in the feed after the next
  scheduled compile (every 15 minutes); press sync in the app, or wait for it.
- **Several users.** The profile makes one shared sign-in. For people with different KBs and
  roles, run the reader on its own with its users file (its `docs/users.md`).

### Settings

| `.env` | Default | Meaning |
|---|---|---|
| `COMPOSE_PROFILES` | (none) | contains `reader` to run it |
| `A2READER_IMAGE` | `agent2reader:local` | the image to run |
| `A2READER_SOURCE` | the repository at the matching tag | where `up` builds the image from when it is missing |
| `KB_READER_PORT` | `8780` | port on the host (on `KB_BIND`, loopback by default) |
| `KB_PUBLIC_READER_URL` | from `DOMAIN` or `KB_PUBLIC_HOST` | the reader's address behind your own reverse proxy (step 4): `a2kb connect reader` prints it, and the reader answers to its host name |

### Change the password, renew keys, turn it off

```bash
# a new password; every device has to sign in again (a lost phone, a leaked password)
docker compose run --rm kb-init a2kb bootstrap reader-password
docker compose restart reader

# a new read-only S3 key for one KB (the password stays)
docker compose run --rm kb-init a2kb bootstrap rotate research --role reader
docker compose restart seaweedfs reader

# turn it off: stop and remove the container first, while the profile is still set
docker compose rm -sf reader
# then remove "reader" from COMPOSE_PROFILES in .env, and
docker compose up -d
# its keys still work until revoked, one command per KB:
docker compose run --rm kb-init a2kb bootstrap revoke research --role reader
docker compose restart seaweedfs
```

The order matters when turning it off: `up -d` leaves the container of a profile that is no
longer set running, and `--remove-orphans` does not count it as an orphan.

A KB added to `KB_NAMES` gets its reader key on the next `docker compose up -d`, which also
recreates the reader, so the KB shows up there.

## Without the Docker stack

agent2reader can also run on its own: a single `docker run`, `npm run gateway` on any machine,
or hosted on Cloudflare Workers. It reads a folder or any S3 bucket. Whatever you choose, give
it a key that can **only read**:

- **Bundled SeaweedFS:** use the profile above; it makes such keys for you.
- **Your own S3 (`KB_S3_MODE=external`, AWS, R2, ...):** create a read-only key for the KB's
  prefix at your provider (recipes in [storage-providers.md](storage-providers.md)), and give
  that to the reader. Do **not** reuse the Obsidian key from `a2kb connect obsidian`: it can
  write.

The steps for each way are in [agent2reader's README](https://github.com/jcaol/agent2reader)
and its `docs/` folder.

## When something is wrong

| What you see | Why, and what to do |
|---|---|
| `up` stops with `pull access denied for agent2reader` or `unable to prepare context` | There is no image and no source to build it from. Set `A2READER_IMAGE` or `A2READER_SOURCE` (step 2). |
| `kb-init` exits with `Permission denied: '/reader/...'` | An agent2kb image older than 0.3.8. Rebuild it (`docker compose build`), or with a published image set `A2KB_IMAGE` to a newer version and run `docker compose pull`; then `docker compose up -d`. |
| The reader keeps restarting; its log cannot read `/reader/reader.yaml` | `COMPOSE_PROFILES` was set only on the command line (`--profile reader`), so `kb-init` made no keys and no config. Put it in `.env` and run `docker compose up -d`. |
| `docker compose ps` shows the reader `unhealthy` | `docker compose logs reader`. After changing `KB_READER_PORT` or `DOMAIN`, run `docker compose up -d`: `kb-init` rewrites its config and the reader is recreated to load it. |
| The browser shows `invalid host` (421) | You opened it by an address it does not expect. Use the address from `a2kb connect reader`, or set `KB_PUBLIC_HOST`, `DOMAIN` or `KB_PUBLIC_READER_URL` in `.env` and run `docker compose up -d`, which recreates the reader with the new address. |
| Sign-in works on the server, but not on a phone | The phone uses plain HTTP; the cookie needs HTTPS. Use the https profile (step 4). |
| A KB is listed but empty | It has nothing compiled yet, or the reader started before its key was loaded: `docker compose restart seaweedfs reader`. |
| A new KB is missing | `docker compose up -d` after editing `KB_NAMES`. |
