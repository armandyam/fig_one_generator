# Figure One Generator

Paste a paper abstract and get a Figure 1 (a visual abstract) as editable **TikZ** you can drop into a LaTeX paper.

![Example output: a visual abstract of "Attention Is All You Need"](docs/example.png)

*Made from [`examples/transformer.txt`](examples/transformer.txt). The whole figure is TikZ, generated for $0.60 in about 4 minutes.*

How it works:

1. An LLM sketches the layout of the figure as an ASCII diagram.
2. An image model (Nano Banana Pro by default) draws a polished version of that sketch.
3. A vision model traces the image into TikZ, compiles it and compares the result with the image a couple of times.
4. You fine-tune it in the browser: draw a box around a part and type what to change.

## Setup

You need Python 3.9 or newer. There's nothing to `pip install`.

**1. Install the command-line tools.**

```sh
# macOS
brew install --cask mactex-no-gui
brew install poppler imagemagick

# Ubuntu / Debian
sudo apt install texlive-full poppler-utils imagemagick
```

**2. Add an [OpenRouter](https://openrouter.ai/keys) API key.**

```sh
cp .env.example .env
# then edit .env:  OPENROUTER_API_KEY=sk-or-...
```

**3. Optional: install [Claude Code](https://claude.com/claude-code).** It powers the "Send to Claude" edit button. Everything else works without it.

## Run

```sh
python3 fig1.py
```

This opens the app in your browser. Paste your abstract (or try `examples/transformer.txt`) and click **Generate**. A figure takes a few minutes.

Use `--port 8000` to pick a different port, and `--no-open` to stop it from opening the browser.

## Use the figure in your paper

Click **Download → zip**. The zip contains `figure_body.tex`, any icon images, a PDF and a minimal example. Then add this to your paper:

```latex
\usepackage{tikz}   % in the preamble

\begin{figure*}[t]\centering
  \def\figonedir{fig1/}\input{fig1/figure_body.tex}
  \caption{...}
\end{figure*}
```

The figure is drawn at its final width (7 in by default, set in the UI), so don't scale it.

**Check the text before you use it.** The image model sometimes misspells a word or garbles a phrase, and the tracing copies it. In the example above it wrote "linke" and "No attention only", and both were fixed by editing the TikZ by hand (the app has a TikZ tab for this).

## Cost

You pay OpenRouter per figure, usually **about $0.60–1.50**. The app shows the running cost as it goes. Most of the cost comes from the tracing and refine passes, so lower the number of refine passes or pick a cheaper model in the options to spend less.

## Command line

```sh
python3 fig1.py run examples/transformer.txt         # full pipeline, no browser
python3 fig1.py rerun <run-id> --from image          # redo from a stage: ascii | image | tikz | refine
python3 fig1.py build <run-id>                       # recompile after editing figure_body.tex by hand
python3 fig1.py cost  <run-id>                       # cost breakdown
```

Every figure is saved under `runs/<run-id>/`.

## Code

| file | what it does |
|---|---|
| `fig1/pipeline.py` | the stages, version history, cost tracking |
| `fig1/prompts.py` | all prompts and the figure style rules |
| `fig1/config.py` | models, colour palettes, fonts, defaults |
| `fig1/tex.py` | LaTeX compile, render, crops |
| `fig1/server.py`, `web/index.html` | the local web app |
| `fig1/edit.py` | "Send to Claude" edits via `claude -p` |
