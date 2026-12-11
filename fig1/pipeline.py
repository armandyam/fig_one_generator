"""The four-stage pipeline: text -> ASCII -> Nano Banana image -> TikZ (+ render/compare refinement).

Every run is a directory under runs/ holding all inputs, intermediate files, a
cost ledger and state.json, so any stage can be re-run from disk."""
import base64
import json
import re
import shutil
import threading
import time
from datetime import datetime
from pathlib import Path

from . import openrouter as orr
from . import prompts as P
from . import tex
from .config import DEFAULTS, RUNS, palette_of

STAGES = ["ascii", "image", "tikz", "refine"]
PHASES = {
    "ascii": "Writing the ASCII layout (Claude, ~20 s)",
    "image": "Generating the image (Nano Banana, ~30 s)",
    "tikz": "Tracing the image into TikZ (Claude, ~1 min)",
    "refine": "Refining the TikZ",
}
_locks = {}


def new_run(text, opts):
    o = {**DEFAULTS, **(opts or {})}
    o["models"] = {**DEFAULTS["models"], **((opts or {}).get("models") or {})}
    slug = re.sub(r"[^a-z0-9]+", "-", text.strip().lower())[:32].strip("-") or "figure"
    rid = datetime.now().strftime("%Y%m%d-%H%M%S-") + slug
    d = RUNS / rid
    (d / "crops").mkdir(parents=True)
    (d / "versions").mkdir()
    (d / "input.txt").write_text(text)
    (d / "options.json").write_text(json.dumps(o, indent=2))
    Run(d).save_state(status="idle", stage=None, stages={s: "pending" for s in STAGES})
    return Run(d)


class Run:
    def __init__(self, d):
        self.d = Path(d)
        self.id = self.d.name

    # ---- state / ledger / log -------------------------------------------
    @property
    def opts(self):
        return json.loads((self.d / "options.json").read_text())

    def save_opts(self, o):
        (self.d / "options.json").write_text(json.dumps(o, indent=2))

    def state(self):
        p = self.d / "state.json"
        return json.loads(p.read_text()) if p.exists() else {}

    def save_state(self, **kw):
        s = self.state()
        s.update(kw)
        s["updated"] = time.time()
        tmp = self.d / "state.json.tmp"
        tmp.write_text(json.dumps(s, indent=2))
        tmp.replace(self.d / "state.json")

    def set_stage(self, stage, status):
        s = self.state()
        st = s.get("stages", {})
        st[stage] = status
        self.save_state(stages=st, stage=stage if status == "running" else s.get("stage"))

    def activity(self, phase, detail=""):
        """What is happening right now, shown live in the UI (None = idle)."""
        if phase is None:
            self.save_state(activity=None)
            return
        cur = self.state().get("activity") or {}
        since = cur.get("since") if cur.get("phase") == phase else time.time()
        self.save_state(activity={"phase": phase, "detail": detail, "since": since})

    def finished(self, text):
        self.save_state(activity=None, last_event={"text": text, "t": time.time()})

    def log(self, msg):
        line = f"[{datetime.now().strftime('%H:%M:%S')}] {msg}"
        print(f"{self.id}: {line}", flush=True)
        with open(self.d / "log.txt", "a") as f:
            f.write(line + "\n")

    def ledger(self, **entry):
        entry["t"] = time.time()
        with open(self.d / "costs.jsonl", "a") as f:
            f.write(json.dumps(entry) + "\n")
        self.log(f"  cost {entry.get('stage')}: ${entry.get('cost', 0):.4f} ({entry.get('model')})")

    def costs(self):
        p = self.d / "costs.jsonl"
        rows = [json.loads(l) for l in p.read_text().splitlines() if l.strip()] if p.exists() else []
        by = {}
        for r in rows:
            by[r["stage"]] = by.get(r["stage"], 0) + (r.get("cost") or 0)
        return {"total": sum(by.values()), "by_stage": by, "calls": rows}

    def read(self, name, default=""):
        p = self.d / name
        return p.read_text() if p.exists() else default

    # ---- stages --------------------------------------------------------------
    def stage_ascii(self):
        o, pal = self.opts, palette_of(self.opts)
        msg, _, _ = orr.chat({
            "model": o["models"]["ascii"], "max_tokens": 16000, "reasoning": {"effort": "low"},
            "messages": [{"role": "system", "content": P.ASCII_SYSTEM},
                         {"role": "user", "content": P.ascii_user(self.read("input.txt"), o, pal)}],
        }, ledger=self.ledger, stage="ascii")
        out = orr.text_of(msg)
        a = _tag(out, "ascii") or out
        (self.d / "ascii.txt").write_text(a.strip("\n") + "\n")
        (self.d / "notes.txt").write_text((_tag(out, "notes") or "").strip() + "\n")
        self.log("ASCII layout ready")

    def stage_image(self):
        o, pal = self.opts, palette_of(self.opts)
        prompt = P.image_prompt(self.read("ascii.txt"), self.read("notes.txt"), o, pal)
        (self.d / "image_prompt.txt").write_text(prompt)
        body = {"model": o["models"]["image"], "modalities": ["image", "text"],
                "image_config": {"aspect_ratio": o["aspect"], "image_size": o["image_size"]},
                "messages": [{"role": "user", "content": prompt}]}
        for attempt in range(3):
            self.activity(PHASES["image"], f"attempt {attempt + 1}" if attempt else "")
            msg, _, _ = orr.chat(body, ledger=self.ledger, stage="image")
            imgs = msg.get("images") or []
            if imgs:
                break
            self.log(f"image model returned no image (attempt {attempt + 1}); retrying")
        else:
            raise RuntimeError("image model returned no image after 3 attempts")
        url = imgs[0]["image_url"]["url"]
        raw = base64.b64decode(url.split(",", 1)[1])
        ext = "jpg" if "jpeg" in url[:30] else "png"
        (self.d / f"source_raw.{ext}").write_bytes(raw)
        tex.to_png(self.d / f"source_raw.{ext}", self.d / "source_full.png")
        # The vision model sees images downscaled to ~1.15 MP / 1568 px. Trace in exactly that
        # resolution so the pixel coordinates it reads are the ones TikZ uses.
        tex.working_copy(self.d / "source_full.png", self.d / "source.png")
        w, h = tex.png_size(self.d / "source.png")
        tex.grid_overlay(self.d / "source.png", self.d / "source_grid.png")
        for stale in ("render.png", "compare.png"):
            (self.d / stale).unlink(missing_ok=True)
        self.save_state(source_version=time.time())
        self.log(f"image ready ({w}x{h})")

    def _geom(self):
        w, h = tex.png_size(self.d / "source.png")
        g = tex.geometry(float(self.opts["width_in"]), w, h)
        return w, h, g

    def _rules(self):
        w, h, g = self._geom()
        return g, dict(opening=g["opening"], bbox=g["bbox"], pt_per_px=g["pt_per_px"], unit_in=g["unit_in"])

    def stage_tikz(self):
        o = self.opts
        w, h, _ = self._geom()
        _, fmt = self._rules()
        user = [
            {"type": "text", "text": f"Target image ({w}x{h} px):"},
            orr.image_part(self.d / "source.png"),
            {"type": "text", "text": "Same image with a labelled pixel grid (red lines every 100 px):"},
            orr.image_part(self.d / "source_grid.png"),
            {"type": "text", "text": "ASCII layout it was generated from (authoritative for wording):\n"
                                     + self.read("ascii.txt")},
        ]
        msg, _, _ = orr.chat({
            "model": o["models"]["tikz"], "max_tokens": 64000, "reasoning": {"effort": "high"},
            "messages": [{"role": "system", "content": P.TIKZ_SYSTEM.format(**fmt)},
                         {"role": "user", "content": user}],
        }, ledger=self.ledger, stage="tikz")
        self._apply_model_tikz(orr.text_of(msg))
        self.build(fix=True)

    def stage_refine(self):
        o = self.opts
        n = int(o.get("refine_iters", 0))
        _, fmt = self._rules()
        for i in range(n):
            self.activity(f"Refine pass {i + 1}/{n}", "Claude compares the render with the target and fixes differences (~1 min)")
            if not (self.d / "render.png").exists():
                self.build(fix=True)
            tex.side_by_side(self.d / "source.png", self.d / "render.png", self.d / "compare.png")
            before = tex.difference(self.d / "source.png", self.d / "render.png")
            user = [
                {"type": "text", "text": "Target:"}, orr.image_part(self.d / "source.png"),
                {"type": "text", "text": "Target with pixel grid:"}, orr.image_part(self.d / "source_grid.png"),
                {"type": "text", "text": "Current render:"}, orr.image_part(self.d / "render.png"),
                {"type": "text", "text": "Side by side (target left, render right):"}, orr.image_part(self.d / "compare.png"),
                {"type": "text", "text": "Current crops: " + self.read("crops.json", "[]")
                 + "\n\nCurrent TikZ:\n" + self._tikz_only()
                 + "\n\nCompiler warnings:\n" + (self.state().get("warnings") or "none")},
            ]
            msg, _, _ = orr.chat({
                "model": o["models"]["tikz"], "max_tokens": 64000, "reasoning": {"effort": "high"},
                "messages": [{"role": "system", "content": P.REFINE_SYSTEM.format(**fmt)},
                             {"role": "user", "content": user}],
            }, ledger=self.ledger, stage="refine")
            out = orr.text_of(msg)
            self.snapshot(f"before refine {i + 1}")
            self._apply_model_tikz(out)
            self.build(fix=True)
            after = tex.difference(self.d / "source.png", self.d / "render.png")
            self.log(f"refine {i + 1}/{n}: visual distance {before} -> {after}; fixed:\n" + (_tag(out, "diff") or "").strip())

    # ---- TikZ bookkeeping --------------------------------------------------
    def _tikz_only(self):
        body = self.read("figure_body.tex")
        m = re.search(r"\\begin\{tikzpicture\}.*\\end\{tikzpicture\}", body, re.S)
        return m.group(0) if m else body

    def _apply_model_tikz(self, out):
        t = _tag(out, "tikz")
        if not t or "\\begin{tikzpicture}" not in t:
            m = re.search(r"\\begin\{tikzpicture\}.*\\end\{tikzpicture\}", out, re.S)
            if not m:
                raise RuntimeError("model returned no tikzpicture:\n" + out[:800])
            t = m.group(0)
        crops = _tag(out, "crops")
        if crops is not None:
            try:
                items = json.loads(crops.strip() or "[]")
            except json.JSONDecodeError:
                items = []
                self.log("could not parse crops JSON; ignoring")
            self._make_crops(items)
        (self.d / "figure_body.tex").write_text(tex.assemble_body(t, palette_of(self.opts), self.opts.get("font", "roboto")))

    def _make_crops(self, items):
        good = []
        for it in items:
            name = re.sub(r"[^a-z0-9_]", "_", str(it.get("name", "")).lower()) or f"icon{len(good)}"
            try:
                full = self.d / "source_full.png"
                src, box = self.d / "source.png", it["box"]
                if full.exists():  # crop from full resolution for sharper icons
                    k = tex.png_size(full)[0] / tex.png_size(src)[0]
                    src, box = full, [v * k for v in box]
                tex.crop(src, box, self.d / "crops" / f"{name}.png", transparent=True)
                good.append({"name": name, "box": it["box"]})
            except Exception as e:
                self.log(f"crop {name} failed: {e}")
        (self.d / "crops.json").write_text(json.dumps(good))

    def build(self, fix=False):
        """Compile figure_body.tex and render. With fix=True, ask the model to repair compile errors (2 tries)."""
        o = self.opts
        w, _, _ = self._geom()
        prev = self.state().get("activity")
        for attempt in range(3):
            self.activity("Compiling LaTeX", f"attempt {attempt + 1}" if attempt else "pdflatex")
            ok, info = tex.compile_pdf(self.d, o["font"])
            if ok:
                self.activity("Rendering preview")
                tex.render_png(self.d, w)
                tex.side_by_side(self.d / "source.png", self.d / "render.png", self.d / "compare.png")
                self.save_state(warnings=info, compile_error=None, render_version=time.time(), activity=prev)
                return True
            self.log("compile failed:\n" + info)
            self.save_state(compile_error=info)
            if not fix or attempt == 2:
                return False
            self.activity("Repairing a LaTeX compile error", f"Claude fix, attempt {attempt + 1}/2")
            msg, _, _ = orr.chat({
                "model": o["models"]["tikz"], "max_tokens": 64000, "reasoning": {"effort": "low"},
                "messages": [{"role": "system", "content": P.FIX_SYSTEM},
                             {"role": "user", "content": f"Error:\n{info}\n\nTikZ:\n{self._tikz_only()}"}],
            }, ledger=self.ledger, stage="fix")
            self._apply_model_tikz(orr.text_of(msg))
        return False

    def snapshot(self, label):
        if not (self.d / "figure_body.tex").exists():
            return
        vs = sorted((self.d / "versions").glob("v*.tex"))
        n = len(vs) + 1
        shutil.copy(self.d / "figure_body.tex", self.d / "versions" / f"v{n:03d}.tex")
        if (self.d / "render.png").exists():
            shutil.copy(self.d / "render.png", self.d / "versions" / f"v{n:03d}.png")
        with open(self.d / "versions" / "labels.jsonl", "a") as f:
            f.write(json.dumps({"v": n, "label": label, "t": time.time()}) + "\n")

    def versions(self):
        p = self.d / "versions" / "labels.jsonl"
        return [json.loads(l) for l in p.read_text().splitlines() if l.strip()] if p.exists() else []

    def restore(self, n):
        self.snapshot(f"before restoring v{n:03d}")
        shutil.copy(self.d / "versions" / f"v{n:03d}.tex", self.d / "figure_body.tex")
        return self.build()

    def apply_palette(self):
        body = self.read("figure_body.tex")
        if body:
            (self.d / "figure_body.tex").write_text(tex.set_palette(body, palette_of(self.opts)))
            return self.build()

    # ---- driver ---------------------------------------------------------------
    def run(self, start="ascii"):
        lock = _locks.setdefault(self.id, threading.Lock())
        if not lock.acquire(blocking=False):
            raise RuntimeError("this run is already busy")
        try:
            i0 = STAGES.index(start)
            st = self.state().get("stages", {})
            for s in STAGES[i0:]:
                st[s] = "pending"
            self.save_state(status="running", error=None, stages=st)
            if start in ("refine",) or (start == "tikz" and (self.d / "figure_body.tex").exists()):
                self.snapshot(f"before re-running from {start}")
            for s in STAGES[i0:]:
                self.set_stage(s, "running")
                self.activity(PHASES[s])
                self.log(f"stage {s} ...")
                getattr(self, f"stage_{s}")()
                self.set_stage(s, "done")
            self.snapshot("pipeline output")
            self.save_state(status="done", stage=None)
            self.finished("Pipeline finished")
            self.log(f"done. total cost ${self.costs()['total']:.4f}")
        except Exception as e:
            st = self.state().get("stages", {})
            cur = self.state().get("stage")
            if cur:
                st[cur] = "error"
            self.save_state(status="error", error=f"{type(e).__name__}: {e}", stages=st, activity=None)
            self.log(f"ERROR: {e}")
            raise
        finally:
            lock.release()

    def busy(self):
        lock = _locks.get(self.id)
        return bool(lock and lock.locked())

    def lock(self):
        return _locks.setdefault(self.id, threading.Lock())


def _tag(s, name):
    m = re.search(rf"<{name}>\s*(.*?)\s*</{name}>", s, re.S)
    return m.group(1) if m else None


def list_runs():
    if not RUNS.exists():
        return []
    return sorted((p.name for p in RUNS.iterdir() if (p / "state.json").exists()), reverse=True)
