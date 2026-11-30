"""Render cited physical source lines for the author's manual review.

Run with ``python tools/make_manual_evidence.py``. This standalone reader uses no
project modules, pandas, or numerical conversions of source values. It never
writes to the sample CSV, source files, reports, or existing checking scripts.
Literal text differences are listed as review aids, never as human verdicts.

为作者的人工复核渲染引用的物理来源行。独立读取原始字段文本，不写入样本表、原始数据或查询结果。

Role: support for the manual check of 50 facts (Task 1 requirement). checks.py draws the sample and
writes output/checks/fact_verification_sample.csv; this script turns each of the 50 rows into one
A4 page that shows the graph claim next to the cited source line, so the author can judge it.
Input:  the sample CSV, raw_data/Kelmarsh_SCADA_2021_4456/*.csv, data/manual_signal_component.csv.
Output: output/checks/manual_evidence/fact_01.png ... fact_50.png, manual_evidence.pdf (50 pages)
        and evidence_index.json (file hashes, fields shown, literal differences found).
Why independent of build.py: if the check reused the builder's reader, a bug in that reader would
confirm itself. Here the file is read as bytes, the line is counted physically (comment lines
included) and fields are shown exactly as written, without numeric conversion.
Safety checks: SHA-256 of the sample and of every source file before and after; 50 pages exactly;
any text outside the page stops the script. The "Verdict" box is left empty for the author.
作用：支持 Task 1 要求的 50 条事实人工核对。checks.py 抽样并写出 output/checks/fact_verification_sample.csv；
本脚本把 50 行中的每一行做成一页 A4，把图谱中的事实和被引用的来源行并排显示，供作者判断。
输入：样本 CSV、raw_data/Kelmarsh_SCADA_2021_4456/*.csv、data/manual_signal_component.csv。
输出：output/checks/manual_evidence/ 下的 fact_01.png 至 fact_50.png、manual_evidence.pdf（50 页）和
evidence_index.json（文件哈希、显示的字段、发现的文本差异）。
为什么不依赖 build.py：如果核对时复用建图程序的读取代码，读取代码中的错误会“自己证明自己”。这里按字节
读取文件，按物理行计数（包括注释行），字段按原样显示，不做数值转换。
安全检查：运行前后都计算样本和每个来源文件的 SHA-256；必须恰好 50 页；任何文字超出页面都会停止脚本。
“Verdict” 框留空，由作者填写。
"""

from __future__ import annotations

import csv
import hashlib
import io
import json
import re
import textwrap
from collections import defaultdict
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.backends.backend_pdf import PdfPages
from matplotlib.patches import Rectangle


ROOT = Path(__file__).resolve().parents[1]   # repository root (this script is in tools/) / 从 tools/ 下的当前脚本定位仓库根目录。
SAMPLE = ROOT / "output/checks/fact_verification_sample.csv"
RAW_ROOT = ROOT / "raw_data/Kelmarsh_SCADA_2021_4456"
OUTPUT = ROOT / "output/checks/manual_evidence"
PAGE_W, PAGE_H = 595.276, 841.890  # A4, points / A4 页面尺寸，单位为点。
MARGIN = 38
FONT_SIZE = 10
LEADING = 14
WRAP_WIDTH = 81


# digest: SHA-256 read in 1 MB blocks (the SCADA files are ~180 MB); used to prove the inputs did
# not change while the pages were made.
# digest：按 1 MB 分块计算 SHA-256（SCADA 文件约 180 MB），用于证明制作页面期间输入文件没有变化。
def digest(path: Path) -> str:
    result = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            result.update(block)
    return result.hexdigest()


def source_path(filename: str) -> Path:
    # Only the two explicitly authorized source locations are used. A name with a path part
    # ("../x.csv") or an unknown prefix is refused, so the sample sheet cannot point elsewhere.
    # 仅从明确指定的两个来源目录读取。带路径部分的名称（"../x.csv"）或未知前缀都会被拒绝，
    # 样本表因此无法指向其他文件。
    if Path(filename).name != filename or "/" in filename or "\\" in filename:
        raise ValueError(f"Expected a source basename, received {filename!r}")
    if filename == "manual_signal_component.csv":
        return ROOT / "data" / filename
    if filename.startswith(("Turbine_Data_", "Status_")):
        return RAW_ROOT / filename
    raise ValueError(f"Unrecognized source type: {filename}")


def physical_lines(path: Path, wanted: set[int]) -> dict[int, str]:
    """Count every physical line, including all comments and header lines. / 按物理行计数，包括文件注释和表头。"""
    if not path.is_file():
        return {}
    found = {}
    # Binary iteration counts literal LF-terminated file lines; no CSV rows are
    # skipped and no universal-newline or numeric conversion is performed.
    # 以二进制按 LF 逐行读取，保留所有行及原始数字表示。
    with path.open("rb") as stream:
        for number, raw in enumerate(stream, 1):
            if number in wanted:
                if raw.endswith(b"\n"):
                    raw = raw[:-1]
                    if raw.endswith(b"\r"):
                        raw = raw[:-1]
                found[number] = raw.decode("utf-8", errors="strict")
            if number >= max(wanted):
                break
    return found


def csv_tokens(line: str) -> tuple[list[str], list[str]]:
    """Return decoded strings AND their untouched lexical CSV field tokens.

    csv.reader supplies header names and strings for literal comparisons. The
    small delimiter scanner retains CSV quotes and doubled quotes for display.
    No field is stripped, rounded, parsed as a number, or reformatted.

    返回解码后的字段和原样的 CSV 字段文本，保留引号和转义引号供比对。
    """
    decoded = next(csv.reader([line], strict=True))
    tokens = []
    quoted = False
    start = 0
    offset = 0
    while offset < len(line):
        character = line[offset]
        if character == '"':
            if quoted and offset + 1 < len(line) and line[offset + 1] == '"':
                offset += 2
                continue
            quoted = not quoted
        elif character == "," and not quoted:
            tokens.append(line[start:offset])
            start = offset + 1
        offset += 1
    tokens.append(line[start:])
    if quoted or len(tokens) != len(decoded):
        raise ValueError("Source record is not a complete single physical CSV line")
    return decoded, tokens


# requested_columns("column 1 (Date and time) | column 213 (Rotor speed (RPM))") -> [1, 213].
# Columns are 1-based, as in Excel and in the sample sheet; duplicates are removed in order.
# requested_columns("column 1 (Date and time) | column 213 (Rotor speed (RPM))") -> [1, 213]。
# 列号从 1 开始，与 Excel 和样本表一致；去重并保持顺序。
def requested_columns(description: str) -> list[int]:
    columns = [int(value) for value in re.findall(r"\bcolumn\s+(\d+)\b", description)]
    if not columns or any(column < 1 for column in columns):
        raise ValueError(f"No valid 1-based source columns: {description!r}")
    return list(dict.fromkeys(columns))


def raw_claim(row: dict[str, str], values: list[str], header: list[str]) -> str:
    """Spell the claim using source strings; compare text without a tolerance. / 用来源字段的原始字符串表达图谱事实，并按文本逐字比较。"""
    # The claim is rebuilt from the raw field text in the same wording as checks.py, e.g.
    # "Kelmarsh 6 @ 2021-02-05 08:30:00 Drive train acceleration = 6.24...". If it differs from the
    # sample's graph_claim, the difference is listed for the author; it is not decided here.
    # 用原始字段文本按 checks.py 的措辞重新拼出事实，例如
    # “Kelmarsh 6 @ 2021-02-05 08:30:00 Drive train acceleration = 6.24...”。与样本中的 graph_claim
    # 不同时，把差异列给作者，这里不做判定。
    relationship = row["relationship"]
    filename = row["source_file"]
    if relationship == "MEASURES_ON":
        return f"{values[1]} MEASURES_ON {values[2]}"
    turbine_match = re.search(r"(Kelmarsh_\d+)_", filename)
    if turbine_match is None:
        raise ValueError(f"No turbine identifier in {filename}")
    turbine_id = turbine_match.group(1)
    turbine_name = turbine_id.replace("_", " ")
    if relationship == "HAS_OBSERVATION":
        measurement_columns = [c for c in requested_columns(row["source_columns"]) if c != 1]
        if len(measurement_columns) != 1:
            raise ValueError("Expected one measurement column per observation")
        column = measurement_columns[0] - 1
        name = re.sub(r" \([^)]*\)$", "", header[column])
        return f"{turbine_name} @ {values[0]} {name} = {values[column]}"
    if relationship == "HAS_EVENT":
        return f"{turbine_name} {values[3]} event starting {values[0]}"
    if relationship == "HAS_CODE":
        return (f"event event:{turbine_id}:L{row['source_line']} "
                f"has code {values[4]} '{values[5]}'")
    raise ValueError(f"Unexpected relationship: {relationship}")


# collect_facts(sample rows) -> (facts, sources). For each file, the cited lines plus the header
# line are read in one pass. Header line: 1 in the manual table, 10 in both Kelmarsh exports
# (9 '#' metadata lines come first; checked against the files: Status and Turbine_Data of turbines
# 1 and 6 all have the header on line 10). Fields shown: all columns of the manual table; columns
# 1, 4, 5, 6 (start, status, code, message) of a Status row; the timestamp and the cited signal
# column of a SCADA row. A missing file, line or header is recorded as a lookup issue and the
# page is still drawn, so a problem is visible instead of silently skipped.
# collect_facts(样本行) -> (事实, 来源)。每个文件只读一遍，取出被引用的行和表头行。表头行：人工映射表
# 为第 1 行，两种 Kelmarsh 导出文件都是第 10 行（前面是 9 行 '#' 元数据；已对照文件核实，风机 1 和 6 的
# Status 与 Turbine_Data 表头都在第 10 行）。显示的字段：人工映射表显示全部列；Status 行显示第 1、4、5、6 列
# （开始时间、状态、代码、消息）；SCADA 行显示时间戳和被引用的信号列。文件、行或表头缺失时记为查找问题，
# 页面照样生成，问题因此清楚可见，而不是被静默跳过。
def collect_facts(rows: list[dict[str, str]]) -> tuple[list[dict], dict]:
    wanted_by_file = defaultdict(set)
    for row in rows:
        number = int(row["source_line"])
        if number < 1:
            raise ValueError("source_line must be a 1-based physical line number")
        wanted_by_file[row["source_file"]].update({number, 1, 10})
    sources = {}
    for filename, wanted in wanted_by_file.items():
        path = source_path(filename)
        sources[filename] = {
            "path": path.relative_to(ROOT).as_posix(),
            "sha256": digest(path) if path.is_file() else None,
            "lines": physical_lines(path, wanted),
        }

    facts = []
    for index, row in enumerate(rows, 1):
        filename = row["source_file"]
        source = sources[filename]
        number = int(row["source_line"])
        manual = filename == "manual_signal_component.csv"
        header_line = 1 if manual else 10
        original = source["lines"].get(number)
        header_text = source["lines"].get(header_line)
        fact = {
            "index": index,
            "relationship": row["relationship"],
            "graph_claim": row["graph_claim"],
            "source_path": source["path"],
            "source_line": number,
            "header_line": header_line,
            "header_text": header_text,
            "raw_line": original,
            "raw_line_excerpt": original[:200] if original is not None else None,
            "fields": [],
            "source_lookup_issues": [],
            "literal_text_differences": [],
            "show_full_record": manual,
            "image": f"fact_{index:02d}.png",
        }
        if original is None:
            fact["source_lookup_issues"].append("Cited physical source line was not found")
        if header_text is None:
            fact["source_lookup_issues"].append("Source header line was not found")
        if fact["source_lookup_issues"]:
            facts.append(fact)
            continue
        if filename.startswith("Turbine_Data_") and not header_text.startswith("# Date and time"):
            fact["source_lookup_issues"].append("Line 10 does not start with '# Date and time'")
            facts.append(fact)
            continue
        header, _ = csv_tokens(header_text.removeprefix("\ufeff"))
        values, tokens = csv_tokens(original)
        if manual:
            selected = list(range(1, len(header) + 1))
        elif filename.startswith("Status_"):
            selected = [1, 4, 5, 6]
        else:
            selected = list(dict.fromkeys([1, *requested_columns(row["source_columns"])]))
        if len(header) != len(values) or max(selected) > min(len(header), len(values)):
            fact["source_lookup_issues"].append(
                f"Header has {len(header)} fields; source line has {len(values)} fields"
            )
            facts.append(fact)
            continue
        fact["fields"] = [
            {"column": column, "header": header[column - 1],
             "raw_text": tokens[column - 1], "decoded_text": values[column - 1]}
            for column in selected
        ]
        from_source = raw_claim(row, values, header)
        fact["claim_using_source_text"] = from_source
        if from_source != row["graph_claim"]:
            fact["literal_text_differences"].append({
                "location": "graph_claim",
                "sample_text": row["graph_claim"],
                "source_text": from_source,
            })
        columns = requested_columns(row["source_columns"])
        cited_values = " | ".join(values[column - 1] for column in columns)
        if cited_values != row["source_values"]:
            fact["literal_text_differences"].append({
                "location": "source_values",
                "sample_text": row["source_values"],
                "source_text": cited_values,
            })
        facts.append(fact)
    return facts, sources


# wrapped: breaks long lines for display only and checks that joining the pieces gives back exactly
# the original characters (no space is dropped, no character changed).
# wrapped：只为显示而折行，并检查把各段拼回后与原字符完全相同（不丢空格，不改字符）。
def wrapped(text: str) -> list[str]:
    wrapper = textwrap.TextWrapper(
        width=WRAP_WIDTH, expand_tabs=False, replace_whitespace=False,
        drop_whitespace=False, break_long_words=True, break_on_hyphens=False,
    )
    lines = []
    for physical in text.split("\n"):
        pieces = wrapper.wrap(physical) or [""]
        if "".join(pieces) != physical:
            raise ValueError("Display wrapping changed source characters")
        lines.extend(pieces)
    return lines


# draw_fact: one A4 page (595 x 842 pt) drawn with matplotlib in a monospaced font: claim, file and
# line, the cited fields in a framed box as "[column] header -> raw text", the full row for the
# manual table, the first 200 characters of the raw line, and an empty verdict box at the bottom.
# draw_fact：用 matplotlib 以等宽字体画一页 A4（595 × 842 点）：事实、文件和行号、带框的引用字段
# （“[列号] 表头 -> 原文”）、人工映射表的整行、原始行的前 200 个字符，以及底部留空的判定框。
def draw_fact(fact: dict):
    fig = plt.figure(figsize=(PAGE_W / 72, PAGE_H / 72), facecolor="white")
    ax = fig.add_axes([0, 0, 1, 1])
    ax.set_xlim(0, PAGE_W)
    ax.set_ylim(PAGE_H, 0)
    ax.set_axis_off()
    texts = []

    def text_block(text, y, *, x=MARGIN, bold=False, size=FONT_SIZE):
        for line in wrapped(text):
            artist = ax.text(x, y, line, fontsize=size, family="DejaVu Sans Mono",
                             weight="bold" if bold else "normal", color="black",
                             ha="left", va="top", parse_math=False)
            texts.append(artist)
            y += LEADING
        return y

    y = text_block(f"{fact['index']:02d} / 50  {fact['relationship']}", 34, bold=True, size=14)
    y += 16
    y = text_block("GRAPH CLAIM", y, bold=True)
    y = text_block(fact["graph_claim"], y + 4)
    y += 14
    y = text_block("SOURCE FILE + PHYSICAL LINE", y, bold=True)
    y = text_block(fact["source_path"], y + 4)
    y = text_block(f"Source line: {fact['source_line']} (1-based); header line: {fact['header_line']}", y)
    y += 14

    y = text_block("SOURCE FIELDS (verbatim CSV tokens)", y, bold=True)
    box_top = y + 4
    y = box_top + 12
    for field in fact["fields"]:
        y = text_block(f"[{field['column']}] {field['header']} \u2192 {field['raw_text']}", y, x=MARGIN + 10)
        y += 7
    for issue in fact["source_lookup_issues"]:
        y = text_block(f"SOURCE LOOKUP ISSUE: {issue}", y, x=MARGIN + 10)
    box_bottom = y + 5
    ax.add_patch(Rectangle((MARGIN, box_top), PAGE_W - 2 * MARGIN,
                           box_bottom - box_top, fill=False, linewidth=2.5,
                           edgecolor="black"))
    y = box_bottom + 18

    if fact["show_full_record"]:
        y = text_block("COMPLETE HEADER (verbatim)", y, bold=True)
        y = text_block(fact["header_text"] or "[header not found]", y + 4)
        y += 10
        y = text_block("COMPLETE SOURCE ROW (verbatim)", y, bold=True)
        y = text_block(fact["raw_line"] or "[source line not found]", y + 4)
        y += 14

    y = text_block("RAW LINE: FIRST 200 CHARACTERS (verbatim)", y, bold=True)
    y = text_block(fact["raw_line_excerpt"] or "[source line not found]", y + 4)
    verdict_top = PAGE_H - 99
    if y > verdict_top - 20:
        plt.close(fig)
        raise ValueError(f"Evidence page {fact['index']} exceeds the page's text area")
    ax.add_patch(Rectangle((MARGIN, verdict_top), PAGE_W - 2 * MARGIN,
                           53, fill=False, linewidth=1.6, edgecolor="black"))
    text_block("Verdict (by Wu Haoyang): ______", verdict_top + 18, x=MARGIN + 12)
    text_block(fact["image"], PAGE_H - 28, size=8)

    # Check every rendered line before saving, including long field values.
    # 保存前检查每一行的渲染效果，包括很长的字段值。
    fig.canvas.draw()
    renderer = fig.canvas.get_renderer()
    bounds = fig.bbox
    for artist in texts:
        extent = artist.get_window_extent(renderer=renderer)
        if (extent.x0 < 0 or extent.x1 > bounds.width - 8
                or extent.y0 < 0 or extent.y1 > bounds.height):
            plt.close(fig)
            raise ValueError(f"Text outside image boundaries on fact {fact['index']}")
    return fig


def main() -> None:
    # Exactly 50 rows are expected (SAMPLE_SIZE in checks.py); utf-8-sig removes the BOM that
    # checks.py writes for Excel.
    # 期望恰好 50 行（checks.py 中的 SAMPLE_SIZE）；utf-8-sig 去掉 checks.py 为 Excel 写入的 BOM。
    sample_bytes = SAMPLE.read_bytes()
    sample_hash = hashlib.sha256(sample_bytes).hexdigest()
    with io.StringIO(sample_bytes.decode("utf-8-sig"), newline="") as stream:
        rows = list(csv.DictReader(stream))
    if len(rows) != 50:
        raise ValueError(f"Expected 50 sample rows, received {len(rows)}")
    facts, sources = collect_facts(rows)
    OUTPUT.mkdir(parents=True, exist_ok=True)
    pdf_path = OUTPUT / "manual_evidence.pdf"
    plt.rcParams.update({"pdf.fonttype": 42, "text.usetex": False})
    with PdfPages(pdf_path, metadata={
        "Title": "Kelmarsh Task 1 - Source-line evidence for manual review",
        "Subject": "50 cited source lines; verdicts are left blank for Wu Haoyang",
        "Creator": "make_manual_evidence.py (standalone source reader)",
    }) as pdf:
        for fact in facts:
            fig = draw_fact(fact)
            fig.savefig(OUTPUT / fact["image"], dpi=180, facecolor="white")
            pdf.savefig(fig, facecolor="white")
            plt.close(fig)
            print(f"Rendered {fact['image']}", flush=True)
        if pdf.get_pagecount() != 50:
            raise RuntimeError("Combined PDF does not contain 50 evidence pages")
    if digest(SAMPLE) != sample_hash:
        raise RuntimeError("Sample CSV changed during evidence preparation")
    for source in sources.values():
        if source["sha256"] is not None and digest(ROOT / source["path"]) != source["sha256"]:
            raise RuntimeError(f"Source file changed: {source['path']}")
    issues = [
        {"index": fact["index"], "source_path": fact["source_path"],
         "source_line": fact["source_line"],
         "source_lookup_issues": fact["source_lookup_issues"],
         "literal_text_differences": fact["literal_text_differences"]}
        for fact in facts
        if fact["source_lookup_issues"] or fact["literal_text_differences"]
    ]
    manifest = {
        "sample_path": SAMPLE.relative_to(ROOT).as_posix(),
        "sample_sha256": sample_hash,
        "image_count": len(facts),
        "pdf_pages": 50,
        "comparison": "Literal string comparison only; no human verdicts assigned",
        "source_files": [{k: v for k, v in source.items() if k != "lines"}
                         for source in sources.values()],
        "issues_for_author_review": issues,
        "facts": facts,
    }
    (OUTPUT / "evidence_index.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(json.dumps({"images": len(facts), "pdf_pages": 50,
                      "output": str(OUTPUT), "issues_for_author_review": issues},
                     ensure_ascii=True, indent=2))


if __name__ == "__main__":
    main()
