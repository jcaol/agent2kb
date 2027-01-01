# Start here

agent2kb has three parts. You do not need all of them on day one:

| Part | What it does | Where it runs |
|---|---|---|
| **Storage** | One S3 bucket; each knowledge base (KB) is a prefix with `raw/`, `wiki/`, `outputs/` | Any S3: the bundled SeaweedFS, AWS S3, Cloudflare R2, ... |
| **The compiler** (`a2kb`) | Ingests sources into `raw/`, has an LLM compile them into linked pages in `wiki/`, answers questions, serves agents over MCP | Your computer, or a server (Docker) with cron |
| **Readers** | Show the pages to people | Obsidian, any Markdown editor, or agent2reader in a browser |

Pick the path that matches what you want to do first.

## Which path?

| You want to... | Path | Time to the first page | You need |
|---|---|---|---|
| **Get going the easiest way**, for yourself or a team, with agents and phones | [A. One line, with Docker](#a-one-line-with-docker) | 10 to 15 minutes (the first start builds the image) | A machine with git, Docker and Compose v2.20+ (2 GB RAM, 10 GB disk), an LLM login or key |
| Use the command-line tool without Docker, with your own bucket | [B. Python on your own computer](#b-python-on-your-own-computer) | 10 minutes | Python 3.10+ (3.11+ recommended), an S3 bucket, an LLM login or key |
| Read KBs on a phone or in a browser | [C. Add a browser reader](#c-add-a-browser-reader) | 2 minutes on top of A | Path A, or any S3 bucket with a read-only key |

Not sure? Take **A**: storage, schedule, keys and the MCP servers are set up for you, and the
sample KB shows a finished result before your own sources are compiled.

<a id="a-try-it-locally"></a><a id="b-a-server-with-docker"></a>

## A. One line, with Docker

```bash
curl -fsSL https://raw.githubusercontent.com/jcaol/agent2kb/main/install.sh | bash
```

It sets up S3 storage, a separate key per KB and per client, the compile schedule, an MCP server
per KB and, optionally, HTTPS and the browser reader.

**Where.** Any Linux machine or server. macOS with Docker Desktop, and Windows inside WSL 2,
should work but have not been tested; on Windows without WSL 2 the script stops and says how to
get it. You need a terminal; there is no graphical installer.

**What you see**, in order:

1. A check of git, Docker, Compose, the processor and the free disk space. Everything that is
   missing is listed at once, each with how to get it, and nothing is changed until it is there.
2. The folder: Enter takes `~/agent2kb`.
3. The questions of `scripts/docker-setup.sh`, where Enter takes the suggestion: your KB names,
   whether to add the **sample KB**, the LLM (a Claude Code or Codex login, an API key, or local
   Ollama), the language, the browser reader, and a domain for HTTPS. The answers go into `.env`
   (mode 600).
4. The start. While no published image exists for the release, the image is built first: about 5
   minutes on a fast server, longer on a small one.
5. **What next**: a numbered list for exactly the answers you gave: log in to the LLM, check that
   everything works, ask the sample KB, add your first source, open the reader, connect Obsidian
   and an agent. `./scripts/docker-setup.sh --next`, in the folder, shows it again at any time.

**Rather read the script first?** Download it, read it, run it:

```bash
curl -fsSLO https://raw.githubusercontent.com/jcaol/agent2kb/main/install.sh
less install.sh
bash install.sh
```

It never uses `sudo`, installs no other program and, apart from the images and volumes Docker
itself stores, writes only into its folder. No signature or checksum protects a first install; see
[what you trust](docker.md#what-you-trust). Options (after `bash -s --` in the piped form):
`--dir DIR`, `--version V`, `--defaults` (no questions), `--start`, `--update`; `--help` explains
them.

**Run the same line again** to update or start an installation. It keeps `.env`, your data and
any file you added, and does not touch a folder whose files you changed. If an update stopped
half-way (Ctrl-C, a failed build, a power cut), the same line finishes it. Every start through the scripts
rebuilds the image, so without a network it can fail; `docker compose up -d` alone, in the folder,
starts the image that is already on the machine.

**Already have a checkout?** `./scripts/docker-setup.sh` in it does steps 3 to 5. Run again, it
keeps the existing `.env` as a private backup and carries over the settings that it does not ask
about, and the API key if you keep the same LLM and enter no new one.

**Did it work?** `docker compose ps -a` should show `kb-init` and `kb-provision` as
"exited (0)" and the other services up. `kb` stays *unhealthy* until the LLM login above is
done; that is expected. Something else? `docker compose logs <service>` for the first one that
failed, and the checks in [docker.md](docker.md#1-start-it).

Pages appear after the next scheduled compile (every 15 minutes). The **sample KB** is filled
on the first start and is never compiled or linted, so it costs nothing; open it in the reader
or Obsidian to see what compiled pages, concept pages and a saved answer look like.

Prefer to edit `.env` by hand? Copy `.env.example`; every setting is described there. The
full guide, key rotation and security notes: [docker.md](docker.md).

## B. Python on your own computer

For one person on one computer. You bring the bucket (AWS S3 and R2 recipes:
[storage providers](storage-providers.md)).

```bash
git clone https://github.com/jcaol/agent2kb.git && cd agent2kb
python3 -m venv .venv && . .venv/bin/activate
python -m pip install ".[all]"
a2kb setup                                   # storage, LLM, language, your first KB
a2kb ingest --file examples/first-note.md
a2kb compile
a2kb query "What is the codename of the alpha project?"
```

The [first-run tutorial](first-run.md) shows the expected result of each step and connects
Obsidian. Want something to look at before compiling? `a2kb bootstrap sample <kb>` copies a
small, already compiled sample (a fictional project) into an empty KB, without using the LLM.

## C. Add a browser reader

agent2reader shows KBs in a browser: articles, concepts, search, a map of the links, and
offline reading on a phone once installed from the browser menu. It is a separate project.

- **With path A:** answer yes to the reader question (or set `COMPOSE_PROFILES=reader` in
  `.env`) and say where its image comes from: a checkout of agent2reader or, once released, a
  published image. Then `docker compose exec kb a2kb connect reader --show-secret` prints the
  address and the sign-in. It gets its own read-only keys. Phones need HTTPS: a domain and the
  https profile.
- **Anything else** (path B, your own S3, Cloudflare Workers): run agent2reader on its own and
  give it a key that can **only read**, never the Obsidian key.

Both, step by step, with what to do when it does not start: [reader.md](reader.md).

## What comes next

| Task | Where |
|---|---|
| Ingest sources (web pages, PDFs, videos, folders) | [commands.md](commands.md) |
| Choose or change the LLM, run fully local | [llm-providers.md](llm-providers.md) |
| What is sent to which third party | [privacy.md](privacy.md) |
| How saved answers improve the next compile | [compounding-loop.md](compounding-loop.md) |
| Read in a browser or on a phone | [reader.md](reader.md) |
| Backups and day-to-day operation | [operations.md](operations.md) |
