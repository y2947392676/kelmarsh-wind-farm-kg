"""Capture the real Excel window for 50 source-line references, read-only.

Requires Windows, Microsoft Excel, pywin32, Pillow, and PyMuPDF. Run:
    python tools/capture_excel_evidence.py
    python tools/capture_excel_evidence.py --review-groups

Only Excel view settings and in-memory column widths are changed. Every source
is opened once with ReadOnly=True and closed with SaveChanges=False. No cells,
formats, human verdicts, reports, or source files are written. The Excel pixels
are copied unchanged; metadata is appended below the captured window.

从只读 Excel 窗口截取 50 处来源行证据。需要 Windows、Microsoft Excel、pywin32、Pillow 和 PyMuPDF。

Role: the second form of evidence for the manual check of 50 facts. make_manual_evidence.py draws
the cited text; this script shows the same cell in Microsoft Excel itself, the tool a reviewer
would use to open the CSV. For each sample row it opens the source CSV read-only, freezes the
header rows and column A, scrolls so the cited line and column are the first visible ones, takes a
screenshot of the Excel window and appends a white caption strip (claim, file, line, active cell).
Input:  output/checks/fact_verification_sample.csv and the raw CSV files.
Output: output/checks/manual_evidence/fact_NN.png (50), manual_evidence.pdf and a JSON manifest;
        the earlier text-rendered version is archived once in rendered_text_version/.
How nothing is changed: workbooks are opened with ReadOnly=True and closed with SaveChanges=False;
a watcher thread answers Excel dialogs with the non-saving choice; SHA-256 hashes of the sample,
the scripts, the reports and all raw files are compared before and after the run.
Example (sample row from the CSV): Turbine_Data_Kelmarsh_6_..._233.csv, line 35267, columns 1 and
213 (Rotor speed) -> Excel shows row 35267 under the frozen header with cell HE35267 selected
(9.643601551651956 RPM at 2021-09-02 20:00:00).
作用：50 条事实人工核对的第二种证据。make_manual_evidence.py 画出被引用的文本；本脚本在 Microsoft Excel
中显示同一个单元格，也就是审阅者打开 CSV 时会用的工具。对每个样本行：以只读方式打开来源 CSV，冻结表头行
和 A 列，滚动到被引用的行和列成为第一个可见行列，截取 Excel 窗口，并在下方追加白色说明条（事实、文件、
行号、活动单元格）。
输入：output/checks/fact_verification_sample.csv 和原始 CSV 文件。
输出：output/checks/manual_evidence/fact_NN.png（50 张）、manual_evidence.pdf 和 JSON 清单；
      之前的文本渲染版本会先归档到 rendered_text_version/（只归档一次）。
如何保证不改动任何文件：工作簿以 ReadOnly=True 打开，以 SaveChanges=False 关闭；一个监视线程在 Excel
弹窗中选择“不保存”；运行前后比较样本、脚本、报告和全部原始文件的 SHA-256。
示例（取自样本 CSV 的一行）：Turbine_Data_Kelmarsh_6_..._233.csv 第 35267 行，第 1 列和第 213 列（转子转速）
-> Excel 在冻结的表头下显示第 35267 行，并选中 HE35267 单元格（2021-09-02 20:00:00 的 9.643601551651956 RPM）。
"""

from __future__ import annotations

import argparse
import csv
import ctypes
import hashlib
import io
import json
import re
import threading
import time
import uuid
from collections import defaultdict
from ctypes import wintypes
from datetime import datetime, timezone
from pathlib import Path

# Establish physical-pixel coordinates before importing GUI libraries.
# 在导入界面库之前启用物理像素坐标。
ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))

import fitz
import pythoncom
import win32com.client
import win32con
import win32gui
import win32process
from PIL import Image, ImageDraw, ImageFont, ImageGrab


ROOT = Path(__file__).resolve().parents[1]   # repository root (this script is in tools/) / 从 tools/ 下的当前脚本定位仓库根目录。
SAMPLE = ROOT / "output/checks/fact_verification_sample.csv"
RAW = ROOT / "raw_data/Kelmarsh_SCADA_2021_4456"
OUTPUT = ROOT / "output/checks/manual_evidence"
QA = ROOT / "tmp/excel_evidence_qa"
FONT_PATH = Path("C:/Windows/Fonts/consola.ttf")
XL_MAXIMIZED = -4137
RUN_ID = uuid.uuid4().hex[:12]


def sha256(path: Path) -> str:
    hasher = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            hasher.update(block)
    return hasher.hexdigest()


def json_write(path: Path, data) -> None:
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2, default=str) + "\n",
                    encoding="utf-8")


def source_path(name: str) -> Path:
    if "/" in name or "\\" in name or Path(name).name != name:
        raise ValueError(f"Expected a source basename: {name!r}")
    if name == "manual_signal_component.csv":
        return ROOT / "data" / name
    if name.startswith(("Turbine_Data_", "Status_")):
        return RAW / name
    raise ValueError(f"Unrecognized source: {name}")


def columns(description: str) -> list[int]:
    result = [int(value) for value in re.findall(r"\bcolumn\s+(\d+)\b", description)]
    if not result or min(result) < 1:
        raise ValueError(f"No valid column references: {description!r}")
    return list(dict.fromkeys(result))


def column_letter(number: int) -> str:
    if number < 1:
        raise ValueError("Excel columns start at 1")
    result = ""
    while number:
        number, remainder = divmod(number - 1, 26)
        result = chr(65 + remainder) + result
    return result


# read_original_lines: physical lines read as bytes (comment lines count), so line N here is row N
# in Excel. A cited line that does not exist stops the run.
# read_original_lines：按字节读取物理行（注释行也计数），因此这里的第 N 行就是 Excel 中的第 N 行。
# 被引用的行不存在时停止运行。
def read_original_lines(path: Path, wanted: set[int]) -> dict[int, str]:
    found = {}
    with path.open("rb") as stream:
        for number, raw in enumerate(stream, 1):
            if number in wanted:
                found[number] = raw.removesuffix(b"\n").removesuffix(b"\r").decode("utf-8-sig")
            if number >= max(wanted):
                break
    if wanted - found.keys():
        raise ValueError(f"Source lines not found in {path.name}: {wanted - found.keys()}")
    return found


# protected_snapshot -> {relative path: SHA-256} of every file the run must not change; compared
# again at the end and saved in the manifest.
# protected_snapshot -> 本次运行不得改动的每个文件的 {相对路径: SHA-256}；结束时再次比较并写入清单。
def protected_snapshot() -> dict[str, str]:
    paths = {SAMPLE, ROOT / "build.py", ROOT / "checks.py", ROOT / "queries.py",
             ROOT / "README.md", ROOT / "TASK1_REPORT.md", ROOT / "TASK1_REPORT_ZH.md",
             ROOT / "TASK1_REPORT.pdf", ROOT / "TASK1_REPORT_EN_ZH.pdf",
             ROOT / "tools" / "make_pdf.py", ROOT / "tools" / "make_bilingual_pdf.py"}
    for directory in (ROOT / "raw_data", ROOT / "data"):
        paths.update(path for path in directory.rglob("*") if path.is_file())
    return {path.relative_to(ROOT).as_posix(): sha256(path) for path in sorted(paths)}


# preserve_rendered_text_version: before the screenshots replace fact_NN.png, the 50 text-rendered
# pages, their PDF and index are moved (file by file, never overwriting) to rendered_text_version/.
# If the archive already exists and is complete, it is kept and only its hashes are returned.
# preserve_rendered_text_version：截图覆盖 fact_NN.png 之前，把 50 张文本渲染页及其 PDF 和索引逐个移动到
# rendered_text_version/（从不覆盖）。归档已存在且完整时保留原样，只返回其哈希。
def preserve_rendered_text_version() -> dict[str, str]:
    archive = OUTPUT / "rendered_text_version"
    if archive.exists():
        if not (archive / "manual_evidence.pdf").is_file():
            raise RuntimeError("Existing rendered_text_version is incomplete; refusing to overwrite it")
        return {p.name: sha256(p) for p in archive.iterdir() if p.is_file()}
    previous = [OUTPUT / f"fact_{number:02d}.png" for number in range(1, 51)]
    previous += [OUTPUT / "manual_evidence.pdf", OUTPUT / "evidence_index.json"]
    if not all(path.is_file() for path in previous):
        raise RuntimeError("Expected all 50 old images, PDF, and evidence index before archiving")
    hashes = {path.name: sha256(path) for path in previous}
    # Check both resolved targets before moving any file. No directory is moved
    # recursively, and no existing archive file is overwritten or deleted.
    # 移动文件前解析并检查两个目标路径；保留现有档案文件，且逐个移动文件。
    for path in previous:
        if path.resolve().parent != OUTPUT.resolve():
            raise RuntimeError("Evidence source is outside the output directory")
        if (archive / path.name).resolve().parent != archive.resolve():
            raise RuntimeError("Evidence archive target is outside the archive directory")
    archive.mkdir()
    for path in previous:
        path.rename(archive / path.name)
    return hashes


class CancelExcelDialogs:
    """Watch only this Excel process and choose non-saving dialog actions. / 仅监视当前 Excel 进程，并在弹窗中选择避免保存的操作。"""

    def __init__(self, pid: int):
        self.pid = pid
        self.events = []
        self.stop = threading.Event()
        self.thread = threading.Thread(target=self.watch, daemon=True)
        self.handled = set()

    def watch(self):
        while not self.stop.wait(0.15):
            candidates = []

            def visitor(hwnd, _):
                if not win32gui.IsWindowVisible(hwnd):
                    return
                if win32process.GetWindowThreadProcessId(hwnd)[1] != self.pid:
                    return
                kind = win32gui.GetClassName(hwnd)
                if kind == "#32770" or kind.startswith("bosa_sdm_"):
                    candidates.append(hwnd)

            try:
                win32gui.EnumWindows(visitor, None)
                for hwnd in candidates:
                    signature = (hwnd, win32gui.GetWindowText(hwnd))
                    if signature in self.handled:
                        continue
                    controls = []

                    def child_visitor(child, _):
                        controls.append((child, win32gui.GetClassName(child),
                                         win32gui.GetWindowText(child)))

                    win32gui.EnumChildWindows(hwnd, child_visitor, None)
                    buttons = [(child, text) for child, kind, text in controls
                               if kind.lower() == "button" and win32gui.IsWindowEnabled(child)]
                    selected = None
                    for terms in (("不保存", "don't save", "do not save"), ("取消", "cancel")):
                        selected = next(((child, text) for child, text in buttons
                                         if any(term in text.lower().replace("&", "") for term in terms)), None)
                        if selected:
                            break
                    event = {"time_utc": datetime.now(timezone.utc).isoformat(),
                             "title": signature[1], "controls": [text for _, _, text in controls if text]}
                    if selected:
                        child, text = selected
                        event["action"] = f"Clicked non-saving button: {text}"
                        win32gui.PostMessage(child, win32con.BM_CLICK, 0, 0)
                    else:
                        event["action"] = "Sent Escape (cancel); no save/OK action used"
                        win32gui.PostMessage(hwnd, win32con.WM_KEYDOWN, win32con.VK_ESCAPE, 0)
                        win32gui.PostMessage(hwnd, win32con.WM_KEYUP, win32con.VK_ESCAPE, 0)
                    self.events.append(event)
                    self.handled.add(signature)
                    print("DIALOG_CANCELLED " + json.dumps(event, ensure_ascii=True), flush=True)
            except win32gui.error:
                # A dialog can disappear between enumeration and inspection.
                # 枚举后弹窗可能已关闭。
                continue


def foreground(hwnd: int) -> None:
    win32gui.ShowWindow(hwnd, win32con.SW_MAXIMIZE)
    if win32gui.GetForegroundWindow() != hwnd:
        win32com.client.Dispatch("WScript.Shell").SendKeys("%")
        win32gui.SetForegroundWindow(hwnd)
    if win32gui.GetForegroundWindow() != hwnd:
        raise RuntimeError("Excel is not foreground; refusing to capture another application")


def window_bbox(hwnd: int) -> tuple[int, int, int, int]:
    bounds = wintypes.RECT()
    status = ctypes.windll.dwmapi.DwmGetWindowAttribute(
        hwnd, 9, ctypes.byref(bounds), ctypes.sizeof(bounds)
    )
    rect = (bounds.left, bounds.top, bounds.right, bounds.bottom) if status == 0 else win32gui.GetWindowRect(hwnd)
    user32 = ctypes.windll.user32
    left, top = user32.GetSystemMetrics(76), user32.GetSystemMetrics(77)
    right, bottom = left + user32.GetSystemMetrics(78), top + user32.GetSystemMetrics(79)
    return max(left, rect[0]), max(top, rect[1]), min(right, rect[2]), min(bottom, rect[3])


def wrapped_pixels(text: str, font, maximum_width: int) -> list[str]:
    result = []
    line = ""
    for character in text:
        if font.getlength(line + character) > maximum_width:
            result.append(line)
            line = character
        else:
            line += character
    result.append(line)
    if "".join(result) != text:
        raise RuntimeError("Caption wrapping changed its text")
    return result


# append_caption: the screenshot pixels are pasted unchanged; the caption is drawn only in the new
# strip below, so the Excel image itself is never edited. The caption states who automated the
# capture and that the verdict belongs to the author.
# append_caption：截图像素原样粘贴；说明文字只画在下方新增的白条中，Excel 图像本身从不修改。
# 说明条写明截图由谁自动完成，以及判定由作者本人做出。
def append_caption(screenshot: Image.Image, index: int, row: dict, active: str) -> tuple[Image.Image, int]:
    font = ImageFont.truetype(str(FONT_PATH), 23)
    entries = [
        f"{index:02d}/50 | {row['relationship']} | Active cell: {active}",
        f"graph_claim: {row['graph_claim']}",
        f"source_file: {row['source_file']}",
        f"source_line: {row['source_line']} (1-based physical file line)",
        "Real Excel screen capture automated by ChatGPT/Codex; manual verdict by Wu Haoyang.",
    ]
    lines = [line for entry in entries for line in wrapped_pixels(entry, font, screenshot.width - 48)]
    line_height = 32
    footer_height = len(lines) * line_height + 34
    combined = Image.new("RGB", (screenshot.width, screenshot.height + footer_height), "white")
    combined.paste(screenshot, (0, 0))  # This region is never annotated or repainted. / 截图的这部分保持原始像素。
    draw = ImageDraw.Draw(combined)
    for number, line in enumerate(lines):
        draw.text((24, screenshot.height + 15 + number * line_height), line, fill="black", font=font)
    return combined, footer_height


def setup_view(app, workbook, manual: bool):
    workbook.Activate()
    sheet = workbook.Worksheets(1)
    sheet.Activate()
    window = app.ActiveWindow
    app.DisplayFormulaBar = True
    app.FormulaBarHeight = 3
    window.WindowState = XL_MAXIMIZED
    window.Zoom = 100
    window.ScrollRow = 1
    window.ScrollColumn = 1
    window.FreezePanes = False
    window.SplitRow = 0
    window.SplitColumn = 0
    # Goto(..., Scroll=True) would move B11 to the viewport's top left and
    # freeze rows 11-20 / column B instead of source rows 1-10 / column A.
    # Scroll=True 会把 B11 滚到视口左上角，从而冻结错误的行列。
    app.Goto(sheet.Range("B2" if manual else "B11"), False)
    window.ScrollRow = 1
    window.ScrollColumn = 1
    window.SplitRow = 1 if manual else 10
    window.SplitColumn = 1
    window.FreezePanes = True
    sheet.Columns(1).ColumnWidth = 28
    if manual:
        # Keep the complete B/C/E selection inside the grid even when an Excel
        # add-in task pane is visible; long justification text is in the formula bar.
        # 即使 Excel 显示加载项窗格，也让 B、C、E 列的选区完整可见；长说明显示在编辑栏。
        widths = {2: 50, 3: 35, 4: 20, 5: 22}
    elif workbook.Name.startswith("Status_"):
        widths = {2: 27, 3: 16, 4: 23, 5: 13, 6: 67}
    else:
        widths = {}
    for column, width in widths.items():
        sheet.Columns(column).ColumnWidth = width
    return sheet, window


def position_fact(app, sheet, window, row: dict) -> tuple[list[int], int, str]:
    number = int(row["source_line"])
    relationship = row["relationship"]
    if relationship == "HAS_OBSERVATION":
        selected = [value for value in columns(row["source_columns"]) if value != 1]
        if len(selected) != 1:
            raise ValueError("Expected one selected observation cell")
        active_column = selected[0]
        sheet.Columns(active_column).ColumnWidth = 55
    elif relationship == "HAS_EVENT":
        selected, active_column = [1, 4], 1
    elif relationship == "HAS_CODE":
        selected, active_column = [5, 6], 6
    elif relationship == "MEASURES_ON":
        selected, active_column = [2, 3, 5], 5
    else:
        raise ValueError(f"Unknown relationship: {relationship}")
    active = f"{column_letter(active_column)}{number}"
    app.Goto(sheet.Range(active), True)
    addresses = ",".join(f"{column_letter(column)}{number}" for column in selected)
    sheet.Range(addresses).Select()
    sheet.Range(active).Activate()
    # Both non-frozen panes start on the cited physical source line. Column A
    # stays visible; the selected measurement is the first scrolling column.
    # 两个滚动窗格从引用的实际来源行开始；A 列保持可见，选中的测量列是首个滚动列。
    window.ScrollRow = number
    window.ScrollColumn = max(2, active_column) if relationship == "HAS_OBSERVATION" else 2
    if not window.FreezePanes or int(window.SplitColumn) != 1:
        raise RuntimeError("The first column is not frozen")
    expected_split = 1 if relationship == "MEASURES_ON" else 10
    if int(window.SplitRow) != expected_split:
        raise RuntimeError("Header freeze boundary changed")
    frozen = window.Panes(1).VisibleRange
    if int(frozen.Row) != 1 or int(frozen.Column) != 1:
        raise RuntimeError("Frozen source area does not start at A1")
    return selected, active_column, active


def record_capture(app, sheet, window, index, row, source_lines):
    selected, active_column, active = position_fact(app, sheet, window, row)
    hwnd = int(app.Hwnd)
    foreground(hwnd)
    app.ScreenUpdating = True
    pythoncom.PumpWaitingMessages()
    time.sleep(1.15)
    if win32gui.GetForegroundWindow() != hwnd:
        raise RuntimeError(f"Excel lost foreground before fact {index:02d}")
    title = win32gui.GetWindowText(hwnd)
    if row["source_file"].lower() not in title.lower():
        raise RuntimeError(f"Wrong Excel title for fact {index}: {title}")
    bbox = window_bbox(hwnd)
    screenshot = ImageGrab.grab(bbox=bbox, all_screens=True).convert("RGB")
    if screenshot.width < 1000 or screenshot.height < 650:
        raise RuntimeError("Excel capture is too small to read")
    pixels_hash = hashlib.sha256(screenshot.tobytes()).hexdigest()
    combined, footer_height = append_caption(screenshot, index, row, active)
    path = OUTPUT / f"fact_{index:02d}.png"
    combined.save(path)
    # Verify that the saved screenshot region is pixel-for-pixel unchanged.
    # 逐像素核对截图区域与原始内容一致。
    with Image.open(path) as saved:
        original_region = saved.crop((0, 0, screenshot.width, screenshot.height)).convert("RGB")
        if hashlib.sha256(original_region.tobytes()).hexdigest() != pixels_hash:
            raise RuntimeError("Captured Excel pixels were altered")
    header_number = 1 if row["relationship"] == "MEASURES_ON" else 10
    headers = next(csv.reader([source_lines[header_number]]))
    source_values = next(csv.reader([source_lines[int(row["source_line"])]]))
    visible_ranges = [str(window.Panes(number).VisibleRange.Address)
                      for number in range(1, int(window.Panes.Count) + 1)]
    readings = []
    issues = []
    context_columns = list(dict.fromkeys([1, *selected]))
    for column in context_columns:
        cell = sheet.Cells(int(row["source_line"]), column)
        excel_header = str(sheet.Cells(header_number, column).Value2 or "")
        excel_value = cell.Value2
        reading = {"column": column, "address": f"{column_letter(column)}{row['source_line']}",
                   "source_header": headers[column - 1], "excel_header": excel_header,
                   "source_text": source_values[column - 1], "excel_value": excel_value,
                   "excel_cell_text": str(cell.Text), "excel_formula_value": cell.Formula}
        readings.append(reading)
        if excel_header != headers[column - 1]:
            issues.append(f"Column {column}: Excel header differs from UTF-8 source text")
        if isinstance(excel_value, str) and excel_value != source_values[column - 1]:
            issues.append(f"Column {column}: Excel imported text differs from UTF-8 source text")
        if str(cell.Text).strip() and set(str(cell.Text).strip()) == {"#"}:
            issues.append(f"Column {column}: displayed value is hashes")
    return {"index": index, "relationship": row["relationship"], "graph_claim": row["graph_claim"],
            "source_file": row["source_file"], "source_line": int(row["source_line"]),
            "image": path.name, "selected_columns": selected, "active_cell": active,
            "selection": str(app.Selection.Address), "window_title": title,
            "window_hwnd": hwnd, "capture_bbox": bbox, "capture_size": screenshot.size,
            "caption_height": footer_height, "unmodified_capture_pixels_sha256": pixels_hash,
            "captured_at_utc": datetime.now(timezone.utc).isoformat(),
            "freeze_rows": int(window.SplitRow), "freeze_columns": int(window.SplitColumn),
            "scroll_row": int(window.ScrollRow), "scroll_column": int(window.ScrollColumn),
            "visible_panes": visible_ranges, "cell_readings": readings, "display_issues": issues}


# review_gate (option --review-groups): after the first capture from each file the run pauses until
# a resume_<run>_<n>.json file says "continue" (15-minute limit), so the view can be checked by eye
# before the remaining pages of that file are taken.
# review_gate（选项 --review-groups）：每个文件截完第一张后暂停，直到 resume_<run>_<n>.json 写明 "continue"
# （限时 15 分钟），可以先目视检查视图，再截该文件的其余页面。
def review_gate(index: int):
    path = QA / f"resume_{RUN_ID}_{index:02d}.json"
    print("REVIEW_GATE " + json.dumps({"index": index, "resume_file": str(path)}, ensure_ascii=True), flush=True)
    deadline = time.monotonic() + 900
    while time.monotonic() < deadline:
        if path.is_file():
            action = json.loads(path.read_text(encoding="utf-8-sig"))
            if action.get("action") == "continue":
                return
            raise RuntimeError("Review gate did not authorize continuation")
        pythoncom.PumpWaitingMessages()
        time.sleep(0.3)
    raise TimeoutError("Local visual review gate expired; no source will be saved")


def assemble_pdf():
    pdf = fitz.open()
    for index in range(1, 51):
        path = OUTPUT / f"fact_{index:02d}.png"
        with Image.open(path) as image:
            width, height = image.size
        # One genuine screenshot per page, embedded losslessly. The page aspect
        # ratio follows the screenshot plus its external metadata strip.
        # 每页无损嵌入一张实拍截图，按截图及外部元数据条确定页面比例。
        page_width = 1100
        page = pdf.new_page(width=page_width, height=page_width * height / width)
        page.insert_image(page.rect, filename=str(path))
    pdf.set_metadata({"title": "Kelmarsh Task 1 - Real Excel screen captures",
                      "subject": "Automated read-only Excel captures; human verdicts not assigned",
                      "creator": "capture_excel_evidence.py / PIL.ImageGrab"})
    pdf.save(OUTPUT / "manual_evidence.pdf", deflate=True)
    pdf.close()


# main: rows are grouped by source file so each large CSV is opened in Excel only once (a SCADA file
# takes tens of seconds to open). Excel is started as a separate visible instance (DispatchEx) with
# macros disabled (AutomationSecurity = 3).
# main：按来源文件分组，每个大 CSV 在 Excel 中只打开一次（打开一个 SCADA 文件需要几十秒）。Excel 以独立的
# 可见实例启动（DispatchEx），并禁用宏（AutomationSecurity = 3）。
def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--review-groups", action="store_true",
                        help="Pause after the first image from each file for local visual QA")
    options = parser.parse_args()
    QA.mkdir(parents=True, exist_ok=True)
    baseline = protected_snapshot()
    with SAMPLE.open(encoding="utf-8-sig", newline="") as stream:
        rows = list(csv.DictReader(stream))
    if len(rows) != 50:
        raise ValueError(f"Expected 50 facts, received {len(rows)}")
    grouped = defaultdict(list)
    for index, row in enumerate(rows, 1):
        grouped[row["source_file"]].append((index, row))
    old_hashes = preserve_rendered_text_version()
    manifest = {"run_id": RUN_ID, "capture_method": "PIL.ImageGrab of visible Microsoft Excel",
                "operator": "ChatGPT/Codex automation; verdicts reserved for Wu Haoyang",
                "opened_sources": [], "captures": [], "dialogs": [],
                "old_rendered_text_sha256": old_hashes,
                "source_hashes_before": baseline, "failures": []}
    trial_log = QA / "trial_view_correction_log.json"
    if trial_log.is_file():
        trial = json.loads(trial_log.read_text(encoding="utf-8"))
        manifest["prior_view_trial"] = {
            "note": "First-file trial was stopped to correct the frozen view; workbook closed without saving.",
            "opened_sources": trial.get("opened_sources", []),
            "dialogs": trial.get("dialogs", []),
            "log": trial_log.relative_to(ROOT).as_posix(),
        }
    pythoncom.CoInitialize()
    app = None
    watcher = None
    try:
        app = win32com.client.DispatchEx("Excel.Application")
        app.Visible = True
        app.WindowState = XL_MAXIMIZED
        app.DisplayAlerts = True
        app.AutomationSecurity = 3
        app.AskToUpdateLinks = False
        pid = win32process.GetWindowThreadProcessId(int(app.Hwnd))[1]
        watcher = CancelExcelDialogs(pid)
        watcher.thread.start()
        for filename, group in grouped.items():
            path = source_path(filename)
            header = 1 if filename == "manual_signal_component.csv" else 10
            original = read_original_lines(path, {header, *(int(row["source_line"]) for _, row in group)})
            print(f"OPEN_READ_ONLY {filename}", flush=True)
            workbook = app.Workbooks.Open(str(path), UpdateLinks=0, ReadOnly=True,
                                          Format=2, Origin=65001,
                                          IgnoreReadOnlyRecommended=True, Notify=False,
                                          AddToMru=False, Local=False)
            source_log = {"file": filename, "open_count": 1, "read_only": bool(workbook.ReadOnly),
                          "close_save_changes": None}
            manifest["opened_sources"].append(source_log)
            try:
                if not workbook.ReadOnly:
                    raise RuntimeError("Excel did not honor ReadOnly=True")
                sheet, window = setup_view(app, workbook, filename == "manual_signal_component.csv")
                for position, (index, row) in enumerate(group):
                    capture = record_capture(app, sheet, window, index, row, original)
                    manifest["captures"].append(capture)
                    manifest["dialogs"] = list(watcher.events)
                    json_write(OUTPUT / "excel_capture_log.json", manifest)
                    print(f"CAPTURED fact_{index:02d}.png active={capture['active_cell']}", flush=True)
                    if options.review_groups and position == 0:
                        review_gate(index)
            finally:
                workbook.Close(SaveChanges=False)
                source_log["close_save_changes"] = False
                print(f"CLOSED_WITHOUT_SAVING {filename}", flush=True)
        assemble_pdf()
    except Exception as error:
        manifest["failures"].append({"type": type(error).__name__, "message": str(error)})
        raise
    finally:
        if app is not None:
            # This private Excel instance is never used for the user's workbooks.
            # Any workbook still present after an error is closed without saving.
            # 独立 Excel 实例只用于证据采集；发生错误时关闭残留工作簿并放弃保存。
            try:
                for number in range(int(app.Workbooks.Count), 0, -1):
                    app.Workbooks(number).Close(SaveChanges=False)
                app.Quit()
            finally:
                if watcher:
                    watcher.stop.set()
                    watcher.thread.join(timeout=3)
        if watcher:
            manifest["dialogs"] = list(watcher.events)
        manifest["source_hashes_after"] = protected_snapshot()
        manifest["protected_files_changed"] = [name for name, value in baseline.items()
                                                 if manifest["source_hashes_after"].get(name) != value]
        manifest["captures"].sort(key=lambda record: record["index"])
        json_write(OUTPUT / "excel_capture_log.json", manifest)
        pythoncom.CoUninitialize()
    if manifest["protected_files_changed"]:
        raise RuntimeError("A protected file changed; inspect excel_capture_log.json")
    if len(manifest["captures"]) != 50:
        raise RuntimeError("Not all 50 captures completed")
    if any(sha256(OUTPUT / "rendered_text_version" / name) != value for name, value in old_hashes.items()):
        raise RuntimeError("An archived evidence file changed")
    issues = [{"index": item["index"], "issues": item["display_issues"]}
              for item in manifest["captures"] if item["display_issues"]]
    report = ["# Excel screen capture preparation", "",
              "Operator: ChatGPT/Codex automation. Manual verdicts remain with Wu Haoyang.",
              "", f"Captured images: {len(manifest['captures'])}/50. PDF pages: 50.",
              "All source workbooks were opened once, read-only, and closed with SaveChanges=False.",
              "Only view settings and in-memory column widths were adjusted; captured Excel pixels were not edited.",
              "Protected source/sample/report file hashes are unchanged.", "",
              "## Dialogs", ""]
    report += [json.dumps(event, ensure_ascii=False) for event in manifest["dialogs"]] or ["No Excel dialogs were observed."]
    if manifest.get("prior_view_trial"):
        report += ["", "## Initial view trial", "",
                   "The first-file trial was stopped after one capture to correct the frozen viewport.",
                   "That workbook was closed without saving, then reopened once for the final capture pass.",
                   "Trial records are retained in tmp/excel_evidence_qa/trial_view_correction_log.json."]
    report += ["", "## Display issues", ""]
    report += [json.dumps(item, ensure_ascii=False) for item in issues] or ["No header mismatches or hash-only cells were detected."]
    report += ["", "## Excel interpretation", "",
               "Excel automatically parses CSV dates and numbers. The formula bar and cells show Excel's imported values,",
               "which may have fewer decimal digits than the unchanged original CSV text. No values were overwritten.",
               "The cell_readings records in excel_capture_log.json retain original text alongside Excel's imported values.",
               "These are display/import observations, not human verdicts.", ""]
    (OUTPUT / "excel_capture_report.md").write_text("\n".join(report), encoding="utf-8")
    print(json.dumps({"captured": 50, "pdf_pages": 50, "dialogs": len(manifest["dialogs"]),
                      "display_issues": issues, "protected_files_changed": []}, ensure_ascii=True), flush=True)


if __name__ == "__main__":
    main()
