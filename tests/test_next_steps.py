"""The "What next" lists of scripts/docker-setup.sh and `a2kb setup`: right for every
combination of answers, and every command in them is one the CLI and the compose file have."""

import itertools
import os
import re
import shlex
import subprocess
from pathlib import Path

import pytest
import typer
import yaml
from typer.testing import CliRunner

from agent2kb.main import app
from agent2kb.pasteable import word
from agent2kb.setup_wizard import next_steps
from tests.test_docker_setup import run_script
from tests.test_pasteable import HOSTILE, SHELLS, WITH_A_LINE_BREAK, paste

ROOT = Path(__file__).resolve().parents[1]
SERVICES = yaml.safe_load((ROOT / "docker-compose.yml").read_text())["services"]
LLMS = ("claude", "codex", "gemini", "groq", "openrouter", "ollama")
NEED_KEY = ("gemini", "groq", "openrouter")
#: Checked by hand with `--help` of the CLIs the image installs (Dockerfile).
LOGINS = {"claude": "claude auth login", "codex": "codex login --device-auth"}


def check_a2kb(args: list[str]) -> None:
    """Parse ``args`` as the real CLI does, down to the subcommand; nothing runs."""
    command, ctx, name = typer.main.get_command(app), None, "a2kb"
    while True:
        ctx = command.make_context(name, list(args), parent=ctx)
        if not hasattr(command, "resolve_command"):
            return
        name, command, args = command.resolve_command(ctx, [*ctx._protected_args, *ctx.args])


def check_command(line: str) -> None:
    if " && " in line:
        for part in line.split(" && "):
            check_command(part)
        return None
    words = shlex.split(line)
    if words[0] == "a2kb":
        return check_a2kb(words[1:])
    assert words[:2] == ["docker", "compose"], line
    if words[2] != "exec":
        assert words[2:] in (["up", "-d"], ["stop"], ["build", "kb"]), line
        return None
    assert words[3] in SERVICES, line
    if words[4] == "a2kb":
        return check_a2kb(words[5:])
    assert " ".join(words[4:]) in LOGINS.values(), line
    return None


def commands(text: str) -> list[str]:
    return re.findall(r"^(?: {5}|(?:Stop|Start): +)((?:docker|a2kb) .*?)(?:  +\(.*)?$", text, re.M)


def what_next(out: str) -> str:
    assert out.count("What next\n") == 1
    return out[out.index("What next\n"):]


def test_the_command_check_sees_a_wrong_command():
    for line in (
        "docker compose exec kb a2kb connect obsidan research",
        "docker compose exec kb a2kb -p x doctor --readonly",
        "docker compose exec kb a2kb -p x query",
        "docker compose exec web a2kb list",
        "docker compose exec kb claude login",
        "docker compose start -d",
    ):
        with pytest.raises(Exception):  # noqa: B017 - click's errors and assertions alike
            check_command(line)


@pytest.mark.parametrize("llm", LLMS)
@pytest.mark.parametrize("started", [True, False])
def test_every_combination_of_answers(tmp_path, llm, started):
    keys = ("s3cret-key", "") if llm in NEED_KEY else ("",)
    options = itertools.product((True, False), (True, False), (True, False), keys)
    for i, (reader, sample, domain, key) in enumerate(options):
        answers = ["notes,work", "y" if sample else "n", llm]
        answers += [key] if llm in NEED_KEY else [""] if llm == "ollama" else []
        answers += ["", "y" if reader else "n"]
        answers += ["kb.example.com", ""] if domain else [""]
        home, result = run_script(
            tmp_path / str(i), answers, has_reader_image=True,
            args=("--start" if started else "--no-start",),
        )  # fmt: skip
        case = f"{llm} reader={reader} sample={sample} domain={domain} key={bool(key)}"
        assert result.returncode == 0, case + result.stderr
        assert "s3cret" not in result.stdout + result.stderr, case
        text = what_next(result.stdout)
        found = commands(text)
        for line in found:
            check_command(line)

        steps = re.findall(r"^(\d+)\. ", text, re.M)
        assert steps == [str(n + 1) for n in range(len(steps))], case
        for number in re.findall(r"\(step (\d+)\)", text):
            step = text[text.index(f"\n{number}. "):].split("\n\n")[0]
            assert "connect reader" in step, case
        joined = "\n".join(found)
        for name, login in LOGINS.items():
            assert (login in joined) == (name == llm), case
        assert ("No login is needed" in text) == (llm not in LOGINS), case
        assert ("KB_LLM_API_KEY=<your key>" in text) == (llm in NEED_KEY and not key), case
        assert ("KB_RECONFIGURE" in text) == (llm in NEED_KEY and not key and started), case
        assert ("     docker compose up -d\n" in text) == (
            llm in NEED_KEY and not key and started
        ), case
        build = "     docker compose build kb && docker compose up -d\n"
        assert (build in text.split("Stop:")[0]) == (not started), case
        assert ("connect reader --show-secret" in joined) == reader, case
        assert ("-p sample query" in joined) == sample, case
        assert ("connect obsidian sample" in joined) == (sample and not reader), case
        assert ("s3.kb.example.com mcp.kb.example.com" in text) == domain, case
        assert ("read.kb.example.com" in text) == (domain and reader), case
        assert "-p notes compile" in joined and "connect agent notes" in joined, case
        assert f"cd {home}\n" in text and "docker-setup.sh --next" in text, case

        # The same list later, from .env. An installation may have been started since, so it
        # differs only in what depends on that.
        _, again = rerun(home, running=started)
        assert again.returncode == 0, again.stderr
        later = what_next(again.stdout)
        if llm in NEED_KEY and not key and not started:
            assert "KB_RECONFIGURE" in later
        else:
            assert later == text, case


def rerun(home: Path, *, running: bool, args=("--next",)):
    """`docker-setup.sh --next` in the folder an earlier run left."""
    docker = home.parent / "bin" / "docker"
    docker.write_text(
        "#!/usr/bin/env bash\n"
        f'[ "$1 $2" = "compose ps" ] && [ {int(running)} = 1 ] && echo 0123abcd\nexit 0\n'
    )
    env = {**os.environ, "PATH": f"{docker.parent}{os.pathsep}{os.environ['PATH']}"}
    before = {p.name: p.read_bytes() for p in home.glob(".env*")}
    result = subprocess.run(
        ["bash", str(home / "scripts" / "docker-setup.sh"), *args],
        stdin=subprocess.DEVNULL, capture_output=True, text=True, env=env, timeout=60,
    )  # fmt: skip
    assert {p.name: p.read_bytes() for p in home.glob(".env*")} == before  # it only shows
    return home, result


def test_next_without_an_env_file_says_what_to_run(tmp_path):
    _, result = run_script(tmp_path, args=("--next",))
    assert result.returncode == 2
    assert "Run ./scripts/docker-setup.sh first" in result.stderr


def test_next_copes_with_a_hand_written_env(tmp_path):
    existing = (
        "KB_NAMES='alpha beta'\nKB_SAMPLE=\nKB_LLM=Codex\nDOMAIN=kb.example.com\n"
        "COMPOSE_PROFILES=reader\n"
    )
    _, result = run_script(tmp_path, args=("--next",), existing=existing)
    assert result.returncode == 0, result.stderr
    assert "-p alpha compile" in result.stdout and "codex login" in result.stdout
    # A domain without the https profile has no proxy
    assert "s3.kb.example.com" not in result.stdout


@pytest.mark.parametrize("profiles", ["reader, https", "*", "'reader,https'"])
def test_next_reads_profiles_and_domain_as_compose_does(tmp_path, profiles):
    existing = f"KB_NAMES=alpha\nDOMAIN=KB.Example.com\nCOMPOSE_PROFILES={profiles}\n"
    _, result = run_script(tmp_path, args=("--next",), existing=existing)
    assert "s3.kb.example.com mcp.kb.example.com read.kb.example.com" in result.stdout
    assert "connect reader --show-secret" in result.stdout


def test_next_with_an_unknown_llm_says_so(tmp_path):
    _, result = run_script(tmp_path / "known", args=("--next",), existing="KB_LLM=Codex\n")
    assert result.returncode == 0 and "codex login" in result.stdout
    _, result = run_script(tmp_path, args=("--next",), existing="KB_LLM=openai\n")
    assert result.returncode == 2 and "KB_LLM in .env is not one of" in result.stderr


def test_a_start_that_fails_says_where_to_look_and_not_what_is_next(tmp_path):
    home, _ = run_script(tmp_path, ["", "y", "1", "", "n", ""])
    docker = home.parent / "bin" / "docker"
    docker.write_text('#!/usr/bin/env bash\n[ "$1 $2" = "compose up" ] && exit 1\nexit 0\n')
    env = {**os.environ, "PATH": f"{docker.parent}{os.pathsep}{os.environ['PATH']}"}
    result = subprocess.run(
        ["bash", str(home / "scripts" / "docker-setup.sh"), "--defaults", "--start"],
        stdin=subprocess.DEVNULL, capture_output=True, text=True, env=env, timeout=60,
    )  # fmt: skip
    assert result.returncode == 1
    assert "docker compose logs" in result.stderr and "--next" in result.stderr
    assert "What next" not in result.stdout


def test_a_build_that_fails_says_how_to_start_the_image_that_is_there(tmp_path):
    home, _ = run_script(tmp_path, ["", "y", "1", "", "n", ""])
    docker = home.parent / "bin" / "docker"
    docker.write_text('#!/usr/bin/env bash\n[ "$1 $2" = "compose build" ] && exit 1\nexit 0\n')
    env = {**os.environ, "PATH": f"{docker.parent}{os.pathsep}{os.environ['PATH']}"}
    result = subprocess.run(
        ["bash", str(home / "scripts" / "docker-setup.sh"), "--defaults", "--start"],
        stdin=subprocess.DEVNULL, capture_output=True, text=True, env=env, timeout=60,
    )  # fmt: skip
    assert result.returncode == 1 and "Starting." not in result.stdout
    assert "  docker compose build kb && docker compose up -d\n" in result.stderr
    assert "The last command alone starts the image that is already here" in result.stderr


def test_a_changed_llm_on_an_existing_installation_mentions_reconfigure(tmp_path):
    answers = ["", "n", "2", "", "n", ""]
    _, result = run_script(tmp_path / "a", answers, existing="KB_LLM=claude\n")
    assert "still uses claude" in result.stdout and "KB_RECONFIGURE=1" in result.stdout
    _, result = run_script(tmp_path / "b", answers, existing="KB_LLM=codex\n")
    assert "KB_RECONFIGURE" not in result.stdout


# ── a2kb setup ───────────────────────────────────────────────────────


@pytest.mark.parametrize("sample_file", [True, False])
@pytest.mark.parametrize("path", [None, Path("/tmp/my kb/config.yaml")])
def test_the_local_list_has_only_real_commands(sample_file, path):
    lines = next_steps("notes", config_path=path, sample_file=sample_file)
    found = commands("\n".join(lines))
    assert len(found) == 5
    for line in found:
        check_command(line)
    check_command(lines[-1].partition(":")[2].strip())
    assert ("examples/first-note.md" in "\n".join(lines)) == sample_file


def _config(tmp_path, *names):
    path = tmp_path / "config.yaml"
    kbs = "".join(f"  {n}: {{}}\n" for n in names)
    path.write_text(
        "version: 2\nstorage: {bucket: b, endpoint: 'http://127.0.0.1:9', access_key: AK, "
        f"secret_key: s3cret}}\nllm: {{provider: cli, command: claude}}\nkbs:\n{kbs}"
    )
    path.chmod(0o600)
    return path


def test_setup_next_shows_the_list_again_and_changes_nothing(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    path = _config(tmp_path, "notes")
    before = path.read_text()
    result = CliRunner().invoke(app, ["--config", str(path), "setup", "--next"])
    assert result.exit_code == 0, result.output
    assert f"--config {path} -p notes compile" in result.output
    assert "s3cret" not in result.output and path.read_text() == before


def test_setup_next_with_several_kbs_asks_which(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    path = _config(tmp_path, "notes", "work")
    result = CliRunner().invoke(app, ["--config", str(path), "setup", "--next"])
    assert result.exit_code == 2 and "--kb-name" in result.output
    args = ["--config", str(path), "setup", "--next", "--kb-name", "work"]
    assert "-p work compile" in CliRunner().invoke(app, args).output


# ── printed commands are safe to paste ───────────────────────────────

@pytest.mark.parametrize("name", HOSTILE)
def test_the_config_path_is_one_word_of_the_command(name, tmp_path, monkeypatch):
    folder = tmp_path / name
    folder.mkdir(parents=True)
    path = _config(folder, "notes")
    monkeypatch.chdir(tmp_path)
    # Relative too: that is where a leading `-` would be an option
    for given in (path, path.relative_to(tmp_path)):
        result = CliRunner().invoke(app, [f"--config={given}", "setup", "--next"])
        assert result.exit_code == 0, result.output
        calls = paste(tmp_path, result.output)
        assert len([c for c in calls if c[0] == "a2kb"]) == 5
        assert all(c[1:3] == ["--config", str(path)] for c in calls)


@pytest.mark.parametrize("name", WITH_A_LINE_BREAK + ("a\u202eb", "a\u2028b"))
def test_a_config_path_with_a_line_break_gets_no_commands(name, tmp_path, monkeypatch):
    folder = tmp_path / name
    folder.mkdir(parents=True)
    path = _config(folder, "notes")
    monkeypatch.chdir(tmp_path)
    result = CliRunner().invoke(app, ["--config", str(path), "setup", "--next"])
    assert result.exit_code == 2 and "What next" not in result.output
    assert "invisible character" in result.output
    paste(tmp_path, result.output, prose=True)


@pytest.mark.parametrize("name", HOSTILE)
def test_the_folder_is_one_word_of_the_docker_commands(name, tmp_path):
    home, result = run_script(tmp_path / name, ["notes", "y", "1", "", "n", ""])
    assert result.returncode == 0, result.stderr
    _, again = rerun(home, running=True)
    for out in (result.stdout, again.stdout):
        text = what_next(out)
        (cd,) = re.findall(r"folder:  (cd .*)$", text, re.M)
        (update,) = re.findall(r"^Update:  (curl .*)$", text, re.M)
        assert shlex.split(cd) == ["cd", str(home)]
        assert shlex.split(update.split("--dir ", 1)[1]) == [str(home)]
        pwd = [subprocess.run([s, "-c", f"{cd} && pwd"], capture_output=True, text=True).stdout
               for s in SHELLS]  # fmt: skip
        assert pwd == [f"{home}\n"] * len(SHELLS)
        # The whole lines as well: people select more than the command
        paste(tmp_path, "\n".join([text, cd, update]))


@pytest.mark.parametrize(
    "name",
    (*WITH_A_LINE_BREAK, "a\u202eb", "a\u200bb", "a\u2028b", "a\u2066b", "a\ufeffb", "a\u009bb",
     "a\u061cb", "a\u180eb", "a\u00a0b", "a\u3164b", "a\U000e0041b"),  # fmt: skip
)
def test_docker_setup_refuses_a_folder_with_a_line_break(name, tmp_path):
    for args in (("--defaults", "--no-start"), ("--next",)):
        home, result = run_script(tmp_path / args[0] / name, args=args)
        assert result.returncode == 2
        assert "line break or another invisible character" in result.stderr
        assert result.stdout == "" and not (home / ".env").exists()


@pytest.mark.parametrize("setting", ["KB_NAMES", "KB_SAMPLE"])
@pytest.mark.parametrize("name", HOSTILE + WITH_A_LINE_BREAK + ("*", "Notes", "-p", "super"))
def test_docker_next_refuses_a_name_that_is_not_valid(name, setting, tmp_path):
    value = name.replace("\\", "\\\\").replace('"', '\\"')
    _, result = run_script(tmp_path, args=("--next",), existing=f'{setting}="{value}"\n')
    assert result.returncode == 2, result.stdout
    assert f"{setting} in .env holds a name that is not valid" in result.stderr
    assert "What next" not in result.stdout and "PWNED" not in result.stdout + result.stderr


@pytest.mark.parametrize("name", HOSTILE)
def test_the_wizard_quotes_the_other_config_file_it_suggests(name, tmp_path):
    folder = tmp_path / name
    folder.mkdir(parents=True)
    old = folder / "config.yaml"
    old.write_text("profiles:\n  notes: {bucket: b, prefix: notes/}\n")
    result = CliRunner().invoke(app, ["--config", str(old), "setup", "--non-interactive"])
    assert result.exit_code == 2, result.output
    # On one line: a wrapped command would be pasted as two
    assert f"KB_CONFIG={word(folder / 'config-v2.yaml')} a2kb setup" in result.output
    result = CliRunner().invoke(app, ["--config", str(old), "setup"], input="y\n")
    assert f"Use it with: export KB_CONFIG={word(folder / 'config-v2.yaml')}  (" in result.output
    # A v2 file whose settings differ from the options
    path = _config(folder, "notes")
    options = ["setup", "--non-interactive", "--preset", "other", "--endpoint", "http://x:1",
               "--bucket", "other", "--kb-name", "work"]  # fmt: skip
    result = CliRunner().invoke(app, ["--config", str(path), *options])
    assert result.exit_code == 2, result.output
    assert f"KB_CONFIG={word(folder / 'config-v2.yaml')} a2kb setup ..." in result.output
