#!/usr/bin/env python3
"""Build report.pdf (WeasyPrint) and report.docx (pandoc) from report.md."""
import re
import subprocess
from datetime import date
from pathlib import Path

import markdown
from weasyprint import HTML

HERE = Path(__file__).resolve().parent
TITLE = "Low-Latency Fused EO/Thermal Video Downlink"
SUBTITLE = "Kria K26 (KV260) + Raspberry Pi 5 — Design, Environmental Analysis, Build Process and Expected Results"
VERSION = "1.0 (Draft for review)"
DATE = date(2026, 12, 8).strftime("%d %B %Y")

CSS = """
@page { size: A4; margin: 20mm 17mm 20mm 17mm;
  @bottom-left { content: "%(title)s  |  v%(version)s"; font-size: 7.5pt; color: #8a8f98; }
  @bottom-right { content: "Page " counter(page) " of " counter(pages); font-size: 7.5pt; color: #8a8f98; } }
@page cover { margin: 0; @bottom-left { content: none; } @bottom-right { content: none; } }
body { font-family: "DejaVu Sans", sans-serif; font-size: 9.3pt; line-height: 1.45; color: #1d2733; }
.cover { page: cover; height: 297mm; background: linear-gradient(160deg, #1f3b5c 0%%, #2f6fb0 70%%, #1b9e8f 100%%);
  color: white; padding: 55mm 20mm 0 20mm; box-sizing: border-box; page-break-after: always; }
.cover .tag { letter-spacing: 3px; font-size: 9pt; opacity: .85; text-transform: uppercase; }
.cover h1 { font-size: 27pt; line-height: 1.15; margin: 8mm 0 5mm 0; border: none; color: white; page-break-before: avoid; }
.cover .sub { font-size: 12.5pt; opacity: .95; max-width: 150mm; }
.cover table { margin-top: 45mm; color: white; border: none; width: 120mm; }
.cover td { border: none; border-bottom: 1px solid rgba(255,255,255,.3); padding: 2.2mm 0; background: none !important; }
.cover td:first-child { opacity: .75; width: 40mm; }
.toc { page-break-after: always; }
.toc h2 { border: none; }
.toc ul { list-style: none; padding-left: 0; } .toc ul ul { padding-left: 6mm; }
.toc li { margin: 1.2mm 0; } .toc a { color: #1d2733; text-decoration: none; }
.toc > ul > li > a { font-weight: bold; }
.toc a::after { content: leader('.') target-counter(attr(href), page); color: #8a8f98; }
h1 { font-size: 16pt; color: #1f3b5c; border-bottom: 2px solid #1b9e8f; padding-bottom: 2mm; margin-top: 0; page-break-before: always; }
h2 { font-size: 12pt; color: #2f6fb0; margin-top: 6mm; page-break-after: avoid; }
h3 { font-size: 10.5pt; color: #1f3b5c; page-break-after: avoid; }
p, li { text-align: justify; }
table { border-collapse: collapse; width: 100%%; margin: 3mm 0 4mm 0; font-size: 8.2pt; page-break-inside: auto; }
th { background: #1f3b5c; color: white; text-align: left; padding: 1.6mm 2mm; }
td { border-bottom: 1px solid #dde3ea; padding: 1.4mm 2mm; vertical-align: top; }
tr:nth-child(even) td { background: #f5f8fb; }
tr { page-break-inside: avoid; }
figure { margin: 4mm 0 5mm 0; text-align: center; page-break-inside: avoid; }
figure img { max-width: 100%%; max-height: 120mm; }
figcaption { font-size: 8pt; color: #5a6573; font-style: italic; margin-top: 1.5mm; }
blockquote { border-left: 4px solid #e0782b; background: #fff6ee; margin: 4mm 0; padding: 2mm 4mm; }
pre { background: #f4f6f9; border: 1px solid #dde3ea; border-left: 3px solid #2f6fb0; padding: 2mm 3mm; font-size: 6.8pt; line-height: 1.3; white-space: pre-wrap; word-wrap: break-word; }
pre code { background: none; padding: 0; font-size: 6.8pt; }
h3.file { font-family: "DejaVu Sans Mono", monospace; font-size: 9pt; color: #1b9e8f; margin-top: 5mm; }
code { font-family: "DejaVu Sans Mono", monospace; font-size: 8pt; background: #eef2f6; padding: 0 1mm; border-radius: 2px; }
hr { display: none; }
"""


def md_to_html(md_text):
    md = markdown.Markdown(extensions=["tables", "toc", "sane_lists", "fenced_code", "attr_list"],
                           extension_configs={"toc": {"toc_depth": "1-2"}})
    body = md.convert(md_text)
    body = re.sub(r'<p><img alt="([^"]*)" src="([^"]*)"\s*/?></p>',
                  r'<figure><img src="\2" alt="\1"/><figcaption>\1</figcaption></figure>', body)
    return body, md.toc


ROOT = HERE.parent
LISTINGS = [
    ("HLS fusion kernel", ["fpga/hls/fusion.h", "fpga/hls/fusion.cpp", "fpga/hls/fusion_tb.cpp",
                           "fpga/hls/hls_shim.h", "fpga/hls/Makefile", "fpga/hls/run_hls.tcl"]),
    ("Air side (Kria K26 / Raspberry Pi 5)", ["kria/stream_tx.sh", "rpi5/mavlink-router.conf"]),
    ("Ground Control Station", ["ground/stream_rx.sh", "tools/link_monitor.py"]),
    ("Documentation tooling", ["docs/make_figures.py", "docs/build_report.py"]),
]
LANG = {".h": "cpp", ".cpp": "cpp", ".sh": "bash", ".py": "python", ".tcl": "tcl", ".conf": "ini"}


def appendices():
    out = ["\n\n# Appendix D – Raw Model Outputs\n",
           "Verbatim output of `docs/make_figures.py` (file `docs/figures/model_results.txt`). "
           "All values are *projected* from the models in Appendix A unless stated as measured in §11.1.\n",
           "```text\n" + (HERE / "figures/model_results.txt").read_text() + "\n```\n"]
    readme = (ROOT / "README.md").read_text()
    readme = re.sub(r"^(#+)", lambda m: "##" + m.group(1)[1:] if len(m.group(1)) == 1 else "###", readme, flags=re.M)
    out += ["\n# Appendix E – Repository README and Quick Start\n", readme, "\n"]
    out += ["\n# Appendix F – Prototype Source Code Listings\n",
            "Complete source of the prototype referenced in §5–§10. Verified on the bench: HLS C-simulation "
            "passes (`make -C fpga/hls test`), shell scripts are shellcheck-clean, and the software-encode loopback "
            "(`stream_tx.sh --sw --test` → `stream_rx.sh`) decodes H.264/H.265 end to end.\n"]
    for group, files in LISTINGS:
        out.append(f"\n## {group}\n")
        for f in files:
            lang = LANG.get(Path(f).suffix, "makefile" if f.endswith("Makefile") else "text")
            out.append(f"\n### `{f}` {{: .file }}\n\n```{lang}\n{(ROOT / f).read_text().rstrip()}\n```\n")
    return "".join(out)


def main():
    src = (HERE / "report.md").read_text(encoding="utf-8") + appendices()
    (HERE / "report_full.md").write_text(src, encoding="utf-8")
    body, toc = md_to_html(src)
    cover = f"""<div class="cover"><div class="tag">Technical Design Report</div><h1 id="cover">{TITLE}</h1>
<div class="sub">{SUBTITLE}</div><table>
<tr><td>Document</td><td>TDR-EOIR-LINK-001</td></tr><tr><td>Version</td><td>{VERSION}</td></tr>
<tr><td>Date</td><td>{DATE}</td></tr><tr><td>Platform</td><td>AMD Kria K26 SOM / KV260, Raspberry Pi 5 / CM5</td></tr>
<tr><td>Classification</td><td>Internal — Engineering</td></tr></table></div>"""
    toc_html = f'<div class="toc"><h2>Contents</h2>{toc}</div>'
    html = f"""<!doctype html><html><head><meta charset="utf-8"><title>{TITLE}</title>
<style>{CSS % {"title": TITLE, "version": VERSION}}</style></head><body>{cover}{toc_html}{body}</body></html>"""
    (HERE / "report.html").write_text(html, encoding="utf-8")
    HTML(string=html, base_url=str(HERE)).write_pdf(HERE / "report.pdf")

    subprocess.run(["pandoc", "report_full.md", "-o", "report.docx", "--toc", "--toc-depth=2",
                    "--resource-path", str(HERE),
                    "-M", f"title={TITLE}", "-M", f"subtitle={SUBTITLE}",
                    "-M", f"date={DATE}", "-M", f"author=Version {VERSION}"],
                   cwd=HERE, check=True)
    print("built report.pdf, report.docx, report.html")


if __name__ == "__main__":
    main()
