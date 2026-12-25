"""A package the full install has and a small install does not.

A small install leaves out the heavy packages (a browser driver, a scientific library, a
graph library, a PDF writer, a phone-number book, the search model, compression, security
keys). Code that wants one imports it through `need`, which turns the bare ModuleNotFoundError
into one sentence naming the command, so nobody meets a traceback.
"""
from __future__ import annotations

import importlib
from typing import Any

FULL_COMMAND = "uv sync --extra full"

# every top-level package the small install may lack (the guard tests read this list)
FULL_ONLY = ("playwright", "pyee", "scipy", "igraph", "reportlab", "PIL", "phonenumbers",
             "model2vec", "tokenizers", "zstandard", "fido2", "keyring")


class MissingPackage(RuntimeError):
    """Raised with the whole sentence; the command line and the console print it as it is."""


def sentence(package: str, what: str) -> str:
    return (f"{what} needs the package {package}, which only the full install has. "
            f"Add it with `{FULL_COMMAND}` and run the command again.")


def need(package: str, what: str) -> Any:
    """Import `package`, or raise MissingPackage with one sentence about `what` needs it."""
    try:
        return importlib.import_module(package)
    except ModuleNotFoundError as exc:
        if (exc.name or "").split(".")[0] != package.split(".")[0]:
            raise            # a package it needs is missing for another reason: say so as is
        raise MissingPackage(sentence(package, what)) from None
