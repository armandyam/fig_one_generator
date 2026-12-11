"""Local web UI server (stdlib only). Binds 127.0.0.1; every API call needs the
per-launch token that is passed to the browser in the URL fragment."""
import json
import mimetypes
import os
import secrets
import signal
import threading
import traceback
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from . import edit as E
from . import export as X
from . import pipeline as PL
from .config import ASPECTS, DEFAULTS, FONTS, MODELS, PALETTES, ROLES, RUNS, WEB, palette_of

def _token():
    """Stable across restarts so an open browser tab keeps working (file is gitignored)."""
    f = RUNS.parent / ".fig1_token"
    if f.exists() and f.read_text().strip():
        return f.read_text().strip()
    t = secrets.token_urlsafe(18)
    f.write_text(t)
    f.chmod(0o600)
    return t


TOKEN = _token()
PROCS = {}  # run id -> running claude process (for cancel)
SERVED = {"source.png", "source_full.png", "source_grid.png", "render.png", "compare.png", "figure_body.tex", "standalone.tex",
          "standalone.pdf", "ascii.txt", "notes.txt", "input.txt", "image_prompt.txt", "log.txt", "crops.json"}


def _bg(fn, *a):
    def wrap():
        try:
            fn(*a)
        except Exception:
            traceback.print_exc()
    threading.Thread(target=wrap, daemon=True).start()


def do_edit(run, reqs, model):
    lock = run.lock()
    if not lock.acquire(blocking=False):
        raise RuntimeError("run is busy")
    rerun = "none"
    try:
        run.save_state(status="editing", error=None)
        run.snapshot("before edit: " + "; ".join(r["text"] for r in reqs)[:120])
        summary, rerun = E.run_edit(run, reqs, model, on_proc=lambda p: PROCS.__setitem__(run.id, p))
        run.log("edit summary: " + summary)
        with open(run.d / "edits.jsonl", "a") as f:
            f.write(json.dumps({"requests": reqs, "summary": summary, "rerun_from": rerun}) + "\n")
        if rerun == "none":
            ok = run.build(fix=True)
            run.snapshot("after edit")
            run.save_state(status="done" if ok else "error",
                           error=None if ok else "compile failed after edit (see log)", last_edit=summary)
            run.finished("Edit applied and recompiled" if ok else "Edit applied but LaTeX failed (see Log)")
    except Exception as e:
        run.save_state(status="error", error=f"{type(e).__name__}: {e}", activity=None)
        run.log(f"ERROR: {e}")
        raise
    finally:
        PROCS.pop(run.id, None)
        lock.release()
    if rerun != "none":
        run.log(f"edit asked to re-run the pipeline from '{rerun}'")
        run.run(rerun)


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _send(self, code, body, ctype="application/json", filename=None):
        if not isinstance(body, (bytes, bytearray)):
            body = json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        if filename:
            self.send_header("Content-Disposition", f'attachment; filename="{filename}"')
        self.end_headers()
        self.wfile.write(body)

    def _authed(self, q):
        host = (self.headers.get("Host") or "").split(":")[0]
        if host not in ("127.0.0.1", "localhost"):
            return False
        tok = self.headers.get("X-Token") or (q.get("t") or [""])[0]
        return secrets.compare_digest(tok, TOKEN)

    def _json(self):
        n = int(self.headers.get("Content-Length") or 0)
        return json.loads(self.rfile.read(n) or b"{}")

    def do_GET(self):
        u = urlparse(self.path)
        q = parse_qs(u.query)
        parts = [p for p in u.path.split("/") if p]
        if u.path in ("/", "/index.html"):
            return self._send(200, (WEB / "index.html").read_bytes(), "text/html; charset=utf-8")
        if not self._authed(q):
            return self._send(403, {"error": "forbidden"})
        try:
            if parts == ["api", "config"]:
                return self._send(200, {"models": MODELS, "defaults": DEFAULTS, "palettes": PALETTES, "roles": ROLES,
                                        "aspects": ASPECTS, "fonts": list(FONTS)})
            if parts == ["api", "runs"]:
                return self._send(200, PL.list_runs())
            if len(parts) == 3 and parts[:2] == ["api", "runs"]:
                run = PL.Run(RUNS / _safe(parts[2]))
                return self._send(200, {
                    "id": run.id, "state": run.state(), "options": run.opts, "costs": run.costs(),
                    "files": sorted(f for f in SERVED if (run.d / f).exists()),
                    "ascii": run.read("ascii.txt"), "notes": run.read("notes.txt"), "input": run.read("input.txt"),
                    "image_prompt": run.read("image_prompt.txt"),
                    "tikz": run.read("figure_body.tex"), "log": run.read("log.txt")[-12000:],
                    "versions": run.versions(), "busy": run.busy(),
                    "edits": [json.loads(l) for l in run.read("edits.jsonl").splitlines() if l.strip()],
                })
            if len(parts) == 3 and parts[0] == "export":
                run = PL.Run(RUNS / _safe(parts[1]))
                fmt = parts[2]
                if fmt not in X.FORMATS:
                    return self._send(404, {"error": "unknown format"})
                with run.lock():
                    path, name = X.export(run, fmt, dpi=(q.get("dpi") or ["300"])[0])
                return self._send(200, path.read_bytes(), X.FORMATS[fmt], filename=name)
            if len(parts) >= 3 and parts[0] == "files":
                run_dir = RUNS / _safe(parts[1])
                rel = "/".join(_safe(p) for p in parts[2:])
                if rel not in SERVED and not rel.startswith(("crops/", "versions/")):
                    return self._send(404, {"error": "not served"})
                f = run_dir / rel
                if not f.is_file():
                    return self._send(404, {"error": "missing"})
                ctype = mimetypes.guess_type(f.name)[0] or "text/plain; charset=utf-8"
                if f.suffix in (".tex", ".txt", ".json", ".jsonl"):
                    ctype = "text/plain; charset=utf-8"
                return self._send(200, f.read_bytes(), ctype)
            return self._send(404, {"error": "not found"})
        except Exception as e:
            return self._send(500, {"error": str(e)})

    def do_POST(self):
        u = urlparse(self.path)
        parts = [p for p in u.path.split("/") if p]
        if not self._authed(parse_qs(u.query)):
            return self._send(403, {"error": "forbidden"})
        try:
            body = self._json()
            if parts == ["api", "runs"]:
                text = (body.get("text") or "").strip()
                if not text:
                    return self._send(400, {"error": "empty text"})
                run = PL.new_run(text, body.get("options") or {})
                _bg(run.run, "ascii")
                return self._send(200, {"id": run.id})
            if len(parts) == 4 and parts[:2] == ["api", "runs"]:
                run = PL.Run(RUNS / _safe(parts[2]))
                action = parts[3]
                if action == "cancel":
                    p = PROCS.get(run.id)
                    if p:
                        os.killpg(p.pid, signal.SIGTERM)
                    return self._send(200, {"ok": bool(p)})
                if run.busy():
                    return self._send(409, {"error": "run is busy"})
                if action == "rerun":
                    o = run.opts
                    o.update({k: v for k, v in (body.get("options") or {}).items() if k != "models"})
                    o["models"] = {**o["models"], **((body.get("options") or {}).get("models") or {})}
                    run.save_opts(o)
                    if body.get("ascii") is not None:
                        (run.d / "ascii.txt").write_text(body["ascii"])
                    if body.get("input") is not None:
                        (run.d / "input.txt").write_text(body["input"])
                    _bg(run.run, body.get("from", "ascii"))
                    return self._send(200, {"ok": True})
                if action == "edit":
                    reqs = [r for r in body.get("requests") or [] if (r.get("text") or "").strip()]
                    if not reqs:
                        return self._send(400, {"error": "no requests"})
                    if not (run.d / "figure_body.tex").exists():
                        return self._send(400, {"error": "no TikZ yet"})
                    _bg(do_edit, run, reqs, body.get("model") or run.opts["models"].get("edit", "opus"))
                    return self._send(200, {"ok": True})
                if action == "palette":
                    o = run.opts
                    o["palette"] = body.get("palette", o["palette"])
                    o["colors"] = body.get("colors")
                    run.save_opts(o)
                    with run.lock():
                        ok = run.apply_palette()
                    return self._send(200, {"ok": bool(ok), "palette": palette_of(o)})
                if action == "tex":  # manual save of figure_body.tex from the source tab
                    with run.lock():
                        run.snapshot("before manual edit")
                        (run.d / "figure_body.tex").write_text(body["tex"])
                        ok = run.build()
                        run.snapshot("manual edit")
                    return self._send(200, {"ok": ok, "error": run.state().get("compile_error")})
                if action == "restore":
                    with run.lock():
                        ok = run.restore(int(body["v"]))
                    return self._send(200, {"ok": ok})
            return self._send(404, {"error": "not found"})
        except Exception as e:
            traceback.print_exc()
            return self._send(500, {"error": f"{type(e).__name__}: {e}"})


def _safe(p):
    if p in ("", ".", "..") or "/" in p or "\\" in p:
        raise ValueError("bad path")
    return p


def serve(port=7879, open_browser=True):
    import shutil
    missing = [t for t in ("pdflatex", "pdftoppm", "magick") if not shutil.which(t)]
    if missing:
        print(f"Missing required tools: {', '.join(missing)} (see README, 'Setup')", flush=True)
    if not shutil.which("claude"):
        print("Note: `claude` CLI not found; everything works except 'Send to Claude' edits.", flush=True)
    RUNS.mkdir(exist_ok=True)
    for _ in range(20):
        try:
            httpd = ThreadingHTTPServer(("127.0.0.1", port), H)
            break
        except OSError:
            port += 1
    url = f"http://127.0.0.1:{port}/#t={TOKEN}"
    print(f"Figure One Generator: {url}", flush=True)
    if open_browser:
        webbrowser.open(url)
    httpd.serve_forever()
