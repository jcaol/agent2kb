"""Printed commands are safe to paste, wherever agent2kb prints one: the shared helper, and each
place that uses it, with the output run through real shells and programs that do nothing."""

import ast
import json
import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml
from rich.console import Console
from typer.testing import CliRunner

from agent2kb import bootstrap, connect, doctor, mcp_server
from agent2kb import config as kbconfig
from agent2kb.main import app
from agent2kb.models import LLMProvider, ProfileConfig
from agent2kb.pasteable import NotPasteable, argument, command, in_text, shown, word
from tests.test_doctor import _ollama_tags

ROOT = Path(__file__).resolve().parents[1]

#: Each one creates the file PWNED when a shell gets it without the right quotes.
HOSTILE = (
    "a;touch PWNED;b", "a$(touch PWNED)b", "a`touch PWNED`b", "a' ;touch PWNED; 'b",
    'a" ;touch PWNED; "b', "a && touch PWNED", "-a;touch PWNED", "a|touch PWNED",
    "a\\';touch PWNED;'", "a&touch PWNED", "[bold]a[/bold] $(touch PWNED)",
)  # fmt: skip
WITH_A_LINE_BREAK = ("a\ntouch PWNED\nb", "a\n$(touch PWNED)", "a\rtouch PWNED", "a\x1b[2Kb")
SHELLS = [s for s in ("bash", "zsh") if shutil.which(s)]


def paste(tmp_path: Path, text: str, *, prose: bool = False) -> list[list[str]]:
    """Run each line of ``text`` on its own in every shell here, with programs that only note
    their arguments (and $KB_CONFIG, first, when it is set), in a folder of its own. Returns
    those of the last shell; fails when anything else ran, or when the shells differ (but not
    for ``prose``, which is not meant for a shell and may hold commands in backticks)."""
    tools, work = tmp_path / "tools", tmp_path / "work"
    tools.mkdir(exist_ok=True)
    work.mkdir(exist_ok=True)
    log = tmp_path / "log"
    for name in ("a2kb", "docker", "git", "curl", "claude", "chmod", "ollama", "show"):
        (tools / name).write_text(
            "#!/bin/sh\n"
            f"{{ printf '%s\\0' ${{KB_CONFIG:+\"KB_CONFIG=$KB_CONFIG\"}} {name} \"$@\"; "
            f"printf '\\n\\0'; }} >>'{log}'\n"
        )
        (tools / name).chmod(0o755)
    seen: list[list[str]] = []
    first = None
    for shell in SHELLS:
        log.write_text("")
        # Each line in a subshell of its own, as if it alone had been pasted
        subprocess.run(
            [shell, "-c", 'while IFS= read -r line; do (eval "$line") </dev/null; done'],
            input=text + "\n", text=True, cwd=work, capture_output=True, timeout=60,
            env={"PATH": f"{tools}:/usr/bin:/bin", "HOME": str(tmp_path)},
        )  # fmt: skip
        assert not list(tmp_path.rglob("PWNED")), f"{shell}: {text}"
        calls = log.read_text().split("\n\0")[:-1]
        seen = [call.split("\0")[:-1] for call in calls]
        first = seen if first is None else first
        assert prose or seen == first, text
    return seen


@pytest.mark.parametrize("name", HOSTILE + WITH_A_LINE_BREAK[:3])
def test_the_paste_check_sees_an_injected_command(name, tmp_path):
    name = name.replace("\r", "\n")  # a terminal takes both for Enter
    quotes = "'" if "'" in name else '"'
    with pytest.raises(AssertionError):
        paste(tmp_path, f"a2kb -p {name} compile\na2kb -p {quotes}{name}{quotes} compile")


def test_the_paste_check_passes_arguments_on(tmp_path):
    assert paste(tmp_path, "a2kb -p 'a b' compile\n(\ndocker x") == [
        ["a2kb", "-p", "a b", "compile"], ["docker", "x"]
    ]  # fmt: skip


# ── the helper ───────────────────────────────────────────────────────

ODD = ("a b", "=ls", "~", "~/x", "-x", "*", "?", "#x", "a#b", "a\\", "\\", "!!", "a!b", "caf\u00e9",
       "{a,b}", "a=~", "", "<x>", "%s", "a^b", "[a]", "'", "''", '"', "$HOME",
       "\u4e2d\u6587")  # fmt: skip


@pytest.mark.parametrize("value", HOSTILE + ODD)
def test_a_value_reaches_the_program_as_one_unchanged_word(value, tmp_path):
    assert paste(tmp_path, command("show {} --x={} end", value, value)) == [
        ["show", value, f"--x={value}", "end"]
    ]


@pytest.mark.parametrize(
    "value",
    ["research", "my-kb", "My_KB.2", "/home/me/.kb/config.yaml", "notes/kb.yaml", "llama3.3:70b",
     "https://mcp.example.org/research/mcp", "http://127.0.0.1:8765/mcp", "127.0.0.1:8765"],
)  # fmt: skip
def test_an_ordinary_value_is_printed_as_it_is(value):
    assert word(value) == argument(value) == shown(value) == value
    assert in_text("a2kb -p {}", value) == f"`a2kb -p {value}`"


@pytest.mark.parametrize("value", WITH_A_LINE_BREAK + ("a\u202eb", "a\u2028b", "a\x85b", "a\x00b"))
def test_what_quotes_cannot_make_safe_is_in_no_command(value):
    with pytest.raises(NotPasteable, match="invisible character"):
        command("a2kb -p {} compile", value)
    text = in_text("a2kb -p {} compile", value)
    assert "a2kb" not in text and "invisible character" in text
    assert text.isprintable() and shown(value).isprintable()


def test_a_leading_dash_is_not_an_option():
    assert argument("-x") == "-- -x"
    assert word("-x") == "-x"  # the value of an option, as in `-p -x`


# ── a2kb connect, a2kb setup --next: old-format configs accept any name ──


@pytest.fixture
def home(tmp_path, monkeypatch):
    for key in list(os.environ):
        if key.startswith("KB_") or key == "DOMAIN":
            monkeypatch.delenv(key)
    home = tmp_path / "home"
    (home / ".kb").mkdir(parents=True)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: home))
    monkeypatch.setattr(kbconfig, "USER_CONFIG_PATH", home / ".kb" / "config.yaml")
    monkeypatch.setattr(kbconfig, "USER_CONFIG_DIR", home / ".kb")
    monkeypatch.setenv("KB_CONNECT_DIR", str(tmp_path / "none"))
    monkeypatch.chdir(home)
    return home


ENTRY = {"bucket": "kb-data", "prefix": "p/", "s3_endpoint": "http://127.0.0.1:9",
         "access_key": "AK", "secret_key": "s3cret"}  # fmt: skip


def old_config(home: Path, name: str, where: str) -> None:
    """The KB ``name``, from the user's own old-format file or from a project someone wrote."""
    if where == "user":
        data, path = {"profiles": {name: ENTRY}}, home / ".kb" / "config.yaml"
        # Selected as a wrapper would: old files are never guessed
        os.environ["KB_PROFILE"] = name
    else:
        data, path = {"name": name, **ENTRY}, home / "project" / ".kb" / "config.yaml"
        path.parent.mkdir(parents=True)
        os.chdir(home / "project")
    path.write_text(yaml.safe_dump(data))
    path.chmod(0o600)


def run(*args: str, code: int = 0) -> str:
    result = CliRunner().invoke(app, list(args))
    assert result.exit_code == code, result.output
    return result.output


@pytest.fixture(params=["user", "project"])
def where(request, monkeypatch):
    monkeypatch.setenv("KB_PROFILE", "x")  # restored afterwards
    monkeypatch.delenv("KB_PROFILE")
    yield request.param


@pytest.mark.parametrize("name", HOSTILE + ("a b", "=ls", "-x"))
def test_an_old_name_still_works_and_is_quoted(name, home, where, tmp_path):
    from tests.test_next_steps import check_a2kb

    old_config(home, name, where)
    calls = paste(tmp_path, run("setup", "--next"))
    assert len(calls) == 5
    for call in calls:
        assert name in call
        check_a2kb(call[1:])  # and the CLI takes the name for what it is

    out = run("connect", "agent")
    lines = [ln for ln in out.splitlines() if re.match("  (claude|a2kb) ", ln)]
    assert paste(tmp_path, "\n".join(lines)) == [
        ["claude", "mcp", "add", f"kb-{name}", "--", "a2kb", "-p", name, "mcp"],
        ["a2kb", "-p", name, "mcp", "--http", "127.0.0.1:8765"],
        ["claude", "mcp", "add", "--transport", "http", f"kb-{name}",
         "http://127.0.0.1:8765/mcp", "--header", "Authorization: Bearer <that token>"],
    ]  # fmt: skip
    assert "kb-data" in run("connect", "obsidian")


@pytest.mark.parametrize("name", WITH_A_LINE_BREAK)
def test_an_old_name_with_a_line_break_works_but_gets_no_command(name, home, where, tmp_path):
    old_config(home, name, where)
    for args in (["setup", "--next"], ["connect", "agent"]):
        out = run(*args, code=2)
        assert "No command to copy can be shown" in out and "a2kb -p" not in out
        assert "What next" not in out and "\x1b[2K" not in out
        paste(tmp_path, out, prose=True)
    out = run("connect", "obsidian")
    assert "http://127.0.0.1:9" in out and "\x1b[2K" not in out
    paste(tmp_path, out, prose=True)


def test_no_value_adds_a_line_to_the_obsidian_settings(home, tmp_path):
    values = {k: f"a\ntouch PWNED\n{k}" for k in ("prefix", "region", "access_key", "secret_key")}
    (home / ".kb" / "config.yaml").write_text(
        yaml.safe_dump({"profiles": {"notes": {**ENTRY, **values}}})
    )
    paste(tmp_path, run("connect", "obsidian", "notes", "--show-secret"), prose=True)


@pytest.mark.parametrize("name", HOSTILE)
def test_the_mcp_address_and_the_json_hold_the_value_only(name, tmp_path):
    settings = connect.AgentSettings(
        kb="notes", name="kb-notes", url=f"https://{name}/mcp", token="t'o\"k$(touch PWNED)",
        docker=True,
    )  # fmt: skip
    lines = connect.render_agent(settings, show_secret=True).splitlines()
    (add,) = [ln for ln in lines if "--transport http" in ln]
    header = f"Authorization: Bearer {settings.token}"
    assert paste(tmp_path, add) == [
        [*"claude mcp add --transport http kb-notes".split(), settings.url, "--header", header]
    ]
    start = next(i for i, ln in enumerate(lines) if "mcpServers" in ln)
    server = json.loads("".join(lines[start : start + 2]))["mcpServers"]
    assert server == {"kb-notes": {
        "type": "http", "url": settings.url,
        "headers": {"Authorization": f"Bearer {settings.token}"},
    }}  # fmt: skip

    first, rest = mcp_server.client_snippet(name, 1, settings.token).split("\n")
    assert paste(tmp_path, first)[0][-3:] == [f"http://{name}:1/mcp", "--header", header]
    assert list(json.loads(rest.removeprefix("JSON: "))["mcpServers"]) == ["kb"]


# ── hints and errors ─────────────────────────────────────────────────


@pytest.mark.parametrize("name", HOSTILE + WITH_A_LINE_BREAK)
def test_a_pointer_to_an_unknown_kb(name, home, tmp_path):
    (home / ".kb" / "config.yaml").write_text(
        yaml.safe_dump({"version": 2, "storage": {"bucket": "b"}, "kbs": {"notes": {}}})
    )
    (home / "project" / ".kb").mkdir(parents=True)
    (home / "project" / ".kb" / "config.yaml").write_text(yaml.safe_dump({"kb": name}))
    os.chdir(home / "project")
    out = run("status", code=2)
    if name in HOSTILE:
        (new,) = re.findall("or `(a2kb new .*)` to create it", out)
        assert paste(tmp_path, new) == [["a2kb", "new", name]]
    else:
        assert "a2kb new" not in out and "invisible character" in out
        paste(tmp_path, out, prose=True)


@pytest.mark.parametrize("name", HOSTILE + WITH_A_LINE_BREAK)
def test_the_doctor_hints(name, tmp_path, monkeypatch):
    profile = ProfileConfig(
        name="notes", bucket="kb-data", prefix="p/", compile_provider=LLMProvider.OLLAMA,
        default_model=name,
    )  # fmt: skip
    monkeypatch.setattr(doctor, "_mode_warning", lambda path: "is readable by others")
    monkeypatch.chdir(tmp_path)
    path = Path(name) / "config.yaml"
    path.parent.mkdir(parents=True)
    path.write_text("version: 2\nstorage: {bucket: b}\nkbs: {notes: {}}\n")

    _ollama_tags(monkeypatch, "another")
    report = doctor.Report()
    doctor.check_config(profile, path, report)
    doctor.check_llm(profile, report)
    with Console(width=40, record=True, file=open(os.devnull, "w")) as console:
        doctor.render(report, console)
    out = console.export_text()
    if name in HOSTILE:
        # On one line each, however narrow the terminal is
        (chmod,) = re.findall("Run: (chmod .*)  \\(the file", out)
        (pull,) = re.findall("Run `(ollama pull .*)`, or", out)
        assert paste(tmp_path, f"{chmod}\n{pull}") == [
            ["chmod", "600", str(tmp_path / path)], ["ollama", "pull", name]
        ]  # fmt: skip
    else:
        assert "chmod" not in out and out.count("ollama pull") == 1  # the embedding model's
        assert out.count("No command to copy can be shown") == 2
        paste(tmp_path, "\n".join(ln for ln in out.splitlines() if "→" in ln), prose=True)


@pytest.mark.parametrize("name", HOSTILE + WITH_A_LINE_BREAK)
def test_config_migrate_and_new_name_the_file(name, home, tmp_path, monkeypatch):
    old_config(home, "legacy", "project")
    target = home / name / "config.yaml"
    target.parent.mkdir(parents=True)
    out = run("config", "migrate", "-p", "legacy", "--to", str(target), "--write", "--yes")
    os.chdir(home)
    monkeypatch.setattr("agent2kb.setup_wizard.create_kb", lambda *a, **k: ProfileConfig(
        name="notes", bucket="kb-data", prefix="kbs/notes/"))  # fmt: skip
    new = run("--config", str(target), "new", "notes")
    if name in HOSTILE:
        (status,) = re.findall(r"Try it: (.*? status)\. The", out)
        (use,) = re.findall(r"Use it with: (.*) --url <url>", new)
        assert paste(tmp_path, f"{status}\n{use}") == [
            ["a2kb", "--config", str(target), "-p", "legacy", "status"],
            ["a2kb", "--config", str(target), "-p", "notes", "ingest"],
        ]
    else:
        assert "invisible character" in out and "invisible character" in new
        assert "a2kb --config" not in out + new


# ── a path is the same file from every folder ────────────────────────


def test_a_path_becomes_absolute_and_nothing_else(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    assert word(Path("kb.yaml")) == f"{tmp_path}/kb.yaml"
    assert word(Path("-x.yaml")) == f"{tmp_path}/-x.yaml"
    assert word(Path("/etc/kb/../a.yaml")) == "/etc/kb/../a.yaml"
    assert word("kb.yaml") == "kb.yaml"  # a name, not a path
    # `link/..` is not the folder that holds the link
    (tmp_path / "far" / "away").mkdir(parents=True)
    (tmp_path / "far" / "kb.yaml").touch()
    (tmp_path / "link").symlink_to("far/away")
    assert Path(word(Path("link/../kb.yaml"))).samefile(tmp_path / "far" / "kb.yaml")
    bad = tmp_path / "a\nb"
    bad.mkdir()
    monkeypatch.chdir(bad)
    with pytest.raises(NotPasteable):
        word(Path("kb.yaml"))


V2 = {"version": 2, "storage": {"bucket": "b", "endpoint": "http://127.0.0.1:9", "access_key": "AK",
      "secret_key": "s3cret"}, "llm": {"provider": "cli", "command": "claude"},
      "kbs": {"notes": {}}}  # fmt: skip


def test_commands_name_a_config_that_the_next_shell_may_not_have(home, tmp_path, monkeypatch):
    """$KB_CONFIG may have been set for this one command only."""
    monkeypatch.setattr("agent2kb.setup_wizard.create_kb", lambda *a, **k: ProfileConfig(
        name="notes", bucket="b", prefix="kbs/notes/"))  # fmt: skip
    default, other = home / ".kb" / "config.yaml", tmp_path / "my other.yaml"
    for path in (default, other):
        path.parent.mkdir(exist_ok=True)
        path.write_text(yaml.safe_dump(V2))
        path.chmod(0o600)

    def printed(*args: str) -> list[str]:
        out = ""
        for what in (["setup", "--next"], ["new", "notes"], ["connect", "agent", "notes"]):
            result = CliRunner().invoke(app, [*args, *what])
            assert result.exit_code == 0, result.output
            out += result.output
        found = re.findall(r"a2kb (?:--config|-p|new|connect|setup) .*", out)
        assert len(found) == 11, found
        return found

    monkeypatch.delenv("KB_CONFIG", raising=False)
    assert not any("--config" in c for c in printed())
    assert not any("--config" in c for c in printed("--config", str(default)))
    named = [printed("--config", str(other))]
    monkeypatch.setenv("KB_CONFIG", str(other))
    named.append(printed())
    for found in named:
        assert all(c.startswith(f"a2kb --config '{other}' ") for c in found), found
    # Named on the command line, while the variable says another file
    assert all(c.startswith(f"a2kb --config {default} ") for c in printed("--config", str(default)))


@pytest.mark.parametrize("by", ["option", "variable"])
@pytest.mark.parametrize("folder", ["here", "my here", "-here", "~", ".."])
def test_every_command_with_a_relative_config_means_the_same_file(
    folder, by, home, tmp_path, monkeypatch
):
    if (by, folder) == ("variable", "~"):
        pytest.skip("a2kb expands this one: see the next test")
    start = home / "start"
    start.mkdir()
    monkeypatch.chdir(start)
    monkeypatch.setattr("agent2kb.setup_wizard.create_kb", lambda *a, **k: ProfileConfig(
        name="notes", bucket="b", prefix="kbs/notes/"))  # fmt: skip
    Path(folder).mkdir(exist_ok=True)

    def a2kb(file: str, *args: str, code: int = 0, answer: str = "") -> str:
        given = f"{folder}/{file}"
        if by == "option":
            args = (f"--config={given}", *args)
        monkeypatch.setenv("KB_CONFIG", given)
        if by == "option":
            monkeypatch.delenv("KB_CONFIG")
        result = CliRunner().invoke(app, list(args), input=answer)
        assert result.exit_code == code, result.output
        return result.output

    def file(name: str) -> str:
        return f"{start}/{folder}/{name}"

    def only(pattern: str, out: str) -> str:
        (found,) = re.findall(pattern, out, re.M)
        return found

    new = Path(folder, "new.yaml")
    new.write_text(yaml.safe_dump(V2))
    new.chmod(0o644)
    # next_steps
    calls = paste(tmp_path, a2kb("new.yaml", "setup", "--next"))
    assert len(calls) == 5 and all(c[:3] == ["a2kb", "--config", file("new.yaml")] for c in calls)
    # new_kb
    use = only("Use it with: (.*) --url <url>", a2kb("new.yaml", "new", "notes"))
    assert paste(tmp_path, use) == [["a2kb", "--config", file("new.yaml"), "-p", "notes", "ingest"]]
    # run_setup, for a file whose settings differ from the options
    options = ("--non-interactive", "--preset", "other", "--endpoint", "http://x:1")
    out = a2kb("new.yaml", "setup", *options, "--kb-name", "work", code=2)
    assert paste(tmp_path, only("(KB_CONFIG=.* a2kb setup) ", out)) == [
        [f"KB_CONFIG={file('config-v2.yaml')}", "a2kb", "setup"]
    ]
    # target_path, for an old-format file
    Path(folder, "old.yaml").write_text(yaml.safe_dump({"profiles": {"notes": ENTRY}}))
    out = a2kb("old.yaml", "setup", "--non-interactive", code=2)
    assert paste(tmp_path, only("(KB_CONFIG=.* a2kb setup) ", out)) == [
        [f"KB_CONFIG={file('config-v2.yaml')}", "a2kb", "setup"]
    ]
    out = a2kb("old.yaml", "setup", code=1, answer="y\n")
    export = only(r"Use it with: (export .*)  \(while", out)
    assert paste(tmp_path, f"{export}; show") == [[f"KB_CONFIG={file('config-v2.yaml')}", "show"]]
    # doctor
    report = doctor.Report()
    given = Path(folder, "new.yaml")
    doctor.check_config(kbconfig.resolve_profile("notes", given), given, report)
    (hint,) = [c.hint for c in report.checks if c.name == "config permissions"]
    chmod = only(r"Run: (chmod .*)  \(", hint)
    assert paste(tmp_path, chmod) == [["chmod", "600", file("new.yaml")]]
    # run_migrate
    old_config(home, "legacy", "project")
    os.chdir(start)
    os.rename(home / "project" / ".kb", start / ".kb")
    to = () if by == "variable" else ("--to", f"{folder}/new.yaml")
    out = a2kb("new.yaml", "config", "migrate", "-p", "legacy", *to, "--write", "--yes")
    status = only(r"Try it: (.*? status)\. The", out)
    assert paste(tmp_path, status) == [
        ["a2kb", "--config", file("new.yaml"), "-p", "legacy", "status"]
    ]


def test_a_tilde_in_the_variable_is_printed_expanded(home, tmp_path, monkeypatch):
    (home / "kb.yaml").write_text(yaml.safe_dump({"profiles": {"notes": ENTRY}}))
    monkeypatch.setenv("KB_CONFIG", "~/kb.yaml")
    (tmp_path / "x").mkdir()
    monkeypatch.chdir(tmp_path / "x")
    out = run("setup", "--non-interactive", code=2)
    (setup,) = re.findall("(KB_CONFIG=.* a2kb setup) ", out)
    assert paste(tmp_path, setup) == [[f"KB_CONFIG={home}/config-v2.yaml", "a2kb", "setup"]]


def test_the_container_messages_use_the_helper():
    report = doctor.Report()
    first = bootstrap.health_failures(report, "a b")[0]
    assert first.startswith("Unhealthy: `a2kb -p 'a b' doctor")


# ── nothing goes round the helper ────────────────────────────────────

PROGRAMS = "a2kb|docker|claude|codex|ollama|chmod|export|git|curl|[A-Z_]+=\\S* a2kb"
#: An f-string with a value inside a command, in backticks or at the start of a line or sentence.
BY_HAND = re.compile(rf"`(?:{PROGRAMS}) [^`]*\0|(?:^|[:;] |\n)\s*(?:{PROGRAMS}) [^`.;(]*\0"
                     r"|KB_CONFIG=\0", re.M)  # fmt: skip


def by_hand(source: str) -> list[str]:
    found = []
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.JoinedStr):
            text = "".join(v.value if isinstance(v, ast.Constant) else "\0" for v in node.values)
            if BY_HAND.search(text):
                found.append(f"line {node.lineno}: {text!r}")
    return found


@pytest.mark.parametrize("line", [
    'f"Run `a2kb new {name}` to create it"', 'f"Try it: a2kb --config {p} status"',
    'f"  claude mcp add {name} -- x"', 'f"Run: chmod 600 {path}"',
    'f"e.g. KB_CONFIG={alt} a2kb setup"',
    'f"x; docker compose exec kb a2kb connect obsidian {n}"', 'f"`ollama pull {m}`"',
])  # fmt: skip
def test_the_check_sees_a_command_built_by_hand(line):
    assert by_hand(line)


def test_every_printed_command_with_a_value_is_built_by_the_helper():
    allowed = {"cli_runner.py"}  # log lines and errors about a call it made
    for path in sorted((ROOT / "agent2kb").rglob("*.py")):
        if path.name not in allowed:
            assert by_hand(path.read_text()) == [], path
