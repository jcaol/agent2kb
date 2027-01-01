"""scripts/docker-setup.sh: the .env it writes, run from a copy with a fake `docker`."""

import os
import re
import shutil
import stat
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]

pytestmark = pytest.mark.skipif(shutil.which("bash") is None, reason="needs bash")


def _fake_tools(bin_dir: Path, *, has_reader_image: bool, published: bool, tag: bool) -> None:
    """`docker` and `git` that answer from flags: no daemon, no registry, no network."""

    def tool(name: str, body: str) -> None:
        script = bin_dir / name
        script.write_text("#!/usr/bin/env bash\n" + body)
        script.chmod(script.stat().st_mode | stat.S_IXUSR)

    tool(
        "docker",
        'case "$1 $2" in\n'
        '  "compose version") exit 0 ;;\n'
        f'  "image inspect") exit {0 if has_reader_image else 1} ;;\n'
        f'  "manifest inspect") exit {0 if published else 1} ;;\n'
        "esac\nexit 0\n",
    )
    tool("git", f'[ "$1" = ls-remote ] && exit {0 if tag else 2}\nexit 0\n')


def run_script(
    tmp_path,
    answers=None,
    *,
    args=("--no-start",),
    has_reader_image=False,
    published=False,
    tag=False,
    existing=None,
    env=None,
):
    """Run the script in a copy of the checkout, on top of the ``existing`` .env if given."""
    home = tmp_path / "checkout"
    (home / "scripts").mkdir(parents=True)
    if existing is not None:
        data = existing if isinstance(existing, bytes) else existing.encode()
        (home / ".env").write_bytes(data)
        (home / ".env").chmod(0o644)
    shutil.copy(ROOT / "scripts" / "docker-setup.sh", home / "scripts")
    shutil.copy(ROOT / "pyproject.toml", home)
    shutil.copy(ROOT / ".env.example", home)
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    _fake_tools(bin_dir, has_reader_image=has_reader_image, published=published, tag=tag)
    env = {**os.environ, "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}", **(env or {})}
    return home, subprocess.run(
        ["bash", str(home / "scripts" / "docker-setup.sh"), *args],
        input="\n".join(answers or []) + "\n",
        capture_output=True,
        text=True,
        env=env,
        timeout=60,
    )


def _env_files(home: Path) -> list[Path]:
    return [p for p in home.glob(".env*") if p.name != ".env.example"]


def run_setup(tmp_path, answers=None, **kwargs):
    home, result = run_script(tmp_path, answers, **kwargs)
    assert result.returncode == 0, result.stdout + result.stderr
    dotenv = (home / ".env").read_text()
    return dotenv, result.stdout


# KB names, sample, LLM, language, reader, domain, then the reader's source
BASE = ["", "y", "1", "", "y", ""]


def test_defaults_leave_the_reader_off_without_an_image_or_a_source(tmp_path):
    dotenv, out = run_setup(tmp_path, args=("--defaults", "--no-start"))
    assert "KB_NAMES=research" in dotenv and "KB_SAMPLE=sample" in dotenv
    assert "COMPOSE_PROFILES" not in dotenv and "A2READER_SOURCE" not in dotenv
    assert "The reader stays off" in out


def test_a_checkout_folder_is_written_as_an_absolute_source(tmp_path):
    checkout = tmp_path / "agent2reader"
    checkout.mkdir()
    (checkout / "Dockerfile").write_text("FROM scratch\n")
    dotenv, _ = run_setup(tmp_path, BASE + [str(checkout)])
    assert "COMPOSE_PROFILES=reader" in dotenv
    assert f"A2READER_SOURCE={checkout}" in dotenv


def test_an_answer_without_a_kb_name_is_asked_again(tmp_path):
    # `,` gives an empty list, which `set -u` before bash 4.4 does not accept unguarded
    dotenv, out = run_setup(tmp_path, [",", "notes", "y", "1", "", "n", ""])
    assert "Not valid: (empty)" in out and "KB_NAMES=notes" in dotenv


def test_a_folder_without_a_dockerfile_is_asked_again(tmp_path):
    empty = tmp_path / "empty"
    empty.mkdir()
    dotenv, out = run_setup(tmp_path, BASE + [str(empty), ""])
    assert "No Dockerfile" in out
    assert "COMPOSE_PROFILES" not in dotenv


def test_a_git_url_is_quoted_for_compose(tmp_path):
    url = "https://git.example.org/team/agent2reader.git#v0.3.4"
    dotenv, _ = run_setup(tmp_path, BASE + [url])
    assert f"A2READER_SOURCE='{url}'" in dotenv  # '#' would start a comment unquoted
    assert "COMPOSE_PROFILES=reader" in dotenv


def test_an_existing_local_image_needs_no_source(tmp_path):
    dotenv, out = run_setup(tmp_path, BASE, has_reader_image=True)
    assert "COMPOSE_PROFILES=reader" in dotenv and "A2READER_SOURCE" not in dotenv
    assert "agent2reader:local image already" in out


def test_a_domain_still_adds_https_when_the_reader_stays_off(tmp_path):
    answers = ["", "y", "1", "", "y", "kb.example.com", "", ""]
    dotenv, _ = run_setup(tmp_path, answers)
    assert "COMPOSE_PROFILES=https" in dotenv and "DOMAIN=kb.example.com" in dotenv


def _version() -> str:
    return re.search(r'^version = "(.+)"$', (ROOT / "pyproject.toml").read_text(), re.M).group(1)


def test_published_images_are_used_only_when_accepted(tmp_path):
    dotenv, out = run_setup(tmp_path, BASE + ["y"], published=True)
    assert f"A2KB_IMAGE=ghcr.io/jcaol/agent2kb:{_version()}" in dotenv
    assert "A2READER_IMAGE=ghcr.io/jcaol/agent2reader:" in dotenv
    assert "COMPOSE_PROFILES=reader" in dotenv and "A2READER_SOURCE" not in dotenv
    assert "ghcr.io/jcaol/agent2reader:" in out  # named before the question


def test_published_images_default_to_no_and_defaults_never_pull(tmp_path):
    dotenv, _ = run_setup(tmp_path, BASE + ["", ""], published=True)
    assert "A2KB_IMAGE" not in dotenv and "A2READER_IMAGE" not in dotenv
    dotenv, _ = run_setup(tmp_path / "d", args=("--defaults", "--no-start"), published=True)
    assert "A2KB_IMAGE" not in dotenv and "A2READER_IMAGE" not in dotenv


def test_without_published_images_nothing_is_pulled(tmp_path):
    dotenv, _ = run_setup(tmp_path, args=("--defaults", "--no-start"))
    assert "A2KB_IMAGE" not in dotenv and "A2READER_IMAGE" not in dotenv


def test_the_reader_repository_is_the_default_source_once_it_has_the_tag(tmp_path):
    dotenv, _ = run_setup(tmp_path, args=("--defaults", "--no-start"), tag=True)
    assert "A2READER_SOURCE='https://github.com/jcaol/agent2reader.git#v" in dotenv
    assert "COMPOSE_PROFILES=reader" in dotenv


# KB names, sample, LLM gemini, its API key, language, reader, domain
def _gemini(api_key: str) -> list[str]:
    return ["", "y", "3", api_key, "", "n", ""]


def _settings(dotenv: str) -> dict[str, str]:
    return dict(line.split("=", 1) for line in dotenv.splitlines() if not line.startswith("#"))


def test_an_api_key_is_written_and_never_shown(tmp_path):
    home, result = run_script(tmp_path, _gemini("AIza$x y"))
    assert result.returncode == 0, result.stderr
    assert _settings((home / ".env").read_text())["KB_LLM_API_KEY"] == "'AIza$x y'"
    assert stat.S_IMODE((home / ".env").stat().st_mode) == 0o600
    assert "KB_LLM_API_KEY=<hidden>" in result.stdout
    assert "AIza" not in result.stdout + result.stderr


@pytest.mark.parametrize("api_key", ["it's-a-key", "ends-in-\\"])
@pytest.mark.parametrize("existing", [None, "KB_NAMES=notes\n"])
def test_a_value_that_cannot_be_written_stops_the_script(tmp_path, api_key, existing):
    home, result = run_script(tmp_path, _gemini(api_key), existing=existing)
    assert result.returncode != 0
    assert "KB_LLM_API_KEY" in result.stderr and api_key not in result.stdout + result.stderr
    if existing is None:
        assert list(_env_files(home)) == []
    else:
        assert [p.name for p in _env_files(home)] == [".env"]
        assert (home / ".env").read_text() == existing


def test_a_quote_in_any_other_answer_stops_the_script_too(tmp_path):
    answers = ["", "y", "1", "l'anglais", "n", ""]
    home, result = run_script(tmp_path, answers)
    assert result.returncode != 0 and "KB_LANGUAGE" in result.stderr
    assert not (home / ".env").exists()


EXISTING = """\
# my own notes
KB_NAMES=alpha
KB_BIND=0.0.0.0
KB_BUCKET_NAME=custom
export TZ="Europe/Paris"
KB_S3_MODE=external
KB_EXT_S3_SECRET_KEY='s3cr3t $(touch pwned) `touch pwned`'
KB_LLM=gemini
KB_LLM_API_KEY="old-key"
KB_LANGUAGE=fr
MULTI="first \\"x\\"
KB_LANGUAGE=not a setting
last"
A2KB_IMAGE=registry.example.com/agent2kb:1
LAST=1"""


@pytest.mark.parametrize("args", [("--no-start",), ("--defaults", "--no-start")])
def test_settings_it_does_not_ask_about_are_carried_over(tmp_path, args):
    dotenv, out = run_setup(tmp_path, _gemini(""), args=args, existing=EXISTING)
    for kept in (
        "KB_BIND=0.0.0.0\n",
        "KB_BUCKET_NAME=custom\n",
        'export TZ="Europe/Paris"\n',
        "KB_S3_MODE=external\n",
        "KB_EXT_S3_SECRET_KEY='s3cr3t $(touch pwned) `touch pwned`'\n",
        'MULTI="first \\"x\\"\nKB_LANGUAGE=not a setting\nlast"\n',
        "LAST=1\n",
    ):
        assert dotenv.count(kept) == 1, kept
    # its own settings follow the answers, once each
    assert "KB_NAMES=research\n" in dotenv and "KB_NAMES=alpha" not in dotenv
    assert "KB_LANGUAGE=en\n" in dotenv and "KB_LANGUAGE=fr" not in dotenv
    assert "A2KB_IMAGE" not in dotenv
    # said by name, never by value
    assert (
        "previous .env: KB_BIND KB_BUCKET_NAME TZ KB_S3_MODE KB_EXT_S3_SECRET_KEY"
        " and 2 other setting(s)\n"
    ) in out
    dropped = "KB_LLM_API_KEY A2KB_IMAGE" if "--defaults" in args else "A2KB_IMAGE"
    assert f"your answers (still in the backup): {dropped}\n" in out
    assert "s3cr3t" not in out and "0.0.0.0" not in out
    assert not list(tmp_path.rglob("pwned"))  # copied as text, never evaluated


def test_the_api_key_already_in_env_is_kept_without_a_new_one(tmp_path):
    dotenv, out = run_setup(tmp_path, _gemini(""), existing=EXISTING)
    assert dotenv.count("KB_LLM_API_KEY") == 1 and 'KB_LLM_API_KEY="old-key"\n' in dotenv
    assert "Kept the API key" in out and "old-key" not in out


def test_a_new_api_key_replaces_the_old_one(tmp_path):
    dotenv, out = run_setup(tmp_path, _gemini("new-key"), existing=EXISTING)
    assert "KB_LLM_API_KEY=new-key\n" in dotenv and "old-key" not in dotenv
    assert "Kept the API key" not in out and "new-key" not in out


@pytest.mark.parametrize("before", ["KB_LLM=gemini\n", "KB_LLM=claude\n", ""])
def test_the_api_key_of_another_provider_is_not_reused(tmp_path, before):
    """A key left over next to claude may be anyone's: gemini, then claude, then groq."""
    answers = ["", "y", "4", "", "", "n", ""]
    existing = before + "KB_LLM_API_KEY=old-key\n"
    home, result = run_script(tmp_path, answers, existing=existing)
    assert result.returncode == 0, result.stderr
    dotenv = (home / ".env").read_text()
    assert "KB_LLM=groq" in dotenv and "KB_LLM_API_KEY" not in dotenv
    assert "not carried over: it was not set for groq" in result.stdout
    assert "(still in the backup): KB_LLM_API_KEY\n" in result.stdout
    assert "No API key" in result.stderr


def test_the_api_key_is_dropped_with_a_word_when_the_new_choice_needs_none(tmp_path):
    dotenv, out = run_setup(tmp_path, args=("--defaults", "--no-start"), existing=EXISTING)
    assert "KB_LLM=claude" in dotenv and "KB_LLM_API_KEY" not in dotenv
    assert "not carried over: it was not set for claude" in out and "old-key" not in out


MANAGED = {
    "KB_NAMES", "KB_SAMPLE", "KB_LLM", "KB_LLM_API_KEY", "KB_LLM_OLLAMA_HOST", "KB_LANGUAGE",
    "COMPOSE_PROFILES", "DOMAIN", "ACME_EMAIL", "A2KB_IMAGE", "A2READER_IMAGE", "A2READER_SOURCE",
}  # fmt: skip


def _statements(text: str) -> list[tuple[str, str]]:
    """(key, raw value) in order, read the way Compose does (compose-go, dotenv/parser.go):
    a quoted value ends at the first quote no backslash precedes, a backslash pair aside, and
    what follows it is the next statement, on the same line too."""
    found = []
    while text := text.lstrip():
        if text.startswith("#"):
            text = text.partition("\n")[2]
            continue
        m = re.match(r"(?:export\s+)?([^\s=:]+)[^\S\n]*(?:[=:][^\S\n]*|\n|$)", text)
        assert m, text
        text = text[m.end():]
        quoted = re.match(r"""(["'])((?:\\.|(?!\1)[^\\])*)\1""", text, re.S)
        if quoted:
            found.append((m[1], quoted[0]))
            text = text[quoted.end():]
        elif m[0].endswith("\n"):
            found.append((m[1], ""))
        else:
            assert not text.startswith(('"', "'")), "unterminated"
            value, _, text = text.partition("\n")
            found.append((m[1], value))
    return found


OLD_MANAGED = (
    "KB_NAMES=alpha\nKB_LLM=gemini\nKB_LLM_API_KEY=old-key\nKB_LANGUAGE=fr\nDOMAIN=old.example.com\n"
)


@pytest.mark.parametrize(
    "line, value",
    [
        (r'WINPATH="C:\\data\\"', r'"C:\\data\\"'),
        (r"WINPATH='C:\data\\'", r"'C:\data\\'"),
        (r'WINPATH="say \"hi\""', r'"say \"hi\""'),
        (r"WINPATH='it\'s'", r"'it\'s'"),
        (r'WINPATH="a\\\"b"', r'"a\\\"b"'),
        ('WINPATH="one\\\\\ntwo\\\\"', '"one\\\\\ntwo\\\\"'),
        ('WINPATH="ends in a backslash \\\n"', '"ends in a backslash \\\n"'),
        ('WINPATH="x" # KB_NAMES=comment', '"x"'),
        ('WINPATH="x" KB_NAMES=same-line', '"x"'),
        ("WINPATH='x'KB_LANGUAGE='de' DOMAIN=same.example.com", "'x'"),
        ("WINPATH=\"it's\"", "\"it's\""),
        ("WINPATH=C:\\data\\", "C:\\data\\"),
    ],
)
def test_no_managed_setting_hides_in_the_carried_over_part(tmp_path, line, value):
    existing = f"KB_BIND=0.0.0.0\n{line}\n{OLD_MANAGED}TZ=UTC\n"
    answers = ["beta", "y", "3", "brandnew", "", "n", ""]
    dotenv, out = run_setup(tmp_path, answers, existing=existing)
    carried = dotenv.split("# Carried over", 1)[1]
    kept = _statements("#" + carried)
    assert kept == [("KB_BIND", "0.0.0.0"), ("WINPATH", value), ("TZ", "UTC")]
    assert MANAGED.isdisjoint(k for k, _ in kept)
    keys = [k for k, _ in _statements(dotenv)]
    assert len(keys) == len(set(keys))
    now = dict(_statements(dotenv))
    assert (now["KB_NAMES"], now["KB_LLM_API_KEY"]) == ("beta", "brandnew")
    assert now["KB_LANGUAGE"] == "en"
    assert "DOMAIN" not in now
    assert "previous .env: KB_BIND TZ and 1 other setting(s)\n" in out


def test_a_byte_order_mark_does_not_hide_the_first_setting(tmp_path):
    dotenv, _ = run_setup(tmp_path, _gemini("k"), existing="\ufeffKB_NAMES=alpha\nTZ=UTC\n")
    assert "alpha" not in dotenv and "\ufeff" not in dotenv


@pytest.mark.parametrize("line", ['OTHER="open', "KB_LANGUAGE='open"])
def test_an_env_file_compose_cannot_read_is_left_alone(tmp_path, line):
    existing = f"{line}\n{OLD_MANAGED}"
    home, result = run_script(tmp_path, _gemini("k"), existing=existing)
    assert result.returncode != 0 and "The value in line 1 of" in result.stderr
    assert [p.name for p in _env_files(home)] == [".env"]
    assert (home / ".env").read_text() == existing


def test_a_login_inside_a_url_is_written_but_not_shown(tmp_path):
    url = "https://user:t0ken@git.example.com/team/agent2reader.git#v0.3.4"
    home, result = run_script(tmp_path, BASE + ["ssh://user:t0ken@git.example.com/x", url])
    assert result.returncode == 0, result.stderr
    assert f"A2READER_SOURCE='{url}'" in (home / ".env").read_text()
    assert "  A2READER_SOURCE=https://git.example.com/team/agent2reader.git\n" in result.stdout
    assert "(addresses are shown without a sign-in" in result.stdout
    assert "No Dockerfile in 'ssh://git.example.com/x'" in result.stdout
    assert "t0ken" not in result.stdout + result.stderr


DISPLAY = [
    # scheme, host and path; no sign-in, query or fragment
    ("https://git.example.com/team/r.git", "https://git.example.com/team/r.git"),
    ("https://git.example.com:8443/r.git", "https://git.example.com:8443/r.git"),
    ("https://git.example.com/r.git#v0.3.4", "https://git.example.com/r.git"),
    ("https://git.example.com/r.git?token=s3cret", "https://git.example.com/r.git"),
    ("https://git.example.com?token=s3cret", "https://git.example.com"),
    ("https://u:s3cret@git.example.com/r.git", "https://git.example.com/r.git"),
    ("https://s3cret@git.example.com/r.git#v1", "https://git.example.com/r.git"),
    ("https://u:s3@cret@git.example.com/r.git", "https://git.example.com/r.git"),
    ("https://u:s3cret@[2001:db8::1]:3000/r.git", "https://[2001:db8::1]:3000/r.git"),
    ("ssh://git:s3cret@git.example.com/r.git", "ssh://git.example.com/r.git"),
    # an `@` further on: part of the path, or of a password with a /, ? or #
    ("https://git.example.com/team@x/r.git", "https://<hidden>"),
    ("https://u:s3/cret@git.example.com/r.git", "https://<hidden>"),
    ("https://u:s3@x/cret@git.example.com/r.git", "https://<hidden>"),
    ("https://u:s3?cret@git.example.com/r.git", "https://<hidden>"),
    ("https://u:s3#cret@git.example.com/r.git", "https://<hidden>"),
    ("https://git.example.com/r.git?token=s3@cret", "https://<hidden>"),
    # without a scheme
    ("git@git.example.com:team/r.git", "git@git.example.com:team/r.git"),
    ("git@git.example.com:r.git", "git@git.example.com:r.git"),
    ("git@git.example.com:r.git?token=s3cret", "git@git.example.com:r.git"),
    ("git@git.example.com:r.git#s3cret", "git@git.example.com:r.git"),
    ("git@git.example.com:team@x/r.git", "<hidden>"),
    ("git@git.example.com:team/x@y.git", "<hidden>"),
    ("s3cret@git.example.com:team/r.git", "git.example.com:team/r.git"),
    ("s3cret@git.example.com/r.git", "git.example.com/r.git"),
    ("u:s3cret@git.example.com:r.git", "<hidden>"),
    ("git.example.com/r.git?token=s3cret", "git.example.com/r.git"),
    # not addresses
    ("/home/me/a@b/c#1/agent2reader", "/home/me/a@b/c#1/agent2reader"),
    ("you@example.com", "you@example.com"),
    ("research,work", "research,work"),
    ("", ""),
]


@pytest.mark.parametrize("value, shown", DISPLAY)
def test_what_is_shown_of_a_value(value, shown):
    script = (ROOT / "scripts" / "docker-setup.sh").read_text()
    function = re.search(r"^for_display\(\) \{\n.*?^\}\n", script, re.M | re.S).group(0)
    result = subprocess.run(
        ["bash", "-euc", function + 'for_display "$1"', "-", value], capture_output=True, text=True
    )
    assert (result.returncode, result.stdout, result.stderr) == (0, shown, "")


@pytest.mark.parametrize(
    "source, shown",
    [
        ("https://u:s3/cret@git.example.com/r.git", "https://<hidden>"),
        ("https://git.example.com/r.git?token=s3cret", "https://git.example.com/r.git"),
        ("git@git.example.com:r.git?token=s3cret", "git@git.example.com:r.git"),
    ],
)
def test_the_summary_shows_an_address_without_its_secrets(tmp_path, source, shown):
    home, result = run_script(tmp_path, BASE + [source])
    assert result.returncode == 0, result.stderr
    assert dict(_statements((home / ".env").read_text()))["A2READER_SOURCE"].strip("'") == source
    assert f"  A2READER_SOURCE={shown}\n" in result.stdout
    out = result.stdout + result.stderr
    assert source not in out and "s3cret" not in out and "cret@" not in out


@pytest.mark.parametrize(
    "source", ["u:s3cret@git.example.com:r.git", "git.example.com/r.git?token=s3cret"]
)
def test_an_address_that_is_refused_is_not_shown_in_full_either(tmp_path, source):
    _, result = run_script(tmp_path, BASE + [source, ""])
    assert f"No Dockerfile in '{dict(DISPLAY)[source]}'" in result.stdout
    assert "s3cret" not in result.stdout + result.stderr


@pytest.mark.parametrize("pasted", ["GSK_S3CRET==", "GSK_S3CRET=x", "AKIAS3CRET ="])
def test_only_names_from_env_example_are_shown(tmp_path, pasted):
    existing = f"KB_BIND=127.0.0.1\nCOMPOSE_FILE=a.yml\n{pasted}\nTZ=UTC\n"
    dotenv, out = run_setup(tmp_path, _gemini("k"), existing=existing)
    assert "previous .env: KB_BIND COMPOSE_FILE TZ and 1 other setting(s)\n" in out
    assert "S3CRET" not in out and f"\n{pasted}\n" in dotenv


def _utf8_locale() -> str:
    names = subprocess.run(["locale", "-a"], capture_output=True, text=True).stdout.split()
    found = [n for n in names if n.lower().replace("-", "").endswith(".utf8")]
    if not found:
        pytest.skip("no UTF-8 locale")
    return found[0]


@pytest.mark.parametrize(
    "existing, carried",
    [
        (b"KB_BIND=0.0.0.0 # f\374r alle\nKB_NAMES=alpha\n", b"KB_BIND=0.0.0.0 # f\374r alle\n"),
        (
            b'NOTE="caf\351\nKB_BUCKET_NAME=inner\nend"\nKB_NAMES=alpha\nTZ=UTC\n',
            b'NOTE="caf\351\nKB_BUCKET_NAME=inner\nend"\nTZ=UTC\n',
        ),
        (b"NOTE='caf\xc3\xa9'\nKB_NAMES=alpha\n", b"NOTE='caf\xc3\xa9'\n"),  # UTF-8 as well
    ],
)
def test_the_existing_file_is_copied_as_bytes_in_a_utf8_locale(tmp_path, existing, carried):
    env = {"LC_ALL": _utf8_locale()}
    home, result = run_script(tmp_path, _gemini("k"), existing=existing, env=env)
    assert result.returncode == 0, result.stderr
    assert (home / ".env").read_bytes().split(b"ask about these)\n")[1] == carried
    assert "Left out" not in result.stdout


def test_lines_that_are_not_settings_are_counted_never_shown(tmp_path):
    existing = (
        "# a comment\n\ngsk_s3cretPasted\nhello there s3cret\nNOTE=\"x\"s3cret junk\n"
        "czNjcmV0a2V5==\nKB_NAMES=alpha\n"
    )
    home, result = run_script(tmp_path, _gemini("k"), existing=existing)
    assert result.returncode == 0, result.stderr
    out = result.stdout + result.stderr
    assert "Left out: 3 line(s) that are not settings" in out
    assert "previous .env: 2 other setting(s)\n" in out  # NOTE, and base64 that ends in `=`
    assert "s3cret" not in out and "czNj" not in out
    carried = (home / ".env").read_text().split("ask about these)\n")[1]
    assert carried == 'NOTE="x"\nczNjcmV0a2V5==\n'
    (backup,) = home.glob(".env.bak-*")
    assert backup.read_text() == existing


def test_an_unclosed_quote_after_a_pasted_key_does_not_show_it(tmp_path):
    existing = "TZ=UTC\nA='1\n2'\ngsk_s3cret='open\n"
    _, result = run_script(tmp_path, _gemini("k"), existing=existing)
    assert result.returncode != 0 and "The value in line 4 of" in result.stderr
    assert "s3cret" not in result.stdout + result.stderr


#: Not in bash 3.2 (macOS), or different between GNU and BSD tools. None can be tried here.
NOT_PORTABLE = {
    "associative array, nameref or case attribute": r"\b(declare|local|typeset)\s+-\w*[Anlug]",
    "mapfile / readarray": r"\b(mapfile|readarray)\b",
    "case conversion or @ operator": r"\$\{\w+(\[[^]]*\])?(\^|,|@[A-Za-z]\})",
    "negative index or length": r"\$\{\w+\[\s*-|\$\{\w+:[^-=?+:}][^:}]*:\s*-",
    "[[ -v ]]": r"\[\[?\s+(!\s+)?-v\s",
    "wait -n": r"\bwait\s+-n",
    "printf %(...)T": r"%\([^)]*\)T",
    "coproc, |&, &>> or ;&": r"\bcoproc\b|\|&|&>>|;;?&",
    "array that fails under set -u when empty": r'(?<!\+)"\$\{\w+\[[@*]\]\}"|\$\{#\w+\[[@*]\]\}',
    "pattern written after =~": r"=~\s+(?!\$\w+\s)",
    "$'...' inside a quoted expansion": r"\$\{\w+[#%/][^}]*\$'",
    "GNU sed": r"\bsed\s+(-\w*[irsz]|--)",
    "GNU date": r"\bdate\s+(-|.*%N)",
    "GNU mktemp, cp, grep, stat or readlink": (
        r"\bmktemp\s+-|\bcp\s+(-a|--)|\bgrep\s+(-\w*P|--)|\bstat\s+-|\breadlink\s+-|\brealpath\b"
    ),
    "GNU head or tail counts, tac, sort -V": (
        r"\b(head|tail)\s+(-[nc]\s*-|--)|\btac\b|\bsort\s+(-\w*V|--)"
    ),
    "echo with options": r"\becho\s+-[neE]",
}


def _not_portable(script: str) -> list[str]:
    code = [ln for ln in script.splitlines() if not ln.lstrip().startswith("#")]
    return [f"{what}: {ln.strip()}" for what, rx in NOT_PORTABLE.items()
            for ln in code if re.search(rx, ln)]  # fmt: skip


def test_the_script_stays_within_bash_3_2_and_bsd_tools():
    assert _not_portable((ROOT / "scripts" / "docker-setup.sh").read_text()) == []


@pytest.mark.parametrize(
    "line",
    ["declare -A m", "local -n ref=$1", "mapfile -t x", 'echo "${x,,}"', "echo ${x^^}", "${a[-1]}",
     "${x:0:-1}", "[[ -v x ]]", "wait -n", "printf '%(%Y)T'", 'for i in "${a[@]}"; do',
     '[ "${#a[@]}" -gt 0 ]', "[[ $x =~ ^a.*$ ]]", "sed -i s/a/b/ f", "sed -r x", "date -d now",
     "stat -c %a f", "cmd |& tee", "readlink -f x", "head -n -1 f", "head -n-1", "head -c -2",
     "tac f", "sort -V", "sort -rV", "echo -e x", "echo -n x", "grep -P x", "grep -oP x",
     "date --date=now", "sed -i.bak s/a/b/ f"],
)  # fmt: skip
def test_the_portability_check_sees_what_it_looks_for(line):
    assert _not_portable(line)


def test_the_backup_is_private_and_a_second_run_changes_nothing(tmp_path):
    home, result = run_script(tmp_path, _gemini(""), existing=EXISTING)
    assert result.returncode == 0, result.stderr
    (backup,) = home.glob(".env.bak-*")
    assert backup.read_text() == EXISTING
    assert stat.S_IMODE(backup.stat().st_mode) == 0o600
    first = (home / ".env").read_text()
    again, _ = run_setup(tmp_path / "again", _gemini(""), existing=first)
    assert again == first
