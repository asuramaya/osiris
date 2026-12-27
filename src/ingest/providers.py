"""Inference providers: the GPU-as-an-API-key abstraction.

The engine NEVER runs a GPU. Document extraction needs two model capabilities:
  * a text **LLM**: entities/relationships out of text;
  * a **vision** model: OCR a scanned notice / PDF page into text first (county
    foreclosure notices are images, not clean text).

Both sit behind an injected boundary (`LLMClient`, `VisionClient`). Config picks the
backend: a hosted API (an API key, no ops) for the managed broker deployment, or a
local model for a self-hoster with their own GPU, same code. "Whose GPU / which
model" becomes a deployment switch, not a rewrite. Live providers use httpx directly
(no SDK dependency); tests inject fakes.
"""

from __future__ import annotations

import asyncio
import base64
import contextlib
import json
import os
import shutil
import signal
import tempfile
from dataclasses import dataclass
from typing import Any, Protocol

import httpx

from src.config.settings import Settings, get_settings

_ANTHROPIC = "https://api.anthropic.com"
_VERSION = "2023-06-01"

# THE HANDS. The constitution says Osiris has NO HANDS, and that stopped being true the day
# someone gave it a subprocess. A `claude -p` is a real process, ~290MB, spending real money,
# and until now Osiris could not RETRACT one: `await proc.communicate()` had no timeout and no
# kill-on-cancel, so an arq timeout ABANDONED a live extractor that kept running and kept
# billing. Ten of them wedged the worker against its 2G cap and starved every other cron,
# including the health telemetry that would have said so.
#
# Two guards, both load-bearing:
#   _CLI_GATE   ONE extractor alive, worker-wide. A semaphore, not a hope. arq runs 10 jobs
#               concurrently by default; 10 × 290MB into a 2G cgroup is not a race condition,
#               it is arithmetic.
#   _terminate  ANY exit that is not a clean return takes the child with it. A hand Osiris
#               cannot close is not a tool, it is a leak.
_CLI_GATE = asyncio.Semaphore(1)
_CLI_TIMEOUT = 180.0


async def _terminate(proc: asyncio.subprocess.Process) -> None:
    """Kill an extractor and REAP it, even while we ourselves are being cancelled.

    Shielded on purpose: the caller is usually already unwinding from arq's timeout, and a
    second cancel arriving mid-kill must not leave the child half-dead and unwaited."""
    if proc.returncode is not None:
        return
    # the whole group, not only the program we started: a child of it that keeps the pipes open
    # (a shell script's `sleep`) would otherwise leave the wait below hanging until it ended on
    # its own, and go on running, billing, after the call was given up
    try:
        os.killpg(proc.pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError):
        with contextlib.suppress(ProcessLookupError):
            proc.kill()
    with contextlib.suppress(Exception):
        await asyncio.shield(asyncio.create_task(proc.wait()))


@dataclass
class Usage:
    """What one completion cost. `cost_usd` comes free from the CLI envelope; None on the API
    path (tokens only). cache_* split cheap/discounted input from fresh input."""

    model: str
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_tokens: int = 0
    cache_creation_tokens: int = 0
    cost_usd: float | None = None
    duration_ms: int | None = None


def _usage(data: dict[str, Any], model: str, *, with_cost: bool) -> Usage:
    """Read usage from an Anthropic/CLI response envelope (both nest it under 'usage' with the
    same token keys). cost_usd + duration_ms are the CLI envelope's extras (with_cost=True)."""
    u = data.get("usage")
    u = u if isinstance(u, dict) else {}
    cost = data.get("total_cost_usd") if with_cost else None
    dur = data.get("duration_ms") if with_cost else None
    return Usage(
        model=model,
        input_tokens=int(u.get("input_tokens") or 0),
        output_tokens=int(u.get("output_tokens") or 0),
        cache_read_tokens=int(u.get("cache_read_input_tokens") or 0),
        cache_creation_tokens=int(u.get("cache_creation_input_tokens") or 0),
        cost_usd=float(cost) if isinstance(cost, (int, float)) else None,
        duration_ms=int(dur) if isinstance(dur, (int, float)) else None,
    )


class LLMClient(Protocol):
    """A document-grounded text completion returning JSON/text."""

    async def complete(
        self, *, system: str, prompt: str, model: str, max_tokens: int = 2048,
        usage_out: list[Usage] | None = None,
    ) -> str: ...


class VisionClient(Protocol):
    """Turn a document page IMAGE into text (OCR / VLM) before extraction."""

    async def to_text(
        self, *, image: bytes, media_type: str, model: str, instruction: str = ...
    ) -> str: ...


@dataclass
class AnthropicClient:
    """Live text LLM over the Anthropic Messages API via httpx (no SDK)."""

    api_key: str
    base_url: str = _ANTHROPIC

    async def complete(
        self, *, system: str, prompt: str, model: str, max_tokens: int = 2048,
        usage_out: list[Usage] | None = None,
    ) -> str:
        async with httpx.AsyncClient(timeout=60.0) as client:
            r = await client.post(
                f"{self.base_url}/v1/messages",
                headers={"x-api-key": self.api_key, "anthropic-version": _VERSION,
                         "content-type": "application/json"},
                json={"model": model, "max_tokens": max_tokens, "system": system,
                      "messages": [{"role": "user", "content": prompt}]},
            )
            r.raise_for_status()
            data = r.json()
            if usage_out is not None:
                usage_out.append(_usage(data, model, with_cost=False))
            return "".join(
                b.get("text", "") for b in data.get("content", []) if b.get("type") == "text"
            )


_OCR_INSTRUCTION = (
    "Transcribe ALL text in this document image exactly, preserving names, addresses, "
    "dates, and amounts. Output only the transcribed text, no commentary."
)


@dataclass
class AnthropicVisionClient:
    """Live vision/OCR over the Anthropic Messages API (an image content block)."""

    api_key: str
    base_url: str = _ANTHROPIC

    async def to_text(
        self, *, image: bytes, media_type: str, model: str, instruction: str = _OCR_INSTRUCTION
    ) -> str:
        b64 = base64.standard_b64encode(image).decode("ascii")
        async with httpx.AsyncClient(timeout=120.0) as client:
            r = await client.post(
                f"{self.base_url}/v1/messages",
                headers={"x-api-key": self.api_key, "anthropic-version": _VERSION,
                         "content-type": "application/json"},
                json={"model": model, "max_tokens": 4096, "messages": [{"role": "user",
                      "content": [
                          {"type": "image", "source": {"type": "base64",
                           "media_type": media_type, "data": b64}},
                          {"type": "text", "text": instruction}]}]},
            )
            r.raise_for_status()
            data = r.json()
            return "".join(
                b.get("text", "") for b in data.get("content", []) if b.get("type") == "text"
            )


def _cli_result(stdout: bytes) -> str:
    """Pull the completion text out of `claude -p --output-format json`'s envelope."""
    data = json.loads(stdout.decode() or "{}")
    if data.get("is_error"):
        raise RuntimeError(f"claude CLI error: {str(data.get('result', ''))[:200]}")
    return str(data.get("result", ""))


@dataclass
class ClaudeCliClient:
    """Local text LLM via the installed `claude` CLI (Claude Code) in headless -p/--print mode.

    Uses the machine's own Claude Code auth (subscription / OAuth), no API key embedded. This
    is the right backend for the primary machine where Claude Code is installed: the always-on
    worker borrows the local Claude instance for per-document extraction, and API keys are
    reserved for remote deployments that have no CLI. `--system-prompt` replaces the heavy
    default Code prompt, so each extraction call stays lean.

    `max_tokens` IS CONFESSED, NOT ENFORCED, ON THIS BACKEND: accepted only for `LLMClient`
    Protocol conformance with `AnthropicClient` (which genuinely passes it as the API's own
    `max_tokens` field); it never reaches this subprocess's argv. Checked directly against a
    live `claude -p --help` (2026-09): there is no output-token-cap flag at all.
    `--max-budget-usd <amount>` caps a DOLLAR total (a different lever, unwired here, and out
    of scope here), `--autocompact <auto|tokens>` caps the CONTEXT WINDOW before
    auto-compaction (an input-side knob, not an output cap), and `--json-schema <schema>`
    constrains SHAPE, not length. So an extract's output today runs exactly as long as the
    model chooses: the 2-3K-token figure measured for cost is real and, on this backend, not
    currently capped by any flag.
    """

    binary: str = "claude"
    timeout: float = _CLI_TIMEOUT

    async def complete(
        self, *, system: str, prompt: str, model: str, max_tokens: int = 2048,
        usage_out: list[Usage] | None = None,
    ) -> str:
        # Context isolation: without it, a `claude -p` run inside a repo inherits the
        # project's CLAUDE.md + settings: ~52k tokens of the project's own opinions
        # pre-loaded into what is supposed to be a NEUTRAL extraction call (measured live:
        # --setting-sources "" cuts cache-creation 51,900 → 7,362 tokens). The neutral cwd
        # is belt-and-braces for the same leak. An extractor must read its input with
        # nothing but its instructions.
        # The cwd is a DEDICATED dir, not bare /tmp: each -p call writes its own session
        # transcript under ~/.claude/projects/<cwd-slug>/, and the session-miner senses
        # that tree: a recognizable slug lets it exclude the extractor's own transcripts
        # (an instrument reading itself is the loop-pathology class).
        workdir = os.path.join(tempfile.gettempdir(), "osiris-extract")
        os.makedirs(workdir, exist_ok=True)
        async with _CLI_GATE:  # one hand out at a time, worker-wide
            # THE PROMPT RIDES STDIN, NEVER ARGV (observed 2026-07-19): a whole-arc prompt
            # from a large dying transcript blows Linux's ~2MB argument-list ceiling
            # ([Errno 7] Argument list too long), a limit the small-chunk crawl never met
            # and the whole-arc reader hit on its very first real session. `claude -p` with
            # no inline prompt reads it from stdin; argv keeps only the flags, which are
            # bounded.
            proc = await asyncio.create_subprocess_exec(
                self.binary, "-p", "--model", model, "--system-prompt", system,
                "--output-format", "json", "--setting-sources", "",
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
                cwd=workdir, start_new_session=True,     # its own group: _terminate ends it whole
            )
            try:
                out, err = await asyncio.wait_for(
                    proc.communicate(input=prompt.encode()), self.timeout)
            except BaseException:
                # BaseException, not Exception: CancelledError is the one that ACTUALLY happens
                # here (arq's timeout, a worker shutdown) and it is not an Exception. Catching
                # only Exception is exactly how the old code abandoned a live, billing child.
                await _terminate(proc)
                raise
        if proc.returncode != 0:
            # The CLI reports API failures (overload, rate limit, auth) as JSON on STDOUT and
            # leaves stderr EMPTY, so reporting only stderr turned every one of them into the
            # same content-free "claude CLI exit 1: ", which is a mystery, not a message. Say
            # whichever stream actually spoke.
            detail = (err.decode() or out.decode() or "no output on either stream").strip()
            raise RuntimeError(f"claude CLI exit {proc.returncode}: {detail[:300]}")
        text = _cli_result(out)
        if usage_out is not None:  # the CLI envelope carries usage AND the real cost_usd
            usage_out.append(_usage(json.loads(out.decode() or "{}"), model, with_cost=True))
        return text


# --- factories: resolve the backend from config (the deployment switch) -----

def llm_provider(settings: Settings | None = None) -> LLMClient | None:
    """The configured text LLM, or None if no backend is wired (extraction then needs an
    explicitly-injected client, or is skipped). Keeps a keyless run from crashing.

    `auto` (default) = prefer the local Claude CLI if installed, else an API key; `claude-cli`
    = force the local install (no key, primary machine); `anthropic` = force a key
    (satellite/remote deployments)."""
    s = settings or get_settings()
    p = s.osiris_extract_provider
    if p in ("claude-cli", "auto") and shutil.which(s.osiris_claude_binary):
        return ClaudeCliClient(s.osiris_claude_binary)
    if p in ("anthropic", "auto") and s.anthropic_api_key:
        return AnthropicClient(s.anthropic_api_key)
    return None


def spend_is_metered(settings: Settings | None = None) -> bool:
    """True iff Osiris's inference is BILLED PER CALL: the keyed API backend.

    The daily ceiling (orchestrator.ceiling) only means something when a dollar is actually
    charged. The local Claude CLI runs on the operator's SUBSCRIPTION: the envelope's
    `total_cost_usd` is a NOTIONAL number the vendor prints, not a debit against a card, and the
    triggered sessions don't even report a reliable token count (the spawner bins the envelope).
    So `total_cost_usd` on that path is not a small or fuzzy price, it is not a measurement at
    all; summing it and gating on it stops real work on imaginary money (observed as a false
    '$12/$10' stop, 2026-07-21).

    Hence the ceiling is LIVE only when the RESOLVED text backend is the API client: real
    per-token billing. That is exactly the decision llm_provider() already makes from config, so
    we ask it rather than re-guess: 'auto' with the CLI installed resolves to the subscription
    (metered False) even if a key is also set, because the CLI is what actually runs. (Note: the
    API client currently records cost_usd=None, so metered mode is honest-but-toothless until the
    keyed path is costed, tracked separately; it never FALSE-stops, which is the point here.)"""
    return isinstance(llm_provider(settings), AnthropicClient)


def vision_provider(settings: Settings | None = None) -> VisionClient | None:
    """The configured vision/OCR backend, or None. OCR (scanned pages) is the keyed path:
    the local CLI doesn't do image input here, so 'auto'/'anthropic' both need a key."""
    s = settings or get_settings()
    if s.osiris_extract_provider in ("anthropic", "auto") and s.anthropic_api_key:
        return AnthropicVisionClient(s.anthropic_api_key)
    return None


_TEXTUAL = ("text/", "application/json")


async def document_to_text(
    content: bytes | str,
    *,
    media_type: str = "text/plain",
    vision: VisionClient | None = None,
    model: str | None = None,
) -> str:
    """Normalize a fetched document to text for the extractor. Plain text passes
    through; a scanned page (image/*, application/pdf) is OCR'd via the vision provider.
    The OCR boundary is the same key-as-GPU abstraction: no local inference."""
    if isinstance(content, str):
        return content
    if any(media_type.startswith(t) for t in _TEXTUAL):
        return content.decode("utf-8", "replace")
    v = vision or vision_provider()
    if v is None:
        raise RuntimeError(
            f"no vision provider for {media_type!r}: set ANTHROPIC_API_KEY (the OCR boundary)"
        )
    return await v.to_text(
        image=content, media_type=media_type, model=model or get_settings().osiris_vision_model
    )
