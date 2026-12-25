"""A stand-in for a paid model, on a local port, speaking the two wire formats the agent
programs speak (OpenAI chat completions and Anthropic messages).

It lets the REAL program run its real loop, its real memory-server client and its real
permission checks with no key and no cost; only the model's thinking is scripted. A script is
a generator: it yields `(tool, arguments)` and is sent back the text that tool returned, so
its next step can use only what the program actually handed it ("a|b" takes whichever tool is
offered). What it returns is the final
answer.
"""

from __future__ import annotations

import json
import threading
from collections.abc import Callable, Generator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

Step = tuple[str, dict[str, Any]]
Script = Generator[Step, str, str]


def _text(content: Any) -> str:
    if isinstance(content, str):
        return content
    return "".join(_text(c.get("text") or c.get("content") or "") if isinstance(c, dict)
                   else str(c) for c in content or [])


def _last_result(messages: list[dict[str, Any]]) -> str | None:
    """The newest tool result in a request, in either format; None when it is the first turn."""
    for m in reversed(messages):
        if m.get("role") == "tool":
            return _text(m.get("content"))
        if m.get("role") == "user" and isinstance(m.get("content"), list):
            found = [b for b in m["content"] if b.get("type") == "tool_result"]
            if found:
                return _text(found[-1].get("content"))
        if m.get("role") == "assistant":
            return None
    return None


class ScriptedModel:
    """One script at a time: `play(script)` before starting the program."""

    def __init__(self, model_id: str) -> None:
        self.model_id = model_id
        self.transcript: list[tuple[str, dict[str, Any], str]] = []
        self.offered: list[str] = []
        self.prompt = ""
        self.error: str | None = None
        self._script: Script | None = None
        self._pending: Step | None = None
        self._lock = threading.Lock()
        model = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_: Any) -> None: ...

            def do_GET(self) -> None:
                self._send(json.dumps({"data": [{"id": model.model_id}]}), "application/json")

            def do_HEAD(self) -> None:
                self.send_response(200)
                self.end_headers()

            def do_POST(self) -> None:
                body = json.loads(self.rfile.read(int(self.headers["content-length"] or 0)))
                if "count_tokens" in self.path:
                    return self._send('{"input_tokens": 10}', "application/json")
                openai = "chat/completions" in self.path
                step, text = model._next(body, openai)
                make = _openai if openai else _anthropic
                self._send(make(model.model_id, step, text), "text/event-stream")

            def _send(self, data: str, kind: str) -> None:
                raw = data.encode()
                self.send_response(200)
                self.send_header("content-type", kind)
                self.send_header("content-length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_port}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def play(self, script: Callable[[], Script]) -> None:
        self._script, self._pending = script(), None
        self.transcript, self.offered, self.error, self.prompt = [], [], None, ""

    def _next(self, body: dict[str, Any], openai: bool) -> tuple[Step | None, str]:
        tools = [t["function"]["name"] if openai else t.get("name", "")
                 for t in body.get("tools") or []]
        if not any("osiris" in t for t in tools):
            return None, "handoff demo"  # a side request (a title, a warm-up), not the session
        with self._lock:
            self.offered = tools
            self.prompt = self.prompt or json.dumps(
                [body.get("system"), body["messages"]], ensure_ascii=False)
            if self._script is None:
                return None, "done"
            result = _last_result(body["messages"])
            try:
                if self._pending is None:
                    step = next(self._script)
                else:
                    self.transcript.append((*self._pending, result or ""))
                    step = self._script.send(result or "")
            except StopIteration as stop:
                self._script = self._pending = None
                return None, str(stop.value)
            except Exception as exc:
                self.error = f"{type(exc).__name__}: {exc}"
                self._script = self._pending = None
                return None, f"The scripted model stopped: {self.error}"
            self._pending = step
            full = [t for name in step[0].split("|") for t in tools
                    if t.endswith((f"osiris_{name}", f"osiris__{name}"))]
            if not full:
                self.error = f"the program offers no memory tool named {step[0]}"
                self._script = self._pending = None
                return None, self.error
            return (full[0], step[1]), ""

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()


def _openai(model: str, step: Step | None, text: str) -> str:
    base = {"id": "chatcmpl-1", "object": "chat.completion.chunk", "created": 1, "model": model}
    delta: dict[str, Any] = {"role": "assistant", "content": text}
    if step:
        delta = {"role": "assistant", "tool_calls": [{
            "index": 0, "id": f"call_{id(step)}", "type": "function",
            "function": {"name": step[0], "arguments": json.dumps(step[1])}}]}
    chunks = [
        {**base, "choices": [{"index": 0, "delta": delta, "finish_reason": None}]},
        {**base, "choices": [{"index": 0, "delta": {},
                              "finish_reason": "tool_calls" if step else "stop"}]},
        {**base, "choices": [], "usage": {"prompt_tokens": 10, "completion_tokens": 5,
                                          "total_tokens": 15}}]
    return "".join(f"data: {json.dumps(c)}\n\n" for c in chunks) + "data: [DONE]\n\n"


def _anthropic(model: str, step: Step | None, text: str) -> str:
    block: dict[str, Any] = {"type": "text", "text": ""}
    delta: dict[str, Any] = {"type": "text_delta", "text": text}
    if step:
        block = {"type": "tool_use", "id": f"toolu_{id(step)}", "name": step[0], "input": {}}
        delta = {"type": "input_json_delta", "partial_json": json.dumps(step[1])}
    events: list[dict[str, Any]] = [
        {"type": "message_start", "message": {
            "id": "msg_1", "type": "message", "role": "assistant", "model": model, "content": [],
            "stop_reason": None, "stop_sequence": None,
            "usage": {"input_tokens": 10, "output_tokens": 1}}},
        {"type": "content_block_start", "index": 0, "content_block": block},
        {"type": "content_block_delta", "index": 0, "delta": delta},
        {"type": "content_block_stop", "index": 0},
        {"type": "message_delta", "delta": {"stop_reason": "tool_use" if step else "end_turn",
                                            "stop_sequence": None},
         "usage": {"output_tokens": 5}},
        {"type": "message_stop"}]
    return "".join(f"event: {e['type']}\ndata: {json.dumps(e)}\n\n" for e in events)
