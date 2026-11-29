"""Render a Markdown document to PDF using Qt's text engine.

The project keeps its documentation in Markdown (``docs/*.md``). This tool turns
one or more of those files into PDFs without LaTeX, a browser or a new runtime
dependency:

* Markdown -> HTML is done by ``markdown-it-py`` (already present in the
  project environment through ``textual``);
* HTML -> PDF is done by ``QTextDocument`` + ``QPdfWriter`` from PyQt6, which
  the application already requires.

Usage (project interpreter, from the repository root)::

    C:\\Users\\kavet\\anaconda3\\envs\\skynexius\\python.exe tools\\md_to_pdf.py docs\\HOW_TO_USE.md
    C:\\Users\\kavet\\anaconda3\\envs\\skynexius\\python.exe tools\\md_to_pdf.py docs\\*.md --out-dir build\\pdf

With no ``--out`` the PDF is written next to the Markdown file with the same
stem. Nothing is installed and no network access is used.
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

from markdown_it import MarkdownIt
from PyQt6.QtCore import QMarginsF, QRectF, QSizeF
from PyQt6.QtGui import (QColor, QFont, QFontDatabase, QPageLayout, QPageSize,
                         QPainter, QPalette, QPdfWriter, QTextDocument)
from PyQt6.QtWidgets import QApplication

#: Device resolution of the PDF page. 96 dpi maps CSS points to points 1:1.
DPI = 96

#: Page margins in millimetres (left, top, right, bottom).
MARGIN_MM = (15.0, 14.0, 15.0, 14.0)

#: Font families tried in order for body text and for code.
BODY_FONTS = ('Segoe UI', 'Calibri', 'Arial', 'DejaVu Sans', 'Helvetica')
MONO_FONTS = ('Consolas', 'Courier New', 'DejaVu Sans Mono', 'Courier')

#: Colour of ordinary body text.
INK = '#111827'

#: CSS Qt's rich-text engine understands (a small, deliberate subset).
#: ``{body}`` / ``{mono}`` are filled with the first available font family.
STYLESHEET = """
body { font-family: '{body}'; font-size: 10.5pt; color: {ink}; }
h1 { font-size: 21pt; color: #0b3b63; margin-top: 0px; margin-bottom: 10px; }
h2 { font-size: 15pt; color: #14507f; margin-top: 18px; margin-bottom: 6px; }
h3 { font-size: 12.5pt; color: #1f2937; margin-top: 14px; margin-bottom: 4px; }
h4 { font-size: 11pt; color: #1f2937; margin-top: 10px; margin-bottom: 3px; }
p  { margin-top: 3px; margin-bottom: 7px; }
ul, ol { margin-top: 2px; margin-bottom: 7px; }
li { margin-bottom: 3px; }
p, li, td, th, dd, dt { color: {ink}; }
code { font-family: '{mono}'; font-size: 9.5pt;
       color: #0f172a; background-color: #eef2f7; }
pre { font-family: '{mono}'; font-size: 8.5pt; color: #0f172a;
      background-color: #f1f5f9; margin-top: 4px; margin-bottom: 10px; }
pre code { background-color: #f1f5f9; font-size: 8.5pt; }
th { background-color: #e2e8f0; font-weight: bold; color: {ink}; }
td { background-color: #ffffff; color: {ink}; }
blockquote { color: #374151; margin-left: 14px; margin-right: 8px; }
hr { color: #cbd5e1; }
em { color: #1f2937; }
a  { color: #14507f; }
"""


def _first_available(candidates: tuple[str, ...], available) -> str:
    """First installed family, or the first candidate as a last resort."""
    for name in candidates:
        if name in available:
            return name
    return candidates[0]


def build_stylesheet() -> str:
    """Stylesheet with real, installed font families substituted in."""
    available = set(QFontDatabase.families())
    # Plain replacement, not str.format: the CSS itself is full of braces.
    return (STYLESHEET
            .replace('{body}', _first_available(BODY_FONTS, available))
            .replace('{mono}', _first_available(MONO_FONTS, available))
            .replace('{ink}', INK))


def configure_palette(app: QApplication) -> None:
    """Force a light palette for the render.

    A PDF page is white paper. Qt's rich-text engine colours text it cannot
    attribute to a stylesheet rule with the application palette, and on a
    dark-mode desktop that colour is white - which would print invisible. Both
    the palette and the stylesheet set the ink colour; either alone is enough,
    together they are explicit.
    """
    palette = app.palette()
    white = QColor('#ffffff')
    ink = QColor(INK)
    palette.setColor(QPalette.ColorRole.Window, white)
    palette.setColor(QPalette.ColorRole.Base, white)
    palette.setColor(QPalette.ColorRole.Text, ink)
    palette.setColor(QPalette.ColorRole.WindowText, ink)
    palette.setColor(QPalette.ColorRole.ButtonText, ink)
    palette.setColor(QPalette.ColorRole.ToolTipText, ink)
    app.setPalette(palette)

#: Qt's table support is driven by attributes, not by CSS.
TABLE_OPEN = ('<table border="1" cellspacing="0" cellpadding="4" '
              'width="100%" style="border-collapse: collapse;">')


def markdown_to_html(text: str) -> str:
    """Convert GitHub-flavoured Markdown to the HTML subset Qt can render."""
    parser = MarkdownIt('gfm-like', {'html': True, 'typographer': False,
                                     'linkify': False})
    html = parser.render(text)
    # Qt honours the HTML table attributes; the CSS above only styles cells.
    html = re.sub(r'<table(\s[^>]*)?>', TABLE_OPEN, html)
    return html


def write_pdf(markdown_path: Path, pdf_path: Path, title: str = '') -> Path:
    """Render one Markdown file to ``pdf_path`` and return that path."""
    text = markdown_path.read_text(encoding='utf-8')
    html = markdown_to_html(text)

    writer = QPdfWriter(str(pdf_path))
    writer.setPageSize(QPageSize(QPageSize.PageSizeId.A4))
    writer.setResolution(DPI)
    # Margins are applied here, in page pixels, so the pagination is exactly the
    # one the layout engine computes: QTextDocument.print() would add its own
    # scaling on top of the device resolution and shrink every page.
    writer.setPageMargins(QMarginsF(0.0, 0.0, 0.0, 0.0),
                          QPageLayout.Unit.Millimeter)
    writer.setTitle(title or markdown_path.stem)
    writer.setCreator('SkyNexius tools/md_to_pdf.py')

    page = writer.pageLayout().fullRectPixels(DPI)
    left, top = (round(value / 25.4 * DPI) for value in MARGIN_MM[:2])
    right, bottom = (round(value / 25.4 * DPI) for value in MARGIN_MM[2:])
    text_w = page.width() - left - right
    text_h = page.height() - top - bottom

    document = QTextDocument()
    document.setDefaultFont(QFont('Segoe UI', 10))
    document.setDefaultStyleSheet(build_stylesheet())
    document.setHtml(html)
    document.setTextWidth(text_w)
    document.setPageSize(QSizeF(text_w, text_h))

    painter = QPainter(writer)
    painter.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)
    for index in range(document.pageCount()):
        if index:
            writer.newPage()
        painter.save()
        painter.translate(left, top - index * text_h)
        document.drawContents(painter, QRectF(0, index * text_h, text_w, text_h))
        painter.restore()
    painter.end()
    del writer
    return pdf_path


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description='Render Markdown guides to PDF (Qt text engine).')
    parser.add_argument('sources', nargs='+', type=Path,
                        help='Markdown files to render')
    parser.add_argument('--out', type=Path, default=None,
                        help='PDF path; only valid with a single source')
    parser.add_argument('--out-dir', type=Path, default=None,
                        help='directory for the PDFs (default: beside each .md)')
    args = parser.parse_args(argv)

    if args.out is not None and len(args.sources) != 1:
        print('--out needs exactly one source file', file=sys.stderr)
        return 2

    app = QApplication.instance() or QApplication([sys.argv[0]])
    configure_palette(app)
    if not QFontDatabase.families():
        print('no fonts are available to Qt, so every glyph would be a '
              'placeholder box.\nRun this from a normal desktop session (the '
              'offscreen Qt platform has no font database).', file=sys.stderr)
        return 2
    failures = 0
    for source in args.sources:
        if not source.is_file():
            print(f'no such file: {source}', file=sys.stderr)
            failures += 1
            continue
        if args.out is not None:
            target = args.out
        else:
            directory = args.out_dir if args.out_dir is not None else source.parent
            directory.mkdir(parents=True, exist_ok=True)
            target = directory / f'{source.stem}.pdf'
        target.parent.mkdir(parents=True, exist_ok=True)
        write_pdf(source, target)
        size_kb = target.stat().st_size / 1024.0
        print(f'wrote {target} ({size_kb:.0f} kB) from {source}')
    return 1 if failures else 0


if __name__ == '__main__':
    sys.exit(main())
