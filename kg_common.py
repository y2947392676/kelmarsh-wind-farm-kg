"""Shared configuration, schema and file helpers for the Kelmarsh Task 1 graph. / Kelmarsh Task 1 图谱共用的配置、模式及文件工具。

Used by build.py (writes the graph), checks.py, queries.py and kg_rdf.py (read it). Keeping the
scope, the schema and the id prefixes in one place means the builder and the checks cannot
disagree about what a valid node or edge is.
build.py 用它建图，checks.py、queries.py 和 kg_rdf.py 用它读图。范围、模式和 ID 前缀集中在
这里，构建和校验对“合法的节点/边”就不会有两套标准。
"""
from __future__ import annotations

import csv
import glob
import gzip
import os
import pickle
from pathlib import Path

ROOT = Path(__file__).resolve().parent
# Raw data folder: KELMARSH_DATA_DIR if set, otherwise raw_data/ in the repository. Raw data is
# not in git (467 MB zip); without it build.py cannot run, but load_graph still works from the
# committed export.
# 原始数据目录：优先用环境变量 KELMARSH_DATA_DIR，否则用仓库内的 raw_data/。原始数据不进版本库
# （压缩包 467 MB）；没有它时 build.py 无法运行，但 load_graph 仍可从版本库中的导出文件加载图谱。
DATA_DIR = Path(os.environ.get("KELMARSH_DATA_DIR",
                               ROOT / "raw_data" / "Kelmarsh_SCADA_2021_4456"))
MANUAL_TABLE = ROOT / "data" / "manual_signal_component.csv"
# Time convention of the SCADA stamps (UTC, 10 minutes, stamp = interval start). The interval-start
# reading is an assumption inferred from the data (checked by checks.py), not a publisher statement.
# SCADA 时间戳约定（UTC、10 分钟、时间戳 = 区间起点）。“区间起点”是由数据推断的假设
# （由 checks.py 检验），不是数据发布方的声明。
DATASET_META = ROOT / "data" / "dataset_meta.json"
OUT_DIR = ROOT / "output"
GRAPH_PICKLE = OUT_DIR / "graph_task1.pkl"

# Scope agreed in the proposal
# 项目提案确定的数据范围。
TURBINES = [1, 6]                    # Kelmarsh 1 and Kelmarsh 6 / Kelmarsh 1 和 Kelmarsh 6 两台风机。
EVENT_STATUSES = {"Stop", "Warning"}
SCOPE_YEAR = 2021

# ---------------------------------------------------------------- schema
# required properties per node type (source_file / source_line are required for all)
# 图谱模式。各节点类型均需保留来源文件和行号。
# NODE_SCHEMA is checked by checks.py (every required property present and non-empty) and by
# rdf/shapes.ttl in the RDF version. ID_PREFIX makes the node type readable from the id.
# NODE_SCHEMA 由 checks.py 校验（必填属性存在且非空），RDF 版本中由 rdf/shapes.ttl 校验。
# ID_PREFIX 让节点类型可以直接从 ID 看出来。
NODE_SCHEMA = {
    "Turbine": ["name", "model"],
    "Signal": ["name", "unit"],
    "Component": ["name"],
    "EventCode": ["code", "message"],
    "Event": ["start", "end", "status"],
    "Observation": ["time", "value"],
}
ID_PREFIX = {
    "Turbine": "turbine:", "Signal": "signal:", "Component": "component:",
    "EventCode": "code:", "Event": "event:", "Observation": "obs:",
}
# relationship type -> (allowed source type, allowed target type)
# 关系类型对应允许的起点和终点类型。
EDGE_SCHEMA = {
    "HAS_OBSERVATION": ("Turbine", "Observation"),
    "OF_SIGNAL": ("Observation", "Signal"),
    "HAS_EVENT": ("Turbine", "Event"),
    "HAS_CODE": ("Event", "EventCode"),
    "MEASURES_ON": ("Signal", "Component"),
}


def turbine_id(n: int) -> str:
    return f"turbine:Kelmarsh_{n}"


# scada_interval("2021-02-05 08:33:07") -> ("2021-02-05 08:30:00", "2021-02-05 08:40:00"):
# the stamp of the SCADA row whose interval [start, end) contains the given time, under the
# interval-start convention of data/dataset_meta.json. A time exactly on a stamp belongs to the
# interval that starts there (08:30:00 -> [08:30, 08:40)).
# scada_interval("2021-02-05 08:33:07") -> ("2021-02-05 08:30:00", "2021-02-05 08:40:00")：
# 按 data/dataset_meta.json 的区间起点约定，返回区间 [起点, 终点) 包含该时刻的 SCADA 行的时间戳。
# 恰好落在时间戳上的时刻属于从该时刻开始的区间（08:30:00 -> [08:30, 08:40)）。
def scada_interval(ts: str, step_minutes: int = 10) -> tuple[str, str]:
    from datetime import datetime, timedelta
    fmt = "%Y-%m-%d %H:%M:%S"
    t = datetime.strptime(ts, fmt)
    start = t.replace(minute=t.minute - t.minute % step_minutes, second=0)
    return start.strftime(fmt), (start + timedelta(minutes=step_minutes)).strftime(fmt)


# find_file: the export names end with a Greenbyte file id (e.g. Status_Kelmarsh_6_..._233.csv),
# so the file is found by pattern. Exactly one match is required; zero or several matches stop
# the build with a message that says where it looked.
# find_file：导出文件名以 Greenbyte 文件编号结尾，所以按模式查找。必须恰好找到一个；
# 找不到或找到多个都会停止构建，并提示查找的目录。
def find_file(kind: str, n: int) -> Path:
    """kind = 'Turbine_Data' or 'Status'. / 数据类型为 Turbine_Data 或 Status。"""
    hits = glob.glob(str(DATA_DIR / f"{kind}_Kelmarsh_{n}_*.csv"))
    if len(hits) != 1:
        raise FileNotFoundError(
            f"Expected one {kind} file for Kelmarsh {n} in {DATA_DIR}, found {hits}. "
            "Set KELMARSH_DATA_DIR to the folder with the unzipped Kelmarsh_SCADA_2021_4456.zip")
    return Path(hits[0])


def read_header(path: Path):
    """Return (metadata dict, header line number (1-based), column names).

    Greenbyte exports start with '#' comment lines. In SCADA files the column
    header itself is also commented ('# Date and time,...').

    返回元数据、从 1 开始计数的表头行号和列名。Greenbyte 导出以井号注释开头，SCADA 的列名行也带井号。
    """
    meta = {}
    with open(path, encoding="utf-8") as fh:
        for i, line in enumerate(fh, start=1):
            s = line.rstrip("\n")
            if s.startswith("# Date and time") or s.startswith("Timestamp start"):
                cols = next(csv.reader([s.lstrip("# ") if s.startswith("#") else s]))
                return meta, i, cols
            if s.startswith("# ") and ":" in s:
                k, v = s[2:].split(":", 1)
                meta.setdefault(k.strip(), (v.strip(), i))
    raise ValueError(f"No column header found in {path}")


# save_graph: pickle is the fastest way to reload a 414k-node NetworkX graph (a few seconds);
# it is a local cache only, the portable format is the CSV export below.
# save_graph：pickle 是重新加载 41.4 万节点 NetworkX 图最快的方式（几秒）；它只是本地缓存，
# 可移植的格式是下面的 CSV 导出。
def save_graph(G, path: Path = GRAPH_PICKLE):
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "wb") as fh:
        pickle.dump(G, fh, protocol=pickle.HIGHEST_PROTOCOL)


NODES_EXPORT = OUT_DIR / "nodes.csv.gz"
EDGES_EXPORT = OUT_DIR / "edges.csv.gz"
# property types in the CSV export (columns that are empty for some node types are written as floats)
# CSV 属性类型；部分节点类型留空时，数值列会写成浮点格式。
INT_PROPS = {"source_line", "column_index", "code"}
BOOL_PROPS = {"starts_in_scope"}
FLOAT_PROPS = {"value"}
INT_TEXT_PROPS = {"greenbyte_file_id"}   # text of an integer, e.g. "228" / 整数的文本形式，例如 228。


# _typed(column, text) -> typed value. CSV loses types, so the reader restores them per column;
# graph_from_export must give back exactly the graph that was built (export_rdf.py --verify and
# tests compare them property by property).
# _typed(列名, 文本) -> 带类型的值。CSV 会丢失类型，读回时按列恢复；graph_from_export 必须还原出
# 与构建时完全相同的图（export_rdf.py --verify 和测试会逐个属性比较）。
def _typed(col: str, text: str):
    if col in INT_PROPS:
        return int(float(text))
    if col in BOOL_PROPS:
        return text == "True"
    if col in FLOAT_PROPS:
        return float(text)          # the export holds repr() of the float, so this is exact / 导出保留浮点数的 repr()，可精确还原为相同的浮点值。
    if col in INT_TEXT_PROPS:
        return str(int(float(text)))
    return text


def graph_from_export(nodes_path: Path = NODES_EXPORT, edges_path: Path = EDGES_EXPORT):
    """Rebuild the graph from the saved export (nodes.csv.gz, edges.csv.gz) without the raw data.
    Empty cells are properties the node or edge does not have.

    用节点和边的压缩 CSV 重建图谱，无需原始数据；空单元格对应缺少的属性。
    """
    import networkx as nx
    G = nx.MultiDiGraph()
    with gzip.open(nodes_path, "rt", encoding="utf-8", newline="") as fh:
        for row in csv.DictReader(fh):
            nid = row.pop("id")
            G.add_node(nid, **{k: _typed(k, v) for k, v in row.items() if v != ""})
    with gzip.open(edges_path, "rt", encoding="utf-8", newline="") as fh:
        for row in csv.DictReader(fh):
            u, v = row.pop("source"), row.pop("target")
            G.add_edge(u, v, key=row["type"], **{k: _typed(k, x) for k, x in row.items() if x != ""})
    return G


def load_graph(path: Path = GRAPH_PICKLE):
    """The saved graph. Without the pickle (e.g. in a fresh clone of the repository) the graph is
    rebuilt from the committed export and cached as the pickle for the next start.

    加载已保存的图谱；pickle 缺失时用版本库中的导出文件重建并缓存。
    """
    if path.exists():
        with open(path, "rb") as fh:
            return pickle.load(fh)
    if path == GRAPH_PICKLE and NODES_EXPORT.exists() and EDGES_EXPORT.exists():
        G = graph_from_export()
        save_graph(G, path)
        return G
    raise FileNotFoundError(f"{path} not found - run `python build.py` first")
