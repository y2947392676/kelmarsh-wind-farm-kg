"""Render TASK1_REPORT.md to TASK1_REPORT.pdf (A4, black and white, 11 pt) via headless Edge/Chrome.

Usage:  python tools/make_pdf.py
(The side-by-side English | Chinese version is made by make_bilingual_pdf.py.)

通过无界面的 Edge 或 Chrome 将 Markdown 输出为 A4 黑白 PDF；并排双语版由单独脚本生成。

Steps: Markdown -> HTML (python-markdown with tables and code blocks) -> add heading anchors and a
contents list -> print with the browser's own PDF engine -> read the PDF back with PyMuPDF to find
the page of each heading -> write those page numbers into the contents -> print again, until the
numbers no longer change. Why a browser: it supports @page margins, page counters and
"page-break-after: avoid", needs no LaTeX installation, and Edge is present on every Windows PC.
Input: TASK1_REPORT.md and the PNG files it references (figures/). Output: TASK1_REPORT.pdf; the
intermediate TASK1_REPORT.html is ignored by git.
步骤：Markdown -> HTML（python-markdown，启用表格和代码块）-> 加标题锚点和目录 -> 用浏览器自带的 PDF
引擎打印 -> 用 PyMuPDF 读回 PDF，找出每个标题所在页 -> 把页码写进目录 -> 再打印，直到页码不再变化。
为什么用浏览器：它支持 @page 页边距、页码计数器和 “page-break-after: avoid”，不需要安装 LaTeX，
而且每台 Windows 电脑都有 Edge。输入：TASK1_REPORT.md 及其引用的 PNG（figures/）。输出：
TASK1_REPORT.pdf；中间文件 TASK1_REPORT.html 不进版本库。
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


# print_pdf(html file, pdf file): finds Edge (or Chrome) at the usual install paths or on PATH and
# prints the HTML with --print-to-pdf. No browser found -> StopIteration from next(); a failed print
# (non-zero exit or no file) stops the script and shows the browser's output. Timeout 120 s.
# print_pdf(HTML 文件, PDF 文件)：在常见安装路径或 PATH 中找 Edge（或 Chrome），用 --print-to-pdf 打印。
# 找不到浏览器时 next() 抛出 StopIteration；打印失败（退出码非 0 或没有生成文件）时停止脚本并显示浏览器
# 输出。超时 120 秒。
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


# The report marks where the contents list goes with this HTML comment; it is invisible in a
# Markdown viewer and replaced by the generated list in the PDF.
# 报告用这个 HTML 注释标出目录位置；在 Markdown 预览中不可见，在 PDF 中被替换为生成的目录。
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
    # Whitespace is removed on both sides because the PDF text breaks lines inside long headings.
    # Search goes forward from the previous heading, so two headings with the same words cannot be
    # confused. A heading that is not found stops the build instead of printing a wrong page number.
    # 两边都去掉空白，因为 PDF 文本会在长标题中间换行。从上一个标题的位置往后查找，因此措辞相同的
    # 两个标题不会混淆。找不到标题时停止构建，而不是印出错误的页码。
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
    # Why a loop: writing page numbers into the contents can change the length of the contents and
    # move later headings to another page. It normally settles after 2 rounds; 4 rounds without a
    # stable result stops the script.
    # 为什么要循环：把页码写进目录可能改变目录长度，从而把后面的标题推到另一页。通常两轮就稳定；
    # 四轮仍不稳定则停止脚本。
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
