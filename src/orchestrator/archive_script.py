"""The database container's own copy of the log-archiving script, kept the same as the checkout's.

The compose files link scripts/osiris_archive_wal.sh into the container, so an edit there is live
at once. A container created by hand before that link existed holds a plain copy instead, and an
edit never reaches it: this machine's ran a copy that was months old while two rounds of mends to
the script were believed live. `osiris deploy` calls this: same content, nothing to do; an older
copy is checked and moved into place in one step, with the replaced one kept beside it.
"""
from __future__ import annotations

import asyncio
import hashlib
from pathlib import Path

CONTAINER = "osiris-pg"
INSIDE = "/var/lib/postgresql/data/osiris_archive_wal.sh"
_WAIT = 20.0

# Reads the new script from its input and wants its sha256 as the first argument: a script cut off
# at a line end is still valid shell, so `bash -n` alone would let half of one in. A file that is
# linked in from outside cannot be moved over, and the old one then stays as it is (mv fails). Each
# replaced copy keeps a name of its own (its checksum), so no round writes over another.
_PUT = f"""set -e
trap 'rm -f {INSIDE}.new' EXIT
sum() {{ sha256sum < "$1" | cut -d" " -f1; }}
cat > {INSIDE}.new
[ "$(sum {INSIDE}.new)" = "$1" ] || {{ echo "only part of the new script arrived" >&2; exit 3; }}
bash -n {INSIDE}.new
old=$(sum {INSIDE})
cp -p {INSIDE} "{INSIDE}.bak-${{old:0:8}}"
sync {INSIDE}.new
mv {INSIDE}.new {INSIDE}
"""


async def _docker(*args: str, stdin: bytes | None = None) -> tuple[int, bytes, str]:
    try:
        proc = await asyncio.create_subprocess_exec(
            "docker", *args, stdin=asyncio.subprocess.PIPE if stdin is not None
            else asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
    except OSError as exc:
        return 127, b"", str(exc)
    try:
        out, err = await asyncio.wait_for(proc.communicate(stdin), timeout=_WAIT)
    except TimeoutError:
        proc.kill()
        await proc.wait()
        return 124, b"", f"no answer within {_WAIT:.0f} s"
    return proc.returncode or 0, out, err.decode(errors="replace").strip()


async def bring_up_to_date(repo_root: Path, container: str = CONTAINER) -> str:
    """One line saying what stood in the container and what was done. Never raises and never
    stops a deploy: the script already there goes on working."""
    source = repo_root / "scripts" / "osiris_archive_wal.sh"
    try:
        wanted = source.read_bytes()
    except OSError:
        return "log archiving script: not in this checkout, nothing compared"
    code, have, err = await _docker("exec", container, "cat", INSIDE)
    if code != 0:
        return f"WARNING: log archiving script in {container} could not be read: {err[:200]}"
    if have == wanted:
        return "log archiving script: the container runs this version"
    code, _, err = await _docker(
        "exec", "-i", "-u", "postgres", container, "bash", "-c", _PUT, "put",
        hashlib.sha256(wanted).hexdigest(), stdin=wanted)
    if code != 0:
        return ("WARNING: the container runs an OLDER log archiving script and it could not be "
                f"replaced: {err[:200]}")
    kept = f"{INSIDE}.bak-{hashlib.sha256(have).hexdigest()[:8]}"
    code, have, err = await _docker("exec", container, "cat", INSIDE)
    if code != 0 or have != wanted:
        return ("WARNING: the log archiving script was replaced but does not read back the same; "
                f"the earlier one is at {kept}")
    return ("log archiving script: the container ran an older copy, now this version (the earlier "
            f"one is kept at {kept})")
