"""install.sh, the one-line install: run as `curl ... | bash` would, from a local bare repository,
in a throwaway HOME, with fake `docker`, `uname` and `df`. No network, no daemon."""

import hashlib
import os
import re
import shutil
import signal
import stat
import subprocess
import time
from pathlib import Path

import pytest

from tests.test_docker_setup import _not_portable
from tests.test_pasteable import HOSTILE, WITH_A_LINE_BREAK, paste

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "install.sh"
VERSION = re.search(r'^version = "(.+)"$', (ROOT / "pyproject.toml").read_text(), re.M).group(1)
NEWER = "99.0.0"
URL = "https://raw.githubusercontent.com/jcaol/agent2kb/main/install.sh"

pytestmark = pytest.mark.skipif(
    shutil.which("bash") is None or shutil.which("git") is None, reason="needs bash and git"
)

#: What the two scripts use besides git and docker, for a PATH without those.
TOOLS = (
    "bash cat sed grep awk head tail tr ls mkdir rm rmdir mktemp mv cp chmod date dirname "
    "basename touch od find sleep cmp sha256sum"
).split()

#: Keeps two things like the real one: $FAKE/image, the id behind agent2kb:local (see
#: image_id), and $FAKE/container, the id the kb container was made from.
DOCKER = r"""#!/usr/bin/env bash
echo "$*" >>"$FAKE/docker.log"
build() {
  printf '%s' "$(sed -n 's/^version = "\(.*\)"$/\1/p' pyproject.toml)" | sha256sum \
    | sed 's/\([0-9a-f]*\).*/sha256:\1/' >"$FAKE/image"
}
named() {
  sed -n 's/^\(export \)\{0,1\}A2KB_IMAGE *= *"\{0,1\}\([^"]*\)"\{0,1\}$/\2/p' .env 2>/dev/null
}
case "$1 $2" in
  "compose version") [ -z "${NO_COMPOSE:-}" ] || exit 1; echo "${COMPOSE_VERSION:-5.1.3}" ;;
  "version --format")
    case "${DAEMON:-up}" in
      up) echo 29.4.1 ;;
      denied) echo "permission denied while trying to connect to the docker API" >&2; exit 1 ;;
      down) echo "Cannot connect to the Docker daemon. Is it running?" >&2; exit 1 ;;
    esac ;;
  "ps -a") echo "${RUNNING_IN:-}" ;;
  "info --format") echo /nowhere ;;
  "image inspect"|"manifest inspect") exit 1 ;;
  "compose config")
    image="$(named)"
    printf 'services:\n  caddy:\n    image: caddy\n  kb:\n'
    printf '    build:\n      context: .\n    image: %s\n' "${image:-agent2kb:local}" ;;
  "compose up")
    [ "${UP_EXIT:-0}" = 0 ] || exit "$UP_EXIT"
    [ -f "$FAKE/image" ] || build
    cp "$FAKE/image" "$FAKE/container" ;;
  "compose build")
    if [ -n "${BUILD_HANGS:-}" ]; then touch "$FAKE/building"; sleep 30; fi
    [ "${BUILD_EXIT:-0}" = 0 ] || exit "$BUILD_EXIT"
    build ;;
  "image ls") [ -z "${NO_IMAGE_LS:-}" ] || exit 1; [ ! -f "$FAKE/image" ] || cat "$FAKE/image" ;;
  "ps -aq")
    [ -f "$FAKE/container" ] || exit 0
    case "$*" in *ancestor=*) cmp -s "$FAKE/image" "$FAKE/container" || exit 0 ;; esac
    echo 0123abcd ;;
  "volume ls") printf '%s' "${VOLUMES:-}" ;;
esac
exit 0
"""


def image_id(version: str) -> str:
    """The id that the fake docker gives to the image of a version."""
    return "sha256:" + hashlib.sha256(version.encode()).hexdigest()


def _git(cwd: Path, *args: str) -> str:
    env = {
        "PATH": os.environ["PATH"], "HOME": str(cwd), "GIT_CONFIG_NOSYSTEM": "1",
        **{f"GIT_{who}_{what}": "a@example.com" for who in ("AUTHOR", "COMMITTER")
           for what in ("NAME", "EMAIL")},
    }  # fmt: skip
    return subprocess.run(
        ["git", *args], cwd=cwd, env=env, check=True, capture_output=True, text=True
    ).stdout.strip()


@pytest.fixture(scope="module")
def source(tmp_path_factory) -> Path:
    """A bare repository with this release and a newer one as tags, and a branch."""
    work = tmp_path_factory.mktemp("source") / "work"
    (work / "scripts").mkdir(parents=True)
    for name in ("install.sh", "scripts/docker-setup.sh", "pyproject.toml", ".env.example",
                 "docker-compose.yml", ".gitignore"):  # fmt: skip
        shutil.copy(ROOT / name, work / name)
    _git(work, "init", "-q", "-b", "main")
    _git(work, "add", "-A")
    _git(work, "commit", "-qm", "release")
    _git(work, "tag", f"v{VERSION}")
    text = (work / "pyproject.toml").read_text()
    (work / "pyproject.toml").write_text(text.replace(f'"{VERSION}"', f'"{NEWER}"'))
    _git(work, "commit", "-qam", "next release")
    _git(work, "tag", f"v{NEWER}")
    bare = work.parent / "agent2kb.git"
    _git(work, "clone", "-q", "--bare", str(work), str(bare))
    return bare


class Machine:
    """A HOME, a PATH and a way to run the script on them."""

    def __init__(self, tmp_path: Path, source: Path):
        self.home = tmp_path / "home"
        self.bin = tmp_path / "bin"
        self.fake = tmp_path / "fake"
        for folder in (self.home, self.bin, self.fake):
            folder.mkdir()
        self.dir = self.home / "agent2kb"
        for name in (*TOOLS, "git"):
            os.symlink(shutil.which(name), self.bin / name)
        self.tool("docker", DOCKER)
        self.tool("uname", '#!/usr/bin/env bash\ncase "$1" in -s) echo "${OS:-Linux}" ;; '
                  '-m) echo "${CPU:-x86_64}" ;; -r) echo "${KERNEL:-6.8.0}" ;; esac\n')  # fmt: skip
        self.tool("df", "#!/usr/bin/env bash\necho Filesystem\n"
                  'echo "/dev/x 1 1 $((${FREE_GB:-50} * 1048576)) 1% /"\n')  # fmt: skip
        self.env = {
            "HOME": str(self.home), "PATH": str(self.bin), "FAKE": str(self.fake),
            "AGENT2KB_REPO": str(source), "GIT_CONFIG_NOSYSTEM": "1",
        }  # fmt: skip

    def tool(self, name: str, text: str) -> None:
        path = self.bin / name
        path.unlink(missing_ok=True)
        path.write_text(text)
        path.chmod(path.stat().st_mode | stat.S_IXUSR)

    def docker_calls(self) -> list[str]:
        log = self.fake / "docker.log"
        return log.read_text().splitlines() if log.exists() else []

    def run(self, *args, script=None, tty=None, env=None) -> subprocess.CompletedProcess:
        """`bash -s -- args` with the script on stdin. ``tty``: what is typed at the terminal;
        None for no terminal at all (cron, CI)."""
        command = ["bash", "-s", "--", *map(str, args)]
        script = SCRIPT.read_bytes() if script is None else script
        kwargs = dict(
            input=script, capture_output=True, timeout=90, cwd=self.home,
            env={**self.env, **(env or {})}, start_new_session=True,
        )  # fmt: skip
        if tty is None:
            done = subprocess.run(command, **kwargs)
        else:
            import fcntl
            import pty
            import termios

            master, slave = pty.openpty()
            try:
                os.write(master, ("\n".join(tty) + "\n").encode())
                done = subprocess.run(
                    command,
                    preexec_fn=lambda: fcntl.ioctl(slave, termios.TIOCSCTTY, 0),
                    pass_fds=(slave,),
                    **kwargs,
                )
            finally:
                os.close(slave)
                os.close(master)
        done.stdout, done.stderr = done.stdout.decode(), done.stderr.decode()
        done.all = done.stdout + done.stderr
        return done

    def installed(self) -> str:
        text = (self.dir / "pyproject.toml").read_text()
        return re.search(r'^version = "(.+)"$', text, re.M).group(1)


@pytest.fixture
def machine(tmp_path, source) -> Machine:
    return Machine(tmp_path, source)


#: Enter for the folder; then docker-setup.sh: KB, sample, LLM, language, reader, domain, start
ANSWERS = ["", "notes", "y", "1", "", "n", "", "n"]


# ── a fresh install ──────────────────────────────────────────────────


def test_a_fresh_install_asks_its_questions_at_the_terminal(machine):
    done = machine.run(tty=ANSWERS)
    assert done.returncode == 0, done.all
    env_file = machine.dir / ".env"
    assert "KB_NAMES=notes\n" in env_file.read_text()
    assert stat.S_IMODE(env_file.stat().st_mode) == 0o600
    assert machine.installed() == VERSION
    assert "What next" in done.stdout and f"cd {machine.dir}\n" in done.stdout
    assert "compose up -d" not in machine.docker_calls()
    # Nothing outside the folder
    assert [p.name for p in machine.home.iterdir()] == ["agent2kb"]
    assert _git(machine.dir, "describe", "--tags") == f"v{VERSION}"
    assert _git(machine.dir, "status", "--porcelain") == ""


def test_defaults_need_no_terminal(machine):
    done = machine.run("--defaults")
    assert done.returncode == 0, done.all
    assert "KB_NAMES=research\n" in (machine.dir / ".env").read_text()
    assert "compose up -d" not in machine.docker_calls()


def test_defaults_with_start_starts_it(machine):
    done = machine.run("--defaults", "--start")
    assert done.returncode == 0, done.all
    assert "compose up -d" in machine.docker_calls()
    assert "1. Log in to Claude Code" in done.stdout


def test_without_a_terminal_and_without_defaults_nothing_happens(machine):
    done = machine.run()
    assert done.returncode == 1
    assert "--defaults" in done.stderr and not machine.dir.exists()
    assert machine.docker_calls() == []


def test_the_terminal_closing_is_not_an_answer(machine):
    done = machine.run(tty=["\x04"])  # Ctrl-D
    assert done.returncode == 1 and "No answer" in done.stderr
    assert not machine.dir.exists()


def test_a_folder_of_ones_own(machine):
    done = machine.run("--defaults", "--dir", "my apps/kb")
    assert done.returncode == 0, done.all
    assert (machine.home / "my apps/kb/.env").is_file()
    assert f"cd '{machine.home}/my apps/kb'\n" in done.stdout


def test_a_tilde_in_the_answer_is_the_home_folder(machine):
    done = machine.run(tty=["~/kb/", *ANSWERS[1:]])
    assert done.returncode == 0, done.all
    assert (machine.home / "kb/.env").is_file()


def test_an_empty_folder_is_used(machine):
    machine.dir.mkdir()
    assert machine.run("--defaults").returncode == 0
    assert machine.installed() == VERSION


def test_downloaded_and_then_run(machine):
    script = machine.home / "install.sh"
    shutil.copy(SCRIPT, script)
    done = subprocess.run(
        ["bash", str(script), "--defaults"], env=machine.env, cwd=machine.home,
        stdin=subprocess.DEVNULL, capture_output=True, text=True, start_new_session=True,
    )  # fmt: skip
    assert done.returncode == 0, done.stderr
    assert (machine.dir / ".env").is_file()


def test_help_runs_without_anything(machine):
    done = machine.run("--help")
    assert done.returncode == 0 and "--version V" in done.stdout
    assert machine.docker_calls() == []


# ── what is missing ──────────────────────────────────────────────────


def _refused(machine, done, *needles):
    assert done.returncode == 1, done.all
    for needle in needles:
        assert needle in done.stderr
    assert list(machine.home.iterdir()) == []


def test_everything_missing_is_listed_at_once(machine):
    (machine.bin / "git").unlink()
    (machine.bin / "docker").unlink()
    machine.tool("apt-get", "#!/bin/sh\n")
    _refused(machine, machine.run("--defaults"), "git is not installed", "sudo apt install git",
             "Docker is not installed", "https://docs.docker.com/engine/install/",
             "Nothing was changed")  # fmt: skip


@pytest.mark.parametrize(
    "env, needles",
    [
        ({"DAEMON": "down"}, ["Docker is not running", "systemctl"]),
        ({"DAEMON": "down", "OS": "Darwin"}, ["Docker is not running", "Start Docker Desktop"]),
        ({"DAEMON": "denied"}, ["may not use Docker", "usermod -aG docker", "log out"]),
        ({"NO_COMPOSE": "1"}, ["no Compose plugin"]),
        ({"COMPOSE_VERSION": "v2.19.1"}, ["Docker Compose 2.19.1 is too old", "2.20"]),
        ({"FREE_GB": "3"}, ["Not enough disk space: 3 GB"]),
        ({"OS": "MINGW64_NT-10.0"}, ["WSL 2", "wsl --install"]),
        ({"KERNEL": "4.4.0-19041-Microsoft"}, ["This is WSL 1", "--set-version"]),
        ({"OS": "FreeBSD"}, ["not on FreeBSD"]),
        ({"CPU": "armv7l"}, ["not for armv7l"]),
    ],
)
def test_a_machine_that_is_not_ready(machine, env, needles):
    _refused(machine, machine.run("--defaults", env=env), *needles)


@pytest.mark.parametrize("version", ["2.20.0", "v2.39.4-desktop.1", "5.1.3"])
def test_a_compose_version_that_is_new_enough(machine, version):
    assert machine.run("--defaults", env={"COMPOSE_VERSION": version}).returncode == 0


def test_little_disk_space_is_a_warning(machine):
    done = machine.run("--defaults", env={"FREE_GB": "8"})
    assert done.returncode == 0 and "8 GB free" in done.stderr


def test_wsl_2_works_but_not_on_the_windows_disk(machine):
    env = {"KERNEL": "5.15.90.1-microsoft-standard-WSL2"}
    done = machine.run("--defaults", "--dir", "/mnt/c/kb", env=env)
    assert done.returncode == 1 and "Windows disk" in done.stderr
    assert machine.run("--defaults", env=env).returncode == 0


# ── what is downloaded ───────────────────────────────────────────────


def test_a_version_that_does_not_exist(machine):
    done = machine.run("--defaults", "--version", "98.0.0")
    _refused(machine, done, 'no version "v98.0.0"', "/tags")


def test_its_own_version_not_being_published_yet_is_said_as_such(machine):
    script = SCRIPT.read_text().replace(f'VERSION="{VERSION}"', 'VERSION="98.0.0"').encode()
    _refused(machine, machine.run("--defaults", script=script), "Version 98.0.0", "not published")


def test_a_version_before_the_setup_script(machine):
    _refused(machine, machine.run("--defaults", "--version", "0.3.6"), "no setup script")


def test_a_repository_that_cannot_be_reached(machine, tmp_path):
    env = {"AGENT2KB_REPO": str(tmp_path / "gone.git")}
    _refused(machine, machine.run("--defaults", env=env), "Cannot reach", "git says")


@pytest.mark.parametrize(
    "repo",
    ["http://git.example.com/r.git", "git@git.example.com:r.git", "ext::sh -c touch% x", "../r",
     "ssh://git.example.com/r", "https://u:s3cret@git.example.com/r.git",
     "https://git.example.com/r.git?token=s3cret"],
)  # fmt: skip
def test_only_a_plain_https_address_or_a_folder_is_a_source(machine, repo):
    done = machine.run("--defaults", env={"AGENT2KB_REPO": repo})
    _refused(machine, done, "AGENT2KB_REPO must")
    assert "s3cret" not in done.all


def test_git_settings_cannot_turn_https_into_something_else(machine):
    (machine.home / ".gitconfig").write_text(
        '[url "http://127.0.0.1:9/"]\n\tinsteadOf = https://git.example.com/\n'
    )
    done = machine.run("--defaults", env={"AGENT2KB_REPO": "https://git.example.com/r.git"})
    assert done.returncode == 1 and "'http' not allowed" in done.stderr
    assert not machine.dir.exists()


@pytest.mark.parametrize("ref", ["--upload-pack=x", "a b", "$(touch x)", "a..b", "x;y"])
def test_a_version_is_a_plain_name(machine, ref):
    _refused(machine, machine.run("--defaults", f"--version={ref}"), "Not a version")


def test_a_branch_can_be_installed_and_updated(machine, source):
    assert machine.run("--defaults", "--version", "main").returncode == 0
    assert machine.installed() == NEWER
    done = machine.run("--defaults", "--version", "main", "--update")
    assert done.returncode == 0, done.all


def test_a_download_that_fails_leaves_nothing(machine):
    # git that fails at the last step, when files may already be there
    real = shutil.which("git")
    machine.tool("git", '#!/usr/bin/env bash\nfor a in "$@"; do [ "$a" != checkout ] || exit 1; '
                 f'done\nexec {real} "$@"\n')  # fmt: skip
    _refused(machine, machine.run("--defaults"), "The download failed")


def _cuts() -> list[int]:
    """Every seventh line end, and every byte of the end, where the call is."""
    text = SCRIPT.read_bytes()
    ends = [m.end() for m in re.finditer(rb"\n", text)][::7]
    # Without only its last line break the script is complete.
    start = text.index(b"\n{\n")
    line = text.index(b'\ndir="" ref=""')  # names of variables that are also names of functions
    cuts = {*ends, *range(start, start + 60), *range(line, line + 100),
            *range(len(text) - 120, len(text))}  # fmt: skip
    return sorted(n for n in cuts if n < len(text) - 1)


def test_a_download_that_is_cut_off_runs_nothing(machine):
    text = SCRIPT.read_bytes()
    assert text.endswith(b'\nmain "$@"\nexit\n}\n')
    for cut in _cuts():
        done = machine.run("--defaults", script=text[:cut])
        assert done.stdout == "" and machine.docker_calls() == [], cut
        assert "ls-remote" not in done.stderr and "Cannot reach" not in done.stderr, cut
        assert list(machine.home.iterdir()) == [], cut


# ── a second run ─────────────────────────────────────────────────────


@pytest.fixture
def installed(machine) -> Machine:
    done = machine.run("--defaults")
    assert done.returncode == 0, done.all
    with (machine.dir / ".env").open("a") as f:
        f.write("TZ=Europe/Paris\n")
    (machine.dir / "docker-compose.override.yml").write_text("services: {}\n")
    (machine.fake / "docker.log").unlink()
    machine.before = (machine.dir / ".env").read_bytes()
    return machine


def _kept(machine):
    assert (machine.dir / ".env").read_bytes() == machine.before
    assert (machine.dir / "docker-compose.override.yml").is_file()


NEW = ("--version", NEWER)


def test_a_second_run_offers_to_start(installed):
    done = installed.run(tty=["", ""])
    assert done.returncode == 0, done.all
    assert "already in" in done.stdout and "update" not in done.stdout.split("What next")[0]
    calls = installed.docker_calls()
    assert calls.index("compose build kb") < calls.index("compose up -d")
    _kept(installed)


def test_a_newer_script_offers_to_update(installed):
    script = SCRIPT.read_text().replace(f'VERSION="{VERSION}"', f'VERSION="{NEWER}"').encode()
    done = installed.run(script=script, tty=["", ""])
    assert done.returncode == 0, done.all
    assert f"1) update to {NEWER}" in done.stdout and installed.installed() == NEWER
    calls = installed.docker_calls()
    assert calls.index("compose build kb") < calls.index("compose up -d")
    _kept(installed)


def test_the_update_can_be_declined(installed):
    done = installed.run(*NEW, tty=["", "9", "2"])
    assert done.returncode == 0 and installed.installed() == VERSION
    assert "Choose a number" in done.stdout and "compose up -d" in installed.docker_calls()
    _kept(installed)


def test_showing_the_steps_changes_nothing(installed):
    done = installed.run(*NEW, tty=["", "4"])
    assert done.returncode == 0 and "What next" in done.stdout
    assert installed.installed() == VERSION and "compose up -d" not in installed.docker_calls()
    _kept(installed)


def test_answering_the_questions_again_keeps_a_backup(installed):
    done = installed.run(tty=["", "2", *ANSWERS[1:]])
    assert done.returncode == 0, done.all
    (backup,) = installed.dir.glob(".env.bak-*")
    assert backup.read_bytes() == installed.before
    text = (installed.dir / ".env").read_text()
    assert "KB_NAMES=notes\n" in text and "TZ=Europe/Paris\n" in text


def test_defaults_leave_an_installation_as_it_is(installed):
    done = installed.run("--defaults", *NEW)
    assert done.returncode == 0 and "add --update" in done.stdout
    assert "Nothing was changed" in done.stdout and installed.installed() == VERSION
    assert "compose up -d" not in installed.docker_calls()
    _kept(installed)


def test_update_without_questions(installed):
    done = installed.run("--defaults", "--update", "--start", *NEW)
    assert done.returncode == 0, done.all
    assert installed.installed() == NEWER and "compose up -d" in installed.docker_calls()
    _kept(installed)


PUBLISHED = [
    "A2KB_IMAGE=ghcr.io/jcaol/agent2kb:{}",
    'export A2KB_IMAGE="ghcr.io/jcaol/agent2kb:{}"',
    "A2KB_IMAGE = ghcr.io/jcaol/agent2kb:{}",
]


@pytest.mark.parametrize("line", PUBLISHED)
def test_a_published_image_is_not_built_over_and_not_said_to_be_started(installed, line):
    env_file = installed.dir / ".env"
    before = env_file.read_text()
    env_file.write_text(before + line.format(VERSION) + "\n")
    for _ in range(2):  # the second time there is nothing to download, and the image is still old
        done = installed.run("--defaults", "--update", "--start", *NEW)
        assert done.returncode == 1 and "Not started" in done.stderr, done.all
        assert f"set A2KB_IMAGE in .env to version {NEWER}" in done.stdout
    assert f"names the image of another version: ghcr.io/jcaol/agent2kb:{VERSION}" in done.stdout
    calls = installed.docker_calls()
    assert not any(c.startswith(("compose build", "compose up")) for c in calls)
    env_file.write_text(before + line.format(NEWER) + "\n")
    done = installed.run("--defaults", "--update", "--start", *NEW)
    assert done.returncode == 0 and "of that version already" in done.stdout
    assert "compose up -d" in installed.docker_calls()


@pytest.mark.parametrize("name", ["agent2kb:latest", "agent2kb", "agent2kb@sha256:" + "a" * 64])
def test_a_published_image_without_a_version_is_never_said_to_be_current(installed, name):
    with (installed.dir / ".env").open("a") as f:
        f.write(f"A2KB_IMAGE=ghcr.io/jcaol/{name}\n")
    for _ in range(3):  # the image does not change, so neither does the answer
        done = installed.run("--defaults", "--update", "--start", *NEW)
        assert done.returncode == 1 and "Not started" in done.stderr, done.all
        assert "does not say which version it is" in done.stdout
        assert "docker compose pull && docker compose up -d" in done.stdout
        assert "of that version already" not in done.stdout
    assert "compose up -d" not in installed.docker_calls()
    # Asked to start it as it is, it does, and still says so
    done = installed.run("--defaults", "--start", *NEW)
    assert done.returncode == 0 and "does not say which version it is" in done.stdout
    assert "compose up -d" in installed.docker_calls()
    assert "compose build kb" not in installed.docker_calls()


@pytest.mark.parametrize(
    "args, typed", [(("--defaults", "--update", "--start"), None), ((), ["", "1"])]
)
def test_an_image_that_is_already_the_new_one_is_started_and_not_built(installed, args, typed):
    with (installed.dir / ".env").open("a") as f:
        f.write(PUBLISHED[0].format(NEWER) + "\n")
    done = installed.run(*args, *NEW, tty=typed)
    assert done.returncode == 0 and installed.installed() == NEWER, done.all
    calls = installed.docker_calls()
    assert "compose up -d" in calls and "compose build kb" not in calls


def test_the_menu_does_not_promise_to_start_a_published_image(installed):
    with (installed.dir / ".env").open("a") as f:
        f.write(PUBLISHED[0].format(VERSION) + "\n")
    done = installed.run(*NEW, tty=["", "1"])
    assert done.returncode == 0, done.all
    assert f"1) update the files to {NEWER}, and show how" in done.stdout
    assert "and start (keeps" not in done.stdout and "docker compose pull" in done.stdout


def test_an_empty_image_setting_means_built_here(installed):
    with (installed.dir / ".env").open("a") as f:
        f.write('A2KB_IMAGE=""\n')
    assert installed.run("--defaults", "--update", "--start", *NEW).returncode == 0
    assert "compose build kb" in installed.docker_calls()


# ── the image is of the version in the folder ────────────────────────


@pytest.fixture
def running(installed) -> Machine:
    """This version, built and started."""
    assert installed.run("--defaults", "--start").returncode == 0
    assert _versions(installed) == (VERSION, VERSION, VERSION)
    return installed


def _versions(m) -> tuple[str, str, str]:
    """Of the folder, of the image and of the container."""
    names = {image_id(v): v for v in (VERSION, NEWER, "0.0.1")}
    ids = [(m.fake / n).read_text().strip() for n in ("image", "container")]
    return (m.installed(), *(names[i] for i in ids))


UPDATE = ("--defaults", "--update", "--start", *NEW)
#: Ways to run the line again, and what is typed then
AGAIN = [
    (UPDATE, None),
    (("--defaults", "--start"), None),
    (NEW, ["", "1"]),
    (("--update", *NEW), [""]),
]


def _interrupt_the_build(m):
    """Ctrl-C while the image is built: SIGINT to everything in the terminal's foreground."""
    process = subprocess.Popen(
        ["bash", str(SCRIPT), *UPDATE], cwd=m.home, env={**m.env, "BUILD_HANGS": "1"},
        stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        start_new_session=True, text=True,
        # A shell cannot trap a signal that its parent ignores, as `nohup pytest &` does.
        preexec_fn=lambda: signal.signal(signal.SIGINT, signal.SIG_DFL),
    )  # fmt: skip
    deadline = time.monotonic() + 30
    while not (m.fake / "building").exists():
        assert time.monotonic() < deadline and process.poll() is None
        time.sleep(0.05)
    os.killpg(process.pid, signal.SIGINT)
    _, err = process.communicate(timeout=30)
    assert process.returncode == 130 and "Run the same line again to go on" in err


def _fail_the_build(m):
    done = m.run(*UPDATE, env={"BUILD_EXIT": "1"})
    assert done.returncode == 1 and "The build failed" in done.stderr


@pytest.mark.parametrize("stop", [_interrupt_the_build, _fail_the_build])
@pytest.mark.parametrize("args, typed", AGAIN)
def test_a_build_that_did_not_finish_is_finished_by_the_next_run(running, stop, args, typed):
    stop(running)
    assert _versions(running) == (NEWER, VERSION, VERSION)
    # Without --start it says so, with the commands, and claims nothing
    done = running.run("--defaults", "--update", *NEW)
    assert "Its image is not built yet" in done.stdout and "of that version" not in done.stdout
    assert "docker compose build kb && docker compose up -d" in done.stdout
    # and it fails again when the build does
    done = running.run(*args, tty=typed, env={"BUILD_EXIT": "1"})
    assert done.returncode == 1 and _versions(running) == (NEWER, VERSION, VERSION)

    done = running.run(*args, tty=typed)
    assert done.returncode == 0, done.all
    assert _versions(running) == (NEWER, NEWER, NEWER)
    done = running.run(*UPDATE)
    assert done.returncode == 0 and "of that version already" in done.stdout


def _by_hand(m):
    """The files are updated with git, not with the script."""
    _git(m.dir, "fetch", "-q", "--depth", "1", "origin", f"v{NEWER}")
    _git(m.dir, "checkout", "-q", "FETCH_HEAD")


def _spoil(change):
    def stop(m):
        _fail_the_build(m)
        note = m.dir / ".git" / "agent2kb-old-image"
        text = note.read_text()
        note.unlink()
        change(note, text)
    return stop


#: How the files can be newer than the image while no usable note says so; and whether the script
#: can tell that (a note that is there but spoilt).
UNKNOWN = {
    "by hand": (_by_hand, False),
    "deleted": (_spoil(lambda note, text: None), False),
    "garbage": (_spoil(lambda note, text: note.write_text("garbage\n")), True),
    "cut off": (_spoil(lambda note, text: note.write_text(text[:30])), True),
    "crlf": (_spoil(lambda note, text: note.write_bytes(text.strip().encode() + b"\r\n")), True),
    "empty": (_spoil(lambda note, text: note.write_text("")), True),
    "folder": (_spoil(lambda note, text: note.mkdir()), True),
}


@pytest.mark.parametrize("how", UNKNOWN)
def test_without_a_usable_note_a_start_builds_and_nothing_is_claimed(running, how):
    stop, known = UNKNOWN[how]
    stop(running)
    assert _versions(running) == (NEWER, VERSION, VERSION)
    done = running.run("--defaults", "--update", *NEW)
    assert ("Its image is not built yet" in done.stdout) == known
    assert ("may run an older image" in done.stdout) == (not known)
    assert "  docker compose build kb && docker compose up -d\n" in done.stdout
    script = running.dir / "scripts" / "docker-setup.sh"
    shown = subprocess.run(["bash", str(script), "--next"], env=running.env, check=True,
                           capture_output=True, text=True).stdout  # fmt: skip
    assert "docker compose build kb && docker compose up -d\n" in shown
    assert ("Build the image of this version" in shown) == known
    done = running.run(*UPDATE)
    assert done.returncode == 0 and _versions(running) == (NEWER, NEWER, NEWER), done.all


def test_a_removed_image_name_does_not_hide_the_old_containers(running):
    (running.fake / "image").unlink()
    done = running.run(*UPDATE, env={"BUILD_EXIT": "1"})
    assert done.returncode == 1
    assert "Its image is not built yet" in running.run("--defaults", "--update", *NEW).stdout


def test_a_failed_build_on_a_plain_start_says_how_to_start_the_old_image(running):
    done = running.run("--defaults", "--start", env={"BUILD_EXIT": "1"})
    assert done.returncode == 1 and "starts the image that is already here" in done.stderr


def test_an_image_that_was_built_but_not_started_is_started_by_the_next_run(running):
    done = running.run(*UPDATE, env={"UP_EXIT": "1"})
    assert done.returncode == 1 and _versions(running) == (NEWER, NEWER, VERSION)
    done = running.run("--defaults", "--update", *NEW)
    assert "the containers still run another version" in done.stdout
    done = running.run(*UPDATE)
    assert done.returncode == 0 and _versions(running) == (NEWER, NEWER, NEWER)


def test_a_build_by_hand_counts(running):
    _fail_the_build(running)
    (running.fake / "image").write_text(image_id(NEWER))
    (running.fake / "container").write_text(image_id(NEWER))
    done = running.run("--defaults", "--update", *NEW)
    assert done.returncode == 0 and "not built" not in done.stdout


def test_an_image_left_by_another_folder_is_not_taken_for_this_version(machine):
    (machine.fake / "image").write_text(image_id("0.0.1"))
    done = machine.run("--defaults", "--start")
    assert done.returncode == 0, done.all
    assert _versions(machine) == (VERSION, VERSION, VERSION)


def test_the_steps_of_an_install_that_is_not_started_build_the_image(machine):
    (machine.fake / "image").write_text(image_id("0.0.1"))
    done = machine.run("--defaults")
    assert "     docker compose build kb && docker compose up -d\n" in done.stdout


def test_when_docker_cannot_tell_the_image_is_built(running):
    done = running.run(*UPDATE, env={"NO_IMAGE_LS": "1", "BUILD_EXIT": "1"})
    assert done.returncode == 1
    assert running.run(*UPDATE).returncode == 0
    assert _versions(running) == (NEWER, NEWER, NEWER)


def test_an_update_that_cannot_be_downloaded_asks_for_no_build(running, source):
    real = shutil.which("git")
    running.tool("git", '#!/usr/bin/env bash\nfor a in "$@"; do [ "$a" != fetch ] || exit 1; '
                 f'done\nexec {real} "$@"\n')  # fmt: skip
    assert "the folder is as it was" in running.run(*UPDATE).stderr
    assert "not built" not in running.run("--defaults", "--start").stdout


# ── where it comes from ──────────────────────────────────────────────


def test_the_source_and_the_commit_are_shown(machine, source):
    done = machine.run("--defaults")
    commit = _git(source, "rev-parse", f"v{VERSION}^{{commit}}")
    assert f"Source:  file://{source}   (from AGENT2KB_REPO, not" in done.stdout
    assert f"Version: {VERSION}, from tags/v{VERSION}, commit {commit}\n" in done.stdout
    assert "WARNING: The tag" not in done.stderr
    commit = _git(source, "rev-parse", f"v{NEWER}^{{commit}}")
    done = machine.run("--defaults", "--update", *NEW)
    assert f"Version: {NEWER}, from tags/v{NEWER}, commit {commit}\n" in done.stdout


def test_a_tag_that_holds_another_version_is_a_warning(machine, source, tmp_path):
    fork = tmp_path / "fork.git"
    shutil.copytree(source, fork)
    _git(fork, "tag", "-f", f"v{VERSION}", f"v{NEWER}")
    done = machine.run("--defaults", env={"AGENT2KB_REPO": str(fork)})
    assert f"The tag v{VERSION} holds version {NEWER}, not {VERSION}" in done.stderr


def test_an_address_that_git_settings_replace_is_said_but_not_shown(machine):
    (machine.home / ".gitconfig").write_text(
        '[url "https://u:s3cret@127.0.0.1:9/"]\n\tinsteadOf = https://git.example.com/\n'
    )
    machine.dir.mkdir()
    real = shutil.which("git")
    # The download itself is not the point: no network
    machine.tool("git", f"""#!/usr/bin/env bash
case "$*" in *--get-url*) ;; ls-remote*) printf '%040d\\trefs/tags/v{VERSION}\\n' 0; exit ;; esac
for a in "$@"; do [ "$a" != fetch ] || exit 1; done
exec {real} "$@"
""")
    done = machine.run("--defaults", env={"AGENT2KB_REPO": "https://git.example.com/r.git"})
    assert "Your git settings (insteadOf) replace this address" in done.stderr
    assert "s3cret" not in done.all


def test_an_address_that_the_folder_itself_replaces_is_said(installed, source, tmp_path):
    mirror = tmp_path / "mirror.git"
    shutil.copytree(source, mirror)
    _git(installed.dir, "config", f"url.file://{mirror}.insteadOf", f"file://{source}")
    done = installed.run("--defaults", "--update", *NEW)
    assert done.returncode == 0 and "Your git settings (insteadOf)" in done.stderr
    assert f"git -C {installed.dir} ls-remote --get-url file://{source}" in done.stderr
    assert str(mirror) not in done.all


def test_a_first_download_that_was_killed_starts_again(machine, source):
    machine.dir.mkdir()
    _git(machine.dir, "init", "-q")
    _git(machine.dir, "remote", "add", "origin", f"file://{source}")
    (machine.dir / ".git" / "shallow.lock").touch()
    done = machine.run("--defaults")
    assert done.returncode == 0 and "was cut off; it starts again" in done.stdout, done.all
    assert machine.installed() == VERSION


def test_a_killed_download_with_files_in_it_is_left_alone(machine, source):
    machine.dir.mkdir()
    _git(machine.dir, "init", "-q")
    _git(machine.dir, "remote", "add", "origin", f"file://{source}")
    (machine.dir / "notes.txt").write_text("mine")
    done = machine.run("--defaults")
    assert done.returncode == 1 and "was cut off" in done.stderr and "delete it" in done.stderr
    assert (machine.dir / "notes.txt").read_text() == "mine" and (machine.dir / ".git").is_dir()


@pytest.mark.parametrize("other", ["remote", "commit"])
def test_a_git_folder_of_someone_else_is_not_replaced(machine, source, other):
    machine.dir.mkdir()
    _git(machine.dir, "init", "-q", "-b", "main")
    address = "https://git.example.com/mine.git" if other == "remote" else f"file://{source}"
    _git(machine.dir, "remote", "add", "origin", address)
    if other == "commit":
        _git(machine.dir, "commit", "-q", "--allow-empty", "-m", "mine")
    done = machine.run("--defaults")
    assert done.returncode == 1 and "is not empty and is not agent2kb" in done.stderr
    assert (machine.dir / ".git" / "HEAD").is_file()


def test_variables_that_name_another_repository_are_ignored(machine, tmp_path):
    other = tmp_path / "other"
    other.mkdir()
    (other / "mine.txt").write_text("mine")
    _git(other, "init", "-q", "-b", "main")
    _git(other, "add", "-A")
    _git(other, "commit", "-qm", "mine")
    git = other / ".git"

    def state():
        return {str(p): p.read_bytes() for p in git.rglob("*") if p.is_file()}

    before = state()
    env = {"GIT_DIR": str(git), "GIT_WORK_TREE": str(other), "GIT_INDEX_FILE": str(git / "index"),
           "GIT_OBJECT_DIRECTORY": str(git / "objects"), "GIT_COMMON_DIR": str(git)}  # fmt: skip
    assert machine.run("--defaults", env=env).returncode == 0
    assert machine.run(*UPDATE, env=env).returncode == 0
    script = machine.dir / "scripts" / "docker-setup.sh"
    subprocess.run(["bash", str(script), "--next"], env={**machine.env, **env}, check=True,
                   capture_output=True)  # fmt: skip
    assert state() == before
    assert machine.installed() == NEWER and (machine.dir / ".git" / "HEAD").is_file()


def test_an_interrupted_download_leaves_an_empty_folder_empty(machine):
    machine.dir.mkdir()
    real = shutil.which("git")
    machine.tool("git", '#!/usr/bin/env bash\nfor a in "$@"; do [ "$a" != checkout ] || { '
                 'mkdir -p "$2/docs"; touch "$2/pyproject.toml" "$2/.hidden" "$2/docs/a"; '
                 f'kill -INT 0; exit 1; }}; done\nexec {real} "$@"\n')  # fmt: skip
    done = machine.run("--defaults")
    assert done.returncode != 0
    assert machine.dir.is_dir() and list(machine.dir.iterdir()) == []


def test_data_of_an_earlier_installation_is_mentioned(machine):
    env = {"VOLUMES": "agent2kb_kb-data\nagent2kb_kb-home\n"}
    done = machine.run("--defaults", env=env)
    assert done.returncode == 0
    assert "still has the data of an earlier installation" in done.stderr
    assert "agent2kb_kb-data agent2kb_kb-home" in done.stderr
    # Not for the installation it belongs to
    assert "earlier installation" not in machine.run("--defaults", env=env).stderr


@pytest.mark.skipif(
    subprocess.run(["sh", "-c", "docker compose version"], capture_output=True).returncode != 0,
    reason="needs docker compose (no daemon)",
)
@pytest.mark.parametrize(
    "line, image",
    [("", "agent2kb:local"), ('A2KB_IMAGE=""', "agent2kb:local"),
     *((ln.format("1.2.3"), "ghcr.io/jcaol/agent2kb:1.2.3") for ln in PUBLISHED)],
)  # fmt: skip
def test_the_image_is_read_as_the_real_compose_reads_it(tmp_path, line, image):
    shutil.copy(ROOT / "docker-compose.yml", tmp_path)
    (tmp_path / ".env").write_text(line + "\n")
    function = re.search(r"^named_image\(\) \{.*?^\}", SCRIPT.read_text(), re.S | re.M)[0]
    env = {k: v for k, v in os.environ.items() if k != "A2KB_IMAGE"}
    done = subprocess.run(["bash", "-c", f'{function}\nnamed_image "$1"', "_", str(tmp_path)],
                          capture_output=True, text=True, env=env)  # fmt: skip
    assert done.stdout == image + "\n"


def test_a_build_that_fails_leaves_the_stack_alone(installed):
    done = installed.run("--defaults", "--update", "--start", *NEW, env={"BUILD_EXIT": "1"})
    assert done.returncode == 1 and "The build failed" in done.stderr
    assert "compose up -d" not in installed.docker_calls()


def test_a_start_that_fails_says_where_to_look(installed):
    done = installed.run("--defaults", "--start", env={"UP_EXIT": "1"})
    assert done.returncode == 1 and "docker compose logs" in done.stderr


def _change_a_file(m):
    with (m.dir / "docker-compose.yml").open("a") as f:
        f.write("# mine\n")


def _commit(m):
    _git(m.dir, "commit", "-q", "--allow-empty", "-m", "mine")


def _other_origin(m):
    _git(m.dir, "remote", "set-url", "origin", "https://u:s3cret@git.example.com/fork.git")


def _no_git(m):
    shutil.rmtree(m.dir / ".git")


@pytest.mark.parametrize(
    "change, why",
    [(_change_a_file, "files in it were changed"), (_commit, "commits that no branch holds"),
     (_other_origin, "another repository"), (_no_git, "not downloaded with git")],
)  # fmt: skip
def test_a_folder_that_was_changed_is_never_updated(installed, change, why):
    change(installed)
    compose = (installed.dir / "docker-compose.yml").read_bytes()
    done = installed.run("--defaults", "--update", *NEW)
    assert done.returncode == 1 and why in done.stdout and "s3cret" not in done.all
    assert installed.installed() == VERSION
    assert (installed.dir / "docker-compose.yml").read_bytes() == compose
    # It can still be started
    assert installed.run("--defaults", "--start").returncode == 0
    _kept(installed)


def test_a_tag_that_was_moved_is_refused(installed):
    _git(installed.dir, "tag", f"v{NEWER}", "HEAD")  # what was fetched as that tag before
    done = installed.run("--defaults", "--update", *NEW)
    assert done.returncode == 1 and "its tag was moved" in done.stderr
    assert installed.installed() == VERSION


def test_a_full_clone_keeps_its_history_and_its_branch(machine, source):
    _git(machine.home, "clone", "-q", str(source), str(machine.dir))
    _git(machine.dir, "checkout", "-q", "-B", "main", f"v{VERSION}")
    _git(machine.dir, "tag", "-d", f"v{NEWER}")
    (machine.dir / ".env").write_text("KB_NAMES=notes\n")
    done = machine.run("--defaults", "--update", *NEW)
    assert done.returncode == 0, done.all
    assert machine.installed() == NEWER
    assert _git(machine.dir, "rev-parse", "main") == _git(machine.dir, "rev-parse", f"v{VERSION}")
    assert _git(machine.dir, "rev-list", "--count", "HEAD") == "2"


def test_an_older_script_does_not_go_back(machine):
    assert machine.run("--defaults", *NEW).returncode == 0
    done = machine.run("--defaults", "--update")
    assert "newer than this script" in done.stdout and machine.installed() == NEWER


def test_an_installation_without_env_goes_on_with_the_questions(installed):
    (installed.dir / ".env").unlink()
    done = installed.run(tty=ANSWERS)
    assert done.returncode == 0, done.all
    assert "KB_NAMES=notes\n" in (installed.dir / ".env").read_text()


def test_someone_elses_folder_is_left_alone(machine):
    machine.dir.mkdir()
    (machine.dir / "thesis.md").write_text("mine")
    done = machine.run("--defaults")
    assert done.returncode == 1 and "is not agent2kb" in done.stderr
    assert [p.name for p in machine.dir.iterdir()] == ["thesis.md"]


@pytest.mark.skipif(os.geteuid() == 0, reason="root may open every folder")
def test_a_folder_that_cannot_be_opened_is_named(machine):
    machine.dir.mkdir(mode=0)
    done = machine.run("--defaults")
    assert done.returncode == 1 and f"cannot be opened: {machine.dir}\n" in done.stderr


def test_a_second_folder_does_not_take_over_a_running_stack(installed):
    env = {"RUNNING_IN": str(installed.dir)}
    done = installed.run("--defaults", "--dir", "other", env=env)
    assert done.returncode == 1 and f"--dir {installed.dir}" in done.stderr
    assert not (installed.home / "other").exists()
    # Without --dir, the folder of that stack is the one meant
    shutil.move(installed.dir, installed.home / "moved")
    done = installed.run("--defaults", env={"RUNNING_IN": str(installed.home / "moved")})
    assert done.returncode == 0 and "already in" in done.stdout and not installed.dir.exists()


def test_containers_of_a_deleted_folder_do_not_block_a_new_one(machine):
    done = machine.run("--defaults", env={"RUNNING_IN": "/nowhere/agent2kb"})
    assert done.returncode == 0 and "its folder is gone" in done.stderr


# ── printed commands are safe to paste ───────────────────────────────


@pytest.mark.parametrize("name", HOSTILE)
def test_the_folder_is_one_word_of_every_command_shown(name, machine, tmp_path):
    folder = machine.home / name
    word = "'" + str(folder).replace("'", "'\\''") + "'"
    done = machine.run("--defaults", f"--dir={name}")
    assert done.returncode == 0, done.all
    outputs = [done.all]
    # Another folder while this one is in use, an update not built here, one that fails, and
    # a folder that cannot be updated
    outputs.append(machine.run("--defaults", "--dir", "x", env={"RUNNING_IN": str(folder)}).all)
    assert f"--dir {word}\n" in outputs[-1]
    args = ("--defaults", f"--dir={name}", "--version", NEWER, "--update")
    outputs.append(machine.run(*args).all)
    assert f"  cd {word}\n" in outputs[-1]
    _git(folder, "checkout", "-q", f"v{VERSION}")
    outputs.append(machine.run(*args, "--start", env={"BUILD_EXIT": "1"}).all)
    assert f"  cd {word} && docker compose build kb" in outputs[-1]
    _git(folder, "checkout", "-q", f"v{VERSION}")
    (folder / "pyproject.toml").write_text((folder / "pyproject.toml").read_text() + "\n")
    outputs.append(machine.run(*args).all)
    assert f"git -C {word} status" in outputs[-1]
    found = r"((?:cd|git -C|bash -s -- --dir) '.*?')(?= status\)| && docker|$)"
    commands = re.findall(found, "\n".join(outputs), re.M)
    assert len(commands) >= 5
    paste(tmp_path, "\n".join(commands))


@pytest.mark.parametrize("name", WITH_A_LINE_BREAK)
def test_a_folder_with_a_line_break_is_refused(name, machine):
    done = machine.run("--defaults", "--dir", name)
    assert done.returncode == 1 and "line break or another invisible character" in done.stderr
    assert "PWNED" not in done.all and list(machine.home.iterdir()) == []
    # Also behind a link, and as the folder of the stack that is there
    (machine.home / name).mkdir()
    (machine.home / "link").symlink_to(name)
    done = machine.run("--defaults", "--dir", "link")
    assert done.returncode == 1 and "line break or another invisible character" in done.stderr
    done = machine.run("--defaults", "--dir", "x", env={"RUNNING_IN": str(machine.home / "link")})
    assert done.returncode == 1 and "invisible character" in done.stderr
    assert "PWNED" not in done.all and not (machine.home / "x").exists()


def test_both_scripts_quote_in_the_same_way():
    found = [re.search(r"^quoted\(\) \{.*?^image_done\(\).*?^\}", p.read_text(), re.S | re.M)[0]
             for p in (SCRIPT, ROOT / "scripts/docker-setup.sh")]  # fmt: skip
    assert found[0] == found[1] and "image_done" in found[0]


# ── the text of the script ───────────────────────────────────────────


def test_it_installs_the_version_it_ships_with():
    assert f'\nVERSION="{VERSION}"\n' in SCRIPT.read_text()
    assert os.access(SCRIPT, os.X_OK)


def test_it_stays_within_bash_3_2_and_bsd_tools():
    assert _not_portable(SCRIPT.read_text()) == []


def test_it_runs_no_sudo_no_eval_and_downloads_only_with_git():
    # Text in quotes is shown to the person, never run.
    code = [ln for ln in SCRIPT.read_text().splitlines() if not ln.lstrip().startswith("#")]
    code = re.sub(r"<<USAGE.*?^USAGE$", "", "\n".join(code), flags=re.S | re.M)
    code = re.sub(r'"(?:\\.|[^"\\])*"', '""', code)
    assert re.findall(r"\b(sudo|eval|curl|wget|source)\b", code) == []
    assert "reset" not in code and "--force" not in code and "clean" not in code


def test_the_same_address_everywhere():
    assert f'SCRIPT_URL="{URL}"' in SCRIPT.read_text()
    assert f'INSTALL_URL="{URL}"' in (ROOT / "scripts/docker-setup.sh").read_text()
    for name in [*ROOT.glob("README*.md"), ROOT / "docs/start-here.md", ROOT / "docs/docker.md"]:
        text = Path(name).read_text()
        assert f"curl -fsSL {URL} | bash\n" in text, name
        assert set(re.findall(r"https://raw\S+?install\.sh", text)) == {URL}, name
