"""Commands that are printed for a person to copy into a shell: the one way to build them.

A KB name, a path or an address can come from a project config someone else wrote, and
old-format configs accept any name, so every value is quoted for bash and zsh. Values that
need no quotes are printed as they are.
"""

from __future__ import annotations

import shlex
import unicodedata
from pathlib import Path, PurePath


class NotPasteable(ValueError):
    """The value cannot be part of a command to copy; the message says why."""


def _invisible(text: str) -> bool:
    return any(unicodedata.category(c) in ("Cc", "Cf", "Cs", "Zl", "Zp") for c in text)


def word(value: object) -> str:
    """``value`` as one word of a command.

    A ``Path`` becomes absolute, because the command may be pasted in another folder, where a
    relative one is another file. Pass paths as ``Path``, not as text. A ``~`` is not expanded:
    where agent2kb expands one it does so when it reads the setting, and elsewhere it is a folder
    of that name. ``..`` stays, since removing it can change the file when a folder is a link.

    A line break or another invisible character raises ``NotPasteable``: quotes do not help
    there, because each line on the screen could be pasted on its own.
    """
    text = str(Path(value).absolute() if isinstance(value, PurePath) else value)
    if _invisible(text):
        raise NotPasteable(
            f"No command to copy can be shown: {text!r} contains a line break or another "
            "invisible character."
        )
    # zsh replaces a leading `=name` by the path of that program; shlex.quote leaves it bare.
    return f"'{text}'" if text.startswith("=") and shlex.quote(text) == text else shlex.quote(text)


def argument(value: object) -> str:
    """Like ``word``, for a value that is not the value of an option: ``-- -x`` for ``-x``."""
    text = word(value)
    return f"-- {text}" if str(value).startswith("-") else text


def command(template: str, *values: object) -> str:
    """``command("a2kb -p {} compile", kb)``: the command, or ``NotPasteable``."""
    return template.format(*(word(v) for v in values))


def a2kb(config_path: Path | None) -> tuple[str, tuple[Path, ...]]:
    """How a command starts, as template and values: with ``--config`` when there is a path.

    ``start, at = a2kb(path)``, then ``command(start + " -p {} compile", *at, kb)``.
    """
    return ("a2kb --config {}", (config_path,)) if config_path else ("a2kb", ())


def in_text(template: str, *values: object, ticks: bool = True) -> str:
    """``command()`` for the middle of a message, in backticks; or, in parentheses, why there
    is none."""
    try:
        text = command(template, *values)
    except NotPasteable as e:
        return f"({str(e).rstrip('.')})"
    return f"`{text}`" if ticks else text


def shown(value: object) -> str:
    """``value`` for the text around a command: as it is, or escaped (``\\n``) when a line break
    or an invisible character in it could make a line of its own."""
    text = str(value)
    return repr(text)[1:-1] if _invisible(text) else text
