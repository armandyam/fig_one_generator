"""Models, palettes and defaults. Everything the UI offers as an option lives here."""
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
RUNS = ROOT / "runs"
WEB = ROOT / "web"

# All model calls go through OpenRouter, so one key pays for everything and
# every call returns the exact billed cost in usage.cost.
MODELS = {
    # Text -> ASCII layout. Cheap relative to the image call, and the story the
    # figure tells is decided here, so the strongest everyday model is worth it.
    "ascii": ["anthropic/claude-opus-5.5", "anthropic/claude-sonnet-5.5", "anthropic/claude-haiku-5.5"],
    # ASCII -> image. Nano Banana Pro is the strongest image model (and the
    # priciest); 2.1 is newer and cheaper, worth comparing.
    "image": ["google/gemini-3-pro-image", "google/gemini-nano-banana-2.1", "google/gemini-3.1-flash-image"],
    # Image -> TikZ and the render/compare refinement loop. Needs vision and
    # careful LaTeX; this is where quality is won or lost.
    "tikz": ["anthropic/claude-opus-5.5", "anthropic/claude-fable-5.2", "openai/gpt-5.6-sol", "anthropic/claude-sonnet-5.5"],
    # Headless `claude -p` for edit requests from the browser (CLI model alias).
    "edit": ["opus", "sonnet", "fable"],
}

DEFAULTS = {
    "palette": "navy-mono",
    "colors": None,            # per-run overrides of the palette's hex values
    "width_in": 7.0,           # final printed width; 7in = two-column \textwidth
    "aspect": "16:9",
    "image_size": "2K",
    "font": "roboto",
    "models": {k: v[0] for k, v in MODELS.items()},
    "refine_iters": 2,
    "notes": "",               # free-form extra instructions for every stage
}

ASPECTS = ["16:9", "21:9", "3:2", "4:3", "2:1", "1:1"]
FONTS = {
    # name -> preamble lines for the standalone wrapper only (never the body,
    # so \input-ing the body into a paper does not restyle the paper)
    "roboto": r"\usepackage[sfdefault,condensed]{roboto}",
    "helvet": r"\usepackage[scaled=0.95]{helvet}\renewcommand{\familydefault}{\sfdefault}",
    "sourcesans": r"\usepackage[default]{sourcesanspro}",
    "fira": r"\usepackage[sfdefault]{FiraSans}",
}

# Role names are what the TikZ uses (fig1primary etc.), so swapping a palette
# only rewrites the \definecolor block; no model call is needed.
ROLES = ["primary", "dark", "pale", "accent", "accentpale", "ink", "line"]
PALETTES = {
    "navy-mono": dict(primary="0A4387", dark="002655", pale="EDF6FE", accent="B51D1A", accentpale="FFF6F5", ink="172033", line="CDD7E2"),
    "blue-orange": dict(primary="3F7FB6", dark="173B67", pale="EAF3FA", accent="E58A1F", accentpale="FFF2E2", ink="172033", line="CDD7E2"),
    "teal-coral": dict(primary="168A87", dark="0E4F4D", pale="E6F4F3", accent="E0644F", accentpale="FDEDEA", ink="1B2A2A", line="CFDCDB"),
    "okabe-ito": dict(primary="0072B2", dark="003F63", pale="E5F1F8", accent="D55E00", accentpale="FBEEE5", ink="1A1A1A", line="D0D7DE"),
    "grayscale": dict(primary="303030", dark="171717", pale="F0F0F0", accent="686868", accentpale="F7F7F7", ink="111111", line="C8C8C8"),
}


def palette_of(opts):
    p = dict(PALETTES.get(opts.get("palette"), PALETTES["navy-mono"]))
    for k, v in (opts.get("colors") or {}).items():
        if k in ROLES and v:
            p[k] = v.lstrip("#").upper()
    return p
