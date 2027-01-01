#!/usr/bin/env bash
# agent2kb: one-line install of the Docker stack.
#
#   curl -fsSL https://raw.githubusercontent.com/jcaol/agent2kb/main/install.sh | bash
#
# or download it, read it, then run it:
#
#   curl -fsSLO https://raw.githubusercontent.com/jcaol/agent2kb/main/install.sh
#   less install.sh
#   bash install.sh
#
# It checks that git and Docker are ready, downloads one release of agent2kb into a folder you
# choose, and runs scripts/docker-setup.sh there, which asks a few questions and writes .env.
# Apart from the images and volumes Docker itself stores, it writes nothing outside that folder. It
# never uses sudo and installs no other program: what is missing is listed, with how to get it.
# In a folder that already holds agent2kb it offers to update or to start; it never resets the
# folder and never touches your data or .env.
# All options: --help.
#
# It must also run with bash 3.2 and the BSD tools of macOS.

# `sh install.sh` with a shell other than bash would fail further down with an unclear message.
[ -n "${BASH_VERSION:-}" ] || { echo "Run this with bash: ... | bash" >&2; exit 1; }
# The brace is closed on the last line: bash runs nothing before it has read all of it, so a
# download that is cut off anywhere does nothing.
{
set -euo pipefail
# Variables that point git at another repository (set in git hooks and by some dotfile tools)
# would make the commands here read and change that one.
unset GIT_DIR GIT_WORK_TREE GIT_INDEX_FILE GIT_COMMON_DIR GIT_OBJECT_DIRECTORY GIT_PREFIX \
  GIT_ALTERNATE_OBJECT_DIRECTORIES GIT_NAMESPACE GIT_SHALLOW_FILE GIT_GRAFT_FILE GIT_CONFIG \
  GIT_REPLACE_REF_BASE GIT_NO_REPLACE_OBJECTS GIT_IMPLICIT_WORK_TREE

# The release this script belongs to (tests/test_install_script.py compares pyproject.toml).
VERSION="0.3.8"
# Releases before this one have no scripts/docker-setup.sh.
OLDEST="0.3.8"
REPO="https://github.com/jcaol/agent2kb.git"
SCRIPT_URL="https://raw.githubusercontent.com/jcaol/agent2kb/main/install.sh"
COMPOSE_MIN="2.20"
# GB free where Docker keeps its images: less than the first cannot hold the build, less than
# the second fills up with use.
DISK_MIN=6
DISK_GOOD=10

say() { printf '%s\n' "$*"; }
warn() { printf 'WARNING: %s\n' "$*" >&2; }
die() {
  printf '\n%s\n' "$1" >&2
  shift
  [ "$#" -eq 0 ] || printf '  %s\n' "$@" >&2
  exit 1
}

# quoted VALUE: as one word for a command that a person copies, in bash and in zsh. (printf %q is
# for bash alone, and differs between its versions.) Single quotes, so that nothing in it runs.
quoted() {
  local rest="$1" out="" q="'"
  case "$rest" in
    ""|[-=~]*|*[!A-Za-z0-9_@%+=:,./-]*) ;;
    *) printf '%s' "$rest"; return ;;
  esac
  while [ "${rest#*"$q"}" != "$rest" ]; do
    out="$out${rest%%"$q"*}'\\''"
    rest="${rest#*"$q"}"
  done
  printf "'%s'" "$out$rest"
}
# has_control VALUE: it holds a line break or another invisible character (looked up as UTF-8
# bytes). Quotes do not help there: each line on the screen could be pasted on its own.
has_control() {
  case " $(printf '%s' "$1" | od -An -v -tx1 | tr -s '[:space:]' ' ') " in
    *" 0"?" "*|*" 1"?" "*|*" 7f "*) return 0 ;;
    *" c2 "[89]?" "*|*" c2 a0 "*|*" c2 ad "*|*" d8 9c "*|*" e1 a0 8e "*) return 0 ;;
    *" e3 85 a4 "*|*" ef bb bf "*|*" f3 a0 8"[01]" "*) return 0 ;;
    *" e2 80 8"[bcdef]" "*|*" e2 80 a"[89abcde]" "*|*" e2 81 a"?" "*) return 0 ;;
  esac
  return 1
}

# ── is the image of this version? ──
# An image built here is called agent2kb:local, whatever its version, and `up` takes the one that
# is there. So before the files of a folder change, install.sh notes the id of that image in
# .git/agent2kb-old-image. As long as the name still means that image, the new one has not been
# built, however the build ended; a build by hand counts as well. Files that were changed in
# another way (git pull) leave no note, so a start always builds first: with the cache that is
# quick when nothing changed.
LOCAL_IMAGE="agent2kb:local"
image_id_re='^sha256:[0-9a-f]{64}$'
image_note() {
  local git_dir
  git_dir="$(git -C "$1" rev-parse --absolute-git-dir 2>/dev/null </dev/null || true)"
  [ -z "$git_dir" ] || printf '%s' "$git_dir/agent2kb-old-image"
}
# named_image DIR: the image of the kb service, as compose itself reads .env.
named_image() {
  (cd "$1" && docker compose config 2>/dev/null </dev/null) \
    | awk '/^  kb:$/ { kb = 1; next } /^  [^ ]/ { kb = 0 } kb && /^    image: / { print $2 }' || true
}
# own_image DIR: that image is built here, not pulled.
own_image() {
  local image
  image="$(named_image "$1")"
  [ -z "$image" ] || [ "$image" = "$LOCAL_IMAGE" ]
}
# kb_containers [FILTER...]: the ids of the kb containers, stopped ones too.
kb_containers() {
  docker ps -aq --filter label=com.docker.compose.project=agent2kb \
    --filter label=com.docker.compose.service=kb \
    --filter label=com.docker.compose.oneoff=False "$@" 2>/dev/null </dev/null || true
}
# image_work DIR: what is left to do for the image of this version: "build" (then start it),
# "start", or nothing.
image_work() {
  local note old now
  note="$(image_note "$1")"
  [ -n "$note" ] && [ -e "$note" ] && own_image "$1" || return 0
  # Anything but an id was not written here, or not completely: then nothing is known.
  old="$(cat "$note" 2>/dev/null || true)"
  now="$(docker image ls --no-trunc --quiet "$LOCAL_IMAGE" 2>/dev/null </dev/null | head -1 || true)"
  if ! [[ "$old" =~ $image_id_re ]] || [ -z "$now" ] || [ "$now" = "$old" ]; then echo build
  elif [ -n "$(kb_containers)" ] && [ -z "$(kb_containers --filter "ancestor=$LOCAL_IMAGE")" ]; then
    echo start
  fi
}
image_done() {
  local note
  note="$(image_note "$1")"
  [ -z "$note" ] || rm -rf "$note"
}

usage() {
  cat <<USAGE
Installs the agent2kb Docker stack, or updates or starts one that is already there.

  curl -fsSL $SCRIPT_URL | bash
  curl -fsSL $SCRIPT_URL | bash -s -- [options]
  bash install.sh [options]

  --dir DIR      where to install (default: ~/agent2kb)
  --version V    another release (0.3.8), tag or branch; default: $VERSION
  --defaults     ask nothing: one KB "research" and the sample KB, Claude Code, English.
                 An existing installation is left as it is, unless you add --update or --start
  --start        start it at the end without asking
  --no-start     do not start it
  --update       update an existing installation without asking, and start it unless you add
                 --no-start (where there is no terminal, add --defaults, and --start to start it)
  -h, --help     this text

The same as variables: AGENT2KB_DIR, AGENT2KB_VERSION, and AGENT2KB_REPO for a fork or a mirror
(an https:// address or a folder on this machine).
USAGE
}

# ── the terminal ─────────────────────────────────────────────────────
# In `curl ... | bash` standard input is this script, so questions go to the terminal itself.
# File descriptor 3 is where answers come from.
open_terminal() {
  if [ -t 0 ]; then
    exec 3<&0
  elif (: </dev/tty) 2>/dev/null; then
    exec 3</dev/tty
  else
    return 1
  fi
}

# ask VAR "question" "default"
ask() {
  local _in=""
  # End of input is not an answer: stop, rather than go on with something nobody agreed to.
  read -r -p "$2${3:+ [$3]}: " _in <&3 || die "No answer; nothing more was changed."
  printf -v "$1" '%s' "${_in:-$3}"
}

# ── versions ─────────────────────────────────────────────────────────
# In variables: bash 3.2 cannot parse most patterns written after =~.
number_re='^v?([0-9]+)\.([0-9]+)\.([0-9]+)$'
major_minor_re='^([0-9]+\.[0-9]+)'

# older A B: A and B are both plain versions, and A comes before B.
older() {
  local a1 a2 a3
  [[ "$1" =~ $number_re ]] || return 1
  a1="${BASH_REMATCH[1]}" a2="${BASH_REMATCH[2]}" a3="${BASH_REMATCH[3]}"
  [[ "$2" =~ $number_re ]] || return 1
  # 10#: a leading zero does not mean octal
  [ "$((10#$a1))" -eq "$((10#${BASH_REMATCH[1]}))" ] \
    || { [ "$((10#$a1))" -lt "$((10#${BASH_REMATCH[1]}))" ]; return; }
  [ "$((10#$a2))" -eq "$((10#${BASH_REMATCH[2]}))" ] \
    || { [ "$((10#$a2))" -lt "$((10#${BASH_REMATCH[2]}))" ]; return; }
  [ "$((10#$a3))" -lt "$((10#${BASH_REMATCH[3]}))" ]
}

version_in() { sed -n 's/^version = "\(.*\)"$/\1/p' "$1/pyproject.toml" 2>/dev/null | head -1; }

# ── what must be there ───────────────────────────────────────────────
system="" wsl=""
check_platform() {
  local machine release
  system="$(uname -s)"
  machine="$(uname -m)"
  release="$(uname -r)"
  case "$system" in
    Linux)
      case "$release" in
        *[Mm]icrosoft*WSL2*) wsl=y ;;
        *-Microsoft*)
          die "This is WSL 1, and Docker needs WSL 2. In PowerShell:" \
            "wsl --list                          (shows the name of this Linux)" \
            "wsl --set-version <name> 2" \
            "Then open it again and run the same line." ;;
        *[Mm]icrosoft*) wsl=y ;;
      esac ;;
    Darwin) ;;
    MINGW*|MSYS*|CYGWIN*)
      die "On Windows, agent2kb runs inside WSL 2 (a Linux in Windows) and nowhere else:" \
        "1. In PowerShell, as administrator: wsl --install       then restart Windows" \
        "2. Install Docker Desktop, and turn on Settings > Resources > WSL integration" \
        "3. Open \"Ubuntu\" from the Start menu and run the same line there" ;;
    *) die "agent2kb's Docker stack runs on Linux, macOS and Windows with WSL 2, not on $system." ;;
  esac
  case "$machine" in
    x86_64|amd64|aarch64|arm64) ;;
    *) die "The image exists for 64-bit Intel/AMD and ARM processors, not for $machine." ;;
  esac
}

how_to_get_git() {
  local pm
  if [ "$system" = Darwin ]; then echo "xcode-select --install"; return; fi
  for pm in "apt-get:apt install git" "dnf:dnf install git" "zypper:zypper install git" \
    "pacman:pacman -S git" "apk:apk add git"; do
    if command -v "${pm%%:*}" >/dev/null 2>&1; then echo "sudo ${pm#*:}"; return; fi
  done
  echo "https://git-scm.com/downloads"
}

missing=""
need() { # "what is missing" "how to get it"...
  missing="$missing"$'\n'"  * $1"$'\n'
  shift
  local line
  for line in "$@"; do missing="$missing      $line"$'\n'; done
}

check_tools() {
  local version answer desktop
  desktop="Install Docker Desktop and start it: https://docs.docker.com/desktop/"
  # On a Mac without the developer tools `git` exists, but only says how to install them.
  git --version >/dev/null 2>&1 </dev/null || need "git is not installed" "$(how_to_get_git)"

  if ! command -v docker >/dev/null 2>&1; then
    if [ "$system" = Darwin ]; then need "Docker is not installed" "$desktop"
    elif [ "$wsl" = y ]; then
      need "Docker is not available in this WSL Linux" \
        "Install Docker Desktop on Windows: https://docs.docker.com/desktop/features/wsl/" \
        "and turn on Settings > Resources > WSL integration for this Linux."
    else
      need "Docker is not installed" \
        "Follow the page for your system (it includes Compose):" \
        "https://docs.docker.com/engine/install/"
    fi
  else
    version="$(docker compose version --short 2>/dev/null </dev/null || true)"
    version="${version#v}"
    if [ -z "$version" ]; then
      need "Docker has no Compose plugin (the command \"docker compose\")" \
        "https://docs.docker.com/compose/install/linux/"
    elif [[ "$version" =~ $major_minor_re ]] && older "${BASH_REMATCH[1]}.0" "$COMPOSE_MIN.0"; then
      need "Docker Compose $version is too old; $COMPOSE_MIN or newer is needed" \
        "Update Docker: https://docs.docker.com/compose/install/linux/"
    fi
    if ! answer="$(docker version --format '{{.Server.Version}}' 2>&1 </dev/null)"; then
      case "$answer" in
        *"ermission denied"*)
          need "Your user may not use Docker" \
            "sudo usermod -aG docker \"\$USER\"      then log out and in again" \
            "(this gives your user the same power over this machine as root)" ;;
        *)
          if [ "$system" = Darwin ]; then need "Docker is not running" "Start Docker Desktop."
          elif [ "$wsl" = y ]; then
            need "Docker is not running" "Start Docker Desktop on Windows (or: sudo service docker start)."
          else need "Docker is not running" "sudo systemctl enable --now docker"
          fi ;;
      esac
    fi
  fi
  if [ -n "$missing" ]; then
    printf '\nNot ready yet. Missing:\n%s\nThen run the same line again. Nothing was changed.\n' \
      "$missing" >&2
    exit 1
  fi
}

# free_gb PATH: whole GB free there, or nothing when it cannot be told.
free_gb() {
  df -Pk "$1" 2>/dev/null </dev/null | awk 'NR == 2 && $4 ~ /^[0-9]+$/ { print int($4 / 1048576) }'
}

check_disk() {
  local place free
  # With Docker Desktop this folder is inside a virtual machine: measure the install folder's
  # disk then, which holds that machine's disk image.
  place="$(docker info --format '{{.DockerRootDir}}' 2>/dev/null </dev/null || true)"
  if [ -z "$place" ] || [ ! -d "$place" ]; then
    place="$dir"
    while [ ! -d "$place" ]; do place="$(dirname "$place")"; done
  fi
  free="$(free_gb "$place" || true)"
  [ -n "$free" ] || return 0
  if [ "$free" -lt "$DISK_MIN" ] && [ "$existing" != y ]; then
    die "Not enough disk space: $free GB free in $place, and the first start needs about $DISK_MIN GB" \
      "($DISK_GOOD GB is better). Free some space and run the same line again. Nothing was changed."
  elif [ "$free" -lt "$DISK_GOOD" ]; then
    warn "$free GB free in $place; $DISK_GOOD GB or more is recommended."
  fi
}

# ── the folder ───────────────────────────────────────────────────────
# The folder a running or stopped stack was started from. There is one stack per machine (the
# compose project has a fixed name): a second folder would take over its containers and data.
stack_dir() {
  docker ps -a --filter label=com.docker.compose.project=agent2kb \
    --format '{{.Label "com.docker.compose.project.working_dir"}}' 2>/dev/null </dev/null \
    | sed '/^$/d' | head -1 || true
}

# cut_off_download: the folder holds a first download that ended before its files were there.
cut_off_download() {
  [ -d "$dir/.git" ] && [ ! -L "$dir/.git" ] && [ ! -e "$dir/.env" ] \
    && [ "$(git config --file "$dir/.git/config" remote.origin.url 2>/dev/null)" = "$repo" ] \
    && [ -z "$(git --git-dir="$dir/.git" for-each-ref refs/heads 2>/dev/null)" ] \
    && ! git --git-dir="$dir/.git" rev-parse --verify --quiet HEAD >/dev/null 2>&1
}

choose_dir() {
  local running parent volumes gone=""
  running="$(stack_dir)"
  if [ -n "$running" ] && [ ! -d "$running" ]; then
    warn "Containers of an earlier installation exist, but its folder is gone: $running"
    warn "They and their data are taken over by this one."
    gone=y
    running=""
  fi
  if [ -z "$dir" ]; then
    [ -n "${HOME:-}" ] || die "HOME is not set; say where to install with --dir DIR."
    dir="${running:-$HOME/agent2kb}"
    [ "$defaults" = y ] || ask dir "Folder for agent2kb" "$dir"
  fi
  # A tilde typed as an answer, or after --dir=, was not expanded by a shell.
  # shellcheck disable=SC2088
  case "$dir" in
    "~") dir="${HOME:-}" ;;
    "~/"*) dir="${HOME:-}/${dir#??}" ;;
  esac
  case "$dir" in /*) ;; *) dir="$PWD/$dir" ;; esac
  while [ "$dir" != / ] && [ "${dir%/}" != "$dir" ]; do dir="${dir%/}"; done
  ! has_control "$dir" || die "The folder's name contains a line break or another invisible character."
  if [ "$wsl" = y ]; then
    case "$dir" in
      /mnt/[a-z]|/mnt/[a-z]/*)
        die "$dir is on the Windows disk, where .env cannot be kept private." \
          "Choose a folder inside Linux, for example ~/agent2kb." ;;
    esac
  fi

  existing="" leftover=""
  if [ -d "$dir" ]; then
    (cd "$dir") 2>/dev/null || die "The folder cannot be opened: $dir"
    dir="$(cd "$dir" && pwd -P)"
    # Again: it may have been a link.
    ! has_control "$dir" || die "The folder's name contains a line break or another invisible character."
    if cut_off_download; then
      [ "$(ls -A "$dir")" = .git ] || die "An earlier download into $dir was cut off." \
        "Look at what is in that folder. If you need nothing of it, delete it and run the same line again."
      leftover=y
    elif grep -q '^name = "agent2kb"$' "$dir/pyproject.toml" 2>/dev/null; then
      existing=y
    elif [ -n "$(ls -A "$dir" 2>/dev/null)" ]; then
      die "$dir is not empty and is not agent2kb. Nothing was changed." \
        "Choose another folder: --dir DIR"
    fi
  elif [ -e "$dir" ]; then
    die "$dir exists and is not a folder. Choose another one: --dir DIR"
  fi
  if [ "$existing" != y ]; then
    parent="$dir"
    while [ ! -d "$parent" ]; do parent="$(dirname "$parent")"; done
    [ -w "$parent" ] || die "You may not write in $parent. Choose another folder: --dir DIR"
  fi

  if [ -n "$running" ]; then
    running="$(cd "$running" 2>/dev/null && pwd -P || printf '%s' "$running")"
  fi
  if [ -n "$running" ] && [ "$running" != "$dir" ]; then
    ! has_control "$running" || die "agent2kb is already installed on this machine, in a folder" \
      "whose name contains an invisible character. Rename that folder first."
    die "agent2kb is already installed on this machine, in $running" \
      "A second folder would take over its containers and data. To update or start that one:" \
      "--dir $(quoted "$running")"
  fi
  if [ "$existing" != y ] && [ -z "$running$gone" ]; then
    volumes="$(docker volume ls -q --filter label=com.docker.compose.project=agent2kb 2>/dev/null \
      </dev/null | tr '\n' ' ' || true)"
    if [ -n "$volumes" ]; then
      warn "Docker still has the data of an earlier installation: its KBs, keys and logins."
      warn "This one uses that data once it is started; nothing in it is deleted. The volumes:"
      warn "$volumes"
    fi
  fi
}

# ── the download ─────────────────────────────────────────────────────
# Only https (or a local folder): also after a redirect, and whatever the user's git settings
# replace the address with. git never asks for a password here.
protocol="https"
fetch_git() { GIT_TERMINAL_PROMPT=0 GIT_ALLOW_PROTOCOL="$protocol" git "$@" </dev/null; }

check_repo() {
  case "$repo" in
    *[@?#]*|*[[:space:][:cntrl:]]*)
      # Not repeated: it may hold a password, and git would store it in the folder.
      die "AGENT2KB_REPO must be a plain address, without a user name, password or token." ;;
    https://*) ;;
    /*)
      protocol="file"
      repo="file://$repo" ;;
    *) die "AGENT2KB_REPO must start with https:// or be the full path of a folder." ;;
  esac
}

ref_re='^[A-Za-z0-9][A-Za-z0-9._/-]*$'
check_ref() {
  [[ "$ref" =~ $ref_re ]] && [ "${ref#*..}" = "$ref" ] || die "Not a version: $ref"
  if [[ "$ref" =~ $number_re ]]; then ref="v${ref#v}"; fi
  if older "$ref" "$OLDEST"; then
    die "Version ${ref#v} has no setup script; the oldest version this can install is $OLDEST." \
      "For older ones follow docs/docker.md of that version."
  fi
}

# Says where the files come from, before anything is downloaded.
show_source() {
  local from="" at used
  [ "$repo" = "$REPO" ] || from="   (from AGENT2KB_REPO, not the project's own address)"
  say "Source:  $repo$from"
  # git also reads the settings of the folder it runs in: this one, and an existing installation.
  for at in "" ${existing:+"$dir"}; do
    used="$(git -C "${at:-.}" ls-remote --get-url "$repo" 2>/dev/null </dev/null || true)"
    if [ -n "$used" ] && [ "$used" != "$repo" ]; then
      # Not shown: it may hold a password.
      warn "Your git settings (insteadOf) replace this address by another one. To see it:
         git${at:+ -C $(quoted "$at")} ls-remote --get-url $(quoted "$repo")"
      return
    fi
  done
}

# Says what was downloaded, and whether it is what its name says.
show_result() {
  local version
  version="$(version_in "$dir")"
  say "Version: ${version:-unknown}, from ${ref_name#refs/}, commit $(git -C "$dir" rev-parse HEAD)"
  if [[ "$ref" =~ $number_re ]] && [ "$ref" != "v$version" ]; then
    warn "The tag $ref holds version ${version:-unknown}, not ${ref#v}. In a proper release the two"
    warn "are the same: do not use this unless you know why. Ask at ${repo%.git}/issues"
  fi
}

# note_image: see image_work. Without a local image and containers there is nothing to note.
note_image() {
  local note id
  note="$(image_note "$dir")"
  [ -n "$note" ] || return 0
  rm -rf "$note"
  # A note without an id, for example because docker does not answer, means "build".
  id="$(docker image ls --no-trunc --quiet "$LOCAL_IMAGE" 2>/dev/null </dev/null | head -1)" \
    || id="unknown"
  if [ -n "$id$(kb_containers)" ]; then printf '%s\n' "$id" >"$note"; fi
}

# Sets ref_name to the tag or branch and ref_hash to what it points at, or stops with what is
# wrong.
ref_name="" ref_hash=""
find_ref() {
  local found
  if ! found="$(fetch_git ls-remote "$repo" "refs/tags/$ref" "refs/heads/$ref" 2>&1)"; then
    die "Cannot reach $repo. git says:" "$found"
  fi
  case "$found" in
    *"refs/tags/$ref"*) ref_name="refs/tags/$ref" ;;
    *"refs/heads/$ref"*) ref_name="refs/heads/$ref" ;;
    *)
      if [ "$explicit" = y ]; then
        die "$repo has no version \"$ref\". Its versions: ${repo%.git}/tags"
      fi
      die "Version $VERSION, which this script installs, is not published at $repo yet." \
        "Try again later, or choose another one with --version: ${repo%.git}/tags" ;;
  esac
  ref_hash="$(printf '%s\n' "$found" | sed -n "s|^\([0-9a-f]\{40,\}\)[[:space:]]*$ref_name\$|\1|p")"
}

# get_ref: fetches ref_name into the repository in $dir and checks it out, detached: a branch of
# yours is not moved, and git itself refuses to overwrite a changed file.
get_ref() {
  local depth="--depth=1" target
  # In a full clone, --depth would cut off the history that is already there.
  if [ "$1" = update ] && [ "$(git -C "$dir" rev-parse --is-shallow-repository)" != true ]; then
    depth="--no-tags"
  fi
  if [ "${ref_name#refs/tags/}" != "$ref_name" ]; then
    # Stored under its own name; git refuses to replace a tag that is here already.
    fetch_git -C "$dir" fetch --quiet "$depth" "$repo" "$ref_name:$ref_name" || return 1
    target="$ref_name"
  else
    target="refs/remotes/origin/$ref"
    fetch_git -C "$dir" fetch --quiet "$depth" "$repo" "+$ref_name:$target" || return 1
  fi
  git -C "$dir" -c advice.detachedHead=false checkout --quiet --detach "$target^{commit}" </dev/null
}

# A download that fails or is interrupted leaves nothing: half of it would look like someone
# else's folder to the next run. The folder was not there before, or was empty.
created=""
# shellcheck disable=SC2329  # called by the trap
remove_partial() {
  if [ "$created" = y ]; then rm -rf "$dir"
  # The folder was yours, and empty: only what is in it goes.
  else find "$dir" -mindepth 1 -maxdepth 1 -exec rm -rf {} +
  fi
}

install_new() {
  say ""
  say "Downloading agent2kb ${ref#v} into $dir"
  show_source
  if [ "$leftover" = y ]; then
    say "An earlier download into this folder was cut off; it starts again."
    rm -rf "$dir/.git"
  fi
  [ -d "$dir" ] || created=y
  mkdir -p "$dir" || die "The folder cannot be made: $dir"
  trap remove_partial EXIT
  # autocrlf: Windows line endings would break the scripts, in WSL and in the image.
  if ! { git -c init.defaultBranch=main init --quiet "$dir" </dev/null \
    && git -C "$dir" config core.autocrlf false \
    && git -C "$dir" remote add origin "$repo" \
    && note_image && get_ref new; }; then
    die "The download failed (see above). Run the same line again."
  fi
  trap - EXIT
  show_result
  [ -f "$dir/scripts/docker-setup.sh" ] || die "\"$ref\" has no scripts/docker-setup.sh (in $dir)."
}

# ── an existing installation ─────────────────────────────────────────
same_repo() {
  local a b
  a="$(git -C "$dir" config --get remote.origin.url 2>/dev/null || true)"
  a="${a%/}" b="${repo%/}"
  a="${a%.git}" b="${b%.git}"
  # A clone over ssh, or of the bare path, is the same repository.
  case "$a" in
    git@*:*) a="${a#git@}"; a="https://${a%%:*}/${a#*:}" ;;
    ssh://git@*) a="https://${a#ssh://git@}" ;;
    /*) a="file://$a" ;;
  esac
  [ "$a" = "$b" ]
}

# Prints why the folder must not be updated from here; nothing when it can be.
update_blocker() {
  if [ ! -e "$dir/.git" ]; then echo "it was not downloaded with git"
  elif ! git -C "$dir" rev-parse --verify --quiet HEAD >/dev/null 2>&1; then
    echo "git cannot read it (try: git -C $(quoted "$dir") status)"
  elif [ -n "$(git -C "$dir" status --porcelain --untracked-files=no 2>/dev/null)" ]; then
    echo "files in it were changed (see: git -C $(quoted "$dir") status)"
  elif ! same_repo; then echo "it comes from another repository than $repo"
  elif [ -z "$(git -C "$dir" for-each-ref --count=1 --contains HEAD)" ]; then
    echo "it has commits that no branch holds"
  fi
}

compose() { (cd "$dir" && docker compose "$@" </dev/null); }

start_stack() {
  say ""
  say "Starting agent2kb (docker compose up -d)"
  compose up -d || die "It did not start (see above). What to look at, in $dir:" \
    "docker compose ps -a                 which service failed" \
    "docker compose logs <service>        why" \
    "docs/docker.md, \"Start it\"" "Then: docker compose up -d"
  image_done "$dir"
}

next_steps() { bash "$dir/scripts/docker-setup.sh" --next </dev/null; }

update() {
  local had noted=""
  find_ref
  had="$(git -C "$dir" rev-parse --verify --quiet "refs/tags/$ref" || true)"
  if [ "${ref_name#refs/tags/}" != "$ref_name" ] && [ -n "$had" ] && [ "$had" != "$ref_hash" ]; then
    die "Version ${ref#v} is not the same as when this folder first got it: its tag was moved." \
      "A release should never change, so it is not installed. Ask at ${repo%.git}/issues"
  fi
  say ""
  say "Updating $dir to ${ref#v}"
  show_source
  [ ! -e "$(image_note "$dir")" ] || noted=y
  # Before the files change: whatever stops the update after that, the next run knows.
  note_image
  if ! get_ref update; then
    [ "$noted" = y ] || image_done "$dir"
    die "The update failed (see above); the folder is as it was."
  fi
  show_result
  [ -f "$dir/scripts/docker-setup.sh" ] || die "\"$ref\" has no scripts/docker-setup.sh (in $dir)."
  updated=y
}

# image_version: the version in the tag of the published image in .env, if it is one.
image_version() {
  local tag
  tag="$(named_image "$dir")"
  tag="${tag%@*}"
  tag="${tag##*:}"
  if [[ "$tag" =~ $number_re ]]; then printf '%s' "${tag#v}"; fi
}
# image_fits VERSION: `up` starts that version with the image in .env.
image_fits() { own_image "$dir" || [ "$(image_version)" = "$1" ]; }
show_renewal() {
  local version
  version="$(version_in "$dir")"
  say ""
  if [ "$updated" = y ] || [ -n "$(image_work "$dir")" ]; then say "The new version is used after:"
  else say "Containers that were started earlier may run an older image. To bring them to $version:"
  fi
  say "  cd $(quoted "$dir")"
  if own_image "$dir"; then
    say "  docker compose build kb && docker compose up -d"
    return
  fi
  if ! image_fits "$version"; then
    say "  (first set A2KB_IMAGE in .env to version $version)"
    [ -n "$(image_version)" ] || say "  (the name there now does not say which version it is, so it cannot be checked)"
  fi
  say "  docker compose pull && docker compose up -d"
}

# Not `up --build`: with a published image in .env that would give a local build the name of the
# published one.
renew_and_start() {
  trap 'printf "\nInterrupted before it was done. Run the same line again to go on.\n" >&2
    exit 130' INT
  if own_image "$dir"; then
    say ""
    say "Building the image (several minutes, or seconds when nothing changed; a running stack keeps"
    say "running meanwhile)"
    compose build kb || die "The build failed (see above). The containers and your data were not touched." \
      "Run the same line again to go on, or:" \
      "cd $(quoted "$dir") && docker compose build kb && docker compose up -d" \
      "The last command alone starts the image that is already here, which may be older."
  fi
  start_stack
  trap - INT
  next_steps
}

handle_existing() {
  local installed blocker="" offer="" choice="" n work start_text
  installed="$(version_in "$dir")"
  say ""
  say "agent2kb ${installed:-(unknown version)} is already in $dir."
  if [ "$explicit" = y ]; then
    [ "$ref" = "v$installed" ] || offer=y
  elif older "$installed" "$VERSION"; then offer=y
  elif older "$VERSION" "$installed"; then
    say "That is newer than this script's version ($VERSION), so it is not changed."
  fi
  if [ "$offer" = y ]; then
    blocker="$(update_blocker)"
    if [ -n "$blocker" ]; then
      offer=""
      say "Version ${ref#v} is available, but this folder is not updated: $blocker."
      [ "$update" != y ] || die "Not updated."
    fi
  fi
  work="$(image_work "$dir")"
  if [ "$work" = build ]; then
    say "Its image is not built yet: the one on this machine is of another version."
  elif [ "$work" = start ]; then
    say "Its image is built, but the containers still run another version."
  elif ! image_fits "$installed"; then
    if [ -n "$(image_version)" ]; then
      say "But .env names the image of another version: $(named_image "$dir")"
    else say "The image in .env does not say which version it is: $(named_image "$dir")"
    fi
  elif [ "$update" = y ] && [ "$offer" != y ]; then
    say "The files in it are of that version already."
  fi

  if [ ! -f "$dir/scripts/docker-setup.sh" ] && [ "$offer" != y ]; then
    die "Version $installed has no setup script. docs/docker.md in that folder says how to start it."
  fi

  # No .env: an installation that stopped before its questions were answered.
  if [ ! -e "$dir/.env" ]; then
    if [ "$offer" = y ] && [ "$defaults" != y ] && [ "$update" != y ]; then
      ask choice "Update it to ${ref#v} first (y/n)" y
      case "$choice" in [yY]*) ;; *) offer="" ;; esac
    fi
    [ "$offer" != y ] || update
    run_setup
    return
  fi

  if [ "$update" = y ]; then
    [ "$offer" != y ] || update
    if ! image_fits "$(version_in "$dir")"; then
      # Which image to use is your setting, and .env is never changed here.
      show_renewal
      [ "$start" != y ] || die "Not started: see above. To start the image in .env as it is, leave" \
        "out --update."
    elif [ "$start" = n ] || { [ "$defaults" = y ] && [ "$start" != y ]; }; then
      show_renewal
      [ "$updated" = y ] || [ -n "$work" ] || next_steps
    else renew_and_start
    fi
    return
  fi
  if [ "$defaults" = y ] || [ -n "$start" ]; then
    [ "$offer" != y ] || say "Version ${ref#v} is available: add --update."
    if [ "$start" = y ]; then renew_and_start; else say "Nothing was changed."; next_steps; fi
    return
  fi

  say ""
  n=0
  if [ "$offer" = y ]; then
    n=1
    if image_fits "${ref#v}"; then say "  1) update to ${ref#v} and start (keeps .env and your data)"
    else say "  1) update the files to ${ref#v}, and show how to change the image in .env and start"
    fi
  fi
  start_text="start it as it is"
  ! own_image "$dir" || start_text="build its image and start it (quick when nothing changed)"
  say "  $((n + 1))) $start_text"
  say "  $((n + 2))) answer the setup questions again (the old .env is kept as a backup)"
  say "  $((n + 3))) nothing, only show the next steps"
  while :; do
    ask choice "Choose 1-$((n + 3))" 1
    case "$choice" in [1-4]) ;; *) choice=0 ;; esac
    case "$((choice - n))" in
      0)
        if [ "$n" = 1 ]; then
          update
          if image_fits "$(version_in "$dir")"; then renew_and_start; else show_renewal; fi
          return
        fi ;;
      1) renew_and_start; return ;;
      2) run_setup; return ;;
      3) next_steps; return ;;
    esac
    say "Choose a number from 1 to $((n + 3))."
  done
}

# ── the questions ────────────────────────────────────────────────────
run_setup() {
  say ""
  if [ "$defaults" = y ]; then
    set -- --defaults
  else
    set --
  fi
  case "$start" in y) set -- "$@" --start ;; n) set -- "$@" --no-start ;; esac
  if [ "$defaults" = y ]; then
    bash "$dir/scripts/docker-setup.sh" "$@" </dev/null
  else
    bash "$dir/scripts/docker-setup.sh" "$@" <&3
  fi
}

dir="" ref="" repo="" defaults="" start="" update="" updated="" explicit="" existing=""
main() {
  dir="${AGENT2KB_DIR:-}" ref="${AGENT2KB_VERSION:-}" repo="${AGENT2KB_REPO:-$REPO}"
  while [ "$#" -gt 0 ]; do
    case "$1" in
      --dir|--version)
        [ -n "${2:-}" ] || die "$1 needs a value (see --help)."
        if [ "$1" = --dir ]; then dir="$2"; else ref="$2"; fi
        shift ;;
      --dir=?*) dir="${1#*=}" ;;
      --version=?*) ref="${1#*=}" ;;
      --defaults) defaults=y ;;
      --start) start=y ;;
      --no-start) start=n ;;
      --update) update=y ;;
      -h|--help) usage; return ;;
      *) die "Unknown option: $1 (see --help)." ;;
    esac
    shift
  done
  [ -z "$ref" ] || explicit=y
  ref="${ref:-$VERSION}"
  check_ref
  check_repo

  say "agent2kb installer. It downloads into one folder, asks a few questions and starts Docker"
  say "containers. It does not use sudo and changes nothing else."
  check_platform
  if [ "$defaults" != y ] && ! open_terminal; then
    die "There is no terminal to ask questions in. Nothing was changed." \
      "To install without questions, add --defaults (and --start to start it):" \
      "curl -fsSL $SCRIPT_URL | bash -s -- --defaults --start"
  fi
  check_tools
  choose_dir
  check_disk
  if [ "$existing" = y ]; then
    handle_existing
  else
    find_ref
    install_new
    run_setup
  fi
}

main "$@"
exit
}
