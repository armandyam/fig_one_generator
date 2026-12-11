"""Minimal OpenRouter client (stdlib only) with an exact-cost ledger."""
import base64
import json
import os
import time
import urllib.error
import urllib.request

from .config import ROOT

URL = "https://openrouter.ai/api/v1/chat/completions"


def api_key():
    k = os.environ.get("OPENROUTER_API_KEY")
    if k:
        return k
    env = ROOT / ".env"
    if env.exists():
        for line in env.read_text().splitlines():
            if line.startswith("OPENROUTER_API_KEY="):
                return line.split("=", 1)[1].strip().strip('"').strip("'")
    raise RuntimeError("OPENROUTER_API_KEY not set (export it or put it in .env)")


def data_url(png_bytes, mime="image/png"):
    return f"data:{mime};base64,{base64.b64encode(png_bytes).decode()}"


def image_part(path):
    return {"type": "image_url", "image_url": {"url": data_url(open(path, "rb").read())}}


def chat(body, *, ledger=None, stage="", retries=4, timeout=900):
    """POST a chat completion. Returns (message, cost_usd, usage).

    Retries 408/429/5xx and empty responses with backoff. The cost is what
    OpenRouter actually billed (usage.cost), appended to the run's ledger.
    """
    body = {**body, "usage": {"include": True}}
    payload = json.dumps(body).encode()
    headers = {"Authorization": f"Bearer {api_key()}", "Content-Type": "application/json",
               "X-Title": "figure-one-generator"}
    delay, last = 4, None
    for attempt in range(retries + 1):
        try:
            req = urllib.request.Request(URL, data=payload, headers=headers, method="POST")
            with urllib.request.urlopen(req, timeout=timeout) as r:
                d = json.loads(r.read())
            if d.get("error"):
                raise RuntimeError(f"OpenRouter error: {d['error']}")
            usage = d.get("usage") or {}
            cost = float(usage.get("cost") or 0.0)
            if ledger:
                ledger(stage=stage, model=body["model"], cost=cost,
                       tokens_in=usage.get("prompt_tokens"), tokens_out=usage.get("completion_tokens"))
            if not d.get("choices"):
                last = RuntimeError("response had no choices")
            else:
                return d["choices"][0]["message"], cost, usage
        except urllib.error.HTTPError as e:
            msg = e.read().decode(errors="replace")[:500]
            last = RuntimeError(f"HTTP {e.code}: {msg}")
            if e.code not in (408, 429) and e.code < 500:
                raise last
        except (urllib.error.URLError, TimeoutError) as e:
            last = e
        if attempt < retries:
            time.sleep(min(delay, 60))
            delay *= 2
    raise last


def text_of(msg):
    c = msg.get("content")
    if isinstance(c, list):
        return "".join(p.get("text", "") for p in c if isinstance(p, dict))
    return c or ""
