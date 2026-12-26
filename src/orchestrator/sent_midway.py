"""A message sent while the agent works, put where it belongs: at the time it was sent.

Claude Code writes such a message down in up to three places, and none of them is a line of its
own like an ordinary message:

  queue-operation enqueue   when it was sent, with its words (this line stands at the right place)
  queue-operation remove    when the agent took it into the running turn, or when it was taken back
  attachment queued_command the words and pictures the agent got (`timestamp` as in the first)

Where the turn ended before it was read, an ordinary user line comes instead of the last two. A
message with pictures has no words in its first line: the time alone says which one it is. A message
sent to an agent that did nothing is queued for an instant too: there the ordinary line stands and
the queue lines say nothing. What is told is only what the record proves:

  item["midway"] = {"waiting": True}   sent, not read yet
                   {"read": time}      read then
                   {}                  sent; the record does not say what became of it
  item["alias"]        the id of the later line with the same words (search finds that one)
"""
from __future__ import annotations

import json
import re
from collections.abc import Callable, Iterable
from datetime import datetime
from typing import Any

from src.orchestrator.said_between import plain

Item = dict[str, Any]
Parse = Callable[[int, bytes | None], tuple[list[Item], dict[str, dict[str, Any]]]]
# the two records of one sending may differ by a few thousandths of a second
_SAME_TIME = 1.0
_BASH = re.compile(r"</?bash-input>")
_SENT_AT = re.compile(rb'"sentAtMs":(\d+)')


def _when(at: Any) -> float | None:
    if isinstance(at, int | float):
        return at / 1000
    try:
        return datetime.fromisoformat(str(at)).timestamp()
    except ValueError:
        return None


def _words(text: Any) -> str:
    return " ".join(_BASH.sub("", plain(str(text or ""))).split())


def about_queue(raw: bytes | None) -> bool:
    """Whether a line can belong to a message that waited, judged without reading it as JSON."""
    return raw is not None and (b'"queue-operation"' in raw[:200] or (
        b'"queued_command"' in raw and b'"attachment"' in raw[:400]))


class Midway:
    """Follows the queue through the lines of a record, oldest first. `feed` says for each line what
    changed: ("item", item) for something new, ("update", {id, ...}) for something already told,
    where {"gone": True} takes it away. `back(offset, words, sent)` finds the sending of a message
    that was sent before the first line fed; it is asked only when a line needs one."""

    def __init__(self, parse: Parse, who: Callable[[str], str],
                 back: Callable[[int, str, float | None], Item | None]) -> None:
        self.parse, self.who, self.back = parse, who, back
        self.open: list[Item] = []       # sent, and nothing more is known yet
        self.taken: list[Item] = []      # left the queue; the words the agent got come next
        self.reads: dict[str, Any] = {}  # when words left the queue whose sending had none

    def sent(self, offset: int, obj: dict[str, Any]) -> Item | None:
        """The item of an enqueue line that holds a person's words, else None. A line without words
        (there were pictures) gives an item that is "gone" until the words are known."""
        text = obj.get("content")
        if obj.get("operation") != "enqueue":
            return None
        if text is None:
            return {"id": f"{offset}.0", "at": obj.get("timestamp"), "who": "you", "text": "",
                    "tool": None, "gone": True}
        if not isinstance(text, str) or not text.strip():
            return None
        items, _ = self.parse(offset, json.dumps({
            "type": "user", "timestamp": obj.get("timestamp"),
            "message": {"content": text}}).encode())
        if len(items) != 1 or items[0]["who"] not in ("you", "peer"):
            return None
        return {**items[0], "midway": {"waiting": True}}

    def _match(self, among: list[Item], text: str, sent: float | None) -> Item | None:
        it = next((i for i in among if same(i, text, sent)), None)
        if it is not None:
            among.remove(it)
        return it

    def _found(self, offset: int, text: str, sent: float | None) -> Item | None:
        return (self._match(self.taken, text, sent) or self._match(self.open, text, sent)
                or self.back(offset, text, sent))

    def feed(self, offset: int, raw: bytes | None) -> tuple[
            list[tuple[str, Item]], dict[str, dict[str, Any]]]:
        """(events, results) of one line; the results are those of parse_line."""
        if about_queue(raw):
            try:
                obj = json.loads(raw or b"")
            except ValueError:
                return [], {}
            if isinstance(obj, dict) and obj.get("type") == "queue-operation":
                return self._queue(offset, obj), {}
            if isinstance(obj, dict) and obj.get("type") == "attachment":
                return self._absorbed(offset, raw), {}
        items, results = self.parse(offset, raw)
        if self.open and any(i["who"] in ("agent", "tool") for i in items):
            for it in self.open:
                it["busy"] = True
        said = [i for i in items if i["who"] in ("you", "peer")]
        if said and raw is not None:
            return self._turn(offset, raw, items, said), results
        out: list[tuple[str, Item]] = [("item", i) for i in items]
        for note in (i for i in items if i["who"] == "note" and self.open):
            woke = self._match(self.open, _words(note["text"]), None)
            if woke is not None:         # a wake-up a program had set: nobody's words
                out.insert(0, ("update", {"id": woke["id"], "gone": True}))
        return out, results

    def _queue(self, offset: int, obj: dict[str, Any]) -> list[tuple[str, Item]]:
        new = self.sent(offset, obj)
        if new is not None:
            self.open.append(new)
            return [("item", new.copy())]
        op, text = obj.get("operation"), _words(obj.get("content"))
        if op == "remove" and text:
            absorbed = obj.get("reason") == "absorbed_mid_turn"
            if self.who(str(obj.get("content"))) == "note":
                return []
            it = self._match(self.open, text, None) or self.back(offset, text, None)
            if it is None:
                self.reads[text] = obj.get("timestamp")
                return []
            it["read"] = obj.get("timestamp")
            self.taken.append(it)
            # an older record gives no reason: it was read if its words follow, else taken back
            return [("update", {"id": it["id"], "midway": {"read": it["read"]}} if absorbed
                     else {"id": it["id"], "gone": True})]
        if op == "popAll" and text:      # the person took what waited back into the message box
            back = [i for i in self.open if _words(i["text"]) in text]
            self.open = [i for i in self.open if i not in back]
            return [("update", {"id": i["id"], "gone": True}) for i in back]
        return []

    def _absorbed(self, offset: int, raw: bytes | None) -> list[tuple[str, Item]]:
        items, _ = self.parse(offset, raw)
        out: list[tuple[str, Item]] = []
        for got in items:
            if got["who"] not in ("you", "peer"):
                out.append(("item", got))        # a notice: nobody sent it
                continue
            it = self._found(offset, _words(got["text"]), _when(got["at"]))
            if it is None:               # its sending is nowhere: it stands where it was read
                out.append(("item", {**got, "midway": {}}))
                continue
            read = it.get("read") or self.reads.pop(_words(got["text"]), None)
            says = ("who", "text", "images", "from", "title", "helper")
            whole = {**it, **{k: got[k] for k in says if k in got},
                     "alias": got["id"], "midway": {"read": read} if read else {}}
            out.append(("update", public(whole)))
        return out

    def _turn(self, offset: int, raw: bytes, items: list[Item], said: list[Item]) -> list[
            tuple[str, Item]]:
        text = _words(" ".join(i["text"] for i in said if i["text"]))
        clock = _SENT_AT.search(raw)
        sent = int(clock[1]) / 1000 if clock else None
        it = self._match(self.open, text, sent)
        if it is None and b'"promptSource":"queued"' in raw:
            it = self.back(offset, text, sent)
        # a new turn began without the others: nobody can say they still wait
        out: list[tuple[str, Item]] = [
            ("update", {"id": left["id"], "midway": {}}) for left in self.open if "midway" in left]
        self.open = []
        if it is None:
            return out + [("item", i) for i in items]
        if not it.get("busy"):           # the agent did nothing meanwhile: an ordinary message
            return [*out, ("update", {"id": it["id"], "gone": True}),
                    *(("item", i) for i in items)]
        images = [im for i in said for im in i.get("images") or []]
        whole = {**it, "text": "\n".join(i["text"] for i in said if i["text"]),
                 "alias": said[0]["id"], "midway": {"read": said[0]["at"]},
                 **({"images": images} if images else {})}
        # it stands where it was sent; here only the turn begins, which nobody needs to see
        begins = {**said[0], "who": "turn", "text": "", "tool": None}
        begins.pop("images", None)
        return [*out, ("update", public(whole)), ("item", begins),
                *(("item", i) for i in items if i not in said)]


def same(item: Item, text: str, sent: float | None) -> bool:
    """Whether this sending is the one of these words at this time. One without words is known by
    its time alone."""
    at = _when(item["at"])
    timed = sent is not None and at is not None and abs(at - sent) <= _SAME_TIME
    if not item["text"]:
        return timed
    return _words(item["text"]) == text and (timed or sent is None or at is None)


def public(item: Item) -> Item:
    """The item without what only this file needs."""
    return {k: v for k, v in item.items() if k not in ("busy", "read", "gone")}


def find_back(lines: Iterable[tuple[int, bytes | None]], follow: Midway, text: str,
              sent: float | None) -> Item | None:
    """The newest sending of these words among `lines` (newest first), with whether the agent
    worked since."""
    busy, read = False, None
    for offset, raw in lines:
        if raw is None:
            continue
        if b'"queue-operation"' in raw[:200]:
            try:
                obj = json.loads(raw)
            except ValueError:
                continue
            if obj.get("operation") == "remove" and read is None and (
                    _words(obj.get("content")) == text):
                read = obj.get("timestamp")
            it = follow.sent(offset, obj)
            if it is not None and same(it, text, sent):
                return {**it, "busy": busy, **({"read": read} if read else {})}
        elif not busy and b'"type":"assistant"' in raw:
            busy = True
    return None


def settle(events: Iterable[tuple[str, Item]]) -> list[Item]:
    """The items the events leave, in the order of their lines."""
    out: dict[str, Item] = {}
    for kind, body in events:
        if kind == "item":
            out[body["id"]] = body
        elif body.get("gone"):
            if body["id"] in out:
                out[body["id"]] = {**out[body["id"]], "gone": True}
        elif body["id"] in out:          # one sent before these lines belongs to an earlier page
            out[body["id"]] = {k: v for k, v in {**out[body["id"]], **body}.items() if k != "gone"}
    return [i for i in out.values() if not i.get("gone")]
