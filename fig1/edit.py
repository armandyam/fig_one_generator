"""Browser edit requests -> headless `claude -p`.

The agent runs with cwd = the run directory, may only Read/Edit/Write/Glob/Grep
there, never runs commands, and returns {summary, rerun_from}. The server then
recompiles (with automatic compile-error repair) or re-runs pipeline stages."""
import json
import os
import signal
import subprocess
import threading
import time

from . import prompts as P
from . import tex

RESULT_SCHEMA = {
    "type": "object",
    "properties": {
        "summary": {"type": "string"},
        "rerun_from": {"type": "string", "enum": ["none", "image", "tikz"]},
    },
    "required": ["summary", "rerun_from"],
    "additionalProperties": False,
}
TIMEOUT_S = 15 * 60


def run_edit(run, requests, model="opus", on_proc=None):
    """requests: [{text, region: [x0,y0,x1,y1] in source px or None}]. Returns (summary, rerun_from)."""
    d = run.d
    w, h = tex.png_size(d / "source.png")
    g = tex.geometry(float(run.opts["width_in"]), w, h)
    stamp = int(time.time())
    run.activity("Preparing your requests", f"{len(requests)} request(s), cropping marked regions")
    lines, regions = [], []
    for i, r in enumerate(requests, 1):
        reg = r.get("region")
        if reg:
            x0, y0, x1, y1 = [int(v) for v in reg]
            name = f"edit_{stamp}_{i}"
            box = tex.crop(d / "render.png", (x0, y0, x1, y1), d / f"{name}_render.png", pad=12)
            tex.crop(d / "source.png", (x0, y0, x1, y1), d / f"{name}_source.png", pad=12)
            regions.append(name)
            lines.append(f"{i}. In the region x {x0}..{x1}, y {y0}..{y1} (TikZ coordinates; see {name}_render.png "
                         f"for the current look and {name}_source.png for the same area of the source): {r['text']}")
        else:
            lines.append(f"{i}. (whole figure) {r['text']}")
    note = ("\nRegion crops were saved next to the figure; Read them (they are images) before editing.\n"
            if regions else "")
    prompt = P.EDIT_PROMPT.format(w=w, h=h, pt_per_px=g["pt_per_px"], regions_note=note, requests="\n".join(lines))

    args = ["claude", "-p", "--output-format", "stream-json", "--verbose",
            "--json-schema", json.dumps(RESULT_SCHEMA),
            "--tools", "Read,Edit,Write,Glob,Grep", "--permission-mode", "acceptEdits",
            "--strict-mcp-config", "--disable-slash-commands", "--no-session-persistence",
            "--model", model]
    run.log(f"edit: claude -p ({model}) with {len(requests)} request(s)")
    run.activity(f"Claude ({model}) is working on your {len(requests)} request(s)", "starting claude -p ...")
    p = subprocess.Popen(args, cwd=d, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                         text=True, start_new_session=True, env={**os.environ})
    if on_proc:
        on_proc(p)
    p.stdin.write(prompt)
    p.stdin.close()
    result = None
    watchdog = threading.Timer(TIMEOUT_S, lambda: os.killpg(p.pid, signal.SIGTERM))
    watchdog.start()
    for line in p.stdout:
        try:
            ev = json.loads(line)
        except json.JSONDecodeError:
            continue
        _progress(run, ev)
        if ev.get("type") == "result":
            result = ev
    p.wait()
    watchdog.cancel()
    for name in regions:  # keep the run dir tidy
        for suf in ("_render.png", "_source.png"):
            (d / f"{name}{suf}").unlink(missing_ok=True)
    if not result:
        raise RuntimeError("claude exited without a result: " + (p.stderr.read() or "")[-800:])
    cost = float(result.get("total_cost_usd") or 0)
    run.ledger(stage="edit", model=f"claude -p {model}", cost=cost)
    if result.get("is_error"):
        raise RuntimeError("edit agent error: " + str(result.get("result"))[:800])
    out = result.get("structured_output") or {}
    if not out and isinstance(result.get("result"), str):
        try:
            out = json.loads(result["result"])
        except json.JSONDecodeError:
            out = {"summary": result["result"], "rerun_from": "none"}
    return out.get("summary", ""), out.get("rerun_from", "none")


def _phase(run):
    return (run.state().get("activity") or {}).get("phase") or "Claude is working"


def _progress(run, ev):
    if ev.get("type") != "assistant":
        return
    for block in (ev.get("message") or {}).get("content") or []:
        if block.get("type") == "tool_use":
            inp = block.get("input") or {}
            target = inp.get("file_path") or inp.get("pattern") or ""
            verb = {"Read": "reading", "Edit": "editing", "Write": "writing", "Grep": "searching", "Glob": "listing",
                    "StructuredOutput": "writing its summary"}.get(block.get("name"), block.get("name"))
            run.activity(_phase(run),
                         f"{verb} {os.path.basename(str(target))}".strip())
            run.log(f"  agent: {block.get('name')} {os.path.basename(str(target))}")
        elif block.get("type") == "text" and block.get("text", "").strip():
            t = block["text"].strip().replace("\n", " ")
            run.activity(_phase(run), "thinking: " + t[:140])
            run.log("  agent: " + t[:200])
