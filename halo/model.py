"""The model behind Halo: any endpoint that speaks OpenAI's streaming Responses API.

With OPENAI_API_KEY it uses the official API (billed per use). Without one it uses the ChatGPT login that the Codex CLI
keeps in ~/.codex/auth.json, read at call time and never copied. OpenAI doesn't document that second way for other apps."""
from __future__ import annotations

import base64
import json
import logging
import time

import httpx

from halo import config as cfg

logger = logging.getLogger("halo.model")
CODEX_URL = "https://chatgpt.com/backend-api/codex"
_client: httpx.Client | None = None


class NoLogin(RuntimeError):
    pass


def _claims(token: str) -> dict:
    try:
        part = token.split(".")[1]
        return json.loads(base64.urlsafe_b64decode(part + "=" * (-len(part) % 4)))
    except Exception:  # noqa: BLE001
        return {}


def _login() -> tuple[str, dict]:
    """(address, headers) for whichever login there is."""
    if cfg.API_KEY:
        return cfg.API_URL, {"Authorization": "Bearer " + cfg.API_KEY}
    try:
        tokens = json.loads(cfg.CODEX_AUTH.read_text(encoding="utf-8"))["tokens"]
        token = tokens["access_token"]
    except (OSError, ValueError, KeyError, TypeError):
        raise NoLogin("No login. Set OPENAI_API_KEY, or sign in with the Codex CLI (`codex login`).") from None
    if float(_claims(token).get("exp", 0)) < time.time() + 60:
        raise NoLogin("The Codex login has expired. Run `codex` once to renew it.")
    headers = {"Authorization": "Bearer " + token, "originator": "halo", "User-Agent": "halo/1.0"}
    if tokens.get("account_id"):
        headers["ChatGPT-Account-ID"] = tokens["account_id"]
    return CODEX_URL, headers


def ready() -> str:
    """Which login will be used, in words. Raises NoLogin."""
    return "OpenAI API key" if _login()[0] == cfg.API_URL else "ChatGPT plan, through the Codex login"


def stream(system: str, user: str, timeout: float, model: str | None = None, effort: str | None = None,
           image_jpeg: bytes | list[bytes] | None = None, tier: str = ""):
    """Yield the reply's text pieces as they arrive: each command runs the moment its line is complete."""
    global _client
    url, headers = _login()
    if _client is None:
        _client = httpx.Client()        # kept open: a new TLS connection costs about 0.3 s a call
    shots = [image_jpeg] if isinstance(image_jpeg, bytes) else image_jpeg or []
    body = {"model": model or cfg.PILOT_MODEL, "instructions": system, "stream": True, "store": False,
            "input": [{"role": "user", "content": [{"type": "input_text", "text": user}] + [
                {"type": "input_image", "image_url": "data:image/jpeg;base64," + base64.b64encode(s).decode()} for s in shots]}],
            "reasoning": {"effort": effort or cfg.PILOT_EFFORT}, **({"service_tier": tier} if tier else {})}
    with _client.stream("POST", url + "/responses", headers={**headers, "Accept": "text/event-stream"}, json=body,
                        timeout=httpx.Timeout(timeout, connect=5.0)) as resp:
        if resp.status_code != 200:
            raise RuntimeError(f"model answered {resp.status_code}: {resp.read()[:200]!r}")
        for line in resp.iter_lines():
            if not line.startswith("data:") or line.endswith("[DONE]"):
                continue
            event = json.loads(line[5:])
            if event.get("type") == "response.output_text.delta":
                yield event.get("delta") or ""
            elif event.get("type") in ("response.failed", "error"):
                raise RuntimeError("the model gave up on that answer")
            elif event.get("type") in ("response.completed", "response.incomplete"):
                return


def complete(system: str, user: str, timeout: float, model: str | None = None, effort: str | None = None,
             image_jpeg: bytes | None = None) -> str:
    """The whole reply, or "" on any failure."""
    try:
        return "".join(stream(system, user, timeout, model, effort, image_jpeg))
    except Exception as exc:  # noqa: BLE001
        logger.warning("model call failed: %s", type(exc).__name__)
        return ""
