"""Downloads: self-contained TikZ, a zip package, and PDF / EPS / SVG / PNG renders."""
import subprocess
import zipfile

from . import tex

FORMATS = {"tex": "application/x-tex", "zip": "application/zip", "pdf": "application/pdf",
           "eps": "application/postscript", "svg": "image/svg+xml", "png": "image/png"}

USAGE = r"""Figure 1 package (TikZ)

fig1/figure_body.tex   the artwork; needs only \usepackage{tikz} in the preamble
fig1/crops/            raster icons referenced by the artwork (keep next to figure_body.tex)
fig1/figure.pdf        the same figure as a finished vector PDF (\includegraphics alternative)
example.tex            minimal document showing the \input usage (compile with pdflatex)

In your paper:
  \begin{figure*}[t]\centering
    \def\figonedir{fig1/}\input{fig1/figure_body.tex}
    \caption{...}
  \end{figure*}
"""

EXAMPLE = r"""\documentclass{article}
\usepackage[margin=0.6in]{geometry}
\usepackage{tikz}
\begin{document}
\begin{figure*}[t]\centering
  \def\figonedir{fig1/}\input{fig1/figure_body.tex}
  \caption{Figure 1.}
\end{figure*}
\end{document}
"""


def export(run, fmt, dpi=300):
    """Build the requested file in runs/<id>/export/ and return (path, download_name)."""
    d = run.d
    if not (d / "figure_body.tex").exists():
        raise RuntimeError("no figure yet")
    body = tex.self_contained((d / "figure_body.tex").read_text(), run.opts.get("font", "roboto"))
    if body != (d / "figure_body.tex").read_text():
        (d / "figure_body.tex").write_text(body)
    if not (d / "standalone.pdf").exists() and not run.build():
        raise RuntimeError("figure does not compile; fix it first")
    out = d / "export"
    out.mkdir(exist_ok=True)
    name = "figure1"
    pdf = d / "standalone.pdf"
    if fmt == "tex":
        return d / "figure_body.tex", "figure_body.tex"
    if fmt == "pdf":
        return pdf, f"{name}.pdf"
    if fmt == "eps":
        p = out / f"{name}.eps"
        subprocess.run(["pdftops", "-eps", "-level3", str(pdf), str(p)], check=True)
        return p, p.name
    if fmt == "svg":
        p = out / f"{name}.svg"
        subprocess.run(["pdftocairo", "-svg", str(pdf), str(p)], check=True)
        return p, p.name
    if fmt == "png":
        dpi = max(72, min(int(dpi), 1200))
        base = out / f"{name}_{dpi}dpi"
        subprocess.run(["pdftoppm", "-png", "-singlefile", "-r", str(dpi), str(pdf), str(base)], check=True)
        return base.with_suffix(".png"), f"{name}_{dpi}dpi.png"
    if fmt == "zip":
        p = out / f"{name}_tikz.zip"
        with zipfile.ZipFile(p, "w", zipfile.ZIP_DEFLATED) as z:
            z.writestr("fig1/figure_body.tex", body)
            for c in sorted((d / "crops").glob("*.png")):
                if f"crops/{c.name}" in body:
                    z.write(c, f"fig1/crops/{c.name}")
            z.write(pdf, "fig1/figure.pdf")
            z.writestr("example.tex", EXAMPLE)
            z.writestr("README.txt", USAGE)
        return p, p.name
    raise ValueError(f"unknown format {fmt}")
