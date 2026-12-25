#!/usr/bin/env python3
"""Read an Osiris open-format file with nothing but the Python standard library.

Written from the format's description in docs/CLI.md alone; it imports nothing from Osiris.
It checks every checksum, then prints the decisions, the open promises and the handoffs, each
with who wrote it. `--json` prints the same as one JSON document. Exit 0: the file is whole.
Exit 2: it was refused, and the message says why (a refused file has proved nothing).

    python3 read_open_format.py FILE [--json]
"""

from __future__ import annotations

import hashlib
import json
import sys

FORMAT = "osiris-open-format"
VERSION = 1


class Refused(Exception):
    pass


def _h(obj: dict) -> str:
    body = {k: v for k, v in obj.items() if k != "h"}
    text = json.dumps(body, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def load(path: str) -> list[dict]:
    """Every line of the file, checked; or Refused, saying why."""
    try:
        with open(path, encoding="utf-8") as fh:
            raw = fh.read()
    except (OSError, UnicodeDecodeError) as exc:
        raise Refused(f"cannot read the file as text: {exc}") from exc
    rows: list[dict] = []
    for number, line in enumerate(raw.split("\n"), 1):
        if not line.strip():
            continue
        try:
            obj = json.loads(line)
        except ValueError as exc:
            raise Refused(f"line {number} is not JSON ({exc})") from exc
        if not isinstance(obj, dict) or "t" not in obj:
            raise Refused(f"line {number} is not a record")
        if not rows and (obj.get("t") != "header" or obj.get("format") != FORMAT):
            raise Refused(f"this is not an {FORMAT} file")
        if not rows:
            version = obj.get("version")
            if not isinstance(version, int) or version > VERSION:
                raise Refused(f"version {version!r} is newer than {VERSION}")
        if obj.get("h") != _h(obj):
            raise Refused(f"line {number} does not match its checksum")
        if rows and rows[-1]["t"] == "end":
            raise Refused(f"line {number} comes after the end marker")
        rows.append(obj)
    if not rows or rows[-1]["t"] != "end":
        raise Refused("there is no end marker; the file was cut short")
    end, body = rows[-1], rows[:-1]
    if end.get("count_before") != len(body):
        raise Refused(f"the end marker counts {end.get('count_before')} lines, {len(body)} found")
    joined = "".join(r["h"] for r in body)
    if end.get("sha256") != hashlib.sha256(joined.encode("utf-8")).hexdigest():
        raise Refused("the whole-file checksum does not match")
    return rows


def _current(facts: list[dict]) -> dict:
    """The value of each name: highest confidence, then later observed_at, then later line."""
    best: dict[str, tuple] = {}
    for position, a in enumerate(facts):
        key = (a.get("confidence") or 0, a.get("observed_at") or "", position)
        if a["name"] not in best or key > best[a["name"]][0]:
            best[a["name"]] = (key, a)
    return {name: pair[1] for name, pair in best.items()}


def summarise(rows: list[dict]) -> dict:
    objects = {r["id"]: r for r in rows if r["t"] == "object"}
    facts: dict[str, list[dict]] = {}
    for r in rows:
        if r["t"] == "assertion":
            facts.setdefault(r["object"], []).append(r)
    out: dict[str, list] = {"decisions": [], "open_promises": [], "handoffs": []}
    for oid, obj in objects.items():
        now = _current(facts.get(oid, []))

        def val(name: str, now: dict = now) -> object:
            # a file passed on by an import keeps the original under claimed_<name>
            for key in (name, "claimed_" + name):
                if key in now:
                    return now[key]["value"]
            return None

        summaries = [a for a in facts.get(oid, []) if a["name"] == "summary"]
        summary = val("summary")
        if obj["native_type"] not in ("Decision", "Thread") or not summary:
            continue
        first = summaries[0] if summaries else None
        item = {"id": oid, "short": oid[:8], "kind": val("kind"), "summary": summary,
                "written_by": first["source"] if first else None,
                "written_at": first["observed_at"] if first else None,
                "imported": bool(first and str(first["source"]).startswith("imported("))}
        handoff = val("kind") == "handoff" or val("is_handoff") in (True, "true")
        if obj["native_type"] == "Decision":
            out["decisions"].append(item)
        elif val("status") == "open":
            out["open_promises"].append(item)
        if handoff:
            out["handoffs"].append(item)
    return out


def main(argv: list[str]) -> int:
    args = [a for a in argv if not a.startswith("--")]
    if len(args) != 1:
        print(__doc__, file=sys.stderr)
        return 2
    try:
        rows = load(args[0])
    except Refused as exc:
        print(f"refused: {exc}", file=sys.stderr)
        return 2
    result = summarise(rows)
    result["writer_says_its_scan_could_not_see"] = rows[-1].get("scan_blind") or []
    if "--json" in argv:
        print(json.dumps(result, indent=1, ensure_ascii=False))
        return 0
    for title, key in (("Decisions", "decisions"), ("Open promises", "open_promises"),
                       ("Handoffs", "handoffs")):
        print(f"\n{title} ({len(result[key])})")
        for it in result[key]:
            mark = "  [claimed by a file]" if it["imported"] else ""
            print(f"- {it['short']} {it['kind'] or '-'}: {it['summary']}\n"
                  f"    written by {it['written_by']} at {it['written_at']}{mark}")
    for line in result["writer_says_its_scan_could_not_see"]:
        print(f"\nthe writer's privacy scan could not see: {line}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
