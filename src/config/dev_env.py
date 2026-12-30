"""Canonical dev-box env resolution: one place for the fallback values every dev-facing
systemd user unit already inlines by hand (deploy/osiris-manager.service, deploy/user/
osiris-console.service, deploy/user/osiris-pulse.service: DATABASE_URL=...:5601/osiris,
REDIS_URL=...:6396/0), which half a dozen scripts also re-hardcode independently. That
duplication is known debt, not fixed here, since none of those scripts are this module's
territory.

The bug this closes: Settings.database_url's class default is
postgresql://...@127.0.0.1:5432/osiris, the production shape (a real deploy sets
DATABASE_URL via /etc/osiris/osiris.env, an EnvironmentFile systemd always sources
first). A bare `osiris` invocation on this dev box has no such file, and this repo's own
.env carries no DATABASE_URL/REDIS_URL at all (confirmed empirically), so without this
fallback it would silently target 5432, which is not the dev instance at all. An explicit
env var (a real production deploy, or a developer's own override) always wins; this only
fills the gap a bare CLI call would otherwise leave, and only for `osiris` CLI
processes -- get_settings() itself is untouched."""
from __future__ import annotations

import os
from pathlib import Path

DEV_DATABASE_URL = "postgresql://osiris:osiris@127.0.0.1:5601/osiris"
DEV_REDIS_URL = "redis://127.0.0.1:6396/0"


# What a script gets when no Osiris is set up for this user: an address that can never connect
# (the .invalid domain is reserved for exactly that), whose name says why. A script's `--help`
# and its imports still work; the first connection fails with these words in the message.
NO_OSIRIS_URL = "postgresql://osiris@no-osiris-set-up-run-osiris-setup.invalid:5432/osiris"
NO_OSIRIS = ("no Osiris is set up for this user: run `osiris setup` (or export DATABASE_URL "
             "to the database you mean)")


def _install_env() -> Path:
    """The file `osiris setup` writes: this home's own install, readable only by its owner."""
    return Path.home() / ".config" / "osiris" / "install.env"


def _deployed_copy() -> Path:
    """Where this box's deployed copy of the code lives. Only the operator's own box has it."""
    return Path.home() / ".local" / "share" / "osiris" / "deployed"


PUBLIC_DATABASE_PREFIX = "postgresql://osiris:osiris@127.0.0.1:"


def _install_values() -> dict[str, str]:
    values: dict[str, str] = {}
    try:
        for line in _install_env().read_text().splitlines():
            key, sep, value = line.partition("=")
            if sep and key in ("DATABASE_URL", "REDIS_URL"):
                values[key] = value.strip()
    except OSError:
        pass
    return values


def _host_port(url: str) -> str:
    return url.split("@", 1)[-1].split("/", 1)[0]


def install_database_url() -> str | None:
    """The database address of this home's install file, if it has one."""
    return _install_values().get("DATABASE_URL")


def prefer_install_env() -> None:
    """An address exported by an old shell or an old settings file still carries the public
    password of this computer's own database port (every agent session of this project exports
    it). Once the install file holds another password for the same port, the install file wins:
    the exported one would only be refused. Any other exported address is left alone."""
    url = os.environ.get("DATABASE_URL", "")
    if not url.startswith(PUBLIC_DATABASE_PREFIX):
        return
    mine = _install_values()
    theirs = mine.get("DATABASE_URL", "")
    if not theirs or theirs.startswith(PUBLIC_DATABASE_PREFIX):
        return
    if _host_port(theirs) != _host_port(url):
        return
    os.environ["DATABASE_URL"] = theirs
    redis = os.environ.get("REDIS_URL", "")
    if mine.get("REDIS_URL") and redis.startswith("redis://127.0.0.1:"):
        os.environ["REDIS_URL"] = mine["REDIS_URL"]


def apply_dev_fallback() -> None:
    """Decide which database a bare `osiris` command uses, in this order, first match wins:

      1. an exported DATABASE_URL (a production deploy's osiris.env, or one's own override);
      2. this home's own install (~/.config/osiris/install.env, written by `osiris setup`),
         which settings then read themselves;
      3. the dev values below, ONLY if this home has this box's deployed copy of the code
         (~/.local/share/osiris/deployed): the operator's own box and nowhere else;
      4. otherwise stop with one plain sentence. A throwaway home, a stranger's machine or a
         test must never fall through to a database this code merely knows the address of.

    Found the hard way: an install's own file lost to this fallback (an environment variable
    beats a file) and `osiris decide` in a throwaway home wrote to the box's live graph.
    REDIS_URL follows the same order, but is never a reason to stop on its own."""
    prefer_install_env()
    if url := os.environ.get("DATABASE_URL"):
        # the dev queue only beside the dev database: a trial that names its own database
        # must not hand its jobs to this box's live worker
        if url.partition("?")[0] == DEV_DATABASE_URL and _deployed_copy().exists():
            os.environ.setdefault("REDIS_URL", DEV_REDIS_URL)
        return
    if _install_env().exists():
        return
    if _deployed_copy().exists():
        os.environ.setdefault("DATABASE_URL", DEV_DATABASE_URL)
        os.environ.setdefault("REDIS_URL", DEV_REDIS_URL)
        return
    raise SystemExit(NO_OSIRIS)


def resolve_database_url() -> str:
    """The same four rules for a script that wants the address itself: the exported one, else
    this home's install file, else the dev address on the operator's own box, else an address
    that can never connect (never an exception here: scripts call this at import, and
    `--help` must keep working)."""
    prefer_install_env()
    url = os.environ.get("DATABASE_URL")
    if url:
        return url
    try:
        for line in _install_env().read_text().splitlines():
            if line.startswith("DATABASE_URL="):
                return line.split("=", 1)[1].strip()
    except OSError:
        pass
    if _deployed_copy().exists():
        return DEV_DATABASE_URL
    return NO_OSIRIS_URL


def nameless_live_db(dsn: str, name: str | None) -> str | None:
    """Why a connection to the live graph is refused to a program that does not say who it is, or
    None. Every part of Osiris names itself when it opens the database; a few lines typed to look
    into a fault do not, and two such trials left made-up agents with thousands of made-up values
    in the live graph."""
    from urllib.parse import urlsplit

    if name or os.environ.get("OSIRIS_ALLOW_LIVE") == "1" or not _deployed_copy().exists():
        return None
    there, live = urlsplit(dsn), urlsplit(DEV_DATABASE_URL)
    if (there.port, there.path) != (live.port, live.path) or there.hostname not in (
            "127.0.0.1", "localhost", "::1"):
        return None
    return ("refusing: this is the live graph, and the program that asks for it does not say "
            "who it is. Try it out in a test (the `actions` fixture has a database of its own), "
            "or set OSIRIS_ALLOW_LIVE=1 if you mean the live graph.")


def refuse_silent_live_db(caller: str) -> str | None:
    """A shared guard for one-off, human-run scripts: on this box there is no isolated
    dev instance -- `DEV_DATABASE_URL` above (5601) is the same database every deployed
    service's own DATABASE_URL points at (see `apply_dev_fallback`'s docstring: a real
    production deploy sets DATABASE_URL via /etc/osiris/osiris.env, which does not exist
    here). A script that neither the caller nor any deployed unit's environment already
    set DATABASE_URL for is about to hit that same live graph by accident,
    indistinguishable from a real confirmed run. Returns the refusal message (never
    prints or exits itself -- the caller decides its own exit convention) when
    DATABASE_URL is unset and `OSIRIS_ALLOW_LIVE` is not "1"; returns None when the
    caller may proceed (an explicit DATABASE_URL, including one a deployed unit's own
    environment already carries, always wins and is never blocked).

    Never call this from a script that is itself the deployed automation -- those exist
    to run against the real graph on every ordinary invocation with nobody manually
    confirming; guarding them would break routine operation across the fleet. Reserve
    this for exploratory or scratch-run tools, never a deliberate, already-authorized
    process's own entry point."""
    if (os.environ.get("DATABASE_URL") or os.environ.get("OSIRIS_ALLOW_LIVE") == "1"
            or _install_env().exists()):
        return None
    if not _deployed_copy().exists():
        return f"{caller}: refusing, {NO_OSIRIS}."
    return (
        f"{caller}: refusing, no DATABASE_URL is set, and this box's own dev fallback "
        "points at the same database every deployed service uses (no isolated dev "
        "instance exists here). Set DATABASE_URL to a scratch instance, or "
        "OSIRIS_ALLOW_LIVE=1 to confirm you mean the real graph."
    )
