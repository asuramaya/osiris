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
    how it grows; with a worker (or no record, a developer's own checkout) `uv sync --group full`
    gives the full set."""
    try:
        rec = json.loads((Path.home() / ".local" / "state" / "osiris" / "setup.json").read_text())
    except (OSError, ValueError):
        return "uv sync --group full"
    if isinstance(rec, dict) and rec.get("worker") is False and rec.get("profile") != "full":
        return f"{RUN} setup --with-worker"
    return "uv sync --group full"


def sentence(package: str, what: str) -> str:
    return (f"{what} needs the package {package}, which only the full install has. "
            f"Add it with `{full_command()}` and run the command again.")


def capabilities(redis_url: str = "") -> dict[str, bool]:
    """What this install can do, as plain yes or no, for a page that must not offer what cannot
    work: the map (the graph library), a security key (the keys library), the background worker
    (its queue library, and an address for the queue), and search by meaning (the search model).
    A look for the package, never an import. `deploy_units`: the services and timers kept in
    deploy/ run here, the copies to another place and their checks among them. Setup installs
    none of them, with a worker or without, so an install it made (it keeps a record) has none."""
    import importlib.util

    def has(name: str) -> bool:
        try:
            return importlib.util.find_spec(name) is not None
        except (ImportError, ValueError):
            return False

    return {"map": has("igraph"), "security_key": has("fido2"),
            "worker": has("arq") and redis_url.strip().lower() not in ("", "off", "none"),
            "meaning_search": has("model2vec"),
            "deploy_units": not (
                Path.home() / ".local" / "state" / "osiris" / "setup.json").is_file()}


def meaning_not_ready() -> str:
    """The one calm sentence for search by meaning when its model is not on this computer: what
    is the matter and the command that fixes it (setup asks before it downloads anything)."""
    return ("Search by meaning is not ready: its model is not on this computer yet. "
            f"`{RUN} setup --with-worker` gets it (setup asks before it downloads).")


def no_map() -> str | None:
    """Why this install cannot draw the map, for a reader; None where it can. A page is told
    before it asks for the map, because a browser writes every refused request to its console."""
    if capabilities()["map"]:
        return None
    return ("Drawing the map needs the package igraph, which only the full install has. "
            f"Add it with `{full_command()}`.")


def words_only(can: dict[str, bool]) -> str | None:
    """One line for a search that found nothing where only the words themselves are compared;
    None where search by meaning is here."""
    if can.get("meaning_search") is not False:
        return None
    return ("Search here finds only the words as you type them. The full install also searches "
            f"by meaning. Add it with `{full_command()}`.")


def full_adds(can: dict[str, bool]) -> str | None:
    """One line on what the full install would add to this one; None where nothing is missing."""
    more = [words for key, words in (
        ("map", "the map"), ("meaning_search", "search by meaning"),
        ("security_key", "recovery with a security key"),
        ("worker", "background work such as encrypting older records")) if can.get(key) is False]
    if not more:
        return None
    listed = more[0] if len(more) == 1 else f"{', '.join(more[:-1])} and {more[-1]}"
    return f"The full install adds {listed}. Add it with `{full_command()}`."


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
