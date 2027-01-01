#!/usr/bin/env bash
# Asks a few questions and writes .env for the Docker backend, then (if you agree) starts it.
#
#   ./scripts/docker-setup.sh              # interactive
#   ./scripts/docker-setup.sh --defaults   # no questions: research + sample KB, claude, en
#   ./scripts/docker-setup.sh --next       # only show the next steps for the .env you have
#
# Every answer can be changed later in .env (see .env.example for all settings). An existing
# .env is never overwritten in place: it is kept as .env.bak-<date-time> first, and its
# settings that this script does not ask about are carried over. Secrets you type (an API
# key) are not echoed and not printed back.
#
# It must also run with bash 3.2 and the BSD tools of macOS.
set -euo pipefail
# Text is handled as bytes: in a UTF-8 locale a pattern does not match a line that holds any
# other encoding (and BSD sed refuses it), and such a line of .env would be lost.
export LC_ALL=C
# Variables that point git at another repository (set in git hooks and by some dotfile tools)
# would make the commands here read and change that one.
unset GIT_DIR GIT_WORK_TREE GIT_INDEX_FILE GIT_COMMON_DIR GIT_OBJECT_DIRECTORY GIT_PREFIX \
  GIT_ALTERNATE_OBJECT_DIRECTORIES GIT_NAMESPACE GIT_SHALLOW_FILE GIT_GRAFT_FILE GIT_CONFIG \
  GIT_REPLACE_REF_BASE GIT_NO_REPLACE_OBJECTS GIT_IMPLICIT_WORK_TREE

# Where released images and agent2reader's source live. Each is used only when it is really
# there: a tag without a published image, or a repository that cannot be reached, falls back
# to building here (agent2kb) or asking for a source (the reader).
IMAGE_REGISTRY="ghcr.io/jcaol"
A2READER_GIT="https://github.com/jcaol/agent2reader.git"
A2READER_VERSION="0.3.4"
INSTALL_URL="https://raw.githubusercontent.com/jcaol/agent2kb/main/install.sh"

here="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
# The image tag that matches this checkout: its own version.
A2KB_VERSION="$(sed -n 's/^version = "\(.*\)"$/\1/p' "$here/pyproject.toml" 2>/dev/null | head -1)"
env_file="$here/.env"
defaults=0
start=""
only_next=""

usage() { sed -n '2,11p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'; }
for arg in "$@"; do
  case "$arg" in
    --defaults) defaults=1 ;;
    --start) start=y ;;
    --no-start) start=n ;;
    --next) only_next=y ;;
    -h|--help) usage; exit 0 ;;
    *) echo "unknown option: $arg (try --help)" >&2; exit 2 ;;
  esac
done

say() { printf '%s\n' "$*"; }
warn() { printf 'WARNING: %s\n' "$*" >&2; }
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
if has_control "$here"; then
  echo "The path of this folder contains a line break or another invisible character." >&2
  echo "Nothing was changed; rename the folder and run this again." >&2
  exit 2
fi

# ask VAR "question" "default": the answer, or the default on Enter / with --defaults.
ask() {
  local _ask_out=""
  if [ "$defaults" = 1 ]; then
    _ask_out="${3:-}"
  else
    read -r -p "$2${3:+ [$3]}: " _ask_out || true
    _ask_out="${_ask_out:-${3:-}}"
  fi
  printf -v "$1" '%s' "$_ask_out"
}

# yes VAR "question" y|n
yes_no() {
  local _yn_answer
  while :; do
    ask _yn_answer "$2 (y/n)" "$3"
    case "$_yn_answer" in
      [yY]*) printf -v "$1" y; return ;;
      [nN]*) printf -v "$1" n; return ;;
    esac
    say "Please answer y or n."
  done
}

# secret VAR "question": read without echo; never printed.
secret() {
  local _secret_in=""
  if [ "$defaults" != 1 ]; then
    read -r -s -p "$2: " _secret_in || true
    echo
  fi
  printf -v "$1" '%s' "$_secret_in"
}

# envval KEY VALUE: the value for .env, bare when safe, otherwise single-quoted (compose takes
# everything inside literally, but a quote or a final backslash would end or extend it).
# Call it as `x="$(envval ...)" || exit`: inside `echo "$(...)"` its failure would go unseen.
bare_re='^[A-Za-z0-9._:/@,+-]*$'
envval() {
  if [[ "$2" =~ $bare_re ]]; then printf '%s' "$2"
  elif [[ "$2" != *"'"* && "$2" != *\\ ]]; then printf "'%s'" "$2"
  else
    echo "$1: the value contains a single quote or ends in a backslash, which this script" >&2
    echo "cannot write. Nothing was changed; set $1 in .env by hand instead." >&2
    exit 2
  fi
}

# The settings this script writes. Every other line of an existing .env is carried over.
managed_keys=" KB_NAMES KB_SAMPLE KB_LLM KB_LLM_API_KEY KB_LLM_OLLAMA_HOST KB_LANGUAGE \
COMPOSE_PROFILES DOMAIN ACME_EMAIL A2KB_IMAGE A2READER_IMAGE A2READER_SOURCE "

# quoted_end TEXT QUOTE: how much of TEXT, which starts inside a quoted value, belongs to it,
# the closing quote included; 0 when it does not close here. As in Compose's own parser, and
# for both kinds of quote, a backslash takes the next character with it: \" does not close the
# value, \\" does.
quoted_end() {
  local i=0
  while [ "$i" -lt "${#1}" ]; do
    case "${1:i:1}" in
      \\) i=$((i + 1)) ;;
      "$2") echo $((i + 1)); return ;;
    esac
    i=$((i + 1))
  done
  echo 0
}

# Reads the existing .env as text (never sourced), by the rules of Compose's parser, into:
#   kept_lines, kept_names   settings this script does not manage, verbatim
#   kept_unnamed             how many of those have a name that is not in .env.example
#   not_settings             how many lines are neither a setting nor a comment
#   old_names                the managed settings it had
#   old_key_line, old_llm    its API key line, verbatim, and its KB_LLM
#   old_kbs, old_sample, old_profiles, old_domain   the values that --next needs
kept_lines="" kept_names="" kept_unnamed=0 not_settings=0 old_names=" " old_key_line="" old_llm=""
old_kbs="" old_sample="" old_profiles="" old_domain=""
# Only names that .env.example has are shown. Anything else before a `=` may be a pasted key
# (base64 ends in `=`), and is only counted.
known_names=" $(sed -n 's/^#\{0,1\} *\([A-Z_][A-Z0-9_]*\)=.*/\1/p' "$here/.env.example" 2>/dev/null \
  | tr '\n' ' ' || true)"
read_existing() {
  local line entry key value quote end head rest="" number=0 start
  local key_re='^[[:space:]]*(export[[:space:]]+)?([^[:space:]=:#][^[:space:]=:]*)[[:space:]]*[=:](.*)$'
  local comment_re='^[[:space:]]*(#.*)?$'
  local bom=$'\xef\xbb\xbf' # the byte order mark some Windows editors write
  while [ -n "$rest" ] || IFS= read -r line || [ -n "$line" ]; do
    if [ -n "$rest" ]; then line="$rest"; else number=$((number + 1)); fi
    rest=""
    line="${line#"$bom"}"
    [[ "$line" =~ $comment_re ]] && continue
    if ! [[ "$line" =~ $key_re ]]; then
      not_settings=$((not_settings + 1))
      continue
    fi
    key="${BASH_REMATCH[2]}"
    value="${BASH_REMATCH[3]}"
    value="${value#"${value%%[![:space:]]*}"}"
    entry="$line"
    quote="${value:0:1}"
    if [ "$quote" = '"' ] || [ "$quote" = "'" ]; then
      head="${line%"$value"}$quote"
      line="${value:1}"
      entry="$head" value="" start="$number"
      # A quoted value may continue on the following lines.
      while end="$(quoted_end "$line" "$quote")"; [ "$end" = 0 ]; do
        entry="$entry$line"$'\n' value="$value$line"
        if ! IFS= read -r line && [ -z "$line" ]; then
          echo "The value in line $start of the existing .env has no closing quote, so Compose" >&2
          echo "cannot read that file. Nothing was changed; correct it and run this again." >&2
          exit 2
        fi
        number=$((number + 1))
      done
      entry="$entry${line:0:end}"
      value="$value${line:0:end-1}"
      rest="${line:end}"
      # What follows the closing quote is a comment, or the next setting.
      if [[ "$rest" =~ $comment_re ]]; then
        entry="$entry$rest"
        rest=""
      fi
    else
      case "$value" in "#"*) value="" ;; *) value="${value%% #*}" ;; esac
      value="${value%"${value##*[![:space:]]}"}"
    fi
    if [[ "$managed_keys" != *" $key "* ]]; then
      kept_lines="$kept_lines$entry"$'\n'
      if [[ "$known_names" != *" $key "* ]]; then
        kept_unnamed=$((kept_unnamed + 1))
      elif [[ " $kept_names " != *" $key "* ]]; then
        kept_names="${kept_names:+$kept_names }$key"
      fi
      continue
    fi
    [[ "$old_names" == *" $key "* ]] || old_names="$old_names$key "
    case "$key" in
      KB_LLM) old_llm="$(printf '%s' "$value" | tr '[:upper:]' '[:lower:]')" ;;
      KB_NAMES) old_kbs="$value" ;;
      KB_SAMPLE) old_sample="$value" ;;
      COMPOSE_PROFILES) old_profiles="$value" ;;
      DOMAIN) old_domain="$value" ;;
      KB_LLM_API_KEY) old_key_line=""; [ -z "$value" ] || old_key_line="$entry" ;;
    esac
  done <"$env_file"
}

# for_display VALUE: what may be shown of it. Of an address that is scheme, host and path, never
# a sign-in, query or fragment. A sign-in ends at the last `@` before the first `/`, `?` or `#`.
# With an `@` after that, it may be a password that contains one of those: nothing is shown.
for_display() {
  local rest="$1" scheme="" host path user
  case "$rest" in
    *://*) scheme="${rest%%://*}://"; rest="${rest#*://}" ;;
    /*) printf '%s' "$rest"; return ;; # a folder
  esac
  host="${rest%%[/?#]*}"
  path="${rest#"$host"}"
  case "$path" in *@*) printf '%s<hidden>' "$scheme"; return ;; esac
  path="${path%%[?#]*}"
  if [ -z "$scheme" ]; then
    # git@host:path, or an e-mail address; any other user name may be a token.
    user="${host%@*}"
    case "$host" in
      *@*) case "$user" in *[:@]*) printf '<hidden>'; return ;; esac ;;
    esac
    case "$host$path" in
      git@*) ;;
      *@*[:/]*) host="${host##*@}" ;;
    esac
    printf '%s%s' "$host" "$path"
    return
  fi
  printf '%s%s%s' "$scheme" "${host##*@}" "$path"
}

name_re='^[a-z0-9][a-z0-9-]{1,62}$'
domain_re='^([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}$'

# Filled by ask() and yes_no(), through printf -v.
kb_names="" want_sample="" choice="" language="" want_reader="" domain=""

[ ! -e "$env_file" ] || read_existing

quick() { if command -v timeout >/dev/null 2>&1; then timeout 20 "$@"; else "$@"; fi; }

# ── next steps ───────────────────────────────────────────────────────
# The whole list, from: kb_names kb_sample llm has_key want_reader domain (each as asked below),
# started (y/n), work (see image_work), and first_time=y when no stack can have stored its settings yet.
# tests/test_next_steps.py checks every command in it against the CLI and the compose file.
next_steps() {
  local first="${kb_names%%,*}" n=0 names
  local kb="docker compose exec kb" start_line="docker compose up -d" renew="docker compose pull"
  if own_image "$here"; then
    renew="docker compose build kb"
    start_line="$renew && $start_line"
  fi
  step() { n=$((n + 1)); say ""; say "$n. $*"; }
  run() { say "     $*"; }

  say ""
  say "What next"
  say "========="
  say "Type these commands in the agent2kb folder:  cd $(quoted "$here")"

  if [ -n "$domain" ]; then
    names="s3.$domain mcp.$domain"
    [ "$want_reader" != y ] || names="$names read.$domain"
    step "At your DNS provider, point these names at this machine, and open ports 80 and 443"
    say "   (the certificates then come by themselves):"
    run "$names"
  fi
  if [ -z "$has_key" ]; then
    case "$llm" in
      gemini|groq|openrouter)
        step "Get an API key from $llm and add it to the file .env here (for example: nano .env) as this line:"
        run "KB_LLM_API_KEY=<your key>"
        if [ "$first_time" != y ]; then
          say "   Add this line too, so that the running installation takes the key over:"
          run "KB_RECONFIGURE=1"
          say "   Then run this, and delete the KB_RECONFIGURE line again:"
          run "docker compose up -d"
        fi ;;
    esac
  fi
  if [ "$work" = build ]; then
    step "Build the image of this version (the one on this machine is of another) and start it:"
    run "$start_line"
  elif [ "$work" = start ]; then
    step "Start the new image:"
    run "docker compose up -d"
  elif [ "$started" != y ]; then
    step "Start it (the first time takes several minutes when the image is built here):"
    run "$start_line"
  fi
  case "$llm" in
    claude)
      step "Log in to Claude Code, once: open the link it shows, then paste the code back"
      run "$kb claude auth login" ;;
    codex)
      step "Log in to Codex, once: open the link it shows and enter the code"
      run "$kb codex login --device-auth" ;;
    ollama)
      say ""
      say "   No login is needed for Ollama. It must be running, and the check below says which"
      say "   model to pull if it is not there yet." ;;
    *)
      say ""
      say "   No login is needed: $llm uses the API key in .env." ;;
  esac

  # The keys here are limited to one KB, so doctor cannot look at the bucket itself and says so.
  step "Check that everything works. A line with ✗ says what to do; a ! about the bucket is normal:"
  run "$kb a2kb -p $first doctor --read-only"

  if [ -n "$kb_sample" ]; then
    step "Ask the sample KB a question. It is about an invented project and already has pages:"
    run "$kb a2kb -p $kb_sample query \"What is the codename of the alpha project?\""
    if [ "$want_reader" = y ]; then
      say "   To see its pages, open the reader (step $((n + 2)))."
    else
      say "   To see its pages in Obsidian (add --show-secret for the key):"
      run "$kb a2kb connect obsidian $kb_sample"
    fi
  fi

  step "Add your first source, any web page, and turn it into a wiki page:"
  run "$kb a2kb -p $first ingest --url https://en.wikipedia.org/wiki/Knowledge_base"
  run "$kb a2kb -p $first compile"
  say "   Later you only add sources: they are compiled every 15 minutes."

  if [ "$want_reader" = y ]; then
    step "Read in the browser. This shows the address, the user name and the password:"
    run "$kb a2kb connect reader --show-secret"
    [ -n "$domain" ] \
      || say "   The address works on this machine only; for others see docs/reader.md."
  fi

  step "Connect Obsidian and your AI agent (add --show-secret to see the key and the token):"
  run "$kb a2kb connect obsidian $first"
  run "$kb a2kb connect agent $first"

  say ""
  say "Stop:    docker compose stop       (nothing is lost)"
  say "Start:   docker compose up -d"
  say "Update:  curl -fsSL $INSTALL_URL | bash -s -- --dir $(quoted "$here")"
  say "After a change of your own to these files or to the image in .env:"
  say "         $renew && docker compose up -d"
  say "Help:    docs/start-here.md, docs/docker.md"
  say "This list again:  ./scripts/docker-setup.sh --next"
}

# names_in_env NAME VALUE: the KB names in VALUE, with commas. One that is not valid stops here,
# as it does in the containers; it is not repeated, since it may hold anything.
names_in_env() {
  local n names="" parts
  # Not a loop over $2: that would also replace a `*` by the files in this folder.
  IFS=' ' read -r -a parts <<<"$(printf '%s' "$2" | tr ',[:space:]' ' ')"
  for n in ${parts[@]+"${parts[@]}"}; do
    if ! [[ "$n" =~ $name_re && "$n" != super ]]; then
      echo "$1 in .env holds a name that is not valid. Use lowercase letters, digits and '-'," >&2
      echo "2-63 characters, starting with a letter or digit." >&2
      exit 2
    fi
    names="${names:+$names,}$n"
  done
  printf '%s' "$names"
}

# The answers, taken from an existing .env (edited by hand, perhaps) instead of from questions.
answers_from_env() {
  kb_names="$(names_in_env KB_NAMES "$old_kbs")" || exit
  kb_names="${kb_names:-research}"
  kb_sample="$(names_in_env KB_SAMPLE "$old_sample")" || exit
  kb_sample="${kb_sample%%,*}"
  llm="$(printf '%s' "${old_llm:-claude}" | tr '[:upper:]' '[:lower:]')"
  case "$llm" in
    claude|codex|gemini|groq|openrouter|ollama) ;;
    *)
      echo "KB_LLM in .env is not one of claude, codex, gemini, groq, openrouter, ollama." >&2
      exit 2 ;;
  esac
  has_key="${old_key_line:+y}"
  want_reader=n domain=""
  # As compose reads it: spaces do not count, and * means every profile.
  old_profiles="$(printf '%s' "$old_profiles" | tr -d '[:space:]')"
  [ "$old_profiles" != "*" ] || old_profiles="reader,https"
  old_domain="$(printf '%s' "$old_domain" | tr '[:upper:]' '[:lower:]')"
  case ",$old_profiles," in *,reader,*) want_reader=y ;; esac
  case ",$old_profiles," in *,https,*) [[ "$old_domain" =~ $domain_re ]] && domain="$old_domain" ;; esac
  first_time=n started=n
  work="$(image_work "$here")"
  if [ -n "$(cd "$here" && quick docker compose ps -q --status running kb 2>/dev/null </dev/null)" ]
  then started=y
  fi
}

if [ "$only_next" = y ]; then
  if [ ! -e "$env_file" ]; then
    echo "There is no .env yet. Run ./scripts/docker-setup.sh first: it asks a few questions." >&2
    exit 2
  fi
  answers_from_env
  next_steps
  exit 0
fi

say "agent2kb Docker setup: writes $env_file"
say ""

# ── checks (warnings only) ───────────────────────────────────────────
if ! command -v docker >/dev/null 2>&1; then
  warn "docker is not installed or not on PATH; install Docker Engine first (docs/docker.md)."
elif ! docker compose version >/dev/null 2>&1; then
  warn "'docker compose' (Compose v2) is missing; it is needed to start the stack."
fi

# ── knowledge bases ──────────────────────────────────────────────────
say "Your knowledge bases: one KB = one Obsidian vault, one MCP server, one set of cron jobs."
while :; do
  ask kb_names "KB names, separated by commas" "research"
  kb_names="$(printf '%s' "$kb_names" | tr ' ' ',' | tr -s ',' | sed 's/^,//; s/,$//')"
  bad=""
  IFS=',' read -r -a parts <<<"$kb_names"
  for n in ${parts[@]+"${parts[@]}"}; do
    [[ "$n" =~ $name_re && "$n" != super ]] || bad="$bad $n"
  done
  [ -z "$bad" ] && [ -n "$kb_names" ] && break
  say "Not valid:${bad:- (empty)}. Use lowercase letters, digits and '-', 2-63 characters."
  [ "$defaults" = 1 ] && exit 2
done

yes_no want_sample "Add a sample KB (a fictional project, already compiled, no LLM use) to try things" y
kb_sample=""
if [ "$want_sample" = y ]; then
  kb_sample="sample"
  [[ ",$kb_names," == *",sample,"* ]] && kb_sample="sample-kb"
fi

# ── LLM ──────────────────────────────────────────────────────────────
say ""
say "Who compiles your sources into wiki pages? Cloud providers receive the content (docs/privacy.md)."
say "  1) claude      Claude Code login, no API key (log in once after start)"
say "  2) codex       Codex login, no API key"
say "  3) gemini      API key"
say "  4) groq        API key"
say "  5) openrouter  API key"
say "  6) ollama      local and private, Ollama on this machine"
while :; do
  ask choice "Choose 1-6" "1"
  case "$choice" in
    1|claude) llm=claude ;; 2|codex) llm=codex ;; 3|gemini) llm=gemini ;;
    4|groq) llm=groq ;; 5|openrouter) llm=openrouter ;; 6|ollama) llm=ollama ;;
    *) say "Choose a number from 1 to 6."; continue ;;
  esac
  break
done
api_key=""
ollama_host=""
# A key belongs to one provider and must not be sent to another. Only an unchanged KB_LLM
# tells whose key it is.
if [ -n "$old_key_line" ] && [ "$old_llm" != "$llm" ]; then
  old_key_line=""
  say "The API key in the existing .env is not carried over: it was not set for $llm."
fi
case "$llm" in
  gemini|groq|openrouter)
    if [ -n "$old_key_line" ]; then
      secret api_key "API key for $llm (not shown; Enter to keep the one in .env)"
    else
      secret api_key "API key for $llm (not shown; Enter to add it to .env later)"
      [ -n "$api_key" ] \
        || warn "No API key: nothing can be compiled until you add it (the steps at the end say how)."
    fi ;;
  ollama)
    ask ollama_host "Ollama address, as seen from the containers" "http://host.docker.internal:11434" ;;
esac

ask language "Language of wiki pages and answers (en, de, es, fr, ja, ko, ... or any language)" "en"

# ── reader and HTTPS ─────────────────────────────────────────────────
say ""
yes_no want_reader "Run agent2reader, a browser reader for your KBs (read-only keys)" y
say ""
say "A domain gives HTTPS (needed for phones and other devices): s3.<domain>, mcp.<domain>"
say "and, with the reader, read.<domain>, each with a DNS record pointing here; ports 80/443 open."
while :; do
  ask domain "Domain (Enter for none: this machine only)" ""
  domain="$(printf '%s' "$domain" | tr '[:upper:]' '[:lower:]')"
  [ -z "$domain" ] || [[ "$domain" =~ $domain_re ]] && break
  say "Not a host name like kb.example.com."
  [ "$defaults" = 1 ] && exit 2
done
acme_email=""
[ -n "$domain" ] && ask acme_email "E-mail for certificate notices (optional)" ""

# ── images ───────────────────────────────────────────────────────────
# A registry answers for a published image without pulling it; a reachable repository lists
# the tag. Both are quiet, short and optional: offline, everything is built here.
published() { [ -n "$IMAGE_REGISTRY" ] && quick docker manifest inspect "$1" >/dev/null 2>&1; }
has_tag() {
  [ -n "$A2READER_GIT" ] && command -v git >/dev/null 2>&1 \
    && GIT_TERMINAL_PROMPT=0 quick git ls-remote --exit-code --tags "$A2READER_GIT" "$1" \
      >/dev/null 2>&1
}

# Published images are used only when you say so, never with --defaults (which builds here):
# they are prebuilt code from the registry, verifiable with `gh attestation verify`.
use_images=n
reader_image=""
offer=""
[ -n "$A2KB_VERSION" ] && published "$IMAGE_REGISTRY/agent2kb:$A2KB_VERSION" \
  && offer="$IMAGE_REGISTRY/agent2kb:$A2KB_VERSION"
[ "$want_reader" = y ] && published "$IMAGE_REGISTRY/agent2reader:$A2READER_VERSION" \
  && offer="$offer $IMAGE_REGISTRY/agent2reader:$A2READER_VERSION"
if [ -n "$offer" ] && [ "$defaults" != 1 ]; then
  say ""
  say "Published images (prebuilt, with provenance; docs/docker.md shows how to verify them):"
  for image in $offer; do say "  $image"; done
  yes_no use_images "Use them (starts in a minute; otherwise built here, several minutes)" n
fi
kb_image=""
if [ "$use_images" = y ]; then
  for image in $offer; do
    case "$image" in
      */agent2kb:*) kb_image="$image" ;;
      */agent2reader:*) reader_image="$image" ;;
    esac
  done
fi

# Without a published image the reader is built by `up` from its source (A2READER_SOURCE).
reader_source=""
if [ "$want_reader" = y ] && [ -z "$reader_image" ]; then
  if docker image inspect agent2reader:local >/dev/null 2>&1; then
    say "Using the agent2reader:local image already on this machine."
  else
    default_source=""
    has_tag "v$A2READER_VERSION" && default_source="$A2READER_GIT#v$A2READER_VERSION"
    say ""
    say "agent2reader is built here on the first start (a few minutes). Its source: a git URL"
    say "with a tag (https://.../agent2reader.git#v$A2READER_VERSION) or the folder of a checkout."
    while :; do
      ask reader_source "agent2reader source (Enter for none: leave the reader off for now)" \
        "$default_source"
      case "$reader_source" in
        "") break ;;
        https://*|git@*) break ;;
        *)
          reader_source="${reader_source/#\~/$HOME}"
          if [ -f "$reader_source/Dockerfile" ]; then
            reader_source="$(cd "$reader_source" && pwd)"
            break
          fi
          say "No Dockerfile in '$(for_display "$reader_source")'."
          say "Give an agent2reader checkout or a git URL (https://... or git@...)."
          [ "$defaults" = 1 ] && { reader_source=""; break; }
          ;;
      esac
    done
    if [ -z "$reader_source" ]; then
      want_reader=n
      say "The reader stays off. To add it later: set A2READER_SOURCE (or A2READER_IMAGE) and"
      say "COMPOSE_PROFILES=reader in .env, then docker compose up -d (docs/reader.md)."
    fi
  fi
fi

profiles=""
[ "$want_reader" = y ] && profiles="reader"
[ -n "$domain" ] && profiles="${profiles:+$profiles,}https"

# ── write .env ───────────────────────────────────────────────────────
# Every line is made here, before anything is written: a value that cannot be written stops the
# script while the old .env is still in place.
settings="" shown="" written=" " masked=""
put() { # KEY VALUE
  local encoded display
  encoded="$(envval "$1" "$2")" || exit 2
  settings="$settings$1=$encoded"$'\n'
  display="$(for_display "$2")"
  if [ "$1" = KB_LLM_API_KEY ]; then encoded="<hidden>"
  elif [ "$display" != "$2" ]; then encoded="$display" masked=y
  fi
  shown="$shown  $1=$encoded"$'\n'
  written="$written$1 "
}
put KB_NAMES "$kb_names"
[ -z "$kb_sample" ] || put KB_SAMPLE "$kb_sample"
put KB_LLM "$llm"
if [ -n "$api_key" ]; then
  put KB_LLM_API_KEY "$api_key"
elif [ -n "$old_key_line" ]; then
  settings="$settings$old_key_line"$'\n'
  shown="$shown  KB_LLM_API_KEY=<hidden>"$'\n'
  written="${written}KB_LLM_API_KEY "
fi
[ -z "$ollama_host" ] || put KB_LLM_OLLAMA_HOST "$ollama_host"
put KB_LANGUAGE "$language"
[ -z "$profiles" ] || put COMPOSE_PROFILES "$profiles"
[ -z "$domain" ] || put DOMAIN "$domain"
[ -z "$acme_email" ] || put ACME_EMAIL "$acme_email"
[ -z "$kb_image" ] || put A2KB_IMAGE "$kb_image"
if [ "$want_reader" = y ]; then
  [ -z "$reader_image" ] || put A2READER_IMAGE "$reader_image"
  [ -z "$reader_source" ] || put A2READER_SOURCE "$reader_source"
fi

umask 077
if [ -e "$env_file" ]; then
  backup="$env_file.bak-$(date +%Y%m%d-%H%M%S)"
  # Not `cp -p`: the old file may be readable by everyone, and it can hold an API key.
  cp "$env_file" "$backup"
  chmod 600 "$backup"
  say ""
  say "Kept the existing .env as $(basename "$backup")."
fi
tmp="$(mktemp "$here/.env.XXXXXX")"
trap 'rm -f "$tmp"' EXIT
{
  echo "# Written by scripts/docker-setup.sh on $(date +%Y-%m-%d). All settings: .env.example"
  printf '%s' "$settings"
  if [ -n "$kept_lines" ]; then
    echo "# Carried over from the previous .env (scripts/docker-setup.sh does not ask about these)"
    printf '%s' "$kept_lines"
  fi
} >"$tmp"
chmod 600 "$tmp"
mv "$tmp" "$env_file"
trap - EXIT

say ""
say "Wrote .env (mode 600):"
# Not from the file: carried-over lines may hold secrets of any name.
printf '%s' "$shown"
[ -z "$masked" ] || say "  (addresses are shown without a sign-in, query or #tag; .env has them in full)"
dropped=""
for key in $managed_keys; do
  if [[ "$old_names" == *" $key "* && "$written" != *" $key "* ]]; then
    dropped="${dropped:+$dropped }$key"
  fi
done
[ -n "$api_key" ] || [ -z "$old_key_line" ] || say "Kept the API key that was already in .env."
if [ "$kept_unnamed" -gt 0 ]; then
  kept_names="${kept_names:+$kept_names and }$kept_unnamed other setting(s)"
fi
[ -z "$kept_names" ] || say "Carried over unchanged from the previous .env: $kept_names"
[ "$not_settings" = 0 ] \
  || say "Left out: $not_settings line(s) that are not settings (NAME=value); the backup has them."
[ -z "$dropped" ] || say "No longer set, following your answers (still in the backup): $dropped"
if [[ " $kept_names " == *" KB_LLM_MODEL "* ]] && [ "${old_llm:-claude}" != "$llm" ]; then
  warn "KB_LLM_MODEL was chosen for ${old_llm:-claude}; check that it suits $llm."
fi

# ── start ────────────────────────────────────────────────────────────
has_key="${api_key:+y}${old_key_line:+y}"
first_time=y
[ "$old_names" = " " ] || first_time=n
if [ "$first_time" = n ] && [ -n "$old_llm" ] && [ "$old_llm" != "$llm" ]; then
  say ""
  say "If this installation has been started before, it still uses $old_llm: it stores the LLM and"
  say "the language on its first start. To change them, add KB_RECONFIGURE=1 to .env, run"
  say "docker compose up -d, then delete that line again."
fi

if [ -z "$start" ]; then
  if [ "$defaults" = 1 ]; then start=n; else yes_no start "Start it now (docker compose up -d)" y; fi
fi
started=n
work="$(image_work "$here")"
if [ "$start" = y ]; then
  say ""
  if own_image "$here"; then
    say "Building the image: several minutes, or seconds when nothing changed."
    if ! (cd "$here" && docker compose build kb); then
      echo >&2
      echo "The build failed (see above); nothing was started. To try again, in $here:" >&2
      echo "  docker compose build kb && docker compose up -d" >&2
      echo "The last command alone starts the image that is already here, which may be older." >&2
      exit 1
    fi
  fi
  say "Starting."
  if ! (cd "$here" && docker compose up -d); then
    {
      echo
      echo "It did not start (see above). What to look at, in $here:"
      echo "  docker compose ps -a                 which service failed"
      echo "  docker compose logs <service>        why"
      echo "Then run docker compose up -d again. Help: docs/docker.md, \"Start it\"."
      echo "The steps after that: ./scripts/docker-setup.sh --next"
    } >&2
    exit 1
  fi
  image_done "$here"
  started=y first_time=n work=""
fi
next_steps
