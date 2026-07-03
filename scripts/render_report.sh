#!/usr/bin/env bash
# render_report.sh -- render docs/research/PROJECT_REPORT.md to docs/research/PROJECT_REPORT.pdf via a route we
# fully control: pandoc -> self-contained HTML (docs/research/report.css), then headless Chrome print.
# No LaTeX. If no Chromium-family browser is found, report and stop (installs nothing).
set -euo pipefail
cd "$(dirname "$0")/.."

SRC="docs/research/PROJECT_REPORT.md"
HTML="/tmp/report.html"
PDF="docs/research/PROJECT_REPORT.pdf"

# 1) markdown -> self-contained HTML (CSS + images inlined). implicit_figures disabled so an
#    image stays <p><img></p> and our italic caption is the following paragraph (kept together
#    by report.css).
pandoc -s "$SRC" -o "$HTML" \
  -f markdown-implicit_figures \
  --resource-path=docs/research --css=report.css --embed-resources \
  --metadata title="Eleven Pre-Registered Negatives -- Project Report"

# 2) tag tables with more than 6 columns as .wide so the stylesheet can shrink them (kept out of
#    the committed .md; the render pipeline owns presentation width).
python3 - "$HTML" <<'PY'
import re, sys
p = sys.argv[1]
h = open(p).read()

def mark(m):
    tbl = m.group(0)
    header = tbl.split("</tr>", 1)[0]
    ncol = header.count("<th")
    return tbl.replace("<table>", '<table class="wide">', 1) if ncol > 6 else tbl

h = re.sub(r"<table>.*?</table>", mark, h, flags=re.S)
open(p, "w").write(h)
PY

# 3) locate a Chromium-family browser
CHROME=""
for c in \
  "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome" \
  "/Applications/Chromium.app/Contents/MacOS/Chromium" \
  "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge" \
  "$(command -v google-chrome 2>/dev/null || true)" \
  "$(command -v chromium 2>/dev/null || true)" \
  "$(command -v microsoft-edge 2>/dev/null || true)"; do
  if [ -n "$c" ] && [ -x "$c" ]; then CHROME="$c"; break; fi
done
if [ -z "$CHROME" ]; then
  echo "ERROR: no Chrome/Chromium/Edge found -- cannot render the PDF (installing nothing)." >&2
  exit 3
fi

# 4) headless print to PDF (Chrome honors the CSS @page margins and break-inside rules)
"$CHROME" --headless --disable-gpu --no-pdf-header-footer \
  --run-all-compositor-stages-before-draw --virtual-time-budget=10000 \
  --print-to-pdf="$PDF" "file://$HTML" 2>/dev/null

echo "rendered $PDF  (engine: $CHROME)"
