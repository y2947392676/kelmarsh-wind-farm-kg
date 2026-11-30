"""Render TASK1_REPORT.md to TASK1_REPORT.pdf (A4, black and white, 11 pt) via headless Edge/Chrome.

Usage:  python tools/make_pdf.py
(The side-by-side English | Chinese version is made by make_bilingual_pdf.py.)

通过无界面的 Edge 或 Chrome 将 Markdown 输出为 A4 黑白 PDF；并排双语版由单独脚本生成。
"""
import html
import re
import shutil
import subprocess
from pathlib import Path

import fitz  # PyMuPDF, only to read back page numbers for the contents / 用 PyMuPDF 读取目录所需的页码。
import markdown

ROOT = Path(__file__).resolve().parents[1]   # repository root (this script is in tools/) / 从 tools/ 下的当前脚本定位仓库根目录。
SRC, HTML, PDF = ROOT / "TASK1_REPORT.md", ROOT / "TASK1_REPORT.html", ROOT / "TASK1_REPORT.pdf"

# Layout after SPbPU / GOST 7.32 practice: margins 20/15/20/30 mm, justified text with 1 cm
# first-line indent, numbered headings, "Table N –" captions above tables, "Figure N –" below
# figures, page numbers at the bottom centre.
# 根据 SPbPU 和 GOST 7.32 的排版惯例设置页边距、缩进、标题、图表题注和页码。
CSS = """
@page { size: A4; margin: 20mm 15mm 20mm 30mm;
        @bottom-center { content: counter(page); font-family: "Times New Roman", serif; font-size: 10pt; } }
body { font-family: "Times New Roman", Times, serif; font-size: 12pt; line-height: 1.3; color: #000; }
.head { text-align: center; font-size: 11pt; margin-bottom: 10pt; }
.head p { margin: 0; text-indent: 0; text-align: center; }
h1 { font-size: 14pt; text-align: center; margin: 4pt 0 4pt; }
p.sub { text-align: center; text-indent: 0; margin: 0 0 12pt; }
h2 { font-size: 13pt; margin: 14pt 0 5pt; page-break-after: avoid; }
h3 { font-size: 12pt; margin: 9pt 0 4pt; page-break-after: avoid; }
p { margin: 0 0 4pt; text-align: justify; text-indent: 1cm; }
li { margin: 2pt 0; text-align: justify; }
ol, ul { margin: 2pt 0 4pt; padding-left: 1.6cm; }
p.cap { text-indent: 0; text-align: left; margin: 8pt 0 2pt; page-break-after: avoid; }
img + p.cap, p:has(img) + p.cap { text-align: center; margin: 2pt 0 10pt; }
table { border-collapse: collapse; margin: 0 0 8pt; font-size: 10.5pt; width: 100%; page-break-inside: avoid; }
th, td { border: 0.6pt solid #000; padding: 2pt 5pt; text-align: left; vertical-align: top; }
th { font-weight: bold; text-align: center; }
code { font-family: Consolas, "Courier New", monospace; font-size: 9.5pt; }
pre { border: 0.6pt solid #000; padding: 4pt 6pt; font-size: 9.5pt; white-space: pre-wrap; }
p:has(img) { text-indent: 0; }
img { display: block; margin: 6pt auto 0; page-break-inside: avoid; }
img[alt="Schema"] { width: 66%; }
img[alt="Q3 window"] { width: 78%; }
img[alt="Manual check"] { width: 100%; }
img[alt^="Path"] { width: 100%; }
"""


def print_pdf(html: Path, pdf: Path):
    browser = next(p for p in [
        r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        shutil.which("msedge") or "", shutil.which("chrome") or ""] if p and Path(p).exists())
    # the browser's own console messages (UTF-8, shown garbled in a GBK console) are hidden
    # unless printing fails
    # --generate-pdf-document-outline turns the headings into PDF bookmarks (side panel)
    # 打印失败时才显示浏览器日志；使用文档大纲选项将标题写入 PDF 书签。
    r = subprocess.run([browser, "--headless", "--disable-gpu", "--no-pdf-header-footer",
                        "--generate-pdf-document-outline",
                        f"--print-to-pdf={pdf}", html.as_uri()], capture_output=True, timeout=120)
    if r.returncode != 0 or not pdf.exists():
        raise SystemExit(f"PDF printing failed:\n{r.stdout.decode('utf-8', 'replace')}"
                         f"{r.stderr.decode('utf-8', 'replace')}")


TOC_MARK = "<!-- contents -->"
TOC_CSS = """
.toc { break-after: page; }
.toc h2 { text-align: center; margin-top: 6pt; }
.tl { display: flex; align-items: flex-end; margin: 2pt 0; color: #000; text-decoration: none; }
.tl span:first-child { max-width: 88%; }
.tl .dots { margin-bottom: 4pt !important; }
.tl.l3 { padding-left: 1cm; }
.tl .dots { flex: 1; border-bottom: 0.8pt dotted #000; margin: 0 4pt; }
"""


def headings(md: str) -> list[tuple[int, str]]:
    """(level, text) of every ## and ### heading, in order. / 按文档顺序返回二、三级 Markdown 标题的级别和内容。"""
    return [(len(m.group(1)), m.group(2).strip())
            for m in re.finditer(r"^(#{2,3}) (.+)$", md, flags=re.M)]


def toc_html(heads, pages, title, prefix="h") -> str:
    """Contents list; every entry links to the heading anchor <prefix>-<n> (clickable in the PDF). / 生成可点击的 PDF 目录，每条链接指向对应标题锚点。"""
    rows = "".join(f"<a class='tl l{lvl}' href='#{prefix}-{i}'><span>{html.escape(t)}</span>"
                   f"<span class='dots'></span><span>{pg}</span></a>"
                   for i, ((lvl, t), pg) in enumerate(zip(heads, pages), start=1))
    return f"<div class='toc'><h2>{title}</h2>{rows}</div>"


def anchor_headings(html_text: str, prefix="h", start=1) -> tuple[str, int]:
    """Give every <h2>/<h3> an id <prefix>-<n>, numbered in document order like headings(). / 按 headings() 的文档顺序为二、三级标题设置 ID。"""
    n = start - 1

    def tag(m):
        nonlocal n
        n += 1
        return f"<h{m.group(1)} id='{prefix}-{n}'>"
    return re.sub(r"<h([23])>", tag, html_text), n + 1


def heading_pages(pdf: Path, heads) -> list[int]:
    """Page of each heading: its second occurrence in the PDF text (the first is the contents). / 标题第二次出现在 PDF 中的页码即正文页码，第一次出现在目录。"""
    norm = lambda s: re.sub(r"\s+", "", s)
    doc = fitz.open(pdf)
    texts = [norm(p.get_text()) for p in doc]
    starts, pos = [], 0
    for t in texts:
        starts.append(pos)
        pos += len(t)
    full, pages, cur = "".join(texts), [], 0
    for _, h in heads:
        first = full.find(norm(h), cur)
        hit = full.find(norm(h), first + 1)
        if first < 0 or hit < 0:
            raise SystemExit(f"heading not found in PDF: {h}")
        pages.append(max(i for i, s in enumerate(starts) if s <= hit) + 1)
        cur = first + 1
    doc.close()
    return pages


def build_with_contents(render, heads, pdf: Path, html_path: Path):
    """render(pages) -> html text. Re-render until the contents page numbers are stable. / 反复渲染，直到目录中的页码稳定。"""
    pages = ["–"] * len(heads)
    for _ in range(4):
        html_path.write_text(render(pages), encoding="utf-8")
        print_pdf(html_path, pdf)
        new = heading_pages(pdf, heads)
        if new == pages:
            return
        pages = new
    raise SystemExit("contents page numbers did not settle")


def main():
    md = SRC.read_text(encoding="utf-8")
    heads = headings(md)
    body, _ = anchor_headings(markdown.markdown(md, extensions=["tables", "fenced_code"]))

    def render(pages):
        return (f"<!doctype html><html><head><meta charset='utf-8'><title>Task 1 Report</title>"
                f"<style>{CSS}{TOC_CSS}</style></head><body>"
                f"{body.replace(TOC_MARK, toc_html(heads, pages, 'Contents'))}</body></html>")

    build_with_contents(render, heads, PDF, HTML)
    print("saved", PDF)


if __name__ == "__main__":
    main()
