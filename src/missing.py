"""A package the full install has and a small install does not.

A small install leaves out the heavy packages (a browser driver, a scientific library, a
graph library, a PDF writer, a phone-number book, the search model, compression, security
keys). Code that wants one imports it through `need`, which turns the bare ModuleNotFoundError
into one sentence naming the command, so nobody meets a traceback.
"""
from __future__ import annotations

import importlib
import json
from pathlib import Path
from typing import Any

RUN = "./osiris"        # how every page and message tells a stranger to run a command

# every top-level package the small install may lack (the guard tests read this list)
FULL_ONLY = ("playwright", "pyee", "scipy", "igraph", "reportlab", "PIL", "phonenumbers",
             "model2vec", "tokenizers", "zstandard", "fido2", "keyring")


class MissingPackage(RuntimeError):
    """Raised with the whole sentence; the command line and the console print it as it is."""


def full_command() -> str:
    """The command that gives THIS install the full set of packages. Setup's own record says
    what the install is: one made by setup without a worker is small, and `--with-worker` is
    how it grows; with a worker (or no record, a developer's own checkout) the default
    `uv sync` already is the full set."""
    try:
        rec = json.loads((Path.home() / ".local" / "state" / "osiris" / "setup.json").read_text())
    except (OSError, ValueError):
        return "uv sync"
    if isinstance(rec, dict) and rec.get("worker") is False and rec.get("profile") != "full":
        return f"{RUN} setup --with-worker"
    return "uv sync"


def sentence(package: str, what: str) -> str:
    return (f"{what} needs the package {package}, which only the full install has. "
            f"Add it with `{full_command()}` and run the command again.")


def capabilities(redis_url: str = "") -> dict[str, bool]:
    """What this install can do, as plain yes or no, for a page that must not offer what cannot
    work: the map (the graph library), a security key (the keys library), the background worker
    (its queue library, and an address for the queue), and search by meaning (the search model).
    A look for the package, never an import."""
    import importlib.util

    def has(name: str) -> bool:
        try:
            return importlib.util.find_spec(name) is not None
        except (ImportError, ValueError):
            return False

    return {"map": has("igraph"), "security_key": has("fido2"),
            "worker": has("arq") and redis_url.strip().lower() not in ("", "off", "none"),
            "meaning_search": has("model2vec")}


def need(package: str, what: str) -> Any:
    """Import `package`, or raise MissingPackage with one sentence about `what` needs it."""
    try:
        return importlib.import_module(package)
    except ModuleNotFoundError as exc:
        if (exc.name or "").split(".")[0] != package.split(".")[0]:
            raise            # a package it needs is missing for another reason: say so as is
        raise MissingPackage(sentence(package, what)) from None


def small_install() -> bool:
    """Is this a small install made by setup? Decided by setup's own record and nothing else,
    by the rule ./osiris uses: a worker, a Redis or the full tool set makes it a full install.
    No record (a checkout that setup never touched, our own machine) is not a small install."""
    try:
        rec = json.loads((Path.home() / ".local" / "state" / "osiris" / "setup.json").read_text())
    except (OSError, ValueError):
        return False
    if not isinstance(rec, dict) or rec.get("profile") == "full":
        return False
    from src.installer import _has_worker

    return not _has_worker(rec, False)
